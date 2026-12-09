"""Plugin tests for mimi_skills disabled-skill non-execution boundary."""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


HERMES_SOURCE = Path(
    os.environ.get('HERMES_SOURCE')
    or str(Path(__file__).resolve().parents[4] / '.build/gb4-hermes-c07501ec/source')
)


class _FakeContext:
    def __init__(self):
        self.tools = {}
        self.hooks = {}

    def register_tool(self, *, name, toolset, schema, handler, check_fn, override=False):
        self.tools[name] = handler

    def register_hook(self, name, callback):
        self.hooks[name] = callback


class MimiSkillsPluginTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        env = patch.dict(os.environ, {'HERMES_HOME': self._tmp.name})
        env.start()
        self.addCleanup(env.stop)
        if HERMES_SOURCE.is_dir():
            p = patch.object(sys, 'path', [str(HERMES_SOURCE)] + sys.path)
            p.start()
            self.addCleanup(p.stop)

    def test_disabled_skill_blocked_before_native_read_and_pre_tool_call(self):
        if not HERMES_SOURCE.is_dir():
            self.skipTest('hermes source not present')
        from deploy.mimi_cli.mimi_skill_features import set_disabled_skills

        spec = importlib.util.spec_from_file_location(
            'test_mimi_skills_plugin',
            Path(__file__).resolve().parents[1] / '__init__.py',
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        ctx = _FakeContext()
        module.register(ctx)

        set_disabled_skills(['video-analysis'])
        self.addCleanup(set_disabled_skills, [])

        with patch('deploy.mimi_cli.mimi_skill_features.native_read', side_effect=AssertionError('must not invoke native_read')):
            res = json.loads(ctx.tools['skill_view']({'name': 'video-analysis'}))
            self.assertFalse(res['success'])
            self.assertEqual(res['error'], 'skill_disabled')

        blocked = ctx.hooks['pre_tool_call'](tool_name='skill_view', args={'name': 'video-analysis'})
        self.assertEqual(blocked['action'], 'block')
        self.assertIsNone(ctx.hooks['pre_tool_call'](tool_name='skill_view', args={'name': 'other-skill'}))
