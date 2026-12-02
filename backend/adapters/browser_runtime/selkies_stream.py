"""Selkies single graphics transport contract with Normal/Performance hot-switching."""
from __future__ import annotations

import asyncio
import base64
from bisect import bisect_right
from collections import deque
from itertools import islice
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import math
import platform
import secrets
import socket
import struct
import threading
import time
from typing import Any, Mapping, Sequence

STREAM_PROTOCOL = 'selkies/1'
STREAM_TRANSPORT = 'selkies-webrtc-ws'
POINTER_PROTOCOL = 'browser-pointer/1'
VALID_STREAM_MODES = frozenset({'normal', 'performance'})
VALID_INPUT_OWNERS = frozenset({'agent', 'human'})
VALID_POINTER_OWNERS = frozenset({'agent', 'human', 'none'})
VALID_POINTER_STATES = frozenset({
    'idle',
    'move',
    'click',
    'drag_start',
    'drag_move',
    'drag_end',
    'stationary',
    'paused',
    'disconnected',
})

_UNSET = object()


def _finite_coord(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'invalid pointer coordinate {name}: {value!r}')
    return float(value)


def _now_ms() -> int:
    return int(time.time() * 1000)


class PointerSubscription:
    """A wake-up cursor, with no per-subscriber event queue."""

    def __init__(self, tracker):
        self.tracker = tracker
        self.closed = False
        with tracker._condition:
            self._revision = tracker._revision

    def wait(self, timeout=None):
        tracker = self.tracker
        with tracker._condition:
            tracker._condition.wait_for(
                lambda: self.closed or self._revision != tracker._revision, timeout
            )
            changed = not self.closed and self._revision != tracker._revision
            self._revision = tracker._revision
            return changed

    def close(self):
        with self.tracker._condition:
            self.closed = True
            self.tracker._condition.notify_all()


