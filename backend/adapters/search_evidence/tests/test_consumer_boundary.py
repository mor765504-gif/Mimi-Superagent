"""Bounded discovery → existing local ranking/cache/read consumers, offline."""
import unittest

from adapters.capability_contracts import CapabilityResult
from adapters.search_evidence.cache import EvidenceCache
from adapters.search_evidence.extract import read
from adapters.search_evidence.ranking import rank_candidates
from adapters.search_evidence.service import SearchService
from .fakes import FakeProvider, candidate, host
from .test_evidence import Fetch, host as read_host


class ConsumerBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_occurrences_survive_ranking_and_detached_cache_before_explicit_read(self):
        rows = [dict(candidate(), url='https://example.org/policy', source_id='doi:10.1234/synthetic',
                     rank=3, page_or_cursor='page-2')]
        page = CapabilityResult('ok', {'candidates': rows}, (), (), (), None)
        ctx = host([FakeProvider('a', page), FakeProvider('b', page)])
        discovery = await SearchService(ctx['providers']).search('policy', None, None, None,
            host_ctx=ctx, mode='coverage')
        ranked = rank_candidates('policy', discovery.data['candidates'], host_ctx=ctx)
        self.assertEqual([r['candidate']['provider'] for r in ranked], ['a', 'b'])
        self.assertEqual([r['candidate']['rank'] for r in ranked], [3, 3])
        cache = EvidenceCache(hmac_key=b'synthetic-q-key')
        key = cache.make_key(owner=ctx['owner_ref'], auth_scope=ctx['scope'], source='synthetic-discovery',
            revision='r1', parser_version='Q', model_version='none', language='en', query='policy')
        value = {'discovery': discovery.to_dict(), 'ranked': ranked}
        cache.put(key, value, owner=ctx['owner_ref'], auth_scope=ctx['scope'])
        saved = cache.get(key, owner=ctx['owner_ref'], auth_scope=ctx['scope'])
        self.assertEqual(saved['discovery']['data']['occurrences'], discovery.to_dict()['data']['occurrences'])
        saved['discovery']['data']['occurrences'].clear()
        self.assertEqual(len(cache.get(key, owner=ctx['owner_ref'], auth_scope=ctx['scope'])['discovery']['data']['occurrences']), 2)
        port = Fetch()
        extracted = await read(ranked[0]['candidate']['url'], 'policy', None,
                               host_ctx=read_host(), fetch_port=port)
        self.assertEqual(extracted.status, 'ok')
        self.assertEqual(len(port.calls), 1)
        self.assertEqual(extracted.data['items'][0]['locator']['kind'], 'paragraph')
        self.assertFalse(discovery.data['body_read'])
        self.assertEqual(discovery.evidence_refs, ())

    async def test_cached_discovery_revocation_fences_reads_and_late_puts(self):
        ctx = host([FakeProvider('a')])
        discovery = await SearchService(ctx['providers']).search('policy', None, None, None,
            host_ctx=ctx, mode='coverage')
        cache = EvidenceCache(hmac_key=b'synthetic-q-key')
        key = cache.make_key(owner=ctx['owner_ref'], auth_scope=ctx['scope'], source='a',
            revision='r1', parser_version='Q', model_version='none', language='en', query='policy')
        cache.put(key, discovery.to_dict(), owner=ctx['owner_ref'], auth_scope=ctx['scope'])
        with self.assertRaises(PermissionError):
            cache.get(key, owner='other', auth_scope=ctx['scope'])
        cache.invalidate(owner=ctx['owner_ref'])
        self.assertIsNone(cache.get(key, owner=ctx['owner_ref'], auth_scope=ctx['scope']))
        with self.assertRaises(PermissionError):
            cache.put(key, discovery.to_dict(), owner=ctx['owner_ref'], auth_scope=ctx['scope'])
