import importlib
import sys
import types
import unittest
from unittest.mock import patch


class NativeSkillReadersTests(unittest.TestCase):
    def test_registration_exposes_only_native_readers_and_preserves_ingress_hooks(self):
        registered = {}
        hooks = {}
        fake = types.ModuleType("toolsets")
        def register(name, description, tools=None, includes=None):
            registered[name] = {"tools": tools, "includes": includes}
        fake.create_custom_toolset = register
        plugin = importlib.import_module("deploy.hermes.plugins.default_ingress")
        with patch.dict(sys.modules, {"toolsets": fake}):
            plugin.register(types.SimpleNamespace(register_hook=lambda n, f: hooks.update({n: f})))
        self.assertEqual(registered, {"assisthub-skills-read": {
            "tools": ["skills_list", "skill_view"], "includes": None}})
        self.assertEqual(set(hooks), {"pre_llm_call", "pre_tool_call", "pre_command"})


if __name__ == "__main__":
    unittest.main()
