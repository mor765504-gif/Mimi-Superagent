import asyncio
import base64
import json
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from assisthub_core.store import Store
from assisthub_core.research.service import ResearchService
from adapters.public_research.contracts import ExecutionResult, FakeExecutionPort
from adapters.public_research.web import WebAdapter
from adapters.public_research.github import GitHubAdapter
from adapters.public_research.service import PublicResearchService
from adapters.public_research.mcp_server import ResearchMCPServer

class FakeHTTP:
    def __init__(self, *bodies):
        self.bodies, self.calls = list(bodies), []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        value = self.bodies.pop(0)
        if isinstance(value, Exception):
            raise value
        return value if hasattr(value, 'status') else SimpleNamespace(status=200, body=value)


def repo(private=False):
    return {'full_name': 'org/project', 'private': private, 'default_branch': 'main'}


def file_data(text='hello', path='dir/file.txt'):
    raw = text.encode()
    return {'type': 'file', 'encoding': 'base64', 'size': len(raw), 'path': path,
            'sha': 'blob-sha', 'content': base64.b64encode(raw).decode()}


def answer(request):
    return ExecutionResult(request.execution_id, 'ok',
        {'claims': [{'claim': 'Version reported as 3', 'source_ids': ['s'], 'qualification': 'observed'}]},
        ({'source_id': 's', 'url': 'https://docs.example.org/releases', 'locator': '#v3',
          'verification_level': 'excerpt_matched'},), usage_refs=('usage-attempt',))


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def test_languages_sources_budget_and_private_context(self):
        fake = FakeExecutionPort(answer)
        web = WebAdapter(fake)
        for q in ('当前版本是什么？', 'What is the current version?'):
            result = await web.research('e', {'question': q, 'language_policy': 'preserve_query'})
            self.assertEqual(q, fake.requests[-1].input_payload['question'])
            self.assertEqual(3, fake.requests[-1].budget['model_requests'])
            self.assertEqual('#v3', result['sources'][0]['locator'])
            self.assertEqual('source_linked', result['sources'][0]['verification_level'])
            self.assertEqual('reported', result['claims'][0]['qualification'])
            self.assertEqual(['usage-attempt'], result['usage_refs'])
        for field in ('owner', 'profile', 'request_key', 'material_ref', 'chat', 'source_refs'):
            with self.assertRaises(ValueError):
                await web.research('e', {'question': 'q', field: 'secret'})
        self.assertEqual(2, len(fake.requests))

    async def test_domain_policy_and_unknown(self):
        web = WebAdapter(FakeExecutionPort(answer))
        result = await web.research('e', {'question': 'q', 'allowed_domains': ['elsewhere.org']})
        self.assertEqual('unknown', result['status'])
        self.assertEqual([], result['claims'][0]['source_ids'])
        self.assertEqual('unresolved', result['claims'][0]['qualification'])
        result = await web.research('e', {'question': 'q', 'allowed_domains': ['example.org']})
        self.assertEqual('ok', result['status'])
        empty = WebAdapter(FakeExecutionPort(lambda r: ExecutionResult(r.execution_id, 'ok')))
        self.assertEqual('unknown', (await empty.research('e', {'question': 'q'}))['status'])

    async def test_conflicts_partial_and_unverified_claim(self):
        def response(r):
            a = answer(r)
            return ExecutionResult(r.execution_id, 'ok', {'claims': list(a.payload['claims']) + [{'claim': 'unsupported'}],
                                                         'conflicts': ['conflicting versions']}, a.sources)
        result = await WebAdapter(FakeExecutionPort(response)).research('e', {'question': 'q'})
        self.assertEqual('partial', result['status'])
        self.assertIn('conflicting_evidence', result['coverage']['gaps'])
        self.assertEqual('unresolved', result['claims'][-1]['qualification'])

    async def test_malformed_evidence_keeps_usage_unknown(self):
        fake = FakeExecutionPort(lambda r: ExecutionResult(r.execution_id, 'ok', {'claims': [None]}, usage_refs=('attempt',)))
        result = await WebAdapter(fake).research('e', {'question': 'q'})
        self.assertEqual('unknown', result['status'])
        self.assertEqual(['attempt'], result['usage_refs'])

    async def test_fetch_port_and_private_url(self):
        class Pages:
            async def fetch_public_text(self, url, **limits):
                return {'url': url, 'text': 'release 3'}
        web = WebAdapter(None, Pages())
        result = await web.fetch_public_text('https://example.org/page')
        self.assertEqual('excerpt_matched', result['source']['verification_level'])
        for url in ('http://127.0.0.1', 'http://localhost', 'file:///etc/passwd', 'https://user:pass@example.org'):
            with self.assertRaises(ValueError):
                await web.fetch_public_text(url)


