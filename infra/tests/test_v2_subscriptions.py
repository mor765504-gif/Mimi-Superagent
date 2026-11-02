"""Task B: offline subscription contracts with synthetic credentials only."""
import base64
import contextlib
import copy
import hashlib
import io
import inspect
import json
import os
from pathlib import Path
import types
import unittest
from unittest import mock
from urllib.parse import urlsplit, unquote

import subs
from infra_io import locked
from infra_validation import EXTENSIONS, validate_output
from test_maintenance import OfflineCase, ROOT, dummy_config, dummy_cred, frozen_taiwan_render
from test_policy_compatibility import sections
from test_v2_transport import role_cred


def v2_cred():
    cred = role_cred()
    cred['subscription_policy'] = {'ai_mode': 'v2'}
    cred['hy2_obfs'] = {'type': 'salamander', 'password': 'DUMMY_OBFS_PASSWORD_0123'}
    return cred


FULL = ['HK-REALITY-V4', 'HK-HY2', 'AI-REALITY-V4', 'AI-HY2']   # V2: no IPv6 entries, no SS2022 8444
SAFE = ['HK-HY2', 'AI-HY2']


def unpack(text):
    return base64.b64decode(text).decode().splitlines()


def pack(lines):
    return base64.b64encode('\n'.join(lines).encode()).decode()


