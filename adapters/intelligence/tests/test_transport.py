"""Local synthetic streams exercise the shared default transport; no network."""
import asyncio
import json
import time
import unittest
from unittest.mock import patch

import httpx

from adapters.intelligence import Budget, ExecutionContext, ReadToolRegistry, Status, execute
from adapters.intelligence.azure_client import AzureClient, AzureClientConfig
from adapters.intelligence.openrouter_client import ClientConfig, OpenRouterClient, stdlib_transport
from adapters.intelligence.tests.test_contracts import SCHEMA, req
from adapters.intelligence.tests.test_runner import MemorySink


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks, *, slow=False):
        self.chunks, self.slow = chunks, slow
        self.closed = self.cancelled = False
        self.reads = 0

    async def __aiter__(self):
        try:
            for chunk in self.chunks:
                self.reads += 1
                yield chunk
            if self.slow:
                await asyncio.sleep(2)
        except asyncio.CancelledError:
            self.cancelled = True
            raise

    async def aclose(self):
        self.closed = True


def mocked_client(handler):
    real_client = httpx.AsyncClient
    options = []
    def factory(**kwargs):
        options.append(dict(kwargs))
        return real_client(transport=httpx.MockTransport(handler), **kwargs)
    return patch('httpx.AsyncClient', side_effect=factory), options


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.getaddrinfo'):
            blocked = patch(target, side_effect=AssertionError('real network forbidden'))
            blocked.start()
            self.addCleanup(blocked.stop)

    async def test_http_error_and_redirect_are_returned_without_retry(self):
        for status in (200, 302, 401, 403, 429, 503):
            with self.subTest(status=status):
                requests = []
                stream = Stream([b'{"error":"fixture"}'])
                def handler(request):
                    requests.append(request)
                    return httpx.Response(status, headers={'Location': 'https://other.invalid',
                        'Retry-After': '2'}, stream=stream)
                patched, options = mocked_client(handler)
                with patched:
                    result = await stdlib_transport('https://fixture.invalid/api',
                        {'Authorization': 'Bearer synthetic-secret'}, {'input': 'fixture'}, 0.5)
                self.assertEqual(result.status, status)
                self.assertEqual(result.body, {'error': 'fixture'})
                self.assertEqual(result.headers['retry-after'], '2')
                self.assertEqual(len(requests), 1)
                self.assertFalse(options[0]['follow_redirects'])
                self.assertEqual(options[0]['timeout'], 0.5)
                self.assertEqual(json.loads(requests[0].content), {'input': 'fixture'})
                self.assertTrue(stream.closed)

    async def test_four_mib_boundary_and_overflow_close_stream(self):
        limit = 4 * 1024 * 1024
        valid = b'{"pad":"' + b'x' * (limit - 10) + b'"}'
        for overflow in (False, True):
            with self.subTest(overflow=overflow):
                stream = Stream([valid[i:i+65536] for i in range(0, len(valid), 65536)] +
                                ([b'x', b'not-read'] if overflow else []))
                patched, _ = mocked_client(lambda request: httpx.Response(200, stream=stream))
                with patched:
                    if overflow:
                        with self.assertRaisesRegex(ValueError, 'provider_response_limit'):
                            await stdlib_transport('https://fixture.invalid', {}, {}, 0.5)
                        self.assertEqual(stream.reads, 65)
                    else:
                        result = await stdlib_transport('https://fixture.invalid', {}, {}, 0.5)
                        self.assertEqual(len(result.body['pad']), limit - 10)
                self.assertTrue(stream.closed)

    async def test_invalid_json_retains_status_for_runner(self):
        for body in (b'not-json', b'[]'):
            stream = Stream([body])
            patched, _ = mocked_client(lambda request: httpx.Response(503, stream=stream))
            with patched:
                result = await stdlib_transport('https://fixture.invalid', {}, {}, 0.5)
            self.assertEqual((result.status, result.body), (503, {}))
            self.assertTrue(stream.closed)

    async def test_compressed_response_fails_before_read_or_decompression(self):
        stream = Stream([b'not-a-valid-gzip-stream'])
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, headers={'Content-Encoding': 'gzip'}, stream=stream)
        patched, _ = mocked_client(handler)
        with patched, self.assertRaisesRegex(ValueError, 'provider_content_encoding'):
            await stdlib_transport('https://fixture.invalid', {}, {}, 0.5)
        self.assertEqual(requests[0].headers['accept-encoding'], 'identity')
        self.assertEqual(stream.reads, 0)
        self.assertTrue(stream.closed)

    async def test_httpx_error_is_uncertain_once_without_secret(self):
        requests = []
        def handler(request):
            requests.append(request)
            raise httpx.ReadError('synthetic-secret must not escape', request=request)
        patched, _ = mocked_client(handler)
        sink = MemorySink()
        with patched:
            attempt = await OpenRouterClient(ClientConfig('synthetic/model', 'synthetic-secret')).call(
                [], SCHEMA, [], Budget(timeout_seconds=0.5), sink)
        self.assertTrue(attempt.uncertain)
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(sink.records[0]['raw_usage']['outcome'], 'uncertain')
        self.assertNotIn('synthetic-secret', repr(attempt) + json.dumps(sink.records))

    async def test_external_cancel_closes_stream_and_accounts_once(self):
        stream = Stream([b' '], slow=True)
        patched, _ = mocked_client(lambda request: httpx.Response(200, stream=stream))
        sink = MemorySink()
        with patched:
            task = asyncio.create_task(OpenRouterClient(ClientConfig('synthetic/model', 'synthetic')).call(
                [], SCHEMA, [], Budget(timeout_seconds=1), sink))
            await asyncio.sleep(0.03)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(stream.cancelled)
        self.assertTrue(stream.closed)
        self.assertEqual(len(sink.records), 1)


