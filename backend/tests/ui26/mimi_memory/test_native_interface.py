"""The Core test needs only a pinned native interface, with no import leakage."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch


BACKEND = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).parent/'native_interface'


class NativeInterfaceTests(unittest.TestCase):
    def load_core_test(self):
        spec = importlib.util.spec_from_file_location(
            '_u05_core_portability_check', BACKEND/'core/tests/test_ui26_mimi_memory.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_pinned_interface_and_license_bytes(self):
        provenance = json.loads((FIXTURE/'PROVENANCE.json').read_text())
        self.assertEqual(provenance['commit'], 'c07501ec411b5364e5b12b7258c25a6a4c758545')
        for name, key in [('memory_provider.py', 'sha256'), ('LICENSE', 'license_sha256')]:
            self.assertEqual(hashlib.sha256((FIXTURE/name).read_bytes()).hexdigest(), provenance[key])

    def test_production_provider_uses_actual_abc_without_leaking_native_aliases(self):
        names = ('agent', 'agent.memory_provider', 'mimi_memory', 'mimi_memory.provider')
        # A foreign/native test may already own these names. Preserve its objects.
        sentinels = {name: ModuleType(name) for name in names}
        with patch.dict(sys.modules, sentinels):
            module = self.load_core_test()
            provider = module.MimiMemoryProvider()
            base, = type(provider).__bases__
            self.assertEqual(base.__name__, 'MemoryProvider')
            self.assertEqual(type(provider).__abstractmethods__, frozenset())
            self.assertEqual(Path(base.initialize.__code__.co_filename), FIXTURE/'memory_provider.py')
            self.assertEqual(Path(type(provider).initialize.__code__.co_filename),
                             BACKEND/'deploy/hermes/plugins/mimi_memory/provider.py')
            self.assertEqual(provider.unavailable_reason(), 'not_initialized')
            for name in names:
                self.assertIs(sys.modules[name], sentinels[name])

    def test_missing_native_namespace_is_not_installed_by_test_import(self):
        names = ('agent', 'agent.memory_provider', 'mimi_memory', 'mimi_memory.provider')
        with patch.dict(sys.modules):
            for name in names:
                sys.modules.pop(name, None)
            before = list(sys.path)
            self.load_core_test()
            for name in names:
                self.assertNotIn(name, sys.modules)
            # Only the repository root is used; no native or plugin path is added.
            self.assertEqual(sys.path, [str(BACKEND)] + before)


if __name__ == '__main__':
    unittest.main()
