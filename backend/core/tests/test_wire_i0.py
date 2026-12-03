from core.tests.authority_fixture import trusted_tools
"""Offline I0 visibility/preflight contracts; no sockets/providers."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from assisthub_core import tools
from assisthub_core.tools import mcp_server as mcp, registry
from assisthub_core.tools.moodle_gateway import TOOL_NAMES
from assisthub_core.contracts import NAMED_TOOLS
from adapters.secretary_school import preflight
from adapters.secretary_school.tests.test_preflight import PreflightTests as _PreflightFixture

ROOT = Path(__file__).resolve().parents[2]

class VisibilityTests(unittest.TestCase):
    def test_package_candidates_include_reviewed_five_once(self):
        for name in TOOL_NAMES:
            self.assertIn(name, tools.ALLOWED_TOOLS)
            self.assertEqual(tools._CANDIDATES.count(name), 1)
            self.assertEqual(tools.EXPOSED_TOOLS.count(name), 1)

    def dispatcher(self, enabled):
        d = mcp.CoreDispatcher('/synthetic/unused',binding_ref='trusted-synthetic-ref')
        d.client.tool_discovery = lambda: [n for n in mcp.EXPOSED_TOOLS if enabled or n not in TOOL_NAMES]
        d.client.tool = lambda n,a: {'data': {'capabilities': {'moodle_gateway': enabled}}}
        d.call = lambda n,a: d.client.tool(n,a)
        return d

    def names(self, dispatcher):
        return {s['name'] for s in mcp.handle_message({'id':1,'method':'tools/list'}, dispatcher)['result']['tools']}

    def test_gateway_configured_exposes_exact_five(self):
        base = self.names(None)
        self.assertEqual(self.names(self.dispatcher(True)) - base, set(TOOL_NAMES))
        self.assertFalse(set(TOOL_NAMES) & self.names(self.dispatcher(False)))
        self.assertEqual(NAMED_TOOLS['export_moodle_materials'], 'P1')

    def test_list_discovers_host_once_and_legacy_call_does_not_discover(self):
        from unittest.mock import Mock
        d=self.dispatcher(True)
        d.client.tool=Mock(return_value={'data':{'capabilities':{'moodle_gateway':True}}})
        self.names(d)
        # Discovery uses the dedicated current-authority projection.
        d.client.tool.assert_not_called()
        d.client.tool.reset_mock()
        mcp.handle_message({'id':2,'method':'tools/call','params':{'name':'get_tasks','arguments':{}}},d)
        d.client.tool.assert_called_once_with('get_tasks',{})

    def test_unreachable_host_hides_tools_and_rejects_calls(self):
        d = self.dispatcher(True)
        d.client.tool = lambda *a: (_ for _ in ()).throw(RuntimeError('offline'))
        d.client.tool_discovery=lambda: (_ for _ in ()).throw(RuntimeError('offline'))
        list_response = mcp.handle_message({'id':1,'method':'tools/list'}, d)
        self.assertNotIn('result', list_response)
        self.assertEqual(list_response['error']['code'], -32000)
        for name in TOOL_NAMES:
            response=mcp.handle_message({'id':2,'method':'tools/call','params':{'name':name}},d)
            self.assertTrue(response['result']['isError'])

    def test_current_discovery_hides_denied_tools_and_call_rechecks_core(self):
        from unittest.mock import Mock
        d=self.dispatcher(False)
        d.client.tool_discovery=Mock(return_value=[n for n in mcp.EXPOSED_TOOLS if n not in TOOL_NAMES])
        d.client.tool=Mock(side_effect=RuntimeError('current permission denied'))
        self.assertFalse(set(TOOL_NAMES)&self.names(d))
        d.client.tool_discovery.assert_called_once_with()
        for name in TOOL_NAMES:
            response=mcp.handle_message({'id':2,'method':'tools/call','params':{'name':name}},d)
            self.assertTrue(response['result']['isError'])
        self.assertEqual(d.client.tool.call_count,len(TOOL_NAMES))
        d.client.tool_discovery.assert_called_once_with()

    def test_schemas_match_existing_gateway_and_legacy_hidden(self):
        from adapters.moodle_gateway.mcp_server import TOOLS
        specs = {s['name']:s for s in mcp.TOOL_SPECS}
        for spec in TOOLS:
            self.assertEqual(specs[spec['name']], spec)
        self.assertFalse(set(TOOL_NAMES) & self.names(None))

    def test_overview_reports_host_binding_without_session(self):
        from datetime import datetime, timezone
        ctx=registry.ToolContext(lambda:None,{},now=lambda:datetime.now(timezone.utc),moodle_gateway=object(), **trusted_tools())
        with patch.object(registry,'_component_health_rows',return_value=[]), patch.object(registry,'_source_data_times',return_value={}), patch.object(registry,'_get_system_overview',return_value={'data':{}}):
            ctx.reader=lambda: type('Reader',(),{'close':lambda s:None})()
            self.assertIs(registry._dispatch_get_system_overview({},ctx)['data']['capabilities']['moodle_gateway'],True)

    def test_candidate_passes_existing_core_deployment_preflight(self):
        from adapters.moodle_gateway.deployment import preflight_config
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            auth = root / 'synthetic-auth.json'
            auth.write_text(json.dumps({'userid': 42, 'origin': 'https://moodle.example.test'}))
            auth.chmod(0o600)
            for name in ('staging', 'spool'):
                (root / name).mkdir(mode=0o700)
            config = root / 'runtime.json'
            config.write_text(json.dumps({'moodle_gateway': {
                'account_ref': '42', 'site_ref': 'https://moodle.example.test',
                'staging_dir': str(root / 'staging'), 'spool_dir': str(root / 'spool')}}))
            with patch.dict(os.environ, {'MOODLE_GATEWAY_AUTH_STATE_REF': str(auth)}), \
                 patch('adapters.moodle_gateway.runtime.runtime_factory') as factory:
                preflight_config(config)
            factory.assert_called_once()

class OptionalPreflightTests(_PreflightFixture):
    # Reuse synthetic fixture setup, not the inherited test suite.
    def test_pre_staged_multimodal_toolset_enables_existing_wire_script(self):
        # No additional MCP entry/tool is allowed by this dormant toolset.
        self.config['mcp_servers']['moodle-core']=copy.deepcopy(json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())['mcp_servers']['moodle-core'])
        self.config['mcp_servers']['moodle-core']['enabled']=True
        for surface in ('cli','feishu'):
            self.config['platform_toolsets'][surface]=preflight.RESEARCH_TOOLSETS+['mcp-multimodal','mcp-moodle-core']
        self.save();self.assertTrue(self.checks()['mcp.tool_allowlist'])
        self.config['mcp_servers']['multimodal']['enabled']=True
        self.save();self.assertTrue(self.checks()['mcp.tool_allowlist'])

    def test_enabled_entries_require_exact_tools_and_conditional_toolsets(self):
        config=self.config
        sample=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        config['mcp_servers']['moodle-core']=copy.deepcopy(sample.get('moodle-core',sample['mcp_servers'].get('moodle-core',{})))
        config['mcp_servers']['moodle-core']['enabled']=True
        config['mcp_servers']['multimodal']['enabled']=True
        for surface in ('feishu','cli'):
            config['platform_toolsets'][surface]=preflight.RESEARCH_TOOLSETS+['mcp-multimodal','mcp-moodle-core']
        self.save()
        checks=self.checks()
        self.assertEqual(checks['mcp.tool_allowlist'],True)
        for name in ('multimodal','moodle-core'):
            saved=copy.deepcopy(config['mcp_servers'][name])
            for mutate in (lambda e:e['tools']['include'].append('arbitrary'),lambda e:e['tools'].update(exclude=['inspect_media']),lambda e:e['tools']['include'].append(e['tools']['include'][0])):
                config['mcp_servers'][name]=copy.deepcopy(saved);mutate(config['mcp_servers'][name]);self.save()
                self.assertNotEqual(self.checks()['mcp.tool_allowlist'],True)
            config['mcp_servers'][name]=saved
        config['mcp_servers']['grounding']['enabled']=True;self.save()
        self.assertNotEqual(self.checks()['mcp.tool_allowlist'],True)

# Avoid running inherited tests twice: unittest discovers methods on subclasses.
for name in dir(_PreflightFixture):
    if name.startswith('test_'): setattr(OptionalPreflightTests,name,None)

del _PreflightFixture
