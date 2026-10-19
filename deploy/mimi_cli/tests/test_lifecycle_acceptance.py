"""Installed lifecycle fixtures; full recovery is adapter boundary only.

Core probes execute the installed CLI from an empty synthetic HOME. Seven-domain
fixtures prove dispatch/closure gating, never B14 recovery or live activation.
"""
from contextlib import closing, redirect_stdout
import copy
import hashlib
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

from deploy.mimi_cli.tests import test_recovery_cli as recovery_fixture


class InstalledLifecycleFixtureTests(unittest.TestCase):
    setUp = recovery_fixture.RecoveryCLITests.setUp
    run_python = recovery_fixture.RecoveryCLITests.run_python
    cli = recovery_fixture.RecoveryCLITests.cli
    backup = recovery_fixture.RecoveryCLITests.backup
    restore = recovery_fixture.RecoveryCLITests.restore
    files = recovery_fixture.RecoveryCLITests.files
    assert_success = recovery_fixture.RecoveryCLITests.assert_success

    def verify(self):
        from deploy.mimi_cli.recovery import verify_core_snapshot
        return verify_core_snapshot(self.snapshot)

    def test_backup_exact_inventory_fingerprints_and_core_only_exclusions(self):
        for name in ('receipts/outcome.json', 'spool/checkpoint.json', 'data/usage.json'):
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'outside core-only snapshot')
        self.assert_success(self.backup(), 'backed_up_core')
        manifest = json.loads((self.snapshot/'manifest.json').read_text())
        self.assertEqual(set(manifest), {'contract_version', 'schema_version', 'created_at',
                                         'blobs', 'row_counts'})
        self.assertEqual(manifest['blobs'], [self.sha])
        self.assertEqual(manifest['row_counts']['recovery_cli_probe'], 1)
        report = self.verify()
        self.assertEqual(report['state'], 'verified_core_snapshot', report)
        members = self.files(self.snapshot)
        self.assertEqual(set(members), {'manifest.json', 'core.db', 'blobs/'+self.sha})
        self.assertEqual(report['fingerprint'],
                         {name: hashlib.sha256(raw).hexdigest() for name, raw in members.items()})
        self.assertEqual(report['bytes'], sum(map(len, members.values())))

    def test_snapshot_missing_extra_corrupt_members_refuse_before_restore(self):
        self.assert_success(self.backup(), 'backed_up_core')
        members = self.files(self.snapshot)
        for fault in ('missing_blob', 'extra_blob', 'blob_hash', 'database', 'row_counts'):
            with self.subTest(fault=fault):
                if fault == 'missing_blob':
                    (self.snapshot/'blobs'/self.sha).unlink()
                elif fault == 'extra_blob':
                    (self.snapshot/'blobs'/('0'*64)).write_bytes(b'unlisted')
                elif fault == 'blob_hash':
                    (self.snapshot/'blobs'/self.sha).write_bytes(b'corrupt')
                elif fault == 'database':
                    (self.snapshot/'core.db').write_bytes(b'not sqlite')
                else:
                    manifest = json.loads(members['manifest.json'])
                    manifest['row_counts']['recovery_cli_probe'] += 1
                    (self.snapshot/'manifest.json').write_text(json.dumps(manifest))
                self.assertEqual(self.verify()['state'], 'failed')
                result = self.restore()
                self.assertNotEqual(result.returncode, 0, result.stdout+result.stderr)
                self.assertFalse(self.target.exists())
                extra = self.snapshot/'blobs'/('0'*64)
                if extra.exists():
                    extra.unlink()
                for name, raw in members.items():
                    (self.snapshot/name).write_bytes(raw)
        self.assertEqual(self.verify()['state'], 'verified_core_snapshot')

    def test_restore_clean_root_install_and_native_student_sha_guard(self):
        self.assertFalse(self.target.exists())
        self.assert_success(self.backup(), 'backed_up_core')
        snapshot = self.files(self.snapshot)
        self.assert_success(self.restore(), 'restored_offline_core')
        data = self.files(self.target/'data')
        installed = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(self.target),
                                     '--config', str(self.config)], installed=False)
        self.assertEqual(installed.returncode, 0, installed.stdout+installed.stderr)
        self.assertEqual(self.files(self.target/'data'), data)
        # Execute the installed patcher's native helper verbatim with only the
        # registry/identity callback supplied as fixtures; no Hermes session claim.
        probe = self.run_python(['-c', r'''
import asyncio, importlib.util, json, os, sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
root=Path(os.environ['MIMI_TEST_ROOT'])
from deploy.hermes import patch_hermes_student_identity as p
from adapters.secretary_school.school_commands import STUDENT_NATIVE_COMMANDS
assert Path(p.__file__).is_relative_to(root/'app')
p.audit_school_plugin(root/'app/deploy/hermes')
native=root/'profiles'/json.loads((root/'config/desired.json').read_text())['profile']
plugin=native/'plugins/school_ingress/__init__.py'
assert plugin.read_bytes()==(root/'app/deploy/hermes/plugins/school_ingress/__init__.py').read_bytes()
spec=importlib.util.spec_from_file_location('restored_school_plugin',plugin)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
ns=dict(asyncio=asyncio)
exec('class Native:\n'+p.INBOUND_HELPERS.replace('SCHOOL_HASH_PENDING',p.SCHOOL_PLUGIN_SHA256),ns)
plugins=ModuleType('hermes_cli.plugins');plugins.iter_hook_callbacks=lambda name:[module.pre_command]
identity=ModuleType('gateway.session_identity')
seen=[]
def identify(source):
 seen.append(source);return None
identity.identity_of=identify
source=SimpleNamespace()
event=SimpleNamespace(text='student input ics school')
with patch.dict(sys.modules,{'hermes_cli.plugins':plugins,'gateway.session_identity':identity}):
 # Unmodified callback passes byte/function audit and reaches identity validation.
 assert asyncio.run(ns['Native']()._hm_student_bound_callback(event,source,'k'))[1]=='refused'
 assert seen==[source]
 seen.clear();original=plugin.read_bytes();plugin.write_bytes(original+b'\n# altered after restore\n')
 try:
  assert asyncio.run(ns['Native']()._hm_student_bound_callback(event,source,'k'))[1]=='refused'
  assert seen==[], 'changed plugin reached identity/effect boundary'
 finally:plugin.write_bytes(original)
assert 'import_student_ics' in STUDENT_NATIVE_COMMANDS
print(json.dumps(dict(native_sha_guard='verified',origin=p.__file__)))
'''], installed=False, source=self.target/'app', extra_env={'MIMI_TEST_ROOT': str(self.target)})
        self.assertEqual(probe.returncode, 0, probe.stdout+probe.stderr)
        self.assertEqual(json.loads(probe.stdout)['native_sha_guard'], 'verified')
        self.assertEqual(self.files(self.target/'data'), data)
        self.assertEqual(self.files(self.snapshot), snapshot)

    def retained_assets(self):
        assets = {
            'materials/user.txt': b'business material',
            'receipts/result.json': b'{"status":"unknown","id":"original"}',
            'spool/checkpoint.json': b'{"cursor":17}',
            'data/usage.json': b'{"tokens":23}',
            'profiles/school/state/checkpoints/ingest.json': b'{"cursor":31}',
        }
        for name, raw in assets.items():
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        with closing(sqlite3.connect(self.root/'data/core.sqlite3')) as db:
            db.execute("INSERT INTO usage_ledger "
                       "(attempt_id,subsystem,provider,billing_mode,started_at,input_tokens,cost_status) "
                       "VALUES ('b15-retained','student','synthetic','fixture',"
                       "'2026-10-19T00:00:00+00:00',23,'unknown')")
            db.commit()
        assets['data/core.sqlite3'] = (self.root/'data/core.sqlite3').read_bytes()
        assets['data/blobs/'+self.sha] = (self.root/'data/blobs'/self.sha).read_bytes()
        return assets

    def assert_assets(self, assets):
        for name, raw in assets.items():
            self.assertEqual((self.root/name).read_bytes(), raw, name)
        with sqlite3.connect((self.root/'data/core.sqlite3').as_uri()+'?mode=ro&immutable=1', uri=True) as db:
            self.assertEqual(db.execute('SELECT attempt_id,input_tokens,cost_status FROM usage_ledger').fetchall(),
                             [('b15-retained', 23, 'unknown')])

    def test_uninstall_retains_business_receipt_checkpoint_usage_and_reinstall(self):
        assets = self.retained_assets()
        receipt = self.receipt.read_bytes()
        profile = json.loads((self.root/'config/desired.json').read_text())['profile']
        config = self.root/'profiles'/profile/'config.yaml'
        value = json.loads(config.read_text()); value['runtime'] = {'counter': 9}
        config.write_text(json.dumps(value))
        result = self.cli('uninstall', '--root', self.root, '--inventory', self.receipt)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertTrue(json.loads(result.stdout)['data_preserved'])
        self.assert_assets(assets)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(json.loads(config.read_text()), {'runtime': {'counter': 9}})
        # Reinstall requires an independent distribution; removed CLI is unavailable.
        result = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
                                  '--config', str(self.config)], installed=False)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assert_assets(assets)
        self.assertEqual(json.loads(config.read_text())['runtime'], {'counter': 9})
        inventory = json.loads(self.receipt.read_text())
        for name, item in inventory['files'].items():
            self.assertEqual(hashlib.sha256((self.root/name).read_bytes()).hexdigest(), item['revision'])

    def test_uninstall_interrupted_owned_delete_can_retry_without_data_loss(self):
        from deploy.mimi_cli import uninstall as removal
        assets = self.retained_assets()
        receipt = self.receipt.read_bytes()
        unlink = removal._unlink
        count = 0
        def interrupt(path, expected):
            nonlocal count
            count += 1
            if count == 3:
                raise OSError('fixture interrupted deletion')
            return unlink(path, expected)
        with patch.object(removal, '_unlink', side_effect=interrupt):
            with self.assertRaises(OSError):
                removal.uninstall(self.root, self.receipt)
        self.assert_assets(assets)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        result = removal.uninstall(self.root, self.receipt)
        self.assertEqual(result['state'], 'uninstalled')
        self.assert_assets(assets)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_partial_removal_never_counts_as_completed_uninstall_for_reinstall(self):
        # Even all payload bytes absent does not authorize adopting remaining
        # owned projections as a fresh install under the historical receipt.
        inventory = json.loads(self.receipt.read_text())
        for name, item in inventory['files'].items():
            if item['kind'] == 'bytes':
                (self.root/name).unlink()
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        result = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
                                  '--config', str(self.config)], installed=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_interrupted_reinstall_revokes_stale_inventory_and_independent_retry_recovers(self):
        from deploy.mimi_cli.install import FakeExecutor, install
        from deploy.mimi_cli.uninstall import uninstall
        assets = self.retained_assets()
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'reinstalled-after-removal'
        self.config.write_text(json.dumps(config))
        with self.assertRaises(RuntimeError):
            install(self.root, self.config, executor=FakeExecutor('daemon-reload'))
        self.assert_assets(assets)
        self.assertFalse(self.receipt.exists(), 'historical receipt cannot certify partially replaced config')
        self.assertTrue((self.root/'rollback-install.json').is_file())
        recovered = install(self.root, self.config)
        self.assertEqual(recovered['state'], 'prepared')
        self.assertTrue(self.receipt.is_file())
        self.assertFalse((self.root/'rollback-install.json').exists())
        self.assert_assets(assets)

    def test_reinstall_rejects_nonobject_projection_parents_without_writes(self):
        from deploy.mimi_cli.install import install
        from deploy.mimi_cli.uninstall import uninstall
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        profile = json.loads(self.config.read_text())['profile']
        target = self.root/'profiles'/profile/'config.yaml'
        for parents in ({'model': 'foreign runtime state', 'memory': ['foreign value']},
                        {'model': 'foreign runtime state'}, {'memory': ['foreign value']}):
            with self.subTest(parents=parents):
                target.write_text(json.dumps(dict(parents, runtime={'counter': 9})))
                before, receipt = self.files(self.root), self.receipt.read_bytes()
                with self.assertRaisesRegex(ValueError, '^install_projection_parent_conflict$'):
                    install(self.root, self.config)
                self.assertEqual(self.files(self.root), before)
                self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_reinstall_removal_snapshot_rejects_write_before_prepare_read(self):
        from deploy.mimi_cli import install as installer
        from deploy.mimi_cli.uninstall import uninstall
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        profile = json.loads(self.config.read_text())['profile']
        target = self.root/'profiles'/profile/'config.yaml'
        target.write_text('{"runtime":{"counter":9}}')
        fully_removed = installer._fully_removed
        snapshots = []
        def write_after_removal_check(*args, **kwargs):
            removed = fully_removed(*args, **kwargs)
            self.assertTrue(removed)
            target.write_text('{"runtime":{"counter":9},"model":{"default":"foreign"}}')
            snapshots.append(self.files(self.root))
            return removed
        receipt = self.receipt.read_bytes()
        with installer.install_fence(self.root) as fence:
            with patch.object(installer, '_fully_removed', side_effect=write_after_removal_check):
                with self.assertRaisesRegex(ValueError, '^projection_revision_conflict$'):
                    installer.prepare_install(self.root, self.config, fence=fence)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(self.files(self.root), snapshots[0])
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_reinstall_removal_snapshot_rejects_write_before_apply(self):
        from deploy.mimi_cli.install import apply_install, install_fence, prepare_install
        from deploy.mimi_cli.uninstall import uninstall
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        profile = json.loads(self.config.read_text())['profile']
        target = self.root/'profiles'/profile/'config.yaml'
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root, self.config, fence=fence)
            target.write_text('{"model":{"default":"foreign"}}')
            before, receipt = self.files(self.root), self.receipt.read_bytes()
            with self.assertRaisesRegex(ValueError, '^projection_revision_conflict$'):
                apply_install(stage, fence=fence)
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_failed_reinstall_retry_rejects_user_edit_without_receipt_or_writes(self):
        from deploy.mimi_cli.install import FakeExecutor, install
        from deploy.mimi_cli.uninstall import uninstall
        assets = self.retained_assets()
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        with self.assertRaises(RuntimeError):
            install(self.root, self.config, executor=FakeExecutor('daemon-reload'))
        self.assertFalse(self.receipt.exists())
        profile = json.loads(self.config.read_text())['profile']
        target = self.root/'profiles'/profile/'config.yaml'
        value = json.loads(target.read_text())
        value['model']['default'] = 'user-edit-after-failure'
        target.write_text(json.dumps(value))
        before = self.files(self.root)
        # Actual independent CLI retry, not a recovery adapter or live service.
        result = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
                                  '--config', str(self.config)], installed=False)
        self.assertNotEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('install_recovery_revision_conflict', result.stdout+result.stderr)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(json.loads(target.read_text())['model']['default'], 'user-edit-after-failure')
        self.assert_assets(assets)

    def assert_pending_retry_refused(self, target):
        value = json.loads(target.read_text())
        value.setdefault('model', {})['default'] = 'user-edit-after-journal-failure'
        target.write_text(json.dumps(value))
        before, receipt = self.files(self.root), self.receipt.read_bytes() if self.receipt.exists() else None
        result = self.run_python(['-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
                                  '--config', str(self.config)], installed=False)
        self.assertEqual(result.returncode, 2, result.stdout+result.stderr)
        self.assertIn('install_recovery_required', result.stdout+result.stderr)
        self.assertEqual(self.files(self.root), before)
        self.assertEqual(self.receipt.read_bytes() if self.receipt.exists() else None, receipt)
        self.assertEqual(json.loads(target.read_text())['model']['default'],
                         'user-edit-after-journal-failure')

    def test_reinstall_journal_oserror_keeps_pending_and_refuses_edited_retry(self):
        from deploy.mimi_cli import install as installer
        from deploy.mimi_cli.uninstall import uninstall
        assets = self.retained_assets()
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        receipt = self.receipt.read_bytes()
        journal = self.root/'rollback-install.json'
        write = installer.write_projection
        def fail_journal(path, *args, **kwargs):
            if path == journal:
                raise OSError('fixture failure journal unavailable')
            return write(path, *args, **kwargs)
        executor = installer.FakeExecutor('daemon-reload')
        with patch.object(installer, 'write_projection', side_effect=fail_journal):
            with self.assertRaisesRegex(RuntimeError, 'fake_executor_failure'):
                installer.install(self.root, self.config, executor=executor)
        self.assertEqual(executor.calls, ['daemon-reload'])
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(json.loads(journal.read_text())['state'], 'pending')
        profile = json.loads(self.config.read_text())['profile']
        self.assert_pending_retry_refused(self.root/'profiles'/profile/'config.yaml')
        self.assert_assets(assets)

    def test_reinstall_pending_fsync_failure_prevents_projection_writes(self):
        from deploy.mimi_cli import install as installer
        from deploy.mimi_cli.uninstall import uninstall
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        before, receipt = self.files(self.root), self.receipt.read_bytes()
        with patch.object(installer.os, 'fsync', side_effect=OSError('fixture pending fsync failure')):
            with patch.object(installer, 'write_projection', wraps=installer.write_projection) as write:
                with self.assertRaisesRegex(OSError, 'fixture pending fsync failure'):
                    installer.install(self.root, self.config)
        write.assert_not_called()
        after = self.files(self.root)
        # A failed write may create only its private cooperating lock sidecar.
        if '.rollback-install.json.lock' not in before:
            after.pop('.rollback-install.json.lock', None)
        self.assertEqual(after, before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_reinstall_pending_directory_fsync_failure_is_fail_closed(self):
        from deploy.mimi_cli import install as installer
        from deploy.mimi_cli.uninstall import uninstall
        self.assertEqual(uninstall(self.root, self.receipt)['state'], 'uninstalled')
        receipt = self.receipt.read_bytes()
        profile = json.loads(self.config.read_text())['profile']
        target = self.root/'profiles'/profile/'config.yaml'
        target.write_text('{"runtime":{"counter":9}}')
        fsync, calls = installer.os.fsync, []
        def fail_directory(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise OSError('fixture pending directory fsync failure')
            return fsync(descriptor)
        with patch.object(installer.os, 'fsync', side_effect=fail_directory):
            with patch.object(installer, 'write_projection', wraps=installer.write_projection) as write:
                with self.assertRaisesRegex(OSError, 'fixture pending directory fsync failure'):
                    installer.install(self.root, self.config)
        self.assertEqual(len(calls), 2)
        write.assert_not_called()
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(json.loads(target.read_text()), {'runtime': {'counter': 9}})
        self.assertEqual(json.loads((self.root/'rollback-install.json').read_text())['state'], 'pending')
        self.assert_pending_retry_refused(target)

    def test_reinstall_failed_rollback_is_fail_closed_even_if_journal_write_fails(self):
        from deploy.mimi_cli import install as installer
        from deploy.mimi_cli import uninstall as removal
        self.assertEqual(removal.uninstall(self.root, self.receipt)['state'], 'uninstalled')
        receipt = self.receipt.read_bytes()
        profile = json.loads(self.config.read_text())['profile']
        target = self.root/'profiles'/profile/'config.yaml'
        for journal_failure in (False, True):
            with self.subTest(journal_failure=journal_failure):
                # Each wave starts from the same removed state. The second wave
                # explicitly restores the fixture after checking fail-closed.
                with installer.install_fence(self.root) as fence:
                    stage = installer.prepare_install(self.root, self.config, fence=fence)
                    installer.apply_install(stage, fence=fence)
                    unlink = removal._unlink
                    def fail_rollback(path, expected):
                        if path == target:
                            raise OSError('fixture rollback unavailable')
                        return unlink(path, expected)
                    with patch.object(removal, '_unlink', side_effect=fail_rollback):
                        if journal_failure:
                            with patch.object(installer, '_journal', side_effect=OSError('fixture journal unavailable')):
                                report = installer.rollback_install(stage, fence=fence, reason='fixture_failure')
                        else:
                            report = installer.rollback_install(stage, fence=fence, reason='fixture_failure')
                self.assertEqual(report['state'], 'recovery_required')
                if journal_failure:
                    self.assertIn('failure_inventory_write_failed', report['errors'])
                    self.assertEqual(self.receipt.read_bytes(), receipt)
                self.assert_pending_retry_refused(target)
                # Test-only cleanup of this failed attempt, never a recovery path.
                target.unlink()
                (self.root/'rollback-install.json').unlink()
                self.receipt.write_bytes(receipt)

    def test_backup_publication_interrupt_then_retry_has_no_partial_package(self):
        import os
        from deploy.mimi_cli.install import install_fence
        from deploy.mimi_cli.recovery import backup_core
        link = os.link
        def interrupt(src, dst, **kwargs):
            if Path(dst) == self.snapshot/'manifest.json':
                raise OSError('fixture publication interruption')
            return link(src, dst, **kwargs)
        with install_fence(self.root) as fence:
            with patch('deploy.mimi_cli.recovery.os.link', side_effect=interrupt):
                result = backup_core(self.root, self.snapshot, fence=fence)
        self.assertEqual(result['state'], 'failed')
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(list(self.base.glob('.core-backup-*')), [])
        self.assert_success(self.backup(), 'backed_up_core')
        self.assertEqual(self.verify()['state'], 'verified_core_snapshot')

    def test_restore_interrupt_then_retry_preserves_snapshot(self):
        from deploy.mimi_cli import recovery
        self.assert_success(self.backup(), 'backed_up_core')
        snapshot = self.files(self.snapshot)
        # Failure before Core returns owned outputs, not a process-kill simulation.
        with patch.object(recovery.backup, 'restore', side_effect=OSError('fixture interrupted restore')):
            result = recovery.restore_core_isolated(self.snapshot, self.target)
        self.assertEqual(result['state'], 'failed')
        self.assertFalse(self.target.exists())
        self.assertEqual(self.files(self.snapshot), snapshot)
        self.assertEqual(list(self.base.glob('.core-restore-*')), [])
        self.assert_success(self.restore(), 'restored_offline_core')

    def test_ing_d006_future_ports_are_packaged_if_present(self):
        from deploy.mimi_cli.payload import DISTRIBUTION_FILES
        inventory = json.loads(self.receipt.read_text())
        for name in ('adapters/secretary_school/manual_port.py',
                     'adapters/secretary_school/document_port.py'):
            with self.subTest(name=name):
                source = recovery_fixture.REPO/name
                if source.is_file():
                    self.assertIn(name, DISTRIBUTION_FILES, 'ING-D006 add landed port to finite payload')
                    target = self.root/'app'/name
                    self.assertEqual(target.read_bytes(), source.read_bytes())
                    self.assertEqual(inventory['files']['app/'+name]['revision'],
                                     hashlib.sha256(source.read_bytes()).hexdigest())
                else:
                    self.assertNotIn(name, DISTRIBUTION_FILES)
                    self.assertNotIn('app/'+name, inventory['files'])


class FullRecoveryAdapterBoundaryTests(unittest.TestCase):
    """Seven-domain reports below are adapter boundary only; B14 owns real I/O."""
    setUp = recovery_fixture.RecoveryCLITests.setUp
    run_python = recovery_fixture.RecoveryCLITests.run_python
    cli = recovery_fixture.RecoveryCLITests.cli

    @staticmethod
    def report(operation):
        from deploy.mimi_cli.capabilities import LIFECYCLE_DOMAINS
        return dict(state={'backup':'backed_up_full', 'restore':'restored_full_local',
                           'verify':'verified_full_snapshot'}[operation], scope='full',
                    full_ready=False, runtime_activated=False, activation_status='blocked',
                    contract_only=True, fingerprint={'recovery.json': 'contract_only:adapter-fixture'},
                    domains={name:dict(contract='b14-domain/1', domain=name,
                        store_id='contract-only:'+name, store_epoch='contract-only', files={},
                        uncertain_attempts=['attempt-UNKNOWN']) for name in LIFECYCLE_DOMAINS})

    def test_adapter_boundary_only_full_cli_dispatch_fence_restore_and_exit(self):
        from deploy.mimi_cli import capabilities
        from deploy.mimi_cli.__main__ import main
        from deploy.mimi_cli.install import _check_fence
        from deploy.mimi_cli.tests.test_b15_composition import boundary_ports, evidence
        seen = []
        def backup(root, destination, **kwargs):
            _check_fence(kwargs['fence'], self.root)
            self.assertEqual(root, self.root)
            seen.append(('backup', dict(destination=destination, **kwargs)))
            return self.report('backup')
        def restore(snapshot_dir, target_root, **kwargs):
            seen.append(('restore', dict(snapshot_dir=snapshot_dir, target_root=target_root, **kwargs)))
            return self.report('restore')
        operations = capabilities.RecoveryOperations(backup, restore, lambda path: self.report('verify'))
        ports = boundary_ports()
        inputs = dict(operations=operations, lifecycle_ports=ports, composition_evidence=evidence())
        actual = capabilities.recovery_operation
        def injected(operation, **kwargs):
            return actual(operation, **inputs, **kwargs)
        with patch.object(capabilities, 'recovery_operation', side_effect=injected):
            for operation, args in (
                ('backup', ['--root', str(self.root), '--destination', str(self.snapshot)]),
                ('restore', ['--offline', '--snapshot', str(self.snapshot), '--target', str(self.target)])):
                out = StringIO()
                with redirect_stdout(out):
                    code = main([operation, '--full', *args])
                if operation == 'backup':
                    self.assertEqual(code, 0, out.getvalue())
                    self.assertEqual(json.loads(out.getvalue()),
                                     dict(self.report(operation), composition_evidence=evidence()))
                else:
                    self.assertEqual(code, 1, out.getvalue())
                    self.assertEqual(json.loads(out.getvalue()), dict(state='blocked', scope='full',
                        reason='offline_restore_unavailable', full_ready=False, runtime_activated=False,
                        activation_status='blocked'))
                    self.assertEqual(len(seen), 1)  # Offline must not call guarded restore.
        self.assertFalse(seen[0][1]['fence'].active)
        self.assertEqual(seen[0][1]['destination'], self.snapshot)
        self.assertIs(seen[0][1]['ports'], ports)
        result = actual('restore', snapshot_dir=self.snapshot, target_root=self.target, **inputs)
        self.assertEqual(result, dict(self.report('restore'), composition_evidence=evidence()))
        self.assertEqual(seen[1][1], dict(snapshot_dir=self.snapshot, target_root=self.target,
                                        ports=ports, deadline=None))
        self.assertFalse(self.snapshot.exists()); self.assertFalse(self.target.exists())

    def test_adapter_boundary_only_each_domain_failure_blocks_all_full_operations(self):
        from deploy.mimi_cli.capabilities import (FULL_DOMAINS, LIFECYCLE_DOMAINS,
                                                RecoveryOperations, recovery_operation)
        from deploy.mimi_cli.tests.test_b15_composition import boundary_ports, evidence
        for operation in ('backup', 'verify', 'restore'):
            for domain in LIFECYCLE_DOMAINS:
                for failure in ('missing', 'unknown', 'corrupt'):
                    with self.subTest(operation=operation, domain=domain, failure=failure):
                        result = copy.deepcopy(self.report(operation))
                        ports = boundary_ports()
                        if operation == 'verify':
                            if failure == 'missing':
                                del result['domains'][domain]
                            else:
                                result['domains'][domain]['contract'] = failure
                        else:
                            if failure == 'missing':
                                del ports[domain]
                            elif failure == 'unknown':
                                ports[domain] = object()
                            else:
                                ports[domain].snapshot_manifest = None
                        seen = []
                        def port(*args, **kwargs):
                            seen.append(operation)
                            return result
                        report = recovery_operation(operation,
                            operations=RecoveryOperations(port, port, port),
                            lifecycle_ports=ports, composition_evidence=evidence())
                        self.assertEqual(report['state'], 'blocked')
                        self.assertEqual(report['reason'], 'full_recovery_closure_unverified'
                                         if operation == 'verify' else 'full_ports_required')
                        self.assertFalse(report['runtime_activated'])
                        self.assertFalse(report['full_ready'])
                        self.assertEqual(seen, ['verify'] if operation == 'verify' else [])
            if operation == 'verify':
                continue  # Byte verification has no host composition-evidence input.
            for capability in FULL_DOMAINS:
                with self.subTest(operation=operation, missing_coverage=capability):
                    coverage = evidence(); del coverage['capabilities'][capability]
                    def forbidden(*args, **kwargs):
                        self.fail('incomplete capability coverage reached B14')
                    report = recovery_operation(operation,
                        operations=RecoveryOperations(forbidden, forbidden, forbidden),
                        lifecycle_ports=boundary_ports(), composition_evidence=coverage)
                    self.assertEqual(report['reason'], 'full_capability_coverage_required')
                    self.assertFalse(report['full_ready'])
                    self.assertFalse(report['runtime_activated'])
