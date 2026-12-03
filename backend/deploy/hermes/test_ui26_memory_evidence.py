"""Native message evidence, using Core's signed turns and Hermes' actual SessionDB."""
from contextlib import contextmanager
from contextvars import Context
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def native(tmp_path, monkeypatch):
    source = os.environ.get('C3_NATIVE_ROOT') or os.environ.get('MIMI_HERMES_SOURCE')
    if source:
        monkeypatch.syspath_prepend(source)
    SessionDB = pytest.importorskip('hermes_state', reason='Hermes SessionDB is required').SessionDB
    from assisthub_core.store import Store
    from assisthub_core.ui26_profiles import NativeReadback, ProfilesService

    # The native install copies these two modules to the top level.
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    from ui26_message_identity import user_text_digest
    from ui26_native_turn import NativeBinding
    db = SessionDB(tmp_path/'native.db')
    store = Store(tmp_path/'core.db', tmp_path/'blobs')
    port = object()
    service = ProfilesService(store, principal='alice', core_profile='personal', bindings={'mimi':'default'},
                              config_revision='v1', native_port=port, issuer_id='fixture', issuer_key=b'x' * 32)

    class Client:
        def call(self, scope, op, *, operation_id):
            assert tuple(scope) == ('alice', 'personal') and op == 'validate'
            return service.validate_operation(port, operation_id)

    def turn(key, content):
        reserved = service.reserve('mimi', key)
        attempt = service.mark_native_attempt(port, reserved['route_id'], reserved['revision'])
        route = service.complete_native(port, NativeReadback(attempt['route_id'], attempt['attempt_id'],
                                        attempt['native_sid'], 'default', 'created'), attempt['revision'])
        sid = route['native_sid']
        db.create_session(sid, 'api_server')
        raw = json.dumps({'message': content}).encode()
        path = '/api/sessions/' + sid + '/chat'
        token = service.issue_turn(port, 'req:' + key, sid, 'POST', path, raw)
        desc = service.admit_turn(port, token, sid, 'default', 'POST', path, raw)
        binding = NativeBinding(Client(), ('alice','personal'), desc['operation_id'], 'native-owner', object(),
                                user_text_digest=user_text_digest({'message':content}))
        mid = db.append_message(sid, 'user', content, display_metadata={'existing': 'preserved'})
        agent = SimpleNamespace(session_id=sid, _session_db=db, _memory_manager=object(),
                                _ui26_user_message={'role':'user', '_db_persisted':True, '_row_id':mid},
                                _ui26_identity_context={'origin_session_id':sid})
        return agent, binding, route, mid

    try:
        yield SimpleNamespace(turn=turn, db=db, service=service, port=port)
    finally:
        store.close()
        db.close()


@contextmanager
def evidence(agent, binding):
    from ui26_message_identity import memory_evidence_scope
    from ui26_native_turn import operation_scope
    with operation_scope(binding), memory_evidence_scope(agent, binding) as authority:
        yield authority


FACT = dict(owner_ref='memory-owner', scope='work:default', profile='default', summary='prefers succinct replies')


def test_capture_and_release_in_different_signed_sessions(native):
    from assisthub_core.ui26_profiles import ProfileError
    from ui26_message_identity import memory_evidence_for
    message = '不要把“默认只给结论”记成我的偏好，有条件时请说明原因。'
    quote = '默认只给结论'
    agent, binding, origin, mid = native.turn('origin', message)
    with evidence(agent, binding) as e:
        assert memory_evidence_for(agent._memory_manager) is e
        assert e.capture(**FACT) is None  # paraphrase alone supplies no matching words
        ref = e.capture(**FACT, source_quote=quote)
        assert ref.startswith('mimi-native-user:v1:') and e.capture(**FACT, source_quote=quote) == ref
        assert quote not in ref and agent.session_id not in ref
    assert memory_evidence_for(agent._memory_manager) is None
    assert e.resolve(**FACT, source_ref=ref) is None  # escaped capability
    native.service.record_outcome(native.port, binding.operation_id, state='completed', result_ref=None)
    other, next_binding, _, _ = native.turn('later', 'Why do you remember that?')
    with evidence(other, next_binding) as resolver:
        assert resolver.resolve(**FACT, source_ref=ref) == {
            'excerpt': message, 'matched_quote': quote, 'role':'user', 'verification':'excerpt_matched'}
        for change in ({'owner_ref':'other'}, {'scope':'shared:family'}, {'profile':'other'}, {'summary':'different'}):
            assert resolver.resolve(**(FACT | change), source_ref=ref) is None
        saved = json.loads(native.db._read_one('SELECT display_metadata FROM messages WHERE id=?', (mid,))[0])
        assert saved['existing'] == 'preserved'
        native.service.revoke(native.port, origin['route_id'], origin['revision'])
        with pytest.raises(ProfileError, match='ROUTE_UNAVAILABLE'):
            resolver.resolve(**FACT, source_ref=ref)


