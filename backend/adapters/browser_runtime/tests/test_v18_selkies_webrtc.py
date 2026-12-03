"""End-to-end contract tests for host-terminated Selkies WebRTC streaming, DataChannel input, and takeover."""
from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.selkies_webrtc import DATACHANNEL_LABEL, webrtc_available
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver
from server.app import App, Request
from server.features.browser_runtime.feature import register
from server.shared.transport import ApiError


def _vm_env(root: Path, *, session_id: str = 'sess-selkies-rtc') -> dict:
    ws = root / 'workspace'
    ho = root / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': 'env:vm:lima-selkies-rtc',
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


class SelkiesWebRTCTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.sid = 'sess-selkies-rtc'
        self.env = _vm_env(self.root, session_id=self.sid)
        self.backend = InMemoryWPEBackend(viewport={'width': 320, 'height': 180})
        self.driver = WPENativeDriver(
            environment=self.env,
            backend=self.backend,
            session_id=self.sid,
            viewport={'width': 320, 'height': 180},
        )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self.driver.start(), self.loop).result(5)
        ref = _make_ref(90)
        auth = AtomicSessionAuthority(
            ref, self.driver, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION
        )
        bound = BoundBrowserSession(
            self.driver, auth, ref, cb.validate_cb_operational_request, cb.validate_cb_result
        )
        self.svc = BrowserHostService(self.loop, lambda **_kw: True)
        asyncio.run_coroutine_threadsafe(
            self.svc.register(
                principal='p',
                profile='q',
                session_id=self.sid,
                reference=ref,
                bound=bound,
                authority=auth,
                viewport={'width': 320, 'height': 180},
                close_callback=self.driver.close,
                environment=self.env,
            ),
            self.loop,
        ).result(5)
        self.app = App(services={'browser_runtime': self.svc})
        self.app.auth_provider = lambda _r: {
            'authenticated': True,
            'principal': 'p',
            'profile': 'q',
            'allowed_sessions': [self.sid],
        }
        register(self.app)

    def tearDown(self) -> None:
        try:
            asyncio.run_coroutine_threadsafe(self.svc.shutdown(), self.loop).result(5)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=5)
            self.loop.close()
            self._td.cleanup()

    def _post(self, suffix: str, body: dict):
        return self.app.handle(Request('POST', '/api/features/browser_runtime/' + suffix, {}, {}, body))

    def test_http_extended_pointer_inputs_require_takeover_and_enforce_bounds(self) -> None:
        _, opened = self._post('open', {'session_id': self.sid})
        h, g = opened['handle'], opened['generation']

        # Agent owns control -> human pointer move/drag denied
        with self.assertRaises(ApiError) as err:
            self._post('input', {'handle': h, 'generation': g, 'kind': 'move', 'x': 40, 'y': 30})
        self.assertEqual(err.exception.status, 403)

        # Takeover -> gen 2
        _, taken = self._post('takeover', {'handle': h, 'generation': g})
        self.assertEqual((taken['control'], taken['generation']), ('self', 2))

        for payload in (
            {'handle': h, 'generation': 2, 'kind': 'move', 'x': 40, 'y': 30},
            {'handle': h, 'generation': 2, 'kind': 'mouse_down', 'x': 40, 'y': 30, 'button': 'left'},
            {'handle': h, 'generation': 2, 'kind': 'mouse_up', 'x': 90, 'y': 70, 'button': 'left'},
            {'handle': h, 'generation': 2, 'kind': 'drag', 'x1': 10, 'y1': 20, 'x2': 120, 'y2': 90},
        ):
            code, res = self._post('input', payload)
            self.assertEqual(code, 200)
            self.assertEqual(res['generation'], 2)

        called_ops = [op for op, _ in self.backend.calls]
        for expected in ('move', 'mouse_down', 'mouse_up', 'drag'):
            self.assertIn(expected, called_ops)

        # Out-of-viewport coordinate rejected
        with self.assertRaises(ApiError) as oob:
            self._post('input', {'handle': h, 'generation': 2, 'kind': 'move', 'x': 500, 'y': 10})
        self.assertEqual(oob.exception.status, 400)

    @unittest.skipUnless(webrtc_available(), 'aiortc+av required for live WebRTC loopback test')
    def test_real_selkies_webrtc_video_stream_hotswitch_takeover_datachannel_and_privacy_slate(self) -> None:
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

        _, opened = self._post('open', {'session_id': self.sid})
        h, g = opened['handle'], opened['generation']

        code, st = self._post('stream/status', {'handle': h, 'generation': g})
        self.assertEqual(code, 200)
        self.assertTrue(st['webrtc_available'])
        self.assertEqual(st['transport'], 'selkies-webrtc')
        self.assertEqual(st['pipeline_kind'], 'wpe_capture_aiortc_webrtc')
        self.assertFalse(st['is_native_gstreamer_selkies'])
        self.assertEqual(st['capture_interval_ms'], 180)
        self.assertEqual(st['viewport_kind'], 'wpe_browser_viewport')
        self.assertFalse(st['full_desktop_available'])

        async def _drive_webrtc():
            pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
            pc.addTransceiver('video', direction='recvonly')
            dc = pc.createDataChannel(DATACHANNEL_LABEL, ordered=True)
            decoded_frames = []
            telemetry_msgs = []
            input_acks = []
            dc_open = asyncio.Event()

            @dc.on('open')
            def _on_open():
                dc_open.set()

            @dc.on('message')
            def _on_msg(raw):
                msg = json.loads(raw)
                if msg.get('type') == 'telemetry':
                    telemetry_msgs.append(msg)
                elif msg.get('type') == 'input_ack':
                    input_acks.append(msg)

            @pc.on('track')
            def _on_track(track):
                async def _drain():
                    try:
                        while len(decoded_frames) < 40:
                            frame = await track.recv()
                            decoded_frames.append((frame.width, frame.height, frame.pts))
                    except Exception:
                        return
                asyncio.create_task(_drain())

            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)
            _, ans = await asyncio.to_thread(
                self._post,
                'stream/offer',
                {'handle': h, 'generation': g, 'type': 'offer', 'sdp': pc.localDescription.sdp, 'mode': 'normal'},
            )
            self.assertEqual(ans['version'], 'selkies-webrtc/1')
            self.assertEqual(ans['transport'], 'selkies-webrtc')
            self.assertEqual(ans['pipeline_kind'], 'wpe_capture_aiortc_webrtc')
            self.assertFalse(ans['is_native_gstreamer_selkies'])
            self.assertEqual(ans['capture_interval_ms'], 180)
            self.assertEqual(ans['viewport_kind'], 'wpe_browser_viewport')
            self.assertFalse(ans['gpu_accel'])
            peer_id = ans['peer_id']
            stream_id = ans['stream_id']

            await pc.setRemoteDescription(RTCSessionDescription(sdp=ans['sdp'], type=ans['type']))
            await asyncio.wait_for(dc_open.wait(), timeout=5.0)

            # Wait for >= 6 continuous WebRTC decoded frames (zero POST /frame calls!)
            for _ in range(80):
                if len(decoded_frames) >= 6:
                    break
                await asyncio.sleep(0.05)
            self.assertGreaterEqual(len(decoded_frames), 6)
            self.assertEqual(decoded_frames[0][:2], (320, 180))

            # 1. DataChannel input denied while agent controls (gen 1)
            dc.send(json.dumps({'type': 'input', 'seq': 1, 'generation': 1, 'kind': 'click', 'x': 50, 'y': 50}))
            for _ in range(40):
                if any(a.get('seq') == 1 for a in input_acks):
                    break
                await asyncio.sleep(0.05)
            ack1 = next(a for a in input_acks if a.get('seq') == 1)
            self.assertFalse(ack1['ok'])
            self.assertEqual(ack1['code'], 'BROWSER_DENIED')

            # 2. Hot-switch Normal -> Performance -> Normal preserving peer_id & stream_id
            _, sw_perf = await asyncio.to_thread(
                self._post, 'stream/mode', {'handle': h, 'generation': 1, 'mode': 'performance'}
            )
            self.assertEqual(sw_perf['mode'], 'performance')
            self.assertEqual(sw_perf['target_fps'], 60)
            self.assertEqual(sw_perf['stream_id'], stream_id)
            self.assertEqual(sw_perf['peer_id'], peer_id)
            self.assertTrue(sw_perf['session_preserved'])
            kf_after_perf = sw_perf['keyframe_seq']

            # 3. Human takeover (gen 1 -> 2) keeps WebRTC peer alive and streaming!
            _, taken = await asyncio.to_thread(self._post, 'takeover', {'handle': h, 'generation': 1})
            self.assertEqual((taken['control'], taken['generation']), ('self', 2))
            self.assertIn(pc.iceConnectionState, ('connected', 'completed'))
            frames_before_dc = len(decoded_frames)

            # Stale gen=1 rejected over DataChannel
            dc.send(json.dumps({'type': 'input', 'seq': 2, 'generation': 1, 'kind': 'click', 'x': 50, 'y': 50}))
            # Current gen=2 click, drag, scroll, type_text accepted over DataChannel!
            dc.send(json.dumps({'type': 'input', 'seq': 3, 'generation': 2, 'kind': 'click', 'x': 60, 'y': 40}))
            dc.send(json.dumps({'type': 'input', 'seq': 4, 'generation': 2, 'kind': 'drag', 'x1': 20, 'y1': 20, 'x2': 100, 'y2': 80}))
            dc.send(json.dumps({'type': 'input', 'seq': 5, 'generation': 2, 'kind': 'scroll', 'dx': 0, 'dy': 120}))
            dc.send(json.dumps({'type': 'input', 'seq': 6, 'generation': 2, 'kind': 'type_text', 'text': 'SelkiesLive'}))

            for _ in range(80):
                if len(input_acks) >= 6 and len(decoded_frames) > frames_before_dc + 2:
                    break
                await asyncio.sleep(0.05)

            acks_by_seq = {a['seq']: a for a in input_acks}
            self.assertEqual(acks_by_seq[2]['code'], 'BROWSER_STALE')
            for s in (3, 4, 5, 6):
                self.assertTrue(acks_by_seq[s]['ok'], f'seq {s} failed: {acks_by_seq[s]}')
            self.assertGreater(len(decoded_frames), frames_before_dc + 2)

            # Request fresh telemetry after DC inputs changed visual frames and verify honest metrics
            dc.send(json.dumps({'type': 'keyframe', 'generation': 2}))
            for _ in range(40):
                if any(
                    m.get('unique_visual_frames', 0) >= 2
                    and m.get('last_input_to_visual_change_ms') is not None
                    for m in telemetry_msgs
                ):
                    break
                await asyncio.sleep(0.05)

            latest_after_dc = telemetry_msgs[-1]
            self.assertEqual(latest_after_dc['transport'], 'selkies-webrtc')
            self.assertEqual(latest_after_dc['pipeline_kind'], 'wpe_capture_aiortc_webrtc')
            self.assertFalse(latest_after_dc['is_native_gstreamer_selkies'])
            self.assertEqual(latest_after_dc['capture_interval_ms'], 55)
            self.assertGreaterEqual(latest_after_dc['total_frames_emitted'], 6)
            self.assertGreaterEqual(latest_after_dc['unique_visual_frames'], 2)
            self.assertGreaterEqual(latest_after_dc['duplicate_frames'], 0)
            self.assertGreaterEqual(latest_after_dc['duplicate_frame_ratio'], 0.0)
            self.assertLessEqual(latest_after_dc['duplicate_frame_ratio'], 1.0)
            self.assertGreater(latest_after_dc['effective_visual_update_fps'], 0.0)
            self.assertIsNotNone(latest_after_dc['last_input_to_visual_change_ms'])
            self.assertGreaterEqual(latest_after_dc['last_input_to_visual_change_ms'], 0.0)
            self.assertEqual(latest_after_dc['privacy_frame_leak_count'], 0)

            # 4. Privacy boundary: sensitive login handoff sets privacy_redacted without leaking screenshots
            handoff_rec = self.svc.handoffs.request_handoff(
                session_id=self.sid, reason='login', target_url='https://example.org/login'
            )
            self.assertTrue(self.svc.handoffs.is_screenshot_blocked(self.sid))
            pump = self.svc.webrtc._pumps[( 'p', 'q', self.sid )]
            for _ in range(40):
                if pump.privacy_redacted and any(
                    m.get('privacy_redacted') is True and m.get('privacy_slate_frames', 0) >= 1
                    for m in telemetry_msgs
                ):
                    break
                await asyncio.sleep(0.05)
            self.assertTrue(pump.privacy_redacted)
            dc.send(json.dumps({'type': 'keyframe', 'generation': 2}))
            await asyncio.sleep(0.1)
            priv_telem = telemetry_msgs[-1]
            self.assertTrue(priv_telem['privacy_redacted'])
            self.assertGreaterEqual(priv_telem['privacy_slate_frames'], 1)
            self.assertEqual(priv_telem['privacy_frame_leak_count'], 0)

            # Resume handoff and confirm HTTP input also records last_input_to_visual_change_ms
            self.svc.handoffs.resume_after_user_auth(handoff_rec['handoff_id'], user_confirmed=True)
            self.assertFalse(self.svc.handoffs.is_screenshot_blocked(self.sid))
            prev_unique = priv_telem['unique_visual_frames']
            await asyncio.to_thread(
                self._post, 'input', {'handle': h, 'generation': 2, 'kind': 'click', 'x': 80, 'y': 60}
            )
            for _ in range(40):
                if not pump.privacy_redacted and any(
                    m.get('unique_visual_frames', 0) > prev_unique
                    for m in telemetry_msgs
                ):
                    break
                await asyncio.sleep(0.05)
            self.assertFalse(pump.privacy_redacted)
            after_http = telemetry_msgs[-1]
            self.assertGreater(after_http['unique_visual_frames'], prev_unique)
            self.assertIsNotNone(after_http['last_input_to_visual_change_ms'])
            self.assertEqual(after_http['privacy_frame_leak_count'], 0)

            # 5. Release control (gen 2 -> 3) keeps peer alive, switches back to normal mode
            _, released = await asyncio.to_thread(self._post, 'release', {'handle': h, 'generation': 2})
            self.assertEqual((released['control'], released['generation']), ('agent', 3))
            _, sw_norm = await asyncio.to_thread(
                self._post, 'stream/mode', {'handle': h, 'generation': 3, 'mode': 'normal'}
            )
            self.assertEqual(sw_norm['mode'], 'normal')
            self.assertGreater(sw_norm['keyframe_seq'], kf_after_perf)
            _, st_norm = await asyncio.to_thread(
                self._post, 'stream/status', {'handle': h, 'generation': 3}
            )
            self.assertEqual(st_norm['capture_interval_ms'], 180)
            self.assertEqual(st_norm['pipeline_kind'], 'wpe_capture_aiortc_webrtc')
            self.assertFalse(st_norm['is_native_gstreamer_selkies'])
            self.assertEqual(st_norm['privacy_frame_leak_count'], 0)
            self.assertGreaterEqual(st_norm['unique_visual_frames'], 2)

            # 6. Explicit close reaps server peer cleanly
            _, closed = await asyncio.to_thread(self._post, 'stream/close', {'handle': h, 'peer_id': peer_id})
            self.assertTrue(closed['closed'])
            self.assertIsNone(self.svc.webrtc.active_peer_for_handle(h))
            await pc.close()

        asyncio.run(_drive_webrtc())

    @unittest.skipUnless(webrtc_available(), 'aiortc+av required for live WebRTC loopback test')
    def test_static_scene_honestly_reports_duplicate_frame_ratio_and_single_unique_visual_frame(self) -> None:
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

        _, opened = self._post('open', {'session_id': self.sid})
        h, g = opened['handle'], opened['generation']

        async def _check_static():
            pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
            pc.addTransceiver('video', direction='recvonly')
            dc = pc.createDataChannel(DATACHANNEL_LABEL, ordered=True)
            telemetry_msgs = []
            dc_open = asyncio.Event()
            decoded = []

            @dc.on('open')
            def _on_open():
                dc_open.set()

            @dc.on('message')
            def _on_msg(raw):
                msg = json.loads(raw)
                if msg.get('type') == 'telemetry':
                    telemetry_msgs.append(msg)

            @pc.on('track')
            def _on_track(track):
                async def _drain():
                    try:
                        while len(decoded) < 30:
                            decoded.append(await track.recv())
                    except Exception:
                        return
                asyncio.create_task(_drain())

            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)
            _, ans = await asyncio.to_thread(
                self._post,
                'stream/offer',
                {'handle': h, 'generation': g, 'type': 'offer', 'sdp': pc.localDescription.sdp, 'mode': 'normal'},
            )
            await pc.setRemoteDescription(RTCSessionDescription(sdp=ans['sdp'], type=ans['type']))
            await asyncio.wait_for(dc_open.wait(), timeout=5.0)

            for _ in range(40):
                if len(decoded) >= 10:
                    break
                await asyncio.sleep(0.05)

            dc.send(json.dumps({'type': 'keyframe', 'generation': g}))
            await asyncio.sleep(0.15)
            static_msg = telemetry_msgs[-1]
            self.assertEqual(static_msg['pipeline_kind'], 'wpe_capture_aiortc_webrtc')
            self.assertFalse(static_msg['is_native_gstreamer_selkies'])
            self.assertEqual(static_msg['capture_interval_ms'], 180)
            self.assertEqual(static_msg['unique_visual_frames'], 1)
            self.assertGreaterEqual(static_msg['duplicate_frames'], 5)
            self.assertGreater(static_msg['duplicate_frame_ratio'], 0.5)
            self.assertIsNone(static_msg['last_input_to_visual_change_ms'])
            self.assertEqual(static_msg['privacy_frame_leak_count'], 0)

            await asyncio.to_thread(self._post, 'stream/close', {'handle': h, 'peer_id': ans['peer_id']})
            await pc.close()

        asyncio.run(_check_static())


if __name__ == '__main__':
    unittest.main()
