import json
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]


class ConfigurationTests(unittest.TestCase):
    def test_specialists_disable_im_and_match_local_client_endpoints(self):
        config = json.loads((ROOT / 'adapters/mimi_desk/config.example.json').read_text())
        paths = {p: ROOT / ('deploy/hermes/%s/api_server.snippet.yaml' % p)
                 for p in ('ai-daily', 'frugal', 'link-intake')}
        paths['maint'] = ROOT / 'deploy/hermes/maint-api_server.snippet.yaml'
        for profile, path in paths.items():
            snippet = yaml.safe_load(path.read_text())
            platforms = snippet['platforms']
            self.assertEqual(platforms['api_server']['host'], '127.0.0.1')
            self.assertTrue(platforms['api_server']['enabled'])
            self.assertNotIn('key', platforms['api_server'])
            self.assertNotIn('extra', platforms['api_server'])
            self.assertEqual(config['profiles'][profile]['url'],
                             'http://127.0.0.1:%s' % platforms['api_server']['port'])
            for name, value in platforms.items():
                if name != 'api_server':
                    self.assertFalse(value['enabled'])
            self.assertIn('api_server', snippet['platform_toolsets'])
            self.assertNotIn('school', config['profiles'])

    def test_default_fragment_installs_mcp_and_host_hook_only(self):
        snippet = yaml.safe_load((ROOT / 'deploy/hermes/default/mimi-desk.snippet.yaml').read_text())
        entry = snippet['mcp_servers']['mimi-desk']
        self.assertIn('adapters.mimi_desk.mcp_server', entry['args'])
        self.assertIn('mimi_desk_ingress', snippet['plugins']['enabled'])
        self.assertNotIn('HERMES_SESSION_CHAT_TYPE', entry.get('env', {}))
        self.assertGreater(entry['timeout'], 180)