class RenderTests(unittest.TestCase):
    def test_legacy_exact_bytes_against_frozen_baseline(self):
        # frozen copy of scripts/subs.py at 561ccbf; a file, not a hash, so history rewrites cannot break it
        source = (Path(__file__).parent / 'fixtures' / 'legacy_subs_baseline.py').read_text()
        baseline = types.ModuleType('legacy_subscription_baseline')
        exec(compile(source, 'frozen-legacy-subs.py', 'exec'), baseline.__dict__)
        # The intended legacy deltas since the freeze are the forced-HK
        # routing layer, the Taiwan -> Korea relay rename and claude.com;
        # apply only those approved deltas and keep every other byte pinned.
        baseline.AI_DOMAINS.insert(baseline.AI_DOMAINS.index('claude.ai') + 1, 'claude.com')
        policy = baseline.routing_policy
        baseline.routing_policy = types.SimpleNamespace(
            load_gfw_snapshot=policy.load_gfw_snapshot,
            build_mihomo_rules=lambda *a, **k: policy.build_mihomo_rules(
                *a, hk_rules=subs.HK_RULES, **k),
            build_shadowrocket_rules=lambda *a, **k: policy.build_shadowrocket_rules(
                *a, hk_rules=subs.HK_RULES, **k),
            mihomo_dns=policy.mihomo_dns)
        cred, cfg = dummy_cred(), dummy_config()
        expected = frozen_taiwan_render(baseline.render, cred, cfg)
        # The frozen renderer predates the rules-only Shadowrocket file.
        legacy = lambda out: {k: v for k, v in out.items() if not k.endswith('.rules.conf')}
        self.assertEqual(legacy(subs.render(cred, cfg)), expected)
        cred['subscription_policy'] = {'ai_mode': 'legacy'}
        self.assertEqual(legacy(subs.render(cred, cfg)), expected)
        provisioned = role_cred()
        self.assertEqual(legacy(subs.render(provisioned, cfg)), expected)

    def test_v2_requires_a_strong_hy2_obfuscation_credential(self):
        for bad in (None, {'type': 'salamander', 'password': 'short'},
                    {'type': 'none', 'password': 'DUMMY_OBFS_PASSWORD_0123'},
                    {'type': 'salamander', 'password': 'DUMMY OBFS PASSWORD 0123'}):
            cred = v2_cred()
            if bad is None:
                del cred['hy2_obfs']
            else:
                cred['hy2_obfs'] = bad
            with self.assertRaises(ValueError):
                subs.render(cred, dummy_config())

    def test_v2_exact_nodes_roles_groups_and_unchanged_policy(self):
        cred, cfg = v2_cred(), dummy_config()
        before = copy.deepcopy((cred, cfg))
        generated = subs.render(cred, cfg)
        legacy = subs.render(role_cred(), cfg)
        self.assertEqual(set(generated), set(legacy))
        for user in cred['users']:
            prefix = user['sub_tag'] + '.'
            doc = json.loads(generated[prefix + 'yaml'])
            old = json.loads(legacy[prefix + 'yaml'])
            self.assertEqual([p['name'] for p in doc['proxies']], FULL)
            for key in set(old) - {'proxies', 'proxy-groups', 'rules'}:
                self.assertEqual(doc[key], old[key])
            direct = doc['rules'].index('IP-CIDR,103.69.128.18/32,DIRECT,no-resolve')
            self.assertEqual(doc['rules'][:direct] + doc['rules'][direct + 1:], old['rules'])
            for node in doc['proxies']:
                if node['name'].startswith('AI-'):
                    role = user['roles']['ai']
                    self.assertEqual(node.get('uuid', node.get('password')),
                                     role['uuid'] if node['type'] == 'vless' else role['hy2_password'])
                elif node['type'] == 'hysteria2':
                    # V2 HY2 = the legacy node plus Salamander obfuscation and UDP port hopping.
                    plain = {k: v for k, v in node.items() if k not in ('ports', 'obfs', 'obfs-password')}
                    self.assertIn(plain, old['proxies'])
                    self.assertEqual((node['ports'], node['obfs'], node['obfs-password']),
                                     ('20000-40000', 'salamander', cred['hy2_obfs']['password']))
                else:
                    self.assertIn(node, old['proxies'])
                if node['type'] == 'hysteria2' and node['name'].startswith('AI-'):
                    self.assertEqual(node['obfs-password'], cred['hy2_obfs']['password'])
            groups = {g['name']: g for g in doc['proxy-groups']}
            self.assertEqual(groups['HK'], dict(old['proxy-groups'][0], proxies=['HK-REALITY-V4', 'HK-HY2']))
            self.assertEqual(groups['AI'], {'name': 'AI', 'type': 'select', 'proxies': ['AI-AUTO']})
            self.assertEqual(groups['AI-AUTO'], {'name': 'AI-AUTO', 'type': 'fallback',
                             'url': 'https://www.gstatic.com/generate_204', 'interval': 60,
                             'timeout': 5000, 'max-failed-times': 2, 'lazy': True,
                             'proxies': FULL[2:4]})
            self.assertEqual([line.split('#')[-1] for line in unpack(generated[prefix + 'txt'])], FULL)
            for ext in ('conf', 'conf-safe'):
                parts = sections(generated[prefix + ext])
                prior = sections(legacy[prefix + ext])
                self.assertEqual(parts['General'], prior['General'])
                # V2 adds exactly one rule: the server's own IP DIRECT, right after the private ranges.
                lines, old_lines = parts['Rule'].splitlines(), prior['Rule'].splitlines()
                at = lines.index('IP-CIDR,103.69.128.18/32,DIRECT,no-resolve')
                self.assertTrue(old_lines[at - 1].endswith(',DIRECT,no-resolve'))
                self.assertEqual(lines[:at] + lines[at + 1:], old_lines)
                self.assertEqual([line.split(' = ')[0] for line in parts['Proxy'].splitlines()],
                                 FULL if ext == 'conf' else SAFE)
                self.assertIn('AI = select, ' + (', '.join(FULL[2:]) if ext == 'conf' else 'AI-HY2'),
                              parts['Proxy Group'].splitlines())
                if ext == 'conf-safe':
                    self.assertNotIn('REALITY', generated[prefix + ext])
        self.assertEqual((cred, cfg), before)

    def test_v2_needs_no_8444_inbound_but_legacy_does(self):
        cfg = dummy_config()
        cfg['inbounds'] = [i for i in cfg['inbounds'] if i.get('tag') != 'kr-test-in']
        cred = v2_cred()
        out = subs.render(cred, cfg)
        for user in cred['users']:
            for ext in EXTENSIONS:
                body = out[user['sub_tag'] + '.' + ext]
                self.assertNotIn('8444', body)
                validate_output(ext, body, cred=cred, cfg=cfg, user=user)
        with self.assertRaises(ValueError):
            subs.render(dummy_cred(), cfg)

    def test_unknown_mode_or_missing_ai_identity_cannot_render(self):
        for mutate in (lambda c: c['subscription_policy'].update(ai_mode='DUMMY_UNKNOWN'),
                       lambda c: c['users'][0].pop('roles'),
                       lambda c: c['users'][1]['roles']['ai'].pop('uuid'),
                       lambda c: c['users'][1]['roles']['ai'].pop('hy2_password')):
            cred = v2_cred()
            mutate(cred)
            with self.assertRaises(ValueError):
                subs.render(cred, dummy_config())

    def test_role_credentials_are_not_changed_by_node_name_substitution(self):
        cred = v2_cred()
        cred['users'][0]['uuid'] = 'DUMMY_HK-REALITY-V4'
        outputs = subs.render(cred, dummy_config())
        for ext in EXTENSIONS:
            validate_output(ext, outputs[cred['users'][0]['sub_tag'] + '.' + ext],
                            cred=cred, cfg=dummy_config(), user=cred['users'][0])

    def test_v2_uri_encodes_supported_identity_tokens_without_password_delimiters(self):
        cred = v2_cred()
        user = cred['users'][0]
        user['uuid'] = 'urn:uuid:11111111-1111-4111-8111-111111111111'
        user['roles']['ai']['uuid'] = 'DUMMY_ROLE/UUID'
        body = subs.render(cred, dummy_config())[user['sub_tag'] + '.txt']
        for line in unpack(body):
            uri = urlsplit(line)
            if uri.scheme == 'vless':
                self.assertIsNone(uri.password, 'UUID must not become a URI password')
                expected = user['roles']['ai']['uuid'] if uri.fragment.startswith('AI-') else user['uuid']
                self.assertEqual(unquote(uri.username), expected)
        validate_output('txt', body, cred=cred, cfg=dummy_config(), user=user)

    def test_hk_rules_force_lark_international_and_leave_feishu_mainland(self):
        def forced(host):
            for rule in subs.HK_RULES:
                kind, value = rule.split(',')
                if kind == 'DOMAIN-KEYWORD' and value in host:
                    return True
                if kind == 'DOMAIN-SUFFIX' and (host == value or host.endswith('.' + value)):
                    return True
            return False
        for host in ('open.larksuite.com', 'msg16-frontier-jp.larksuite.com',
                     'sf16-sg.larksuitecdn.com', 'p16-sg.larksuiteimg.com',
                     'larksuite.com.ttdns2.com', 'p16-sign-sg.ibyteimg.com',
                     'mon.byteoversea.net'):
            self.assertTrue(forced(host), host)
        for host in ('www.feishu.cn', 'lf3-static.feishucdn.com', 'open.larkoffice.com',
                     'lark.cn', 'lf26-cdn-tos.bytegecko.com', 'mssdk.bytedance.com',
                     'www.baidu.com'):
            self.assertFalse(forced(host), host)

    def test_wrong_kr_port_protocol_or_transport_cannot_render(self):
        for patch in ({'listen_port': 9444}, {'type': 'socks'}, {'network': 'udp'},
                      {'method': 'aes-128-gcm'}):
            cfg = dummy_config()
            cfg['inbounds'][2].update(patch)
            # Only the legacy rollback format still reads the 8444 inbound.
            with self.subTest(field=next(iter(patch))), self.assertRaises(ValueError):
                subs.render(dummy_cred(), cfg)


