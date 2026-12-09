"""Synthetic S2 regression cases; no external I/O."""
import importlib
import importlib.util
import unittest
from adapters.capability_contracts import CapabilityResult, EvidencePack

STAMP = '2026-10-03T00:00:00+00:00'


def load(case, name):
    path = 'adapters.search_evidence.' + name
    case.assertIsNotNone(importlib.util.find_spec(path), 'S2 module missing: ' + name)
    return importlib.import_module(path)


def host(**extra):
    ctx = dict(owner_ref='owner-a', task_ref='task-a', scope={'access': 'public'},
               budget={'max_bytes': 200000, 'max_output_chars': 10000,
                       'fetch_requests': 1, 'timeout_s': 1}, as_of=STAMP)
    ctx.update(extra)
    return ctx


class Fetch:
    """A stored synthetic snapshot returned by the host port."""
    def __init__(self, body=b'<p>Alpha policy.</p>', **extra):
        self.reply = dict(body=body, status_code=200, mime='text/html',
                          final_url='https://example.org/policy', redirect_chain=[],
                          retrieved_at=STAMP, blob_ref='synthetic-blob')
        self.reply.update(extra)
        self.calls = []

    async def fetch(self, url, *, host_ctx, budget):
        self.calls.append((url, host_ctx, budget))
        return self.reply

    async def read(self, material_ref, *, host_ctx, budget):
        self.calls.append(material_ref)
        return self.reply


class EvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def candidate(self, body=b'<p>Alpha policy.</p>', url='https://example.org/policy', **extra):
        extract = load(self, 'extract')
        reply = await extract.read(url, 'policy', {}, host_ctx=host(),
                                   fetch_port=Fetch(body, final_url=url))
        self.assertEqual(reply.status, 'ok')
        row = dict(reply.to_dict()['data'], url=url, access='public')
        row.update(extra)
        return row

    def pack(self, rows, **policy):
        mod = load(self, 'evidence')
        return mod.build_evidence_pack('task-a', rows,
            dict(scope='these discovered policy pages', **policy), host_ctx=host())

    async def test_same_url_changed_body_has_new_revision_and_raw_hash(self):
        old = self.pack([await self.candidate()]).items[0]
        new = self.pack([await self.candidate(b'<p>Beta policy.</p>')]).items[0]
        self.assertNotEqual(old.material_ref.revision, new.material_ref.revision)
        self.assertNotEqual(old.material_ref.sha256, new.material_ref.sha256)

    async def test_whitespace_normalized_fingerprint_stable_raw_snapshot_preserved(self):
        a = self.pack([await self.candidate(b'<p>Alpha policy.</p>')]).items[0]
        b = self.pack([await self.candidate(b'<p>Alpha   policy.</p>')]).items[0]
        self.assertEqual(a.material_ref.revision, b.material_ref.revision)
        self.assertNotEqual(a.material_ref.sha256, b.material_ref.sha256)

    async def test_syndication_group_keeps_both_urls_and_independent_correction(self):
        original = await self.candidate()
        copy = await self.candidate(url='https://mirror.example.org/policy')
        correction = await self.candidate(url='https://example.org/correction',
            corrects='https://example.org/policy')
        pack = self.pack([original, copy, correction])
        self.assertEqual(len(pack.items), 3)
        groups = [[r['group_id'] for r in i.derivation_refs if r.get('kind') == 'syndication']
                  for i in pack.items]
        self.assertEqual(groups[0], groups[1])
        self.assertNotEqual(groups[0], groups[2])
        self.assertTrue(any(r.get('kind') == 'corrects' for r in pack.items[2].derivation_refs))
        self.assertEqual(len({i.material_ref.source_ref['url'] for i in pack.items}), 3)

    async def test_explicit_revision_relation_kept_without_overwriting(self):
        first = await self.candidate()
        second = await self.candidate(b'<p>Beta policy.</p>', revises=first['material_ref']['revision'])
        pack = self.pack([first, second])
        self.assertEqual(len(pack.items), 2)
        self.assertTrue(any(r.get('kind') == 'revises' for r in pack.items[1].derivation_refs))

    async def test_dates_do_not_fill_one_another(self):
        row = await self.candidate()
        item = row['items'][0]
        item.update(published_at='2026-09-01T00:00:00+00:00',
                    effective_at='2026-11-01T00:00:00+00:00')
        got = self.pack([row]).items[0]
        self.assertEqual(got.published_at, '2026-09-01T00:00:00+00:00')
        self.assertEqual(got.effective_at, '2026-11-01T00:00:00+00:00')
        self.assertEqual(got.retrieved_at, STAMP)
        unknown = self.pack([await self.candidate()]).items[0]
        self.assertIsNone(unknown.published_at)
        self.assertIsNone(unknown.effective_at)

    async def test_no_page_numbers_in_html_evidence(self):
        pack = self.pack([await self.candidate()])
        self.assertEqual(pack.items[0].locator, {'kind': 'paragraph', 'paragraph': 1})
        self.assertNotIn('page', pack.items[0].material_ref.to_dict())

    async def test_snippet_remains_unread_gap(self):
        pack = self.pack([dict(url='https://example.org/policy', snippet='Unverified policy')])
        self.assertEqual(pack.items, ())
        self.assertEqual(pack.missing_items[0]['code'], 'body_unread')
        self.assertEqual(pack.coverage['status'], 'partial')

    async def test_read_failure_empty_and_search_failure_distinct(self):
        extract = load(self, 'extract')
        failed = await extract.read('https://example.org/policy', 'x', {},
            host_ctx=host(), fetch_port=Fetch(status_code=500))
        failure = self.pack([failed])
        empty = self.pack(CapabilityResult('empty', None, (), (), (), None),
                          checked_within_scope=True)
        search = self.pack(CapabilityResult('failed', None, (), ({'code': 'search_failed'},), (), None))
        self.assertEqual(failure.missing_items[0]['code'], 'fetch_failed')
        self.assertEqual(empty.missing_items, ())
        self.assertEqual(empty.coverage['status'], 'complete')
        self.assertEqual(search.missing_items[0]['code'], 'search_failed')

    async def test_complete_requires_explicit_checked_scope_and_no_gaps(self):
        row = await self.candidate()
        self.assertEqual(self.pack([row]).coverage['status'], 'unknown')
        complete = self.pack([row], checked_within_scope=True)
        self.assertEqual(complete.coverage['scope'], 'these discovered policy pages')
        self.assertEqual(complete.coverage['status'], 'complete')
        self.assertEqual(self.pack([row, {'url': 'https://example.org/missing'}],
            checked_within_scope=True).coverage['status'], 'partial')
        self.assertIsInstance(EvidencePack.from_dict(complete.to_dict()), EvidencePack)

    async def test_dedup_repeated_read_does_not_drop_distinct_paragraphs(self):
        row = await self.candidate(b'<p>Alpha policy.</p><p>Beta rule.</p>')
        pack = self.pack([row, row])
        self.assertEqual(len(pack.items), 2)

    async def test_model_task_cannot_override_host_binding(self):
        mod = load(self, 'evidence')
        with self.assertRaises(ValueError):
            mod.build_evidence_pack('attacker-task', [], {'scope': 'x'}, host_ctx=host())

    async def test_scope_filter_precedes_pack_and_no_private_gap_content_leak(self):
        secret = await self.candidate()
        secret.update(access='private', owner_ref='owner-b', access_scope='secret-b')
        pack = self.pack([secret])
        self.assertEqual(pack.items, ())
        self.assertNotIn('Alpha', str(pack.to_dict()))
        self.assertNotIn('secret-b', str(pack.to_dict()))

    async def test_partial_data_alone_cannot_claim_complete_and_fingerprint_is_full_body(self):
        extract = load(self, 'extract')
        ctx = host()
        ctx['budget']['max_output_chars'] = 15
        port = Fetch(b'<p>Alpha policy.</p><p>Beta rule.</p>')
        partial = await extract.read('https://example.org/policy', 'policy', {}, host_ctx=ctx, fetch_port=port)
        full = await extract.read('https://example.org/policy', 'policy', {}, host_ctx=host(), fetch_port=port)
        pack = self.pack([partial.to_dict()['data']], checked_within_scope=True)
        self.assertEqual(pack.coverage['status'], 'partial')
        self.assertEqual(pack.items[0].material_ref.revision, self.pack([full]).items[0].material_ref.revision)

    async def test_full_body_fingerprint_tampering_rejected(self):
        row = await self.candidate()
        row['text'] = 'different unobserved text'
        pack = self.pack([row])
        self.assertEqual(pack.items, ())
        self.assertEqual(pack.missing_items[0]['code'], 'invalid_read_evidence')

    async def test_conflicting_same_url_versions_do_not_claim_complete(self):
        pack = self.pack([await self.candidate(), await self.candidate(b'<p>Beta policy.</p>')],
                         checked_within_scope=True)
        self.assertEqual(pack.coverage['status'], 'partial')
        self.assertEqual(pack.conflicts[0]['code'], 'multiple_source_revisions')

    async def test_search_read_pack_boundary_resolves_discovery_unread(self):
        from adapters.search_evidence.service import SearchService
        from .fakes import FakeProvider, host as search_host
        search = await SearchService([FakeProvider('fake')]).search('policy', {}, None, {},
            host_ctx=search_host())
        url = search.data['candidates'][0]['url']
        unread = self.pack(search)
        self.assertEqual(unread.missing_items[0]['code'], 'body_unread')
        extract = load(self, 'extract')
        read = await extract.read(url, 'policy', {}, host_ctx=host(), fetch_port=Fetch(final_url=url))
        pack = self.pack([search, read], checked_within_scope=True)
        self.assertEqual(pack.missing_items, ())
        self.assertEqual(pack.coverage['status'], 'complete')
        self.assertEqual(pack.items[0].excerpt, 'Alpha policy.')

    async def test_foreign_private_failure_gap_is_redacted(self):
        gap = {'code': 'fetch_failed', 'source_ref': dict(url='https://example.org/private-token',
            access='private', owner_ref='owner-b', access_scope='secret')}
        pack = self.pack(CapabilityResult('failed', None, (), (gap,), (), None))
        self.assertNotIn('private-token', str(pack.to_dict()))
        self.assertEqual(pack.missing_items[0]['code'], 'access_denied')

    def test_url_normalization_keeps_content_and_whitelist_parameters(self):
        mod = load(self, 'evidence')
        self.assertEqual(mod.canonical_url(
            'HTTPS://Example.org:443/policy?lang=zh&utm_source=x&id=7&fbclid=x#intro'),
            'https://example.org/policy?id=7&lang=zh')
        self.assertEqual(mod.canonical_url('https://example.org/policy?utm_content=edition',
            keep_params=('utm_content',)), 'https://example.org/policy?utm_content=edition')

    def test_unsafe_urls_rejected(self):
        mod = load(self, 'evidence')
        for url in ('file:///tmp/x', 'http://127.0.0.1/x', 'https://user:pass@example.org/x'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                mod.canonical_url(url)

    async def test_citation_readback_strength_matches_actual_evidence(self):
        mod = load(self, 'evidence')
        extract = load(self, 'extract')
        url = 'https://example.org/policy'
        full_row = await self.candidate(b'<p>Alpha policy requires sign-off.</p>', url=url)
        full_pack = self.pack([full_row], checked_within_scope=True)

        ok = mod.assess_citation_readback(full_pack, url=url, quote='Alpha policy requires sign-off.')
        self.assertEqual(ok['strength'], 'verified_full')
        self.assertTrue(ok['verified'])
        self.assertEqual(ok['citation_urls'], [url])
        self.assertEqual(ok['matched_locators'], [{'kind': 'paragraph', 'paragraph': 1}])

        # Unsupported quote must remain unverified even when the page itself was read.
        bad_quote = mod.assess_citation_readback(full_pack, url=url, quote='Never stated in source')
        self.assertEqual(bad_quote['strength'], 'unverified')
        self.assertFalse(bad_quote['verified'])

        # Partial read (truncated body) cannot claim verified_full.
        ctx = host()
        ctx['budget']['max_output_chars'] = 18
        partial_read = await extract.read(url, 'policy', {}, host_ctx=ctx,
                                          fetch_port=Fetch(b'<p>Alpha policy.</p><p>Beta rule.</p>', final_url=url))
        partial_pack = self.pack([partial_read.to_dict()['data']], checked_within_scope=True)
        partial = mod.assess_citation_readback(partial_pack, url=url, quote='Alpha policy.')
        self.assertEqual(partial['strength'], 'verified_partial')
        self.assertTrue(partial['verified'])

        # Unread snippet cannot claim verified citation or verified quote.
        snippet_pack = self.pack([{'url': url, 'snippet': 'Alpha policy snippet'}])
        snippet_only = mod.assess_citation_readback(snippet_pack, url=url)
        self.assertEqual(snippet_only['strength'], 'snippet_only')
        self.assertFalse(snippet_only['verified'])
        snippet_quote = mod.assess_citation_readback(snippet_pack, url=url, quote='Alpha policy snippet')
        self.assertEqual(snippet_quote['strength'], 'unverified')
        self.assertFalse(snippet_quote['verified'])

        # Conflicting revisions on same URL must report conflicted.
        conflict_pack = self.pack([
            await self.candidate(b'<p>Version one.</p>', url=url),
            await self.candidate(b'<p>Version two.</p>', url=url),
        ], checked_within_scope=True)
        conflicted = mod.assess_citation_readback(conflict_pack, url=url, quote='Version one.')
        self.assertEqual(conflicted['strength'], 'conflicted')
        self.assertFalse(conflicted['verified'])


class RankingTests(unittest.TestCase):
    def test_private_material_object_requires_plugin_permission_even_with_public_outer_row(self):
        from adapters.capability_contracts import MaterialRef
        mod = load(self, 'ranking')
        material = MaterialRef(dict(url='https://example.org/policy', access='private',
            owner_ref='owner-a', access_scope='x'), 'rev', '0' * 64, 'text/html', None,
            'synthetic-blob', STAMP, (), 'web_snapshot')
        seen = []
        def plugin(query, rows):
            seen.append(query)
            return [1] * len(rows)
        rows = [dict(access='public', material_ref=material, text='private body')]
        ranked = mod.rank_candidates('private question', rows,
            host_ctx=host(allowed_access_scopes=('x',)), reranker=plugin)
        self.assertEqual(len(ranked), 1)
        self.assertEqual(seen, [])

    def test_nested_material_private_scope_cannot_be_downgraded_by_outer_public(self):
        mod = load(self, 'ranking')
        rows = [dict(access='public', text='private body', material_ref={
            'source_ref': dict(access='private', owner_ref='owner-b', access_scope='x')})]
        self.assertEqual(mod.rank_candidates('policy', rows, host_ctx=host()), [])

    def test_private_query_with_public_rows_never_sent_to_plugin_without_grant(self):
        mod = load(self, 'ranking')
        seen = []
        def forbidden(query, rows):
            seen.append(query)
            return [1] * len(rows)
        ranked = mod.rank_candidates('synthetic private query', [{'access': 'public'}],
            host_ctx=host(scope={'access': 'private'}), reranker=forbidden)
        self.assertEqual(len(ranked), 1)
        self.assertEqual(seen, [])

    def test_scope_filter_happens_before_optional_scorers(self):
        mod = load(self, 'ranking')
        seen = []
        def plugin(query, rows):
            seen.extend(rows)
            return [0.5] * len(rows)
        rows = [dict(url='https://example.org/a', title='policy', text='policy', access='public'),
                dict(url='https://example.org/b', title='secret', text='private',
                     access='private', owner_ref='owner-b', access_scope='x')]
        ranked = mod.rank_candidates('policy', rows, host_ctx=host(), embedding=plugin)
        self.assertEqual(len(ranked), 1)
        self.assertEqual(len(seen), 1)
        self.assertNotIn('private', str(seen))

    def test_explainable_components_authority_dates_and_lexical_match(self):
        mod = load(self, 'ranking')
        rows = [dict(url='https://example.org/a', title='Policy', text='policy policy',
                     access='public', published_at=STAMP),
                dict(url='https://other.example.org/b', title='other', text='other', access='public')]
        ranked = mod.rank_candidates('policy', rows, host_ctx=host(),
            policy={'authority_by_domain': {'example.org': 1.0}})
        self.assertEqual(ranked[0]['candidate']['url'], rows[0]['url'])
        scores = ranked[0]['components']
        self.assertGreater(scores['structure'], 0)
        self.assertGreater(scores['fulltext'], 0)
        self.assertEqual(scores['authority'], 1)
        self.assertEqual(scores['freshness'], 1)
        self.assertAlmostEqual(ranked[0]['score'], sum(ranked[0]['contributions'].values()))

    def test_unconfigured_or_failed_plugins_do_not_block_basic_ranking(self):
        mod = load(self, 'ranking')
        def broken(query, rows):
            raise RuntimeError('secret exception')
        rows = [dict(url='https://example.org/a', text='policy', access='public')]
        basic = mod.rank_candidates('policy', rows, host_ctx=host())
        failed = mod.rank_candidates('policy', rows, host_ctx=host(), reranker=broken)
        self.assertEqual(basic[0]['score'], failed[0]['score'])
        self.assertNotIn('secret exception', str(failed))

    def test_unknown_access_and_ungranted_private_scope_denied(self):
        mod = load(self, 'ranking')
        rows = [dict(access='unknown'), dict(access='private', owner_ref='owner-a', access_scope='x')]
        self.assertEqual(mod.rank_candidates('policy', rows, host_ctx=host()), [])
        ctx = host(allowed_access_scopes=('x',))
        self.assertEqual(len(mod.rank_candidates('policy', rows, host_ctx=ctx)), 1)

    def test_private_plugin_requires_explicit_host_permission(self):
        mod = load(self, 'ranking')
        seen = []
        def forbidden(query, rows):
            seen.append(query)
            return [1] * len(rows)
        rows = [dict(text='policy', access='private', owner_ref='owner-a', access_scope='x')]
        ranked = mod.rank_candidates('private policy', rows,
            host_ctx=host(allowed_access_scopes=('x',)), embedding=forbidden)
        self.assertEqual(len(ranked), 1)
        self.assertEqual(seen, [])
