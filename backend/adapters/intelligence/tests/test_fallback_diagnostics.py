"""F12 diagnostics through the actual runner and injected provider transports."""
import asyncio
import unittest
from types import SimpleNamespace

from adapters.intelligence import Budget, ExecutionContext, ReadToolRegistry, Status, execute
from adapters.intelligence.client import QuotaFallbackClient
from adapters.intelligence.openrouter_client import ClientConfig, HTTPResponse, OpenRouterClient
from adapters.intelligence.tests.test_contracts import req
from adapters.intelligence.tests.test_runner import FakeTransport, MemorySink, reply


class FallbackDiagnosticsTests(unittest.TestCase):
    def run_fallback(self, response, budget=3):
        primary_transport = FakeTransport([HTTPResponse(401, {})])
        fallback_transport = FakeTransport([response])
        primary = OpenRouterClient(ClientConfig('fake/primary', 'fixture'), primary_transport)
        fallback = OpenRouterClient(ClientConfig('fake/fallback', 'fixture'), fallback_transport)
        sink = MemorySink()
        result = asyncio.run(execute(
            req(budget=Budget(model_calls=budget)),
            ExecutionContext('owner', 'profile', 'scope', frozenset()),
            ReadToolRegistry([]), sink, client=QuotaFallbackClient(primary, fallback)))
        return result, sink, primary_transport, fallback_transport

    def test_success_retains_primary_diagnostic_and_usage_identity(self):
        result, sink, primary, fallback = self.run_fallback(reply(usage={'prompt_tokens': 7, 'completion_tokens': 3}))
        self.assertEqual(result.status, Status.COMPLETED)
        self.assertEqual(result.payload, {'answer': 'ok'})
        self.assertEqual(result.errors, ('codex_http_401',))
        self.assertEqual(result.usage_refs, tuple(r['attempt_id'] for r in sink.records))
        self.assertEqual(len(sink.records), 2)
        self.assertEqual(primary.requests[0][1]['model'], 'fake/primary')
        self.assertEqual(fallback.requests[0][1]['model'], 'fake/fallback')
        self.assertEqual(sink.records[1]['response_model'], 'actual/model')
        self.assertEqual(sink.records[1]['provider'], 'actual-provider')
        self.assertEqual(sink.records[1]['input_tokens'], 7)
        self.assertEqual(sink.records[1]['output_tokens'], 3)

    def test_fallback_error_keeps_both_diagnostics(self):
        result, _, _, _ = self.run_fallback(HTTPResponse(400, {}))
        self.assertEqual(result.status, Status.UNAVAILABLE)
        self.assertEqual(result.errors, ('codex_http_401', 'http_400'))

    def test_budget_exit_keeps_primary_diagnostic_without_extra_call(self):
        result, sink, _, fallback = self.run_fallback(reply(), budget=1)
        self.assertEqual(result.status, Status.BUDGET_EXHAUSTED)
        self.assertEqual(result.errors, ('codex_http_401', 'model_call_budget'))
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(fallback.requests, [])

    def test_real_port_consumer_exposes_successful_fallback_diagnostic(self):
        from adapters.intelligence.ports import RunnerPort
        primary = OpenRouterClient(ClientConfig('fake/primary', 'fixture'),
                                   FakeTransport([HTTPResponse(401, {})]))
        fallback = OpenRouterClient(ClientConfig('fake/fallback', 'fixture'), FakeTransport([reply()]))
        context = ExecutionContext('owner', 'profile', 'scope', frozenset())
        port = RunnerPort('ebook_acquire', context, client=QuotaFallbackClient(primary, fallback),
                          usage_sink=MemorySink())
        request = SimpleNamespace(execution_id='fixture', task_kind='entity_resolve',
                                  input_payload={}, output_schema=req().output_schema,
                                  budget={'model_calls': 2}, source_refs=())
        result = asyncio.run(port.execute(request))
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.errors, ('codex_http_401',))
        self.assertEqual(len(result.usage_refs), 2)
