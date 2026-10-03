import json
import threading
from unittest.mock import Mock, patch

from fake_core_port import FakeBoundPort, MemoryCase


class ProviderTests(MemoryCase):
    def test_correction_returns_revision_without_mutating_prompt(self):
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
        self.assertEqual(p.system_prompt_block(), prompt)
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

    def test_unwired_missing_and_malformed_binding_fail_closed(self):
        cls = self.provider_class()
        p = cls()
        self.assertFalse(p.is_available())
        self.assertIn('core_context_v17_not_wired', p.unavailable_reason())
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
        self.assertEqual(replay['context']['version'], first['context']['version'])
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
        self.assertEqual(two['context']['version'], one['context']['version'])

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

    def test_core_errors_are_json_unavailable_and_leave_prompt_static(self):
        p = self.provider()
        prompt = p.system_prompt_block()
        with patch.object(FakeBoundPort, 'get_context', side_effect=OSError('offline')):
            self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['reason'], 'unavailable')
        self.assertEqual(p.system_prompt_block(), prompt)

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

    def test_subject_version_detects_changes_hidden_by_scope_maximum(self):
        p = self.provider()
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='High v1')
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='High v2',
                         expected_revision=high['revision'])
        high = self.tool(p, scope='shared:preferences', subject_key='high', summary='High v3',
                         expected_revision=high['revision'])
        self.remember(p, summary='Low v1')
        stale = self.provider(session='stale')
        other = self.provider(session='other')
        new = self.remember(other, summary='Low v2', expected_revision=high['revision'])
        self.assertEqual(new['revision'], high['revision'])
        count = len(self.core.writes())
        refused = self.remember(stale, summary='Low stale', expected_revision=high['revision'])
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
