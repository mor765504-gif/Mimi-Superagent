import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'state'))
import redact  # noqa: E402

SALT = b'test-salt'


class RedactTests(unittest.TestCase):
    def test_json_masks_secret_keys_and_keeps_structure(self):
        cfg = {'inbounds': [{'type': 'vless', 'listen_port': 8445,
                             'users': [{'name': 'u1', 'uuid': 'DUMMY-UUID-1234567890'}],
                             'tls': {'reality': {'private_key': 'PRIVKEYPRIVKEYPRIVKEY', 'short_id': ['abcd']}}},
                            {'type': 'hysteria2', 'users': [{'name': 'u1', 'pass' + 'word': 'HY2PASSWORDHY2'}]}],
               'outbounds': [{'type': 'http', 'server': '1.2.3.4', 'username': 'up', 'pass' + 'word': 'UPSTREAMPW123'}]}
        out = redact.redact_json(cfg, SALT)
        text = json.dumps(out)
        for secret in ('DUMMY-UUID-1234567890', 'PRIVKEYPRIVKEYPRIVKEY', 'abcd', 'HY2PASSWORDHY2', 'UPSTREAMPW123'):
            self.assertNotIn(secret, text)
        self.assertEqual(out['inbounds'][0]['users'][0]['name'], 'u1')
        self.assertEqual(out['inbounds'][0]['listen_port'], 8445)
        self.assertEqual(out['outbounds'][0]['server'], '1.2.3.4')
        # Same value, same mask: a change is visible without revealing the value.
        self.assertEqual(redact.mask('x' * 20, SALT), redact.mask('x' * 20, SALT))
        self.assertNotEqual(redact.mask('x' * 20, SALT), redact.mask('y' * 20, SALT))

    def test_env_keeps_names_only(self):
        text = 'FEISHU_APP_ID=cli_123\nFEISHU_APP_SECRET=s3cr3tvalue\n# comment\nexport MODEL=deepseek\n'
        self.assertEqual(redact.env_names(text), 'FEISHU_APP_ID\nFEISHU_APP_SECRET\nMODEL\n')

    def test_yaml_like_lines_mask_secret_keys_and_url_credentials(self):
        text = ('model:\n  default: deepseek-flash\n  api_key: sk-abcdefghijklmnop\n'
                'mcp_servers:\n  github:\n    env:\n      GITHUB_PERSONAL_ACCESS_TOKEN: github_pat_XYZXYZXYZXYZ\n'
                '    url: https://user:hunter2hunter2@example.com/x\n')
        out = redact.redact_lines(text, SALT)
        self.assertIn('default: deepseek-flash', out)
        for secret in ('sk-abcdefghijklmnop', 'github_pat_XYZXYZXYZXYZ', 'hunter2hunter2'):
            self.assertNotIn(secret, out)

    def test_unit_environment_values_are_masked_when_secret_like(self):
        text = '[Service]\nEnvironment=MODE=live\nEnvironment="API_TOKEN=abcdef123456789"\nExecStart=/usr/bin/x\n'
        out = redact.redact_lines(text, SALT)
        self.assertIn('MODE=live', out)
        self.assertNotIn('abcdef123456789', out)

    def test_counts_and_switches_under_secret_looking_keys_stay_readable(self):
        # Hermes compression settings and systemd sandboxing directives only look
        # like secrets by name (token/session/private); their values are counts and
        # switches. Real values under the same words are still masked.
        text = ('compression:\n  threshold_tokens: 120000\n  proactive_prune_tokens: 80000\n'
                '  write_sessions_json: true\ngroup_sessions_per_user: false\n'
                'refresh_tokens: rt-abcdef123456\napi_key: 12345678\n'
                '[Service]\nPrivateTmp=true\nPrivateDevices=yes\nEnvironment=MAX_TOKENS=4096\nEnvironment="API_TOKEN=987654321"\n')
        out = redact.redact_lines(text, SALT)
        for kept in ('threshold_tokens: 120000', 'proactive_prune_tokens: 80000', 'write_sessions_json: true',
                     'group_sessions_per_user: false', 'PrivateTmp=true', 'PrivateDevices=yes', 'MAX_TOKENS=4096'):
            self.assertIn(kept, out)
        for secret in ('rt-abcdef123456', '12345678', '987654321'):
            self.assertNotIn(secret, out)
        cfg = redact.redact_json({'max_tokens': 4096, 'use_session': True, 'session_ttl': 3600,
                                  'refresh_tokens': ['rt-abcdef123456'], 'pin_token': 424242}, SALT)
        self.assertEqual((cfg['max_tokens'], cfg['use_session']), (4096, True))
        for key in ('session_ttl', 'refresh_tokens', 'pin_token'):
            self.assertNotIn(str(cfg[key]).strip("[]'"), ('3600', 'rt-abcdef123456', '424242'))


