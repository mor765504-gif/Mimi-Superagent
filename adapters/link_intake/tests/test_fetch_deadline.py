"""DNS and wire stalls use real local blocking I/O, never publisher traffic."""
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import http.client
import logging
import select
import stat

import pytest
import subprocess
import os
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import traceback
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
        self.dns_processes = []
        self.scan_fixture_processes = False

    def fixture_processes(self):
        try:
            result = subprocess.run(['ps', '-axww', '-o', 'pid=,stat=,command='],
                                    capture_output=True, text=True, timeout=2)
        except PermissionError as exc:
            if exc.errno == errno.EPERM:
                self.skipTest('EPERM: sandbox denies process inventory; rerun host process-scan node')
            raise
        if result.returncode:
            if 'Operation not permitted' in result.stderr:
                self.skipTest('EPERM: sandbox denies process inventory; rerun host process-scan node')
            self.fail('process inventory failed: '+result.stderr)
        # The fixture directory is unique and is embedded in both interpreters'
        # -c argument. Zombies are not live processes, but group disappearance
        # below is deliberately stricter and does not accept zombies either.
        return [row for row in result.stdout.splitlines()
                if str(self.root) in row and not row.split()[1].startswith('Z')]

    def tearDown(self):
        try:
            for process in self.dns_processes:
                until = time.monotonic()+.5
                while time.monotonic()<until:
                    try:os.killpg(process.pid, 0)
                    except ProcessLookupError:break
                    time.sleep(.005)
                with self.assertRaises(ProcessLookupError,
                        msg='isolated resolver group survived production cleanup'):
                    os.killpg(process.pid, 0)
                with self.assertRaises(ChildProcessError):os.waitpid(process.pid, os.WNOHANG)
            if self.scan_fixture_processes:
                self.assertEqual(self.fixture_processes(), [],
                    'live process still has this fixture directory in its arguments')
        finally:
            # No test-side kill/killpg: only production sends signals. Even a
            # no-kill mutation cannot orphan this self-limiting fixture forever.
            for process in self.dns_processes:process.wait(timeout=2)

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
        self.resolver_with_stdout_descendant()

    def test_host_resolver_cleanup_leaves_no_fixture_process_arguments(self):
        self.fixture_processes()  # Skip before spawning when ps is sandbox-denied.
        self.scan_fixture_processes = True
        self.resolver_with_stdout_descendant()

    def resolver_with_stdout_descendant(self):
        native_popen = subprocess.Popen
        processes = []; probes = []
        marker = self.root/'grandchild.pid'
        late = self.root/'late-output'
        grandchild = ('import os,pathlib,time; time.sleep(.8); '
                      f'pathlib.Path({str(late)!r}).write_text("late"); '
                      'os.write(1,b"late stdout\\n")')
        def start(*args, **kwargs):
            process = native_popen(*args, **kwargs); processes.append(process)
            self.dns_processes.append(process)
            probe = os.dup(process.stdout.fileno()); os.set_blocking(probe, False); probes.append(probe)
            return process
        script = ('import os,pathlib,socket,subprocess,sys\n'
                  f'child=subprocess.Popen([sys.executable,"-I","-S","-c",{grandchild!r}])\n'
                  f'pathlib.Path({str(marker)!r}).write_text(str(child.pid)+":"+str(os.getpgid(child.pid)))\n'
                  # The timeout is longer than all production/acceptance bounds;
                  # it only protects failed mutation runs from leaking a leader.
                  'a,b=socket.socketpair(); a.settimeout(1.5)\n'
                  'try:a.recv(1)\n'
                  'except TimeoutError:pass\n'
                  'child.wait(timeout=.2)')
        try:
            with patch('adapters.link_intake.fetch._SYSTEM_RESOLVE', script), \
                 patch('adapters.link_intake.fetch.subprocess.Popen', side_effect=start):
                started = time.monotonic()
                with self.assertRaisesRegex(FetchError, 'request_deadline'):
                    system_resolver('fixture.invalid', 443, deadline=started+0.3)
                returned = time.monotonic()
                self.assertLess(returned-started, 0.65)
            self.assertTrue(marker.exists(), 'grandchild must have inherited stdout before timeout')
            pid, pgid = map(int, marker.read_text().split(':'))
            self.assertEqual(pgid, processes[-1].pid, 'descendant must share isolated DNS group')
            with self.assertRaises(ChildProcessError):os.waitpid(processes[-1].pid, os.WNOHANG)
            # SIGKILL delivery/reparenting is asynchronous. Linux may retain a
            # dead zombie; on macOS verify actual PID disappearance with kill(0).
            def exited():
                try:os.kill(pid, 0)
                except ProcessLookupError:return True
                proc = Path(f'/proc/{pid}/stat')
                try:return proc.read_text().split(') ', 1)[1].startswith('Z')
                except FileNotFoundError:return False
            until = returned+0.35
            while not exited() and time.monotonic()<until:time.sleep(.005)
            self.assertTrue(exited(), 'DNS grandchild still alive after resolver returned')
            if not Path('/proc').exists():
                with self.assertRaises(ProcessLookupError):os.kill(pid, 0)
            # Wait beyond the child's scheduled stdout/file emission, then
            # check both its side effect and the real inherited pipe's EOF.
            time.sleep(max(0, started+.95-time.monotonic()))
            self.assertFalse(late.exists(), 'descendant emitted output after return')
            self.assertEqual(os.read(probes[-1], 4096), b'')
        finally:
            for probe in probes:os.close(probe)
            if marker.exists():
                marker.unlink()
            if late.exists():late.unlink()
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

    def test_numeric_tcp_route_fallback_shares_deadline_without_bind(self):
        for code in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EAFNOSUPPORT):
            with self.subTest(errno=code):
                now = [100.0]; first = MagicMock(); second = MagicMock(); attempts = []
                def unreachable(target):
                    now[0] += .08
                    return code
                first.connect_ex.side_effect = unreachable
                second.connect_ex.return_value = errno.EINPROGRESS
                def not_ready(readers, writers, errors, timeout):
                    now[0] += timeout
                    return [], [], []
                def dial(target, **kwargs):
                    attempts.append((target, kwargs.copy()))
                    return _connect_numeric(target, **kwargs)
                with patch('adapters.link_intake.fetch.time.monotonic', side_effect=lambda: now[0]), \
                     patch('adapters.link_intake.fetch.socket.socket', side_effect=[first, second]), \
                     patch('adapters.link_intake.fetch.select.select', side_effect=not_ready), \
                     patch('adapters.link_intake.fetch._connect_numeric', side_effect=dial), \
                     patch('http.client.HTTPConnection.request') as request:
                    with self.assertRaisesRegex(TimeoutError, '^TCP deadline$'):
                        PinnedHTTPTransport(timeout=5).open('http://fixture.invalid/a',
                            ('127.0.0.2', '127.0.0.1'), deadline=100.24,
                            cancel_event=threading.Event())
                self.assertEqual([a[0][0] for a in attempts], ['127.0.0.2', '127.0.0.1'])
                self.assertEqual([a[1]['deadline'] for a in attempts], [100.24, 100.24])
                self.assertAlmostEqual(attempts[0][1]['timeout'], .24)
                self.assertAlmostEqual(attempts[1][1]['timeout'], .16)
                self.assertAlmostEqual(now[0], 100.24)
                first.close.assert_called_once(); second.close.assert_called_once()
                request.assert_not_called()

    def test_numeric_tcp_non_route_failures_and_cancel_never_fallback(self):
        for code in (errno.ECONNREFUSED, errno.ETIMEDOUT, errno.EACCES, errno.ECONNRESET, None):
            with self.subTest(errno=code):
                event = threading.Event(); sock = MagicMock()
                if code is None:event.set()
                else:sock.connect_ex.return_value = code
                with patch('adapters.link_intake.fetch.socket.socket', return_value=sock) as sockets, \
                     patch('adapters.link_intake.fetch._connect_numeric', wraps=_connect_numeric) as dial:
                    with self.assertRaises(FetchError if code is None else OSError) as caught:
                        PinnedHTTPTransport().open('http://fixture.invalid/a',
                            ('127.0.0.2', '127.0.0.1'), deadline=time.monotonic()+1, cancel_event=event)
                if code is None:self.assertEqual(str(caught.exception), 'request_cancelled')
                else:self.assertEqual(caught.exception.errno, code)
                if code is None:
                    dial.assert_not_called(); sockets.assert_not_called()
                    sock.close.assert_not_called()
                else:
                    self.assertEqual(dial.call_count, 1); self.assertEqual(sockets.call_count, 1)
                    sock.close.assert_called_once()

    def test_numeric_tcp_expired_route_budget_stops_before_next_ip(self):
        now = [100.0]; sock = MagicMock()
        def unreachable(target):
            now[0] = 100.24
            return errno.EHOSTUNREACH
        sock.connect_ex.side_effect = unreachable
        with patch('adapters.link_intake.fetch.time.monotonic', side_effect=lambda: now[0]), \
             patch('adapters.link_intake.fetch.socket.socket', return_value=sock), \
             patch('adapters.link_intake.fetch._connect_numeric', wraps=_connect_numeric) as dial:
            with self.assertRaisesRegex(FetchError, '^request_deadline$'):
                PinnedHTTPTransport().open('http://fixture.invalid/a',
                    ('127.0.0.2', '127.0.0.1'), deadline=100.24, cancel_event=threading.Event())
        self.assertEqual(dial.call_count, 1); sock.close.assert_called_once()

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

    def test_capture_validation_boundary_refuses_deadline_and_cancel_and_cleans(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                f = self.fetcher(resolver=lambda *a: ('93.184.216.34',),
                                 transport=Transport([Response()]), deadline=time.monotonic()+10)
                url = 'https://fixture.invalid/a'
                stage = f.fetch(self.candidate, url)
                f.bind_capture(self.candidate, url, stage)
                verify = f.verify_representation
                now = [100.0]
                f.deadline = 101.0
                def validated(*args):
                    verify(*args)
                    if cancelled:f.cancel()
                    else:now[0] = f.deadline  # equality must expire, not only >
                with patch.object(f, 'verify_representation', side_effect=validated) as checked, \
                     patch('adapters.link_intake.fetch.time.monotonic', side_effect=lambda: now[0]):
                    with self.assertRaisesRegex(FetchError,
                            '^request_cancelled$' if cancelled else '^request_deadline$'):
                        f.fetch(self.candidate, url)
                    checked.assert_called_once_with(stage, self.candidate.mime)
                self.assertNotIn(self.candidate.locator, f._captures)
                self.assert_clean()

    def test_final_fsync_boundary_refuses_deadline_and_cancel_and_cleans(self):
        native_fsync = os.fsync
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                response = Response()
                f = self.fetcher(resolver=lambda *a: ('93.184.216.34',),
                                 transport=Transport([response]), deadline=101.0)
                now = [100.0]; boundaries = []
                def fsync(fd):
                    native_fsync(fd)
                    boundaries.append('root' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
                    if boundaries[-1] == 'root':
                        if cancelled:f.cancel()
                        else:now[0] = f.deadline
                with patch('adapters.link_intake.fetch.os.fsync', side_effect=fsync), \
                     patch('adapters.link_intake.fetch.time.monotonic', side_effect=lambda: now[0]):
                    with self.assertRaisesRegex(FetchError,
                            '^request_cancelled$' if cancelled else '^request_deadline$'):
                        f.fetch(self.candidate, 'https://fixture.invalid/a')
                self.assertEqual(boundaries, ['file', 'root'])
                self.assertTrue(response.closed)
                self.assert_clean()

    @contextmanager
    def tcp_listener(self, backlog=1):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            try:listener.bind(('127.0.0.1', 0))
            except OSError as exc:
                if exc.errno == errno.EPERM:self.skipTest('EPERM: sandbox denies local TCP bind; rerun on host')
                raise
            listener.listen(backlog)
            yield listener
        finally:listener.close()

    @contextmanager
    def saturated_tcp(self):
        # Hold completed and pending connections without ever accepting them.
        # A pending real connect proves the platform's accept queue is full.
        with self.tcp_listener() as listener:
            fillers = []
            try:
                for _ in range(128):
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    fillers.append(sock); sock.setblocking(False)
                    code = sock.connect_ex(listener.getsockname())
                    self.assertIn(code, (0, errno.EINPROGRESS, errno.EWOULDBLOCK))
                    _, ready, errors = select.select([], [sock], [sock], .03)
                    if not ready and not errors:break
                    self.assertEqual(sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR), 0)
                else:self.skipTest('host TCP accept queue could not be saturated without accept')
                yield listener.getsockname()
            finally:
                for sock in fillers:sock.close()

    def test_real_numeric_tcp_completes_http_exchange(self):
        with self.tcp_listener() as listener:
            listener.settimeout(1)
            requests = []; errors = []
            def serve():
                try:
                    conn, _ = listener.accept()
                    with conn:
                        conn.settimeout(1); request = b''
                        while b'\r\n\r\n' not in request:
                            block = conn.recv(4096)
                            if not block:break
                            request += block
                        requests.append(request)
                        conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok')
                except BaseException as exc:errors.append(exc)
            worker = threading.Thread(target=serve, name='b09-local-tcp')
            worker.start()
            connection = http.client.HTTPConnection('fixture.invalid')
            try:
                connection.sock = _connect_numeric(listener.getsockname(), timeout=5,
                    deadline=time.monotonic()+.7, cancel_event=threading.Event())
                connection.request('GET', '/fixture')
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b'ok')
                response.close()
            finally:connection.close(); worker.join(2)
            self.assertFalse(worker.is_alive()); self.assertEqual(errors, [])
            self.assertEqual(len(requests), 1)
            self.assertTrue(requests[0].startswith(b'GET /fixture HTTP/1.1\r\n'))

    def test_real_numeric_tcp_full_backlog_obeys_absolute_deadline(self):
        with self.saturated_tcp() as address:
            started = time.monotonic(); deadline = started+.15
            with self.assertRaisesRegex(TimeoutError, 'TCP deadline'):
                _connect_numeric(address, timeout=5, deadline=deadline, cancel_event=threading.Event())
            elapsed = time.monotonic()-started
            self.assertGreaterEqual(elapsed, .13)
            self.assertLess(elapsed, .4)  # absolute deadline plus scheduler tolerance

    def test_real_numeric_tcp_cancel_during_pending_connect(self):
        with self.saturated_tcp() as address:
            event = threading.Event(); waits = []; native_select = select.select
            def waiting(*args):
                waits.append(args)
                event.set()  # cancel only once the real connect is pending
                return native_select(*args)
            started = time.monotonic()
            with patch('adapters.link_intake.fetch.select.select', side_effect=waiting):
                with self.assertRaisesRegex(FetchError, '^request_cancelled$'):
                    _connect_numeric(address, timeout=5, deadline=started+3, cancel_event=event)
            self.assertTrue(waits)
            self.assertLess(time.monotonic()-started, .3)

    def test_real_numeric_tcp_multi_ip_fallback_has_only_remaining_budget(self):
        # Inject a permitted route failure explicitly. 127.0.0.2 is not a
        # portable refusal fixture: its connect can consume the whole deadline,
        # which the outer TimeoutError assertion used to swallow before fallback.
        # The second attempt still exercises the real nonblocking TCP wait.
        with self.saturated_tcp() as address:
            native_connect = _connect_numeric
            attempts = []
            def dial(target, **kwargs):
                attempts.append((target, kwargs.copy(), time.monotonic()))
                if len(attempts) == 1:
                    time.sleep(.08)
                    raise OSError(errno.EHOSTUNREACH, 'fixture route unavailable')
                return native_connect((target[0], address[1]), **kwargs)
            started = time.monotonic(); deadline = started+.24
            with patch('adapters.link_intake.fetch._connect_numeric', side_effect=dial):
                with self.assertRaisesRegex(TimeoutError, 'TCP deadline'):
                    PinnedHTTPTransport(timeout=5).open(
                        'http://fixture.invalid/a', ('127.0.0.2', '127.0.0.1'),
                        deadline=deadline, cancel_event=threading.Event())
            self.assertEqual([row[0][0] for row in attempts], ['127.0.0.2', '127.0.0.1'])
            self.assertEqual([row[1]['deadline'] for row in attempts], [deadline, deadline])
            self.assertLess(attempts[1][1]['timeout'], attempts[0][1]['timeout']-.07)
            self.assertLessEqual(attempts[1][1]['timeout'], deadline-attempts[1][2]+.005)
            self.assertLess(time.monotonic()-started, .5)

    def test_successful_bounded_dns_pins_and_preserves_bytes(self):
        transport = Transport([Response(PDF)])
        f = self.fetcher(resolver=lambda *a: ('93.184.216.34',), transport=transport, deadline=time.monotonic()+2)
        stage = f.fetch(self.candidate, 'https://fixture.invalid/a')
        self.assertEqual((self.root/stage.name).read_bytes(), PDF)
        self.assertEqual(transport.calls, [('https://fixture.invalid/a', ('93.184.216.34',))])
        f.discard(stage); self.assert_clean()


