import asyncio
import sqlite3
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime


class FakeNative:
    def __init__(self):
        self.started = []
        self.observations = []
        self.delivered = []
        self.stops = []
        self.fail = False
        self.on_start = None

    async def ensure_started(self, attempt_id, basis, execution_binding):
        if attempt_id not in self.started:
            self.started.append(attempt_id)
        if self.on_start:
            self.on_start()
        if self.fail:
            raise TimeoutError('response lost')
        return {'status': 'BOUND', 'native_ref': {'session_id': attempt_id}}

    async def observe(self, attempt_id):
        self.observations.append(attempt_id)
        return {'status': 'UNKNOWN', 'evidence_ref': 'lookup'}

    async def recovery_snapshot(self, attempt_id):
        return {'events': []}

    async def deliver(self, delivery_id, native_ref, input, basis):
        self.delivered.append(delivery_id)
        return {'status': 'QUEUED'}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        self.stops.append(attempt_id)
        return {'status': 'STOP_REQUESTED'}


def setup(path=':memory:', verifier=True, capacity=2):
    connection = sqlite3.connect(path)
    migrate(connection)
    connection.commit()
    store = Store(connection)
    epoch = store.acquire_writer('test')
    native = FakeNative()
    runtime = Runtime(store, native, writer_epoch=epoch, resolve_binding=lambda t: {'resource_capacities': {'cpu': capacity, 'dir': 1}},
                      verifiers={'check': lambda t, e: True} if verifier else {}, interval=.01)
    ctx = dict(principal_ref='u', scope_ref='s', origin_event_id='origin:1', writer_epoch=epoch)
    return runtime, native, store, ctx


def node(key, resource=None):
    return dict(node_key=key, goal=key, context_refs=[], result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='authorized', environment_ref='env', resource_claims=resource or {'cpu': 1})


def submit(r, ctx, nodes, edges=None, request='p'):
    result = r.submit_plan(ctx, request, 1, nodes, edges or [])
    assert result['outcome'] == 'ACCEPTED', result
    return result['refs']


def run(r, count=1):
    async def passes():
        for _ in range(count):
            await r.pump()
    asyncio.run(passes())


def attempt(s, task):
    return s.get('attempts', s.get('tasks', task)['current_attempt'])


def event(r, a, kind, suffix=None, **extra):
    value = dict(event_id=kind + ':' + (suffix or a['attempt_id']), attempt_id=a['attempt_id'],
                 native_ref=a['native_ref'], native_seq=1, kind=kind, evidence_ref='native:fact')
    value.update(extra)
    r.record_native_event(value)
    return value


def finish(r, a):
    return event(r, a, 'execution_finished', receipt_id='receipt:' + a['attempt_id'], result_ref='artifact:immutable', basis=a['basis'], verified=True)


def test_commands_idempotency_scope_and_dag():
    r, n, s, ctx = setup()
    refs = submit(r, ctx, [node('a')])
    assert r.submit_plan(ctx, 'p', 1, [node('a')], [])['outcome'] == 'REPLAYED'
    assert r.submit_plan(ctx, 'p', 1, [node('b')], [])['waiting_reason'] == 'IDEMPOTENCY_CONFLICT'
    bad = r.submit_plan(ctx, 'cycle', 1, [node('b'), node('c')], [{'upstream': 'b', 'downstream': 'c'}, {'upstream': 'c', 'downstream': 'b'}])
    assert bad['outcome'] == 'REJECTED'
    assert len(s.all('tasks')) == 1
    badctx = dict(ctx, scope_ref='other')
    assert r.append_context(badctx, 'x', refs['a'], 'm', 'ref')['waiting_reason'] == 'SCOPE_MISMATCH'
    assert r.amend_task(ctx, 'am', refs['a'], 9, 'm', {'goal': 'new'})['outcome'] == 'CONFLICT'
    assert r.append_context(ctx, 'c', refs['a'], 'context', 'ref')['revision'] == 1
    assert r.stop_task(ctx, 'stop', refs['a'], 0, 'reason')['outcome'] == 'ACCEPTED'
    run(r)
    assert n.started == []
    assert r.resume_task(ctx, 'resume', refs['a'], 1)['outcome'] == 'ACCEPTED'
    run(r)
    assert len(n.started) == 1