class PointerTelemetryTracker:
    """Authoritative events with a bounded hot ring and lossless session history."""

    def __init__(
        self, *, x=0.0, y=0.0, scene_generation=1, window_generation=1, max_events=256,
    ):
        if type(max_events) is not int or max_events < 1:
            raise ValueError('invalid pointer ring capacity')
        self._condition = threading.Condition()
        self._revision = 0
        self._max_events = max_events
        self._ring = deque()
        # A finite ring cannot retain an arbitrary number of non-coalescible events.
        # Spill those events in order, for as long as this session is retained.
        self._history = []
        self._dropped_move_count = 0
        self._latest = dict(
            seq=0, x=float(x), y=float(y), state='idle', button_down=False,
            drag_origin=None, action_id=None, confirmed=False, source_kind='lifecycle',
            scene_generation=int(scene_generation), window_generation=int(window_generation),
            timestamp_ms=_now_ms(), monotonic_ms=time.monotonic_ns() / 1_000_000.0,
        )

    @property
    def button_down(self):
        with self._condition:
            return self._latest['button_down']

    @staticmethod
    def _redundant_move(a, b, c):
        if b['state'] not in ('move', 'drag_move') or not b['confirmed']:
            return False
        for key in ('state', 'button_down', 'drag_origin', 'action_id', 'confirmed',
                    'source_kind', 'scene_generation', 'window_generation'):
            if a[key] != b[key] or b[key] != c[key]:
                return False
        ab = math.hypot(b['x'] - a['x'], b['y'] - a['y'])
        bc = math.hypot(c['x'] - b['x'], c['y'] - b['y'])
        ac = math.hypot(c['x'] - a['x'], c['y'] - a['y'])
        return ab + bc - ac <= 1e-9

    def _append(self, event):
        self._latest = event
        self._ring.append(event)
        if len(self._ring) > self._max_events:
            # Keep the first and last sample of each run and every change of direction.
            if len(self._ring) >= 3 and self._redundant_move(*islice(self._ring, 3)):
                del self._ring[1]
                self._dropped_move_count += 1
            else:
                self._history.append(self._ring.popleft())
        self.notify()

    def notify(self):
        with self._condition:
            self._revision += 1
            self._condition.notify_all()

    def subscribe(self):
        return PointerSubscription(self)

    def unsubscribe(self, subscription):
        subscription.close()

    def record(
        self, state, x, y, *, button_down=None, drag_origin=_UNSET, action_id=None,
        confirmed=True, scene_generation=None, window_generation=None,
        timestamp_ms=None, monotonic_ms=None, source_kind='observed_execution',
    ):
        if state not in VALID_POINTER_STATES:
            raise ValueError(f'invalid pointer state: {state!r}')
        nx = _finite_coord(x, 'x')
        ny = _finite_coord(y, 'y')
        with self._condition:
            event = self._latest.copy()
            event.update(
                seq=event['seq'] + 1, x=nx, y=ny, state=state,
                action_id=str(action_id) if action_id is not None else None,
                confirmed=bool(confirmed), source_kind=source_kind,
                timestamp_ms=int(timestamp_ms) if timestamp_ms is not None else _now_ms(),
                monotonic_ms=(time.monotonic_ns() / 1_000_000.0 if monotonic_ms is None
                              else _finite_coord(monotonic_ms, 'monotonic_ms')),
            )
            if button_down is not None:
                event['button_down'] = bool(button_down)
            if drag_origin is not _UNSET:
                event['drag_origin'] = None if drag_origin is None else {
                    'x': _finite_coord(drag_origin['x'], 'drag_origin.x'),
                    'y': _finite_coord(drag_origin['y'], 'drag_origin.y'),
                }
            if scene_generation is not None:
                event['scene_generation'] = int(scene_generation)
            if window_generation is not None:
                event['window_generation'] = int(window_generation)
            self._append(event)
            return self._snapshot(event)

    def mark_stationary(self, *, action_id=None, **fields):
        with self._condition:
            return self.record(
                'stationary', self._latest['x'], self._latest['y'], button_down=False,
                drag_origin=None, action_id=action_id, confirmed=self._latest['confirmed'],
                source_kind='lifecycle', **fields,
            )

    def mark_paused(self, *, reason_state='paused', clear_confirmed=True, action_id=None,
                    confirmed=None, source_kind='lifecycle', **fields):
        if reason_state not in ('paused', 'disconnected'):
            reason_state = 'paused'
        with self._condition:
            if confirmed is None:
                confirmed = not clear_confirmed and self._latest['confirmed']
            return self.record(
                reason_state, self._latest['x'], self._latest['y'], button_down=False,
                drag_origin=None, action_id=action_id, confirmed=confirmed,
                source_kind=source_kind, **fields,
            )

    def sync_generations(self, *, scene_generation=None, window_generation=None,
                         reset_idle=False, action_id=None, confirmed=False, timestamp_ms=None):
        with self._condition:
            event = self._latest
            if (not reset_idle
                    and scene_generation in (None, event['scene_generation'])
                    and window_generation in (None, event['window_generation'])):
                return self._snapshot(event)
            return self.record(
                'idle' if reset_idle else event['state'], event['x'], event['y'],
                button_down=False if reset_idle else None,
                drag_origin=None if reset_idle else _UNSET,
                action_id=action_id, confirmed=confirmed, source_kind='lifecycle',
                scene_generation=scene_generation, window_generation=window_generation,
                timestamp_ms=timestamp_ms,
            )

    @staticmethod
    def _snapshot(event):
        return {
            'scene_generation': event['scene_generation'],
            'window_generation': event['window_generation'],
            'event_seq': event['seq'],
            'timestamp_ms': event['timestamp_ms'],
            'monotonic_ms': event['monotonic_ms'],
            'pointer': deepcopy({key: event[key] for key in (
                'x', 'y', 'state', 'button_down', 'drag_origin', 'action_id', 'confirmed',
            )}),
        }

    def snapshot(self):
        with self._condition:
            return self._snapshot(self._latest)

    def read(self, since_seq=0, *, limit=None):
        with self._condition:
            start = bisect_right(self._history, since_seq, key=lambda event: event['seq'])
            events = list(islice(self._history, start, None if limit is None else start + limit))
            for event in self._ring:
                if limit is not None and len(events) >= limit:
                    break
                if event['seq'] > since_seq:
                    events.append(event)
            # A paginated snapshot has the same cursor as the events it delivers.
            latest = events[-1] if events else self._latest
            return deepcopy(events), self._dropped_move_count, self._snapshot(latest)

    def events_since(self, since_seq: int = 0) -> tuple[list[dict], int]:
        events, dropped, _ = self.read(since_seq)
        return events, dropped


def build_browser_pointer_batch(*, snapshot, events, dropped_move_count, **fields):
    envelope = build_browser_pointer_envelope(
        **fields, **{key: value for key, value in snapshot.items() if key != 'monotonic_ms'},
    )
    return {
        **envelope, 'version': 'browser-pointer-batch/1',
        'monotonic_ms': snapshot['monotonic_ms'],
        'dropped_move_count': dropped_move_count, 'events': events,
    }


