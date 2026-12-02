"""Portable synthetic installed CLI probes; offline Core scope, no activation."""
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from deploy.mimi_cli.config import safe_path

REPO = Path(__file__).resolve().parents[3]


class RecoveryCLITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='lr-', dir=os.environ.get('MIMI_TEST_TMP'))
        self.addCleanup(temporary.cleanup)
        self.base = safe_path(temporary.name)
        self.root, self.snapshot, self.target, self.home = (
            self.base/name for name in ('installed', 'snapshot', 'restored', 'home'))
        self.home.mkdir(mode=0o700)
        supplied = os.environ.get('MIMI_TEST_ARTIFACTS')
        self.logs = Path(supplied)/self._testMethodName/self.base.name if supplied else self.base/'logs'
        self.assertTrue(self.logs.is_absolute())
        self.logs.mkdir(parents=True, exist_ok=True)
        self.env = dict(PATH='/usr/bin:/bin', HOME=str(self.home), HERMES_HOME=str(self.home),
            TMPDIR=str(self.base), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
            HERMES_ENABLE_PROJECT_PLUGINS='0')
        desired = json.loads((REPO/'deploy/mimi.example.json').read_text())
        desired['model'].update(provider='synthetic', model='synthetic',
            credential_ref=dict(file=str(self.base/'absent-credential'), key='api_key'))
        self.config = self.base/'desired.json'
        self.config.write_text(json.dumps(desired))  # Original unsorted selector map.
        installed = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
            '--config', str(self.config)], installed=False)
        self.assertEqual(installed.returncode, 0, installed.stdout+installed.stderr)
        self.receipt = Path(json.loads(installed.stdout)['ownership_inventory'])
        seed = self.run_python(['-c', '''
import json, os
from pathlib import Path
from assisthub_core.store import Store
root = Path(os.environ['MIMI_TEST_ROOT'])
store = Store(root/'data/core.sqlite3', root/'data/blobs')
try:
    sha = store.put_blob(b'synthetic CLI retained blob', 'text/plain')['sha256']
    store.conn.execute('CREATE TABLE recovery_cli_probe(value TEXT)')
    store.conn.execute("INSERT INTO recovery_cli_probe VALUES ('retained CLI row')")
finally:
    store.close()
print(json.dumps(dict(sha256=sha)))
'''])
        self.assertEqual(seed.returncode, 0, seed.stdout+seed.stderr)
        self.sha = json.loads(seed.stdout)['sha256']

    def run_python(self, args, *, installed=True, source=None, extra_env=None):
        env = dict(self.env, MIMI_TEST_ROOT=str(self.root))
        env.update(extra_env or {})
        distribution = REPO if source is None else source
        env['PYTHONPATH'] = os.pathsep.join((str(self.root/'app/core'), str(self.root/'app'))) if installed else (
            os.pathsep.join((str(distribution/'core'), str(distribution))))
        command = [sys.executable, *args]
        result = subprocess.run(command, cwd=self.home, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=40)
        (self.logs/(str(len(list(self.logs.iterdir())))+'.log')).write_text(
            'command='+json.dumps(command)+'\nPYTHONPATH='+env['PYTHONPATH']+'\n'+
            result.stdout+result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def cli(self, command, *args):
        return self.run_python(['-m', 'deploy.mimi_cli', command, *map(str, args)])

    def test_installed_full_offline_restore_is_unavailable_without_target_or_source_effects(self):
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        result = self.cli('restore', '--full', '--offline', '--snapshot', self.snapshot,
                          '--target', self.target)
        self.assertEqual(result.returncode, 1, result.stdout+result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report, dict(state='blocked', scope='full', reason='offline_restore_unavailable',
            full_ready=False, runtime_activated=False, activation_status='blocked'))
        self.assertFalse(self.target.exists())
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def backup(self):
        return self.cli('backup', '--core-only', '--root', self.root, '--destination', self.snapshot)

    def restore(self, target=None):
        return self.cli('restore', '--core-only', '--offline', '--snapshot', self.snapshot,
                        '--target', target or self.target)

    def files(self, path):
        return {str(p.relative_to(path)):p.read_bytes() for p in path.rglob('*') if p.is_file()}

    def assert_success(self, result, state):
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], state)
        for key, value in dict(scope='core_only', full_ready=False, runtime_activated=False,
                               activation_status='blocked').items():
            self.assertIs(report[key], value) if isinstance(value, bool) else self.assertEqual(report[key], value)
        return report

    def test_actual_installed_origins_backup_verify_restore_readback(self):
        origins = self.run_python(['-c', '''
import importlib, json, os
from pathlib import Path
root = Path(os.environ['MIMI_TEST_ROOT'])
names = ('deploy.mimi_cli.__main__', 'deploy.mimi_cli.recovery', 'deploy.mimi_cli.capabilities',
         'deploy.mimi_cli.install', 'assisthub_core.backup')
origins = {name: str(Path(importlib.import_module(name).__file__).resolve()) for name in names}
for name, origin in origins.items():
    expected = root/'app/core' if name.startswith('assisthub_core') else root/'app'
    assert Path(origin).is_relative_to(expected), origins
print(json.dumps(origins, sort_keys=True))
'''])
        self.assertEqual(origins.returncode, 0, origins.stdout+origins.stderr)
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        self.assert_success(self.backup(), 'backed_up_core')
        verified = self.run_python(['-c', '''
import json, os
from pathlib import Path
from deploy.mimi_cli.recovery import verify_core_snapshot
report = verify_core_snapshot(Path(os.environ['MIMI_TEST_ROOT']).parent/'snapshot')
print(json.dumps(report, sort_keys=True))
raise SystemExit(0 if report['state']=='verified_core_snapshot' else 1)
'''])
        self.assert_success(verified, 'verified_core_snapshot')
        snapshot = self.files(self.snapshot)
        self.assert_success(self.restore(), 'restored_offline_core')
        with sqlite3.connect((self.target/'data/core.sqlite3').as_uri()+'?mode=ro&immutable=1', uri=True) as db:
            self.assertEqual(db.execute('SELECT value FROM recovery_cli_probe').fetchall(), [('retained CLI row',)])
        self.assertEqual((self.target/'data/blobs'/self.sha).read_bytes(), b'synthetic CLI retained blob')
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(self.files(self.snapshot), snapshot)
        self.assertEqual(set(p.name for p in self.target.iterdir()), {'data'})
        self.assertEqual(list(self.home.iterdir()), [])

    def test_installed_cli_backup_and_restore_below_literal_uri_characters(self):
        parent = self.base/'archive#%2F?mode=rw'
        parent.mkdir(mode=0o700)
        self.snapshot, self.target = parent/'snapshot', parent/'restore'
        before = self.files(self.root)
        backed_up = self.assert_success(self.backup(), 'backed_up_core')
        self.assertEqual(backed_up['snapshot'], str(self.snapshot))
        snapshot = self.files(self.snapshot)
        restored = self.assert_success(self.restore(), 'restored_offline_core')
        self.assertEqual(restored['target'], str(self.target))
        self.assertEqual(restored['row_counts']['recovery_cli_probe'], 1)
        self.assertEqual((self.target/'data/blobs'/self.sha).read_bytes(), b'synthetic CLI retained blob')
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.files(self.snapshot), snapshot)
        self.assertEqual(set(parent.iterdir()), {self.snapshot, self.target})

    def test_missing_scope_and_offline_flags_refuse_before_mutation(self):
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        cases = (
            ('backup', ('--root', self.root, '--destination', self.snapshot), '--core-only'),
            ('restore', ('--offline', '--snapshot', self.snapshot, '--target', self.target), '--core-only'),
            ('restore', ('--core-only', '--snapshot', self.snapshot, '--target', self.target), '--offline'),
        )
        for command, args, missing in cases:
            with self.subTest(command=command, missing=missing):
                result = self.cli(command, *args)
                self.assertEqual(result.returncode, 2, result.stdout+result.stderr)
                self.assertIn(missing, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertFalse(self.snapshot.exists()); self.assertFalse(self.target.exists())
                self.assertEqual(self.files(self.root), before)
                self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_corrupt_source_blob_and_newer_schema_backup_nonzero_unchanged(self):
        blob = self.root/'data/blobs'/self.sha
        original = blob.read_bytes(); blob.write_bytes(b'corrupt fixture')
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        result = self.backup()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['state'], 'failed')
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.files(self.root), before)
        blob.write_bytes(original)
        with sqlite3.connect(self.root/'data/core.sqlite3') as db:
            db.execute("UPDATE schema_meta SET value=CAST(value AS INTEGER)+1 WHERE key='schema_version'")
        db.close()  # Context commits; explicit close ends the fixture writer/WAL.
        before = self.files(self.root)
        result = self.backup()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['reason'], 'core_schema_incompatible')
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_corrupt_snapshot_and_newer_schema_verify_before_target_creation(self):
        self.assert_success(self.backup(), 'backed_up_core')
        blob = self.snapshot/'blobs'/self.sha
        original = blob.read_bytes(); blob.write_bytes(b'corrupt snapshot fixture')
        before = self.files(self.snapshot)
        result = self.restore()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['reason'], 'core_snapshot_blob_hash_mismatch')
        self.assertFalse(self.target.exists()); self.assertEqual(self.files(self.snapshot), before)
        blob.write_bytes(original)
        with sqlite3.connect(self.snapshot/'core.db') as db:
            db.execute("UPDATE schema_meta SET value=CAST(value AS INTEGER)+1 WHERE key='schema_version'")
        db.close()
        before = self.files(self.snapshot)
        result = self.restore()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['reason'], 'core_schema_incompatible')
        self.assertFalse(self.target.exists()); self.assertEqual(self.files(self.snapshot), before)

    def test_existing_target_and_installed_root_protected(self):
        self.assert_success(self.backup(), 'backed_up_core')
        self.target.mkdir(mode=0o700); (self.target/'user-data').write_bytes(b'keep')
        source, snapshot, receipt = self.files(self.root), self.files(self.snapshot), self.receipt.read_bytes()
        for target in (self.target, self.root):
            result = self.restore(target)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(json.loads(result.stdout)['state'], 'failed')
            self.assertEqual((self.target/'user-data').read_bytes(), b'keep')
            self.assertEqual(self.files(self.root), source)
            self.assertEqual(self.files(self.snapshot), snapshot)
            self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_actual_install_and_core_fences_refuse_concurrent_cli(self):
        before = self.files(self.root)
        for path in (self.root/'.install.lock', self.root/'data/core.sqlite3.lock'):
            with path.open('r+b') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = self.backup()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(json.loads(result.stdout)['reason'], 'runtime_or_install_writer_active')
                self.assertFalse(self.snapshot.exists())
                self.assertEqual(self.files(self.root), before)

    def test_installed_route_delegates_same_actual_held_fence(self):
        observed = self.run_python(['-c', '''
import json, os, subprocess, sys
from pathlib import Path
from unittest.mock import patch
from deploy.mimi_cli import __main__ as cli, recovery
from deploy.mimi_cli.install import _check_fence
root = Path(os.environ['MIMI_TEST_ROOT'])
destination = root.parent/'snapshot'
actual = recovery.backup_core
seen = []
def delegate(selected_root, selected_destination, *, fence):
    _check_fence(fence, selected_root)
    assert fence.root == root and fence.active and fence.owner_pid == os.getpid()
    assert os.fstat(fence.descriptor).st_ino == (root/'.install.lock').stat().st_ino
    contender = subprocess.run([sys.executable, '-m', 'deploy.mimi_cli', 'backup', '--core-only',
        '--root', str(root), '--destination', str(root.parent/'contender')],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    assert contender.returncode != 0
    assert json.loads(contender.stdout)['reason']=='runtime_or_install_writer_active'
    seen.append(fence)
    return actual(selected_root, selected_destination, fence=fence)
with patch.object(recovery, 'backup_core', side_effect=delegate):
    code = cli.main(['backup', '--core-only', '--root', str(root), '--destination', str(destination)])
assert code == 0 and len(seen)==1 and not seen[0].active
try:
    os.fstat(seen[0].descriptor)
except OSError:
    pass
else:
    raise AssertionError('fence descriptor not closed')
print(json.dumps(dict(probe='installed_route_fence_instrumentation', actual_exit_code=code)))
'''])
        self.assertEqual(observed.returncode, 0, observed.stdout+observed.stderr)
        self.assertTrue(self.snapshot.is_dir())

    def test_scoped_exit_rejects_false_readiness_and_false_success_records(self):
        # Synthetic route fault controls only; actual positives use unpatched APIs.
        controls = self.run_python(['-c', '''
import contextlib, io, json, os
from pathlib import Path
from unittest.mock import patch
from deploy.mimi_cli import __main__ as cli, recovery
root = Path(os.environ['MIMI_TEST_ROOT'])
base = dict(scope='core_only', full_ready=False, runtime_activated=False, activation_status='blocked')
codes = []
for command, function, good in (('backup', 'backup_core', 'backed_up_core'),
                                ('restore', 'restore_core_isolated', 'restored_offline_core')):
    args = ['backup', '--core-only', '--root', str(root), '--destination', str(root.parent/'fault')] if command=='backup' else [
        'restore', '--core-only', '--offline', '--snapshot', str(root.parent/'fault'), '--target', str(root.parent/'target')]
    for change in ({'state':'failed'}, {'state':'blocked'}, {'state':'healthy'}, {'state':'prepared'},
                   {'full_ready':True}, {'runtime_activated':True}, {'scope':'full'}, {'activation_status':'ready'}):
        report = dict(base, state=good); report.update(change)
        with patch.object(recovery, function, return_value=report), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(args)
        assert code != 0, (command, change)
        codes.append(code)
print(json.dumps(dict(probe='synthetic_scoped_exit_fault_controls', controls=len(codes), codes=codes)))
'''])
        self.assertEqual(controls.returncode, 0, controls.stdout+controls.stderr)
        self.assertEqual(json.loads(controls.stdout)['controls'], 16)
        self.assertFalse((self.base/'fault').exists())

    def test_finite_owned_payload_self_reinstall_and_missing_module_refusal(self):
        inventory = json.loads(self.receipt.read_text())
        for name in ('recovery.py', 'capabilities.py'):
            self.assertIn('app/deploy/mimi_cli/'+name, inventory['files'])
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        again = self.cli('install', '--root', self.root, '--config', self.config)
        self.assertEqual(again.returncode, 0, again.stdout+again.stderr)
        self.assertEqual(json.loads(again.stdout)['changed_paths'], [])
        self.assertEqual(self.files(self.root), before); self.assertEqual(self.receipt.read_bytes(), receipt)
        (self.root/'app/deploy/mimi_cli/capabilities.py').unlink()
        before = self.files(self.root)
        result = self.cli('install', '--root', self.root, '--config', self.config)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('payload_source_missing', result.stdout+result.stderr)
        self.assertEqual(self.files(self.root), before); self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_explicit_legacy_incompatible_priority_backup_refuses_without_blessing(self):
        supplied = os.environ.get('MIMI_TEST_LEGACY_SOURCE')
        if not supplied:
            self.skipTest('optional legacy route integration requires explicit 12558 source fixture')
        legacy = Path(supplied)
        self.assertTrue(legacy.is_absolute() and (legacy/'deploy/mimi_cli/config.py').is_file())
        desired = json.loads(self.config.read_text())
        desired['memory']['bindings'] = {
            'a-later': dict(scope='shared:preferences', read=True, write=False),
            'Z-priority': dict(scope='work:synthetic', read=True, write=True),
        }
        config = self.base/'legacy.json'; config.write_text(json.dumps(desired))
        root = self.base/'legacy'
        installed = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(root),
            '--config', str(config)], installed=False, source=legacy)
        self.assertEqual(installed.returncode, 0, installed.stdout+installed.stderr)
        receipt = Path(json.loads(installed.stdout)['ownership_inventory'])
        before, receipt_bytes = self.files(root), receipt.read_bytes()
        result = self.cli('backup', '--core-only', '--root', root, '--destination', self.base/'legacy-snapshot')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['reason'], 'install_inventory_projection_mismatch')
        self.assertFalse((self.base/'legacy-snapshot').exists())
        self.assertEqual(self.files(root), before); self.assertEqual(receipt.read_bytes(), receipt_bytes)



    def lark_source(self):
        from adapters.lark_status.state import StateStore,empty_state
        state=empty_state();state.update(current={'message_id':'om_unknown'},
            pending_notification={'uuid':'old_notification','card':{'body':'old'},'as_of':'old'},
            briefs={'2026-09-23':{'date':'2026-09-23','outcome':'unknown','card':{'original':True},
                'revision':'old','chat_id':'oc_chat','uuid':'old_uuid',
                'first_attempt_at':'2026-09-23T00:00:00+00:00','retry_deadline':'2026-09-23T01:00:00+00:00'}})
        path=self.root/'lark/state.json';store=StateStore(path)
        with store.locked():store.save(state)
        return path,state

    def combined_backup(self,path):
        return self.cli('backup','--core-lark','--root',self.root,'--destination',self.snapshot,
                        '--lark-state',path,'--lark-chat-id','oc_chat')

    def test_installed_combined_cli_real_socket_new_daily_guard_and_owned_lifecycle(self):
        import hashlib
        from deploy.mimi_cli.payload import LARK_STATUS_FILES,STUDENT_FILES
        # Preserve B07/B11 Student additions and main's WeCom Lark payload.
        self.assertEqual(len(STUDENT_FILES),178);self.assertEqual(len(LARK_STATUS_FILES),9)
        self.assertIn('adapters/lark_status/wecom_markdown.py',LARK_STATUS_FILES)
        inventory=json.loads(self.receipt.read_text())
        for name in LARK_STATUS_FILES:
            actual=(self.root/'app'/name).read_bytes()
            self.assertEqual(actual,(REPO/name).read_bytes())
            self.assertEqual(inventory['files']['app/'+name]['revision'],hashlib.sha256(actual).hexdigest())
        state_path,original=self.lark_source();receipt=self.receipt.read_bytes()
        result=self.combined_backup(state_path)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(json.loads(result.stdout)['state'],'backed_up_core_lark')
        restore=self.cli('restore','--core-lark','--offline','--snapshot',self.snapshot,'--target',self.target)
        self.assertEqual(restore.returncode,0,restore.stdout+restore.stderr)
        report=json.loads(restore.stdout)
        self.assertEqual(report['state'],'restored_offline_core_lark');self.assertFalse(report['runtime_activated'])
        self.assertFalse(report['full_ready']);self.assertEqual(report['activation_status'],'blocked')
        self.assertEqual((self.target/'data/blobs'/self.sha).read_bytes(),b'synthetic CLI retained blob')
        with sqlite3.connect((self.target/'data/core.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True) as db:
            self.assertEqual(db.execute('SELECT value FROM recovery_cli_probe').fetchall(),[('retained CLI row',)])
        credential=self.base/'fresh-credential.json'
        credential.write_text(json.dumps(dict(app_id='synthetic-app',app_secret='synthetic-secret')));credential.chmod(0o600)
        host=self.base/'fresh-current-host.json'
        host_value=dict(version=1,enabled=True,owner_ref='synthetic-owner',chat_id='oc_chat',
            state_path=str(self.target/'lark/state.json'),domain='lark',credential_file=str(credential))
        host.write_text(json.dumps(host_value));host.chmod(0o600)
        bad=dict(host_value,owner_ref='foreign');host.write_text(json.dumps(bad))
        authorize=['--core-lark','--authorize-new-brief','--target',self.target,'--host-config',host]
        refused=self.cli('restore',*authorize);self.assertNotEqual(refused.returncode,0,refused.stdout)
        host.write_text(json.dumps(host_value));host.chmod(0o600)
        accepted=self.cli('restore',*authorize)
        self.assertEqual(accepted.returncode,0,accepted.stdout+accepted.stderr)
        self.assertEqual(json.loads(accepted.stdout)['authorized_scope'],'new_daily_brief_only')
        # Installed real Core main child -> real IPC -> installed Lark main with
        # real LarkClient, synthetic HTTP transport and declared synthetic clock.
        child=self.run_python(['-c',r"""
import importlib,json,os,subprocess,sys,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from assisthub_core.core_protocol import CoreClient,CoreError
from adapters.lark_status import cli,brief
from adapters.lark_status.lark import LarkClient
from adapters.lark_status.state import StateStore
root=Path(os.environ['MIMI_TEST_ROOT']);target=root.parent/'restored'
origins={n:importlib.import_module(n).__file__ for n in ('adapters.lark_status.cli','adapters.lark_status.state',
 'adapters.lark_status.lark','assisthub_core.server','deploy.mimi_cli.recovery')}
assert all(Path(p).is_relative_to(root/'app') for p in origins.values())
env=dict(os.environ,ASSISTHUB_DB_PATH=str(target/'data/core.sqlite3'),ASSISTHUB_BLOB_DIR=str(target/'data/blobs'),
 ASSISTHUB_CORE_SOCKET='c.sock',ASSISTHUB_CORE_HOST_SOCKET='h.sock')
# Short cwd-relative IPC names avoid platform sockaddr path limits without shared fixtures.
startup=r'''
import json,os
from assisthub_core.server import main
from assisthub_core.tools.authority import HostIdentity
def setup(core):
 identity=HostIdentity(core.tool_owner_ref,'synthetic-recovery','synthetic-account',core.tool_scope,1)
 capabilities={('summary','get_brief'),('assistant','get_tasks')}
 reference=core.tool_authority.register(current=lambda:identity,
  permits=lambda candidate,domain,operation:candidate==identity and (domain,operation) in capabilities)
 with os.fdopen(os.open('invocation.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as binding:
  json.dump(dict(reference=reference),binding)
main(trusted_host_setup=setup)
'''
server=subprocess.Popen([sys.executable,'-B','-c',startup],env=env,stdin=subprocess.DEVNULL,
 stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
requests=[]
def http(method,url,headers,body,timeout_s):
 if '/auth/' in url:return 200,json.dumps(dict(code=0,tenant_access_token='synthetic-token',expire=3600)).encode()
 requests.append(json.loads(body));return 200,json.dumps(dict(code=0,data=dict(message_id='om_new'))).encode()
lark=LarkClient('synthetic-app','synthetic-secret',http=http)
store=StateStore(target/'lark/state.json');before=store.load()
local=datetime.now(timezone.utc).astimezone(brief.LOCAL_TZ)
new_now=(local+timedelta(days=1)).replace(hour=8,minute=0,second=0,microsecond=0)
class Clock(datetime):
 @classmethod
 def now(cls,tz=None):return cls.fromtimestamp(new_now.timestamp(),tz) if tz else cls.fromtimestamp(new_now.timestamp())
try:
 deadline=time.monotonic()+10
 client=CoreClient('c.sock')
 while time.monotonic()<deadline:
  try:client.ping();break
  except Exception:
   if server.poll() is not None:raise AssertionError('owned Core main failed startup')
   time.sleep(.02)
 else:raise AssertionError('owned Core main startup timeout')
 # A live socket alone grants no tools. Exercise the real authority denial,
 # then carry only the reference registered by the trusted startup callback.
 try:client.tool('get_brief')
 except CoreError as error:assert 'current_host_authority_required' in str(error),error
 else:raise AssertionError('unbound recovered Core tool accepted')
 binding=json.loads(Path('invocation.json').read_text())['reference']
 bound=CoreClient('c.sock',binding_ref=binding)
 response=bound.tool('get_brief')
 assert response['status']!='unavailable',response
 settings=dict(ASSISTHUB_CORE_SOCKET='c.sock',ASSISTHUB_LARK_STATUS_STATE=str(store.path),ASSISTHUB_LARK_STATUS_CHAT_ID='oc_chat')
 with patch.object(cli,'datetime',Clock):
  assert cli.main(['--send'],env=settings,lark=lark,binding_ref=binding)==1
  assert requests==[]
  assert cli.main(['--brief','--send'],env=settings,lark=lark,binding_ref=binding)==0
 assert len(requests)==1
 after=store.load()
 for key in ('current','pending_notification'):assert after[key]==before[key]
 for key,record in before['briefs'].items():assert after['briefs'][key]==record
 assert after['briefs'][new_now.date().isoformat()]['outcome']=='ok'
 print('INSTALLED_ORIGINS '+json.dumps(origins))
 print('SYNTHETIC_NEW_DAILY_EFFECTS '+str(len(requests)))
finally:
 server.terminate()
 try:out,err=server.communicate(timeout=10)
 except subprocess.TimeoutExpired:
  server.kill();out,err=server.communicate(timeout=5)
 print('OWNED_CORE_EXIT '+str(server.returncode));print(out);print(err)
 assert server.returncode==0
"""])
        self.assertEqual(child.returncode,0,child.stdout+child.stderr)
        self.assertIn('INSTALLED_ORIGINS',child.stdout);self.assertIn('OWNED_CORE_EXIT 0',child.stdout)
        self.assertEqual(self.receipt.read_bytes(),receipt)
        keep=self.root/'app/adapters/lark_status/user-extension.py';keep.write_bytes(b'unowned extension')
        unowned=self.root/'data/user';unowned.write_bytes(b'keep user data')
        deps=self.root/'app/attendance/moodle/node_modules/unowned';deps.parent.mkdir(parents=True);deps.write_bytes(b'host deps')
        preflight=self.run_python(['-c',"from pathlib import Path;import os;from deploy.mimi_cli.uninstall import _inventory,_prepare,_verify_install_projections;r=Path(os.environ['MIMI_TEST_ROOT']);i,_,_=_inventory(r,r.with_name(r.name+'.ownership.json'));_verify_install_projections(r,i);assert _prepare(r,i)"])
        self.assertEqual(preflight.returncode,0,preflight.stdout+preflight.stderr)
        removal=self.cli('uninstall','--root',self.root,'--inventory',self.receipt)
        self.assertEqual(removal.returncode,0,removal.stdout+removal.stderr)
        self.assertEqual(keep.read_bytes(),b'unowned extension');self.assertEqual(unowned.read_bytes(),b'keep user data')
        self.assertEqual(deps.read_bytes(),b'host deps');self.assertEqual(self.receipt.read_bytes(),receipt)
        for name in LARK_STATUS_FILES:self.assertFalse((self.root/'app'/name).exists())

    def test_combined_cli_missing_flags_corruption_guard_and_contention_nonzero(self):
        path,_=self.lark_source()
        before=self.files(self.root)
        missing=self.cli('backup','--core-lark','--root',self.root,'--destination',self.snapshot)
        self.assertEqual(missing.returncode,2);self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.files(self.root),before)
        for lockpath in (self.root/'.install.lock',Path(str(path)+'.lock'),self.root/'data/core.sqlite3.lock'):
            with lockpath.open('a+b') as handle:
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                refused=self.combined_backup(path)
                self.assertNotEqual(refused.returncode,0,refused.stdout);self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.combined_backup(path).returncode,0)
        restored=self.cli('restore','--core-lark','--offline','--snapshot',self.snapshot,'--target',self.target)
        self.assertEqual(restored.returncode,0,restored.stdout+restored.stderr)
        guard=self.target/'recovery-restore.json';raw=guard.read_bytes()
        state=(self.target/'lark/state.json').read_bytes()
        for edit in ('missing','corrupt'):
            if edit=='missing':guard.unlink()
            else:guard.write_text('{}')
            refused=self.run_python(['-m','adapters.lark_status','--brief','--send'],extra_env=dict(
                ASSISTHUB_CORE_SOCKET='absent.sock',ASSISTHUB_LARK_STATUS_STATE=str(self.target/'lark/state.json'),
                ASSISTHUB_LARK_STATUS_CHAT_ID='oc_chat'))
            self.assertEqual(refused.returncode,2,refused.stdout+refused.stderr)
            self.assertIn('recovery guard or current authority unavailable',refused.stderr)
            self.assertEqual((self.target/'lark/state.json').read_bytes(),state)
            guard.write_bytes(raw);guard.chmod(0o600)
        (self.snapshot/'lark-state.json').write_text('{}')
        bad_target=self.base/'bad-target'
        result=self.cli('restore','--core-lark','--offline','--snapshot',self.snapshot,'--target',bad_target)
        self.assertNotEqual(result.returncode,0,result.stdout);self.assertFalse(bad_target.exists())


    def test_installed_lark_owned_edit_and_missing_self_source_refuse_without_receipt_blessing(self):
        path,_=self.lark_source()
        receipt=self.receipt.read_bytes()
        original=(self.root/'app/adapters/lark_status/state.py').read_bytes()
        unchanged=self.cli('install','--root',self.root,'--config',self.config)
        self.assertEqual(unchanged.returncode,0,unchanged.stdout+unchanged.stderr)
        self.assertEqual(json.loads(unchanged.stdout)['changed_paths'],[])
        self.assertEqual(self.receipt.read_bytes(),receipt)
        owned=self.root/'app/adapters/lark_status/state.py'
        owned.write_bytes(original+b'\n# modified installed source\n')
        changed=owned.read_bytes()
        for command,args in (('install',('--root',self.root,'--config',self.config)),
                ('backup',('--core-lark','--root',self.root,'--destination',self.snapshot,
                           '--lark-state',path,'--lark-chat-id','oc_chat')),
                ('uninstall',('--root',self.root,'--inventory',self.receipt))):
            with self.subTest(command=command):
                refused=self.cli(command,*args)
                self.assertNotEqual(refused.returncode,0,refused.stdout)
                self.assertEqual(owned.read_bytes(),changed);self.assertEqual(self.receipt.read_bytes(),receipt)
                self.assertFalse(self.snapshot.exists())
        owned.unlink()
        refused=self.cli('install','--root',self.root,'--config',self.config)
        self.assertNotEqual(refused.returncode,0,refused.stdout)
        self.assertFalse(owned.exists());self.assertEqual(self.receipt.read_bytes(),receipt)


if __name__ == '__main__':
    unittest.main()