if __name__ == '__main__': unittest.main()


def assert_sensitive_output_absent(exc, secrets, capfd, caplog):
    stdout, stderr = capfd.readouterr()
    visible = {
        'str': str(exc), 'repr': repr(exc),
        'traceback': ''.join(traceback.format_exception(exc)),
        'logger.exception': caplog.text, 'stdout': stdout, 'stderr': stderr,
    }
    # Inspect even suppressed contexts: logging alone cannot prove detachment.
    pending = [exc]; seen = set()
    while pending:
        error = pending.pop()
        if id(error) in seen:continue
        seen.add(id(error))
        visible[f'chain-{len(seen)}'] = str(error)+' '+repr(error)
        pending.extend(link for link in (error.__context__, error.__cause__) if link is not None)
    assert exc.__context__ is None and exc.__cause__ is None
    assert len(caplog.records) == 1 and caplog.records[0].exc_info is not None
    for channel, text in visible.items():
        for secret in secrets:assert secret not in text, channel


@pytest.mark.parametrize('failure', ['dns', 'redirect', 'timeout', 'cancel'])
@pytest.mark.parametrize('userinfo', [False, True])
def test_sensitive_urls_never_escape_fetch_errors_or_logs(tmp_path, capfd, caplog, failure, userinfo):
    secrets = ('synthetic-user-b09', 'synthetic-password-b09', 'synthetic-token-b09')
    authority = f'{secrets[0]}:{secrets[1]}@' if userinfo else ''
    url = f'https://{authority}fixture.invalid/a?token={secrets[2]}'
    target = f'https://{secrets[0]}:{secrets[1]}@redirect.invalid/b?token={secrets[2]}'
    calls = []
    def resolver(host, port):
        calls.append(host)
        if failure == 'dns':raise OSError('DNS failed for '+url)
        return ('93.184.216.34',)
    response = Response(status=302, headers={'location': target}) if failure == 'redirect' else Response()
    transport = Transport([response])
    f = SecureFetcher(tmp_path, resolver=resolver, transport=transport,
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc), deadline=time.monotonic()+5)
    read_calls = []
    if failure in ('timeout', 'cancel'):
        original_read = response.read
        def read(size):
            read_calls.append(size)
            if len(read_calls) == 1:return original_read(size)  # partial stage exists
            if failure == 'cancel':f.cancel()
            else:f.deadline = time.monotonic()
            raise OSError('wire failed for '+url)
        response.read = read
    caplog.set_level('DEBUG')
    with pytest.raises(FetchError) as caught:
        try:f.fetch(resolution().candidates[0], url)
        except FetchError:
            logging.getLogger(__name__).exception('bounded fetch failed')
            raise
    reason = ('unsafe_url_or_dns' if userinfo or failure == 'dns' else
              'download_failed' if failure == 'redirect' else
              'request_deadline' if failure == 'timeout' else 'request_cancelled')
    assert_sensitive_output_absent(caught.value, secrets, capfd, caplog)
    assert str(caught.value) == reason
    if userinfo:
        assert calls == [] and transport.calls == []  # policy refuses before DNS
    else:
        assert calls == ['fixture.invalid']
        assert len(transport.calls) == (0 if failure == 'dns' else 1)
        if failure in ('timeout', 'cancel'):assert len(read_calls) == 2
        if failure != 'dns':assert response.closed
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('site,error_type,reason', [
    ('dns', socket.gaierror, 'unsafe_url_or_dns'),
    ('dns-timeout', OSError, 'request_deadline'),
    ('dns-cancel', OSError, 'request_cancelled'),
    ('wire', ssl.SSLError, 'download_failed'),
    ('wire', http.client.HTTPException, 'download_failed'),
    ('wire', subprocess.SubprocessError, 'download_failed'),
    ('verify', OSError, 'staged_file_changed'),
    ('discard', OSError, 'staged_file_changed'),
    ('resolver-start', OSError, 'unsafe_url_or_dns'),
    ('resolver-start-timeout', OSError, 'request_deadline'),
    ('resolver-start-cancel', OSError, 'request_cancelled'),
])
def test_sensitive_lower_level_conversions(tmp_path, capfd, caplog, site, error_type, reason):
    secrets = ('synthetic-user-b09', 'synthetic-password-b09', 'synthetic-token-b09',
               'synthetic-host-b09.invalid')
    diagnostic = f'https://{secrets[0]}:{secrets[1]}@{secrets[3]}/a?token={secrets[2]}'
    f = SecureFetcher(tmp_path, resolver=lambda *a: ('93.184.216.34',),
        transport=Transport([Response(PDF)]),
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc), deadline=time.monotonic()+5)
    url = 'https://fixture.invalid/a'
    candidate = resolution().candidates[0]
    stage = f.fetch(candidate, url) if site in ('verify', 'discard') else None
    def fail(*args, **kwargs):
        if site.endswith('-timeout'):f.deadline = time.monotonic()
        if site.endswith('-cancel'):f.cancel()
        raise error_type(diagnostic)
    if site.startswith('dns'):
        operation = lambda: f.fetch(candidate, url)
        interception = patch.object(f, 'resolver', fail)
    elif site == 'wire':
        operation = lambda: f.fetch(candidate, url)
        interception = patch.object(f.transport, 'open', fail)
    elif site in ('verify', 'discard'):
        operation = lambda: getattr(f, site)(stage)
        interception = patch.object(fetch_module.os, 'read' if site == 'verify' else 'unlink', fail)
    else:
        # No process is launched: exercise the exec-start error conversion,
        # including the deadline/cancellation check inside its except block.
        operation = lambda: system_resolver(secrets[3], 443,
            deadline=1, cancel_event=f._cancel)
        @contextmanager
        def intercept_start():
            with patch.object(fetch_module.time, 'monotonic', return_value=0) as clock:
                def failed_start(*args, **kwargs):
                    if site.endswith('-timeout'):clock.return_value = 2
                    return fail(*args, **kwargs)
                with patch.object(fetch_module.subprocess, 'Popen', failed_start):yield
        interception = intercept_start()
    caplog.set_level('DEBUG')
    with interception, pytest.raises(FetchError) as caught:
        try:operation()
        except FetchError:
            logging.getLogger(__name__).exception('bounded fetch failed')
            raise
    assert_sensitive_output_absent(caught.value, secrets, capfd, caplog)
    assert str(caught.value) == reason
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    if stage is not None:f.discard(stage)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('method', ['fetch', 'post'])
def test_precancelled_get_and_post_make_zero_requests(tmp_path, method):
    resolver = MagicMock(return_value=('93.184.216.34',))
    transport = MagicMock()
    f = SecureFetcher(tmp_path, resolver=resolver, transport=transport)
    f.cancel()
    with pytest.raises(FetchError, match='^request_cancelled$'):
        getattr(f, method)(resolution().candidates[0], 'https://fixture.invalid/a',
                           *([b'a=1'] if method == 'post' else []))
    resolver.assert_not_called()
    transport.open.assert_not_called(); transport.open_post.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_cancel_between_redirect_hops_prevents_next_dns_and_request(tmp_path):
    resolver = MagicMock(return_value=('93.184.216.34',))
    response = Response(status=302, headers={'location': 'https://redirect.invalid/b'})
    transport = Transport([response, Response()])
    f = SecureFetcher(tmp_path, resolver=resolver, transport=transport,
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc))
    close = response.close
    def cancel_on_close():
        close(); f.cancel()
    response.close = cancel_on_close
    with pytest.raises(FetchError, match='^request_cancelled$'):
        f.fetch(resolution().candidates[0], 'https://fixture.invalid/a')
    assert resolver.call_count == 1 and len(transport.calls) == 1
    assert list(tmp_path.iterdir()) == []


