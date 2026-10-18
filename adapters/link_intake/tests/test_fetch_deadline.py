"""DNS and wire stalls use real local blocking I/O, never publisher traffic."""
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import subprocess
import os
from pathlib import Path
import signal
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, MagicMock

from adapters.link_intake.fetch import SecureFetcher, FetchError, PinnedHTTPTransport, _connect_numeric, open_transport, system_resolver
from adapters.link_intake import fetch as fetch_module
from adapters.link_intake.tests.test_contracts import resolution
from adapters.link_intake.tests.test_fetch import Response, Transport, PDF


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.candidate = resolution().candidates[0]

    def fetcher(self, **kw):
        return SecureFetcher(self.root, clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc), **kw)

    def assert_clean(self):
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse([t.name for t in threading.enumerate() if t.name.startswith('link-fetch-')])

    @contextmanager
    def blocked_resolver(self):
        # Block only inside the production exec child, never in the host.
        native_popen=subprocess.Popen
        processes=[]
        def start(*args, **kwargs):
            process=native_popen(*args, **kwargs); processes.append(process); return process
        stalled='import socket; a,b=socket.socketpair(); a.recv(1)'
        try:
            with patch('adapters.link_intake.fetch._SYSTEM_RESOLVE',stalled), \
                 patch('adapters.link_intake.fetch.subprocess.Popen',side_effect=start):
                yield system_resolver
        finally:
            for process in processes:
                with self.assertRaises(ChildProcessError):os.waitpid(process.pid,os.WNOHANG)

    def test_blocking_dns_is_inside_absolute_deadline_and_reaped(self):
        with self.blocked_resolver() as resolve:
            transport = Transport([Response()])
            f = self.fetcher(resolver=resolve, transport=transport, deadline=time.monotonic()+0.2)
            started = time.monotonic()
            with self.assertRaisesRegex(FetchError, 'request_deadline'): f.fetch(self.candidate, 'https://fixture.invalid/a')
            self.assertLess(time.monotonic()-started, 0.65)
            self.assertFalse(transport.calls)
        self.assert_clean()

    def test_cancel_blocking_dns_reaps_child_without_dispatch(self):
        with self.blocked_resolver() as resolve:
            transport = Transport([Response()])
            f = self.fetcher(resolver=resolve, transport=transport, deadline=time.monotonic()+5)
            timer = threading.Timer(0.1, f.cancel)
            timer.start()
            started = time.monotonic()
            try:
                with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                    f.fetch(self.candidate, 'https://fixture.invalid/a')
            finally: timer.cancel(); timer.join(1)
            self.assertLess(time.monotonic()-started, 0.65)
            self.assertFalse(transport.calls)
        self.assert_clean()

    def test_dns_errors_and_private_results_reap_before_any_dispatch(self):
        def fail(*args): raise OSError('private diagnostic')
        for resolver in (fail, lambda *args: ('127.0.0.1',), lambda *args: ()):
            transport = Transport([])
            f = self.fetcher(resolver=resolver, transport=transport, deadline=time.monotonic()+2)
            with self.assertRaises(FetchError): f.fetch(self.candidate, 'https://fixture.invalid/a')
            self.assertFalse(transport.calls)
            self.assert_clean()

    def test_system_resolver_uses_os_localhost_and_reaps(self):
        # OS resolver, clean spawned interpreter; localhost must fail private policy.
        f = self.fetcher(transport=Transport([]), deadline=time.monotonic()+2)
        with self.assertRaisesRegex(FetchError, 'unsafe_address'):
            f.fetch(self.candidate, 'https://localhost/a')
        self.assert_clean()

    def test_legacy_resolver_runs_in_host_and_preserves_side_effects(self):
        for outcome in ('success', 'failure', 'deadline', 'cancel'):
            calls=[]
            def resolve(host, port):
                calls.append((os.getpid(), host, port))
                if outcome == 'deadline': f.deadline=time.monotonic()
                if outcome == 'cancel': f.cancel()
                if outcome == 'failure': raise OSError('private DNS diagnostic')
                return ('93.184.216.34',)
            transport=Transport([Response()])
            f = self.fetcher(resolver=resolve, transport=transport, deadline=time.monotonic()+0.2)
            if outcome == 'success': f.discard(f.fetch(self.candidate, 'https://fixture.invalid/a'))
            else:
                reason={'failure':'unsafe_url_or_dns','deadline':'request_deadline','cancel':'request_cancelled'}[outcome]
                with self.assertRaisesRegex(FetchError,reason):f.fetch(self.candidate, 'https://fixture.invalid/a')
                self.assertFalse(transport.calls)
            self.assertEqual(calls,[(os.getpid(),'fixture.invalid',443)])
            self.assert_clean()

    def test_system_dns_execution_unit_is_killed_and_waited_on_deadline_and_cancel(self):
        native_popen = subprocess.Popen
        processes = []
        def start(*args, **kw):
            process = native_popen(*args, **kw); processes.append(process); return process
        # Exercise the production exec/pipe/wait path with an indefinitely blocked
        # local syscall in the resolver interpreter, with no external DNS traffic.
        stalled = 'import socket; a,b=socket.socketpair(); a.recv(1)'
        for cancelled in (False, True):
            f = self.fetcher(deadline=time.monotonic()+(5 if cancelled else 0.2))
            timer = threading.Timer(0.1, f.cancel) if cancelled else None
            if timer: timer.start()
            started = time.monotonic()
            try:
                with patch('adapters.link_intake.fetch._SYSTEM_RESOLVE', stalled), \
                     patch('adapters.link_intake.fetch.subprocess.Popen', side_effect=start):
                    with self.assertRaisesRegex(FetchError, 'request_cancelled' if cancelled else 'request_deadline'):
                        f.fetch(self.candidate, 'https://fixture.invalid/a')
                self.assertLess(time.monotonic()-started, 0.65)
            finally:
                if timer: timer.cancel(); timer.join(1)
            with self.assertRaises(ChildProcessError): os.waitpid(processes[-1].pid, os.WNOHANG)
            self.assert_clean()

    def test_exec_child_is_reaped_after_success_and_invalid_output(self):
        native_popen=subprocess.Popen
        processes=[]
        def start(*args, **kwargs):
            process=native_popen(*args, **kwargs); processes.append(process); return process
        for script,reason in (
            ('import json; print(json.dumps(["93.184.216.34"]))', None),
            ('raise SystemExit(1)', 'unsafe_url_or_dns'),
            ('print("bad json")', 'unsafe_url_or_dns'),
            ('import json; print(json.dumps(["127.0.0.1"]))', 'unsafe_address'),
            ('import json; print(json.dumps(["93.184.216.34"]*65))', 'unsafe_url_or_dns'),
        ):
            with self.subTest(script=script):
                transport=Transport([Response()])
                f=self.fetcher(transport=transport,deadline=time.monotonic()+2)
                with patch('adapters.link_intake.fetch._SYSTEM_RESOLVE',script), \
                     patch('adapters.link_intake.fetch.subprocess.Popen',side_effect=start):
                    if reason is None:f.discard(f.fetch(self.candidate,'https://fixture.invalid/a'))
                    else:
                        with self.assertRaisesRegex(FetchError,reason):f.fetch(self.candidate,'https://fixture.invalid/a')
                        self.assertFalse(transport.calls)
                with self.assertRaises(ChildProcessError):os.waitpid(processes[-1].pid,os.WNOHANG)
                self.assert_clean()

    def test_real_resolver_script_enforces_child_address_limits(self):
        native_popen = subprocess.Popen
        processes = []
        def start(*args, **kwargs):
            process = native_popen(*args, **kwargs); processes.append(process); return process
        for addresses in ([f'93.184.216.{i}' for i in range(1, 66)], ['x'*129]):
            with self.subTest(address_count=len(addresses)):
                # Replace only the child getaddrinfo port; execute the production
                # validation script unchanged in a real isolated interpreter.
                script = ('import socket\nsocket.getaddrinfo=lambda *a,**kw: '
                          '[(None,None,None,None,(v,443)) for v in '+repr(addresses)+']\n'
                          + fetch_module._SYSTEM_RESOLVE)
                with patch('adapters.link_intake.fetch._SYSTEM_RESOLVE', script), \
                     patch('adapters.link_intake.fetch.subprocess.Popen', side_effect=start):
                    with self.assertRaisesRegex(FetchError, 'unsafe_url_or_dns'):
                        system_resolver('fixture.invalid', 443, deadline=time.monotonic()+2)
                # Parent-only rejection cannot satisfy this child-side assertion.
                self.assertEqual(processes[-1].returncode, 1)
                with self.assertRaises(ChildProcessError):os.waitpid(processes[-1].pid, os.WNOHANG)

    def test_resolver_grandchild_holding_stdout_cannot_extend_deadline(self):
        native_popen = subprocess.Popen
        processes = []
        marker = self.root/'grandchild.pid'
        def start(*args, **kwargs):
            process = native_popen(*args, **kwargs); processes.append(process); return process
        script = ('import pathlib,socket,subprocess,sys\n'
                  'child=subprocess.Popen([sys.executable,"-I","-S","-c","import time; time.sleep(2)"])\n'
                  f'pathlib.Path({str(marker)!r}).write_text(str(child.pid))\n'
                  'a,b=socket.socketpair(); a.recv(1)')
        try:
            with patch('adapters.link_intake.fetch._SYSTEM_RESOLVE', script), \
                 patch('adapters.link_intake.fetch.subprocess.Popen', side_effect=start):
                started = time.monotonic()
                with self.assertRaisesRegex(FetchError, 'request_deadline'):
                    system_resolver('fixture.invalid', 443, deadline=started+0.2)
                self.assertLess(time.monotonic()-started, 0.65)
            self.assertTrue(marker.exists(), 'grandchild must have inherited stdout before timeout')
            with self.assertRaises(ChildProcessError):os.waitpid(processes[-1].pid, os.WNOHANG)
        finally:
            if marker.exists():
                try:os.kill(int(marker.read_text()), signal.SIGKILL)
                except ProcessLookupError:pass
                marker.unlink()
        self.assert_clean()

    def test_numeric_tcp_wait_uses_absolute_budget_and_closes_on_cancel(self):
        # TCP bind/connect is denied by this host sandbox (see existing real TCP
        # regression). This unit node covers select-loop cancellation separately.
        for cancelled in (False, True):
            event = threading.Event(); sock = MagicMock()
            sock.connect_ex.return_value = errno.EINPROGRESS
            def not_ready(readers, writers, errors, timeout):
                event.wait(timeout)
                return [], [], []
            timer = threading.Timer(0.05, event.set) if cancelled else None
            if timer: timer.start()
            started = time.monotonic()
            try:
                with patch('adapters.link_intake.fetch.socket.socket', return_value=sock), \
                     patch('adapters.link_intake.fetch.select.select', side_effect=not_ready):
                    with self.assertRaisesRegex(FetchError if cancelled else TimeoutError,
                                                'request_cancelled' if cancelled else 'TCP deadline'):
                        _connect_numeric(('93.184.216.34', 443), timeout=30,
                            deadline=started+0.15, cancel_event=event)
                self.assertLess(time.monotonic()-started, 0.45)
                sock.close.assert_called_once()
            finally:
                if timer: timer.cancel(); timer.join(1)

    def test_nonfinite_deadlines_are_rejected(self):
        for value in (float('nan'), float('inf'), float('-inf'), True):
            with self.assertRaisesRegex(ValueError, 'fetch_deadline_invalid'):
                self.fetcher(deadline=value)

    @contextmanager
    def wire(self, mode):
        client, server = socket.socketpair()
        stop = threading.Event(); received = threading.Event(); errors = []
        def serve():
            try:
                server.settimeout(1)
                if mode != 'tls':
                    request = b''
                    while b'\r\n\r\n' not in request:
                        block = server.recv(4096)
                        if not block: return
                        request += block
                    received.set()
                    if mode == 'body':
                        server.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\nx')
                    elif mode == 'headers': server.sendall(b'HTTP/1.1 200 OK\r\nX-Drip: ')
                    elif mode == 'redirect':
                        server.sendall(b'HTTP/1.1 302 Found\r\nLocation: https://next.invalid/a\r\nContent-Length: 0\r\n\r\n')
                        return
                else:
                    received.set()
                for _ in range(60):
                    if stop.wait(0.04): return
                    if mode != 'tls': server.sendall(b'x')
            except (OSError, TimeoutError): pass
            except BaseException as exc: errors.append(exc)
            finally: server.close()
        worker = threading.Thread(target=serve, name='b09-local-wire')
        worker.start()
        try: yield client, received
        finally:
            stop.set(); client.close(); server.close(); worker.join(2)
            self.assertFalse(worker.is_alive()); self.assertEqual(errors, [])

    def test_real_header_and_body_drips_and_tls_stall_share_deadline(self):
        for mode in ('headers', 'body', 'tls'):
            with self.subTest(mode=mode), self.wire(mode) as (client, received):
                f = self.fetcher(resolver=lambda *a: ('93.184.216.34',), deadline=time.monotonic()+0.25)
                with patch('adapters.link_intake.fetch._connect_numeric', return_value=client) as dial:
                    started = time.monotonic()
                    with self.assertRaisesRegex(FetchError, 'request_deadline'):
                        f.fetch(self.candidate, ('https' if mode == 'tls' else 'http')+'://fixture.invalid/a')
                    self.assertLess(time.monotonic()-started, 0.7)
                    self.assertEqual(dial.call_count, 1)
                self.assertTrue(received.is_set())
            self.assert_clean()

    def test_cancel_real_header_and_body_drips_cleans_partial(self):
        for mode in ('headers', 'body', 'tls'):
            with self.subTest(mode=mode), self.wire(mode) as (client, received):
                f = self.fetcher(resolver=lambda *a: ('93.184.216.34',), deadline=time.monotonic()+5)
                timer = threading.Timer(0.15, f.cancel); timer.start()
                try:
                    with patch('adapters.link_intake.fetch._connect_numeric', return_value=client) as dial:
                        started = time.monotonic()
                        with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                            f.fetch(self.candidate, ('https' if mode == 'tls' else 'http')+'://fixture.invalid/a')
                        self.assertLess(time.monotonic()-started, 0.7)
                        self.assertEqual(dial.call_count, 1)
                finally: timer.cancel(); timer.join(1)
            self.assert_clean()

    def test_policy_wrapper_keeps_single_dispatch_and_native_cancellation(self):
        class Policy(PinnedHTTPTransport):
            calls = 0
            def open_with_deadline(inner, url, addresses, *, deadline):
                inner.calls += 1
                return open_transport(PinnedHTTPTransport(), url, addresses, deadline)
        with self.wire('headers') as (client, received):
            transport = Policy()
            f = self.fetcher(transport=transport, resolver=lambda *a: ('93.184.216.34',), deadline=time.monotonic()+5)
            timer = threading.Timer(0.15, f.cancel); timer.start()
            try:
                with patch('adapters.link_intake.fetch._connect_numeric', return_value=client):
                    with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                        f.fetch(self.candidate, 'http://fixture.invalid/a')
                self.assertEqual(transport.calls, 1)
            finally: timer.cancel(); timer.join(1)
        self.assert_clean()

    def test_post_override_super_inherits_cancellation_and_resets_context(self):
        class Policy(PinnedHTTPTransport):
            calls = 0
            def open_post(inner, url, addresses, *, body, content_type, deadline=None):
                inner.calls += 1
                return super().open_post(url, addresses, body=body,
                                         content_type=content_type, deadline=deadline)
        for mode in ('headers', 'body', 'tls'):
            with self.subTest(mode=mode), self.wire(mode) as (client, received):
                transport = Policy()
                f = self.fetcher(transport=transport, resolver=lambda *a: ('93.184.216.34',),
                                 deadline=time.monotonic()+5)
                previous = fetch_module._request_cancel.get()
                timer = threading.Timer(0.15, f.cancel); timer.start()
                try:
                    with patch('adapters.link_intake.fetch._connect_numeric', return_value=client), \
                         patch('adapters.link_intake.fetch.socket.create_connection', return_value=client):
                        started = time.monotonic()
                        with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                            f.post(self.candidate, ('https' if mode == 'tls' else 'http')+
                                   '://fixture.invalid/a', b'key=value')
                        self.assertLess(time.monotonic()-started, 0.7)
                    self.assertTrue(received.is_set())
                    self.assertEqual(transport.calls, 1)
                    self.assertIs(fetch_module._request_cancel.get(), previous)
                finally:timer.cancel(); timer.join(1)
            self.assert_clean()

    def test_redirect_dns_inherits_original_remaining_budget(self):
        with self.wire('redirect') as (client, received), self.blocked_resolver() as blocked:
            class Resolver:
                def __call__(inner,*args):raise AssertionError('legacy port called')
                def resolve_with_deadline(inner,host,port,*,deadline):
                    if host == 'next.invalid':return system_resolver(host,port,deadline=deadline)
                    return ('93.184.216.34',)
            f = self.fetcher(resolver=Resolver(), deadline=time.monotonic()+0.25)
            started = time.monotonic()
            with patch('adapters.link_intake.fetch._connect_numeric', return_value=client) as dial:
                with self.assertRaisesRegex(FetchError,'request_deadline'): f.fetch(self.candidate, 'http://fixture.invalid/a')
                self.assertEqual(dial.call_count, 1)
            self.assertLess(time.monotonic()-started, 0.7)
        self.assert_clean()

    def test_successful_bounded_dns_pins_and_preserves_bytes(self):
        transport = Transport([Response(PDF)])
        f = self.fetcher(resolver=lambda *a: ('93.184.216.34',), transport=transport, deadline=time.monotonic()+2)
        stage = f.fetch(self.candidate, 'https://fixture.invalid/a')
        self.assertEqual((self.root/stage.name).read_bytes(), PDF)
        self.assertEqual(transport.calls, [('https://fixture.invalid/a', ('93.184.216.34',))])
        f.discard(stage); self.assert_clean()


if __name__ == '__main__': unittest.main()
