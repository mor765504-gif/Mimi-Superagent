"""Offline routing contracts; fixtures are synthetic and never use credentials."""
import hashlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    policy = importlib.import_module('routing_policy')
except ModuleNotFoundError as exc:
    if exc.name != 'routing_policy':
        raise
    policy = None

RAW = (b'# synthetic fixture\n\nDOMAIN,exact.example.invalid\n'
       b'DOMAIN-SUFFIX,example.invalid\nDOMAIN-KEYWORD,example\n'
       b'IP-CIDR,192.0.2.12/24,no-resolve\n'
       b'IP-CIDR6,2001:db8::/32,no-resolve\n')
PRIVATE = [
    'IP-CIDR,10.0.0.0/8,DIRECT,no-resolve',
    'IP-CIDR,172.16.0.0/12,DIRECT,no-resolve',
    'IP-CIDR,192.168.0.0/16,DIRECT,no-resolve',
    'IP-CIDR,127.0.0.0/8,DIRECT,no-resolve',
    'IP-CIDR,169.254.0.0/16,DIRECT,no-resolve',
    'IP-CIDR6,::1/128,DIRECT,no-resolve',
    'IP-CIDR6,fc00::/7,DIRECT,no-resolve',
    'IP-CIDR6,fe80::/10,DIRECT,no-resolve',
]


class RoutingPolicyTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(policy, 'routing_policy implementation is missing')

    def parse(self, raw=RAW, count=5):
        return policy.parse_gfw_snapshot(
            raw, expected_sha256=hashlib.sha256(raw).hexdigest(),
            expected_count=count, expected_bytes=len(raw))

    def builders(self):
        return ((policy.build_mihomo_rules, 'MATCH,DIRECT'),
                (policy.build_shadowrocket_rules, 'FINAL,DIRECT'))

    def test_server_ip_goes_direct_right_after_private_ranges(self):
        gfw = self.parse()
        for build, _ in self.builders():
            plain = build(gfw, ['ai.example.invalid'])
            rules = build(gfw, ['ai.example.invalid'], direct_ips=['198.51.100.7'])
            at = rules.index('IP-CIDR,198.51.100.7/32,DIRECT,no-resolve')
            self.assertTrue(all(r.endswith(',DIRECT,no-resolve') for r in rules[:at]))
            self.assertEqual(rules[:at] + rules[at + 1:], plain)
            for bad in (['2001:db8::1'], ['not-an-ip'], '198.51.100.7'):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    build(gfw, [], direct_ips=bad)

    def test_snapshot_preserves_rule_order_and_host_bits(self):
        self.assertEqual(self.parse(), (
            'DOMAIN,exact.example.invalid', 'DOMAIN-SUFFIX,example.invalid',
            'DOMAIN-KEYWORD,example', 'IP-CIDR,192.0.2.12/24,no-resolve',
            'IP-CIDR6,2001:db8::/32,no-resolve'))

    def test_corrupt_snapshot_fails_closed(self):
        for raw, digest, count, size in (
            (RAW + b'\n', hashlib.sha256(RAW).hexdigest(), 5, None),
            (RAW, hashlib.sha256(RAW).hexdigest(), 4, None),
            (RAW, hashlib.sha256(RAW).hexdigest(), 5, len(RAW) + 1),
            (b'\xff', hashlib.sha256(b'\xff').hexdigest(), 1, None),
            (b'# empty\n', hashlib.sha256(b'# empty\n').hexdigest(), 0, None),
        ):
            with self.subTest(raw=raw[:8], count=count, size=size):
                with self.assertRaises(policy.RoutingPolicyError):
                    policy.parse_gfw_snapshot(raw, expected_sha256=digest,
                                              expected_count=count, expected_bytes=size)

    def test_strict_rule_validation_even_with_matching_hash(self):
        invalid = [
            'GEOSITE,cn', 'GEOIP,CN', 'RULE-SET,remote', 'MATCH,DIRECT',
            'DOMAIN,https://example.invalid', 'DOMAIN,bad..invalid',
            'DOMAIN,bad-.invalid', 'DOMAIN,example.invalid,HK',
            'DOMAIN,example.invalid,no-resolve', 'DOMAIN,example.invalid,',
            'DOMAIN, example.invalid', 'DOMAIN,example.invalid # comment',
            'IP-CIDR,2001:db8::/32', 'IP-CIDR6,192.0.2.0/24',
            'IP-CIDR,192.0.2.0/99', 'IP-CIDR,192.0.2.1',
            'IP-CIDR,192.0.2.0/24,no-resolve,no-resolve',
            'DOMAIN-KEYWORD,token=value', 'DOMAIN-KEYWORD,',
        ]
        for line in invalid:
            with self.subTest(line=line):
                with self.assertRaises(policy.RoutingPolicyError):
                    self.parse((line + '\n').encode(), count=1)

    def test_exact_order_count_and_option_position_for_both_clients(self):
        gfw = self.parse()
        for builder, final in self.builders():
            actual = builder(gfw, ['ai.example.invalid'])
            self.assertEqual(actual, PRIVATE + [
                'DOMAIN-SUFFIX,ai.example.invalid,AI',
                'DOMAIN,exact.example.invalid,HK',
                'DOMAIN-SUFFIX,example.invalid,HK',
                'DOMAIN-KEYWORD,example,HK',
                'IP-CIDR,192.0.2.12/24,HK,no-resolve',
                'IP-CIDR6,2001:db8::/32,HK,no-resolve', final])
            self.assertEqual(len(actual), 15)
            from infra_validation import rule_target
            self.assertEqual([rule_target(x) for x in actual],
                             ['DIRECT'] * 8 + ['AI'] + ['HK'] * 5 + ['DIRECT'])

    def test_subscription_host_exact_position_and_optional_omission(self):
        for builder, _ in self.builders():
            without = builder(self.parse(), ['ai.example.invalid', 'other.example.invalid'])
            with_host = builder(self.parse(), ['ai.example.invalid', 'other.example.invalid'],
                                subscription_host='subscription.example.invalid')
            self.assertEqual(with_host, without[:10] +
                             ['DOMAIN,subscription.example.invalid,HK'] + without[10:])
            self.assertEqual(without, builder(self.parse(), ['ai.example.invalid', 'other.example.invalid'],
                                             subscription_host=None))

    def test_hk_rules_sit_after_subscription_host_and_before_gfw(self):
        for builder, final in self.builders():
            base = builder(self.parse(), ['ai.example.invalid'],
                           subscription_host='subscription.example.invalid')
            forced = builder(self.parse(), ['ai.example.invalid'],
                             subscription_host='subscription.example.invalid',
                             hk_rules=['DOMAIN-KEYWORD,forced', 'DOMAIN-SUFFIX,forced.invalid'])
            self.assertEqual(forced, base[:10] + ['DOMAIN-KEYWORD,forced,HK',
                                                  'DOMAIN-SUFFIX,forced.invalid,HK'] + base[10:])
            self.assertEqual(base, builder(self.parse(), ['ai.example.invalid'],
                                           subscription_host='subscription.example.invalid',
                                           hk_rules=()))

    def test_hk_rules_reject_targets_and_unsupported_lines(self):
        for builder, _ in self.builders():
            for bad in (['DOMAIN-KEYWORD,forced,HK'], ['GEOSITE,cn'], ['MATCH,DIRECT'],
                        ['DOMAIN-KEYWORD,'], 'DOMAIN-KEYWORD,forced'):
                with self.subTest(bad=bad, builder=builder.__name__):
                    with self.assertRaises(policy.RoutingPolicyError):
                        builder(self.parse(), [], hk_rules=bad)

    def test_subscription_host_rejects_non_domain_and_injection(self):
        for bad in ('', 'https://example.invalid', 'example.invalid/path',
                    'example.invalid?q=token', 'example.invalid:443',
                    'example.invalid\n', ' example.invalid', 'a@b.invalid',
                    'example.invalid,AI', 'token=secret', 'example.invalid#token',
                    'bad..invalid', '-bad.invalid', 'bad_.invalid',
                    'localhost', '192.0.2.1', '*.example.invalid', 1):
            for builder, _ in self.builders():
                with self.subTest(bad=bad, builder=builder.__name__):
                    with self.assertRaises(policy.RoutingPolicyError):
                        builder(self.parse(), [], subscription_host=bad)

    def test_builders_reject_unvalidated_rules_and_ai_domains(self):
        for builder, _ in self.builders():
            for rules, ai in (([], []), (['GEOIP,CN'], []),
                              (['DOMAIN,example.invalid\nMATCH,DIRECT'], []),
                              (self.parse(), ['bad.invalid,HK']),
                              (self.parse(), 'example.invalid')):
                with self.assertRaises(policy.RoutingPolicyError):
                    builder(rules, ai)

    def test_cold_start_is_inline_and_dns_bootstraps_without_remote_refs(self):
        with patch('socket.socket', side_effect=AssertionError('network forbidden')):
            for builder, _ in self.builders():
                rules = builder(self.parse(), ['ai.example.invalid'])
                document = {'rules': rules, 'dns': policy.mihomo_dns()}
                serialized = json.dumps(document).lower()
                for forbidden in ('geosite', 'geoip', 'rule-set', 'rule-providers',
                                  'proxy-providers', 'github', 'cn_ip'):
                    self.assertNotIn(forbidden, serialized)
                self.assertEqual(document['dns']['nameserver'],
                                 ['https://1.1.1.1/dns-query#HK', 'https://8.8.8.8/dns-query#HK'])
                for key in ('default-nameserver', 'proxy-server-nameserver'):
                    self.assertEqual(document['dns'][key], ['223.5.5.5', '119.29.29.29'])

    def test_default_loader_does_not_trust_adjacent_metadata(self):
        # A changed file plus matching metadata must not replace the source pin.
        with tempfile.TemporaryDirectory(dir=ROOT / 'data') as folder:
            path = Path(folder) / 'gfw.list'
            path.write_bytes(RAW)
            (Path(folder) / 'gfw.metadata.json').write_text(json.dumps({
                'sha256': hashlib.sha256(RAW).hexdigest(), 'rule_count': 5,
                'bytes': len(RAW)}))
            with self.assertRaises(policy.RoutingPolicyError):
                policy.load_gfw_snapshot(path)
            with self.assertRaises(policy.RoutingPolicyError):
                policy.load_gfw_snapshot(Path(folder) / 'missing.list')

    def test_dns_and_rules_results_do_not_share_mutable_state(self):
        dns = policy.mihomo_dns()
        dns['nameserver'].clear()
        self.assertEqual(len(policy.mihomo_dns()['nameserver']), 2)
        gfw, ai = self.parse(), ['ai.example.invalid']
        for builder, _ in self.builders():
            result = builder(gfw, ai)
            result.clear()
            self.assertEqual(len(builder(gfw, ai)), 15)
            self.assertEqual(ai, ['ai.example.invalid'])


if __name__ == '__main__':
    unittest.main()
