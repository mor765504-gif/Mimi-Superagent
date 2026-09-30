import copy
import json
import unittest

from adapters.p34_host.sources import LegalArchive


ITEM = 'alicesadventures00011gut'
URL = 'https://archive.org/metadata/' + ITEM
QUERY = {'title': "Alice's Adventures in Wonderland", 'archive_item': ITEM}


class Metadata:
    """Offline fixture. Never a production response or authorization."""
    def __init__(self):
        self.calls = []
        self.snapshot = {
            'd1': 'ia903204.us.archive.org', 'dir': '/33/items/' + ITEM,
            'metadata': {'identifier': ITEM, 'title': QUERY['title'], 'creator': 'Lewis Carroll'},
            'files': [{'name': 'alice30.pdf'}],
        }

    def get(self, url, params):
        self.calls.append((url, params))
        if url != URL or params:
            raise AssertionError('exact selection must fetch only the actual item metadata')
        return copy.deepcopy(self.snapshot)


class ArchiveItemTests(unittest.TestCase):
    def setUp(self):
        self.metadata = Metadata()
        self.source = LegalArchive(self.metadata, allowlist=(ITEM,))

    def test_exact_item_fetches_once_without_title_search_or_pagination(self):
        page = self.source.search(QUERY)
        self.assertEqual(self.metadata.calls, [(URL, {})])
        self.assertIsNone(page.next_cursor)
        row = page.candidates[0]
        self.assertEqual(row['title'], QUERY['title'])
        self.assertEqual(row['source_refs'], [URL])
        self.assertEqual(row['source_record_id'], ITEM + '/alice30.pdf')
        self.assertEqual(row['access_kind'], 'direct_download')
        self.assertEqual(row['download_url'], 'https://ia903204.us.archive.org/33/items/' + ITEM + '/alice30.pdf')

    def test_invalid_item_rejected_before_network(self):
        for item in ('', '.', '..', '../book', 'a/b', 'a%2fb', 'https://archive.org/details/book',
                     'a?x=1', 'a#x', 'a\\b', 'a\n', ' a', '书', 'a'*101, None, [], 1):
            with self.subTest(item=item):
                with self.assertRaises(ValueError): self.source.search(dict(QUERY, archive_item=item))
        self.assertEqual(self.metadata.calls, [])

    def test_returned_identifier_must_match_even_when_allowlisted(self):
        for item in ('different', None, [ITEM]):
            with self.subTest(item=item):
                self.metadata.snapshot['metadata']['identifier'] = item
                with self.assertRaisesRegex(ValueError, 'archive_item_mismatch'):
                    self.source.search(QUERY)

    def test_exact_item_never_grants_rights_or_bypasses_access(self):
        row = LegalArchive(self.metadata).search(QUERY).candidates[0]
        self.assertEqual(row['access_kind'], 'metadata_only')
        self.assertIsNone(row['download_url'])
        self.metadata.snapshot['metadata']['licenseurl'] = 'https://creativecommons.org/licenses/by-sa/4.0/'
        row = LegalArchive(self.metadata).search(QUERY).candidates[0]
        self.assertEqual(row['access_kind'], 'direct_download')
        self.assertFalse(row['rights_evidence']['host_item_allowlisted'])
        for access, field in [('login_required', {'private': True}), ('preview', {'preview': True})]:
            self.metadata.snapshot['files'] = [dict(name='alice30.pdf', **field)]
            row = self.source.search(QUERY).candidates[0]
            self.assertEqual(row['access_kind'], access)
            self.assertIsNone(row['download_url'])
        self.metadata.snapshot['files'] = [{'name': 'alice30.pdf'}]
        self.metadata.snapshot['metadata']['collection'] = ['inlibrary']
        self.assertEqual(self.source.search(QUERY).candidates[0]['access_kind'], 'borrow')
        self.metadata.snapshot['metadata']['access-restricted-item'] = True
        self.assertEqual(self.source.search(QUERY).candidates[0]['access_kind'], 'login_required')

    def test_filename_limit_and_no_files_use_same_normalization(self):
        self.metadata.snapshot['files'] = [{'name': '../bad.pdf'}]
        with self.assertRaises(ValueError): self.source.search(QUERY)
        self.metadata.snapshot['files'] = [{'name': str(i)+'.pdf'} for i in range(21)]
        with self.assertRaisesRegex(ValueError, 'source_file_limit'): self.source.search(QUERY)
        self.metadata.snapshot['files'] = []
        row = self.source.search(dict(QUERY, title='not the source title')).candidates[0]
        self.assertEqual(row['title'], QUERY['title'])
        self.assertEqual(row['access_kind'], 'metadata_only')
        self.assertEqual(row['source_refs'], [URL])

    def test_exact_item_has_no_second_page(self):
        with self.assertRaises(ValueError): self.source.search(QUERY, '2')
        self.assertEqual(self.metadata.calls, [])

    def test_schema_hints_keep_existing_query_fields_compatible(self):
        from adapters.ebook_acquire.mcp_server import TOOL_SPECS
        spec = next(t for t in TOOL_SPECS if t['name'] == 'find_ebooks')
        query = spec['inputSchema']['properties']['query']
        hint = query['properties']['archive_item']
        self.assertEqual(hint['maxLength'], 100)
        self.assertEqual(hint['type'], 'string')
        self.assertTrue(query.get('additionalProperties', True))
        self.assertNotIn('archive_item', query.get('required', []))
        self.assertIn('archive_item', spec['description'])


class ArchiveItemPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_local_core_snapshot_retains_metadata_source_ref(self):
        from adapters.resources.tests.core_socket import start_core
        from adapters.ebook_acquire.mcp_server import EbookMCPServer
        root, server = start_core(self)
        metadata = Metadata()
        mcp = EbookMCPServer.from_core(root/'worker.sock', sources=[LegalArchive(metadata, (ITEM,))])
        reply = await mcp.handle({'id': 1, 'method': 'tools/call', 'params': {
            'name': 'find_ebooks', 'arguments': {'query': QUERY}}}, request_key='offline-fixture-event')
        self.assertNotIn('error', reply)
        found = json.loads(reply['result']['content'][0]['text'])
        self.assertEqual(found['status'], 'ok')
        saved = mcp.service.core.call('read_ebook_request', {'request_id': found['request_id']})
        self.assertEqual(saved['query'], QUERY)
        self.assertEqual(saved['candidates'][0]['source_refs'], [URL])
        self.assertEqual(saved['candidates'][0]['rights_evidence']['metadata_url'], URL)
        self.assertEqual(metadata.calls, [(URL, {})])
