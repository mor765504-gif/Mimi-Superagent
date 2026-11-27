"""Q mode/provenance/resume regressions through the real composition service."""
import asyncio
import unittest

from adapters.capability_contracts import CapabilityResult
from adapters.search_evidence import service
from .fakes import FakeProvider, candidate, host, result


def page(cursor=None, *, rows=None, status='ok', gaps=()):
    return CapabilityResult(status, {'candidates': rows if rows is not None else [candidate()],
                                      'cursor': cursor}, (), gaps, (), None)


class SearchModeTests(unittest.IsolatedAsyncioTestCase):
    async def search(self, providers, *, mode='lookup', continuation=None, ctx=None, query='synthetic'):
        return await service.SearchService(providers).search(query, None, None, None,
            host_ctx=ctx or host(), mode=mode, continuation=continuation)

    async def test_lookup_stops_but_coverage_runs_later_provider(self):
        for mode, counts in [('lookup', [1, 0]), ('coverage', [1, 1])]:
            a, b = FakeProvider('a'), FakeProvider('b')
            reply = await self.search([a, b], mode=mode)
            self.assertEqual([len(a.calls), len(b.calls)], counts)
            self.assertEqual(reply.status, 'ok')

    async def test_coverage_retains_noisy_partial_and_later_success(self):
        a = FakeProvider('a', page(status='partial', gaps=({'code': 'noisy'},)))
        b = FakeProvider('b')
        reply = await self.search([a, b], mode='coverage')
        self.assertEqual(len(b.calls), 1)
        self.assertEqual(reply.status, 'partial')
        self.assertEqual(len(reply.data['occurrences']), 2)

    async def test_cancel_after_success_prevents_later_call(self):
        cancel = asyncio.Event()
        a = FakeProvider('a', after=cancel.set)
        b = FakeProvider('b')
        reply = await self.search([a, b], mode='coverage', ctx=host(cancel=cancel))
        self.assertEqual([len(a.calls), len(b.calls)], [1, 0])
        self.assertEqual(reply.status, 'partial')
        self.assertEqual(reply.data['continuation']['provider'], 'b')

    async def test_budget_and_resume_bound_to_exact_query_mode_and_provider(self):
        a, b = FakeProvider('a'), FakeProvider('b')
        reply = await self.search([a, b], mode='coverage', ctx=host(requests=1))
        token = reply.data['continuation']
        self.assertEqual(set(token), {'query_digest', 'mode', 'provider_index', 'provider', 'cursor'})
        self.assertEqual([len(a.calls), len(b.calls)], [1, 0])
        for query, mode, changed in [('other', 'coverage', {}), ('synthetic', 'lookup', {}),
                                      ('synthetic', 'coverage', {'provider': 'a'}),
                                      ('synthetic', 'coverage', {'provider_index': True}),
                                      ('synthetic', 'coverage', {'cursor': {'owner_ref': 'evil'}}),
                                      ('synthetic', 'coverage', {'extra': 'evil'})]:
            rejected = await self.search([a, b], query=query, mode=mode,
                                         continuation=dict(token, **changed))
            self.assertEqual(rejected.status, 'unavailable')
            self.assertEqual([len(a.calls), len(b.calls)], [1, 0])
        resumed = await self.search([a, b], mode='coverage', continuation=token)
        self.assertEqual(len(b.calls), 1)
        self.assertEqual(resumed.status, 'ok')

    async def test_zero_budget_and_precancel_make_no_calls(self):
        event = asyncio.Event()
        event.set()
        for ctx in (host(requests=0), host(cancel=event)):
            p = FakeProvider('p')
            reply = await self.search([p], mode='coverage', ctx=ctx)
            self.assertEqual(p.calls, [])
            self.assertEqual(reply.status, 'partial')

    async def test_invalid_mode_fails_before_calls(self):
        p = FakeProvider('p')
        reply = await self.search([p], mode='research')
        self.assertEqual(reply.status, 'unavailable')
        self.assertEqual(p.calls, [])

    async def test_duplicate_work_keeps_provider_page_rank_and_observation(self):
        row = dict(candidate(), source_id='doi:10.1234/synthetic', doi='10.1234/synthetic',
                   page_or_cursor='page-2', rank=7)
        a = FakeProvider('a', page(rows=[row, row]))
        b = FakeProvider('b', page(rows=[dict(row, page_or_cursor='page-3')]))
        reply = await self.search([a, b], mode='coverage')
        occurrences = reply.data['occurrences']
        self.assertEqual(len(occurrences), 2)  # exact duplicate removed, discovery retained
        self.assertEqual([o['provider'] for o in occurrences], ['a', 'b'])
        self.assertEqual([o['page_or_cursor'] for o in occurrences], ['page-2', 'page-3'])
        self.assertEqual([o['rank'] for o in occurrences], [7, 7])
        self.assertEqual([o['source_id'] for o in occurrences], ['doi:10.1234/synthetic'] * 2)
        for o in occurrences:
            self.assertEqual(o['observed_at'], row['retrieved_at'])
            self.assertEqual(set(o), {'provider', 'query_digest', 'source_id', 'url', 'title',
                                     'snippet', 'page_or_cursor', 'rank', 'observed_at'})

    async def test_coverage_paginates_with_call_budget_and_resume(self):
        class Paged(FakeProvider):
            async def search(self, *args, **kwargs):
                await super().search(*args, **kwargs)
                cursor = self.calls[-1]['budget'].get('cursor')
                return page('next' if cursor is None else None,
                            rows=[dict(candidate(), page_or_cursor=cursor or '*')])
        p, b = Paged('paged'), FakeProvider('b')
        first = await self.search([p, b], mode='coverage', ctx=host(requests=1))
        token = first.data['continuation']
        self.assertEqual((token['provider'], token['cursor']), ('paged', 'next'))
        second = await self.search([p, b], mode='coverage', continuation=token)
        self.assertEqual(p.calls[1]['budget']['cursor'], 'next')
        self.assertEqual(len(b.calls), 1)
        self.assertIsNone(second.data['continuation'])
        self.assertEqual([o['page_or_cursor'] for o in second.data['occurrences']], ['next', None])

    async def test_repeated_or_malformed_cursor_does_not_loop_or_block_later_provider(self):
        for cursor in ('*', {'untrusted': 'cursor'}):
            a = FakeProvider('a', page(cursor))
            b = FakeProvider('b')
            reply = await self.search([a, b], mode='coverage', ctx=host(requests=5))
            self.assertLessEqual(len(a.calls), 2)
            self.assertEqual(len(b.calls), 1)
            self.assertEqual(reply.status, 'partial')

    async def test_empty_page_with_cursor_cannot_claim_empty(self):
        a = FakeProvider('a', page('next', rows=[], status='partial'))
        reply = await self.search([a], mode='coverage', ctx=host(requests=1))
        self.assertEqual(reply.status, 'partial')
        self.assertEqual(reply.data['continuation']['cursor'], 'next')

    async def test_task_cancel_propagates_in_coverage(self):
        a, b = FakeProvider('a', error=asyncio.CancelledError()), FakeProvider('b')
        with self.assertRaises(asyncio.CancelledError):
            await self.search([a, b], mode='coverage')
        self.assertEqual(b.calls, [])

    async def test_star_cursor_echo_fails_immediately_on_first_call(self):
        a = FakeProvider('a', page('*'))
        b = FakeProvider('b')
        reply = await self.search([a, b], mode='coverage', ctx=host(requests=5))
        self.assertEqual(len(a.calls), 1)
        self.assertEqual(len(b.calls), 1)
        self.assertTrue(any(g.get('provider') == 'a' and g.get('code') == 'cursor_repeated' for g in reply.gaps))

    async def test_cross_call_cursor_cycle_broken_and_advances_provider(self):
        class CyclingProvider(FakeProvider):
            def __init__(self, name, seq):
                super().__init__(name)
                self.seq = seq

            async def search(self, *args, **kwargs):
                await super().search(*args, **kwargs)
                nxt = self.seq[(len(self.calls) - 1) % len(self.seq)]
                return page(nxt)

        cyc = CyclingProvider('cyc', ['c1', 'c2'])
        nxt_p = FakeProvider('next_p')
        tok = None
        caught = False
        for _ in range(5):
            r = await self.search([cyc, nxt_p], mode='coverage', ctx=host(requests=1), continuation=tok)
            tok = r.data['continuation']
            if any(g.get('provider') == 'cyc' and g.get('code') == 'cursor_repeated' for g in r.gaps):
                caught = True
                break
        self.assertTrue(caught)
        self.assertEqual(len(cyc.calls), 3)
        self.assertIsNotNone(tok)
        self.assertEqual(tok['provider'], 'next_p')
        self.assertIsNone(tok['cursor'])
        # Resuming after cycle guard invokes next_p cleanly.
        final = await self.search([cyc, nxt_p], mode='coverage', ctx=host(requests=1), continuation=tok)
        self.assertEqual(len(nxt_p.calls), 1)
        self.assertEqual(final.status, 'ok')
        self.assertIsNone(final.data['continuation'])

    async def test_invalid_visited_cursor_digests_rejected_before_provider_call(self):
        a, b = FakeProvider('a', page('c1')), FakeProvider('b')
        first = await self.search([a, b], mode='coverage', ctx=host(requests=1))
        token = first.data['continuation']
        self.assertIn('visited_cursor_digests', token)
        for bad_digests in (
            ['not-a-valid-hex-digest'],
            ['0' * 32] * 65,
            [{'owner_ref': 'evil'}],
            'deadbeef' * 4,
        ):
            rejected = await self.search(
                [a, b], mode='coverage', ctx=host(requests=2),
                continuation=dict(token, visited_cursor_digests=bad_digests),
            )
            self.assertEqual(rejected.status, 'unavailable')
            self.assertEqual(rejected.gaps[0]['code'], 'invalid_continuation')
        self.assertEqual(len(a.calls), 1)
        self.assertEqual(len(b.calls), 0)
