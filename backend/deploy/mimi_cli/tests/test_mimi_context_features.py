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

class PrepareTests(unittest.TestCase):
    def test_prepare_keeps_config_plugins_and_feed_role_and_repeats(self):
        import json
        import yaml
        from deploy.mimi_cli.mimi_context_features import prepare_profiles
        distribution = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve(); feed = home/'profiles/ai-daily'; feed.mkdir(parents=True)
            (home/'config.yaml').write_text('model:\n  default: fixture-model\n  provider: deepseek\nplugins:\n  enabled: [custom_tool]\n')
            (feed/'config.yaml').write_text('model:\n  default: feed-model\nplugins:\n  enabled: [feed_custom]\n')
            grant = dict(owner_ref='owner', scope='shared', read=True, write=True)
            prepare_profiles(home, distribution, home/'host.sock', grant)
            prepare_profiles(home, distribution, home/'host.sock', grant)
            primary = yaml.safe_load((home/'config.yaml').read_text())
            daily = yaml.safe_load((feed/'config.yaml').read_text())
            self.assertEqual(primary['model']['default'], 'fixture-model')
            self.assertIn('custom_tool', primary['plugins']['enabled'])
            self.assertEqual(daily['model']['default'], 'feed-model')
            self.assertIn('feed_custom', daily['plugins']['enabled'])
            self.assertNotIn('mimi_tavern', daily['plugins']['enabled'])
            self.assertEqual(json.loads((feed/'mimi_memory.json').read_text())['read_scopes'], ['shared'])
            self.assertIn('Mimi', (home/'SOUL.md').read_text())
            self.assertFalse((feed/'persona/bundle.json').exists())
            (home/'SOUL.md').write_text('custom persona')
            with self.assertRaisesRegex(ValueError, 'persona_local_changes'):
                prepare_profiles(home, distribution, home/'host.sock', grant)
            self.assertEqual((home/'SOUL.md').read_text(), 'custom persona')
