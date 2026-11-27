"""SEAM-03 tests: persona_expression isolation, tombstone non-resurrection, and compaction anchors."""
import inspect
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core.server import CoreServer
from fake_core_port import PLUGIN, RealMemoryCase


SCOPE = 'work:default'
SHARED = 'shared:preferences'
NATIVE_REF = 'mimi-native-user:v1:turn_' + 'c' * 32 + '.1.1-5.' + 'd' * 64


class Seam03RealCoreTests(RealMemoryCase):
    def setUp(self):
        super().setUp()
        self.p = self.provider()

    def call(self, action, args, **host):
        return json.loads(self.p.handle_tool_call('mimi_memory_' + action, args, **host))

    def test_expression_strictly_separated_from_business_and_user_facts(self):
        import mimi_memory

        # Reject business_fact / user_fact / promotion attempts.
        for bad in (
            {'class': 'business_fact', 'situation_cue': 'deadline', 'style_pattern': 'concise'},
            {'category': 'user_fact', 'situation_cue': 'deadline', 'style_pattern': 'concise'},
            {'situation_cue': 'deadline', 'style_pattern': 'concise', 'promote_to_business_fact': True},
            {'situation_cue': 'deadline', 'style_pattern': 'concise', 'is_business_fact': True},
        ):
            res = mimi_memory.record_expression_observation(SCOPE, bad, provider=self.p)
            self.assertFalse(res['recorded'])
            self.assertIn(res['reason'], ('forbidden_expression_class', 'business_fact_promotion_forbidden'))

        # Remember tool cannot create persona_expression:* rows directly.
        denied = self.call('remember', {
            'scope': SCOPE,
            'subject_key': 'persona_expression:leak',
            'summary': 'Should not be stored as business fact',
        })
        self.assertFalse(denied['applied'])
        self.assertEqual(denied['reason'], 'expression_requires_observation_facade')

        # Record a real business fact and a persona_expression observation in the same scope.
        fact = self.call('remember', {
            'scope': SCOPE,
            'subject_key': 'release_date',
            'summary': 'Release target is Friday.',
        })
        self.assertTrue(fact['applied'])

        obs = mimi_memory.record_expression_observation(SCOPE, {
            'cue_id': 'warm-encouraging',
            'situation_cue': 'user feels stressed about deadline',
            'style_pattern': 'acknowledge effort briefly then give clear next step',
            'source_scope': SCOPE,
            'tone_tags': ['calm', 'supportive', 'deadline'],
            'timestamp': '2026-11-25T10:00:00+00:00',
        }, provider=self.p)
        self.assertTrue(obs['recorded'])
        self.assertTrue(obs['applied'])
        self.assertEqual(obs['class'], 'persona_expression')

        # Expression entry MUST NOT appear in factual system prompt or recall tool output.
        prompt = self.p.system_prompt_block()
        self.assertIn('Release target is Friday.', prompt)
        self.assertNotIn('warm-encouraging', prompt)
        self.assertNotIn('acknowledge effort briefly', prompt)

        recalled = self.call('recall', {'scope': SCOPE})
        self.assertEqual([r['subject_key'] for r in recalled['facts']], ['release_date'])

        # query_expressions returns ONLY persona_expression entries with required fields.
        found = mimi_memory.query_expressions(SCOPE, situation='stressed deadline', limit=8, provider=self.p)
        self.assertEqual(len(found), 1)
        item = found[0]
        self.assertEqual(item['class'], 'persona_expression')
        self.assertEqual(item['cue_id'], 'warm-encouraging')
        self.assertEqual(item['source_scope'], SCOPE)
        self.assertEqual(item['tone_tags'], ['calm', 'supportive', 'deadline'])
        self.assertEqual(item['timestamp'], '2026-11-25T10:00:00+00:00')
        self.assertFalse(item['withdrawn'])

        # Signature compatibility with mimi_tavern MimiMemoryPortAdapter.
        sig = inspect.signature(self.p.query_expressions)
        positional = [
            p for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        self.assertIn('situation', sig.parameters)
        self.assertLessEqual(len(positional), 1)

    def test_merge_and_withdraw_non_resurrection_across_turns_sessions_and_compaction(self):
        import mimi_memory

        first = self.p.record_expression_observation(SCOPE, {
            'cue_id': 'concise-bullets',
            'situation_cue': 'comparing technical options',
            'style_pattern': 'use compact bullet points with tradeoffs',
            'tone_tags': ['technical', 'concise'],
            'last_used_turn': 2,
        })
        self.assertTrue(first['applied'])
        self.assertFalse(first['merged'])

        merged = self.p.record_expression_observation(SCOPE, {
            'cue_id': 'concise-bullets',
            'situation_cue': 'comparing technical options',
            'style_pattern': 'use compact bullet points with tradeoffs',
            'tone_tags': ['structured'],
            'last_used_turn': 5,
        })
        self.assertTrue(merged['applied'])
        self.assertTrue(merged['merged'])
        self.assertEqual(merged['version'], 2)

        listed = self.p.query_expressions(SCOPE, situation='technical', limit=8)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['tone_tags'], ['technical', 'concise', 'structured'])
        self.assertGreater(listed[0]['weight'], 1.0)

        # Withdraw via Core forget (tombstone) and verify non-resurrection across sessions/turns/compaction.
        forgotten = self.call('forget', {
            'scope': SCOPE,
            'subject_key': 'persona_expression:concise-bullets',
            'expected_revision': merged['revision'],
        })
        self.assertTrue(forgotten['applied'])

        # Same session, new turn, and brand-new session all see empty expression list & reject re-record.
        self.p.on_turn_start(6, 'comparing technical options')
        self.assertEqual(self.p.query_expressions(SCOPE, situation='technical'), [])

        fresh = self.provider(session='s-after-withdraw')
        self.assertEqual(fresh.query_expressions(SCOPE, situation='technical'), [])
        resurrect = fresh.record_expression_observation(SCOPE, {
            'cue_id': 'concise-bullets',
            'situation_cue': 'comparing technical options',
            'style_pattern': 'use compact bullet points with tradeoffs',
        })
        self.assertFalse(resurrect['recorded'])
        self.assertFalse(resurrect['applied'])
        self.assertEqual(resurrect['reason'], 'withdrawn')

        anchors = mimi_memory.get_compaction_anchors(SCOPE, provider=fresh)
        self.assertIn('persona_expression:concise-bullets', anchors['withdrawn_keys'])

    def test_compaction_anchors_preserve_persona_task_verbatim_and_respect_tombstones(self):
        import mimi_memory

        # Populate persona identity, active task, and verbatim source-backed rows in Core.
        r1 = self.core.store.command('upsert_context', {
            'subject_key': 'persona:identity',
            'domain': 'persona_identity',
            'summary': 'Mimi: calm, direct, loyal partner.',
        }, owner_ref='owner-1', scope=SCOPE)
        self.assertTrue(r1['applied'])

        r2 = self.core.store.command('upsert_context', {
            'subject_key': 'task:launch-checklist',
            'domain': 'task_commitment',
            'summary': 'Verify Wave 1 SEAM-03 contracts before merge.',
            'importance': 'high',
        }, owner_ref='owner-1', scope=SCOPE)
        self.assertTrue(r2['applied'])

        r3 = self.core.store.command('upsert_context', {
            'subject_key': 'verbatim:user-rule',
            'domain': 'verbatim_excerpt',
            'summary': 'Keep original quote intact during compaction.',
            'source_ref': NATIVE_REF,
        }, owner_ref='owner-1', scope=SCOPE)
        self.assertTrue(r3['applied'])

        # Also add a withdrawn task that must never be resurrected across compaction.
        r4 = self.core.store.command('upsert_context', {
            'subject_key': 'task:obsolete',
            'domain': 'task',
            'summary': 'Old deleted task.',
        }, owner_ref='owner-1', scope=SCOPE)
        self.assertTrue(r4['applied'])
        w4 = self.core.store.command('withdraw_context', {
            'subject_key': 'task:obsolete',
            'expected_version': 1,
        }, owner_ref='owner-1', scope=SCOPE)
        self.assertTrue(w4['applied'])

        # Read-only pre-compress returns '' on empty scopes and bounded anchors + tombstones when non-empty.
        writes_before = len(self.core.writes())
        pre = self.p.on_pre_compress([])
        self.assertEqual(len(self.core.writes()), writes_before)
        pre_data = json.loads(pre)
        self.assertEqual(pre_data['kind'], 'mimi_memory_compaction_anchors')
        self.assertIn('task:obsolete', pre_data['withdrawn_keys'])
        self.assertIn('task:launch-checklist', [a['subject_key'] for a in pre_data['active_anchors']])
        self.assertNotIn('Old deleted task.', pre)

        # Cross-session compaction anchor retrieval.
        fresh = self.provider(session='after-compaction')
        anchors = mimi_memory.get_compaction_anchors(SCOPE, provider=fresh)
        self.assertEqual(anchors['persona_anchor'], 'Mimi: calm, direct, loyal partner.')
        self.assertEqual([a['subject_key'] for a in anchors['active_task_anchor']], ['task:launch-checklist'])
        self.assertEqual([a['subject_key'] for a in anchors['verbatim_anchors']], ['verbatim:user-rule'])
        self.assertEqual(anchors['verbatim_anchors'][0]['source_ref'], NATIVE_REF)
        self.assertIn('task:obsolete', anchors['withdrawn_keys'])

        # Denied scope fails closed.
        denied = fresh.get_compaction_anchors('work:foreign')
        self.assertEqual(denied['status'], 'scope_denied')
        self.assertEqual(denied['persona_anchor'], '')
        self.assertEqual(denied['active_task_anchor'], [])
        self.assertEqual(denied['verbatim_anchors'], [])

    def test_oversized_expression_entry_compacts_safely_within_core_limit(self):
        obs = self.p.record_expression_observation(SCOPE, {
            'cue_id': 'long-cue',
            'situation_cue': 'when summarizing ' + ('long context ' * 25),
            'style_pattern': 'respond with ' + ('detailed reasoning ' * 25),
            'tone_tags': [f'tag-{i}' for i in range(25)],
        })
        self.assertTrue(obs['recorded'])
        self.assertTrue(obs['applied'])
        listed = self.p.query_expressions(SCOPE, situation='summarizing')
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['cue_id'], 'long-cue')

    def test_ordinary_remembered_rules_included_in_compaction_anchors(self):
        import mimi_memory

        old = self.call('remember', {
            'scope': SCOPE,
            'subject_key': 'rule:output_format',
            'summary': 'RULE_OLD_XML: always reply in XML.',
        })
        self.assertTrue(old['applied'])
        fg = self.call('forget', {
            'scope': SCOPE,
            'subject_key': 'rule:output_format',
            'expected_revision': old['revision'],
        })
        self.assertTrue(fg['applied'])
        new_rule = self.call('remember', {
            'scope': SCOPE,
            'subject_key': 'rule:json_only',
            'summary': 'RULE_NEW_JSON: always reply in JSON.',
        })
        self.assertTrue(new_rule['applied'])

        anchors = mimi_memory.get_compaction_anchors(SCOPE, provider=self.p)
        active_keys = [a['subject_key'] for a in anchors['active_task_anchor']]
        self.assertIn('rule:json_only', active_keys)
        self.assertNotIn('rule:output_format', active_keys)
        self.assertIn('rule:output_format', anchors['withdrawn_keys'])

    def test_query_expressions_report_and_strict_separate_empty_unavailable_and_denied(self):
        import mimi_memory

        empty = mimi_memory.query_expressions_report(SCOPE, situation='anything', provider=self.p)
        self.assertEqual(empty['status'], 'empty')
        self.assertTrue(empty['ok'])
        self.assertEqual(empty['expressions'], [])
        self.assertIsNone(empty['reason'])
        self.assertEqual(mimi_memory.query_expressions(SCOPE, situation='anything', strict=True, provider=self.p), [])

        denied = mimi_memory.query_expressions_report('work:foreign', situation='anything', provider=self.p)
        self.assertEqual(denied['status'], 'scope_denied')
        self.assertFalse(denied['ok'])
        self.assertEqual(denied['reason'], 'scope_denied')
        self.assertEqual(mimi_memory.query_expressions('work:foreign', situation='anything', provider=self.p), [])
        with self.assertRaises(PermissionError):
            mimi_memory.query_expressions('work:foreign', situation='anything', strict=True, provider=self.p)

        with patch.object(self.p, '_snapshot', side_effect=OSError('core socket down')):
            failed = mimi_memory.query_expressions_report(SCOPE, situation='anything', provider=self.p)
            self.assertEqual(failed['status'], 'unavailable')
            self.assertFalse(failed['ok'])
            self.assertEqual(failed['reason'], 'unavailable')
            self.assertEqual(mimi_memory.query_expressions(SCOPE, situation='anything', provider=self.p), [])
            with self.assertRaises(RuntimeError):
                mimi_memory.query_expressions(SCOPE, situation='anything', strict=True, provider=self.p)

        with patch('mimi_memory._default_provider', return_value=None):
            unready = mimi_memory.query_expressions_report(SCOPE, situation='anything')
            self.assertEqual(unready['status'], 'unavailable')
            self.assertFalse(unready['ok'])
            with self.assertRaises(RuntimeError):
                mimi_memory.query_expressions(SCOPE, situation='anything', strict=True)