def test_verified_gate_and_quiet_separate():
    r, n, s, ctx = setup(capacity=1)
    ids = submit(r, ctx, [node('a'), node('b'), node('c', {'dir': 1})], [{'upstream': 'a', 'downstream': 'c'}])
    run(r)
    a = attempt(s, ids['a'])
    finish(r, a)
    run(r)
    assert s.get('tasks', ids['a'])['disposition'] == 'SATISFIED'
    assert attempt(s, ids['b']) is None
    assert attempt(s, ids['c']) is not None  # independent resource + satisfied dependency
    event(r, a, 'execution_quiet')
    run(r)
    assert attempt(s, ids['b']) is not None


def test_self_report_does_not_verify():
    r, n, s, ctx = setup(verifier=False)
    ids = submit(r, ctx, [node('a'), node('b')], [{'upstream': 'a', 'downstream': 'b'}])
    run(r)
    finish(r, attempt(s, ids['a']))
    run(r)
    assert attempt(s, ids['b']) is None
    result = s.get('results', s.get('tasks', ids['a'])['result_id'])
    assert result['valid'] and not result['verified']


def test_amend_invalidates_dependency_and_unsent_start():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a'), node('b')], [{'upstream': 'a', 'downstream': 'b'}])
    run(r)
    a = attempt(s, ids['a'])
    finish(r, a)
    r.amend_task(ctx, 'am', ids['a'], 1, 'm', {'goal': 'new'})
    run(r)
    assert attempt(s, ids['b']) is None
    assert s.get('tasks', ids['a'])['result_id'] is None
    assert not r.binding_valid(a['attempt_id'], a['native_ref'], a['basis'])


def test_unknown_retains_resources_reopen_and_old_epoch_receipt(tmp_path):
    path = tmp_path / 'state.db'
    r, n, s, ctx = setup(path, capacity=1)
    ids = submit(r, ctx, [node('a'), node('b')])
    run(r)
    a = attempt(s, ids['a'])
    s.connection.close()
    r2, n2, s2, ctx2 = setup(path, capacity=1)
    run(r2)
    assert not n2.started
    assert attempt(s2, ids['b']) is None
    assert s2.get('attempts', a['attempt_id'])['launch_epoch'] < ctx2['writer_epoch']
    finish(r2, a)
    event(r2, a, 'execution_quiet')
    run(r2)
    assert s2.get('tasks', ids['a'])['disposition'] == 'SATISFIED'
    assert len(n2.started) == 1


def test_lost_launch_response_reconciles_same_attempt():
    r, n, s, ctx = setup(capacity=1)
    n.fail = True
    ids = submit(r, ctx, [node('a'), node('b')])
    run(r)
    a = attempt(s, ids['a'])
    async def later():
        await asyncio.sleep(.02)
        await r.pump()
    asyncio.run(later())
    assert n.observations == [a['attempt_id']]
    assert n.started == [a['attempt_id']]
    assert not attempt(s, ids['b'])


def test_out_of_order_facts_replay_and_input_request_proof():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    run(r)
    a = attempt(s, ids['a'])
    r.amend_task(ctx, 'am', ids['a'], 1, 'm', {'goal': 'new'})
    run(r)
    delivery = s.all('deliveries')[0]
    basis = r.current_basis(a['attempt_id'])
    event(r, a, 'step_observed', request_trace_id='trace')
    finish_event = event(r, a, 'execution_finished', receipt_id='r', result_ref='artifact', basis=basis)
    assert s.get('tasks', ids['a'])['result_id'] is None
    event(r, a, 'request_included', request_trace_id='trace', delivery_ids=[delivery['delivery_id']], basis=basis)
    assert s.get('tasks', ids['a'])['disposition'] == 'SATISFIED'
    r.record_native_event(finish_event)
    assert len(s.all('results')) == 1
    event(r, a, 'input_queued', delivery_id=delivery['delivery_id'], message_id='m')
    assert s.all('deliveries')[0]['phase'] == 'STEP_OBSERVED'


