"""Offline regression tests. All credentials are DUMMY or labelled, synthetic TEST-ONLY X25519 data."""
import base64
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from infra_validation import EXTENSIONS
from synthetic_reality import synthetic_reality

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
VALID_CONF = '''[General]
ipv6 = true
[Proxy]
DUMMY_NODE = ss, example.invalid, 8444, password=DUMMY_PASSWORD
[Proxy Group]
AI = select, DUMMY_NODE
[Rule]
DOMAIN-SUFFIX,example.invalid,AI
IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
FINAL,DIRECT
'''


def dummy_cred():
    return {'reality': synthetic_reality(),
            'users': [{'name': 'dummy1', 'uuid': 'DUMMY_UUID_1',
                       'hy2_password': 'DUMMY_PASSWORD_1', 'ss2022_key': 'DUMMY_KEY_1',
                       'sub_tag': 'DUMMY_SUB_TAG_1', 'v6': '2001:db8::1'},
                      {'name': 'dummy2', 'uuid': 'DUMMY_UUID_2',
                       'hy2_password': 'DUMMY_PASSWORD_2', 'ss2022_key': 'DUMMY_KEY_2',
                       'sub_tag': 'DUMMY_SUB_TAG_2', 'v6': '2001:db8::2'}]}


def dummy_config():
    return {'log': {'level': 'warn'},
            'dns': {'servers': [{'tag': 'dummy-dns', 'address': '192.0.2.53'}]},
            'experimental': {'clash_api': {'external_controller': '127.0.0.1:9090'},
                             'cache_file': {'enabled': True}},
            'inbounds': [{'tag': 'hy2-in', 'type': 'hysteria2', 'listen_port': 443,
                          'users': [], 'masquerade': 'https://example.invalid',
                          'tls': {'enabled': True, 'server_name': 'example.invalid'}},
                         {'tag': 'reality-in', 'type': 'vless', 'listen_port': 8445,
                          'users': [], 'tls': {'server_name': 'www.cathaypacific.com',
                          'reality': {'enabled': True, 'private_key': synthetic_reality('old')['private_key'],
                                      'short_id': [synthetic_reality('old')['short_id']],
                                      'handshake': {'server': 'www.cathaypacific.com', 'server_port': 443}}}},
                         {'tag': 'kr-test-in', 'type': 'shadowsocks', 'listen_port': 8444,
                          'password': 'DUMMY_KR_PASSWORD'},
                         {'tag': 'dummy-extra', 'type': 'socks', 'listen_port': 10999}],
            'outbounds': [{'type': 'direct', 'tag': 'direct'},
                          {'type': 'socks', 'tag': 'KR_TEST', 'server': 'example.invalid'},
                          {'type': 'block', 'tag': 'dummy-block'}],
            'route': {'final': 'direct', 'rules': [{'inbound': ['kr-test-in'], 'outbound': 'KR_TEST'}]},
            'dummy_extension': {'keep': True}}


def frozen_taiwan_render(render, cred, cfg):
    """Render with a pre-Korea frozen subs.py and map its names forward.

    The legacy relay moved from a Taiwan to a Korea upstream on 2026-09-23 and
    was renamed (tw-test-in/TW-AI -> kr-test-in/KR-AI); nothing else changed,
    so every other byte of the frozen output stays pinned.
    """
    def forward(text):
        return text.replace('TW-AI', 'KR-AI').replace('AI via Taiwan', 'AI via Korea')
    cfg = json.loads(json.dumps(cfg).replace('kr-test-in', 'tw-test-in'))
    return {name: (base64.b64encode(forward(base64.b64decode(text).decode()).encode()).decode()
                   if name.endswith('.txt') else forward(text))
            for name, text in render(cred, cfg).items()}


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.cred = self.base / 'dummy-cred.json'
        self.cfg = self.base / 'config.json'
        self.subs = self.base / 'subscriptions'
        self.subs.mkdir()
        self.cred.write_text(json.dumps(dummy_cred()))
        self.cfg.write_text(json.dumps(dummy_config()))
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        fake = self.bin / 'sing-box'
        fake.write_text('''#!/usr/bin/env python3
import json, os, sys, time
if sys.argv[1] == 'check':
    assert sys.argv[2] == '-c'
    json.load(open(sys.argv[3]))
    sys.exit(int(os.environ.get('DUMMY_CHECK_FAIL', '0')))
assert sys.argv[1] == 'generate'
time.sleep(float(os.environ.get('DUMMY_GENERATE_DELAY', '0')))
if os.environ.get('DUMMY_GENERATE_FAIL'): sys.exit(1)
if sys.argv[2] == 'reality-keypair':
    from synthetic_reality import synthetic_pair
    private, public = synthetic_pair()
    print('PrivateKey: ' + private + '\\nPublicKey: ' + public)
elif sys.argv[2] == 'uuid': print('DUMMY_UUID')
elif sys.argv[2:] == ['rand', '--hex', '8']: print(bytes(range(1, 9)).hex())
else: print('DUMMY_RANDOM_' + str(os.getpid()))
''')
        fake.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'])
        self.env['PYTHONPATH'] = str(SCRIPTS) + os.pathsep + str(ROOT / 'tests')

    def run_script(self, name, *args, env=None):
        # Baseline has hardcoded system paths. Patch ONLY path constants in a
        # temporary copy to reproduce safely, never run the baseline on /root.
        source = (SCRIPTS / name).read_text()
        source = source.replace('/root/.runcaihub-cred.json', str(self.cred))
        source = source.replace('/etc/sing-box/config.json', str(self.cfg))
        source = source.replace('/srv/runcaihub-subscriptions', str(self.subs))
        source = source.replace('pwd.getpwnam("caddy")', 'pwd.getpwuid(os.getuid())')
        target = self.base / name
        target.write_text(source)
        return subprocess.run([sys.executable, str(target), *map(str, args)],
                              env=env or self.env, capture_output=True, text=True)

    def verify(self, body=VALID_CONF):
        for u in dummy_cred()['users']:
            for ext in ('conf', 'conf-safe'):
                (self.subs / (u['sub_tag'] + '.' + ext)).write_text(body)
        return self.run_script('verify-conf.py', '--credentials', self.cred, '--directory', self.subs)

    def build(self, env=None):
        return self.run_script('buildconfig.py', '--credentials', self.cred, '--config', self.cfg, env=env)

    def generate_subs(self):
        return self.run_script('subs.py', '--credentials', self.cred, '--config', self.cfg,
                               '--directory', self.subs, '--owner', str(os.getuid()), '--group', str(os.getgid()))


