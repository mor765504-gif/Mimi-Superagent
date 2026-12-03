"""Actual Core bytes; offline restoration never starts a consumer or migration."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, closing, contextmanager
from unittest.mock import patch

from deploy.mimi_cli.config import safe_path
from deploy.mimi_cli.install import install, install_fence


def _install_source(root, config):
    from assisthub_core.store import Store

    install(root, config)
    store = Store(root/'data/core.sqlite3', root/'data/blobs')
    try:
        sha = store.put_blob(b'synthetic retained original', 'text/plain')['sha256']
        store.conn.execute('CREATE TABLE recovery_probe(value TEXT)')
        store.conn.execute("INSERT INTO recovery_probe VALUES ('retained')")
    finally:
        store.close()
    return sha


class RecoveryTests(unittest.TestCase):
    def legacy_source(self):
        """Explicit test-only immutable checkout/archive, supplied by the caller."""
        supplied = os.environ.get('MIMI_TEST_LEGACY_SOURCE')
        if not supplied:
            self.skipTest('optional legacy integration requires MIMI_TEST_LEGACY_SOURCE (12558 source)')
        source = Path(supplied)
        self.assertTrue(source.is_absolute() and source.is_dir(), 'invalid explicit legacy source')
        self.assertTrue((source/'deploy/mimi_cli/config.py').is_file(), 'legacy source package missing')
        return source

    def canonical_artifact_dir(self):
        supplied = os.environ.get('MIMI_TEST_ARTIFACTS')
        logs = Path(supplied)/self._testMethodName/self.base.name if supplied else self.base/'test-artifacts'
        self.assertTrue(logs.is_absolute(), 'test artifact directory must be absolute')
        logs.mkdir(parents=True, exist_ok=True)
        return logs

    def test_unsorted_actual_cli_install_receipt_backup_verify_isolated_restore(self):
        import subprocess
        import sys
        repo = Path(__file__).resolve().parents[3]
        root, snap, target = (self.base/n for n in ('unsorted', 'unsorted-snapshot', 'unsorted-restore'))
        config = json.loads(self.config.read_text())
        config['memory']['bindings'] = {
            'a-later': dict(scope='shared:preferences', read=True, write=False),
            'Z-priority': dict(scope='work:synthetic', read=True, write=True),
        }
        source = self.base/'unsorted.json'; source.write_text(json.dumps(config))
        home = self.base/'home'; home.mkdir(mode=0o700)
        env = dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home), TMPDIR=str(self.base),
            PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
            PYTHONPATH=os.pathsep.join((str(repo/'core'), str(repo))))
        command = [sys.executable, '-m', 'deploy.mimi_cli', 'install', '--root', str(root), '--config', str(source)]
        installed = subprocess.run(command, cwd=home, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=30)
        logs = self.canonical_artifact_dir()
        (logs/'unsorted-install.log').write_text('command='+json.dumps(command)+'\n'+installed.stdout+
            installed.stderr+'\nactual_exit_code='+str(installed.returncode)+'\n')
        self.assertEqual(installed.returncode, 0, installed.stdout+installed.stderr)
        receipt = Path(json.loads(installed.stdout)['ownership_inventory'])
        receipt_bytes = receipt.read_bytes()
        self.assertEqual(json.loads((root/'profiles/synthetic/mimi_memory.json').read_text())['read_scopes'],
                         ['work:synthetic', 'shared:preferences'])
        from assisthub_core.store import Store
        store = Store(root/'data/core.sqlite3', root/'data/blobs')
        try:
            digest = store.put_blob(b'unsorted installation retained blob', 'text/plain')['sha256']
            store.conn.execute('CREATE TABLE canonical_probe(value TEXT)')
            store.conn.execute("INSERT INTO canonical_probe VALUES ('retained new install')")
        finally:
            store.close()
        from deploy.mimi_cli.recovery import backup_core, verify_core_snapshot, restore_core_isolated
        with install_fence(root) as fence:
            backup = backup_core(root, snap, fence=fence)
        self.assertEqual(backup['state'], 'backed_up_core', backup)
        self.assertEqual(verify_core_snapshot(snap)['state'], 'verified_core_snapshot')
        restored = restore_core_isolated(snap, target)
        self.assertEqual(restored['state'], 'restored_offline_core', restored)
        self.assertFalse(restored['full_ready']); self.assertFalse(restored['runtime_activated'])
        with sqlite3.connect((target/'data/core.sqlite3').as_uri()+'?mode=ro', uri=True) as db:
            self.assertEqual(db.execute('SELECT value FROM canonical_probe').fetchall(), [('retained new install',)])
        self.assertEqual((target/'data/blobs'/digest).read_bytes(), b'unsorted installation retained blob')
        self.assertEqual(receipt.read_bytes(), receipt_bytes)
        self.assertEqual(list(home.iterdir()), [])
        (logs/'unsorted-recovery.log').write_text(json.dumps(dict(backup=backup, restored=restored),
            sort_keys=True, indent=2)+'\nactual_exit_code=0\n')

    def test_canonical_receipt_runtime_mutations_block_backup_without_repair(self):
        path = self.root/'profiles/synthetic/mimi_memory.json'
        original, receipt = path.read_bytes(), self.receipt.read_bytes()
        native = json.loads(original)
        self.assertGreater(len(native['read_scopes']), 1)
        edits = (lambda v: v['read_scopes'].reverse(), lambda v: v['read_scopes'].pop(),
            lambda v: v['read_scopes'].append(v['read_scopes'][0]),
            lambda v: v['write_scopes'].append('shared:preferences'),
            lambda v: v.update(owner_ref='foreign'))
        for edit in edits:
            with self.subTest(edit=edit):
                value = json.loads(original); edit(value)
                path.write_text(json.dumps(value))
                changed = path.read_bytes()
                report = self.backup()
                self.assertEqual(report['reason'], 'owned_projection_modified', report)
                self.assertFalse(self.snap.exists())
                self.assertEqual(path.read_bytes(), changed)
                self.assertEqual(self.receipt.read_bytes(), receipt)
                path.write_bytes(original)

    def test_actual_legacy_unsorted_receipt_backup_refuses_without_migration(self):
        import subprocess
        import sys
        repo = self.legacy_source()
        root = self.base/'legacy'
        home = self.base/'home'; home.mkdir(mode=0o700)
        desired = json.loads(self.config.read_text())
        desired['memory']['bindings'] = {
            'a-later': dict(scope='shared:preferences', read=True, write=False),
            'Z-priority': dict(scope='work:synthetic', read=True, write=True),
        }
        config = self.base/'legacy.json'; config.write_text(json.dumps(desired))
        command = [sys.executable, '-m', 'deploy.mimi_cli', 'install', '--root', str(root), '--config', str(config)]
        result = subprocess.run(command, cwd=home, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=30, env=dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home),
            TMPDIR=str(self.base), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PYTHONPATH=str(repo)))
        logs = self.canonical_artifact_dir()
        (logs/'legacy-recovery-install.log').write_text('legacy_source='+str(repo)+'\ncommand='+json.dumps(command)+'\n'+result.stdout+
            result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        receipt = Path(json.loads(result.stdout)['ownership_inventory'])
        receipt_bytes = receipt.read_bytes()
        binding = root/'profiles/synthetic/mimi_memory.json'
        self.assertEqual(json.loads(binding.read_text())['read_scopes'], ['shared:preferences', 'work:synthetic'])
        from assisthub_core.store import Store
        store = Store(root/'data/core.sqlite3', root/'data/blobs')
        store.close()
        before = {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
        from deploy.mimi_cli.recovery import backup_core
        destination = self.base/'legacy-snapshot'
        with install_fence(root) as fence:
            report = backup_core(root, destination, fence=fence)
        self.assertEqual(report['reason'], 'install_inventory_projection_mismatch', report)
        self.assertFalse(destination.exists())
        self.assertEqual(receipt.read_bytes(), receipt_bytes)
        self.assertEqual({str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}, before)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get('MIMI_TEST_TMP'))
        self.base = safe_path(self.temp.name)
        self.root, self.snap, self.target = (self.base/n for n in ('installed','snapshot','restored'))
        desired = json.loads((Path(__file__).resolve().parents[2]/'mimi.example.json').read_text())
        desired['model']['provider'] = 'synthetic'
        self.config = self.base/'desired.json'
        self.config.write_text(json.dumps(desired,sort_keys=True))
        self.sha = _install_source(self.root, self.config)
        self.receipt = self.root.with_name(self.root.name+'.ownership.json')

    def tearDown(self):
        self.temp.cleanup()

    def backup(self):
        from deploy.mimi_cli.recovery import backup_core
        with install_fence(self.root) as fence:
            return backup_core(self.root,self.snap,fence=fence)

    def snapshot(self):
        report = self.backup()
        self.assertEqual(report['state'],'backed_up_core',report)
        return report

    def verify(self):
        from deploy.mimi_cli.recovery import verify_core_snapshot
        return verify_core_snapshot(self.snap)

    def restore(self):
        from deploy.mimi_cli.recovery import restore_core_isolated
        return restore_core_isolated(self.snap,self.target)

    def rewrite_manifest(self, edit):
        path = self.snap/'manifest.json'
        value = json.loads(path.read_text()); edit(value)
        path.write_text(json.dumps(value))

    def test_actual_backup_verify_restore_readonly_no_activation(self):
        receipt = self.receipt.read_bytes()
        db = self.root/'data/core.sqlite3'
        source_bytes = db.read_bytes()
        self.snapshot()
        self.assertEqual(db.read_bytes(), source_bytes)
        self.assertFalse(any(Path(str(db)+s).exists() for s in ('-wal','-shm','-journal')))
        with patch('subprocess.Popen',side_effect=AssertionError('activation')), \
                patch('assisthub_core.store.Store',side_effect=AssertionError('migration')):
            self.assertEqual(self.verify()['state'],'verified_core_snapshot')
            report = self.restore()
        self.assertEqual(report['state'],'restored_offline_core',report)
        for key,value in dict(scope='core_only',full_ready=False,runtime_activated=False,activation_status='blocked').items():
            self.assertEqual(report[key],value)
        self.assertNotIn('quarantine',report)
        with sqlite3.connect((self.target/'data/core.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
            self.assertEqual(db.execute('SELECT value FROM recovery_probe').fetchall(),[('retained',)])
        self.assertEqual((self.target/'data/blobs'/self.sha).read_bytes(),b'synthetic retained original')
        self.assertEqual(self.receipt.read_bytes(),receipt)
        self.assertEqual(set(p.name for p in self.target.iterdir()),{'data'})
        from deploy.mimi_cli.recovery import _memory_contract
        contract = _memory_contract()
        if contract is not None:
            from assisthub_core.memory_service import preflight_host_memory
            restored_db = self.target/'data/core.sqlite3'
            self.assertEqual(report['control_outputs'], contract.outputs(restored_db))
            # Successful offline byte restoration cannot admit a live host.
            with self.assertRaisesRegex(ValueError, 'memory_continuity_missing'):
                preflight_host_memory(restored_db, self.target/'data/blobs', adopt=True)

    def test_core_round_trip_with_literal_uri_characters_in_all_paths(self):
        from deploy.mimi_cli.recovery import backup_core, restore_core_isolated, verify_core_snapshot
        for literal in ('#', '%2F', '?mode=rw'):
            with self.subTest(literal=literal):
                parent = self.base / f'parent{literal}literal'
                parent.mkdir(mode=0o700)
                root, snapshot, target = (parent / name for name in ('installed', 'snapshot', 'restored'))
                sha = _install_source(root, self.config)
                db = root/'data/core.sqlite3'
                original = db.read_bytes()
                with install_fence(root) as fence:
                    backed_up = backup_core(root, snapshot, fence=fence)
                self.assertEqual(backed_up['state'], 'backed_up_core', backed_up)
                verified = verify_core_snapshot(snapshot)
                self.assertEqual(verified['state'], 'verified_core_snapshot', verified)
                self.assertEqual(verified['fingerprint'], backed_up['fingerprint'])
                restored = restore_core_isolated(snapshot, target)
                self.assertEqual(restored['state'], 'restored_offline_core', restored)
                restored_db = target/'data/core.sqlite3'
                with closing(sqlite3.connect(restored_db.as_uri()+'?mode=ro&immutable=1', uri=True)) as conn:
                    self.assertEqual(conn.execute('SELECT value FROM recovery_probe').fetchall(), [('retained',)])
                self.assertEqual((target/'data/blobs'/sha).read_bytes(), b'synthetic retained original')
                self.assertEqual(db.read_bytes(), original)
                self.assertEqual(verify_core_snapshot(snapshot), verified)
                for database in (db, snapshot/'core.db', restored_db):
                    for suffix in ('-wal', '-shm', '-journal'):
                        self.assertFalse(database.with_name(database.name + suffix).exists())
                self.assertEqual(list(parent.glob('.core-*')), [])

    def test_offline_memory_controls_refuse_before_seed_in_both_scopes(self):
        from deploy.mimi_cli import recovery
        from assisthub_core import backup
        from adapters.lark_status.state import StateStore, empty_state
        state = self.root/'lark/state.json'
        store = StateStore(state)
        with store.locked(): store.save(empty_state())
        contract = recovery._memory_contract()
        db = self.root/'data/core.sqlite3'
        controls = (contract.paths(db) if contract is not None else
                    tuple(Path(str(db)+s) for s in ('.memory-authority.json','.memory-control.json')))
        before = db.read_bytes()
        for control in controls:
            for dangling in (False, True):
                with self.subTest(control=control.name, dangling=dangling):
                    if dangling: control.symlink_to(self.base/'absent-control')
                    else: control.write_bytes(b'current host control')
                    try:
                        for scope in ('core_only', 'core_lark'):
                            with install_fence(self.root) as fence, patch.object(backup,'snapshot') as snapshot:
                                report = (recovery.backup_core(self.root,self.snap,fence=fence) if scope=='core_only' else
                                    recovery.backup_core_lark(self.root,self.snap,fence=fence,
                                        lark_state=state,lark_chat_id='oc_chat'))
                            snapshot.assert_not_called()
                            self.assertEqual(report['state'],'failed',report)
                            self.assertEqual(report['reason'], 'memory_current_authority_unavailable'
                                if contract is not None else 'memory_current_authority_contract_missing',report)
                            self.assertFalse(self.snap.exists())
                            self.assertEqual(db.read_bytes(),before)
                            self.assertEqual(control.is_symlink(),dangling)
                            if not dangling:self.assertEqual(control.read_bytes(),b'current host control')
                    finally:control.unlink()
        self.assertEqual(set(self.base.glob('.core*backup-*')),set())

    def test_offline_memory_control_appearing_during_snapshot_refuses_publication(self):
        from deploy.mimi_cli import recovery
        from assisthub_core import backup
        from adapters.lark_status.state import StateStore, empty_state
        state = self.root/'lark/state.json'
        store = StateStore(state)
        with store.locked(): store.save(empty_state())
        db = self.root/'data/core.sqlite3'
        control = Path(str(db)+'.memory-control.json')
        actual = backup.snapshot
        observed = []
        def race(*args, **kwargs):
            result = actual(*args, **kwargs)
            observed.append(args[0])
            control.write_bytes(b'concurrent host control')
            return result
        for scope in ('core_only','core_lark'):
            with self.subTest(scope=scope):
                try:
                    with install_fence(self.root) as fence, patch.object(backup,'snapshot',side_effect=race):
                        report = (recovery.backup_core(self.root,self.snap,fence=fence) if scope=='core_only' else
                            recovery.backup_core_lark(self.root,self.snap,fence=fence,
                                lark_state=state,lark_chat_id='oc_chat'))
                    self.assertEqual(report['state'],'failed',report)
                    self.assertEqual(report['reason'], 'memory_current_authority_unavailable'
                        if recovery._memory_contract() is not None else 'memory_current_authority_contract_missing',report)
                    self.assertFalse(self.snap.exists())
                    self.assertEqual(control.read_bytes(),b'concurrent host control')
                finally:control.unlink(missing_ok=True)
        self.assertEqual(len(observed),2)

    def test_missing_and_corrupt_blob_backup_no_published_success(self):
        path = self.root/'data/blobs'/self.sha
        for data in (None,b'corrupt'):
            with self.subTest(data=data):
                if path.exists():path.unlink()
                if data is not None:path.write_bytes(data)
                self.assertEqual(self.backup()['state'],'failed')
                self.assertFalse(self.snap.exists())

    def test_invalid_source_reference_never_escapes(self):
        with sqlite3.connect(self.root/'data/core.sqlite3') as db:
            db.execute('UPDATE blobs SET sha256=?',('../../outside',))
        db.close()
        self.assertEqual(self.backup()['reason'],'core_blob_references_invalid')
        self.assertFalse(self.snap.exists())

    def test_missing_blob_verify_before_restore_target_creation(self):
        self.snapshot(); (self.snap/'blobs'/self.sha).unlink()
        self.assertEqual(self.restore()['state'],'failed')
        self.assertFalse(self.target.exists())

    def test_corrupt_blob_verify_refuses(self):
        self.snapshot(); (self.snap/'blobs'/self.sha).write_bytes(b'corrupt')
        self.assertEqual(self.verify()['state'],'failed')

    def test_extra_manifest_reference_and_extra_blob_each_refuse(self):
        self.snapshot()
        extra = hashlib.sha256(b'extra').hexdigest()
        (self.snap/'blobs'/extra).write_bytes(b'extra')
        self.assertEqual(self.verify()['state'],'failed')
        self.rewrite_manifest(lambda m:m['blobs'].append(extra))
        self.assertEqual(self.verify()['state'],'failed')

    def test_duplicate_and_traversal_manifest_refs_refuse(self):
        self.snapshot()
        for refs in ([self.sha,self.sha],['../outside']):
            with self.subTest(refs=refs):
                self.rewrite_manifest(lambda m:m.update(blobs=refs))
                self.assertEqual(self.verify()['state'],'failed')

    def test_manifest_count_mismatch_and_unknown_field_refuse(self):
        self.snapshot()
        self.rewrite_manifest(lambda m:m['row_counts'].update(recovery_probe=91))
        self.assertEqual(self.verify()['state'],'failed')
        self.rewrite_manifest(lambda m:m.update(authority=True))
        self.assertEqual(self.verify()['state'],'failed')

    def test_newer_and_older_schema_refuse_no_migration(self):
        from assisthub_core import contracts
        self.snapshot()
        for version in (contracts.SCHEMA_VERSION+1,contracts.SCHEMA_VERSION-1):
            with self.subTest(version=version):
                with sqlite3.connect(self.snap/'core.db') as db:
                    db.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'",(str(version),))
                db.close()
                self.assertEqual(self.restore()['reason'],'core_schema_incompatible')
                self.rewrite_manifest(lambda m:m.update(schema_version=version))
                self.assertEqual(self.restore()['reason'],'core_manifest_incompatible')
                self.rewrite_manifest(lambda m:m.update(schema_version=contracts.SCHEMA_VERSION))
                self.assertFalse(self.target.exists())

    def test_existing_empty_or_user_target_preserved(self):
        self.snapshot(); self.target.mkdir(mode=0o700)
        self.assertEqual(self.restore()['state'],'failed')
        self.assertTrue(self.target.is_dir())
        (self.target/'user-data').write_bytes(b'keep')
        self.assertEqual(self.restore()['state'],'failed')
        self.assertEqual((self.target/'user-data').read_bytes(),b'keep')

    def test_source_package_and_target_symlinks_refuse(self):
        self.snapshot()
        outside=self.base/'outside';outside.write_bytes(b'keep')
        blob=self.snap/'blobs'/self.sha;blob.unlink();blob.symlink_to(outside)
        self.assertEqual(self.verify()['reason'],'unsafe_path')
        blob.unlink();blob.write_bytes(b'synthetic retained original')
        self.target.symlink_to(self.root,target_is_directory=True)
        self.assertEqual(self.restore()['reason'],'unsafe_path')
        self.assertEqual(outside.read_bytes(),b'keep')

    def test_actual_core_fence_contention_refuses_before_snapshot(self):
        with (self.root/'data/core.sqlite3.lock').open('a+b') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assertEqual(self.backup()['state'],'failed')
        self.assertFalse(self.snap.exists())

    def test_inactive_or_wrong_install_fence_refuses(self):
        from deploy.mimi_cli.recovery import backup_core
        with install_fence(self.root) as fence:pass
        self.assertEqual(backup_core(self.root,self.snap,fence=fence)['state'],'failed')
        other=self.base/'other';other.mkdir(mode=0o700)
        with install_fence(other) as wrong:
            self.assertEqual(backup_core(self.root,self.snap,fence=wrong)['reason'],'active_install_fence_required')
        self.assertFalse(self.snap.exists())

    def test_modified_owned_source_and_missing_receipt_refuse(self):
        owned=self.root/'app/deploy/mimi_cli/status.py'
        original=owned.read_bytes();owned.write_bytes(original+b'\n# edited\n')
        self.assertEqual(self.backup()['state'],'failed')
        owned.write_bytes(original);self.receipt.unlink()
        self.assertEqual(self.backup()['state'],'failed')
        self.assertFalse(self.snap.exists())

    def test_existing_destination_and_inside_root_refuse(self):
        from deploy.mimi_cli.recovery import backup_core
        self.snap.mkdir(mode=0o700);(self.snap/'user-data').write_bytes(b'keep')
        self.assertEqual(self.backup()['state'],'failed')
        self.assertEqual((self.snap/'user-data').read_bytes(),b'keep')
        with install_fence(self.root) as fence:
            report=backup_core(self.root,self.root/'snapshot',fence=fence)
        self.assertEqual(report['state'],'failed')

    def test_runtime_socket_refuses_even_with_fence(self):
        sock=socket.socket(socket.AF_UNIX)
        try:
            sock.bind(str(self.root/'run/host.sock'))
            self.assertEqual(self.backup()['state'],'failed')
        finally:sock.close()
        self.assertFalse(self.snap.exists())

    def test_actual_snapshot_write_failure_no_partial_success(self):
        from assisthub_core.backup import snapshot
        def fail(*args):
            snapshot(*args)
            raise OSError('synthetic post-write failure')
        with patch('assisthub_core.backup.snapshot',side_effect=fail):
            self.assertEqual(self.backup()['state'],'failed')
        self.assertFalse(self.snap.exists())
        self.assertEqual(set(self.base.glob('.core-backup-*')),set())

    def test_backup_publication_failure_removes_only_own_files(self):
        original=os.link
        def fail(src,dst,*args,**kwargs):
            if Path(dst)==self.snap/'manifest.json':raise OSError('synthetic publication failure')
            return original(src,dst,*args,**kwargs)
        with patch('os.link',side_effect=fail):
            self.assertEqual(self.backup()['state'],'failed')
        self.assertFalse(self.snap.exists())

    def test_restore_api_failure_cleanup_no_target_success(self):
        self.snapshot()
        with patch('assisthub_core.backup.restore',return_value=False):
            self.assertEqual(self.restore()['state'],'failed')
        self.assertFalse(self.target.exists())

    def test_concurrent_target_creation_during_restore_preserved(self):
        self.snapshot()
        from deploy.mimi_cli.recovery import verify_core_snapshot
        def racing(*args):
            result=verify_core_snapshot(*args)
            self.target.mkdir(mode=0o700)
            (self.target/'user-data').write_bytes(b'keep')
            return result
        with patch('deploy.mimi_cli.recovery.verify_core_snapshot',side_effect=racing):
            self.assertEqual(self.restore()['state'],'failed')
        self.assertEqual((self.target/'user-data').read_bytes(),b'keep')

    def test_unresolved_offline_sidecars_refuse_without_mutation(self):
        from deploy.mimi_cli import recovery
        self.snapshot()
        for suffix in ('-wal', '-shm', '-journal'):
            with self.subTest(suffix=suffix):
                source = self.root/'data'/('core.sqlite3' + suffix)
                sidecar = self.snap/('core.db' + suffix)
                source.write_bytes(b'unresolved source state')
                sidecar.symlink_to(self.base/'absent')
                try:
                    with patch.object(recovery, '_database') as read_db:
                        with install_fence(self.root) as fence:
                            backed_up = recovery.backup_core(self.root, self.base/'second-snapshot', fence=fence)
                        self.assertEqual(backed_up['reason'], 'core_source_journal_unresolved', backed_up)
                        restored = self.restore()
                        self.assertEqual(restored['reason'], 'core_snapshot_unrecognized_files', restored)
                        read_db.assert_not_called()
                    self.assertEqual(source.read_bytes(), b'unresolved source state')
                    self.assertTrue(sidecar.is_symlink())
                    self.assertFalse((self.base/'second-snapshot').exists())
                    self.assertFalse(self.target.exists())
                finally:
                    source.unlink()
                    sidecar.unlink()

    def test_source_dangling_sidecar_refuses(self):
        (self.root/'data/core.sqlite3-journal').symlink_to(self.base/'absent')
        report = self.backup()
        self.assertEqual(report['reason'], 'core_source_journal_unresolved', report)
        self.assertFalse(self.snap.exists())

    def test_aggregate_limit_checked_for_database_before_restore_or_backup(self):
        from deploy.mimi_cli import recovery
        self.snapshot()
        with patch.object(recovery, 'MAX_PACKAGE_BYTES', 1), patch.object(recovery, '_database') as read_db:
            report = self.restore()
            self.assertEqual(report['reason'], 'core_snapshot_size_limit', report)
            with install_fence(self.root) as fence:
                report = recovery.backup_core(self.root, self.base/'second-snapshot', fence=fence)
            self.assertEqual(report['reason'], 'core_snapshot_size_limit', report)
            read_db.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertFalse((self.base/'second-snapshot').exists())

    def test_aliased_destination_inside_source_refuses(self):
        from deploy.mimi_cli.recovery import backup_core
        alias = Path('/' + str(self.root)) / 'nested-backup'
        with install_fence(self.root) as fence:
            report = backup_core(self.root, alias, fence=fence)
        self.assertEqual(report['reason'], 'isolated_destination_required', report)
        self.assertFalse(alias.exists())

    def test_post_publication_restore_error_rolls_back_data_and_retains_quarantine(self):
        from deploy.mimi_cli import recovery
        self.snapshot()
        self.target = self.base/'restore#%2F?'
        verified = self.verify()
        db = self.target/'data/core.sqlite3'
        original_outputs = recovery._memory_outputs
        publication_verified = []

        def fail_after_publication(contract, path):
            if not publication_verified:
                self.assertEqual(path, db)
                self.assertTrue(db.is_file())
                self.assertTrue((self.target/'data/blobs'/self.sha).is_file())
                publication_verified.append(path)
                raise OSError('synthetic control output readback failure')
            return original_outputs(contract, path)

        with patch.object(recovery, '_memory_outputs', side_effect=fail_after_publication) as read_outputs:
            report = self.restore()
        self.assertEqual(read_outputs.call_count, 2)
        self.assertEqual(report['state'], 'failed', report)
        self.assertEqual(report['reason'], 'OSError', report)
        self.assertFalse(db.exists())
        self.assertFalse((self.target/'data/blobs').exists())
        marker = db.with_name(db.name + '.memory-control.json')
        self.assertEqual(json.loads(marker.read_bytes())['state'], 'QUARANTINED')
        self.assertEqual([entry['path'] for entry in report['control_outputs']], [str(marker)])
        self.assertTrue(report['cleanup_required'])
        self.assertEqual(self.verify(), verified)
        self.assertEqual(list(self.base.glob('.core-restore-*')), [])

    def test_actual_source_change_during_snapshot_refuses_publication(self):
        from assisthub_core.backup import snapshot
        def changed(*args):
            value=snapshot(*args)
            with sqlite3.connect(self.root/'data/core.sqlite3') as db:
                db.execute("INSERT INTO recovery_probe VALUES ('later write')")
            db.close()
            return value
        with patch('assisthub_core.backup.snapshot',side_effect=changed):
            self.assertEqual(self.backup()['state'],'failed')
        self.assertFalse(self.snap.exists())
        with sqlite3.connect(self.root/'data/core.sqlite3') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM recovery_probe').fetchone()[0],2)

    def test_unexpected_package_file_refuses(self):
        self.snapshot(); (self.snap/'extra').write_bytes(b'unknown')
        self.assertEqual(self.verify()['state'],'failed')

    def test_restore_false_success_api_without_bytes_refuses(self):
        self.snapshot()
        with patch('assisthub_core.backup.restore',return_value=True):
            self.assertEqual(self.restore()['state'],'failed')
        self.assertFalse(self.target.exists())

    def test_core_restore_refusal_preserves_concurrent_database(self):
        self.snapshot()
        from assisthub_core.backup import restore
        def race(snapshot,db,blobs):
            Path(db).write_bytes(b'concurrent user database')
            return restore(snapshot,db,blobs)
        with patch('assisthub_core.backup.restore',side_effect=race):
            report=self.restore()
        self.assertEqual(report['state'],'failed')
        self.assertTrue(report['cleanup_required'])
        self.assertEqual((self.target/'data/core.sqlite3').read_bytes(),b'concurrent user database')

    def test_publication_failure_preserves_unowned_concurrent_file(self):
        original=os.link
        def race(src,dst,*args,**kwargs):
            if Path(dst)==self.snap/'manifest.json':
                (self.snap/'user-data').write_bytes(b'keep')
                raise OSError('synthetic concurrent publication failure')
            return original(src,dst,*args,**kwargs)
        with patch('os.link',side_effect=race):
            report=self.backup()
        self.assertEqual(report['state'],'failed')
        self.assertTrue(report['cleanup_required'])
        self.assertEqual((self.snap/'user-data').read_bytes(),b'keep')
        self.assertFalse((self.snap/'manifest.json').exists())


class CoreLarkRecoveryTests(unittest.TestCase):
    setUp = RecoveryTests.setUp
    tearDown = RecoveryTests.tearDown

    def state_file(self):
        from adapters.lark_status.state import StateStore, empty_state
        state = empty_state()
        state.update(current={'message_id':'om_unknown','unknown':True},
            pending_notification={'uuid':'original','card':{'body':'opaque'},'as_of':'old'},
            briefs={'2026-09-23':{'outcome':'unknown','card':{'original':True},'revision':'r',
                'chat_id':'oc_chat','uuid':'bound','first_attempt_at':'2026-09-23T00:00:00+00:00',
                'retry_deadline':'2026-09-23T01:00:00+00:00'}},
            brief_tests={'oc_chat':{'outcome':'unknown'}},
            brief_last_success={'oc_chat':{'revision':'old','message_id':'om_old'}},
            extension={'opaque':True})
        path=self.root/'lark/state.json'
        store=StateStore(path)
        with store.locked(): store.save(state)
        return path,state

    def snapshot_lark(self, path):
        from deploy.mimi_cli.recovery import backup_core_lark
        with install_fence(self.root) as fence:
            return backup_core_lark(self.root,self.snap,fence=fence,lark_state=path,lark_chat_id='oc_chat')

    def test_final_core_publication_requires_durable_lark_guard_first(self):
        from deploy.mimi_cli.recovery import restore_core_lark_isolated
        from adapters.lark_status.state import StateStore
        from assisthub_core import backup
        path,_=self.state_file();self.snapshot_lark(path)
        actual=backup.restore
        observed=[]
        def guarded(snapshot,db,blobs):
            if Path(db)==self.target/'data/core.sqlite3':
                store=StateStore(self.target/'lark/state.json')
                self.assertIsNotNone(store.restore_receipt(store.load()))
                self.assertFalse((self.target/'recovery-complete.json').exists())
                observed.append(str(db))
            return actual(snapshot,db,blobs)
        with patch.object(backup,'restore',side_effect=guarded):
            result=restore_core_lark_isolated(self.snap,self.target)
        self.assertEqual(result['state'],'restored_offline_core_lark',result)
        self.assertEqual(observed,[str(self.target/'data/core.sqlite3')])
        self.assertTrue((self.target/'recovery-complete.json').is_file())

    def test_lark_guard_data_completion_failures_never_publish_success(self):
        from datetime import datetime, timezone
        from deploy.mimi_cli import recovery
        from assisthub_core import backup
        from adapters.lark_status.state import StateStore, RECOVERY_MARKER, RECOVERY_RECEIPT
        path,_=self.state_file()
        self.assertEqual(self.snapshot_lark(path)['state'],'backed_up_core_lark')
        base_target=self.target
        for phase in ('before_state','before_data','after_data','before_completion','after_completion'):
            with self.subTest(phase=phase):
                self.target=base_target.with_name(base_target.name+'-'+phase)
                write,sync,restore=recovery._write_bytes,recovery._sync,backup.restore
                unlink=Path.unlink
                injected=[]
                def assert_guarded():
                    if not (self.target/'data/core.sqlite3').exists():return
                    contract=recovery._memory_contract()
                    if contract is not None:
                        # Every visible B04 DB must retain its final-path fence.
                        self.assertEqual(len(contract.outputs(self.target/'data/core.sqlite3')),1)
                    self.assertTrue((self.target/RECOVERY_RECEIPT).is_file())
                    store=StateStore(self.target/'lark/state.json');state=store.load()
                    if RECOVERY_MARKER in state:
                        self.assertIsNotNone(store.restore_receipt(state))
                    else:
                        # Data cleanup may remove state while an unclaimed Core
                        # DB remains. The retained receipt must fail closed.
                        self.assertFalse(store.path.exists())
                        with self.assertRaisesRegex(ValueError,'^recovery_guard_missing_or_corrupt$'):
                            store.restore_receipt(state)
                    self.assertIn(store.recovery_check(state,'oc_chat',datetime.now(timezone.utc),kind='refresh'),
                        ('recovery_old_effects_unresolved','recovery_guard_or_current_authority_unavailable'))
                def fail(reason):
                    injected.append(phase)
                    raise OSError(reason)
                def failing_write(p,raw,owned):
                    if phase=='before_state' and Path(p)==self.target/'lark/state.json':fail('state_failure')
                    if phase=='before_completion' and Path(p)==self.target/'recovery-complete.json':fail('completion_failure')
                    return write(p,raw,owned)
                def failing_restore(snapshot,db,blobs):
                    self.assertEqual(Path(db),self.target/'data/core.sqlite3')
                    store=StateStore(self.target/'lark/state.json')
                    self.assertIsNotNone(store.restore_receipt(store.load()))
                    self.assertFalse((self.target/'recovery-complete.json').exists())
                    if phase=='before_data':fail('data_failure')
                    result=restore(snapshot,db,blobs)
                    self.assertIs(result,True)
                    assert_guarded()
                    if phase=='after_data':fail('post_data_failure')
                    return result
                def failing_sync(p):
                    sync(p)
                    if phase=='after_completion' and (self.target/'recovery-complete.json').exists():
                        (self.target/'concurrent-user').write_bytes(b'keep')
                        fail('post_completion_failure')
                def guarded_unlink(p,*args,**kwargs):
                    watched=p.is_relative_to(self.target)
                    if watched:assert_guarded()
                    result=unlink(p,*args,**kwargs)
                    if watched:assert_guarded()
                    return result
                cleanup=recovery._cleanup
                def guarded_cleanup(owned):
                    self.assertFalse(any(str(p).endswith(('.memory-authority.json','.memory-control.json')) for p in owned))
                    return cleanup(owned)
                with patch.object(recovery,'_write_bytes',side_effect=failing_write),\
                     patch.object(recovery,'_sync',side_effect=failing_sync),\
                     patch.object(recovery,'_cleanup',side_effect=guarded_cleanup),\
                     patch.object(backup,'restore',side_effect=failing_restore),\
                     patch.object(Path,'unlink',guarded_unlink):
                    report=recovery.restore_core_lark_isolated(self.snap,self.target)
                self.assertEqual(injected,[phase])
                self.assertEqual(report['state'],'failed',report)
                self.assertFalse(report['full_ready']);self.assertFalse(report['runtime_activated'])
                self.assertEqual(report['activation_status'],'blocked')
                self.assertFalse((self.target/'recovery-complete.json').exists())
                assert_guarded()
                if phase=='after_data':
                    self.assertTrue((self.target/'data/core.sqlite3').is_file())
                    self.assertFalse((self.target/'lark/state.json').exists())
                    self.assertTrue(report['cleanup_required'])
                    self.assertEqual(report['retained_guard_paths'],[str(self.target/RECOVERY_RECEIPT)])
                if phase=='after_completion':self.assertEqual((self.target/'concurrent-user').read_bytes(),b'keep')
        self.target=base_target

    def test_real_combined_snapshot_exact_state_verify_restore_guard(self):
        from deploy.mimi_cli.recovery import verify_core_lark_snapshot,restore_core_lark_isolated
        path,state=self.state_file(); raw=path.read_bytes()
        report=self.snapshot_lark(path)
        self.assertEqual(report['state'],'backed_up_core_lark',report)
        self.assertEqual((self.snap/'lark-state.json').read_bytes(),raw)
        self.assertEqual(verify_core_lark_snapshot(self.snap)['state'],'verified_core_lark_snapshot')
        restored=restore_core_lark_isolated(self.snap,self.target)
        self.assertEqual(restored['state'],'restored_offline_core_lark',restored)
        result=json.loads((self.target/'lark/state.json').read_text())
        self.assertEqual({k:v for k,v in result.items() if k!='_recovery_restore'},state)
        self.assertTrue((self.target/'recovery-restore.json').is_file())
        self.assertEqual((self.target/'data/blobs'/self.sha).read_bytes(),b'synthetic retained original')
        self.assertFalse(restored['runtime_activated']);self.assertEqual(restored['activation_status'],'blocked')
        self.assertEqual(path.read_bytes(),raw)

    def test_state_corruption_and_existing_target_verify_before_create(self):
        from deploy.mimi_cli.recovery import restore_core_lark_isolated
        path,_=self.state_file();self.assertEqual(self.snapshot_lark(path)['state'],'backed_up_core_lark')
        (self.snap/'lark-state.json').write_text('{}')
        self.assertEqual(restore_core_lark_isolated(self.snap,self.target)['state'],'failed')
        self.assertFalse(self.target.exists())
        self.target.mkdir(mode=0o700);(self.target/'user').write_bytes(b'keep')
        self.assertEqual(restore_core_lark_isolated(self.snap,self.target)['state'],'failed')
        self.assertEqual((self.target/'user').read_bytes(),b'keep')

    def test_install_state_core_lock_contention_and_no_rpc(self):
        from deploy.mimi_cli.recovery import backup_core_lark
        path,_=self.state_file()
        for lock_path in (Path(str(path)+'.lock'),self.root/'data/core.sqlite3.lock'):
            with lock_path.open('a+b') as handle:
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertEqual(self.snapshot_lark(path)['state'],'failed')
                self.assertFalse(self.snap.exists())
        with install_fence(self.root) as fence: pass
        self.assertEqual(backup_core_lark(self.root,self.snap,fence=fence,lark_state=path,
            lark_chat_id='oc_chat')['state'],'failed')
        from assisthub_core.backup import snapshot
        observed=[]
        def fenced_snapshot(*args):
            for lock_path in (self.root/'.install.lock',Path(str(path)+'.lock'),self.root/'data/core.sqlite3.lock'):
                with lock_path.open('a+b') as fd:
                    with self.assertRaises(BlockingIOError):fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    observed.append(str(lock_path))
            return snapshot(*args)
        with patch('assisthub_core.core_protocol.CoreClient.tool',side_effect=AssertionError('RPC under lock')), \
                patch('assisthub_core.backup.snapshot',side_effect=fenced_snapshot):
            self.assertEqual(self.snapshot_lark(path)['state'],'backed_up_core_lark')
        self.assertEqual(len(observed),3)

    def test_failed_combined_publication_no_complete_snapshot(self):
        path,_=self.state_file();actual=os.link
        reached=[]
        def fail(src,dst,*args,**kwargs):
            if Path(dst)==self.snap/'recovery.json':
                reached.append(str(dst));raise OSError('synthetic publication failure')
            return actual(src,dst,*args,**kwargs)
        with patch('os.link',side_effect=fail):
            report=self.snapshot_lark(path)
        self.assertEqual(report['state'],'failed',report);self.assertFalse(self.snap.exists())
        self.assertEqual(len(reached),1);self.assertEqual(report['reason'],'OSError')

    def test_combined_restore_guard_publication_failure_no_success_preserves_unowned(self):
        from deploy.mimi_cli.recovery import restore_core_lark_isolated
        path,_=self.state_file();self.assertEqual(self.snapshot_lark(path)['state'],'backed_up_core_lark')
        def fail(*args,**kwargs):
            (self.target/'user-concurrent').write_bytes(b'preserve')
            raise OSError('synthetic guard publication failure')
        with patch('adapters.lark_status.state.write_recovery_json',side_effect=fail):
            result=restore_core_lark_isolated(self.snap,self.target)
        self.assertEqual(result['state'],'failed',result);self.assertTrue(result['cleanup_required'])
        self.assertEqual((self.target/'user-concurrent').read_bytes(),b'preserve')
        self.assertFalse((self.target/'recovery-restore.json').exists())
        self.assertFalse((self.target/'data/core.sqlite3').exists())

    def test_combined_state_symlink_and_malformed_json_refuse_no_publication(self):
        path,_=self.state_file();raw=path.read_bytes()
        other=self.base/'outside';other.write_bytes(raw)
        path.unlink();path.symlink_to(other)
        self.assertEqual(self.snapshot_lark(path)['state'],'failed');self.assertFalse(self.snap.exists())
        path.unlink();path.write_bytes(b'{"version":1,"version":1}')
        self.assertEqual(self.snapshot_lark(path)['state'],'failed');self.assertFalse(self.snap.exists())


class ContractMemoryFake:
    """Explicit B04 contract fake; never production default resolution."""
    def snapshot(self, db, blobs, destination):
        from assisthub_core import backup
        # This offline fake isolates readonly WAL sidecars. Live production
        # snapshots use B04's original-path-bound guard, never this alias.
        with tempfile.TemporaryDirectory(dir=Path(destination).parent) as tmp:
            seed=Path(tmp)/'seed.db';os.link(db,seed)
            return backup.snapshot(seed, blobs, destination)

    def restore(self, snapshot, db, blobs):
        from assisthub_core import backup
        from deploy.mimi_cli.recovery import _write_bytes, _memory_contract
        # B04 owns exclusive marker publication BEFORE its DB link and refuses
        # every pre-existing continuity leaf. Only the legacy Core needs a fake.
        if _memory_contract() is None:
            marker=Path(str(db)+'.memory-control.json')
            _write_bytes(marker,json.dumps(dict(store_id=str(db),store_epoch='a'*32,
                recovery_id='b'*32,state='QUARANTINED')).encode(),{})
        return backup.restore(snapshot, db, blobs)

    def outputs(self, db):
        from deploy.mimi_cli.recovery import CoreMemoryContract
        return CoreMemoryContract(lambda p:(Path(str(p)+'.memory-authority.json'),
            Path(str(p)+'.memory-control.json')),lambda p:None).outputs(db)


class DomainContractFake:
    """Seven explicitly injected local contracts, not real domain acceptance."""
    def __init__(self, name, data_root, control_root, *, core_contract=None):
        self.name,self.data_root,self.control_root=name,data_root,control_root
        self.core_contract=core_contract
        self.epoch='old-'+name;self.state='READY';self.authority='current'
        self.proofs={k:True for k in ('coverage_complete','uncertain_effects_preserved',
                                     'withdrawals_preserved','eligible_new_operation')}
        self.events=[];self.activated=False;self.stale=False;self.admission_failure=False

    def status(self):
        blockers=(['mm_recovery_quarantined']
                  if self.name=='multimodal' and self.state=='READY_TO_ACTIVATE' else [])
        return dict(store_id='store-'+self.name,store_epoch=self.epoch,state=self.state,
                    authority_state=self.authority if self.state!='QUARANTINED' else 'current',blockers=blockers,**self.proofs)

    @contextmanager
    def snapshot_fence(self, *, recovery_id, expected_epoch, mode, deadline):
        if expected_epoch!=self.epoch:raise ValueError('stale_epoch')
        with (self.control_root/'writer.lock').open('a+b') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield object()

    def snapshot_manifest(self,ticket):
        files={p.name:dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),size=p.stat().st_size)
               for p in self.data_root.iterdir() if p.is_file()}
        return dict(contract='b14-domain/1',domain=self.name,store_id='store-'+self.name,
                    store_epoch=self.epoch,files=files,uncertain_attempts=['attempt-UNKNOWN'])

    def begin_restore(self, *, recovery_id, snapshot_manifest):
        if self.admission_failure:raise ValueError('host_binding_revoked')
        self.state='QUARANTINED';self.epoch='new-'+self.name
        self.events.append('quarantine')
        self.ticket=object()
        return self.ticket

    def restore_copy(self,ticket,logical_name,source_path):
        from deploy.mimi_cli.recovery import _write_bytes
        self.events.append('copy')
        _write_bytes(self.data_root/logical_name,Path(source_path).read_bytes(),{})

    def reconcile(self,ticket):
        self.state='READY_TO_ACTIVATE';self.events.append('reconcile')
        self.receipt=object()
        return self.receipt

    def activate(self,ticket):
        if ticket is not self.receipt:raise ValueError('mm_invalid_ready_receipt')
        self.events.append('eligible_new_operation');self.state='READY';self.activated=True
        result=self.status()
        if self.stale:self.epoch+='-changed'
        return result

    def abort(self,ticket):
        # B05 invalidates restore admission on activation; a ready receipt is
        # never a substitute for a live RestoreTicket in this contract fake.
        if ticket is not self.ticket or self.activated:raise ValueError('mm_invalid_restore_ticket')
        self.state='QUARANTINED';self.events.append('abort')


class RevertibleDomainContractFake(DomainContractFake):
    def quarantine(self,receipt):
        if receipt is not self.receipt:raise ValueError('invalid_quarantine_receipt')
        self.state='QUARANTINED';self.events.append('postactivation_quarantine')


class QuarantinableMMGuardFake(DomainContractFake):
    """B05 receipt identity, epoch revocation and idempotency; no real MM proof."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.latest=None;self.revoked_epoch=None;self.leases={};self.busy=False
        self.quarantine_calls=0

    def activate(self, receipt):
        result=super().activate(receipt)
        self.latest=receipt;self.active_epoch=self.epoch;self.revoked_epoch=None
        self.leases={'synthetic-lease':object()}
        return result

    def quarantine(self, receipt):
        self.quarantine_calls+=1
        if receipt is not self.latest or self.latest is None:
            raise ValueError('mm_invalid_quarantine_receipt')
        if self.busy:raise ValueError('mm_snapshot_busy')
        if self.epoch!=(self.revoked_epoch or self.active_epoch):
            raise ValueError('mm_quarantine_epoch_changed')
        if self.state!=('QUARANTINED' if self.revoked_epoch else 'READY'):
            raise ValueError('mm_invalid_quarantine_receipt')
        if self.revoked_epoch is None:
            self.revoked_epoch=self.epoch+'-revoked';self.epoch=self.revoked_epoch
            self.state='QUARANTINED';self.leases.clear()
        return self.status()


