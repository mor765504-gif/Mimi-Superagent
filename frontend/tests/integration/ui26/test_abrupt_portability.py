"""Real loopback deadline checks and fresh-checkout output/STOP behavior."""
import http.client
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from abrupt_journey import Client, Halt, check_stop, evidence_directory


class Portability(unittest.TestCase):
    def test_new_checkout_creates_local_output(self):
        with tempfile.TemporaryDirectory(prefix='u26-portable-output-', dir='/tmp') as directory:
            with patch('abrupt_journey.ROOT', Path(directory)), patch.dict(os.environ):
                os.environ.pop('UI26_EVIDENCE_DIR', None)
                expected = Path(directory)/'.local'
                self.assertFalse(expected.exists())
                self.assertEqual(evidence_directory(), expected.resolve())
                self.assertTrue(expected.is_dir())

    def test_explicit_stop_path(self):
        with tempfile.TemporaryDirectory(prefix='u26-portable-stop-', dir='/tmp') as directory:
            stop = Path(directory)/'STOP_REQUESTED'
            with patch.dict(os.environ, {'UI26_STOP_FILE':str(stop)}):
                check_stop()
                stop.touch()
                with self.assertRaises(Halt): check_stop()

    def serve(self, handler):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0)); listener.listen(); listener.settimeout(2)
        stop = threading.Event()
        errors = []
        def run():
            try:
                with listener.accept()[0] as conn:
                    conn.settimeout(1)
                    conn.recv(65536)
                    handler(conn, stop)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the deadline intentionally shuts down its owned socket
            except BaseException as error:
                errors.append(error)
        thread = threading.Thread(target=run, daemon=True); thread.start()
        def close():
            stop.set(); listener.close(); thread.join(timeout=3)
            self.assertFalse(thread.is_alive(), 'owned HTTP fixture did not stop')
            self.assertEqual(errors, [])
        self.addCleanup(close)
        return Client('http://127.0.0.1:'+str(listener.getsockname()[1]), 'ui26_test_session=fixture')

    def test_real_http_401_body_preserved(self):
        body = json.dumps({'error':'fixture denied'}).encode()
        client = self.serve(lambda conn, stop: conn.sendall(
            b'HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body))
        status, response, _ = client.request('/private')
        self.assertEqual(status, 401); self.assertEqual(response, {'error':'fixture denied'})

    def test_real_header_and_body_drip_have_absolute_deadlines(self):
        for phase in ('header','body'):
            with self.subTest(phase=phase):
                def drip(conn, stop):
                    prefix = (b'HTTP/1.1 200 OK\r\nX-Drip: ' if phase=='header' else
                              b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n\r\n{')
                    conn.sendall(prefix)
                    while not stop.wait(.025):
                        conn.sendall(b' ')
                client = self.serve(drip)
                client.http_budget_seconds = .18
                started = time.monotonic()
                with self.assertRaises((TimeoutError, OSError, http.client.HTTPException, AssertionError)):
                    client.request('/drip')
                self.assertLess(time.monotonic()-started, 1.5)
                self.doCleanups()


if __name__ == '__main__': unittest.main()
