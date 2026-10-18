import json
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]


class ConfigurationTests(unittest.TestCase):
    def test_specialists_disable_im_and_use_shared_default_listener(self):
        config = json.loads((ROOT / 'adapters/mimi_desk/config.example.json').read_text())
        listener = config['listener']
        self.assertEqual(listener, {'host': '127.0.0.1', 'port': 8642})
        paths = {p: ROOT / ('deploy/hermes/%s/api_server.snippet.yaml' % p)
                 for p in ('ai-daily', 'frugal', 'link-intake')}
        paths['maint'] = ROOT / 'deploy/hermes/maint-api_server.snippet.yaml'
        for profile, path in paths.items():
            snippet = yaml.safe_load(path.read_text())
            platforms = snippet['platforms']
            self.assertEqual(platforms['api_server'], {'enabled': True})
            self.assertTrue(platforms['api_server']['enabled'])
            self.assertNotIn('key', platforms['api_server'])
            self.assertNotIn('port', platforms['api_server'])
            self.assertNotIn('extra', platforms['api_server'])
            self.assertIn('/etc/assisthub-core/mimi-desk/%s.key' % profile,
                          config['profiles'][profile]['key_file'])
            for name, value in platforms.items():
                if name != 'api_server':
                    self.assertFalse(value['enabled'])
            self.assertIn('api_server', snippet['platform_toolsets'])
            self.assertNotIn('school', config['profiles'])

    def test_default_fragment_documents_multiplexed_mcp_parameters(self):
        snippet = yaml.safe_load((ROOT / 'deploy/hermes/default/mimi-desk.snippet.yaml').read_text())
        text = (ROOT / 'deploy/hermes/default/mimi-desk.snippet.yaml').read_text()
        self.assertIn('http://127.0.0.1:<listener.port>/p/<profile>/v1', text)
        self.assertIn('/etc/assisthub-core/mimi-desk/<profile>.key', text)
        self.assertEqual(snippet['platforms']['api_server'], {
            'enabled': True, 'host': '127.0.0.1', 'port': 8642})
        entry = snippet['mcp_servers']['mimi-desk']
        self.assertIn('adapters.mimi_desk.mcp_server', entry['args'])

    def test_default_fragment_installs_mcp_and_host_hook_only(self):
        snippet = yaml.safe_load((ROOT / 'deploy/hermes/default/mimi-desk.snippet.yaml').read_text())
        entry = snippet['mcp_servers']['mimi-desk']
        self.assertIn('adapters.mimi_desk.mcp_server', entry['args'])
        self.assertIn('mimi_desk_ingress', snippet['plugins']['enabled'])
        self.assertNotIn('HERMES_SESSION_CHAT_TYPE', entry.get('env', {}))
        self.assertGreater(entry['timeout'], 180)