def test_stop_during_launch_cannot_be_cleared_by_late_finish():
    r, n, s, ctx = setup(capacity=1)
    ids = submit(r, ctx, [node('a'), node('b')])
    n.on_start = lambda: r.stop_task(ctx, 'stop', ids['a'], 1, 'stop')
    run(r)
    a = attempt(s, ids['a'])
    finish(r, a)
    event(r, a, 'execution_started')
    run(r)
    assert s.get('tasks', ids['a'])['disposition'] == 'CANCELLED'
    assert not attempt(s, ids['b'])
    assert n.stops


def test_multi_resource_waiter_protects_partial_availability():
    r, n, s, ctx = setup(capacity=1)
    ids = submit(r, ctx, [node('a', {'dir': 1}), node('b', {'cpu': 1, 'dir': 1}), node('c')])
    run(r)
    assert attempt(s, ids['a'])
    assert not attempt(s, ids['b'])
    assert not attempt(s, ids['c'])
    event(r, attempt(s, ids['a']), 'execution_quiet')
    run(r)
    assert attempt(s, ids['b'])


def test_pump_wakeup_and_timer(tmp_path):
    async def scenario():
        r, n, s, ctx = setup(tmp_path / 'db')
        await r.start()
        ids = submit(r, ctx, [node('a')])
        for _ in range(30):
            if n.started:
                break
            await asyncio.sleep(.01)
        assert n.started
        before = attempt(s, ids['a'])
        await r.close()
        assert not s.get('attempts', before['attempt_id'])['quiet']
        assert s.connection.execute('SELECT 1').fetchone()[0] == 1
    asyncio.run(scenario())


def test_takeover_observes_pending_start_before_any_dispatch():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    # Crash between durable reservation and native call.
    with s.atomic(ctx['writer_epoch']):
        r._advance()
    a = attempt(s, ids['a'])
    epoch = s.acquire_writer('successor')
    successor = Runtime(s, n, writer_epoch=epoch, resolve_binding=r.resolve_binding)
    run(successor)
    assert n.observations == [a['attempt_id']]
    assert n.started == []
    assert s.get('tasks', ids['a'])['generation'] == 1


def test_inflight_start_recovery_not_started_reuses_attempt():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    with s.atomic(ctx['writer_epoch']):
        r._advance()
        for action in s.all('actions'):
            if action['kind'] == 'start':
                action['state'] = 'INFLIGHT'
                s.put('actions', action['action_id'], action)
    a = attempt(s, ids['a'])
    async def not_started(attempt_id):
        n.observations.append(attempt_id)
        return {'status': 'NOT_STARTED', 'evidence_ref': 'native:no-boundary'}
    n.observe = not_started
    run(r)
    assert not n.started
    async def later():
        await asyncio.sleep(.02)
        await r.pump()
    asyncio.run(later())
    assert n.started == [a['attempt_id']]
    assert s.get('tasks', ids['a'])['generation'] == 1


def test_resume_waits_for_quiet_and_observation():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    run(r)
    a = attempt(s, ids['a'])
    r.stop_task(ctx, 'stop', ids['a'], 1, 'stop')
    r.resume_task(ctx, 'resume', ids['a'], 1)
    run(r)
    assert len(n.started) == 1
    event(r, a, 'execution_quiet')
    run(r)
    assert len(n.started) == 2
    assert s.get('tasks', ids['a'])['generation'] == 2


def test_notification_failure_does_not_block_dependency_and_is_durable():
    r, n, s, ctx = setup()
    async def fail(payload):
        raise TimeoutError()
    r.notify = fail
    ids = submit(r, ctx, [node('a'), node('b')], [{'upstream': 'a', 'downstream': 'b'}])
    run(r)
    finish(r, attempt(s, ids['a']))
    run(r)
    assert attempt(s, ids['b'])
    notifications = [a for a in s.all('actions') if a['kind'] == 'notify']
    assert notifications[0]['state'] == 'PENDING'


