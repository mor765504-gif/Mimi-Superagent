"""Azure wire/config/runner/accounting acceptance with synthetic credentials only."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from adapters.intelligence import Budget, ExecutionContext, ReadTool, ReadToolRegistry, Status, execute
from adapters.intelligence.ports import make_port
from adapters.intelligence.openrouter_client import HTTPResponse
from adapters.intelligence.tests.test_contracts import ARGS, SCHEMA, req
from adapters.intelligence.tests.test_runner import MemorySink, reply, tool_call
from adapters.ebook_acquire.contracts import ExecutionRequest
from assisthub_core.contracts import USAGE_FIELDS
from assisthub_core.usage import ledger, pricing
from adapters.intelligence.usage import UsageSink

ENV = {'LUNA_PROVIDER': 'azure', 'LUNA_MODEL': 'fixture-luna-deployment',
       'AZURE_OPENAI_ENDPOINT': 'https://fixture.openai.azure.com/openai/v1/',
       'AZURE_OPENAI_API_KEY': 'synthetic-azure-key'}


class Transport:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    async def __call__(self, url, headers, body, timeout):
        self.requests.append((url, dict(headers), deepcopy(body), timeout))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class AzureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Even the default factory path sees only a synthetic process environment.
        self.environment = patch.dict(os.environ, ENV, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.context = ExecutionContext('owner', 'profile', 'scope', {'lookup'})
        self.sink = MemorySink()

    def port(self, transport, **options):
        return make_port('ebook_acquire', context=self.context, transport=transport,
                         usage_sink=self.sink, **options)

    def request(self):
        return ExecutionRequest('e', 'w', 'entity_resolve', {}, {'max_requests': 3},
                                (), output_schema=SCHEMA)

    async def run_responses(self, *responses, budget=None, choice=None):
        self.transport = Transport(*responses)
        port = self.port(self.transport)
        self.assertIsNone(port.unavailable)
        self.called, self.delays = [], []
        registry = ReadToolRegistry([ReadTool('lookup', 'lookup', ARGS,
                                             lambda a, c: self.called.append(a) or {'found': a['query']})])
        async def sleep(delay):
            self.delays.append(delay)
        return await execute(req(budget=budget or Budget(model_calls=4, local_calls=2), tool_choice=choice),
                             self.context, registry, self.sink, client=port.client, sleep=sleep)

    async def test_default_factory_azure_wire_and_pricing(self):
        transport = Transport(reply(usage={'prompt_tokens': 10, 'completion_tokens': 3, 'cost': 123,
                                           'prompt_tokens_details': {'cached_tokens': 4},
                                           'completion_tokens_details': {'reasoning_tokens': 2}}))
        with patch.object(pricing, 'price', wraps=pricing.price) as price:
            result = await self.port(transport).execute(self.request())
            self.assertEqual(price.call_count, 1)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.payload, {'answer': 'ok'})
        url, headers, body, timeout = transport.requests[0]
        self.assertEqual(url, ENV['AZURE_OPENAI_ENDPOINT'] + 'chat/completions')
        self.assertEqual(headers, {'api-key': ENV['AZURE_OPENAI_API_KEY'], 'Content-Type': 'application/json'})
        self.assertFalse(any(k.lower() == 'authorization' for k in headers))
        self.assertEqual(body['model'], ENV['LUNA_MODEL'])
        self.assertEqual(body['response_format']['json_schema']['schema'], SCHEMA)
        self.assertTrue(body['response_format']['json_schema']['strict'])
        self.assertEqual(body['max_completion_tokens'], 4096)
        self.assertEqual(body['reasoning_effort'], 'low')
        for key in ('provider', 'usage', 'reasoning', 'plugins', 'models', 'max_tokens'):
            self.assertNotIn(key, body)
        record = self.sink.records[0]
        self.assertEqual((record['provider'], record['requested_model'], record['response_model']),
                         ('azure', ENV['LUNA_MODEL'], 'actual/model'))
        self.assertEqual((record['input_tokens'], record['output_tokens'], record['cached_input_tokens']), (10, 3, 4))
        self.assertEqual(record['raw_usage']['gateway'], 'azure')
        self.assertEqual(record['raw_usage']['reasoning_tokens'], 2)
        self.assertIsNone(record['cost_usd'])
        self.assertEqual(record['cost_status'], 'unknown')
        self.assertIsNone(record['pricing_version'])
        self.assertNotIn(ENV['AZURE_OPENAI_API_KEY'], json.dumps(record))
        self.assertNotIn(ENV['AZURE_OPENAI_API_KEY'], repr(self.port(Transport()).client.config))

    async def test_both_endpoint_domains_and_trailing_slash(self):
        for host in ('fixture.openai.azure.com', 'fixture.services.ai.azure.com'):
            for slash in ('', '/'):
                endpoint = 'https://' + host + '/openai/v1' + slash
                transport = Transport(reply())
                result = await self.port(transport, env=dict(ENV, AZURE_OPENAI_ENDPOINT=endpoint)).execute(self.request())
                self.assertEqual(result.status, 'ok')
                self.assertEqual(transport.requests[0][0], endpoint.rstrip('/') + '/chat/completions')

    async def test_missing_invalid_config_never_calls_or_falls_back(self):
        invalid = []
        for key in ('AZURE_OPENAI_ENDPOINT', 'AZURE_OPENAI_API_KEY', 'LUNA_MODEL'):
            for value in (None, '', ' ', '\n'):
                env = dict(ENV)
                if value is None:
                    del env[key]
                else:
                    env[key] = value
                invalid.append(env)
        for endpoint in ('http://host/openai/v1/', 'https://user:pass@host/openai/v1/',
                         'https://@host/openai/v1/', 'https://host/openai/v1/?',
                         'https://host/openai/v1/#', 'https://host/openai/v1/?api-version=x',
                         'https://host/openai/v1/#x', '\nhttps://host/openai/v1/',
                         'https://ho\tst/openai/v1/', 'https://host/openai/v1/\x00',
                         'https://host:bad/openai/v1/', 'https://host:99999/openai/v1/',
                         'https://host/', 'https://host/openai/v1/chat/completions',
                         'https:///openai/v1/', 'https://host\\evil/openai/v1/'):
            invalid.append(dict(ENV, AZURE_OPENAI_ENDPOINT=endpoint))
        for provider in ('', 'AZURE', 'other', ' azure'):
            invalid.append(dict(ENV, LUNA_PROVIDER=provider))
        for model in ('x,y', 'two models', 'openrouter/auto'):
            invalid.append(dict(ENV, LUNA_MODEL=model))
        invalid.append(dict(ENV, LUNA_REASONING_EFFORT='invalid'))
        cr_key = 'synthetic' + chr(13) + 'key'
        self.assertEqual(cr_key.count('\r'), 1)
        invalid.append(dict(ENV, AZURE_OPENAI_API_KEY=cr_key))
        for index, env in enumerate(invalid):
            with self.subTest(case=index):
                env['OPENROUTER_API_KEY'] = 'synthetic-fallback-must-not-be-used'
                transport = Transport()
                result = await self.port(transport, env=env).execute(self.request())
                self.assertEqual(result.status, 'unknown')
                self.assertIn('p2_status:unavailable', result.unknowns)
                self.assertEqual(result.errors, ('model_configuration_unavailable',))
                self.assertEqual(transport.requests, [])
                self.assertEqual(result.usage_refs, ())
        self.assertEqual(self.sink.records, [])

    async def test_provider_switch_and_default_openrouter_wire(self):
        for provider in (None, 'openrouter', 'azure', 'openrouter'):
            env = dict(ENV, OPENROUTER_API_KEY='synthetic-or-key')
            if provider is None:
                del env['LUNA_PROVIDER']
            else:
                env['LUNA_PROVIDER'] = provider
            transport = Transport(reply())
            with patch.dict(os.environ, env, clear=True):
                result = await self.port(transport).execute(self.request())
            self.assertEqual(result.status, 'ok')
            url, headers, body, _ = transport.requests[0]
            if provider == 'azure':
                self.assertIn('api-key', headers)
                self.assertNotIn('usage', body)
            else:
                self.assertEqual(url, 'https://openrouter.ai/api/v1/chat/completions')
                self.assertEqual(headers['Authorization'], 'Bearer synthetic-or-key')
                self.assertNotIn('api-key', headers)
                self.assertEqual(body['usage'], {'include': True})
                self.assertEqual(body['provider'], {'allow_fallbacks': False})
                self.assertEqual(body['reasoning'], {'effort': 'low'})
                self.assertEqual(body['max_tokens'], 4096)

    async def test_tools_required_named_and_auto(self):
        for choice in (None, 'required', {'type': 'function', 'function': {'name': 'lookup'}}):
            result = await self.run_responses(reply(calls=[tool_call()], finish='tool_calls'), reply(), choice=choice)
            self.assertEqual(result.status, Status.COMPLETED)
            first, second = [r[2] for r in self.transport.requests]
            self.assertEqual(first['tools'][0]['function']['name'], 'lookup')
            if choice is not None:
                self.assertEqual(first['tool_choice'], choice)
                self.assertNotIn('response_format', first)
            self.assertIn('response_format', second)
            self.assertNotIn('tool_choice', second)
            self.assertEqual(second['messages'][-1]['role'], 'tool')
            self.assertEqual(self.called, [{'query': 'hi'}])

    async def test_401_403_never_retry(self):
        for status in (401, 403):
            result = await self.run_responses(HTTPResponse(status, {}))
            self.assertEqual(result.status, Status.UNAVAILABLE)
            self.assertEqual(result.errors, ('http_' + str(status),))
            self.assertEqual(len(self.transport.requests), 1)
            self.assertEqual(self.delays, [])
            self.assertEqual(self.sink.records[-1]['provider'], 'azure')

    async def test_429_retry_and_budget_bounds(self):
        response = HTTPResponse(429, {}, {'Retry-After': '2'})
        result = await self.run_responses(*([response] * 3), budget=Budget(model_calls=8))
        self.assertEqual(result.status, Status.UNAVAILABLE)
        self.assertEqual(len(self.transport.requests), 3)
        self.assertEqual(len(set(result.usage_refs)), 3)
        self.assertEqual(self.delays, [2, 2])
        result = await self.run_responses(response, response, budget=Budget(model_calls=2))
        self.assertEqual(result.status, Status.BUDGET_EXHAUSTED)
        self.assertEqual(len(self.transport.requests), 2)
        result = await self.run_responses(HTTPResponse(429, {}, {'Retry-After': '61'}))
        self.assertEqual(result.errors, ('retry_after_exceeds_wait_limit',))
        self.assertEqual(self.delays, [])
        result = await self.run_responses(response, reply())
        self.assertEqual(result.status, Status.COMPLETED)

    async def test_timeout_uncertain_and_accounting_failure(self):
        result = await self.run_responses(TimeoutError('synthetic secret'))
        self.assertEqual(result.status, Status.UNCERTAIN)
        self.assertEqual(len(self.transport.requests), 1)
        self.assertNotIn('synthetic secret', str(result))
        self.assertEqual(self.sink.records[-1]['raw_usage']['outcome'], 'uncertain')
        self.assertIsNone(self.sink.records[-1]['cost_usd'])
        async def slow(*args):
            await asyncio.sleep(1)
        result = await execute(req(budget=Budget(timeout_seconds=0.001)), self.context,
                               ReadToolRegistry(), self.sink, client=self.port(slow).client)
        self.assertEqual(result.status, Status.UNCERTAIN)
        self.assertEqual(len(result.usage_refs), 1)
        with patch.object(self.sink, 'record', side_effect=OSError('full')):
            result = await self.run_responses(reply())
        self.assertEqual(result.errors, ('usage_not_durable',))
        self.assertEqual(len(self.transport.requests), 1)

    async def test_real_spool_ledger_replay_and_unknown_pricing(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        columns = [k for k in USAGE_FIELDS if k != 'raw_usage'] + ['raw_usage_json']
        db.execute('CREATE TABLE usage_ledger (' + ','.join(
            k + (' TEXT PRIMARY KEY' if k == 'attempt_id' else '') for k in columns) + ')')
        with tempfile.TemporaryDirectory() as tmp:
            def lost_ack(record):
                ledger.record(db, record)
                raise OSError('ack lost')
            self.sink = UsageSink(lost_ack, Path(tmp) / 'usage')
            result = await self.port(Transport(reply(usage={'prompt_tokens': 10, 'completion_tokens': 2}))).execute(self.request())
            self.assertEqual(result.status, 'ok')
            self.assertEqual(len(list(self.sink.directory.glob('*.json'))), 1)
            self.sink.submit = lambda r: ledger.record(db, r)
            self.assertEqual(self.sink.replay(), 1)
            self.assertEqual(self.sink.replay(), 0)
            self.assertEqual(db.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 1)
            row = db.execute('SELECT provider,requested_model,response_model,cost_usd,cost_status FROM usage_ledger').fetchone()
            self.assertEqual(row, ('azure', ENV['LUNA_MODEL'], 'actual/model', None, 'unknown'))
            self.assertEqual(list(self.sink.directory.glob('*.json')), [])
