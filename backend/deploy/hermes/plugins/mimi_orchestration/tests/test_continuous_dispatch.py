"""Tests for W02 Continuous Dispatch, Heartbeat/Stranded Recovery & SEAM-02 ResultCapsule."""
import asyncio
from copy import deepcopy
import hashlib
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

for _p in (
    Path(__file__).resolve().parents[5],
    Path(__file__).resolve().parents[5] / 'core',
    Path(__file__).resolve().parents[2],
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mimi_orchestration.contracts import stable_id
from mimi_orchestration.input_adapter import InputAdapter
from mimi_orchestration.native_executor import NativeExecutor, migration_sql as native_migration_sql
from mimi_orchestration.runtime import Runtime, ResultCapsuleError, extract_and_verify_result_capsule
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store


class _Clock:
    def __init__(self, initial=1000.0):
        self.now = float(initial)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)
        return self.now


class _FakeAdapter:
    def __init__(self):
        self.started = []
        self.observed = []
        self.nudged = []
        self.delivered = []
        self.stops = []
        self.observe_status = {}
        self.nudge_status = 'NUDGED'

    async def ensure_started(self, attempt_id, basis, execution_binding):
        self.started.append(attempt_id)
        return {'status': 'BOUND', 'native_ref': {'delegation_id': 'del-' + attempt_id, 'instance_id': 'host-1'}}

    async def observe(self, attempt_id):
        self.observed.append(attempt_id)
        status = self.observe_status.get(attempt_id, 'BOUND')
        return {'status': status, 'evidence_ref': 'obs:' + attempt_id}

    async def recovery_snapshot(self, attempt_id):
        return {'events': []}

    async def deliver(self, delivery_id, native_ref, input, basis):
        self.delivered.append((delivery_id, native_ref, input))
        return {'status': 'QUEUED'}

    async def nudge(self, attempt_id, native_ref, payload):
        self.nudged.append((attempt_id, native_ref, payload))
        return {'status': self.nudge_status}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        self.stops.append(attempt_id)
        return {'status': 'STOP_REQUESTED'}


def _node(key='worker', **extra):
    base = dict(
        node_key=key,
        goal='Execute ' + key,
        context_refs=[],
        result_rule={'kind': 'native_check', 'name': 'check'},
        execution_profile_ref='inherit',
        environment_ref='work',
        resource_claims={'cpu': 1},
    )
    base.update(extra)
    return base


def _setup(path=':memory:', *, clock=None, quiet_hours=None, cooldown=0.5, max_retries=3,
           verifier=True, capsule_reader=None, require_result_capsule=False):
    conn = sqlite3.connect(path)
    migrate(conn)
    conn.commit()
    store = Store(conn)
    epoch = store.acquire_writer('w02-test')
    adapter = _FakeAdapter()
    notifications = []

    async def notify(payload):
        notifications.append(payload)

    runtime = Runtime(
        store,
        adapter,
        writer_epoch=epoch,
        resolve_binding=lambda t: {'resource_capacities': {'cpu': 8}},
        verifiers={'check': lambda t, e: True} if verifier else {},
        notify=notify,
        interval=0.05,
        clock=clock,
        quiet_hours=quiet_hours,
        recovery_cooldown=cooldown,
        max_zero_progress_retries=max_retries,
        capsule_reader=capsule_reader,
        require_result_capsule=require_result_capsule,
    )
    ctx = dict(principal_ref='owner', scope_ref='scope-1', origin_event_id='ev-1', writer_epoch=epoch)
    return conn, store, runtime, adapter, notifications, ctx


def _emit(runtime, store, attempt_id, kind, suffix=None, **extra):
    attempt = store.get('attempts', attempt_id)
    ev = dict(
        event_id=f"{kind}:{attempt_id}:{suffix or '1'}",
        attempt_id=attempt_id,
        native_ref=deepcopy(attempt['native_ref']),
        native_seq=1,
        kind=kind,
        evidence_ref='ev:' + (suffix or kind),
    )
    ev.update(extra)
    runtime.record_native_event(ev)
    return ev


class ContinuousDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_nudge_on_premature_worker_stop_preserves_attempt_and_deadline(self):
        clock = _Clock(1000.0)
        conn, store, rt, adapter, _, ctx = _setup(clock=clock, cooldown=5.0, max_retries=2)
        self.addCleanup(conn.close)
        deadline = 1500.0
        task_id = rt.submit_plan(ctx, 'req-1', 1, [_node('a', deadline=deadline)], [])['refs']['a']
        await rt.pump()
        attempt_id = store.get('tasks', task_id)['current_attempt']
        self.assertEqual(store.get('tasks', task_id)['original_attempt_id'], attempt_id)
        self.assertEqual(store.get('attempts', attempt_id)['deadline'], deadline)

        # Worker emits premature stop while still live (not quiet).
        _emit(rt, store, attempt_id, 'execution_started', 's1')
        _emit(rt, store, attempt_id, 'premature_stop', 'p1', reason='worker_stopped_early')
        await rt.pump()

        self.assertEqual(len(adapter.nudged), 1)
        nudged_aid, _, payload = adapter.nudged[0]
        self.assertEqual(nudged_aid, attempt_id)
        self.assertEqual(payload['original_attempt_id'], attempt_id)
        self.assertEqual(payload['deadline'], deadline)
        self.assertEqual(store.get('tasks', task_id)['generation'], 1)

        # Worker completes after nudge -> SATISFIED on same attempt_id.
        attempt = store.get('attempts', attempt_id)
        _emit(rt, store, attempt_id, 'execution_finished', 'f1', receipt_id='r1', result_ref='art:1', basis=attempt['basis'])
        self.assertEqual(store.get('tasks', task_id)['disposition'], 'SATISFIED')
        self.assertEqual(store.get('tasks', task_id)['current_attempt'], attempt_id)
        self.assertEqual(store.get('tasks', task_id)['deadline'], deadline)

    async def test_native_executor_nudge_falls_back_to_input_adapter_deliver(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        for sql in native_migration_sql():
            conn.execute(sql)
        conn.commit()
        delivered = []

        class _FakeBridge:
            instance_id = 'host-1'
            def attach(self, executor): pass
            def preflight(self, binding): return None
            def start(self, *args): pass

        class _FakeInput:
            async def deliver(self, delivery_id, native_ref, inp, basis):
                delivered.append((delivery_id, native_ref, inp, basis))
                return {'status': 'QUEUED'}

        executor = NativeExecutor(conn, _FakeBridge(), lambda ev: None, input_adapter=_FakeInput())
        basis = {'task_revision': 1, 'dependency_results': {}, 'required_input_ids': []}
        started = await executor.ensure_started('att-1', basis, {'goal': 'x'})
        res = await executor.nudge('att-1', started['native_ref'], {'nudge_seq': 1, 'reason': 'stop_nudge', 'basis': basis})
        self.assertEqual(res['status'], 'QUEUED')
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0][2]['kind'], 'continuation_nudge')

    async def test_stranded_quiet_recovery_respects_cooldown_retry_limit_and_deadline(self):
        clock = _Clock(1000.0)
        conn, store, rt, adapter, _, ctx = _setup(clock=clock, cooldown=10.0, max_retries=2)
        self.addCleanup(conn.close)
        deadline = 1050.0
        task_id = rt.submit_plan(ctx, 'req-1', 1, [_node('a', deadline=deadline)], [])['refs']['a']
        await rt.pump()
        a1 = store.get('tasks', task_id)['current_attempt']

        # Attempt 1 goes quiet prematurely without execution_finished.
        _emit(rt, store, a1, 'execution_quiet', 'q1')
        await rt.pump()
        # Cooldown active (10s) -> must NOT redispatch immediately.
        self.assertEqual(store.get('tasks', task_id)['current_attempt'], a1)
        self.assertEqual(store.get('tasks', task_id)['zero_progress_count'], 0)

        # Advance past cooldown -> recovery attempt 2 preserves original_attempt_id & deadline.
        clock.advance(10.0)
        await rt.pump()
        a2 = store.get('tasks', task_id)['current_attempt']
        self.assertNotEqual(a2, a1)
        task = store.get('tasks', task_id)
        self.assertEqual(task['original_attempt_id'], a1)
        self.assertEqual(task['deadline'], deadline)
        self.assertEqual(task['zero_progress_count'], 1)
        self.assertEqual(store.get('attempts', a2)['execution_binding']['recovery_context']['original_attempt_id'], a1)
        self.assertEqual(store.get('attempts', a2)['execution_binding']['recovery_context']['deadline'], deadline)

        # Attempt 2 also goes quiet prematurely -> recovery attempt 3 after cooldown.
        _emit(rt, store, a2, 'execution_quiet', 'q2')
        clock.advance(10.0)
        await rt.pump()
        a3 = store.get('tasks', task_id)['current_attempt']
        self.assertNotEqual(a3, a2)
        self.assertEqual(store.get('tasks', task_id)['zero_progress_count'], 2)

        # Attempt 3 goes quiet prematurely -> bounded retry limit (2) exhausted!
        _emit(rt, store, a3, 'execution_quiet', 'q3')
        clock.advance(10.0)
        await rt.pump()
        task = store.get('tasks', task_id)
        self.assertEqual(task['current_attempt'], a3)
        self.assertEqual(task['waiting_reason'], 'WAIT_INPUT')
        self.assertEqual(task['repair_needed']['kind'], 'zero_progress_limit_exceeded')

        # Explicit resume resets zero_progress_count, but deadline expiry still blocks!
        clock.advance(25.0)  # now = 1055.0 >= deadline (1050.0)
        res = rt.resume_task(ctx, 'resume-1', task_id, 1)
        self.assertEqual(res['outcome'], 'ACCEPTED')
        await rt.pump()
        task = store.get('tasks', task_id)
        self.assertEqual(task['current_attempt'], a3)
        self.assertEqual(task['deadline'], deadline)  # Never extended!
        self.assertEqual(task['repair_needed']['kind'], 'deadline_exceeded')

    async def test_coordinator_stop_and_runtime_restart_recover_stranded_work(self):
        clock = _Clock(2000.0)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'state.db'
            conn1, store1, rt1, adapter1, _, ctx1 = _setup(db_path, clock=clock, cooldown=1.0)
            deadline = 3000.0
            refs = rt1.submit_plan(ctx1, 'plan-1', 1, [_node('a', deadline=deadline), _node('b', deadline=deadline)], [])['refs']
            # Only pump once partially by running _advance inside atomic for 'a' only, or start 'a' and hold 'b' queued.
            await rt1.pump()
            a1 = store1.get('tasks', refs['a'])['current_attempt']
            # Mark b as having stopped coordinator while a1 is live and c is queued after upstream.
            c_id = rt1.submit_plan(ctx1, 'plan-2', 1, [_node('c', deadline=deadline)], [{'upstream': refs['a'], 'downstream': 'c', 'required_revision': 1}])['refs']['c']
            refs['c'] = c_id
            await rt1.notify_coordinator_stopped('scope-1')
            self.assertEqual(store1.get('tasks', refs['a'])['last_recovery_reason'], 'coordinator_stopped')
            conn1.close()

            # Simulate cold restart with new writer epoch.
            conn2, store2, rt2, adapter2, _, ctx2 = _setup(db_path, clock=clock, cooldown=1.0)
            self.addCleanup(conn2.close)
            await rt2.start()
            try:
                for _ in range(20):
                    if a1 in adapter2.observed:
                        break
                    await asyncio.sleep(0.01)
                # Original attempt_id and deadline preserved; no duplicate attempt spawned on live attempt.
                self.assertIn(a1, adapter2.observed)
                self.assertEqual(adapter2.started, [])
                self.assertEqual(store2.get('tasks', refs['a'])['current_attempt'], a1)
                self.assertEqual(store2.get('tasks', refs['a'])['deadline'], deadline)

                # Finish 'a' -> 'c' auto-dispatches without any user turn!
                _emit(rt2, store2, a1, 'execution_finished', 'fa', receipt_id='ra', result_ref='art:a', basis=store2.get('attempts', a1)['basis'])
                for _ in range(30):
                    if store2.get('tasks', refs['c'])['current_attempt'] is not None:
                        break
                    await asyncio.sleep(0.01)
                c_att = store2.get('tasks', refs['c'])['current_attempt']
                self.assertIsNotNone(c_att)
                self.assertEqual(store2.get('tasks', refs['c'])['deadline'], deadline)
                self.assertIn(c_att, adapter2.started)
            finally:
                await rt2.close()

    async def test_quiet_hours_defers_notifications_only_without_blocking_progress(self):
        # 2026-11-25 23:00:00 UTC -> inside quiet_hours ('22:00', '08:00', 'UTC')
        quiet_ts = 1795647600.0  # let's compute dynamically via datetime to be exact
        from datetime import datetime, timezone
        quiet_ts = datetime(2026, 11, 25, 23, 0, 0, tzinfo=timezone.utc).timestamp()
        clock = _Clock(quiet_ts)
        conn, store, rt, adapter, notifications, ctx = _setup(
            clock=clock,
            quiet_hours=('22:00', '08:00', 'UTC'),
            cooldown=0.0,
        )
        self.addCleanup(conn.close)
        refs = rt.submit_plan(
            ctx, 'qh-plan', 1,
            [_node('up'), _node('down')],
            [{'upstream': 'up', 'downstream': 'down', 'required_revision': 1}],
        )['refs']
        await rt.pump()
        up_att = store.get('tasks', refs['up'])['current_attempt']
        _emit(rt, store, up_att, 'execution_finished', 'f1', receipt_id='r1', result_ref='art:1', basis=store.get('attempts', up_att)['basis'])
        await rt.pump()

        # State progress and downstream dispatch succeeded during quiet hours!
        self.assertEqual(store.get('tasks', refs['up'])['disposition'], 'SATISFIED')
        down_att = store.get('tasks', refs['down'])['current_attempt']
        self.assertIsNotNone(down_att)
        # User-facing notification was deferred, NOT delivered, and remains durable PENDING!
        self.assertEqual(notifications, [])
        notify_actions = [a for a in store.all('actions') if a['kind'] == 'notify']
        self.assertTrue(notify_actions)
        self.assertTrue(all(a['state'] == 'PENDING' for a in notify_actions))

        # Advance clock past quiet hours (09:00 UTC) -> deferred notifications deliver cleanly!
        clock.advance(10 * 3600)
        for a in notify_actions:
            a['due'] = 0
            with store.atomic(rt.writer_epoch):
                store.put('actions', a['action_id'], a)
        await rt.pump()
        self.assertEqual(len(notifications), len(notify_actions))

    async def test_stop_gates_block_auto_redispatch_across_recovery_and_restart(self):
        clock = _Clock(1000.0)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'gates.db'
            conn, store, rt, adapter, _, ctx = _setup(db_path, clock=clock, cooldown=0.0, verifier=False)
            refs = rt.submit_plan(
                ctx, 'gates', 1,
                [_node('wait_user'), _node('wait_auth'), _node('cancelled'), _node('failed_acc'), _node('unknown_task')],
                [],
            )['refs']
            await rt.pump()
            att_user = store.get('tasks', refs['wait_user'])['current_attempt']
            att_auth = store.get('tasks', refs['wait_auth'])['current_attempt']
            att_canc = store.get('tasks', refs['cancelled'])['current_attempt']
            att_fail = store.get('tasks', refs['failed_acc'])['current_attempt']
            att_unk = store.get('tasks', refs['unknown_task'])['current_attempt']

            _emit(rt, store, att_user, 'waiting_user', 'wu', prompt='Please confirm?')
            _emit(rt, store, att_user, 'execution_quiet', 'qu')
            _emit(rt, store, att_auth, 'waiting_auth', 'wa', reason='OAuth required')
            _emit(rt, store, att_auth, 'execution_quiet', 'qa')
            rt.stop_task(ctx, 'stop-c', refs['cancelled'], 1, 'user_cancel')
            _emit(rt, store, att_canc, 'execution_quiet', 'qc')
            _emit(rt, store, att_fail, 'execution_finished', 'ff', receipt_id='rf', result_ref='art:f', basis=store.get('attempts', att_fail)['basis'])
            _emit(rt, store, att_fail, 'execution_quiet', 'qf')
            _emit(rt, store, att_unk, 'execution_error', 'eu', error_class='LostConnection', retry_state='RECONCILING')

            started_before = len(adapter.started)
            await rt.recover_stranded()
            await rt.notify_coordinator_stopped()
            await rt.pump()
            await rt.pump()
            conn.close()

            # Restart runtime: NONE of the 5 stop-gated tasks may auto-redispatch!
            conn2, store2, rt2, adapter2, _, _ = _setup(db_path, clock=clock, cooldown=0.0, verifier=False)
            self.addCleanup(conn2.close)
            adapter2.observe_status[att_unk] = 'UNKNOWN'
            await rt2.recover_stranded()
            await rt2.pump()
            await rt2.pump()

            self.assertEqual(adapter2.started, [])
            self.assertEqual(store2.get('tasks', refs['wait_user'])['generation'], 1)
            self.assertEqual(store2.get('tasks', refs['wait_auth'])['generation'], 1)
            self.assertEqual(store2.get('tasks', refs['cancelled'])['generation'], 1)
            self.assertEqual(store2.get('tasks', refs['failed_acc'])['generation'], 1)
            self.assertEqual(store2.get('tasks', refs['unknown_task'])['generation'], 1)
            self.assertIn(att_unk, adapter2.observed)  # UNKNOWN reconciles via observe first!
            self.assertEqual(started_before, 5)

    async def test_result_capsule_full_body_consumed_and_fail_closed_on_missing_or_mismatch(self):
        clock = _Clock(1000.0)
        conn, store, rt, adapter, _, ctx = _setup(clock=clock, cooldown=0.0)
        self.addCleanup(conn.close)

        # 1. Positive ResultCapsule handoff: full multi-line body + sha256 consumed downstream.
        body = 'CAPSULE_HEADER\n' + ('Verified research fact line.\n' * 40) + 'CAPSULE_END_9918'
        sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
        refs = rt.submit_plan(
            ctx, 'cap-ok', 1,
            [_node('up'), _node('down')],
            [{'upstream': 'up', 'downstream': 'down', 'required_revision': 1, 'result_gate': 'result_capsule'}],
        )['refs']
        await rt.pump()
        up_att = store.get('tasks', refs['up'])['current_attempt']
        _emit(
            rt, store, up_att, 'execution_finished', 'f-ok',
            receipt_id='rcpt-ok', result_ref='artifact://capsule/1',
            basis=store.get('attempts', up_att)['basis'],
            result_capsule={'result_ref': 'artifact://capsule/1', 'body': body, 'sha256': sha},
        )
        await rt.pump()
        self.assertEqual(store.get('tasks', refs['up'])['disposition'], 'SATISFIED')
        down_att = store.get('tasks', refs['down'])['current_attempt']
        self.assertIsNotNone(down_att)

        # Verify stored dependency_result preserves full body + sha256 + result_ref.
        dep_inputs = rt.pending_inputs(down_att)
        self.assertEqual(len(dep_inputs), 1)
        cap_ref = dep_inputs[0]['content_ref']
        self.assertEqual(cap_ref['content_status'], 'verified_capsule')
        self.assertEqual(cap_ref['body'], body)
        self.assertEqual(cap_ref['sha256'], sha)
        self.assertEqual(cap_ref['result_ref'], 'artifact://capsule/1')

        # Verify InputAdapter consumes full body + sha256 into outgoing messages and verifies at final_request/tool_allowed.
        events_read = lambda aid: [e for e in store.all('events') if e['attempt_id'] == aid]
        emit_ev = lambda aid, kind, ev, fact_id=None: _emit(rt, store, aid, kind, fact_id, **ev)
        inp_adapter = InputAdapter(asyncio.get_running_loop(), rt, emit_ev, events_read)
        child = SimpleNamespace(session_id='down-child-1')
        down_attempt = store.get('attempts', down_att)
        inp_adapter.bind_child(child, down_att, down_attempt['native_ref'], down_attempt['basis'])
        msgs = []
        inp_adapter.prepare_request(child, msgs)
        self.assertEqual(len(msgs), 1)
        self.assertIn(body, msgs[0]['content'])
        self.assertIn(sha, msgs[0]['content'])
        self.assertIn('artifact://capsule/1', msgs[0]['content'])
        trace = inp_adapter.final_request(child, {'messages': msgs})
        self.assertFalse(inp_adapter.tool_allowed(child))
        inp_adapter.observe_response(child, trace, object())
        self.assertTrue(inp_adapter.tool_allowed(child))

        # 2. Tampered capsule body in execution_finished -> fails closed!
        bad_refs = rt.submit_plan(
            ctx, 'cap-tamper', 1,
            [_node('up_bad'), _node('down_bad')],
            [{'upstream': 'up_bad', 'downstream': 'down_bad', 'required_revision': 1, 'result_gate': 'result_capsule'}],
        )['refs']
        await rt.pump()
        bad_att = store.get('tasks', bad_refs['up_bad'])['current_attempt']
        _emit(
            rt, store, bad_att, 'execution_finished', 'f-tamper',
            receipt_id='rcpt-tamper', result_ref='artifact://capsule/bad',
            basis=store.get('attempts', bad_att)['basis'],
            result_capsule={'result_ref': 'artifact://capsule/bad', 'body': 'TAMPERED_BODY', 'sha256': sha},
        )
        await rt.pump()
        up_bad_task = store.get('tasks', bad_refs['up_bad'])
        self.assertNotEqual(up_bad_task['disposition'], 'SATISFIED')
        self.assertEqual(up_bad_task['repair_needed']['kind'], 'result_capsule_invalid')
        self.assertIn('SHA256_MISMATCH', up_bad_task['repair_needed']['reason'])
        self.assertIsNone(store.get('tasks', bad_refs['down_bad'])['current_attempt'])

        # 3. Missing body with result_capsule / require_capsule -> fails closed!
        miss_refs = rt.submit_plan(
            ctx, 'cap-missing', 1,
            [_node('up_miss'), _node('down_miss')],
            [{'upstream': 'up_miss', 'downstream': 'down_miss', 'required_revision': 1, 'result_gate': 'result_capsule'}],
        )['refs']
        await rt.pump()
        miss_att = store.get('tasks', miss_refs['up_miss'])['current_attempt']
        _emit(
            rt, store, miss_att, 'execution_finished', 'f-miss',
            receipt_id='rcpt-miss', result_ref='artifact://capsule/missing',
            basis=store.get('attempts', miss_att)['basis'],
            result_capsule={'result_ref': 'artifact://capsule/missing', 'sha256': sha},
        )
        await rt.pump()
        up_miss_task = store.get('tasks', miss_refs['up_miss'])
        self.assertNotEqual(up_miss_task['disposition'], 'SATISFIED')
        self.assertEqual(up_miss_task['repair_needed']['kind'], 'result_capsule_invalid')
        self.assertIn('MISSING_BODY', up_miss_task['repair_needed']['reason'])
        self.assertIsNone(store.get('tasks', miss_refs['down_miss'])['current_attempt'])

        # 4. Tampered input detected at InputAdapter.prepare_request / tool_allowed -> fails closed!
        with self.assertRaisesRegex(RuntimeError, 'RESULT_CAPSULE_SHA256_MISMATCH'):
            inp_adapter._verify_result_capsule({'result_ref': 'artifact://capsule/1', 'body': 'TAMPERED', 'sha256': sha})
        with self.assertRaisesRegex(RuntimeError, 'RESULT_CAPSULE_MISSING_BODY'):
            inp_adapter._verify_result_capsule({'result_ref': 'artifact://capsule/1', 'body': '', 'sha256': sha})
        with self.assertRaises(ResultCapsuleError):
            extract_and_verify_result_capsule({'result_ref': 'artifact://x'}, require_capsule=True)


if __name__ == '__main__':
    unittest.main()