class TransportRunTests(unittest.TestCase):
    def test_slow_whitespace_stream_timeout_returns_from_asyncio_run_promptly(self):
        for azure in (False, True):
            with self.subTest(azure=azure):
                stream = Stream([b' ', b'\n'], slow=True)
                requests = []
                def handler(request):
                    requests.append(request)
                    return httpx.Response(200, stream=stream)
                patched, _ = mocked_client(handler)
                sink = MemorySink()
                client = (AzureClient(AzureClientConfig('deployment', 'synthetic',
                    'https://fixture.openai.azure.com/openai/v1')) if azure else
                    OpenRouterClient(ClientConfig('synthetic/model', 'synthetic')))
                timing = {}
                async def inner():
                    result = await execute(req(budget=Budget(timeout_seconds=0.06)),
                        ExecutionContext('fixture', 'fixture', 'fixture'), ReadToolRegistry(), sink, client=client)
                    timing['inner'] = time.monotonic() - start
                    return result
                start = time.monotonic()
                with patched, patch('asyncio.to_thread', side_effect=AssertionError('no blocking thread')):
                    result = asyncio.run(inner())
                total = time.monotonic() - start
                self.assertEqual(result.status, Status.UNCERTAIN)
                self.assertEqual(result.errors, ('provider_execution_unknown',))
                self.assertLess(total, 0.5)
                self.assertLess(total - timing['inner'], 0.15)
                self.assertTrue(stream.cancelled)
                self.assertTrue(stream.closed)
                self.assertEqual(len(requests), 1)
                self.assertEqual(len(sink.records), 1)
                self.assertEqual(sink.records[0]['raw_usage']['outcome'], 'uncertain')
                self.assertEqual(sink.records[0]['raw_usage']['gateway'], 'azure' if azure else 'openrouter')
                print('slow_stream', 'azure' if azure else 'openrouter',
                      'inner=%.3fs total=%.3fs closed=%s usage=%s' %
                      (timing['inner'], total, stream.closed, len(sink.records)))


class ProviderRoutingTests(unittest.IsolatedAsyncioTestCase):
    def test_operator_boolean_text_rejects_invalid_values(self):
        env = {'LUNA_MODEL': 'synthetic/model', 'OPENROUTER_API_KEY': 'synthetic',
               'LUNA_PROVIDER_ORDER': 'deepinfra'}
        for value in ('true', 'false'):
            config = ClientConfig.from_env(dict(env, LUNA_REQUIRE_PARAMETERS=value))
            self.assertEqual(config.provider_order, ('deepinfra',))
            self.assertEqual(config.require_parameters, value == 'true')
        for value in ('', '1', '0', 'yes', 'invalid'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ClientConfig.from_env(dict(env, LUNA_REQUIRE_PARAMETERS=value))

    async def test_operator_routing_on_actual_wire_and_defaults_unchanged(self):
        for configured in (False, True):
            with self.subTest(configured=configured):
                env = {'LUNA_MODEL': 'synthetic/model', 'OPENROUTER_API_KEY': 'synthetic'}
                if configured:
                    env.update(LUNA_PROVIDER_ORDER=' deepinfra , streamlake ', LUNA_REQUIRE_PARAMETERS='true')
                requests = []
                def handler(request):
                    requests.append(request)
                    return httpx.Response(200, stream=Stream([b'{}']))
                patched, _ = mocked_client(handler)
                sink = MemorySink()
                config = ClientConfig.from_env(env)
                with patched:
                    await OpenRouterClient(config).call([], SCHEMA, [], Budget(), sink)
                body = json.loads(requests[0].content)
                expected = {'allow_fallbacks': False}
                if configured:
                    expected.update(order=['deepinfra', 'streamlake'], require_parameters=True)
                self.assertEqual(body['provider'], expected)
                self.assertEqual(body['model'], 'synthetic/model')
                self.assertEqual(body['reasoning'], {'effort': 'low'})
                self.assertEqual(len(sink.records), 1)

    async def test_azure_shared_default_transport_never_adds_provider_fields(self):
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, stream=Stream([b'{}']))
        patched, _ = mocked_client(handler)
        env = {'LUNA_MODEL': 'deployment', 'AZURE_OPENAI_API_KEY': 'synthetic',
               'AZURE_OPENAI_ENDPOINT': 'https://fixture.openai.azure.com/openai/v1',
               'LUNA_PROVIDER_ORDER': 'deepinfra', 'LUNA_REQUIRE_PARAMETERS': 'true'}
        with patched:
            await AzureClient(AzureClientConfig.from_env(env)).call([], SCHEMA, [], Budget(), MemorySink())
        body = json.loads(requests[0].content)
        self.assertNotIn('provider', body)
        self.assertNotIn('reasoning', body)
        self.assertEqual(body['reasoning_effort'], 'low')
        self.assertEqual(requests[0].headers['api-key'], 'synthetic')
        self.assertNotIn('authorization', requests[0].headers)
