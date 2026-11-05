import tempfile
import unittest
from pathlib import Path

from deploy.mimi_cli.mimi_context_features import PLUGINS, component_hash, install_plugins


class PluginInstallTests(unittest.TestCase):
    def test_upgrade_and_local_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); src = root/'src'; home = root/'home'; home.mkdir()
            for name in PLUGINS:
                (src/name).mkdir(parents=True)
                (src/name/'plugin.py').write_text('version 1')
            first = install_plugins(home, src)
            (src/PLUGINS[0]/'plugin.py').write_text('version 2')
            second = install_plugins(home, src)
            self.assertNotEqual(first[PLUGINS[0]], second[PLUGINS[0]])
            backup = home/'mimi-context-plugin-backups'/f'{PLUGINS[0]}-{first[PLUGINS[0]]}'
            self.assertEqual(component_hash(backup), first[PLUGINS[0]])
            (home/'plugins'/PLUGINS[1]/'plugin.py').write_text('user edit')
            (src/PLUGINS[1]/'plugin.py').write_text('version 2')
            with self.assertRaisesRegex(ValueError, 'plugin_local_changes'):
                install_plugins(home, src)
            self.assertEqual((home/'plugins'/PLUGINS[1]/'plugin.py').read_text(), 'user edit')

class MemoryBindingTests(unittest.TestCase):
    def test_native_named_home_and_shared_scope(self):
        import json
        from deploy.hermes.plugins.mimi_memory.core_port import read_binding
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root/'config.yaml').write_text('{}')
            home = root/'profiles'/'ai-daily'; home.mkdir(parents=True)
            binding = dict(owner_ref='owner', owner_user_id='owner', profile='ai-daily',
                           home=str(home), read_scopes=['shared'], write_scopes=['shared'])
            (home/'mimi_memory.json').write_text(json.dumps(binding))
            self.assertEqual(read_binding(home), binding)
            binding['profile'] = 'other'
            (home/'mimi_memory.json').write_text(json.dumps(binding))
            with self.assertRaisesRegex(ValueError, 'binding_nested_home'):
                read_binding(home)
            binding['profile'] = 'ai-daily'; binding['read_scopes'] = ['work:default']
            (home/'mimi_memory.json').write_text(json.dumps(binding))
            with self.assertRaisesRegex(ValueError, 'binding_invalid_scope'):
                read_binding(home)