def test_cancel_during_url_validation_prevents_dns(tmp_path):
    resolver = MagicMock(return_value=('93.184.216.34',))
    f = SecureFetcher(tmp_path, resolver=resolver)
    safe_url = fetch_module.safe_url
    def validate(*args, **kwargs):
        result = safe_url(*args, **kwargs); f.cancel(); return result
    with patch.object(fetch_module, 'safe_url', side_effect=validate):
        with pytest.raises(FetchError, match='^request_cancelled$'):
            f._addresses('https://fixture.invalid/a')
    resolver.assert_not_called()


def test_cancel_during_post_hook_lookup_prevents_dispatch(tmp_path):
    calls = []
    class PostTransport:
        @property
        def open_post(self):
            f.cancel()
            def send(*args, **kwargs):
                calls.append(args); return Response()
            return send
    f = SecureFetcher(tmp_path, resolver=lambda *_: ('93.184.216.34',), transport=PostTransport(),
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc))
    with pytest.raises(FetchError, match='^request_cancelled$'):
        f.post(resolution().candidates[0], 'https://fixture.invalid/a', b'a=1')
    assert calls == [] and list(tmp_path.iterdir()) == []


def test_cancel_after_route_failure_prevents_next_ip_dial():
    event = threading.Event()
    def dial(*args, **kwargs):
        event.set()
        raise OSError(errno.EHOSTUNREACH, 'fixture route unavailable')
    with patch.object(fetch_module, '_connect_numeric', side_effect=dial) as connect:
        with pytest.raises(FetchError, match='^request_cancelled$'):
            PinnedHTTPTransport().open('http://fixture.invalid/a',
                ('93.184.216.34', '93.184.216.35'), cancel_event=event)
    assert connect.call_count == 1