def test_draft_gate_and_independent_work_after_local_error():
    r, n, s, ctx = setup(verifier=False, capacity=3)
    ids = submit(r, ctx, [node('a'), node('b'), node('c')], [{'upstream': 'a', 'downstream': 'b', 'result_gate': 'result_available'}])
    run(r)
    a = attempt(s, ids['a'])
    event(r, a, 'execution_error', error_class='provider', retry_state='retrying')
    assert attempt(s, ids['c']) is not None
    finish(r, a)
    run(r)
    assert attempt(s, ids['b']) is not None
    assert s.get('tasks', ids['a'])['disposition'] == 'OPEN'


def test_queued_input_is_not_consumption_and_wrong_binding_is_retained():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    run(r)
    a = attempt(s, ids['a'])
    r.append_context(ctx, 'context', ids['a'], 'm', 'content')
    run(r)
    assert n.delivered
    assert s.all('deliveries')[0]['phase'] == 'PENDING'  # adapter return isn't a native fact
    event(r, a, 'execution_quiet', native_ref={'session_id': 'other'})
    assert not s.get('attempts', a['attempt_id'])['quiet']
    assert len(s.all('events')) == 1


def test_event_before_binding_is_replayed():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    def early_fact():
        a = attempt(s, ids['a'])
        event(r, a, 'execution_started', native_ref={'session_id': a['attempt_id']})
    n.on_start = early_fact
    run(r)
    assert attempt(s, ids['a'])['phase'] == 'RUNNING'


def test_stop_request_loss_retries_same_id_until_native_quiet():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    run(r)
    a = attempt(s, ids['a'])
    event(r, a, 'execution_started')
    calls = []

    async def stop(attempt_id, native_ref, stop_id):
        calls.append(stop_id)
        if len(calls) == 1:
            raise TimeoutError('request lost before native submission')
        event(r, a, 'execution_quiet')
        return {'status': 'STOP_REQUESTED'}

    n.request_stop = stop
    assert r.stop_task(ctx, 'stop', ids['a'], 1, 'stop')['outcome'] == 'ACCEPTED'

    async def passes():
        for _ in range(4):
            await r.pump()
            await asyncio.sleep(.02)

    asyncio.run(passes())
    assert len(calls) == 2
    assert len(set(calls)) == 1
    assert attempt(s, ids['a'])['quiet'] is True
    assert all(v['state'] == 'DONE' for v in s.all('actions') if v['kind'] == 'stop')


def test_takeover_between_inflight_commit_and_coroutine_dispatch_fences_start():
    from mimi_orchestration.contracts import ContractError
    r, n, s, ctx = setup()
    submit(r, ctx, [node('a')])
    original_put = s.put
    scheduled = []

    def put(table, key, value, **kwargs):
        original_put(table, key, value, **kwargs)
        if table == 'actions' and value['kind'] == 'start' and value['state'] == 'INFLIGHT' and not scheduled:
            scheduled.append(True)
            asyncio.get_running_loop().call_soon(lambda: s.acquire_writer('successor'))

    s.put = put
    with pytest.raises(ContractError, match='STALE_WRITER'):
        run(r)
    assert s.epoch == 2
    assert n.started == []


def test_abandoned_inflight_stop_is_retried_after_restart():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    run(r)
    r.stop_task(ctx, 'stop', ids['a'], 1, 'stop')
    with s.atomic(r.writer_epoch):
        action = next(a for a in s.all('actions') if a['kind'] == 'stop')
        action['state'] = 'INFLIGHT'
        s.put('actions', action['action_id'], action)
    run(r)
    assert len(n.stops) == 1


