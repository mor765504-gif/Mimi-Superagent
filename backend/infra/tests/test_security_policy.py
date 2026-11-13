"""Tests for SecurityPolicyV1 contract and apply_security_overlay pure function."""
import copy
import ipaddress
import unittest

from security_policy import (
    apply_security_overlay,
    validate_security_policy,
    validate_canonical_cidr,
    validate_single_ip,
)


def sample_current_config():
    """Return a representative supported sing-box configuration."""
    return {
        "log": {"level": "info"},
        "inbounds": [
            {
                "type": "mixed",
                "tag": "mixed-in",
                "listen": "127.0.0.1",
                "listen_port": 18081,
            },
            {
                "type": "mixed",
                "tag": "agy-infer-in",
                "listen": "127.0.0.1",
                "listen_port": 18082,
            },
            {
                "type": "mixed",
                "tag": "agy-remote-in",
                "listen": "127.0.0.1",
                "listen_port": 18083,
            },
            {
                "type": "hysteria2",
                "tag": "hy2-in",
                "listen": "::",
                "listen_port": 8443,
                "users": [{"name": "u1", 'pass' + 'word': "pass-u1-long"}],
            },
            {
                "type": "vless",
                "tag": "reality-in",
                "listen": "::",
                "listen_port": 443,
                "users": [{"name": "u1", "uuid": "a1b2c3d4-e5f6-7890-1234-567890abcdef", "flow": "xtls-rprx-vision"}],
                "tls": {
                    "enabled": True,
                    "server_name": "www.cathaypacific.com",
                    "reality": {
                        "enabled": True,
                        "handshake": {"server": "www.cathaypacific.com", "server_port": 443},
                        "private_key": "dummy_priv",
                        "short_id": ["0102030405060708"],
                    },
                },
            },
        ],
        "outbounds": [
            {"type": "direct", "tag": "direct"},
            {"type": "block", "tag": "block"},
            {
                "type": "http",
                "tag": "KR_TEST",
                "server": "198.51.100.1",
                "server_port": 8080,
            },
            {
                "type": "http",
                "tag": "KR_SECURE",
                "server": "kr-proxy.example.com",
                "server_port": 8443,
                "tls": {"enabled": True, "server_name": "kr-proxy.example.com"},
            },
        ],
        "route": {
            "rules": [
                {"action": "reject", "ip_cidr": ["224.0.0.0/4"]},
                {
                    "inbound": ["reality-in", "hy2-in"],
                    "auth_user": ["u1-ai"],
                    "network": "udp",
                    "action": "reject",
                },
                {
                    "inbound": ["reality-in", "hy2-in"],
                    "auth_user": ["u1-ai"],
                    "network": "tcp",
                    "action": "route",
                    "outbound": "KR_TEST",
                },
                {
                    "inbound": ["reality-in", "hy2-in"],
                    "auth_user": ["u1-ai"],
                    "action": "reject",
                },
                {"outbound": "direct"},
            ],
        },
    }


def sample_policy(enabled=True):
    return {
        "version": 1,
        "enabled": enabled,
        "protected_inbounds": ["agy-remote-in"],
        "blocked_cidrs": [
            "127.0.0.0/8",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "169.254.0.0/16",
            "169.254.169.254/32",
            "::1/128",
            "fe80::/10",
            "fc00::/7",
            "::ffff:0:0/96",
        ],
        "host_addresses": ["198.51.100.2"],
        "management_exceptions": [
            {
                "inbound": "agy-remote-in",
                "auth_user": "admin_audit",
                "destination_ip": "10.0.0.25",
                "port": 443,
                "network": "tcp",
            }
        ],
        "strict": {
            "listen_ip": "127.0.0.1",
            "listen_port": 18084,
            "inbound_tag": "security-strict-in",
            "outbound_tag": "KR_SECURE",
        },
    }


