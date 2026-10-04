"""Real shell flow, rebased fixture paths and fake services/container/socket only."""
import json
import os
from pathlib import Path
import subprocess
import tarfile
import io
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
SCRIPTS=ROOT/'deploy/gha'
FAKES=r'''
id() { echo 0; }
getent() { echo 'assisthub-core:x:1002:1002::/nonexistent:/bin/false'; }
systemctl() {
  echo "systemctl $*" >> "$CALLS"
  if [[ "$*" == restart* && "$FAIL_AT" == restart && ! -e "$ONCE" ]]; then touch "$ONCE"; return 9; fi
  if [[ "$*" == show*User* ]]; then echo assisthub-core; fi
}
docker() {
  echo "docker $*" >> "$CALLS"
  if [[ "$1" == cp ]]; then mkdir -p "$3"; fi
  case "$*" in
    *'.Image'*) echo sha256:old;;
    *'com.docker.compose.project'*) echo moodle;;
    *'id -u'*) echo 1000;;
    *'verify-session'*) [[ "$FAIL_AT" != session-verify ]];;
  esac
}
runuser() {
  echo "runuser $*" >> "$CALLS"
  if [[ "$FAIL_AT" == service-preflight && ! -e "$ONCE" ]]; then touch "$ONCE"; return 9; fi
  if [[ "$*" == *'verify_core'* && "$FAIL_AT" == verify ]]; then return 9; fi
  if [[ "$*" == *'moodle-tools-preflight'* && "$FAIL_AT" == tools-preflight ]]; then return 9; fi
  if [[ "$*" == *'moodle-tools-verify'* && "$FAIL_AT" == tools-verify ]]; then return 9; fi
}
python3() {
  echo "python3 $*" >> "$CALLS"
  if [[ "$*" == *'patch_runtime'* ]]; then printf '{"wired":true}' > "$5"; fi
  if [[ "$*" == *'snapshot'* ]]; then cp "$4" "$5"; fi
  if [[ "$*" == *'verify_delivery_binding'* && "$*" != *'runtime.candidate.json'* && "$FAIL_AT" == binding-drift ]]; then return 9; fi
  if [[ "$*" == *'check_schema'* ]]; then [[ "$FAIL_AT" != schema ]]; fi
}
chown() { :; }
install() {
  local args=();while (( $# )); do case "$1" in -o|-g) shift 2;; *) args+=("$1");shift;; esac;done
  command install "${args[@]}"
}
sleep() { :; }
mv() {
  if [[ "$1" == -T ]]; then shift; "$REAL_PYTHON" -c 'import os,sys;os.replace(sys.argv[1],sys.argv[2])' "$@";
  else command mv "$@"; fi
}
'''


class DeployScripts(unittest.TestCase):
    def drive(self,stage,fail=''):
        script=(SCRIPTS/f'mimi-wire-moodle-{stage}.sh').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve()
            for d in ('opt/assisthub-lean/releases/old','opt/assisthub/attendance/releases/old/moodle',
                      'opt/assisthub-lean/closeout-venv/bin','root/backups','etc/systemd/system/assisthub-core.service.d','etc/assisthub-school','var/lib/assisthub-core/moodle-auth','payload'):
                (p/d).mkdir(parents=True)
            for base in ('opt/assisthub-lean','opt/assisthub/attendance'):
                (p/base/'current').symlink_to(p/base/'releases/old')
            runtime=p/'etc/assisthub-school/runtime.json';runtime.write_text('{"old":true}')
            (p/'var/lib/assisthub-core/core.db').write_text('synthetic-db')
            (p/'var/lib/assisthub-core/moodle-auth/session.json').write_text('{}')
            interpreter=p/'opt/assisthub-lean/closeout-venv/bin/python';interpreter.write_text('synthetic interpreter');interpreter.chmod(0o755)
            (p/'opt/assisthub/attendance/releases/old/moodle/compose.yaml').write_text('services: {}')
            # The archive contains public source only; execute production shell,
            # with commands faked, not source code copied to a test checkout.
            archive=p/'source.tgz'
            with tarfile.open(archive,'w:gz') as tgz:
                for name in ('adapters/moodle_gateway/session_relay.py','adapters/secretary_school/core_runtime.py',
                             'core/assisthub_core/server.py','attendance/moodle/compose.yaml',
                             'attendance/moodle/gateway/session_export.mjs','deploy/fixture','ops/fixture','sre/fixture'):
                    content=b'synthetic public source';item=tarfile.TarInfo(name);item.size=len(content);tgz.addfile(item,io.BytesIO(content))
            for path in ('/opt/assisthub-lean','/opt/assisthub/attendance','/opt/assisthub-moodle-wire','/root/runcaihub-backups',
                         '/etc/assisthub-school','/etc/systemd/system','/var/lib/assisthub-core','/var/lib/assisthub-moodle-wire'):
                script=script.replace(path,str(p/path.lstrip('/')))
            env=dict(os.environ,REAL_PYTHON=__import__('sys').executable,FAIL_AT=fail,ONCE=str(p/'once'),CALLS=str(p/'calls'),
                     SRC_REV='abcdef123456',SRC_TGZ=str(archive),MOODLE_GATEWAY_BASE_URL='https://moodle.example.test',
                     MOODLE_GATEWAY_ACCOUNT_REF='synthetic-account',MOODLE_GATEWAY_SITE_REF='synthetic-site')
            run=subprocess.run(['bash','-s'],input=FAKES+'\n'+script,text=True,env=env,capture_output=True,cwd=ROOT)
            calls=(p/'calls').read_text() if (p/'calls').exists() else ''
            base=p/('opt/assisthub-lean' if stage=='core' else 'opt/assisthub/attendance')
            return run,calls,(base/'current').resolve().name,runtime.read_text()

    def test_core_happy_path_and_permissions_before_stop(self):
        run,calls,current,config=self.drive('core');self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertIn('wire-moodle',current);self.assertIn('wired',config)
        self.assertLess(calls.index('runuser'),calls.index('systemctl stop'))
        self.assertEqual(calls.count('verify_delivery_binding'),2)
        self.assertGreater(calls.rindex('verify_delivery_binding'),calls.index('systemctl restart'))
        self.assertIn('verify_core',calls);self.assertNotIn('migrate',calls)
        self.assertLess(calls.index('moodle-tools-preflight'), calls.index('systemctl stop'))
        self.assertGreater(calls.index('moodle-tools-verify'), calls.index('systemctl restart'))

    def test_core_verify_and_restart_failure_restore_release_config(self):
        for failure in ('verify','restart','tools-verify','binding-drift'):
            with self.subTest(failure=failure):
                run,calls,current,config=self.drive('core',failure)
                self.assertNotEqual(run.returncode,0);self.assertEqual(current,'old');self.assertEqual(config,'{"old":true}')
                self.assertIn('ROLLBACK',run.stdout)

    def test_core_unreadable_candidate_does_not_stop_service(self):
        run,calls,current,config=self.drive('core','service-preflight')
        self.assertNotEqual(run.returncode,0);self.assertNotIn('systemctl stop',calls);self.assertEqual(current,'old')

    def test_missing_tools_preflight_does_not_stop_service(self):
        run,calls,current,config=self.drive('core','tools-preflight')
        self.assertNotEqual(run.returncode,0)
        self.assertNotIn('systemctl stop',calls)
        self.assertEqual(current,'old');self.assertEqual(config,'{"old":true}')

    def test_session_happy_and_failed_health_rollback(self):
        run,calls,current,_=self.drive('session');self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertIn('wire-moodle',current);self.assertIn('verify-session',calls)
        run,calls,current,_=self.drive('session','session-verify');self.assertNotEqual(run.returncode,0)
        self.assertEqual(current,'old');self.assertIn('ROLLBACK',run.stdout)


