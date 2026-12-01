"""Run control backend authority over Hermes /v1/runs and session queues.

Reuses Hermes native /v1/runs/{run_id}, /v1/runs/{run_id}/events,
/v1/runs/{run_id}/stop, and /v1/runs/{run_id}/steer without building a second
execution runtime or a second task database.

Responsibilities:
- Canonical status normalization across Hermes /v1/runs and Session SSE
  (accepted | running | stopping | cancelled | completed | failed | unknown).
- Scoped, idempotent stop authority (current_turn | worker | task_tree) with
  authoritative terminal readback to resolve completion-vs-stop races.
- Confirmed-only mid-run steering (never fakes success or degrades into queue).
- Multi-client SSE fanout hub decoupled from upstream Hermes streams so client
  SSE detachment never kills backend work and reconnecting/secondary clients
  can replay/subscribe via after_seq.
- Server-authoritative ordered per-session queue (GET/POST/DELETE) supporting
  FIFO queue and interrupt-then-dispatch after terminal readback.
"""
from __future__ import annotations

from collections import deque
from contextlib import suppress
from copy import deepcopy
import json
import os
from pathlib import Path
import queue as stdlib_queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from urllib.parse import quote
import uuid

CANONICAL_STATUSES = frozenset({
    'accepted',
    'running',
    'stopping',
    'cancelled',
    'completed',
    'failed',
    'unknown',
})
TERMINAL_STATUSES = frozenset({'cancelled', 'completed', 'failed'})
STOP_SCOPES = frozenset({'current_turn', 'worker', 'task_tree'})
QUEUE_MODES = frozenset({'queue', 'interrupt'})
QUEUE_ITEM_STATUSES = frozenset({'queued', 'dispatched', 'cancelled', 'failed'})
COLLAB_EVENT_TYPES = frozenset({
    'collab.plan',
    'collab.task.updated',
    'collab.worker.status',
    'collab.completed',
})

_MAX_BUFFERED_EVENTS = 2048
_MAX_RETAINED_RUNS = 256
_MAX_QUEUE_HISTORY = 128
_SSE_LINE_LIMIT = 1024 * 1024
_SSE_FRAME_LIMIT = 8 * 1024 * 1024
_SSE_KEEPALIVE_SECONDS = 15.0


def escaped(value: Any) -> str:
    return quote(str(value), safe='')


def normalize_run_status(raw_status: Any, *, payload: Optional[Dict[str, Any]] = None) -> str:
    """Map Hermes or session stream statuses into the Seam-1 canonical vocabulary."""
    if isinstance(payload, dict):
        if payload.get('cancelled') or payload.get('interrupted'):
            return 'cancelled'
        if payload.get('failed') or payload.get('unfinished'):
            return 'failed'
    if not isinstance(raw_status, str):
        return 'unknown'
    value = raw_status.strip().lower()
    if not value:
        return 'unknown'
    if value in ('queued', 'started', 'accepted', 'submitting', 'pending'):
        return 'accepted'
    if value in ('running', 'waiting_for_approval', 'in_progress'):
        return 'running'
    if value in ('stopping', 'cancelling', 'canceling'):
        return 'stopping'
    if value in ('cancelled', 'canceled', 'interrupted', 'aborted'):
        return 'cancelled'
    if value in ('completed', 'succeeded', 'done'):
        return 'completed'
    if value in ('failed', 'error'):
        return 'failed'
    if value == 'unknown':
        return 'unknown'
    return 'unknown'


def is_terminal_status(status: Any) -> bool:
    return normalize_run_status(status) in TERMINAL_STATUSES


