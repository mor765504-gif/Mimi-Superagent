"""Gemini-via-agy route: envelope tool loop, warm session reuse, DS fallback. Offline only."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from adapters.agy_gateway.tests.support import GatewayFixture
from adapters.intelligence import Budget, ExecutionContext, ReadTool, ReadToolRegistry, Status, execute
from adapters.intelligence.agy_client import AgyClient, AgyClientConfig, SocketConnection, envelope_schema
from adapters.intelligence.client import QuotaFallbackClient, client_from_env
from adapters.intelligence.stdio_env import load_luna_env
from adapters.intelligence.tests.test_contracts import ARGS, SCHEMA, req
from adapters.intelligence.tests.test_runner import FakeTransport, MemorySink, reply

MEDIUM = 'gemini-3.8-flash-medium'


def envelope(kind, *, name='lookup', arguments='{"query":"hi"}', final=None):
    body = {'kind': kind, 'tool_call': {'name': name, 'arguments_json': arguments} if kind == 'tool_call' else None,
            'final': final}
    return {'ok': True, 'text': json.dumps(body), 'structured': None, 'model': MEDIUM,
            'usage': {'input_tokens': 100, 'output_tokens': 7, 'cache_read_tokens': 90}}


class FakeGateway:
    """Scripted socket replies; records each connection's requests."""

    def __init__(self, *turns, start=None):
        self.turns, self.start, self.connections = list(turns), start or {'ok': True}, []

    async def connect(self):
        gateway = self
        class Connection:
            def __init__(self):
                self.requests, self.closed = [], False
            async def request(self, message):
                self.requests.append(message)
                if message['op'] == 'session_start':
                    return gateway.start
                return gateway.turns.pop(0)
            async def close(self):
                self.closed = True
        connection = Connection()
        self.connections.append(connection)
        return connection


def registry(called):
    return ReadToolRegistry([ReadTool('lookup', 'lookup', ARGS, lambda args, ctx: called.append(args) or {'found': args['query']})])


CONTEXT = ExecutionContext('owner', 'profile', 'scope', frozenset({'lookup'}))


