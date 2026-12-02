"""MC01 + MC04 + MC05 Tests: Mac Confidential Probes, Lima/OS Isolation, & MLX Egress Policy."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.security.os_isolation import (
    IsolationPolicy,
    audit_cross_profile_isolation,
    compile_seatbelt_profile,
)
from deploy.mimi_cli.mac_confidential import (
    EGRESS_EXTERNAL_API,
    EGRESS_LOCAL_MLX,
    EGRESS_MCP_EXTERNAL,
    InferenceEgressPolicy,
    MLXAvailabilityProbe,
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_UNVERIFIED,
    classify_security_tier,
    probe_mac_security,
    probe_mlx_availability,
)
from deploy.mimi_cli.mimi_environment import (
    EnvironmentBinding,
    EnvironmentIsolationError,
    EnvironmentRegistry,
    audit_environment_isolation,
)
from deploy.mimi_cli.mimi_vm_runtime import (
    MimiVMRuntime,
    inspect_lima_instance_config,
    verify_cross_profile_vm_isolation,
)


def _cp(rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


class MC01MacConfidentialProbeTests(unittest.TestCase):
    def test_live_host_probe_and_honest_classification(self):
        probe = probe_mac_security()
        self.assertEqual(probe.os_name, "darwin")
        self.assertEqual(probe.arch, "arm64")
        self.assertIsNotNone(probe.os_version)
        self.assertIs(probe.sip_enabled, True)
        self.assertIs(probe.ssv_sealed, True)
        self.assertIs(probe.hv_support, True)
        # Live Mac mini currently has FileVault Off, so must NOT falsely claim MAC_LOCAL_CONFIDENTIAL
        tier = classify_security_tier(probe, host_kind="mac_local")
        self.assertFalse(tier.is_hardware_cvm)
        if probe.filevault_enabled is False:
            self.assertEqual(tier.tier, TIER_UNVERIFIED)
            self.assertIn("filevault_off", tier.missing_or_unproven)
        else:
            self.assertEqual(tier.tier, TIER_MAC_LOCAL_CONFIDENTIAL)

    def test_mocked_full_mac_controls_yield_mac_local_confidential(self):
        def runner(argv, **_kwargs):
            cmd = " ".join(argv)
            if cmd == "uname -m":
                return _cp(0, "arm64\n")
            if cmd == "sw_vers":
                return _cp(0, "ProductName:\tmacOS\nProductVersion:\t15.3\nBuildVersion:\t24D60\n")
            if cmd == "fdesetup status":
                return _cp(0, "FileVault is On.\n")
            if cmd == "csrutil status":
                return _cp(0, "System Integrity Protection status: enabled.\n")
            if cmd == "sysctl -n kern.hv_support":
                return _cp(0, "1\n")
            if "SPHardwareDataType" in cmd:
                return _cp(0, "Model Name: Mac mini\nModel Identifier: Mac18,5\nChip: Apple M6\nMemory: 16 GB\n")
            if "diskutil apfs list" in cmd:
                return _cp(0, "Snapshot Mount Point: /\nSnapshot Sealed: Yes\nFileVault: Yes\n")
            if "codesign" in cmd:
                return _cp(0, "", "Identifier=ai.mimi.app\nTeamIdentifier=ABC12345\nCodeDirectory v=20500 flags=0x10000(runtime)\n<key>com.apple.application-identifier</key>\n")
            return _cp(1, "")

        probe = probe_mac_security(runner=runner, os_override="Darwin")
        self.assertTrue(probe.filevault_enabled)
        self.assertTrue(probe.sip_enabled)
        self.assertTrue(probe.ssv_sealed)
        self.assertTrue(probe.secure_enclave_entitled)
        self.assertTrue(probe.codesign_hardened_runtime)

        cls = classify_security_tier(probe, host_kind="mac_local")
        self.assertEqual(cls.tier, TIER_MAC_LOCAL_CONFIDENTIAL)
        self.assertTrue(cls.is_mac_confidential)
        self.assertFalse(cls.is_hardware_cvm)

    def test_mac_never_upgrades_to_hardware_cvm_and_environment_binding_blocks_it(self):
        probe = probe_mac_security()
        cls = classify_security_tier(
            probe,
            host_kind="mac_local",
            hardware_cvm_attestation_verified=True,
            cvm_platform="amd_sev_snp",
        )
        self.assertNotEqual(cls.tier, TIER_HARDWARE_CVM)
        self.assertFalse(cls.is_hardware_cvm)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            ho = root / "ho"
            ws.mkdir()
            ho.mkdir()
            with self.assertRaises(EnvironmentIsolationError):
                EnvironmentBinding(
                    environment_id="env:host:mac1",
                    node_id="node:local",
                    session_id="s1",
                    lease_id="lease:1",
                    kind="host",
                    provider="macos-host",
                    os="darwin",
                    arch="arm64",
                    capabilities=("shell", "files"),
                    lifecycle_state="ready",
                    workspace_root=str(ws),
                    handoff_dir=str(ho),
                    security_tier=TIER_HARDWARE_CVM,
                )

            reg = EnvironmentRegistry(state_path=root / "reg.json")
            b = reg.create(
                kind="host",
                provider="macos-host",
                os_name="darwin",
                arch="arm64",
                session_id="s1",
                workspace_root=str(ws),
                handoff_dir=str(ho),
            )
            with self.assertRaises(EnvironmentIsolationError):
                reg.attach_security_evidence(
                    b.environment_id,
                    security_tier=TIER_HARDWARE_CVM,
                    evidence={"fake": True},
                )

    def test_generic_vps_vs_hardware_cvm_classification(self):
        vps = classify_security_tier(
            {"os_name": "linux", "arch": "x86_64"},
            host_kind="generic_vps",
            vps_disk_encrypted=True,
            vps_ssh_pinned=True,
        )
        self.assertEqual(vps.tier, TIER_GENERIC_VPS)
        self.assertFalse(vps.is_hardware_cvm)

        unverified_cvm = classify_security_tier(
            {"os_name": "linux", "arch": "x86_64"},
            host_kind="hardware_cvm",
            cvm_platform="amd_sev_snp",
            hardware_cvm_attestation_verified=False,
        )
        self.assertEqual(unverified_cvm.tier, TIER_UNVERIFIED)

        verified_cvm = classify_security_tier(
            {"os_name": "linux", "arch": "x86_64"},
            host_kind="hardware_cvm",
            cvm_platform="amd_sev_snp",
            hardware_cvm_attestation_verified=True,
        )
        self.assertEqual(verified_cvm.tier, TIER_HARDWARE_CVM)
        self.assertTrue(verified_cvm.is_hardware_cvm)


class MC04LimaAndOSIsolationTests(unittest.TestCase):
    def test_live_lima_mimi_v18_guest_isolation_config(self):
        report = inspect_lima_instance_config("mimi-v18-guest")
        if not report.get("found"):
            self.skipTest(f"Host Lima instance mimi-v18-guest absent: {report.get('violations')}")
        self.assertTrue(report["ok"], f"Lima isolation violations: {report}")
        self.assertEqual(report["vm_type"], "vz")
        # Strict zero-host-mount isolation (mounts == []) is even stronger than workspace_only_mount.
        self.assertTrue(
            report["mounts"] == [] or report["workspace_only_mount"],
            f"Expected zero host mounts or workspace-only mount, got: {report}",
        )
        self.assertTrue(report["no_host_home_mount"])
        self.assertTrue(report["no_sensitive_host_mounts"])
        self.assertTrue(report["no_ssh_agent_or_pubkey_forwarding"])

    def test_lima_config_rejects_home_ssh_codex_and_keychain_mounts(self):
        with tempfile.TemporaryDirectory() as td:
            lima_home = Path(td) / ".lima"
            inst_dir = lima_home / "bad-guest"
            inst_dir.mkdir(parents=True)
            (inst_dir / "lima.yaml").write_text(
                'vmType: "vz"\n'
                'mounts:\n'
                '  - location: "/Users/alice"\n'
                '    mountPoint: "/Users/alice"\n'
                '    writable: true\n'
                '  - location: "/Users/alice/.ssh"\n'
                '    mountPoint: "/ssh"\n'
                '    writable: false\n'
                '  - location: "/Users/alice/.codex"\n'
                '    mountPoint: "/codex"\n'
                '    writable: false\n'
                'ssh:\n'
                '  loadDotSSHPubKeys: true\n'
                '  forwardAgent: true\n',
                encoding="utf-8",
            )
            report = inspect_lima_instance_config(
                "bad-guest",
                lima_home=lima_home,
                runner=lambda *a, **kw: _cp(1, ""),
                host_home="/Users/alice",
                allowed_workspace_roots=["/Users/alice/ws"],
            )
            self.assertFalse(report["ok"])
            self.assertFalse(report["no_host_home_mount"])
            self.assertFalse(report["no_sensitive_host_mounts"])
            self.assertFalse(report["no_ssh_agent_or_pubkey_forwarding"])

    def test_os_isolation_blocks_codex_and_keychains_and_cross_profile_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tmp_a = root / "prof_a_tmp"
            ws_a = root / "prof_a_ws"
            tmp_b = root / "prof_b_tmp"
            ws_b = root / "prof_b_ws"
            for p in (tmp_a, ws_a, tmp_b, ws_b):
                p.mkdir()

            policy = IsolationPolicy(plugin_id="plug-a", scoped_tmpdir=tmp_a, read_write_dirs=(ws_a,))
            sbpl = compile_seatbelt_profile(policy, ["/bin/echo", "hi"])
            self.assertIn(".codex", sbpl)
            self.assertIn("Library/Keychains", sbpl)

            codex_dir = Path.home() / ".codex"
            bad_policy = IsolationPolicy(plugin_id="plug-bad", scoped_tmpdir=tmp_a, read_only_dirs=(codex_dir,))
            with self.assertRaises(PluginContractError):
                compile_seatbelt_profile(bad_policy, ["/bin/echo", "hi"])

            cross_ok = audit_cross_profile_isolation([tmp_a, ws_a], [tmp_b, ws_b])
            self.assertTrue(cross_ok["isolated"])
            cross_bad = audit_cross_profile_isolation([ws_a], [ws_a / "nested"])
            self.assertFalse(cross_bad["isolated"])

            # Cross-profile host & VM binding isolation check
            rt = MimiVMRuntime(base_dir=root / "vm_rt")
            env_a = rt.create_environment(kind="host", provider="macos-host", session_id="prof-a", stable_id="pa")
            env_b = rt.create_environment(kind="host", provider="macos-host", session_id="prof-b", stable_id="pb")
            vm_iso = verify_cross_profile_vm_isolation(env_a, env_b)
            self.assertTrue(vm_iso["ok"], f"Unexpected host cross-profile violation: {vm_iso}")

            vm_a = EnvironmentBinding(
                environment_id="env:vm:lima-a",
                node_id="node:local",
                session_id="prof-a",
                lease_id="lease:a",
                kind="vm",
                provider="lima",
                os="linux",
                arch="arm64",
                capabilities=("shell", "files"),
                lifecycle_state="ready",
                workspace_root=str(ws_a),
                handoff_dir=str(tmp_a),
                provider_ref="mimi-lima-a",
            )
            vm_b = EnvironmentBinding(
                environment_id="env:vm:lima-b",
                node_id="node:local",
                session_id="prof-b",
                lease_id="lease:b",
                kind="vm",
                provider="lima",
                os="linux",
                arch="arm64",
                capabilities=("shell", "files"),
                lifecycle_state="ready",
                workspace_root=str(ws_b),
                handoff_dir=str(tmp_b),
                provider_ref="mimi-lima-b",
            )
            self.assertTrue(verify_cross_profile_vm_isolation(vm_a, vm_b)["ok"])

            # audit_environment_isolation rejects ~/.codex mount even on VM
            env_audit = audit_environment_isolation(
                {"kind": "vm", "workspace_root": str(ws_a), "handoff_dir": str(tmp_a), "environment_id": "env:vm:x"},
                mounts=[f"{Path.home() / '.codex'}:/codex"],
            )
            self.assertFalse(env_audit["ok"])


class MC05MLXAndEgressPolicyTests(unittest.TestCase):
    def test_live_mlx_probe_honestly_reports_missing_without_faking_gpu(self):
        probe = probe_mlx_availability()
        self.assertEqual(probe.os_name, "darwin")
        self.assertFalse(probe.available)
        self.assertFalse(probe.mlx_installed)
        self.assertFalse(probe.metal_gpu_available)
        self.assertFalse(probe.claims_pcc_hardware_isolation)
        self.assertEqual(probe.reason, "mlx_package_not_installed")

    def test_mocked_mlx_available_and_egress_policy_enforcement(self):
        fake_mlx = SimpleNamespace(__version__="0.22.0")
        fake_mx = SimpleNamespace(metal=SimpleNamespace(is_available=lambda: True))
        probe = probe_mlx_availability(
            find_spec_fn=lambda name: object() if name in ("mlx", "mlx_lm") else None,
            import_module_fn=lambda name: fake_mx if name == "mlx.core" else fake_mlx,
            os_override="Darwin",
            arch_override="arm64",
        )
        self.assertTrue(probe.available)
        self.assertTrue(probe.metal_gpu_available)
        self.assertEqual(probe.mlx_version, "0.22.0")
        self.assertFalse(probe.claims_pcc_hardware_isolation)

        # Strict local-only policy blocks external API & MCP external egress
        strict_policy = InferenceEgressPolicy(
            local_only=True,
            mlx_probe=MLXAvailabilityProbe(
                available=False,
                os_name="darwin",
                arch="arm64",
                mlx_installed=False,
                mlx_lm_installed=False,
                metal_gpu_available=False,
                mlx_version=None,
                reason="mlx_package_not_installed",
            ),
        )
        d_mlx = strict_policy.classify_route(target_kind="local_mlx", provider="mlx")
        self.assertEqual(d_mlx.egress_class, EGRESS_LOCAL_MLX)
        self.assertFalse(d_mlx.allowed)  # Fails closed when MLX unavailable
        self.assertFalse(d_mlx.plaintext_leaves_device)

        d_api = strict_policy.classify_route(
            target_kind="external_api", provider="openai", endpoint="https://api.openai.com", mgrs_authorized=True
        )
        self.assertEqual(d_api.egress_class, EGRESS_EXTERNAL_API)
        self.assertFalse(d_api.allowed)
        self.assertTrue(d_api.plaintext_leaves_device)

        d_mcp = strict_policy.classify_route(
            target_kind="mcp_external", provider="github", endpoint="https://api.githubcopilot.com/mcp/", mgrs_authorized=True
        )
        self.assertEqual(d_mcp.egress_class, EGRESS_MCP_EXTERNAL)
        self.assertFalse(d_mcp.allowed)

        # Permissive policy still enforces MGRS authorization before external egress
        open_policy = InferenceEgressPolicy(
            local_only=False,
            allowed_external_providers=("deepseek",),
            mlx_probe=probe,
        )
        self.assertTrue(open_policy.classify_route(target_kind="local_mlx", provider="mlx").allowed)
        self.assertFalse(
            open_policy.classify_route(target_kind="external_api", provider="deepseek", mgrs_authorized=False).allowed
        )
        self.assertTrue(
            open_policy.classify_route(target_kind="external_api", provider="deepseek", mgrs_authorized=True).allowed
        )
        self.assertFalse(
            open_policy.classify_route(target_kind="external_api", provider="unknown_llm", mgrs_authorized=True).allowed
        )
        self.assertEqual(len(open_policy.audit_log()), 4)


if __name__ == "__main__":
    unittest.main()
