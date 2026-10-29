"""Offline role migration and publication contracts; synthetic identities only."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

import buildconfig
from infra_io import locked
from infra_validation import credentials
from test_maintenance import OfflineCase, SCRIPTS, dummy_config, dummy_cred


def role_cred():
    cred = dummy_cred()
    for index, user in enumerate(cred['users']):
        user['roles'] = {'ai': {'uuid': f'DUMMY_AI_UUID_{index}',
                                'hy2_password': f'DUMMY_AI_PASSWORD_{index}'}}
    cred['transport'] = {'ai_outbound': 'synthetic-korea'}
    return cred


def role_config():
    # A populated existing config, with nondefault settings to protect.
    cred = dummy_cred()
    config = buildconfig.update_config(dummy_config(), cred)
    config['inbounds'][0]['users'][0]['dummy_extension'] = 'preserve'
    config['outbounds'][1] = {'tag': 'synthetic-korea', 'type': 'http',
                               'server': 'upstream.example.invalid', 'server_port': 3128,
                               'username': 'DUMMY_UPSTREAM', 'password': 'DUMMY_UPSTREAM_PASSWORD'}
    config['route']['rules'] = [
        {'ip_is_private': True, 'action': 'reject'},
        {'inbound': ['kr-test-in'], 'outbound': 'synthetic-korea'},
        {'inbound': ['reality-in', 'hy2-in'], 'outbound': 'direct'}]
    return config


class IdentityTests(unittest.TestCase):
    def expand(self, users):
        self.assertIsNotNone(importlib.util.find_spec('identity_model'), 'identity model missing')
        return importlib.import_module('identity_model').expand_identities(users)

    def test_expansion_is_pure_and_deterministic_with_exact_fields(self):
        users = role_cred()['users']
        before = copy.deepcopy(users)
        result = self.expand(users)
        self.assertEqual([x['name'] for x in result], ['dummy1', 'dummy1-ai', 'dummy2', 'dummy2-ai'])
        self.assertEqual([x['purpose'] for x in result], ['hk', 'ai', 'hk', 'ai'])
        for identity in result:
            self.assertEqual(set(identity), {'name', 'purpose', 'uuid', 'hy2_password'})
        self.assertEqual(result[1]['uuid'], 'DUMMY_AI_UUID_0')
        self.assertEqual(result[3]['hy2_password'], 'DUMMY_AI_PASSWORD_1')
        self.assertEqual(users, before)
        self.assertEqual(result, self.expand(users))
        result[0]['name'] = 'changed'
        self.assertEqual(users, before)

    def test_legacy_expansion_and_optional_role(self):
        users = dummy_cred()['users']
        self.assertEqual([x['purpose'] for x in self.expand(users)], ['hk', 'hk'])
        users[1]['roles'] = role_cred()['users'][1]['roles']
        self.assertEqual([x['name'] for x in self.expand(users)], ['dummy1', 'dummy2', 'dummy2-ai'])

    def test_invalid_structures_and_collisions_are_redacted(self):
        mutations = [
            lambda u: u[0].update(roles=None), lambda u: u[0].update(roles=[]),
            lambda u: u[0].update(roles={}), lambda u: u[0]['roles'].update(other={}),
            lambda u: u[0]['roles'].update(ai=None), lambda u: u[0]['roles'].update(ai=[]),
            lambda u: u[0]['roles']['ai'].pop('uuid'),
            lambda u: u[0]['roles']['ai'].pop('hy2_password'),
            lambda u: u[0]['roles']['ai'].update(extra='DUMMY_SECRET'),
            lambda u: u[0]['roles']['ai'].update(uuid=''),
            lambda u: u[0]['roles']['ai'].update(hy2_password='DUMMY ' + 'bad\nSECRET'),
            lambda u: u[0]['roles']['ai'].update(uuid=u[1]['uuid']),
            lambda u: u[0]['roles']['ai'].update(hy2_password=u[1]['hy2_password']),
            lambda u: u[1]['roles']['ai'].update(uuid=u[0]['roles']['ai']['uuid']),
            lambda u: u[1]['roles']['ai'].update(hy2_password=u[0]['roles']['ai']['hy2_password']),
            lambda u: u[1].update(name='dummy1-ai'),
            lambda u: u[1].update(uuid=u[0]['uuid']),
            lambda u: u[1].update(hy2_password=u[0]['hy2_password']),
            lambda u: u[1].update(name=['DUMMY_SECRET']),
            lambda u: u.append('DUMMY_SECRET'),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                users = role_cred()['users']
                mutate(users)
                with self.assertRaises(ValueError) as caught:
                    self.expand(users)
                self.assertNotIn('DUMMY', str(caught.exception))

    def test_credential_validator_rejects_partial_roles(self):
        cred = role_cred()
        del cred['users'][0]['roles']['ai']['uuid']
        with self.assertRaises(ValueError):
            credentials(cred)


class EffectiveUUIDTests(unittest.TestCase):
    def test_effective_alias_collisions_across_all_identity_pairs(self):
        from identity_model import expand_identities
        # Literal source-backed vectors: parser aliases or SHA1(nil namespace +
        # original UTF-8 text), with UUIDv5 version and RFC variant bits applied.
        pairs = [
            ('11111111-1111-4111-8111-111111111111', '11111111111141118111111111111111'),
            ('11111111-1111-4111-8111-111111111111', 'urn:uuid:11111111-1111-4111-8111-111111111111'),
            ('11111111-1111-4111-8111-111111111111', 'urn:uuid:11111111111141118111111111111111'),
            ('aabbccdd-1111-4111-8111-111111111111', 'AABBCCDD111141118111111111111111'),
            ('DUMMY_ALIAS', '92048acf-3251-5782-b4b3-ced9d9d75c76'),
            ('DUMMY_ALIAS', 'urn:uuid:92048acf32515782b4b3ced9d9d75c76'),
            ('URN:UUID:11111111-1111-4111-8111-111111111111', '4c5d4ff7-8c96-53a3-8671-d28896e4057f'),
            ('111111111111-4111-8111-111111111111----', 'adedd50e-6e43-5893-bb11-0b279032ed6d'),
        ]
        for index, pair in enumerate(pairs):
            for pairing in ('hk-ai', 'ai-ai', 'hk-hk'):
                for reverse in (False, True):
                    with self.subTest(vector=index, pairing=pairing, reverse=reverse):
                        cred = role_cred()
                        users = cred['users']
                        left = users[0]['roles']['ai'] if pairing == 'ai-ai' else users[0]
                        right = users[1] if pairing == 'hk-hk' else users[1]['roles']['ai']
                        left['uuid'], right['uuid'] = pair[::-1] if reverse else pair
                        before = copy.deepcopy(cred)
                        with self.assertRaises(ValueError) as caught:
                            expand_identities(users)
                        for secret in pair:
                            self.assertNotIn(secret, str(caught.exception))
                        self.assertEqual(cred, before)
                        with self.assertRaises(ValueError):
                            credentials(cred)

    def test_nonuuid_case_and_noncanonical_parser_forms_are_distinct(self):
        from identity_model import expand_identities
        pairs = [
            ('DUMMY_CASE', 'dummy_case'),
            ('11111111-1111-4111-8111-111111111111', 'URN:UUID:11111111-1111-4111-8111-111111111111'),
            ('11111111-1111-4111-8111-111111111111', '111111111111-4111-8111-111111111111----'),
        ]
        for index, (left, right) in enumerate(pairs):
            with self.subTest(vector=index):
                users = role_cred()['users']
                users[0]['uuid'] = left
                users[0]['roles']['ai']['uuid'] = right
                before = copy.deepcopy(users)
                try:
                    result = expand_identities(users)
                except ValueError:
                    self.fail('distinct upstream authentication identities were rejected')
                self.assertEqual([x['uuid'] for x in result[:2]], [left, right])
                self.assertEqual(users, before)

    def test_upstream_braced_parser_forms_stay_outside_safe_token_contract(self):
        from identity_model import expand_identities
        # Existing safe-token policy intentionally excludes braces. Do not
        # broaden credential syntax just because the core can parse more forms.
        for value in ('{11111111-1111-4111-8111-111111111111}', '{11111111111141118111111111111111}'):
            users = role_cred()['users']
            users[0]['roles']['ai']['uuid'] = value
            with self.assertRaises(ValueError):
                expand_identities(users)

    def test_legacy_refresh_still_preserves_unvalidated_uuid_text(self):
        cred = dummy_cred()
        cred['users'][0]['uuid'] = '11111111-1111-4111-8111-111111111111'
        cred['users'][1]['uuid'] = '11111111111141118111111111111111'
        # No-role compatibility is explicit; strict identity expansion is the
        # migration boundary, not a silent change to legacy refresh behavior.
        self.assertEqual(credentials(cred), cred['users'])
        result = buildconfig.update_config(dummy_config(), cred)
        self.assertEqual([x['uuid'] for x in result['inbounds'][1]['users']],
                         [x['uuid'] for x in cred['users']])


class SubscriptionModeTests(unittest.TestCase):
    def mode(self, cred):
        import infra_validation
        self.assertTrue(callable(getattr(infra_validation, 'subscription_mode', None)),
                        'shared subscription mode validator missing')
        return infra_validation.subscription_mode(cred)

    def test_absence_and_explicit_modes_are_pure(self):
        for policy, expected in (({}, 'legacy'), ({'ai_mode': 'legacy'}, 'legacy'), ({'ai_mode': 'v2'}, 'v2')):
            with self.subTest(expected=expected, explicit=bool(policy)):
                cred = role_cred()
                self.assertEqual(self.mode(cred), 'legacy')
                cred['subscription_policy'] = policy
                before = copy.deepcopy(cred)
                self.assertEqual(self.mode(cred), expected)
                self.assertEqual(credentials(cred), cred['users'])
                self.assertEqual(cred, before)

    def test_invalid_policy_containers_and_modes_fail_at_credentials_boundary(self):
        policies = [None, [], 'DUMMY_POLICY_SECRET', 0, False] + [
            {'ai_mode': value} for value in (None, [], {}, True, 0, '', 'DUMMY_MODE_SECRET', 'V2', ' legacy')]
        for index, policy in enumerate(policies):
            for factory in (dummy_cred, role_cred):
                with self.subTest(policy=index, roles=factory is role_cred):
                    cred = factory()
                    cred['subscription_policy'] = policy
                    before = copy.deepcopy(cred)
                    with self.assertRaises(ValueError) as caught:
                        credentials(cred)
                    self.assertNotIn('DUMMY', str(caught.exception))
                    with self.assertRaises(ValueError):
                        self.mode(cred)
                    self.assertEqual(cred, before)


class TransportTests(unittest.TestCase):
    def test_legacy_result_preserves_refresh_semantics(self):
        config, cred = dummy_config(), dummy_cred()
        result = buildconfig.update_config(config, cred)
        self.assertEqual(result['route'], config['route'])
        self.assertEqual(result['inbounds'][1]['tls']['reality']['private_key'], cred['reality']['private_key'])
        self.assertEqual([u['name'] for u in result['inbounds'][0]['users']], ['dummy1', 'dummy2'])

    def test_roles_preserve_all_original_settings_and_users(self):
        config, cred = role_config(), role_cred()
        original, original_cred = copy.deepcopy(config), copy.deepcopy(cred)
        result = buildconfig.update_config(config, cred)
        for index, key, value in ((0, 'password', 'DUMMY_AI_PASSWORD_0'), (1, 'uuid', 'DUMMY_AI_UUID_0')):
            existing = {u['name']: u for u in config['inbounds'][index]['users']}
            actual = {u['name']: u for u in result['inbounds'][index]['users']}
            self.assertEqual(set(actual), {'dummy1', 'dummy1-ai', 'dummy2', 'dummy2-ai'})
            for name, user in existing.items():
                self.assertEqual(actual[name], user)
            self.assertEqual(actual['dummy1-ai'][key], value)
            result['inbounds'][index]['users'] = config['inbounds'][index]['users']
        result['route'] = config['route']
        self.assertEqual(result, config)
        self.assertEqual(config, original)
        self.assertEqual(cred, original_cred)

    def test_hy2_obfuscation_must_match_credentials(self):
        config, cred = role_config(), role_cred()
        cred['hy2_obfs'] = {'type': 'salamander', 'password': 'DUMMY_OBFS_PASSWORD_0123'}
        with self.assertRaises(ValueError):
            buildconfig.update_config(config, cred)          # server inbound lacks obfuscation
        config['inbounds'][0]['obfs'] = {'type': 'salamander', 'password': 'DUMMY_OTHER_PASSWORD_99'}
        with self.assertRaises(ValueError):
            buildconfig.update_config(config, cred)          # server and clients would disagree
        config['inbounds'][0]['obfs']['password'] = 'DUMMY_OBFS_PASSWORD_0123'
        self.assertEqual(buildconfig.update_config(config, cred)['inbounds'][0]['obfs'],
                         config['inbounds'][0]['obfs'])

    def test_ai_block_is_exact_ordered_after_safety_and_idempotent(self):
        config, cred = role_config(), role_cred()
        result = buildconfig.update_config(config, cred)
        rules = result['route']['rules']
        self.assertEqual(rules[0], config['route']['rules'][0])
        base = {'inbound': ['reality-in', 'hy2-in'], 'auth_user': ['dummy1-ai', 'dummy2-ai']}
        self.assertEqual(rules[1:4], [dict(base, network='udp', action='reject'),
                                      dict(base, network='tcp', action='route', outbound='synthetic-korea'),
                                      dict(base, action='reject')])
        self.assertEqual(rules[4:], config['route']['rules'][1:])
        self.assertEqual(buildconfig.update_config(result, cred), result)
        # A new leading safety rule remains before the exact generated block.
        result['route']['rules'].insert(0, {'port': 25, 'action': 'reject'})
        self.assertEqual(buildconfig.update_config(result, cred), result)

    def test_unknown_or_changed_existing_identities_fail_closed(self):
        mutations = [
            lambda c: c['inbounds'][0]['users'].append({'name': 'unmanaged', 'password': 'DUMMY_UNKNOWN'}),
            lambda c: c['inbounds'][1]['users'][0].update(uuid='DUMMY_CHANGED'),
            lambda c: c['inbounds'][0]['users'][0].update(password='DUMMY_CHANGED'),
            lambda c: c['inbounds'][0]['users'].pop(),
            lambda c: c['inbounds'][1]['users'].append(copy.deepcopy(c['inbounds'][1]['users'][0])),
            lambda c: c['inbounds'][0].update(users=None),
            lambda c: c['inbounds'][1]['tls']['reality'].update(private_key='DUMMY_CHANGED'),
            lambda c: c['inbounds'][1]['tls']['reality'].update(short_id=['ab']),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                config = role_config()
                mutate(config)
                with self.assertRaises(ValueError) as caught:
                    buildconfig.update_config(config, role_cred())
                self.assertNotIn('DUMMY', str(caught.exception))

    def test_missing_or_wrong_outbound_and_ambiguous_routes_fail_closed(self):
        mutations = [
            lambda c: c.pop('route'), lambda c: c['route'].update(rules=[]),
            lambda c: c['outbounds'].pop(1), lambda c: c['outbounds'][1].update(type='socks'),
            lambda c: c['outbounds'].append(copy.deepcopy(c['outbounds'][1])),
            lambda c: c['route']['rules'][1].update(outbound='direct'),
            lambda c: c['route']['rules'][1].update(domain=['limited.example.invalid']),
            lambda c: c['route']['rules'].insert(0, {'outbound': 'direct'}),
            lambda c: c['route']['rules'].append({'port': 25, 'action': 'reject'}),
            lambda c: c['route']['rules'].insert(1, {'action': 'sniff'}),
            lambda c: c['route']['rules'].insert(1, {'type': 'logical', 'mode': 'and', 'rules': [], 'outbound': 'direct'}),
            lambda c: c['route']['rules'].append({'auth_user': ['dummy1-ai'], 'outbound': 'direct'}),
            lambda c: c['inbounds'].append(copy.deepcopy(c['inbounds'][2])),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                config = role_config()
                mutate(config)
                with self.assertRaises(ValueError):
                    buildconfig.update_config(config, role_cred())
        for transport in (None, {}, {'ai_outbound': 'direct'}, {'ai_outbound': 'absent'}):
            cred = role_cred()
            cred['transport'] = transport
            with self.subTest(transport=transport), self.assertRaises(ValueError):
                buildconfig.update_config(role_config(), cred)

    def test_closed_8444_inbound_is_supported_and_its_route_stays_mandatory(self):
        closed = role_config()
        closed['inbounds'] = [i for i in closed['inbounds'] if i['tag'] != 'kr-test-in']
        closed['route']['rules'] = [r for r in closed['route']['rules'] if r.get('inbound') != ['kr-test-in']]
        result = buildconfig.update_config(closed, role_cred())
        self.assertEqual(buildconfig.update_config(result, role_cred()), result)
        self.assertTrue(any(r.get('outbound') == 'synthetic-korea' and 'auth_user' in r
                            for r in result['route']['rules']))
        stray = copy.deepcopy(closed)
        stray['route']['rules'].append({'inbound': ['kr-test-in'], 'outbound': 'direct'})
        orphan = role_config()
        orphan['route']['rules'] = [r for r in orphan['route']['rules'] if r.get('inbound') != ['kr-test-in']]
        for config in (stray, orphan):
            with self.assertRaises(ValueError):
                buildconfig.update_config(config, role_cred())

    def test_near_generated_blocks_are_not_silently_replaced(self):
        original = buildconfig.update_config(role_config(), role_cred())
        self.assertEqual(len(original['route']['rules']), 6)
        mutations = [
            lambda r: r[1].update(port=443), lambda r: r[2].update(outbound='direct'),
            lambda r: r[3].update(auth_user=['dummy1-ai']), lambda r: r.pop(3),
            lambda r: r.extend(copy.deepcopy(r[1:4])),
            lambda r: r.insert(2, {'outbound': 'direct'}),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                config = copy.deepcopy(original)
                mutate(config['route']['rules'])
                with self.assertRaises(ValueError):
                    buildconfig.update_config(config, role_cred())


class PublicationTests(OfflineCase):
    def hashes(self):
        return {name: hashlib.sha256(path.read_bytes()).hexdigest()
                for name, path in (('credentials', self.cred), ('config', self.cfg))}

    def api(self):
        self.assertTrue(callable(getattr(buildconfig, 'publish_unlocked', None)), 'unlocked API missing')
        return buildconfig.publish_unlocked

    def test_outer_lock_can_publish_without_reacquisition_and_preserves_inode(self):
        publish = self.api()
        lock = Path(str(self.cred) + '.lock')
        with mock.patch.dict(os.environ, self.env), locked(lock):
            inode = lock.stat().st_ino
            publish(self.cred, self.cfg, expected_baseline=self.hashes())
            self.assertEqual(lock.stat().st_ino, inode)
            # Real subprocess writer still conflicts after inner publication.
            before = self.cfg.read_bytes()
            self.assertNotEqual(self.build().returncode, 0)
            self.assertEqual(self.cfg.read_bytes(), before)
        self.assertEqual(lock.stat().st_ino, inode)
        self.assertEqual(len(json.loads(self.cfg.read_text())['inbounds'][0]['users']), 2)

    def test_two_independent_cli_writers_fail_without_writes(self):
        lock = Path(str(self.cred) + '.lock')
        before = self.cfg.read_bytes(), self.cred.read_bytes()
        with locked(lock):
            inode = lock.stat().st_ino
            for _ in range(2):
                result = self.build()
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('DUMMY', result.stdout + result.stderr)
                self.assertEqual(lock.stat().st_ino, inode)
        self.assertEqual((self.cfg.read_bytes(), self.cred.read_bytes()), before)
        self.assertEqual(lock.stat().st_ino, inode)

    def test_stale_config_or_credential_baseline_rejects_before_check(self):
        publish = self.api()
        for path in (self.cfg, self.cred):
            with self.subTest(file=path.name):
                baseline = self.hashes()
                path.write_bytes(path.read_bytes() + b'\n')
                before = self.cfg.read_bytes(), self.cred.read_bytes()
                with locked(str(self.cred) + '.lock'), self.assertRaises(ValueError):
                    publish(self.cred, self.cfg, expected_baseline=baseline)
                self.assertEqual((self.cfg.read_bytes(), self.cred.read_bytes()), before)

    def test_cli_rechecks_both_files_after_native_check_before_replace(self):
        for path in (self.cfg, self.cred):
            with self.subTest(file=path.name):
                before = self.cfg.read_bytes()
                # Boundary executable simulates a noncooperating editor during check.
                (self.bin / 'sing-box').write_text(
                    '#!/usr/bin/env python3\nimport pathlib\n'
                    f'p = pathlib.Path({str(path)!r})\np.write_bytes(p.read_bytes() + b"\\n")\n')
                result = self.build()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.cfg.read_bytes(), before + (b'\n' if path == self.cfg else b''))
                self.assertEqual(list(self.base.glob('.runcaihub-*')), [])

    def test_failed_native_validation_keeps_both_files(self):
        before = self.cfg.read_bytes(), self.cred.read_bytes()
        self.assertNotEqual(self.build(dict(self.env, DUMMY_CHECK_FAIL='1')).returncode, 0)
        self.assertEqual((self.cfg.read_bytes(), self.cred.read_bytes()), before)

    def test_staged_install_can_import_identity_model(self):
        root = self.base / 'installed'
        result = subprocess.run(['bash', str(SCRIPTS / 'install.sh'), '--destdir', str(root)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        lib = root / 'usr/local/lib/runcaihub'
        probe = subprocess.run([sys.executable, '-c',
                                'from identity_model import expand_identities; import buildconfig'],
                               cwd=self.base, env=dict(self.env, PYTHONPATH=str(lib)), capture_output=True)
        self.assertEqual(probe.returncode, 0, probe.stderr)


if __name__ == '__main__':
    unittest.main()