def native_request(r, s, a, *, include=True):
    from mimi_orchestration.contracts import stable_id
    basis = r.current_basis(a['attempt_id'])
    ids = []
    if include:
        for item in r.pending_inputs(a['attempt_id']):
            delivery_id = stable_id(item['message_id'], a['attempt_id'], a['native_ref'])
            event(r, a, 'input_queued', suffix=delivery_id, delivery_id=delivery_id,
                  message_id=item['message_id'], input=item)
            ids.append(delivery_id)
    else:
        basis['required_input_ids'] = []
    event(r, a, 'request_included', request_trace_id='trace', delivery_ids=ids, basis=basis)
    event(r, a, 'step_observed', request_trace_id='trace')
    return basis


def test_native_required_input_before_delivery_pump_is_projected_and_verified():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    r.amend_task(ctx, 'amend', ids['a'], 1, 'm1', {'goal': 'new'})
    run(r)
    a = attempt(s, ids['a'])
    assert s.all('deliveries') == []
    basis = native_request(r, s, a)
    event(r, a, 'execution_finished', receipt_id='early', result_ref='artifact', basis=basis)
    event(r, a, 'execution_quiet')
    run(r)
    task = s.get('tasks', ids['a'])
    assert task['disposition'] == 'SATISFIED'
    assert task['waiting_reason'] is None
    assert task['generation'] == 1
    assert s.all('deliveries')[0]['phase'] == 'STEP_OBSERVED'


def test_unconsumed_requirement_handoff_waits_for_quiet_and_is_bounded():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    r.amend_task(ctx, 'amend', ids['a'], 1, 'm1', {'goal': 'new'})
    run(r)
    a = attempt(s, ids['a'])
    basis = native_request(r, s, a, include=False)
    event(r, a, 'execution_finished', receipt_id='missing', result_ref='artifact', basis=basis)
    run(r)
    assert s.get('tasks', ids['a'])['waiting_reason'] == 'WAIT_INPUT'
    assert s.get('tasks', ids['a'])['generation'] == 1
    event(r, a, 'execution_quiet')
    run(r)
    successor = attempt(s, ids['a'])
    assert successor['generation'] == 2
    assert successor['execution_binding']['recovery_context']['input_handoff'] == {
        'from_attempt': a['attempt_id'], 'message_ids': ['m1']}
    basis = native_request(r, s, successor, include=False)
    event(r, successor, 'execution_finished', receipt_id='missing-again', result_ref='artifact2', basis=basis)
    event(r, successor, 'execution_quiet')
    run(r, 3)
    task = s.get('tasks', ids['a'])
    assert task['generation'] == 2  # no endless whole-task retry
    assert task['waiting_reason'] == 'WAIT_INPUT'
    assert task['repair_needed']['kind'] == 'required_input_unconsumed'


def test_consumed_amendment_with_failed_result_rule_never_repeats_task():
    r, n, s, ctx = setup()
    r.verifiers['check'] = lambda task, result: False
    ids = submit(r, ctx, [node('a')])
    run(r)
    a = attempt(s, ids['a'])
    r.amend_task(ctx, 'amend', ids['a'], 1, 'm1', {'goal': 'new'})
    basis = native_request(r, s, a)
    event(r, a, 'execution_finished', receipt_id='failed-rule', result_ref='artifact', basis=basis)
    event(r, a, 'execution_quiet')
    run(r, 4)
    task = s.get('tasks', ids['a'])
    assert task['generation'] == 1
    assert task['waiting_reason'] == 'WAIT_INPUT'
    assert task['repair_needed']['kind'] == 'result_verification_failed'


def test_unknown_result_basis_waits_for_repair_not_automatic_retry():
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    run(r)
    a = attempt(s, ids['a'])
    event(r, a, 'execution_finished', receipt_id='unknown', result_ref='artifact', basis=None)
    event(r, a, 'execution_quiet')
    run(r, 3)
    task = s.get('tasks', ids['a'])
    assert task['generation'] == 1
    assert task['waiting_reason'] == 'WAIT_INPUT'
    assert task['repair_needed']['kind'] == 'result_basis_unresolved'


