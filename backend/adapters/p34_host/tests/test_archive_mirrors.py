import copy
import unittest

from adapters.p34_host.sources import LegalArchive


ITEM = 'alicesadventures00011gut'
ORIGIN = 'https://archive.org/download/' + ITEM + '/alice30.epub'
DIRECT = 'https://ia903204.us.archive.org/33/items/' + ITEM + '/alice30.epub'


class ArchiveMirrors(unittest.TestCase):
    def setUp(self):
        # Public observed routing fields; all tests use offline metadata fixtures.
        self.snapshot = {
            'd1': 'ia903204.us.archive.org', 'd2': 'ia803204.us.archive.org',
            'dir': '/33/items/' + ITEM,
            'metadata': {'identifier': ITEM, 'title': "Alice's Adventures in Wonderland"},
            'files': [{'name': 'alice30.epub'}],
        }

    def rows(self, snapshot=None, allowlist=(ITEM,)):
        snapshot = self.snapshot if snapshot is None else snapshot
        class Metadata:
            def get(self, url, params):
                if 'advancedsearch' in url:
                    return {'response': {'numFound': 1, 'docs': [{'identifier': ITEM}]}}
                return snapshot
        return LegalArchive(Metadata(), allowlist).search({'title': "Alice's Adventures in Wonderland"}).candidates

    def test_reviewed_file_uses_exact_https_mirror(self):
        row = self.rows()[0]
        self.assertEqual(row['download_url'], DIRECT)
        self.assertEqual(row['source_refs'], ['https://archive.org/metadata/' + ITEM])
        self.assertTrue(row['rights_evidence']['host_item_allowlisted'])

    def test_d2_when_d1_absent_and_safe_filename_encoding(self):
        del self.snapshot['d1']
        self.snapshot['files'][0]['name'] = 'alice #1.epub'
        self.assertEqual(self.rows()[0]['download_url'],
                         'https://ia803204.us.archive.org/33/items/' + ITEM + '/alice%20%231.epub')

    def test_untrusted_hosts_never_become_download_authority(self):
        del self.snapshot['d2']
        for host in ('archive.org.evil.test', 'ia903204.us.archive.org.evil.test',
                     'evilarchive.org', 'archive.org', '127.0.0.1',
                     'https://ia903204.us.archive.org', 'ia903204.us.archive.org:443',
                     'x@ia903204.us.archive.org', 'ia903204.us.archive.org/',
                     'ia903204.us.archive.org\n', 'ia903204.us.archive.org.', None, []):
            with self.subTest(host=host):
                self.snapshot['d1'] = host
                self.assertEqual(self.rows()[0]['download_url'], ORIGIN)

    def test_directory_and_item_binding_cannot_be_rewritten(self):
        for directory in ('/33/items/other', '/33/items/' + ITEM + '/..',
                          '/33/items/%61licesadventures00011gut', '//33/items/' + ITEM,
                          '/33/items/' + ITEM + '?x=1', '/33/items/' + ITEM + '/',
                          'https://evil.test/33/items/' + ITEM, None, []):
            with self.subTest(directory=directory):
                snapshot = copy.deepcopy(self.snapshot); snapshot['dir'] = directory
                self.assertEqual(self.rows(snapshot)[0]['download_url'], ORIGIN)
        self.snapshot['metadata']['identifier'] = 'other'
        self.assertEqual(self.rows()[0]['download_url'], ORIGIN)

    def test_missing_routing_retains_origin_without_enabling_redirects(self):
        for key in ('d1', 'd2', 'dir'):
            self.snapshot.pop(key)
        self.assertEqual(self.rows()[0]['download_url'], ORIGIN)

    def test_rights_and_access_gates_still_apply(self):
        row = self.rows(allowlist=())[0]
        self.assertEqual(row['access_kind'], 'metadata_only')
        self.assertIsNone(row['download_url'])
        self.snapshot['metadata']['licenseurl'] = 'https://creativecommons.org/licenses/by/4.0/'
        self.assertEqual(self.rows(allowlist=())[0]['download_url'], DIRECT)
        for extra in ({'private': True}, {'preview': True}):
            self.snapshot['files'][0].update(extra)
            self.assertIsNone(self.rows()[0]['download_url'])
            for key in extra: self.snapshot['files'][0].pop(key)
        self.snapshot['metadata']['collection'] = ['inlibrary']
        self.assertIsNone(self.rows()[0]['download_url'])

    def test_unsafe_filename_is_still_rejected(self):
        for name in ('../alice.epub', 'a%2fb.epub', 'a\\b.epub', 'a:b.epub'):
            with self.subTest(name=name):
                self.snapshot['files'][0]['name'] = name
                with self.assertRaises(ValueError): self.rows()
