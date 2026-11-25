"""End-to-end fail-closed routine-to-worker handoff tests (pure stdlib unittest)."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from assisthub_core.store import MIGRATIONS, Store as CoreStore
from assisthub_core.ui26_routines import RoutineError, RoutineService
from deploy.hermes.ui26_routines import HermesJobs
from deploy.hermes.ui26_routines_hook import NativeResults
from deploy.mimi_cli.mimi_routine_features import RoutineFeatures
from mimi_orchestration.contracts import stable_id
from mimi_orchestration.execution_port import ProcessProfile
from mimi_orchestration.executor_router import ExecutorRouter
from mimi_orchestration.input_adapter import InputAdapter
from mimi_orchestration.native_executor import NativeExecutor
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate as migrate_orchestration
from mimi_orchestration.store import Store as OrchStore


class _FakeNativeAdapter:
    def __init__(self, input_adapter=None):
        self.input_adapter = input_adapter
        self.started = []
        self.seq = 0

    async def ensure_started(self, attempt_id, basis, execution_binding):
        self.started.append(attempt_id)
        return {'status': 'BOUND', 'native_ref': {'delegation_id': 'del-' + attempt_id, 'instance_id': 'host-1'}}

    async def observe(self, attempt_id):
        return {'status': 'BOUND', 'evidence_ref': 'obs:' + attempt_id}

    async def recovery_snapshot(self, attempt_id):
        return {'events': []}

    async def deliver(self, delivery_id, native_ref, input, basis):
        if self.input_adapter is not None:
            return await self.input_adapter.deliver(delivery_id, native_ref, input, basis)
        return {'status': 'QUEUED'}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        return {'status': 'STOP_REQUESTED'}


class _Harness:
    def __init__(self, root, *, identity_fn=None, binding_overrides=None, provider_override=None, wire_via_features=True):
        self.root = Path(root).resolve()
        self.home = self.root / 'hermes-home'
        self.output_dir = self.home / 'cron' / 'output'
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.core_store = CoreStore(self.root / 'core.db', self.root / 'blobs')
        schema_path = Path(__file__).resolve().parents[5] / 'core/assisthub_core/ui26_schema_routines_guard.sql'
        schema = schema_path.read_text()
        if not any(path.read_text() == schema for _, path in MIGRATIONS):
            if not self.core_store.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_routines'"
            ).fetchone():
                self.core_store.conn.executescript(schema)

        self.orch_conn = sqlite3.connect(self.root / 'orch.db')
        migrate_orchestration(self.orch_conn)
        self.orch_conn.commit()
        self.orch_store = OrchStore(self.orch_conn)
        self.epoch = self.orch_store.acquire_writer('handoff-test')

        self.binding = {
            'provider': 'hermes',
            'job_id': 'job-1',
            'name': 'Daily Brief',
            'owner': 'mimi',
            'seat_id': 'mimi',
            'session_id': 'sid-1',
            'principals': ['owner'],
            'profile': 'default',
            'timezone': 'UTC',
            'history_complete': True,
        }
        if binding_overrides:
            self.binding.update(binding_overrides)

        self.identity = {
            'authenticated': True,
            'principal': 'owner',
            'profile': 'default',
            'allowed_seats': ['mimi'],
            'allowed_sessions': ['sid-1'],
        }
        self.identity_fn = identity_fn or (lambda sel: dict(self.identity) if sel == 'live-owner' else None)

        self.native_results = NativeResults(self.output_dir)
        provider = provider_override or HermesJobs(lambda *a, **k: {'jobs': [], 'job': {'enabled': True}}, self.native_results)
        self.routine_service = RoutineService(self.core_store, {'hermes': provider}, [self.binding])
        self.features = RoutineFeatures(
            home=self.home,
            request=lambda *a, **k: {'jobs': [], 'job': {'enabled': True}},
            bindings=[self.binding],
            producer_selector='mimi-routine-producer',
            browser_selector='live-owner',
        )
        self.services = {
            'routines_guard': self.routine_service,
            'ui26.routine_identity': self._routine_identity,
        }
        self.features._services = self.services

        class _Policy:
            def __init__(self):
                self.runner = SimpleNamespace(
                    _ui26_native_client=SimpleNamespace(call=lambda scope, op, **kw: {'status': 'valid'})
                )

            def resolve_binding(self, task):
                return {'resource_capacities': {'cpu': 4}}

        self.policy = _Policy()
        self.native = _FakeNativeAdapter()
        self.runtime = Runtime(
            self.orch_store,
            self.native,
            writer_epoch=self.epoch,
            resolve_binding=self.policy.resolve_binding,
            verifiers={'check': lambda t, e: True},
            interval=0.01,
        )
        self.loop = None
        self.input_adapter = None
        self.wire_via_features = wire_via_features
        self.seq = 0

    def _routine_identity(self, selector):
        if selector == 'mimi-routine-producer':
            current = self.identity_fn('live-owner')
            return dict(current, routine_producer=True) if current and current.get('authenticated') is True else None
        return self.identity_fn(selector)

    def bind_loop(self, loop, *, with_verifier=True):
        self.loop = loop
        self.input_adapter = InputAdapter(loop, self.runtime, self.emit_event, self.read_events)
        self.native.input_adapter = self.input_adapter
        if with_verifier and self.wire_via_features:
            runner = SimpleNamespace(
                _mimi_orchestration=SimpleNamespace(runtime=self.runtime),
                _mimi_native_bridge=SimpleNamespace(input_bridge=self.input_adapter),
            )
            self.features._bind_orchestration(runner)
        return self.input_adapter

    def emit_event(self, attempt_id, kind, evidence, fact_id=None):
        self.seq += 1
        attempt = self.orch_store.get('attempts', attempt_id)
        event_id = attempt_id + ':' + (fact_id or f'{kind}:{self.seq}')
        event = dict(
            event_id=event_id,
            attempt_id=attempt_id,
            native_ref=deepcopy(attempt['native_ref']),
            native_seq=self.seq,
            kind=kind,
            evidence_ref='journal:' + (fact_id or kind),
            **evidence,
        )
        self.runtime.record_native_event(event)
        return event

    def read_events(self, attempt_id):
        return [e for e in self.orch_store.all('events') if e['attempt_id'] == attempt_id]

    def write_artifact(self, job_id='job-1', filename='2026-11-22_10-00-00.md', text='FULL_ROUTINE_BODY'):
        job_dir = self.output_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        path = job_dir / filename
        path.write_bytes(text.encode('utf-8'))
        return path, self.native_results.reference(job_id, path)

    def record_run(self, run_id='run-1', *, job_id='job-1', status='succeeded', result_ref=None):
        self.routine_service.record_terminal(
            'hermes', job_id, run_id, status, datetime(2026, 11, 22, 10, 0, 0, tzinfo=timezone.utc), result_ref
        )

    def ctx(self, *, principal_ref='owner', ui26_turn_ref=None):
        data = dict(principal_ref=principal_ref, scope_ref='scope-1', origin_event_id='ev-1', writer_epoch=self.epoch)
        if ui26_turn_ref is not None:
            data['ui26_turn_ref'] = ui26_turn_ref
        return data

    def close(self):
        self.features._unbind_orchestration()
        self.orch_conn.close()
        self.core_store.close()


def _node(key='worker', context_refs=()):
    return {
        'node_key': key,
        'goal': 'Consume authorized routine evidence',
        'context_refs': list(context_refs),
        'result_rule': {'kind': 'native_check', 'name': 'check'},
        'execution_profile_ref': 'inherit',
        'environment_ref': 'work',
        'resource_claims': {'cpu': 1},
    }


class RoutineHandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorized_positive_handoff_preserves_views_memory_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            body = 'ROUTINE_SECRET_ALPHA_9918\nLine 2: verified facts\nLine 3: done'
            _, ref = h.write_artifact(text=body)
            h.record_run('run-1', status='succeeded', result_ref=ref)
            sha = hashlib.sha256(body.encode('utf-8')).hexdigest()

            # Snapshot all Core tables before handoff to verify zero Core mutations.
            core_tables = [
                r[0] for r in h.core_store.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                ).fetchall()
            ]
            core_before = {
                t: h.core_store.conn.execute(f'SELECT * FROM "{t}"').fetchall()
                for t in core_tables
            }

            descriptor = {
                'kind': 'routine_result',
                'provider': 'hermes',
                'job_id': 'job-1',
                'run_id': 'run-1',
                'result_ref': ref,
                'expected_sha256': sha,
            }
            ctx = h.ctx(
                principal_ref='["api_server","default","default",null,"user","owner"]',
                ui26_turn_ref={'scope': ['owner', 'default'], 'operation_id': 'op-1'},
            )
            submitted = h.runtime.submit_plan(ctx, 'req-1', 1, [_node('worker', [descriptor])], [])
            self.assertEqual(submitted['outcome'], 'ACCEPTED')
            task_id = submitted['refs']['worker']

            await h.runtime.pump()
            attempt_id = h.orch_store.get('tasks', task_id)['current_attempt']
            attempt = h.orch_store.get('attempts', attempt_id)
            child = SimpleNamespace(session_id='child-sid-1')
            h.input_adapter.bind_child(child, attempt_id, attempt['native_ref'], attempt['basis'])

            messages = []
            h.input_adapter.prepare_request(child, messages)
            self.assertEqual(len(messages), 1)
            self.assertIn(body, messages[0]['content'])
            self.assertIn(sha, messages[0]['content'])

            # Calling prepare_request twice does not duplicate the message.
            h.input_adapter.prepare_request(child, messages)
            self.assertEqual(len(messages), 1)

            # Outgoing request records verified envelope; raw plaintext is NOT in SQLite metadata/memory.
            trace = h.input_adapter.final_request(child, {'messages': messages})
            self.assertFalse(h.input_adapter.tool_allowed(child))
            h.input_adapter.observe_response(child, trace, object())
            self.assertTrue(h.input_adapter.tool_allowed(child))

            # Verify pending_views, last_viewed_at, personal memory, and task/event metadata untouched.
            core_after = {
                t: h.core_store.conn.execute(f'SELECT * FROM "{t}"').fetchall()
                for t in core_tables
            }
            self.assertEqual(core_after, core_before)
            memory_items = h.core_store.conn.execute('SELECT COUNT(*) FROM context_items').fetchone()[0]
            memory_events = h.core_store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0]
            self.assertEqual((memory_items, memory_events), (0, 0))
            for tbl in ('ui26_routines', 'ui26_routine_requests'):
                self.assertEqual(h.core_store.conn.execute(f'SELECT COUNT(*) FROM {tbl}').fetchone()[0], 0)
            view = h.routine_service.call('get', {'provider': 'hermes', 'job_id': 'job-1'}, h.identity)
            self.assertIsNone(view['last_viewed_at'])
            row = h.core_store.conn.execute(
                'SELECT state_json FROM ui26_routines WHERE provider=? AND job_id=?', ('hermes', 'job-1')
            ).fetchone()
            if row is not None:
                state_json = json.loads(row[0])
                self.assertFalse(state_json.get('pending_views'))
                self.assertIsNone(state_json.get('last_viewed_at'))

            for table in ('tasks', 'attempts', 'inputs', 'deliveries', 'events'):
                for record in h.orch_store.all(table):
                    self.assertNotIn(body, json.dumps(record), f'Raw plaintext leaked to {table}')

            # Spoofed request_included without routine_envelopes cannot satisfy downstream task.
            spoof_task_id = h.runtime.submit_plan(ctx, 'req-spoof', 1, [_node('spoof-worker', [descriptor])], [])['refs']['spoof-worker']
            await h.runtime.pump()
            spoof_aid = h.orch_store.get('tasks', spoof_task_id)['current_attempt']
            spoof_att = h.orch_store.get('attempts', spoof_aid)
            spoof_basis = deepcopy(spoof_att['basis'])
            spoof_msg_id = spoof_basis['required_input_ids'][0]
            spoof_did = stable_id(spoof_msg_id, spoof_aid, spoof_att['native_ref'])
            spoof_item = h.orch_store.get('inputs', stable_id(spoof_task_id, spoof_msg_id))
            h.emit_event(spoof_aid, 'input_queued', {'delivery_id': spoof_did, 'message_id': spoof_msg_id, 'input': spoof_item}, fact_id='spoof-q')
            h.emit_event(spoof_aid, 'request_included', {'request_trace_id': 'spoof', 'delivery_ids': [spoof_did], 'basis': spoof_basis}, fact_id='spoof-req')
            h.emit_event(spoof_aid, 'step_observed', {'request_trace_id': 'spoof'}, fact_id='spoof-step')
            h.emit_event(spoof_aid, 'execution_finished', {'receipt_id': 'rcpt-spoof', 'result_ref': 'artifact:spoof', 'basis': spoof_basis}, fact_id='spoof-fin')
            self.assertNotEqual(h.orch_store.get('tasks', spoof_task_id)['disposition'], 'SATISFIED')

            # Complete with the real observed basis -> SATISFIED.
            h.emit_event(
                attempt_id,
                'execution_finished',
                {'receipt_id': 'rcpt-1', 'result_ref': 'artifact:worker-out', 'basis': h.input_adapter.result_basis(child)},
                fact_id='finish-1',
            )
            self.assertEqual(h.orch_store.get('tasks', task_id)['disposition'], 'SATISFIED')

    async def test_append_context_and_uri_reference_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            body = 'APPENDED_ROUTINE_TEXT_7731'
            _, ref = h.write_artifact(text=body)
            h.record_run('run-1', status='succeeded', result_ref=ref)
            sha = hashlib.sha256(body.encode('utf-8')).hexdigest()

            ctx = h.ctx()
            task_id = h.runtime.submit_plan(ctx, 'req-1', 1, [_node('worker', [])], [])['refs']['worker']
            await h.runtime.pump()
            attempt_id = h.orch_store.get('tasks', task_id)['current_attempt']
            attempt = h.orch_store.get('attempts', attempt_id)
            child = SimpleNamespace(session_id='child-sid-ctx')
            h.input_adapter.bind_child(child, attempt_id, attempt['native_ref'], attempt['basis'])

            uri_ref = f'routine://hermes/job-1/run-1?sha256={sha}'
            res = h.runtime.append_context(ctx, 'req-ctx', task_id, 'ctx-routine-1', uri_ref)
            self.assertEqual(res['outcome'], 'ACCEPTED')

            messages = []
            h.input_adapter.prepare_request(child, messages)
            self.assertIn(body, messages[0]['content'])
            trace = h.input_adapter.final_request(child, {'messages': messages})
            h.input_adapter.observe_response(child, trace, object())
            self.assertTrue(h.input_adapter.tool_allowed(child))
            self.assertIn('ctx-routine-1', h.input_adapter.result_basis(child)['required_input_ids'])

    async def test_cold_sqlite_restart_preserves_binding_and_reverifies_without_duplicating_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            h1 = _Harness(tmp)
            h1.bind_loop(asyncio.get_running_loop())
            body = 'COLD_RESTART_VERIFIED_BODY_5512'
            _, ref = h1.write_artifact(text=body)
            h1.record_run('run-1', status='succeeded', result_ref=ref)

            ctx1 = h1.ctx()
            task_id = h1.runtime.submit_plan(ctx1, 'req-1', 1, [_node('worker', [f'routine:hermes:job-1:run-1'])], [])['refs']['worker']
            await h1.runtime.pump()
            attempt1_id = h1.orch_store.get('tasks', task_id)['current_attempt']
            attempt1 = h1.orch_store.get('attempts', attempt1_id)
            child1 = SimpleNamespace(session_id='child-1')
            h1.input_adapter.bind_child(child1, attempt1_id, attempt1['native_ref'], attempt1['basis'])

            # Prepare on first boot, then close child before step_observed -> input_missed + quiet.
            messages1 = []
            h1.input_adapter.prepare_request(child1, messages1)
            self.assertIn(body, messages1[0]['content'])
            h1.input_adapter.close_child(child1)
            h1.emit_event(attempt1_id, 'execution_quiet', {'sessions': ['child-1']}, fact_id='quiet-1')
            inputs_before = len(h1.orch_store.all('inputs'))
            self.assertEqual(inputs_before, 1)
            h1.close()

            # Cold SQLite reopen: fresh stores, RoutineService, RoutineFeatures, Runtime, InputAdapter.
            h2 = _Harness(tmp)
            self.addCleanup(h2.close)
            h2.bind_loop(asyncio.get_running_loop())
            self.assertGreater(h2.epoch, h1.epoch)
            await h2.runtime.pump()
            await h2.runtime.pump()

            # Inputs must NOT be duplicated across cold restart.
            self.assertEqual(len(h2.orch_store.all('inputs')), 1)
            attempt2_id = h2.orch_store.get('tasks', task_id)['current_attempt']
            self.assertNotEqual(attempt2_id, attempt1_id)
            attempt2 = h2.orch_store.get('attempts', attempt2_id)
            child2 = SimpleNamespace(session_id='child-2')
            h2.input_adapter.bind_child(child2, attempt2_id, attempt2['native_ref'], attempt2['basis'])

            messages2 = []
            h2.input_adapter.prepare_request(child2, messages2)
            self.assertIn(body, messages2[0]['content'])
            # Reopen InputAdapter on the SAME attempt after input_queued persisted: no duplicate input_queued, still live-verifies.
            events_before_rebind = len(h2.orch_store.all('events'))
            rebound_adapter = InputAdapter(asyncio.get_running_loop(), h2.runtime, h2.emit_event, h2.read_events)
            rebound_child = SimpleNamespace(session_id='child-2')
            rebound_adapter.bind_child(rebound_child, attempt2_id, attempt2['native_ref'], attempt2['basis'])
            rebound_msgs = []
            rebound_adapter.prepare_request(rebound_child, rebound_msgs)
            self.assertIn(body, rebound_msgs[0]['content'])
            self.assertEqual(len(h2.orch_store.all('events')), events_before_rebind)
            trace2 = rebound_adapter.final_request(rebound_child, {'messages': rebound_msgs})
            rebound_adapter.observe_response(rebound_child, trace2, object())
            self.assertTrue(rebound_adapter.tool_allowed(rebound_child))
            h2.emit_event(
                attempt2_id,
                'execution_finished',
                {'receipt_id': 'rcpt-2', 'result_ref': 'artifact:resumed', 'basis': rebound_adapter.result_basis(rebound_child)},
                fact_id='finish-2',
            )
            self.assertEqual(h2.orch_store.get('tasks', task_id)['disposition'], 'SATISFIED')
            self.assertEqual(len(h2.orch_store.all('inputs')), 1)

    async def test_revoked_authorization_before_and_after_request_prep(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            _, ref = h.write_artifact(text='AUTHORIZED_TEXT')
            h.record_run('run-1', status='succeeded', result_ref=ref)
            task_id = h.runtime.submit_plan(h.ctx(), 'req-1', 1, [_node('worker', ['routine:hermes:job-1:run-1'])], [])['refs']['worker']
            await h.runtime.pump()
            attempt_id = h.orch_store.get('tasks', task_id)['current_attempt']
            attempt = h.orch_store.get('attempts', attempt_id)
            child = SimpleNamespace(session_id='child-1')
            h.input_adapter.bind_child(child, attempt_id, attempt['native_ref'], attempt['basis'])

            # Case 1: revoked BEFORE prepare_request -> fails closed.
            h.identity['authenticated'] = False
            messages = []
            with self.assertRaisesRegex(RuntimeError, 'ROUTINE_VERIFICATION_FAILED:AUTH_REQUIRED'):
                h.input_adapter.prepare_request(child, messages)
            self.assertEqual(messages, [])
            with self.assertRaisesRegex(RuntimeError, 'MANAGED_REQUEST_NOT_PREPARED'):
                h.input_adapter.final_request(child, {'messages': []})
            self.assertFalse(h.input_adapter.tool_allowed(child))

            # Restore auth, complete request prep + final + observe -> tool_allowed becomes True.
            h.identity['authenticated'] = True
            h.input_adapter.prepare_request(child, messages)
            trace = h.input_adapter.final_request(child, {'messages': messages})
            h.input_adapter.observe_response(child, trace, object())
            self.assertTrue(h.input_adapter.tool_allowed(child))

            # Case 2: revoked AFTER request prep BEFORE tool_allowed -> tool_allowed fails closed!
            h.identity['authenticated'] = False
            self.assertFalse(h.input_adapter.tool_allowed(child))

            # Case 3: revoked right after prepare_request BEFORE final_request -> final_request fails closed!
            h.identity['authenticated'] = True
            messages2 = []
            h.input_adapter.prepare_request(child, messages2)
            h.identity['authenticated'] = False
            with self.assertRaisesRegex(RuntimeError, 'ROUTINE_VERIFICATION_FAILED:AUTH_REQUIRED'):
                h.input_adapter.final_request(child, {'messages': messages2})

    async def test_wrong_profile_seat_session_principal_and_producer_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            _, ref = h.write_artifact(text='SCOPED_TEXT')
            h.record_run('run-1', status='succeeded', result_ref=ref)
            task_id = h.runtime.submit_plan(h.ctx(), 'req-1', 1, [_node('worker', ['routine:hermes:job-1:run-1'])], [])['refs']['worker']
            await h.runtime.pump()
            attempt_id = h.orch_store.get('tasks', task_id)['current_attempt']
            attempt = h.orch_store.get('attempts', attempt_id)
            child = SimpleNamespace(session_id='child-1')
            h.input_adapter.bind_child(child, attempt_id, attempt['native_ref'], attempt['basis'])

            for field, bad_val in (
                ('profile', 'other-profile'),
                ('allowed_seats', ['other-seat']),
                ('allowed_sessions', ['other-session']),
                ('principal', 'mallory'),
            ):
                saved = deepcopy(h.identity)
                h.identity[field] = bad_val
                with self.assertRaises(RoutineError) as caught:
                    h.routine_service.read_authorized_result({'provider': 'hermes', 'job_id': 'job-1', 'run_id': 'run-1'}, h.identity)
                self.assertEqual(caught.exception.code, 'ROUTINE_FORBIDDEN')
                with self.assertRaisesRegex(RuntimeError, 'ROUTINE_VERIFICATION_FAILED:ROUTINE_FORBIDDEN'):
                    h.input_adapter.prepare_request(child, [])
                h.identity = saved

            # Producer selector cannot consume handoff evidence.
            with self.assertRaises(RoutineError) as caught:
                h.features.resolve_routine_evidence(
                    'routine:hermes:job-1:run-1',
                    services={
                        'routines_guard': h.routine_service,
                        'ui26.routine_identity': lambda _: {**h.identity, 'routine_producer': True},
                    },
                )
            self.assertEqual(caught.exception.code, 'ROUTINE_FORBIDDEN')

            # Cross-principal task (either principal_ref or ui26_turn_ref.scope) trying to consume owner's routine fails closed!
            for bad_label, bad_ctx in (
                ('principal', h.ctx(principal_ref='mallory')),
                ('turn_scope', h.ctx(principal_ref='["api_server","default","default",null,"user","owner"]', ui26_turn_ref={'scope': ['mallory', 'default'], 'operation_id': 'op-bad'})),
            ):
                bad_task_id = h.runtime.submit_plan(
                    bad_ctx,
                    'req-bad-' + bad_label,
                    1,
                    [_node('bad-worker-' + bad_label, ['routine:hermes:job-1:run-1'])],
                    [],
                )['refs']['bad-worker-' + bad_label]
                await h.runtime.pump()
                bad_attempt_id = h.orch_store.get('tasks', bad_task_id)['current_attempt']
                bad_attempt = h.orch_store.get('attempts', bad_attempt_id)
                bad_child = SimpleNamespace(session_id='child-' + bad_label)
                h.input_adapter.bind_child(bad_child, bad_attempt_id, bad_attempt['native_ref'], bad_attempt['basis'])
                with self.assertRaisesRegex(RuntimeError, 'ROUTINE_SCOPE_MISMATCH'):
                    h.input_adapter.prepare_request(bad_child, [])

    async def test_missing_verifier_fails_closed_while_non_routine_tasks_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp, wire_via_features=False)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop(), with_verifier=False)
            _, ref = h.write_artifact(text='NEEDS_VERIFIER')
            h.record_run('run-1', status='succeeded', result_ref=ref)

            # Routine task with missing verifier fails closed.
            rt_id = h.runtime.submit_plan(h.ctx(), 'req-rt', 1, [_node('rt', ['routine:hermes:job-1:run-1'])], [])['refs']['rt']
            # Legacy non-routine task without verifier still succeeds.
            leg_id = h.runtime.submit_plan(h.ctx(), 'req-leg', 1, [_node('leg', ['artifact:plain'])], [])['refs']['leg']
            await h.runtime.pump()

            rt_aid = h.orch_store.get('tasks', rt_id)['current_attempt']
            rt_child = SimpleNamespace(session_id='child-rt')
            h.input_adapter.bind_child(rt_child, rt_aid, h.orch_store.get('attempts', rt_aid)['native_ref'], h.orch_store.get('attempts', rt_aid)['basis'])
            with self.assertRaisesRegex(RuntimeError, 'ROUTINE_VERIFIER_UNAVAILABLE'):
                h.input_adapter.prepare_request(rt_child, [])
            self.assertFalse(h.input_adapter.tool_allowed(rt_child))

            leg_aid = h.orch_store.get('tasks', leg_id)['current_attempt']
            leg_child = SimpleNamespace(session_id='child-leg')
            h.input_adapter.bind_child(leg_child, leg_aid, h.orch_store.get('attempts', leg_aid)['native_ref'], h.orch_store.get('attempts', leg_aid)['basis'])
            leg_msgs = []
            h.input_adapter.prepare_request(leg_child, leg_msgs)
            leg_trace = h.input_adapter.final_request(leg_child, {'messages': leg_msgs})
            h.input_adapter.observe_response(leg_child, leg_trace, object())
            self.assertTrue(h.input_adapter.tool_allowed(leg_child))

    async def test_tampered_body_sha256_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Test 1: real NativeResults file overwrite on disk fails closed.
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            path, ref = h.write_artifact(text='ORIGINAL_BODY')
            h.record_run('run-1', status='succeeded', result_ref=ref)
            task_id = h.runtime.submit_plan(h.ctx(), 'req-1', 1, [_node('worker', [{'provider': 'hermes', 'job_id': 'job-1', 'run_id': 'run-1', 'result_ref': ref}])], [])['refs']['worker']
            await h.runtime.pump()
            aid = h.orch_store.get('tasks', task_id)['current_attempt']
            child = SimpleNamespace(session_id='child-1')
            h.input_adapter.bind_child(child, aid, h.orch_store.get('attempts', aid)['native_ref'], h.orch_store.get('attempts', aid)['basis'])
            path.write_text('TAMPERED_BODY')
            with self.assertRaisesRegex(RuntimeError, 'ROUTINE_VERIFICATION_FAILED:RESULT_CHANGED'):
                h.input_adapter.prepare_request(child, [])

        with tempfile.TemporaryDirectory() as tmp:
            # Test 2: stub provider returns altered text after observe -> tool_allowed catches SHA-256 tamper!
            body_box = ['GOOD_BODY_V1']
            stub_provider = SimpleNamespace(read_result=lambda job_id, rref: {'text': body_box[0], 'result_ref': rref})
            h = _Harness(tmp, provider_override=stub_provider)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            good_sha = hashlib.sha256(b'GOOD_BODY_V1').hexdigest()
            h.record_run('run-1', status='succeeded', result_ref='plain-ref-1')

            # First verify expected_sha256 mismatch is caught directly by RoutineService.
            with self.assertRaises(RoutineError) as caught:
                h.routine_service.read_authorized_result(
                    {'provider': 'hermes', 'job_id': 'job-1', 'run_id': 'run-1', 'expected_sha256': '0' * 64},
                    h.identity,
                )
            self.assertEqual(caught.exception.code, 'RESULT_TAMPERED')

            task_id = h.runtime.submit_plan(
                h.ctx(),
                'req-1',
                1,
                [_node('worker', [{'kind': 'routine_result', 'provider': 'hermes', 'job_id': 'job-1', 'run_id': 'run-1'}])],
                [],
            )['refs']['worker']
            await h.runtime.pump()
            aid = h.orch_store.get('tasks', task_id)['current_attempt']
            child = SimpleNamespace(session_id='child-1')
            h.input_adapter.bind_child(child, aid, h.orch_store.get('attempts', aid)['native_ref'], h.orch_store.get('attempts', aid)['basis'])
            msgs = []
            h.input_adapter.prepare_request(child, msgs)
            self.assertIn(good_sha, msgs[0]['content'])
            trace = h.input_adapter.final_request(child, {'messages': msgs})
            h.input_adapter.observe_response(child, trace, object())
            self.assertTrue(h.input_adapter.tool_allowed(child))

            # Tamper returned body before tool_allowed.
            body_box[0] = 'TAMPERED_BODY_V2'
            self.assertFalse(h.input_adapter.tool_allowed(child))

    async def test_missing_body_and_non_succeeded_run_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            path, ref = h.write_artifact(text='IGNORED')
            h.record_run('run-failed', status='failed', result_ref=ref)
            h.record_run('run-cancelled', status='cancelled', result_ref=ref)
            h.record_run('run-noref', status='succeeded', result_ref=None)
            missing_path, missing_ref = h.write_artifact(filename='2026-11-22_10-00-01.md', text='WILL_DELETE')
            missing_path.unlink()
            h.record_run('run-missing-file', status='succeeded', result_ref=missing_ref)

            for run_id, expected_code in (
                ('run-unknown', 'RESULT_UNAVAILABLE'),
                ('run-failed', 'RESULT_UNAVAILABLE'),
                ('run-cancelled', 'RESULT_UNAVAILABLE'),
                ('run-noref', 'RESULT_UNAVAILABLE'),
                ('run-missing-file', 'RESULT_UNAVAILABLE'),
            ):
                with self.assertRaises(RoutineError) as caught:
                    h.routine_service.read_authorized_result(
                        {'provider': 'hermes', 'job_id': 'job-1', 'run_id': run_id}, h.identity
                    )
                self.assertEqual(caught.exception.code, expected_code, run_id)

            task_id = h.runtime.submit_plan(h.ctx(), 'req-fail', 1, [_node('worker', ['routine:hermes:job-1:run-failed'])], [])['refs']['worker']
            await h.runtime.pump()
            aid = h.orch_store.get('tasks', task_id)['current_attempt']
            child = SimpleNamespace(session_id='child-1')
            h.input_adapter.bind_child(child, aid, h.orch_store.get('attempts', aid)['native_ref'], h.orch_store.get('attempts', aid)['basis'])
            with self.assertRaisesRegex(RuntimeError, 'ROUTINE_VERIFICATION_FAILED:RESULT_UNAVAILABLE'):
                h.input_adapter.prepare_request(child, [])
            self.assertFalse(h.input_adapter.tool_allowed(child))

            # Malformed routine refs are rejected at command ingress.
            for bad_ref in (
                'routine:hermes:onlytwo',
                'routine://hermes/job-only',
                {'kind': 'routine_result', 'provider': 'hermes', 'job_id': 'job-1', 'run_id': 'run-1', 'text': 'spoofed'},
            ):
                bad = h.runtime.submit_plan(h.ctx(), 'bad-' + str(bad_ref), 1, [_node('b', [bad_ref])], [])
                self.assertEqual(bad['outcome'], 'REJECTED')
                self.assertEqual(bad['waiting_reason'], 'ROUTINE_REF_INVALID')

            # Reserved routine: message_id cannot be forged by append_context.
            forged = h.runtime.append_context(h.ctx(), 'forge', task_id, 'routine:forged', 'plain')
            self.assertEqual(forged['outcome'], 'REJECTED')
            self.assertEqual(forged['waiting_reason'], 'MESSAGE_ID_RESERVED')

    async def test_midflight_task_amendment_supersedes_old_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            body1 = 'ROUTINE_RUN_ONE_BODY'
            body2 = 'ROUTINE_RUN_TWO_BODY'
            _, ref1 = h.write_artifact(filename='2026-11-22_10-00-01.md', text=body1)
            _, ref2 = h.write_artifact(filename='2026-11-22_10-00-02.md', text=body2)
            h.record_run('run-1', status='succeeded', result_ref=ref1)
            h.record_run('run-2', status='succeeded', result_ref=ref2)

            ctx = h.ctx()
            task_id = h.runtime.submit_plan(ctx, 'req-1', 1, [_node('worker', ['routine:hermes:job-1:run-1'])], [])['refs']['worker']
            await h.runtime.pump()
            attempt1_id = h.orch_store.get('tasks', task_id)['current_attempt']
            attempt1 = h.orch_store.get('attempts', attempt1_id)
            child1 = SimpleNamespace(session_id='child-1')
            h.input_adapter.bind_child(child1, attempt1_id, attempt1['native_ref'], attempt1['basis'])

            msgs1 = []
            h.input_adapter.prepare_request(child1, msgs1)
            self.assertIn(body1, msgs1[0]['content'])
            trace1 = h.input_adapter.final_request(child1, {'messages': msgs1})
            h.input_adapter.observe_response(child1, trace1, object())
            self.assertTrue(h.input_adapter.tool_allowed(child1))
            stale_basis = h.input_adapter.result_basis(child1)

            # Mid-flight amendment replaces context_refs with run-2.
            amended = h.runtime.amend_task(
                ctx, 'req-amend', task_id, 1, 'amend-1',
                {'context_refs': ['routine:hermes:job-1:run-2'], 'text': 'Use run-2 instead'},
            )
            self.assertEqual(amended['outcome'], 'ACCEPTED')

            # Old attempt must NOT advance downstream!
            self.assertFalse(h.input_adapter.tool_allowed(child1))
            h.emit_event(attempt1_id, 'execution_finished', {'receipt_id': 'r1', 'result_ref': 'art1', 'basis': stale_basis}, fact_id='fin1')
            self.assertNotEqual(h.orch_store.get('tasks', task_id)['disposition'], 'SATISFIED')

            # Finish closing attempt 1, advance to superseded attempt 2.
            h.input_adapter.close_child(child1)
            h.emit_event(attempt1_id, 'execution_quiet', {'sessions': ['child-1']}, fact_id='q1')
            await h.runtime.pump()
            await h.runtime.pump()

            attempt2_id = h.orch_store.get('tasks', task_id)['current_attempt']
            self.assertNotEqual(attempt2_id, attempt1_id)
            self.assertIsNone(h.runtime.current_basis(attempt1_id))
            with self.assertRaisesRegex(RuntimeError, 'STALE_MANAGED_ATTEMPT'):
                h.input_adapter.prepare_request(child1, [])

            attempt2 = h.orch_store.get('attempts', attempt2_id)
            child2 = SimpleNamespace(session_id='child-2')
            h.input_adapter.bind_child(child2, attempt2_id, attempt2['native_ref'], attempt2['basis'])
            msgs2 = []
            h.input_adapter.prepare_request(child2, msgs2)
            combined2 = '\n'.join(m['content'] for m in msgs2)
            self.assertIn(body2, combined2)
            self.assertNotIn(body1, combined2)
            trace2 = h.input_adapter.final_request(child2, {'messages': msgs2})
            h.input_adapter.observe_response(child2, trace2, object())
            self.assertTrue(h.input_adapter.tool_allowed(child2))
            h.emit_event(attempt2_id, 'execution_finished', {'receipt_id': 'r2', 'result_ref': 'art2', 'basis': h.input_adapter.result_basis(child2)}, fact_id='fin2')
            self.assertEqual(h.orch_store.get('tasks', task_id)['disposition'], 'SATISFIED')

    async def test_process_executor_refuses_routine_evidence_before_reservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            import sys
            db = sqlite3.connect(':memory:')
            migrate_orchestration(db)
            db.commit()
            store = OrchStore(db)
            epoch = store.acquire_writer('proc-test')
            profile = ProcessProfile(
                'echo', 'tool_exec',
                (sys.executable, '-I', '-c', 'import sys; print(sys.stdin.read())'),
                tmp, {}, 2, 4096, input_mode='json',
            )
            runtime = Runtime(
                store, None, writer_epoch=epoch,
                resolve_binding=lambda t: dict(profile.descriptor(), resource_capacities={'cpu': 1}),
                verifiers={'check': lambda t, e: True}, interval=0.01,
            )
            bridge = ProcessBridge(asyncio.get_running_loop(), {'echo': profile}, lambda *_: True, interval=0.01)
            port = NativeExecutor(db, bridge, runtime.record_native_event, input_adapter=bridge)
            runtime.adapter = ExecutorRouter(store, None, port)
            ctx = dict(principal_ref='owner', scope_ref='s', origin_event_id='o', writer_epoch=epoch)
            task_id = runtime.submit_plan(ctx, 'p1', 1, [_node('proc', ['routine:hermes:job-1:run-1'])], [])['refs']['proc']
            await runtime.pump()
            task = store.get('tasks', task_id)
            self.assertIsNone(task['current_attempt'])
            self.assertEqual(task['waiting_reason'], 'WAIT_CAPABILITY')
            self.assertEqual(task['repair_needed']['kind'], 'executor_required_input_unsupported')
            await bridge.close()
            db.close()

    async def test_amend_content_ref_and_features_unbind_on_close(self):
        import sys
        import threading
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            self.addCleanup(h.close)
            h.bind_loop(asyncio.get_running_loop())
            body = 'AMEND_CONTENT_REF_ROUTINE_BODY'
            _, ref = h.write_artifact(text=body)
            h.record_run('run-1', status='succeeded', result_ref=ref)
            ctx = h.ctx()
            task_id = h.runtime.submit_plan(ctx, 'req-1', 1, [_node('worker', [])], [])['refs']['worker']
            res = h.runtime.amend_task(
                ctx, 'req-amend', task_id, 1, 'amend-content-ref',
                {'content_ref': {'kind': 'routine_result', 'provider': 'hermes', 'job_id': 'job-1', 'run_id': 'run-1'}, 'text': 'Read attached routine'},
            )
            self.assertEqual(res['outcome'], 'ACCEPTED')
            await h.runtime.pump()
            attempt_id = h.orch_store.get('tasks', task_id)['current_attempt']
            attempt = h.orch_store.get('attempts', attempt_id)
            child = SimpleNamespace(session_id='child-amend')
            h.input_adapter.bind_child(child, attempt_id, attempt['native_ref'], attempt['basis'])
            msgs = []
            h.input_adapter.prepare_request(child, msgs)
            self.assertIn(body, msgs[0]['content'])
            trace = h.input_adapter.final_request(child, {'messages': msgs})
            h.input_adapter.observe_response(child, trace, object())
            self.assertTrue(h.input_adapter.tool_allowed(child))

            # Closing RoutineFeatures unbinds routine_verifier from runtime and input_adapter.
            from deploy.hermes import ui26_routines_hook as hooks
            hook = SimpleNamespace(job_ids={'job-1'}, tick=lambda: None)
            worker = SimpleNamespace(is_alive=lambda: False)
            h.features._hook = hook
            h.features._lifecycle = (threading.Event(), object(), worker, worker)
            fake_gateway = SimpleNamespace(run=SimpleNamespace(_stop_cron_provider=lambda p: None))
            fake_cron = SimpleNamespace(scheduler=SimpleNamespace(get_running_job_ids=lambda: []))
            with patch.dict(sys.modules, {'gateway': fake_gateway, 'gateway.run': fake_gateway.run, 'cron': fake_cron, 'cron.scheduler': fake_cron.scheduler}), \
                 patch.object(hooks, '_HOOK', hook):
                closed = await h.features.close()
            self.assertEqual(closed['state'], 'closed')
            self.assertIsNone(h.runtime.routine_verifier)
            self.assertIsNone(h.input_adapter.routine_verifier)
            self.assertFalse(h.input_adapter.tool_allowed(child))


if __name__ == '__main__':
    unittest.main()
