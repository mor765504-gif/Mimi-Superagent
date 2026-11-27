import importlib
import unittest
from adapters.search_evidence.tests.fakes import FakeHTTP, host


class SearchMCPTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('adapters.search_evidence.mcp_server')

    def test_schemas(self):
        tools = {t['name']: t for t in self.m.tools_list()}
        self.assertEqual(set(tools), {'search_sources', 'read_source', 'build_evidence'})
        self.assertEqual(tools['build_evidence']['inputSchema']['required'], ['candidate_refs'])
        for t in tools.values():
            self.assertFalse(t['inputSchema']['additionalProperties'])
            self.assertNotIn('budget', t['inputSchema']['properties'])

    def test_unconfigured(self):
        for name, args in [('search_sources', {'query': 'synthetic'}), ('read_source', {'ref': 'ref-a'}),
                           ('build_evidence', {'candidate_refs': ['ref-a']})]:
            self.assertEqual(self.m.call_tool(name, args, host_ctx={})['status'], 'unavailable')

    def test_reject_bindings(self):
        for key in ('owner', 'chat', 'task_ref', 'budget', 'credential_ref', 'path', 'host_ctx'):
            with self.assertRaises(ValueError):
                self.m.call_tool('search_sources', {'query': 'x', key: 'evil'}, host_ctx=host())
        with self.assertRaises(ValueError):
            self.m.call_tool('search_sources', {'query': 'x', 'freshness': {'owner_ref': 'evil'}}, host_ctx=host())
        with self.assertRaises(ValueError):
            self.m.call_tool('build_evidence', {'candidate_refs': [], 'task_ref': 'other'}, host_ctx=host())

    def test_ddg_fake_success_and_default_providers(self):
        ctx = host()
        ctx['ddg_http'] = FakeHTTP()
        result = self.m.call_tool('search_sources', {'query': 'synthetic'}, host_ctx=ctx)
        self.assertEqual(result['status'], 'ok')
        data = result['data']['capability_result']['data']
        self.assertFalse(data['body_read'])
        self.assertEqual(data['candidates'][0]['provider'], 'ddg_html')
        self.assertEqual([p.name for p in self.m.default_providers({})], ['ddg_html', 'openalex', 'crossref'])

    def test_direct_missing_credential(self):
        ctx = host(requests=4)
        # Explicitly disable native HTTP for this optional-stub denial fixture.
        ctx.update(openalex_http=None, crossref_http=None)
        ctx['direct_provider_names'] = ['exa']
        result = self.m.call_tool('search_sources', {'query': 'synthetic'}, host_ctx=ctx)
        self.assertEqual(result['error']['code'], 'needs_authorization')

    def test_read_then_build_retains_locators(self):
        from adapters.search_evidence.tests.test_evidence import Fetch, host as evidence_host
        ctx = evidence_host()
        ctx['fetch_port'] = Fetch(b'<p>Synthetic policy.</p>')
        read = self.m.call_tool('read_source', {'ref': 'https://example.org/policy'}, host_ctx=ctx)
        self.assertEqual(read['status'], 'ok')
        row = read['data']['capability_result']['data']
        ctx.update(resolve_candidate=lambda ref: row,
                   evidence_policy={'scope': 'synthetic', 'checked_within_scope': True})
        pack = self.m.call_tool('build_evidence', {'candidate_refs': ['candidate-a'], 'task_ref': ctx['task_ref']}, host_ctx=ctx)
        self.assertEqual(pack['status'], 'ok')
        self.assertEqual(pack['data']['capability_result']['data']['items'][0]['locator']['kind'], 'paragraph')

    def test_stdio_all_servers_unconfigured_and_reject_host(self):
        import contextlib
        import io
        import json
        from unittest.mock import patch
        from adapters.grounding.mcp_server import serve
        from adapters.official_sources import mcp_server as official
        from adapters.multimodal import mcp_server as multimodal
        from adapters.research_export import mcp_server as export
        from adapters.capability_contracts import MaterialRef
        material = MaterialRef({'source_id': 'synthetic'}, 'r1', 'a'*64, 'text/plain', 'a', 'blob',
                               '2026-10-03T00:00:00Z', (), 'original').to_dict()
        cases = [(self.m, 'search_sources', {'query': 'synthetic'}),
                 (official, 'check_source_updates', {'source_id': 'synthetic'}),
                 (multimodal, 'inspect_media', {'material_ref': material}),
                 (export, 'export_bundle', {'format': 'materials_pack', 'material_refs': ['ref-a']})]
        for server, name, args in cases:
            with self.subTest(name=name):
                reqs = [{'id': 1, 'method': 'tools/list'}, {'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}},
                        {'id': 3, 'method': 'tools/call', 'params': {'name': name, 'arguments': dict(args, budget=1)}}]
                out = io.StringIO()
                with patch.dict('os.environ', {}, clear=True), patch('sys.stdin', io.StringIO('\n'.join(map(json.dumps, reqs)))), contextlib.redirect_stdout(out):
                    server.main()
                replies = list(map(json.loads, out.getvalue().splitlines()))
                self.assertTrue(replies[0]['result']['tools'])
                self.assertEqual(json.loads(replies[1]['result']['content'][0]['text'])['status'], 'unavailable')
                self.assertEqual(replies[2]['error']['code'], -32602)

    def test_coverage_schema_and_actual_service_path(self):
        from .fakes import FakeProvider
        spec = self.m.tools_list()[0]['inputSchema']['properties']
        self.assertEqual(spec['mode']['enum'], ['lookup', 'coverage'])
        a, b = FakeProvider('a'), FakeProvider('b')
        reply = self.m.call_tool('search_sources', {'query': 'synthetic', 'mode': 'coverage'},
                                 host_ctx=host([a, b]))
        self.assertEqual(reply['capability_outcome'], 'ok')
        self.assertEqual([len(a.calls), len(b.calls)], [1, 1])
        with self.assertRaises(ValueError):
            self.m.call_tool('search_sources', {'query': 'x', 'mode': 'research'}, host_ctx=host())

    def test_default_factory_has_no_paid_fallback_even_if_execution_injected(self):
        from .fakes import FakeExecution
        execution = FakeExecution()
        names = [p.name for p in self.m.default_providers({'openrouter_execution': execution})]
        self.assertEqual(names, ['ddg_html', 'openalex', 'crossref'])
        self.assertEqual(execution.requests, [])

    def test_bound_continuation_passes_mcp_without_becoming_host_authority(self):
        from .fakes import FakeProvider
        a, b = FakeProvider('a'), FakeProvider('b')
        ctx = host([a, b], requests=1)
        first = self.m.call_tool('search_sources', {'query': 'synthetic', 'mode': 'coverage'}, host_ctx=ctx)
        token = first['data']['capability_result']['data']['continuation']
        ctx['budget']['provider_requests'] = 3
        resumed = self.m.call_tool('search_sources', {'query': 'synthetic', 'mode': 'coverage',
                                                     'continuation': token}, host_ctx=ctx)
        self.assertEqual(resumed['capability_outcome'], 'ok')
        self.assertEqual([len(a.calls), len(b.calls)], [1, 1])
        bad = self.m.call_tool('search_sources', {'query': 'other', 'mode': 'coverage',
                                                 'continuation': token}, host_ctx=ctx)
        self.assertEqual(bad['status'], 'unavailable')
        self.assertEqual(len(b.calls), 1)
        with self.assertRaises(ValueError):
            self.m.call_tool('search_sources', {'query': 'x', 'continuation': dict(token, owner_ref='evil')}, host_ctx=ctx)

    def test_missing_native_ports_construct_usable_runtime_transports(self):
        # No network occurs during construction; omission must not mean disabled.
        providers = self.m.default_providers({})
        self.assertIsNotNone(providers[1].http, 'OpenAlex default is still always unconfigured')
        self.assertIsNotNone(providers[2].http, 'Crossref default is still always unconfigured')
        self.assertTrue(callable(providers[1].http.get))
        self.assertTrue(callable(providers[2].http.get))

    def test_explicit_native_ports_and_disable_are_preserved(self):
        from .test_academic_providers import Transport
        port = Transport({'meta': {'count': 0, 'next_cursor': None}, 'results': []})
        providers = self.m.default_providers({'openalex_http': port, 'crossref_http': None})
        self.assertIs(providers[1].http, port)
        self.assertIsNone(providers[2].http)
        self.assertEqual(port.calls, [])

    def test_model_cannot_supply_native_endpoints_or_connection_seams(self):
        for key in ('endpoint', 'base_url', 'native_http', 'resolver', 'transport', 'openalex_http', 'crossref_http'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.m.call_tool('search_sources', {'query': 'x', key: 'http://127.0.0.1'}, host_ctx=host())

    def test_read_source_continuation_schema_and_end_to_end_pagination(self):
        from adapters.search_evidence.tests.test_evidence import Fetch, host as evidence_host
        read_spec = {t['name']: t for t in self.m.tools_list()}['read_source']
        self.assertIn('continuation', read_spec['inputSchema']['properties'])

        body = ('<html><body>' + ''.join(f'<p>Clause {i:02d} text payload.</p>' for i in range(1, 11)) + '</body></html>').encode('utf-8')
        ctx = evidence_host()
        ctx['budget']['max_output_chars'] = 60
        ctx['fetch_port'] = Fetch(body, final_url='https://example.org/clauses')

        collected = []
        cont = None
        for _ in range(10):
            args = {'ref': 'https://example.org/clauses'}
            if cont is not None:
                args['continuation'] = cont
            res = self.m.call_tool('read_source', args, host_ctx=ctx)
            data = res['data']['capability_result']['data']
            self.assertIn('read_range', data)
            self.assertTrue(data['body_read'])
            collected.extend(b['text'] for b in data['blocks'])
            cont = data['continuation']
            if cont is None:
                break
        self.assertIsNone(cont)
        self.assertEqual(len(collected), 10)
        self.assertEqual(collected[0], 'Clause 01 text payload.')
        self.assertEqual(collected[-1], 'Clause 10 text payload.')

        # Negative cases: malformed continuation or injected host binding rejected.
        for bad_cont in (
            {'block_index': -1, 'material_ref': {}},
            {'block_index': True, 'material_ref': {}},
            {'block_index': 1, 'material_ref': {'owner_ref': 'evil'}},
            {'block_index': 1},
        ):
            with self.assertRaises(ValueError):
                self.m.call_tool('read_source', {'ref': 'https://example.org/clauses', 'continuation': bad_cont}, host_ctx=ctx)

    def test_search_sources_continuation_carries_and_validates_visited_cursor_digests(self):
        from adapters.capability_contracts import CapabilityResult
        from .fakes import FakeProvider, candidate

        class CyclingProvider(FakeProvider):
            def __init__(self, name, seq):
                super().__init__(name)
                self.seq = seq

            async def search(self, *args, **kwargs):
                await super().search(*args, **kwargs)
                nxt = self.seq[(len(self.calls) - 1) % len(self.seq)]
                return CapabilityResult('ok', {'candidates': [candidate()], 'cursor': nxt}, (), (), (), None)

        cyc = CyclingProvider('cyc', ['c1', 'c2'])
        ctx = host([cyc], requests=1)
        tok = None
        caught = False
        for _ in range(5):
            args = {'query': 'synthetic', 'mode': 'coverage'}
            if tok is not None:
                args['continuation'] = tok
            res = self.m.call_tool('search_sources', args, host_ctx=ctx)
            gaps = res['coverage_gaps']
            if any(g.get('code') == 'cursor_repeated' for g in gaps):
                caught = True
                break
            tok = res['data']['capability_result']['data']['continuation']
        self.assertTrue(caught)
        self.assertEqual(len(cyc.calls), 3)

        # Reject invalid visited_cursor_digests at MCP schema boundary.
        with self.assertRaises(ValueError):
            self.m.call_tool(
                'search_sources',
                {'query': 'synthetic', 'mode': 'coverage',
                 'continuation': dict(tok, visited_cursor_digests=['not-hex!'])},
                host_ctx=ctx,
            )
