"""Tests for egress_guard.py in AssistHub.

Tests contract validation for EgressBindingV1 and pure rendering of nftables ruleset.
Refuses root UID 0, refuses unconfirmed UID scope, refuses domain names, refuses flush ruleset.
"""
import unittest

from egress_guard import (
    render_guard,
    render_unload_guard,
    validate_egress_binding,
    validate_endpoint,
)
from security_policy import DEFAULT_SECURITY_POLICY


class TestEgressGuardValidation(unittest.TestCase):
    def setUp(self):
        self.valid_binding = {
            "version": 1,
            "uid": 1002,
            "uid_scope_confirmed": True,
            "proxy_endpoints": [
                {"ip": "127.0.0.1", "port": 18084, "protocol": "tcp"}
            ],
            "internal_endpoints": [],
        }

    def test_valid_binding_passes(self):
        validate_egress_binding(self.valid_binding)

    def test_valid_binding_with_internal_and_ipv6(self):
        binding = dict(self.valid_binding)
        binding["internal_endpoints"] = [
            {"ip": "::1", "port": 8080, "protocol": "tcp"},
            {"ip": "10.0.0.1", "port": 53, "protocol": "udp"},
        ]
        validate_egress_binding(binding)

    def test_reject_non_dict(self):
        with self.assertRaises(ValueError) as ctx:
            validate_egress_binding("not_a_dict")
        self.assertIn("must be a dictionary", str(ctx.exception))

    def test_reject_unsupported_version(self):
        binding = dict(self.valid_binding, version=2)
        with self.assertRaises(ValueError) as ctx:
            validate_egress_binding(binding)
        self.assertIn("unsupported egress binding version", str(ctx.exception))

    def test_reject_missing_required_keys(self):
        binding = dict(self.valid_binding)
        del binding["uid"]
        with self.assertRaises(ValueError) as ctx:
            validate_egress_binding(binding)
        self.assertIn("missing required egress binding keys", str(ctx.exception))

    def test_reject_extra_keys(self):
        binding = dict(self.valid_binding, extra_field="foo")
        with self.assertRaises(ValueError) as ctx:
            validate_egress_binding(binding)
        self.assertIn("unrecognized egress binding keys", str(ctx.exception))

    def test_refuse_root_uid_0(self):
        binding = dict(self.valid_binding, uid=0)
        with self.assertRaises(ValueError) as ctx:
            validate_egress_binding(binding)
        self.assertIn("refuse root UID 0", str(ctx.exception))

    def test_refuse_negative_or_non_int_uid(self):
        for bad_uid in [-5, 0, "1002", 1002.5]:
            binding = dict(self.valid_binding, uid=bad_uid)
            with self.assertRaises(ValueError):
                validate_egress_binding(binding)

    def test_refuse_unconfirmed_uid_scope(self):
        for bad_flag in [False, None, "True", 1]:
            binding = dict(self.valid_binding, uid_scope_confirmed=bad_flag)
            with self.assertRaises(ValueError) as ctx:
                validate_egress_binding(binding)
            self.assertIn("uid_scope_confirmed must be explicitly True", str(ctx.exception))

    def test_refuse_empty_proxy_endpoints(self):
        binding = dict(self.valid_binding, proxy_endpoints=[])
        with self.assertRaises(ValueError) as ctx:
            validate_egress_binding(binding)
        self.assertIn("proxy_endpoints must be a non-empty list", str(ctx.exception))

    def test_refuse_invalid_endpoints(self):
        # Missing port
        with self.assertRaises(ValueError) as ctx:
            validate_endpoint({"ip": "127.0.0.1", "protocol": "tcp"}, 0, "proxy")
        self.assertIn("missing keys", str(ctx.exception))

        # Extra key
        with self.assertRaises(ValueError) as ctx:
            validate_endpoint({"ip": "127.0.0.1", "port": 80, "protocol": "tcp", "extra": 1}, 0, "proxy")
        self.assertIn("unrecognized keys", str(ctx.exception))

        # Port out of range
        for bad_port in [0, 65536, -1, "80"]:
            with self.assertRaises(ValueError):
                validate_endpoint({"ip": "127.0.0.1", "port": bad_port, "protocol": "tcp"}, 0, "proxy")

        # Invalid IP (domain name instead of IP)
        with self.assertRaises(ValueError) as ctx:
            validate_endpoint({"ip": "localhost", "port": 18084, "protocol": "tcp"}, 0, "proxy")
        self.assertIn("not a valid single IP", str(ctx.exception))

        # Invalid CIDR (network rather than single IP)
        with self.assertRaises(ValueError) as ctx:
            validate_endpoint({"ip": "192.168.1.0/24", "port": 18084, "protocol": "tcp"}, 0, "proxy")
        self.assertIn("not a valid single IP", str(ctx.exception))

        # Unsupported protocol
        for bad_proto in ["icmp", "http", ""]:
            with self.assertRaises(ValueError):
                validate_endpoint({"ip": "127.0.0.1", "port": 80, "protocol": bad_proto}, 0, "proxy")


