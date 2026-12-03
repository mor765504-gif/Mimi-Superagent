"""WP-2A tests: api_server mimi_orchestration toolset projection, ManagedRun SSE collab bridge,
non-destructive history readback, and payload closure verification.
"""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
PLUGINS_DIR = ROOT / 'deploy' / 'hermes' / 'plugins'
FRONTEND_DIR = ROOT / 'frontend'
CORE_DIR = ROOT / 'core'
for _p in (str(ROOT), str(PLUGINS_DIR), str(FRONTEND_DIR), str(CORE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.mimi_cli.mimi_kernel import MimiKernel
from deploy.mimi_cli.mimi_product_runtime import project_orchestration_config
from deploy.mimi_cli.mimi_run_control import ManagedRun, RunController
from deploy.mimi_cli.payload import DISTRIBUTION_FILES
from mimi_orchestration.gateway import (
    CANONICAL_COLLAB_TASK_FIELDS,
    GatewayService,
    HostPolicy,
    _install_collab_store_observer,
    build_canonical_collab_task,
    map_canonical_collab_status,
)
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate as migrate_orch
from mimi_orchestration.store import Store
from server.app import Request
from server.features.target_role.feature import ChatService
from server.features.target_role.hermes import HermesClient


def _parse_sse(raw_bytes: bytes) -> list[tuple[str | None, dict]]:
    text = raw_bytes.decode('utf-8')
    out = []
    for block in text.strip().split('\n\n'):
        if not block.strip() or block.strip().startswith(':'):
            continue
        ev_name = None
        data_lines = []
        for line in block.splitlines():
            if line.startswith('event:'):
                ev_name = line[6:].strip()
            elif line.startswith('data:'):
                data_lines.append(line[5:].strip())
        if data_lines:
            out.append((ev_name, json.loads('\n'.join(data_lines))))
    return out


class _FakeHermesClient(HermesClient):
    def __init__(self, handler):
        super().__init__('http://127.0.0.1:0', {})
        self._handler = handler

    def open(self, method, path, body=None, stream=False):
        return self._handler(method, path, body, stream)


class _ChunkedStream:
    """Thread-safe line-by-line fake SSE upstream stream."""

    def __init__(self, chunks: list[bytes]):
        self._chunks = list(chunks)
        self._buf = io.BytesIO()
        self._idx = 0
        self._cond = threading.Condition()
        self._closed = False
        self._eof = False

    def push_frame(self, event_name: str, payload: dict) -> None:
        raw = f'event: {event_name}\ndata: {json.dumps(payload)}\n\n'.encode('utf-8')
        with self._cond:
            self._chunks.append(raw)
            self._cond.notify_all()

    def finish(self) -> None:
        with self._cond:
            self._eof = True
            self._cond.notify_all()

    def readline(self, limit: int = -1) -> bytes:
        while True:
            line = self._buf.readline(limit)
            if line:
                return line
            with self._cond:
                if self._closed:
                    return b''
                if self._idx < len(self._chunks):
                    next_chunk = self._chunks[self._idx]
                    self._idx += 1
                    self._buf = io.BytesIO(next_chunk)
                    continue
                if self._eof:
                    return b''
                self._cond.wait(timeout=1.0)

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


class ConfigProjectionTests(unittest.TestCase):
    def test_api_server_platform_toolset_includes_mimi_orchestration_idempotently(self):
        workspace = '/tmp/mimi-ws'
        proj = {}
        project_orchestration_config(proj, workspace)
        self.assertEqual(proj['platform_toolsets']['api_server'], ['mimi_orchestration'])
        self.assertTrue(proj['mimi_orchestration']['enabled'])

        # Preserves existing entries and avoids duplicates across repeated calls.
        proj2 = {'platform_toolsets': {'api_server': ['web', 'mcp-core'], 'feishu': ['web']}}
        project_orchestration_config(proj2, workspace)
        self.assertEqual(proj2['platform_toolsets']['api_server'], ['web', 'mcp-core', 'mimi_orchestration'])
        self.assertEqual(proj2['platform_toolsets']['feishu'], ['web'])
        project_orchestration_config(proj2, workspace)
        self.assertEqual(proj2['platform_toolsets']['api_server'], ['web', 'mcp-core', 'mimi_orchestration'])

        # Handles explicit YAML null (None) for platform_toolsets or api_server.
        proj3 = {'platform_toolsets': {'api_server': None}}
        project_orchestration_config(proj3, workspace)
        self.assertEqual(proj3['platform_toolsets']['api_server'], ['mimi_orchestration'])

        with self.assertRaises(ValueError):
            project_orchestration_config({'platform_toolsets': 'bad'}, workspace)
        with self.assertRaises(ValueError):
            project_orchestration_config({'platform_toolsets': {'api_server': 'bad'}}, workspace)


class CanonicalMappingAndSSEBridgeTests(unittest.TestCase):
    def test_fail_closed_status_mapping_and_16_canonical_fields(self):
        # UNKNOWN, RECONCILING, and SATISFIED with quiet=False MUST NEVER map to idle or done.
        self.assertEqual(
            map_canonical_collab_status(
                {'task_id': 't1', 'disposition': 'SATISFIED'},
                attempt={'attempt_id': 'a1', 'phase': 'TERMINAL', 'quiet': False},
                runtime_alive=True,
            ),
            'running',
        )
        self.assertEqual(
            map_canonical_collab_status(
                {'task_id': 't1', 'disposition': 'SATISFIED'},
                attempt={'attempt_id': 'a1', 'phase': 'TERMINAL', 'quiet': False},
                runtime_alive=False,
            ),
            'blocked',
        )
        self.assertEqual(
            map_canonical_collab_status(
                {'task_id': 't2', 'disposition': 'OPEN', 'waiting_reason': 'RECONCILING'},
                attempt={'attempt_id': 'a2', 'phase': 'RECONCILING', 'quiet': False},
                runtime_alive=True,
            ),
            'blocked',
        )
        self.assertEqual(
            map_canonical_collab_status(
                {'task_id': 't3', 'disposition': 'UNKNOWN'},
                attempt={'attempt_id': 'a3', 'phase': 'UNKNOWN', 'quiet': False},
                runtime_alive=True,
            ),
            'blocked',
        )
        # Cold reload of dead/offline runtime must NOT fabricate live 'running' or 'thinking'.
        self.assertEqual(
            map_canonical_collab_status(
                {'task_id': 't4', 'disposition': 'OPEN'},
                attempt={'attempt_id': 'a4', 'phase': 'RUNNING', 'quiet': False},
                runtime_alive=False,
            ),
            'blocked',
        )

        # Verify exact 16 canonical fields, missing model stays None, secrets stripped.
        task_payload = build_canonical_collab_task(
            {
                'task_id': 't-sec',
                'parent_task_id': None,
                'execution_profile_ref': 'research',
                'goal': 'Fetch docs with Bearer secret_token_12345678 and api_key=sk-proj-secret12345678',
                'disposition': 'OPEN',
                'last_progress_at': 1764592100.0,
            },
            attempt={'attempt_id': 'att-1', 'phase': 'RUNNING', 'quiet': False, 'execution_binding': {}},
            task_events=[{'kind': 'activity_updated', 'detail': 'token=my_secret_value_abc', 'occurred_at': 1764592101.0}],
            run_id='run-1',
            completed_count=0,
            total_count=1,
            runtime_alive=True,
        )
        self.assertEqual(set(task_payload.keys()), set(CANONICAL_COLLAB_TASK_FIELDS))
        self.assertIsNone(task_payload['model'])
        self.assertEqual(task_payload['status'], 'running')
        self.assertNotIn('secret_token_12345678', task_payload['summary'] or '')
        self.assertNotIn('sk-proj-secret12345678', task_payload['summary'] or '')
        self.assertNotIn('my_secret_value_abc', task_payload['detail'] or '')

    def test_orchestration_events_flow_into_managed_run_sse_and_replay_in_order(self):
        conn = sqlite3.connect(':memory:', check_same_thread=False)
        migrate_orch(conn)
        db_lock = threading.RLock()
        store = Store(conn, lock=db_lock)
        epoch = store.acquire_writer('test-owner')

        upstream = _ChunkedStream([
            b'event: run.started\ndata: {"run_id":"run-sse-1","session_id":"eff-s1","stream_message_id":"msg-1"}\n\n',
        ])
        hermes = _FakeHermesClient(lambda method, path, body=None, stream=False: {
            'run_id': 'run-sse-1', 'session_id': 'eff-s1', 'status': 'running',
        })
        service = ChatService(
            {
                'hermes': hermes,
                'authorize_session': lambda auth, sid: sid == 'orig-s1',
            },
            app=None,
        )
        kernel = MimiKernel(
            host='127.0.0.1',
            port=18080,
            api_key='k' * 32,
            owner='owner',
            core_socket=Path('/tmp/turn.sock'),
            lineage_socket=Path('/tmp/lineage.sock'),
            collab_event_sink=service.publish_collab_event,
        )
        runner = SimpleNamespace(
            _mimi_collab_event_sink=kernel._dispatch_collab_event,
            _mimi_orchestration_notify=lambda p: {'status': 'DONE', 'delivered': True},
        )
        kernel.runner = runner
        policy = HostPolicy(runner, {'enabled': True, 'execution_profiles': {'research': {'source_profile': 'default'}}}, SimpleNamespace(_conn=conn, _lock=db_lock))
        policy.authorize_context = lambda turn, agent: {
            'principal_ref': 'p1',
            'scope_ref': 'sc1',
            'origin_event_id': 'ev1',
            'ui26_turn_ref': {'scope': ['owner', 'default'], 'operation_id': 'op-1'},
        }
        runtime = Runtime(store, None, writer_epoch=epoch, resolve_binding=policy.resolve_binding, notify=policy.notify)
        policy.runtime = runtime
        _install_collab_store_observer(store, policy)

        managed = ManagedRun(
            origin_session_id='orig-s1',
            session_scope_key=('http://127.0.0.1:0', 'default', 'orig-s1'),
            client=hermes,
            upstream=upstream,
            on_run_id=lambda m, rid: service.run_control.bind_run_id(m, rid),
        )
        service.run_control.register_run(managed)
        primary_sub = managed.subscribe(after_seq=0, is_primary=True)
        managed.start()

        # Wait for run.started to register run_id on RunController.
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and service.run_control.get_run('run-sse-1') is None:
            time.sleep(0.01)
        self.assertIsNotNone(service.run_control.get_run('run-sse-1'))

        async def _drive():
            gw = GatewayService(runtime, policy, asyncio.get_running_loop())
            turn = SimpleNamespace(
                session_id='eff-s1',
                inbound_message_id='in-1',
                source=SimpleNamespace(platform=SimpleNamespace(value='api_server'), profile='default', chat_id='orig-s1'),
                ui26_turn_ref={'scope': ['owner', 'default'], 'operation_id': 'op-1'},
            )
            agent = SimpleNamespace(
                _ui26_identity_context={
                    'origin_session_id': 'orig-s1',
                    'run_id': 'run-sse-1',
                    'stream_message_id': 'msg-1',
                }
            )
            submit_res = await gw.command(
                'submit_plan',
                {
                    'request_id': 'req-plan-1',
                    'decision_revision': 1,
                    'nodes': [
                        {
                            'node_key': 'n1',
                            'goal': 'Investigate logs',
                            'context_refs': [],
                            'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'OK'},
                            'execution_profile_ref': 'research',
                            'environment_ref': 'work',
                            'resource_claims': {'cpu': 1},
                        }
                    ],
                    'edges': [],
                },
                turn,
                agent,
            )
            self.assertEqual(submit_res['outcome'], 'ACCEPTED')
            tid = submit_res['refs']['n1']

            # Simulate worker lifecycle transitions committed to store.
            with store.atomic(epoch):
                task = store.get('tasks', tid)
                attempt = {
                    'attempt_id': 'att-1',
                    'task_id': tid,
                    'phase': 'RUNNING',
                    'quiet': False,
                    'native_ref': {'delegation_id': 'del-1'},
                    'execution_binding': {'seat_id': 'research', 'agent_id': 'codex', 'model': None},
                }
                task['current_attempt'] = 'att-1'
                store.put('attempts', 'att-1', attempt)
                store.put('tasks', tid, task)

            with store.atomic(epoch):
                attempt = store.get('attempts', 'att-1')
                attempt['phase'] = 'TERMINAL'
                attempt['quiet'] = True
                task = store.get('tasks', tid)
                task['disposition'] = 'SATISFIED'
                task['goal_satisfied'] = True
                store.put('attempts', 'att-1', attempt)
                store.put('tasks', tid, task)
                store.put(
                    'events',
                    'ev-fin-1',
                    {
                        'event_id': 'ev-fin-1',
                        'attempt_id': 'att-1',
                        'kind': 'execution_finished',
                        'summary': 'Logs verified',
                        'occurred_at': time.time(),
                    },
                )

            await policy.notify({'task_id': tid, 'action_id': 'act-notify-1', 'result_id': None})

        asyncio.run(_drive())
        upstream.push_frame('run.completed', {'run_id': 'run-sse-1', 'session_id': 'eff-s1', 'output': 'done'})
        upstream.finish()

        raw_primary = b''.join(primary_sub)
        events = _parse_sse(raw_primary)
        names = [name for name, _ in events]
        self.assertIn('collab.plan', names)
        self.assertIn('collab.worker.status', names)
        self.assertIn('collab.task.updated', names)
        self.assertIn('collab.completed', names)
        self.assertLess(names.index('collab.plan'), names.index('collab.worker.status'))
        self.assertLess(names.index('collab.worker.status'), names.index('collab.completed'))

        # Verify monotonic seq ordering and mimi-ui/1 schema on every collab.* frame.
        seqs = [payload['seq'] for _, payload in events if 'seq' in payload]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(seqs), len(set(seqs)))

        collab_frames = [(name, p) for name, p in events if name and name.startswith('collab.')]
        for name, frame in collab_frames:
            self.assertEqual(frame['contract'], 'mimi-ui/1')
            self.assertEqual(frame['type'], name)
            self.assertEqual(frame['run_id'], 'run-sse-1')
            self.assertEqual(frame['session_id'], 'eff-s1')
            self.assertEqual(frame['origin_session_id'], 'orig-s1')
            self.assertEqual(frame['message_id'], 'msg-1')
            if name in ('collab.task.updated', 'collab.worker.status'):
                self.assertEqual(set(frame['payload'].keys()), set(CANONICAL_COLLAB_TASK_FIELDS))
                self.assertIsNone(frame['payload']['model'])
            elif name == 'collab.plan':
                self.assertEqual(frame['payload']['total_count'], 1)
                self.assertEqual(len(frame['payload']['tasks']), 1)
                self.assertEqual(set(frame['payload']['tasks'][0].keys()), set(CANONICAL_COLLAB_TASK_FIELDS))
            elif name == 'collab.completed':
                self.assertEqual(frame['payload']['status'], 'done')
                self.assertEqual(frame['payload']['completed_count'], 1)
                self.assertEqual(frame['payload']['total_count'], 1)

        # Verify secondary subscriber replay via RunController.subscribe_run_events(/runs/<rid>/events).
        replay_stream = service.run_control.subscribe_run_events(
            client=hermes,
            sid='orig-s1',
            rid='run-sse-1',
            after_seq=1,
            session_scope_key=('http://127.0.0.1:0', 'default', 'orig-s1'),
        )
        replayed = _parse_sse(b''.join(replay_stream))
        replayed_collab = [(n, p) for n, p in replayed if n and n.startswith('collab.')]
        self.assertTrue(replayed_collab)
        self.assertTrue(all(p['seq'] > 1 for _, p in replayed_collab))
        self.assertIn('collab.plan', [n for n, _ in replayed_collab])
        self.assertIn('collab.completed', [n for n, _ in replayed_collab])
        conn.close()


class HistoryReadbackTests(unittest.TestCase):
    def _build_store_with_tasks(self):
        conn = sqlite3.connect(':memory:', check_same_thread=False)
        migrate_orch(conn)
        lock = threading.RLock()
        store = Store(conn, lock=lock)
        epoch = store.acquire_writer('hist-owner')
        policy = HostPolicy(SimpleNamespace(), {'enabled': True}, SimpleNamespace(_conn=conn, _lock=lock))
        with store.atomic(epoch):
            store.put(
                'tasks',
                'task-done',
                {
                    'task_id': 'task-done',
                    'principal_ref': 'p1',
                    'scope_ref': 'sc1',
                    'ui26_turn_ref': {'scope': ['owner', 'default'], 'operation_id': 'op-1'},
                    'execution_profile_ref': 'research',
                    'goal': 'Done task',
                    'disposition': 'SATISFIED',
                    'current_attempt': 'att-done',
                    'last_progress_at': 100.0,
                },
            )
            store.put(
                'attempts',
                'att-done',
                {
                    'attempt_id': 'att-done',
                    'task_id': 'task-done',
                    'phase': 'TERMINAL',
                    'quiet': True,
                    'execution_binding': {'seat_id': 'research'},
                },
            )
            store.put(
                'tasks',
                'task-unquiet',
                {
                    'task_id': 'task-unquiet',
                    'principal_ref': 'p1',
                    'scope_ref': 'sc1',
                    'ui26_turn_ref': {'scope': ['owner', 'default'], 'operation_id': 'op-1'},
                    'execution_profile_ref': 'coder',
                    'goal': 'Active or crashed worker',
                    'disposition': 'OPEN',
                    'current_attempt': 'att-unquiet',
                    'last_progress_at': 101.0,
                },
            )
            store.put(
                'attempts',
                'att-unquiet',
                {
                    'attempt_id': 'att-unquiet',
                    'task_id': 'task-unquiet',
                    'phase': 'RUNNING',
                    'quiet': False,
                    'execution_binding': {'seat_id': 'coder', 'model': 'gpt-test'},
                },
            )
            # Foreign session task that MUST NOT leak into sess-1 history!
            store.put(
                'tasks',
                'task-foreign',
                {
                    'task_id': 'task-foreign',
                    'principal_ref': 'p1',
                    'scope_ref': 'sc-other',
                    'ui26_turn_ref': {'scope': ['owner', 'default'], 'operation_id': 'op-other'},
                    'execution_profile_ref': 'research',
                    'goal': 'Secret other session task',
                    'disposition': 'SATISFIED',
                    'current_attempt': None,
                    'last_progress_at': 102.0,
                },
            )
        policy.record_task_run_binding(
            ['task-done', 'task-unquiet'],
            run_id='run-hist-1',
            session_id='eff-sess-1',
            origin_session_id='sess-1',
            message_id='m-stream-1',
            runtime_profile='default',
        )
        policy.record_task_run_binding(
            ['task-foreign'],
            run_id='run-other',
            session_id='sess-other',
            origin_session_id='sess-other',
            message_id='m-other',
            runtime_profile='default',
        )
        return conn, store, policy

    def test_history_projects_collab_runs_fail_closed_on_cold_reload_and_isolates_sessions(self):
        conn, store, policy = self._build_store_with_tasks()
        try:
            hermes_history = {
                'session_id': 'eff-sess-1',
                'origin_session_id': 'sess-1',
                'data': [
                    {'id': 1, 'role': 'user', 'content': 'run plan'},
                    {
                        'id': 2,
                        'role': 'assistant',
                        'content': 'Started tasks',
                        'native_message_identity': {
                            'native_identity': 'verified',
                            'role': 'assistant',
                            'run_id': 'run-hist-1',
                            'run_status': 'completed',
                            'origin_session_id': 'sess-1',
                            'session_id': 'eff-sess-1',
                            'message_id': 2,
                            'stream_message_id': 'm-stream-1',
                        },
                    },
                ],
            }
            hermes = _FakeHermesClient(lambda method, path, body=None, stream=False: hermes_history)
            auth = {'authenticated': True, 'principal': 'owner', 'profile': 'default', 'allowed_sessions': ['sess-1']}

            # 1. Cold reload: runtime._runner is None (dead/unstarted) -> unquiet RUNNING worker fails closed to 'blocked'.
            cold_gw = SimpleNamespace(
                closed=False,
                policy=policy,
                runtime=SimpleNamespace(store=store, _closed=False, _runner=None),
            )
            svc_cold = ChatService(
                {
                    'hermes': hermes,
                    'authorize_session': lambda a, s: s == 'sess-1',
                    'orchestration_gateway': cold_gw,
                },
                app=None,
            )
            res_cold = svc_cold.history(Request('GET', '/api/features/target_role/sessions/sess-1/messages', {}, {}, auth=auth), 'sess-1')
            self.assertIn('collab_runs', res_cold)
            self.assertEqual(set(res_cold['collab_runs'].keys()), {'run-hist-1'})
            self.assertNotIn('run-other', res_cold['collab_runs'])
            run_block = res_cold['collab_runs']['run-hist-1']
            self.assertEqual(run_block['completed_count'], 1)
            self.assertEqual(run_block['total_count'], 2)
            by_tid = {t['task_id']: t for t in run_block['tasks']}
            self.assertEqual(by_tid['task-done']['status'], 'done')
            self.assertIsNone(by_tid['task-done']['model'])
            self.assertEqual(by_tid['task-unquiet']['status'], 'blocked')
            self.assertEqual(by_tid['task-unquiet']['model'], 'gpt-test')

            assistant_row = res_cold['data'][1]
            self.assertIn('collab_runs', assistant_row)
            self.assertIn('run-hist-1', assistant_row['collab_runs'])
            self.assertEqual(
                assistant_row['display_metadata']['mimi_collab_runs_v1']['run-hist-1']['status'],
                'blocked',
            )

            # 2. Live runtime: _runner is active (not done) -> unquiet RUNNING worker restores truthfully as 'running'.
            live_gw = SimpleNamespace(
                closed=False,
                policy=policy,
                runtime=SimpleNamespace(store=store, _closed=False, _runner=SimpleNamespace(done=lambda: False)),
            )
            svc_live = ChatService(
                {
                    'hermes': hermes,
                    'authorize_session': lambda a, s: s == 'sess-1',
                    'orchestration_gateway': live_gw,
                },
                app=None,
            )
            res_live = svc_live.history(Request('GET', '/api/features/target_role/sessions/sess-1/messages', {}, {}, auth=auth), 'sess-1')
            live_by_tid = {t['task_id']: t for t in res_live['collab_runs']['run-hist-1']['tasks']}
            self.assertEqual(live_by_tid['task-unquiet']['status'], 'running')
            self.assertEqual(res_live['collab_runs']['run-hist-1']['status'], 'running')
        finally:
            conn.close()


class PayloadClosureTests(unittest.TestCase):
    def test_all_distribution_files_and_required_wave0_wave1_assets_exist_on_disk(self):
        self.assertEqual(len(DISTRIBUTION_FILES), len(set(DISTRIBUTION_FILES)), 'Duplicate entry in DISTRIBUTION_FILES')
        required = [
            'deploy/hermes/plugins/mimi_orchestration/t0_bridge.py',
            'deploy/hermes/plugins/mimi_orchestration/agent_discovery.py',
            'frontend/web/assets/wanzi/manifest.json',
            'frontend/web/shared/avatar/wanzi.js',
            'frontend/web/shared/avatar/wanzi.css',
            'frontend/web/styles/payment-sandbox.css',
            'frontend/web/styles/browser-preview.css',
        ]
        required.extend(p.relative_to(ROOT).as_posix() for p in sorted((ROOT / 'frontend/web/assets/wanzi').glob('*.png')))
        for rel in required:
            self.assertIn(rel, DISTRIBUTION_FILES)
        for rel in DISTRIBUTION_FILES:
            self.assertTrue((ROOT / rel).is_file(), f'Missing payload file on disk: {rel}')


if __name__ == '__main__':
    unittest.main()
