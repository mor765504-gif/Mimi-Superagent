import asyncio
import hashlib
from pathlib import Path
import unittest
from adapters.capability_contracts import CapabilityResult, MaterialRef, EvidenceItem
from .test_evidence import load, host, Fetch, STAMP


class ExtractTests(unittest.IsolatedAsyncioTestCase):
    async def read(self, port=None, ctx=None, ref='https://example.org/policy'):
        mod = load(self, 'extract')
        return await mod.read(ref, 'synthetic objective', {'max_bytes': 999999},
                              host_ctx=ctx or host(), fetch_port=port or Fetch())

    async def test_html_paragraphs_table_cells_and_hidden_noise(self):
        body = Path(__file__).with_name('fixtures').joinpath('evidence/policy.html').read_bytes()
        got = await self.read(Fetch(body))
        self.assertIsInstance(got, CapabilityResult)
        self.assertEqual(got.status, 'ok')
        material = MaterialRef.from_dict(got.to_dict()['data']['material_ref'])
        self.assertEqual(material.kind, 'web_snapshot')
        self.assertEqual(material.sha256, hashlib.sha256(body).hexdigest())
        items = [EvidenceItem.from_dict(i) for i in got.to_dict()['data']['items']]
        self.assertIn('Alpha policy.', [i.excerpt for i in items])
        cells = [i for i in items if i.locator['kind'] == 'table_cell']
        self.assertEqual([i.excerpt for i in cells], ['Rule', 'Value', 'Deadline', 'Friday'])
        self.assertEqual(cells[-1].locator, {'kind': 'table_cell', 'table': 1, 'row': 2, 'column': 2})
        self.assertNotIn('navigation', got.data['text'])
        self.assertNotIn('hidden secret', got.data['text'])
        self.assertNotIn('script secret', got.data['text'])

    async def test_plain_text_no_invented_pages_unknown_dates(self):
        got = await self.read(Fetch(b'Alpha policy.\n\nBeta rule.', mime='text/plain'))
        self.assertEqual(len(got.data['items']), 2)
        self.assertEqual(got.data['items'][1]['locator'], {'kind': 'paragraph', 'paragraph': 2})
        self.assertIsNone(got.data['items'][0]['published_at'])
        self.assertIsNone(got.data['items'][0]['effective_at'])
        self.assertEqual(got.data['items'][0]['retrieved_at'], STAMP)

    async def test_empty_html_is_body_unread_not_search_empty(self):
        got = await self.read(Fetch(b'<html><script>x</script></html>'))
        self.assertEqual(got.status, 'partial')
        self.assertEqual(got.gaps[0]['code'], 'body_unread')

    async def test_error_and_auth_preserve_source_gap_without_exception_leak(self):
        for code, status in ((500, 'failed'), (401, 'needs_authorization'), (403, 'needs_authorization')):
            got = await self.read(Fetch(status_code=code))
            self.assertEqual(got.status, status)
            self.assertEqual(got.gaps[0]['source_ref']['url'], 'https://example.org/policy')
        class Broken(Fetch):
            async def fetch(self, *args, **kwargs):
                raise RuntimeError('private exception')
        got = await self.read(Broken())
        self.assertEqual(got.status, 'failed')
        self.assertNotIn('private exception', str(got.to_dict()))

    async def test_initial_and_redirect_private_url_rejected(self):
        port = Fetch()
        got = await self.read(port, ref='http://127.0.0.1/private')
        self.assertEqual(got.status, 'unavailable')
        self.assertEqual(port.calls, [])
        for extra in ({'final_url': 'http://127.0.0.1/private'},
                      {'redirect_chain': ['http://127.0.0.1/private']}):
            got = await self.read(Fetch(**extra))
            self.assertEqual(got.status, 'unavailable')
            self.assertEqual(got.gaps[0]['code'], 'unsafe_redirect')

    async def test_host_budget_beats_model_budget(self):
        ctx = host()
        ctx['budget']['max_bytes'] = 8
        got = await self.read(Fetch(b'<p>More than eight bytes</p>'), ctx)
        self.assertEqual(got.status, 'partial')
        self.assertEqual(got.gaps[0]['code'], 'budget_exhausted')
        self.assertEqual(got.evidence_refs, ())

    async def test_output_truncation_retains_gap_and_resume_position(self):
        ctx = host()
        ctx['budget']['max_output_chars'] = 15
        got = await self.read(Fetch(b'<p>Alpha policy.</p><p>Beta rule.</p>'), ctx)
        self.assertEqual(got.status, 'partial')
        self.assertEqual(len(got.data['items']), 1)
        self.assertEqual(got.data['continuation']['block_index'], 1)
        self.assertTrue(got.gaps)
        self.assertEqual(got.data['text'], 'Alpha policy.')
        self.assertEqual(len(got.data['blocks']), 1)

    async def test_hidden_inline_text_does_not_concatenate_neighboring_words(self):
        got = await self.read(Fetch(b'<p>Alpha <span hidden>secret</span> policy<br>ends.</p>'))
        self.assertEqual(got.data['text'], 'Alpha policy ends.')

    async def test_table_spans_preserved_without_fabricating_cells(self):
        got = await self.read(Fetch(b'<table><tr><td colspan="2">Alpha</td></tr></table>'))
        self.assertEqual(len(got.data['items']), 1)
        self.assertEqual(got.data['blocks'][0]['colspan'], '2')

    async def test_timeout_is_gap_without_retry(self):
        class Slow(Fetch):
            async def fetch(self, *args, **kwargs):
                self.calls.append('called')
                await asyncio.Event().wait()
        ctx = host()
        ctx['budget']['timeout_s'] = 0.01
        port = Slow()
        got = await self.read(port, ctx)
        self.assertEqual(got.status, 'failed')
        self.assertEqual(port.calls, ['called'])

    async def test_unsafe_scope_cannot_fetch_and_malformed_cancel_is_rejected(self):
        port = Fetch()
        got = await self.read(port, host(scope={'access': 'private'}))
        self.assertEqual(got.status, 'needs_authorization')
        self.assertEqual(port.calls, [])
        invalid = await self.read(Fetch(), host(cancel='model-value'))
        self.assertEqual(invalid.status, 'unavailable')

    async def test_private_material_granted_owner_scope_can_read(self):
        first = await self.read()
        material = first.to_dict()['data']['material_ref']
        material['source_ref'].update(access='private', owner_ref='owner-a', access_scope='x')
        got = await self.read(Fetch(), host(allowed_access_scopes=('x',)), MaterialRef.from_dict(material))
        self.assertEqual(got.status, 'ok')
        self.assertEqual(got.data['material_ref']['source_ref']['access'], 'private')

    async def test_zero_budget_and_cancel_make_no_fetch(self):
        ctx = host()
        ctx['budget']['fetch_requests'] = 0
        cancelled = asyncio.Event()
        cancelled.set()
        for current in (ctx, host(cancel=cancelled)):
            port = Fetch()
            got = await self.read(port, current)
            self.assertEqual(port.calls, [])
            self.assertEqual(got.status, 'partial')

    async def test_material_port_verifies_hash_without_arbitrary_file_reads(self):
        first = await self.read()
        ref = MaterialRef.from_dict(first.to_dict()['data']['material_ref'])
        good = await self.read(Fetch(), ref=ref)
        self.assertEqual(good.status, 'ok')
        bad = await self.read(Fetch(b'<p>Changed</p>'), ref=ref)
        self.assertEqual(bad.status, 'failed')
        self.assertEqual(bad.gaps[0]['code'], 'snapshot_hash_mismatch')

    async def test_missing_blob_ref_cannot_fabricate_stored_material(self):
        got = await self.read(Fetch(blob_ref=None))
        self.assertEqual(got.status, 'failed')
        self.assertEqual(got.gaps[0]['code'], 'snapshot_not_stored')

    async def test_unsupported_mime_not_promoted(self):
        got = await self.read(Fetch(b'%PDF synthetic', mime='application/pdf'))
        self.assertEqual(got.status, 'unavailable')
        self.assertEqual(got.gaps[0]['code'], 'unsupported_mime')

    async def test_private_material_requires_current_owner_scope_grant(self):
        first = await self.read()
        material = first.to_dict()['data']['material_ref']
        material['source_ref'].update(access='private', owner_ref='owner-b', access_scope='x')
        port = Fetch()
        got = await self.read(port, ref=MaterialRef.from_dict(material))
        self.assertEqual(got.status, 'needs_authorization')
        self.assertEqual(port.calls, [])
