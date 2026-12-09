import asyncio
import contextlib
import io
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from adapters.intelligence.contracts import ExecutionContext
from adapters.intelligence.policy import ReadToolRegistry
from adapters.intelligence.ports import RunnerPort
from adapters.public_research.web import WebAdapter

SPEC = importlib.util.find_spec('adapters.web_search.transport')
if SPEC:
    from adapters.web_search.transport import DuckDuckGoSearch, DDGHTTP, HTTPResponse
    from adapters.web_search.tools import search_tool

FIXTURE = (Path(__file__).parent / 'fixtures/results.html').read_bytes()


class FakeHTTP:
    def __init__(self, status=200, body=FIXTURE, headers=None, error=None, delay=0):
        self.status, self.body = status, body
        self.headers = headers or {'Content-Type': 'text/html; charset=utf-8'}
        self.error, self.delay, self.calls = error, delay, []

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return HTTPResponse(self.status, self.headers, self.body)


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.assertIsNotNone(SPEC, 'P3-WEB search transport is not implemented')
        self.guard = patch('socket.create_connection', side_effect=AssertionError('real network forbidden'))
        self.guard.start()
        self.addCleanup(self.guard.stop)

    async def test_decodes_links_filters_domains_and_never_promotes_snippet(self):
        http = FakeHTTP()
        result = await DuckDuckGoSearch(http).search('版本 & notes', allowed_domains=['example.org'])
        self.assertEqual('ok', result['status'])
        self.assertEqual(['https://docs.example.org/release?v=3', 'https://docs.example.org/next'],
                         [r['url'] for r in result['results']])
        self.assertEqual('Release three & notes', result['results'][0]['title'])
        self.assertEqual('Version three is available.', result['results'][0]['snippet'])
        self.assertEqual('source_linked', result['sources'][0]['verification_level'])
        self.assertIsNone(result['sources'][0]['excerpt_hash'])
        self.assertEqual('duckduckgo_html_search', result['sources'][0]['origin'])
        self.assertEqual('search_result', result['sources'][0]['locator'])
        self.assertEqual(result['sources'][0]['source_id'], result['results'][0]['source_id'])
        url, sent = http.calls[0]
        self.assertEqual('https://html.duckduckgo.com/html/', url)
        self.assertNotIn('版本', url)
        self.assertEqual(['版本 & notes'], parse_qs(sent['data'].decode())['q'])
        self.assertNotIn('Cookie', sent['headers'])
        self.assertNotIn('Authorization', sent['headers'])
        self.assertNotIn('PRIVATE', json.dumps(result))

    async def test_caps_results_and_text(self):
        result = await DuckDuckGoSearch(FakeHTTP()).search('q', max_results=1)
        self.assertEqual(1, len(result['results']))
        self.assertEqual(1, len(result['sources']))
        html = ('<div class="result"><a class="result__a" href="https://example.org">'
                + '字' * 1000 + '</a><a class="result__snippet">' + '字' * 2000 + '</a></div>')
        result = await DuckDuckGoSearch(FakeHTTP(body=html.encode())).search('q')
        self.assertLessEqual(len(result['results'][0]['title']), 300)
        self.assertLessEqual(len(result['results'][0]['snippet']), 1000)

    async def test_http_failures_and_captcha_are_explicit_and_redacted(self):
        cases = [(429, b'private body', 'rate_limited', 'search_rate_limited'),
                 (202, b'private body', 'rate_limited', 'search_challenge'),
                 (403, b'private body', 'unavailable', 'search_http_error'),
                 (503, b'private body', 'unavailable', 'search_http_error'),
                 (302, b'', 'unavailable', 'search_redirect_rejected'),
                 (200, b'<form id="challenge-form">captcha PRIVATE</form>', 'rate_limited', 'search_challenge'),
                 (200, b'<p>PRIVATE unexpected HTML</p>', 'unavailable', 'search_response_unrecognized')]
        for status, body, want, gap in cases:
            with self.subTest(status=status, body=body[:30]):
                result = await DuckDuckGoSearch(FakeHTTP(status, body)).search('q')
                self.assertEqual(want, result['status'])
                self.assertIn(gap, result['coverage_gaps'])
                self.assertEqual([], result['results'])
                self.assertEqual([], result['sources'])
                self.assertNotIn('PRIVATE', json.dumps(result))

    async def test_no_matches_and_policy_filtered_are_distinct_from_provider_failure(self):
        result = await DuckDuckGoSearch(FakeHTTP(body=b'<div class="no-results">No results</div>')).search('q')
        self.assertEqual('ok', result['status'])
        self.assertIn('search_no_results', result['coverage_gaps'])
        result = await DuckDuckGoSearch(FakeHTTP()).search('q', allowed_domains=['absent.org'])
        self.assertEqual('ok', result['status'])
        self.assertIn('search_results_filtered', result['coverage_gaps'])
        self.assertEqual([], result['results'])

    async def test_incomplete_markup_is_not_a_successful_empty_search(self):
        result = await DuckDuckGoSearch(FakeHTTP(body=b'<div class="result"><a class="result__a">broken')).search('q')
        self.assertEqual('unavailable', result['status'])
        self.assertIn('search_response_unrecognized', result['coverage_gaps'])

    async def test_exceptions_timeout_and_cancellation(self):
        for error, gap in [(TimeoutError('PRIVATE'), 'search_timeout'),
                           (OSError('PRIVATE'), 'search_transport_error'),
                           (RuntimeError('PRIVATE'), 'search_transport_error')]:
            result = await DuckDuckGoSearch(FakeHTTP(error=error)).search('q')
            self.assertEqual('unavailable', result['status'])
            self.assertIn(gap, result['coverage_gaps'])
            self.assertNotIn('PRIVATE', json.dumps(result))
        result = await DuckDuckGoSearch(FakeHTTP(delay=0.2)).search('q', timeout_s=0.01)
        self.assertIn('search_timeout', result['coverage_gaps'])
        with self.assertRaises(asyncio.CancelledError):
            await DuckDuckGoSearch(FakeHTTP(error=asyncio.CancelledError())).search('q')

    async def test_invalid_input_never_sends_http(self):
        http = FakeHTTP()
        for query, kwargs in [('', {}), ('q' * 8001, {}), (' ' * 8001 + 'q', {}),
                (None, {}), ('!w private', {}), ('w! private', {}),
                ('q', {'max_results': 0}), ('q', {'max_results': 11}), ('q', {'max_results': True}),
                ('q', {'allowed_domains': ['localhost']}), ('q', {'allowed_domains': 'example.org'}),
                ('q', {'timeout_s': float('nan')}), ('q', {'timeout_s': 31}),
                ('q', {'max_bytes': 200001})]:
            result = await DuckDuckGoSearch(http).search(query, **kwargs)
            self.assertEqual('unavailable', result['status'])
            self.assertIn('search_invalid_arguments', result['coverage_gaps'])
        self.assertEqual([], http.calls)

    async def test_rejects_large_non_html_compressed_and_malformed_bodies(self):
        cases = [(b'x' * 101, {}, 'search_body_limit'),
                 (b'{}', {'Content-Type': 'application/json'}, 'search_content_type'),
                 (b'PRIVATE', {'Content-Type': 'text/html', 'Content-Encoding': 'gzip'}, 'search_content_encoding'),
                 (b'\xff', {'Content-Type': 'text/html'}, 'search_response_invalid'),
                 ('PRIVATE', {}, 'search_response_invalid')]
        for body, headers, gap in cases:
            result = await DuckDuckGoSearch(FakeHTTP(body=body, headers=headers)).search('q', max_bytes=100)
            self.assertEqual('unavailable', result['status'])
            self.assertIn(gap, result['coverage_gaps'])

    async def test_redirect_urls_and_unsafe_result_links_are_not_followed(self):
        urls = ['https://user:pass@example.org', 'file:///etc/passwd', 'https://host.internal',
                'https://example.org:8443/x', '//duckduckgo.com/l/?uddg=http%3A%2F%2F127.0.0.1',
                'https://evil.org/l/?uddg=https%3A%2F%2Fexample.org', 'https://duckduckgo.com/l/?bad=1']
        body = ''.join(f'<div class="result"><a class="result__a" href="{u}">Bad</a></div>' for u in urls)
        result = await DuckDuckGoSearch(FakeHTTP(body=body.encode())).search('q', allowed_domains=['example.org'])
        self.assertEqual([], result['results'])
        self.assertIn('search_results_filtered', result['coverage_gaps'])


class WireTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.assertIsNotNone(SPEC, 'P3-WEB search transport is not implemented')

    async def test_curl_direct_fixed_endpoint_no_config_proxy_cookie_or_redirect(self):
        child = FakeProcess(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n' + FIXTURE)
        async def spawn(*args, **kwargs):
            self.assertEqual('-q', args[1])
            self.assertIn('--max-time', args)
            self.assertEqual('', args[args.index('--proxy') + 1])
            self.assertEqual('*', args[args.index('--noproxy') + 1])
            self.assertEqual('=https', args[args.index('--proto') + 1])
            self.assertEqual('https://html.duckduckgo.com/html/', args[args.index('--url') + 1])
            self.assertNotIn('PRIVATE QUERY', str(args))
            self.assertNotIn('--location', args)
            self.assertNotIn('--netrc', args)
            self.assertNotIn('HTTP_PROXY', kwargs['env'])
            return child
        with patch('adapters.web_search.transport.asyncio.create_subprocess_exec', side_effect=spawn):
            result = await DuckDuckGoSearch().search('PRIVATE QUERY')
        self.assertEqual('ok', result['status'])
        self.assertEqual(['PRIVATE QUERY'], parse_qs(child.stdin.data.decode())['q'])
        self.assertTrue(child.reaped)

    async def test_stream_limit_and_curl_exit_codes_are_redacted(self):
        cases = [(b'x' * 33000, 0, 'search_body_limit'),
                 (b'PRIVATE', 28, 'search_timeout'), (b'PRIVATE', 63, 'search_body_limit'),
                 (b'PRIVATE', 7, 'search_transport_error'),
                 (b'HTTP/1.1 302 Found\r\nLocation: https://evil.org\r\n\r\n', 0, 'search_redirect_rejected')]
        for raw, code, gap in cases:
            child = FakeProcess(raw, code)
            async def spawn(*a, **k): return child
            with patch('adapters.web_search.transport.asyncio.create_subprocess_exec', side_effect=spawn):
                result = await DuckDuckGoSearch().search('q', max_bytes=100)
            self.assertIn(gap, result['coverage_gaps'])
            self.assertNotIn('PRIVATE', json.dumps(result))
            self.assertTrue(child.reaped)
            self.assertLessEqual(child.stdout.requested, 32869)

    async def test_total_timeout_and_cancellation_kill_and_reap_child(self):
        for cancel in (False, True):
            child = FakeProcess(b'', delay=0.2)
            async def spawn(*a, **k): return child
            with patch('adapters.web_search.transport.asyncio.create_subprocess_exec', side_effect=spawn):
                task = asyncio.create_task(DuckDuckGoSearch().search('q', timeout_s=0.01 if not cancel else 1))
                if cancel:
                    await asyncio.sleep(0.005)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError): await task
                else:
                    self.assertIn('search_timeout', (await task)['coverage_gaps'])
            self.assertTrue(child.killed)
            self.assertTrue(child.reaped)

    async def test_cleanup_drains_buffered_pipe_before_reaping_killed_child(self):
        child = FakeProcess(b'x' * 40000)
        async def spawn(*a, **k): return child
        with patch('adapters.web_search.transport.asyncio.create_subprocess_exec', side_effect=spawn):
            result = await DuckDuckGoSearch().search('q', max_bytes=100)
        self.assertIn('search_body_limit', result['coverage_gaps'])
        self.assertTrue(child.drained_after_kill)
        self.assertTrue(child.reaped)

    async def test_real_local_writer_large_pipe_is_terminated_without_deadlock(self):
        # Pure local subprocess, no curl, DNS, HTTP or sockets.
        child = await asyncio.create_subprocess_exec(sys.executable, '-c',
            'import os,time; os.write(1, b"x" * 1048576); time.sleep(10)',
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=32869)
        async def spawn(*a, **k): return child
        try:
            # Let the writer fill the reader past its pause threshold first.
            await asyncio.sleep(0.05)
            with patch('adapters.web_search.transport.asyncio.create_subprocess_exec', side_effect=spawn):
                result = await asyncio.wait_for(DuckDuckGoSearch().search('q', max_bytes=100), 1)
            self.assertIn('search_body_limit', result['coverage_gaps'])
            self.assertIsNotNone(child.returncode)
        finally:
            if child.returncode is None: child.kill()
            while await child.stdout.read(65536): pass
            await child.wait()


