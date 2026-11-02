import copy
import unittest

from adapters.intelligence.policy import check_schema, validate
from adapters.public_research.web import RESEARCH_SCHEMA
from adapters.ebook_acquire.identity import IDENTITY_SCHEMA
from adapters.secretary_school.notes import BOOK_NOTE_SCHEMA, check_note, strict_locator


class SchemaCompatibility(unittest.TestCase):
    def test_nullable_types_and_closed_objects(self):
        for kind, value in [('string', 'x'), ('integer', 1), ('number', 1.5),
                            ('boolean', True), ('array', []), ('object', {})]:
            schema = {'type': [kind, 'null']}
            if kind == 'array': schema['items'] = {'type': 'string'}
            if kind == 'object': schema.update(properties={}, required=[], additionalProperties=False)
            validate(value, schema)
            validate(None, schema)
        for schema in ({'type': ['string', 'integer', 'null']}, {'type': ['null', 'null']},
                       {'type': ['object', 'null']}, {'type': ['array', 'null']},
                       {'type': ['string', 'null'], 'properties': {}}):
            with self.subTest(schema=schema), self.assertRaises(ValueError): check_schema(schema)
        with self.assertRaises(ValueError): validate(True, {'type': ['integer', 'null']})
        with self.assertRaises(ValueError): validate(None, {'type': ['string', 'null'], 'enum': ['a']})

    def test_research_and_identity_examples(self):
        validate({'claims': [{'claim': 'v3', 'source_ids': ['s'], 'qualification': 'observed'}],
                  'conflicts': []}, RESEARCH_SCHEMA)
        # Existing identity fixture, including the untrusted top-level ISBN.
        validate({'isbn': '9780306406157', 'suggestions': [{'merge': True, 'isbn': '9780306406157'}]}, IDENTITY_SCHEMA)
        validate({'isbn': None, 'suggestions': [{'merge': None, 'isbn': None}]}, IDENTITY_SCHEMA)
        with self.assertRaises(ValueError):
            validate({'isbn': None, 'suggestions': [{'merge': True, 'isbn': None, 'approved': True}]}, IDENTITY_SCHEMA)

    def test_pdf_epub_locators_round_trip_and_mismatch(self):
        for locator in ({'format': 'pdf', 'page_index': 0, 'part': 0, 'text_hash': 'h'},
                        {'format': 'pdf', 'page_index': 2, 'part': 1, 'text_hash': 'cached',
                         'content_format':'markdown', 'converter':'markitdown-0.1.8-pdf-v1',
                         'source_text_hash':'original-page', 'page_markdown_hash':'converted-page'},
                        {'format': 'epub', 'spine_index': 1, 'href': 'text/ch1.xhtml',
                         'heading_path': ['Chapter'], 'section': 0, 'part': 0, 'text_hash': 'h'}):
            source = dict(text='Actual quotation', source_ref='fixture:book', locator=locator)
            note = {name: None for name in BOOK_NOTE_SCHEMA['properties']}
            note.update(source_ref=source['source_ref'], locator=strict_locator(locator),
                        supporting_excerpt=source['text'], disagreements=[], unknowns=[])
            validate(note, BOOK_NOTE_SCHEMA)
            result = check_note(note, source)
            self.assertEqual(result['locator'], locator)
            self.assertEqual(check_note(result, source), result)  # old sparse fixture stays valid
            bad = copy.deepcopy(note); bad['locator']['part'] = 99
            with self.assertRaises(ValueError): check_note(bad, source)
            bad = copy.deepcopy(note); bad['locator']['invented'] = None
            with self.assertRaises(ValueError): validate(bad, BOOK_NOTE_SCHEMA)