class ContextValidationTests(unittest.TestCase):
    def setUp(self):
        self.cred, self.cfg = v2_cred(), dummy_config()
        self.user = self.cred['users'][0]
        self.outputs = subs.render(self.cred, self.cfg)

    def body(self, ext):
        return self.outputs[self.user['sub_tag'] + '.' + ext]

    def check(self, ext, text):
        self.assertIn('cred', inspect.signature(validate_output).parameters, 'context validation API missing')
        validate_output(ext, text, cred=self.cred, cfg=self.cfg, user=self.user)

    def rejected(self, ext, text):
        with self.assertRaises(ValueError) as caught:
            self.check(ext, text)
        self.assertNotIn('DUMMY', str(caught.exception))

    def test_context_api_and_legacy_hook_accept_both_modes_all_users_formats(self):
        self.assertIn('cred', inspect.signature(validate_output).parameters, 'context validation API missing')
        for cred in (dummy_cred(), role_cred(), v2_cred()):
            out = subs.render(cred, self.cfg)
            for user in cred['users']:
                for ext in EXTENSIONS:
                    body = out[user['sub_tag'] + '.' + ext]
                    validate_output(ext, body)
                    validate_output(ext, body, cred=cred, cfg=self.cfg, user=user)

    def test_yaml_rejects_every_wrong_node_field_and_extra_overrides(self):
        original = json.loads(self.body('yaml'))
        self.assertEqual(len(original['proxies']), 4)
        for index, proxy in enumerate(original['proxies']):
            for field in proxy:
                if field == 'name':
                    wrong = 'UNKNOWN'
                elif isinstance(proxy[field], bool):
                    wrong = not proxy[field]
                elif isinstance(proxy[field], int):
                    wrong = 9999
                elif isinstance(proxy[field], dict):
                    for nested in proxy[field]:
                        changed = copy.deepcopy(original)
                        changed['proxies'][index][field][nested] = 'DUMMY_WRONG'
                        self.rejected('yaml', json.dumps(changed))
                    continue
                else:
                    wrong = 'DUMMY_WRONG'
                with self.subTest(node=index, field=field):
                    changed = copy.deepcopy(original)
                    changed['proxies'][index][field] = wrong
                    self.rejected('yaml', json.dumps(changed))
            for extra in ('skip-cert-verify', 'dialer-proxy', 'plugin', 'insecure'):
                if extra not in proxy:
                    changed = copy.deepcopy(original)
                    changed['proxies'][index][extra] = True
                    self.rejected('yaml', json.dumps(changed))

    def test_yaml_rejects_missing_duplicate_extra_nodes_and_bad_groups(self):
        original = json.loads(self.body('yaml'))
        for mutation in (lambda d: d['proxies'].pop(),
                         lambda d: d['proxies'].append(copy.deepcopy(d['proxies'][0])),
                         lambda d: d['proxies'].append(dict(d['proxies'][0], name='UNKNOWN')),
                         lambda d: d['proxy-groups'][1].update(proxies=['HK']),
                         lambda d: d['proxy-groups'][1].update(proxies=['DIRECT']),
                         lambda d: d['proxy-groups'][2].update(proxies=['HK-HY2']),
                         lambda d: d['proxy-groups'][2].update(type='select'),
                         lambda d: d['proxy-groups'].pop(),
                         lambda d: d['proxy-groups'].append({'name': 'UNKNOWN', 'type': 'select', 'proxies': ['DIRECT']})):
            changed = copy.deepcopy(original)
            mutation(changed)
            self.rejected('yaml', json.dumps(changed))
        self.rejected('yaml', self.body('yaml').replace('"tls": true', '"tls": false, "tls": true', 1))

    def test_uri_rejects_missing_duplicate_extra_nodes_and_role_swaps(self):
        lines = unpack(self.body('txt'))
        for changed in (lines[:-1], lines + lines[:1], lines + [lines[0].replace('#HK-REALITY-V4', '#UNKNOWN')]):
            self.rejected('txt', pack(changed))
        for index, line in enumerate(lines):
            for old, new in (('8445', '9445'), ('8444', '9444'), (':443/', ':444/'),
                             ('103.69.128.18', '192.0.2.9'), ('2001:db8::1', '2001:db8::9'),
                             ('www.cathaypacific.com', 'wrong.example.invalid'),
                             (self.cred['reality']['public_key'], 'DUMMY_WRONG'),
                             (self.cred['reality']['short_id'], 'ab'),
                             (self.user['roles']['ai']['uuid'], self.user['uuid']),
                             (self.user['roles']['ai']['hy2_password'], self.user['hy2_password']),
                             ('security=reality', 'security=none'), ('flow=xtls-rprx-vision', 'flow=none'),
                             ('obfs=salamander', 'obfs=none'), ('DUMMY_OBFS_PASSWORD_0123', 'DUMMY_OTHER_PASSWORD_99'),
                             ('hysteria2://', 'vless://')):
                if old in line:
                    changed = lines.copy()
                    changed[index] = line.replace(old, new)
                    self.rejected('txt', pack(changed))
            for option in ('allowInsecure=1', 'insecure=1', 'skip-cert-verify=true', 'sni=wrong.example.invalid',
                           'udp=1', 'plugin=DUMMY_PLUGIN'):
                changed = lines.copy()
                left, fragment = line.split('#')
                changed[index] = left + ('&' if '?' in left else '?') + option + '#' + fragment
                self.rejected('txt', pack(changed))

    def test_uri_rejects_ipv6_authority_suffix(self):
        # Only the legacy rollback format still carries IPv6 entries.
        self.cred = dummy_cred()
        self.user = self.cred['users'][0]
        self.outputs = subs.render(self.cred, self.cfg)
        lines = unpack(self.body('txt'))
        self.assertTrue(any(']:8445' in line for line in lines))
        for suffix in ('DUMMY_UNEXPECTED', '.invalid'):
            changed = [line.replace(']:8445', ']' + suffix + ':8445') for line in lines]
            self.rejected('txt', pack(changed))

    def test_conf_rejects_all_node_fields_tls_overrides_and_role_swaps(self):
        for ext in ('conf', 'conf-safe'):
            body = self.body(ext)
            nodes = sections(body)['Proxy'].splitlines()
            for line in nodes:
                name, value = line.split(' = ', 1)
                parts = value.split(', ')
                for index, field in enumerate(parts):
                    changed = parts.copy()
                    changed[index] = field.split('=', 1)[0] + '=DUMMY_WRONG' if '=' in field else 'DUMMY_WRONG'
                    self.rejected(ext, body.replace(line, name + ' = ' + ', '.join(changed)))
                for option in ('tls=false', 'skip-cert-verify=true', 'udp-relay=true', 'plugin=DUMMY_PLUGIN'):
                    self.rejected(ext, body.replace(line, line + ', ' + option))
            for old, new in ((self.user['roles']['ai']['uuid'], self.user['uuid']),
                             (self.user['roles']['ai']['hy2_password'], self.user['hy2_password'])):
                if old in body:
                    self.rejected(ext, body.replace(old, new))

    def test_conf_rejects_missing_duplicate_unknown_nodes_and_bad_groups(self):
        for ext in ('conf', 'conf-safe'):
            body = self.body(ext)
            node = sections(body)['Proxy'].splitlines()[0]
            for changed in (body.replace(node + '\n', ''), body.replace(node, node + '\n' + node),
                            body.replace(node, node + '\nUNKNOWN = ' + node.split(' = ')[1]),
                            body.replace('AI = select, ', 'AI = select, DIRECT, '),
                            body.replace('AI = select, ', 'AI = select, HK, '),
                            body.replace('AI = select, ', 'AI = fallback, ')):
                self.rejected(ext, changed)
        full = sections(self.body('conf'))['Proxy'].splitlines()[0]
        self.rejected('conf-safe', self.body('conf-safe').replace('[Proxy]\n', '[Proxy]\n' + full + '\n'))


class PublicationTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.cred.write_text(json.dumps(v2_cred()))
        (self.subs / 'old.txt').write_text('DUMMY_OLD')
        (self.subs / 'health.html').write_text('DUMMY_HEALTH')
        self.owner = os.getuid(), os.getgid()

    def snapshot(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.subs.iterdir()}

    def hashes(self):
        return {key: hashlib.sha256(path.read_bytes()).hexdigest()
                for key, path in (('credentials', self.cred), ('config', self.cfg))}

    def api(self):
        self.assertTrue(callable(getattr(subs, 'publish_unlocked', None)), 'unlocked publication API missing')
        return subs.publish_unlocked

    def test_each_format_hook_failure_preserves_entire_directory_and_cleans_stage(self):
        before = self.snapshot()
        real = subs.validate_output
        for target in EXTENSIONS:
            def fail(ext, text):
                if ext == target:
                    raise ValueError('synthetic failure')
                return real(ext, text)
            with self.subTest(ext=target), mock.patch.object(subs, 'validate_output', side_effect=fail):
                with self.assertRaises(ValueError):
                    subs.publish(self.cred, self.cfg, self.subs, self.owner)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(list(self.base.glob('.runcaihub-sub-*')), [])

    def test_context_rejects_corruption_in_each_format_after_old_hook(self):
        real = subs.render
        before = self.snapshot()
        for ext in EXTENSIONS:
            def corrupt(cred, cfg):
                outputs = real(cred, cfg)
                key = cred['users'][0]['sub_tag'] + '.' + ext
                if ext == 'txt':
                    outputs[key] = pack([line.replace('8445', '9445') for line in unpack(outputs[key])])
                elif ext == 'rules.conf':  # carries no ports; make a group select nothing
                    outputs[key] = outputs[key].replace('policy-regex-filter=^HK-', 'policy-regex-filter=^XX-')
                else:  # V2 has no 8444 node any more; corrupt the Hysteria2 port instead
                    outputs[key] = outputs[key].replace('443', '444')
                return outputs
            with self.subTest(ext=ext), mock.patch.object(subs, 'render', side_effect=corrupt):
                with self.assertRaises(ValueError):
                    subs.publish(self.cred, self.cfg, self.subs, self.owner)
            self.assertEqual(self.snapshot(), before)

    def test_bad_rules_snapshot_preserves_live_directory(self):
        bad = self.base / 'bad.list'
        bad.write_text('DUMMY_CORRUPT')
        before = self.snapshot()
        with mock.patch.object(subs, 'GFW_SNAPSHOT', bad), self.assertRaises(ValueError):
            subs.publish(self.cred, self.cfg, self.subs, self.owner)
        self.assertEqual(self.snapshot(), before)

    def test_outer_lock_unlocked_publication_and_concurrent_cli(self):
        publish = self.api()
        lock = Path(str(self.cred) + '.lock')
        with locked(lock):
            inode = lock.stat().st_ino
            self.assertTrue(publish(self.cred, self.cfg, self.subs, self.owner, expected_baseline=self.hashes()))
            before = self.snapshot()
            for _ in range(2):
                self.assertNotEqual(self.generate_subs().returncode, 0)
                self.assertEqual(self.snapshot(), before)
            self.assertEqual(lock.stat().st_ino, inode)
        self.assertEqual(len(before), 2 * len(EXTENSIONS) + 1)
        self.assertNotIn('old.txt', before)
        self.assertEqual(before['health.html'], hashlib.sha256(b'DUMMY_HEALTH').hexdigest())

    def test_stale_baseline_rejected_at_entry_and_after_validation(self):
        publish = self.api()
        for path in (self.cred, self.cfg):
            baseline = self.hashes()
            path.write_bytes(path.read_bytes() + b'\n')
            before = self.snapshot()
            with locked(str(self.cred) + '.lock'), self.assertRaises(ValueError):
                publish(self.cred, self.cfg, self.subs, self.owner, expected_baseline=baseline)
            self.assertEqual(self.snapshot(), before)
            real = subs.validate_output
            changed = False
            def edit_input(ext, text):
                nonlocal changed
                real(ext, text)
                if not changed:
                    changed = True
                    path.write_bytes(path.read_bytes() + b'\n')
            with mock.patch.object(subs, 'validate_output', side_effect=edit_input), self.assertRaises(ValueError):
                subs.publish(self.cred, self.cfg, self.subs, self.owner)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(list(self.base.glob('.runcaihub-sub-*')), [])

    def test_cleanup_warning_after_success_has_no_secrets_and_private_retired_files(self):
        stderr = io.StringIO()
        with mock.patch.object(subs.shutil, 'rmtree', side_effect=OSError('DUMMY_SECRET')), contextlib.redirect_stderr(stderr):
            self.assertTrue(subs.publish(self.cred, self.cfg, self.subs, self.owner))
        self.assertIn('subscriptions published', stderr.getvalue())
        self.assertIn('cleanup', stderr.getvalue())
        self.assertNotIn('DUMMY', stderr.getvalue())
        self.assertEqual(len(self.snapshot()), 2 * len(EXTENSIONS) + 1)
        stages = list(self.base.glob('.runcaihub-sub-*'))
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0].stat().st_mode & 0o777, 0o700)
        self.assertEqual((stages[0] / 'generation' / 'old.txt').read_bytes(), b'DUMMY_OLD')

    def test_mode_switch_preserves_filenames_and_legacy_roundtrip(self):
        cred = v2_cred()
        cred['subscription_policy']['ai_mode'] = 'legacy'
        self.cred.write_text(json.dumps(cred))
        self.assertEqual(self.generate_subs().returncode, 0)
        legacy = self.snapshot()
        cred['subscription_policy']['ai_mode'] = 'v2'
        self.cred.write_text(json.dumps(cred))
        self.assertEqual(self.generate_subs().returncode, 0)
        self.assertEqual(set(self.snapshot()), set(legacy))
        self.assertTrue(self.snapshot() != legacy, 'mode switch did not change outputs')
        cred['subscription_policy']['ai_mode'] = 'legacy'
        self.cred.write_text(json.dumps(cred))
        self.assertEqual(self.generate_subs().returncode, 0)
        self.assertEqual(self.snapshot(), legacy)