class FakeProcess:
    def __init__(self, raw, code=0, delay=0):
        self.returncode = None
        self.code, self.killed, self.reaped = code, False, False
        self.drained_after_kill = False
        self.stdin = SimpleNamespace(data=b'')
        self.stdin.write = lambda data: setattr(self.stdin, 'data', data)
        async def drain(): pass
        self.stdin.drain = drain
        self.stdin.close = lambda: None
        self.stdout = SimpleNamespace(requested=0)
        position = 0
        async def read(size):
            nonlocal position
            if not self.killed and position < len(raw):
                self.stdout.requested = max(self.stdout.requested, size)
            if not self.killed:
                await asyncio.sleep(delay)
            data = raw[position:position + min(size, 128)]
            position += len(data)
            if self.killed and not data:
                self.drained_after_kill = True
            return data
        self.stdout.read = read
    def kill(self): self.killed = True; self.returncode = -9
    async def wait(self): self.reaped = True; self.returncode = self.code if not self.killed else -9; return self.returncode


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = SearchTests.setUp
    async def test_p3_read_tool_real_runner_local_budget_and_host_sources(self):
        http = FakeHTTP()
        context = ExecutionContext('owner', 'profile', 'scope', {'search_web'})
        seen = []
        class Client:
            async def call(self, messages, schema, definitions, budget, sink, **options):
                seen.append((list(messages), definitions, budget, options))
                if len(seen) == 1:
                    message = {'tool_calls': [{'id': 'call-1', 'type': 'function', 'function': {
                        'name': 'search_web', 'arguments': json.dumps({'query': 'version'})}}]}
                    finish = 'tool_calls'
                else:
                    out = json.loads(messages[-1]['content'])
                    message = {'content': json.dumps({'claims': [{'claim': 'version three',
                        'source_ids': [out['sources'][0]['source_id']], 'qualification': 'observed'}], 'conflicts': []})}
                    finish = 'stop'
                return SimpleNamespace(usage_ref='usage-' + str(len(seen)), accounting_failed=False,
                    uncertain=False, response=SimpleNamespace(status=200, body={'choices': [
                        {'message': message, 'finish_reason': finish}]}))
        def build(collected, gaps, domains):
            return ReadToolRegistry([search_tool(DuckDuckGoSearch(http), collected, gaps, domains)])
        port = RunnerPort('public_research', context, client=Client(), usage_sink=object(), public_tools=build)
        result = await WebAdapter(port).research('e', {'question': 'version', 'allowed_domains': ['example.org']})
        self.assertEqual('ok', result['status'])
        self.assertEqual(2, len(result['sources']))
        self.assertEqual('reported', result['claims'][0]['qualification'])
        self.assertEqual('source_linked', result['sources'][0]['verification_level'])
        self.assertEqual(['usage-1', 'usage-2'], result['usage_refs'])
        self.assertEqual(4, seen[0][2].local_calls)
        self.assertEqual(0, seen[0][2].builtin_calls)
        self.assertEqual('required', seen[0][3]['tool_choice'])
        self.assertNotIn('plugins', json.dumps(seen[0][1]))
        self.assertEqual(1, len(http.calls))

    async def test_zero_local_budget_never_executes_search_http(self):
        from adapters.public_research.contracts import ExecutionRequest
        from adapters.public_research.web import RESEARCH_SCHEMA
        http = FakeHTTP()
        class Client:
            async def call(self, *a, **k): raise AssertionError('zero budget must reject before model')
        def build(collected, gaps, domains):
            return ReadToolRegistry([search_tool(DuckDuckGoSearch(http), collected, gaps, domains)])
        port = RunnerPort('public_research', ExecutionContext('o', 'p', 's', {'search_web'}),
                          client=Client(), usage_sink=object(), public_tools=build)
        request = ExecutionRequest('e', 'w', 'public_research', 'public_research', {},
            output_schema=RESEARCH_SCHEMA, budget={'model_requests': 2, 'web_calls': 0, 'local_calls': 0})
        result = await port.execute(request)
        self.assertEqual('unknown', result.status)
        self.assertIn('required_tool_budget', result.errors)
        self.assertEqual([], http.calls)

    async def test_provider_failure_gaps_survive_real_p3_tool_registry(self):
        collected, gaps = [], []
        context = ExecutionContext('o', 'p', 's', {'search_web'})
        registry = ReadToolRegistry([search_tool(DuckDuckGoSearch(FakeHTTP(status=429)), collected, gaps, ['example.org'])])
        tool, args = registry.prepare('search_web', '{"query":"q"}', context)
        result = json.loads(await registry.invoke(tool, args, context))
        self.assertEqual('rate_limited', result['status'])
        self.assertEqual(['search_rate_limited'], gaps)
        self.assertEqual([], collected)


class SmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_smoke_cli_exit_and_summary_do_not_echo_query_or_snippets(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.web_search.smoke'), 'smoke CLI is not implemented')
        from adapters.web_search.smoke import run
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = await run(['PRIVATE QUERY', '--max-results', '1'], search=DuckDuckGoSearch(FakeHTTP()))
        self.assertEqual(0, code)
        self.assertEqual('ok', json.loads(output.getvalue())['status'])
        self.assertEqual(1, json.loads(output.getvalue())['result_count'])
        self.assertNotIn('PRIVATE QUERY', output.getvalue())
        self.assertNotIn('Version three', output.getvalue())
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = await run(['q'], search=DuckDuckGoSearch(FakeHTTP(status=429)))
        self.assertEqual(3, code)