class GitHubTests(unittest.TestCase):
    def test_exact_ref_and_path_encoding(self):
        path, ref = 'dir/中文 ?#.txt', 'feature/a &b#c'
        http = FakeHTTP(repo(), file_data(path=path))
        result = GitHubAdapter(http, environ={}).read_file('org/project', path, ref)
        self.assertEqual('ok', result['status'])
        url = http.calls[-1][0]
        self.assertEqual([ref], parse_qs(urlsplit(url).query)['ref'])
        self.assertIn('%E4%B8%AD', url)
        self.assertIn('%3F%23', url)
        self.assertEqual(ref, result['sources'][0]['ref'])
        self.assertEqual('excerpt_matched', result['sources'][0]['verification_level'])

    def test_pagination_and_no_matches(self):
        http = FakeHTTP({'items': [repo()], 'total_count': 21, 'incomplete_results': False},
                        {'items': [], 'total_count': 0, 'incomplete_results': False})
        github = GitHubAdapter(http, environ={})
        result = github.search_repositories('中文 & tool', 1, 20)
        self.assertEqual(2, result['next_page'])
        self.assertEqual('partial', result['status'])
        self.assertEqual(['中文 & tool is:public'], parse_qs(urlsplit(http.calls[0][0]).query)['q'])
        self.assertEqual('unknown', github.search_repositories('missing', 2)['status'])
        self.assertEqual(['2'], parse_qs(urlsplit(http.calls[1][0]).query)['page'])

    def test_allowlist_and_private_visibility(self):
        http = FakeHTTP(repo(True), repo(True))
        github = GitHubAdapter(http, allowlist=['org/project'], environ={'GITHUB_TOKEN': 'fake-token'})
        with self.assertRaises(PermissionError):
            github.read_repository('other/private', 'owned')
        self.assertEqual([], http.calls)
        self.assertEqual('ok', github.read_repository('org/project', 'owned')['status'])
        self.assertEqual('Bearer fake-token', http.calls[0][1]['headers']['Authorization'])
        self.assertEqual('unknown', github.read_repository('org/project', 'public')['status'])
        self.assertNotIn('Authorization', http.calls[-1][1]['headers'])
        with self.assertRaises(PermissionError):
            github.search_repositories('private', scope='owned')

    def test_cancellation_between_metadata_and_file(self):
        http = FakeHTTP(repo())
        result = GitHubAdapter(http, environ={}).read_file(
            'org/project', 'dir/file.txt', 'v3', is_cancelled=lambda: bool(http.calls))
        self.assertEqual(['cancelled'], result['coverage_gaps'])
        self.assertEqual(1, len(http.calls))

    def test_binary_large_missing_size_errors(self):
        bads = [dict(file_data(), size=300001), file_data('\x00'), dict(file_data(), encoding='none'),
                dict(file_data(), content='invalid!'), dict(file_data(), size=None), dict(file_data(), path='wrong')]
        for data in bads:
            with self.subTest(data=data):
                result = GitHubAdapter(FakeHTTP(repo(), data), environ={}).read_file('org/project', 'dir/file.txt', 'tag/v3')
                self.assertEqual('unknown', result['status'])
                self.assertIn('unsupported', result)
        for value in (TimeoutError(), SimpleNamespace(status=403, body={}), SimpleNamespace(status=429, body={})):
            http = FakeHTTP(value)
            self.assertEqual('unknown', GitHubAdapter(http, environ={}).read_repository('org/project')['status'])
            self.assertEqual(1, len(http.calls))


class MCPIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.network = patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden'))
        self.network.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'core.db', Path(self.tmp.name) / 'blobs')
        self.core = ResearchService(self.store, 'hidden-owner', 'hidden-profile')
        def respond(r):
            self.assertFalse(self.store.conn.in_transaction)
            return answer(r)
        self.fake = FakeExecutionPort(respond)
        self.http = FakeHTTP(repo(True), file_data())
        self.service = PublicResearchService(self.core, WebAdapter(self.fake), GitHubAdapter(self.http, ['org/project'], environ={}))
        self.mcp = ResearchMCPServer(self.service)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()
        self.network.stop()

    async def call(self, name, args, key='trusted-message'):
        return await self.mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                      'params': {'name': name, 'arguments': args}}, request_key=key)

    def data(self, reply):
        return json.loads(reply['result']['content'][0]['text'])

    async def test_tools_smoke_repeat_get_duplicate_no_extra_usage(self):
        listing = await self.mcp.handle({'id': 0, 'method': 'tools/list'})
        self.assertEqual(3, len(listing['result']['tools']))
        reply = await self.call('research_public', {'question': 'current release'})
        result = self.data(reply)
        same = self.data(await self.call('get_research_result', {'execution_id': result['execution_id']}, None))
        duplicate = self.data(await self.call('research_public', {'question': 'current release'}))
        self.assertEqual(result, same)
        self.assertEqual(result, duplicate)
        self.assertEqual(1, len(self.fake.requests))
        serialized = json.dumps(reply)
        for private in ('hidden-owner', 'hidden-profile', 'trusted-message', 'request_key', 'material_ref'):
            self.assertNotIn(private, serialized)

    async def test_inflight_duplicate_does_not_start_second_provider(self):
        started, release = asyncio.Event(), asyncio.Event()
        class SlowPort:
            calls = 0
            async def execute(inner, request):
                inner.calls += 1
                started.set()
                await release.wait()
                return answer(request)
        slow = SlowPort()
        self.service.web = WebAdapter(slow)
        task = asyncio.create_task(self.call('research_public', {'question': 'q'}))
        await started.wait()
        duplicate = self.data(await self.call('research_public', {'question': 'q'}))
        self.assertEqual(['running'], duplicate['coverage']['gaps'])
        release.set()
        self.assertEqual('ok', self.data(await task)['status'])
        self.assertEqual(1, slow.calls)

    async def test_owned_file_never_forwarded_to_web(self):
        result = self.data(await self.call('inspect_github', {'repo': 'org/project', 'path': 'dir/file.txt', 'ref': 'v3', 'scope': 'owned'}))
        self.assertEqual('hello', result['files'][0]['text'])
        self.assertEqual([], self.fake.requests)

    async def test_ingress_scope_and_argument_rejection(self):
        self.assertIn('error', await self.call('research_public', {'question': 'q'}, None))
        self.assertIn('error', await self.call('research_public', {'question': 'q', 'request_key': 'forged'}))
        result = self.data(await self.call('research_public', {'question': 'q'}))
        other = ResearchMCPServer(PublicResearchService(ResearchService(self.store, 'other', 'hidden-profile'), None, None))
        denied = await other.handle({'id': 2, 'method': 'tools/call', 'params': {'name': 'get_research_result', 'arguments': {'execution_id': result['execution_id']}}})
        self.assertIn('error', denied)

    async def test_cancellation_during_execution_discards_result(self):
        def cancel(r):
            self.core.cancel_research_request(r.execution_id)
            return answer(r)
        self.fake.respond = cancel
        result = self.data(await self.call('research_public', {'question': 'q'}))
        self.assertEqual('unknown', result['status'])
        self.assertEqual(['cancelled'], result['coverage']['gaps'])
        self.assertEqual(0, self.store.conn.execute('SELECT count(*) FROM research_results').fetchone()[0])
        refs = self.store.conn.execute('SELECT usage_refs_json FROM research_attempt_usage').fetchone()[0]
        self.assertEqual(['usage-attempt'], json.loads(refs))

    async def test_crash_after_create_recovers_original_id_after_restart(self):
        from adapters.public_research.web import public_arguments
        eid = self.core.create_research_request(
            'research_public', 'trusted-message', public_arguments({'question': 'q'}))['execution_id']
        self.store.close()
        self.store = Store(Path(self.tmp.name) / 'core.db', Path(self.tmp.name) / 'blobs')
        self.core = ResearchService(self.store, 'hidden-owner', 'hidden-profile')
        self.service.persistence = self.core
        result = self.data(await self.call('research_public', {'question': 'q'}))
        self.assertEqual('ok', result['status'])
        self.assertEqual(eid, result['execution_id'])
        self.assertEqual([eid], [r.execution_id for r in self.fake.requests])
        self.assertEqual(result, self.data(await self.call('research_public', {'question': 'q'})))
        self.assertEqual(1, len(self.fake.requests))
        row = self.store.conn.execute('SELECT generation, request_key FROM research_requests').fetchone()
        self.assertEqual((1, 'trusted-message'), tuple(row))

    async def test_running_crash_never_replays_or_overwrites_unknown_usage(self):
        from adapters.public_research.web import public_arguments
        for refs in (None, [], ['original-usage']):
            with self.subTest(refs=refs):
                key = 'crashed-' + str(refs)
                eid = self.core.create_research_request(
                    'research_public', key, public_arguments({'question': 'q'}))['execution_id']
                attempt = self.core.begin_attempt(eid)
                if refs is not None:
                    self.core.record_usage_refs(eid, usage_refs=refs, **attempt)
                before = tuple(self.store.conn.execute(
                    'SELECT * FROM research_attempt_usage WHERE execution_id=?', (eid,)).fetchone())
                self.store.close()
                self.store = Store(Path(self.tmp.name) / 'core.db', Path(self.tmp.name) / 'blobs')
                self.core = ResearchService(self.store, 'hidden-owner', 'hidden-profile')
                self.service.persistence = self.core
                for _ in range(2):
                    result = self.data(await self.call('research_public', {'question': 'q'}, key))
                    self.assertEqual(eid, result['execution_id'])
                    self.assertEqual('unknown', result['status'])
                    self.assertEqual(['running'], result['unknowns'])
                    self.assertNotIn('usage_refs', result)
                self.assertEqual([], self.fake.requests)
                self.assertTrue(self.core.attempt_active(eid, **attempt))
                after = tuple(self.store.conn.execute(
                    'SELECT * FROM research_attempt_usage WHERE execution_id=?', (eid,)).fetchone())
                self.assertEqual(before, after)

    async def test_pending_generation_cas_loser_never_calls_provider(self):
        from adapters.public_research.web import public_arguments
        eid = self.core.create_research_request(
            'research_public', 'trusted-message', public_arguments({'question': 'q'}))['execution_id']
        begin = self.core.begin_attempt
        winner = []
        def race(execution_id, expected_generation=0):
            winner.append(begin(execution_id, expected_generation))
            return begin(execution_id, expected_generation)
        with patch.object(self.core, 'begin_attempt', side_effect=race) as claim:
            result = self.data(await self.call('research_public', {'question': 'q'}))
        self.assertEqual(1, claim.call_count)
        self.assertEqual('unknown', result['status'])
        self.assertEqual([], self.fake.requests)
        self.assertTrue(self.core.attempt_active(eid, **winner[0]))

    async def test_cancelled_pending_and_completed_unknown_never_replay(self):
        from adapters.public_research.web import public_arguments
        for state in ('cancelled', 'complete'):
            eid = self.core.create_research_request(
                'research_public', state, public_arguments({'question': 'q'}))['execution_id']
            if state == 'cancelled':
                self.core.cancel_research_request(eid)
                expected = self.core.read_research_result(eid)
            else:
                attempt = self.core.begin_attempt(eid)
                expected = {'execution_id': eid, 'status': 'unknown', 'unknowns': ['running']}
                self.core.record_research_result(eid, result=expected, **attempt)
            result = self.data(await self.call('research_public', {'question': 'q'}, state))
            # A completed UNKNOWN is a saved result, even if its unknowns happen
            # to mention running. It must remain byte-for-byte equivalent.
            self.assertEqual(expected, result)
        self.assertEqual([], self.fake.requests)

    async def test_pending_recovery_retains_input_and_current_authority_checks(self):
        from adapters.public_research.web import public_arguments
        eid = self.core.create_research_request(
            'research_public', 'trusted-message', public_arguments({'question': 'q'}))['execution_id']
        self.assertIn('error', await self.call('research_public', {'question': 'q'}, None))
        self.assertIn('error', await self.call('research_public', {'question': 'changed'}))
        self.assertEqual([], self.fake.requests)
        row = self.store.conn.execute('SELECT state, generation FROM research_requests WHERE execution_id=?', (eid,)).fetchone()
        self.assertEqual(('pending', 0), tuple(row))
        result = self.data(await self.call('research_public', {'question': 'q'}))
        self.assertEqual(eid, result['execution_id'])
        self.assertEqual('ok', result['status'])

    async def test_pending_owned_github_rechecks_authorization(self):
        from adapters.public_research.service import github_arguments
        args = {'repo': 'org/project', 'scope': 'owned'}
        eid = self.core.create_research_request(
            'inspect_github', 'trusted-message', github_arguments(args))['execution_id']
        self.service.github = GitHubAdapter(self.http, allowlist=[], environ={})
        result = self.data(await self.call('inspect_github', args))
        self.assertEqual(eid, result['execution_id'])
        self.assertEqual('unknown', result['status'])
        self.assertEqual([], self.http.calls)
        self.assertEqual([], self.fake.requests)

    async def test_provider_crash_windows_preserve_original_attempt_without_replay(self):
        for crash_stage in ('after_provider_call', 'after_usage_write'):
            with self.subTest(crash_stage=crash_stage):
                def crash_after_call(request):
                    raise RuntimeError('isolated fixture crash after provider call')
                self.fake.respond = crash_after_call if crash_stage == 'after_provider_call' else answer
                if crash_stage == 'after_usage_write':
                    with patch.object(self.core, 'record_research_result',
                                      side_effect=RuntimeError('isolated fixture crash before result')):
                        with self.assertRaises(RuntimeError):
                            await self.call('research_public', {'question': 'q'}, crash_stage)
                else:
                    with self.assertRaises(RuntimeError):
                        await self.call('research_public', {'question': 'q'}, crash_stage)
                eid = self.fake.requests[-1].execution_id
                before = tuple(self.store.conn.execute(
                    'SELECT * FROM research_attempt_usage WHERE execution_id=?', (eid,)).fetchone())
                self.assertEqual(None if crash_stage == 'after_provider_call' else '["usage-attempt"]', before[-1])
                calls = len(self.fake.requests)
                self.store.close()
                self.store = Store(Path(self.tmp.name) / 'core.db', Path(self.tmp.name) / 'blobs')
                self.core = ResearchService(self.store, 'hidden-owner', 'hidden-profile')
                self.service.persistence = self.core
                self.fake.respond = answer
                result = self.data(await self.call('research_public', {'question': 'q'}, crash_stage))
                self.assertEqual(eid, result['execution_id'])
                self.assertEqual('unknown', result['status'])
                self.assertEqual(['running'], result['unknowns'])
                self.assertEqual(calls, len(self.fake.requests))
                after = tuple(self.store.conn.execute(
                    'SELECT * FROM research_attempt_usage WHERE execution_id=?', (eid,)).fetchone())
                self.assertEqual(before, after)
                self.assertIsNone(self.store.conn.execute(
                    'SELECT * FROM research_results WHERE execution_id=?', (eid,)).fetchone())