class AgyClientTests(unittest.IsolatedAsyncioTestCase):
    def client(self, gateway):
        return AgyClient(AgyClientConfig(MEDIUM, '/run/assisthub-agy/agy.sock'), connect=gateway.connect)

    async def test_tool_loop_runs_in_runner_over_one_warm_session(self):
        gateway, called, sink = FakeGateway(envelope('tool_call'), envelope('final', final={'answer': 'ok'})), [], MemorySink()
        client = self.client(gateway)
        result = await execute(req(budget=Budget(model_calls=3, local_calls=2)), CONTEXT, registry(called),
                               sink, client=client)
        self.assertEqual((result.status, result.payload), (Status.COMPLETED, {'answer': 'ok'}))
        self.assertEqual(called, [{'query': 'hi'}])  # the host ran the tool, not agy
        self.assertEqual(len(gateway.connections), 1)
        ops = gateway.connections[0].requests
        self.assertEqual([r['op'] for r in ops], ['session_start', 'session_turn', 'session_turn'])
        self.assertEqual(ops[0]['model'], MEDIUM)
        self.assertEqual(ops[0]['schema']['properties']['kind']['enum'], ['tool_call', 'final'])
        self.assertIn('[tools]', ops[1]['prompt'])
        self.assertIn('[host instructions]', ops[1]['prompt'])
        # Second turn carries only the tool result, not the system prompt again.
        self.assertNotIn('[host instructions]', ops[2]['prompt'])
        self.assertIn('[tool result agy-', ops[2]['prompt'])
        self.assertIn('{"found": "hi"}', ops[2]['prompt'])
        self.assertTrue(gateway.connections[0].closed)
        self.assertEqual(client.sessions, [])
        record = sink.records[0]
        self.assertEqual((record['provider'], record['billing_mode'], record['cost_status']),
                         ('google-agy', 'subscription', 'unknown'))
        self.assertEqual((record['input_tokens'], record['cached_input_tokens'], record['output_tokens']), (100, 90, 7))

    async def test_tool_arguments_still_pass_host_permission_validation(self):
        gateway = FakeGateway(envelope('tool_call', arguments='{"query":"hi","path":"/etc/shadow"}'))
        result = await execute(req(budget=Budget(model_calls=3, local_calls=2)), CONTEXT, registry([]),
                               MemorySink(), client=self.client(gateway))
        self.assertEqual(result.status, Status.UNAVAILABLE)
        self.assertIn('tool_permission_or_arguments_rejected', result.errors)

    async def test_no_tools_uses_result_schema_directly(self):
        gateway = FakeGateway({'ok': True, 'text': None, 'structured': {'answer': 'direct'}, 'usage': {}})
        result = await execute(req(), CONTEXT, ReadToolRegistry(), MemorySink(), client=self.client(gateway))
        self.assertEqual(result.payload, {'answer': 'direct'})
        self.assertEqual(gateway.connections[0].requests[0]['schema'], SCHEMA)

    async def test_oversized_output_is_partial(self):
        big = dict(envelope('final', final={'answer': 'x'}), usage={'output_tokens': 9000})
        gateway = FakeGateway({'ok': True, 'text': None, 'structured': {'answer': 'x'}, 'usage': big['usage']})
        result = await execute(req(), CONTEXT, ReadToolRegistry(), MemorySink(), client=self.client(gateway))
        self.assertEqual(result.status, Status.PARTIAL)

    def test_required_tool_choice_narrows_the_envelope(self):
        definitions = registry([]).definitions(CONTEXT)
        self.assertEqual(envelope_schema(SCHEMA, definitions, 'required')['properties']['kind']['enum'], ['tool_call'])
        named = envelope_schema(SCHEMA, definitions, {'type': 'function', 'function': {'name': 'lookup'}})
        self.assertEqual(named['properties']['tool_call']['properties']['name']['enum'], ['lookup'])
        self.assertIs(envelope_schema(SCHEMA, [], None), SCHEMA)

    async def test_gateway_unreachable_is_unavailable_not_uncertain(self):
        async def refuse():
            raise FileNotFoundError('no socket')
        client = AgyClient(AgyClientConfig(MEDIUM, '/run/x.sock'), connect=refuse)
        result = await execute(req(), CONTEXT, ReadToolRegistry(), MemorySink(), client=client)
        self.assertEqual(result.errors, ('provider_auth_unavailable',))

    async def test_malformed_output_gets_the_runner_repair_round(self):
        gateway = FakeGateway({'ok': True, 'text': 'Sure! here it is', 'structured': None, 'usage': {}},
                              {'ok': True, 'text': '{"answer":"fixed"}', 'structured': None, 'usage': {}})
        result = await execute(req(), CONTEXT, ReadToolRegistry(), MemorySink(), client=self.client(gateway))
        self.assertEqual((result.status, result.payload), (Status.COMPLETED, {'answer': 'fixed'}))
        self.assertIn('failed schema validation', gateway.connections[1].requests[1]['prompt'])

    async def test_lost_turn_is_uncertain_and_never_replayed(self):
        gateway = FakeGateway({'ok': False, 'error': 'process_exited'})
        result = await execute(req(), CONTEXT, ReadToolRegistry(), MemorySink(), client=self.client(gateway))
        self.assertEqual(result.status, Status.UNCERTAIN)


class AgyFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = {'INTELLIGENCE_PROVIDER': 'agy', 'INTELLIGENCE_MODEL': MEDIUM,
                    'AGY_SOCKET': '/run/assisthub-agy/agy.sock',
                    'INTELLIGENCE_FALLBACK_MODEL': 'deepseek/deepseek-v4-flash',
                    'OPENROUTER_API_KEY': 'synthetic-or-key'}

    async def run_with(self, gateway_reply):
        gateway = FakeGateway(gateway_reply)
        transport = FakeTransport([reply()])
        client = client_from_env(self.env, connect=gateway.connect, transport=transport)
        self.assertIsInstance(client, QuotaFallbackClient)
        result = await execute(req(), CONTEXT, ReadToolRegistry(), MemorySink(), client=client)
        return result, transport

    async def test_quota_falls_back_to_ds_for_this_execution(self):
        result, transport = await self.run_with({'ok': False, 'error': 'quota'})
        self.assertEqual((result.status, result.payload), (Status.COMPLETED, {'answer': 'ok'}))
        self.assertEqual(len(result.usage_refs), 2)  # one agy attempt, one DS attempt
        self.assertEqual(transport.requests[0][1]['model'], 'deepseek/deepseek-v4-flash')

    async def test_auth_failure_falls_back(self):
        result, transport = await self.run_with({'ok': False, 'error': 'auth'})
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(len(transport.requests), 1)

    def test_fallback_reasons_name_the_agy_route(self):
        from adapters.intelligence.agy_client import _map_error
        from adapters.intelligence.openrouter_client import Attempt
        client = client_from_env(self.env)
        quota, _, _ = _map_error('quota', True)
        self.assertEqual(client.fallback_reason(Attempt(quota, 'a')), 'agy_http_429')
        self.assertEqual(client.fallback_reason(Attempt(None, 'a', unavailable=True)), 'agy_auth_unavailable')

    async def test_region_refusal_after_gateway_retry_falls_back(self):
        result, transport = await self.run_with({'ok': False, 'error': 'region'})
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(len(transport.requests), 1)

    async def test_timeout_does_not_fall_back(self):
        result, transport = await self.run_with({'ok': False, 'error': 'timeout'})
        self.assertEqual(result.status, Status.UNCERTAIN)
        self.assertEqual(transport.requests, [])


class AgyConfigTests(unittest.TestCase):
    def test_model_allowlist_and_socket(self):
        with self.assertRaises(ValueError):
            AgyClientConfig('gemini-2.0-pro', '/run/x.sock')
        with self.assertRaises(ValueError):
            AgyClientConfig(MEDIUM, 'relative.sock')

    def test_neutral_names_conflict_with_legacy(self):
        with self.assertRaises(ValueError):
            client_from_env({'INTELLIGENCE_PROVIDER': 'agy', 'LUNA_PROVIDER': 'codex', 'LUNA_MODEL': MEDIUM})
        client = client_from_env({'LUNA_PROVIDER': 'agy', 'LUNA_MODEL': 'gemini-3.8-flash-high',
                                  'AGY_SOCKET': '/run/assisthub-agy/agy.sock'})
        self.assertIsInstance(client, AgyClient)

    def test_dedicated_env_file_accepts_agy(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'luna.env'
            path.write_text('INTELLIGENCE_PROVIDER=agy\nINTELLIGENCE_MODEL=%s\nAGY_SOCKET=/run/assisthub-agy/agy.sock\n'
                            'INTELLIGENCE_FALLBACK_MODEL=deepseek/deepseek-v4-flash\nOPENROUTER_API_KEY=k\n' % MEDIUM)
            path.chmod(0o600)
            loaded = load_luna_env(path)
        self.assertEqual((loaded['LUNA_PROVIDER'], loaded['LUNA_MODEL']), ('agy', MEDIUM))


class AgyGatewaySmokeTests(unittest.IsolatedAsyncioTestCase):
    """Cross-boundary: runner -> AgyClient -> real gateway socket -> (fake) agy process."""

    async def asyncSetUp(self):
        self.fx = await GatewayFixture().start()

    async def asyncTearDown(self):
        await self.fx.stop()

    async def test_runner_tool_loop_through_real_gateway(self):
        called = []
        client = AgyClient(AgyClientConfig(MEDIUM, self.fx.socket))
        result = await execute(req(budget=Budget(model_calls=3, local_calls=2)), CONTEXT, registry(called),
                               MemorySink(), client=client)
        self.assertEqual(result.status, Status.COMPLETED, result.errors)
        self.assertEqual(result.payload, {'answer': 'from-tool:{"found": "hi"}'})
        self.assertEqual(called, [{'query': 'hi'}])
        self.assertEqual(client.sessions, [])


if __name__ == '__main__':
    unittest.main()