class VerifierTests(OfflineCase):
    def invoke(self):
        return self.run_script('verify-conf.py', '--all-formats', '--credentials', self.cred,
                               '--config', self.cfg, '--directory', self.subs)

    def write_outputs(self):
        cred = v2_cred()
        self.cred.write_text(json.dumps(cred))
        for name, body in subs.render(cred, dummy_config()).items():
            (self.subs / name).write_text(body)
        return cred

    def test_all_users_formats_pass_only_public_labels(self):
        self.write_outputs()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [f'dummy{i}/{ext} PASS' for i in (1, 2) for ext in EXTENSIONS])
        self.assertEqual(result.stderr, '')

    def test_all_formats_report_each_failure_without_secrets(self):
        cred = self.write_outputs()
        for ext in EXTENSIONS:
            self.write_outputs()
            path = self.subs / (cred['users'][0]['sub_tag'] + '.' + ext)
            path.write_text('DUMMY_PRIVATE_PAYLOAD')
            result = self.invoke()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f'dummy1/{ext} FAIL', result.stdout)
            self.assertEqual(len(result.stdout.splitlines()), 2 * len(EXTENSIONS))
            self.assertNotIn('DUMMY', result.stdout + result.stderr)

    def test_malformed_yaml_structure_reports_fail_without_traceback(self):
        cred = self.write_outputs()
        path = self.subs / (cred['users'][0]['sub_tag'] + '.yaml')
        body = json.loads(path.read_text())
        body['rules'] = [42]
        path.write_text(json.dumps(body))
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('dummy1/yaml FAIL', result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 2 * len(EXTENSIONS))
        self.assertEqual(result.stderr, '')

    def test_invalid_private_input_is_redacted(self):
        cred = self.write_outputs()
        for users in ([{'name': 'DUMMY_PRIVATE_NAME\n'}], ['DUMMY_PRIVATE_PAYLOAD']):
            cred['users'] = users
            self.cred.write_text(json.dumps(cred))
            result = self.invoke()
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, 'inputs/all-formats FAIL\n')
            self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()
