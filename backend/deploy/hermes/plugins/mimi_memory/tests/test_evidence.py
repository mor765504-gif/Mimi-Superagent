"""Provider contracts for host-attested source excerpts and legacy replay."""
import json
from unittest.mock import Mock

from fake_core_port import RealMemoryCase


SCOPE = 'work:default'
REF = 'mimi-native-user:v1:turn_' + 'a' * 32 + '.1.7-12.' + 'a' * 64
SECOND_REF = 'mimi-native-user:v1:turn_' + 'b' * 32 + '.2.0-12.' + 'b' * 64
STATEMENT = 'Deliver on Friday.'
EXCERPT = 'Please Deliver on Friday. Thanks.'


class EvidenceTests(RealMemoryCase):
    def setUp(self):
        super().setUp()
        self.p = self.provider()
        self.args = dict(scope=SCOPE, subject_key='delivery', summary=STATEMENT)
        self.evidence = Mock()
        self.evidence.capture.return_value = REF
        self.evidence.resolve.return_value = dict(role='user', verification='excerpt_matched',
                                                  excerpt=EXCERPT, matched_quote=STATEMENT)

    def call(self, action, args, **host):
        return json.loads(self.p.handle_tool_call('mimi_memory_' + action, args, **host))

    def read(self):
        return self.call('recall', dict(scope=SCOPE, evidence_subject='delivery'), memory_evidence=self.evidence)

    def test_only_explicit_source_read_discloses_verified_excerpt(self):
        result = self.call('remember', self.args, memory_evidence=self.evidence)
        self.assertEqual(result['context']['source_ref'], REF)
        self.assertNotIn(EXCERPT, self.p.system_prompt_block())
        self.assertNotIn(EXCERPT, json.dumps(self.call('recall', dict(scope=SCOPE))))
        proof = self.read()
        self.assertEqual(proof['evidence'], dict(status='available', excerpt=EXCERPT, matched_quote=STATEMENT,
                                               verification='excerpt_matched', role='user'))
        self.assertEqual((proof['subject_key'], proof['version']), ('delivery', 1))

    def test_forged_or_unavailable_source_is_never_used_for_evidence(self):
        result = self.call('remember', dict(self.args, source_ref=REF, memory_evidence={'capture':REF}))
        self.assertIsNone(result['context']['source_ref'])
        self.assertEqual(self.read()['evidence'], dict(status='unavailable'))
        self.assertTrue(self.call('remember', dict(self.args, summary='Updated.', expected_revision=result['revision']),
                                  memory_evidence=self.evidence)['applied'])
        for invalid in (None, {'excerpt':EXCERPT, 'role':'assistant', 'verification':'excerpt_matched'},
                        {'excerpt':EXCERPT, 'role':'user', 'verification':'unverified'}):
            self.evidence.resolve.return_value = invalid
            self.assertEqual(self.read()['evidence'], dict(status='unavailable'))

    def test_correction_withdrawal_and_same_key_with_different_evidence(self):
        created = self.call('remember', self.args, memory_evidence=self.evidence, request_key='one')
        self.assertTrue(created['applied'])
        self.p = self.provider()
        first_replay = self.call('remember', self.args, memory_evidence=self.evidence, request_key='one')
        self.assertEqual(first_replay['reason'], 'already_recorded')
        self.evidence.capture.return_value = SECOND_REF
        self.assertEqual(self.call('remember', self.args, memory_evidence=self.evidence,
                                   request_key='one')['reason'], 'idempotency_conflict')
        self.p = self.provider()
        self.assertEqual(self.call('remember', self.args, memory_evidence=self.evidence,
                                   request_key='one')['reason'], 'idempotency_conflict')
        corrected = self.call('remember', dict(self.args, summary='Deliver on Sunday.',
                                                expected_revision=created['revision']), memory_evidence=self.evidence)
        self.assertEqual(corrected['context']['source_ref'], SECOND_REF)
        def withdraw_while_reading(**kwargs):
            self.call('forget', dict(scope=SCOPE, subject_key='delivery', expected_revision=corrected['revision']))
            return dict(role='user', verification='excerpt_matched', excerpt='The new plan: Deliver on Sunday.',
                        matched_quote='Deliver on Sunday.')
        self.evidence.resolve.side_effect = withdraw_while_reading
        self.assertEqual(self.read()['evidence'], dict(status='unavailable'))
        self.assertNotIn(EXCERPT, json.dumps(self.read()))
        self.assertEqual(self.call('recall', dict(scope=SCOPE))['facts'], [])

    def test_malformed_host_reference_cannot_be_promoted_as_native_evidence(self):
        self.evidence.capture.return_value = 'mimi-native-user:v1:fiction'
        result = self.call('remember', self.args, memory_evidence=self.evidence)
        self.assertIsNone(result['context']['source_ref'])
        self.assertEqual(self.read()['evidence'], dict(status='unavailable'))

    def test_scope_and_author_gates_protect_raw_excerpts(self):
        self.call('remember', self.args, memory_evidence=self.evidence)
        denied = self.call('recall', dict(scope='work:foreign', evidence_subject='delivery'),
                           memory_evidence=self.evidence)
        self.assertEqual(denied['reason'], 'scope_denied')
        self.p.on_turn_start(2, 'whose preference?', author_id='another-person')
        self.assertEqual(self.read()['evidence'], dict(status='unavailable'))
        self.assertEqual(self.call('remember', self.args, memory_evidence=self.evidence)['reason'], 'author_mismatch')

    def test_source_without_support_for_revised_summary_clears_old_provenance(self):
        first = self.call('remember', self.args, memory_evidence=self.evidence)
        corrected = self.call('remember', dict(self.args, summary='New summary',
                                                expected_revision=first['revision']))
        self.assertIsNone(corrected['context']['source_ref'])
        self.assertEqual(self.read()['evidence'], dict(status='unavailable'))

    def test_paraphrase_keeps_its_literal_quote_separate_from_the_factual_summary(self):
        summary = 'A Friday delivery was requested.'
        def capture(*, owner_ref, scope, profile, summary, source_quote=None):
            return REF if source_quote == STATEMENT and summary != source_quote else None
        self.evidence.capture.side_effect = capture
        created = self.call('remember', dict(self.args, summary=summary, source_quote=STATEMENT),
                            memory_evidence=self.evidence)
        self.assertEqual(created['context']['source_ref'], REF)
        self.assertNotIn(STATEMENT, json.dumps(created))
        self.assertNotIn(STATEMENT, self.p.system_prompt_block())
        evidence = self.read()['evidence']
        self.assertEqual(evidence['matched_quote'], STATEMENT)
        self.assertEqual(evidence['verification'], 'excerpt_matched')
        self.evidence.resolve.return_value['matched_quote'] = 'Invented quote'
        self.assertEqual(self.read()['evidence'], dict(status='unavailable'))

    def test_explicit_quote_argument_is_bounded_and_unsupported_quote_remains_unanchored(self):
        for invalid in ('', '   ', False, 'x' * 501):
            result = self.call('remember', dict(self.args, source_quote=invalid), memory_evidence=self.evidence)
            self.assertEqual(result['reason'], 'invalid_args')
        self.evidence.capture.return_value = None
        result = self.call('remember', dict(self.args, source_quote='Never said this'), memory_evidence=self.evidence)
        self.assertTrue(result['applied'])
        self.assertIsNone(result['context']['source_ref'])

    def test_legacy_null_evidence_still_replays_on_both_sides_of_restart(self):
        first = self.call('remember', self.args, request_key='old')
        self.assertTrue(first['applied'])
        for _ in range(2):
            self.assertEqual(self.call('remember', self.args, request_key='old')['reason'], 'already_recorded')
            self.p = self.provider()

    def test_native_locator_hint_frees_prompt_budget_without_changing_full_recall(self):
        subjects = [f'item-{n:02}' for n in range(14)]
        for subject in subjects:
            self.assertTrue(self.call('remember', dict(self.args, subject_key=subject),
                                      memory_evidence=self.evidence)['applied'])
        prompt = self.p.system_prompt_block()
        self.assertNotIn(REF, prompt)
        records = [json.loads(line) for line in prompt.splitlines()[2:]]
        self.assertTrue(records)
        self.assertTrue(all(row.get('evidence_hint') == 'recall' for row in records))
        report = self.p.selection_report()
        self.assertTrue(report['omitted'])
        self.assertTrue(all(row['source_ref'] == REF for row in report['selected'] + report['omitted']))
        recalled = self.call('recall', {'scope': SCOPE})
        self.assertEqual(len(recalled['facts']), len(subjects))
        self.assertTrue(all(row['source_ref'] == REF for row in recalled['facts']))

        legacy = 'legacy:' + 'x' * (len(REF) - len('legacy:'))
        for row in recalled['facts']:
            result = self.core.store.command('upsert_context', dict(subject_key=row['subject_key'],
                summary=row['summary'], expected_version=row['version'], source=row['source'], source_ref=legacy),
                owner_ref='owner-1', scope=SCOPE)
            self.assertTrue(result['applied'])
        legacy_prompt = self.p.system_prompt_block()
        legacy_records = [json.loads(line) for line in legacy_prompt.splitlines()[2:]]
        self.assertTrue(legacy_records)
        self.assertTrue(all(row['source_ref'] == legacy and 'evidence_hint' not in row for row in legacy_records))
        self.assertLess(len(legacy_records), len(records))
        self.assertLessEqual(max(len(prompt), len(legacy_prompt)), 2000)