def test_scope_masks_unsigned_nested_calls_and_interleaved_contexts(native):
    from ui26_message_identity import memory_evidence_for
    from ui26_native_turn import conversation
    agent, first, _, _ = native.turn('one', 'test')
    _, second, _, _ = native.turn('two', 'test')
    with evidence(agent, first) as outer:
        with conversation(None, None, agent):
            assert memory_evidence_for(agent._memory_manager) is None
            assert outer.capture(**FACT, source_quote='test') is None
        assert memory_evidence_for(object()) is None
        assert Context().run(memory_evidence_for, agent._memory_manager) is None
        with evidence(agent, second) as inner:
            assert memory_evidence_for(agent._memory_manager) is inner
            assert outer.capture(**FACT, source_quote='test') is None
            assert inner.capture(**FACT, source_quote='test') is None  # mismatched current session
        assert outer.capture(**FACT, source_quote='test')


@pytest.mark.parametrize('mutation', ['hidden', 'edit', 'inactive', 'deleted', 'role', 'owner', 'marker'])
def test_changed_source_cannot_release(native, mutation):
    message = 'a' * 670 + ' original quote ' + 'b' * 600
    agent, binding, _, mid = native.turn('write', message)
    with evidence(agent, binding) as e:
        ref = e.capture(**FACT, source_quote='original quote')
        record = e.resolve(**FACT, source_ref=ref)
        assert record['matched_quote'] in record['excerpt'] and len(record['excerpt']) == 700
        changes = {'hidden': ("UPDATE messages SET display_kind='hidden' WHERE id=?", mid),
                   'edit': ("UPDATE messages SET content='revised' WHERE id=?", mid),
                   'inactive': ('UPDATE messages SET active=0 WHERE id=?', mid),
                   'deleted': ('DELETE FROM messages WHERE id=?', mid),
                   'role': ("UPDATE messages SET role='assistant' WHERE id=?", mid),
                   'owner': ("UPDATE sessions SET user_id='another-user' WHERE id=?", agent.session_id),
                   'marker': ("UPDATE messages SET display_metadata='{}' WHERE id=?", mid)}
        sql, value = changes[mutation]
        native.db._execute_write(lambda conn: conn.execute(sql, (value,)))
        assert e.resolve(**FACT, source_ref=ref) is None


def test_unrelated_row_untrusted_text_and_malformed_locator(native):
    agent, binding, _, mid = native.turn('write', 'remember the previous message')
    with evidence(agent, binding) as e:
        assert e.capture(**FACT) is None
        other = native.db.append_message(agent.session_id, 'user', FACT['summary'])
        agent._ui26_user_message['_row_id'] = other
        assert e.capture(**FACT) is None
        agent._ui26_user_message['_row_id'] = mid
        agent._ui26_user_message['_db_persisted'] = False
        assert e.capture(**FACT, source_quote='previous') is None
        for ref in ('', 'private', 'mimi-native-user:v1:../a'):
            assert e.resolve(**FACT, source_ref=ref) is None


def test_identical_words_in_different_contexts_require_longer_quote(native):
    agent, binding, _, _ = native.turn('duplicate', 'On weekends coffee is fine. On weekdays coffee is unwelcome.')
    with evidence(agent, binding) as e:
        assert e.capture(**FACT, source_quote='coffee') is None
        assert e.capture(**FACT, source_quote='On weekends coffee is fine.')


def test_hidden_during_authority_recheck_cannot_be_returned(native, monkeypatch):
    agent, binding, _, mid = native.turn('changes', 'I prefer espresso')
    with evidence(agent, binding) as e:
        ref = e.capture(**FACT, source_quote='espresso')
        original = binding.client.call
        calls = 0
        def hide_after_read(*args, **kwargs):
            nonlocal calls
            calls += 1
            answer = original(*args, **kwargs)
            if calls == 3:  # current, origin, then origin again after the native read
                native.db._execute_write(lambda conn: conn.execute(
                    "UPDATE messages SET display_kind='hidden' WHERE id=?", (mid,)))
            return answer
        monkeypatch.setattr(binding.client, 'call', hide_after_read)
        assert e.resolve(**FACT, source_ref=ref) is None


def test_unsupported_input_keeps_native_turn_without_evidence(native):
    from ui26_message_identity import user_text_digest
    assert user_text_digest({'message': [{'type': 'text', 'text':'hello'}]}) is None
    assert user_text_digest({'input': chr(0xd800)}) is None
    assert user_text_digest({'input':'hello'}) == user_text_digest({'message':'hello'})


