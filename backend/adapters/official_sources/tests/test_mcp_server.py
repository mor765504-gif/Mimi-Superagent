import importlib
import unittest
from adapters.official_sources.tests.fakes import Fetch, Sink, RULE, NOW, profile, response


class OfficialMCPTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('adapters.official_sources.mcp_server')

    def test_schemas(self):
        tools = {t['name']: t for t in self.m.tools_list()}
        self.assertEqual(set(tools), {'check_source_updates', 'list_source_packs'})
        self.assertEqual(tools['check_source_updates']['inputSchema']['required'], ['source_id'])
        for t in tools.values():
            self.assertFalse(t['inputSchema']['additionalProperties'])

    def test_unconfigured(self):
        self.assertEqual(self.m.call_tool('check_source_updates', {'source_id': 'synthetic'}, host_ctx={})['status'], 'unavailable')
        self.assertEqual(self.m.call_tool('list_source_packs', {}, host_ctx={})['status'], 'unavailable')

    def test_reject_bindings(self):
        for key in ('owner', 'chat_id', 'task_ref', 'budget_ref', 'credential_ref', 'pack_dir', 'path'):
            with self.assertRaises(ValueError):
                self.m.call_tool('list_source_packs', {'scope': {key: 'evil'}}, host_ctx={})

    def test_fake_updates_success(self):
        sink = Sink()
        ctx = dict(owner_ref='synthetic', task_ref='task-a', resolve_source=lambda ref: profile(),
                   fetch_port=Fetch({RULE: response()}), snapshot_sink=sink, clock=lambda: NOW)
        result = self.m.call_tool('check_source_updates', {'source_id': 'synthetic-rule'}, host_ctx=ctx)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(sink.calls)
