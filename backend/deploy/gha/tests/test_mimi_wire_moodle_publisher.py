"""Actual Bash and embedded Python; rebased synthetic host, no network/send."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
SCRIPT=ROOT/'deploy/gha/mimi-wire-moodle-publisher.sh'
FAKES=r'''
id() { echo 0; }
systemctl() {
  echo "systemctl $*" >> "$CALLS"
  case "$*" in
    *show*User*) echo assisthub-core;;
    *show*MainPID*) echo 1234;;
    *list-dependencies*) printf 'assisthub-core.service\nsynthetic-dependent.service\ninactive.service\n';;
    *is-active*inactive.service*) return 3;;
    'is-active assisthub-core'*) if [[ "$FAIL_AT" == active && ! -f "$ONCE" ]]; then touch "$ONCE"; return 9; fi;;
    restart*)
      if [[ "$FAIL_AT" == binding_drift && ! -f "$ONCE" ]]; then
        touch "$ONCE"
        "$REAL_PYTHON" -c 'import json,sys;from pathlib import Path;p=Path(sys.argv[1]);c=json.loads(p.read_text());c["moodle_gateway"]["delivery_binding"]["chat_ref"]="synthetic-drift";p.write_text(json.dumps(c))' "$TEST_RUNTIME"
      fi
      if [[ "$FAIL_AT" == runtime_corrupt && ! -f "$ONCE" ]]; then
        touch "$ONCE"; printf 'synthetic broken JSON\n' > "$TEST_RUNTIME"; return 9
      fi
      if [[ "$FAIL_AT" == restart && ! -f "$ONCE" ]]; then touch "$ONCE"; return 9; fi;;
  esac
}
runuser() {
  echo "runuser $*" >> "$CALLS"
  shift 3
  if [[ "$1" == test ]]; then "$@"; return; fi
  if [[ "$*" == *moodle-publisher-preflight* && "$FAIL_AT" == preflight ]]; then return 9; fi
  if [[ "$*" == *moodle-publisher-tools-after* && "$FAIL_AT" == tools ]]; then return 9; fi
  local code
  code=$(cat)
  if [[ "$*" == *moodle-publisher-tools-* ]]; then
    code=$'from types import SimpleNamespace\nfrom assisthub_core.tools.mcp_server import CoreDispatcher\ndef overview(name,args):\n    assert name == "get_system_overview", "no_external_tool_call"\n    return {"data":{"capabilities":{"moodle_gateway":True}}}\nCoreDispatcher.__init__=lambda self,*a,**k:setattr(self,"client",SimpleNamespace(tool=overview))\n'"$code"
  fi
  if [[ "$*" == *moodle-publisher-tools-after* && "$FAIL_AT" == drift ]]; then
    code=$'from assisthub_core.tools.mcp_server import TOOL_SPECS\nTOOL_SPECS.pop()\n'"$code"
  fi
  printf '%s\n' "$code" | "$@"
}
docker() { echo "docker $*" >> "$CALLS"; mkdir -p "$3"; }
chown() { echo "chown $*" >> "$CALLS"; }
install() {
  echo "install $*" >> "$CALLS"
  local args=();while (( $# )); do case "$1" in -o|-g) shift 2;; *) args+=("$1");shift;; esac;done
  command install "${args[@]}"
}
mv() {
  if [[ "$1" == -T ]]; then shift; "$REAL_PYTHON" -c 'import os,sys;os.replace(sys.argv[1],sys.argv[2])' "$@";
  else command mv "$@"; fi
}
python3() {
  if [[ "$1" == -I && "$2" == - && $# -ge 5 ]]; then
    local code; code=$(cat)
    code=$'import os,sys\nfrom pathlib import Path\naction=sys.argv[1]\nwith open(os.environ["CALLS"],"a") as log:log.write("binding_action "+action+"\\n")\nreal_replace=os.replace\ndef fake_replace(src,dst):\n    if os.environ["FAIL_AT"] == "runtime_replace" and action == "patch" and not Path(os.environ["ONCE"]).exists():\n        Path(os.environ["ONCE"]).touch()\n        raise OSError("synthetic_replace_failure")\n    return real_replace(src,dst)\nos.replace=fake_replace\n'"$code"
    printf '%s\n' "$code" | command python3 "$@"
  else command python3 "$@"; fi
}
'''


class PublisherDeploy(unittest.TestCase):
    def drive(self,fail='',names=True,domain='lark',mode='deploy',existing=False,
              p34_chat='synthetic-main-private-chat',status_chat='synthetic-main-private-chat',
              rollback_source=True, initialized=True):
        script=SCRIPT.read_text()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve()
            for d in ('opt/assisthub-lean/releases/3529b0a85411-wire-moodle',
                      'opt/assisthub-lean/closeout-venv/bin','root/runcaihub-backups',
                      'etc/systemd/system/assisthub-core.service.d','etc/assisthub-core',
                      'etc/assisthub-school','var/lib/assisthub-core/moodle-staging', 'proc/1234'):
                (p/d).mkdir(parents=True)
            lean=p/'opt/assisthub-lean';old=lean/'releases/3529b0a85411-wire-moodle';(lean/'current').symlink_to(old)
            (p/'var/lib/assisthub-core/moodle-staging').chmod(0o700)
            (p/'var/lib/assisthub-core/moodle-auth').mkdir(mode=0o700)
            runtime=p/'etc/assisthub-school/runtime.json'
            cfg={'owner':'synthetic-owner','chat':'synthetic-school-chat',
                'core':{'socket':'synthetic-unused.sock'},'moodle_gateway':{
                'owner_ref':'synthetic-owner','chat_ref':'synthetic-untrusted-chat','account_ref':'synthetic-account',
                'site_ref':'synthetic-site','delivery_binding':{'chat_ref':'synthetic-school-chat','extra':'keep'},
                'core_socket':'synthetic-unused.sock','core_host_socket':'synthetic-host.sock',
                'staging_dir':str(p/'var/lib/assisthub-core/moodle-staging'),
                'spool_dir':str(p/'var/lib/assisthub-core/moodle-spool'),'limits':{'max_cache_age_s':900}}}
            if not initialized: del cfg['moodle_gateway']['delivery_binding']
            runtime.write_text(json.dumps(cfg));runtime.chmod(0o640);original=runtime.read_bytes()
            runtime_before=runtime.stat()
            candidate=runtime.parent/'moodle-publisher-abcdef123456-candidate.json'
            if fail=='candidate-exists': candidate.write_text('synthetic-existing-candidate')
            rollback_dir=p/'root/runcaihub-backups/synthetic-deployment'
            if mode=='rollback' and rollback_source:
                rollback_dir.mkdir();(rollback_dir/'runtime.json').write_bytes(original)
                (rollback_dir/'runtime.json').chmod(0o640)
                current_cfg=json.loads(original)
                current_cfg['moodle_gateway']['delivery_binding']['chat_ref']='synthetic-main-private-chat'
                runtime.write_text(json.dumps(current_cfg))
            incoming=runtime.read_bytes()
            import sqlite3
            with sqlite3.connect(p/'var/lib/assisthub-core/core.db') as conn:
                conn.execute('CREATE TABLE schema_meta (key TEXT, value TEXT)')
                conn.execute("INSERT INTO schema_meta VALUES ('schema_version', ?)", ('17' if fail=='schema' else '18',))
            database=p/'var/lib/assisthub-core/core.db';database_before=database.read_bytes()
            secret=p/'etc/assisthub-core/lark.env';secret.write_text(
                'FEISHU_APP_ID=synthetic-app-id\nFEISHU_APP_SECRET=synthetic-app-secret\n'+
                ('FEISHU_DOMAIN='+domain+'\n' if names else '')+
                ('' if status_chat is None else 'ASSISTHUB_LARK_STATUS_CHAT_ID='+status_chat+'\n'))
            secret.chmod(0o640);before=secret.stat()
            p34=p/'etc/assisthub-core/p34.env'
            p34.write_text('DEFAULT_OWNER_ID=synthetic-owner\n'+
                ('' if p34_chat is None else 'DEFAULT_CHAT_ID='+p34_chat+'\n'))
            p34.chmod(0o600);p34_before=p34.read_bytes(),p34.stat()
            proc=p/'proc/1234/environ';proc.write_bytes(b'FEISHU_APP_ID=synthetic-app-id\0FEISHU_APP_SECRET=synthetic-app-secret\0FEISHU_DOMAIN='+domain.encode()+b'\0')
            interpreter=lean/'closeout-venv/bin/python'
            # Execute embedded blocks against this checkout, never copied code.
            interpreter.write_text('#!/usr/bin/env bash\nexport PYTHONPATH="$PYTHONPATH:$TEST_SOURCE/core:$TEST_SOURCE"\nargs=(); for arg in "$@"; do [[ "$arg" == -I ]] || args+=("$arg"); done\nexec "$REAL_PYTHON" "${args[@]}"\n');interpreter.chmod(0o755)
            archive=p/'source.tgz'
            with tarfile.open(archive,'w:gz') as tar:
                for name in ('adapters/moodle_gateway/runtime.py','adapters/moodle_gateway/ports.py',
                             'adapters/secretary_school/core_runtime.py','core/assisthub_core/server.py',
                             'attendance/moodle/gateway/wire_cli.mjs','deploy/fixture','ops/fixture','sre/fixture'):
                    data=b'# synthetic public archive placeholder\n';entry=tarfile.TarInfo(name);entry.size=len(data);tar.addfile(entry,io.BytesIO(data))
            dropin=p/'etc/systemd/system/assisthub-core.service.d/70-moodle-publisher.conf'
            if existing:dropin.write_text('[Service]\n# synthetic-existing\n')
            for path in ('/opt/assisthub-lean','/root/runcaihub-backups','/etc/systemd/system',
                         '/etc/assisthub-core','/etc/assisthub-school','/var/lib/assisthub-core','/proc/'):
                script=script.replace(path,str(p/path.lstrip('/'))+('/' if path.endswith('/') else ''))
            # Root Python also executes in this checkout. Candidate import paths
            # contain fixture placeholders, not a runnable copied package.
            env=dict(os.environ,REAL_PYTHON=sys.executable,FAIL_AT=fail,ONCE=str(p/'once'),CALLS=str(p/'calls'),
                SRC_REV='abcdef123456',SRC_TGZ=str(archive),TEST_SOURCE=str(ROOT),PYTHONPATH=str(ROOT/'core')+':'+str(ROOT),
                PYTHONDONTWRITEBYTECODE='1',TEST_RUNTIME=str(runtime))
            shim=p/'bin';shim.mkdir();(shim/'python3').symlink_to(interpreter);env['PATH']=str(shim)+':'+env['PATH']
            args=['bash','-s','--',mode]
            if mode=='rollback' and rollback_source:args.append(str(rollback_dir))
            run=subprocess.run(args,input=FAKES+'\n'+script,capture_output=True,text=True,env=env,cwd=ROOT)
            calls=(p/'calls').read_text() if (p/'calls').exists() else ''
            if run.returncode:
                for log in p.glob('root/runcaihub-backups/*/service-preflight.log'):
                    run.stderr += log.read_text()
            after=runtime.stat()
            self.binding_receipt={
                'before':incoming,'after':runtime.read_bytes(),'expected':original,
                'metadata_kept':(after.st_uid,after.st_gid,after.st_mode)==
                    (runtime_before.st_uid,runtime_before.st_gid,runtime_before.st_mode),
                'replaced':after.st_ino!=runtime_before.st_ino,
                'backups':[x.read_bytes() for x in p.glob('root/runcaihub-backups/mimi-*/runtime.json')],
                'p34_kept':p34.read_bytes()==p34_before[0] and p34.stat().st_ino==p34_before[1].st_ino
                    and p34.stat().st_mode==p34_before[1].st_mode,
                'releases':sorted(x.name for x in (lean/'releases').iterdir()),
                'database_kept':database.read_bytes()==database_before,
                'temp_files':list(runtime.parent.glob('.moodle-binding-*')),
                'candidate':candidate.read_text() if candidate.exists() else None}
            return run,calls,(lean/'current').resolve().name,dropin.read_text() if dropin.exists() else None, \
                (secret.read_text(),before.st_mode==secret.stat().st_mode,before.st_ino==secret.stat().st_ino,runtime.read_bytes()==original)

    def test_happy_release_dropin_only_names_no_send_and_reverse_dependencies(self):
        run,calls,current,dropin,kept=self.drive()
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual(current,'abcdef123456-wire-moodle-publisher')
        self.assertEqual(dropin.count('EnvironmentFile='),1)
        self.assertEqual(len(dropin.splitlines()),2)
        self.assertIn('publisher=configured',run.stdout)
        self.assertIn('moodle-publisher-tools-before',calls);self.assertIn('moodle-publisher-tools-after',calls)
        self.assertLess(calls.index('moodle-publisher-preflight'),calls.index('systemctl stop'))
        self.assertIn('systemctl restart assisthub-core synthetic-dependent.service',calls)
        self.assertNotIn('inactive.service',calls.replace('systemctl is-active --quiet inactive.service',''))
        self.assertTrue(all(kept[1:3]));self.assertNotIn('lark.env', ''.join(line for line in calls.splitlines() if line.startswith(('install ','chown '))))
        for value in ('synthetic-app-id','synthetic-app-secret'):self.assertNotIn(value,run.stdout+run.stderr+calls+(dropin or ''))
        self.assertNotIn('export_moodle_materials',calls)

    def test_failure_rolls_back_dropin_release_without_database_restore(self):
        for failure in ('restart','tools','active','drift','binding_drift'):
            with self.subTest(failure=failure):
                run,calls,current,dropin,kept=self.drive(fail=failure)
                self.assertNotEqual(run.returncode,0);self.assertIn('ROLLBACK',run.stdout)
                self.assertEqual(current,'3529b0a85411-wire-moodle');self.assertIsNone(dropin)
                self.assertTrue(all(kept[1:]));self.assertTrue(self.binding_receipt['database_kept'])
                self.assertTrue(self.binding_receipt['metadata_kept'])
                self.assertIn('binding_action patch',calls);self.assertIn('binding_action restore',calls)
                self.assertTrue(self.binding_receipt['p34_kept'])

    def test_binding_patch_preserves_entire_binding_atomically_with_exact_backup(self):
        run,calls,_,dropin,_=self.drive()
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        r=self.binding_receipt;expected=json.loads(r['before'])
        self.assertTrue(json.loads(r['after'])==expected,'existing delivery binding must stay unchanged')
        self.assertTrue(r['metadata_kept']);self.assertTrue(r['replaced']);self.assertTrue(r['p34_kept'])
        self.assertTrue(r['backups']==[r['before']],'backup must retain original runtime bytes')
        self.assertFalse(r['temp_files'])
        self.assertIn('/etc/assisthub-core/lark.env',dropin)
        for value in ('synthetic-main-private-chat','synthetic-school-chat'):
            self.assertNotIn(value,run.stdout+run.stderr+calls)

    def test_mismatched_binding_aborts_before_any_write_without_printing_ids(self):
        run,calls,current,dropin,kept=self.drive(status_chat='synthetic-other-private-chat',initialized=False)
        self.assertNotEqual(run.returncode,0)
        self.assertNotIn('systemctl stop',calls);self.assertNotIn('install ',calls)
        self.assertIsNone(dropin);self.assertEqual(current,'3529b0a85411-wire-moodle')
        self.assertTrue(all(kept[1:]));self.assertTrue(self.binding_receipt['p34_kept'])
        self.assertFalse(self.binding_receipt['backups'])
        self.assertEqual(self.binding_receipt['releases'],['3529b0a85411-wire-moodle'])
        self.assertFalse(self.binding_receipt['replaced'])
        for value in ('synthetic-main-private-chat','synthetic-other-private-chat','synthetic-school-chat'):
            self.assertNotIn(value,run.stdout+run.stderr+calls)

    def test_missing_empty_or_duplicate_chat_binding_aborts_without_changes(self):
        for p34_chat,status_chat in ((None,'synthetic-main-private-chat'),('', 'synthetic-main-private-chat'),
                ('synthetic-main-private-chat',None),('synthetic-main-private-chat',''),
                ('synthetic-main-private-chat\nDEFAULT_CHAT_ID=synthetic-duplicate','synthetic-main-private-chat')):
            with self.subTest():
                run,calls,_,_,kept=self.drive(p34_chat=p34_chat,status_chat=status_chat,initialized=False)
                self.assertNotEqual(run.returncode,0);self.assertNotIn('systemctl stop',calls)
                self.assertTrue(all(kept[1:]));self.assertFalse(self.binding_receipt['backups'])
                for value in ('synthetic-main-private-chat','synthetic-duplicate'):
                    self.assertNotIn(value,run.stdout+run.stderr+calls)

    def test_existing_candidate_is_not_deleted_or_overwritten_on_preflight_failure(self):
        run,calls,_,_,_=self.drive(fail='candidate-exists')
        self.assertNotEqual(run.returncode,0)
        self.assertNotIn('systemctl stop',calls)
        self.assertEqual(self.binding_receipt['candidate'],'synthetic-existing-candidate')

    def test_first_initialization_uses_matching_main_binding_in_service_preflight(self):
        run,calls,_,_,_=self.drive(initialized=False)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual(json.loads(self.binding_receipt['after'])['moodle_gateway']['delivery_binding'],
            {'chat_ref':'synthetic-main-private-chat'})
        self.assertLess(calls.index('binding_action patch'),calls.index('systemctl stop'))
        self.assertNotIn('synthetic-main-private-chat',run.stdout+run.stderr+calls)

    def test_existing_binding_ignores_mismatched_default_settings(self):
        run,calls,_,_,kept=self.drive(status_chat='synthetic-different-default')
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual(json.loads(self.binding_receipt['before']),json.loads(self.binding_receipt['after']))
        self.assertNotIn('synthetic-different-default',run.stdout+run.stderr+calls)

    def test_existing_dropin_restored_on_failure(self):
        run,_,current,dropin,_=self.drive(fail='tools',existing=True)
        self.assertNotEqual(run.returncode,0);self.assertIn('synthetic-existing',dropin)
        self.assertEqual(current,'3529b0a85411-wire-moodle')

    def test_missing_names_aborts_before_service_stop(self):
        run,calls,current,dropin,_=self.drive(names=False)
        self.assertNotEqual(run.returncode,0);self.assertNotIn('systemctl stop',calls)
        self.assertIsNone(dropin);self.assertEqual(current,'3529b0a85411-wire-moodle')
        self.assertNotIn('synthetic-app-secret',run.stdout+run.stderr)

    def test_service_preflight_and_schema_failure_do_not_stop(self):
        for failure in ('preflight','schema'):
            with self.subTest(failure=failure):
                run,calls,current,dropin,_=self.drive(fail=failure)
                self.assertNotEqual(run.returncode,0);self.assertNotIn('systemctl stop',calls)
                self.assertIsNone(dropin);self.assertEqual(current,'3529b0a85411-wire-moodle')

    def test_non_lark_process_rolls_back_without_secret_diagnostics(self):
        run,calls,current,dropin,_=self.drive(domain='feishu')
        self.assertNotEqual(run.returncode,0);self.assertEqual(current,'3529b0a85411-wire-moodle')
        self.assertIsNone(dropin);self.assertNotIn('synthetic-app-secret',run.stdout+run.stderr+calls)

    def test_explicit_rollback_removes_dropin_reloads_restarts_no_send(self):
        run,calls,current,dropin,kept=self.drive(mode='rollback',existing=True)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertIsNone(dropin);self.assertEqual(current,'3529b0a85411-wire-moodle')
        self.assertIn('systemctl daemon-reload',calls);self.assertIn('systemctl restart assisthub-core',calls)
        self.assertTrue(all(kept[1:]))
        self.assertTrue(self.binding_receipt['metadata_kept']);self.assertTrue(self.binding_receipt['replaced'])
        self.assertTrue(self.binding_receipt['backups']==[self.binding_receipt['before']])

    def test_explicit_rollback_requires_backup_before_changes(self):
        run,calls,_,dropin,kept=self.drive(mode='rollback',existing=True,rollback_source=False)
        self.assertNotEqual(run.returncode,0);self.assertNotIn('systemctl stop',calls)
        self.assertIn('synthetic-existing',dropin);self.assertTrue(all(kept[1:]))
        self.assertFalse(self.binding_receipt['backups'])

    def test_failed_explicit_rollback_restores_incoming_runtime_and_dropin(self):
        run,_,_,dropin,_=self.drive(mode='rollback',existing=True,fail='restart')
        self.assertNotEqual(run.returncode,0)
        self.assertTrue(self.binding_receipt['after']==self.binding_receipt['before'])
        self.assertIn('synthetic-existing',dropin);self.assertTrue(self.binding_receipt['metadata_kept'])

    def test_corrupted_runtime_after_switch_can_still_be_restored(self):
        run,calls,current,dropin,kept=self.drive(fail='runtime_corrupt')
        self.assertNotEqual(run.returncode,0)
        self.assertEqual(current,'3529b0a85411-wire-moodle');self.assertIsNone(dropin)
        self.assertTrue(all(kept[1:]));self.assertTrue(self.binding_receipt['metadata_kept'])
        self.assertIn('binding_action restore',calls)
        self.assertFalse(self.binding_receipt['temp_files'])

    def test_atomic_replace_failure_keeps_original_and_restores_service(self):
        run,calls,current,dropin,kept=self.drive(fail='runtime_replace')
        self.assertNotEqual(run.returncode,0)
        self.assertEqual(current,'3529b0a85411-wire-moodle');self.assertIsNone(dropin)
        self.assertTrue(all(kept[1:]));self.assertTrue(self.binding_receipt['metadata_kept'])
        self.assertNotIn('systemctl stop',calls)
        self.assertFalse(self.binding_receipt['temp_files'])
        for value in ('synthetic-main-private-chat','synthetic-school-chat'):
            self.assertNotIn(value,run.stdout+run.stderr+calls)

    def test_script_never_invokes_send_or_changes_credentials_or_isolation(self):
        source=SCRIPT.read_text()
        for forbidden in ('send_document(', 'upload_file(', '.publish(', "tool('export_moodle_materials'",'usermod','chgrp','verify_core'):
            self.assertNotIn(forbidden,source)
        self.assertIn('publisher_status',source)
        self.assertIn('check_schema',source);self.assertIn('snapshot',source)
        self.assertNotIn('assisthub-school.service',source)
