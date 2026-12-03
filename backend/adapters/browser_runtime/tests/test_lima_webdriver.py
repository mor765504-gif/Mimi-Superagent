"""Focused contract/security regressions; mocks do not establish guest acceptance."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from adapters.browser_runtime.engine import EnvironmentTransportError
from adapters.browser_runtime.lima_webdriver import LimaWebDriverBackend
from adapters.browser_runtime import wpe_guest_agent as guest
from adapters.browser_runtime.selkies_stream import (
    PointerTelemetryTracker,
    SelkiesStreamManager,
    SelkiesTransportError,
)
from adapters.browser_runtime.wpe_driver import WPENativeDriver

PNG = base64.b64encode(b'\x89PNG\r\n\x1a\nfixture-only').decode()


class HostTests(unittest.IsolatedAsyncioTestCase):
    def process(self, replies):
        proc = Mock()
        proc.stdin = Mock()
        proc.stdin.drain = AsyncMock()
        proc.stdout.readline = AsyncMock(side_effect=[json.dumps(r).encode() + b'\n' for r in replies])
        proc.wait = AsyncMock(return_value=0)
        return proc

    async def test_private_launch_and_one_session_binding(self):
        proc = self.process([{'id': 1, 'ok': True, 'result': {'wpe_version': '2.54.3-1'}}])
        with patch('asyncio.create_subprocess_exec', AsyncMock(return_value=proc)) as launch:
            with patch.dict(os.environ, {'HTTP_PROXY': 'http://secret', 'WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS': '1'}):
                backend = LimaWebDriverBackend(instance_name='mimi-wpe-web')
                result = await backend.prepare(environment=None, session_id='one', profile_dir='/other/profile',
                                               viewport={'width': 800, 'height': 600}, wpe_platform='headless')
            self.assertEqual(result['wpe_version'], '2.54.3-1')
            argv = launch.call_args.args
            self.assertEqual(argv[:8], ('limactl', 'shell', 'mimi-wpe-web', '--', 'python3', '-u', '-c', argv[7]))
            self.assertNotIn('HTTP_PROXY', launch.call_args.kwargs['env'])
            self.assertNotIn('WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS', launch.call_args.kwargs['env'])
            packet = json.loads(proc.stdin.write.call_args.args[0])
            self.assertEqual(packet['params'], {'viewport': {'width': 800, 'height': 600}})
            with self.assertRaises(EnvironmentTransportError):
                await backend.prepare(environment=None, session_id='two', profile_dir=None,
                                      viewport={'width': 800, 'height': 600}, wpe_platform='headless')
            self.assertEqual(launch.await_count, 1)
            await backend.close()
            proc.stdin.close.assert_called_once()

    async def test_failure_redacts_diagnostics_and_closes(self):
        for reply in ({'id': 999, 'ok': True, 'result': 'password=secret'},
                      {'id': 1, 'ok': False, 'error': 'password=secret'}):
            backend = LimaWebDriverBackend()
            proc = self.process([reply])
            backend._process = proc
            with self.assertRaises(EnvironmentTransportError) as caught:
                await backend.current_url()
            self.assertNotIn('secret', str(caught.exception))
            self.assertTrue(backend._closed)
            proc.stdin.close.assert_called_once()

    async def test_unsupported_key_rejected_before_io_preserves_driver(self):
        backend = LimaWebDriverBackend()
        proc = self.process([{'id': 1, 'ok': True, 'result': {'confirmed': True}}])
        backend._process = proc
        driver = WPENativeDriver(backend=backend, production=False)
        generation = driver.scene_generation
        for key in ('Control+arbitrary', 'Control+Control+A', 'A;uname', 'Shift++'):
            for operation in (backend.key, driver.key):
                with self.assertRaises(EnvironmentTransportError) as caught:
                    await operation(key)
                self.assertEqual(caught.exception.code, 'WPE_OPERATION_UNSUPPORTED')
                self.assertEqual(caught.exception.status, 400)
            self.assertEqual(driver.commit_status, 'CONFIRMED')
            self.assertEqual(driver.scene_generation, generation)
        proc.stdin.write.assert_not_called()
        proc.stdin.close.assert_not_called()
        await driver.key('Control+A')
        self.assertEqual(driver.scene_generation, generation + 1)
        await backend.close()

    async def test_key_post_io_failure_remains_unknown(self):
        for reply in ({'id': 1, 'ok': False, 'error': 'unsupported'},
                      {'id': 2, 'ok': False, 'error': 'input_rejected'}):
            backend = LimaWebDriverBackend()
            proc = self.process([reply])
            backend._process = proc
            driver = WPENativeDriver(backend=backend, production=False)
            with self.assertRaises(EnvironmentTransportError) as caught:
                await driver.key('Shift+Tab')
            self.assertEqual(caught.exception.code, 'COMMIT_UNKNOWN')
            self.assertEqual(driver.commit_status, 'UNKNOWN')
            proc.stdin.close.assert_called_once()

    async def test_guest_preflight_reply_preserves_driver_but_timeout_does_not(self):
        backend = LimaWebDriverBackend()
        proc = self.process([
            {'id': 1, 'ok': False, 'error': 'input_rejected'},
            {'id': 2, 'ok': True, 'result': {'confirmed': True}}])
        backend._process = proc
        driver = WPENativeDriver(backend=backend, production=False)
        generation = driver.scene_generation
        with self.assertRaises(EnvironmentTransportError) as caught:
            await driver.key('Control+A')
        self.assertEqual(caught.exception.code, 'WPE_OPERATION_UNSUPPORTED')
        self.assertEqual(driver.commit_status, 'CONFIRMED')
        self.assertEqual(driver.scene_generation, generation)
        proc.stdin.close.assert_not_called()
        await driver.key('Shift+Tab')
        proc.stdout.readline = AsyncMock(side_effect=asyncio.TimeoutError())
        with self.assertRaises(EnvironmentTransportError) as caught:
            await driver.key('Enter')
        self.assertEqual(caught.exception.code, 'COMMIT_UNKNOWN')
        self.assertEqual(driver.commit_status, 'UNKNOWN')
        proc.stdin.close.assert_called_once()

    async def test_real_stdio_rejection_keeps_same_guest_alive(self):
        # Actual host/guest protocol and process; WebDriver I/O is a fixture,
        # so this is not native WPE/browser acceptance.
        source = Path(guest.__file__).read_text().split("if __name__ == '__main__':")[0]
        source += '\ndef fixture_prepare(self, viewport):\n self.prepared = True\n return {}\n'
        source += 'def fixture_request(self, method, route, data=None):\n'
        source += ' if route == "/actions" and data["actions"][0]["type"] == "key":\n  return None\n raise Unsupported()\n'
        source += 'GuestAgent.prepare = fixture_prepare\nGuestAgent.session_request = fixture_request\nmain()\n'
        backend = LimaWebDriverBackend()
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-u', '-c', source, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        backend._process = proc
        driver = WPENativeDriver(backend=backend, production=False)
        try:
            await backend._call('prepare', viewport={})
            # Bypass host preflight only to exercise the real guest rejection.
            with self.assertRaises(EnvironmentTransportError) as caught:
                await backend._call('key', key='Control+arbitrary')
            self.assertEqual(caught.exception.code, 'WPE_OPERATION_UNSUPPORTED')
            self.assertIs(backend._process, proc)
            self.assertIsNone(proc.returncode)
            for key in ('Control+A', 'Shift+Tab', 'Control+Shift+ArrowLeft'):
                await driver.key(key)
            self.assertEqual(driver.commit_status, 'CONFIRMED')
            self.assertFalse(backend._closed)
            # A backend unsupported response after dispatch has no no-effect
            # guarantee: the guest must exit and the host must mark UNKNOWN.
            with self.assertRaises(EnvironmentTransportError):
                await backend.scroll(0, 10)
            self.assertTrue(backend._closed)
        finally:
            await backend.close()
            self.assertNotIn(b'Traceback', await proc.stderr.read())

    async def test_timeout_and_cancellation_close_session(self):
        for error in (asyncio.TimeoutError(), asyncio.CancelledError()):
            backend = LimaWebDriverBackend()
            proc = self.process([])
            proc.stdout.readline = AsyncMock(side_effect=error)
            backend._process = proc
            with self.assertRaises((EnvironmentTransportError, asyncio.CancelledError)):
                await backend.navigate('https://example.test/?token=secret')
            proc.stdin.close.assert_called_once()
            self.assertIsNone(backend._process)

    async def test_c4_c8_stdio_failure_is_applied_to_the_affected_task_only(self):
        source = Path(guest.__file__).read_text().split("if __name__ == '__main__':")[0]
        source += '''
def prepare(self, viewport):
    self.viewport = viewport
    self.prepared = True
    return {'window_id': viewport['width']}

def session_request(self, method, route, data=None):
    if route == '/screenshot':
        return base64.b64encode(b'\\x89PNG\\r\\n\\x1a\\n' + str(self.viewport['width']).encode()).decode()
    if route == '/actions':
        if self.viewport['height'] == 601:
            raise SystemExit(1)  # Response lost after dispatch.
        return None
    raise Unsupported()

GuestAgent.prepare = prepare
GuestAgent.session_request = session_request
main()
'''
        launch_process = asyncio.create_subprocess_exec

        async def launch_guest(*argv, **kwargs):
            self.assertEqual(argv[:7], ('limactl', 'shell', 'mimi-v18-guest', '--', 'python3', '-u', '-c'))
            return await launch_process(sys.executable, '-u', '-c', source, **kwargs)

        async def start(session_id, width, *, fail=False):
            driver = WPENativeDriver(
                backend=LimaWebDriverBackend(), require_real_backend=True,
                session_id=session_id, wpe_platform='headless',
                viewport={'width': width, 'height': 601 if fail else 600},
            )
            self.addAsyncCleanup(driver.close)
            self.assertEqual((await driver.start())['window_id'], width)
            return driver

        async def probe(driver):
            await driver.key('Enter')
            return await driver.screenshot()

        with patch('asyncio.create_subprocess_exec', side_effect=launch_guest):
            for concurrency in (4, 8):
                with self.subTest(concurrency=concurrency):
                    drivers = await asyncio.gather(*(
                        start(f'c{concurrency}-task-{i}', 800 + i, fail=i == concurrency - 1)
                        for i in range(concurrency)
                    ))
                    results = await asyncio.gather(*(probe(driver) for driver in drivers),
                                                   return_exceptions=True)
                    self.assertEqual(len(results), concurrency)
                    self.assertEqual(results[:-1], [b'\x89PNG\r\n\x1a\n' + str(800 + i).encode()
                                                   for i in range(concurrency - 1)])
                    self.assertIsInstance(results[-1], EnvironmentTransportError)
                    self.assertEqual(results[-1].code, 'COMMIT_UNKNOWN')
                    failed = drivers[-1]
                    generation = failed.scene_generation
                    with self.assertRaises(EnvironmentTransportError):
                        await failed.reconcile_unknown()
                    self.assertEqual(failed.commit_status, 'UNKNOWN')
                    self.assertEqual(failed.scene_generation, generation)
                    with self.assertRaises(EnvironmentTransportError) as caught:
                        await failed.key('Enter')
                    self.assertEqual(caught.exception.code, 'COMMIT_UNKNOWN')
                    recovered = await start(failed.session_id, 900)
                    self.assertTrue((await recovered.screenshot()).endswith(b'900'))
                    self.assertTrue((await drivers[0].screenshot()).endswith(b'800'))
                    await asyncio.gather(*(driver.close() for driver in (*drivers, recovered)))

    async def test_reconciliation_publishes_generation_after_frame_and_tree_readback(self):
        backend = LimaWebDriverBackend()
        backend.observe_tree = AsyncMock(return_value={'url': 'about:blank', 'elements': []})
        backend.screenshot = AsyncMock(side_effect=[b'', base64.b64decode(PNG)])
        driver = WPENativeDriver(backend=backend, production=False)
        with self.assertRaises(EnvironmentTransportError):
            await driver.key('Enter')
        generation = driver.scene_generation
        with self.assertRaises(EnvironmentTransportError):
            await driver.reconcile_unknown()
        self.assertEqual(driver.commit_status, 'UNKNOWN')
        self.assertEqual(driver.scene_generation, generation)
        self.assertIsNone(driver._last_snapshot)
        snap = await driver.reconcile_unknown()
        self.assertEqual(driver.commit_status, 'CONFIRMED')
        self.assertEqual(snap.scene_generation, generation + 1)
        self.assertEqual(driver.pointer_state()['scene_generation'], snap.scene_generation)

    async def test_screenshot_requires_actual_png_payload(self):
        backend = LimaWebDriverBackend()
        backend._process = self.process([{'id': 1, 'ok': True, 'result': base64.b64encode(b'not png').decode()}])
        with self.assertRaises(EnvironmentTransportError):
            await backend.screenshot()
        self.assertTrue(backend._closed)

    async def test_operations_have_no_generic_execute(self):
        backend = LimaWebDriverBackend()
        self.assertFalse(hasattr(backend, 'execute_script'))
        self.assertFalse(hasattr(backend, 'command'))
        backend._process = self.process([{'id': i, 'ok': True, 'result': {}} for i in range(1, 6)])
        await backend.move(1, 2)
        await backend.mouse_down(1, 2)
        await backend.mouse_up(2, 3)
        await backend.drag(1, 2, 3, 4)
        await backend.scroll(0, 10)
        operations = [json.loads(c.args[0])['op'] for c in backend._process.stdin.write.call_args_list]
        self.assertEqual(operations, ['move', 'mouse_down', 'mouse_up', 'drag', 'scroll'])
        await backend.close()

    async def test_exact_query_readback_uses_private_match_proof(self):
        backend = LimaWebDriverBackend()
        backend._process = self.process([
            {'id': 1, 'ok': True, 'result': {'url': 'https://example.test/path'}},
            {'id': 2, 'ok': True, 'result': {'url': 'https://example.test/path', 'matches_requested': True}},
            {'id': 3, 'ok': True, 'result': {'url': 'https://example.test/redirect', 'matches_requested': False}}])
        known = 'https://example.test/path?token=caller-known#fragment'
        await backend.navigate(known)
        self.assertEqual(await backend.current_url(), known)
        self.assertEqual(await backend.current_url(), 'https://example.test/redirect')
        await backend.close()

    async def test_redaction_cannot_false_confirm_changed_query(self):
        backend = LimaWebDriverBackend()
        backend._navigation_url = 'https://example.test/path'
        backend._process = self.process([{'id': 1, 'ok': True, 'result': {
            'url': 'https://example.test/path', 'matches_requested': False}}])
        with self.assertRaises(EnvironmentTransportError):
            await backend.current_url()
        self.assertTrue(backend._closed)

    async def test_legitimate_redirect_preserves_backend_and_rejects_invalid_readback(self):
        backend = LimaWebDriverBackend()
        backend._process = self.process([
            {'id': 1, 'ok': True, 'result': {'url': 'https://www.google.com/maps/search/?api=1&query=Tokyo'}},
            {'id': 2, 'ok': True, 'result': {
                'url': 'https://www.google.com/maps/place/Tokyo/@35.68,139.76,12z',
                'matches_requested': False,
                'same_site_redirect': True,
            }},
            {'id': 3, 'ok': True, 'result': {
                'url': 'https://www.google.com/maps/place/Tokyo/@35.68,139.76,12z',
                'title': '[REDACTED]',
                'elements': [],
                'atspi_available': False,
                'observation_source': 'webdriver-dom',
            }},
            {'id': 4, 'ok': True, 'result': PNG},
        ])
        driver = WPENativeDriver(backend=backend, production=False)
        await driver.navigate('https://www.google.com/maps/search/?api=1&query=Tokyo')
        self.assertFalse(backend._closed)
        self.assertEqual(driver.commit_status, 'CONFIRMED')
        self.assertEqual(driver._navigation_url, 'https://www.google.com/maps/place/Tokyo/@35.68,139.76,12z')
        await backend.close()

        for bad_readback in ('', 'about:blank', '[REDACTED URL]', 'http://127.0.0.1:8080/admin', 'http://localhost/x', 'file:///etc/passwd'):
            with self.subTest(bad_readback=bad_readback):
                b = LimaWebDriverBackend()
                b.navigate = AsyncMock(return_value={'url': 'https://example.test/ok'})
                b.current_url = AsyncMock(return_value=bad_readback)
                d = WPENativeDriver(backend=b, production=False)
                with self.assertRaises(EnvironmentTransportError) as caught:
                    await d.navigate('https://example.test/ok')
                self.assertEqual(caught.exception.code, 'COMMIT_UNKNOWN')
                self.assertEqual(d.commit_status, 'UNKNOWN')

    async def test_guest_unsupported_does_not_kill_guest_loop(self):
        source = Path(guest.__file__).read_text().split("if __name__ == '__main__':")[0]
        source += '\ndef fixture_prepare(self, viewport):\n if self.prepared:\n  raise RuntimeError("already")\n self.prepared = True\n self.viewport = dict(viewport)\n return {}\n'
        source += 'def fixture_info(self):\n return {"url": "about:blank", "viewport": dict(self.viewport)}\n'
        source += 'GuestAgent.prepare = fixture_prepare\nGuestAgent.info = fixture_info\nmain()\n'
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-u', '-c', source,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            proc.stdin.write(b'{"id":1,"op":"prepare","params":{"viewport":{"width":800,"height":600}}}\n')
            proc.stdin.write(b'{"id":2,"op":"execute_script","params":{}}\n')
            proc.stdin.write(b'{"id":3,"op":"key","params":{"key":"Control+arbitrary"}}\n')
            proc.stdin.write(b'{"id":4,"op":"window_info","params":{}}\n')
            await proc.stdin.drain()
            r1 = json.loads(await proc.stdout.readline())
            r2 = json.loads(await proc.stdout.readline())
            r3 = json.loads(await proc.stdout.readline())
            r4 = json.loads(await proc.stdout.readline())
            self.assertTrue(r1['ok'])
            self.assertEqual(r2, {'id': 2, 'ok': False, 'error': 'unsupported'})
            self.assertEqual(r3, {'id': 3, 'ok': False, 'error': 'input_rejected'})
            self.assertEqual(r4, {'id': 4, 'ok': True, 'result': {'url': 'about:blank', 'viewport': {'width': 800, 'height': 600}}})
        finally:
            proc.stdin.close()
            await proc.wait()
            await proc.stderr.read()

    def test_trusted_instance_validation(self):
        for name in ('--user=root', '../other', 'one;uname', '', 'one two'):
            with self.assertRaises(ValueError):
                LimaWebDriverBackend(instance_name=name)


class GuestTests(unittest.TestCase):
    def agent(self):
        agent = guest.GuestAgent()
        agent.prepared = True
        agent.session = 'private-session'
        agent.viewport = {'width': 800, 'height': 600}
        agent.session_request = Mock(return_value=None)
        return agent

    def test_semantic_readback_redacts_values_and_url(self):
        agent = self.agent()
        agent.session_request.return_value = {'url': 'https://user:secret@example.test/form?token=secret#secret',
            'title': 'secret', 'html': 'secret', 'elements': [{'role': 'entry', 'name': 'api_key=secret',
            'value': 'secret', 'sensitive': True, 'redacted': True, 'bounds': [1, 2, 3, 4],
            'enabled': True, 'focused': False, 'attributes': {'password': 'secret'}}]}
        observed = agent.dispatch('observe_tree', {})
        self.assertNotIn('secret', json.dumps(observed))
        self.assertFalse(observed['atspi_available'])
        self.assertEqual(observed['observation_source'], 'webdriver-dom')
        self.assertNotIn('html', observed)
        self.assertEqual(agent.session_request.call_args.args[2]['script'], guest.OBSERVE_SCRIPT)

    def test_no_generic_routes_scripts_or_attach(self):
        agent = self.agent()
        for op in ('execute', 'execute_script', 'command', 'shell', 'attach', 'GET', '/session/other/url'):
            with self.assertRaises(guest.Unsupported):
                agent.dispatch(op, {})
        agent.session_request.assert_not_called()

    def test_browser_origin_readback_normalizes_empty_path(self):
        agent = self.agent()
        agent.navigation_url = 'https://example.test?tab=one'
        agent.session_request.return_value = 'https://example.test/?tab=one'
        self.assertTrue(agent.dispatch('current_url', {})['matches_requested'])
        agent.session_request.return_value = 'https://example.test/?tab=two'
        self.assertFalse(agent.dispatch('current_url', {})['matches_requested'])

    def test_guest_query_readback_does_not_transport_unknown_secrets(self):
        agent = self.agent()
        agent.navigation_url = 'https://example.test/path?token=known'
        agent.session_request.return_value = agent.navigation_url
        result = agent.dispatch('current_url', {})
        self.assertTrue(result['matches_requested'])
        self.assertEqual(result['url'], 'https://example.test/path')
        agent.session_request.return_value = 'https://example.test/path?token=unknown'
        result = agent.dispatch('current_url', {})
        self.assertFalse(result['matches_requested'])
        self.assertNotIn('unknown', json.dumps(result))

    def test_pointer_and_keys_use_native_actions(self):
        agent = self.agent()
        agent.dispatch('mouse_down', {'x': 10, 'y': 20})
        actions = agent.session_request.call_args.args[2]['actions'][0]
        self.assertEqual(actions['id'], 'mimi-pointer')
        self.assertEqual(actions['actions'][-1], {'type': 'pointerDown', 'button': 0})
        agent.dispatch('type_text', {'text': '秘密'})
        keys = agent.session_request.call_args.args[2]['actions'][0]
        self.assertEqual(len(keys['actions']), 4)
        self.assertEqual(keys['actions'][0]['value'], '秘')
        with self.assertRaises(guest.Unsupported):
            agent.dispatch('key', {'key': 'Control+arbitrary'})

    def test_chords_hold_modifiers_and_release_in_reverse_order(self):
        agent = self.agent()
        for key, values in (
            ('Control+A', ['\ue009', 'a']),
            ('Shift+Tab', ['\ue008', '\ue004']),
            ('Control+Shift+ArrowLeft', ['\ue009', '\ue008', '\ue012']),
            ('Meta+A', ['\ue03d', 'a']),
            ('Alt+Enter', ['\ue00a', '\ue007']),
            ('Control+Plus', ['\ue009', '+']),
            ('+', ['+']), ('Enter', ['\ue007']), ('秘', ['秘'])):
            with self.subTest(key=key):
                agent.dispatch('key', {'key': key})
                actions = agent.session_request.call_args.args[2]['actions'][0]['actions']
                self.assertEqual(actions, [{'type': 'keyDown', 'value': v} for v in values]
                                 + [{'type': 'keyUp', 'value': v} for v in reversed(values)])
        agent.session_request.reset_mock()
        for key in ('Control+arbitrary', 'Control+Ctrl+A', 'Shift++', '\x00', 'Control+A+B'):
            with self.subTest(key=key), self.assertRaises(guest.InputRejected):
                agent.dispatch('key', {'key': key})
        agent.session_request.assert_not_called()

    def test_wheel_unsupported_never_synthesizes_success(self):
        agent = self.agent()
        agent.session_request.side_effect = guest.Unsupported()
        with self.assertRaises(guest.Unsupported):
            agent.dispatch('scroll', {'dx': 0, 'dy': 100})

    def test_input_validation_and_local_endpoint_protection(self):
        agent = self.agent()
        for url in ('file:///etc/passwd', 'javascript:alert(1)', 'http://localhost:8080/session',
                    'http://127.0.0.1:8080/status', 'http://[::1]:8080/', 'http://user:password@example.test'):
            with self.assertRaises(ValueError):
                agent.dispatch('navigate', {'url': url})
        for xy in ((float('nan'), 1), (True, 1), (-1, 1), (800, 0)):
            with self.assertRaises(ValueError):
                agent.dispatch('click', dict(zip(('x', 'y'), xy)))
        agent.session_request.assert_not_called()

    def test_version_and_unprivileged_fail_closed(self):
        for version in ('2.52.3-1', '2.55.0-1', '2.60.0-1', ''):
            agent = guest.GuestAgent()
            packages = Mock(stdout='libwpewebkit-2.0-1=' + version + '\nwpewebkit-webdriver=' + version + '\n')
            with patch.object(guest.os, 'geteuid', return_value=501), patch.object(guest.subprocess, 'run', return_value=packages):
                with self.assertRaises(RuntimeError):
                    agent.prepare({'width': 800, 'height': 600})
                self.assertIsNone(agent.temp)
        # Mismatched driver version rejected even for allowed series 2.(54|56|58).
        for version in ('2.54.3-1', '2.56.0-1', '2.58.1-1'):
            agent = guest.GuestAgent()
            packages = Mock(stdout=f'libwpewebkit-2.0-1={version}\nwpewebkit-webdriver=2.54.0-1\n')
            with patch.object(guest.os, 'geteuid', return_value=501), patch.object(guest.subprocess, 'run', return_value=packages):
                with self.assertRaises(RuntimeError):
                    agent.prepare({'width': 800, 'height': 600})
                self.assertIsNone(agent.temp)
        with patch.object(guest.os, 'geteuid', return_value=0):
            with self.assertRaises(RuntimeError):
                guest.GuestAgent().prepare({'width': 800, 'height': 600})

    def test_prepare_creates_private_session_and_sanitized_environment(self):
        agent = guest.GuestAgent()
        packages = Mock(stdout='libwpewebkit-2.0-1=2.56.2-1\nwpewebkit-webdriver=2.56.2-1\n')
        files = Mock(stdout='/usr/lib/aarch64-linux-gnu/wpe-webkit-2.0/MiniBrowser\n')
        agent.request = Mock(side_effect=[{'ready': True}, {'sessionId': 'new-session'}])
        agent.session_request = Mock(side_effect=[None, 'new-window', PNG])
        child = Mock(pid=12345)
        child.poll.return_value = None
        with patch.object(guest.os, 'geteuid', return_value=501), \
             patch.object(guest, 'driver_loopback_ports', return_value=[54321]), \
             patch.object(guest, 'browser_launch_lock', return_value=nullcontext()), \
             patch.object(guest.os, 'access', return_value=True), \
             patch.object(guest.subprocess, 'run', side_effect=[packages, files]), \
             patch.object(guest.subprocess, 'Popen', return_value=child) as launch, \
             patch.object(guest.locale, 'setlocale', side_effect=['C.UTF-8', guest.locale.Error('missing'), 'C.UTF-8']), \
             patch.object(guest.os, 'killpg'):
            result = agent.prepare({'width': 800, 'height': 600})
            root = agent.temp.name
            self.assertEqual(os.stat(root).st_mode & 0o777, 0o700)
            env = launch.call_args.kwargs['env']
            self.assertNotIn('HTTP_PROXY', env)
            self.assertNotIn('WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS', env)
            self.assertEqual(env['LIBGL_ALWAYS_SOFTWARE'], '1')
            self.assertEqual(env['LC_ALL'], 'C.UTF-8')
            self.assertTrue(env['HOME'].startswith(root))
            self.assertEqual(launch.call_args.args[0][1], '--host=127.0.0.1')
            self.assertEqual(launch.call_args.args[0][2], '--port=0')
            caps = agent.request.call_args.args[2]['capabilities']['alwaysMatch']
            self.assertEqual(caps['proxy'], {'proxyType': 'direct'})
            self.assertNotIn('targetAddress', caps['wpe:browserOptions'])
            self.assertIn('--size=800x600', caps['wpe:browserOptions']['args'])
            self.assertEqual(result['wpe_version'], '2.56.2-1')
            self.assertNotIn('sessionId', result)
            agent.close()
            self.assertFalse(os.path.exists(root))
            self.assertIsNone(agent.endpoint)
            agent.request.assert_called_with('DELETE', '/session/new-session', timeout=1)

    def test_only_owned_loopback_listeners_are_discovered(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = Path(directory)
            (proc / 'fd').mkdir()
            (proc / 'net').mkdir()
            (proc / 'fd' / '1').symlink_to('socket:[41]')
            (proc / 'fd' / '2').symlink_to('socket:[42]')
            (proc / 'fd' / '3').symlink_to('socket:[43]')
            (proc / 'net' / 'tcp').write_text(
                'header\n'
                '  0: 0100007F:1234 00000000:0000 0A 0 0 0 501 0 41\n'
                '  1: 0100007F:5678 00000000:0000 0A 0 0 0 501 0 99\n'
                '  2: 0100007F:1234 0100007F:5678 01 0 0 0 501 0 42\n'
                '  3: 00000000:ABCD 00000000:0000 0A 0 0 0 501 0 43\n'
            )
            self.assertEqual(guest.driver_loopback_ports(proc), [0x1234])

    def test_startup_checks_status_and_fails_if_child_exits(self):
        child = Mock(pid=12345)
        child.poll.side_effect = [None, 1, 1]
        agent = guest.GuestAgent()
        agent.request = Mock(side_effect=[{'ready': False}, {'ready': True}])
        with patch.object(guest, 'driver_loopback_ports', return_value=[54321, 54322]), \
             patch.object(guest.subprocess, 'Popen', return_value=child), \
             patch.object(guest.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'startup unconfirmed'):
                agent.start_driver('/usr/bin/WPEWebDriver', {}, Path('/tmp'))
        self.assertIsNone(agent.endpoint)
        self.assertEqual(agent.request.call_count, 2)

    def test_stop_during_spawn_keeps_child_owned_for_cleanup(self):
        agent = guest.GuestAgent()
        child = Mock(pid=12345)

        def launch(*args, **kwargs):
            self.assertTrue(agent.launching_driver)
            agent.stop_requested = True
            return child

        with patch.object(guest.subprocess, 'Popen', side_effect=launch), \
             patch.object(guest.os, 'killpg') as kill_group, \
             patch.object(guest, 'driver_loopback_ports') as discover:
            with self.assertRaises(SystemExit):
                agent.start_driver('/usr/bin/WPEWebDriver', {}, Path('/tmp'))
            self.assertIs(agent.driver, child)
            discover.assert_not_called()
            agent.close()
            self.assertEqual([call.args for call in kill_group.call_args_list],
                             [(child.pid, signal.SIGTERM), (child.pid, signal.SIGKILL)])
            child.wait.assert_called()
        self.assertIsNone(agent.driver)

    def test_browser_launch_lock_serializes_c4_c8_and_releases_on_failure(self):
        for concurrency in (4, 8):
            with self.subTest(concurrency=concurrency), tempfile.TemporaryDirectory() as directory:
                ready = threading.Barrier(concurrency)
                held = threading.Lock()

                def launch(index):
                    ready.wait(timeout=5)
                    with guest.browser_launch_lock(directory):
                        self.assertTrue(held.acquire(blocking=False))
                        try:
                            if index == 0:
                                raise RuntimeError('simulated WPE launch failure')
                            return index
                        finally:
                            held.release()

                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    futures = [pool.submit(launch, i) for i in range(concurrency)]
                    with self.assertRaisesRegex(RuntimeError, 'simulated WPE launch failure'):
                        futures[0].result(timeout=5)
                    self.assertEqual([future.result(timeout=5) for future in futures[1:]],
                                     list(range(1, concurrency)))
                with guest.browser_launch_lock(directory):
                    with patch.object(guest.time, 'monotonic', side_effect=[0, 16]):
                        with self.assertRaisesRegex(RuntimeError, 'launch lock timeout'):
                            with guest.browser_launch_lock(directory):
                                self.fail('contended launch lock acquired')

    def test_stream_reconnect_and_duplicate_binding_are_isolated(self):
        manager = SelkiesStreamManager()
        stream = manager.open_stream(session_id='first', environment_id='env-one', profile_dir='/one')
        manager.open_stream(session_id='second', environment_id='env-two', profile_dir='/two')
        tracker = PointerTelemetryTracker()
        manager.bind_pointer('first', tracker)
        with self.assertRaises(SelkiesTransportError) as collision:
            manager.open_stream(session_id='first', environment_id='env-two', profile_dir='/two')
        self.assertEqual(collision.exception.code, 'STREAM_SESSION_CONFLICT')
        with self.assertRaises(SelkiesTransportError):
            manager.bind_pointer('first', PointerTelemetryTracker())
        token = manager.get_reconnect_token('first')
        second_before = manager.get_stream('second')
        manager.disconnect('first')
        with self.assertRaises(SelkiesTransportError):
            manager.reconnect('first', reconnect_token=manager.get_reconnect_token('second'))
        recovered = manager.reconnect('first', reconnect_token=token)
        self.assertEqual(recovered['stream_id'], stream['stream_id'])
        self.assertTrue(recovered['keyframe_required'])
        self.assertEqual(manager.get_stream('second'), second_before)

    def test_navigate_settle_wait_and_current_url_same_site_redirect(self):
        agent = self.agent()
        agent.session_request.side_effect = [
            None,   # POST /url
            False,  # POST /execute/sync (waiting)
            True,   # POST /execute/sync (settled)
            'new-window',
            'https://map.qq.com/?type=search',
        ]
        with patch.object(guest.socket, 'getaddrinfo', return_value=[]):
            info = agent.dispatch('navigate', {'url': 'https://map.qq.com/?type=search'})
        self.assertEqual(info['url'], 'https://map.qq.com/')
        exec_calls = [c for c in agent.session_request.call_args_list if c.args[1] == '/execute/sync']
        self.assertEqual(len(exec_calls), 2)
        agent.session_request.side_effect = None
        agent.session_request.return_value = 'https://m.map.qq.com/route?secret=abc'
        cur = agent.dispatch('current_url', {})
        self.assertEqual(cur['url'], 'https://m.map.qq.com/route')
        self.assertFalse(cur['matches_requested'])
        self.assertTrue(cur['same_site_redirect'])
        self.assertNotIn('abc', json.dumps(cur))
        agent.session_request.return_value = 'http://127.0.0.1:8080/internal'
        self.assertFalse(agent.dispatch('current_url', {})['same_site_redirect'])

    def test_eof_cleans_idle_profile(self):
        # Real stdio/process cleanup, fixture prepare only (no browser claim).
        source = Path(guest.__file__).read_text().split("if __name__ == '__main__':")[0]
        with tempfile.TemporaryDirectory() as outer:
            marker = Path(outer) / 'profile-path'
            source += '\ndef fake_prepare(self, viewport):\n'
            source += ' self.temp = tempfile.TemporaryDirectory(prefix="mimi-cleanup-test-")\n'
            source += ' Path(' + repr(str(marker)) + ').write_text(self.temp.name)\n'
            source += ' self.prepared = True\n return {}\n'
            source += 'GuestAgent.prepare = fake_prepare\nmain()\n'
            child = subprocess.Popen([sys.executable, '-u', '-c', source], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                child.stdin.write(b'{"id":1,"op":"prepare","params":{"viewport":{}}}\n')
                child.stdin.flush()
                self.assertTrue(json.loads(child.stdout.readline())['ok'])
                private_path = Path(marker.read_text())
                self.assertTrue(private_path.exists())
                child.stdin.close()
                child.wait(timeout=5)
                self.assertFalse(private_path.exists())
                self.assertNotIn(b'Traceback', child.stderr.read())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                child.stdout.close()
                child.stderr.close()

    def test_eof_and_timeout_interrupt_inflight_request(self):
        original = Path(guest.__file__).read_text().split("if __name__ == '__main__':")[0]
        for mode in ('eof', 'timeout', 'error'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as outer:
                marker = Path(outer) / 'profile-path'
                entered = Path(outer) / 'entered'
                source = original + '\ndef fake_prepare(self, viewport):\n'
                source += ' self.temp = tempfile.TemporaryDirectory(prefix="mimi-cleanup-test-")\n'
                source += ' Path(' + repr(str(marker)) + ').write_text(self.temp.name)\n'
                source += ' self.prepared = True\n return {}\n'
                source += 'original_dispatch = GuestAgent.dispatch\ndef fake_dispatch(self, op, params):\n'
                source += ' if op == "block":\n'
                source += '  Path(' + repr(str(entered)) + ').touch()\n'
                if mode == 'timeout':
                    source += '  signal.alarm(1)\n'
                if mode == 'error':
                    source += '  raise RuntimeError("password=private-value")\n'
                else:
                    source += '  time.sleep(30)\n'
                source += ' return original_dispatch(self, op, params)\n'
                source += 'GuestAgent.prepare = fake_prepare\nGuestAgent.dispatch = fake_dispatch\nmain()\n'
                child = subprocess.Popen([sys.executable, '-u', '-c', source], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    child.stdin.write(b'{"id":1,"op":"prepare","params":{"viewport":{}}}\n')
                    child.stdin.flush()
                    self.assertTrue(json.loads(child.stdout.readline())['ok'])
                    private_path = Path(marker.read_text())
                    child.stdin.write(b'{"id":2,"op":"block","params":{}}\n')
                    child.stdin.flush()
                    deadline = time.monotonic() + 3
                    while not entered.exists() and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertTrue(entered.exists())
                    if mode == 'eof':
                        child.stdin.close()
                    child.wait(timeout=5)
                    self.assertFalse(private_path.exists())
                    self.assertNotIn(b'private-value', child.stdout.read() + child.stderr.read())
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                    if not child.stdin.closed:
                        child.stdin.close()
                    child.stdout.close()
                    child.stderr.close()


if __name__ == '__main__':
    unittest.main()
