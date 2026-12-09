"""Offline diagnostics and exact-source checks; no provider calls."""
import copy
import unittest

from assisthub_core.learning.contracts import LearningError
from adapters.secretary_school import notes


class NoteBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.source = dict(text='Alpha\n  beta — exact text.', source_ref='fixture:book',
                           locator={'format': 'pdf', 'page_index': 0, 'part': 0, 'text_hash': 'fixture'})
        self.note = dict.fromkeys(notes.BOOK_NOTE_SCHEMA['properties'])
        self.note.update(source_ref=self.source['source_ref'], locator=notes.strict_locator(self.source['locator']),
                         supporting_excerpt='Alpha\n  beta', disagreements=[], unknowns=[])

    def failure(self, note):
        with self.assertRaises(LearningError) as error:
            notes.check_note(note, self.source)
        return notes.note_failure_codes(error.exception, note, self.source)

    def test_exact_substring_stays_required_without_whitespace_or_unicode_repair(self):
        self.assertEqual(notes.check_note(self.note, self.source)['supporting_excerpt'], 'Alpha\n  beta')
        for quote in ('Alpha beta', 'Alpha\n beta', 'Ａlpha\n  beta', 'exact text...', '', None):
            with self.subTest(quote=quote):
                bad = dict(self.note, supporting_excerpt=quote)
                self.assertEqual(self.failure(bad),
                                 ['note_evidence_invalid', 'note_validation:excerpt_not_in_unit',
                                  'note_field:supporting_excerpt'])
        self.assertEqual(self.note['locator'], notes.strict_locator(self.source['locator']))

    def test_source_and_locator_failures_are_distinguished_without_rebinding(self):
        for field in ('source_ref', 'locator'):
            with self.subTest(field=field):
                bad = copy.deepcopy(self.note)
                if field == 'source_ref':
                    bad[field] = 'PRIVATE-FOREIGN-SOURCE'
                else:
                    bad[field]['text_hash'] = 'PRIVATE-WRONG-HASH'
                codes = self.failure(bad)
                self.assertEqual(codes, ['note_evidence_invalid', 'note_validation:source_locator_mismatch',
                                         'note_field:' + field])
                self.assertNotIn('PRIVATE', str(codes))

    def test_unknown_exception_text_is_not_exposed(self):
        codes = notes.note_failure_codes(LearningError('private path or provider response'), self.note, self.source)
        self.assertEqual(codes, ['note_evidence_invalid'])

    def test_provider_schema_explains_exact_quote_and_host_metadata_copy(self):
        from adapters.intelligence.policy import check_schema
        check_schema(notes.BOOK_NOTE_SCHEMA)
        props = notes.BOOK_NOTE_SCHEMA['properties']
        self.assertIn('exact contiguous substring', props['supporting_excerpt']['description'])
        self.assertIn('Do not translate', props['supporting_excerpt']['description'])
        self.assertIn('unchanged', props['source_ref']['description'])
        self.assertIn('unchanged', props['locator']['description'])

    def test_wire_schema_rejects_missing_excerpt_before_core_commit(self):
        from adapters.intelligence.policy import validate
        validate(self.note, notes.BOOK_NOTE_SCHEMA)
        # The live provider returned null despite the prose instruction. The
        # actual wire schema must enforce the existing Core requirement too.
        with self.assertRaises(ValueError):
            validate(dict(self.note, supporting_excerpt=None), notes.BOOK_NOTE_SCHEMA)
        # Length, nonblank and exact-source matching remain at the canonical
        # check; do not extend the shared schema subset for this repair.
        for quote in ('', ' ', 'x' * 8001):
            with self.subTest(quote_length=len(quote)), self.assertRaises(LearningError):
                notes.check_note(dict(self.note, supporting_excerpt=quote), self.source)

    def test_unit_schema_offers_only_bounded_exact_source_choices(self):
        from adapters.intelligence.policy import check_schema, validate
        text = '## PDF page 1 (page_index=0), part 0\n\n| 程度 |        領域        |         内容         |\n\n' + '\n\n'.join(('段落 %d —  original  spacing。' % i) * 15 for i in range(12))
        schema = notes.book_note_schema(text)
        check_schema(schema)
        choices = schema['properties']['supporting_excerpt']['enum']
        self.assertEqual(len(choices), 6)
        self.assertTrue(all(c.strip() and len(c) <= 240 and c in text for c in choices))
        self.assertTrue(all('## PDF page' not in c for c in choices))
        self.assertTrue(all('程度' not in c for c in choices))
        self.assertNotIn('enum', notes.BOOK_NOTE_SCHEMA['properties']['supporting_excerpt'])
        for invalid in (None, '', 'invented', choices[0] + ' changed'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate(dict(self.note, supporting_excerpt=invalid), schema)
        self.assertEqual(notes.book_note_schema(self.source['text'])['properties']['supporting_excerpt']['enum'], [self.source['text']])
