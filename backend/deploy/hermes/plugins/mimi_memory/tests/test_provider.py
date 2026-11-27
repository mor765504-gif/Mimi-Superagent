import json
import copy
import unittest
import threading
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, patch


from fake_core_port import FakeBoundPort, MemoryCase, RealBoundPort, RealMemoryCase


class ProviderTests(MemoryCase):
    def test_correction_refreshes_next_turn_prompt(self):
        p = self.provider()
        created = self.remember(p)
        self.assertTrue(created['applied'])
        p.on_session_switch('s2', reset=True)
        prompt = p.system_prompt_block()
        corrected = self.remember(p, summary='Prefer detailed answers',
                                  expected_revision=created['revision'])
        self.assertEqual(corrected['context']['version'], 2)
        self.assertEqual(corrected['validity'], 'corrected')
        self.assertNotEqual(corrected['revision'], created['revision'])
        p.on_turn_start(1, 'next turn')
        self.assertNotEqual(p.system_prompt_block(), prompt)
        self.assertNotIn('Prefer concise answers', p.system_prompt_block())
        self.assertIn('Prefer detailed answers', p.system_prompt_block())
        p.on_session_switch('s3', reset=True)
        self.assertIn('Prefer detailed answers', p.system_prompt_block())
        self.assertIn(corrected['revision'], p.system_prompt_block())
        self.assertEqual(self.provider(session='s4').system_prompt_block(), p.system_prompt_block())

    def test_withdrawal_cannot_be_resurrected_by_old_session(self):
        writer = self.provider()
        created = self.remember(writer)
        stale = self.provider(session='stale')
        second = self.provider(session='s2')
        deleted = self.tool(second, 'forget', scope='shared:preferences', subject_key='style',
                            expected_revision=created['revision'])
        self.assertTrue(deleted['applied'])
        self.assertEqual(deleted['context']['lifecycle'], 'withdrawn')
        result = self.remember(stale, summary='Old value', expected_revision=created['revision'])
        self.assertIn(result['reason'], ('version_conflict', 'withdrawn'))
        count = len(self.core.writes())
        stale.sync_turn('Old value', 'Ok')
        stale.on_session_end([])
        self.assertEqual(len(self.core.writes()), count)
        recall = self.tool(stale, 'recall', scope='shared:preferences')
        self.assertEqual(recall['facts'], [])
        self.assertEqual(recall['revision'], deleted['revision'])
        self.assertEqual(self.core.rows[('owner-1', 'shared:preferences', 'style')]['lifecycle'], 'withdrawn')

    def test_request_prompt_refreshes_all_scopes_without_recall(self):
        a = self.provider(session='A')
        created = self.remember(a, summary='FORGOTTEN_SENTINEL')
        self.remember(a, summary='WORK_SENTINEL', scope='work:default')
        b = self.provider(session='B')
        self.assertIn('FORGOTTEN_SENTINEL', b.system_prompt_block())
        self.tool(a, 'forget', scope='shared:preferences', subject_key='style',
                  expected_revision=created['revision'])
        # A direct prompt build must be safe even without a turn-start callback.
        self.assertNotIn('FORGOTTEN_SENTINEL', b.system_prompt_block())
        self.assertIn('WORK_SENTINEL', b.system_prompt_block())

    def test_recall_rebuilds_prompt_immediately(self):
        a = self.provider(session='A')
        created = self.remember(a, summary='FORGOTTEN_SENTINEL')
        b = self.provider(session='B')
        self.tool(a, 'forget', scope='shared:preferences', subject_key='style',
                  expected_revision=created['revision'])
        self.assertEqual(self.tool(b, 'recall', scope='shared:preferences')['facts'], [])
        self.assertNotIn('FORGOTTEN_SENTINEL', b._prompt)

    def test_failed_or_malformed_scope_refresh_drops_all_old_content(self):
        p = self.provider()
        self.remember(p, summary='SECRET_SENTINEL')
        for failure in (OSError('offline'), ValueError('uncertain snapshot')):
            with self.subTest(failure=failure):
                self.assertIn('SECRET_SENTINEL', p.system_prompt_block())
                with patch.object(FakeBoundPort, 'get_memory_snapshot', side_effect=failure):
                    p.on_turn_start(2, 'next')
                    self.assertEqual(p.system_prompt_block(), '')
                    self.assertEqual(p._known, {})
        self.assertIn('SECRET_SENTINEL', p.system_prompt_block())

    def test_partial_scope_refresh_cannot_publish_an_old_or_partial_prompt(self):
        p = self.provider()
        self.remember(p, summary='SECRET_SENTINEL')
        self.remember(p, summary='WORK_SENTINEL', scope='work:default')
        original = FakeBoundPort.get_memory_snapshot
        def partial(port):
            if port.scope == 'work:default':
                return {'owner_ref': 'owner-1', 'scope': port.scope, 'scope_revision': None,
                        'facts': [], 'tombstones': []}
            return original(port)
        with patch.object(FakeBoundPort, 'get_memory_snapshot', partial):
            self.assertEqual(p.system_prompt_block(), '')
            self.assertEqual(p._known, {})

    def test_background_hooks_do_not_write_or_spawn(self):
        p = self.provider()
        count = threading.active_count()
        with patch('agent.memory_provider.spawn_context_thread') as spawn:
            p.sync_turn('user', 'assistant', messages=[], turn_author={'id': 'someone'})
            p.queue_prefetch('query')
            p.on_session_end([])
            self.assertEqual(p.on_pre_compress([]), '')
            p.on_memory_write('add', 'memory', 'private')
            p.on_delegation('task', 'result')
            p.shutdown()
            spawn.assert_not_called()
        self.assertEqual(threading.active_count(), count)
        self.assertEqual(self.core.writes(), [])
        self.assertEqual(p.prefetch('query'), '')
        self.assertEqual(p.backup_paths(), [])

    def test_non_primary_and_foreign_turn_are_read_only(self):
        for context in ('subagent', 'cron', 'flush'):
            p = self.provider(agent_context=context)
            self.assertEqual(self.remember(p)['reason'], 'read_only')
            self.assertEqual(self.tool(p, 'forget', scope='shared:preferences', subject_key='style',
                                       expected_revision='0')['reason'], 'read_only')
            self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['owner_ref'], 'owner-1')
        p = self.provider()
        p.on_turn_start(1, 'message', author_id='user-owner-2')
        self.assertEqual(self.remember(p)['reason'], 'author_mismatch')
        self.assertEqual(self.core.writes(), [])
        p.on_turn_start(2, 'message', author_id='user-owner-1')
        self.assertTrue(self.remember(p)['applied'])

    def test_missing_transport_and_malformed_binding_fail_closed(self):
        cls = self.provider_class()
        p = cls()
        self.assertFalse(p.is_available())
        self.assertIn('memory_transport_missing', p.unavailable_reason())
        (self.a / 'mimi_memory.json').unlink()
        p = cls(self.core.factory)
        self.assertFalse(p.is_available())
        self.assertIn('binding', p.unavailable_reason())
        (self.a / 'mimi_memory.json').write_text('{invalid')
        self.assertFalse(p.is_available())
        p.initialize('s1', hermes_home=str(self.a))
        self.assertEqual(self.remember(p)['reason'], 'unavailable')
        self.assertEqual(self.core.calls, [])

    def test_tools_use_unique_names_and_always_return_json(self):
        from toolsets import _HERMES_CORE_TOOLS
        p = self.provider()
        schemas = p.get_tool_schemas()
        self.assertEqual({s['name'] for s in schemas},
                         {'mimi_memory_recall', 'mimi_memory_remember', 'mimi_memory_forget'})
        self.assertFalse({s['name'] for s in schemas} & set(_HERMES_CORE_TOOLS))
        for schema in schemas:
            self.assertEqual(schema['parameters']['properties']['scope']['enum'],
                             ['shared:preferences', 'work:default'])
        self.assertEqual(json.loads(p.handle_tool_call('unknown', {}))['reason'], 'unknown_tool')
        self.assertEqual(json.loads(p.handle_tool_call('mimi_memory_remember', []))['reason'], 'invalid_args')

    def test_request_replay_is_owner_scope_bound_and_changes_once(self):
        p = self.provider()
        first = self.remember(p)
        replay = self.remember(p)
        self.assertEqual(replay['reason'], 'already_recorded')
        self.assertIsNone(replay['context'])
        self.assertTrue(replay['success'])
        self.assertEqual(len(self.core.rows), 1)
        self.assertEqual(self.core.rows[('owner-1', 'shared:preferences', 'style')]['version'], 1)
        for call in self.core.writes():
            self.assertNotIn('owner_ref', call['args'])
            self.assertNotIn('scope', call['args'])
            self.assertEqual(call['args']['expected_version'], 0)
        # The host supplies the request ID outside the model arguments.
        args = dict(scope='shared:preferences', subject_key='color', summary='Blue')
        one = json.loads(p.handle_tool_call('mimi_memory_remember', args, request_key='host-call-1'))
        two = json.loads(p.handle_tool_call('mimi_memory_remember', args, request_key='host-call-1',
                                           ))
        self.assertEqual(two['reason'], 'already_recorded')
        self.assertIsNone(two['context'])
        self.assertTrue(two['success'])
        self.assertEqual(one['context']['version'], 1)

    def test_restarted_provider_replays_create_correction_and_forget_before_cas(self):
        def call(p, action, args, key):
            return json.loads(p.handle_tool_call('mimi_memory_' + action, args, request_key=key))
        args = dict(scope='shared:preferences', subject_key='style', summary='INITIAL_SENTINEL')
        p = self.provider(session='A')
        first = call(p, 'remember', args, 'create-key')
        self.assertTrue(first['applied'])
        corrected_args = dict(args, summary='CORRECTED_SENTINEL', expected_revision=first['revision'])
        corrected = call(p, 'remember', corrected_args, 'correct-key')
        self.assertTrue(corrected['applied'])
        # A later row version must not be mistaken for the original request CAS.
        later = self.remember(p, summary='LATER_SENTINEL', expected_revision=corrected['revision'])
        self.assertTrue(later['applied'])
        for original_args, key in ((args, 'create-key'), (corrected_args, 'correct-key')):
            before = copy.deepcopy((self.core.rows, self.core.events))
            count = len(self.core.writes())
            restarted = self.provider(session='restarted-' + key)
            result = call(restarted, 'remember', original_args, key)
            self.assertEqual((result['applied'], result['reason']), (False, 'already_recorded'), result)
            self.assertTrue(result['success'])
            self.assertEqual(len(self.core.writes()), count)
            self.assertEqual((self.core.rows, self.core.events), before)
            changed = call(restarted, 'remember', dict(original_args, summary='DIFFERENT'), key)
            self.assertEqual(changed['reason'], 'idempotency_conflict')
            self.assertEqual((self.core.rows, self.core.events), before)
        forget_args = dict(scope='shared:preferences', subject_key='style', expected_revision=later['revision'])
        deleted = call(p, 'forget', forget_args, 'forget-key')
        self.assertTrue(deleted['applied'])
        count = len(self.core.writes())
        restarted = self.provider(session='after-forget')
        result = call(restarted, 'forget', forget_args, 'forget-key')
        self.assertEqual(result['reason'], 'already_recorded')
        self.assertTrue(result['success'])
        self.assertEqual(len(self.core.writes()), count)
        self.assertEqual(call(restarted, 'remember', args, 'create-key')['reason'], 'withdrawn')
        self.assertEqual(self.tool(restarted, 'recall', scope='shared:preferences')['facts'], [])

    def test_fresh_process_reconstructs_original_cas_before_core_lookup(self):
        p = self.provider(session='process-A')
        first = self.remember(p, summary='first')
        args = dict(scope='shared:preferences', subject_key='style', summary='original correction',
                    expected_revision=first['revision'])
        corrected = json.loads(p.handle_tool_call('mimi_memory_remember', args, request_key='process-key'))
        self.assertTrue(corrected['applied'])
        self.assertTrue(self.remember(p, summary='later correction', expected_revision=corrected['revision'])['applied'])
        # Only the frozen fake Core authority is serialized as a synthetic fixture;
        # the child imports a fresh provider and reads its real on-disk CAS metadata.
        state = dict(rows=list(self.core.rows.items()), requests=list(self.core.requests.items()),
                     events=self.core.events, args=args)
        fixture = Path(self.tmp.name)/'fake-core.json'
        fixture.write_text(json.dumps(state))
        script = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, '/Users/run176504/.hermes/hermes-agent')
