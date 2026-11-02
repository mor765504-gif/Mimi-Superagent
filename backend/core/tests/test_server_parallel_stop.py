"""Real Core listener and connection lifecycle; isolated local sockets."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from assisthub_core.server import CoreServer


class ParallelStopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='stop523-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = CoreServer(self.root/'db', self.root/'blobs', self.root/'public', host_socket_path=self.root/'host')

    def test_both_real_listener_shutdowns_enter_before_release(self):
        server = self.server
        server.start()
        entered = [threading.Event(), threading.Event()]
        release = threading.Event()
        errors = []
        listeners = [server._sock_server, server._host_sock_server]
        originals = [listener.shutdown for listener in listeners]
        def wrap(index):
            def shutdown():
                entered[index].set()
                if not release.wait(5):
                    raise RuntimeError('barrier_timeout')
                return originals[index]()
            return shutdown
        def stop():
            try: server.stop()
            except BaseException as exc: errors.append(exc)
        with patch.object(listeners[0], 'shutdown', wrap(0)), patch.object(listeners[1], 'shutdown', wrap(1)):
            worker = threading.Thread(target=stop)
            worker.start()
            try:
                self.assertTrue(entered[0].wait(2), 'public shutdown not entered')
                self.assertTrue(entered[1].wait(2), 'host shutdown not entered')
                self.assertTrue(worker.is_alive())
            finally:
                release.set(); worker.join(8)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
        self.assertFalse((self.root/'public').exists()); self.assertFalse((self.root/'host').exists())

    def test_unstarted_stop_closes_both(self):
        self.server.stop()
        self.assertFalse((self.root/'public').exists()); self.assertFalse((self.root/'host').exists())

    def test_partially_started_host_only(self):
        server = self.server
        server._host_thread = threading.Thread(target=server._host_sock_server.serve_forever, daemon=True)
        server._host_thread.start()
        server.stop()
        self.assertFalse(server._host_thread.is_alive())
        self.assertFalse((self.root/'public').exists()); self.assertFalse((self.root/'host').exists())

    def test_shutdown_error_is_propagated_after_helper_finishes(self):
        server=self.server; server.start(); finished=threading.Event()
        original=server._host_sock_server.shutdown
        def fail(): raise RuntimeError('synthetic_shutdown_failure')
        def host():
            try: return original()
            finally: finished.set()
        with patch.object(server._sock_server,'shutdown',fail), patch.object(server._host_sock_server,'shutdown',host):
            with self.assertRaisesRegex(RuntimeError,'synthetic_shutdown_failure'):
                server.stop()
        self.assertTrue(finished.is_set())
        with server.store._lock:
            self.assertEqual(server.store.conn.execute('SELECT 1').fetchone()[0],1)
        server.stop()

    def test_host_shutdown_error_is_propagated(self):
        server=self.server; server.start(); finished=threading.Event()
        original=server._sock_server.shutdown
        def fail(): raise RuntimeError('synthetic_host_shutdown_failure')
        def public():
            try: return original()
            finally: finished.set()
        with patch.object(server._host_sock_server,'shutdown',fail), patch.object(server._sock_server,'shutdown',public):
            with self.assertRaisesRegex(RuntimeError,'synthetic_host_shutdown_failure'):
                server.stop()
        self.assertTrue(finished.is_set())
        with server.store._lock:
            self.assertEqual(server.store.conn.execute('SELECT 1').fetchone()[0],1)
        server.stop()

    def test_both_shutdown_errors_are_visible(self):
        server=self.server;server.start()
        def fail_public(): raise RuntimeError('public_failure')
        def fail_host(): raise RuntimeError('host_failure')
        with patch.object(server._sock_server,'shutdown',fail_public), patch.object(server._host_sock_server,'shutdown',fail_host):
            with self.assertRaisesRegex(RuntimeError,'public_failure') as failure:
                server.stop()
        self.assertRegex(str(failure.exception.__cause__),'host_failure')
        with server.store._lock:
            self.assertEqual(server.store.conn.execute('SELECT 1').fetchone()[0],1)
        server.stop()

    def test_helper_start_failure_falls_back_and_closes_real_core(self):
        server=self.server;server.start()
        from assisthub_core.core_protocol import CoreClient
        CoreClient(self.root/'public').ping();CoreClient(self.root/'host').ping()
        original=threading.Thread.start
        def fail_helper(thread):
            if getattr(thread._target,'__name__',None)=='stop_host':
                raise RuntimeError('helper_start_failed')
            return original(thread)
        try:
            with patch.object(threading.Thread,'start',fail_helper):
                try: server.stop()
                except RuntimeError:
                    print('RED_SOCKETS', (self.root/'public').exists(), (self.root/'host').exists(),
                          'STORE',server.store.conn.execute('SELECT 1').fetchone()[0],flush=True)
                    raise
            self.assertFalse((self.root/'public').exists());self.assertFalse((self.root/'host').exists())
            self.assertFalse(server._thread.is_alive());self.assertFalse(server._host_thread.is_alive())
            import sqlite3
            with self.assertRaises(sqlite3.ProgrammingError):server.store.conn.execute('SELECT 1')
        finally:
            if (self.root/'public').exists():server.stop()

    def test_helper_constructor_failure_falls_back(self):
        server=self.server;server.start()
        with patch('assisthub_core.server.threading.Thread',side_effect=RuntimeError('helper_construct_failed')):
            server.stop()
        self.assertFalse((self.root/'public').exists());self.assertFalse((self.root/'host').exists())
        self.assertFalse(server._thread.is_alive());self.assertFalse(server._host_thread.is_alive())

    def test_start_raises_after_helper_started_joins_without_double_shutdown(self):
        server=self.server;server.start();original=threading.Thread.start;started=[]
        host_shutdown=server._host_sock_server.shutdown
        def after_start(thread):
            result=original(thread)
            if getattr(thread._target,'__name__',None)=='stop_host':
                started.append(thread);raise RuntimeError('helper_after_start')
            return result
        with patch.object(threading.Thread,'start',after_start), patch.object(server._host_sock_server,'shutdown',wraps=host_shutdown) as shutdown:
            server.stop()
        self.assertEqual(len(started),1);self.assertFalse(started[0].is_alive());self.assertEqual(shutdown.call_count,1)
        self.assertFalse((self.root/'public').exists());self.assertFalse((self.root/'host').exists())

    def test_start_failure_with_fallback_failure_preserves_cause(self):
        server=self.server;server.start();original=threading.Thread.start
        def fail_helper(thread):
            if getattr(thread._target,'__name__',None)=='stop_host':raise RuntimeError('helper_start_failed')
            return original(thread)
        def fail_cleanup():raise OSError('fallback_shutdown_failed')
        try:
            with patch.object(threading.Thread,'start',fail_helper), patch.object(server._host_sock_server,'shutdown',fail_cleanup):
                with self.assertRaisesRegex(RuntimeError,'helper_start_failed') as error:server.stop()
                self.assertIsInstance(error.exception.__cause__,OSError)
                self.assertEqual(str(error.exception.__cause__),'fallback_shutdown_failed')
            self.assertEqual(server.store.conn.execute('SELECT 1').fetchone()[0],1)
        finally:server.stop()

    def test_start_failure_with_public_cleanup_failure_preserves_cause(self):
        server=self.server;server.start();original=threading.Thread.start
        def fail_helper(thread):
            if getattr(thread._target,'__name__',None)=='stop_host':raise RuntimeError('helper_start_failed')
            return original(thread)
        def fail_cleanup():raise OSError('public_shutdown_failed')
        try:
            with patch.object(threading.Thread,'start',fail_helper), patch.object(server._sock_server,'shutdown',fail_cleanup):
                with self.assertRaisesRegex(RuntimeError,'helper_start_failed') as error:server.stop()
                self.assertIsInstance(error.exception.__cause__,OSError)
                self.assertEqual(str(error.exception.__cause__),'public_shutdown_failed')
            self.assertEqual(server.store.conn.execute('SELECT 1').fetchone()[0],1)
        finally:server.stop()