def test_explicit_missed_requirement_hands_off_only_after_quiet():
    from mimi_orchestration.contracts import stable_id
    r, n, s, ctx = setup()
    ids = submit(r, ctx, [node('a')])
    r.amend_task(ctx, 'amend', ids['a'], 1, 'm1', {'goal': 'new'})
    run(r)
    a = attempt(s, ids['a'])
    delivery = stable_id('m1', a['attempt_id'], a['native_ref'])
    event(r, a, 'input_missed', delivery_id=delivery, message_id='m1', reason='closed')
    run(r)
    assert s.get('tasks', ids['a'])['generation'] == 1
    event(r, a, 'execution_quiet')
    run(r)
    assert s.get('tasks', ids['a'])['generation'] == 2

def test_completion_barrier_rejects_incomplete_or_partial_denominator():
    r, n, s, ctx = setup()
    a, b = node('a'), node('b')
    gate = dict(node('final'), completion_barrier=True)
    edges = [{'upstream': key, 'downstream': 'final'} for key in ('a', 'b')]
    cases = [
        ([a, b, gate], edges[:1]),
        ([a, b, dict(gate, fan_in_policy='best_effort')], edges),
        ([a, b, gate], [dict(edges[0], result_gate='result_available'), edges[1]]),
        ([a, b, gate], [dict(edges[0], optional=True), edges[1]]),
        ([a, b, gate], [dict(edges[0], fan_in_policy='quorum'), edges[1]]),
        ([a, b, gate], edges + [edges[0]]),
        ([dict(a, completion_barrier=True), b, gate], edges),
        ([a, b, dict(gate, completion_barrier='true')], edges),
    ]
    for i, (nodes, deps) in enumerate(cases):
        result = r.submit_plan(ctx, 'invalid-barrier-' + str(i), 1, nodes, deps)
        assert result['outcome'] == 'REJECTED', result
        assert result['waiting_reason'] == 'COMPLETION_BARRIER_INVALID'
        assert s.all('tasks') == []


def test_completion_barrier_waits_for_all_without_stalling_independent_work():
    r, n, s, ctx = setup(capacity=3)
    gate = dict(node('final'), completion_barrier=True)
    ids = submit(r, ctx, [node('a'), node('b'), node('c'), gate],
                 [{'upstream': key, 'downstream': 'final'} for key in ('a', 'b', 'c')])
    run(r)
    assert all(attempt(s, ids[key]) for key in ('a', 'b', 'c'))
    b = s.get('tasks', ids['b'])
    assert r.stop_task(ctx, 'stop-b', ids['b'], b['generation'], 'external wait')['outcome'] == 'ACCEPTED'
    finish(r, attempt(s, ids['a']))
    finish(r, attempt(s, ids['c']))
    run(r, 2)
    final = s.get('tasks', ids['final'])
    assert final['fan_in_policy'] == 'all'
    assert final['disposition'] == 'OPEN'
    assert final['waiting_reason'] == 'WAIT_DEPENDENCY'
    assert final['current_attempt'] is None
    assert s.get('tasks', ids['c'])['disposition'] == 'SATISFIED'


def test_completion_barrier_requires_current_verified_results_and_reopens_on_revision():
    r, n, s, ctx = setup(capacity=3)
    ids = submit(r, ctx, [node('a'), node('b'), dict(node('final'), completion_barrier=True)],
                 [{'upstream': key, 'downstream': 'final'} for key in ('a', 'b')])
    run(r)
    finish(r, attempt(s, ids['a']))
    run(r)
    assert s.get('tasks', ids['final'])['current_attempt'] is None
    finish(r, attempt(s, ids['b']))
    run(r)
    final_attempt = attempt(s, ids['final'])
    assert final_attempt is not None
    assert set(final_attempt['basis']['dependency_results']) == {ids['a'], ids['b']}
    assert r.amend_task(ctx, 'revise-a', ids['a'], 1, 'amend-a', {'goal': 'new requirement'})['outcome'] == 'ACCEPTED'
    final = s.get('tasks', ids['final'])
    assert final['disposition'] == 'OPEN'
    assert final['result_id'] is None
    assert r._basis(final) is None


