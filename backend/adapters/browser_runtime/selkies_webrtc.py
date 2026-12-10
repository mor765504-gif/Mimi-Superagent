"""Host-terminated loopback Selkies WebRTC media broker and DataChannel input bridge.

Runs natively on `BrowserHostService.loop` (127.0.0.1 host ICE candidates) so macOS
WKWebView and browser clients receive true continuous VP8/H.264 WebRTC video streams
from Lima-hosted WPE WebKit without opening any Lima guest ports or routing through
host TUN proxies.

Strict security invariants:
- Every peer is bound to an authenticated, lease-fenced BrowserHostService handle.
- Video capture respects `handoffs.is_screenshot_blocked(session_id)` by substituting
  a privacy-redacted slate during sensitive login/MFA/payment gates (while staying
  live during user-initiated `manual` takeover where `screenshot_blocked=False`).
- Every RTCDataChannel input command passes through `BrowserHostService._call('input', ...)`
  on the owner loop so C-B generation fencing, `control_owner == row['actor']`,
  viewport bounds, and authorizer checks are never bypassed.
- Peers stay alive across takeover/release generation transitions (zero blank flash)
  and are reaped automatically on handle disconnect, lease expiry, unregister,
  reconcile, and service shutdown.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import fractions
import hashlib
import io
import json
import math
import re
import secrets
import threading
import time
from typing import Any

try:
    import av
    import numpy as np
    from PIL import Image
    from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
    from aiortc.mediastreams import MediaStreamError
    from aiortc.sdp import candidate_from_sdp
    _WEBRTC_IMPORT_OK = True
except Exception:  # pragma: no cover - optional runtime dependency fallback
    av = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    RTCConfiguration = None  # type: ignore[assignment]
    RTCPeerConnection = None  # type: ignore[assignment]
    RTCSessionDescription = None  # type: ignore[assignment]
    VideoStreamTrack = object  # type: ignore[assignment,misc]
    MediaStreamError = RuntimeError  # type: ignore[assignment,misc]
    candidate_from_sdp = None  # type: ignore[assignment]
    _WEBRTC_IMPORT_OK = False

WEBRTC_PROTOCOL_VERSION = 'selkies-webrtc/1'
DATACHANNEL_LABEL = 'selkies-control'
PIPELINE_KIND = 'wpe_capture_aiortc_webrtc'
IS_NATIVE_GSTREAMER_SELKIES = False
NORMAL_CAPTURE_INTERVAL_MS = 180
PERFORMANCE_CAPTURE_INTERVAL_MS = 55
VIDEO_CLOCK_RATE = 90000
VIDEO_TIME_BASE = fractions.Fraction(1, VIDEO_CLOCK_RATE)
_MAX_PEERS_PER_HANDLE = 4
_MAX_TOTAL_PEERS = 64
_VALID_INPUT_KINDS = frozenset({'click', 'move', 'mouse_down', 'mouse_up', 'drag', 'scroll', 'key', 'type_text'})
_VALID_MODES = frozenset({'normal', 'performance'})
_CODEC_RE = re.compile(r'a=rtpmap:\d+\s+(VP8|VP9|H264|AV1)/90000', re.IGNORECASE)


def webrtc_available() -> bool:
    """Return True iff real WebRTC (aiortc + PyAV + Pillow + NumPy) is importable."""
    return bool(_WEBRTC_IMPORT_OK)


def _capture_interval_ms_for_mode(mode: str | None) -> int:
    return PERFORMANCE_CAPTURE_INTERVAL_MS if mode == 'performance' else NORMAL_CAPTURE_INTERVAL_MS


def _fast_rgb_digest(rgb) -> str:
    """Compute a fast 128-bit BLAKE2b visual digest over an RGB uint8 ndarray."""
    arr = np.ascontiguousarray(rgb)
    return hashlib.blake2b(memoryview(arr), digest_size=16).hexdigest()


def _even_size(width: int, height: int) -> tuple[int, int]:
    w = max(2, int(width))
    h = max(2, int(height))
    return w + (w % 2), h + (h % 2)


def _make_slate_rgb(width: int, height: int, color: tuple[int, int, int] = (20, 22, 28)):
    """Create a deterministic RGB uint8 array for initial/privacy-redacted frames."""
    w, h = _even_size(width, height)
    arr = np.empty((h, w, 3), dtype=np.uint8)
    arr[:, :, 0] = color[0]
    arr[:, :, 1] = color[1]
    arr[:, :, 2] = color[2]
    return arr


def _decode_png_to_rgb(png_bytes: bytes, target_width: int, target_height: int):
    """Decode PNG bytes into an even-dimension RGB uint8 ndarray off the event loop."""
    w, h = _even_size(target_width, target_height)
    with Image.open(io.BytesIO(png_bytes)) as img:
        rgb = img.convert('RGB')
        if rgb.size != (w, h):
            rgb = rgb.resize((w, h), Image.Resampling.BILINEAR)
        return np.asarray(rgb, dtype=np.uint8)


def _extract_negotiated_codec(sdp: str) -> str:
    """Inspect the answered video SDP section for the negotiated codec name."""
    in_video = False
    for line in (sdp or '').splitlines():
        if line.startswith('m='):
            in_video = line.startswith('m=video ')
            continue
        if in_video:
            match = _CODEC_RE.match(line.strip())
            if match:
                return match.group(1).upper()
    return 'VP8'


def _ice_candidate_from_payload(payload: dict[str, Any]):
    """Parse a browser RTCIceCandidateInit dict into an aiortc RTCIceCandidate."""
    cand_str = payload.get('candidate')
    if not isinstance(cand_str, str) or not cand_str.strip():
        return None
    raw = cand_str.strip()
    if raw.startswith('candidate:'):
        raw = raw[len('candidate:'):]
    candidate = candidate_from_sdp(raw)
    if 'sdpMid' in payload and payload['sdpMid'] is not None:
        candidate.sdpMid = str(payload['sdpMid'])
    if 'sdpMLineIndex' in payload and payload['sdpMLineIndex'] is not None:
        candidate.sdpMLineIndex = int(payload['sdpMLineIndex'])
    return candidate


class _SessionCapturePump:
    """Shared background frame capture pump for one bound browser session.

    Paces WPE screenshots with input-priority backoff so interactive clicks,
    typing, and scrolls never block behind continuous video capture.
    """

    def __init__(self, service: Any, binding: dict[str, Any]) -> None:
        self._service = service
        self._binding = binding
        self._sid = binding['scope'][2]
        vp = binding['viewport']
        self.width, self.height = _even_size(vp['width'], vp['height'])
        self._rgb = _make_slate_rgb(self.width, self.height, (24, 26, 34))
        self._privacy_slate = _make_slate_rgb(self.width, self.height, (16, 16, 20))
        self.privacy_slate_digest: str = _fast_rgb_digest(self._privacy_slate)
        self.privacy_redacted = False
        self.capture_seq = 0
        self.last_frame_sha256: str | None = None
        self.last_capture_monotonic = 0.0
        self._dc_pending_input_ts: float | None = None
        self.pending_input_dispatch_ts: float | None = None
        self.pending_input_dispatch_seq: int = 0
        self.dirty_event = asyncio.Event()
        self.dirty_event.set()
        self._refs = 0
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    def retain(self) -> None:
        self._refs += 1
        if self._task is None or self._task.done():
            self._closed = False
            self._task = self._service.loop.create_task(self._run())

    def release(self) -> None:
        self._refs = max(0, self._refs - 1)
        if self._refs == 0:
            self.stop()

    def stop(self) -> None:
        self._closed = True
        self.dirty_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    def mark_dirty(self) -> None:
        if not self._closed:
            self.dirty_event.set()

    def begin_dc_input(self, dispatched_at: float) -> None:
        self._dc_pending_input_ts = float(dispatched_at)

    def cancel_dc_input(self, dispatched_at: float) -> None:
        if self._dc_pending_input_ts == dispatched_at:
            self._dc_pending_input_ts = None

    def record_input_dispatch(self, dispatched_at: float | None = None) -> None:
        if dispatched_at is not None:
            effective_ts = float(dispatched_at)
        elif self._dc_pending_input_ts is not None:
            effective_ts = self._dc_pending_input_ts
        else:
            effective_ts = time.monotonic()
        self._dc_pending_input_ts = None
        self.pending_input_dispatch_ts = effective_ts
        self.pending_input_dispatch_seq += 1
        self.mark_dirty()

    def is_privacy_blocked(self) -> bool:
        return bool(
            self._service._closed
            or self._binding.get('closing')
            or self._service._unknown(self._binding)
            or self._service.handoffs.is_screenshot_blocked(self._sid)
        )

    def current_frame(self):
        """Return `(rgb_ndarray, is_privacy_slate, is_real_capture)` enforcing synchronous privacy gating."""
        if self.is_privacy_blocked():
            self.privacy_redacted = True
            return self._privacy_slate, True, False
        if self.privacy_redacted:
            return self._privacy_slate, True, False
        return self._rgb, False, self.capture_seq > 0

    def current_rgb(self):
        rgb, _, _ = self.current_frame()
        return rgb

    def _capture_interval_ms(self) -> int:
        stream = self._service.streams.get_stream(self._sid)
        mode = stream.get('mode') if isinstance(stream, dict) else 'normal'
        return _capture_interval_ms_for_mode(mode)

    def _capture_interval_s(self) -> float:
        return self._capture_interval_ms() / 1000.0

    async def _run(self) -> None:
        try:
            while not self._closed and self._refs > 0:
                if self._service._closed or self._binding.get('closing') or self._service._unknown(self._binding):
                    self.privacy_redacted = True
                    await asyncio.sleep(0.25)
                    continue

                # Privacy boundary: sensitive login/MFA/payment gates block capture,
                # whereas user-initiated manual takeover allows live video.
                if self._service.handoffs.is_screenshot_blocked(self._sid):
                    self.privacy_redacted = True
                    await asyncio.sleep(0.2)
                    continue

                # Yield immediately if an input/navigate/takeover RPC holds the binding lock.
                if self._binding['lock'].locked():
                    await asyncio.sleep(0.025)
                    continue

                png_bytes = None
                try:
                    async with self._binding['lock']:
                        if (self._closed or self._service._closed or self._binding.get('closing')
                                or self._service._unknown(self._binding)):
                            break
                        if self._service.handoffs.is_screenshot_blocked(self._sid):
                            self.privacy_redacted = True
                            continue
                        engine = self._binding['bound'].engine
                        if hasattr(engine, 'is_ready') and not engine.is_ready():
                            continue
                        raw = await engine.screenshot()
                        if isinstance(raw, (bytes, bytearray)) and raw[:8] == b'\x89PNG\r\n\x1a\n':
                            png_bytes = bytes(raw)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await asyncio.sleep(0.2)
                    continue

                if png_bytes is not None:
                    sha = hashlib.sha256(png_bytes).hexdigest()
                    if sha != self.last_frame_sha256 or self.capture_seq == 0:
                        try:
                            rgb = await asyncio.to_thread(
                                _decode_png_to_rgb, png_bytes, self.width, self.height
                            )
                            if self.is_privacy_blocked():
                                self.privacy_redacted = True
                                continue
                            self._rgb = rgb
                            self.last_frame_sha256 = sha
                            self.capture_seq += 1
                            self.last_capture_monotonic = time.monotonic()
                            self.privacy_redacted = False
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            pass
                    else:
                        if self.is_privacy_blocked():
                            self.privacy_redacted = True
                            continue
                        self.privacy_redacted = False
                    try:
                        if not self.is_privacy_blocked() and self._service.streams.get_stream(self._sid) is not None:
                            self._service.streams.record_frame(self._sid, png_bytes)
                    except Exception:
                        pass

                interval = self._capture_interval_s()
                self.dirty_event.clear()
                try:
                    await asyncio.wait_for(self.dirty_event.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            return


class SelkiesWPEVideoTrack(VideoStreamTrack):  # type: ignore[misc]
    """Continuous WebRTC MediaStreamTrack paced for Normal (15fps) / Performance (30fps)."""

    kind = 'video'

    def __init__(self, pump: _SessionCapturePump, mode_getter, on_telemetry_trigger=None) -> None:
        super().__init__()
        self._pump = pump
        self._mode_getter = mode_getter
        self._on_telemetry_trigger = on_telemetry_trigger
        self._start: float | None = None
        self._first_emit_monotonic: float | None = None
        self._pts: int = 0
        self.total_frames_emitted: int = 0
        self.unique_visual_frames: int = 0
        self.duplicate_frames: int = 0
        self.privacy_slate_frames: int = 0
        self.privacy_frame_leak_count: int = 0
        self.last_input_to_visual_change_ms: float | None = None
        self._last_rgb_ref: Any = None
        self._last_rgb_digest: str | None = None
        self._last_emitted_digest: str | None = None
        self._last_real_visual_digest: str | None = None
        self._last_privacy_state: bool = False
        self._observed_input_seq: int = 0
        self._last_telemetry_push_monotonic: float = 0.0
        self._stopped = False

    @property
    def frames_emitted(self) -> int:
        return self.total_frames_emitted

    @property
    def duplicate_frame_ratio(self) -> float:
        if self.total_frames_emitted <= 0:
            return 0.0
        return round(self.duplicate_frames / float(self.total_frames_emitted), 4)

    @property
    def effective_visual_update_fps(self) -> float:
        if self.total_frames_emitted <= 0 or self._first_emit_monotonic is None:
            return 0.0
        elapsed = max(time.monotonic() - self._first_emit_monotonic, 1.0 / float(max(1, self._paced_fps())))
        return round(self.unique_visual_frames / elapsed, 3)

    def _frame_digest(self, rgb) -> str:
        if rgb is self._last_rgb_ref and self._last_rgb_digest is not None:
            return self._last_rgb_digest
        digest = _fast_rgb_digest(rgb)
        self._last_rgb_ref = rgb
        self._last_rgb_digest = digest
        return digest

    def _paced_fps(self) -> int:
        return 30 if self._mode_getter() == 'performance' else 15

    def stop(self) -> None:
        self._stopped = True
        if hasattr(super(), 'stop'):
            super().stop()

    async def recv(self):
        if self._stopped or getattr(self, 'readyState', 'live') != 'live':
            raise MediaStreamError('Selkies video track ended')
        fps = self._paced_fps()
        step = max(1, VIDEO_CLOCK_RATE // fps)
        if self._start is None:
            self._start = time.monotonic()
            self._pts = 0
        else:
            self._pts += step
            target_time = self._start + (self._pts / float(VIDEO_CLOCK_RATE))
            delay = target_time - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)

        now = time.monotonic()
        if self._first_emit_monotonic is None:
            self._first_emit_monotonic = now

        blocked_now = self._pump.is_privacy_blocked()
        rgb, is_privacy_slate, is_real_capture = self._pump.current_frame()
        digest = self._frame_digest(rgb)
        visual_changed = False
        privacy_active = bool(blocked_now or is_privacy_slate)
        privacy_changed = privacy_active != self._last_privacy_state
        self._last_privacy_state = privacy_active

        if privacy_active:
            self.privacy_slate_frames += 1
            if blocked_now and digest != self._pump.privacy_slate_digest:
                self.privacy_frame_leak_count += 1
            if self._last_emitted_digest == digest:
                self.duplicate_frames += 1
        elif is_real_capture:
            if digest != self._last_real_visual_digest:
                self.unique_visual_frames += 1
                self._last_real_visual_digest = digest
                visual_changed = True
                in_seq = self._pump.pending_input_dispatch_seq
                in_ts = self._pump.pending_input_dispatch_ts
                if in_seq > self._observed_input_seq and in_ts is not None and self._pump.last_capture_monotonic >= in_ts:
                    self.last_input_to_visual_change_ms = round(max(0.0, (now - in_ts) * 1000.0), 2)
                    self._observed_input_seq = in_seq
            else:
                self.duplicate_frames += 1
        else:
            if self._last_emitted_digest == digest:
                self.duplicate_frames += 1

        self._last_emitted_digest = digest
        frame = av.VideoFrame.from_ndarray(rgb, format='rgb24')
        frame.pts = self._pts
        frame.time_base = VIDEO_TIME_BASE
        self.total_frames_emitted += 1

        if self._on_telemetry_trigger is not None and (
            visual_changed
            or privacy_changed
            or (now - self._last_telemetry_push_monotonic) >= 0.4
        ):
            self._last_telemetry_push_monotonic = now
            try:
                self._on_telemetry_trigger()
            except Exception:
                pass
        return frame


class SelkiesWebRTCBroker:
    """Manages authenticated loopback WebRTC peers on `BrowserHostService.loop`."""

    def __init__(self, service: Any) -> None:
        self._service = service
        self._peers: dict[str, dict[str, Any]] = {}  # peer_id -> peer record
        self._pumps: dict[tuple[str, str, str], _SessionCapturePump] = {}

    def _get_or_create_pump(self, binding: dict[str, Any]) -> _SessionCapturePump:
        scope = binding['scope']
        pump = self._pumps.get(scope)
        if pump is None or pump._binding is not binding:
            if pump is not None:
                pump.stop()
            pump = _SessionCapturePump(self._service, binding)
            self._pumps[scope] = pump
        return pump

    def _ensure_stream_session(self, binding: dict[str, Any], current: dict[str, Any], *, mode: str | None = None) -> dict[str, Any]:
        sid = binding['scope'][2]
        ref = current['session']
        env = binding.get('environment')
        env_id = env.environment_id if env is not None else 'env:host:local'
        engine = binding['bound'].engine
        profile_dir = getattr(engine, 'profile_dir', None) or getattr(engine, 'user_data_dir', None) or ''
        input_owner = 'agent' if ref['control_owner'] == ref['identity'] else 'human'
        scene_gen = getattr(engine, 'scene_generation', ref['generation'])
        win_gen = getattr(engine, 'window_generation', ref['generation'])
        existing = self._service.streams.get_stream(sid)
        if existing is None:
            stream_mode = mode if mode in _VALID_MODES else 'normal'
            self._service.streams.open_stream(
                session_id=sid,
                environment_id=env_id,
                profile_dir=str(profile_dir),
                mode=stream_mode,
                input_owner=input_owner,
                scene_generation=scene_gen,
                window_generation=win_gen,
            )
        else:
            self._service.streams.sync_generation(
                sid,
                scene_generation=scene_gen,
                window_generation=win_gen,
                input_owner=input_owner,
            )
            if mode in _VALID_MODES and existing.get('mode') != mode:
                self._service.streams.switch_mode(sid, mode)
        return self._service.streams.get_stream(sid) or {}

    def _track_metrics_dict(self, track: SelkiesWPEVideoTrack | None) -> dict[str, Any]:
        if track is None:
            return {
                'total_frames_emitted': 0,
                'unique_visual_frames': 0,
                'duplicate_frames': 0,
                'duplicate_frame_ratio': 0.0,
                'effective_visual_update_fps': 0.0,
                'privacy_slate_frames': 0,
                'privacy_frame_leak_count': 0,
                'last_input_to_visual_change_ms': None,
            }
        return {
            'total_frames_emitted': track.total_frames_emitted,
            'unique_visual_frames': track.unique_visual_frames,
            'duplicate_frames': track.duplicate_frames,
            'duplicate_frame_ratio': track.duplicate_frame_ratio,
            'effective_visual_update_fps': track.effective_visual_update_fps,
            'privacy_slate_frames': track.privacy_slate_frames,
            'privacy_frame_leak_count': track.privacy_frame_leak_count,
            'last_input_to_visual_change_ms': track.last_input_to_visual_change_ms,
        }

    def _telemetry_payload(self, peer: dict[str, Any]) -> dict[str, Any]:
        binding = peer['binding']
        sid = binding['scope'][2]
        stream = self._service.streams.get_stream(sid) or {}
        mode = stream.get('mode', 'normal')
        track = peer['track']
        pump = peer['pump']
        metrics = self._track_metrics_dict(track)
        return {
            'type': 'telemetry',
            'version': WEBRTC_PROTOCOL_VERSION,
            'peer_id': peer['peer_id'],
            'stream_id': stream.get('stream_id'),
            'handle': peer['handle'],
            'generation': peer['generation'],
            'mode': mode,
            'codec': peer['codec'],
            'target_fps': stream.get('target_fps', 15),
            'input_owner': stream.get('input_owner', binding.get('pointer_owner', 'agent')),
            'scene_generation': stream.get('scene_generation', peer['generation']),
            'window_generation': stream.get('window_generation', peer['generation']),
            'keyframe_seq': stream.get('keyframe_seq', 1),
            'frame_seq': stream.get('frame_seq', 0),
            'encoded_frames': track.total_frames_emitted,
            'capture_seq': pump.capture_seq,
            'privacy_redacted': pump.privacy_redacted or pump.is_privacy_blocked(),
            'gpu_accel': False,
            'software_fallback': True,
            'transport': 'selkies-webrtc',
            'pipeline_kind': PIPELINE_KIND,
            'is_native_gstreamer_selkies': IS_NATIVE_GSTREAMER_SELKIES,
            'capture_interval_ms': _capture_interval_ms_for_mode(mode),
            'viewport_kind': 'wpe_browser_viewport',
            'full_desktop_available': False,
            **metrics,
        }

    def _send_dc_json(self, peer: dict[str, Any], payload: dict[str, Any]) -> None:
        channel = peer.get('channel')
        if channel is not None and getattr(channel, 'readyState', None) == 'open':
            try:
                channel.send(json.dumps(payload, separators=(',', ':')))
            except Exception:
                pass

    def notify_scene_dirty(
        self,
        binding: dict[str, Any],
        *,
        record_input: bool = True,
        input_dispatched_at: float | None = None,
    ) -> None:
        pump = self._pumps.get(binding['scope'])
        if pump is not None:
            if record_input:
                pump.record_input_dispatch(input_dispatched_at)
            else:
                pump.mark_dirty()

    def notify_control_changed(self, binding: dict[str, Any], ref: dict[str, Any]) -> None:
        """Keep all live WebRTC peers streaming across takeover/release generation bumps."""
        gen = int(ref['generation'])
        self.notify_scene_dirty(binding, record_input=False)
        for peer in list(self._peers.values()):
            if peer['binding'] is binding:
                peer['generation'] = gen
                self._send_dc_json(peer, self._telemetry_payload(peer))

    def notify_mode_changed(self, binding: dict[str, Any]) -> None:
        self.notify_scene_dirty(binding, record_input=False)
        for peer in list(self._peers.values()):
            if peer['binding'] is binding:
                self._send_dc_json(peer, self._telemetry_payload(peer))

    def active_peer_for_handle(self, handle: str) -> dict[str, Any] | None:
        for peer in self._peers.values():
            if peer['handle'] == handle and not peer['closed']:
                return peer
        return None

    async def status(self, row: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
        binding = row['binding']
        stream = self._ensure_stream_session(binding, current)
        peer = self.active_peer_for_handle(row['handle'])
        available = webrtc_available()
        mode = stream.get('mode', 'normal')
        metrics = self._track_metrics_dict(peer['track'] if peer else None)
        return {
            'protocol': stream.get('protocol', 'selkies/1'),
            'version': WEBRTC_PROTOCOL_VERSION,
            'transport': 'selkies-webrtc' if available else 'png-polling',
            'pipeline_kind': PIPELINE_KIND,
            'is_native_gstreamer_selkies': IS_NATIVE_GSTREAMER_SELKIES,
            'capture_interval_ms': _capture_interval_ms_for_mode(mode),
            'webrtc_available': available,
            'peer_connected': bool(peer and peer['pc'].iceConnectionState in ('connected', 'completed')),
            'peer_id': peer['peer_id'] if peer else None,
            'stream_id': stream.get('stream_id'),
            'handle': row['handle'],
            'generation': current['session']['generation'],
            'mode': mode,
            'codec': peer['codec'] if peer else ('VP8' if available else stream.get('codec', 'png-delta')),
            'target_fps': stream.get('target_fps', 15),
            'input_owner': stream.get('input_owner', 'agent'),
            'connected': bool(stream.get('connected', True)),
            'gpu_accel': False,
            'webcodecs_available': False,
            'software_fallback': True,
            'keyframe_seq': int(stream.get('keyframe_seq', 1)),
            'frame_seq': int(stream.get('frame_seq', 0)),
            'viewport': dict(binding['viewport']),
            'viewport_kind': 'wpe_browser_viewport',
            'full_desktop_available': False,
            **metrics,
        }

    async def create_answer(
        self,
        row: dict[str, Any],
        current: dict[str, Any],
        identity: dict[str, Any],
        *,
        sdp: str,
        offer_type: str = 'offer',
        mode: str | None = None,
    ) -> dict[str, Any]:
        if not webrtc_available():
            from .host import BrowserHostError
            raise BrowserHostError(503, 'SELKIES_WEBRTC_UNAVAILABLE')
        if offer_type != 'offer' or not isinstance(sdp, str) or not sdp.strip() or len(sdp) > 65536 or '\x00' in sdp:
            from .host import BrowserHostError
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST')
        if mode is not None and mode not in _VALID_MODES:
            from .host import BrowserHostError
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST')
        if len(self._peers) >= _MAX_TOTAL_PEERS:
            from .host import BrowserHostError
            raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')

        handle = row['handle']
        # Replace stale/excess peers for the same handle cleanly.
        existing_for_handle = [p for p in self._peers.values() if p['handle'] == handle]
        if len(existing_for_handle) >= _MAX_PEERS_PER_HANDLE:
            await self.close_peer(handle, existing_for_handle[0]['peer_id'])

        binding = row['binding']
        stream = self._ensure_stream_session(binding, current, mode=mode)
        sid = binding['scope'][2]
        pump = self._get_or_create_pump(binding)
        pump.retain()

        def get_mode() -> str:
            st = self._service.streams.get_stream(sid)
            return st.get('mode', 'normal') if isinstance(st, dict) else 'normal'

        peer_ref: dict[str, Any] = {}

        def _push_live_telemetry() -> None:
            if peer_ref and not peer_ref.get('closed'):
                self._send_dc_json(peer_ref, self._telemetry_payload(peer_ref))

        track = SelkiesWPEVideoTrack(pump, get_mode, on_telemetry_trigger=_push_live_telemetry)
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
        peer_id = 'peer_' + secrets.token_hex(8)
        peer: dict[str, Any] = {
            'peer_id': peer_id,
            'handle': handle,
            'generation': int(current['session']['generation']),
            'binding': binding,
            'identity': deepcopy(identity),
            'pc': pc,
            'track': track,
            'pump': pump,
            'channel': None,
            'codec': 'VP8',
            'closed': False,
        }
        peer_ref = peer
        self._peers[peer_id] = peer

        @pc.on('connectionstatechange')
        def _on_conn_state():
            state = pc.connectionState
            if state in ('failed', 'closed'):
                self._service.loop.create_task(self.close_peer(handle, peer_id))

        @pc.on('iceconnectionstatechange')
        def _on_ice_state():
            if pc.iceConnectionState in ('connected', 'completed'):
                self._send_dc_json(peer, self._telemetry_payload(peer))
            elif pc.iceConnectionState in ('failed', 'closed'):
                self._service.loop.create_task(self.close_peer(handle, peer_id))

        @pc.on('datachannel')
        def _on_datachannel(channel):
            if getattr(channel, 'label', '') != DATACHANNEL_LABEL:
                return
            peer['channel'] = channel

            @channel.on('open')
            def _on_open():
                self._send_dc_json(peer, self._telemetry_payload(peer))

            @channel.on('message')
            def _on_message(raw_msg):
                if isinstance(raw_msg, bytes):
                    try:
                        raw_msg = raw_msg.decode('utf-8')
                    except UnicodeDecodeError:
                        return
                if not isinstance(raw_msg, str) or len(raw_msg) > 16384 or '\x00' in raw_msg:
                    return
                self._service.loop.create_task(self._handle_dc_message(peer, raw_msg))

            if getattr(channel, 'readyState', None) == 'open':
                self._send_dc_json(peer, self._telemetry_payload(peer))

        try:
            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type='offer'))
            pc.addTrack(track)
            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)
            # Wait briefly for local loopback ICE gathering to finish (typically <15ms).
            deadline = time.monotonic() + 2.0
            while pc.iceGatheringState != 'complete' and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            local_sdp = pc.localDescription.sdp if pc.localDescription else answer.sdp
            peer['codec'] = _extract_negotiated_codec(local_sdp)
            pump.mark_dirty()
            active_mode = stream.get('mode', 'normal')
            return {
                'version': WEBRTC_PROTOCOL_VERSION,
                'peer_id': peer_id,
                'stream_id': stream.get('stream_id'),
                'handle': handle,
                'generation': int(current['session']['generation']),
                'type': 'answer',
                'sdp': local_sdp,
                'transport': 'selkies-webrtc',
                'pipeline_kind': PIPELINE_KIND,
                'is_native_gstreamer_selkies': IS_NATIVE_GSTREAMER_SELKIES,
                'capture_interval_ms': _capture_interval_ms_for_mode(active_mode),
                'codec': peer['codec'],
                'mode': active_mode,
                'target_fps': int(stream.get('target_fps', 15)),
                'gpu_accel': False,
                'webcodecs_available': False,
                'software_fallback': True,
                'datachannel_label': DATACHANNEL_LABEL,
                'viewport': dict(binding['viewport']),
                'viewport_kind': 'wpe_browser_viewport',
                'full_desktop_available': False,
            }
        except Exception:
            await self.close_peer(handle, peer_id)
            from .host import BrowserHostError
            raise BrowserHostError(503, 'SELKIES_WEBRTC_NEGOTIATION_FAILED') from None

    async def _handle_dc_message(self, peer: dict[str, Any], raw_msg: str) -> None:
        if peer['closed']:
            return
        try:
            msg = json.loads(raw_msg)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        mtype = msg.get('type')
        seq = msg.get('seq')
        handle = peer['handle']
        identity = peer['identity']
        if mtype == 'input':
            kind = msg.get('kind')
            generation = msg.get('generation')
            if kind not in _VALID_INPUT_KINDS or type(generation) is not int or generation < 1:
                self._send_dc_json(peer, {'type': 'input_ack', 'seq': seq, 'ok': False, 'code': 'BROWSER_BAD_REQUEST'})
                return
            payload: dict[str, Any] = {'handle': handle, 'generation': generation, 'kind': kind}
            if kind in ('click', 'move'):
                payload['x'] = msg.get('x')
                payload['y'] = msg.get('y')
            elif kind in ('mouse_down', 'mouse_up'):
                payload['x'] = msg.get('x')
                payload['y'] = msg.get('y')
                if 'button' in msg and msg['button'] is not None:
                    payload['button'] = msg['button']
            elif kind == 'drag':
                payload['x1'] = msg.get('x1')
                payload['y1'] = msg.get('y1')
                payload['x2'] = msg.get('x2')
                payload['y2'] = msg.get('y2')
            elif kind == 'scroll':
                payload['dx'] = msg.get('dx')
                payload['dy'] = msg.get('dy')
            elif kind == 'key':
                payload['key'] = msg.get('key')
            elif kind == 'type_text':
                payload['text'] = msg.get('text')

            ticket = {'timed_out': threading.Event(), 'binding': None}
            dispatched_at = time.monotonic()
            peer['pump'].begin_dc_input(dispatched_at)
            try:
                state = await self._service._call('input', payload, deepcopy(identity), ticket)
                peer['generation'] = int(state['generation'])
                if peer['pump']._dc_pending_input_ts == dispatched_at:
                    self.notify_scene_dirty(peer['binding'], record_input=True, input_dispatched_at=dispatched_at)
                else:
                    self.notify_scene_dirty(peer['binding'], record_input=False)
                self._send_dc_json(peer, {
                    'type': 'input_ack',
                    'seq': seq,
                    'ok': True,
                    'generation': state['generation'],
                    'control': state['control'],
                })
            except Exception as exc:
                peer['pump'].cancel_dc_input(dispatched_at)
                self._send_dc_json(peer, {
                    'type': 'input_ack',
                    'seq': seq,
                    'ok': False,
                    'status': getattr(exc, 'status', 503),
                    'code': getattr(exc, 'code', 'BROWSER_UNAVAILABLE'),
                })
        elif mtype == 'mode':
            next_mode = msg.get('mode')
            if next_mode in _VALID_MODES:
                sid = peer['binding']['scope'][2]
                try:
                    self._service.streams.switch_mode(sid, next_mode)
                    self.notify_mode_changed(peer['binding'])
                except Exception:
                    pass
        elif mtype == 'keyframe':
            self.notify_scene_dirty(peer['binding'], record_input=False)
            self._send_dc_json(peer, self._telemetry_payload(peer))

    async def add_ice_candidate(self, handle: str, peer_id: str, candidate_payload: dict[str, Any] | None) -> dict[str, Any]:
        peer = self._peers.get(peer_id)
        if peer is None or peer['handle'] != handle or peer['closed']:
            from .host import BrowserHostError
            raise BrowserHostError(410, 'BROWSER_HANDLE_EXPIRED')
        if candidate_payload is None:
            return {'ok': True}
        if not isinstance(candidate_payload, dict):
            from .host import BrowserHostError
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST')
        try:
            cand = _ice_candidate_from_payload(candidate_payload)
            if cand is not None:
                await peer['pc'].addIceCandidate(cand)
        except Exception:
            from .host import BrowserHostError
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST') from None
        return {'ok': True}

    async def close_peer(self, handle: str, peer_id: str) -> dict[str, Any]:
        peer = self._peers.get(peer_id)
        if peer is None or peer['handle'] != handle:
            return {'closed': False}
        self._peers.pop(peer_id, None)
        if peer['closed']:
            return {'closed': True}
        peer['closed'] = True
        try:
            peer['track'].stop()
        except Exception:
            pass
        try:
            await peer['pc'].close()
        except Exception:
            pass
        pump = peer['pump']
        pump.release()
        if pump._refs == 0:
            scope = peer['binding']['scope']
            if self._pumps.get(scope) is pump:
                self._pumps.pop(scope, None)
        return {'closed': True}

    async def close_handle(self, handle: str) -> None:
        peer_ids = [pid for pid, p in list(self._peers.items()) if p['handle'] == handle]
        for pid in peer_ids:
            await self.close_peer(handle, pid)

    async def close_binding(self, binding: dict[str, Any]) -> None:
        targets = [(p['handle'], pid) for pid, p in list(self._peers.items()) if p['binding'] is binding]
        for handle, pid in targets:
            await self.close_peer(handle, pid)
        pump = self._pumps.pop(binding['scope'], None)
        if pump is not None:
            pump.stop()

    async def close_all(self) -> None:
        targets = [(p['handle'], pid) for pid, p in list(self._peers.items())]
        for handle, pid in targets:
            await self.close_peer(handle, pid)
        for pump in list(self._pumps.values()):
            pump.stop()
        self._pumps.clear()
