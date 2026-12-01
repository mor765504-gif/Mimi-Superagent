"""WP-BRW tests for action_id propagation, structured operation receipts, thread-safe /pointer, and GUI+browser env coexistence."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.tests.test_web_agent_browser_actions import (
    SemanticEngineFixture,
    reference as semantic_reference,
)
from adapters.browser_runtime.wpe_driver import (
    EnvironmentTransportError,
    InMemoryWPEBackend,
    WPENativeDriver,
    _png_bytes,
)
from deploy.mimi_cli.mimi_collaboration_features import OwnedBrowser
from deploy.mimi_cli.native_browser_bridge import TOOL_NAME, mount
from deploy.mimi_cli.native_gui_runtime import EnvironmentIdentity
from server.app import App, Request
from server.features.browser_runtime.feature import register, valid_pointer
from tools.acceptance import check_web_browser_entry as entry_check


@contextmanager
def _checked_in_registry():
    repo = Path(__file__).resolve().parents[3]
    native = repo / 'frontend/tests/features/routines_guard/repair3/native'
    paths = [str(native), str(repo / 'deploy/hermes/plugins'), str(repo / 'deploy/hermes')]
    missing = object()
    previous = {name: sys.modules.get(name, missing) for name in ('tools', 'tools.registry')}
    package = ModuleType('tools')
    package.__path__ = [str(native / 'tools')]
    spec = importlib.util.spec_from_file_location('tools.registry', native / 'tools/registry.py')
    module = importlib.util.module_from_spec(spec)
    sys.path[:0] = paths
    sys.modules.update({'tools': package, 'tools.registry': module})
    try:
        spec.loader.exec_module(module)
        package.registry = module
        yield module.registry
    finally:
        for name, value in previous.items():
            if value is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value
        for path in paths:
            sys.path.remove(path)


def _vm_env(root: Path, *, session_id: str = 's') -> dict:
    ws = root / 'workspace'
    ho = root / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': 'env:vm:lima-brw-test',
        'node_id': 'node:local',
        'session_id': session_id,
        'lease_id': f'lease:{session_id}',
        'kind': 'vm',
        'provider': 'lima',
        'os': 'linux',
        'arch': 'arm64',
        'capabilities': ['shell', 'files', 'browser', 'gui'],
        'lifecycle_state': 'running',
        'workspace_root': str(ws),
        'handoff_dir': str(ho),
    }


def _gui_only_env(root: Path, *, session_id: str = 's') -> EnvironmentIdentity:
    ws = str(root / 'gui-ws')
    return EnvironmentIdentity(
        environment_id='env:host:window:gui-grant-1',
        node_id='node:local',
        session_id=session_id,
        lease_id='grant-1:digest',
        kind='host',
        provider='macos-host',
        os='darwin',
        arch='arm64',
        capabilities=('gui',),
        lifecycle_state='ready',
        workspace_root=ws,
        handoff_dir=ws,
        driver_cmd='/usr/bin/true',
        driver_socket=None,
        driver_embedded=False,
    )


class WPEDriverPointerSceneTests(unittest.IsolatedAsyncioTestCase):
    async def test_navigate_click_key_update_pointer_and_scene_generation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            backend = InMemoryWPEBackend()
            driver = WPENativeDriver(
                environment=_vm_env(Path(td), session_id='s-wpe'),
                backend=backend,
                session_id='s-wpe',
            )
            await driver.start()
            try:
                p0 = driver.pointer_state()
                self.assertEqual(p0['scene_generation'], 1)
                self.assertEqual(p0['event_seq'], 0)
                self.assertIsNone(driver.cdp_url)
                self.assertFalse(driver.environment_metadata()['cdp_enabled'])

                await driver.navigate('https://example.test/page1', action_id='nav-1')
                p1 = driver.pointer_state()
                self.assertEqual(p1['scene_generation'], 2)
                self.assertEqual(p1['event_seq'], 1)
                self.assertEqual(p1['pointer']['state'], 'stationary')
                self.assertTrue(p1['pointer']['confirmed'])
                self.assertEqual(p1['pointer']['action_id'], 'nav-1')

                await driver.click(120, 240, action_id='clk-1')
                p2 = driver.pointer_state()
                self.assertEqual(p2['scene_generation'], 3)
                self.assertEqual(p2['event_seq'], 2)
                self.assertEqual(p2['pointer']['state'], 'click')
                self.assertTrue(p2['pointer']['confirmed'])
                self.assertEqual(p2['pointer']['action_id'], 'clk-1')
                self.assertEqual((p2['pointer']['x'], p2['pointer']['y']), (120.0, 240.0))

                await driver.key('Enter', action_id='key-1')
                p3 = driver.pointer_state()
                self.assertEqual(p3['scene_generation'], 4)
                self.assertEqual(p3['event_seq'], 3)
                self.assertEqual(p3['pointer']['state'], 'stationary')
                self.assertTrue(p3['pointer']['confirmed'])
                self.assertEqual(p3['pointer']['action_id'], 'key-1')
            finally:
                await driver.close()

    async def test_navigate_and_key_failure_pause_pointer_without_cdp_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            backend = InMemoryWPEBackend(fail_on_action='key')
            driver = WPENativeDriver(
                environment=_vm_env(Path(td), session_id='s-fail'),
                backend=backend,
                session_id='s-fail',
            )
            await driver.start()
            try:
                with self.assertRaises(EnvironmentTransportError) as err:
                    await driver.key('Enter', action_id='key-fail')
                self.assertEqual(err.exception.code, 'COMMIT_UNKNOWN')
                p = driver.pointer_state()
                self.assertEqual(p['pointer']['state'], 'paused')
                self.assertFalse(p['pointer']['confirmed'])
            finally:
                await driver.close()


class BrowserClickReceiptIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(_checked_in_registry())

    def test_bridge_click_receipt_mimi_ui_emit_and_gui_grant_coexistence(self) -> None:
        from mimi_orchestration.gateway import gateway_turn
        from tools.registry import registry

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            backend = InMemoryWPEBackend()
            browser = OwnedBrowser(
                lambda **scope: scope == {'principal': 'p', 'profile': 'q', 'session_id': 's'},
                _backend_factory=lambda: backend,
            )
            self.addCleanup(browser.close)

            gui_env = _gui_only_env(root, session_id='s')
            emitted: list[dict] = []

            class WindowGrantStub:
                def resolve(self, sid: str):
                    return gui_env if sid == 's' else None

            class Profiles:
                def call(self, _identity, _op, sid):
                    return {'native_sid': sid, 'state': 'active', 'available': True}

            app = SimpleNamespace(services={
                'browser_runtime': browser,
                'ui26.identity_for': lambda _sel: {'authenticated': True, 'principal': 'p', 'profile': 'q'},
                'mimi_profiles': Profiles(),
                'mimi_environment': WindowGrantStub(),
                'mimi_ui.emit': emitted.append,
            })
            runner = SimpleNamespace(_mimi_orchestration=SimpleNamespace(closed=False))
            kernel = SimpleNamespace(runner=runner)
            turn = SimpleNamespace(ui26_turn_ref={'scope': ('p', 'q'), 'operation_id': 'op-brw'}, session_id='s')
            agent = SimpleNamespace(session_id='s')
            bridge = mount(app, kernel)
            self.addCleanup(bridge.close)

            def dispatch(args: dict) -> dict:
                return json.loads(registry.dispatch(TOOL_NAME, args))

            with patch('ui26_native_turn.validate_ref', return_value={'effective_native_sid': 's', 'generation': 1}):
                with gateway_turn(runner, turn, agent):
                    # Explicitly requesting the GUI-only environment_id for browser must still fail closed.
                    mismatch = dispatch({
                        'operation': 'navigate',
                        'url': 'https://example.test/blocked',
                        'environment_id': gui_env.environment_id,
                    })
                    self.assertEqual(mismatch['status'], 'environment_error')
                    self.assertEqual(mismatch['code'], 'ENVIRONMENT_MISMATCH')

                    # Normal navigate with DesktopWindowGrant installed falls through to browser binding.
                    nav = dispatch({'operation': 'navigate', 'url': 'https://example.test/one'})
                    self.assertEqual(nav['status'], 'ok')
                    nav_r = nav['operation_receipt']
                    self.assertEqual(nav_r['operation'], 'navigate')
                    self.assertTrue(nav_r['confirmed'])
                    self.assertTrue(nav_r['action_id'].startswith('act-'))
                    self.assertTrue(nav_r['idempotency_key'].startswith('idem-'))
                    self.assertEqual(nav_r['before_url'], 'about:blank')
                    self.assertEqual(nav_r['after_url'], 'https://example.test/one')
                    self.assertNotEqual(nav_r['before_frame_sha256'], nav_r['after_frame_sha256'])
                    self.assertEqual(nav_r['scene_generation'], 2)

                    obs = dispatch({'operation': 'observe'})
                    self.assertEqual(obs['status'], 'ok')
                    obs_id = obs['observation']['observation_id']

                    clk = dispatch({
                        'operation': 'click',
                        'x': 42,
                        'y': 84,
                        'observation_id': obs_id,
                        'action_id': 'act-explicit-click-1',
                        'idempotency_key': 'idem-explicit-click-1',
                    })
                    self.assertEqual(clk['status'], 'ok')
                    clk_r = clk['operation_receipt']
                    self.assertEqual(clk_r['action_id'], 'act-explicit-click-1')
                    self.assertEqual(clk_r['idempotency_key'], 'idem-explicit-click-1')
                    self.assertEqual(clk_r['operation'], 'click')
                    self.assertEqual(clk_r['before_url'], 'https://example.test/one')
                    self.assertEqual(clk_r['after_url'], 'https://example.test/one')
                    self.assertNotEqual(clk_r['before_frame_sha256'], clk_r['after_frame_sha256'])
                    self.assertEqual(clk_r['scene_generation'], 3)
                    self.assertTrue(clk_r['confirmed'])

                    # WPENativeDriver pointer_state received the exact action_id for V4.2 optical pulse.
                    engine = browser.service._bindings[('p', 'q', 's')]['bound'].engine
                    ptr = engine.pointer_state()
                    self.assertEqual(ptr['pointer']['state'], 'click')
                    self.assertEqual(ptr['pointer']['action_id'], 'act-explicit-click-1')
                    self.assertTrue(ptr['pointer']['confirmed'])
                    self.assertEqual(ptr['scene_generation'], 3)

                    obs2 = dispatch({'operation': 'observe'})
                    key_res = dispatch({
                        'operation': 'key',
                        'key': 'Enter',
                        'observation_id': obs2['observation']['observation_id'],
                    })
                    self.assertEqual(key_res['status'], 'ok')
                    key_r = key_res['operation_receipt']
                    self.assertEqual(key_r['operation'], 'key')
                    self.assertNotEqual(key_r['before_frame_sha256'], key_r['after_frame_sha256'])
                    self.assertEqual(key_r['scene_generation'], 4)
                    self.assertTrue(key_r['confirmed'])

                    # Verify mimi_ui.emit received all three browser:action-receipt events.
                    receipt_events = [e for e in emitted if e.get('type') == 'browser:action-receipt']
                    self.assertEqual(len(receipt_events), 3)
                    self.assertEqual(receipt_events[1]['payload']['action_id'], 'act-explicit-click-1')
                    self.assertEqual(receipt_events[1]['payload']['after_frame_sha256'], clk_r['after_frame_sha256'])

    def test_thread_safe_pointer_endpoint_uses_owner_snapshot_and_reports_scene_generation(self) -> None:
        backend = InMemoryWPEBackend()
        browser = OwnedBrowser(
            lambda **scope: scope == {'principal': 'p', 'profile': 'q', 'session_id': 's'},
            _backend_factory=lambda: backend,
        )
        self.addCleanup(browser.close)

        web_app = App(services={'browser_runtime': browser})
        web_app.auth_provider = lambda _r: {
            'authenticated': True,
            'principal': 'p',
            'profile': 'q',
            'allowed_sessions': ['s'],
        }
        register(web_app)

        _, opened = web_app.handle(Request('POST', '/api/features/browser_runtime/open', {}, {}, {'session_id': 's'}))
        handle, generation = opened['handle'], opened['generation']

        # Verify BrowserHostService.get_pointer_snapshot runs on owner loop without off-loop _handles reads.
        snap = browser.service.get_pointer_snapshot(handle, generation=generation, viewport=opened['viewport'])
        self.assertIsInstance(snap, dict)
        self.assertEqual(snap['session_id'], 's')
        self.assertEqual(snap['scene_generation'], 1)

        # Even if feature.py sees a wrapper without _handles, get_pointer_snapshot serves /pointer cleanly.
        orig_handles = browser.service._handles
        proxy = SimpleNamespace(
            call=browser.call,
            service=SimpleNamespace(
                get_pointer_snapshot=browser.service.get_pointer_snapshot,
                streams=browser.service.streams,
            ),
        )
        proxy_app = App(services={'browser_runtime': proxy})
        proxy_app.auth_provider = web_app.auth_provider
        register(proxy_app)

        browser.exec_browser_action('p', 'q', 's', 'navigate', {'url': 'https://example.test/ptr'}, action_id='nav-ptr')
        _, obs = browser.exec_browser_action('p', 'q', 's', 'observe', {})
        browser.exec_browser_action(
            'p', 'q', 's', 'click',
            {'x': 100, 'y': 150, 'observation_id': obs['observation_id']},
            action_id='clk-ptr',
        )

        status, ptr_payload = proxy_app.handle(
            Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': handle, 'generation': generation})
        )
        self.assertEqual(status, 200)
        self.assertTrue(valid_pointer(ptr_payload))
        self.assertEqual(ptr_payload['scene_generation'], 3)
        self.assertEqual(ptr_payload['pointer']['state'], 'click')
        self.assertEqual(ptr_payload['pointer']['action_id'], 'clk-ptr')
        self.assertTrue(ptr_payload['pointer']['confirmed'])
        self.assertIs(browser.service._handles, orig_handles)

        # Concurrent /pointer polls during handle churn must remain thread-safe.
        errors: list[BaseException] = []

        def poller() -> None:
            try:
                for _ in range(15):
                    code, body = web_app.handle(
                        Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': handle, 'generation': generation})
                    )
                    if code != 200 or not valid_pointer(body):
                        raise AssertionError(f'unexpected pointer response: {code} {body}')
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=poller) for _ in range(3)]
        for t in threads:
            t.start()
        for _ in range(5):
            _, tmp_open = web_app.handle(Request('POST', '/api/features/browser_runtime/open', {}, {}, {'session_id': 's'}))
            web_app.handle(Request('POST', '/api/features/browser_runtime/disconnect', {}, {}, {
                'handle': tmp_open['handle'],
                'generation': tmp_open['generation'],
            }))
        for t in threads:
            t.join(timeout=5)
        self.assertEqual(errors, [])

    def test_owned_browser_timeout_hierarchy_and_isolated_map_preview(self) -> None:
        created_backends: list[InMemoryWPEBackend] = []

        class PreviewBackend(InMemoryWPEBackend):
            async def navigate(self, url: str) -> dict:
                res = await super().navigate(url)
                if 'map.qq.com' in url:
                    self.url = 'https://m.map.qq.com/?type=search&word=Beijing'
                return {'url': self.url, 'title': self.title, 'window_id': self._window_id}

            async def screenshot(self) -> bytes:
                self.calls.append(('screenshot', self._frame_tick))
                return _png_bytes(width=int(self.viewport['width']), height=int(self.viewport['height']))

        def make_backend():
            b = PreviewBackend(initial_url='https://chat.example.test/')
            created_backends.append(b)
            return b

        browser = OwnedBrowser(
            lambda **scope: scope == {'principal': 'p', 'profile': 'q', 'session_id': 's'},
            _backend_factory=make_backend,
        )
        self.addCleanup(browser.close)
        self.assertEqual(browser.timeout, 65)

        # Open active chat tab and trigger human takeover (handoff pause)
        auth = {'authenticated': True, 'principal': 'p', 'profile': 'q', 'allowed_sessions': ['s']}
        browser.exec_browser_action('p', 'q', 's', 'navigate', {'url': 'https://chat.example.test/tab'})
        active_backend = created_backends[0]
        handoff = browser.service.call('handoff_request', {
            'session_id': 's', 'reason': 'manual', 'target_url': 'https://chat.example.test/tab',
        }, auth)
        self.assertEqual(handoff['status'], 'waiting_user')

        # Isolated map_preview must still succeed at 960x540 without hijacking active_backend or hitting handoff!
        preview = browser.map_preview(
            url='https://map.qq.com/?type=search&word=Beijing',
            viewport={'width': 960, 'height': 540},
            auth=auth,
            session_id='s',
        )
        self.assertEqual(len(created_backends), 2)
        ephemeral_backend = created_backends[1]
        self.assertTrue(ephemeral_backend.closed)
        self.assertFalse(active_backend.closed)
        self.assertEqual(active_backend.url, 'https://chat.example.test/tab')
        self.assertEqual(preview['final_url'], 'https://m.map.qq.com/?type=search&word=Beijing')
        self.assertEqual(preview['frame']['width'], 960)
        self.assertEqual(preview['frame']['height'], 540)

        # Reject mismatched IHDR dimensions cleanly
        class BadSizeBackend(PreviewBackend):
            async def screenshot(self) -> bytes:
                return _png_bytes(width=64, height=64)

        bad_browser = OwnedBrowser(
            lambda **scope: scope == {'principal': 'p', 'profile': 'q', 'session_id': 's'},
            _backend_factory=lambda: BadSizeBackend(),
        )
        self.addCleanup(bad_browser.close)
        with self.assertRaises(Exception):
            bad_browser.map_preview(
                url='https://map.qq.com/?type=search&word=Beijing',
                viewport={'width': 960, 'height': 540},
                auth=auth,
                session_id='s',
            )


class LegacyMockEngineReceiptTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_engine_without_screenshot_or_current_url_returns_graceful_receipt(self) -> None:
        engine = SemanticEngineFixture()
        ref = semantic_reference()
        authority = AtomicSessionAuthority(
            ref, engine, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION,
        )
        bound = BoundBrowserSession(
            engine, authority, ref, cb.validate_cb_operational_request, cb.validate_cb_result,
        )
        host = BrowserHostService(asyncio.get_running_loop(), lambda **_kw: True)
        await host.register(
            principal='p', profile='q', session_id='s', reference=ref,
            bound=bound, authority=authority, viewport={'width': 100, 'height': 100},
            close_callback=engine.close,
        )
        try:
            _, obs = await host.agent_call(
                principal='p', profile='q', session_id='s', reference=ref,
                operation='observe', payload={},
            )
            res, receipt = await host.agent_call(
                principal='p', profile='q', session_id='s', reference=ref,
                operation='click', payload={'x': 12, 'y': 24, 'observation_id': obs['observation_id']},
            )
            self.assertEqual(res['outcome'], 'success')
            self.assertEqual(receipt['operation'], 'click')
            self.assertTrue(receipt['confirmed'])
            self.assertIsNone(receipt['before_url'])
            self.assertIsNone(receipt['after_url'])
            self.assertIsNone(receipt['before_frame_sha256'])
            self.assertIsNone(receipt['after_frame_sha256'])
            self.assertEqual(receipt['scene_generation'], 1)
        finally:
            await host.shutdown()


class AcceptanceEntryScriptHelperTests(unittest.TestCase):
    def test_pointer_projection_and_exercise_agent_click_observations(self) -> None:
        proj = entry_check.ObservationProjection()
        projected = proj.response('/api/features/browser_runtime/pointer', {
            'version': 'browser-pointer/1',
            'handle': 'secret-handle-hex',
            'generation': 1,
            'scene_generation': 3,
            'window_generation': 2,
            'owner': 'agent',
            'connected': True,
            'mode': 'normal',
            'event_seq': 7,
            'pointer': {'x': 20.0, 'y': 30.0, 'state': 'click', 'action_id': 'act-1', 'confirmed': True},
        })
        self.assertEqual(projected['handle'], 'handle-1')
        self.assertEqual(projected['scene_generation'], 3)
        self.assertEqual(projected['pointer']['action_id'], 'act-1')

        nonce = 'a' * 32
        val = 'b' * 24
        sid = 'sess-acc-1'
        url = f'http://127.0.0.1:9999/{nonce}'
        obs = {
            'session_id': sid,
            'challenge': nonce,
            'expected_value': val,
            'target_url': url,
            'exercise_agent_click': True,
            'agent_click': {
                'before_frame_sha256': hashlib.sha256(b'before').hexdigest(),
                'after_frame_sha256': hashlib.sha256(b'after').hexdigest(),
                'before_event_seq': 1,
                'after_event_seq': 2,
                'before_scene_generation': 1,
                'after_scene_generation': 2,
                'action_id': 'act-1',
            },
            'host_events': [
                {'path': '/', 'status': 200, 'authenticated': True},
                {'path': '/api/features/browser_runtime/context', 'status': 401, 'authenticated': False},
                {'path': '/api/features/browser_runtime/context', 'status': 200, 'authenticated': True,
                 'response': {'version': 'browser-ui/1', 'session_id': sid, 'availability': 'available'}},
                {'path': f'/api/features/target_role/sessions/{sid}/chat/stream', 'status': 200, 'authenticated': True,
                 'request': {'message': f'open {url}'}},
                {'path': '/api/features/browser_runtime/open', 'status': 200, 'authenticated': True,
                 'response': {'handle': 'handle-1', 'generation': 1}},
                {'path': '/api/features/browser_runtime/pointer', 'status': 200, 'authenticated': True,
                 'response': {'handle': 'handle-1', 'generation': 1, 'scene_generation': 2, 'event_seq': 2}},
                {'path': '/api/features/browser_runtime/disconnect', 'status': 200, 'authenticated': True,
                 'response': {'released': False}},
                {'path': '/api/features/browser_runtime/open', 'status': 200, 'authenticated': True,
                 'response': {'handle': 'handle-2', 'generation': 1}},
                {'path': '/api/features/browser_runtime/takeover', 'status': 200, 'authenticated': True,
                 'request': {'handle': 'handle-2', 'generation': 1},
                 'response': {'handle': 'handle-2', 'generation': 2, 'control': 'self', 'status': 'confirmed',
                              'viewport': {'width': 1280, 'height': 800}}},
                {'path': '/api/features/browser_runtime/frame', 'status': 200, 'authenticated': True},
                {'path': '/api/features/browser_runtime/input', 'status': 200, 'authenticated': True,
                 'request': {'handle': 'handle-2', 'generation': 2, 'kind': 'click', 'x': 40, 'y': 40},
                 'response': {'handle': 'handle-2', 'generation': 2, 'status': 'confirmed', 'control': 'self'}},
                *[{'path': '/api/features/browser_runtime/input', 'status': 200, 'authenticated': True,
                   'request': {'handle': 'handle-2', 'generation': 2, 'kind': 'key', 'key': c},
                   'response': {'handle': 'handle-2', 'generation': 2, 'status': 'confirmed', 'control': 'self'}}
                  for c in val],
                {'path': '/api/features/browser_runtime/input', 'status': 200, 'authenticated': True,
                 'request': {'handle': 'handle-2', 'generation': 2, 'kind': 'click', 'x': 40, 'y': 100},
                 'response': {'handle': 'handle-2', 'generation': 2, 'status': 'confirmed', 'control': 'self'}},
                {'path': '/api/features/browser_runtime/frame', 'status': 200, 'authenticated': True},
                {'path': '/api/features/browser_runtime/release', 'status': 200, 'authenticated': True,
                 'request': {'handle': 'handle-2', 'generation': 2},
                 'response': {'handle': 'handle-2', 'generation': 3, 'control': 'agent'}},
                {'path': '/api/features/browser_runtime/disconnect', 'status': 200, 'authenticated': True,
                 'request': {'handle': 'handle-2', 'generation': 3},
                 'response': {'released': False}},
            ],
            'target_events': [
                {'method': 'GET', 'path': '/' + nonce, 'status': 200},
                {'method': 'POST', 'path': '/' + nonce, 'status': 200, 'body': {'challenge': nonce, 'agent_click': True}},
                {'method': 'POST', 'path': '/' + nonce, 'status': 200, 'body': {'challenge': nonce, 'value': val}},
            ],
        }
        entry_check.check_observations(obs)


if __name__ == '__main__':
    unittest.main()