class ConfTests(OfflineCase):
    def test_valid(self):
        self.assertEqual(self.verify().returncode, 0)

    def test_missing_file_fails(self):
        self.assertNotEqual(self.run_script('verify-conf.py', '--credentials', self.cred,
                                           '--directory', self.subs).returncode, 0)

    def test_empty_fails(self):
        self.assertNotEqual(self.verify('').returncode, 0)

    def test_required_sections_fail_closed(self):
        for section in ('General', 'Proxy', 'Proxy Group', 'Rule'):
            with self.subTest(section=section):
                self.assertNotEqual(self.verify(VALID_CONF.replace('[' + section + ']', '[Wrong]')).returncode, 0)

    def test_dangling_rule_fails(self):
        self.assertNotEqual(self.verify(VALID_CONF.replace('example.invalid,AI', 'example.invalid,MISSING')).returncode, 0)

    def test_dangling_group_fails(self):
        self.assertNotEqual(self.verify(VALID_CONF.replace('select, DUMMY_NODE', 'select, MISSING')).returncode, 0)

    def test_missing_tag_fails(self):
        cred = dummy_cred()
        del cred['users'][1]['sub_tag']
        self.cred.write_text(json.dumps(cred))
        self.assertNotEqual(self.verify().returncode, 0)

    def test_nested_group_and_options(self):
        body = VALID_CONF.replace('AI = select, DUMMY_NODE',
                                  'AI = select, HK\nHK = url-test, DUMMY_NODE, url=https://example.invalid, interval=300')
        self.assertEqual(self.verify(body).returncode, 0)


class BuildTests(OfflineCase):
    def test_preserves_every_noncredential_setting(self):
        before = dummy_config()
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        after = json.loads(self.cfg.read_text())
        for key in ('dns', 'experimental', 'route', 'outbounds', 'log', 'dummy_extension'):
            self.assertEqual(after.get(key), before[key], key)
        self.assertEqual(after['inbounds'][2:], before['inbounds'][2:])
        for index in (0, 1):
            after['inbounds'][index]['users'] = before['inbounds'][index]['users']
        after['inbounds'][1]['tls']['reality']['private_key'] = before['inbounds'][1]['tls']['reality']['private_key']
        after['inbounds'][1]['tls']['reality']['short_id'] = before['inbounds'][1]['tls']['reality']['short_id']
        self.assertEqual(after, before)

    def test_validation_failure_keeps_original_bytes(self):
        before = self.cfg.read_bytes()
        result = self.build(dict(self.env, DUMMY_CHECK_FAIL='1'))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.cfg.read_bytes(), before)

    def test_missing_supported_inbound_fails_without_write(self):
        data = dummy_config()
        data['inbounds'] = data['inbounds'][2:]
        self.cfg.write_text(json.dumps(data))
        before = self.cfg.read_bytes()
        self.assertNotEqual(self.build().returncode, 0)
        self.assertEqual(self.cfg.read_bytes(), before)


class SubscriptionTests(OfflineCase):
    def test_invalid_last_user_does_not_publish_first_user(self):
        (self.subs / 'DUMMY_OLD.conf').write_text('DUMMY_OLD_CONTENT')
        data = dummy_cred()
        del data['users'][-1]['v6']
        self.cred.write_text(json.dumps(data))
        result = self.generate_subs()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([p.name for p in self.subs.iterdir()], ['DUMMY_OLD.conf'])
        self.assertEqual((self.subs / 'DUMMY_OLD.conf').read_text(), 'DUMMY_OLD_CONTENT')

    def test_duplicate_tag_rejected(self):
        data = dummy_cred()
        data['users'][1]['sub_tag'] = data['users'][0]['sub_tag']
        self.cred.write_text(json.dumps(data))
        self.assertNotEqual(self.generate_subs().returncode, 0)
        self.assertEqual(list(self.subs.iterdir()), [])

    def test_publish_all_variants_and_preserve_unmanaged_file(self):
        (self.subs / 'health.html').write_text('DUMMY_HEALTH')
        (self.subs / 'DUMMY_REMOVED.conf').write_text('DUMMY_OLD')
        result = self.generate_subs()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(self.subs.iterdir())), 2 * len(EXTENSIONS) + 1)
        self.assertEqual((self.subs / 'health.html').read_text(), 'DUMMY_HEALTH')
        self.assertFalse((self.subs / 'DUMMY_REMOVED.conf').exists())
        for p in self.subs.iterdir():
            if p.suffix != '.html': self.assertEqual(p.stat().st_mode & 0o777, 0o640)


if __name__ == '__main__':
    unittest.main()