def _validate_request_key(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('request_key must be a string')
    key = value.strip()
    if not key or len(key) > 256 or any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
        raise ValueError('request_key must be 1-256 printable characters')
    return key


def _format_sse_frame(event_name: Optional[str], payload: Dict[str, Any]) -> bytes:
    lines: List[str] = []
    if event_name:
        lines.append(f'event: {event_name}')
    lines.append('data: ' + json.dumps(payload, ensure_ascii=False))
    return ('\n'.join(lines) + '\n\n').encode('utf-8')


_ACK_ONLY_TEXTS = frozenset({'收到', '已收到', '好的', 'ok', 'ack', 'acknowledged'})


def _extract_terminal_from_event(event_name: Optional[str], payload: Dict[str, Any]) -> Optional[str]:
    if not event_name:
        return None
    if event_name == 'run.completed':
        if payload.get('cancelled') or payload.get('interrupted'):
            return 'cancelled'
        if payload.get('failed') or payload.get('unfinished') or payload.get('error'):
            return 'failed'
        if payload.get('ack_only') is True:
            return 'failed'
        for key in ('output', 'text', 'content', 'final_text'):
            if key in payload:
                val = payload.get(key)
                if not isinstance(val, str) or not val.strip():
                    return 'failed'
                if val.strip().lower() in _ACK_ONLY_TEXTS:
                    return 'failed'
                break
        return 'completed'
    if event_name in ('run.cancelled', 'run.interrupted'):
        return 'cancelled'
    if event_name == 'run.failed':
        return 'failed'
    return None


class RunControlError(Exception):
    """Domain error translated to ApiError at the HTTP adapter boundary."""

    def __init__(self, status: int, code: str, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details or {}


class _Subscriber:
    """Per-client SSE subscription cursor into a ManagedRun."""

    def __init__(self, run: 'ManagedRun', after_seq: int = 0, *, is_primary: bool = False):
        self.run = run
        self.after_seq = max(0, int(after_seq))
        self.is_primary = is_primary
        self.queue: 'stdlib_queue.Queue[Optional[Tuple[str, Any]]]' = stdlib_queue.Queue()
        self.closed = False
        self._close_lock = threading.Lock()

    def push(self, kind: str, value: Any) -> None:
        if not self.closed:
            self.queue.put((kind, value))

    def __iter__(self):
        try:
            while True:
                try:
                    item = self.queue.get(timeout=_SSE_KEEPALIVE_SECONDS)
                except stdlib_queue.Empty:
                    if self.closed or self.run.is_finished():
                        break
                    yield b': keepalive\n\n'
                    continue
                if item is None:
                    break
                kind, value = item
                if kind == 'error':
                    raise value
                if kind == 'chunk':
                    yield value
        finally:
            self.close()

    def close(self) -> None:
        with self._close_lock:
            if self.closed:
                return
            self.closed = True
        self.run.detach_subscriber(self)


class RunReservation:
    """Pre-stream active-session reservation visible before POST /chat/stream completes."""

    def __init__(
        self,
        *,
        origin_session_id: str,
        effective_session_id: str,
        session_scope_key: Tuple[str, str, str],
    ) -> None:
        self.origin_session_id = origin_session_id
        self.effective_session_id = effective_session_id
        self.session_scope_key = session_scope_key
        self.run_id: Optional[str] = None
        self.status: str = 'accepted'
        self.raw_status: str = 'starting'
        self.phase: str = 'STARTING'
        self.created_at: float = time.time()
        self.updated_at: float = self.created_at
        self._finished_event = threading.Event()
        self._lock = threading.RLock()
        self.interrupt_request: Optional[Tuple[Dict[str, Any], str, str]] = None

    def is_finished(self) -> bool:
        return self._finished_event.is_set()

    def is_terminal(self) -> bool:
        return False

    def finish(self) -> None:
        self._finished_event.set()

    def request_interrupt(self, auth: Dict[str, Any], sid: str, queue_id: str) -> None:
        with self._lock:
            if self.interrupt_request is None:
                self.interrupt_request = (deepcopy(auth), sid, queue_id)

    def snapshot(self) -> Dict[str, Any]:
        return {
            'run_id': None,
            'session_id': self.effective_session_id,
            'origin_session_id': self.origin_session_id,
            'status': self.status,
            'raw_status': self.raw_status,
            'phase': self.phase,
            'terminal': False,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }


class ManagedRun:
    """Authoritative in-process fanout and lifecycle coordinator for one Hermes run.

    Reads the upstream Hermes SSE response on a dedicated pump thread so that
    client SSE disconnection NEVER closes the upstream stream or interrupts the
    backend run. Multiple subscribers can attach and replay via ``after_seq``.
    """

    def __init__(
        self,
        *,
        origin_session_id: str,
        session_scope_key: Tuple[str, str, str],
        client: Any,
        upstream: Any,
        receipt: Optional[Dict[str, Any]] = None,
        dispatcher: Any = None,
        observer: Any = None,
        on_release: Optional[Callable[['ManagedRun'], None]] = None,
        on_run_id: Optional[Callable[['ManagedRun', str], None]] = None,
        on_reconciled: Optional[Callable[['ManagedRun'], None]] = None,
        initial_run_id: Optional[str] = None,
        source_kind: str = 'session_stream',
        frame_transformer: Optional[Callable[[Optional[str], Dict[str, Any]], Tuple[Optional[str], Dict[str, Any]]]] = None,
    ):
        self.origin_session_id = origin_session_id
        self.effective_session_id = origin_session_id
        self.session_scope_key = session_scope_key
        self.client = client
        self.upstream = upstream
        self.receipt = receipt
        self.dispatcher = dispatcher
        self.observer = observer
        self._on_release = on_release
        self._on_run_id = on_run_id
        self._on_reconciled = on_reconciled
        self.source_kind = source_kind
        self._frame_transformer = frame_transformer

        self._lock = threading.RLock()
        self._finished_event = threading.Event()
        self.run_id: Optional[str] = initial_run_id
        self.message_id: Optional[str] = None
        self.status: str = 'accepted'
        self.raw_status: str = 'queued'
        self.phase: str = 'RUNNING' if initial_run_id else 'STARTING'
        self.error: Optional[str] = None
        self.output: Optional[str] = None
        self.created_at: float = time.time()
        self.updated_at: float = self.created_at
        self.last_seq: int = 0
        self.interrupt_request: Optional[Tuple[Dict[str, Any], str, str]] = None

        # Buffered events: list of (seq, event_name, payload, raw_bytes)
        self._buffer: deque[Tuple[int, Optional[str], Optional[Dict[str, Any]], bytes]] = deque(
            maxlen=_MAX_BUFFERED_EVENTS
        )
        self._preamble: List[bytes] = []
        self._subscribers: List[_Subscriber] = []
        self._fatal_error: Optional[BaseException] = None
        self._pump_thread: Optional[threading.Thread] = None
        self._started = False
        self._upstream_closed = False
        self._released = False
        self._reconciled_notified = False

        if self.receipt:
            dispatch_bytes = _format_sse_frame(
                'dispatch.accepted',
                {
                    'session_id': self.origin_session_id,
                    'op_id': self.receipt['op_id'],
                    'target': self.receipt['target'],
                    'enforcement_mode': self.receipt['enforcement_mode'],
                },
            )
            self._preamble.append(dispatch_bytes)

    def request_interrupt(self, auth: Dict[str, Any], sid: str, queue_id: str) -> None:
        with self._lock:
            if self.interrupt_request is None:
                self.interrupt_request = (deepcopy(auth), sid, queue_id)

    def is_finished(self) -> bool:
        return self._finished_event.is_set()

    def is_terminal(self) -> bool:
        with self._lock:
            return self.status in TERMINAL_STATUSES

    def wait_finished(self, timeout: Optional[float] = None) -> bool:
        return self._finished_event.wait(timeout=timeout)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                'run_id': self.run_id,
                'session_id': self.effective_session_id,
                'origin_session_id': self.origin_session_id,
                'status': self.status,
                'raw_status': self.raw_status,
                'terminal': self.status in TERMINAL_STATUSES,
                'last_seq': self.last_seq,
                'error': self.error,
                'output': self.output,
                'created_at': self.created_at,
                'updated_at': self.updated_at,
                'subscriber_count': len(self._subscribers),
            }

    def start(self) -> 'ManagedRun':
        with self._lock:
            if self._started:
                return self
            self._started = True
            self._pump_thread = threading.Thread(
                target=self._pump_upstream,
                name=f'mimi-run-pump-{self.origin_session_id[:16]}',
                daemon=True,
            )
            self._pump_thread.start()
        return self

    def subscribe(self, *, after_seq: int = 0, is_primary: bool = False) -> _Subscriber:
        sub = _Subscriber(self, after_seq=after_seq, is_primary=is_primary)
        with self._lock:
            if is_primary:
                for chunk in self._preamble:
                    sub.push('chunk', chunk)
            for seq, _name, _payload, raw in self._buffer:
                if seq > sub.after_seq:
                    sub.push('chunk', raw)
            if self._fatal_error is not None:
                if is_primary:
                    sub.push('error', self._fatal_error)
                sub.push('eof', None)
                sub.queue.put(None)
            elif self._finished_event.is_set():
                sub.queue.put(None)
            else:
                self._subscribers.append(sub)
        return sub

    def detach_subscriber(self, sub: _Subscriber) -> None:
        with self._lock:
            with suppress(ValueError):
                self._subscribers.remove(sub)
        # Crucially: detaching a subscriber NEVER closes self.upstream or interrupts the run!

    def publish_control_event(self, event_name: str, payload: Dict[str, Any]) -> None:
        """Broadcast a backend-confirmed control event (e.g. run.stopping / run.steered)."""
        with self._lock:
            if self._finished_event.is_set():
                return
            self.last_seq += 1
            seq = self.last_seq
            enriched = {
                'session_id': self.effective_session_id,
                'origin_session_id': self.origin_session_id,
                'run_id': self.run_id,
                'seq': seq,
                **payload,
            }
            raw = _format_sse_frame(event_name, enriched)
            self._buffer.append((seq, event_name, enriched, raw))
            self.updated_at = time.time()
            if event_name == 'run.stopping' and self.status not in TERMINAL_STATUSES:
                self.status = 'stopping'
                self.raw_status = 'stopping'
                self.phase = 'STOPPING'
            for sub in list(self._subscribers):
                sub.push('chunk', raw)

    def publish_collab_event(self, event_type: str, envelope: Dict[str, Any]) -> bool:
        """Broadcast a canonical mimi-ui/1 collaboration event onto this active run's SSE stream."""
        if event_type not in COLLAB_EVENT_TYPES or not isinstance(envelope, dict):
            return False
        with self._lock:
            if self._finished_event.is_set():
                return False
            self.last_seq += 1
            seq = self.last_seq
            eff_run_id = envelope.get('run_id') or self.run_id or ''
            eff_session_id = str(envelope.get('session_id') or self.effective_session_id or self.origin_session_id)
            eff_origin_sid = str(envelope.get('origin_session_id') or self.origin_session_id or eff_session_id)
            eff_msg_id = str(
                envelope.get('message_id')
                or self.message_id
                or (f'{eff_run_id}:msg' if eff_run_id else 'collab:msg')
            )
            state_rev = envelope.get('state_revision')
            inner_payload = envelope.get('payload') if isinstance(envelope.get('payload'), dict) else {}
            frame: Dict[str, Any] = {
                'contract': 'mimi-ui/1',
                'type': event_type,
                'session_id': eff_session_id,
                'origin_session_id': eff_origin_sid,
                'message_id': eff_msg_id,
                'run_id': eff_run_id,
                'state_revision': str(state_rev if state_rev is not None else '1'),
                'seq': seq,
                'payload': deepcopy(inner_payload),
            }
            out_event: Optional[str] = event_type
            if self._frame_transformer is not None:
                out_event, frame = self._frame_transformer(event_type, frame)
            raw = _format_sse_frame(out_event, frame)
            self._buffer.append((seq, out_event, frame, raw))
            self.updated_at = time.time()
            for sub in list(self._subscribers):
                sub.push('chunk', raw)
            return True

    def record_status(self, status: str, *, raw_status: Optional[str] = None, error: Optional[str] = None,
                      output: Optional[str] = None, session_id: Optional[str] = None) -> None:
        canonical = normalize_run_status(status)
        deferred_release = False
        deferred_reconciled = False
        with self._lock:
            if self.status in TERMINAL_STATUSES and canonical not in TERMINAL_STATUSES:
                return
            self.status = canonical
            if canonical in TERMINAL_STATUSES:
                self.phase = 'TERMINAL'
            elif canonical == 'stopping':
                self.phase = 'STOPPING'
            elif canonical == 'running':
                self.phase = 'RUNNING'
            elif canonical == 'unknown':
                self.phase = 'UNKNOWN'
            if raw_status is not None:
                self.raw_status = str(raw_status)
            elif canonical != 'unknown':
                self.raw_status = canonical
            if error is not None:
                self.error = error
            if output is not None:
                self.output = output
            if session_id:
                self.effective_session_id = session_id
            self.updated_at = time.time()
            if self._finished_event.is_set() and canonical in TERMINAL_STATUSES:
                if not self._released:
                    self._released = True
                    deferred_release = True
                elif not self._reconciled_notified:
                    self._reconciled_notified = True
                    deferred_reconciled = True
        if deferred_release and self._on_release is not None:
            with suppress(Exception):
                self._on_release(self)
        elif deferred_reconciled and self._on_reconciled is not None:
            with suppress(Exception):
                self._on_reconciled(self)

    def _emit_frame(self, seq: int, event_name: Optional[str], payload: Optional[Dict[str, Any]], raw: bytes) -> None:
        with self._lock:
            self._buffer.append((seq, event_name, payload, raw))
            self.updated_at = time.time()
            for sub in list(self._subscribers):
                sub.push('chunk', raw)

    def _close_upstream(self) -> None:
        if self._upstream_closed:
            return
        self._upstream_closed = True
        with suppress(Exception):
            self.upstream.close()

    def _finalize_pump(self, fatal: Optional[BaseException] = None) -> None:
        self._close_upstream()
        final_run: Dict[str, Any] = {}
        try:
            need_readback = bool(self.receipt) or not self.is_terminal()
            if need_readback and self.run_id and self.client is not None:
                try:
                    final_run = self.client.open('GET', '/v1/runs/' + escaped(self.run_id))
                except Exception:
                    final_run = {}
            if isinstance(final_run, dict) and final_run.get('status'):
                norm = normalize_run_status(final_run.get('status'), payload=final_run)
                self.record_status(
                    norm,
                    raw_status=str(final_run.get('status')),
                    error=final_run.get('error'),
                    output=final_run.get('output') if isinstance(final_run.get('output'), str) else None,
                    session_id=final_run.get('session_id'),
                )
            elif not self.is_terminal() and self.status != 'stopping':
                self.record_status('unknown')

            if self.receipt and self.dispatcher is not None:
                if self.run_id:
                    if final_run.get('status') in ('completed', 'cancelled', 'failed', 'interrupted'):
                        try:
                            history = self.client.open('GET', '/api/sessions/' + escaped(self.origin_session_id) + '/messages')
                            self.receipt['message_refs'] = tuple(
                                'ui26:message:'
                                + json.dumps(
                                    {
                                        'session_id': history['session_id'],
                                        'message_id': m['id'],
                                        'target': self.receipt['target'],
                                    },
                                    sort_keys=True,
                                )
                                for m in history.get('data', [])
                                if m.get('role') == 'assistant'
                                and m.get('id') is not None
                                and str(m['id']) not in self.receipt.get('before_ids', set())
                            )
                        except Exception:
                            pass
                    self.dispatcher.complete(self.receipt, final_run)
                else:
                    self.dispatcher.unknown(self.receipt)
        finally:
            try:
                if self.observer is not None:
                    self.observer.close()
            finally:
                should_release = False
                with self._lock:
                    if fatal is not None:
                        self._fatal_error = fatal
                    self._finished_event.set()
                    subs = list(self._subscribers)
                    self._subscribers.clear()
                    # AWC-3: never release active slot while run is still stopping.
                    if self.status != 'stopping' and not self._released:
                        self._released = True
                        should_release = True
                # Release lock / notify controller BEFORE waking subscribers so
                # synchronous callers iterating the stream immediately see locks released.
                if should_release and self._on_release is not None:
                    with suppress(Exception):
                        self._on_release(self)
                for sub in subs:
                    if fatal is not None and sub.is_primary:
                        sub.push('error', fatal)
                    sub.queue.put(None)

    def _pump_upstream(self) -> None:
        fatal: Optional[BaseException] = None
        try:
            name: Optional[str] = None
            data_lines: List[bytes] = []
            frame_lines: List[bytes] = []
            size = 0
            while True:
                line = self.upstream.readline(_SSE_LINE_LIMIT + 1)
                if not line:
                    if frame_lines:
                        raw = b''.join(frame_lines)
                        self._emit_frame(self.last_seq, name, None, raw)
                    break
                size += len(line)
                if len(line) > _SSE_LINE_LIMIT or size > _SSE_FRAME_LIMIT:
                    raise RunControlError(502, 'HERMES_PROTOCOL', 'Session SSE frame exceeds limit')
                frame_lines.append(line)
                if line.startswith(b'event:'):
                    name = line[6:].strip().decode('utf-8', errors='replace')
                elif line.startswith(b'data:'):
                    data_lines.append(line[5:].strip())
                if not line.strip():
                    payload: Optional[Dict[str, Any]] = None
                    if data_lines:
                        payload = json.loads(b'\n'.join(data_lines))
                        if not isinstance(payload, dict):
                            payload = {}
                        # For /v1/runs/{id}/events frames, event name may live in payload["event"]
                        if not name and isinstance(payload.get('event'), str):
                            name = payload['event']
                        rid = payload.get('run_id')
                        if rid:
                            with self._lock:
                                if self.run_id and rid != self.run_id:
                                    raise RunControlError(502, 'HERMES_PROTOCOL', 'Run identity changed within a stream')
                                first_seen = self.run_id is None
                                self.run_id = rid
                            if first_seen and self._on_run_id is not None:
                                self._on_run_id(self, rid)
                            if name == 'run.started' and self.receipt and self.dispatcher is not None:
                                self.dispatcher.started(self.receipt, rid)
                        if payload.get('session_id'):
                            with self._lock:
                                self.effective_session_id = str(payload['session_id'])
                        msg_id = payload.get('stream_message_id') or payload.get('message_id')
                        if not msg_id and isinstance(payload.get('native_message_identity'), dict):
                            msg_id = payload['native_message_identity'].get('stream_message_id')
                        if isinstance(msg_id, str) and msg_id.strip():
                            with self._lock:
                                self.message_id = msg_id.strip()
                        transformed = False
                        if self._frame_transformer is not None:
                            name, payload = self._frame_transformer(name, payload)
                            transformed = True
                        if name == 'run.started':
                            self.record_status('running', raw_status='running')
                        elif name == 'run.stopping':
                            self.record_status('stopping', raw_status='stopping')
                        elif name == 'error':
                            self.record_status('failed', raw_status='failed', error=str(payload.get('message') or 'Run failed'))
                        else:
                            term = _extract_terminal_from_event(name, payload)
                            if term is not None:
                                self.record_status(
                                    term,
                                    raw_status=term,
                                    error=payload.get('error') or payload.get('reason'),
                                    output=payload.get('output') if isinstance(payload.get('output'), str) else None,
                                )
                        # Publish to U13 observer BEFORE broadcasting frame separator to subscribers!
                        if self.observer is not None:
                            self.observer.publish(name, payload)
                    else:
                        transformed = False
                    with self._lock:
                        raw_seq = payload.get('seq') if isinstance(payload, dict) else None
                        if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq > self.last_seq:
                            self.last_seq = raw_seq
                        else:
                            self.last_seq += 1
                        seq = self.last_seq
                    raw = _format_sse_frame(name, payload) if (transformed and isinstance(payload, dict)) else b''.join(frame_lines)
                    self._emit_frame(seq, name, payload, raw)
                    name = None
                    data_lines = []
                    frame_lines = []
                    size = 0
        except BaseException as exc:
            fatal = exc
        finally:
            self._finalize_pump(fatal)


class SessionQueueManager:
    """Server-authoritative ordered pending queue per (principal, profile, session_id)."""

    def __init__(self, *, state_dir: Optional[Union[str, Path]] = None) -> None:
        self._lock = threading.RLock()
        self._queues: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        self._idempotency: Dict[Tuple[str, str, str, str], Tuple[str, Dict[str, Any]]] = {}
        self._reconcile_state: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self._state_path: Optional[Path] = (
            (Path(state_dir) / 'session_queues.json') if state_dir is not None else None
        )
        if self._state_path is not None:
            self._load_locked()

    def _load_locked(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise RunControlError(500, 'QUEUE_STATE_CORRUPTED', f'Corrupt queue state file: {exc}') from exc
        if not isinstance(raw, dict):
            raise RunControlError(500, 'QUEUE_STATE_CORRUPTED', 'Queue state payload must be a JSON object')
        queues_list = raw.get('queues')
        idem_list = raw.get('idempotency')
        recon_list = raw.get('reconcile_state')
        if not isinstance(queues_list, list) or not isinstance(idem_list, list) or not isinstance(recon_list, list):
            raise RunControlError(500, 'QUEUE_STATE_CORRUPTED', 'Queue state schema fields must be lists')
        loaded_queues: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for entry in queues_list:
            if not isinstance(entry, dict) or not isinstance(entry.get('scope'), list) or len(entry['scope']) != 3 or not isinstance(entry.get('items'), list):
                raise RunControlError(500, 'QUEUE_STATE_CORRUPTED', 'Invalid queue entry in state file')
            scope = (str(entry['scope'][0]), str(entry['scope'][1]), str(entry['scope'][2]))
            loaded_queues[scope] = [dict(i) for i in entry['items'] if isinstance(i, dict)]
        loaded_idem: Dict[Tuple[str, str, str, str], Tuple[str, Dict[str, Any]]] = {}
        for entry in idem_list:
            if not isinstance(entry, dict) or not isinstance(entry.get('key'), list) or len(entry['key']) != 4 or not isinstance(entry.get('fingerprint'), str) or not isinstance(entry.get('item'), dict):
                raise RunControlError(500, 'QUEUE_STATE_CORRUPTED', 'Invalid idempotency entry in state file')
            k = (str(entry['key'][0]), str(entry['key'][1]), str(entry['key'][2]), str(entry['key'][3]))
            loaded_idem[k] = (entry['fingerprint'], dict(entry['item']))
        loaded_recon: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        for entry in recon_list:
            if not isinstance(entry, dict) or not isinstance(entry.get('scope'), list) or len(entry['scope']) != 3 or not isinstance(entry.get('state'), dict):
                raise RunControlError(500, 'QUEUE_STATE_CORRUPTED', 'Invalid reconcile entry in state file')
            scope = (str(entry['scope'][0]), str(entry['scope'][1]), str(entry['scope'][2]))
            loaded_recon[scope] = dict(entry['state'])
        self._queues = loaded_queues
        self._idempotency = loaded_idem
        self._reconcile_state = loaded_recon

    def _save_locked(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            'schema': 'v18-session-queues/1',
            'updated_at': time.time(),
            'queues': [
                {'scope': list(scope), 'items': items}
                for scope, items in self._queues.items()
            ],
            'idempotency': [
                {'key': list(k), 'fingerprint': fp, 'item': item}
                for k, (fp, item) in self._idempotency.items()
            ],
            'reconcile_state': [
                {'scope': list(scope), 'state': st}
                for scope, st in self._reconcile_state.items()
            ],
        }
        tmp_path = self._state_path.with_name(f'.{self._state_path.name}.{uuid.uuid4().hex[:8]}.tmp')
        raw = json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._state_path)
            os.chmod(self._state_path, 0o600)
        except Exception:
            with suppress(OSError):
                tmp_path.unlink()
            raise

    @staticmethod
    def _fingerprint(
        text: str,
        attachments: List[Any],
        mode: str,
        extras: Dict[str, Any],
        turn_context_snapshot: Optional[Dict[str, Any]] = None,
    ) -> str:
        payload: Dict[str, Any] = {'text': text, 'attachments': attachments, 'mode': mode, 'extras': extras}
        if turn_context_snapshot is not None:
            stable_snap = {k: v for k, v in turn_context_snapshot.items() if k != 'frozen_at'}
            payload['turn_context_snapshot'] = stable_snap
        return json.dumps(
            payload,
            sort_keys=True,
            separators=(',', ':'),
            ensure_ascii=False,
        )

    def _scope_items(self, scope: Tuple[str, str, str]) -> List[Dict[str, Any]]:
        return self._queues.setdefault(scope, [])

    def _prune_locked(self, items: List[Dict[str, Any]]) -> None:
        if len(items) <= _MAX_QUEUE_HISTORY:
            return
        kept: List[Dict[str, Any]] = []
        settled = [i for i in items if i['status'] != 'queued']
        drop_count = max(0, len(items) - _MAX_QUEUE_HISTORY)
        dropped_ids = {i['queue_id'] for i in settled[:drop_count]}
        for item in items:
            if item['queue_id'] not in dropped_ids:
                kept.append(item)
        items[:] = kept

    def list_items(self, scope: Tuple[str, str, str]) -> List[Dict[str, Any]]:
        with self._lock:
            return [deepcopy(item) for item in self._queues.get(scope, [])]

    def pending_count(self, scope: Tuple[str, str, str]) -> int:
        with self._lock:
            return sum(1 for item in self._queues.get(scope, []) if item['status'] == 'queued')

    def enqueue(
        self,
        scope: Tuple[str, str, str],
        *,
        session_id: str,
        text: str,
        attachments: Optional[List[Any]] = None,
        mode: str = 'queue',
        request_key: Optional[str] = None,
        extras: Optional[Dict[str, Any]] = None,
        turn_context_snapshot: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Dict[str, Any], bool]:
        """Enqueue a pending turn. Returns ``(item, replayed)``."""
        if mode not in QUEUE_MODES:
            raise RunControlError(400, 'INVALID_QUEUE_MODE', 'mode must be "queue" or "interrupt"')
        clean_attachments = list(attachments or [])
        if (not isinstance(text, str) or not text.strip()) and not clean_attachments:
            raise RunControlError(400, 'EMPTY_MESSAGE', 'Nonempty text or attachments required')
        text_val = text if isinstance(text, str) else ''
        try:
            clean_key = _validate_request_key(request_key)
        except ValueError as exc:
            raise RunControlError(400, 'INVALID_REQUEST_KEY', str(exc)) from exc
        extras_copy = deepcopy(extras or {})
        snapshot_copy = deepcopy(turn_context_snapshot) if turn_context_snapshot is not None else None
        fp = self._fingerprint(text_val, clean_attachments, mode, extras_copy, snapshot_copy)

        with self._lock:
            if clean_key is not None:
                idem_key = (*scope, clean_key)
                existing = self._idempotency.get(idem_key)
                if existing is not None:
                    prev_fp, prev_item = existing
                    if prev_fp != fp:
                        raise RunControlError(
                            409,
                            'IDEMPOTENCY_CONFLICT',
                            'request_key was already used with different queue item parameters',
                        )
                    return deepcopy(prev_item), True

            reconcile = self._reconcile_state.get(scope)
            item: Dict[str, Any] = {
                'queue_id': f'q_{uuid.uuid4().hex[:16]}',
                'session_id': session_id,
                'text': text_val,
                'attachments': clean_attachments,
                'mode': mode,
                'status': 'queued',
                'created_at': time.time(),
                'request_key': clean_key,
                'dispatched_run_id': None,
                'error': None,
                **({'waiting_reason': reconcile['waiting_reason'], 'reconcile_run_id': reconcile.get('run_id')} if reconcile else {}),
                **extras_copy,
                **({'turn_context_snapshot': snapshot_copy} if snapshot_copy is not None else {}),
            }
            items = self._scope_items(scope)
            if mode == 'interrupt':
                # Insert ahead of non-interrupt queued items so interrupt takes next turn.
                insert_at = len(items)
                for idx, cur in enumerate(items):
                    if cur['status'] == 'queued' and cur.get('mode') != 'interrupt':
                        insert_at = idx
                        break
                items.insert(insert_at, item)
            else:
                items.append(item)
            self._prune_locked(items)
            if clean_key is not None:
                self._idempotency[(*scope, clean_key)] = (fp, item)
            self._save_locked()
            return deepcopy(item), False

    def cancel(self, scope: Tuple[str, str, str], queue_id: str) -> Dict[str, Any]:
        with self._lock:
            items = self._queues.get(scope, [])
            for item in items:
                if item['queue_id'] == queue_id:
                    if item['status'] == 'queued':
                        item['status'] = 'cancelled'
                        item['cancelled_at'] = time.time()
                        self._save_locked()
                        return deepcopy(item)
                    if item['status'] == 'cancelled':
                        return deepcopy(item)
                    raise RunControlError(
                        409,
                        'QUEUE_ITEM_ALREADY_DISPATCHED',
                        f'Queue item {queue_id} is already {item["status"]}',
                        {'item': deepcopy(item)},
                    )
            raise RunControlError(404, 'QUEUE_ITEM_NOT_FOUND', f'Queue item not found: {queue_id}')

    def cancel_all_queued(self, scope: Tuple[str, str, str]) -> List[Dict[str, Any]]:
        now = time.time()
        cancelled: List[Dict[str, Any]] = []
        with self._lock:
            for item in self._queues.get(scope, []):
                if item['status'] == 'queued':
                    item['status'] = 'cancelled'
                    item['cancelled_at'] = now
                    cancelled.append(deepcopy(item))
            if cancelled:
                self._save_locked()
        return cancelled

    def mark_waiting_reconcile(
        self,
        scope: Tuple[str, str, str],
        *,
        reason: str = 'WAITING_PREVIOUS_RUN_RECONCILE',
        previous_run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            state = {
                'waiting_reason': reason,
                'run_id': previous_run_id,
                'updated_at': time.time(),
            }
            self._reconcile_state[scope] = state
            for item in self._queues.get(scope, []):
                if item['status'] == 'queued':
                    item['waiting_reason'] = reason
                    if previous_run_id is not None:
                        item['reconcile_run_id'] = previous_run_id
            self._save_locked()
            return deepcopy(state)

    def clear_waiting_reconcile(self, scope: Tuple[str, str, str]) -> None:
        with self._lock:
            removed = self._reconcile_state.pop(scope, None)
            changed = removed is not None
            for item in self._queues.get(scope, []):
                if item['status'] == 'queued' and item.get('waiting_reason') == 'WAITING_PREVIOUS_RUN_RECONCILE':
                    item.pop('waiting_reason', None)
                    item.pop('reconcile_run_id', None)
                    changed = True
            if changed:
                self._save_locked()

    def get_reconcile_state(self, scope: Tuple[str, str, str]) -> Optional[Dict[str, Any]]:
        with self._lock:
            state = self._reconcile_state.get(scope)
            return deepcopy(state) if state is not None else None

    def pop_next_for_dispatch(self, scope: Tuple[str, str, str]) -> Optional[Dict[str, Any]]:
        """Atomically claim the next queued item in FIFO order for dispatch."""
        with self._lock:
            if scope in self._reconcile_state:
                return None
            for item in self._queues.get(scope, []):
                if item['status'] == 'queued':
                    item['status'] = 'dispatched'
                    item['dispatched_at'] = time.time()
                    item.pop('waiting_reason', None)
                    item.pop('reconcile_run_id', None)
                    self._save_locked()
                    return deepcopy(item)
        return None

    def mark_dispatched_run(self, scope: Tuple[str, str, str], queue_id: str, run_id: Optional[str]) -> None:
        with self._lock:
            for item in self._queues.get(scope, []):
                if item['queue_id'] == queue_id:
                    item['dispatched_run_id'] = run_id
                    self._save_locked()
                    return

    def mark_dispatch_failed(self, scope: Tuple[str, str, str], queue_id: str, error: str) -> None:
        with self._lock:
            for item in self._queues.get(scope, []):
                if item['queue_id'] == queue_id:
                    item['status'] = 'failed'
                    item['error'] = error
                    self._save_locked()
                    return


class RunController:
    """Backend run-control authority coordinating runs, stop/steer/events, and queues."""

    def __init__(
        self,
        *,
        worker_stopper: Optional[Callable[[Dict[str, Any], str, str, str], Dict[str, Any]]] = None,
        task_tree_stopper: Optional[Callable[[Dict[str, Any], str, str, Optional[str]], Dict[str, Any]]] = None,
        state_dir: Optional[Union[str, Path]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._runs_by_id: Dict[str, ManagedRun] = {}
        self._run_order: deque[str] = deque()
        self._active_by_scope: Dict[Tuple[str, str, str], ManagedRun] = {}
        self._stop_receipts: Dict[Tuple[str, str, str, str, str], Tuple[Tuple[str, Optional[str]], Dict[str, Any]]] = {}
        self._steer_receipts: Dict[Tuple[str, str, str, str, str], Tuple[str, Dict[str, Any]]] = {}
        self.queues = SessionQueueManager(state_dir=state_dir)
        self.worker_stopper = worker_stopper
        self.task_tree_stopper = task_tree_stopper

    def reserve_active(
        self,
        *,
        origin_session_id: str,
        effective_session_id: Optional[str] = None,
        session_scope_key: Tuple[str, str, str],
    ) -> RunReservation:
        reservation = RunReservation(
            origin_session_id=origin_session_id,
            effective_session_id=effective_session_id or origin_session_id,
            session_scope_key=session_scope_key,
        )
        with self._lock:
            self._active_by_scope[session_scope_key] = reservation  # type: ignore[assignment]
        return reservation

    def register_run(self, managed: ManagedRun) -> ManagedRun:
        with self._lock:
            previous = self._active_by_scope.get(managed.session_scope_key)
            if isinstance(previous, RunReservation):
                if previous.interrupt_request is not None and managed.interrupt_request is None:
                    managed.interrupt_request = previous.interrupt_request
                previous.finish()
            self._active_by_scope[managed.session_scope_key] = managed
            if managed.run_id:
                self._index_run_locked(managed, managed.run_id)
        return managed

    def _index_run_locked(self, managed: ManagedRun, run_id: str) -> None:
        if run_id not in self._runs_by_id:
            self._run_order.append(run_id)
        self._runs_by_id[run_id] = managed
        while len(self._run_order) > _MAX_RETAINED_RUNS:
            oldest = self._run_order[0]
            candidate = self._runs_by_id.get(oldest)
            if candidate is not None and not candidate.is_finished():
                break
            self._run_order.popleft()
            self._runs_by_id.pop(oldest, None)

    def bind_run_id(self, managed: ManagedRun, run_id: str) -> None:
        with self._lock:
            self._index_run_locked(managed, run_id)

    def release_active(self, managed: Any) -> bool:
        with self._lock:
            if getattr(managed, 'status', None) == 'stopping' and not managed.is_terminal():
                return False
            if isinstance(managed, RunReservation):
                managed.finish()
            if self._active_by_scope.get(managed.session_scope_key) is managed:
                self._active_by_scope.pop(managed.session_scope_key, None)
                return True
            return False

    def get_run(self, run_id: str) -> Optional[ManagedRun]:
        with self._lock:
            return self._runs_by_id.get(run_id)

    @staticmethod
    def _is_active_slot(managed: Any) -> bool:
        if managed is None:
            return False
        if not managed.is_finished():
            return True
        return getattr(managed, 'status', None) == 'stopping' and not managed.is_terminal()

    def active_run_for_scope(self, scope_key: Tuple[str, str, str]) -> Optional[ManagedRun]:
        with self._lock:
            managed = self._active_by_scope.get(scope_key)
            if self._is_active_slot(managed):
                return managed
            return None

    def active_run_for_session(self, principal: str, profile: str, session_id: str) -> Optional[ManagedRun]:
        with self._lock:
            for (base_url, prof, sid), managed in self._active_by_scope.items():
                if prof == str(profile) and (sid == session_id or managed.origin_session_id == session_id or managed.effective_session_id == session_id):
                    if self._is_active_slot(managed):
                        return managed
            return None

    def publish_collab_event(self, event_type: str, envelope: Dict[str, Any]) -> bool:
        """Route a canonical mimi-ui/1 collaboration event to its active ManagedRun SSE stream."""
        if event_type not in COLLAB_EVENT_TYPES or not isinstance(envelope, dict):
            return False
        run_id = envelope.get('run_id')
        target: Optional[ManagedRun] = None
        with self._lock:
            if isinstance(run_id, str) and run_id:
                candidate = self._runs_by_id.get(run_id)
                if candidate is not None and not candidate.is_finished():
                    target = candidate
            if target is None:
                cand_sids = {
                    str(v)
                    for v in (envelope.get('origin_session_id'), envelope.get('session_id'))
                    if isinstance(v, str) and v
                }
                if cand_sids:
                    for (_base, _prof, sid), managed in self._active_by_scope.items():
                        if not isinstance(managed, ManagedRun) or managed.is_finished():
                            continue
                        if sid in cand_sids or managed.origin_session_id in cand_sids or managed.effective_session_id in cand_sids:
                            if not run_id or managed.run_id in (None, run_id):
                                target = managed
                                break
        if target is None:
            return False
        return target.publish_collab_event(event_type, envelope)

    def read_authoritative_run(self, client: Any, sid: str, rid: str) -> Dict[str, Any]:
        """Read run status from Hermes /v1/runs/{rid} and verify session ownership."""
        run = client.open('GET', '/v1/runs/' + escaped(rid))
        if not isinstance(run, dict):
            raise RunControlError(502, 'HERMES_PROTOCOL', 'Invalid Hermes run status payload')
        if not getattr(client, 'session_bound_runs', False):
            run_sid = run.get('session_id')
            if run_sid and run_sid != sid:
                effective = client.open('GET', '/api/sessions/' + escaped(sid) + '/messages').get('session_id')
                if run_sid not in (sid, effective):
                    raise RunControlError(403, 'RUN_FORBIDDEN', 'Run does not belong to the authorized session lineage')
        return run

    def _verify_managed_session(self, managed: ManagedRun, sid: str, client: Any) -> None:
        if sid in (managed.origin_session_id, managed.effective_session_id):
            return
        if not getattr(client, 'session_bound_runs', False):
            effective = client.open('GET', '/api/sessions/' + escaped(sid) + '/messages').get('session_id')
            if effective in (managed.origin_session_id, managed.effective_session_id):
                return
        raise RunControlError(403, 'RUN_FORBIDDEN', 'Run does not belong to the authorized session lineage')

    def stop_run(
        self,
        *,
        auth: Dict[str, Any],
        client: Any,
        sid: str,
        rid: str,
        scope: str = 'current_turn',
        target_id: Optional[str] = None,
        request_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Idempotent, session/run-scoped stop with authoritative terminal readback."""
        if scope not in STOP_SCOPES:
            raise RunControlError(400, 'INVALID_STOP_SCOPE', 'scope must be current_turn, worker, or task_tree')
        if scope == 'worker':
            if not isinstance(target_id, str) or not target_id.strip():
                raise RunControlError(400, 'TARGET_ID_REQUIRED', 'worker stop scope requires a non-empty target_id')
            target_id = target_id.strip()
        elif target_id is not None:
            if not isinstance(target_id, str) or not target_id.strip():
                raise RunControlError(400, 'INVALID_TARGET_ID', 'target_id must be a non-empty string when provided')
            target_id = target_id.strip()

        try:
            clean_key = _validate_request_key(request_key)
        except ValueError as exc:
            raise RunControlError(400, 'INVALID_REQUEST_KEY', str(exc)) from exc

        principal = str(auth.get('principal') or '')
        profile = str(auth.get('profile') or '')
        idem_id = (principal, profile, sid, rid, clean_key) if clean_key else None
        req_sig = (scope, target_id)

        if idem_id is not None:
            with self._lock:
                existing = self._stop_receipts.get(idem_id)
                if existing is not None:
                    prev_sig, prev_receipt = existing
                    if prev_sig != req_sig:
                        raise RunControlError(
                            409,
                            'IDEMPOTENCY_CONFLICT',
                            'request_key was already used with a different stop scope or target_id',
                        )
                    # If previous receipt was already terminal, replay it directly.
                    if prev_receipt.get('terminal'):
                        return {**deepcopy(prev_receipt), 'idempotent_replay': True}

        managed = self.get_run(rid)
        if managed is not None:
            self._verify_managed_session(managed, sid, client)

        # Read authoritative current status first to detect completion-vs-stop races
        # and to enforce session ownership even when the run is not in local memory.
        pre_run: Optional[Dict[str, Any]] = None
        pre_error: Optional[Exception] = None
        try:
            pre_run = self.read_authoritative_run(client, sid, rid)
        except RunControlError:
            raise
        except Exception as exc:
            pre_error = exc

        if pre_run is None and managed is None:
            status_code = getattr(pre_error, 'status', None)
            if status_code == 404:
                raise RunControlError(404, 'RUN_NOT_FOUND', f'Run not found: {rid}')
            if status_code == 403:
                raise RunControlError(403, 'RUN_FORBIDDEN', 'Run does not belong to the authorized session lineage')
            receipt = {
                'run_id': rid,
                'session_id': sid,
                'scope': scope,
                'status': 'unknown',
                'terminal': False,
                'error': str(pre_error or 'Unable to read authoritative run status'),
                'external_effects_reverted': False,
                **({'target_id': target_id} if target_id else {}),
            }
            return self._store_stop_receipt(idem_id, req_sig, receipt)

        # Scope = worker: target only the named worker/subagent; do NOT cancel the parent turn!
        if scope == 'worker':
            return self._stop_worker_scope(
                auth=auth,
                client=client,
                sid=sid,
                rid=rid,
                target_id=target_id or '',
                pre_run=pre_run,
                idem_id=idem_id,
                req_sig=req_sig,
            )

        # For current_turn and task_tree: if authoritative readback is ALREADY terminal,
        # converge honestly to that terminal status (completion-vs-stop race resolution).
        if pre_run is not None:
            pre_status = normalize_run_status(pre_run.get('status'), payload=pre_run)
            if pre_status in TERMINAL_STATUSES:
                if managed is not None:
                    managed.record_status(pre_status, raw_status=str(pre_run.get('status')), error=pre_run.get('error'))
                receipt = {
                    'run_id': rid,
                    'session_id': str(pre_run.get('session_id') or sid),
                    'scope': scope,
                    'status': pre_status,
                    'terminal': True,
                    'external_effects_reverted': False,
                    **({'error': pre_run['error']} if pre_run.get('error') else {}),
                    **({'target_id': target_id} if target_id else {}),
                }
                return self._store_stop_receipt(idem_id, req_sig, receipt)

        # Issue native Hermes POST /v1/runs/{rid}/stop.
        stop_body: Dict[str, Any] = {'scope': scope}
        if target_id:
            stop_body['target_id'] = target_id

        stop_response: Optional[Dict[str, Any]] = None
        stop_error: Optional[Exception] = None
        try:
            stop_response = client.open('POST', '/v1/runs/' + escaped(rid) + '/stop', stop_body)
        except Exception as exc:
            stop_error = exc

        # Optional host-side task_tree hook (e.g. orchestration/workshop descendants).
        tree_result: Optional[Dict[str, Any]] = None
        if scope == 'task_tree' and callable(self.task_tree_stopper):
            try:
                tree_result = self.task_tree_stopper(auth, sid, rid, target_id)
            except Exception as exc:
                tree_result = {'error': str(exc)}

        # Always reconcile with authoritative readback to resolve completion-vs-stop races
        # and startup-window 409 run_not_active responses.
        post_run: Optional[Dict[str, Any]] = None
        post_error: Optional[Exception] = None
        try:
            post_run = self.read_authoritative_run(client, sid, rid)
        except Exception as exc:
            post_error = exc

        final_status = 'unknown'
        final_error: Optional[str] = None
        effective_sid = sid

        if isinstance(post_run, dict) and post_run.get('status'):
            effective_sid = str(post_run.get('session_id') or sid)
            post_norm = normalize_run_status(post_run.get('status'), payload=post_run)
            if post_norm in TERMINAL_STATUSES:
                final_status = post_norm
                final_error = post_run.get('error')
            elif isinstance(stop_response, dict) and stop_response.get('status'):
                stop_norm = normalize_run_status(stop_response.get('status'), payload=stop_response)
                final_status = stop_norm if stop_norm in TERMINAL_STATUSES or stop_norm == 'stopping' else post_norm
            else:
                final_status = post_norm
        elif isinstance(stop_response, dict) and stop_response.get('status'):
            final_status = normalize_run_status(stop_response.get('status'), payload=stop_response)
            effective_sid = str(stop_response.get('session_id') or sid)
            final_error = stop_response.get('error')
        elif managed is not None and managed.is_terminal():
            snap = managed.snapshot()
            final_status = snap['status']
            effective_sid = snap['session_id']
            final_error = snap['error']
        else:
            final_status = 'unknown'
            final_error = str(stop_error or post_error or 'Stop outcome unknown; read back run status')

        if stop_error is not None and final_status not in TERMINAL_STATUSES and final_status != 'stopping':
            final_error = final_error or str(stop_error)

        if managed is not None:
            if final_status == 'stopping':
                managed.publish_control_event('run.stopping', {'scope': scope, **({'target_id': target_id} if target_id else {})})
            elif final_status in TERMINAL_STATUSES:
                managed.record_status(final_status, error=final_error)

        receipt = {
            'run_id': rid,
            'session_id': effective_sid,
            'scope': scope,
            'status': final_status,
            'terminal': final_status in TERMINAL_STATUSES,
            'external_effects_reverted': False,
            **({'error': final_error} if final_error else {}),
            **({'target_id': target_id} if target_id else {}),
            **({'task_tree': tree_result} if isinstance(tree_result, dict) else {}),
        }
        return self._store_stop_receipt(idem_id, req_sig, receipt)

    def _stop_worker_scope(
        self,
        *,
        auth: Dict[str, Any],
        client: Any,
        sid: str,
        rid: str,
        target_id: str,
        pre_run: Optional[Dict[str, Any]],
        idem_id: Optional[Tuple[str, str, str, str, str]],
        req_sig: Tuple[str, Optional[str]],
    ) -> Dict[str, Any]:
        parent_status = (
            normalize_run_status(pre_run.get('status'), payload=pre_run)
            if isinstance(pre_run, dict)
            else 'unknown'
        )
        if callable(self.worker_stopper):
            result = self.worker_stopper(auth, sid, rid, target_id)
            w_status = normalize_run_status(result.get('status') if isinstance(result, dict) else 'unknown')
            receipt = {
                'run_id': rid,
                'session_id': sid,
                'scope': 'worker',
                'target_id': target_id,
                'status': w_status,
                'terminal': w_status in TERMINAL_STATUSES,
                'parent_run_status': parent_status,
                'external_effects_reverted': False,
                **({'error': result['error']} if isinstance(result, dict) and result.get('error') else {}),
            }
            return self._store_stop_receipt(idem_id, req_sig, receipt)

        # Forward to Hermes /v1/runs/{rid}/stop with explicit worker scope so
        # native_turn_entry can target delegate_tool_registry.interrupt_subagent(target_id).
        try:
            resp = client.open(
                'POST',
                '/v1/runs/' + escaped(rid) + '/stop',
                {'scope': 'worker', 'target_id': target_id},
            )
        except Exception as exc:
            code = getattr(exc, 'code', '')
            status_code = getattr(exc, 'status', 503)
            if status_code == 404 or code in ('worker_not_found', 'WORKER_NOT_FOUND'):
                raise RunControlError(404, 'WORKER_NOT_FOUND', f'Worker not found: {target_id}') from exc
            if status_code == 501 or code in ('WORKER_STOP_UNSUPPORTED',):
                raise RunControlError(501, 'WORKER_STOP_UNSUPPORTED', str(exc)) from exc
            receipt = {
                'run_id': rid,
                'session_id': sid,
                'scope': 'worker',
                'target_id': target_id,
                'status': 'unknown',
                'terminal': False,
                'parent_run_status': parent_status,
                'external_effects_reverted': False,
                'error': str(exc),
            }
            return self._store_stop_receipt(idem_id, req_sig, receipt)

        # Guard against an unpatched Hermes that ignored scope="worker" and didn't
        # echo scope="worker" in the response.
        if not isinstance(resp, dict) or resp.get('scope') != 'worker':
            w_status = 'unknown'
            err_msg = 'Upstream runtime did not confirm isolated worker-scoped cancellation'
        else:
            w_status = normalize_run_status(resp.get('status'), payload=resp)
            err_msg = resp.get('error')

        receipt = {
            'run_id': rid,
            'session_id': str((pre_run or {}).get('session_id') or sid),
            'scope': 'worker',
            'target_id': target_id,
            'status': w_status,
            'terminal': w_status in TERMINAL_STATUSES,
            'parent_run_status': parent_status,
            'external_effects_reverted': False,
            **({'error': err_msg} if err_msg else {}),
        }
        return self._store_stop_receipt(idem_id, req_sig, receipt)

    def _store_stop_receipt(
        self,
        idem_id: Optional[Tuple[str, str, str, str, str]],
        req_sig: Tuple[str, Optional[str]],
        receipt: Dict[str, Any],
    ) -> Dict[str, Any]:
        if idem_id is not None:
            with self._lock:
                self._stop_receipts[idem_id] = (req_sig, deepcopy(receipt))
        return receipt

    def steer_run(
        self,
        *,
        auth: Dict[str, Any],
        client: Any,
        sid: str,
        rid: str,
        text: str,
        request_key: Optional[str] = None,
        steer_enabled: bool = True,
        turn_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Forward mid-run steering to Hermes /v1/runs/{rid}/steer; never fake confirmation."""
        if not steer_enabled:
            raise RunControlError(
                501,
                'STEER_UNSUPPORTED',
                'Mid-run steering is disabled or unsupported by this runtime',
                {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'status': 'unsupported'},
            )
        if not isinstance(text, str) or not text.strip():
            raise RunControlError(400, 'EMPTY_STEER', 'Non-empty steer text is required')
        cleaned = text.strip()
        try:
            clean_key = _validate_request_key(request_key)
        except ValueError as exc:
            raise RunControlError(400, 'INVALID_REQUEST_KEY', str(exc)) from exc

        tc_sig = (
            json.dumps(turn_context, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            if turn_context is not None
            else ''
        )
        req_sig = cleaned if not tc_sig else f'{cleaned}\x00{tc_sig}'

        principal = str(auth.get('principal') or '')
        profile = str(auth.get('profile') or '')
        idem_id = (principal, profile, sid, rid, clean_key) if clean_key else None
        if idem_id is not None:
            with self._lock:
                existing = self._steer_receipts.get(idem_id)
                if existing is not None:
                    prev_sig, prev_receipt = existing
                    if prev_sig != req_sig:
                        raise RunControlError(
                            409,
                            'IDEMPOTENCY_CONFLICT',
                            'request_key was already used with different steer text',
                        )
                    return {**deepcopy(prev_receipt), 'idempotent_replay': True}

        managed = self.get_run(rid)
        if managed is not None:
            self._verify_managed_session(managed, sid, client)

        # Verify run ownership & current status before steering.
        run_info = self.read_authoritative_run(client, sid, rid)
        current_status = normalize_run_status(run_info.get('status'), payload=run_info)
        if current_status in TERMINAL_STATUSES or current_status == 'stopping':
            raise RunControlError(
                409,
                'RUN_NOT_ACCEPTING_STEER',
                f'Run {rid} is {current_status} and cannot accept steer input',
                {
                    'run_id': rid,
                    'session_id': sid,
                    'accepted': False,
                    'consumed': False,
                    'status': current_status,
                    'terminal': current_status in TERMINAL_STATUSES,
                },
            )

        steer_payload: Dict[str, Any] = {'input': cleaned}
        if turn_context is not None:
            steer_payload['turn_context'] = {
                'schema_version': turn_context['schema_version'],
                'mode': turn_context['mode'],
                'origin': deepcopy(turn_context.get('origin') or {}),
                'objects': deepcopy(turn_context.get('objects') or []),
                'confirmed_state': deepcopy(turn_context.get('confirmed_state') or {}),
                **({'draft_state': deepcopy(turn_context['draft_state'])} if turn_context.get('draft_state') is not None else {}),
            }

        try:
            resp = client.open('POST', '/v1/runs/' + escaped(rid) + '/steer', steer_payload)
        except Exception as exc:
            status_code = getattr(exc, 'status', None)
            err_code = str(getattr(exc, 'code', '') or '')
            if status_code in (404, 405, 501):
                raise RunControlError(
                    501,
                    'STEER_UNSUPPORTED',
                    'Upstream runtime does not support /v1/runs/{run_id}/steer',
                    {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'status': 'unsupported'},
                ) from exc
            if status_code == 409:
                if err_code.lower() == 'steer_unacknowledged':
                    raise RunControlError(
                        409,
                        'STEER_UNACKNOWLEDGED',
                        'Executor did not acknowledge mid-run steer',
                        {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'acknowledged': False, 'status': 'unacknowledged'},
                    ) from exc
                # Distinguish "run finished/stopping" vs "running agent lacks steer()".
                post = None
                with suppress(Exception):
                    post = self.read_authoritative_run(client, sid, rid)
                post_status = normalize_run_status(post.get('status'), payload=post) if isinstance(post, dict) else current_status
                if post_status == 'running' and err_code == 'run_not_accepting_steer':
                    raise RunControlError(
                        501,
                        'STEER_UNSUPPORTED',
                        'Active runtime agent does not support confirmed mid-run steering',
                        {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'status': 'unsupported'},
                    ) from exc
                raise RunControlError(
                    409,
                    'RUN_NOT_ACCEPTING_STEER',
                    str(exc),
                    {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'status': post_status, 'terminal': post_status in TERMINAL_STATUSES},
                ) from exc
            raise

        if not isinstance(resp, dict):
            raise RunControlError(
                501,
                'STEER_UNSUPPORTED',
                'Upstream runtime did not confirm steer acceptance',
                {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'status': 'unsupported'},
            )
        resp_status = str(resp.get('status') or '').strip().lower()
        if resp.get('supported') is False or resp_status == 'unsupported':
            raise RunControlError(
                501,
                'STEER_UNSUPPORTED',
                'Executor explicitly reported mid-run steering is unsupported',
                {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'status': 'unsupported'},
            )
        if resp.get('queued') is True or resp_status == 'queued':
            raise RunControlError(
                501,
                'STEER_UNSUPPORTED',
                'Upstream runtime queued input instead of confirming live mid-run steer consumption',
                {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'queued': True, 'status': 'unsupported'},
            )
        if (
            resp.get('accepted') is not True
            or resp.get('consumed') is False
            or resp.get('acknowledged') is False
            or resp.get('executor_acknowledged') is False
            or resp_status in ('unacknowledged', 'pending', 'deferred', 'ignored', 'dropped', 'rejected')
        ):
            if resp.get('accepted') is not True and resp.get('consumed') is None and resp.get('acknowledged') is None and not resp_status:
                raise RunControlError(
                    501,
                    'STEER_UNSUPPORTED',
                    'Upstream runtime did not confirm steer acceptance',
                    {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'supported': False, 'status': 'unsupported'},
                )
            raise RunControlError(
                409,
                'STEER_UNACKNOWLEDGED',
                'Executor did not acknowledge or consume mid-run steer',
                {'run_id': rid, 'session_id': sid, 'accepted': False, 'consumed': False, 'acknowledged': False, 'status': 'unacknowledged'},
            )

        effective_sid = str(run_info.get('session_id') or sid)
        receipt = {
            'run_id': rid,
            'session_id': effective_sid,
            'accepted': True,
            'confirmed': True,
            'consumed': True,
            'executor_acknowledged': True,
            'status': 'running',
            'terminal': False,
        }
        if managed is not None:
            managed.publish_control_event('run.steered', {'accepted': True, 'confirmed': True, 'consumed': True})
        if idem_id is not None:
            with self._lock:
                self._steer_receipts[idem_id] = (req_sig, deepcopy(receipt))
        return receipt

    def subscribe_run_events(
        self,
        *,
        client: Any,
        sid: str,
        rid: str,
        after_seq: int = 0,
        session_scope_key: Tuple[str, str, str],
    ):
        """Subscribe to a run's SSE event stream without re-posting the user message.

        Supports multi-client fanout and ``after_seq`` replay for locally-managed
        runs, and attaches a shared upstream reader for runs started directly on
        Hermes ``/v1/runs`` (or emits an authoritative terminal snapshot if the
        run has already settled).
        """
        managed = self.get_run(rid)
        if managed is not None:
            self._verify_managed_session(managed, sid, client)
            return managed.subscribe(after_seq=after_seq, is_primary=False)

        # Not in local RunController memory: verify ownership via Hermes GET /v1/runs/{rid}.
        run_info = self.read_authoritative_run(client, sid, rid)
        norm_status = normalize_run_status(run_info.get('status'), payload=run_info)
        effective_sid = str(run_info.get('session_id') or sid)

        if norm_status in TERMINAL_STATUSES:
            def _terminal_snapshot_stream():
                term_seq = max(1, int(after_seq) + 1)
                done_seq = term_seq + 1
                payload = {
                    'session_id': effective_sid,
                    'origin_session_id': sid,
                    'run_id': rid,
                    'seq': term_seq,
                    'status': norm_status,
                    'terminal': True,
                    **({'output': run_info['output']} if isinstance(run_info.get('output'), str) else {}),
                    **({'error': run_info['error']} if run_info.get('error') else {}),
                }
                yield _format_sse_frame(f'run.{norm_status}', payload)
                yield _format_sse_frame('done', {'session_id': effective_sid, 'run_id': rid, 'seq': done_seq})
            return _terminal_snapshot_stream()

        # Live upstream run (e.g. started directly via Hermes POST /v1/runs):
        # attach a shared ManagedRun over GET /v1/runs/{rid}/events so multiple
        # clients share one upstream Hermes queue safely.
        try:
            upstream = client.open('GET', '/v1/runs/' + escaped(rid) + '/events', stream=True)
        except Exception as exc:
            # If Hermes has no live SSE buffer (e.g. 404 after transport TTL),
            # emit an honest status snapshot instead of failing opaquely.
            if getattr(exc, 'status', None) == 404:
                def _status_snapshot_stream():
                    payload = {
                        'session_id': effective_sid,
                        'origin_session_id': sid,
                        'run_id': rid,
                        'seq': 1,
                        'status': norm_status,
                        'terminal': False,
                    }
                    if after_seq < 1:
                        yield _format_sse_frame('run.status', payload)
                return _status_snapshot_stream()
            raise

        with self._lock:
            # Double-check in case another subscriber attached concurrently.
            existing = self._runs_by_id.get(rid)
            if existing is not None:
                with suppress(Exception):
                    upstream.close()
                return existing.subscribe(after_seq=after_seq, is_primary=False)
            attached = ManagedRun(
                origin_session_id=sid,
                session_scope_key=session_scope_key,
                client=client,
                upstream=upstream,
                on_release=self.release_active,
                on_run_id=self.bind_run_id,
                initial_run_id=rid,
                source_kind='hermes_run_events',
            )
            attached.record_status(norm_status, raw_status=str(run_info.get('status') or norm_status), session_id=effective_sid)
            self._index_run_locked(attached, rid)
            sub = attached.subscribe(after_seq=after_seq, is_primary=False)
            attached.start()
            return sub


# --- Native Hermes in-process scope helpers (used by native_turn_entry.py) ---

def stop_hermes_worker_scope(adapter: Any, run_id: str, target_id: str) -> Dict[str, Any]:
    """Stop one specific Hermes delegated subagent without interrupting the parent run.

    Uses Hermes's real ``tools.delegate_tool_registry`` and verifies the target
    subagent belongs to the run's owning session or active parent agent tree.
    """
    status = getattr(adapter, '_run_statuses', {}).get(run_id) or {}
    run_session_id = str(status.get('session_id') or '')
    parent_agent = getattr(adapter, '_active_run_agents', {}).get(run_id)

    try:
        from tools import delegate_tool_registry as reg
    except Exception as exc:
        return {
            'found': False,
            'supported': False,
            'status': 'unknown',
            'error': f'Hermes delegate registry unavailable: {exc}',
        }

    with reg._active_subagents_lock:
        record = reg._active_subagents.get(target_id)
        recent = reg._recent_subagents.get(target_id) if record is None else None

    if record is None:
        if recent is not None:
            owner_sid = str(recent.get('owner_agent_session_id') or '')
            if run_session_id and owner_sid and owner_sid != run_session_id:
                return {'found': False, 'forbidden': True, 'status': 'unknown', 'error': 'Worker belongs to another session'}
            return {
                'found': True,
                'supported': True,
                'status': 'completed',
                'terminal': True,
                'scope': 'worker',
                'target_id': target_id,
            }
        return {'found': False, 'supported': True, 'status': 'unknown', 'error': f'Worker not found: {target_id}'}

    child_agent = record.get('agent')
    owner_sid = str(record.get('owner_agent_session_id') or record.get('owner_session_id') or '')
    belongs = False
    if parent_agent is not None and child_agent is not None:
        with suppress(Exception):
            belongs = bool(reg._is_descendant_of(child_agent, parent_agent))
    if not belongs and run_session_id and owner_sid == run_session_id:
        belongs = True
    if not belongs:
        return {'found': False, 'forbidden': True, 'status': 'unknown', 'error': 'Worker does not belong to this run/session'}

    interrupted = bool(reg.interrupt_subagent(target_id))
    return {
        'found': True,
        'supported': True,
        'scope': 'worker',
        'target_id': target_id,
        'status': 'stopping' if interrupted else 'unknown',
        'terminal': False,
        **({} if interrupted else {'error': f'Subagent {target_id} could not be interrupted'}),
    }


def stop_hermes_task_tree_scope(adapter: Any, run_id: str) -> Dict[str, Any]:
    """Propagate task_tree stop to Hermes async delegations belonging to the run's session."""
    status = getattr(adapter, '_run_statuses', {}).get(run_id) or {}
    run_session_id = str(status.get('session_id') or '')
    interrupted_async = 0
    try:
        from tools import async_delegation
        if run_session_id:
            interrupted_async = int(
                async_delegation.interrupt_for_session(
                    session_key=run_session_id,
                    origin_ui_session_id=run_session_id,
                    parent_session_id=run_session_id,
                    reason='task_tree_stop',
                )
            )
    except Exception as exc:
        return {'interrupted_async_delegations': 0, 'error': str(exc)}
    return {'interrupted_async_delegations': interrupted_async}