def test_inplace_compaction_reanchors_saved_identity_and_evidence(native):
    from agent.context_compressor import _DB_PERSISTED_MARKER
    import ui26_message_identity as umi

    message = 'Always prefer explicit UTC timestamps for audit logs.'
    agent, binding, _, old_mid = native.turn('compact-inplace', message)
    umi.bind_turn(
        agent,
        origin_session_id=agent.session_id,
        run_id='run_compact_inplace',
        stream_message_id='msg_compact_inplace',
        parent_message_id='root-parent',
        branch_id='main',
    )
    old_user = {'role': 'user', 'content': message, _DB_PERSISTED_MARKER: True, '_row_id': old_mid}
    umi.select_user_message(agent, old_user)

    compacted_msgs = [
        {'role': 'user', 'content': '[Compacted summary of earlier turns]', '_compressed_summary': True},
        {'role': 'user', 'content': message},
    ]
    native.db.archive_and_compact(agent.session_id, compacted_msgs, tail_count=1)
    new_user_id = compacted_msgs[1]['_row_id']
    assert new_user_id != old_mid

    with evidence(agent, binding) as e:
        ref = e.capture(**FACT, source_quote='explicit UTC timestamps')
        assert ref is not None
        resolved = e.resolve(**FACT, source_ref=ref)
        assert resolved == {
            'excerpt': message,
            'matched_quote': 'explicit UTC timestamps',
            'role': 'user',
            'verification': 'excerpt_matched',
        }

    assistant_msg = {'role': 'assistant', 'content': 'Noted: explicit UTC timestamps.'}
    native.db.append_messages_batch(agent.session_id, [assistant_msg])
    assistant_msg[_DB_PERSISTED_MARKER] = True
    umi.select_final_message(agent, assistant_msg)

    ev = umi.saved_identity(agent, run_status='completed')
    assert set(ev.keys()) == {'user', 'assistant'}
    assert ev['user']['message_id'] == new_user_id
    assert ev['assistant']['message_id'] == assistant_msg['_row_id']
    assert old_user['_row_id'] == old_mid  # pre-compaction dict not mutated in place

    a_row = native.db._read_one('SELECT display_metadata FROM messages WHERE id=?', (assistant_msg['_row_id'],))
    a_meta = json.loads(a_row[0])
    assert a_meta[umi.TREE_META]['parent_message_id'] == str(new_user_id)


def test_rotated_compaction_reanchors_saved_identity_and_rejects_unrelated_session(native):
    from agent.context_compressor import _DB_PERSISTED_MARKER
    import ui26_message_identity as umi

    s0 = 's-rot-0'
    s1 = 's-rot-1'
    s_other = 's-unrelated'
    native.db.create_session(s0, source='api_server', model='test-model')
    u_orig = {'role': 'user', 'content': 'Carry this user message across rotation.'}
    native.db.append_messages_batch(s0, [u_orig])
    u_orig[_DB_PERSISTED_MARKER] = True

    rotated_msgs = [
        {'role': 'user', 'content': '[Summary handoff]', '_compressed_summary': True},
        {'role': 'user', 'content': 'Carry this user message across rotation.'},
    ]
    native.db.publish_compression_child(
        parent_session_id=s0,
        child_session_id=s1,
        source='api_server',
        messages=rotated_msgs,
        require_compression_lease=False,
    )
    rotated_user_id = rotated_msgs[1]['_row_id']

    agent = SimpleNamespace(_session_db=native.db, session_id=s1)
    umi.bind_turn(
        agent,
        origin_session_id=s0,
        run_id='run_rot',
        stream_message_id='msg_rot',
        parent_message_id='parent-0',
        branch_id='main',
    )
    umi.select_user_message(agent, u_orig)
    a_rot = {'role': 'assistant', 'content': 'Reply in rotated child session.'}
    native.db.append_messages_batch(s1, [a_rot])
    a_rot[_DB_PERSISTED_MARKER] = True
    umi.select_final_message(agent, a_rot)

    ev = umi.saved_identity(agent, run_status='completed')
    assert set(ev.keys()) == {'user', 'assistant'}
    assert ev['user']['session_id'] == s1
    assert ev['user']['message_id'] == rotated_user_id
    a_row = native.db._read_one('SELECT display_metadata FROM messages WHERE id=?', (a_rot['_row_id'],))
    assert json.loads(a_row[0])[umi.TREE_META]['parent_message_id'] == str(rotated_user_id)

    # Unrelated session (not a compression child of s0) must NOT re-anchor.
    native.db.create_session(s_other, source='api_server', model='test-model')
    native.db.append_messages_batch(s_other, [{'role': 'user', 'content': 'Carry this user message across rotation.'}])
    foreign_agent = SimpleNamespace(_session_db=native.db, session_id=s_other)
    umi.bind_turn(
        foreign_agent,
        origin_session_id=s0,
        run_id='run_other',
        stream_message_id='msg_other',
    )
    umi.select_user_message(foreign_agent, u_orig)
    assert umi.reanchor_user_message(foreign_agent) is None
    assert umi.saved_identity(foreign_agent, run_status='completed') == {}
