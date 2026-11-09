"""Dependency gates must carry source-bound evidence into the actual request."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import pytest

from test_runtime import setup, node, submit, run, attempt, event
from mimi_orchestration.input_adapter import InputAdapter
from mimi_orchestration.contracts import stable_id


def ready_dependency(path=':memory:', *, summary='SOURCE_ONLY_7f24: measured value is 83.'):
    runtime, native, store, ctx = setup(path)
    ids = submit(runtime, ctx, [node('research'), node('synthesis')],
                 [{'upstream': 'research', 'downstream': 'synthesis'}])
    run(runtime)
    upstream = attempt(store, ids['research'])
    event(runtime, upstream, 'execution_finished', receipt_id='source-receipt',
          result_ref='artifact:source-evidence', basis=upstream['basis'],
          receipt={'results': [{'status': 'completed', 'summary': summary}]})
    run(runtime)
    return runtime, native, store, ctx, ids, upstream, attempt(store, ids['synthesis'])


def test_artifact_reference_is_not_claimed_as_read_content():
    runtime, native, store, ctx, ids, upstream, downstream = ready_dependency(summary=None)
    item = runtime.pending_inputs(downstream['attempt_id'])[0]['content_ref']
    assert item['result_ref'] == 'artifact:source-evidence'
    assert item['summary'] is None
    assert item['content_status'] == 'reference_only'


def test_dependency_result_is_a_durable_required_input_not_just_a_gate():
    runtime, native, store, ctx, ids, upstream, downstream = ready_dependency()
    inputs = runtime.pending_inputs(downstream['attempt_id'])
    dependencies = [item for item in inputs if item['kind'] == 'dependency_result']
    assert len(dependencies) == 1
    evidence = dependencies[0]['content_ref']
    assert evidence['task_id'] == ids['research']
    assert evidence['task_revision'] == 1
    assert evidence['receipt_id'] == 'source-receipt'
    assert evidence['result_ref'] == 'artifact:source-evidence'
    assert evidence['summary'] == 'SOURCE_ONLY_7f24: measured value is 83.'
    assert evidence['verified_at_handoff'] is True
    assert dependencies[0]['message_id'] in downstream['basis']['required_input_ids']
    run(runtime, 2)
    assert runtime.pending_inputs(downstream['attempt_id']) == inputs


def test_unobserved_dependency_cannot_satisfy_downstream_result():
    runtime, native, store, ctx, ids, upstream, downstream = ready_dependency()
    event(runtime, downstream, 'execution_finished', receipt_id='unchecked',
          result_ref='artifact:guessed', basis=downstream['basis'],
          receipt={'results': [{'summary': 'I read the upstream result.'}]})
    task = store.get('tasks', ids['synthesis'])
    assert task['disposition'] != 'SATISFIED'
    assert task['result_id'] is None


def test_final_request_inclusion_and_observation_are_required():
    runtime, native, store, ctx, ids, upstream, downstream = ready_dependency()

    async def check():
        sequence = 0
        def emit(attempt_id, kind, evidence, fact_id=None):
            nonlocal sequence
            sequence += 1
            fact = dict(event_id=attempt_id + ':' + fact_id, attempt_id=attempt_id,
                        native_ref=deepcopy(downstream['native_ref']), native_seq=sequence,
                        kind=kind, evidence_ref='journal:' + fact_id, **evidence)
            runtime.record_native_event(fact)
            return fact
        adapter = InputAdapter(asyncio.get_running_loop(), runtime, emit,
                               lambda aid: [e for e in store.all('events') if e['attempt_id'] == aid])
        child = SimpleNamespace(session_id='synthesis-native')
        adapter.bind_child(child, downstream['attempt_id'], downstream['native_ref'], downstream['basis'])
        request = []
        adapter.prepare_request(child, request)
        assert 'SOURCE_ONLY_7f24' in str(request)
        omitted = adapter.final_request(child, {'messages': []})
        adapter.observe_response(child, omitted, object())
        assert not adapter.tool_allowed(child)
        included = adapter.final_request(child, {'messages': request})
        assert not adapter.tool_allowed(child)
        adapter.observe_response(child, included, object())
        assert adapter.tool_allowed(child)
        assert adapter.result_basis(child) == runtime.current_basis(downstream['attempt_id'])
        event(runtime, downstream, 'execution_finished', receipt_id='observed',
              result_ref='artifact:synthesis', basis=adapter.result_basis(child))
        assert store.get('tasks', ids['synthesis'])['disposition'] == 'SATISFIED'

    asyncio.run(check())


def test_reopen_preserves_dependency_identity_and_upstream_amendment_invalidates(tmp_path):
    db = tmp_path / 'host.db'
    runtime, native, store, ctx, ids, upstream, downstream = ready_dependency(db)
    inputs = runtime.pending_inputs(downstream['attempt_id'])
    assert inputs
    store.connection.close()
    restored, next_native, reopened, next_ctx = setup(db)
    run(restored)
    assert restored.pending_inputs(downstream['attempt_id']) == inputs
    assert next_native.started == []
    restored.amend_task(next_ctx, 'change-upstream', ids['research'], 1, 'new-requirement', {'goal': 'new research'})
    assert restored.current_basis(downstream['attempt_id']) is None
    assert not restored.binding_valid(downstream['attempt_id'], downstream['native_ref'], downstream['basis'])


@pytest.mark.parametrize('command', ['append_context', 'amend_task'])
def test_public_message_cannot_reserve_dependency_evidence_identity(command):
    runtime, native, store, ctx = setup()
    ids = submit(runtime, ctx, [node('research'), node('synthesis')],
                 [{'upstream': 'research', 'downstream': 'synthesis'}])
    run(runtime)
    upstream = attempt(store, ids['research'])
    event(runtime, upstream, 'execution_finished', receipt_id='source-receipt',
          result_ref='artifact:source', basis=upstream['basis'],
          receipt={'results': [{'summary': 'actual evidence'}]})
    source = store.get('tasks', ids['research'])
    message_id = runtime._dependency_message_id(source['task_id'], source['result_id'])
    if command == 'append_context':
        result = runtime.append_context(ctx, 'collision', ids['synthesis'], message_id, 'unrelated text')
    else:
        result = runtime.amend_task(ctx, 'collision', ids['synthesis'], 1, message_id, {'text': 'unrelated text'})
    assert result['outcome'] == 'REJECTED'
    assert result['waiting_reason'] == 'MESSAGE_ID_RESERVED'
    run(runtime)
    downstream = attempt(store, ids['synthesis'])
    assert runtime.pending_inputs(downstream['attempt_id'])[0]['content_ref']['summary'] == 'actual evidence'


def test_replayed_preupgrade_namespace_collision_cannot_be_used_as_evidence():
    runtime, native, store, ctx, ids, upstream, downstream = ready_dependency()
    message_id = downstream['basis']['required_input_ids'][0]
    key = stable_id(ids['synthesis'], message_id)
    # Model a previously accepted context row, before the namespace was reserved.
    with store.atomic(runtime.writer_epoch):
        store.put('inputs', key, dict(message_id=message_id, task_id=ids['synthesis'],
                  kind='context', content='unrelated text', content_ref='unrelated text', revision=1, seq=1))
    assert runtime.current_basis(downstream['attempt_id']) is None
    event(runtime, downstream, 'execution_finished', receipt_id='collision-result',
          result_ref='artifact:unobserved', basis=downstream['basis'])
    assert store.get('tasks', ids['synthesis'])['disposition'] != 'SATISFIED'
