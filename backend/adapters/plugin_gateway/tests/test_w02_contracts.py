"""Cross-runtime contract tests for V17P-W02 (SEAM-V17P, Python).

Validates frozen `CONTRACT_VERSION = "v17p-plugin-contract/1"` across:
- PluginDescriptor & DSH-aligned SourceRef/Capability/CredentialRef/UiEntry
- Lifecycle state machines, InstallPlan, ApplyResult, ReadinessEvidence
- Authority mapping onto Mimi HostIdentity & HOST_BINDING_FIELDS stripping
- Authenticated Local IPC (v17p-ipc/1, HMAC handshake, 1 MiB cap, allowlist, 15 error codes)
- Results (capability/v1), mimi-ui/1 events, Confined MCP Apps bridge
- Canonical Store Layout (<state_root>/plugins/state.json & subdirs; zero second SQLite)
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import unittest

from adapters.capability_contracts.models import (
    CAPABILITY_STATUSES,
    CapabilityResult,
    HOST_BINDING_FIELDS,
    PROTOCOL_VERSION as CAPABILITY_PROTOCOL_VERSION,
)
from adapters.plugin_gateway.contracts import (
    ALLOWED_IPC_METHODS,
    ApplyResult,
    CANONICAL_SUBDIRS,
    CONTRACT_VERSION,
    CapabilityGrant,
    ERROR_CODES,
    ERROR_TABLE,
    FIXTURES_PATH,
    HostIdentityRef,
    IPC_PROTOCOL_VERSION,
    InstallPlan,
    IpcRequest,
    IpcResponse,
    MAX_PAYLOAD_BYTES,
    MCP_APP_BRIDGE_METHODS,
    MCP_APP_PROTOCOL_VERSION,
    MIMI_UI_CONTRACT,
    McpAppBridgeMessage,
    McpAppScope,
    PACKAGE_STATES,
    PLUGIN_HOST_BINDING_FIELDS,
    PluginCapabilityBinding,
    PluginContractError,
    PluginDescriptor,
    PluginInvocationResult,
    PluginStoreLayout,
    PluginUiEvent,
    PROJECTION_FLAGS,
    RUNTIME_STATES,
    ReadinessEvidence,
    STORE_SCHEMA_VERSION,
    assert_no_model_authority_claims,
    assert_no_second_sqlite_db,
    assert_runtime_state_consistent,
    authorize_invocation,
    compute_handshake_mac,
    decode_ipc_frame,
    encode_ipc_frame,
    evaluate_readiness,
    load_fixtures,
    make_error_envelope,
    sanitize_error_message,
    strip_plugin_model_bindings,
    validate_activation_approval,
    validate_error_envelope,
    validate_ipc_message,
    validate_mcp_app_bridge_message,
    validate_package_transition,
    validate_plan_for_apply,
    validate_plugin_descriptor,
    validate_runtime_transition,
    validate_state_store_document,
    verify_handshake_mac,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
JS_FIXTURES_PATH = REPO_ROOT / "runtime" / "plugin-host" / "contracts" / "fixtures.json"


class SeamFreezeMetadataTests(unittest.TestCase):
    def test_frozen_versions_and_byte_identical_cross_runtime_fixtures(self):
        self.assertEqual(CONTRACT_VERSION, "v17p-plugin-contract/1")
        self.assertEqual(IPC_PROTOCOL_VERSION, "v17p-ipc/1")
        self.assertEqual(MCP_APP_PROTOCOL_VERSION, "v17p-mcp-app/1")
        self.assertEqual(STORE_SCHEMA_VERSION, "v17p-plugin-store/1")
        self.assertEqual(MIMI_UI_CONTRACT, "mimi-ui/1")
        self.assertEqual(CAPABILITY_PROTOCOL_VERSION, "capability/v1")
        self.assertTrue(JS_FIXTURES_PATH.is_file())
        self.assertFalse(FIXTURES_PATH.is_symlink())
        self.assertFalse(JS_FIXTURES_PATH.is_symlink())
        self.assertEqual(FIXTURES_PATH.read_bytes(), JS_FIXTURES_PATH.read_bytes())

    def test_canonical_error_table_and_secret_sanitization(self):
        expected_codes = {
            "E_BAD_MANIFEST",
            "E_UNSUPPORTED",
            "E_NOT_INSTALLED",
            "E_STALE_GENERATION",
            "E_GRANT_DENIED",
            "E_GRANT_REVOKED",
            "E_AUTH_REQUIRED",
            "E_AUTH_EXPIRED",
            "E_DEP_BUILD_FAILED",
            "E_HEALTH_FAILED",
            "E_DEADLINE",
            "E_CANCELLED",
            "E_TRANSPORT_FAILURE",
            "E_UNKNOWN_SIDE_EFFECT",
            "E_OS_ISOLATION_UNAVAILABLE",
        }
        self.assertEqual(ERROR_CODES, expected_codes)
        self.assertEqual(len(ERROR_TABLE), 15)
        for code in expected_codes:
            env = make_error_envelope(code)
            validated = validate_error_envelope(env)
            self.assertEqual(validated["code"], code)

        # Secret redaction on error messages & details
        synth_ghp = "ghp_" + ("A" * 20)
        synth_sk = "sk-" + ("fixture9876543210")
        synth_pem = "-----BEGIN " + "PRIVATE KEY-----"
        raw_msg = f"Auth failed with Bearer super_secret_tok_999 {synth_ghp} {synth_sk} {synth_pem}"
        clean = sanitize_error_message(raw_msg)
        self.assertNotIn("super_secret_tok_999", clean)
        self.assertNotIn(synth_ghp, clean)
        self.assertNotIn(synth_sk, clean)
        self.assertNotIn(synth_pem, clean)
        err = PluginContractError(
            "E_AUTH_REQUIRED",
            raw_msg,
            details={"access_token": "leak", "safe_reason": "expired"},
        )
        self.assertNotIn("access_token", err.to_dict()["details"])
        self.assertEqual(err.to_dict()["details"]["safe_reason"], "expired")


class ManifestContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = load_fixtures()

    def test_valid_descriptors_pass_and_round_trip(self):
        for case in self.fixtures["valid_descriptors"]:
            with self.subTest(case=case["name"]):
                desc = validate_plugin_descriptor(case["payload"])
                self.assertIsInstance(desc, PluginDescriptor)
                reparsed = validate_plugin_descriptor(desc.to_dict())
                self.assertEqual(reparsed, desc)

    def test_invalid_descriptors_fail_closed_with_exact_error_code(self):
        for case in self.fixtures["invalid_descriptors"]:
            with self.subTest(case=case["name"]):
                with self.assertRaises(PluginContractError) as ctx:
                    validate_plugin_descriptor(case["payload"])
                self.assertEqual(ctx.exception.code, case["expected_error"])

    def test_dynamic_secret_patterns_and_prototype_keys_rejected(self):
        base = copy.deepcopy(self.fixtures["valid_descriptors"][0]["payload"])
        # Dynamic secret literals
        for bad_val in (
            "ghp_" + ("z" * 24),
            "sk-" + ("synthetic0123456789"),
            "-----BEGIN " + "PRIVATE KEY-----",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk1234567890",
        ):
            payload = copy.deepcopy(base)
            payload["declarative_config"]["note"] = bad_val
            with self.assertRaises(PluginContractError) as ctx:
                validate_plugin_descriptor(payload)
            self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

        # Prototype pollution key
        proto_payload = copy.deepcopy(base)
        proto_payload["declarative_config"]["__proto__"] = {"polluted": True}
        with self.assertRaises(PluginContractError) as ctx:
            validate_plugin_descriptor(proto_payload)
        self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")


class LifecycleContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = load_fixtures()
        cls.lc = cls.fixtures["lifecycle_cases"]

    def test_state_sets_and_transitions(self):
        self.assertEqual(PACKAGE_STATES, frozenset(("absent", "staged", "installed_disabled", "removing")))
        self.assertEqual(
            RUNTIME_STATES,
            frozenset(("stopped", "starting", "auth_required", "ready", "degraded", "stopping", "failed", "unknown")),
        )
        self.assertEqual(PROJECTION_FLAGS, frozenset(("incompatible", "revoked")))

        for cur, nxt in self.lc["valid_package_transitions"]:
            self.assertTrue(validate_package_transition(cur, nxt))
        for cur, nxt in self.lc["invalid_package_transitions"]:
            with self.assertRaises(PluginContractError) as ctx:
                validate_package_transition(cur, nxt)
            self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

        for cur, nxt in self.lc["valid_runtime_transitions"]:
            self.assertTrue(validate_runtime_transition(cur, nxt))
        for cur, nxt in self.lc["invalid_runtime_transitions"]:
            with self.assertRaises(PluginContractError) as ctx:
                validate_runtime_transition(cur, nxt)
            self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

    def test_install_plan_approvals_generation_fencing_and_apply_result(self):
        plan_ok = InstallPlan.from_dict(self.lc["install_plans"]["valid_no_build"])
        validate_plan_for_apply(plan_ok, current_generation=0)

        # Stale generation rejected
        with self.assertRaises(PluginContractError) as ctx:
            validate_plan_for_apply(plan_ok, current_generation=1)
        self.assertEqual(ctx.exception.code, "E_STALE_GENERATION")

        # Separate grant_approved required for activation even when install_approved=True
        with self.assertRaises(PluginContractError) as ctx:
            validate_activation_approval(plan_ok)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # Build script approval strictly distinct from install_approved
        plan_build = InstallPlan.from_dict(self.lc["install_plans"]["build_script_unapproved"])
        with self.assertRaises(PluginContractError) as ctx:
            validate_plan_for_apply(plan_build, current_generation=0)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # Tampered plan_digest fails closed
        tampered = copy.deepcopy(self.lc["install_plans"]["valid_no_build"])
        tampered["plan_digest"] = "sha256:" + ("0" * 64)
        with self.assertRaises(PluginContractError) as ctx:
            InstallPlan.from_dict(tampered)
        self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

        # Valid ApplyResult for fresh install
        res = ApplyResult.from_dict(self.lc["valid_apply_install_result"])
        self.assertEqual(res.package_state, "installed_disabled")
        self.assertEqual(res.runtime_state, "stopped")

        # Fresh install claiming READY fails closed
        bad_res = copy.deepcopy(self.lc["valid_apply_install_result"])
        bad_res["runtime_state"] = "ready"
        with self.assertRaises(PluginContractError) as ctx:
            ApplyResult.from_dict(bad_res)
        self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

    def test_readiness_strict_gates(self):
        good = ReadinessEvidence.from_dict(self.lc["readiness"]["valid_ready"])
        self.assertEqual(evaluate_readiness(good), (True, None))
        assert_runtime_state_consistent("ready", good)

        for case in self.lc["readiness"]["invalid_ready_cases"]:
            with self.subTest(case=case["name"]):
                ev = ReadinessEvidence.from_dict(case["evidence"])
                is_ready, err_code = evaluate_readiness(ev)
                self.assertFalse(is_ready)
                self.assertEqual(err_code, case["expected_error"])
                with self.assertRaises(PluginContractError) as ctx:
                    assert_runtime_state_consistent("ready", ev)
                self.assertEqual(ctx.exception.code, case["expected_error"])


class AuthorityContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ac = load_fixtures()["authority_cases"]

    def test_host_identity_core_parity_and_binding_stripping(self):
        self.assertTrue(HOST_BINDING_FIELDS <= PLUGIN_HOST_BINDING_FIELDS)
        hi = HostIdentityRef.from_dict(self.ac["current_host_identity"])
        core_hi = hi.to_core_host_identity()
        self.assertEqual(HostIdentityRef.from_core_host_identity(core_hi), hi)

        cleaned = strip_plugin_model_bindings(self.ac["model_supplied_dirty_args"])
        self.assertEqual(cleaned, self.ac["model_supplied_clean_expected"])

        with self.assertRaises(PluginContractError) as ctx:
            assert_no_model_authority_claims(self.ac["model_supplied_dirty_args"])
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")
        assert_no_model_authority_claims(cleaned)

    def test_authorization_alias_collision_revocation_expiry_and_aba_fencing(self):
        current_hi = HostIdentityRef.from_dict(self.ac["current_host_identity"])
        binding = PluginCapabilityBinding.from_dict(self.ac["valid_binding"])
        colliding = PluginCapabilityBinding.from_dict(self.ac["colliding_alias_binding"])
        grant = CapabilityGrant.from_dict(self.ac["valid_grant"])

        # Valid invocation passes
        key = authorize_invocation(
            binding,
            grant,
            current_host_identity=current_hi,
            current_installation_generation=2,
            now="2026-11-27T01:00:00Z",
        )
        self.assertEqual(key, binding.authority_key())

        # Same display_alias ("Search") NEVER carries authority for another raw server/tool
        self.assertEqual(binding.display_alias, colliding.display_alias)
        self.assertNotEqual(binding.authority_key(), colliding.authority_key())
        with self.assertRaises(PluginContractError) as ctx:
            authorize_invocation(
                colliding,
                grant,
                current_host_identity=current_hi,
                current_installation_generation=2,
                now="2026-11-27T01:00:00Z",
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # ABA host generation fencing
        next_host = HostIdentityRef(
            principal=current_hi.principal,
            profile=current_hi.profile,
            account=current_hi.account,
            task_scope=current_hi.task_scope,
            generation=4,
        )
        with self.assertRaises(PluginContractError) as ctx:
            authorize_invocation(
                binding,
                grant,
                current_host_identity=next_host,
                current_installation_generation=2,
                now="2026-11-27T01:00:00Z",
            )
        self.assertEqual(ctx.exception.code, "E_STALE_GENERATION")

        # Stale installation generation
        with self.assertRaises(PluginContractError) as ctx:
            authorize_invocation(
                binding,
                grant,
                current_host_identity=current_hi,
                current_installation_generation=3,
                now="2026-11-27T01:00:00Z",
            )
        self.assertEqual(ctx.exception.code, "E_STALE_GENERATION")

        # Cross-principal denial
        other_user = HostIdentityRef(
            principal="user:mallory",
            profile=current_hi.profile,
            account=current_hi.account,
            task_scope=current_hi.task_scope,
            generation=current_hi.generation,
        )
        with self.assertRaises(PluginContractError) as ctx:
            authorize_invocation(
                binding,
                grant,
                current_host_identity=other_user,
                current_installation_generation=2,
                now="2026-11-27T01:00:00Z",
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # Revoked grant
        revoked_data = copy.deepcopy(self.ac["valid_grant"])
        revoked_data["revoked"] = True
        with self.assertRaises(PluginContractError) as ctx:
            authorize_invocation(
                binding,
                CapabilityGrant.from_dict(revoked_data),
                current_host_identity=current_hi,
                current_installation_generation=2,
                now="2026-11-27T01:00:00Z",
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_REVOKED")

        # Expired grant
        with self.assertRaises(PluginContractError) as ctx:
            authorize_invocation(
                binding,
                grant,
                current_host_identity=current_hi,
                current_installation_generation=2,
                now="2026-11-27T03:00:00Z",
            )
        self.assertEqual(ctx.exception.code, "E_AUTH_EXPIRED")


class IpcContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ic = load_fixtures()["ipc_cases"]

    def test_handshake_mac_verification_and_valid_requests(self):
        token = self.ic["session_token"]
        hs = IpcRequest.from_dict(self.ic["valid_handshake"])
        computed = compute_handshake_mac(
            token,
            protocol_version=hs.protocol_version,
            peer_id=hs.params["peer_id"],
            nonce=hs.params["nonce"],
            timestamp_ms=hs.params["timestamp_ms"],
        )
        self.assertEqual(computed, hs.params["mac"])
        self.assertTrue(
            verify_handshake_mac(
                token,
                hs.params["mac"],
                protocol_version=hs.protocol_version,
                peer_id=hs.params["peer_id"],
                nonce=hs.params["nonce"],
                timestamp_ms=hs.params["timestamp_ms"],
            )
        )

        # Bad MAC fails closed
        with self.assertRaises(PluginContractError) as ctx:
            verify_handshake_mac(
                token,
                "0" * 64,
                protocol_version=hs.protocol_version,
                peer_id=hs.params["peer_id"],
                nonce=hs.params["nonce"],
                timestamp_ms=hs.params["timestamp_ms"],
            )
        self.assertEqual(ctx.exception.code, "E_AUTH_REQUIRED")

        # Valid requests round-trip through framing
        for raw in self.ic["valid_requests"]:
            req = IpcRequest.from_dict(raw)
            self.assertIn(req.method, ALLOWED_IPC_METHODS)
            frame = encode_ipc_frame(req)
            decoded = decode_ipc_frame(frame)
            self.assertEqual(decoded, req)

    def test_invalid_ipc_requests_and_payload_bound(self):
        for case in self.ic["invalid_requests"]:
            with self.subTest(case=case["name"]):
                with self.assertRaises(PluginContractError) as ctx:
                    validate_ipc_message(case["payload"])
                self.assertEqual(ctx.exception.code, case["expected_error"])

        # Oversized frame > 1 MiB fails closed BEFORE JSON parse
        oversized = b'{"jsonrpc":"2.0","pad":"' + (b"x" * (MAX_PAYLOAD_BYTES + 16)) + b'"}'
        with self.assertRaises(PluginContractError) as ctx:
            decode_ipc_frame(oversized)
        self.assertEqual(ctx.exception.code, "E_TRANSPORT_FAILURE")

        # Valid sanitized error response
        err_resp = IpcResponse.from_dict({
            "jsonrpc": "2.0",
            "protocol_version": IPC_PROTOCOL_VERSION,
            "id": "req-err-1",
            "error": PluginContractError("E_OS_ISOLATION_UNAVAILABLE").to_rpc_error(),
        })
        self.assertEqual(decode_ipc_frame(encode_ipc_frame(err_resp)), err_resp)


class EventsAndMcpAppsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ec = load_fixtures()["event_and_mcp_app_cases"]

    def test_invocation_results_map_to_capability_v1(self):
        for raw in self.ec["valid_invocation_results"]:
            res = PluginInvocationResult.from_dict(raw)
            cap = res.to_capability_result()
            self.assertIsInstance(cap, CapabilityResult)
            self.assertIn(cap.status, CAPABILITY_STATUSES)

        for case in self.ec["invalid_invocation_results"]:
            with self.subTest(case=case["name"]):
                with self.assertRaises(PluginContractError) as ctx:
                    PluginInvocationResult.from_dict(case["payload"])
                self.assertEqual(ctx.exception.code, case["expected_error"])

    def test_mimi_ui_event_fields_and_redaction(self):
        ev = PluginUiEvent.from_dict(self.ec["valid_ui_event"])
        frame = ev.to_mimi_ui_frame()
        self.assertEqual(frame["contract"], MIMI_UI_CONTRACT)
        for field in ("session_id", "run_id", "activity_id", "plugin_id", "version", "tool_name", "generation"):
            self.assertIn(field, frame)
        self.assertNotIn("access_token", frame["payload"])
        self.assertNotIn("raw_reasoning", frame["payload"])

    def test_mcp_apps_bridge_valid_and_adversarial(self):
        scope = McpAppScope(**self.ec["mcp_app_scope"])
        for raw in self.ec["valid_mcp_app_messages"]:
            msg = validate_mcp_app_bridge_message(raw, expected_scope=scope)
            self.assertIsInstance(msg, McpAppBridgeMessage)
            self.assertIn(msg.method, MCP_APP_BRIDGE_METHODS)

        for case in self.ec["invalid_mcp_app_messages"]:
            with self.subTest(case=case["name"]):
                with self.assertRaises(PluginContractError) as ctx:
                    validate_mcp_app_bridge_message(case["payload"], expected_scope=scope)
                self.assertEqual(ctx.exception.code, case["expected_error"])

        # Bridge disposal invalidates subsequent messages
        with self.assertRaises(PluginContractError) as ctx:
            validate_mcp_app_bridge_message(
                self.ec["valid_mcp_app_messages"][1],
                expected_scope=scope,
                disposed=True,
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_REVOKED")


class StoreLayoutContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = load_fixtures()["store_layout_cases"]

    def test_canonical_layout_containment_and_no_second_sqlite(self):
        layout = PluginStoreLayout(Path("/var/lib/mimi-state"))
        self.assertEqual(layout.state_file, Path("/var/lib/mimi-state/plugins/state.json"))
        self.assertEqual(
            tuple(d.name for d in layout.canonical_directories()),
            CANONICAL_SUBDIRS,
        )
        self.assertEqual(
            layout.package_dir("acme.mcp-weather", "1.2.3"),
            Path("/var/lib/mimi-state/plugins/packages/acme.mcp-weather/1.2.3"),
        )
        self.assertEqual(
            layout.domain_dir_for("mimi.blueprint"),
            Path("/var/lib/mimi-state/plugins/domain/mimi.blueprint"),
        )

        # Path traversal fails closed
        with self.assertRaises(PluginContractError) as ctx:
            layout.package_dir("../evil", "1.0.0")
        self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

        with self.assertRaises(PluginContractError) as ctx:
            layout.resolve_contained_path("cache", "..", "secret")
        self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

        # Second SQLite DB forbidden
        for db_name in ("plugins.sqlite3", "state.sqlite", "cache.db"):
            with self.assertRaises(PluginContractError) as ctx:
                assert_no_second_sqlite_db(db_name)
            self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")
            with self.assertRaises(PluginContractError) as ctx:
                layout.resolve_contained_path("domain", db_name)
            self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")

        # Valid state.json passes; persisted runtime_state='ready' rejected
        validated = validate_state_store_document(self.sc["valid_state_document"])
        self.assertEqual(validated["schema_version"], STORE_SCHEMA_VERSION)
        with self.assertRaises(PluginContractError) as ctx:
            validate_state_store_document(self.sc["invalid_state_with_runtime_ready"])
        self.assertEqual(ctx.exception.code, "E_BAD_MANIFEST")


if __name__ == "__main__":
    unittest.main()
