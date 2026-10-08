"""Offline native API pages through injected bounded transport; no live claims."""
import asyncio
import json
from pathlib import Path
import unittest

from adapters.web_search.transport import HTTPResponse
from adapters.search_evidence.tests.fakes import host, HTTPError

FIXTURES = Path(__file__).parent / 'fixtures' / 'academic'


class Transport:
    def __init__(self, body, *, status=200, error=None, after=None):
        self.body = json.dumps(body).encode() if isinstance(body, dict) else body
        self.status, self.error, self.after = status, error, after
        self.calls = []

    async def get(self, url, **kwargs):
        self.calls.append(dict(url=url, **kwargs))
        if self.after:
            self.after()
        if self.error:
            raise self.error
        return HTTPResponse(self.status, {'content-type': 'application/json'}, self.body)


class AcademicTests(unittest.IsolatedAsyncioTestCase):
    def classes(self):
        from adapters.search_evidence.providers.openalex import OpenAlexProvider
        from adapters.search_evidence.providers.crossref import CrossrefProvider
        return OpenAlexProvider, CrossrefProvider

    def fixture(self, name):
        return json.loads((FIXTURES / (name + '.json')).read_text())

    async def call(self, cls, http, *, cursor=None, cancel=None, freshness=None, scope=None, budget=None):
        ctx = host()
        bindings = dict(ctx['budget'], owner_ref=ctx['owner_ref'], task_ref=ctx['task_ref'])
        if cursor is not None:
            bindings['cursor'] = cursor
        return await cls(http).search('synthetic & query', scope or {'access': 'public'}, freshness,
                                      budget if budget is not None else bindings, cancel=cancel)

    async def test_pages_preserve_source_doi_rank_cursor_and_do_not_read_bodies(self):
        for cls in self.classes():
            http = Transport(self.fixture(cls.name))
            reply = await self.call(cls, http, budget=dict(host()['budget'], max_results=1))
            self.assertEqual(reply.status, 'ok')
            self.assertEqual(reply.data['cursor'], 'next+/=')
            row = reply.data['candidates'][0]
            self.assertEqual(row['doi'], '10.1234/synthetic')
            self.assertEqual(row['rank'], 1)
            self.assertEqual(row['page_or_cursor'], '*')
            self.assertTrue(row['source_id'])
            self.assertFalse(reply.data['body_read'])
            self.assertEqual(reply.evidence_refs, ())
            self.assertEqual(len(http.calls), 1)
            request = http.calls[0]
            self.assertEqual(request['params']['cursor'], '*')
            self.assertEqual(request['timeout_s'], 10)
            self.assertEqual(request['max_bytes'], 200000)
            self.assertIn('synthetic & query', request['params'].values())
            self.assertNotIn('Authorization', request['headers'])

    async def test_resume_cursor_is_forwarded_as_data(self):
        for cls in self.classes():
            http = Transport(self.fixture(cls.name))
            reply = await self.call(cls, http, cursor='next+/=')
            self.assertEqual(http.calls[0]['params']['cursor'], 'next+/=')
            self.assertEqual(reply.data['candidates'][0]['page_or_cursor'], 'next+/=')

    async def test_auth_rate_and_server_statuses_are_not_empty_and_do_not_leak(self):
        for cls in self.classes():
            for status, code in [(401, 'needs_authorization'), (403, 'needs_authorization'),
                                 (429, 'rate_limited'), (503, 'http_error')]:
                with self.subTest(provider=cls.name, status=status):
                    reply = await self.call(cls, Transport(b'private-provider-error', status=status))
                    self.assertEqual(reply.status, 'needs_authorization' if status in (401, 403) else 'unavailable')
                    self.assertEqual(reply.gaps[0]['code'], code)
                    self.assertNotIn('private-provider-error', str(reply.to_dict()))

    async def test_thrown_auth_timeout_and_transport_failures(self):
        for cls in self.classes():
            for error, code in [(HTTPError(401), 'needs_authorization'), (HTTPError(429), 'rate_limited'),
                                 (TimeoutError('secret'), 'timeout'), (OSError('secret'), 'transport_failed')]:
                reply = await self.call(cls, Transport(b'', error=error))
                self.assertEqual(reply.gaps[0]['code'], code)
                self.assertNotIn('secret', str(reply.to_dict()))

    async def test_empty_only_for_valid_explicit_terminal_page(self):
        for cls in self.classes():
            body = ({'meta': {'count': 0, 'next_cursor': None}, 'results': []} if cls.name == 'openalex'
                    else {'status': 'ok', 'message': {'total-results': 0, 'items': []}})
            reply = await self.call(cls, Transport(body))
            self.assertEqual(reply.status, 'empty')
            self.assertIsNone(reply.data)
            for broken in ({}, b'bad json', dict(body, error='provider_error')):
                unknown = await self.call(cls, Transport(broken))
                self.assertEqual(unknown.status, 'unavailable')

    async def test_crossref_empty_cursor_page_is_terminal_even_with_repeated_cursor(self):
        _, cls = self.classes()
        reply = await self.call(cls, Transport({'status': 'ok', 'message': {
            'total-results': 99, 'items': [], 'next-cursor': 'same'}}), cursor='same')
        self.assertEqual(reply.status, 'empty')

    async def test_openalex_missing_cursor_cannot_claim_coverage(self):
        cls, _ = self.classes()
        body = self.fixture(cls.name)
        del body['meta']['next_cursor']
        reply = await self.call(cls, Transport(body))
        self.assertEqual(reply.status, 'partial')
        self.assertIn('pagination_unconfirmed', [g['code'] for g in reply.gaps])

    async def test_invalid_rows_keep_valid_rows_and_partial_gap(self):
        for cls in self.classes():
            body = self.fixture(cls.name)
            rows = body['results'] if cls.name == 'openalex' else body['message']['items']
            rows.insert(0, {'id': 'bad'})
            reply = await self.call(cls, Transport(body))
            self.assertEqual(reply.status, 'partial')
            self.assertEqual(len(reply.data['candidates']), 1)
            self.assertEqual(reply.data['candidates'][0]['rank'], 2)
            self.assertTrue(reply.gaps)

    async def test_all_bad_rows_filtered_domains_and_bad_cursor_never_empty(self):
        for cls in self.classes():
            body = self.fixture(cls.name)
            if cls.name == 'openalex':
                body['results'] = [{'id': 'bad'}]
            else:
                body['message']['items'] = [{'DOI': None}]
            reply = await self.call(cls, Transport(body))
            self.assertNotEqual(reply.status, 'empty')
            filtered = await self.call(cls, Transport(self.fixture(cls.name)),
                                       scope={'access': 'public', 'allowed_domains': ['elsewhere.org']})
            self.assertNotEqual(filtered.status, 'empty')
            malformed = self.fixture(cls.name)
            if cls.name == 'openalex':
                malformed['meta']['next_cursor'] = {'evil': 'url'}
            else:
                malformed['message']['next-cursor'] = {'evil': 'url'}
            reply = await self.call(cls, Transport(malformed))
            self.assertEqual(reply.status, 'partial')
            self.assertIsNone(reply.data['cursor'])

    async def test_body_limit_and_invalid_json_do_not_pretend_absence(self):
        for cls in self.classes():
            for body in (b'x' * 200001, b'[]', b'{"x": NaN}', b'not json'):
                reply = await self.call(cls, Transport(body))
                self.assertEqual(reply.status, 'unavailable')

    async def test_cancel_and_missing_transport_or_budget_do_not_call(self):
        event = asyncio.Event()
        event.set()
        for cls in self.classes():
            http = Transport(self.fixture(cls.name))
            reply = await self.call(cls, http, cancel=event)
            self.assertEqual(reply.gaps[0]['code'], 'cancelled')
            self.assertEqual(http.calls, [])
            unknown = await self.call(cls, None)
            self.assertEqual(unknown.gaps[0]['code'], 'transport_unconfigured')
            unknown = await self.call(cls, http, budget={'provider_requests': 0})
            self.assertEqual(unknown.status, 'unavailable')
            self.assertEqual(http.calls, [])

    async def test_cancel_after_inflight_page_retains_results_as_partial(self):
        for cls in self.classes():
            event = asyncio.Event()
            reply = await self.call(cls, Transport(self.fixture(cls.name), after=event.set), cancel=event)
            self.assertEqual(reply.status, 'partial')
            self.assertTrue(reply.data['candidates'])
            self.assertIn('cancelled', [g['code'] for g in reply.gaps])

    async def test_freshness_unverified_and_native_timeout_is_enforced(self):
        class Slow(Transport):
            async def get(self, *args, **kwargs):
                await asyncio.sleep(1)
        for cls in self.classes():
            reply = await self.call(cls, Transport(self.fixture(cls.name)), freshness={'since': '2026-10-01'})
            self.assertEqual(reply.status, 'partial')
            self.assertIn('freshness_unverified', [g['code'] for g in reply.gaps])
            reply = await self.call(cls, Slow(b''), budget=dict(host()['budget'], timeout_s=.01))
            self.assertEqual(reply.gaps[0]['code'], 'timeout')

    async def test_crossref_short_page_terminates_without_another_request(self):
        _, cls = self.classes()
        from adapters.search_evidence.service import SearchService
        from .fakes import FakeProvider
        http = Transport(self.fixture(cls.name))
        ctx = host([cls(http), FakeProvider('later')], requests=2)
        ctx['scope'] = {'access': 'public'}
        reply = await SearchService(ctx['providers']).search('synthetic', None, None, None,
            host_ctx=ctx, mode='coverage')
        self.assertEqual(len(http.calls), 1)
        self.assertEqual(len(ctx['providers'][1].calls), 1)
        self.assertEqual(reply.status, 'ok')

    async def test_crossref_full_page_missing_cursor_is_partial(self):
        _, cls = self.classes()
        body = self.fixture(cls.name)
        del body['message']['next-cursor']
        reply = await self.call(cls, Transport(body), budget=dict(host()['budget'], max_results=1))
        self.assertEqual(reply.status, 'partial')
        self.assertIn('pagination_unconfirmed', [g['code'] for g in reply.gaps])
