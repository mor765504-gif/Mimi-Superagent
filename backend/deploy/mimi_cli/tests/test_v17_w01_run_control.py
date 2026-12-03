"""VNext17 W01 Seam-1 run control authority unit and integration tests.

Covers:
- Canonical status vocabulary (accepted/running/stopping/cancelled/completed/failed/unknown)
- Idempotent session/run-scoped stop + completion-vs-stop race readback + unknown handling
- Cancellation scopes (current_turn, worker, task_tree) without conflating scopes
- SSE client disconnect detached from stopping backend work + multi-client /events?after_seq replay
- Authoritative session queue (GET/POST/DELETE), FIFO auto-drain, cancel, and interrupt-after-terminal
- Confirmed mid-run steer vs explicit 501 STEER_UNSUPPORTED (never faked)
- Native Hermes NormalTurns detached SSE disconnect, startup-race stop, worker/task_tree hooks, and invocation denial
"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_ROOT = REPO_ROOT / 'frontend'
for entry in (str(REPO_ROOT), str(FRONTEND_ROOT), str(REPO_ROOT / 'core')):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from deploy.mimi_cli.mimi_run_control import (
    CANONICAL_STATUSES,
    TERMINAL_STATUSES,
    is_terminal_status,
    normalize_run_status,
    stop_hermes_task_tree_scope,
    stop_hermes_worker_scope,
)
from server.app import App, create_server
from server.features.target_role.feature import register as register_target_role
from server.features.target_role.hermes import HermesClient


class ControlledHermesRuntime:
    """Controllable in-process Hermes HTTP fixture implementing /api/sessions and /v1/runs."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.runs: dict[str, dict] = {}
        self.run_gates: dict[str, threading.Event] = {}
        self.run_started_events: dict[str, threading.Event] = {}
        self.run_finished_events: dict[str, threading.Event] = {}
        self.posts: list[tuple[str, dict, dict]] = []
        self.stop_calls: list[tuple[str, dict]] = []
        self.steer_calls: list[tuple[str, dict]] = []
        self.events_calls: list[str] = []
        self.run_counter = 0
        self.steer_mode = 'accept'  # 'accept' | 'unsupported_404' | 'no_steer_attr_409'
        self.stop_mode = 'normal'  # 'normal' | 'race_completed' | 'startup_409_then_completed' | 'unreachable_503'
        self.upstream_interrupted_on_disconnect = False
        self.auto_complete = False
        self.messages: dict[str, list[dict]] = {'s1': [{'id': 1, 'session_id': 's1', 'role': 'user', 'content': 'init'}]}
        self.sessions = [{'id': 's1', 'title': 'Session 1'}, {'id': 's2', 'title': 'Session 2'}]

        runtime = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code: int, payload: dict) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path == '/api/sessions':
                    self._json(200, {'data': runtime.sessions})
                    return
                if self.path.startswith('/api/sessions/') and self.path.endswith('/messages'):
                    sid = self.path.split('/')[3]
                    self._json(200, {'session_id': sid, 'data': list(runtime.messages.get(sid, []))})
                    return
                if self.path.startswith('/v1/runs/') and self.path.endswith('/events'):
                    rid = self.path.split('/')[3]
                    runtime.events_calls.append(rid)
                    with runtime.lock:
                        run = runtime.runs.get(rid)
                    if run is None:
                        self._json(404, {'error': {'code': 'run_not_found', 'message': 'Run not found'}})
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.end_headers()
                    sid = run['session_id']
                    frames = [
                        ('message.delta', {'session_id': sid, 'run_id': rid, 'delta': 'from-v1-runs'}),
                        ('run.completed', {'session_id': sid, 'run_id': rid, 'output': 'from-v1-runs'}),
                    ]
                    for ev_name, payload in frames:
                        raw = f'event: {ev_name}\ndata: {json.dumps(payload)}\n\n'.encode('utf-8')
                        self.wfile.write(raw)
                        self.wfile.flush()
                    with runtime.lock:
                        run['status'] = 'completed'
                        run['output'] = 'from-v1-runs'
                    return
                if self.path.startswith('/v1/runs/'):
                    rid = self.path.split('/')[3]
                    if runtime.stop_mode == 'unreachable_503':
                        self._json(503, {'error': {'code': 'HERMES_UNAVAILABLE', 'message': 'gateway busy'}})
                        return
                    with runtime.lock:
                        run = runtime.runs.get(rid)
                    if run is None:
                        self._json(404, {'error': {'code': 'run_not_found', 'message': f'Run not found: {rid}'}})
                        return
                    self._json(200, dict(run))
                    return
                self._json(404, {'error': {'code': 'not_found', 'message': 'Not found'}})

            def do_POST(self) -> None:
                length = int(self.headers.get('Content-Length') or '0')
                raw_body = self.rfile.read(length) if length > 0 else b''
                body = json.loads(raw_body) if raw_body else {}
                headers = {k.lower(): v for k, v in self.headers.items()}

                if self.path.startswith('/v1/runs/') and self.path.endswith('/stop'):
                    rid = self.path.split('/')[3]
                    runtime.stop_calls.append((rid, body))
                    if runtime.stop_mode == 'unreachable_503':
                        self._json(503, {'error': {'code': 'HERMES_UNAVAILABLE', 'message': 'gateway busy'}})
                        return
                    with runtime.lock:
                        run = runtime.runs.get(rid)
                    if run is None:
                        self._json(404, {'error': {'code': 'run_not_found', 'message': f'Run not found: {rid}'}})
                        return
                    scope = body.get('scope', 'current_turn')
                    if scope == 'worker':
                        # Do NOT cancel parent run on worker-scoped stop!
                        self._json(200, {
                            'run_id': rid,
                            'scope': 'worker',
                            'target_id': body.get('target_id'),
                            'status': 'stopping',
                            'terminal': False,
                        })
                        return
                    if runtime.stop_mode == 'race_completed':
                        with runtime.lock:
                            run['status'] = 'completed'
                            run['output'] = 'finished-before-stop'
                            gate = runtime.run_gates.get(rid)
                        if gate:
                            gate.set()
                        self._json(200, dict(run))
                        return
                    if runtime.stop_mode == 'startup_409_then_completed':
                        with runtime.lock:
                            run['status'] = 'completed'
                            gate = runtime.run_gates.get(rid)
                        if gate:
                            gate.set()
                        self._json(409, {'error': {'code': 'run_not_active', 'message': 'startup race'}})
                        return
                    with runtime.lock:
                        if run['status'] in ('completed', 'failed', 'cancelled'):
                            self._json(200, dict(run))
                            return
                        run['status'] = 'stopping'
                        run['_stop_requested'] = True
                        gate = runtime.run_gates.get(rid)
                    if gate:
                        gate.set()
                    self._json(200, {'run_id': rid, 'status': 'stopping'})
                    return

                if self.path.startswith('/v1/runs/') and self.path.endswith('/steer'):
                    rid = self.path.split('/')[3]
                    runtime.steer_calls.append((rid, body))
                    with runtime.lock:
                        run = runtime.runs.get(rid)
                    if run is None:
                        self._json(404, {'error': {'code': 'run_not_found', 'message': 'Run not found'}})
                        return
                    if runtime.steer_mode == 'unsupported_404':
                        self._json(404, {'error': {'code': 'not_found', 'message': 'steer not supported'}})
                        return
                    if runtime.steer_mode == 'no_steer_attr_409':
                        self._json(409, {'error': {'code': 'run_not_accepting_steer', 'message': 'agent has no steer'}})
                        return
                    if run['status'] != 'running':
                        self._json(409, {'error': {'code': 'run_not_accepting_steer', 'message': 'not running'}})
                        return
                    self._json(200, {'object': 'hermes.run.steer', 'run_id': rid, 'accepted': True})
                    return

                if self.path.startswith('/api/sessions/') and self.path.endswith('/chat/stream'):
                    sid = self.path.split('/')[3]
                    runtime.posts.append((self.path, body, headers))
                    with runtime.lock:
                        runtime.run_counter += 1
                        rid = f'run-{runtime.run_counter}'
                        gate = threading.Event()
                        started_ev = threading.Event()
                        finished_ev = threading.Event()
                        run = {
                            'object': 'hermes.run',
                            'run_id': rid,
                            'session_id': sid,
                            'status': 'running',
                            'output': '',
                            '_stop_requested': False,
                            'message': body.get('message', ''),
                        }
                        runtime.runs[rid] = run
                        runtime.run_gates[rid] = gate
                        runtime.run_started_events[rid] = started_ev
                        runtime.run_finished_events[rid] = finished_ev
                        if runtime.auto_complete:
                            gate.set()

                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.end_headers()

                    def emit(ev_name: str, payload: dict) -> None:
                        raw = f'event: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'.encode('utf-8')
                        self.wfile.write(raw)
                        self.wfile.flush()

                    try:
                        emit('run.started', {
                            'session_id': sid,
                            'run_id': rid,
                            'seq': 1,
                            'user_message': {'role': 'user', 'content': body.get('message', '')},
                        })
                        emit('assistant.delta', {
                            'session_id': sid,
                            'run_id': rid,
                            'seq': 2,
                            'message_id': f'msg-{rid}',
                            'delta': 'chunk-1:',
                        })
                        started_ev.set()
                        gate.wait(timeout=5.0)
                        with runtime.lock:
                            stopped = bool(run.get('_stop_requested'))
                            forced_status = run.get('status')
                        if stopped:
                            with runtime.lock:
                                run['status'] = 'cancelled'
                            emit('run.cancelled', {
                                'session_id': sid,
                                'run_id': rid,
                                'seq': 3,
                                'message_id': f'msg-{rid}',
                                'interrupted': True,
                                'completed': False,
                            })
                        elif forced_status == 'failed':
                            emit('run.failed', {
                                'session_id': sid,
                                'run_id': rid,
                                'seq': 3,
                                'message_id': f'msg-{rid}',
                                'error': 'forced failure',
                            })
                        else:
                            with runtime.lock:
                                run['status'] = 'completed'
                                run['output'] = f'chunk-1:done:{body.get("message", "")}'
                            emit('assistant.delta', {
                                'session_id': sid,
                                'run_id': rid,
                                'seq': 3,
                                'message_id': f'msg-{rid}',
                                'delta': f'done:{body.get("message", "")}',
                            })
                            emit('assistant.completed', {
                                'session_id': sid,
                                'run_id': rid,
                                'seq': 4,
                                'message_id': f'msg-{rid}',
                                'content': f'chunk-1:done:{body.get("message", "")}',
                            })
                            emit('run.completed', {
                                'session_id': sid,
                                'run_id': rid,
                                'seq': 5,
                                'message_id': f'msg-{rid}',
                                'completed': True,
                            })
                        emit('done', {'session_id': sid, 'run_id': rid, 'seq': 6})
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        runtime.upstream_interrupted_on_disconnect = True
                    finally:
                        finished_ev.set()
                    return

                self._json(404, {'error': {'code': 'not_found', 'message': 'Not found'}})

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f'http://127.0.0.1:{self.server.server_port}'

    def release(self, run_id: str) -> None:
        gate = self.run_gates.get(run_id)
        if gate:
            gate.set()

    def close(self) -> None:
        for gate in list(self.run_gates.values()):
            gate.set()
        self.server.shutdown()
        self.server.server_close()


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events = []
    name = None
    data_lines = []
    for line in raw.splitlines():
        if line.startswith('event:'):
            name = line[6:].strip()
        elif line.startswith('data:'):
            data_lines.append(line[5:].strip())
        elif not line.strip():
            if data_lines:
                events.append((name or '', json.loads('\n'.join(data_lines))))
            name = None
            data_lines = []
    return events


