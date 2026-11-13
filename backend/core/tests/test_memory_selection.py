"""Task selection against production Core/guard/provider, with the pinned ABC.

No socket or model is replaced: BoundPort is an in-process service boundary.
The host clock is controlled to exercise expiry without advancing revisions.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core.store import Store
from assisthub_core.memory_service import MemoryService, bind_host_memory
from core.tests.test_ui26_mimi_memory import MimiMemoryProvider


class ScopedPort:
    def __init__(self, service, scope):
        self.service, self.scope = service, scope

    def get_memory_snapshot(self):
        return self.service.call('get_memory_snapshot', {}, self.scope)

    def replay_status(self, idempotency_key, payload_digest):
        return self.service.call('replay_status', dict(idempotency_key=idempotency_key,
            payload_digest=payload_digest), self.scope)

    def upsert_context(self, **args):
        return self.service.call('upsert_context', args, self.scope)

    def withdraw_context(self, **args):
        return self.service.call('withdraw_context', args, self.scope)


class MemorySelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='memory-selection-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(self.store.close)
        self.guard = bind_host_memory(self.store, provision=True)
        self.now = datetime(2026, 11, 10, tzinfo=timezone.utc)
        self.scopes = ['shared:preferences', 'work:default']
        grants = {scope: dict(owner_ref='owner', scope=scope, read=True, write=True)
                  for scope in self.scopes}
        self.service = MemoryService(self.store, grants, lambda: self.now,
                                     recovery_guard=self.guard)

    def provider(self, session='A', home_name='home', scopes=None):
        home = self.root/home_name
        home.mkdir(exist_ok=True)
        scopes = scopes or self.scopes
        (home/'mimi_memory.json').write_text(json.dumps(dict(owner_ref='owner',
            owner_user_id='user', profile='default', home=str(home),
            read_scopes=scopes, write_scopes=scopes)))
        with patch.dict(os.environ, HERMES_HOME=str(home)):
            provider = MimiMemoryProvider(lambda binding, scope: ScopedPort(self.service, scope))
            provider.initialize(session, hermes_home=str(home), user_id='user')
        self.assertEqual(provider.unavailable_reason(), '')
        return provider

    def put(self, subject, summary, scope='shared:preferences', **fields):
        receipt = self.service.call('upsert_context', dict(subject_key=subject, summary=summary,
            expected_version=0, source='test:confirmed', source_ref='evidence:'+subject,
            **fields), scope)
        self.assertTrue(receipt['applied'])
        return receipt['context']

    def facts(self, provider):
        prompt = provider.system_prompt_block()
        self.assertLessEqual(len(prompt), 2000)
        return [json.loads(line) for line in prompt.splitlines()[2:]]

    def report(self, provider):
        self.assertTrue(callable(getattr(provider, 'selection_report', None)),
                        'selection needs a current, content-free audit report')
        return provider.selection_report()

    def crowd(self):
        for n in range(8):
            self.put('a%02d' % n, '无关的日常饮食偏好。' * 40, importance='high')

    def test_chinese_task_fact_in_later_scope_survives_crowded_budget(self):
        self.crowd()
        self.put('z-fieldwork', '社会学田野访谈需要记录受访者自身的分类与理解。',
                 scope='work:default', importance='low')
        provider = self.provider()
        provider.on_turn_start(1, '请帮我准备社会学田野访谈提纲。')
        facts = self.facts(provider)
        self.assertEqual(facts[0]['subject_key'], 'z-fieldwork')
        self.assertEqual(facts[0]['source_ref'], 'evidence:z-fieldwork')
        self.assertEqual(facts[0]['version'], 1)
        report = self.report(provider)
        self.assertTrue(report['partial'])
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['selected'][0]['subject_key'], 'z-fieldwork')
        self.assertEqual({r['reason'] for r in report['omitted']}, {'budget'})
        self.assertNotIn('summary', report['omitted'][0])
        self.assertEqual(len(report['selected']) + len(report['omitted']), 9)
        self.assertEqual(report['used_characters'], len(provider.system_prompt_block()))
        header = json.loads(provider.system_prompt_block().splitlines()[1])
        self.assertTrue(header['selection']['partial'])
        self.assertEqual(set(header['revision']), set(self.scopes))

    def test_entity_and_path_match_beat_unrelated_important_rows(self):
        self.put('a-other', 'General notes about other systems.', importance='high')
        self.put('z-code', 'Edit backend/core/context.py for the MGRS receipt.', importance='low')
        provider = self.provider()
        provider.on_turn_start(1, 'Review MGRS backend/core/context.py')
        self.assertEqual(self.facts(provider)[0]['subject_key'], 'z-code')

    def test_importance_and_stable_identity_ignore_lifecycle_and_scope_order(self):
        self.put('b', 'Neutral first fact.', importance='high', lifecycle='temporary')
        self.put('a', 'Neutral second fact.', scope='work:default', importance='high', lifecycle='active')
        self.put('z', 'Neutral stable fact.', importance='low', lifecycle='stable')
        left = self.provider()
        right = self.provider('B', 'other', scopes=list(reversed(self.scopes)))
        self.assertEqual([r['subject_key'] for r in self.facts(left)], ['b', 'a', 'z'])
        self.assertEqual(self.facts(left), self.facts(right))

    def test_sessions_and_homes_do_not_share_current_query(self):
        self.put('a-cat', '猫咪需要固定喂食。')
        self.put('z-interview', '访谈需要事先准备提纲。')
        left = self.provider('same-id')
        right = self.provider('same-id', 'other')
        same_home = self.provider('another-session')
        left.on_turn_start(1, '准备访谈提纲')
        right.on_turn_start(1, '猫咪喂食')
        same_home.on_turn_start(1, '猫咪喂食')
        self.assertEqual(self.facts(left)[0]['subject_key'], 'z-interview')
        self.assertEqual(self.facts(right)[0]['subject_key'], 'a-cat')
        self.assertEqual(self.facts(same_home)[0]['subject_key'], 'a-cat')
        left.queue_prefetch('猫咪喂食', session_id='other-session')
        self.assertEqual(left.prefetch('猫咪喂食', session_id='other-session'), '')
        self.assertEqual(self.facts(left)[0]['subject_key'], 'z-interview')

    def test_switch_reset_and_rewind_clear_prior_query(self):
        self.put('a-cat', '猫咪需要固定喂食。')
        self.put('z-interview', '访谈需要事先准备提纲。')
        provider = self.provider()
        for kwargs in ({}, {'reset': True}, {'rewound': True}):
            with self.subTest(kwargs=kwargs):
                provider.on_turn_start(1, '准备访谈提纲')
                self.assertEqual(self.facts(provider)[0]['subject_key'], 'z-interview')
                provider.on_session_switch('B', **kwargs)
                self.assertEqual(self.facts(provider)[0]['subject_key'], 'a-cat')

    def test_same_revision_expiry_rechecks_prompt_and_report(self):
        self.put('expiring', 'EXPIRING_SENTINEL',
                 valid_until=(self.now + timedelta(seconds=1)).isoformat())
        provider = self.provider()
        self.assertIn('EXPIRING_SENTINEL', provider.system_prompt_block())
        before = self.report(provider)['revision']
        self.now += timedelta(seconds=2)
        self.assertNotIn('EXPIRING_SENTINEL', provider.system_prompt_block())
        report = self.report(provider)
        self.assertEqual(report['revision'], before)
        self.assertEqual(report['selected'], [])
        self.assertEqual(report['omitted'], [])  # Core, not the selector, filtered expiry.

    def test_same_turn_withdrawal_clears_report_and_never_enters_prefetch(self):
        item = self.put('secret', 'WITHDRAW_SENTINEL')
        provider = self.provider()
        provider.on_turn_start(1, 'WITHDRAW_SENTINEL')
        self.assertIn('WITHDRAW_SENTINEL', provider.system_prompt_block())
        self.assertEqual(provider.prefetch('WITHDRAW_SENTINEL', session_id='A'), '')
        receipt = self.service.call('withdraw_context', dict(subject_key='secret',
            expected_version=item['version']), 'shared:preferences')
        self.assertTrue(receipt['applied'])
        self.assertNotIn('WITHDRAW_SENTINEL', provider.system_prompt_block())
        report = self.report(provider)
        self.assertEqual(report['selected'], [])
        self.assertEqual(report['omitted'], [])
        self.assertNotIn('evidence:secret', json.dumps(report))

    def test_unavailable_scope_clears_selection_report(self):
        self.put('secret', 'READ_SENTINEL')
        provider = self.provider()
        self.assertTrue(self.report(provider)['selected'])
        original = self.service.call
        def offline(operation, args, selector):
            if operation == 'get_memory_snapshot' and selector == 'work:default':
                raise OSError('offline')
            return original(operation, args, selector)
        with patch.object(self.service, 'call', side_effect=offline):
            self.assertEqual(provider.system_prompt_block(), '')
            report = self.report(provider)
            self.assertEqual(report['status'], 'unavailable')
            self.assertEqual(report['selected'], [])
            self.assertEqual(report['omitted'], [])
        self.assertIn('READ_SENTINEL', provider.system_prompt_block())

    def test_omitted_fact_remains_available_to_a_later_task_without_writes(self):
        self.crowd()
        self.put('z-interview', '访谈需要提纲。' * 40, importance='low')
        provider = self.provider()
        first = self.report(provider)
        self.assertIn('z-interview', [r['subject_key'] for r in first['omitted']])
        revision = first['revision']
        provider.on_turn_start(1, '请准备访谈提纲')
        self.assertEqual(self.facts(provider)[0]['subject_key'], 'z-interview')
        self.assertEqual(self.report(provider)['revision'], revision)
        self.assertEqual(len(self.service.call('get_memory_snapshot', {}, self.scopes[0])['facts']), 9)

    def test_unknown_postwrite_report_stays_quarantined_until_explicit_recall(self):
        provider = self.provider()
        original = self.service.call
        reads = 0
        def readback_failure(operation, args, selector):
            nonlocal reads
            if operation == 'get_memory_snapshot':
                reads += 1
                if reads == 2:
                    raise OSError('write acknowledged but readback failed')
            return original(operation, args, selector)
        with patch.object(self.service, 'call', side_effect=readback_failure):
            receipt = json.loads(provider.handle_tool_call('mimi_memory_remember',
                dict(scope=self.scopes[0], subject_key='pending', summary='COMMITTED_SENTINEL')))
        self.assertTrue(receipt['applied'])
        self.assertIsNone(receipt['revision'])
        report = self.report(provider)
        self.assertEqual(report['status'], 'unavailable')
        self.assertEqual(report['reason'], 'write_readback_unknown')
        self.assertEqual(report['selected'], [])
        self.assertEqual(provider.system_prompt_block(), '')
        provider.handle_tool_call('mimi_memory_recall', dict(scope=self.scopes[0]))
        self.assertEqual(self.report(provider)['selected'][0]['subject_key'], 'pending')

    def test_malformed_ranking_metadata_cannot_release_partial_read_set(self):
        self.put('secret', 'INVALID_METADATA_SENTINEL')
        provider = self.provider()
        original = self.service.call
        for invalid in ({'importance': 'certain'}, {'source_ref': {'text': 'foreign'}}):
            with self.subTest(invalid=invalid):
                def malformed(operation, args, selector):
                    result = original(operation, args, selector)
                    if operation == 'get_memory_snapshot' and result['facts']:
                        result['facts'][0].update(invalid)
                    return result
                with patch.object(self.service, 'call', side_effect=malformed):
                    self.assertEqual(provider.system_prompt_block(), '')
                    self.assertEqual(self.report(provider)['selected'], [])


if __name__ == '__main__':
    unittest.main()