from fake_core_port import FakeCore
from mimi_memory.provider import MimiMemoryProvider
state = json.loads(Path(sys.argv[2]).read_text())
core = FakeCore()
core.rows = {tuple(key): row for key, row in state['rows']}
core.requests = {tuple(key): (value[0], tuple(value[1]), value[2]) for key, value in state['requests']}
core.events = state['events']
p = MimiMemoryProvider(core.factory)
p.initialize('fresh-process', hermes_home=sys.argv[1])
result = json.loads(p.handle_tool_call('mimi_memory_remember', state['args'], request_key='process-key'))
print(json.dumps(dict(result=result, writes=core.writes(), events=core.events, rows=list(core.rows.items()))))
"""
        env = dict(os.environ, HOME=str(self.a), HERMES_HOME=str(self.a),
                   PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join([
                       str(Path(__file__).resolve().parent),
                       str(Path(__file__).resolve().parents[2]), os.environ.get('PYTHONPATH', '')]))
        child = subprocess.run([sys.executable, '-c', script, str(self.a), str(fixture)],
                               env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(child.returncode, 0, child.stderr)
        output = json.loads(child.stdout)
        self.assertEqual((output['result']['applied'], output['result']['reason']), (False, 'already_recorded'))
        self.assertTrue(output['result']['success'])
        self.assertEqual(output['writes'], [])
        self.assertEqual(output['events'], json.loads(json.dumps(self.core.events)))
        self.assertEqual(output['rows'], json.loads(json.dumps(list(self.core.rows.items()))))

    def test_original_cas_metadata_contains_no_memory_and_cannot_authorize_success(self):
        p = self.provider()
        first = self.remember(p, summary='PRIVATE_SENTINEL')
        args = dict(scope='shared:preferences', subject_key='private-subject', summary='PRIVATE_SENTINEL',
                    expected_revision=first['revision'])
        written = json.loads(p.handle_tool_call('mimi_memory_remember', args, request_key='private-host-key'))
        self.assertTrue(written['applied'], written)
        path = self.a/'mimi_memory_replay.json'
        raw = path.read_text()
        for private in ('PRIVATE_SENTINEL', 'private-subject', 'private-host-key', 'owner-1'):
            self.assertNotIn(private, raw)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        metadata = json.loads(raw)
        self.assertTrue(all(set(entry) == {'intent_digest', 'expected_version'} for entry in metadata.values()))
        restarted = self.provider(session='cold')
        with patch.object(FakeBoundPort, 'replay_status', return_value={'state': 'unknown'}):
            refused = json.loads(restarted.handle_tool_call('mimi_memory_remember', args, request_key='private-host-key'))
        self.assertEqual(refused['reason'], 'version_conflict')
        # Local metadata is never a durable success receipt.
        self.assertFalse(refused['applied'])

    def test_lost_write_acknowledgement_recovers_without_a_second_write(self):
        p = self.provider()
        first = self.remember(p)
        args = dict(scope='shared:preferences', subject_key='style', summary='correction',
                    expected_revision=first['revision'])
        original = FakeBoundPort.upsert_context
        def lose_ack(port, **payload):
            original(port, **payload)
            raise OSError('acknowledgement lost')
        with patch.object(FakeBoundPort, 'upsert_context', lose_ack):
            failed = json.loads(p.handle_tool_call('mimi_memory_remember', args, request_key='lost-ack'))
        self.assertEqual(failed['reason'], 'unavailable')
        count = len(self.core.writes())
        restarted = self.provider(session='after-lost-ack')
        result = json.loads(restarted.handle_tool_call('mimi_memory_remember', args, request_key='lost-ack'))
        self.assertEqual(result['reason'], 'already_recorded')
        self.assertTrue(result['success'])
        self.assertEqual(len(self.core.writes()), count)

    def test_failed_metadata_reservation_does_not_dispatch_a_write(self):
        p = self.provider()
        first = self.remember(p)
        count = len(self.core.writes())
        with patch.object(p, '_request_metadata', side_effect=[None, OSError('disk full')]):
            result = self.remember(p, summary='Correction', expected_revision=first['revision'])
        self.assertEqual(result['reason'], 'unavailable')
        self.assertEqual(len(self.core.writes()), count)

    def test_uncertain_replay_lookup_never_writes(self):
        p = self.provider()
        for response in ({}, {'state': 'invalid'}, None, {'state': 'recorded', 'extra': True}):
            with self.subTest(response=response), patch.object(FakeBoundPort, 'replay_status', return_value=response):
                self.assertEqual(self.remember(p)['reason'], 'unavailable')
        with patch.object(FakeBoundPort, 'replay_status', side_effect=OSError('offline')):
            self.assertEqual(self.remember(p)['reason'], 'unavailable')
        self.assertEqual(self.core.writes(), [])

    def test_correction_without_revision_and_stale_forget_do_not_write(self):
        p = self.provider()
        first = self.remember(p)
        count = len(self.core.writes())
        self.assertEqual(self.remember(p, summary='New')['reason'], 'expected_revision_required')
        self.assertEqual(self.tool(p, 'forget', scope='shared:preferences', subject_key='style',
                                   expected_revision='0')['reason'], 'version_conflict')
        self.assertEqual(len(self.core.writes()), count)
        self.assertEqual(first['context']['version'], 1)

    def test_prompt_is_bounded_and_identity_is_read_only(self):
        p = self.provider()
        for i in range(8):
            self.tool(p, scope='shared:preferences', subject_key=str(i), summary=str(i) * 490)
        q = self.provider(session='many')
        self.assertLessEqual(len(q.system_prompt_block()), 2000)
        count = len(self.core.calls)
        self.assertEqual(q.identity_signature(), {'mimi_memory.owner_ref': 'owner-1',
                                                 'mimi_memory.profile': 'default'})
        self.assertEqual(len(self.core.calls), count)

    def test_core_errors_are_json_unavailable_and_clear_prompt(self):
        p = self.provider()
        self.remember(p, summary='OLD_SENTINEL')
        with patch.object(FakeBoundPort, 'get_memory_snapshot', side_effect=OSError('offline')):
            self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['reason'], 'unavailable')
            self.assertEqual(p._prompt, '')
            self.assertEqual(p.system_prompt_block(), '')

    def test_core_conflict_and_withdrawn_receipts_are_not_retried(self):
        for lifecycle, reason in (('active', 'version_conflict'), ('withdrawn', 'withdrawn')):
            with self.subTest(lifecycle=lifecycle):
                self.core.rows.clear()
                self.core.requests.clear()
                p = self.provider()
                first = self.remember(p)
                original = FakeBoundPort.upsert_context

                def racing_write(port, **args):
                    row = self.core.rows[('owner-1', 'shared:preferences', 'style')]
                    row.update(version=row['version'] + 1, lifecycle=lifecycle, summary='Other session')
                    return original(port, **args)

                count = len(self.core.writes())
                with patch.object(FakeBoundPort, 'upsert_context', racing_write):
                    result = self.remember(p, summary='Correction', expected_revision=first['revision'])
                self.assertFalse(result['applied'])
                self.assertEqual(result['reason'], reason)
                self.assertEqual(len(self.core.writes()), count + 1)
                self.assertEqual(result['context']['summary'], 'Other session')

    def test_scope_revision_changes_for_low_version_subject(self):
        p = self.provider()
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='High v1')
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='High v2',
                         expected_revision=high['revision'])
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='High v3',
                         expected_revision=high['revision'])
        low = self.remember(p, summary='Low v1')
        stale = self.provider(session='stale')
        other = self.provider(session='other')
        new = self.remember(other, summary='Low v2', expected_revision=low['revision'])
        self.assertTrue(new['applied'])
        self.assertNotEqual(new['revision'], low['revision'])
        count = len(self.core.writes())
        refused = self.remember(stale, summary='Low stale', expected_revision=low['revision'])
        self.assertEqual(refused['reason'], 'version_conflict')
        self.assertEqual(len(self.core.writes()), count)

    def test_port_factory_is_not_called_by_availability_or_identity(self):
        factory = Mock(side_effect=AssertionError('I/O'))
        p = self.provider_class()(factory)
        self.assertTrue(p.is_available())
        self.assertEqual(p.identity_signature()['mimi_memory.owner_ref'], 'owner-1')
        factory.assert_not_called()

    def test_expired_and_historical_rows_do_not_project_facts(self):
        p = self.provider()
        self.remember(p)
        row = self.core.rows[('owner-1', 'shared:preferences', 'style')]
        row['valid_until'] = '2000-01-01T00:00:00+00:00'
        self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['facts'], [])
        row.update(valid_until=None, lifecycle='historical')
        self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['facts'], [])

    def test_prompt_keeps_every_scope_revision_before_truncation(self):
        p = self.provider()
        for i in range(6):
            self.tool(p, scope='shared:preferences', subject_key=str(i), summary='x' * 500)
        self.remember(p, summary='Schoolwork', scope='work:default')
        q = self.provider(session='large-snapshot')
        prompt = q.system_prompt_block()
        self.assertIn('work:default', prompt)
        self.assertIn('revision', prompt)
        self.assertLessEqual(len(prompt), 2000)
        for line in prompt.splitlines()[1:]:
            self.assertIsInstance(json.loads(line), dict)

    def test_bad_port_receipt_never_raises_or_leaks_foreign_owner(self):
        p = self.provider()
        with self.subTest(case='non_json_receipt'):
            with patch.object(FakeBoundPort, 'upsert_context', return_value={
                    'applied': True, 'reason': None, 'context': None, 'bad': {1}}):
                self.assertEqual(self.remember(p)['reason'], 'unavailable')
        foreign = dict(owner_ref='owner-2', scope='shared:preferences', lifecycle='active',
                       version=1, summary='SYNTHETIC_OTHER_OWNER')
        with self.subTest(case='foreign_owner_receipt'):
            with patch.object(FakeBoundPort, 'upsert_context', return_value={
                    'applied': True, 'reason': None, 'context': foreign}):
                result = self.remember(p, summary='Another')
                self.assertEqual(result['reason'], 'unavailable')
                self.assertNotIn('SYNTHETIC_OTHER_OWNER', json.dumps(result))


class RealProviderBoundaryTests(RealMemoryCase):
    def test_same_session_remember_correct_forget_and_cross_session_canonical_state(self):
        p = self.provider()
        created = self.remember(p, summary='SYNTHETIC_OLD')
        self.assertTrue(created['applied'])
        p.on_turn_start(1, 'next')
        self.assertIn('SYNTHETIC_OLD', p.system_prompt_block())
        corrected = self.remember(p, summary='SYNTHETIC_NEW', expected_revision=created['revision'])
        self.assertTrue(corrected['applied'])
        p.on_turn_start(2, 'next')
        self.assertNotIn('SYNTHETIC_OLD', p.system_prompt_block())
        self.assertIn('SYNTHETIC_NEW', p.system_prompt_block())
        q = self.provider(session='second')
        self.assertEqual(q.system_prompt_block(), p.system_prompt_block())
        deleted = self.tool(p, 'forget', scope='shared:preferences', subject_key='style',
                            expected_revision=corrected['revision'])
        self.assertTrue(deleted['applied'])
        p.on_turn_start(3, 'next')
        self.assertNotIn('SYNTHETIC_NEW', p.system_prompt_block())
        recall = self.tool(q, 'recall', scope='shared:preferences')
        self.assertEqual(recall['facts'], [])
        self.assertEqual(recall['revision'], deleted['revision'])
        self.assertEqual(recall['validity'], 'withdrawn')
        self.assertEqual(self.provider(session='third').system_prompt_block(), p.system_prompt_block())
        writes = self.core.writes()
        self.assertEqual([c['args']['expected_version'] for c in writes], [0, 1, 2])
        port = self.core.factory(self.bind(self.a), 'shared:preferences')
        self.assertEqual(port.get_context(include_historical=True), [])
        self.assertEqual(set(port.get_memory_snapshot()['tombstones'][0]),
                         {'subject_key', 'version', 'updated_at'})

    def test_low_version_update_advances_event_revision_and_fences_stale_scope(self):
        p = self.provider()
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='high 1')
        for version in (2, 3, 4):
            high = self.tool(p, scope='shared:preferences', subject_key='high', summary='high %d' % version,
                             expected_revision=high['revision'])
            self.assertTrue(high['applied'])
        low = self.remember(p, summary='low 1')
        self.assertNotEqual(low['revision'], high['revision'])
        stale = self.provider(session='stale')
        newer = self.remember(p, summary='low 2', expected_revision=low['revision'])
        self.assertTrue(newer['applied'])
        self.assertNotEqual(newer['revision'], low['revision'])
        self.assertEqual(newer['revision'], '6')
        count = len(self.core.writes())
        refused = self.tool(stale, 'forget', scope='shared:preferences', subject_key='high',
                            expected_revision=low['revision'])
        self.assertEqual(refused['reason'], 'version_conflict')
        self.assertEqual(len(self.core.writes()), count)

    def test_correction_racing_with_forget_is_rejected_by_core_cas(self):
        p = self.provider()
        created = self.remember(p)
        original = RealBoundPort.withdraw_context

        def race(port, **args):
            self.core.store.command('upsert_context', dict(subject_key='style', summary='RACING_CORRECTION',
                                                         expected_version=1), owner_ref=port.owner, scope=port.scope)
            return original(port, **args)

        with patch.object(RealBoundPort, 'withdraw_context', race):
            refused = self.tool(p, 'forget', scope='shared:preferences', subject_key='style',
                                expected_revision=created['revision'])
        self.assertEqual((refused['applied'], refused['reason']), (False, 'version_conflict'))
        self.assertEqual(refused['context']['summary'], 'RACING_CORRECTION')
        recall = self.tool(p, 'recall', scope='shared:preferences')
        self.assertEqual(recall['facts'][0]['version'], 2)

    def test_real_replay_respects_nondefault_source_and_withdraw_replays(self):
        p = self.provider()
        first = self.remember(p)
        replay = self.remember(p)
        self.assertEqual((replay['applied'], replay['reason']), (False, 'already_recorded'))
        self.assertIsNone(replay['context'])
        correction_args = dict(scope='shared:preferences', subject_key='style', summary='original correction',
                               expected_revision=first['revision'])
        corrected = json.loads(p.handle_tool_call('mimi_memory_remember', correction_args, request_key='real-correct'))
        self.assertTrue(corrected['applied'])
        later = self.remember(p, summary='later correction', expected_revision=corrected['revision'])
        self.assertTrue(later['applied'])
        rows = self.core.store.conn.execute('SELECT * FROM context_items').fetchall()
        events = self.core.store.conn.execute('SELECT * FROM context_events').fetchall()
        restarted = self.provider(session='restarted')
        repeated = json.loads(restarted.handle_tool_call('mimi_memory_remember', correction_args, request_key='real-correct'))
        self.assertEqual((repeated['applied'], repeated['reason']), (False, 'already_recorded'))
        self.assertTrue(repeated['success'])
        self.assertEqual(self.core.store.conn.execute('SELECT * FROM context_items').fetchall(), rows)
        self.assertEqual(self.core.store.conn.execute('SELECT * FROM context_events').fetchall(), events)
        args = dict(scope='shared:preferences', subject_key='style', expected_revision=later['revision'])
        deleted = self.tool(p, 'forget', **args)
        self.assertTrue(deleted['applied'])
        repeated = self.tool(p, 'forget', **args)
        self.assertEqual((repeated['applied'], repeated['reason']), (False, 'already_recorded'))
        self.assertEqual(repeated['revision'], deleted['revision'])
        self.assertEqual(self.core.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 4)

    def test_failed_refresh_preserves_receipt_and_drops_stale_next_turn_prompt(self):
        p = self.provider()
        first = self.remember(p, summary='SYNTHETIC_OLD')
        original = RealBoundPort.upsert_context

        def write_then_offline(port, **args):
            receipt = original(port, **args)
            failing.start()
            self.addCleanup(failing.stop)
            return receipt

        failing = patch.object(RealBoundPort, 'get_memory_snapshot', side_effect=OSError('offline'))
        with patch.object(RealBoundPort, 'upsert_context', write_then_offline):
            result = self.remember(p, summary='SYNTHETIC_NEW', expected_revision=first['revision'])
        self.assertTrue(result['applied'])
        self.assertIsNone(result['revision'])
        p.on_turn_start(2, 'next')
        self.assertNotIn('SYNTHETIC_OLD', p.system_prompt_block())

    def test_cached_host_withdraw_key_cannot_acknowledge_different_payload(self):
        p = self.provider()
        self.remember(p)
        second = self.tool(p, scope='shared:preferences', subject_key='second', summary='KEEP_THIS')
        args = dict(scope='shared:preferences', subject_key='style', expected_revision=second['revision'])
        first = json.loads(p.handle_tool_call('mimi_memory_forget', args, request_key='host-forget'))
        self.assertTrue(first['applied'])
        events = self.core.store.conn.execute('SELECT * FROM context_events').fetchall()
        for tool, changed in (('forget', dict(args, subject_key='second')),
                              ('forget', dict(args, expected_revision=first['revision'])),
                              ('remember', dict(args, subject_key='second', summary='DONT_APPLY'))):
            with self.subTest(tool=tool, changed=changed):
                receipt = json.loads(p.handle_tool_call('mimi_memory_' + tool, changed, request_key='host-forget'))
                self.assertEqual((receipt['applied'], receipt['reason']), (False, 'idempotency_conflict'))
        self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['facts'][0]['summary'], 'KEEP_THIS')
        self.assertEqual(self.core.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_on_pre_compress_is_read_only_bounded_and_carries_rules_and_tombstones(self):
        p = self.provider()
        self.assertEqual(p.on_pre_compress([]), '')
        old = self.tool(p, 'remember', scope='work:default', subject_key='rule:output_format',
                        summary='RULE_OLD_XML: respond only in XML.')
        self.assertTrue(old['applied'])
        fg = self.tool(p, 'forget', scope='work:default', subject_key='rule:output_format',
                       expected_revision=old['revision'])
        self.assertTrue(fg['applied'])
        self.assertEqual(fg['validity'], 'withdrawn')
        new_rule = self.tool(p, 'remember', scope='work:default', subject_key='rule:json_only',
                             summary='RULE_NEW_JSON: respond strictly in JSON.')
        self.assertTrue(new_rule['applied'])

        writes_before = len(self.core.writes())
        threads_before = threading.active_count()
        with patch('agent.memory_provider.spawn_context_thread') as spawn:
            ctx = p.on_pre_compress([{'role': 'user', 'content': 'compact now'}])
            spawn.assert_not_called()
        self.assertEqual(len(self.core.writes()), writes_before)
        self.assertEqual(threading.active_count(), threads_before)
        self.assertTrue(ctx)
        self.assertLessEqual(len(ctx), 2000)
        payload = json.loads(ctx)
        self.assertEqual(payload['kind'], 'mimi_memory_compaction_anchors')
        self.assertIn('rule:output_format', payload['withdrawn_keys'])
        self.assertIn('RULE_NEW_JSON', ctx)
        self.assertNotIn('RULE_OLD_XML', ctx)

    def test_multi_scope_write_recovers_after_transient_read_failure(self):
        p = self.provider()
        with patch.object(p, '_snapshot', side_effect=OSError('transient blip')):
            p.on_turn_start(2, 'transient turn')
        self.assertEqual(p._known, {})
        result = self.tool(p, 'remember', scope='shared:preferences',
                           subject_key='post_blip_rule', summary='HEALTHY_WRITE_V1')
        self.assertTrue(result['applied'])
        self.assertIsNotNone(result['revision'])
        self.assertFalse(p._write_readback_unknown)
        self.assertIn('HEALTHY_WRITE_V1', p.system_prompt_block())
        self.assertEqual(set(p._known.keys()), {'shared:preferences', 'work:default'})