class StatusNormalizationTests(unittest.TestCase):
    def test_canonical_status_vocabulary(self):
        self.assertEqual(
            CANONICAL_STATUSES,
            {'accepted', 'running', 'stopping', 'cancelled', 'completed', 'failed', 'unknown'},
        )
        self.assertEqual(TERMINAL_STATUSES, {'cancelled', 'completed', 'failed'})
        cases = [
            ('queued', 'accepted', False),
            ('started', 'accepted', False),
            ('accepted', 'accepted', False),
            ('running', 'running', False),
            ('waiting_for_approval', 'running', False),
            ('stopping', 'stopping', False),
            ('cancelled', 'cancelled', True),
            ('interrupted', 'cancelled', True),
            ('completed', 'completed', True),
            ('failed', 'failed', True),
            ('error', 'failed', True),
            ('unknown', 'unknown', False),
            ('something_weird', 'unknown', False),
            (None, 'unknown', False),
        ]
        for raw, expected, term in cases:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_run_status(raw), expected)
                self.assertEqual(is_terminal_status(raw), term)


class TargetRoleRunControlIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hermes_runtime = ControlledHermesRuntime()
        self.addCleanup(self.hermes_runtime.close)
        self.identity = {
            'authenticated': True,
            'principal': 'alice',
            'profile': 'default',
            'allowed_sessions': ['s1', 's2'],
            'allowed_seats': [],
        }
        self.config = {
            'hermes': HermesClient(self.hermes_runtime.base_url),
        }
        self.app = App(root=FRONTEND_ROOT, services={'target_role': self.config})
        self.app.set_auth_provider(lambda _: dict(self.identity))
        register_target_role(self.app)
        self.host = create_server(self.app, 0)
        self.host_thread = threading.Thread(target=self.host.serve_forever, daemon=True)
        self.host_thread.start()
        self.addCleanup(self.host.server_close)
        self.addCleanup(self.host.shutdown)
        self.base = f'http://127.0.0.1:{self.host.server_port}/api/features/target_role'

    def _call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode('utf-8')
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        req = UrlRequest(self.base + path, data=data, method=method, headers=headers)
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))

    def _open_stream(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode('utf-8')
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        req = UrlRequest(self.base + path, data=data, method=method, headers=headers)
        return urlopen(req, timeout=10)

    def test_a01_real_stop_idempotency_and_terminal_convergence(self):
        # Start a long-running chat stream
        stream_resp = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'long task'})
        self.addCleanup(stream_resp.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))
        # Verify detach header was sent to Hermes
        self.assertEqual(self.hermes_runtime.posts[0][2].get('x-mimi-run-control'), 'detach')

        # Issue stop with request_key and current_turn scope
        status, receipt = self._call(
            'POST',
            '/sessions/s1/runs/run-1/stop',
            {'scope': 'current_turn', 'request_key': 'stop-req-1'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(receipt['run_id'], 'run-1')
        self.assertEqual(receipt['session_id'], 's1')
        self.assertEqual(receipt['scope'], 'current_turn')
        self.assertIn(receipt['status'], ('stopping', 'cancelled'))
        self.assertFalse(receipt['external_effects_reverted'])
        self.assertTrue(self.hermes_runtime.run_finished_events['run-1'].wait(timeout=3.0))

        # Wait until terminal readback settles and verify idempotent replay converges cleanly
        raw = stream_resp.read().decode('utf-8')
        events = _parse_sse(raw)
        self.assertTrue(any(name == 'run.cancelled' for name, _ in events), events)

        _, run_readback = self._call('GET', '/sessions/s1/runs/run-1')
        self.assertEqual(run_readback['canonical_status'], 'cancelled')
        self.assertTrue(run_readback['terminal'])

        # Same request_key replays cleanly without error
        _, replay = self._call(
            'POST',
            '/sessions/s1/runs/run-1/stop',
            {'scope': 'current_turn', 'request_key': 'stop-req-1'},
        )
        self.assertEqual(replay['status'], 'cancelled')
        self.assertTrue(replay['terminal'])

        # Conflicting scope with same request_key -> 409 IDEMPOTENCY_CONFLICT
        with self.assertRaises(HTTPError) as ctx:
            self._call(
                'POST',
                '/sessions/s1/runs/run-1/stop',
                {'scope': 'task_tree', 'request_key': 'stop-req-1'},
            )
        self.assertEqual(ctx.exception.code, 409)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'IDEMPOTENCY_CONFLICT')

    def test_a01_completion_vs_stop_race_returns_authoritative_completed(self):
        self.hermes_runtime.stop_mode = 'race_completed'
        stream_resp = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'race'})
        self.addCleanup(stream_resp.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))

        _, receipt = self._call(
            'POST',
            '/sessions/s1/runs/run-1/stop',
            {'scope': 'current_turn', 'request_key': 'race-1'},
        )
        self.assertEqual(receipt['status'], 'completed')
        self.assertTrue(receipt['terminal'])
        stream_resp.read()

    def test_a01_startup_409_and_unreachable_unknown_outcomes(self):
        self.hermes_runtime.stop_mode = 'startup_409_then_completed'
        stream_resp = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'startup-race'})
        self.addCleanup(stream_resp.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))

        _, receipt = self._call('POST', '/sessions/s1/runs/run-1/stop', {'scope': 'current_turn'})
        self.assertEqual(receipt['status'], 'completed')
        self.assertTrue(receipt['terminal'])
        stream_resp.read()

        # Unknown when upstream is unreachable on a live run
        self.hermes_runtime.stop_mode = 'normal'
        stream2 = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'unknown-stop'})
        self.addCleanup(stream2.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-2'].wait(timeout=3.0))
        self.hermes_runtime.stop_mode = 'unreachable_503'
        _, unknown_receipt = self._call('POST', '/sessions/s1/runs/run-2/stop', {'scope': 'current_turn'})
        self.assertEqual(unknown_receipt['status'], 'unknown')
        self.assertFalse(unknown_receipt['terminal'])
        self.assertIn('error', unknown_receipt)
        self.hermes_runtime.stop_mode = 'normal'
        self.hermes_runtime.release('run-2')
        stream2.read()

    def test_a01_cancellation_scopes_worker_vs_current_turn_vs_task_tree(self):
        tree_calls = []
        self.config['task_tree_stopper'] = lambda auth, sid, rid, tid: tree_calls.append((sid, rid, tid)) or {'propagated': True}

        stream_resp = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'with subagent'})
        self.addCleanup(stream_resp.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))

        # Invalid scope rejected
        with self.assertRaises(HTTPError) as ctx:
            self._call('POST', '/sessions/s1/runs/run-1/stop', {'scope': 'everything'})
        self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'INVALID_STOP_SCOPE')

        # Worker scope without target_id rejected
        with self.assertRaises(HTTPError) as ctx:
            self._call('POST', '/sessions/s1/runs/run-1/stop', {'scope': 'worker'})
        self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'TARGET_ID_REQUIRED')

        # Worker scope stops ONLY worker sub-42; parent run-1 stays running!
        _, worker_receipt = self._call(
            'POST',
            '/sessions/s1/runs/run-1/stop',
            {'scope': 'worker', 'target_id': 'sub-42', 'request_key': 'stop-w-42'},
        )
        self.assertEqual(worker_receipt['scope'], 'worker')
        self.assertEqual(worker_receipt['target_id'], 'sub-42')
        self.assertEqual(worker_receipt['status'], 'stopping')
        self.assertEqual(worker_receipt['parent_run_status'], 'running')
        self.assertEqual(self.hermes_runtime.runs['run-1']['status'], 'running')

        # task_tree scope stops parent run AND invokes task_tree_stopper
        _, tree_receipt = self._call(
            'POST',
            '/sessions/s1/runs/run-1/stop',
            {'scope': 'task_tree', 'request_key': 'stop-tree-1'},
        )
        self.assertEqual(tree_receipt['scope'], 'task_tree')
        self.assertEqual(tree_calls, [('s1', 'run-1', None)])
        self.assertIn(tree_receipt['status'], ('stopping', 'cancelled'))
        stream_resp.read()

    def test_a03_sse_disconnect_does_not_stop_backend_and_multi_client_events_replay(self):
        # Client 1 opens chat/stream and reads ONLY the first frame, then forcibly disconnects
        client1 = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'keep running'})
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))
        first_chunk = client1.readline()
        self.assertIn(b'run.started', first_chunk)
        # Hard disconnect Client 1!
        client1.close()
        time.sleep(0.15)

        # Backend Hermes run MUST still be alive and NOT interrupted!
        self.assertFalse(self.hermes_runtime.upstream_interrupted_on_disconnect)
        self.assertEqual(self.hermes_runtime.runs['run-1']['status'], 'running')

        # Client 2 (after_seq=1) and Client 3 (after_seq=0) subscribe concurrently to the SAME run
        client2 = self._open_stream('GET', '/sessions/s1/runs/run-1/events?after_seq=1')
        client3 = self._open_stream('GET', '/sessions/s1/runs/run-1/events?after_seq=0')
        self.addCleanup(client2.close)
        self.addCleanup(client3.close)

        results = {}

        def drain(label: str, resp) -> None:
            results[label] = _parse_sse(resp.read().decode('utf-8'))

        t2 = threading.Thread(target=drain, args=('c2', client2))
        t3 = threading.Thread(target=drain, args=('c3', client3))
        t2.start()
        t3.start()
        time.sleep(0.1)

        # Now let Hermes complete the run
        self.hermes_runtime.release('run-1')
        t2.join(timeout=5.0)
        t3.join(timeout=5.0)

        # Client 2 skipped seq=1 (run.started) and got seq>=2 through run.completed
        c2_names = [name for name, _ in results['c2']]
        c3_names = [name for name, _ in results['c3']]
        self.assertNotIn('run.started', c2_names)
        self.assertIn('assistant.delta', c2_names)
        self.assertIn('run.completed', c2_names)
        self.assertIn('run.started', c3_names)
        self.assertIn('run.completed', c3_names)
        # Only ONE POST was ever sent to Hermes (no duplicate message resend!)
        self.assertEqual(len(self.hermes_runtime.posts), 1)

        # Foreign session cannot subscribe to s1's run
        with self.assertRaises(HTTPError) as ctx:
            self._open_stream('GET', '/sessions/s2/runs/run-1/events')
        self.assertEqual(ctx.exception.code, 403)

    def test_a02_queue_fifo_cancel_idempotency_and_auto_drain(self):
        # Start run-1
        stream1 = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'turn-1'})
        self.addCleanup(stream1.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))

        # Enqueue two messages while busy (with idempotency key on q1)
        code1, res1 = self._call(
            'POST',
            '/sessions/s1/queue',
            {'text': 'queued-1', 'mode': 'queue', 'request_key': 'qk-1'},
        )
        self.assertEqual(code1, 201)
        q1 = res1['item']
        self.assertEqual(q1['status'], 'queued')

        # Replay qk-1 -> 200 replayed, no duplicate!
        code1_dup, res1_dup = self._call(
            'POST',
            '/sessions/s1/queue',
            {'text': 'queued-1', 'mode': 'queue', 'request_key': 'qk-1'},
        )
        self.assertEqual(code1_dup, 200)
        self.assertTrue(res1_dup['replayed'])
        self.assertEqual(res1_dup['item']['queue_id'], q1['queue_id'])

        code2, res2 = self._call('POST', '/sessions/s1/queue', {'text': 'queued-2', 'mode': 'queue'})
        self.assertEqual(code2, 201)
        q2 = res2['item']

        # GET queue shows both in FIFO order + active run
        _, q_snap = self._call('GET', '/sessions/s1/queue')
        self.assertEqual(q_snap['active_run_id'], 'run-1')
        self.assertEqual(q_snap['pending_count'], 2)
        self.assertEqual([i['queue_id'] for i in q_snap['items']], [q1['queue_id'], q2['queue_id']])

        # Cancel q1 before dispatch
        _, del_res = self._call('DELETE', f'/sessions/s1/queue/{q1["queue_id"]}')
        self.assertTrue(del_res['cancelled'])
        self.assertEqual(del_res['item']['status'], 'cancelled')
        self.assertEqual(del_res['pending_count'], 1)

        # Allow run-1 to finish; q2 must auto-dispatch as run-2!
        self.hermes_runtime.auto_complete = True
        self.hermes_runtime.release('run-1')
        stream1.read()

        # Wait for run-2 to start and finish
        deadline = time.time() + 5.0
        while 'run-2' not in self.hermes_runtime.run_finished_events and time.time() < deadline:
            time.sleep(0.05)
        self.assertIn('run-2', self.hermes_runtime.run_finished_events)
        self.assertTrue(self.hermes_runtime.run_finished_events['run-2'].wait(timeout=3.0))

        # Only turn-1 and queued-2 were ever POSTed to Hermes (queued-1 was cancelled!)
        self.assertEqual([p[1]['message'] for p in self.hermes_runtime.posts], ['turn-1', 'queued-2'])

        # Cancelling already-dispatched q2 returns 409 QUEUE_ITEM_ALREADY_DISPATCHED
        with self.assertRaises(HTTPError) as ctx:
            self._call('DELETE', f'/sessions/s1/queue/{q2["queue_id"]}')
        self.assertEqual(ctx.exception.code, 409)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'QUEUE_ITEM_ALREADY_DISPATCHED')

    def test_a02_interrupt_mode_stops_current_run_then_dispatches_after_terminal(self):
        stream1 = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'slow-turn'})
        self.addCleanup(stream1.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))

        # Enqueue a regular queued item first, then an interrupt item
        self._call('POST', '/sessions/s1/queue', {'text': 'later-turn', 'mode': 'queue'})
        self.hermes_runtime.auto_complete = False
        code, res = self._call('POST', '/sessions/s1/queue', {'text': 'urgent-turn', 'mode': 'interrupt'})
        self.assertEqual(code, 201)
        self.assertIn('stop_receipt', res)
        self.assertEqual(res['stop_receipt']['scope'], 'current_turn')
        self.assertEqual(len(self.hermes_runtime.stop_calls), 1)

        # run-1 terminates as cancelled, then urgent-turn dispatches BEFORE later-turn!
        stream1.read()
        deadline = time.time() + 5.0
        while 'run-2' not in self.hermes_runtime.run_started_events and time.time() < deadline:
            time.sleep(0.05)
        self.assertIn('run-2', self.hermes_runtime.run_started_events)
        self.assertEqual(self.hermes_runtime.runs['run-1']['status'], 'cancelled')
        self.assertEqual(self.hermes_runtime.runs['run-2']['message'], 'urgent-turn')

        # Release run-2 -> later-turn dispatches as run-3
        self.hermes_runtime.auto_complete = True
        self.hermes_runtime.release('run-2')
        deadline = time.time() + 5.0
        while 'run-3' not in self.hermes_runtime.run_finished_events and time.time() < deadline:
            time.sleep(0.05)
        self.assertIn('run-3', self.hermes_runtime.run_finished_events)
        self.assertTrue(self.hermes_runtime.run_finished_events['run-3'].wait(timeout=3.0))
        self.assertEqual([p[1]['message'] for p in self.hermes_runtime.posts], ['slow-turn', 'urgent-turn', 'later-turn'])

    def test_a02_steer_confirmed_vs_honest_unsupported(self):
        stream1 = self._open_stream('POST', '/sessions/s1/chat/stream', {'message': 'steerable'})
        self.addCleanup(stream1.close)
        self.assertTrue(self.hermes_runtime.run_started_events['run-1'].wait(timeout=3.0))

        # Confirmed steer succeeds and broadcasts run.steered
        status, receipt = self._call(
            'POST',
            '/sessions/s1/runs/run-1/steer',
            {'text': 'focus on section 2', 'request_key': 'steer-1'},
        )
        self.assertEqual(status, 200)
        self.assertTrue(receipt['accepted'])
        self.assertTrue(receipt['confirmed'])

        # Idempotent replay
        _, replay = self._call(
            'POST',
            '/sessions/s1/runs/run-1/steer',
            {'text': 'focus on section 2', 'request_key': 'steer-1'},
        )
        self.assertTrue(replay['idempotent_replay'])
        self.assertEqual(len(self.hermes_runtime.steer_calls), 1)

        # Agent lacking .steer() -> explicit 501 STEER_UNSUPPORTED (never faked!)
        self.hermes_runtime.steer_mode = 'no_steer_attr_409'
        with self.assertRaises(HTTPError) as ctx:
            self._call('POST', '/sessions/s1/runs/run-1/steer', {'text': 'more guidance'})
        self.assertEqual(ctx.exception.code, 501)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'STEER_UNSUPPORTED')

        # Upstream missing /steer route -> explicit 501 STEER_UNSUPPORTED
        self.hermes_runtime.steer_mode = 'unsupported_404'
        with self.assertRaises(HTTPError) as ctx:
            self._call('POST', '/sessions/s1/runs/run-1/steer', {'text': 'more guidance'})
        self.assertEqual(ctx.exception.code, 501)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'STEER_UNSUPPORTED')

        # Finish run-1 -> steer on terminal run returns 409 RUN_NOT_ACCEPTING_STEER
        self.hermes_runtime.steer_mode = 'accept'
        self.hermes_runtime.release('run-1')
        raw = stream1.read().decode('utf-8')
        events = _parse_sse(raw)
        self.assertTrue(any(name == 'run.steered' for name, _ in events), events)

        with self.assertRaises(HTTPError) as ctx:
            self._call('POST', '/sessions/s1/runs/run-1/steer', {'text': 'too late'})
        self.assertEqual(ctx.exception.code, 409)
        self.assertEqual(json.loads(ctx.exception.read())['error']['code'], 'RUN_NOT_ACCEPTING_STEER')

    def test_v1_runs_upstream_events_attach_for_external_run(self):
        # Register an external run directly on Hermes (not started via ChatService.chat)
        with self.hermes_runtime.lock:
            self.hermes_runtime.runs['run-ext-1'] = {
                'object': 'hermes.run',
                'run_id': 'run-ext-1',
                'session_id': 's1',
                'status': 'running',
            }
        resp = self._open_stream('GET', '/sessions/s1/runs/run-ext-1/events')
        self.addCleanup(resp.close)
        events = _parse_sse(resp.read().decode('utf-8'))
        self.assertEqual(self.hermes_runtime.events_calls, ['run-ext-1'])
        self.assertTrue(any(name == 'run.completed' for name, _ in events), events)