class SessionRelay(unittest.TestCase):
    def test_relay_atomic_owner_private_minimal_and_expiry(self):
        from adapters.moodle_gateway.session_relay import relay_session
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve();src=p/'source';dst=p/'dest';src.mkdir(mode=0o700);dst.mkdir(mode=0o700)
            state={'version':1,'origin':'https://moodle.example.test','userid':42,'sesskey':'synthetic-secret',
                   'cookies':[{'name':'MoodleSession','value':'synthetic-cookie','domain':'moodle.example.test','hostOnly':True,
                      'path':'/','secure':True,'httpOnly':True,'expires':-1}]}
            f=src/'session.json';f.write_text(json.dumps(state));f.chmod(0o600)
            target=dst/'session.json';target.write_text('old');old=target.stat().st_ino
            self.assertEqual(relay_session(f,target,source_uid=os.getuid(),target_uid=os.getuid(),target_gid=os.getgid(),base_url=state['origin']),'ok')
            self.assertEqual(json.loads(target.read_text()),state);self.assertEqual(target.stat().st_mode&0o777,0o600)
            self.assertNotEqual(target.stat().st_ino,old);self.assertEqual(target.stat().st_uid,os.getuid())
            os.utime(f,(1,1))
            self.assertEqual(relay_session(f,target,source_uid=os.getuid(),target_uid=os.getuid(),target_gid=os.getgid(),base_url=state['origin']),'login_required')
            self.assertFalse(target.exists())

    def test_relay_rejects_foreign_symlink_or_world_readable_without_secret_output(self):
        from adapters.moodle_gateway.session_relay import relay_session
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve();f=p/'source';f.write_text('synthetic-secret');f.chmod(0o644);target=p/'dest'
            import contextlib,io
            out=io.StringIO()
            with contextlib.redirect_stdout(out),contextlib.redirect_stderr(out):
                self.assertEqual(relay_session(f,target,source_uid=os.getuid(),target_uid=os.getuid(),target_gid=os.getgid(),base_url='https://moodle.example.test'),'unavailable')
            self.assertEqual(out.getvalue(),'');self.assertFalse(target.exists())


class VerifyCore(unittest.TestCase):
    def test_fake_core_socket_verification_checks_names_status_and_count_only(self):
        from adapters.moodle_gateway.deployment import verify_core
        fake=__import__('unittest.mock',fromlist=['Mock']).Mock()
        fake.ping.return_value={'schema_version':18}
        fake.tool.side_effect=[{'status':'ok','error':None,'coverage_gaps':[], 'data':{'catalog':[{'private':'DO_NOT_PRINT'}]}},
          {'status':'ok','data':{'sources':{'moodle':{'components':[{'component_id':'moodle-full-sync','color':'green','freshness_s':3}]}}}}]
        import contextlib,io
        out=io.StringIO()
        with patch('assisthub_core.core_protocol.CoreClient',return_value=fake),patch('assisthub_core.tools.mcp_server.handle_message',return_value={'result':{'tools':[{'name':n} for n in ('search_moodle','read_moodle','get_moodle_assignment_bundle','get_moodle_changes')]}}),contextlib.redirect_stdout(out):
            verify_core({'core':{'socket':'synthetic'},'moodle_gateway':{}},query='Synthetic')
        self.assertEqual(out.getvalue(),'status=ok count=1 gaps=0\n');self.assertNotIn('DO_NOT_PRINT',out.getvalue())
