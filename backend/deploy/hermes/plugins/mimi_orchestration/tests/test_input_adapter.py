import asyncio
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import pytest

spec = importlib.util.spec_from_file_location('input_under_test', Path(__file__).parents[1] / 'input_adapter.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
InputAdapter = module.InputAdapter


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('CREATE TABLE IF NOT EXISTS facts (id TEXT PRIMARY KEY, payload TEXT)')
    def emit(self, attempt, kind, evidence, fact_id=None):
        event_id = attempt + ':' + fact_id
        old = self.db.execute('SELECT payload FROM facts WHERE id=?', (event_id,)).fetchone()
        if old:
            return json.loads(old[0])
        event = dict(event_id=event_id, attempt_id=attempt, kind=kind, evidence_ref=event_id,
                     native_ref={'delegation_id': attempt, 'instance_id': 'host'}, **evidence)
        with self.db:
            self.db.execute('INSERT INTO facts VALUES (?,?)', (event_id, json.dumps(event)))
        return event
    def read(self, attempt):
        return [json.loads(r[0]) for r in self.db.execute('SELECT payload FROM facts') if json.loads(r[0])['attempt_id'] == attempt]


@pytest.fixture
def setup(tmp_path):
    async def build():
        journal = Journal(tmp_path / 'host.db')
        basis = dict(task_revision=2, dependency_results={}, required_input_ids=['m1'])
        runtime = SimpleNamespace(pending_inputs=lambda attempt: [], current_basis=lambda attempt: deepcopy(basis),
            binding_valid=lambda attempt, ref, value: attempt == ref['delegation_id'] and value == basis)
        bridge = InputAdapter(asyncio.get_running_loop(), runtime, journal.emit, journal.read)
        child = SimpleNamespace(session_id='session')
        ref = dict(delegation_id='a1', instance_id='host')
        bridge.bind_child(child, 'a1', ref, basis)
        return bridge, child, ref, basis, journal
    return build


@pytest.mark.asyncio
async def test_durable_dedup_conflict_and_rebind(setup):
    bridge, child, ref, basis, journal = await setup()
    item = dict(message_id='m1', amendment='require blue', seq=1)
    assert (await bridge.deliver('d1', ref, item, basis))['status'] == 'QUEUED'
    assert (await bridge.deliver('d1', ref, item, basis))['status'] == 'ALREADY_PRESENT'
    assert (await bridge.deliver('d1', ref, dict(item, amendment='red'), basis))['status'] == 'CONFLICT'
    assert (await bridge.deliver('d2', ref, dict(item, attempt_id='old'), basis))['status'] == 'CONFLICT'
    with pytest.raises(ValueError):
        bridge.bind_child(SimpleNamespace(session_id='replacement'), 'a1', ref, basis)
    recovered = InputAdapter(bridge.loop, bridge.runtime, journal.emit, journal.read)
    recovered.bind_child(child, 'a1', ref, basis)
    assert (await recovered.deliver('d1', ref, item, basis))['status'] == 'ALREADY_PRESENT'
    assert len(journal.read('a1')) == 1


@pytest.mark.asyncio
async def test_omission_compression_response_and_stale_tool(setup):
    bridge, child, ref, basis, journal = await setup()
    await bridge.deliver('d1', ref, dict(message_id='m1', amendment='blue'), basis)
    messages = []
    bridge.prepare_request(child, messages)
    bridge.prepare_request(child, messages)
    assert len(messages) == 1
    # Selection/middleware omission does not become consumption.
    omitted = bridge.final_request(child, {'messages': []})
    bridge.observe_response(child, omitted, object())
    assert not bridge.tool_allowed(child)
    assert bridge.result_basis(child)['required_input_ids'] == []
    compressed = []
    bridge.prepare_request(child, compressed)
    assert compressed == messages
    trace = bridge.final_request(child, {'input': compressed})
    assert not bridge.tool_allowed(child)  # inclusion alone is not response evidence
    bridge.observe_response(child, trace, object())
    assert bridge.tool_allowed(child)
    basis['task_revision'] = 3
    basis['required_input_ids'].append('m2')
    assert not bridge.tool_allowed(child)
    assert bridge.result_basis(child)['task_revision'] == 2


@pytest.mark.asyncio
async def test_amendment_race_does_not_upgrade_prepared_request(setup):
    bridge, child, ref, basis, journal = await setup()
    await bridge.deliver('d1', ref, dict(message_id='m1', amendment='blue'), basis)
    messages = []
    bridge.prepare_request(child, messages)
    basis['task_revision'] = 3
    trace = bridge.final_request(child, {'messages': messages})
    bridge.observe_response(child, trace, object())
    assert bridge.result_basis(child)['task_revision'] == 2
    assert not bridge.tool_allowed(child)


@pytest.mark.asyncio
async def test_missed_transfer_and_late_response(setup):
    bridge, child, ref, basis, journal = await setup()
    item = dict(message_id='m1', amendment='blue')
    await bridge.deliver('d1', ref, item, basis)
    messages = []
    bridge.prepare_request(child, messages)
    trace = bridge.final_request(child, {'messages': messages})
    bridge.close_child(child)
    assert (await bridge.deliver('d1', ref, item, basis))['status'] == 'TARGET_ENDED'
    assert any(e['kind'] == 'input_missed' for e in journal.read('a1'))
    bridge.observe_response(child, trace, object())  # late fact retained, never reopens child
    assert not bridge.tool_allowed(child)
    child2 = SimpleNamespace(session_id='new-session')
    ref2 = dict(ref, delegation_id='a2')
    bridge.bind_child(child2, 'a2', ref2, basis)
    assert (await bridge.deliver('d2', ref2, item, basis))['status'] == 'QUEUED'
    next_messages = []
    bridge.prepare_request(child2, next_messages)
    assert 'blue' in next_messages[0]['content']
    assert journal.read('a2')[0]['message_id'] == 'm1'


@pytest.mark.asyncio
async def test_native_thread_marshals_db_access_to_host(setup):
    bridge, child, ref, basis, journal = await setup()
    await bridge.deliver('d1', ref, dict(message_id='m1', amendment='blue'), basis)
    def worker():
        messages = []
        bridge.prepare_request(child, messages)
        trace = bridge.final_request(child, {'messages': messages})
        bridge.observe_response(child, trace, object())
        return bridge.tool_allowed(child)
    assert await asyncio.to_thread(worker)


@pytest.mark.asyncio
async def test_failed_persistence_never_acknowledges(setup):
    bridge, child, ref, basis, journal = await setup()
    def fail(*a, **kw):
        raise sqlite3.OperationalError('disk full')
    bridge.emit_event = fail
    with pytest.raises(sqlite3.OperationalError):
        await bridge.deliver('d1', ref, dict(message_id='m1', amendment='blue'), basis)
    assert journal.read('a1') == []


@pytest.mark.asyncio
async def test_no_self_report_or_partial_envelope_consumption(setup):
    bridge, child, ref, basis, journal = await setup()
    await bridge.deliver('d1', ref, dict(message_id='m1', amendment='blue'), basis)
    messages = []
    bridge.prepare_request(child, messages)
    trace = bridge.final_request(child, {'messages': [{'role': 'user', 'content': messages[0]['content'].split('\n')[0]}]})
    bridge.observe_response(child, trace, {'content': 'I consumed m1'})
    assert not bridge.tool_allowed(child)
    with pytest.raises(ValueError):
        bridge.observe_response(child, 'invented-trace', object())


@pytest.mark.asyncio
async def test_out_of_order_response_keeps_newest_actual_basis(setup):
    bridge, child, ref, basis, journal = await setup()
    await bridge.deliver('d1', ref, dict(message_id='m1', amendment='blue'), basis)
    messages = []
    bridge.prepare_request(child, messages)
    old = bridge.final_request(child, {'messages': messages})
    basis['task_revision'] = 3
    bridge.prepare_request(child, messages)
    new = bridge.final_request(child, {'messages': messages})
    bridge.observe_response(child, new, object())
    bridge.observe_response(child, old, object())
    assert bridge.result_basis(child)['task_revision'] == 3
    assert len([e for e in journal.read('a1') if e['kind'] == 'step_observed']) == 2


@pytest.mark.asyncio
async def test_prestart_required_input_is_queued_before_first_request(setup):
    bridge, child, ref, basis, journal = await setup()
    item = dict(message_id='m1', amendment={'goal': 'blue', 'text': 'mandatory'}, seq=1, revision=2)
    bridge.runtime.pending_inputs = lambda aid: [deepcopy(item)]
    # No deliver call or scheduler second pump: native first request wins the race.
    messages = []
    bridge.prepare_request(child, messages)
    queued = journal.read('a1')
    assert len(queued) == 1 and queued[0]['kind'] == 'input_queued'
    expected_id = module._delivery_id('m1', 'a1', ref)
    assert queued[0]['delivery_id'] == expected_id
    assert 'mandatory' in messages[0]['content']
    assert bridge.result_basis(child) is None  # persistence/assembly is not consumption
    assert (await bridge.deliver(expected_id, ref, item, basis))['status'] == 'ALREADY_PRESENT'
    trace = bridge.final_request(child, {'messages': messages})
    assert journal.read('a1')[-1]['delivery_ids'] == [expected_id]
    bridge.observe_response(child, trace, object())
    assert bridge.result_basis(child) == basis


@pytest.mark.asyncio
async def test_required_missing_or_persistence_failure_blocks_request_preparation(setup):
    bridge, child, ref, basis, journal = await setup()
    with pytest.raises(RuntimeError, match='REQUIRED_INPUT_UNAVAILABLE'):
        bridge.prepare_request(child, [])
    assert journal.read('a1') == []
    bridge.runtime.pending_inputs = lambda aid: [dict(message_id='m1', amendment='mandatory')]
    def fail(*a, **kw):
        raise sqlite3.OperationalError('disk full')
    bridge.emit_event = fail
    with pytest.raises(sqlite3.OperationalError):
        bridge.prepare_request(child, [])
    with pytest.raises(RuntimeError, match='MANAGED_REQUEST_NOT_PREPARED'):
        bridge.final_request(child, {'messages': []})


@pytest.mark.asyncio
async def test_new_attempt_session_requeues_required_input_with_new_delivery(setup):
    bridge, child, ref, basis, journal = await setup()
    bridge.runtime.pending_inputs = lambda aid: [dict(message_id='m1', amendment='mandatory')]
    messages = []
    bridge.prepare_request(child, messages)
    bridge.close_child(child)
    new_child = SimpleNamespace(session_id='recovery-session')
    new_ref = dict(ref, delegation_id='a2')
    bridge.bind_child(new_child, 'a2', new_ref, basis)
    restored = []
    bridge.prepare_request(new_child, restored)
    old, new = journal.read('a1')[0], journal.read('a2')[0]
    assert old['message_id'] == new['message_id'] == 'm1'
    assert old['delivery_id'] != new['delivery_id']
    assert new['session_id'] == 'recovery-session'
    assert 'mandatory' in restored[0]['content']
    bridge.prepare_request(new_child, [])
    assert len(journal.read('a2')) == 1


@pytest.mark.asyncio
async def test_first_request_before_a_bound_projection_uses_trusted_native_binding(setup):
    bridge, child, ref, basis, journal = await setup()
    bridge.runtime.pending_inputs = lambda aid: [dict(message_id='m1', amendment='mandatory')]
    bridge.runtime.binding_valid = lambda *args: False  # A still has native_ref=None
    messages = []
    bridge.prepare_request(child, messages)
    assert journal.read('a1')[0]['native_ref'] == ref
    trace = bridge.final_request(child, {'messages': messages})
    bridge.observe_response(child, trace, object())
    assert bridge.result_basis(child) == basis
    assert not bridge.tool_allowed(child)  # tool authority still waits for A binding
