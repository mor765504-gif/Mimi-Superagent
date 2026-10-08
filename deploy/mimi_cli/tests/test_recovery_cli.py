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
        temporary = tempfile.TemporaryDirectory(prefix='recovery-cli-')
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

    def run_python(self, args, *, installed=True, source=None):
        env = dict(self.env, MIMI_TEST_ROOT=str(self.root))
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


if __name__ == '__main__':
    unittest.main()