class NativeTurnEntryRunControlUnitTests(unittest.IsolatedAsyncioTestCase):
    """Verify NormalTurns run-control hooks and Hermes scope helpers without needing aiohttp."""

    async def test_detached_disconnect_and_scope_helpers(self):
        # Build synthetic gateway/tools modules to test NormalTurns cleanly in isolation
        import types
        from deploy.mimi_cli import native_turn_entry as nte

        interrupted_agents = []
        interrupted_subagents = []
        interrupted_async_sessions = []

        class FakeResponse:
            def __init__(self, body, status=200):
                self.body = body
                self.status = status

        fake_web = types.SimpleNamespace(json_response=lambda data, status=200: FakeResponse(data, status))
        fake_aiohttp = types.ModuleType('aiohttp')
        fake_aiohttp.web = fake_web

        fake_api_runs = types.ModuleType('gateway.platforms.api_server_runs')
        fake_api_runs._submit_api_worker = lambda loop, fn: fn()

        import contextvars
        fake_profile = contextvars.ContextVar('profile', default='default')

        class FakeAPIServerAdapter:
            def __init__(self):
                self._run_statuses = {}
                self._stopping_run_ids = set()
                self._active_run_agents = {}
                self.gateway_runner = SimpleNamespace(_primary_profile_name='default')

            def _set_run_status(self, run_id, status, **kwargs):
                self._run_statuses[run_id] = {'run_id': run_id, 'status': status, **kwargs}
                return self._run_statuses[run_id]

            async def _run_agent(self, *args, **kwargs):
                return {'final_response': 'ok'}, {}

            async def _drain_session_stream_task_on_disconnect(self, run_id, task, *, interrupt_message, shield_wait):
                interrupted_agents.append((run_id, interrupt_message, shield_wait))

            async def _handle_session_chat(self, request):
                return FakeResponse({'ok': True})

            async def _handle_session_chat_stream(self, request):
                self._set_run_status('run-detach-1', 'running', session_id='s1')
                return FakeResponse({'run_id': 'run-detach-1'})

            async def _handle_runs(self, request):
                return FakeResponse({'run_id': 'run-v1'}, 202)

            async def _handle_get_run(self, request):
                return FakeResponse({'run_id': request.match_info['run_id'], 'status': 'running'})

            async def _handle_run_events(self, request):
                return FakeResponse({'events': True})

            async def _handle_steer_run(self, request):
                return FakeResponse({'accepted': True})

            def _check_run_auth(self, request, *, permission):
                return None

            def _request_owns_run(self, request, run_id):
                return True

            async def _handle_stop_run(self, request):
                rid = request.match_info['run_id']
                if rid == 'run-startup-race':
                    return FakeResponse({'error': {'code': 'run_not_active'}}, 409)
                return FakeResponse({'run_id': rid, 'status': 'stopping'}, 200)

        fake_api_server = types.ModuleType('gateway.platforms.api_server')
        fake_api_server.APIServerAdapter = FakeAPIServerAdapter
        fake_api_server._api_request_profile = fake_profile

        class FakeGatewayTurnMixin:
            async def _run_agent(self, *args, **kwargs):
                return 'ok'

        fake_run_turn = types.ModuleType('gateway.run_turn')
        fake_run_turn.GatewayTurnMixin = FakeGatewayTurnMixin

        fake_delegate_reg = types.ModuleType('tools.delegate_tool_registry')
        fake_delegate_reg._active_subagents_lock = threading.Lock()
        fake_delegate_reg._active_subagents = {
            'sub-own': {'subagent_id': 'sub-own', 'owner_agent_session_id': 's1', 'agent': object()},
            'sub-foreign': {'subagent_id': 'sub-foreign', 'owner_agent_session_id': 's-other', 'agent': object()},
        }
        fake_delegate_reg._recent_subagents = {}
        fake_delegate_reg._is_descendant_of = lambda child, parent: False
        fake_delegate_reg.interrupt_subagent = lambda sid: (interrupted_subagents.append(sid) or True)

        fake_async_del = types.ModuleType('tools.async_delegation')
        fake_async_del.interrupt_for_session = lambda **kw: (interrupted_async_sessions.append(kw) or 1)

        injected = {
            'aiohttp': fake_aiohttp,
            'gateway': types.ModuleType('gateway'),
            'gateway.platforms': types.ModuleType('gateway.platforms'),
            'gateway.platforms.api_server': fake_api_server,
            'gateway.platforms.api_server_runs': fake_api_runs,
            'gateway.run_turn': fake_run_turn,
            'tools': types.ModuleType('tools'),
            'tools.delegate_tool_registry': fake_delegate_reg,
            'tools.async_delegation': fake_async_del,
        }
        saved = {k: sys.modules.get(k) for k in injected}
        sys.modules.update(injected)
        try:
            hosts = SimpleNamespace(bindings={}, activate=lambda _: nullcontext())
            turns = nte.NormalTurns(hosts, audience='mimi-ui', profile='default', scope='shared').install()
            try:
                adapter = FakeAPIServerAdapter()
                # 1. Start stream with X-Mimi-Run-Control: detach
                req = SimpleNamespace(headers={'X-Mimi-Run-Control': 'detach'}, match_info={'session_id': 's1'})
                await adapter._handle_session_chat_stream(req)
                self.assertIn('run-detach-1', turns._detached_runs)

                # Client SSE disconnect (shield_wait=False) MUST NOT interrupt backend agent!
                await adapter._drain_session_stream_task_on_disconnect(
                    'run-detach-1', None, interrupt_message='SSE client disconnected', shield_wait=False
                )
                self.assertEqual(interrupted_agents, [])

                # Gateway shutdown (shield_wait=True) STILL drains/interrupts!
                await adapter._drain_session_stream_task_on_disconnect(
                    'run-detach-1', None, interrupt_message='SSE task cancelled', shield_wait=True
                )
                self.assertEqual(len(interrupted_agents), 1)

                # 2. Startup-race 409 converts cleanly to stopping & sets _stopping_run_ids
                adapter._set_run_status('run-startup-race', 'queued', session_id='s1')
                stop_req = SimpleNamespace(
                    headers={},
                    match_info={'run_id': 'run-startup-race'},
                    body={'scope': 'current_turn'},
                )
                resp = await adapter._handle_stop_run(stop_req)
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.body['status'], 'stopping')
                self.assertIn('run-startup-race', adapter._stopping_run_ids)

                # _run_agent honors pre-recorded _stopping_run_ids immediately
                res, _ = await adapter._run_agent(active_run_id='run-startup-race')
                self.assertTrue(res['interrupted'])

                # 3. Worker scope stops owned subagent only; rejects foreign session subagent
                w_req = SimpleNamespace(
                    headers={},
                    match_info={'run_id': 'run-detach-1'},
                    body={'scope': 'worker', 'target_id': 'sub-own'},
                )
                w_resp = await adapter._handle_stop_run(w_req)
                self.assertEqual(w_resp.status, 200)
                self.assertEqual(w_resp.body['scope'], 'worker')
                self.assertEqual(interrupted_subagents, ['sub-own'])

                foreign_req = SimpleNamespace(
                    headers={},
                    match_info={'run_id': 'run-detach-1'},
                    body={'scope': 'worker', 'target_id': 'sub-foreign'},
                )
                f_resp = await adapter._handle_stop_run(foreign_req)
                self.assertEqual(f_resp.status, 403)

                # 4. task_tree scope propagates to async_delegation.interrupt_for_session
                t_req = SimpleNamespace(
                    headers={},
                    match_info={'run_id': 'run-detach-1'},
                    body={'scope': 'task_tree'},
                )
                t_resp = await adapter._handle_stop_run(t_req)
                self.assertEqual(t_resp.status, 200)
                self.assertEqual(len(interrupted_async_sessions), 1)
                self.assertEqual(interrupted_async_sessions[0]['parent_session_id'], 's1')

                # 5. Forged invocation headers on /v1/runs/{id}/stop|steer|events denied with 403
                for handler in (adapter._handle_stop_run, adapter._handle_steer_run, adapter._handle_get_run, adapter._handle_run_events):
                    forged = SimpleNamespace(
                        headers={'X-AssistHub-Invocation': 'forged', 'X-AssistHub-Audience': 'mimi-ui'},
                        match_info={'run_id': 'run-detach-1'},
                        body={},
                    )
                    denied = await handler(forged)
                    self.assertEqual(denied.status, 403)
            finally:
                turns.close()
        finally:
            for k, old in saved.items():
                if old is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = old


if __name__ == '__main__':
    unittest.main()