def test_completion_barrier_rework_rebind_restart_and_four_state_termination():
    import sqlite3
    import tempfile
    from pathlib import Path
    from mimi_orchestration.runtime import Runtime
    from mimi_orchestration.schema import migrate
    from mimi_orchestration.store import Store

    with tempfile.TemporaryDirectory(prefix='mimi-orch-conv-') as tmp:
        db_path = Path(tmp) / 'orch.sqlite3'
        conn1 = sqlite3.connect(str(db_path))
        migrate(conn1)
        conn1.commit()
        s1 = Store(conn1)
        n1 = FakeNative()
        checks = {'a_pass': False}

        def verify(task, result):
            if task['goal'] == 'a':
                return checks['a_pass']
            return True

        r1 = Runtime(
            s1, n1, writer_epoch=s1.acquire_writer('w1'),
            resolve_binding=lambda task: {'resource_capacities': {'cpu': 4}},
            verifiers={'check': verify}, interval=0.01,
        )
        ctx = {'principal_ref': 'owner', 'scope_ref': 'chat-1', 'origin_event_id': 'orig-1', 'writer_epoch': r1.writer_epoch}
        ids = submit(
            r1, ctx,
            [node('a'), node('b'), node('c'), dict(node('final'), completion_barrier=True)],
            [{'upstream': k, 'downstream': 'final'} for k in ('a', 'b', 'c')],
        )
        run(r1)
        assert r1.convergence_status(ctx, ids['final'])['state'] == 'IN_PROGRESS'

        # 1. Task b hits local hold/pause; a & c keep running independently.
        b_task = s1.get('tasks', ids['b'])
        assert r1.set_hold(ctx, 'hold-b', ids['b'], b_task['revision'], 0, True, 'waiting_user_approval')['outcome'] == 'ACCEPTED'
        finish(r1, attempt(s1, ids['c']))
        run(r1)
        assert s1.get('tasks', ids['c'])['disposition'] == 'SATISFIED'

        # 2. Task a fails verification on attempt 1; failed result stays permanently in store['results'].
        att_a1 = attempt(s1, ids['a'])
        finish(r1, att_a1)
        event(r1, att_a1, 'execution_quiet')
        run(r1)
        a_after_fail = s1.get('tasks', ids['a'])
        assert a_after_fail['disposition'] == 'OPEN'
        assert a_after_fail['repair_needed']['kind'] == 'result_verification_failed'
        failed_res_id = a_after_fail['result_id']
        assert s1.get('results', failed_res_id)['verified'] is False

        # Local b is stopped while holding -> make b quiet so all running tasks settle before restart.
        b_att = attempt(s1, ids['b'])
        event(r1, b_att, 'execution_quiet')
        assert r1.stop_task(ctx, 'stop-b', ids['b'], s1.get('tasks', ids['b'])['generation'], 'external_wait')['outcome'] == 'ACCEPTED'
        run(r1)

        # While a is awaiting rework & b is stopped, barrier must NOT complete; state is WAITING_EXTERNAL.
        st_mid = r1.convergence_status(ctx, ids['final'])
        assert st_mid['state'] == 'WAITING_EXTERNAL'
        assert st_mid['denominator_total'] == 4
        assert st_mid['denominator_satisfied'] == 1
        assert s1.get('tasks', ids['final'])['current_attempt'] is None
        conn1.close()

        # 3. Simulated host restart: fresh Runtime over the SAME SQLite DB & new writer epoch.
        class RestartNative(FakeNative):
            async def observe(self, attempt_id):
                self.observations.append(attempt_id)
                return {'status': 'NOT_FOUND', 'evidence_ref': 'obs:quiet'}

        conn2 = sqlite3.connect(str(db_path))
        s2 = Store(conn2)
        n2 = RestartNative()
        checks['a_pass'] = True
        r2 = Runtime(
            s2, n2, writer_epoch=s2.acquire_writer('w2'),
            resolve_binding=lambda task: {'resource_capacities': {'cpu': 4}},
            verifiers={'check': verify}, interval=0.01,
        )
        ctx2 = dict(ctx, writer_epoch=r2.writer_epoch)

        # Resume a for rework (failed result row must still remain permanently in results table!).
        assert r2.resume_task(ctx2, 'rework-a', ids['a'], s2.get('tasks', ids['a'])['revision'])['outcome'] == 'ACCEPTED'
        run(r2, 3)
        att_a2 = attempt(s2, ids['a'])
        assert att_a2 is not None and att_a2['attempt_id'] != att_a1['attempt_id']
        assert s2.get('results', failed_res_id) is not None  # permanent failure evidence retained
        finish(r2, att_a2)
        event(r2, att_a2, 'execution_quiet')
        run(r2)
        assert s2.get('tasks', ids['a'])['disposition'] == 'SATISFIED'

        def complete_attempt(rt, st, att, trace_suffix):
            basis = rt.current_basis(att['attempt_id'])
            deliveries = [d for d in st.all('deliveries') if d['attempt_id'] == att['attempt_id']]
            if deliveries:
                trace = f'trace:{trace_suffix}'
                event(rt, att, 'step_observed', suffix=trace_suffix, request_trace_id=trace)
                event(rt, att, 'request_included', suffix=trace_suffix, request_trace_id=trace,
                      delivery_ids=[d['delivery_id'] for d in deliveries], basis=basis)
            event(rt, att, 'execution_finished', suffix=trace_suffix,
                  receipt_id=f'receipt:{att["attempt_id"]}', result_ref=f'artifact:{trace_suffix}',
                  basis=basis, verified=True)
            event(rt, att, 'execution_quiet', suffix=trace_suffix)

        # Release hold + resume b -> b finishes -> barrier runs & completes -> COMPLETE!
        b_now = s2.get('tasks', ids['b'])
        assert r2.set_hold(ctx2, 'unhold-b', ids['b'], b_now['revision'], b_now.get('hold_revision', 0), False, 'cleared')['outcome'] == 'ACCEPTED'
        assert r2.resume_task(ctx2, 'resume-b', ids['b'], s2.get('tasks', ids['b'])['revision'])['outcome'] == 'ACCEPTED'
        run(r2, 3)
        att_b2 = attempt(s2, ids['b'])
        assert att_b2 is not None and att_b2['attempt_id'] != b_att['attempt_id']
        complete_attempt(r2, s2, att_b2, 'b2')
        run(r2, 3)
        final_att = attempt(s2, ids['final'])
        assert final_att is not None
        complete_attempt(r2, s2, final_att, 'final1')
        run(r2)
        assert s2.get('tasks', ids['final'])['goal_satisfied'] is True
        st_done = r2.convergence_status(ctx2, ids['final'])
        assert st_done['state'] == 'COMPLETE'
        assert st_done['denominator_satisfied'] == 4

        # 4. Amending an upstream resets goal_satisfied=False and rebinding lets barrier re-converge.
        assert r2.amend_task(ctx2, 'amend-a-v2', ids['a'], 1, 'm-amend-a2', {'goal': 'a'})['outcome'] == 'ACCEPTED'
        assert s2.get('tasks', ids['final'])['goal_satisfied'] is False
        assert r2.convergence_status(ctx2, ids['final'])['state'] != 'COMPLETE'
        run(r2, 3)
        att_a3 = attempt(s2, ids['a'])
        complete_attempt(r2, s2, att_a3, 'a3')
        run(r2)
        assert r2.rebind_dependency_revisions(ctx2, 'rebind-final', ids['final'], s2.get('tasks', ids['final'])['revision'])['outcome'] == 'ACCEPTED'
        run(r2, 3)
        final_att2 = attempt(s2, ids['final'])
        assert final_att2 is not None and final_att2['attempt_id'] != final_att['attempt_id']
        complete_attempt(r2, s2, final_att2, 'final2')
        run(r2)
        assert r2.convergence_status(ctx2, ids['final'])['state'] == 'COMPLETE'
        conn2.close()


