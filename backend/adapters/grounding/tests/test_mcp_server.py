import contextlib
import importlib
import io
import json
import unittest
from unittest.mock import patch


class GroundingMCPTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('adapters.grounding.mcp_server')

    def test_schemas(self):
        tools = {t['name']: t for t in self.m.tools_list()}
        self.assertEqual(set(tools), {'time_now', 'weekday', 'convert_time'})
        self.assertEqual(tools['weekday']['inputSchema']['required'], ['date'])
        for t in tools.values():
            self.assertFalse(t['inputSchema']['additionalProperties'])

    def test_success(self):
        value = self.m.call_tool('weekday', {'date': '2026-10-05'})
        self.assertEqual(value['status'], 'ok')
        self.assertEqual(value['data']['capability_result']['data']['weekday'], 1)

    def test_reject_host_fields_and_unknown(self):
        for fields in ({'owner': 'x'}, {'date': '2026-10-05', 'options': {'budget': 9}},
                       {'date': '2026-10-05', 'output_root': '/bad'}):
            with self.assertRaises(ValueError):
                self.m.call_tool('weekday', fields)
        with self.assertRaises(ValueError):
            self.m.call_tool('missing', {})

    def test_clock_unavailable(self):
        with patch.object(self.m.time_tools, 'now', side_effect=OSError('PRIVATE')):
            value = self.m.call_tool('time_now', {'tz': 'UTC'})
        self.assertEqual(value['status'], 'unavailable')
        self.assertNotIn('PRIVATE', json.dumps(value))

    def test_stdio(self):
        requests = [dict(jsonrpc='2.0', id=i, method=method, params=params)
                    for i, method, params in [(1, 'initialize', {}), (2, 'tools/list', {}),
                    (3, 'tools/call', {'name': 'weekday', 'arguments': {'date': '2026-10-05'}}),
                    (4, 'tools/call', {'name': 'weekday', 'arguments': {'owner': 'x'}})]]
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO('\n'.join(map(json.dumps, requests)))), contextlib.redirect_stdout(out):
            self.m.main()
        replies = list(map(json.loads, out.getvalue().splitlines()))
        self.assertEqual(len(replies), 4)
        self.assertEqual(replies[3]['error']['code'], -32602)
        self.assertEqual(json.loads(replies[2]['result']['content'][0]['text'])['status'], 'ok')


class HostCompositionTests(unittest.TestCase):
    def test_env_factory_is_trusted_and_fail_closed(self):
        from types import SimpleNamespace
        from adapters.grounding import mcp_server as m
        factory = SimpleNamespace(load=lambda: {'owner_ref': 'synthetic', 'task_ref': 'task-a', 'budget': {'provider_requests': 2}})
        with patch.dict('sys.modules', {'synthetic_host': factory}):
            ctx = m.env_context({'ASSISTHUB_CAPABILITY_HOST_FACTORY': 'synthetic_host:load'})
        self.assertEqual(ctx['task_ref'], 'task-a')
        self.assertEqual(ctx['budget']['provider_requests'], 2)
        bad = m.env_context({'ASSISTHUB_CAPABILITY_HOST_FACTORY': 'does_not_exist:load'})
        self.assertFalse(m.bound(bad))

    def test_only_filesystem_paths_rejected_dom_locator_is_valid(self):
        from adapters.grounding import mcp_server as m
        from adapters.capability_contracts import MaterialRef
        material = MaterialRef({'source_id': 'synthetic'}, 'r1', 'a'*64, 'text/html', 'synthetic', 'blob',
                               '2026-10-03T00:00:00Z', ({'kind': 'dom_path', 'path': '/main/p[1]'},), 'web_snapshot')
        m.reject_bindings({'material_ref': material.to_dict()})
        with self.assertRaises(ValueError):
            m.reject_bindings({'kind': 'page', 'path': '/private'})

    def test_samples_new_servers_disabled(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        sample = json.loads((root / 'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        for key in ('grounding', 'search-evidence', 'official-sources', 'multimodal', 'research-bundle'):
            self.assertIs(sample['mcp_servers'][key]['enabled'], False)
