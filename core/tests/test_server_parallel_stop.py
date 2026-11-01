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