class GuardTests(unittest.TestCase):
    def test_credential_pool_label_is_not_a_secret_but_access_token_is(self):
        token = 'Zx9Qk2Lm8Np4Rs7Tv1Wy6Ba3Cf5Dh0Ej'
        guard = redact.SecretGuard()
        guard.add_json({'credential_pool': {'custom:dsh-free': [
            {'label': 'dsh-free', 'access_token': token}]}}, secret=True)
        self.assertEqual(guard.find('After=dsh-free-model.service'), [])
        self.assertTrue(guard.find('access_token=' + token))

    def test_exact_display_keys_skip_even_high_entropy_strings(self):
        value = 'Zx9Qk2Lm8Np4Rs7Tv1Wy6Ba3Cf5Dh0Ej'
        for key in ('label', 'name', 'LaBeL', 'NAME'):
            for secret in (False, True):
                with self.subTest(key=key, secret=secret):
                    guard = redact.SecretGuard()
                    guard.add_json({key: value}, secret=secret)
                    self.assertEqual(guard.find(value), [])
        # Similar names and secret-looking keys keep all existing detection rules.
        for key in ('label_token', 'secret_name', 'display_name', 'labels'):
            with self.subTest(key=key):
                guard = redact.SecretGuard()
                guard.add_json({key: value})
                self.assertTrue(guard.find(value))
        # Excluding a display value does not disable independent key-material checks.
        material = 'ghp_' + 'a' * 36
        guard = redact.SecretGuard()
        guard.add_json({'label': material}, secret=True)
        self.assertTrue(guard.find(material))

    def test_guard_collects_secret_values_and_finds_them(self):
        guard = redact.SecretGuard()
        guard.add_env_text('A_TOKEN=tok_1234567890abcdef\nMODEL=deepseek-flash\nFEISHU_DOMAIN=lark\n')
        guard.add_raw('rawpassword-0123456789')
        guard.add_json({'installed': {'client' + '_secret': 'GOCSPX-abcdefghijkl', 'client_id': 'short'}})
        self.assertEqual(guard.find('model deepseek-flash domain lark'), [])
        self.assertTrue(guard.find('... tok_1234567890abcdef ...'))
        self.assertTrue(guard.find('x rawpassword-0123456789'))
        self.assertTrue(guard.find('GOCSPX-abcdefghijkl'))
        # Findings never echo the secret itself.
        self.assertNotIn('tok_1234567890abcdef', repr(guard.find('tok_1234567890abcdef')))

    def test_guard_ignores_addresses_paths_and_names_but_keeps_url_tokens(self):
        guard = redact.SecretGuard()
        guard.add_json({'pass' + 'word': '/etc/assisthub-core/core.env', 'v6': '2400:8d60:6::a1',
                        'server_name': 'www.microsoft.com', 'method': '2022-blake3-aes-256-gcm',
                        'env_key': 'DEEPSEEK_API_KEY', 'api_base': 'http://127.0.0.1:8787/x',
                        'webhook': 'https://open.larksuite.com/open-apis/bot/v2/hook/9f8e7d6c5b4a39281706'}, secret=True)
        text = ('/etc/assisthub-core/core.env 2400:8d60:6::a1 www.microsoft.com 2022-blake3-aes-256-gcm '
                'DEEPSEEK_API_KEY http://127.0.0.1:8787/x https://open.larksuite.com/open-apis/bot/v2/hook/')
        self.assertEqual(guard.find(text), [])
        self.assertTrue(guard.find('hook/9f8e7d6c5b4a39281706'))
        # Hex secrets (subscription tags, short ids) must never count as addresses.
        guard.add_raw('0557f37262fd8b8c3a0d0940e16c56a24a6cc6e0')
        guard.add_json({'dsn': 'postgres://app:Pg-pass-2026@127.0.0.1:5432/db'})
        self.assertTrue(guard.find('Pg-pass-2026'))
        self.assertTrue(guard.find('/0557f37262fd8b8c3a0d0940e16c56a24a6cc6e0.txt'))

    def test_guard_regex_catches_key_material_it_was_not_told_about(self):
        guard = redact.SecretGuard()
        self.assertTrue(guard.find('-----BEGIN OPENSSH PRIVATE KEY-----\nabc'))
        self.assertTrue(guard.find('token ghp_' + 'a' * 36))

    def test_scrub_masks_known_values_and_key_material_so_the_guard_passes(self):
        guard = redact.SecretGuard()
        guard.add_raw('rawpassword-0123456789')
        text = 'pw rawpassword-0123456789 and ghp_' + 'b' * 36 + ' ok'
        out = guard.scrub(text)
        self.assertEqual(guard.find(out), [])
        self.assertIn('<secret>', out)
        self.assertTrue(out.startswith('pw ') and out.endswith(' ok'))

    def test_protocol_words_in_credential_files_are_not_secrets(self):
        guard = redact.SecretGuard()
        guard.add_json({'obfs': {'type': 'salamander', 'pass' + 'word': 'obfs-pass-0123456789'}}, secret=True)
        self.assertEqual(guard.find('"type": "salamander"'), [])
        self.assertTrue(guard.find('obfs-pass-0123456789'))


    def test_model_ids_and_endpoints_in_env_files_are_settings_not_secrets(self):
        guard = redact.SecretGuard()
        guard.add_env_text('DEEPSEEK_API_KEY=sk-abcdefghijklmnopqrstuvwx\n'
                           'DEEPSEEK_BASE_URL=https://openrouter.ai/api/v1\n'
                           'DEEPSEEK_MODEL=deepseek/deepseek-v4-flash\n'
                           'SHARE_INTAKE_MODEL=deepseek/deepseek-v4-flash\n'
                           'LUNA_FALLBACK_MODEL=deepseek/deepseek-v4-flash\n'
                           'WEBHOOK_URL=https://hooks.example/abc/Zx9Qk2Lm8Np4Rs7Tv1Wy\n'
                           'PROXY_BASE_URL=http://user:Pw9xQ7mK2vL4@proxy.example:8080\n')
        self.assertEqual(guard.find('  default: deepseek/deepseek-v4-flash'), [])
        self.assertTrue(guard.find('sk-abcdefghijklmnopqrstuvwx'))
        self.assertTrue(guard.find('Zx9Qk2Lm8Np4Rs7Tv1Wy'))  # a token inside a URL still counts
        self.assertTrue(guard.find('Pw9xQ7mK2vL4'))  # so does a password in a *_BASE_URL
        self.assertEqual(guard.find('https://openrouter.ai/api/v1'), [])
        guard.add_json({'scenario': {'model': 'deepseek/deepseek-v4-flash', 'api' + '_key': 'Kq8vT2mN5pR7wX1z'}})
        self.assertEqual(guard.find('model: deepseek/deepseek-v4-flash'), [])
        self.assertTrue(guard.find('Kq8vT2mN5pR7wX1z'))
        secret_file = redact.SecretGuard()
        secret_file.add_json({'model': 'm0del-under-a-secret-file-x9'}, secret=True)
        self.assertTrue(secret_file.find('m0del-under-a-secret-file-x9'))  # *cred.json stays fully secret

if __name__ == '__main__':
    unittest.main()
