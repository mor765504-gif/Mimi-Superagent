"""Synthetic writer identity and host shutdown regressions for CORE-02/03."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

import assisthub_core
from assisthub_core.memory_service import bind_host_memory, preflight_host_memory
from assisthub_core.service_host import ServiceUnavailable
from assisthub_core.store import Store, WriterLockError


class StoreLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='core-lifecycle-', dir='/tmp')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.db = self.root/'core.db'
        self.blobs = self.root/'blobs'

    def open_store(self, db=None):
        store = Store(db or self.db, self.blobs)
        self.addCleanup(store.close)
        return store

    def assert_fd_closed(self, fd):
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_same_path_and_symlink_aliases_exclude_writers_and_restart(self):
        first = self.open_store()
        leaf = self.root/'alias.db'
        leaf.symlink_to(self.db)
        ancestor = self.root/'ancestor'
        ancestor.symlink_to(self.root, target_is_directory=True)
        relative = Path(os.path.relpath(self.db))
        for path in (self.db, leaf, ancestor/'core.db', relative):
            with self.subTest(path=path), self.assertRaises(WriterLockError):
                with Store(path, self.blobs):
                    pass
        first.command('record_task', {'title':'persisted'})
        first.close()
        for path in (leaf, ancestor/'core.db', relative):
            with self.subTest(restart=path), Store(path, self.blobs) as restarted:
                self.assertEqual(restarted.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)
                self.assertEqual(restarted.database_path, str(self.db))
                self.assertEqual(restarted._lock_path, str(self.db)+'.lock')

    def test_new_database_through_ancestor_and_dangling_leaf_symlinks(self):
        ancestor = self.root/'ancestor'
        ancestor.symlink_to(self.root, target_is_directory=True)
        leaf = ancestor/'alias.db'
        leaf.symlink_to('new.db')
        with Store(leaf, self.blobs) as first:
            self.assertEqual(first.database_path, str(self.root/'new.db'))
            with self.assertRaises(WriterLockError):
                with Store(self.root/'new.db', self.blobs):
                    pass

    def test_hardlink_created_during_writer_lifetime_cannot_open_second_writer(self):
        first = self.open_store()
        alias = self.root/'hard.db'
        os.link(self.db, alias)
        for path in (self.db, alias):
            with self.subTest(path=path), self.assertRaises(WriterLockError):
                with Store(path, self.blobs):
                    pass
        first.close()
        alias.unlink()
        self.open_store()

    def test_real_server_stop_releases_pinned_descriptor_and_restarts(self):
        from assisthub_core.server import CoreServer
        for unused in range(2):
            host = CoreServer(self.db, self.blobs, self.root/'public.sock',
                              host_socket_path=self.root/'host.sock')
            database_fd = host.store._database_fd
            host.start()
            try:
                self.assertEqual(host.memory_guard.status()['state'], 'READY')
            finally:
                host.stop()
            self.assert_fd_closed(database_fd)
            self.assertEqual(host.store._database_fd, -1)
            host.store.close()

    def test_hardlinks_refused_before_sqlite_open_even_without_active_writer(self):
        self.open_store().close()
        alias = self.root/'hard.db'
        os.link(self.db, alias)
        before = self.db.read_bytes()
        for path in (self.db, alias):
            with self.subTest(path=path):
                with patch('assisthub_core.store._connect', side_effect=AssertionError('SQLite opened')):
                    with self.assertRaisesRegex(WriterLockError, 'hardlink'):
                        Store(path, self.blobs)
                with self.assertRaisesRegex(ValueError, 'memory_database_alias_refused'):
                    preflight_host_memory(path, self.blobs, adopt=True)
        self.assertEqual(self.db.read_bytes(), before)
        alias.unlink()
        self.open_store().command('record_task', {'title':'single link restored'})

    def test_separate_process_alias_exclusion_and_restart(self):
        first = self.open_store()
        alias = self.root/'alias.db'
        alias.symlink_to(self.db)
        script = '''
import sys
from assisthub_core.store import Store, WriterLockError
try:
    store = Store(sys.argv[1], sys.argv[2])
except WriterLockError:
    print('excluded')
else:
    store.command('record_task', {'title':'child'})
    store.close()
    print('opened')
'''
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=str(Path(assisthub_core.__file__).resolve().parent.parent))
        def run():
            result = subprocess.run([sys.executable, '-c', script, str(alias), str(self.blobs)],
                                    env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            return result.stdout.strip()
        self.assertEqual(run(), 'excluded')
        first.close()
        self.assertEqual(run(), 'opened')
        with Store(self.db, self.blobs) as restarted:
            self.assertEqual(restarted.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)

    def test_wrapped_unwrapped_and_captured_close_release_all_descriptors_once(self):
        for mode in ('plain', 'wrapped', 'captured', 'class', 'connection'):
            with self.subTest(mode=mode):
                store = self.open_store()
                captured = store.close
                database_fd, lock_fd = store._database_fd, store._lock_fd
                guard = None
                if mode != 'plain':
                    guard = bind_host_memory(store, provision=(mode == 'wrapped'))
                    owned_fd = store._memory_writer_lifetime._owned_fd
                if mode == 'captured':
                    captured()
                elif mode == 'class':
                    Store.close(store)
                elif mode == 'connection':
                    store.conn.close()
                store.close()
                self.assertEqual(store._database_fd, -1)
                self.assertEqual(store._lock_fd, -1)
                self.assert_fd_closed(database_fd)
                self.assert_fd_closed(lock_fd)
                if guard:
                    self.assert_fd_closed(owned_fd)
                    with self.assertRaises(ServiceUnavailable):
                        guard.authority.identity()
                replacement = self.open_store()
                self.assertEqual(replacement._lock_fd, lock_fd)
                store.close()
                captured()
                Store.close(store)
                replacement.command('record_task', {'title':'successor'})
                with self.assertRaises(WriterLockError):
                    Store(self.db, self.blobs)
                replacement.close()

    def test_wrapper_preserves_reused_unowned_lock_descriptor(self):
        store = self.open_store()
        bind_host_memory(store, provision=True)
        old_fd = store._lock_fd
        os.close(old_fd)
        other = os.open(self.root/'unrelated', os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, other)
        self.assertEqual(other, old_fd)
        store.close()
        os.fstat(other)
        self.assertEqual(store._database_fd, -1)
        self.open_store()

    def test_concurrent_repeated_close_retires_resources_once(self):
        for wrapped in (False, True):
            with self.subTest(wrapped=wrapped):
                store = self.open_store()
                if wrapped:
                    bind_host_memory(store, provision=True)
                database_fd, lock_fd = store._database_fd, store._lock_fd
                with ThreadPoolExecutor(max_workers=4) as executor:
                    list(executor.map(lambda unused: store.close(), range(16)))
                self.assert_fd_closed(database_fd)
                self.assert_fd_closed(lock_fd)
                self.open_store().close()

    def test_open_failure_releases_writer_lock(self):
        with patch('assisthub_core.store._check_schema_version', side_effect=RuntimeError('injected')):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                Store(self.db, self.blobs)
        self.open_store()

    def test_connection_close_failure_still_releases_descriptors(self):
        for wrapped in (False, True):
            with self.subTest(wrapped=wrapped):
                store = self.open_store()
                if wrapped:
                    bind_host_memory(store, provision=not Path(str(self.db)+'.memory-control.json').exists())
                    lifetime = store._memory_writer_lifetime
                database_fd, lock_fd = store._database_fd, store._lock_fd
                connection = store.conn
                connection.close()
                class BrokenConnection:
                    def close(self):
                        raise RuntimeError('injected close failure')
                if wrapped:
                    lifetime.connection = BrokenConnection()
                else:
                    store.conn = BrokenConnection()
                with self.assertRaisesRegex(RuntimeError, 'injected close failure'):
                    store.close()
                self.assert_fd_closed(database_fd)
                self.assert_fd_closed(lock_fd)
                store.close()
                self.open_store().close()


if __name__ == '__main__':
    unittest.main()
