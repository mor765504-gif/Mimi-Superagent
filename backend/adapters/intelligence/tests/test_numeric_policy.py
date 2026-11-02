"""Out-of-range model numbers fail validation rather than escape the runner."""
import json
import sys
import unittest
from adapters.intelligence.policy import validate
from adapters.intelligence import (Budget, ExecutionContext, ReadTool, ReadToolRegistry,
                                   OpenRouterClient, ClientConfig, Status, execute)
from adapters.intelligence.tests.test_contracts import req
from adapters.intelligence.tests.test_runner import FakeTransport, MemorySink, reply, tool_call

HUGE = 10**400
SCHEMA = {'type': 'object', 'properties': {'start': {'type': 'integer'}},
          'required': ['start'], 'additionalProperties': False}


class NumericPolicy(unittest.TestCase):
    def test_huge_integer_is_controlled_validation_failure(self):
        for kind in ('integer', 'number', 'string', ['integer', 'null'], ['number', 'null']):
            for value in (HUGE, -HUGE):
                with self.subTest(kind=kind, negative=value < 0), self.assertRaises(ValueError):
                    validate(value, {'type': kind})

    def test_existing_numeric_and_type_semantics(self):
        for value in (0, -1, 2**100, int(sys.float_info.max)):
            validate(value, {'type': 'integer'})
            validate(value, {'type': 'number'})
        for value in (0.5, sys.float_info.max):
            validate(value, {'type': 'number'})
            with self.assertRaises(ValueError):
                validate(value, {'type': 'integer'})
        for value in (True, False, '0', float('nan'), float('inf'), -float('inf')):
            for kind in ('integer', 'number'):
                with self.subTest(value=value, kind=kind), self.assertRaises(ValueError):
                    validate(value, {'type': kind})
        validate(None, {'type': ['integer', 'null']})


class NumericRunner(unittest.IsolatedAsyncioTestCase):
    async def run_responses(self, responses, registry=None):
        self.transport = FakeTransport(responses)
        self.sink = MemorySink()
        return await execute(req(output_schema=SCHEMA, budget=Budget(model_calls=3, local_calls=2)),
                             ExecutionContext('o', 'p', 's', frozenset({'lookup'})),
                             registry or ReadToolRegistry(), self.sink,
                             client=OpenRouterClient(ClientConfig('fake/model', 'fake-key'), self.transport))

    async def test_huge_output_uses_single_repair_then_structured_partial(self):
        bad = reply(json.dumps({'start': HUGE}))
        result = await self.run_responses([bad, reply('{"start":1}')])
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(result.payload, {'start': 1})
        self.assertEqual(len(self.transport.requests), 2)
        result = await self.run_responses([bad, bad])
        self.assertEqual(result.status, Status.PARTIAL)
        self.assertEqual(result.errors, ('invalid_structured_output',))
        self.assertIsNone(result.payload)
        self.assertEqual(len(self.transport.requests), 2)
        self.assertEqual(len(result.usage_refs), 2)

    async def test_huge_tool_args_reject_entire_batch_without_invocation(self):
        seen = []
        registry = ReadToolRegistry([ReadTool('lookup', 'lookup', SCHEMA, lambda args, ctx: seen.append(args))])
        result = await self.run_responses([reply(calls=[
            tool_call('good', arguments='{"start":1}'),
            tool_call('bad', arguments=json.dumps({'start': HUGE}))], finish='tool_calls')], registry)
        self.assertEqual(result.status, Status.UNAVAILABLE)
        self.assertEqual(result.errors, ('tool_permission_or_arguments_rejected',))
        self.assertFalse(seen)
        self.assertEqual(len(self.transport.requests), 1)
        self.assertEqual(len(result.usage_refs), 1)