class Seam03SocketTransportTests(unittest.TestCase):
    def test_module_facade_and_replay_over_real_core_socket(self):
        import mimi_memory

        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            root = Path(tmp)
            home = root / 'home'
            home.mkdir()
            binding = {
                'owner_ref': 'synthetic-owner',
                'owner_user_id': 'synthetic-user',
                'profile': 'default',
                'home': str(home),
                'read_scopes': [SHARED],
                'write_scopes': [SHARED],
            }
            config = {
                'socket_path': str(root / 'host'),
                'selectors': {SHARED: {'selector': 'opaque', 'read': True, 'write': True}},
            }
            (home / 'mimi_memory.json').write_text(json.dumps(binding))
            (home / 'mimi_memory_transport.json').write_text(json.dumps(config))
            grants = {'opaque': {'owner_ref': 'synthetic-owner', 'scope': SHARED, 'read': True, 'write': True}}
            server = CoreServer(root / 'db', root / 'blobs', root / 'public',
                                host_socket_path=root / 'host', service_scopes={}, memory_bindings=grants)
            server.start()
            self.addCleanup(server.stop)

            with patch.dict(os.environ, {'HOME': str(home), 'HERMES_HOME': str(home),
                                         'HERMES_ENABLE_PROJECT_PLUGINS': '0'}):
                res = mimi_memory.record_expression_observation(SHARED, {
                    'cue_id': 'socket-cue',
                    'situation_cue': 'greeting user',
                    'style_pattern': 'warm concise greeting',
                    'tone_tags': ['warm'],
                    'request_key': 'seam03-req-1',
                })
                self.assertTrue(res['recorded'])
                self.assertTrue(res['applied'])

                # Exact replay over Core socket succeeds idempotently.
                replay = mimi_memory.record_expression_observation(SHARED, {
                    'cue_id': 'socket-cue',
                    'situation_cue': 'greeting user',
                    'style_pattern': 'warm concise greeting',
                    'tone_tags': ['warm'],
                    'request_key': 'seam03-req-1',
                })
                self.assertTrue(replay['recorded'])
                self.assertFalse(replay['applied'])
                self.assertEqual(replay['reason'], 'already_recorded')

                items = mimi_memory.query_expressions(SHARED, situation='greeting')
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]['cue_id'], 'socket-cue')
