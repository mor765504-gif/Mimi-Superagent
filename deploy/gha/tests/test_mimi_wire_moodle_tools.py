"""Execute the deployed tools/list gate bodies with synthetic Core clients only."""
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from assisthub_core import tools
from assisthub_core.tools import mcp_server

ROOT = Path(__file__).resolve().parents[3]
EXPECTED = {'search_moodle', 'read_moodle', 'get_moodle_assignment_bundle',
            'get_moodle_changes', 'export_moodle_materials'}


def gate_body(script, marker):
    source = (ROOT / 'deploy/gha' / script).read_text()
    found = re.search(r"<<'PY'\n# " + re.escape(marker) + r"\n(.*?)\nPY", source, re.S)
    if found is None:
        raise AssertionError('missing executable gate: ' + marker)
    return compile(found[1], script + ':' + marker, 'exec')


class MoodleToolsGates(unittest.TestCase):
    def preflight(self):
        body = gate_body('mimi-wire-moodle-core.sh', 'moodle-tools-preflight')
        with patch.object(sys, 'argv', ['-', str(ROOT), 'moodle-tools-preflight']):
            exec(body, {})

    def test_preflight_accepts_package_and_enabled_disabled_mcp(self):
        with patch.object(mcp_server.CoreClient, 'tool', side_effect=AssertionError('real socket forbidden')):
            self.preflight()

    def test_preflight_rejects_missing_package_export(self):
        with patch.object(tools, 'EXPOSED_TOOLS', tuple(n for n in tools.EXPOSED_TOOLS
                                                       if n != 'export_moodle_materials')):
            with self.assertRaises(AssertionError):
                self.preflight()

    def test_preflight_rejects_hidden_enabled_or_leaked_disabled_tools(self):
        for names in (set(tools.EXPOSED_TOOLS) - EXPECTED, set(tools.EXPOSED_TOOLS)):
            with self.subTest(names=names), patch.object(mcp_server, 'handle_message',
                    return_value={'result': {'tools': [{'name': n} for n in names]}}):
                with self.assertRaises(AssertionError):
                    self.preflight()

    def verify(self, enabled, missing=None):
        body = gate_body('mimi-wire-moodle-core.sh', 'moodle-tools-verify')
        fake = Mock()
        fake.tool.return_value = {'data': {'capabilities': {'moodle_gateway': enabled}}}
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'runtime.json'
            config.write_text(json.dumps({'core': {'socket': 'synthetic-unused'}}))
            with patch.object(sys, 'argv', ['-', str(ROOT), str(config), 'moodle-tools-verify']), \
                 patch.object(mcp_server, 'CoreClient', return_value=fake):
                if missing:
                    names = set(tools.EXPOSED_TOOLS) - {missing}
                    with patch.object(mcp_server, 'handle_message', return_value={
                            'result': {'tools': [{'name': n} for n in names]}}):
                        exec(body, {})
                else:
                    exec(body, {})
        fake.tool.assert_called_once_with('get_system_overview', {})

    def test_live_gate_accepts_all_five_without_calling_moodle_or_export(self):
        self.verify(True)

    def test_live_gate_rejects_unconfigured_host_and_each_missing_tool(self):
        with self.assertRaises(AssertionError):
            self.verify(False)
        for name in EXPECTED:
            with self.subTest(missing=name), self.assertRaises(AssertionError):
                self.verify(True, missing=name)

    def test_unchanged_expansion_gate_accepts_unconfigured_gateway(self):
        body = gate_body('mimi-expansion-core.sh', 'core-verify')
        fake = Mock()
        fake.call.return_value = {'schema_version': 18}
        def response(name, args):
            if name == 'get_system_overview':
                return {'data': {'capabilities': {'moodle_gateway': False}}}
            return {'status': 'ok', 'data': {}}
        fake.tool.side_effect = response
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'synthetic.sqlite'
            with sqlite3.connect(db) as conn:
                conn.execute('CREATE TABLE schema_meta(key TEXT, value TEXT)')
                conn.execute("INSERT INTO schema_meta VALUES('schema_version','18')")
            with patch.object(sys, 'argv', ['-', 'core-verify', 'synthetic-unused', str(db)]), \
                 patch('assisthub_core.core_protocol.CoreClient', return_value=fake), \
                 patch.object(mcp_server, 'CoreClient', return_value=fake):
                exec(body, {})
        self.assertEqual([call.args[0] for call in fake.tool.call_args_list],
                         ['get_system_overview', 'get_moodle_assignments', 'get_attendance'])
