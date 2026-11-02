import inspect
from pathlib import Path
from unittest.mock import patch

from fake_core_port import MemoryCase, PLUGIN


class LoaderTests(MemoryCase):
    def test_real_hermes_abc_is_fully_implemented(self):
        from agent.memory_provider import MemoryProvider
        cls = self.provider_class()
        self.assertEqual(MemoryProvider.__abstractmethods__,
                         frozenset({'name', 'is_available', 'initialize', 'get_tool_schemas'}))
        self.assertTrue(issubclass(cls, MemoryProvider))
        self.assertEqual(cls.__abstractmethods__, frozenset())
        self.assertEqual(cls().name, 'mimi_memory')
        self.assertEqual(str(inspect.signature(MemoryProvider.initialize)),
                         "(self, session_id: 'str', **kwargs) -> 'None'")

    def test_real_loader_discovers_and_loads_temp_home_plugin(self):
        self.provider_class()
        from plugins.memory import load_memory_provider, discover_memory_providers
        from agent.memory_provider import MemoryProvider
        (self.a / 'plugins').mkdir()
        (self.a / 'plugins/mimi_memory').symlink_to(PLUGIN, target_is_directory=True)
        (self.a / 'config.yaml').write_text('memory: {provider: mimi_memory}\n')
        (self.a / 'mimi_memory.json').unlink()
        # Only our provider may be probed; no third-party provider credentials/imports.
        with patch('plugins.memory._MEMORY_PLUGINS_DIR', self.b / 'empty-bundled'), \
             patch('plugins.memory._iter_entry_points', return_value=[]):
            provider = load_memory_provider('mimi_memory')
            self.assertIsInstance(provider, MemoryProvider)
            self.assertEqual(type(provider).__name__, 'MimiMemoryProvider')
            self.assertEqual(Path(inspect.getfile(type(provider))).resolve(), PLUGIN / 'provider.py')
            self.assertFalse(provider.is_available())
            self.assertIn('mimi_memory', [name for name, _, _ in discover_memory_providers()])

    def test_real_toolset_gate_requires_memory(self):
        self.provider_class()
        from agent.memory_manager import memory_provider_tools_enabled
        self.assertFalse(memory_provider_tools_enabled(['web', 'delegation']))
        self.assertTrue(memory_provider_tools_enabled(['web', 'delegation', 'memory']))
        self.assertFalse(memory_provider_tools_enabled(['memory'], ['memory']))
