"""Actual Core bytes; offline restoration never starts a consumer or migration."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from deploy.mimi_cli.config import safe_path
from deploy.mimi_cli.install import install, install_fence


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
        install(self.root,self.config)
        from assisthub_core.store import Store
        store = Store(self.root/'data/core.sqlite3',self.root/'data/blobs')
        try:
            self.sha = store.put_blob(b'synthetic retained original','text/plain')['sha256']
            store.conn.execute('CREATE TABLE recovery_probe(value TEXT)')
            store.conn.execute("INSERT INTO recovery_probe VALUES ('retained')")
        finally:
            store.close()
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
        self.snapshot()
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

    def test_unresolved_source_wal_refuses_instead_of_immutable_stale_read(self):
        (self.root/'data/core.sqlite3-wal').write_bytes(b'unknown uncheckpointed writer state')
        self.assertEqual(self.backup()['state'],'failed')
        self.assertFalse(self.snap.exists())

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
