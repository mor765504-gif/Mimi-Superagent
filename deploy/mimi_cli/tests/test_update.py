"""Real synthetic CLI backup/preparation; full switch awaits installer seams."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
ARTIFACTS = Path('/tmp/assisthub-qle-20261007/resume-20261008/E-update').resolve()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='u-', dir=ARTIFACTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base/'r'
        self.backup = self.base/'backup'
        self.home = self.base/'home'
        self.home.mkdir()
        self.config = self.base/'desired.json'
        self.receipt = self.base/'r.ownership.json'
        self.logs = ARTIFACTS/'traces'/self.base.name
        self.logs.mkdir(parents=True)
        self.env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
                        HOME=str(self.home), HERMES_HOME=str(self.home), TMPDIR=str(self.base),
                        HERMES_ENABLE_PROJECT_PLUGINS='0', PYTHONDONTWRITEBYTECODE='1',
                        PYTHONNOUSERSITE='1', PYTHONPATH=str(REPO))
        self.config.write_text(json.dumps(dict(version=1, profile='synthetic', timezone='UTC',
            model=dict(provider='synthetic', model='old-synthetic', credential_ref=dict(file=str(self.base/'absent'), key='api_key')),
            lark=dict(enabled=False), google_accounts=[],
            memory=dict(owner_ref='synthetic-owner', owner_user_id='synthetic-user', bindings={
                'opaque':dict(scope='work:synthetic', read=True, write=True)}), search_backend='disabled', packs=[])))
        result = self.cli('install')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        # Actual accepted Core initialization, synthetic database only.
        result = self.process([sys.executable, '-c',
            'from assisthub_core.store import Store; import sys; Store(sys.argv[1],sys.argv[2]).close()',
            str(self.root/'data/core.sqlite3'), str(self.root/'data/blobs')], installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.blob = b'synthetic reference blob'
        self.sha = hashlib.sha256(self.blob).hexdigest()
        (self.root/'data/blobs'/self.sha).write_bytes(self.blob)
        with self.db() as conn:
            conn.execute('INSERT INTO blobs VALUES (?,?,?,?)',
                         (self.sha, 'text/plain', len(self.blob), '2026-10-08T00:00:00Z'))
            conn.execute('CREATE TABLE update_probe (value TEXT)')
            conn.execute("INSERT INTO update_probe VALUES ('before')")
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'new-synthetic'
        self.config.write_text(json.dumps(config))

    def db(self):
        return sqlite3.connect(self.root/'data/core.sqlite3')

    def process(self, command, installed=False):
        env = dict(self.env)
        if installed:
            env['PYTHONPATH'] = os.pathsep.join((str(self.root/'app'), str(self.root/'app/core')))
        result = subprocess.run(command, cwd=self.home if installed else REPO, env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        (self.logs/(str(len(list(self.logs.iterdir())))+'.log')).write_text(
            'command='+json.dumps(command)+'\n'+result.stdout+result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def cli(self, operation='update', *args, installed=False):
        command = [sys.executable, '-m', 'deploy.mimi_cli', operation, '--root', str(self.root)]
        if operation in ('install', 'update'):
            command += ['--config', str(self.config)]
        if operation == 'update':
            command += ['--backup-dir', str(self.backup)]
        return self.process(command+list(args), installed)

    def owned_bytes(self):
        inventory = json.loads(self.receipt.read_text())
        return {name:(self.root/name).read_bytes() for name in inventory['files']}

    def test_actual_cli_verified_backup_blocked_before_switch(self):
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'blocked')
        self.assertEqual(report['phase'], 'switch')
        self.assertFalse(report['switched'])
        self.assertEqual(report['backup']['state'], 'verified')
        self.assertEqual((self.backup/'blobs'/self.sha).read_bytes(), self.blob)
        with sqlite3.connect(self.backup/'core.db') as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(), [('before',)])
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_actual_installed_cli_is_packaged_and_truthfully_blocked(self):
        self.assertTrue((self.root/'app/deploy/mimi_cli/update.py').is_file())
        result = self.cli(installed=True)
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['reason'], 'installer_update_transaction_hook_required')
        self.assertEqual(report['backup']['state'], 'verified')

    def test_actual_observation_missing_auth_and_runtime_not_healthy(self):
        report = json.loads(self.cli().stdout)
        self.assertEqual(report['observation']['state'], 'degraded')
        self.assertEqual(report['observation']['checks']['provider']['state'], 'missing')
        self.assertEqual(report['observation']['checks']['socket']['state'], 'missing')
        self.assertEqual(report['observation_scope'], 'unchanged_installed_runtime')

    def test_modified_owned_code_refuses_before_backup(self):
        path = self.root/'app/deploy/mimi_cli/status.py'
        path.write_bytes(path.read_bytes()+b'\n# edited\n')
        result = self.cli(installed=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['phase'], 'prepare')
        self.assertFalse(self.backup.exists())

    def test_missing_receipt_refuses_no_backup_or_target_change(self):
        self.receipt.unlink()
        original = (self.root/'config/desired.json').read_bytes()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.backup.exists())
        self.assertEqual((self.root/'config/desired.json').read_bytes(), original)

    def test_existing_or_internal_backup_destination_refuses(self):
        self.backup.mkdir()
        marker = self.backup/'marker'
        marker.write_bytes(b'keep')
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(marker.read_bytes(), b'keep')
        self.assertNotEqual(self.cli('update', '--backup-dir', str(self.root/'data/new-backup')).returncode, 0)
        self.assertFalse((self.root/'data/new-backup').exists())

    def test_symlink_database_blob_and_root_refuse(self):
        for path in (self.root/'data/core.sqlite3', self.root/'data/blobs'/self.sha):
            original = path.read_bytes()
            outside = self.base/'outside'
            outside.write_bytes(original)
            path.unlink()
            path.symlink_to(outside)
            result = self.cli()
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.backup.exists())
            self.assertEqual(outside.read_bytes(), original)
            path.unlink()
            path.write_bytes(original)
        alias = self.base/'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        self.assertNotEqual(self.cli('update', '--root', str(alias)).returncode, 0)

    def test_existing_install_and_core_writer_fences_refuse(self):
        for path in (self.root/'.install.lock', self.root/'data/core.sqlite3.lock'):
            with path.open('a+b') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertNotEqual(self.cli().returncode, 0)
                self.assertFalse(self.backup.exists())

    def test_missing_blob_backup_failure_no_success_receipt_or_switch(self):
        receipt, before = self.receipt.read_bytes(), self.owned_bytes()
        (self.root/'data/blobs'/self.sha).unlink()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['phase'], 'backup')
        self.assertEqual(report['state'], 'failed')
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(self.owned_bytes(), before)

    def test_invalid_blob_reference_never_escapes_backup_root(self):
        with self.db() as conn:
            conn.execute('UPDATE blobs SET sha256=?', ('../../outside',))
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.backup.exists())

    def test_older_schema_explicit_recovery_required_no_forward_migration(self):
        from assisthub_core import contracts
        with self.db() as conn:
            conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(contracts.SCHEMA_VERSION-1),))
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'recovery_required')
        self.assertEqual(report['phase'], 'compatibility')
        self.assertFalse(report['migration_attempted'])
        with self.db() as conn:
            self.assertEqual(int(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]), contracts.SCHEMA_VERSION-1)

    def test_newer_schema_is_incompatible_not_success(self):
        from assisthub_core import contracts
        with self.db() as conn:
            conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(contracts.SCHEMA_VERSION+1),))
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['reason'], 'schema_newer_than_distribution')

    def test_runtime_unknown_fields_remain_outside_backup_and_ownership(self):
        path = self.root/'profiles/synthetic/config.yaml'
        value = json.loads(path.read_text())
        value['runtime'] = {'counter':7}
        path.write_text(json.dumps(value))
        state = self.root/'profiles/synthetic/state.json'
        state.write_bytes(b'{"outcome":"unknown","first_attempt_at":"original","retry_deadline":"original+1h"}')
        before = path.read_bytes(), state.read_bytes(), self.receipt.read_bytes()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['backup']['kind'], 'core_snapshot_only')
        self.assertEqual((path.read_bytes(), state.read_bytes(), self.receipt.read_bytes()), before)
        self.assertFalse((self.backup/'profiles').exists())

    def test_data_write_during_degraded_observation_is_never_restored(self):
        from deploy.mimi_cli.update import update, _observe_installed
        original = self.receipt.read_bytes()
        def observe(root):
            with self.db() as conn:
                conn.execute("INSERT INTO update_probe VALUES ('after-backup')")
            return _observe_installed(root)
        with patch('deploy.mimi_cli.update._observe_installed', side_effect=observe):
            report = update(self.root, self.config, self.backup)
        self.assertEqual(report['state'], 'blocked')
        self.assertEqual(report['observation']['state'], 'degraded')
        with self.db() as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(), [('before',), ('after-backup',)])
        with sqlite3.connect(self.backup/'core.db') as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(), [('before',)])
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_injected_healthy_observation_cannot_forge_update_success(self):
        from deploy.mimi_cli.update import update
        with patch('deploy.mimi_cli.update._observe_installed', return_value={'state':'healthy','checks':{}}):
            report = update(self.root, self.config, self.backup)
        self.assertEqual(report['state'], 'blocked')
        self.assertFalse(report['switched'])

    def test_receipt_change_during_observation_refuses_stale_plan(self):
        from deploy.mimi_cli.update import update, _observe_installed
        receipt = self.receipt.read_bytes()
        def observe(root):
            self.receipt.write_bytes(receipt+b' ')
            return _observe_installed(root)
        with patch('deploy.mimi_cli.update._observe_installed', side_effect=observe):
            report = update(self.root, self.config, self.backup)
        self.assertEqual(report['state'], 'failed')
        self.assertEqual(report['reason'], 'update_owned_revision_conflict')
        self.assertEqual(self.receipt.read_bytes(), receipt+b' ')

    def test_existing_installer_blocks_on_callers_install_fence(self):
        command = [sys.executable, '-m', 'deploy.mimi_cli', 'install',
                   '--root', str(self.root), '--config', str(self.root/'config/desired.json')]
        receipt, before = self.receipt.read_bytes(), self.owned_bytes()
        with (self.root/'.install.lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            process = subprocess.Popen(command, cwd=REPO, env=self.env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    process.communicate(timeout=1)
            finally:
                if process.poll() is None:
                    process.terminate()
                out, err = process.communicate(timeout=5)
                (self.logs/'installer-fence-probe.log').write_text('command='+json.dumps(command)+
                    '\nexpected_wait_on_existing_fence=true\n'+out+err+'\nactual_exit_code='+str(process.returncode)+'\n')
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_identical_config_key_order_does_not_plan_owned_changes(self):
        self.config.write_text((self.root/'config/desired.json').read_text())
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['planned_changed_paths'], [])


if __name__ == '__main__':
    unittest.main()
