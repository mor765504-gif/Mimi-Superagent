"""CU-PTR-01 backend & feature bridge tests for Computer Use luminous pointer telemetry."""
from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import threading
import unittest

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.actions import WPEAgentContract
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.selkies_stream import (
    POINTER_PROTOCOL,
    SelkiesStreamManager,
    VALID_POINTER_STATES,
)
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver
from server.app import App, Request
from server.features.browser_runtime.feature import register, valid_pointer
from server.shared.transport import ApiError


def _vm_env(root: Path, *, session_id: str = 'sess-cu-ptr') -> dict:
    ws = root / 'workspace'
    ho = root / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': 'env:vm:lima-cu-ptr',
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


def _make_ref(seed: int) -> dict:
    tok = lambda n: 'opaque:' + format(n, '032x')
    return {
        'customer_domain': tok(seed + 1),
        'identity': tok(seed + 2),
        'profile_ref': tok(seed + 3),
        'runtime_instance': tok(seed + 4),
        'generation': 1,
        'control_owner': tok(seed + 2),
    }


class CuPtr01BackendAndBridgeTests(unittest.TestCase):
    def test_wpe_pointer_telemetry_actions_takeover_disconnect_and_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = _vm_env(root)
            backend = InMemoryWPEBackend(viewport={'width': 1280, 'height': 800})
            driver = WPENativeDriver(environment=env, backend=backend, session_id='sess-cu-ptr')
            streams = SelkiesStreamManager(is_vz_guest=True)
            streams.open_stream(
                session_id='sess-cu-ptr',
                environment_id=env['environment_id'],
                profile_dir=str(root / 'prof'),
                mode='normal',
                input_owner='agent',
            )
            contract = WPEAgentContract(driver, streams=streams)

            async def _flow() -> None:
                await driver.start()

                # 1. Agent move
                mv = await contract.act('move', {'x': 240, 'y': 180, 'action_id': 'mv-1'}, expected_scene_generation=1)
                self.assertTrue(mv['ok'])
                self.assertEqual(mv['pointer']['state'], 'move')
                self.assertEqual((mv['pointer']['x'], mv['pointer']['y']), (240.0, 180.0))
                self.assertTrue(mv['pointer']['confirmed'])

                p1 = contract.pointer_state(handle='handle-cu-1', generation=1)
                self.assertEqual(p1['version'], POINTER_PROTOCOL)
                self.assertTrue(valid_pointer(p1))
                self.assertEqual(p1['owner'], 'agent')
                self.assertTrue(p1['connected'])
                self.assertTrue(p1['guest_cursor_suppressed'])
                self.assertEqual(p1['mode'], 'normal')

                # 2. Agent click + drag
                ck = await contract.act('click', {'x': 310, 'y': 220, 'action_id': 'ck-1'}, expected_scene_generation=mv['scene_generation'])
                self.assertTrue(ck['ok'])
                self.assertEqual(ck['pointer']['state'], 'click')
                self.assertEqual(ck['pointer']['action_id'], 'ck-1')

                dg = await contract.act(
                    'drag',
                    {'x1': 310, 'y1': 220, 'x2': 540, 'y2': 420, 'action_id': 'dg-1'},
                    expected_scene_generation=ck['scene_generation'],
                )
                self.assertTrue(dg['ok'])
                self.assertEqual(dg['pointer']['state'], 'drag_end')
                self.assertEqual((dg['pointer']['x'], dg['pointer']['y']), (540.0, 420.0))
                self.assertEqual(dg['pointer']['drag_origin'], {'x': 310.0, 'y': 220.0})

                # 3. Stationary marker at real hotspot
                st = await contract.act('stationary', {}, expected_scene_generation=dg['scene_generation'])
                self.assertTrue(st['ok'])
                self.assertEqual(st['pointer']['state'], 'stationary')
                self.assertEqual((st['pointer']['x'], st['pointer']['y']), (540.0, 420.0))

                # 4. Stale scene_generation rejected without mutating pointer
                stale = await contract.act('click', {'x': 10, 'y': 10}, expected_scene_generation=1)
                self.assertFalse(stale['ok'])
                self.assertEqual(stale['code'], 'STALE_SCENE_GENERATION')
                self.assertEqual((driver.pointer_state()['pointer']['x'], driver.pointer_state()['pointer']['y']), (540.0, 420.0))

                # 5. Unconfirmed backend failure never infers confirmed click
                backend.fail_on_action = 'click'
                fail_ck = await contract.act('click', {'x': 700, 'y': 500, 'action_id': 'ck-fail'})
                self.assertFalse(fail_ck['ok'])
                self.assertEqual(fail_ck['status'], 'UNKNOWN')
                self.assertFalse(fail_ck['pointer']['confirmed'])
                self.assertEqual(fail_ck['pointer']['state'], 'paused')
                backend.fail_on_action = None
                await contract.observe(reconcile=True)

                # 6. Human takeover clears trails & restores guest cursor immediately
                hoff = await contract.handoff(reason='manual', target_url='https://example.test')
                p_human = contract.pointer_state(handle='handle-cu-1', generation=2)
                self.assertEqual(p_human['owner'], 'human')
                self.assertFalse(p_human['guest_cursor_suppressed'])
                self.assertEqual(p_human['pointer']['state'], 'paused')

                # 7. Return to agent resets idle without history replay
                await contract.resume(hoff['handoff_id'], user_confirmed=True)
                p_return = contract.pointer_state(handle='handle-cu-1', generation=3)
                self.assertEqual(p_return['owner'], 'agent')
                self.assertTrue(p_return['guest_cursor_suppressed'])
                self.assertIn(p_return['pointer']['state'], VALID_POINTER_STATES)
                self.assertEqual(streams.get_stream('sess-cu-ptr')['pointer']['state'], 'idle')

                # 8. Normal <-> Performance switch preserves owner & coordinates
                sw = streams.switch_mode('sess-cu-ptr', 'performance')
                self.assertEqual(sw['mode'], 'performance')
                self.assertEqual(sw['target_fps'], 60)
                p_perf = contract.pointer_state(handle='handle-cu-1', generation=3)
                self.assertEqual(p_perf['mode'], 'performance')
                self.assertTrue(p_perf['guest_cursor_suppressed'])

                # 9. Disconnect clears suppression and sets disconnected state; reconnect resets cleanly
                tok = streams.get_reconnect_token('sess-cu-ptr')
                streams.disconnect('sess-cu-ptr')
                p_disc = contract.pointer_state(handle='handle-cu-1', generation=3)
                self.assertFalse(p_disc['connected'])
                self.assertEqual(p_disc['owner'], 'none')
                self.assertFalse(p_disc['guest_cursor_suppressed'])
                self.assertEqual(p_disc['pointer']['state'], 'disconnected')
                self.assertFalse(p_disc['pointer']['confirmed'])

                streams.reconnect('sess-cu-ptr', reconnect_token=tok)
                p_reconn = contract.pointer_state(handle='handle-cu-1', generation=3)
                self.assertTrue(p_reconn['connected'])
                self.assertEqual(p_reconn['owner'], 'agent')
                self.assertEqual(p_reconn['pointer']['state'], 'idle')

                await driver.close()

            asyncio.run(_flow())

    def test_feature_pointer_endpoint_bridges_host_service_and_mock_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = _vm_env(root, session_id='sess-host-ptr')
            driver = WPENativeDriver(environment=env, backend=InMemoryWPEBackend(), session_id='sess-host-ptr')

            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, daemon=True)
            thread.start()
            try:
                asyncio.run_coroutine_threadsafe(driver.start(), loop).result(5)
                ref = _make_ref(20)
                auth = AtomicSessionAuthority(ref, driver, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
                bound = BoundBrowserSession(driver, auth, ref, cb.validate_cb_operational_request, cb.validate_cb_result)
                svc = BrowserHostService(loop, lambda **_kw: True)
                asyncio.run_coroutine_threadsafe(
                    svc.register(
                        principal='p',
                        profile='q',
                        session_id='sess-host-ptr',
                        reference=ref,
                        bound=bound,
                        authority=auth,
                        viewport={'width': 1280, 'height': 800},
                        close_callback=driver.close,
                        environment=env,
                    ),
                    loop,
                ).result(5)
                svc.streams.open_stream(
                    session_id='sess-host-ptr',
                    environment_id=env['environment_id'],
                    profile_dir=str(root / 'prof'),
                    mode='normal',
                    input_owner='agent',
                )

                app = App(services={'browser_runtime': svc})
                app.auth_provider = lambda _r: {
                    'authenticated': True,
                    'principal': 'p',
                    'profile': 'q',
                    'allowed_sessions': ['sess-host-ptr'],
                }
                register(app)

                # Existing browser-ui/1 open schema strictly preserved
                status_code, opened = app.handle(
                    Request('POST', '/api/features/browser_runtime/open', {}, {}, {'session_id': 'sess-host-ptr'})
                )
                self.assertEqual(status_code, 200)
                self.assertEqual(set(opened), {'version', 'handle', 'generation', 'control', 'status', 'viewport'})
                handle = opened['handle']

                # Move driver pointer and verify pointer endpoint via BrowserHostService bridge
                asyncio.run_coroutine_threadsafe(driver.move(420, 260, action_id='host-mv-1'), loop).result(5)
                p_status, ptr_res = app.handle(
                    Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': handle, 'generation': 1})
                )
                self.assertEqual(p_status, 200)
                self.assertTrue(valid_pointer(ptr_res))
                self.assertEqual(ptr_res['version'], 'browser-pointer/1')
                self.assertEqual(ptr_res['owner'], 'agent')
                self.assertTrue(ptr_res['guest_cursor_suppressed'])
                self.assertEqual((ptr_res['pointer']['x'], ptr_res['pointer']['y']), (420.0, 260.0))
                self.assertEqual(ptr_res['pointer']['state'], 'move')

                # Human takeover advances generation to 2 and disables suppression
                _, took = app.handle(
                    Request('POST', '/api/features/browser_runtime/takeover', {}, {}, {'handle': handle, 'generation': 1})
                )
                self.assertEqual(took['generation'], 2)
                _, ptr_human = app.handle(
                    Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': handle, 'generation': 2})
                )
                self.assertEqual(ptr_human['owner'], 'human')
                self.assertFalse(ptr_human['guest_cursor_suppressed'])
                self.assertEqual(ptr_human['pointer']['state'], 'paused')

                # Stale generation query detects mismatch and pauses/clears trails
                _, ptr_stale = app.handle(
                    Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': handle, 'generation': 1})
                )
                self.assertEqual(ptr_stale['generation'], 2)
                self.assertFalse(ptr_stale['guest_cursor_suppressed'])
                self.assertEqual(ptr_stale['pointer']['state'], 'paused')

                # Release back to agent advances generation to 3
                _, rel = app.handle(
                    Request('POST', '/api/features/browser_runtime/release', {}, {}, {'handle': handle, 'generation': 2})
                )
                self.assertEqual(rel['generation'], 3)
                _, ptr_agent = app.handle(
                    Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': handle, 'generation': 3})
                )
                self.assertEqual(ptr_agent['owner'], 'agent')
                self.assertTrue(ptr_agent['guest_cursor_suppressed'])

                asyncio.run_coroutine_threadsafe(svc.shutdown(), loop).result(5)
            finally:
                loop.call_soon_threadsafe(loop.stop)
                thread.join(timeout=5)
                loop.close()

        # Bare mock without .pointer_state() or _handles falls back truthfully without fabricating movement
        class BarePort:
            def call(self, op, body, auth):
                return {
                    'version': 'browser-ui/1',
                    'handle': body['handle'],
                    'generation': 1,
                    'control': 'agent',
                    'status': 'confirmed',
                    'viewport': {'width': 800, 'height': 600},
                }

        bare_app = App(services={'browser_runtime': BarePort()})
        bare_app.auth_provider = lambda _r: {
            'authenticated': True,
            'principal': 'p',
            'profile': 'q',
            'allowed_sessions': ['s'],
        }
        register(bare_app)
        code, fallback_ptr = bare_app.handle(
            Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': 'h-mock', 'generation': 1})
        )
        self.assertEqual(code, 200)
        self.assertTrue(valid_pointer(fallback_ptr))
        self.assertFalse(fallback_ptr['pointer']['confirmed'])
        self.assertEqual(fallback_ptr['pointer']['state'], 'idle')

        # Optional .pointer_state() returning invalid suppression while human owns fails closed (503 BROWSER_UNKNOWN)
        class BadPointerService:
            def pointer_state(self, body, auth):
                return {
                    'version': 'browser-pointer/1',
                    'handle': body['handle'],
                    'generation': body['generation'],
                    'scene_generation': 1,
                    'window_generation': 1,
                    'owner': 'human',
                    'connected': True,
                    'mode': 'normal',
                    'viewport': {'width': 800, 'height': 600},
                    'guest_cursor_suppressed': True,  # forbidden!
                    'event_seq': 1,
                    'timestamp_ms': 1000,
                    'pointer': {
                        'x': 10.0,
                        'y': 10.0,
                        'state': 'idle',
                        'button_down': False,
                        'drag_origin': None,
                        'action_id': None,
                        'confirmed': True,
                    },
                }

        bad_app = App(services={'browser_runtime': BadPointerService()})
        bad_app.auth_provider = bare_app.auth_provider
        register(bad_app)
        with self.assertRaises(ApiError) as err:
            bad_app.handle(
                Request('POST', '/api/features/browser_runtime/pointer', {}, {}, {'handle': 'h-bad', 'generation': 1})
            )
        self.assertEqual(err.exception.code, 'BROWSER_UNKNOWN')


if __name__ == '__main__':
    unittest.main()