@pytest.mark.parametrize('injected', [False, True])
def test_cancel_event_public_port_matches_checked_event(tmp_path, injected):
    event = threading.Event()
    f = SecureFetcher(tmp_path, **({'cancel_event': event} if injected else {}))
    if injected:assert f.cancel_event is event
    else:
        assert f.cancel_event is f._cancel
        f.cancel_event = event
    f.cancel()
    assert event.is_set() and f.cancel_event is f._cancel is event
    with pytest.raises(FetchError, match='^request_cancelled$'):
        f._addresses('https://fixture.invalid/a')


@pytest.mark.parametrize('hook', ['open', 'open_with_deadline'])
def test_cancel_during_get_hook_lookup_prevents_dispatch(tmp_path, hook):
    calls = []
    class GetTransport:
        def __getattribute__(self, name):
            if name == hook:
                f.cancel()
                def send(*args, **kwargs):
                    calls.append(args); return Response()
                return send
            return object.__getattribute__(self, name)
    f = SecureFetcher(tmp_path, resolver=lambda *_: ('93.184.216.34',), transport=GetTransport(),
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc), deadline=time.monotonic()+5)
    with pytest.raises(FetchError, match='^request_cancelled$'):
        f.fetch(resolution().candidates[0], 'https://fixture.invalid/a')
    assert calls == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('native', [False, True])