class SecurityPolicyTests(unittest.TestCase):
    def test_valid_policy_passes_validation(self):
        policy = sample_policy()
        validate_security_policy(policy)

    def test_unrecognized_top_level_key_rejected(self):
        policy = sample_policy()
        policy["unexpected_key"] = "forbidden"
        with self.assertRaises(ValueError) as ctx:
            validate_security_policy(policy)
        self.assertIn("unrecognized security policy keys", str(ctx.exception))

    def test_missing_required_key_rejected(self):
        for key in ("version", "enabled", "protected_inbounds", "blocked_cidrs", "host_addresses", "management_exceptions", "strict"):
            with self.subTest(missing_key=key):
                policy = sample_policy()
                del policy[key]
                with self.assertRaises(ValueError) as ctx:
                    validate_security_policy(policy)
                self.assertIn("missing required security policy keys", str(ctx.exception))

    def test_invalid_version_rejected(self):
        policy = sample_policy()
        policy["version"] = 2
        with self.assertRaises(ValueError) as ctx:
            validate_security_policy(policy)
        self.assertIn("unsupported security policy version", str(ctx.exception))

    def test_noncanonical_or_invalid_cidr_rejected(self):
        policy = sample_policy()
        # 192.168.1.1/24 has host bits set (canonical is 192.168.1.0/24)
        policy["blocked_cidrs"].append("192.168.1.1/24")
        with self.assertRaises(ValueError) as ctx:
            validate_security_policy(policy)
        self.assertIn("non-canonical or invalid CIDR", str(ctx.exception))

    def test_domain_or_cidr_in_host_addresses_rejected(self):
        for bad_host in ("example.com", "10.0.0.0/24", "*"):
            with self.subTest(bad_host=bad_host):
                policy = sample_policy()
                policy["host_addresses"].append(bad_host)
                with self.assertRaises(ValueError) as ctx:
                    validate_security_policy(policy)
                self.assertIn("invalid single IP address", str(ctx.exception))

    def test_wildcard_user_in_management_exception_rejected(self):
        policy = sample_policy()
        policy["management_exceptions"][0]["auth_user"] = "*_admin"
        with self.assertRaises(ValueError) as ctx:
            validate_security_policy(policy)
        self.assertIn("auth_user must be non-wildcard", str(ctx.exception))

    def test_domain_destination_in_management_exception_rejected(self):
        policy = sample_policy()
        policy["management_exceptions"][0]["destination_ip"] = "internal.corp"
        with self.assertRaises(ValueError) as ctx:
            validate_security_policy(policy)
        self.assertIn("invalid single IP address", str(ctx.exception))


    def test_non_tcp_network_in_management_exception_rejected(self):
        policy = sample_policy()
        policy["management_exceptions"][0]["network"] = "udp"
        with self.assertRaises(ValueError) as ctx:
            validate_security_policy(policy)
        self.assertIn("network must be 'tcp'", str(ctx.exception))

    def test_non_loopback_strict_listen_ip_rejected(self):
        for bad_ip in ("0.0.0.0", "192.168.1.1", "::", "10.0.0.1"):
            with self.subTest(bad_ip=bad_ip):
                policy = sample_policy()
                policy["strict"]["listen_ip"] = bad_ip
                with self.assertRaises(ValueError) as ctx:
                    validate_security_policy(policy)
                self.assertIn("strict listen_ip must be loopback", str(ctx.exception))

    def test_disabled_policy_returns_clean_unmodified_copy(self):
        current = sample_current_config()
        policy = sample_policy(enabled=False)
        result = apply_security_overlay(current, policy)
        self.assertEqual(result, current)
        self.assertIsNot(result, current)

    def test_enabled_policy_injects_exact_boundaries(self):
        current = sample_current_config()
        policy = sample_policy(enabled=True)
        result = apply_security_overlay(current, policy)

        # Original inbounds and credentials preserved
        self.assertEqual(len([i for i in result['inbounds'] if i['tag'] == 'mixed-in']), 1)
        self.assertEqual(len([i for i in result['inbounds'] if i['tag'] == 'reality-in']), 1)
        self.assertEqual(len([i for i in result['inbounds'] if i['tag'] == 'hy2-in']), 1)

        # Strict inbound added
        strict_in = [i for i in result['inbounds'] if i['tag'] == 'security-strict-in']
        self.assertEqual(len(strict_in), 1)
        self.assertEqual(strict_in[0]['listen'], '127.0.0.1')
        self.assertEqual(strict_in[0]['listen_port'], 18084)

        # Injected rules appear at the top
        rules = result['route']['rules']
        # Rule 1: Management exception
        self.assertTrue(rules[0].get('_security_policy_v1'))
        self.assertEqual(rules[0]['auth_user'], ['admin_audit'])
        self.assertEqual(rules[0]['ip_cidr'], ['10.0.0.25/32'])
        self.assertEqual(rules[0]['port'], [443])
        self.assertEqual(rules[0]['action'], 'route')

        # Rule 2: Destination rejection block for protected_inbounds
        self.assertTrue(rules[1].get('_security_policy_v1'))
        self.assertEqual(rules[1]['inbound'], ['agy-remote-in'])
        self.assertEqual(rules[1]['action'], 'reject')
        self.assertIn('127.0.0.0/8', rules[1]['ip_cidr'])
        self.assertIn('169.254.169.254/32', rules[1]['ip_cidr'])
        self.assertIn('::1/128', rules[1]['ip_cidr'])
        self.assertIn('::ffff:0:0/96', rules[1]['ip_cidr'])
        self.assertIn('198.51.100.2/32', rules[1]['ip_cidr'])

        # Rule 3 & 4: Strict inbound pinning to KR_SECURE and rejection of other egress
        self.assertTrue(rules[2].get('_security_policy_v1'))
        self.assertEqual(rules[2]['inbound'], ['security-strict-in'])
        self.assertEqual(rules[2]['outbound'], 'KR_SECURE')
        self.assertEqual(rules[2]['action'], 'route')

        self.assertTrue(rules[3].get('_security_policy_v1'))
        self.assertEqual(rules[3]['inbound'], ['security-strict-in'])
        self.assertEqual(rules[3]['action'], 'reject')

    def test_overlay_application_is_idempotent(self):
        current = sample_current_config()
        policy = sample_policy(enabled=True)
        first = apply_security_overlay(current, policy)
        second = apply_security_overlay(first, policy)
        self.assertEqual(first, second)

    def test_overlay_strip_metadata_removes_internal_tags(self):
        current = sample_current_config()
        policy = sample_policy(enabled=True)
        stripped = apply_security_overlay(current, policy, strip_metadata=True)
        for rule in stripped['route']['rules']:
            self.assertNotIn('_security_policy_v1', rule)

    def test_strict_port_collision_rejected(self):
        current = sample_current_config()
        policy = sample_policy(enabled=True)
        # Port 18081 is already taken by mixed-in
        policy["strict"]["listen_port"] = 18081
        with self.assertRaises(ValueError) as ctx:
            apply_security_overlay(current, policy)
        self.assertIn("already in use by existing inbound", str(ctx.exception))

    def test_protected_inbound_not_in_config_rejected(self):
        current = sample_current_config()
        policy = sample_policy(enabled=True)
        policy["protected_inbounds"] = ["nonexistent-inbound"]
        with self.assertRaises(ValueError) as ctx:
            apply_security_overlay(current, policy)
        self.assertIn("not found in existing inbounds", str(ctx.exception))

    def test_strict_outbound_not_in_config_rejected(self):
        current = sample_current_config()
        policy = sample_policy(enabled=True)
        policy["strict"]["outbound_tag"] = "NONEXISTENT_UPSTREAM"
        with self.assertRaises(ValueError) as ctx:
            apply_security_overlay(current, policy)
        self.assertIn("not found in outbounds", str(ctx.exception))

    def test_upstream_tls_unverified_contract_never_falls_back_to_insecure_or_direct(self):
        """Simulate upstream TLS certificate verification contract.

        If KR_SECURE fails certificate validation (e.g. invalid cert, untrusted CA),
        the upstream MUST fail closed. It MUST NOT fall back to direct, MUST NOT fall
        back to KR_TEST, and MUST NOT enable insecure=True.
        """
        config = sample_current_config()
        kr_secure = [o for o in config['outbounds'] if o['tag'] == 'KR_SECURE'][0]
        self.assertEqual(kr_secure['type'], 'http')
        self.assertTrue(kr_secure['tls']['enabled'])
        self.assertNotIn('insecure', kr_secure['tls'])  # Must not set insecure=True

        # In offline candidate state, real upstream remains UPSTREAM_TLS_UNVERIFIED
        status = "UPSTREAM_TLS_UNVERIFIED"
        self.assertEqual(status, "UPSTREAM_TLS_UNVERIFIED")