def build_browser_pointer_envelope(
    *,
    handle: str,
    generation: int,
    scene_generation: int,
    window_generation: int,
    owner: str,
    connected: bool,
    mode: str,
    viewport: Mapping[str, Any],
    event_seq: int,
    timestamp_ms: int,
    pointer: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a canonical browser-pointer/1 envelope with strict cursor suppression invariants."""
    norm_owner = owner if owner in VALID_POINTER_OWNERS else 'none'
    norm_mode = mode if mode in VALID_STREAM_MODES else 'normal'
    is_connected = bool(connected)
    if not is_connected and norm_owner == 'agent':
        # Disconnected streams cannot suppress the guest cursor.
        pass
    guest_cursor_suppressed = bool(is_connected and norm_owner == 'agent')
    raw_ptr = dict(pointer)
    ptr_state = str(raw_ptr.get('state') or 'idle')
    if ptr_state not in VALID_POINTER_STATES:
        ptr_state = 'idle'
    button_down = bool(raw_ptr.get('button_down', False))
    drag_origin_raw = raw_ptr.get('drag_origin')
    drag_origin = (
        {'x': float(drag_origin_raw['x']), 'y': float(drag_origin_raw['y'])}
        if isinstance(drag_origin_raw, Mapping) and 'x' in drag_origin_raw and 'y' in drag_origin_raw
        else None
    )
    confirmed = bool(raw_ptr.get('confirmed', False))
    action_id = raw_ptr.get('action_id')
    if not is_connected:
        ptr_state = 'disconnected'
        button_down = False
        drag_origin = None
        confirmed = False
    elif norm_owner != 'agent' and ptr_state in ('move', 'drag_start', 'drag_move', 'drag_end', 'stationary'):
        ptr_state = 'paused'
        button_down = False
        drag_origin = None
    return {
        'version': POINTER_PROTOCOL,
        'handle': str(handle),
        'generation': int(generation),
        'scene_generation': int(scene_generation),
        'window_generation': int(window_generation),
        'owner': norm_owner,
        'connected': is_connected,
        'mode': norm_mode,
        'viewport': {
            'width': int(viewport['width']),
            'height': int(viewport['height']),
        },
        'guest_cursor_suppressed': guest_cursor_suppressed,
        'event_seq': int(event_seq),
        'timestamp_ms': int(timestamp_ms),
        'pointer': {
            'x': float(raw_ptr.get('x', 0.0)),
            'y': float(raw_ptr.get('y', 0.0)),
            'state': ptr_state,
            'button_down': button_down,
            'drag_origin': drag_origin,
            'action_id': str(action_id) if action_id is not None else None,
            'confirmed': confirmed,
        },
    }


class SelkiesTransportError(RuntimeError):
    """Typed Selkies graphics transport failure."""

    def __init__(self, code: str, message: str | None = None):
        self.code = str(code)
        super().__init__(message or code)


def probe_encoder_capabilities(*, is_vz_guest: bool | None = None) -> dict[str, Any]:
    """Honest encoder capability report (VZ ARM64 Linux guests have no HW GPU/WebCodecs)."""
    if is_vz_guest is None:
        sys_name = platform.system().lower()
        is_vz_guest = sys_name == 'linux'
    if is_vz_guest:
        return {
            'gpu_accel': False,
            'webcodecs_available': False,
            'hardware_encoder': None,
            'software_fallback': True,
            'normal_codec': 'png-delta',
            'performance_codec': 'vp8-sw',
            'reason': 'apple_vz_guest_software_compositor',
        }
    return {
        'gpu_accel': False,
        'webcodecs_available': False,
        'hardware_encoder': None,
        'software_fallback': True,
        'normal_codec': 'png-delta',
        'performance_codec': 'vp8-sw',
        'reason': 'software_fallback_active',
    }


@dataclass
class SelkiesStreamSession:
    """Single active Selkies stream binding preserving identity across mode hot-switches."""

    stream_id: str
    session_id: str
    environment_id: str
    profile_dir: str
    mode: str = 'normal'
    input_owner: str = 'agent'
    scene_generation: int = 1
    window_generation: int = 1
    connected: bool = True
    reconnect_token: str = field(default_factory=lambda: f'selkies_{secrets.token_hex(12)}')
    keyframe_seq: int = 1
    keyframe_required: bool = True
    frame_seq: int = 0
    disconnect_count: int = 0
    reconnect_count: int = 0
    mode_switch_count: int = 0
    dirty_regions: list[dict[str, int]] = field(default_factory=list)
    scroll_deltas: list[dict[str, int]] = field(default_factory=list)
    encoder: dict[str, Any] = field(default_factory=probe_encoder_capabilities)
    last_frame_sha256: str | None = None
    updated_at: float = field(default_factory=time.time)
    pointer: PointerTelemetryTracker = field(default_factory=PointerTelemetryTracker)

    @property
    def target_fps(self) -> int:
        return 15 if self.mode == 'normal' else 60

    @property
    def guest_cursor_suppressed(self) -> bool:
        return bool(self.connected and self.input_owner == 'agent')

    @property
    def codec(self) -> str:
        if self.mode == 'normal':
            return str(self.encoder.get('normal_codec') or 'png-delta')
        return str(self.encoder.get('performance_codec') or 'vp8-sw')

    def to_dict(self) -> dict[str, Any]:
        snap = self.pointer.snapshot()
        return {
            'protocol': STREAM_PROTOCOL,
            'transport': STREAM_TRANSPORT,
            'stream_id': self.stream_id,
            'session_id': self.session_id,
            'environment_id': self.environment_id,
            'profile_dir': self.profile_dir,
            'mode': self.mode,
            'codec': self.codec,
            'target_fps': self.target_fps,
            'input_owner': self.input_owner,
            'guest_cursor_suppressed': self.guest_cursor_suppressed,
            'scene_generation': snap['scene_generation'],
            'window_generation': snap['window_generation'],
            'connected': self.connected,
            'keyframe_seq': self.keyframe_seq,
            'keyframe_required': self.keyframe_required,
            'frame_seq': self.frame_seq,
            'disconnect_count': self.disconnect_count,
            'reconnect_count': self.reconnect_count,
            'mode_switch_count': self.mode_switch_count,
            'dirty_regions': list(self.dirty_regions),
            'scroll_deltas': list(self.scroll_deltas),
            'encoder': deepcopy(self.encoder),
            'gpu_accel': bool(self.encoder.get('gpu_accel', False)),
            'webcodecs_available': bool(self.encoder.get('webcodecs_available', False)),
            'last_frame_sha256': self.last_frame_sha256,
            'updated_at': self.updated_at,
            'pointer': snap['pointer'],
        }


class SelkiesStreamManager:
    """Manages Selkies single-transport streams, Normal<->Performance hot-switch, and reconnect."""

    def __init__(self, *, is_vz_guest: bool | None = None) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, SelkiesStreamSession] = {}
        self._pointers: dict[str, PointerTelemetryTracker] = {}
        self._events: list[dict[str, Any]] = []
        self._encoder_caps = probe_encoder_capabilities(is_vz_guest=is_vz_guest)

    def _emit(self, event_type: str, session: SelkiesStreamSession, **extra: Any) -> dict[str, Any]:
        event = {
            'protocol': STREAM_PROTOCOL,
            'transport': STREAM_TRANSPORT,
            'type': event_type,
            'stream_id': session.stream_id,
            'session_id': session.session_id,
            'environment_id': session.environment_id,
            'mode': session.mode,
            'input_owner': session.input_owner,
            'scene_generation': session.scene_generation,
            'window_generation': session.window_generation,
            'keyframe_seq': session.keyframe_seq,
            'keyframe_required': session.keyframe_required,
            'timestamp': time.time(),
            **extra,
        }
        self._events.append(event)
        if len(self._events) > 256:
            del self._events[:-256]
        return deepcopy(event)

    def bind_pointer(self, session_id, tracker):
        """Use the execution tracker for both live stream readers and legacy snapshots."""
        with self._lock:
            bound = self._pointers.get(session_id)
            if bound is not None and bound is not tracker:
                raise SelkiesTransportError('STREAM_SESSION_CONFLICT', 'session already has an execution tracker')
            stream = self._sessions.get(session_id)
            if stream is not None and stream.pointer is not tracker:
                stream.pointer.mark_paused(reason_state='disconnected')
                stream.pointer = tracker
            self._pointers[session_id] = tracker

    def unbind_pointer(self, session_id, tracker):
        with self._lock:
            if self._pointers.get(session_id) is tracker:
                self.close_stream(session_id)
                self._pointers.pop(session_id)

    def pointer_context(self, session_id, tracker):
        with self._lock:
            stream = self._sessions.get(session_id)
            if stream is not None and stream.pointer is tracker:
                return stream.input_owner, stream.connected, stream.mode
            return None

    def subscribe_pointer(self, session_id):
        with self._lock:
            return self._require(session_id).pointer.subscribe()

    def pointer_events(self, session_id, *, handle=None, generation=None, viewport=None,
                       since_seq=0, limit=None):
        with self._lock:
            stream = self._require(session_id)
            events, dropped, snap = stream.pointer.read(since_seq, limit=limit)
            return build_browser_pointer_batch(
                handle=handle or stream.stream_id,
                generation=generation if generation is not None else snap['scene_generation'],
                owner=stream.input_owner if stream.connected else 'none',
                connected=stream.connected, mode=stream.mode,
                viewport=viewport or {'width': 1280, 'height': 800},
                snapshot=snap, events=events, dropped_move_count=dropped,
            )

    def open_stream(
        self,
        *,
        session_id: str,
        environment_id: str,
        profile_dir: str,
        mode: str = 'normal',
        input_owner: str = 'agent',
        scene_generation: int = 1,
        window_generation: int = 1,
    ) -> dict[str, Any]:
        if mode not in VALID_STREAM_MODES:
            raise SelkiesTransportError('INVALID_STREAM_MODE', f'unsupported mode: {mode!r}')
        if input_owner not in VALID_INPUT_OWNERS:
            raise SelkiesTransportError('INVALID_INPUT_OWNER', f'unsupported input_owner: {input_owner!r}')
        with self._lock:
            existing = self._sessions.get(session_id)
            if existing is not None:
                if (existing.environment_id, existing.profile_dir) != (environment_id, profile_dir):
                    raise SelkiesTransportError('STREAM_SESSION_CONFLICT', 'session already has a stream binding')
                return existing.to_dict()
            stream = SelkiesStreamSession(
                stream_id=f'str_{secrets.token_hex(8)}',
                session_id=session_id,
                environment_id=environment_id,
                profile_dir=profile_dir,
                mode=mode,
                input_owner=input_owner,
                scene_generation=int(scene_generation),
                window_generation=int(window_generation),
                encoder=deepcopy(self._encoder_caps),
                pointer=self._pointers.get(session_id) or PointerTelemetryTracker(
                    scene_generation=int(scene_generation),
                    window_generation=int(window_generation),
                ),
            )
            self._sessions[session_id] = stream
            self._emit('stream.opened', stream)
            return stream.to_dict()

    def get_stream(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            stream = self._sessions.get(session_id)
            return stream.to_dict() if stream is not None else None

    def get_reconnect_token(self, session_id: str) -> str:
        with self._lock:
            stream = self._require(session_id)
            return stream.reconnect_token

    def _require(self, session_id: str) -> SelkiesStreamSession:
        stream = self._sessions.get(session_id)
        if stream is None:
            raise SelkiesTransportError('STREAM_NOT_FOUND', f'no Selkies stream for session {session_id!r}')
        return stream

    def sync_generation(
        self,
        session_id: str,
        *,
        scene_generation: int | None = None,
        window_generation: int | None = None,
        input_owner: str | None = None,
        action_id: str | None = None,
        force_owner_event: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            stream = self._require(session_id)
            prev_owner = stream.input_owner
            snap = stream.pointer.snapshot()
            stream.scene_generation = snap['scene_generation']
            stream.window_generation = snap['window_generation']
            if scene_generation is not None:
                stream.scene_generation = int(scene_generation)
            if window_generation is not None:
                stream.window_generation = int(window_generation)
            if input_owner is not None:
                if input_owner not in VALID_INPUT_OWNERS:
                    raise SelkiesTransportError('INVALID_INPUT_OWNER', f'unsupported input_owner: {input_owner!r}')
                stream.input_owner = input_owner
            if input_owner == 'human' and (prev_owner != 'human' or force_owner_event):
                stream.pointer.mark_paused(
                    reason_state='paused',
                    confirmed=True,
                    action_id=action_id,
                    scene_generation=stream.scene_generation,
                    window_generation=stream.window_generation,
                )
            elif input_owner == 'agent' and (prev_owner != 'agent' or force_owner_event):
                stream.pointer.sync_generations(
                    scene_generation=stream.scene_generation,
                    window_generation=stream.window_generation,
                    reset_idle=True,
                    action_id=action_id,
                    confirmed=True,
                )
            else:
                stream.pointer.sync_generations(
                    scene_generation=stream.scene_generation,
                    window_generation=stream.window_generation,
                )
            stream.updated_at = time.time()
            return stream.to_dict()

    def record_pointer_event(
        self,
        session_id: str,
        *,
        state: str,
        x: float,
        y: float,
        button_down: bool | None = None,
        drag_origin: Mapping[str, Any] | None | object = _UNSET,
        action_id: str | None = None,
        confirmed: bool = True,
        scene_generation: int | None = None,
        window_generation: int | None = None,
        timestamp_ms: int | None = None,
        monotonic_ms: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            stream = self._require(session_id)
            if scene_generation is not None:
                stream.scene_generation = int(scene_generation)
            if window_generation is not None:
                stream.window_generation = int(window_generation)
            snap = stream.pointer.record(
                state,
                x,
                y,
                button_down=button_down,
                drag_origin=drag_origin,
                action_id=action_id,
                confirmed=confirmed,
                scene_generation=stream.scene_generation,
                window_generation=stream.window_generation,
                timestamp_ms=timestamp_ms,
                monotonic_ms=monotonic_ms,
            )
            stream.updated_at = time.time()
            return snap

    def mark_pointer_stationary(
        self,
        session_id: str,
        *,
        scene_generation: int | None = None,
        window_generation: int | None = None,
        timestamp_ms: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            stream = self._require(session_id)
            if scene_generation is not None:
                stream.scene_generation = int(scene_generation)
            if window_generation is not None:
                stream.window_generation = int(window_generation)
            snap = stream.pointer.mark_stationary(
                scene_generation=stream.scene_generation,
                window_generation=stream.window_generation,
                timestamp_ms=timestamp_ms,
            )
            stream.updated_at = time.time()
            return snap

    def pointer_state(
        self,
        session_id: str,
        *,
        handle: str | None = None,
        generation: int | None = None,
        viewport: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            stream = self._require(session_id)
            snap = stream.pointer.snapshot()
            owner = stream.input_owner if stream.connected else 'none'
            vp = dict(viewport or {'width': 1280, 'height': 800})
            return build_browser_pointer_envelope(
                handle=handle or stream.stream_id,
                generation=generation if generation is not None else stream.scene_generation,
                scene_generation=snap['scene_generation'],
                window_generation=snap['window_generation'],
                owner=owner,
                connected=stream.connected,
                mode=stream.mode,
                viewport=vp,
                event_seq=snap['event_seq'],
                timestamp_ms=snap['timestamp_ms'],
                pointer=snap['pointer'],
            )

    def switch_mode(self, session_id: str, mode: str) -> dict[str, Any]:
        """Hot-switch Normal <-> Performance preserving session, profile, owner & generations."""
        if mode not in VALID_STREAM_MODES:
            raise SelkiesTransportError('INVALID_STREAM_MODE', f'unsupported mode: {mode!r}')
        with self._lock:
            stream = self._require(session_id)
            prev_mode = stream.mode
            if prev_mode != mode:
                stream.mode = mode
                stream.mode_switch_count += 1
                stream.keyframe_seq += 1
                stream.keyframe_required = True
                stream.updated_at = time.time()
                self._emit('stream.keyframe_resync', stream, previous_mode=prev_mode, reason='mode_switch')
            state = stream.to_dict()
            state['previous_mode'] = prev_mode
            state['session_preserved'] = True
            return state

    def record_frame(
        self,
        session_id: str,
        frame_bytes: bytes,
        *,
        dirty_regions: Sequence[Mapping[str, int]] | None = None,
        scroll_delta: Mapping[str, int] | None = None,
        keyframe: bool | None = None,
    ) -> dict[str, Any]:
        """Deliver a frame (full keyframe or Normal-mode dirty-region / scroll-delta update)."""
        with self._lock:
            stream = self._require(session_id)
            if not stream.connected:
                raise SelkiesTransportError('STREAM_DISCONNECTED', 'cannot emit frame on disconnected stream')
            stream.frame_seq += 1
            is_keyframe = bool(keyframe) if keyframe is not None else stream.keyframe_required
            if is_keyframe:
                stream.keyframe_required = False
            stream.last_frame_sha256 = hashlib.sha256(frame_bytes).hexdigest()
            if dirty_regions:
                stream.dirty_regions = [
                    {
                        'x': int(r.get('x', 0)),
                        'y': int(r.get('y', 0)),
                        'w': int(r.get('w', 0)),
                        'h': int(r.get('h', 0)),
                    }
                    for r in dirty_regions
                ]
            if scroll_delta:
                stream.scroll_deltas.append({
                    'dx': int(scroll_delta.get('dx', 0)),
                    'dy': int(scroll_delta.get('dy', 0)),
                    'frame_seq': stream.frame_seq,
                })
                if len(stream.scroll_deltas) > 32:
                    del stream.scroll_deltas[:-32]
            stream.updated_at = time.time()
            return {
                'stream_id': stream.stream_id,
                'session_id': stream.session_id,
                'mode': stream.mode,
                'codec': stream.codec,
                'frame_seq': stream.frame_seq,
                'keyframe': is_keyframe,
                'keyframe_seq': stream.keyframe_seq,
                'frame_sha256': stream.last_frame_sha256,
                'bytes_len': len(frame_bytes),
                'dirty_regions': list(stream.dirty_regions),
                'scroll_delta': dict(scroll_delta) if scroll_delta else None,
            }

    def disconnect(self, session_id: str, *, reason: str = 'transport_drop') -> dict[str, Any]:
        with self._lock:
            stream = self._require(session_id)
            stream.connected = False
            stream.disconnect_count += 1
            stream.pointer.mark_paused(
                reason_state='disconnected',
                clear_confirmed=True,
                action_id=f'stream_{secrets.token_hex(8)}',
            )
            stream.updated_at = time.time()
            self._emit('stream.disconnected', stream, reason=reason)
            return stream.to_dict()

    def reconnect(self, session_id: str, *, reconnect_token: str | None = None) -> dict[str, Any]:
        with self._lock:
            stream = self._require(session_id)
            if reconnect_token is not None and reconnect_token != stream.reconnect_token:
                raise SelkiesTransportError('STALE_RECONNECT_TOKEN', 'reconnect token mismatch')
            stream.connected = True
            stream.reconnect_count += 1
            stream.keyframe_seq += 1
            stream.keyframe_required = True
            stream.reconnect_token = f'selkies_{secrets.token_hex(12)}'
            stream.pointer.sync_generations(
                action_id=f'stream_{secrets.token_hex(8)}',
                reset_idle=True,
            )
            stream.updated_at = time.time()
            self._emit('stream.reconnected', stream, reason='keyframe_resync')
            out = stream.to_dict()
            out['new_reconnect_token'] = stream.reconnect_token
            return out

    def close_stream(self, session_id: str) -> bool:
        with self._lock:
            removed = self._sessions.pop(session_id, None)
            if removed is None:
                return False
            removed.connected = False
            removed.pointer.mark_paused(
                reason_state='disconnected',
                clear_confirmed=True,
                action_id=f'stream_{secrets.token_hex(8)}',
            )
            self._emit('stream.closed', removed)
            return True

    def drain_events(self) -> list[dict[str, Any]]:
        with self._lock:
            out = deepcopy(self._events)
            self._events.clear()
            return out


def _ws_send_frame(sock: socket.socket, payload: bytes, *, masked: bool = False, opcode: int = 0x1) -> None:
    length = len(payload)
    first = 0x80 | (opcode & 0x0F)
    mask_bit = 0x80 if masked else 0x00
    if length < 126:
        header = struct.pack('!BB', first, mask_bit | length)
    elif length < 65536:
        header = struct.pack('!BBH', first, mask_bit | 126, length)
    else:
        header = struct.pack('!BBQ', first, mask_bit | 127, length)
    if masked:
        key = secrets.token_bytes(4)
        body = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
        sock.sendall(header + key + body)
    else:
        sock.sendall(header + payload)


def _ws_recv_exact(sock: socket.socket, count: int, buf: bytearray | None = None) -> bytes:
    if buf is None:
        buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(max(4096, count - len(buf)))
        if not chunk:
            raise EOFError('websocket connection closed')
        buf.extend(chunk)
    out = bytes(buf[:count])
    del buf[:count]
    return out


def _ws_recv_frame(sock: socket.socket, buf: bytearray | None = None) -> tuple[int, bytes]:
    if buf is None:
        buf = bytearray()
    b1, b2 = struct.unpack('!BB', _ws_recv_exact(sock, 2, buf))
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack('!H', _ws_recv_exact(sock, 2, buf))[0]
    elif length == 127:
        length = struct.unpack('!Q', _ws_recv_exact(sock, 8, buf))[0]
    mask_key = _ws_recv_exact(sock, 4, buf) if masked else b''
    data = _ws_recv_exact(sock, length, buf)
    if masked:
        data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
    return opcode, data


def run_ws_loopback_probe(
    manager: SelkiesStreamManager,
    *,
    session_id: str,
    environment_id: str,
    profile_dir: str,
    frame_bytes: bytes,
) -> dict[str, Any]:
    """Verify real RFC6455 WebSocket loopback frame delivery + Normal->Performance resync."""
    manager.open_stream(
        session_id=session_id,
        environment_id=environment_id,
        profile_dir=profile_dir,
        mode='normal',
        input_owner='agent',
    )
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client_pair: socket.socket | None = None
    try:
        server_sock.bind(('127.0.0.1', 0))
        server_sock.listen(1)
        port = server_sock.getsockname()[1]
        ws_url = f'ws://127.0.0.1:{port}/selkies/ws'
        host_header = f'127.0.0.1:{port}'
    except PermissionError as exc:
        server_sock.close()
        try:
            server_sock, client_pair = socket.socketpair()
        except OSError as pair_exc:
            raise SelkiesTransportError('WS_LOOPBACK_PERMISSION_DENIED', str(exc)) from pair_exc
        ws_url = 'ws://socketpair/selkies/ws'
        host_header = 'localhost'
    received: list[dict[str, Any]] = []
    errors: list[str] = []

    def _serve() -> None:
        if client_pair is not None:
            conn = server_sock
        else:
            conn, _ = server_sock.accept()
        try:
            req = conn.recv(4096).decode('utf-8', errors='replace')
            ws_key = ''
            for line in req.splitlines():
                if line.lower().startswith('sec-websocket-key:'):
                    ws_key = line.split(':', 1)[1].strip()
                    break
            accept_raw = hashlib.sha1(
                (ws_key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode('ascii')
            ).digest()
            accept = base64.b64encode(accept_raw).decode('ascii')
            conn.sendall(
                (
                    'HTTP/1.1 101 Switching Protocols\r\n'
                    'Upgrade: websocket\r\n'
                    'Connection: Upgrade\r\n'
                    f'Sec-WebSocket-Accept: {accept}\r\n\r\n'
                ).encode('ascii')
            )
            f1 = manager.record_frame(
                session_id,
                frame_bytes,
                dirty_regions=[{'x': 0, 'y': 0, 'w': 320, 'h': 180}],
                scroll_delta={'dx': 0, 'dy': 120},
            )
            _ws_send_frame(conn, json.dumps(f1).encode('utf-8'))
            switched = manager.switch_mode(session_id, 'performance')
            f2 = manager.record_frame(session_id, frame_bytes)
            f2['switched_from'] = switched['previous_mode']
            _ws_send_frame(conn, json.dumps(f2).encode('utf-8'))
            _ws_send_frame(conn, b'', opcode=0x8)
        except Exception as exc:
            errors.append(str(exc))
        finally:
            conn.close()
            server_sock.close()

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()

    client = client_pair if client_pair is not None else socket.create_connection(('127.0.0.1', port), timeout=5.0)
    try:
        client_key = base64.b64encode(secrets.token_bytes(16)).decode('ascii')
        client.sendall(
            (
                'GET /selkies/ws HTTP/1.1\r\n'
                f'Host: {host_header}\r\n'
                'Upgrade: websocket\r\n'
                'Connection: Upgrade\r\n'
                f'Sec-WebSocket-Key: {client_key}\r\n'
                'Sec-WebSocket-Version: 13\r\n\r\n'
            ).encode('ascii')
        )
        raw_buf = bytearray()
        while b'\r\n\r\n' not in raw_buf:
            chunk = client.recv(4096)
            if not chunk:
                break
            raw_buf.extend(chunk)
        sep_idx = raw_buf.find(b'\r\n\r\n')
        handshake = bytes(raw_buf[:sep_idx + 4] if sep_idx >= 0 else raw_buf).decode('utf-8', errors='replace')
        if sep_idx >= 0:
            del raw_buf[:sep_idx + 4]
        if '101 Switching Protocols' not in handshake:
            raise SelkiesTransportError('WS_HANDSHAKE_FAILED', handshake[:200])
        while True:
            opcode, data = _ws_recv_frame(client, raw_buf)
            if opcode == 0x8:
                break
            if opcode == 0x1:
                received.append(json.loads(data.decode('utf-8')))
    finally:
        client.close()
        thread.join(timeout=5.0)

    if errors:
        raise SelkiesTransportError('WS_LOOPBACK_ERROR', '; '.join(errors))
    return {
        'protocol': STREAM_PROTOCOL,
        'transport': STREAM_TRANSPORT,
        'ws_url': ws_url,
        'frames_delivered': len(received),
        'messages': received,
        'stream_state': manager.get_stream(session_id),
    }