class IngressContractFake:
    """Explicit host ingress fake; no B01/B02 acceptance claimed."""
    def __init__(self, *, fail_exit=False, fail_ready=False):
        self.fail_exit,self.fail_ready=fail_exit,fail_ready

    def check_ready(self, *, deadline):
        if self.fail_ready:raise ValueError('ingress_not_ready')

    @contextmanager
    def hold(self,*,deadline):
        yield
        if self.fail_exit:raise ValueError('ingress_exit_failed')


class SpoolRecoveryContractFake:
    """B02 is unmerged: only model its context lifetime, never its exclusion."""
    def __init__(self):
        self.active=False
        self.entries=0

    @contextmanager
    def recovery(self):
        self.active=True;self.entries+=1
        try:yield
        finally:self.active=False


class FirstStrFailure(ValueError):
    def __init__(self):
        self.str_calls = 0

    def __str__(self):
        self.str_calls += 1
        raise RuntimeError('exception_text_failed')


class SecondStrFailure(ValueError):
    def __init__(self):
        self.str_calls = 0

    def __str__(self):
        self.str_calls += 1
        if self.str_calls > 1:
            raise RuntimeError('exception_text_failed')
        return 'injected_failure'


class FullRecoveryTests(unittest.TestCase):
    setUp=RecoveryTests.setUp
    tearDown=RecoveryTests.tearDown

    def ports(self, *, restored=False, multimodal_reversible=False):
        from deploy.mimi_cli.recovery import FULL_DOMAINS
        ports={}
        for name in FULL_DOMAINS:
            control=self.base/('control-'+('restore-' if restored else 'source-')+name)
            control.mkdir(mode=0o700)
            data=(self.target/'domains'/name if restored else self.root/'domains'/name)
            if not restored:
                data.mkdir(mode=0o700,parents=True)
                data.chmod(0o700);data.parent.chmod(0o700)
                (data/'receipts.json').write_text(json.dumps(dict(payload='original',event_id='event-1',
                    attempt_id='attempt-UNKNOWN',outcome='UNKNOWN',withdrawn=True,order=[2,1],epoch='original')))
                (data/'receipts.json').chmod(0o600)
            fake=(DomainContractFake if name=='multimodal' and not multimodal_reversible else RevertibleDomainContractFake)
            ports[name]=fake(name,data,control,core_contract=ContractMemoryFake() if name=='memory' else None)
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake()
        return ports

    def snapshot_full(self):
        from deploy.mimi_cli.recovery import backup_full
        ports=self.ports()
        with install_fence(self.root) as fence:
            result=backup_full(self.root,self.snap,ports=ports,fence=fence)
        self.assertEqual(result['state'],'backed_up_full',result)
        self.assertFalse(result['full_ready'])
        return ports

    def real_mail_ingress(self, *, outer_released=lambda: True):
        from adapters.google_sources.mail_processing import Checkpoints
        from adapters.google_sources.watch import State, Watcher
        from deploy.mimi_cli.recovery import IngressRecoveryFence
        state=State(self.base/'mail-host'/'state.json')
        watcher=Watcher(None,None,state,None,account='default',
                        checkpoints=Checkpoints(self.base/'mail-checkpoints'))
        spool=self.base/'spool-host';spool.mkdir(mode=0o700)
        manager=SpoolRecoveryContractFake()
        fence=IngressRecoveryFence([watcher.checkpoints.root],spool,writers=[watcher],
                                  outer_released=outer_released,spool_manager=manager)
        return fence,watcher,manager

    def test_real_b01_fence_rejects_old_writes_and_allows_fresh_writer_after_release(self):
        from adapters.google_sources import mail_processing as mail
        from adapters.google_sources.watch import State, Watcher
        fence,old,spool=self.real_mail_ingress()
        key=mail.stage_key('a'*32,'failed',attempt='retained')
        with old.writer_fence() as previous:
            old.checkpoints.save_stage(key,'failed',{'outcome':'UNKNOWN'},
                                       token=previous[old.checkpoints.root])
        stale_token=previous[old.checkpoints.root]
        lock_path=old.checkpoints.root/'.lock';inode=lock_path.stat().st_ino
        fresh=Watcher(None,None,State(old.state.path),None,account='default',
                      checkpoints=mail.Checkpoints(old.checkpoints.root))
        try:
            with fence.hold(deadline=time.monotonic()+5):
                self.assertTrue(old.stopped);self.assertTrue(old.join(0));self.assertTrue(spool.active)
                self.assertIn(old.state_checkpoints.root,fence.mail_roots)
                with old.writer_fence() as refused:self.assertIsNone(refused)
                with fresh.writer_fence() as refused:self.assertIsNone(refused)
                for cp in (old.state_checkpoints,old.checkpoints):
                    with self.assertRaises(mail.MailWriterBusy):
                        cp.save_stage(key,'failed',{'must_not_write':True})
                with self.assertRaises(mail.MailWriterBusy):old.state.save()
                with self.assertRaises(mail.InvalidLockToken):
                    old.checkpoints.save_stage(key,'failed',{},token=stale_token)
                self.assertEqual(old.checkpoints.load_stage(key)['payload'],{'outcome':'UNKNOWN'})
                fence.check_ready(deadline=time.monotonic()+5)
            self.assertFalse(spool.active)
            self.assertEqual(lock_path.stat().st_ino,inode)
            with fresh.writer_fence() as held:
                self.assertIsNotNone(held)
                fresh.checkpoints.save_stage(key,'failed',{'new_writer':True},
                                             token=held[fresh.checkpoints.root])
                fresh.state.read_ids.add('new-message')
                fresh.state.save(token=held[fresh.state_checkpoints.root])
            self.assertEqual(fresh.checkpoints.load_stage(key)['payload'],{'new_writer':True})
            self.assertIn('new-message',State(old.state.path).read_ids)
            with old.writer_fence() as refused:self.assertIsNone(refused)
        finally:
            fresh.stop();self.assertTrue(fresh.join(0))

    def test_real_b01_busy_fence_fails_full_before_any_target_write(self):
        from adapters.google_sources.mail_processing import Checkpoints
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,old,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        with Checkpoints(old.checkpoints.root).exclusive() as held:
            self.assertIsNotNone(held)
            with patch.object(recovery,'_write_bytes',wraps=recovery._write_bytes) as write:
                result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
            write.assert_not_called()
        self.assertEqual(result['state'],'failed',result)
        self.assertEqual(result['reason'],'mail_recovery_busy')
        self.assertFalse(result['full_ready']);self.assertFalse(self.target.exists())
        self.assertEqual(spool.entries,0);self.assertTrue(old.stopped)
        self.assertTrue(all(not port.events for port in ports.values()))
        # Partial state-root acquisition must also have been released.
        with Checkpoints(old.state_checkpoints.root).exclusive() as held:self.assertIsNotNone(held)

    def test_real_b01_caller_lease_must_exit_after_join_before_recovery(self):
        from adapters.google_sources import mail_processing as mail
        released=False
        fence,old,spool=self.real_mail_ingress(outer_released=lambda: released)
        with mail.exclusive_roots(fence.mail_roots) as outer:
            with old.writer_fence(locks=outer) as held:self.assertIs(held,outer)
            old.stop();self.assertTrue(old.join(0))
            with self.assertRaisesRegex(ValueError,'ingress_outer_lease_not_released'):
                with fence.hold(deadline=time.monotonic()+5):self.fail('admitted before caller release')
            for root,token in outer.items():mail.Checkpoints(root).validate_token(token)
            self.assertEqual(spool.entries,0)
        released=True
        with fence.hold(deadline=time.monotonic()+5):
            for root,token in outer.items():
                with self.assertRaises(mail.InvalidLockToken):mail.Checkpoints(root).validate_token(token)

    def test_real_b01_undrained_pass_blocks_full_before_target_write(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,old,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        entered=threading.Event();finish=threading.Event();errors=[]
        def admitted():
            try:
                with old.writer_fence() as held:
                    if held is None:raise AssertionError('initial pass refused')
                    entered.set()
                    if not finish.wait(5):raise AssertionError('test did not release pass')
                    # B01 allows the admitted pass to finish a durable boundary
                    # after stop, under its explicit existing token map.
                    old.state.save(token=held[old.state_checkpoints.root])
            except BaseException as exc:errors.append(exc)
        thread=threading.Thread(target=admitted)
        thread.start()
        try:
            self.assertTrue(entered.wait(2),errors)
            with patch.object(recovery,'_write_bytes',wraps=recovery._write_bytes) as write:
                result=recovery.restore_full_isolated(self.snap,self.target,ports=ports,
                                                      deadline=time.monotonic()+0.1)
            write.assert_not_called()
            self.assertEqual(result['state'],'failed',result)
            self.assertEqual(result['reason'],'ingress_writer_not_drained')
            self.assertFalse(result['full_ready']);self.assertFalse(self.target.exists())
            self.assertEqual(spool.entries,0);self.assertTrue(old.stopped)
        finally:
            finish.set();thread.join(2)
        self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
        self.assertTrue(old.join(0))
        with fence.hold(deadline=time.monotonic()+5):self.assertTrue(spool.active)

    def test_full_contract_lifecycle_holds_real_b01_through_core_writer_boundary(self):
        from adapters.google_sources import mail_processing as mail
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,old,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        restore=recovery._restore_core_isolated
        observed=[]
        def guarded(*args,**kwargs):
            self.assertTrue(spool.active);self.assertTrue(old.stopped)
            with old.writer_fence() as refused:self.assertIsNone(refused)
            with self.assertRaises(mail.MailWriterBusy):old.state.save()
            for root in fence.mail_roots:
                with mail.Checkpoints(root).exclusive() as held:self.assertIsNone(held)
            with self.assertRaisesRegex(ValueError,'runtime_or_install_writer_active'):
                with recovery._lock(fence.spool_root/'.drain.lock'):self.fail('drain lock not held')
            observed.append('Core boundary inside B01/spool-contract/drain')
            return restore(*args,**kwargs)
        with patch.object(recovery,'_restore_core_isolated',side_effect=guarded):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'restored_full_local',result)
        self.assertEqual(len(observed),1);self.assertFalse(spool.active)
        for root in fence.mail_roots:
            with mail.Checkpoints(root).exclusive() as held:self.assertIsNotNone(held)
        with recovery._lock(fence.spool_root/'.drain.lock'):pass

    def test_real_mail_port_reports_every_missing_lifecycle_without_full_ready(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,old,spool=self.real_mail_ingress()
        fake=ports['mail']
        ports['mail']=recovery.MailRecoveryPort(fake.data_root,control_root=fake.control_root,
                                              ingress_fence=fence)
        ports['spool'].ingress_fence=fence
        expected={'mail':['domain_port_missing:mail:'+method for method in recovery._PORT_METHODS]}
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'failed');self.assertFalse(result['full_ready'])
        self.assertEqual(result['domain_blockers'],expected)
        self.assertFalse(self.target.exists());self.assertEqual(spool.entries,0)
        self.assertFalse(old.stopped)  # Missing-port preflight precedes stop and effects.
        with install_fence(self.root) as install_guard:
            result=recovery.backup_full(self.root,self.base/'blocked-full',ports=ports,fence=install_guard)
        self.assertEqual(result['domain_blockers'],expected)
        self.assertFalse((self.base/'blocked-full').exists())

    def test_missing_mail_method_blocker_is_exact_for_each_full_method(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        for method in recovery._PORT_METHODS:
            with self.subTest(method=method):
                original=getattr(ports['mail'],method)
                setattr(ports['mail'],method,None)
                try:result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
                finally:setattr(ports['mail'],method,original)
                self.assertEqual(result['domain_blockers'],{'mail':['domain_port_missing:mail:'+method]})
                self.assertEqual(result['state'],'failed');self.assertFalse(result['full_ready'])
                self.assertFalse(self.target.exists())

    def test_full_positive_seven_contract_ports_preserve_unknown_and_allow_new(self):
        from deploy.mimi_cli.recovery import restore_full_isolated,verify_full_snapshot
        source=self.snapshot_full()
        verified=verify_full_snapshot(self.snap)
        self.assertEqual(verified['state'],'verified_full_snapshot',verified)
        self.assertFalse(verified['full_ready'])
        ports=self.ports(restored=True)
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'restored_full_local',result)
        self.assertFalse(result['full_ready']);self.assertFalse(result['runtime_activated'])
        self.assertTrue(result['contract_only'])
        self.assertEqual(result['contract_domains'],['mail','spool','memory','multimodal','calendar','product','delivery'])
        self.assertEqual(result['activation_status'],'blocked')
        self.assertEqual(len(result['control_outputs']),1)
        self.assertFalse(Path(str(self.target/'data/core.sqlite3')+'.memory-authority.json').exists())
        for name,port in ports.items():
            self.assertEqual((port.data_root/'receipts.json').read_bytes(),(source[name].data_root/'receipts.json').read_bytes())
            self.assertIn('eligible_new_operation',port.events)
            self.assertLess(port.events.index('quarantine'),port.events.index('copy'))
        self.assertEqual(set(p.name for p in (self.snap/'core').iterdir()),{'core.db','manifest.json','blobs'})
        self.assertEqual(set(json.loads((self.snap/'core/manifest.json').read_text())),
                         {'contract_version','schema_version','created_at','blobs','row_counts'})
        before={p:p.read_bytes() for p in self.target.rglob('*') if p.is_file()}
        retry=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(retry['state'],'failed')
        self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_missing_port_refuses_before_creating_target(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True);del ports['spool']
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertIn('spool',result['domain_blockers']);self.assertFalse(self.target.exists())

    def test_registered_port_missing_method_still_blocks_before_target(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        # Model a future complete host registry; registration never bypasses
        # lifecycle validation. These test registrations are not real adapters.
        registered={name:(type(port),) for name,port in ports.items()}
        ports['calendar'].reconcile=None
        with patch.dict(recovery._REAL_RECOVERY_PORTS,registered,clear=True):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'failed',result)
        self.assertFalse(result['full_ready'])
        self.assertEqual(result['domain_blockers'],{'calendar':['domain_port_missing:calendar:reconcile']})
        self.assertFalse(self.target.exists())

    def test_real_port_subclass_remains_contract_only(self):
        from deploy.mimi_cli import recovery
        class Pretender(DomainContractFake,recovery.MultimodalRecoveryPort):
            pass
        self.snapshot_full();ports=self.ports(restored=True)
        original=ports['multimodal']
        ports['multimodal']=Pretender('multimodal',original.data_root,original.control_root)
        # The other domains are explicitly registered only in this test, so
        # the subclass is the sole reason that readiness must stay blocked.
        registered={name:(type(port),) for name,port in ports.items() if name!='multimodal'}
        with patch.dict(recovery._REAL_RECOVERY_PORTS,registered):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'restored_full_local',result)
        self.assertFalse(result['full_ready']);self.assertFalse(result['runtime_activated'])
        self.assertTrue(result['contract_only'])
        self.assertEqual(result['contract_domains'],['multimodal'])
        self.assertEqual(result['activation_status'],'blocked')

    def test_port_self_reported_real_field_cannot_grant_full_ready(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        for port in ports.values():port.real=True
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'restored_full_local',result)
        self.assertFalse(result['full_ready']);self.assertFalse(result['runtime_activated'])
        self.assertTrue(result['contract_only'])
        self.assertEqual(result['contract_domains'],['mail','spool','memory','multimodal','calendar','product','delivery'])
        self.assertEqual(result['activation_status'],'blocked')

    def test_real_port_registry_is_domain_specific_and_incomplete_ports_stay_blocked(self):
        from deploy.mimi_cli import recovery
        self.assertEqual(recovery._REAL_RECOVERY_PORTS,dict(
            memory=(recovery.CoreMemoryContract,),multimodal=(recovery.MultimodalRecoveryPort,),
            mail=(recovery.MailRecoveryPort,),calendar=(),spool=(),product=(),delivery=()))
        self.snapshot_full();ports=self.ports(restored=True)
        ports['memory']=recovery.CoreMemoryContract(None,None)
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['state'],'failed',result)
        self.assertFalse(result['full_ready'])
        self.assertEqual(result['domain_blockers'],{'memory':[
            *('domain_port_missing:memory:'+method for method in recovery._PORT_METHODS),
            'host_port_contract_incomplete','core_memory_contract_missing']})
        self.assertFalse(self.target.exists())

    def test_unknown_authority_withdrawal_and_no_positive_proof_refuse_ready(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True)
        ports['calendar'].authority='unknown'
        ports['delivery'].proofs['withdrawals_preserved']=False
        ports['product'].proofs['eligible_new_operation']=False
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertFalse(result['full_ready']);self.assertEqual(set(result['domain_blockers']),{'calendar','delivery','product'})
        self.assertTrue(all(not p.activated for p in ports.values()))
        self.assertFalse((self.target/'recovery-complete.json').exists())
        self.assertEqual(json.loads((ports['delivery'].data_root/'receipts.json').read_text())['outcome'],'UNKNOWN')

    def test_stale_epoch_after_activation_refuses_and_retains_data(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True);ports['multimodal'].stale=True
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertFalse(result['full_ready']);self.assertIn('store_epoch_changed',result['domain_blockers']['multimodal'])
        self.assertTrue((ports['multimodal'].data_root/'receipts.json').exists())

    def test_corrupt_or_extra_inventory_refuses_before_target(self):
        from deploy.mimi_cli.recovery import restore_full_isolated,verify_full_snapshot
        self.snapshot_full();ports=self.ports(restored=True)
        leaf=self.snap/'domains/mail/receipts.json';leaf.write_bytes(b'corrupt')
        self.assertEqual(verify_full_snapshot(self.snap)['state'],'failed')
        self.assertEqual(restore_full_isolated(self.snap,self.target,ports=ports)['state'],'failed')
        self.assertFalse(self.target.exists())

    def test_full_contention_and_current_host_binding_fail_closed(self):
        from deploy.mimi_cli.recovery import backup_full,restore_full_isolated
        source=self.ports()
        with (source['mail'].control_root/'writer.lock').open('a+b') as lock,install_fence(self.root) as fence:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            result=backup_full(self.root,self.snap,ports=source,fence=fence)
        self.assertEqual(result['state'],'failed');self.assertFalse(self.snap.exists())
        with install_fence(self.root) as fence:
            self.assertEqual(backup_full(self.root,self.snap,ports=source,fence=fence)['state'],'backed_up_full')
        ports=self.ports(restored=True);ports['calendar'].data_root=self.base/'wrong-host-root'
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertEqual(result['reason'],'domain_restore_binding_mismatch');self.assertFalse(self.target.exists())

    def test_completion_failure_preserves_unowned_assets_and_quarantine(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True,multimodal_reversible=True);actual=recovery._write_bytes
        def fail(path,raw,owned):
            if Path(path)==self.target/'recovery-complete.json':
                (self.target/'concurrent-user').write_bytes(b'keep')
                raise OSError('completion_failure')
            return actual(path,raw,owned)
        with patch.object(recovery,'_write_bytes',side_effect=fail):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assertFalse(result['full_ready']);self.assertTrue(result['recovery_required'])
        self.assertEqual((self.target/'concurrent-user').read_bytes(),b'keep')
        self.assertTrue(all(p.state=='QUARANTINED' for p in ports.values()))
        self.assertTrue((self.target/'recovery-pending.json').exists())

    def assert_failed_recovery(self, result):
        self.assertEqual(result['state'],'failed',result)
        self.assertFalse(result['full_ready']);self.assertFalse(result['runtime_activated'])
        self.assertTrue(result['recovery_required'])
        self.assertEqual(result['activation_status'],'blocked')
        self.assertNotIn('completion',result)
        self.assertFalse((self.target/'recovery-complete.json').exists())

    def assert_postactivation_rollback(self, result, ports):
        self.assert_failed_recovery(result)
        self.assertEqual(result['activated_unrevertable'],['multimodal'])
        self.assertEqual(ports['multimodal'].state,'READY')
        self.assertNotIn('abort',ports['multimodal'].events)
        for name,port in ports.items():
            if name!='multimodal':
                self.assertEqual(port.state,'QUARANTINED')
                self.assertIn('postactivation_quarantine',port.events)
        self.assertTrue((self.target/'recovery-pending.json').exists())

    def test_unrevertable_domain_activates_last_and_is_not_activated_after_prior_failure(self):
        from deploy.mimi_cli.recovery import restore_full_isolated,FULL_DOMAINS
        self.snapshot_full();ports=self.ports(restored=True);order=[]
        for name,port in ports.items():
            activate=port.activate
            def record(receipt,name=name,activate=activate):
                order.append(name)
                if name=='delivery':raise ValueError('activation_failed')
                return activate(receipt)
            port.activate=record
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertEqual(order,[n for n in FULL_DOMAINS if n!='multimodal'])
        self.assertFalse(ports['multimodal'].activated)
        self.assertEqual(ports['multimodal'].state,'QUARANTINED')
        self.assertIn('abort',ports['multimodal'].events)
        self.assertEqual(result['activated_unrevertable'],[])
        self.assertEqual(result['rollback_errors'],[])

    def test_all_domain_preactivation_readback_precedes_any_activation(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True)
        reconcile=ports['delivery'].reconcile
        def corrupt(ticket):
            receipt=reconcile(ticket)
            (ports['mail'].data_root/'receipts.json').write_bytes(b'changed-after-mail-reconcile')
            return receipt
        ports['delivery'].reconcile=corrupt
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertIn('restored_content_changed',result['domain_blockers']['mail'])
        self.assertTrue(all(not p.activated and 'abort' in p.events for p in ports.values()))
        self.assertEqual(result['rollback_errors'],[])

    def test_ingress_readiness_failure_precedes_any_activation(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True)
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake(fail_ready=True)
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertEqual(result['reason'],'ingress_not_ready')
        self.assertTrue(all(not p.activated and 'abort' in p.events for p in ports.values()))
        self.assertEqual(result['rollback_errors'],[])

    def test_ingress_exit_failure_quarantines_revertible_and_reports_unrevertable(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True)
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake(fail_exit=True)
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_postactivation_rollback(result,ports)
        self.assertTrue(all(p.activated for p in ports.values()))
        self.assertEqual(result['rollback_errors'],[])
        self.assertTrue(result['host_process_exit_required'])
        self.assertEqual(result['ingress_exit_error'],'ingress_exit_failed')

    def assert_real_ingress_released(self,fence,spool):
        self.assertFalse(spool.active)
        # Reacquire the complete real B01 mail/drain fence, not a fake flag.
        with fence.hold(deadline=time.monotonic()+5):
            self.assertTrue(spool.active)
        self.assertFalse(spool.active)

    def check_unprintable_abort(self, exception_type):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,_,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        ports['calendar'].proofs['eligible_new_operation']=False
        exc=exception_type()
        def fail(ticket):raise exc
        ports['delivery'].abort=fail
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assert_failed_recovery(result)
        self.assertTrue(all('abort' in p.events and p.state=='QUARANTINED'
                            for n,p in ports.items() if n!='delivery'))
        self.assertEqual(exc.str_calls,1)
        message=('<unprintable FirstStrFailure>' if exception_type is FirstStrFailure else 'injected_failure')
        reason=('FirstStrFailure' if exception_type is FirstStrFailure else 'injected_failure')
        self.assertEqual(result['rollback_errors'],[dict(domain='delivery',operation='abort',
            reason=reason,exception_type=exception_type.__name__,message=message)])

    def test_abort_first_str_failure_continues_rollback(self):
        self.check_unprintable_abort(FirstStrFailure)

    def test_abort_second_str_failure_formats_once(self):
        self.check_unprintable_abort(SecondStrFailure)

    def check_unprintable_completion_cleanup(self, exception_type):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True,multimodal_reversible=True)
        fence,_,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        complete=self.target/'recovery-complete.json'
        write,unlink=recovery._write_bytes,Path.unlink
        exc=exception_type()
        def fail_after_write(path,raw,owned):
            write(path,raw,owned)
            if path==complete:raise ValueError('completion_publication_failed')
        def fail_unlink(path,*args,**kwargs):
            if path==complete:raise exc
            return unlink(path,*args,**kwargs)
        with patch.object(recovery,'_write_bytes',side_effect=fail_after_write), \
             patch.object(Path,'unlink',fail_unlink):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assertEqual(result['state'],'failed',result)
        self.assertFalse(result['full_ready']);self.assertFalse(result['runtime_activated'])
        self.assertEqual(result['activation_status'],'blocked');self.assertNotIn('completion',result)
        self.assertEqual(result['reason'],'completion_publication_failed')
        self.assertEqual(result['cleanup_paths'],[str(complete)])
        self.assertTrue(result['cleanup_required']);self.assertTrue(complete.exists())
        self.assertTrue(all('postactivation_quarantine' in p.events and p.state=='QUARANTINED'
                            for p in ports.values()))
        self.assertEqual(exc.str_calls,1)
        self.assertEqual(result['rollback_errors'][0]['operation'],'remove_completion')
        self.assertEqual(result['rollback_errors'][0]['message'],
            '<unprintable FirstStrFailure>' if exception_type is FirstStrFailure else 'injected_failure')

    def test_completion_cleanup_first_str_failure_retains_cleanup_path(self):
        self.check_unprintable_completion_cleanup(FirstStrFailure)

    def test_completion_cleanup_second_str_failure_formats_once(self):
        self.check_unprintable_completion_cleanup(SecondStrFailure)

    def check_unprintable_ingress_exit(self, exception_type):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True,multimodal_reversible=True)
        fence,_,spool=self.real_mail_ingress()
        exc=exception_type()
        class FailAfterRelease:
            @contextmanager
            def hold(inner,*,deadline):
                with fence.hold(deadline=deadline):yield
                raise exc
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=FailAfterRelease()
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assert_failed_recovery(result)
        self.assertTrue(all(p.activated and 'postactivation_quarantine' in p.events
                            and p.state=='QUARANTINED' for p in ports.values()))
        self.assertEqual(result['activated_unrevertable'],[])
        self.assertTrue(result['host_process_exit_required'])
        self.assertEqual(result['reason'],'ingress_fence_cleanup_uncertain')
        self.assertEqual(exc.str_calls,1)
        self.assertEqual(result['ingress_exit_error'],
            'FirstStrFailure' if exception_type is FirstStrFailure else 'injected_failure')
        self.assertEqual(result['ingress_cleanup_error']['message'],
            '<unprintable FirstStrFailure>' if exception_type is FirstStrFailure else 'injected_failure')

    def test_ingress_exit_first_str_failure_rolls_back_success(self):
        self.check_unprintable_ingress_exit(FirstStrFailure)

    def test_ingress_exit_second_str_failure_rolls_back_success(self):
        self.check_unprintable_ingress_exit(SecondStrFailure)

    def check_unprintable_primary_failure(self, exception_type):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,_,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        exc=exception_type()
        def fail(ticket):raise exc
        ports['delivery'].reconcile=fail
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assert_failed_recovery(result)
        self.assertTrue(all('abort' in p.events and p.state=='QUARANTINED' for p in ports.values()))
        self.assertEqual(exc.str_calls,1)
        self.assertEqual(result['reason'],
            'FirstStrFailure' if exception_type is FirstStrFailure else 'injected_failure')
        self.assertEqual(result['domain_blockers']['delivery'],[result['reason']])

    def test_primary_first_str_failure_returns_failed_report(self):
        self.check_unprintable_primary_failure(FirstStrFailure)

    def test_primary_second_str_failure_formats_once(self):
        self.check_unprintable_primary_failure(SecondStrFailure)

    def test_safe_text_bounds_diagnostics_and_catches_base_exception(self):
        from deploy.mimi_cli.recovery import _safe_text
        class InterruptedText(Exception):
            def __str__(self):raise KeyboardInterrupt()
        self.assertEqual(_safe_text(InterruptedText()),'<unprintable InterruptedText>')
        text=_safe_text(ValueError('x'*100000))
        self.assertTrue(text.startswith('x'))
        self.assertLessEqual(len(text),4096)

    def test_rollback_target_exists_error_reports_failure_and_releases_real_b01(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,_,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        actual,write=Path.exists,recovery._write_bytes;rolling_back=False
        def fail_after_completion(path,raw,owned):
            nonlocal rolling_back
            write(path,raw,owned)
            if path==self.target/'recovery-complete.json':
                rolling_back=True
                raise ValueError('completion_publication_failed')
        def exists(path):
            if path==self.target and rolling_back:raise OSError('target_exists_failed')
            return actual(path)
        with patch.object(Path,'exists',exists), \
             patch.object(recovery,'_write_bytes',side_effect=fail_after_completion):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assert_failed_recovery(result)
        self.assertEqual(result['reason'],'completion_publication_failed')
        self.assertEqual(result['rollback_errors'],[dict(domain=None,operation='target_exists',
            reason='OSError',exception_type='OSError',message='target_exists_failed')])
        self.assertEqual(result['activated_unrevertable'],['multimodal'])
        self.assertTrue(all('postactivation_quarantine' in port.events
                            for name,port in ports.items() if name!='multimodal'))

    def test_rollback_abort_error_reports_details_and_releases_real_b01(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,_,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        ports['calendar'].proofs['eligible_new_operation']=False
        def fail(ticket):raise OSError('abort_io_failed')
        ports['delivery'].abort=fail
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assert_failed_recovery(result)
        self.assertEqual(result['reason'],'full_recovery_domains_blocked')
        self.assertEqual(result['rollback_errors'],[dict(domain='delivery',operation='abort',
            reason='OSError',exception_type='OSError',message='abort_io_failed')])
        self.assertTrue(all('abort' in port.events for name,port in ports.items() if name!='delivery'))

    def test_rollback_completion_unlink_error_reports_details_and_releases_real_b01(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        fence,_,spool=self.real_mail_ingress()
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=fence
        complete=self.target/'recovery-complete.json'
        write,unlink=recovery._write_bytes,Path.unlink
        def fail_after_write(path,raw,owned):
            write(path,raw,owned)
            if path==complete:raise ValueError('completion_publication_failed')
        def fail_unlink(path,*args,**kwargs):
            if path==complete:raise OSError('completion_unlink_failed')
            return unlink(path,*args,**kwargs)
        with patch.object(recovery,'_write_bytes',side_effect=fail_after_write), \
             patch.object(Path,'unlink',fail_unlink):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_real_ingress_released(fence,spool)
        self.assertEqual(result['state'],'failed',result)
        self.assertFalse(result['full_ready']);self.assertFalse(result['runtime_activated'])
        self.assertEqual(result['activation_status'],'blocked');self.assertNotIn('completion',result)
        self.assertEqual(result['reason'],'completion_publication_failed')
        self.assertEqual(result['rollback_errors'],[dict(domain=None,operation='remove_completion',
            reason='OSError',exception_type='OSError',message='completion_unlink_failed')])
        self.assertEqual(result['cleanup_paths'],[str(complete)])
        self.assertTrue(result['cleanup_required']);self.assertTrue(complete.exists())
        self.assertEqual(result['activated_unrevertable'],['multimodal'])
        self.assertTrue(all('postactivation_quarantine' in port.events
                            for name,port in ports.items() if name!='multimodal'))

    def test_primary_failure_reason_survives_ingress_cleanup_failure(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        ports['calendar'].proofs['eligible_new_operation']=False
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake(fail_exit=True)
        result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertEqual(result['reason'],'full_recovery_domains_blocked')
        self.assertEqual(result['cleanup_reason'],'ingress_fence_cleanup_uncertain')
        self.assertEqual(result['ingress_cleanup_error'],dict(exception_type='ValueError',message='ingress_exit_failed'))
        self.assertTrue(result['cleanup_required']);self.assertTrue(result['host_process_exit_required'])
        self.assertEqual(result['rollback_errors'],[])

    def test_completion_failure_reports_unrevertable_without_invalid_abort(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True);actual=recovery._write_bytes
        def fail(path,raw,owned):
            if Path(path)==self.target/'recovery-complete.json':
                # Also prove removal if publication succeeded before the error.
                actual(path,raw,owned)
                raise OSError('completion_failure')
            return actual(path,raw,owned)
        with patch.object(recovery,'_write_bytes',side_effect=fail):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_postactivation_rollback(result,ports)
        self.assertEqual(result['rollback_errors'],[])

    def test_quarantine_error_does_not_interrupt_remaining_rollback(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True)
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake(fail_exit=True)
        def fail(receipt):raise ValueError('quarantine_failed')
        ports['delivery'].quarantine=fail
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertEqual(result['activated_unrevertable'],['multimodal','delivery'])
        self.assertEqual(result['rollback_errors'],[dict(domain='delivery',operation='quarantine',reason='quarantine_failed',
            exception_type='ValueError',message='quarantine_failed')])
        self.assertEqual(ports['delivery'].state,'READY')
        for name,port in ports.items():
            if name not in ('multimodal','delivery'):
                self.assertEqual(port.state,'QUARANTINED')
                self.assertIn('postactivation_quarantine',port.events)

    def test_unactivated_abort_error_does_not_interrupt_remaining_rollback(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True)
        ports['calendar'].proofs['eligible_new_operation']=False
        def fail(ticket):raise ValueError('abort_failed')
        ports['delivery'].abort=fail
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertEqual(result['rollback_errors'],[dict(domain='delivery',operation='abort',reason='abort_failed',
            exception_type='ValueError',message='abort_failed')])
        self.assertTrue(all('abort' in p.events for n,p in ports.items() if n!='delivery'))

    def test_activation_commit_then_exception_reports_unrevertable(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True);activate=ports['multimodal'].activate
        def fail(receipt):
            activate(receipt)
            raise ValueError('activation_readback_failed')
        ports['multimodal'].activate=fail
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_postactivation_rollback(result,ports)
        self.assertEqual(result['rollback_errors'],[])

    def test_final_readback_failure_reports_unrevertable(self):
        from deploy.mimi_cli.recovery import restore_full_isolated
        self.snapshot_full();ports=self.ports(restored=True);ports['multimodal'].stale=True
        result=restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_postactivation_rollback(result,ports)
        self.assertIn('store_epoch_changed',result['domain_blockers']['multimodal'])
        self.assertEqual(result['rollback_errors'],[])

    def mm_port_with_fake_guard(self, ports, *, reversible=True):
        from deploy.mimi_cli.recovery import MultimodalRecoveryPort
        original=ports['multimodal']
        guard=(QuarantinableMMGuardFake('multimodal',original.data_root,original.control_root)
               if reversible else original)
        port=MultimodalRecoveryPort(original.data_root,control_root=original.control_root,
                                    eligibility=lambda status:dict(guard.proofs))
        port._guard=guard
        ports['multimodal']=port
        return port,guard

    def check_mm_quarantine_rollback(self, phase, *, error=None, reversible=True):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        port,guard=self.mm_port_with_fake_guard(ports,reversible=reversible)
        order=[]
        for name,p in ports.items():
            activate=p.activate
            def record(receipt,name=name,activate=activate):
                order.append(name)
                result=activate(receipt)
                if name=='multimodal':
                    if error=='mm_invalid_quarantine_receipt':guard.latest=object()
                    elif error=='mm_quarantine_epoch_changed':guard.epoch+='-foreign'
                    elif error=='mm_snapshot_busy':guard.busy=True
                    if phase=='activation':raise ValueError('mm_activation_readback_failed')
                return result
            p.activate=record
        status=ports['delivery'].status
        def fail_readback():
            if guard.activated:raise ValueError('delivery_final_readback_failed')
            return status()
        write=recovery._write_bytes
        def fail_completion(path,raw,owned):
            if Path(path)==self.target/'recovery-complete.json':
                raise OSError('completion_failure')
            return write(path,raw,owned)
        if phase=='readback':ports['delivery'].status=fail_readback
        if phase=='ingress':
            ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake(fail_exit=True)
        with patch.object(recovery,'_write_bytes',side_effect=fail_completion if phase=='completion' else write):
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result)
        self.assertEqual(order,[n for n in recovery.FULL_DOMAINS if n!='multimodal']+['multimodal'])
        self.assertTrue(guard.activated);self.assertNotIn('abort',guard.events)
        if reversible:
            self.assertTrue(callable(getattr(port,'quarantine',None)))
            self.assertEqual(guard.quarantine_calls,1)
            if error:
                self.assertEqual(result['activated_unrevertable'],['multimodal'])
                self.assertEqual(result['rollback_errors'],[dict(domain='multimodal',operation='quarantine',
                    reason=error,exception_type='ValueError',message=error)])
                self.assertEqual(guard.state,'READY')
            else:
                self.assertEqual(result['activated_unrevertable'],[])
                self.assertEqual(result['rollback_errors'],[])
                self.assertEqual(guard.state,'QUARANTINED');self.assertEqual(guard.leases,{})
                self.assertNotEqual(guard.epoch,guard.active_epoch)
                # The same exact ReadyReceipt remains idempotent after revocation.
                epoch=guard.epoch
                self.assertEqual(port.quarantine(guard.latest)['store_epoch'],epoch)
        else:
            self.assertIsNone(getattr(port,'quarantine',None))
            self.assertEqual(result['activated_unrevertable'],['multimodal'])
            self.assertEqual(result['rollback_errors'],[]);self.assertEqual(guard.state,'READY')
        for name,p in ports.items():
            if name!='multimodal':
                self.assertEqual(p.state,'QUARANTINED')
                self.assertIn('postactivation_quarantine',p.events)

    def test_mm_quarantine_after_other_domain_final_readback_failure(self):
        self.check_mm_quarantine_rollback('readback')

    def test_mm_quarantine_after_activation_commit_readback_failure(self):
        self.check_mm_quarantine_rollback('activation')

    def test_mm_quarantine_after_completion_failure(self):
        self.check_mm_quarantine_rollback('completion')

    def test_mm_quarantine_after_ingress_exit_failure(self):
        self.check_mm_quarantine_rollback('ingress')

    def test_mm_quarantine_invalid_receipt_reports_unrevertable(self):
        self.check_mm_quarantine_rollback('completion',error='mm_invalid_quarantine_receipt')

    def test_mm_quarantine_changed_epoch_reports_unrevertable(self):
        self.check_mm_quarantine_rollback('completion',error='mm_quarantine_epoch_changed')

    def test_mm_quarantine_snapshot_busy_reports_unrevertable(self):
        self.check_mm_quarantine_rollback('completion',error='mm_snapshot_busy')

    def test_mm_quarantine_unexpected_exception_reports_unrevertable(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        port,guard=self.mm_port_with_fake_guard(ports)
        ports['mail'].ingress_fence=ports['spool'].ingress_fence=IngressContractFake(fail_exit=True)
        with patch.object(guard,'quarantine',side_effect=RuntimeError('unexpected_quarantine_failure')) as action:
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        self.assert_failed_recovery(result);action.assert_called_once_with(guard.latest)
        self.assertEqual(result['activated_unrevertable'],['multimodal'])
        self.assertEqual(result['rollback_errors'],[dict(domain='multimodal',operation='quarantine',
            reason='RuntimeError',exception_type='RuntimeError',message='unexpected_quarantine_failure')])
        self.assertEqual(guard.state,'READY')
        self.assertTrue(all(p.state=='QUARANTINED' for n,p in ports.items() if n!='multimodal'))

    def test_mm_port_without_quarantine_activates_last_and_reports_unrevertable(self):
        self.check_mm_quarantine_rollback('completion',reversible=False)

    def test_mm_port_noncallable_quarantine_is_not_exposed(self):
        ports=self.ports(restored=True)
        port,guard=self.mm_port_with_fake_guard(ports)
        guard.quarantine='unsupported'
        self.assertIsNone(getattr(port,'quarantine',None))

    def check_mm_preactivation(self, *, extra_blocker=False, changed=None, final_blocker=False,
                             missing_blockers=False, null_blockers=False):
        from deploy.mimi_cli import recovery
        self.snapshot_full();ports=self.ports(restored=True)
        port,guard=self.mm_port_with_fake_guard(ports)
        status=port.status;ready_reads=0
        def readback():
            nonlocal ready_reads
            value=status()
            if value['state']=='READY_TO_ACTIVATE':
                value['blockers']=['mm_recovery_quarantined']
                if extra_blocker:value['blockers'].append('mm_restore_commit_incomplete')
                if missing_blockers:value['blockers']=[]
                if null_blockers:value['blockers']=None
                if changed:value[changed]+='-foreign'
            elif value['state']=='READY':
                ready_reads+=1
                if final_blocker and ready_reads>=2:value['blockers']=['mm_recovery_quarantined']
            return value
        port.status=readback
        with ExitStack() as stack:
            activations=[stack.enter_context(patch.object(p,'activate',wraps=p.activate))
                         for p in ports.values()]
            result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
        preactivation_blocked=extra_blocker or changed or missing_blockers or null_blockers
        if preactivation_blocked:
            self.assert_failed_recovery(result)
            self.assertEqual(result['reason'],'full_recovery_domains_blocked')
            self.assertIn('mm_preactivation_status_unexpected',result['domain_blockers']['multimodal'])
            if extra_blocker or changed:
                self.assertIn('host_domain_blocked',result['domain_blockers']['multimodal'])
            if changed:
                issue='store_epoch_changed' if changed=='store_epoch' else 'store_identity_changed'
                self.assertIn(issue,result['domain_blockers']['multimodal'])
            for activate in activations:activate.assert_not_called()
            self.assertTrue(all(not getattr(p,'activated',guard.activated) for p in ports.values()))
            self.assertIn('abort',guard.events);self.assertEqual(guard.quarantine_calls,0)
        elif final_blocker:
            self.assert_failed_recovery(result)
            self.assertEqual(result['reason'],'full_recovery_readback_blocked')
            self.assertEqual(result['domain_blockers']['multimodal'],['host_domain_blocked'])
            self.assertTrue(guard.activated);self.assertEqual(guard.quarantine_calls,1)
            self.assertTrue(all(p.state=='QUARANTINED' for n,p in ports.items() if n!='multimodal'))
        else:
            self.assertEqual(result['state'],'restored_full_local',result)
            self.assertTrue(guard.activated);self.assertEqual(guard.state,'READY')
            self.assertGreaterEqual(ready_reads,2);self.assertEqual(guard.quarantine_calls,0)
        if preactivation_blocked or final_blocker:
            self.assertEqual(guard.state,'QUARANTINED')
            self.assertEqual(result['activated_unrevertable'],[])
            self.assertEqual(result['rollback_errors'],[])

    def test_mm_preactivation_only_quarantined_blocker_allows_activation(self):
        self.check_mm_preactivation()

    def test_mm_preactivation_empty_blockers_prevents_activation(self):
        self.check_mm_preactivation(missing_blockers=True)

    def test_mm_preactivation_null_blockers_prevents_activation(self):
        self.check_mm_preactivation(null_blockers=True)

    def test_mm_preactivation_extra_blocker_prevents_activation(self):
        self.check_mm_preactivation(extra_blocker=True)

    def test_mm_preactivation_changed_epoch_prevents_activation(self):
        self.check_mm_preactivation(changed='store_epoch')

    def test_mm_preactivation_changed_store_id_prevents_activation(self):
        self.check_mm_preactivation(changed='store_id')

    def test_mm_final_quarantined_blocker_rolls_back_activation(self):
        self.check_mm_preactivation(final_blocker=True)

    def test_mm_quarantined_blocker_exception_is_domain_state_and_binding_specific(self):
        from deploy.mimi_cli import recovery
        value=dict(state='READY_TO_ACTIVATE',store_id='store',store_epoch='epoch',
                   authority_state='current',blockers=['mm_recovery_quarantined'],
                   **{key:True for key in recovery._PROOFS})
        cases=[dict(domain=name) for name in recovery.FULL_DOMAINS if name!='multimodal']
        cases += [dict(domain='multimodal',state=state) for state in ('QUARANTINED','RECONCILING','READY')]
        cases += [dict(domain='multimodal',epoch=None),dict(domain='multimodal',store_id=None),
                  dict(domain='multimodal',preactivation=False)]
        for case in cases:
            with self.subTest(**case):
                status=dict(value,state=case.get('state',value['state']))
                options=dict(domain='multimodal',epoch='epoch',store_id='store',preactivation=True)
                options.update({k:v for k,v in case.items() if k!='state'})
                self.assertIn('host_domain_blocked',recovery._domain_blockers(status,**options))

    @contextmanager
    def selected_real_mm(self):
        """Use the explicit B05 PYTHONPATH source, otherwise this checkout's baseline."""
        import importlib.util
        import sys
        import adapters.multimodal.production as baseline
        repo=Path(__file__).resolve().parents[3]
        candidates=[Path(entry)/'adapters/multimodal/production.py'
                    for entry in os.environ.get('PYTHONPATH','').split(os.pathsep)
                    if entry and Path(entry).resolve()!=repo]
        source=next((p for p in candidates if p.is_file()),None)
        if source is None:
            yield baseline
            return
        alias='adapters.multimodal.b14_quarantine_b05'
        spec=importlib.util.spec_from_file_location(alias,source)
        module=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{alias:module}):
            spec.loader.exec_module(module)
            with patch.object(baseline,'MMJobStore',module.MMJobStore):yield module

    def check_real_mm_completion_failure(self, *, capability, epoch_changed=False):
        from deploy.mimi_cli import recovery
        with self.selected_real_mm() as module:
            supported=callable(getattr(module.MMRecoveryGuard,'quarantine',None))
            if supported!=capability:
                self.skipTest('CAPABILITY: selected B05 guard '+('has quarantine; baseline-only case'
                    if supported else 'has no quarantine; requires B05 #322 API'))
            source_ports=self.ports();data=source_ports['multimodal'].data_root
            (data/'receipts.json').unlink()
            live=recovery.MultimodalRecoveryPort(data,control_root=source_ports['multimodal'].control_root)
            live.guard.initialize_live();trusted_store_id=live.guard.status()['store_id']
            source_ports['multimodal']=live
            with install_fence(self.root) as fence:
                backed=recovery.backup_full(self.root,self.snap,ports=source_ports,fence=fence)
            self.assertEqual(backed['state'],'backed_up_full',backed)
            ports=self.ports(restored=True)
            port=recovery.MultimodalRecoveryPort(ports['multimodal'].data_root,
                control_root=ports['multimodal'].control_root,
                eligibility=lambda status:{k:True for k in recovery._PROOFS})
            ports['multimodal']=port
            prepare=port.prepare_restore;write=recovery._write_bytes
            observed={};order=[]
            def host_fixture(target,*,owned):
                prepare(target,owned=owned)
                # Synthetic current-host provisioning, never archived authority.
                port.guard.initialize_live()
                with port.guard._control() as head:head['store_id']=trusted_store_id
            for name,p in ports.items():
                action=p.activate
                def record(receipt,name=name,action=action):
                    order.append(name)
                    result=action(receipt)
                    if name=='multimodal':
                        observed.update(receipt=receipt,epoch=port.guard.status()['store_epoch'])
                    return result
                p.activate=record
            def fail(path,raw,owned):
                if Path(path)==self.target/'recovery-complete.json':
                    self.assertEqual(port.guard.status()['state'],'READY')
                    if epoch_changed:
                        with port.guard._control() as head:head['store_epoch']='f'*32
                    raise OSError('completion_failure')
                return write(path,raw,owned)
            with patch.object(port,'prepare_restore',side_effect=host_fixture), \
                 patch.object(recovery,'_write_bytes',side_effect=fail):
                result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
            self.assert_failed_recovery(result)
            self.assertEqual(result['reason'],'OSError')
            self.assertEqual(order,[n for n in recovery.FULL_DOMAINS if n!='multimodal']+['multimodal'])
            status=port.guard.status()
            if capability and not epoch_changed:
                self.assertEqual(status['state'],'QUARANTINED')
                self.assertNotEqual(status['store_epoch'],observed['epoch'])
                self.assertEqual(result['activated_unrevertable'],[])
                self.assertEqual(result['rollback_errors'],[])
                with port.guard._control() as head:self.assertEqual(head['leases'],{})
                self.assertEqual(port.quarantine(observed['receipt'])['store_epoch'],status['store_epoch'])
            else:
                self.assertEqual(status['state'],'READY')
                self.assertEqual(result['activated_unrevertable'],['multimodal'])
                if epoch_changed:
                    self.assertEqual(status['store_epoch'],'f'*32)
                    self.assertEqual(result['rollback_errors'],[dict(domain='multimodal',operation='quarantine',
                        reason='MMRecoveryError',exception_type='MMRecoveryError',
                        message='mm_quarantine_epoch_changed')])
                else:
                    self.assertIsNone(getattr(port,'quarantine',None))
                    self.assertEqual(result['rollback_errors'],[])
            self.assertTrue(all(p.state=='QUARANTINED' for n,p in ports.items() if n!='multimodal'))

    def test_real_b05_quarantine_completion_failure_rotates_epoch(self):
        self.check_real_mm_completion_failure(capability=True)

    def test_real_b05_quarantine_rejects_changed_epoch(self):
        self.check_real_mm_completion_failure(capability=True,epoch_changed=True)

    def test_real_baseline_mm_without_quarantine_reports_unrevertable(self):
        self.check_real_mm_completion_failure(capability=False)

    def test_real_b05_full_absent_target_begin_copy_reconcile_chain(self):
        import importlib.util
        import sys
        if importlib.util.find_spec('httpx') is None:
            self.skipTest('ENVIRONMENT: prescribed runtime lacks httpx; real B05 Full smoke NOT RUN')
        from deploy.mimi_cli import recovery
        repo=Path(__file__).resolve().parents[3]
        candidates=[Path(entry)/'adapters/multimodal/production.py'
                    for entry in os.environ.get('PYTHONPATH','').split(os.pathsep)
                    if entry and Path(entry).resolve()!=repo]
        source=next((p for p in candidates if p.is_file()),None)
        if source is None:
            self.skipTest('ENVIRONMENT: add the read-only B05 checkout to PYTHONPATH; real B05 Full smoke NOT RUN')
        # Load B05's actual class even though -m unittest puts this worktree
        # first on sys.path. No source or dependency installation is performed.
        alias='adapters.multimodal.b14_real_b05_smoke'
        spec=importlib.util.spec_from_file_location(alias,source)
        module=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{alias:module}):
            spec.loader.exec_module(module)
            with patch('adapters.multimodal.production.MMJobStore',module.MMJobStore):
                source_ports=self.ports()
                data=source_ports['multimodal'].data_root
                (data/'receipts.json').unlink()
                live=recovery.MultimodalRecoveryPort(data,control_root=source_ports['multimodal'].control_root)
                live.guard.initialize_live()
                # Independent synthetic CURRENT host identity, read before the
                # snapshot. Neither target authority nor processing eligibility
                # is recovered from the archived descriptor.
                trusted_store_id=live.status()['store_id']
                source_ports['multimodal']=live
                with install_fence(self.root) as fence:
                    backed=recovery.backup_full(self.root,self.snap,ports=source_ports,fence=fence)
                self.assertEqual(backed['state'],'backed_up_full',backed)
                ports=self.ports(restored=True)
                restore=recovery.MultimodalRecoveryPort(ports['multimodal'].data_root,
                    control_root=ports['multimodal'].control_root)
                ports['multimodal']=restore
                self.assertFalse(self.target.exists());self.assertIsNone(restore._guard)
                prepare=restore.prepare_restore;observed=[]
                def host_fixture(target,*,owned):
                    prepare(target,owned=owned)
                    self.assertIn(restore.data_root,owned)
                    self.assertEqual(restore.data_root.stat().st_mode & 0o777,0o700)
                    # Synthetic external host provisioning for the new path/inode
                    # (B05 provides no portable authority-adoption API). This is
                    # test setup, never an archived authority or production claim.
                    restore.guard.initialize_live()
                    with restore.guard._control() as head:head['store_id']=trusted_store_id
                reconcile=restore.reconcile
                def readback(ticket):
                    receipt=reconcile(ticket)
                    observed.append(restore.guard.status()['state'])
                    return receipt
                with patch.object(restore,'prepare_restore',side_effect=host_fixture), \
                     patch.object(restore,'begin_restore',wraps=restore.begin_restore) as begin, \
                     patch.object(restore,'restore_copy',wraps=restore.restore_copy) as copy, \
                     patch.object(restore,'reconcile',side_effect=readback) as reconciled:
                    result=recovery.restore_full_isolated(self.snap,self.target,ports=ports)
                begin.assert_called_once();reconciled.assert_called_once()
                self.assertEqual(copy.call_count,len(backed['domains']['multimodal']['files']))
                self.assertEqual(observed,['READY_TO_ACTIVATE'])
                # Lifecycle chain proven; MM-PROCESS/1 remains uncertified and
                # the other six domains remain contract fakes.
                self.assert_failed_recovery(result)
                self.assertEqual(result['reason'],'full_recovery_domains_blocked')
                self.assertIn('multimodal',result['domain_blockers'])
                self.assertEqual(result['rollback_errors'],[])
                self.assertEqual(restore.guard.status()['state'],'QUARANTINED')
                for logical in backed['domains']['multimodal']['files']:
                    self.assertEqual((restore.data_root/logical).read_bytes(),(self.snap/'domains/multimodal'/logical).read_bytes())

    def test_multimodal_constructor_is_lazy_and_preparation_is_owned_and_bounded(self):
        from deploy.mimi_cli.recovery import MultimodalRecoveryPort
        control=self.base/'mm-control';control.mkdir(mode=0o700)
        port=MultimodalRecoveryPort(self.target/'domains/multimodal',control_root=control)
        self.assertIsNone(port._guard);self.assertFalse(self.target.exists())
        self.target.mkdir(mode=0o700);(self.target/'domains').mkdir(mode=0o700)
        owned={};port.prepare_restore(self.target,owned=owned)
        self.assertEqual(port.data_root.stat().st_mode & 0o777,0o700)
        self.assertIn(port.data_root,owned)
        outside=self.base/'outside-mm'
        bad=MultimodalRecoveryPort(outside,control_root=control)
        with self.assertRaisesRegex(ValueError,'domain_restore_binding_mismatch'):
            bad.prepare_restore(self.target,owned=owned)
        self.assertFalse(outside.exists())

    def test_final_path_memory_sibling_is_retained_on_core_publication_failure(self):
        from deploy.mimi_cli import recovery
        self.snapshot_full();actual=os.link;reached=[]
        db=self.target/'data/core.sqlite3'
        marker=Path(str(db)+'.memory-control.json')
        cleanup=recovery._cleanup
        def guarded_cleanup(owned):
            self.assertNotIn(marker,owned)
            self.assertNotIn(Path(str(db)+'.memory-authority.json'),owned)
            return cleanup(owned)
        def fail(src,dst,*a,**kw):
            if Path(dst)==db:
                reached.append(dst)
                # The durable sibling must already bind the FINAL database path.
                self.assertEqual(json.loads(marker.read_text())['store_id'],str(db))
                raise OSError('db_publication_failure')
            return actual(src,dst,*a,**kw)
        with patch('os.link',side_effect=fail),patch.object(recovery,'_cleanup',side_effect=guarded_cleanup):
            result=recovery.restore_core_isolated(self.snap/'core',self.target,memory_contract=ContractMemoryFake())
        self.assertEqual(result['state'],'failed')
        self.assertEqual(reached,[db])
        self.assertEqual(json.loads(marker.read_text())['store_id'],str(db))
        self.assertFalse(db.exists())
        contract=recovery._memory_contract()
        if contract is not None:
            before=marker.read_bytes()
            from assisthub_core import backup
            # A retry cannot erase a failed publication's fence or adopt it.
            self.assertIs(backup.restore(self.snap/'core',db,self.target/'data/blobs'),False)
            with self.assertRaisesRegex(ValueError,'memory_continuity_exists'):
                contract.restore(self.snap/'core',db,self.target/'data/blobs')
            self.assertEqual(marker.read_bytes(),before)
            self.assertFalse(db.exists())

    def test_bound_memory_snapshot_uses_original_source_and_existing_writer_fence(self):
        from deploy.mimi_cli import recovery
        from assisthub_core import backup
        from assisthub_core.store import Store
        from assisthub_core import memory_service
        from types import SimpleNamespace
        db=self.root/'data/core.sqlite3';blobs=self.root/'data/blobs'
        store=Store(db,blobs)
        guard=SimpleNamespace(store=store,status=lambda:dict(store_id=str(db),store_epoch='live',
                              state='READY',authority_state='current'))
        contract=recovery.CoreMemoryContract(lambda p:(Path(str(p)+'.memory-authority.json'),
            Path(str(p)+'.memory-control.json')),lambda p:guard if Path(p)==db else None)
        real_guard=callable(getattr(memory_service,'bind_host_memory',None))
        if real_guard:
            guard=memory_service.bind_host_memory(store,provision=True)
            contract=recovery._memory_contract()
        actual=backup.snapshot;observed=[]
        def snapshot(source,blob_dir,destination,*,recovery_guard):
            self.assertEqual(Path(source),db);self.assertEqual(Path(blob_dir),blobs)
            self.assertIs(recovery_guard,guard);observed.append(source)
            return (actual(source,blob_dir,destination,recovery_guard=recovery_guard) if real_guard else
                    actual(source,blob_dir,destination))
        try:
            with patch.object(backup,'snapshot',side_effect=snapshot),install_fence(self.root) as fence:
                result=recovery._backup_core(self.root,self.snap,fence=fence,memory_contract=contract)
            self.assertEqual(result['state'],'backed_up_core',result)
            self.assertEqual(observed,[db])
        finally:store.close()

    def test_cleanup_never_adopts_concurrently_replaced_output_inode(self):
        from deploy.mimi_cli import recovery
        destination=self.base/'owned-output';replacement=self.base/'replacement'
        replacement.write_bytes(b'concurrent-user');owned={};actual=os.fsync
        def replace(fd):
            actual(fd)
            os.replace(replacement,destination)
        with patch('os.fsync',side_effect=replace):recovery._write_bytes(destination,b'ours',owned)
        self.assertEqual(recovery._cleanup(owned),[str(destination)])
        self.assertEqual(destination.read_bytes(),b'concurrent-user')

    def test_forged_authority_sibling_and_wrong_marker_binding_refuse(self):
        from deploy.mimi_cli import recovery
        db=self.base/'isolated.db';contract=ContractMemoryFake()
        marker=Path(str(db)+'.memory-control.json')
        marker.write_text(json.dumps(dict(store_id='wrong-host',store_epoch='a'*32,recovery_id='b'*32,state='QUARANTINED')))
        marker.chmod(0o600)
        with self.assertRaises(ValueError):contract.outputs(db)
        Path(str(db)+'.memory-authority.json').write_bytes(b'never-adopt-this')
        with self.assertRaisesRegex(ValueError,'memory_authority_must_not_be_restored'):contract.outputs(db)
        self.assertEqual(Path(str(db)+'.memory-authority.json').read_bytes(),b'never-adopt-this')


class RealMultimodalPortTests(unittest.TestCase):
    def test_real_guard_snapshot_restore_epoch_and_uncertified_processing_gate(self):
        import importlib.util
        if importlib.util.find_spec('httpx') is None:
            self.skipTest('ENVIRONMENT: prescribed runtime lacks httpx; real B05 smoke NOT RUN')
        from deploy.mimi_cli.recovery import MultimodalRecoveryPort
        with tempfile.TemporaryDirectory(dir='/private/tmp') as tmp:
            data,control=(Path(tmp)/n for n in ('data','external-control'))
            data.mkdir(mode=0o700);control.mkdir(mode=0o700)
            port=MultimodalRecoveryPort(data,control_root=control)
            port.guard.initialize_live();old=port.status()['store_epoch']
            with port.snapshot_fence(recovery_id='local-snapshot',expected_epoch=old,mode='reject',deadline=__import__('time').monotonic()+2) as ticket:
                manifest=port.snapshot_manifest(ticket)
            copy=Path(tmp)/'package';copy.mkdir(mode=0o700)
            for logical in manifest['files']:(copy/logical).write_bytes((data/logical).read_bytes())
            restore=port.begin_restore(recovery_id='local-restore',snapshot_manifest=manifest)
            for logical in manifest['files']:port.restore_copy(restore,logical,copy/logical)
            receipt=port.reconcile(restore);result=port.activate(receipt)
            self.assertEqual(result['state'],'READY')
            self.assertNotEqual(old,result['store_epoch'])
            self.assertIn('mm_processing_authority_uncertified',result['blockers'])
            with self.assertRaises(Exception):port.guard.assert_epoch(old)