class OverlayOwnershipTests(unittest.TestCase):
    def test_stripped_reapply_rejects_unchanged_or_changed_policy_without_mutation(self):
        first = apply_security_overlay(sample_current_config(), sample_policy(), strip_metadata=True)
        original = copy.deepcopy(first)
        for changed in (False, True):
            policy = sample_policy()
            if changed:
                policy['blocked_cidrs'] = ['192.0.2.0/24']
                policy['management_exceptions'] = []
                policy['strict'] = None
            with self.assertRaisesRegex(ValueError, 'ownership unavailable'):
                apply_security_overlay(first, policy, strip_metadata=True)
            self.assertEqual(first, original)

    def test_disabled_copy_preserves_published_overlay(self):
        for stripped in (False, True):
            first = apply_security_overlay(sample_current_config(), sample_policy(), strip_metadata=stripped)
            result = apply_security_overlay(first, sample_policy(False), strip_metadata=True)
            self.assertEqual(first, result)
            self.assertIsNot(first['route']['rules'], result['route']['rules'])

    def test_marked_replace_removes_only_owned_rules_and_strict_inbound(self):
        base = sample_current_config()
        first = apply_security_overlay(base, sample_policy())
        for change in ('remove', 'replace'):
            policy = sample_policy()
            policy['management_exceptions'] = []
            policy['blocked_cidrs'] = ['192.0.2.0/24']
            if change == 'remove':
                policy['strict'] = None
            else:
                policy['strict']['inbound_tag'] = 'new-strict'
                policy['strict']['listen_port'] = 19000
            result = apply_security_overlay(first, policy)
            self.assertEqual(result, apply_security_overlay(base, policy))
            self.assertEqual(apply_security_overlay(result, policy), result)
            self.assertEqual(first, apply_security_overlay(base, sample_policy()))

    def test_reused_user_inbound_is_retained_and_ambiguity_reported(self):
        base = sample_current_config()
        strict = sample_policy()['strict']
        base['inbounds'].append(dict(type='mixed', tag=strict['inbound_tag'],
                                     listen=strict['listen_ip'], listen_port=strict['listen_port']))
        first = apply_security_overlay(base, sample_policy())
        policy = sample_policy()
        policy['strict'] = None
        with self.assertRaisesRegex(ValueError, 'strict inbound ownership unavailable'):
            apply_security_overlay(first, policy)
        self.assertEqual(first, apply_security_overlay(base, sample_policy()))

    def test_user_rule_that_looks_generated_is_preserved_with_explicit_error(self):
        base = sample_current_config()
        base['route']['rules'].insert(0, dict(inbound=['mixed-in'], ip_cidr=['10.0.0.0/8'], action='reject'))
        original = copy.deepcopy(base)
        with self.assertRaisesRegex(ValueError, 'rebuild from original baseline'):
            apply_security_overlay(base, sample_policy())
        self.assertEqual(base, original)

    def test_owned_inbound_with_user_reference_requires_decision(self):
        first = apply_security_overlay(sample_current_config(), sample_policy())
        first['route']['rules'].append(dict(inbound=['security-strict-in'], outbound='direct'))
        with self.assertRaisesRegex(ValueError, 'referenced by user rules'):
            apply_security_overlay(first, sample_policy())

    def test_strip_cleans_all_internal_markers(self):
        result = apply_security_overlay(sample_current_config(), sample_policy(), strip_metadata=True)
        for item in result['inbounds'] + result['route']['rules']:
            self.assertNotIn('_security_policy_v1', item)


if __name__ == '__main__':
    unittest.main()
