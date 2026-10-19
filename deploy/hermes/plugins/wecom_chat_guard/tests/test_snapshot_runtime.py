"""Exercise the frozen Hermes API in an isolated, credential-free subprocess."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

PLUGIN = Path(__file__).resolve().parents[1]


class SnapshotRuntimeTest(unittest.TestCase):
    def test_native_plugin_dispatch_and_office_adapter_admission(self):
        snapshot = Path(os.environ.get("HERMES_SOURCE_ROOT", str(
            Path.home() / "Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017")))
        if not (snapshot / "hermes_cli/plugins.py").is_file():
            self.skipTest("set HERMES_SOURCE_ROOT to the read-only Hermes snapshot")
        code = textwrap.dedent('''
            import importlib.util
            import os
            from pathlib import Path
            import sys
            import unittest
            import yaml
            from hermes_cli.plugins import PluginContext, PluginManager
            from hermes_cli.plugins_manifest import parse_manifest_file
            from gateway.session_context import set_session_vars, clear_session_vars
            from hermes_cli.tools_config import _get_platform_tools
            from gateway.config import PlatformConfig
            from plugins.platforms.wecom.adapter import WeComAdapter

            plugin = Path(sys.argv.pop())
            office = plugin.parents[1] / 'wecom-office'

            def load(name, path):
                spec = importlib.util.spec_from_file_location(name, path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module

            class NativeContractTest(unittest.TestCase):
                def test_policy_dispatch_uses_plugin_settings_and_session_context(self):
                    Path(os.environ['HERMES_HOME'], 'config.yaml').write_text(yaml.safe_dump({
                        'plugins': {'entries': {'wecom_chat_guard': {'settings': {
                            'public_tools': ['web_search']}}}}}))
                    manifest = parse_manifest_file(plugin / 'plugin.yaml', plugin, 'user', '')
                    self.assertIsNotNone(manifest)
                    manager = PluginManager()
                    guard = load('guard', plugin / '__init__.py')
                    guard.register(PluginContext(manifest, manager))
                    tokens = set_session_vars(platform='wecom', chat_type='group', profile='default')
                    try:
                        for name in ('terminal', 'web_extract'):
                            results = manager.invoke_hook('pre_tool_call', tool_name=name, args={})
                            self.assertTrue(any(r and r.get('action') == 'block' for r in results), results)
                        self.assertFalse(any(manager.invoke_hook('pre_tool_call', tool_name='web_search', args={})))
                    finally:
                        clear_session_vars(tokens)
                    tokens = set_session_vars(platform='wecom', chat_type='dm', profile='default')
                    try:
                        self.assertFalse(any(manager.invoke_hook('pre_tool_call', tool_name='terminal', args={})))
                    finally:
                        clear_session_vars(tokens)

                def test_rendered_allowlists_reach_native_adapter_without_connecting(self):
                    renderer = load('renderer', office / 'render_config.py')
                    os.environ['ASSISTHUB_WECOM_GROUP_CHAT_IDS'] = 'test-group-a,test-group-b'
                    config = renderer.render_config()
                    self.assertEqual(_get_platform_tools(config, 'wecom'), {'web'})
                    adapter = WeComAdapter(PlatformConfig.from_dict(config['platforms']['wecom']))
                    self.assertTrue(adapter._is_group_allowed('test-group-a', 'test-user'))
                    self.assertFalse(adapter._is_group_allowed('another-group', 'test-user'))
                    self.assertFalse(adapter._is_dm_intake_allowed('test-user'))
                    os.environ['ASSISTHUB_WECOM_OWNER_USERID'] = 'test-owner'
                    config = renderer.render_config('default')
                    private = WeComAdapter(PlatformConfig.from_dict(config['platforms']['wecom']))
                    self.assertTrue(private._is_dm_intake_allowed('test-owner'))
                    self.assertFalse(private._is_dm_intake_allowed('test-other'))
                    self.assertFalse(private._is_group_allowed('test-group-a', 'test-owner'))

            unittest.main(verbosity=2)
        ''')
        with tempfile.TemporaryDirectory(prefix="wecom-b2-snapshot-") as home:
            # No inherited .env, credentials, plugin paths, services or profile state.
            env = {"PATH": os.defpath, "HOME": home, "HERMES_HOME": home,
                   "PYTHONPATH": str(snapshot), "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run([sys.executable, "-c", code, str(PLUGIN)],
                                    env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Ran 2 tests", result.stderr)
