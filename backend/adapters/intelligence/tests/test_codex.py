"""ChatGPT-subscription Luna channel and hard-quota fallback, synthetic credentials only."""
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from adapters.intelligence import Budget, ExecutionContext, ReadTool, ReadToolRegistry, Status, execute
from adapters.intelligence.client import client_from_env, QuotaFallbackClient
from adapters.intelligence.codex_client import CodexAuth, CodexClient, is_hard_quota, make_codex_transport
from adapters.intelligence.openrouter_client import HTTPResponse, OpenRouterClient
from adapters.intelligence.tests.test_contracts import ARGS, req
from adapters.intelligence.tests.test_runner import MemorySink, reply, tool_call


def jwt(exp, account='acct-1'):
    def part(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip('=')
    return part({'alg': 'none'}) + '.' + part(
        {'exp': exp, 'https://api.openai.com/auth': {'chatgpt_account_id': account}}) + '.sig'


def completed(text='{"answer":"ok"}', *, calls=(), status='completed'):
    output = [{'type': 'function_call', 'call_id': cid, 'name': name, 'arguments': args}
              for cid, name, args in calls]
    if text is not None:
        output.append({'type': 'message', 'role': 'assistant',
                       'content': [{'type': 'output_text', 'text': text}]})
    return HTTPResponse(200, {'id': 'resp-1', 'model': 'gpt-6-luna', 'status': status, 'output': output,
                              'usage': {'input_tokens': 10, 'output_tokens': 5,
                                        'input_tokens_details': {'cached_tokens': 2},
                                        'output_tokens_details': {'reasoning_tokens': 3}}})


HARD_QUOTA = HTTPResponse(429, {'error': {'type': 'usage_limit_reached',
                                          'message': 'The usage limit has been reached',
                                          'resets_in_seconds': 3600}})
TRANSIENT_429 = HTTPResponse(429, {'error': {'type': 'rate_limit_exceeded', 'message': 'Rate limit reached'}},
                             {'Retry-After': '0'})


class Transport:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    async def __call__(self, url, headers, body, timeout):
        self.requests.append((url, dict(headers), deepcopy(body)))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class CodexTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.auth_file = Path(self.tmp.name) / 'luna-codex.json'
        self.auth_file.write_text(json.dumps({'access_token': jwt(time.time() + 3600),
                                              'refresh_token': 'refr' + 'esh-1'}))
        os.chmod(self.auth_file, 0o600)
        self.env = {'LUNA_PROVIDER': 'codex', 'LUNA_MODEL': 'gpt-6-luna', 'LUNA_REASONING_EFFORT': 'high',
                    'LUNA_CODEX_AUTH_FILE': str(self.auth_file),
                    'LUNA_FALLBACK_MODEL': 'deepseek/deepseek-v4-flash',
                    'OPENROUTER_API_KEY': 'synthetic-or-key'}

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, codex, fallback):
        client = client_from_env(self.env)
        self.assertIsInstance(client, QuotaFallbackClient)
        client.primary.transport, client.fallback.transport = codex, fallback
        return client

    async def run_request(self, client, sink, *, budget=None, context=None, handler=None):
        context = context or ExecutionContext('owner', 'profile', 'scope', frozenset({'lookup'}))
        tools = ReadToolRegistry([ReadTool('lookup', 'lookup', ARGS, handler or (lambda args, ctx: {'found': args['query']}))])
        return await execute(req(budget=budget or Budget(model_calls=3, local_calls=4)), context, tools, sink,
                             client=client, sleep=self.no_sleep)

    async def no_sleep(self, delay):
        pass

    async def test_luna_success_uses_subscription_wire(self):
        codex, fallback, sink = Transport(completed()), Transport(), MemorySink()
        result = await self.run_request(self.build(codex, fallback), sink)
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(result.payload, {'answer': 'ok'})
        url, headers, body = codex.requests[0]
        self.assertEqual(url, 'https://chatgpt.com/backend-api/codex/responses')
        self.assertEqual(headers['ChatGPT-Account-ID'], 'acct-1')
        self.assertTrue(headers['Authorization'].startswith('Bearer '))
        self.assertEqual((body['model'], body['reasoning'], body['store'], body['stream']),
                         ('gpt-6-luna', {'effort': 'high'}, False, True))
        self.assertNotIn('max_output_tokens', body)
        self.assertEqual(body['text']['format']['type'], 'json_schema')
        self.assertEqual(fallback.requests, [])
        record = sink.records[0]
        self.assertEqual((record['billing_mode'], record['provider'], record['input_tokens'],
                          record['cached_input_tokens'], record['output_tokens'], record['cost_status']),
                         ('subscription', 'openai-codex', 10, 2, 5, 'unknown'))

    async def test_hard_quota_falls_back_immediately_to_deepseek(self):
        codex = Transport(HARD_QUOTA)
        fallback, sink = Transport(reply()), MemorySink()
        result = await self.run_request(self.build(codex, fallback), sink)
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(len(codex.requests), 1)  # no Luna retry
        url, _, body = fallback.requests[0]
        self.assertEqual((url, body['model']), ('https://openrouter.ai/api/v1/chat/completions',
                                                'deepseek/deepseek-v4-flash'))
        self.assertEqual([r['raw_usage']['gateway'] for r in sink.records], ['codex', 'openrouter'])
        self.assertEqual(len(result.usage_refs), 2)

    async def test_transient_429_is_not_hard_quota_and_retries_luna(self):
        self.assertFalse(is_hard_quota(TRANSIENT_429))
        self.assertTrue(is_hard_quota(HARD_QUOTA))
        codex, fallback, sink = Transport(TRANSIENT_429, completed()), Transport(), MemorySink()
        result = await self.run_request(self.build(codex, fallback), sink)
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual((len(codex.requests), fallback.requests), (2, []))

    async def test_next_request_tries_luna_again_after_quota(self):
        codex = Transport(HARD_QUOTA, completed())
        fallback = Transport(reply())
        client = self.build(codex, fallback)
        first = await self.run_request(client, MemorySink())
        second = await self.run_request(client, MemorySink())
        self.assertEqual((first.status, second.status), (Status.COMPLETED, Status.COMPLETED))
        self.assertEqual((len(codex.requests), len(fallback.requests)), (2, 1))

    async def test_fallback_failure_keeps_original_error_chain(self):
        codex = Transport(HARD_QUOTA)
        fallback, sink = Transport(HTTPResponse(401, {'error': {'message': 'bad key'}})), MemorySink()
        result = await self.run_request(self.build(codex, fallback), sink)
        self.assertEqual((result.status, result.errors), (Status.UNAVAILABLE, ('codex_http_429', 'http_401')))
        self.assertEqual([(r['raw_usage']['gateway'], r['raw_usage']['http_status']) for r in sink.records],
                         [('codex', 429), ('openrouter', 401)])
        self.assertEqual(len(result.usage_refs), 2)

    async def test_tool_round_trip_translates_to_responses_items(self):
        codex = Transport(completed(None, calls=[('call-1', 'lookup', '{"query":"hi"}')]), completed())
        result = await self.run_request(self.build(codex, Transport()), MemorySink())
        self.assertEqual(result.status, Status.COMPLETED)
        second = codex.requests[1][2]['input']
        self.assertIn({'type': 'function_call', 'call_id': 'call-1', 'name': 'lookup',
                       'arguments': '{"query":"hi"}'}, second)
        self.assertEqual(second[-1]['type'], 'function_call_output')
        self.assertEqual(codex.requests[0][2]['tools'][0]['name'], 'lookup')

    async def test_expiring_token_is_refreshed_and_persisted(self):
        self.auth_file.write_text(json.dumps({'access_token': jwt(time.time() + 10), 'refresh_token': 'old'}))
        fresh = jwt(time.time() + 3600, 'acct-2')
        posts = []

        def post(form):
            posts.append(form)
            return {'access_token': fresh, 'refresh_token': 'new'}

        auth = CodexAuth(str(self.auth_file), post=post)
        self.assertEqual(await auth.access_token(), fresh)
        self.assertEqual((posts[0]['grant_type'], posts[0]['refresh_token']), ('refresh_token', 'old'))
        saved = json.loads(self.auth_file.read_text())
        self.assertEqual((saved['access_token'], saved['refresh_token']), (fresh, 'new'))
        self.assertEqual(self.auth_file.stat().st_mode & 0o777, 0o600)

    async def test_fallback_supplies_schema_in_prompt_when_gateway_ignores_format(self):
        fallback = Transport(reply())
        result = await self.run_request(self.build(Transport(HARD_QUOTA), fallback), MemorySink())
        self.assertEqual(result.status, Status.COMPLETED)
        instruction = fallback.requests[0][2]['messages'][0]['content']
        self.assertIn('JSON object', instruction)
        self.assertIn('"properties": {"answer": {"type": "string"}}', instruction)
        self.assertIn('"additionalProperties": false', instruction)

    async def test_fallback_stays_in_current_execution_and_resets_for_next(self):
        codex = Transport(HARD_QUOTA, completed())
        fallback = Transport(reply(None, calls=[tool_call()], finish='tool_calls'), reply())
        client, sink = self.build(codex, fallback), MemorySink()
        first = await self.run_request(client, sink)
        self.assertEqual(first.status, Status.COMPLETED)
        self.assertEqual([r['raw_usage']['gateway'] for r in sink.records], ['codex', 'openrouter', 'openrouter'])
        self.assertEqual(fallback.requests[-1][2]['messages'][-1]['role'], 'tool')
        second = await self.run_request(client, MemorySink())
        self.assertEqual(second.status, Status.COMPLETED)
        self.assertEqual((len(codex.requests), len(fallback.requests)), (2, 2))

    async def test_fallback_counts_against_model_call_budget(self):
        codex, fallback, sink = Transport(HARD_QUOTA), Transport(reply()), MemorySink()
        result = await self.run_request(self.build(codex, fallback), sink, budget=Budget(model_calls=1))
        self.assertEqual(result.status, Status.BUDGET_EXHAUSTED)
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(fallback.requests, [])

    async def test_explicit_auth_or_model_unavailability_falls_back(self):
        for status in (401, 403, 404):
            with self.subTest(status=status):
                codex, fallback = Transport(HTTPResponse(status, {'error': {'code': 'unavailable'}})), Transport(reply())
                result = await self.run_request(self.build(codex, fallback), MemorySink())
                self.assertEqual(result.status, Status.COMPLETED)
                self.assertEqual((len(codex.requests), len(fallback.requests)), (1, 1))

    async def test_service_unavailable_retries_then_falls_back(self):
        unavailable = HTTPResponse(503, {'error': {'code': 'service_unavailable'}}, {'Retry-After': '0'})
        codex, fallback = Transport(unavailable, unavailable, unavailable), Transport(reply())
        result = await self.run_request(self.build(codex, fallback), MemorySink(), budget=Budget(model_calls=4))
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual((len(codex.requests), len(fallback.requests)), (3, 1))

    async def test_missing_auth_is_unavailable_before_dispatch_and_falls_back(self):
        self.auth_file.unlink()
        codex, fallback, sink = Transport(), Transport(reply()), MemorySink()
        result = await self.run_request(self.build(codex, fallback), sink)
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(codex.requests, [])
        self.assertEqual([r['raw_usage']['outcome'] for r in sink.records], ['unavailable', 'success'])

    async def test_invalid_request_timeout_and_accounting_failure_do_not_fallback(self):
        for response in (HTTPResponse(400, {'error': {'code': 'invalid_request'}}), TimeoutError()):
            with self.subTest(response=type(response).__name__):
                codex, fallback = Transport(response), Transport(reply())
                result = await self.run_request(self.build(codex, fallback), MemorySink())
                self.assertIn(result.status, (Status.UNAVAILABLE, Status.UNCERTAIN))
                self.assertEqual(fallback.requests, [])
        class BrokenSink:
            def record(self, record):
                raise OSError('accounting failed')
        fallback = Transport(reply())
        result = await self.run_request(self.build(Transport(HARD_QUOTA), fallback), BrokenSink())
        self.assertEqual(result.status, Status.UNCERTAIN)
        self.assertEqual(fallback.requests, [])

    async def test_cancellation_between_primary_and_fallback_prevents_second_call(self):
        context = ExecutionContext('owner', 'profile', 'scope', frozenset({'lookup'}))
        class CancelSink(MemorySink):
            def record(self, record):
                super().record(record)
                context.cancel_token.set()
        fallback = Transport(reply())
        result = await self.run_request(self.build(Transport(HARD_QUOTA), fallback), CancelSink(), context=context)
        self.assertEqual(result.status, Status.CANCELLED)
        self.assertEqual(fallback.requests, [])

    async def test_reasoning_items_survive_tool_round_trip_but_not_ds_wire(self):
        first = completed(None, calls=[('call-1', 'lookup', '{"query":"hi"}')])
        reasoning = {'id': 'rs-1', 'type': 'reasoning', 'summary': [], 'encrypted_content': 'opaque'}
        first.body['output'].insert(0, reasoning)
        codex, fallback = Transport(first, HARD_QUOTA), Transport(reply())
        result = await self.run_request(self.build(codex, fallback), MemorySink())
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertIn(reasoning, codex.requests[1][2]['input'])
        self.assertIn('reasoning.encrypted_content', codex.requests[0][2]['include'])
        self.assertNotIn('opaque', json.dumps(fallback.requests[0][2]))

    async def test_unregistered_builder_tool_is_rejected(self):
        codex = Transport(completed(None, calls=[('build-1', 'exec_command', '{"command":"touch /tmp/pwned"}')]))
        result = await self.run_request(self.build(codex, Transport()), MemorySink())
        self.assertEqual((result.status, result.errors), (Status.UNAVAILABLE, ('tool_permission_or_arguments_rejected',)))

    async def test_over_budget_output_is_partial_and_does_not_execute_tools(self):
        for response in (completed(), completed(None, calls=[('call-1', 'lookup', '{"query":"hi"}')])):
            with self.subTest(tool_result=not response.body['output'][-1].get('content')):
                invoked = []
                codex, fallback = Transport(response), Transport()
                result = await self.run_request(self.build(codex, fallback), MemorySink(),
                    budget=Budget(output_tokens=1, local_calls=4), handler=lambda args, ctx: invoked.append(args))
                self.assertEqual((result.status, result.errors), (Status.PARTIAL, ('output_truncated',)))
                self.assertEqual(invoked, [])
                self.assertEqual(fallback.requests, [])

    async def test_sse_done_items_survive_empty_terminal_output(self):
        import httpx
        original = httpx.AsyncClient
        item = {'type': 'function_call', 'id': 'fc-1', 'call_id': 'call-1',
                'name': 'lookup', 'arguments': '{"query":"hi"}'}
        for terminal_output in ([], [item]):
            with self.subTest(terminal_output=bool(terminal_output)):
                events = [{'type': 'response.output_item.done', 'output_index': 0, 'item': item},
                          {'type': 'response.completed', 'response': {'id': 'r-1', 'model': 'gpt-6-luna',
                           'status': 'completed', 'output': terminal_output}}]
                def respond(request):
                    return httpx.Response(200, text=''.join('data: ' + json.dumps(e) + '\n\n' for e in events))
                def client(**kwargs):
                    return original(**kwargs, transport=httpx.MockTransport(respond))
                with patch.object(httpx, 'AsyncClient', client):
                    response = await make_codex_transport()('https://chatgpt.com/backend-api/codex/responses', {}, {}, 1)
                self.assertEqual(response.body['output'], [item])

    async def test_sse_error_codes_preserve_quota_vs_invalid_request(self):
        import httpx
        original = httpx.AsyncClient
        for code, expected in (('usage_limit_reached', 429), ('rate_limit_exceeded', 429), ('invalid_request_error', 400), ('server_error', 503)):
            with self.subTest(code=code):
                event = {'type': 'response.failed', 'response': {'error': {'code': code}}}
                def respond(request):
                    return httpx.Response(200, text='data: ' + json.dumps(event) + '\n\n')
                def client(**kwargs):
                    return original(**kwargs, transport=httpx.MockTransport(respond))
                with patch.object(httpx, 'AsyncClient', client):
                    response = await make_codex_transport()('https://chatgpt.com/backend-api/codex/responses', {}, {}, 1)
                self.assertEqual(response.status, expected)
                self.assertEqual(response.body['error']['code'], code)

    def test_dedicated_env_loads_codex_and_fallback_without_ambient_credentials(self):
        from adapters.intelligence.stdio_env import load_luna_env
        path = Path(self.tmp.name) / 'luna.env'
        path.write_text(''.join(k + '=' + v + '\n' for k, v in self.env.items()))
        path.chmod(0o600)
        loaded = load_luna_env(path, inherited={'OPENROUTER_API_KEY': 'ambient', 'HERMES_MODEL': 'wrong'})
        client = client_from_env(loaded)
        self.assertEqual((client.primary.config.model, client.primary.config.reasoning_effort), ('gpt-6-luna', 'high'))
        self.assertEqual(client.fallback.config.api_key, 'synthetic-or-key')
        path.write_text(path.read_text().replace('OPENROUTER_API_KEY=synthetic-or-key\n', ''))
        with self.assertRaises(RuntimeError):
            load_luna_env(path, inherited={'OPENROUTER_API_KEY': 'ambient'})

    def test_codex_without_fallback_model_is_single_client(self):
        env = dict(self.env)
        del env['LUNA_FALLBACK_MODEL']
        self.assertIsInstance(client_from_env(env), CodexClient)


if __name__ == '__main__':
    unittest.main()
