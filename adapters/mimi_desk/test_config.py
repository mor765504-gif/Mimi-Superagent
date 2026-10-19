import json
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]


class ConfigurationTests(unittest.TestCase):
    def test_specialists_use_shared_listener_and_maint_preserves_im(self):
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
            if profile == 'maint':
                self.assertEqual(set(platforms), {'api_server'})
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

    def test_school_has_no_config_and_maint_installer_merges_fragment(self):
        config = json.loads((ROOT / 'adapters/mimi_desk/config.example.json').read_text())
        self.assertNotIn('school', config)
        script = (ROOT / 'sre/persona/deploy_maint.sh').read_text()
        self.assertIn('maint-api_server.snippet.yaml', script)

    def test_maint_installer_config_update_preserves_mcp_and_is_idempotent(self):
        import subprocess
        import sys
        import tempfile
        script = (ROOT / 'sre/persona/deploy_maint.sh').read_text()
        program = script.split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.yaml'
            preserved = {
                'feishu': {'enabled': True, 'extra': {'app_id': 'fake-app',
                    'app_secret': 'FAKE-placeholder-only', 'nested': {'keep': 'unchanged'}}},
                'wecom': {'enabled': True, 'extra': {'token': 'FAKE-wecom-placeholder'}},
            }
            path.write_text(yaml.safe_dump({'model': 'keep-existing-model',
                'plugins': {'enabled': ['keep-plugin']},
                'mcp_servers': {'assisthub-core': {'command': 'keep-core'}, 'github': {'command': 'keep-github'}},
                'platforms': {**preserved, 'api_server': {'enabled': False,
                    'extra': {'nested': {'keep': 'existing-api-setting'}}, 'host': '127.0.0.1'}},
                'platform_toolsets': {'wecom': ['keep-wecom-tool'],
                    'cron': ['memory', 'mcp-sre-agent']}}))
            fragment = yaml.safe_load((ROOT / 'deploy/hermes/maint-api_server.snippet.yaml').read_text())
            # Even an old fragment must never disable an existing platform.
            fragment['platforms']['feishu'] = {'enabled': False}
            fragment['platforms']['wecom'] = {'enabled': False}
            fragment['platforms']['api_server']['extra'] = {'nested': {'added': 'new-api-setting'}}
            fragment['platform_toolsets']['wecom'] = ['unwanted-replacement']
            command = [sys.executable, '-c', program, str(path)]
            subprocess.run(command, input=yaml.safe_dump(fragment), check=True, capture_output=True, text=True)
            first = path.read_text()
            subprocess.run(command, input=yaml.safe_dump(fragment), check=True, capture_output=True, text=True)
            self.assertEqual(first, path.read_text())
            config = yaml.safe_load(first)
            self.assertEqual(config['platforms']['api_server'], {'enabled': True,
                'extra': {'nested': {'keep': 'existing-api-setting', 'added': 'new-api-setting'}},
                'host': '127.0.0.1'})
            for name, platform in preserved.items():
                self.assertEqual(config['platforms'][name], platform)
                self.assertEqual(yaml.safe_dump(config['platforms'][name]), yaml.safe_dump(platform))
            self.assertEqual(config['platform_toolsets']['wecom'], ['keep-wecom-tool'])
            self.assertIn('mcp-sre-agent', config['platform_toolsets']['api_server'])
            self.assertEqual(config['mcp_servers']['github']['command'], 'keep-github')
            self.assertEqual(config['mcp_servers']['assisthub-core']['command'], 'keep-core')
            self.assertEqual(config['model'], 'keep-existing-model')
            self.assertEqual(config['plugins']['enabled'], ['keep-plugin'])

    def test_maint_fragment_read_failure_precedes_any_install(self):
        import subprocess
        import tempfile
        script = (ROOT / 'sre/persona/deploy_maint.sh').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'artifact/maint').mkdir(parents=True)
            (root / 'profile').mkdir()
            (root / 'checkout/sre/persona').mkdir(parents=True)
            # Run the real shell preflight with a missing root-side fragment.
            # Stop at the first mutating command so no deployment can be invoked.
            preflight = script.split('sh "$HERE/../../deploy/hermes/persona/deploy_persona.sh"', 1)[0]
            preflight = preflight.replace('HERE=$(cd "$(dirname "$0")" && pwd)',
                                          'HERE="%s"' % (root / 'checkout/sre/persona'))
            preflight = preflight.replace('P=/home/hermes/.hermes/profiles/maint',
                                          'P="%s"' % (root / 'profile'))
            preflight += 'echo MUTATION_REACHED\n'
            result = subprocess.run(['sh', '-s', '--', str(root / 'artifact')],
                                    input=preflight, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('MUTATION_REACHED', result.stdout)
            self.assertIn('maint-api_server.snippet.yaml', result.stderr)
