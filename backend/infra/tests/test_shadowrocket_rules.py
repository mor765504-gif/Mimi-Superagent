"""Shadowrocket split delivery: nodes come from the URI subscription (.txt),
rules come from a secret-free config (.rules.conf) whose groups pick nodes by
name. Shadowrocket never parsed our inline [Proxy] VLESS syntax (2026-09-24:
every REALITY handshake from it failed), so the rules file carries no nodes."""
import re
import unittest

import subs
from infra_validation import EXTENSIONS, validate_output
from test_maintenance import dummy_config, dummy_cred
from test_policy_compatibility import sections
from test_v2_subscriptions import unpack, v2_cred

EXT = 'rules.conf'


def group_options(line):
    kind, *parts = [p.strip() for p in line.split(',')]
    return kind, dict(p.split('=', 1) for p in parts if '=' in p), [p for p in parts if '=' not in p]


def secret_values(cred, cfg):
    values = {cred['reality'][k] for k in ('private_key', 'public_key', 'short_id')}
    for user in cred['users']:
        values |= {user['uuid'], user['hy2_password'], user['sub_tag']}
        for role in user.get('roles', {}).values():
            values |= {role['uuid'], role['hy2_password']}
    values |= {i['password'] for i in cfg['inbounds'] if i.get('password')}
    return values


class RulesConfTests(unittest.TestCase):
    def render(self, cred):
        return subs.render(cred, dummy_config())

    def test_every_user_gets_a_rules_file_in_both_modes(self):
        self.assertIn(EXT, EXTENSIONS)
        for cred in (dummy_cred(), v2_cred()):
            out = self.render(cred)
            for user in cred['users']:
                self.assertIn(user['sub_tag'] + '.' + EXT, out)

    def test_rules_file_has_no_nodes_and_no_secret(self):
        for cred in (dummy_cred(), v2_cred()):
            out = self.render(cred)
            for user in cred['users']:
                body = out[user['sub_tag'] + '.' + EXT]
                self.assertNotIn('[Proxy]', body)
                for value in secret_values(cred, dummy_config()):
                    self.assertNotIn(value, body)

    def test_groups_select_exactly_the_subscription_nodes_by_name(self):
        for cred, hk_nodes, ai_nodes in (
                (dummy_cred(), {'HK-REALITY-V4', 'HK-REALITY-V6', 'HK-HY2'}, {'KR-AI'}),
                (v2_cred(), {'HK-REALITY-V4', 'HK-HY2'}, {'AI-REALITY-V4', 'AI-HY2'})):
            out = self.render(cred)
            user = cred['users'][0]
            names = {line.rsplit('#', 1)[1] for line in unpack(out[user['sub_tag'] + '.txt'])}
            groups = {}
            for line in sections(out[user['sub_tag'] + '.' + EXT])['Proxy Group'].splitlines():
                name, _, value = line.partition('=')
                groups[name.strip()] = group_options(value)
            self.assertEqual(set(groups), {'HK', 'AI'})
            for name, expected in (('HK', hk_nodes), ('AI', ai_nodes)):
                kind, options, members = groups[name]
                self.assertEqual(kind, 'url-test')   # automatic failover, e.g. no IPv6 on the network
                self.assertEqual(members, [])
                pattern = re.compile(options['policy-regex-filter'])
                self.assertEqual({n for n in names if pattern.search(n)}, expected, name)

    def test_rules_match_conf_except_mainland_direct_then_hong_kong(self):
        out = self.render(v2_cred())
        tag = v2_cred()['users'][0]['sub_tag']
        rules, conf = sections(out[tag + '.' + EXT]), sections(out[tag + '.conf'])
        self.assertEqual(rules['General'], conf['General'])
        old = conf['Rule'].splitlines()
        self.assertEqual(old[-1], 'FINAL,DIRECT')
        self.assertEqual(rules['Rule'].splitlines(), old[:-1] + ['GEOIP,CN,DIRECT', 'FINAL,HK'])

    def test_context_validation_accepts_output_and_rejects_leaks_and_drift(self):
        cred, cfg = v2_cred(), dummy_config()
        user = cred['users'][0]
        body = self.render(cred)[user['sub_tag'] + '.' + EXT]
        validate_output(EXT, body)
        validate_output(EXT, body, cred=cred, cfg=cfg, user=user)
        bad = {
            'inline node': body.replace('[Proxy Group]', '[Proxy]\nX = ss, 1.1.1.1, 1, password=p\n\n[Proxy Group]'),
            'leaked uuid': body.replace('#!desc=', '#!desc=' + user['uuid'] + ' '),
            'wrong filter': body.replace('policy-regex-filter=^HK-', 'policy-regex-filter=^XX-'),
            'undefined target': body.replace('FINAL,HK', 'FINAL,NOPE'),
        }
        for label, text in bad.items():
            with self.subTest(label), self.assertRaises(ValueError) as caught:
                validate_output(EXT, text, cred=cred, cfg=cfg, user=user)
            self.assertNotIn(user['uuid'], str(caught.exception))


if __name__ == '__main__':
    unittest.main()
