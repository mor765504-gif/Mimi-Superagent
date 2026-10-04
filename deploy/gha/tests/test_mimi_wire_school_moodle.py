"""Run the checkout script with synthetic files/fake host commands, never deploy."""
import copy
import json
import os
from pathlib import Path
import pwd
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT/'deploy/gha/mimi-wire-school-moodle.sh'
P0 = ['search_moodle','read_moodle','get_moodle_assignment_bundle','get_moodle_changes']


class HelperTests(unittest.TestCase):
    def test_core_preflight_reuses_gateway_static_auth_gate(self):
        from adapters.secretary_school.school_moodle import preflight_core
        with patch('adapters.moodle_gateway.deployment.preflight_config') as gate:
            preflight_core('synthetic-runtime')
        gate.assert_called_once_with('synthetic-runtime')

    def test_candidate_changes_only_include_idempotently_and_rejects_fifth(self):
        from adapters.secretary_school.school_moodle import candidate_config
        config = json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        config['mcp_servers']['secretary-school']['tools']['include'] = [
            'enroll_learning_book','study_book','get_learning_progress','query_learned_material','manage_learning']
        before = copy.deepcopy(config)
        after = candidate_config(config)
        expected = copy.deepcopy(before)
        expected['mcp_servers']['secretary-school']['tools']['include'] += P0
        self.assertEqual(after, expected)
        self.assertEqual(candidate_config(after), after)
        for name in ('export_moodle_materials','get_moodle_assignments',P0[0]):
            bad = copy.deepcopy(after)
            bad['mcp_servers']['secretary-school']['tools']['include'].append(name)
            with self.assertRaises(ValueError): candidate_config(bad)

    def test_signed_verify_uses_school_broker_prints_only_status_count(self):
        from adapters.secretary_school.school_moodle import verify_search
        from adapters.secretary_school.turn_auth import TurnVerifier
        config = {'mcp_servers': {'secretary-school': {'env': {
            'SCHOOL_TURN_KEY_FILE':'synthetic-key','SCHOOL_OWNER_ID':'owner',
            'SCHOOL_CHAT_ID':'chat','SCHOOL_BROKER_SOCKET':'synthetic-broker'}}}}
        calls=[]
        def call(client, name, args, cred):
            TurnVerifier(b'x'*32, owner='owner', chat='chat').verify(cred,name,args)
            calls.append((client.path,name,args))
            return {'status':'unknown','data':{'catalog':[{'private':'never print'}]},
                    'error':None,'coverage_gaps':['rubric:not_checked']}
        with patch('adapters.secretary_school.turn_auth.load_key',return_value=b'x'*32), \
             patch('adapters.secretary_school.broker.BrokerClient.call_sync',new=call), \
             patch('builtins.print') as output:
            verify_search(config, query='synthetic')
        self.assertEqual(calls,[('synthetic-broker','search_moodle',{'query':'synthetic','freshness':'current'})])
        output.assert_called_once_with('status=unknown count=1')

    def test_verify_rejects_auth_failure_empty_and_unconfirmed_result(self):
        from adapters.secretary_school.school_moodle import verify_search
        config = {'mcp_servers': {'secretary-school': {'env': {
            'SCHOOL_TURN_KEY_FILE':'synthetic-key','SCHOOL_OWNER_ID':'owner',
            'SCHOOL_CHAT_ID':'chat','SCHOOL_BROKER_SOCKET':'synthetic-broker'}}}}
        for result in ({'status':'failed'}, {'status':'empty'},
                       {'status':'unknown','data':None},
                       {'status':'unknown','data':{'catalog':[{}]},'error':None,
                        'coverage_gaps':['catalog:login_required']}):
            with self.subTest(result=result), \
                 patch('adapters.secretary_school.turn_auth.load_key',return_value=b'x'*32), \
                 patch('adapters.secretary_school.broker.BrokerClient.call_sync',return_value=result), \
                 patch('builtins.print') as output:
                with self.assertRaises(ValueError): verify_search(config,query='synthetic')
                output.assert_not_called()


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.bin=self.root/'bin';self.bin.mkdir()
        self.home=self.root/'profile';self.home.mkdir()
        self.config=self.home/'config.yaml'
        config=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        config['mcp_servers']['secretary-school']['tools']['include']=[
            'enroll_learning_book','study_book','get_learning_progress','query_learned_material','manage_learning']
        self.config.write_text(json.dumps(config));self.config.chmod(0o600)
        self.original=self.config.read_bytes()
        self.lean=self.root/'lean';(self.lean/'releases/old').mkdir(parents=True)
        (self.lean/'current').symlink_to(self.lean/'releases/old')
        config['mcp_servers']['secretary-school']['env']['PYTHONPATH']=str(self.lean/'current')+'/core:'+str(self.lean/'current')
        self.config.write_text(json.dumps(config));self.original=self.config.read_bytes()
        self.runtime=self.root/'runtime.json'
        user=pwd.getpwuid(os.getuid()).pw_name
        config['mcp_servers']['secretary-school']['env']['SCHOOL_OWNER_ID']='owner'
        config['mcp_servers']['secretary-school']['env']['SCHOOL_CHAT_ID']='chat'
        self.config.write_text(json.dumps(config));self.original=self.config.read_bytes()
        self.runtime.write_text(json.dumps({'source_root':str(self.lean/'current'),'owner':'owner','chat':'chat','school_user':user,
            'broker_socket':config['mcp_servers']['secretary-school']['env']['SCHOOL_BROKER_SOCKET'],
            'moodle_gateway':{'owner_ref':'owner','chat_ref':'chat'},'core':{'db':str(self.root/'core.db'),
            'socket':str(self.root/'forbidden-core.sock')}}));self.runtime.chmod(0o600)
        self.old_runtime=self.runtime.read_bytes()
        with sqlite3.connect(self.root/'core.db') as db:
            db.execute('CREATE TABLE schema_meta(key TEXT, value TEXT)')
            db.execute("INSERT INTO schema_meta VALUES('schema_version','18')")
            db.execute('CREATE TABLE retained(value TEXT)');db.execute("INSERT INTO retained VALUES('before')")
        self.archive=self.root/'source.tgz';self.archive.write_bytes(b'synthetic archive')
        self.calls=self.root/'calls'
        user=pwd.getpwuid(os.getuid()).pw_name
        self.env=dict(os.environ, PATH=str(self.bin)+':'+os.environ['PATH'], CALLS=str(self.calls),
            REAL_PYTHON=sys.executable, ROOT=str(ROOT), TEST_HOME=str(self.home), TEST_USER=user,
            WIRE_SCHOOL_MOODLE_LEAN=str(self.lean), WIRE_SCHOOL_MOODLE_RUNTIME=str(self.runtime),
            WIRE_SCHOOL_MOODLE_BACKUPS=str(self.root/'backups'),
            WIRE_SCHOOL_MOODLE_PYTHON=str(self.bin/'python'), SRC_REV='a'*40, SRC_TGZ=str(self.archive),
            WIRE_SCHOOL_MOODLE_SCHOOL_PYTHON=str(self.bin/'python'),
            PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='core:.')
        scripts={
            'id':'echo 0\n',
            'chown':'echo "chown $*" >> "$CALLS"\n',
            'node':'echo "node $*" >> "$CALLS"\n',
            'tar':'echo "tar $*" >> "$CALLS"\n',
            'docker':'echo "docker $*" >> "$CALLS"\nmkdir -p "${3}/attendance/moodle/node_modules"\n',
            'mv':'''if [ "$1" = -T ]; then
 exec "$REAL_PYTHON" -c 'import os,sys; os.replace(sys.argv[1],sys.argv[2])' "$2" "$3"
fi
exec /bin/mv "$@"
''',
            'install':'''exec "$REAL_PYTHON" -c 'import os,pathlib,shutil,sys
args=sys.argv[1:];target=pathlib.Path(args[-1]);mode=int(args[args.index("-m")+1],8)
if "-d" in args: target.mkdir(parents=True,exist_ok=True)
else: shutil.copyfile(args[-2],target)
target.chmod(mode)' "$@"
''',
            'readlink':'''if [ "$1" = -f ]; then exec "$REAL_PYTHON" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).resolve())' "$2"; fi
exec /usr/bin/readlink "$@"
''',
            'runuser':'echo "runuser $*" >> "$CALLS"\nshift 3\nexec "$@"\n',
            'python':'''echo "python $*" >> "$CALLS"
export PYTHONPATH="$ROOT/core:$ROOT"
case "$*" in
 *preflight-core*) [ "${FAIL_PREFLIGHT:-}" != 1 ] || exit 9; exit 0;;
 *verify-search*)
   "$REAL_PYTHON" -c 'import os,sqlite3; db=sqlite3.connect(os.environ["WIRE_SCHOOL_MOODLE_RUNTIME"].replace("runtime.json","core.db")); db.execute("INSERT INTO retained VALUES(?)",("after",)); db.commit()'
   [ "${FAIL_VERIFY:-}" != 1 ] || exit 9
   echo 'status=unknown count=1'; exit 0;;
esac
exec "$REAL_PYTHON" "$@"
''',
            'systemctl':'''echo "$*" >> "$CALLS"
if [ "$1" = show ]; then
 if [ "$2" = assisthub-school.service ]; then printf 'User=%s\\nEnvironment=HERMES_HOME=%s\\n' "$TEST_USER" "$TEST_HOME"
 else printf '%s\\n' "$TEST_USER"; fi
fi
if [ "$1" = restart ] && [ "${FAIL_RESTART:-}" = 1 ] && [ ! -f "$CALLS.failed" ]; then touch "$CALLS.failed"; exit 9; fi
''',
        }
        for name, body in scripts.items():
            path=self.bin/name;path.write_text('#!/bin/sh\n'+body);path.chmod(0o755)

    def run_script(self, **extra):
        return subprocess.run(['bash',str(SCRIPT)],cwd=ROOT,env=dict(self.env,**extra),capture_output=True,text=True)

    def test_happy_path_release_include_permissions_and_only_two_restarts(self):
        run=self.run_script();self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        cfg=json.loads(self.config.read_text())
        self.assertEqual(cfg['mcp_servers']['secretary-school']['tools']['include'][-4:],P0)
        self.assertEqual(self.config.stat().st_mode & 0o777,0o600)
        self.assertEqual((self.lean/'current').resolve().name,'a'*40+'-school-moodle')
        calls=self.calls.read_text()
        self.assertIn('preflight-core',calls);self.assertIn('preflight-school',calls)
        self.assertIn('runuser -u '+self.env['TEST_USER'],calls)
        restarts=[r for r in calls.splitlines() if r.startswith('restart ')]
        self.assertEqual(restarts,['restart assisthub-core.service','restart assisthub-school.service'])
        self.assertNotIn('hermes-gateway',calls);self.assertNotIn('daemon-reload',calls)
        self.assertIn('status=unknown count=1',run.stdout)

    def test_verify_failure_restores_config_runtime_release_retains_new_db_rows(self):
        run=self.run_script(FAIL_VERIFY='1');self.assertNotEqual(run.returncode,0)
        self.assertIn('ROLLBACK',run.stdout)
        self.assertEqual(self.config.read_bytes(),self.original)
        self.assertEqual(self.runtime.read_bytes(),self.old_runtime)
        self.assertEqual((self.lean/'current').resolve().name,'old')
        with sqlite3.connect(self.root/'core.db') as db:
            self.assertEqual(db.execute('SELECT value FROM retained').fetchall(),[('before',),('after',)])

    def test_restart_failure_rolls_back_and_restarts_old_services(self):
        run=self.run_script(FAIL_RESTART='1');self.assertNotEqual(run.returncode,0)
        self.assertEqual(self.config.read_bytes(),self.original)
        self.assertEqual((self.lean/'current').resolve().name,'old')
        self.assertIn('restart assisthub-school.service',self.calls.read_text())

    def test_service_preflight_failure_has_no_stop_or_restart(self):
        run=self.run_script(FAIL_PREFLIGHT='1');self.assertNotEqual(run.returncode,0)
        self.assertEqual(self.config.read_bytes(),self.original)
        self.assertEqual((self.lean/'current').resolve().name,'old')
        self.assertNotIn('restart ',self.calls.read_text());self.assertNotIn('stop ',self.calls.read_text())

    def test_wrong_owner_binding_fails_before_stop_and_cleans_candidates(self):
        config=json.loads(self.config.read_text())
        config['mcp_servers']['secretary-school']['env']['SCHOOL_OWNER_ID']='other'
        self.config.write_text(json.dumps(config));before=self.config.read_bytes()
        run=self.run_script();self.assertNotEqual(run.returncode,0)
        self.assertEqual(self.config.read_bytes(),before)
        self.assertNotIn('stop ',self.calls.read_text())
        self.assertEqual(list(self.home.glob('.school-moodle-*-candidate.yaml')),[])

    def test_yaml_and_xattr_preserved_semantically(self):
        import yaml
        config=json.loads(self.config.read_text());config['synthetic-other']={'literal':'line1\nline2'}
        self.config.write_text(yaml.safe_dump(config))
        attribute='com.assisthub.synthetic' if sys.platform=='darwin' else 'user.assisthub_synthetic'
        if hasattr(os,'setxattr'):
            os.setxattr(self.config,attribute,b'synthetic-metadata')
        else:
            subprocess.run(['/usr/bin/xattr','-w',attribute,'synthetic-metadata',str(self.config)],check=True,capture_output=True)
        run=self.run_script();self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        after=yaml.safe_load(self.config.read_text())
        expected=copy.deepcopy(config)
        expected['mcp_servers']['secretary-school']['tools']['include']+=P0
        self.assertEqual(after,expected)
        value = (os.getxattr(self.config,attribute) if hasattr(os,'getxattr') else
                 subprocess.check_output(['/usr/bin/xattr','-p',attribute,str(self.config)]).rstrip(b'\n'))
        self.assertEqual(value,b'synthetic-metadata')

    def test_symlink_config_and_wrong_schema_fail_before_stop(self):
        target=self.home/'real';self.config.rename(target);self.config.symlink_to(target)
        run=self.run_script();self.assertNotEqual(run.returncode,0)
        self.assertNotIn('stop ',self.calls.read_text())
        self.config.unlink();target.rename(self.config)
        with sqlite3.connect(self.root/'core.db') as db: db.execute("UPDATE schema_meta SET value='19'")
        run=self.run_script(SRC_REV='b'*40);self.assertNotEqual(run.returncode,0)
        self.assertNotIn('stop ',self.calls.read_text())
