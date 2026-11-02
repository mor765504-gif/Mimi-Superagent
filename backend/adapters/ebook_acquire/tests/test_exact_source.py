"""Offline provider fixtures with real Core request/snapshot persistence."""
import unittest

from adapters.ebook_acquire.core_port import CoreResourcePort
from adapters.ebook_acquire.service import EbookService
from adapters.ebook_acquire.sources.open_library import OpenLibrary
from adapters.p34_host.sources import LegalArchive
from adapters.resources.tests.core_socket import start_core


ITEM = 'fixture-book'


class Metadata:
    def __init__(self):
        self.calls = []

    def get(self, url, params):
        self.calls.append((url, params))
        if url == 'https://openlibrary.org/search.json':
            return {'numFound': 1, 'docs': [{'key': '/works/OL1W', 'title': 'Fixture Book'}]}
        if url == 'https://archive.org/advancedsearch.php':
            return {'response': {'numFound': 1, 'docs': [{'identifier': ITEM}]}}
        if url == 'https://archive.org/metadata/' + ITEM:
            return {'metadata': {'identifier': ITEM, 'title': 'Fixture Book',
                    'licenseurl': 'https://creativecommons.org/publicdomain/mark/1.0/'},
                    'files': [{'name': 'book.pdf'}, {'name': 'book.epub'}]}
        raise AssertionError('unexpected provider request')


class ExactSourceTests(unittest.TestCase):
    def setUp(self):
        root, self.server = start_core(self)
        self.metadata = Metadata()
        self.open_library = OpenLibrary(self.metadata)
        self.archive = LegalArchive(self.metadata)
        self.core = CoreResourcePort(root/'worker.sock', scope='frugal')
        self.service = EbookService(self.core, [self.open_library, self.archive])

    def test_exact_item_requests_only_ia_and_persists_two_candidates(self):
        query = {'title': 'Fixture Book', 'archive_item': ITEM}
        found = self.service.find_ebooks(query, 'exact')
        self.assertEqual(self.metadata.calls, [('https://archive.org/metadata/' + ITEM, {})])
        self.assertEqual(found['status'], 'ok')
        self.assertEqual(len(found['candidates']), 2)
        self.assertEqual([s['source_id'] for s in found['sources']], ['internet_archive'])
        self.assertEqual(found['sources'][0]['count'], 2)
        saved = self.service.get_ebook_request(found['request_id'])
        self.assertEqual(saved['query'], query)
        self.assertEqual(saved['sources'], found['sources'])
        self.assertEqual(len(saved['candidates']), 2)
        self.assertTrue(all(c['source_refs'] == ['https://archive.org/metadata/' + ITEM]
                            for c in saved['candidates']))
        self.assertEqual(self.service.find_ebooks(query, 'exact'), found)
        self.assertEqual(len(self.metadata.calls), 1)

    def test_plain_title_keeps_both_existing_sources(self):
        found = self.service.find_ebooks({'title': 'Fixture Book'}, 'title')
        self.assertEqual(found['status'], 'ok')
        self.assertEqual(len(found['candidates']), 3)
        self.assertEqual([s['source_id'] for s in found['sources']], ['open_library', 'internet_archive'])
        self.assertEqual([url for url, _ in self.metadata.calls], [
            'https://openlibrary.org/search.json', 'https://archive.org/advancedsearch.php',
            'https://archive.org/metadata/' + ITEM])

    def test_invalid_exact_item_never_falls_back_to_broad_search(self):
        for index, item in enumerate(('', None, '../book', 'https://archive.org/details/book', 'a'*101)):
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    self.service.find_ebooks({'title': 'Fixture Book', 'archive_item': item}, 'invalid-'+str(index))
        self.assertEqual(self.metadata.calls, [])

    def test_unconfigured_exact_source_does_not_claim_other_source_coverage(self):
        self.service.sources = [self.open_library]
        found = self.service.find_ebooks({'title': 'Fixture Book', 'archive_item': ITEM}, 'missing')
        self.assertEqual(found['status'], 'unknown')
        self.assertEqual(found['sources'], [])
        self.assertEqual(found['candidates'], [])
        self.assertEqual(self.metadata.calls, [])