class TestRenderGuard(unittest.TestCase):
    def setUp(self):
        self.policy = dict(DEFAULT_SECURITY_POLICY)
        self.binding = {
            "version": 1,
            "uid": 1002,
            "uid_scope_confirmed": True,
            "proxy_endpoints": [
                {"ip": "127.0.0.1", "port": 18084, "protocol": "tcp"}
            ],
            "internal_endpoints": [
                {"ip": "10.0.0.5", "port": 9000, "protocol": "tcp"},
                {"ip": "::1", "port": 5353, "protocol": "udp"},
            ],
        }

    def test_render_guard_output_structure(self):
        rules = render_guard(self.policy, self.binding)
        self.assertIsInstance(rules, str)

        # Must NOT contain flush ruleset
        self.assertNotIn("flush ruleset", rules)

        # Must define scoped table
        self.assertIn("table inet assisthub_security {", rules)
        self.assertIn("chain output {", rules)
        self.assertIn("type filter hook output priority 0; policy accept;", rules)

        # UID filtering
        self.assertIn("meta skuid != 1002 accept", rules)
        # DESIGN invariant 7 and IMPLEMENTATION S2.2 cover existing flows.
        # A target-UID state-only accept would bypass current endpoint binding.
        self.assertNotIn("ct state established,related accept", rules)

        # Proxy endpoints
        self.assertIn("meta l4proto tcp ip daddr 127.0.0.1 tcp dport 18084 accept", rules)

        # Internal endpoints (IPv4 and IPv6)
        self.assertIn("meta l4proto tcp ip daddr 10.0.0.5 tcp dport 9000 accept", rules)
        self.assertIn("meta l4proto udp ip6 daddr ::1 udp dport 5353 accept", rules)

        # Drop and log
        self.assertIn("log prefix \"[assisthub-egress-blocked] \" group 0", rules)
        self.assertIn("drop", rules)

    def test_endpoint_binding_applies_to_every_connection_state(self):
        rules = render_guard(self.policy, self.binding)
        self.assertNotIn('ct state', rules)
        self.assertLess(rules.index('meta skuid != 1002 accept'), rules.index('meta l4proto'))
        self.assertLess(rules.index('ip6 daddr ::1 udp dport 5353 accept'), rules.index('        drop'))
        self.assertEqual(sum(line.endswith(' accept') for line in rules.splitlines()), 4)  # UID fast path + three exact endpoints
        self.assertEqual(rules.count('        drop'), 1)
        changed = dict(self.binding, proxy_endpoints=[dict(ip='::1', port=18085, protocol='tcp')])
        replaced = render_guard(self.policy, changed)
        self.assertNotIn('127.0.0.1 tcp dport 18084 accept', replaced)
        self.assertIn('meta l4proto tcp ip6 daddr ::1 tcp dport 18085 accept', replaced)
        self.assertIn('meta l4proto tcp ip daddr 10.0.0.5 tcp dport 9000 accept', replaced)
        self.assertNotIn('flush ruleset', replaced)

    def test_render_unload_guard(self):
        unload = render_unload_guard()
        self.assertIsInstance(unload, str)
        self.assertNotIn("flush ruleset", unload)
        self.assertIn("table inet assisthub_security {", unload)
        self.assertIn("delete table inet assisthub_security", unload)


if __name__ == "__main__":
    unittest.main()
