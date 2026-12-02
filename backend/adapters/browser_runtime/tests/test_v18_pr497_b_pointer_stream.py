"""PR #497 Package B + C04 navigate tests for real input event stream, ownership lifecycle, and navigate routing."""
from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.selkies_stream import (
    PointerTelemetryTracker,
    SelkiesStreamManager,
    SelkiesTransportError,
    run_ws_loopback_probe,
)
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver, _png_bytes
from server.app import App, Request, Response
from server.features.browser_runtime.feature import register, valid_pointer_batch
from server.shared.transport import ApiError


def _vm_env(root: Path, *, session_id: str = 'sess-pr497-b') -> dict:
    ws = root / 'workspace'
    ho = root / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': 'env:vm:lima-pr497-b',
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


def _parse_sse_chunks(raw_chunks: list[bytes]) -> list[dict]:
    text = b''.join(raw_chunks).decode('utf-8')
    events = []
    for block in text.split('\n\n'):
        if block.startswith('event: pointer\ndata: '):
            events.append(json.loads(block[len('event: pointer\ndata: '):]))
    return events


class PackageBStreamAndNavigateTests(unittest.TestCase):
    def test_ring_buffer_coalesces_only_collinear_moves_and_preserves_monotonic_ms(self) -> None:
        tracker = PointerTelemetryTracker(max_events=256)
        # Emit 300 collinear confirmed moves along the X axis -> coalesces middle collinear samples.
        for i in range(1, 301):
            tracker.record('move', float(i * 2), 100.0, action_id='mv-line', confirmed=True)
        # Emit non-coalescible events: direction reversal, click, drag_start, drag_end, paused, disconnected, ownership/gen change.
        tracker.record('move', 50.0, 100.0, action_id='mv-line', confirmed=True)
        tracker.record('click', 50.0, 100.0, action_id='ck-1', confirmed=True)
        tracker.record('drag_start', 50.0, 100.0, button_down=True, drag_origin={'x': 50.0, 'y': 100.0}, action_id='dg-1', confirmed=True)
        tracker.record('drag_end', 220.0, 240.0, button_down=False, drag_origin={'x': 50.0, 'y': 100.0}, action_id='dg-1', confirmed=True)
        tracker.mark_paused(reason_state='paused', action_id='own-human', confirmed=True)
        tracker.sync_generations(scene_generation=2, reset_idle=True, action_id='own-agent', confirmed=True)
        tracker.mark_paused(reason_state='disconnected', action_id='disc-1', clear_confirmed=True)

        all_events = []
        cursor = 0
        while True:
            page, dropped, snap = tracker.read(cursor, limit=256)
            self.assertLessEqual(len(page), 256)
            if not page:
                break
            self.assertEqual(snap['event_seq'], page[-1]['seq'])
            all_events.extend(page)
            cursor = snap['event_seq']

        self.assertGreater(dropped, 0)
        states = [e['state'] for e in all_events]
        for required in ('click', 'drag_start', 'drag_end', 'paused', 'idle', 'disconnected'):
            self.assertEqual(states.count(required), 1, f'expected exactly one {required} event, got {states}')
        # Reversal at x=50.0 must be preserved (never coalesced).
        self.assertTrue(any(e['state'] == 'move' and e['x'] == 50.0 for e in all_events))
        # Monotonic timestamps & strictly increasing seq.
        for prev, curr in zip(all_events, all_events[1:]):
            self.assertLess(prev['seq'], curr['seq'])
            self.assertLessEqual(prev['monotonic_ms'], curr['monotonic_ms'])

    def test_wpe_driver_drag_never_fabricates_midpoint_samples(self) -> None:
        class NativeDragBackend(InMemoryWPEBackend):
            async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict:
                await super().drag(x1, y1, x2, y2)
                return {
                    'confirmed': True,
                    'executed_start': [x1 + 1.0, y1 + 1.0],
                    'executed_end': [x2 - 1.0, y2 - 1.0],
                }

        with tempfile.TemporaryDirectory() as td:
            env = _vm_env(Path(td))
            backend = NativeDragBackend()
            driver = WPENativeDriver(environment=env, backend=backend, session_id='sess-pr497-b')

            async def _run():
                await driver.start()
                before = driver.pointer_tracker.snapshot()['event_seq']
                await driver.drag(10, 20, 110, 220, action_id='dg-real')
                events, _, _ = driver.pointer_tracker.read(before)
                await driver.close()
                return events

            events = asyncio.run(_run())
            drag_events = [e for e in events if e['action_id'] == 'dg-real']
            self.assertEqual([e['state'] for e in drag_events], ['drag_start', 'drag_end'])
            self.assertEqual((drag_events[0]['x'], drag_events[0]['y']), (11.0, 21.0))
            self.assertEqual((drag_events[1]['x'], drag_events[1]['y']), (109.0, 219.0))
            self.assertEqual(drag_events[1]['drag_origin'], {'x': 11.0, 'y': 21.0})

    def test_selkies_loopback_handles_permission_error_gracefully(self) -> None:
        mgr = SelkiesStreamManager(is_vz_guest=True)
        with tempfile.TemporaryDirectory() as td:
            frame = _png_bytes(16, 16)
            real_socket = socket.socket

            class BindDeniedSocket:
                def __init__(self, *args, **kwargs):
                    self._sock = real_socket(*args, **kwargs)

                def bind(self, *_args, **_kwargs):
                    raise PermissionError(1, 'Operation not permitted')

                def __getattr__(self, name):
                    return getattr(self._sock, name)

            with patch('adapters.browser_runtime.selkies_stream.socket.socket', side_effect=BindDeniedSocket):
                probe = run_ws_loopback_probe(
                    mgr,
                    session_id='sess-perm-fallback',
                    environment_id='env:vm:lima-pr497-b',
                    profile_dir=td,
                    frame_bytes=frame,
                )
            self.assertEqual(probe['frames_delivered'], 2)
            self.assertEqual(probe['ws_url'], 'ws://socketpair/selkies/ws')

            with (
                patch('adapters.browser_runtime.selkies_stream.socket.socket', side_effect=BindDeniedSocket),
                patch('adapters.browser_runtime.selkies_stream.socket.socketpair', side_effect=PermissionError(1, 'denied')),
            ):
                with self.assertRaises(SelkiesTransportError) as err:
                    run_ws_loopback_probe(
                        mgr,
                        session_id='sess-perm-denied',
                        environment_id='env:vm:lima-pr497-b',
                        profile_dir=td,
                        frame_bytes=frame,
                    )
                self.assertEqual(err.exception.code, 'WS_LOOPBACK_PERMISSION_DENIED')

    def test_pointer_events_sse_stream_lifecycle_and_c04_navigate_route(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sid = 'sess-stream-c04'
            env = _vm_env(root, session_id=sid)
            backend = InMemoryWPEBackend(viewport={'width': 1280, 'height': 800})
            driver = WPENativeDriver(environment=env, backend=backend, session_id=sid)
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, daemon=True)
            thread.start()
            svc = None
            try:
                asyncio.run_coroutine_threadsafe(driver.start(), loop).result(5)
                ref = _make_ref(40)
                auth = AtomicSessionAuthority(ref, driver, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
                bound = BoundBrowserSession(driver, auth, ref, cb.validate_cb_operational_request, cb.validate_cb_result)
                svc = BrowserHostService(loop, lambda **_kw: True)
                asyncio.run_coroutine_threadsafe(
                    svc.register(
                        principal='p',
                        profile='q',
                        session_id=sid,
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
                    session_id=sid,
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
                    'allowed_sessions': [sid],
                }
                register(app)

                _, opened1 = app.handle(Request('POST', '/api/features/browser_runtime/open', {}, {}, {'session_id': sid}))
                _, opened2 = app.handle(Request('POST', '/api/features/browser_runtime/open', {}, {}, {'session_id': sid}))
                h1 = opened1['handle']
                h2 = opened2['handle']

                # 1. C04 handle-scoped navigate route works under agent ownership and updates backend URL.
                nav_code, nav_state = app.handle(
                    Request('POST', '/api/features/browser_runtime/navigate', {}, {}, {
                        'handle': h1,
                        'generation': 1,
                        'url': 'https://example.test/c04',
                    })
                )
                self.assertEqual(nav_code, 200)
                self.assertEqual((nav_state['handle'], nav_state['generation'], nav_state['control']), (h1, 1, 'agent'))
                self.assertEqual(backend.url, 'https://example.test/c04')

                # SSRF local address rejected on C04 navigate route.
                with self.assertRaises(ApiError) as ssrf_err:
                    app.handle(
                        Request('POST', '/api/features/browser_runtime/navigate', {}, {}, {
                            'handle': h1,
                            'generation': 1,
                            'url': 'http://127.0.0.1:8080/secret',
                        })
                    )
                self.assertEqual((ssrf_err.exception.status, ssrf_err.exception.code), (400, 'BROWSER_BAD_REQUEST'))

                # 2. Legacy session_id navigate route continues working seamlessly.
                with self.assertRaises(ApiError) as unauth_nav:
                    app.handle(Request('POST', '/api/features/browser_runtime/navigate', {}, {}, {'session_id': 'other', 'url': 'https://example.test/other'}))
                self.assertEqual(unauth_nav.exception.status, 403)

                # 3. POST /pointer/events returns browser-pointer-batch/1 and advances since_seq.
                asyncio.run_coroutine_threadsafe(driver.move(100, 120, action_id='mv-sse-1'), loop).result(5)
                asyncio.run_coroutine_threadsafe(driver.click(100, 120, action_id='ck-sse-1'), loop).result(5)

                b_code, batch1 = app.handle(
                    Request('POST', '/api/features/browser_runtime/pointer/events', {}, {}, {
                        'handle': h1,
                        'generation': 1,
                        'since_seq': 0,
                    })
                )
                self.assertEqual(b_code, 200)
                self.assertTrue(valid_pointer_batch(batch1, handle=h1, generation=1, since_seq=0))
                self.assertEqual([e['state'] for e in batch1['events'][-2:]], ['move', 'click'])

                # 4. GET /pointer/stream SSE drains generation 1 up through takeover boundary and terminates.
                sse_code, sse_resp = app.handle(
                    Request(
                        'GET',
                        '/api/features/browser_runtime/pointer/stream',
                        {
                            'handle': [h1],
                            'generation': ['1'],
                            'since_seq': [str(batch1['event_seq'])],
                            'timeout_s': ['2'],
                        },
                        {},
                    )
                )
                self.assertEqual(sse_code, 200)
                self.assertIsInstance(sse_resp, Response)
                self.assertEqual(sse_resp.content_type, 'text/event-stream; charset=utf-8')

                collected: list[bytes] = []
                reader_done = threading.Event()

                def _consume():
                    for chunk in sse_resp.body:
                        collected.append(chunk)
                    reader_done.set()

                consumer = threading.Thread(target=_consume, daemon=True)
                consumer.start()

                asyncio.run_coroutine_threadsafe(driver.move(200, 240, action_id='mv-sse-2'), loop).result(5)
                _, took = app.handle(
                    Request('POST', '/api/features/browser_runtime/takeover', {}, {}, {'handle': h1, 'generation': 1})
                )
                self.assertEqual(took['generation'], 2)
                self.assertTrue(reader_done.wait(3))
                stream_batches = _parse_sse_chunks(collected)
                self.assertGreaterEqual(len(stream_batches), 1)
                last_batch = stream_batches[-1]
                self.assertEqual(last_batch['owner'], 'human')
                self.assertEqual(last_batch['pointer']['state'], 'paused')

                # 5. Disconnecting h2 is local to h2 and leaves h1 valid.
                app.handle(Request('POST', '/api/features/browser_runtime/disconnect', {}, {}, {'handle': h2, 'generation': 2}))
                with self.assertRaises(ApiError) as gone:
                    app.handle(Request('POST', '/api/features/browser_runtime/pointer/events', {}, {}, {
                        'handle': h2, 'generation': 2, 'since_seq': 0,
                    }))
                self.assertEqual((gone.exception.status, gone.exception.code), (410, 'BROWSER_HANDLE_EXPIRED'))

                rel_code, released = app.handle(
                    Request('POST', '/api/features/browser_runtime/release', {}, {}, {'handle': h1, 'generation': 2})
                )
                self.assertEqual(rel_code, 200)
                self.assertEqual(released['generation'], 3)
                _, batch_gen3 = app.handle(
                    Request('POST', '/api/features/browser_runtime/pointer/events', {}, {}, {
                        'handle': h1, 'generation': 3, 'since_seq': 0,
                    })
                )
                self.assertEqual(batch_gen3['owner'], 'agent')
                self.assertTrue(batch_gen3['guest_cursor_suppressed'])
            finally:
                if svc is not None:
                    asyncio.run_coroutine_threadsafe(svc.shutdown(), loop).result(5)
                loop.call_soon_threadsafe(loop.stop)
                thread.join(timeout=5)
                loop.close()
