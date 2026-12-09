"""Synthetic actual module lifecycle; ownership capture, not native acceptance."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
ARTIFACTS = Path('/tmp/assisthub-qle-20261007/resume-20261008/E-update/seam-build').resolve()


class InstallOwnershipTests(unittest.TestCase):
    def legacy_source(self):
        """Explicit test-only immutable checkout/archive, supplied by the caller."""
        supplied = os.environ.get('MIMI_TEST_LEGACY_SOURCE')
        if not supplied:
            self.skipTest('optional legacy integration requires MIMI_TEST_LEGACY_SOURCE (12558 source)')
        source = Path(supplied)
        self.assertTrue(source.is_absolute() and source.is_dir(), 'invalid explicit legacy source')
        self.assertTrue((source/'deploy/mimi_cli/config.py').is_file(), 'legacy source package missing')
        return source

    def canonical_config(self):
        value = json.loads(self.config.read_text())
        value['memory']['bindings'] = {
            'a-later': dict(scope='shared:preferences', read=True, write=False),
            'Z-priority': dict(scope='work:synthetic', read=True, write=True),
        }
        self.config.write_text(json.dumps(value))
        return value

    def test_canonical_actual_receipt_opposite_maps_self_reinstall_and_uninstall(self):
        from deploy.mimi_cli.uninstall import _verify_install_projections
        value = self.canonical_config()
        self.success()
        path = self.root/'profiles/synthetic/mimi_memory.json'
        self.assertEqual(json.loads(path.read_text())['read_scopes'], ['work:synthetic', 'shared:preferences'])
        _verify_install_projections(self.root, json.loads(self.receipt.read_text()))
        before, receipt = self.snapshot(), self.receipt.read_bytes()
        value['memory']['bindings'] = dict(reversed(list(value['memory']['bindings'].items())))
        self.config.write_text(json.dumps(value))
        self.assertEqual(self.success(installed=True)['changed_paths'], [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        other = self.base/'opposite-map'
        result = self.cli('install', root=other)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        other_receipt = Path(json.loads(result.stdout)['ownership_inventory'])
        _verify_install_projections(other, json.loads(other_receipt.read_text()))
        other_binding = json.loads((other/'profiles/synthetic/mimi_memory.json').read_text())
        binding = json.loads(path.read_text())
        for leaf in ('read_scopes', 'write_scopes'):
            self.assertEqual(other_binding[leaf], binding[leaf])
        data = self.root/'data/retained'
        data.write_bytes(b'unknown business data')
        result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertEqual(data.read_bytes(), b'unknown business data')

    def test_canonical_receipt_runtime_scope_grant_and_other_mutations_refuse(self):
        self.canonical_config()
        self.success()
        # Uninstall retains its advisory lock inode even when preflight refuses.
        (self.root/'data/core.sqlite3.lock').touch(mode=0o644)
        binding = self.root/'profiles/synthetic/mimi_memory.json'
        transport = self.root/'profiles/synthetic/mimi_memory_transport.json'
        variants = (
            (binding, lambda v: v['read_scopes'].reverse()),
            (binding, lambda v: v['read_scopes'].pop()),
            (binding, lambda v: v['read_scopes'].append(v['read_scopes'][0])),
            (binding, lambda v: v['read_scopes'].__setitem__(0, 'shared:foreign')),
            (binding, lambda v: v['read_scopes'].__setitem__(0, 1)),
            (binding, lambda v: v['write_scopes'].append('shared:preferences')),
            (binding, lambda v: v.update(owner_ref='other-owner')),
            (transport, lambda v: v['selectors']['shared:preferences'].update(write=True)),
        )
        receipt = self.receipt.read_bytes()
        for path, edit in variants:
            with self.subTest(path=path.name, edit=edit):
                original = path.read_bytes()
                value = json.loads(original); edit(value)
                path.write_text(json.dumps(value))
                before = self.snapshot()
                result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('owned_projection_modified', result.stdout+result.stderr)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.receipt.read_bytes(), receipt)
                path.write_bytes(original)

    def test_canonical_write_scope_reordering_refuses_installed_removal(self):
        value = self.canonical_config()
        value['memory']['bindings']['B-second-write'] = dict(scope='shared:writable', read=False, write=True)
        self.config.write_text(json.dumps(value))
        self.success()
        (self.root/'data/core.sqlite3.lock').touch(mode=0o644)
        path = self.root/'profiles/synthetic/mimi_memory.json'
        native = json.loads(path.read_text())
        self.assertEqual(native['write_scopes'], ['shared:writable', 'work:synthetic'])
        native['write_scopes'].reverse()
        path.write_text(json.dumps(native))
        before, receipt = self.snapshot(), self.receipt.read_bytes()
        result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('owned_projection_modified', result.stdout+result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_incompatible_actual_legacy_receipt_not_migrated_or_rewritten(self):
        legacy = self.legacy_source()
        self.canonical_config()
        env = dict(self.env, PYTHONPATH=str(legacy))
        command = [sys.executable, '-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
                   '--config', str(self.config)]
        result = subprocess.run(command, cwd=legacy, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30)
        (self.logs/'legacy-install.log').write_text('legacy_source='+str(legacy)+'\ncommand='+json.dumps(command)+'\n'+result.stdout+
            result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        binding = self.root/'profiles/synthetic/mimi_memory.json'
        self.assertEqual(json.loads(binding.read_text())['read_scopes'], ['shared:preferences', 'work:synthetic'])
        receipt = self.receipt.read_bytes()
        refusal = self.refusal(installed=False)
        self.assertIn('install_inventory_projection_mismatch', refusal.stdout+refusal.stderr)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_actual_legacy_canonical_receipt_independent_reinstall_supported(self):
        legacy = self.legacy_source()
        value = self.canonical_config()
        value['memory']['bindings'] = dict(sorted(value['memory']['bindings'].items()))
        self.config.write_text(json.dumps(value))
        command = [sys.executable, '-m', 'deploy.mimi_cli', 'install', '--root', str(self.root),
                   '--config', str(self.config)]
        result = subprocess.run(command, cwd=legacy, env=dict(self.env, PYTHONPATH=str(legacy)),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        (self.logs/'legacy-canonical-install.log').write_text('legacy_source='+str(legacy)+'\ncommand='+json.dumps(command)+'\n'+result.stdout+
            result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        path = self.root/'profiles/synthetic/mimi_memory.json'
        value = json.loads(path.read_text()); value['unowned_runtime'] = {'counter': 9}
        path.write_text(json.dumps(value))
        self.success()
        self.assertEqual(json.loads(path.read_text())['read_scopes'], ['work:synthetic', 'shared:preferences'])
        self.assertEqual(json.loads(path.read_text())['unowned_runtime'], {'counter': 9})
        self.success(installed=True)

    def test_rollback_refuses_concurrent_receipt_symlink_records_recovery(self):
        from deploy.mimi_cli.install import install_fence,prepare_install,apply_install,rollback_install
        self.success()
        original=self.receipt.read_bytes()
        outside=self.base/'outside-receipt'
        outside.write_bytes(original)
        with install_fence(self.root) as fence:
            stage=prepare_install(self.root,self.config,fence=fence,purpose='update')
            apply_install(stage,fence=fence)
            self.receipt.unlink()
            self.receipt.symlink_to(outside)
            report=rollback_install(stage,fence=fence,reason='synthetic_receipt_symlink')
        self.assertEqual(report['state'],'recovery_required')
        self.assertEqual(report['ownership_state'],'conflict')
        self.assertEqual(outside.read_bytes(),original)
        self.assertTrue(self.receipt.is_symlink())

    def test_rollback_never_deletes_concurrently_changed_receipt(self):
        from deploy.mimi_cli.install import install_fence,prepare_install,apply_install,rollback_install
        self.success()
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root,self.config,fence=fence,purpose='update')
            apply_install(stage,fence=fence)
            changed = self.receipt.read_bytes()+b' '
            self.receipt.write_bytes(changed)
            report = rollback_install(stage,fence=fence,reason='synthetic_health_failure')
        self.assertEqual(report['state'],'recovery_required')
        self.assertEqual(report['ownership_state'],'conflict')
        self.assertEqual(self.receipt.read_bytes(),changed)

    def test_independent_addition_does_not_adopt_preexisting_unowned_path(self):
        from deploy.mimi_cli.install import install_fence,prepare_install
        self.success()
        value = json.loads(self.receipt.read_text())
        del value['files']['app/deploy/mimi_cli/update.py']
        self.receipt.write_text(json.dumps(value))
        with install_fence(self.root) as fence:
            with self.assertRaises(ValueError):
                prepare_install(self.root,self.config,fence=fence,purpose='update',allow_payload_additions=True)

    def test_inactive_or_other_fence_cannot_apply_stage(self):
        from deploy.mimi_cli.install import install_fence,prepare_install,apply_install,InstallFence
        self.success()
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root,self.config,fence=fence,purpose='update')
            other = InstallFence(fence.root,fence.descriptor,fence.owner_pid)
            with self.assertRaises(ValueError):
                apply_install(stage,fence=other)
        with self.assertRaises(ValueError):
            apply_install(stage,fence=fence)

    def test_projection_publication_failure_after_replace_rolls_back(self):
        from deploy.mimi_cli.install import install_fence,prepare_install,apply_install,rollback_install
        from deploy.mimi_cli.config import write_projection
        self.success()
        original = self.receipt.read_bytes()
        config = json.loads(self.config.read_text())
        config['model']['model']='stage-new'
        self.config.write_text(json.dumps(config))
        target = self.root/'config/desired.json'
        def fail(path,*args,**kwargs):
            result=write_projection(path,*args,**kwargs)
            if path==target:
                raise OSError('synthetic_projection_post_replace_failure')
            return result
        with install_fence(self.root) as fence:
            stage=prepare_install(self.root,self.config,fence=fence,purpose='update')
            with patch('deploy.mimi_cli.install.write_projection',side_effect=fail):
                with self.assertRaises(OSError):
                    apply_install(stage,fence=fence)
            report=rollback_install(stage,fence=fence,reason='synthetic_apply_failure')
        self.assertEqual(report['state'],'rolled_back')
        self.assertEqual(self.receipt.read_bytes(),original)
        self.assertEqual(json.loads(target.read_text())['model']['model'],'synthetic')

    def test_same_fence_deferred_receipt_and_owned_leaf_rollback(self):
        from deploy.mimi_cli.install import install_fence, prepare_install, apply_install, rollback_install, commit_install
        self.success()
        original = self.receipt.read_bytes()
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'staged-new'
        self.config.write_text(json.dumps(config))
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root, self.config, fence=fence, purpose='update')
            result = apply_install(stage, fence=fence)
            self.assertEqual(result['state'], 'switched')
            self.assertEqual(self.receipt.read_bytes(), original)
            with self.assertRaises(ValueError):
                commit_install(stage, fence=fence)
            path = self.root/'config/hermes-projection.json'
            obj = json.loads(path.read_text())
            obj['model']['runtime_counter'] = 77
            path.write_text(json.dumps(obj))
            result = rollback_install(stage, fence=fence, reason='synthetic_health_failure')
            self.assertEqual(result['state'], 'rolled_back')
            self.assertEqual(json.loads(path.read_text())['model']['runtime_counter'], 77)
            self.assertEqual(json.loads(path.read_text())['model']['model'], 'synthetic')
            self.assertEqual(self.receipt.read_bytes(), original)

    def test_independent_finite_addition_rollback_removes_only_owned_addition(self):
        from deploy.mimi_cli.install import install_fence, prepare_install, apply_install, rollback_install
        self.success()
        path = self.root/'app/deploy/mimi_cli/update.py'
        obj = json.loads(self.receipt.read_text())
        del obj['files'][str(path.relative_to(self.root))]
        self.receipt.write_text(json.dumps(obj))
        path.unlink()  # Synthetic prior distribution lacking the finite new module.
        original = self.receipt.read_bytes()
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root, self.config, fence=fence, purpose='update', allow_payload_additions=True)
            apply_install(stage, fence=fence)
            self.assertTrue(path.exists())
            result = rollback_install(stage, fence=fence, reason='synthetic_health_failure')
        self.assertEqual(result['state'], 'rolled_back')
        self.assertFalse(path.exists())
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_rollback_conflict_invalidates_receipt(self):
        from deploy.mimi_cli.install import install_fence, prepare_install, apply_install, rollback_install
        self.success()
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'staged-new'
        self.config.write_text(json.dumps(config))
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root, self.config, fence=fence, purpose='update')
            apply_install(stage, fence=fence)
            path = self.root/'config/hermes-projection.json'
            obj = json.loads(path.read_text())
            obj['model']['model'] = 'concurrent-owner-edit'
            path.write_text(json.dumps(obj))
            result = rollback_install(stage, fence=fence, reason='synthetic_health_failure')
        self.assertEqual(result['state'], 'recovery_required')
        self.assertFalse(self.receipt.exists())
        self.assertEqual(json.loads(path.read_text())['model']['model'], 'concurrent-owner-edit')

    def setUp(self):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='capture-', dir=ARTIFACTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base/'r'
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
            model=dict(provider='synthetic', model='synthetic', credential_ref=dict(file=str(self.base/'absent'), key='api_key')),
            lark=dict(enabled=False), google_accounts=[],
            memory=dict(owner_ref='synthetic-owner', owner_user_id='synthetic-user', bindings={
                'opaque':dict(scope='work:synthetic', read=True, write=True)}), search_backend='disabled', packs=[])))

    def cli(self, operation='install', *args, installed=False, root=None):
        env = dict(self.env)
        if installed:
            env['PYTHONPATH'] = os.pathsep.join((str(self.root/'app'), str(self.root/'app/core')))
        command = [sys.executable, '-m', 'deploy.mimi_cli', operation, '--root', str(root or self.root)]
        if operation == 'install':
            command += ['--config', str(self.config)]
        command += list(args)
        result = subprocess.run(command, cwd=self.home if installed else REPO, env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        (self.logs/(str(len(list(self.logs.iterdir())))+'.log')).write_text(
            'command='+json.dumps(command)+'\n'+result.stdout+result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def success(self, *args, installed=False):
        result = self.cli('install', *args, installed=installed)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(Path(report['ownership_inventory']), self.receipt)
        self.assertTrue(self.receipt.is_file())
        return report

    def snapshot(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def refusal(self, *args, installed=True):
        before = self.snapshot()
        result = self.cli('install', *args, installed=installed)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.snapshot(), before)
        return result

    def test_student_finite_membership_refuses_dependency_and_unlisted_ownership(self):
        from deploy.mimi_cli.uninstall import _allowed
        for name in ('app/adapters/secretary_school/core_runtime.py',
                     'app/attendance/moodle/gateway/wire_cli.mjs',
                     'app/attendance/moodle/package-lock.json'):
            self.assertTrue(_allowed(name, 'bytes', 'synthetic'), name)
        for name in ('app/adapters/secretary_school/unlisted.py',
                     'app/core/assisthub_core/unlisted.py',
                     'app/attendance/moodle/gateway/unlisted.mjs',
                     'app/attendance/moodle/node_modules/parse5/index.js',
                     'app/attendance/moodle/gateway/tests/private.mjs',
                     'app/attendance/moodle/gateway/../wire_cli.mjs'):
            self.assertFalse(_allowed(name, 'bytes', 'synthetic'), name)

    def test_student_owned_asset_edit_and_source_symlink_refuse_self_reinstall(self):
        self.success()
        source = self.root/'app/attendance/moodle/package-lock.json'
        original = source.read_bytes()
        source.write_bytes(original+b'\n')
        self.refusal()
        source.write_bytes(original)
        external = self.base/'unowned-lock.json'
        external.write_bytes(original)
        source.unlink()
        source.symlink_to(external)
        self.refusal()
        self.assertTrue(source.is_symlink())
        self.assertEqual(external.read_bytes(), original)
        source.unlink()
        self.refusal()  # Installed source cannot bless a missing new declared asset.

    def test_student_owned_mutation_and_forged_dependency_inventory_refuse(self):
        self.success()
        source = self.root/'app/adapters/secretary_school/core_runtime.py'
        self.assertTrue(source.is_file(), 'actual Student payload missing')
        original = source.read_bytes()
        source.write_bytes(original+b'\n# concurrent modified-owned source\n')
        before = self.snapshot()
        result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
        self.assertNotEqual(result.returncode, 0)
        after = self.snapshot()
        self.assertEqual({n:after[n] for n in before}, before)
        source.write_bytes(original)
        inventory = json.loads(self.receipt.read_text())
        dependency = self.root/'app/attendance/moodle/node_modules/host.js'
        dependency.parent.mkdir(parents=True, exist_ok=True)
        dependency.write_bytes(b'host supplied')
        inventory['files'][str(dependency.relative_to(self.root))] = {
            'kind':'bytes', 'revision':hashlib.sha256(dependency.read_bytes()).hexdigest()}
        self.receipt.write_text(json.dumps(inventory))
        before = self.snapshot()
        result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_actual_install_automatic_receipt_installed_uninstall_preserves_data(self):
        from deploy.mimi_cli.payload import payload
        self.success()
        inventory = json.loads(self.receipt.read_text())
        expected = payload(self.root, 'synthetic')
        self.assertEqual({n for n,i in inventory['files'].items() if i['kind']=='bytes'},
                         {str(p.relative_to(self.root)) for p in expected}|{'units/mimi-core.service'})
        for name, item in inventory['files'].items():
            self.assertEqual(item['revision'], hashlib.sha256((self.root/name).read_bytes()).hexdigest())
        self.assertEqual(self.receipt.stat().st_mode & 0o777, 0o600)
        values = {'data/core.sqlite3':b'opaque-db', 'data/blobs/blob':b'opaque-blob',
                  'materials/original':b'original', 'receipts/send':b'unknown', 'spool/pending':b'pending',
                  'profiles/synthetic/state.json':b'{"first_attempt_at":"original","retry_deadline":"immutable"}'}
        for name, value in values.items():
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        path = self.root/'profiles/synthetic/config.yaml'
        obj = json.loads(path.read_text())
        obj['runtime'] = {'counter':7}
        path.write_text(json.dumps(obj))
        result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        for name, value in values.items():
            self.assertEqual((self.root/name).read_bytes(), value)
        self.assertEqual(json.loads(path.read_text()), {'runtime':{'counter':7}})
        self.assertFalse((self.root/'app/deploy/mimi_cli/install.py').exists())
        self.assertTrue(self.receipt.exists())
        self.assertEqual(list(self.home.iterdir()), [])

    def test_actual_installed_self_reinstall_valid_receipt_idempotent(self):
        self.success()
        before, receipt = self.snapshot(), self.receipt.read_bytes()
        report = self.success(installed=True)
        self.assertEqual(report['changed_paths'], [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_installed_missing_receipt_refuses_before_writes(self):
        self.success()
        self.receipt.unlink()
        self.refusal()
        self.assertFalse(self.receipt.exists())

    def test_installed_modified_receipt_refuses_before_writes(self):
        self.success()
        value = json.loads(self.receipt.read_text())
        value['files']['app/core/assisthub_core/server.py']['revision'] = '0'*64
        self.receipt.write_text(json.dumps(value))
        self.refusal()

    def test_installed_missing_payload_entry_refuses(self):
        self.success()
        value = json.loads(self.receipt.read_text())
        del value['files']['app/core/assisthub_core/server.py']
        self.receipt.write_text(json.dumps(value))
        self.refusal()

    def test_installed_modified_source_refuses_even_when_it_can_run(self):
        self.success()
        path = self.root/'app/deploy/mimi_cli/status.py'
        path.write_bytes(path.read_bytes()+b'\n# modified source\n')
        self.refusal()

    def test_independent_distribution_refuses_modified_owned_target(self):
        self.success()
        path = self.root/'app/core/assisthub_core/server.py'
        path.write_bytes(path.read_bytes()+b'\n# edited target\n')
        self.refusal(installed=False)

    def test_modified_owned_file_refuses_installed_removal(self):
        self.success()
        path = self.root/'units/mimi-core.service'
        path.write_bytes(path.read_bytes()+b'\n# edited unit\n')
        before = self.snapshot()
        result = self.cli('uninstall', '--inventory', str(self.receipt), installed=True)
        self.assertNotEqual(result.returncode, 0)
        after = self.snapshot()
        self.assertEqual({name:after[name] for name in before}, before)
        self.assertLessEqual(set(after)-set(before), {'data/core.sqlite3.lock'})

    def test_success_refresh_preserves_unknown_fields_and_captures_new_owned_value(self):
        self.success()
        path = self.root/'config/hermes-projection.json'
        value = json.loads(path.read_text())
        value['model']['runtime_counter'] = 9
        path.write_text(json.dumps(value))
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'new-synthetic'
        self.config.write_text(json.dumps(config))
        self.success(installed=True)
        self.assertEqual(json.loads(path.read_text())['model']['runtime_counter'], 9)
        owned = json.loads(self.receipt.read_text())['files']['config/hermes-projection.json']['owned']
        self.assertNotIn('runtime_counter', json.dumps(owned))
        self.assertEqual(next(i['value'] for i in owned if i['path']==['model','model']), 'new-synthetic')

    def test_first_failure_never_issues_success_receipt(self):
        result = self.cli('install', '--executor', 'fake', '--fake-fail', 'daemon-reload')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(json.loads((self.root/'rollback-install.json').read_text())['state'], 'partial')
        self.success()  # Independent distribution can recover the known partial writes.

    def test_failed_reinstall_preserves_previous_receipt(self):
        self.success()
        original = self.receipt.read_bytes()
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'failed-new-model'
        self.config.write_text(json.dumps(config))
        result = self.cli('install', '--executor', 'fake', '--fake-fail', 'daemon-reload', installed=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertEqual(json.loads((self.root/'rollback-install.json').read_text())['state'], 'partial')

    def test_receipt_root_path_permissions_symlink_and_traversal_refuse(self):
        self.success()
        original = self.receipt.read_bytes()
        for edit in ('root', 'traversal', 'data'):
            obj = json.loads(original)
            if edit == 'root':
                obj['root'] = str(self.base/'other')
            else:
                obj['files']['../outside' if edit=='traversal' else 'data/core.sqlite3'] = {'kind':'bytes','revision':'0'*64}
            self.receipt.write_text(json.dumps(obj))
            self.refusal()
        self.receipt.write_bytes(original)
        self.receipt.chmod(0o666)
        self.refusal()
        self.receipt.chmod(0o600)
        outside = self.base/'outside-receipt'
        outside.write_bytes(original)
        self.receipt.unlink()
        self.receipt.symlink_to(outside)
        self.refusal()
        self.assertEqual(outside.read_bytes(), original)

    def test_missing_or_added_installed_source_refuses(self):
        self.success()
        path = self.root/'app/core/assisthub_core/added.py'
        path.write_text('# unrecognized source\n')
        self.refusal()
        path.unlink()
        (self.root/'app/core/assisthub_core/server.py').unlink()
        self.refusal()

    def test_installed_source_cannot_issue_fresh_receipt_for_other_root(self):
        self.success()
        target = self.base/'other'
        result = self.cli(installed=True, root=target)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(target.exists())

    def test_concurrent_receipt_change_causes_failure_not_success(self):
        from deploy.mimi_cli.install import FakeExecutor, install
        self.success()
        original = self.receipt.read_bytes()
        receipt = self.receipt
        class Change(FakeExecutor):
            def execute(self, effect):
                super().execute(effect)
                if effect == 'enable:mimi-core.service':
                    receipt.write_bytes(original+b' ')
        with self.assertRaises(ValueError):
            install(self.root, self.config, executor=Change())
        self.assertEqual(self.receipt.read_bytes(), original+b' ')

    def test_receipt_write_failure_preserves_previous_receipt(self):
        from deploy.mimi_cli.install import install
        from deploy.mimi_cli.config import write_bytes
        self.success()
        original = self.receipt.read_bytes()
        def fail(path, data, **kwargs):
            if path == self.receipt:
                raise OSError('synthetic-receipt-write-failure')
            return write_bytes(path, data, **kwargs)
        with patch('deploy.mimi_cli.install.write_bytes', side_effect=fail):
            with self.assertRaises(OSError):
                install(self.root, self.config)
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertEqual(json.loads((self.root/'rollback-install.json').read_text())['state'], 'partial')

    def test_missing_projection_receipt_or_owned_leaf_refuses(self):
        self.success()
        original = self.receipt.read_bytes()
        for missing in ('projection', 'leaf'):
            value = json.loads(original)
            if missing == 'projection':
                del value['files']['profiles/synthetic/config.yaml']
            else:
                value['files']['profiles/synthetic/config.yaml']['owned'].pop()
            self.receipt.write_text(json.dumps(value))
            self.refusal()

    def test_executor_modified_owned_bytes_never_get_receipt(self):
        from deploy.mimi_cli.install import FakeExecutor, install
        root = self.root
        class Change(FakeExecutor):
            def execute(self, effect):
                super().execute(effect)
                if effect == 'enable:mimi-core.service':
                    path = root/'app/core/assisthub_core/server.py'
                    path.write_bytes(path.read_bytes()+b'\n# concurrent edit\n')
        with self.assertRaises(ValueError):
            install(self.root, self.config, executor=Change())
        self.assertFalse(self.receipt.exists())

    def test_receipt_publication_exception_revokes_new_receipt(self):
        from deploy.mimi_cli.install import install
        from deploy.mimi_cli.config import write_bytes
        for existing in (False, True):
            if existing:
                self.success()
            original = self.receipt.read_bytes() if self.receipt.exists() else None
            config = json.loads(self.config.read_text())
            config['model']['model'] = 'changed-after-publish-'+str(existing)
            self.config.write_text(json.dumps(config))
            fired = False
            def fail(path, data, **kwargs):
                nonlocal fired
                changed = write_bytes(path, data, **kwargs)
                if path == self.receipt and not fired:
                    fired = True
                    raise OSError('synthetic-post-replace-fsync-failure')
                return changed
            with patch('deploy.mimi_cli.install.write_bytes', side_effect=fail):
                with self.assertRaises(OSError):
                    install(self.root, self.config)
            if original is None:
                self.assertFalse(self.receipt.exists())
            else:
                self.assertEqual(self.receipt.read_bytes(), original)



if __name__ == '__main__':
    unittest.main()