def test_cancel_during_get_opener_classification_prevents_dispatch(tmp_path, native):
    calls = []; classifications = []
    class Opener:
        @property
        def __func__(self):
            classifications.append('cancel'); f.cancel()
            return PinnedHTTPTransport.open if native else None
        def __call__(self, *args, **kwargs):
            calls.append((args, kwargs)); return Response()
    class GetTransport:
        open = Opener()
    f = SecureFetcher(tmp_path, resolver=lambda *_: ('93.184.216.34',), transport=GetTransport(),
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc))
    with pytest.raises(FetchError, match='^request_cancelled$') as caught:
        f.fetch(resolution().candidates[0], 'https://fixture.invalid/a')
    assert classifications == ['cancel']
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert calls == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('hook', ['open_post', 'open', 'open_with_deadline'])
def test_cancel_during_post_policy_lookup_precedes_rejection(tmp_path, hook):
    calls = []; lookups = []
    def send(*args, **kwargs):
        calls.append((args, kwargs)); return Response()
    class PostTransport(PinnedHTTPTransport):
        @property
        def open_post(self):
            if hook == 'open_post':
                lookups.append(hook); f.cancel(); return None
            return super().open_post
        @property
        def open(self):
            if hook == 'open':
                lookups.append(hook); f.cancel(); return send
            return super().open
        @property
        def open_with_deadline(self):
            if hook == 'open_with_deadline':
                lookups.append(hook); f.cancel(); return send
            return None
        _open = staticmethod(send)
    f = SecureFetcher(tmp_path, resolver=lambda *_: ('93.184.216.34',), transport=PostTransport(),
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc))
    with pytest.raises(FetchError, match='^request_cancelled$') as caught:
        f.post(resolution().candidates[0], 'https://fixture.invalid/a', b'a=1')
    assert lookups == [hook]
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert calls == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('wire_state,reason', [
    ('active', 'download_failed'),
    ('deadline', 'request_deadline'),
    ('cancel', 'request_cancelled'),
])
def test_wire_error_reason_is_fixed_before_response_cleanup(tmp_path, capfd, caplog, wire_state, reason):
    now = [100.0]; phases = []
    secrets = ('synthetic-wire-token-b09',)
    response = Response()
    transport = Transport([response])
    f = SecureFetcher(tmp_path, resolver=lambda *_: ('93.184.216.34',), transport=transport,
        clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc), deadline=101.0)
    def read(size):
        if not phases:
            phases.append('partial'); return PDF
        phases.append('wire-error')
        if wire_state == 'deadline':now[0] = 101.0
        if wire_state == 'cancel':f.cancel()
        raise OSError('wire diagnostic '+secrets[0])
    def close():
        phases.append('close'); response.closed = True
        now[0] = 102.0  # Only cleanup crosses the deadline in the active case.
    response.read = read; response.close = close
    caplog.set_level('DEBUG')
    with patch.object(fetch_module.time, 'monotonic', side_effect=lambda: now[0]):
        with pytest.raises(FetchError) as caught:
            try:f.fetch(resolution().candidates[0], 'https://fixture.invalid/a')
            except FetchError:
                logging.getLogger(__name__).exception('bounded fetch failed')
                raise
    assert phases == ['partial', 'wire-error', 'close']
    assert response.closed and len(transport.calls) == 1
    assert list(tmp_path.iterdir()) == []
    assert_sensitive_output_absent(caught.value, secrets, capfd, caplog)
    assert str(caught.value) == reason
