import importlib.util
import inspect
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace


HERMES_SOURCE = Path.home() / '.hermes/hermes-agent'


class FakeContext:
    def __init__(self):
        self.sections = []
        self.hooks = []

    def register_system_prompt_section(self, name, content):
        self.sections.append((name, content))

    def register_hook(self, name, callback):
        self.hooks.append((name, callback))

    def register_tool(self, *args, **kwargs):
        raise AssertionError('R1 must not register tools')


class PluginTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {'HERMES_HOME': home.name})
        env.start()
        self.addCleanup(env.stop)
        path = patch.object(sys, 'path', [str(HERMES_SOURCE)] + sys.path)
        path.start()
        self.addCleanup(path.stop)

    def load_plugin(self):
        spec = importlib.util.spec_from_file_location('r1_mimi_capabilities', Path(__file__).parents[1] / '__init__.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        ctx = FakeContext()
        module.register(ctx)
        return module, ctx

    def test_real_hermes_hook_signatures(self):
        from hermes_cli.plugins import PluginContext, VALID_HOOKS
        self.assertTrue({'id', 'content', 'position', 'max_chars'} <= set(
            inspect.signature(PluginContext.register_system_prompt_section).parameters))
        self.assertTrue({'hook_name', 'callback'} <= set(inspect.signature(PluginContext.register_hook).parameters))
        self.assertIn('transform_tool_result', VALID_HOOKS)

    def test_registration_only_system_section_and_result_hook(self):
        module, ctx = self.load_plugin()
        self.assertEqual([name for name, _ in ctx.sections], ['mimi.capabilities'])
        self.assertTrue(callable(ctx.sections[0][1]))
        self.assertEqual([name for name, _ in ctx.hooks], ['transform_tool_result'])

    def probes(self, entries, config):
        from tools.registry import registry
        from hermes_cli import config as hermes_config
        self.enterContext(patch.object(registry, 'get_all_tool_names', return_value=list(entries)))
        self.enterContext(patch.object(registry, 'get_entry', side_effect=lambda name: entries.get(name)))
        self.enterContext(patch.object(hermes_config, 'load_config_readonly', return_value=config))

    def test_actual_registry_and_readonly_config_probes(self):
        module, ctx = self.load_plugin()
        good = SimpleNamespace(check_fn=lambda: True)
        self.probes(dict(delegate_task=good, web_search=good,
                         mcp__research_export__research_export=good, mcp__scholar_raw__openalex_search=good),
                    dict(delegation=dict(provider='anthropic', model='claude-opus-5-5', fallback_providers=[])))
        text = ctx.sections[0][1](dict(model='deepseek', provider='openrouter'))
        for name in ('delegate_task', 'research_export', 'web_search', '学术库', 'claude-opus-5-5'):
            self.assertIn(name, text)
        self.assertNotIn('当前不可用', text)

    def test_registry_exception_fails_closed_without_diagnostics(self):
        module, ctx = self.load_plugin()
        from tools.registry import registry
        from hermes_cli.config import load_config_readonly
        with (patch.object(registry, 'get_entry', side_effect=RuntimeError('private synthetic diagnostic')),
              patch.object(registry, 'get_all_tool_names', side_effect=RuntimeError('synthetic'))):
            text = ctx.sections[0][1]({})
        self.assertGreaterEqual(text.count('当前不可用'), 4)
        self.assertNotIn('private synthetic diagnostic', text)
        self.assertNotIn('可以调用 delegate_task', text)

    def test_check_false_or_exception_is_unavailable(self):
        module, ctx = self.load_plugin()
        def broken():
            raise RuntimeError('synthetic')
        self.probes(dict(delegate_task=SimpleNamespace(check_fn=broken), web_search=SimpleNamespace(check_fn=lambda: False),
                         mcp__research_export__research_export=SimpleNamespace(check_fn=broken),
                         mcp__scholar_raw__openalex_search=SimpleNamespace(check_fn=broken)),
                    dict(delegation=dict(model='claude-opus-5-5')))
        self.assertGreaterEqual(ctx.sections[0][1]({}).count('当前不可用'), 4)

    def test_missing_tools_do_not_claim_available(self):
        module, ctx = self.load_plugin()
        self.probes({}, dict(delegation=dict(model='claude-opus-5-5')))
        self.assertGreaterEqual(ctx.sections[0][1]({}).count('当前不可用'), 4)

    def test_result_hook_only_delegate_and_actual_model(self):
        module, ctx = self.load_plugin()
        self.probes({}, dict(delegation=dict(model='claude-opus-5-5')))
        hook = ctx.hooks[0][1]
        raw = '{"results": [{"model": "deepseek"}]}'
        self.assertIsNone(hook(tool_name='web_search', result=raw, args={}))
        self.assertIn('本次实际由 deepseek 完成，不是 claude-opus-5-5',
                      hook(tool_name='delegate_task', result=raw, args={}, status='ok'))
        self.assertIsNone(hook(tool_name='delegate_task', result='not json', args={}))

    def test_config_exception_does_not_claim_delegate(self):
        module, ctx = self.load_plugin()
        self.probes({'delegate_task': SimpleNamespace(check_fn=None)}, {})
        from hermes_cli import config
        with patch.object(config, 'load_config_readonly', side_effect=RuntimeError('synthetic')):
            self.assertNotIn('可以调用 delegate_task', ctx.sections[0][1]({}))
            self.assertIsNone(ctx.hooks[0][1](tool_name='delegate_task', result='{"model": "deepseek"}'))


if __name__ == '__main__':
    unittest.main()
