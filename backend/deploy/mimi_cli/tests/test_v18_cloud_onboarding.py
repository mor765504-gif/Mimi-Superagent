"""CO01–CO03 Tests: BYO Mac/Server Import, SSH Host-Key Pinning, Rollback, & Cloud Advisor."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from deploy.mimi_cli.cloud_onboarding import (
    CPSDisclosureConfig,
    CloudOnboardingManager,
    CloudOnboardingError,
    _runtime_script,
    CloudSKUOption,
    DuplicatePurchaseBlockedError,
    HostImportSpec,
    SSHHostKeyError,
    build_monthly_cloud_recommendation,
    build_strict_ssh_argv,
    verify_ssh_host_key_pinning,
)
from deploy.mimi_cli.mac_confidential import (
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_UNVERIFIED,
)


def _cp(rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


def _write_fake_known_hosts(path: Path, host: str, key_label: str = "ssh-ed25519") -> str:
    blob = hashlib.sha256(f"{host}:{key_label}".encode("utf-8")).digest()
    b64_blob = base64.b64encode(blob).decode("ascii")
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    path.write_text(f"{host} {key_label} {b64_blob}\n", encoding="utf-8")
    return fp


class CO01SSHPinningAndImportTests(unittest.TestCase):
    def test_ssh_host_key_pinning_fails_closed_on_missing_unpinned_or_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            kh = Path(td) / "known_hosts"
            spec = HostImportSpec(
                host="my-mac.local",
                username="alice",
                known_hosts_path=kh,
                port=22,
                role="byo_mac",
            )
            # Missing known_hosts fails closed
            with self.assertRaises(SSHHostKeyError):
                verify_ssh_host_key_pinning(spec)

            fp = _write_fake_known_hosts(kh, "my-mac.local")

            def fake_keygen(argv, **_kwargs):
                if argv[0] == "ssh-keygen" and "-F" in argv and "-l" not in argv:
                    line = kh.read_text(encoding="utf-8").strip()
                    return _cp(0, line + "\n") if "my-mac.local" in line else _cp(1, "")
                if argv[0] == "ssh-keygen" and "-l" in argv:
                    return _cp(0, f"256 {fp} my-mac.local (ED25519)\n")
                return _cp(1, "")

            # Valid pinned entry passes
            res = verify_ssh_host_key_pinning(spec, observed_host_key_sha256=fp, runner=fake_keygen)
            self.assertTrue(res["pinned"])

            # Observed key mismatch (MITM / host key changed) MUST fail closed
            with self.assertRaises(SSHHostKeyError):
                verify_ssh_host_key_pinning(
                    spec,
                    observed_host_key_sha256="SHA256:WRONGFINGERPRINT000",
                    runner=fake_keygen,
                )

            # Unpinned host fails closed (no TOFU)
            other_spec = HostImportSpec(host="unpinned.example.com", username="alice", known_hosts_path=kh)
            with self.assertRaises(SSHHostKeyError):
                verify_ssh_host_key_pinning(
                    other_spec,
                    runner=lambda argv, **kw: _cp(1, ""),
                )

            # Strict SSH argv never disables host key checking or forwards agent
            argv = build_strict_ssh_argv(spec, "uname -a")
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertIn("ForwardAgent=no", argv)
            self.assertNotIn("StrictHostKeyChecking=no", argv)


class CO02IdempotentInstallRollbackAndPairingTests(unittest.TestCase):
    def test_runtime_commands_parse_and_readback_requires_pid(self):
        job_id = "inst-" + "1" * 16
        root = "~/.mimi-cloud/" + job_id
        for action in ("install", "health", "start", "stop", "rollback"):
            with self.subTest(action=action):
                script = _runtime_script(root, job_id, action)
                checked = subprocess.run(["sh", "-n"], input=script, text=True, capture_output=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)
        with tempfile.TemporaryDirectory() as td:
            mgr = CloudOnboardingManager(state_path=Path(td) / "cloud.json",
                                         runner=lambda *a, **kw: _cp(stdout="health_ok\n"))
            spec = HostImportSpec(host="example.com", username="mimi", known_hosts_path=Path(td) / "kh")
            with self.assertRaises(CloudOnboardingError) as caught:
                mgr._run_runtime(spec, job_id, root, "health", timeout=1)
            self.assertEqual(caught.exception.code, "E_REMOTE_HEALTH_FAILED")

    def test_idempotent_byo_mac_install_pairing_and_interrupted_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            kh = root / "known_hosts"
            fp = _write_fake_known_hosts(kh, "studio.local")
            state_path = root / "co_state.json"

            priv = ec.generate_private_key(ec.SECP256R1())
            pem = priv.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            ).decode("ascii")

            spec = HostImportSpec(
                host="studio.local",
                username="jeon",
                known_hosts_path=kh,
                role="byo_mac",
            )

            ssh_calls: list[str] = []

            def good_runner(argv, **_kwargs):
                if argv[0] == "ssh-keygen" and "-l" in argv:
                    return _cp(0, f"256 {fp} studio.local (ED25519)\n")
                if argv[0] == "ssh-keygen":
                    return _cp(0, kh.read_text(encoding="utf-8"))
                if argv[0] == "ssh":
                    remote_cmd = argv[-1]
                    ssh_calls.append(remote_cmd)
                    if remote_cmd.startswith("uname -s"):
                        return _cp(0, "Darwin\narm64\nFileVault is On.\nSystem Integrity Protection status: enabled.\nSnapshot Sealed: Yes\n")
                    if remote_cmd.endswith("health\n"):
                        job_id = re.search(r"inst-[0-9a-f]{16}", remote_cmd)[0]
                        return _cp(0, f"health_ok pid=321 provider=byo_ssh root=/Users/jeon/.mimi-cloud/{job_id}\n")
                    if remote_cmd.endswith('printf "stopped\\n"\n'):
                        return _cp(0, "stopped\n")
                    return _cp(0, "")
                return _cp(1, "")

            mgr = CloudOnboardingManager(state_path=state_path, runner=good_runner)
            r1 = mgr.import_and_install_host(spec, observed_host_key_sha256=fp, device_public_key_pem=pem)
            self.assertEqual(r1["status"], "ready")
            self.assertFalse(r1["idempotent_noop"])
            self.assertEqual(r1["security_tier"], TIER_MAC_LOCAL_CONFIDENTIAL)
            self.assertIsNotNone(r1["paired_device_id"])

            # Re-running is idempotent without executing SSH install again
            prev_count = len(ssh_calls)
            r2 = mgr.import_and_install_host(spec, observed_host_key_sha256=fp, device_public_key_pem=pem)
            self.assertTrue(r2["idempotent_noop"])
            self.assertTrue(r2["already_installed"])
            self.assertEqual(len(ssh_calls), prev_count)
            self.assertEqual(r1["service_pid"], 321)
            self.assertTrue(r1["health_verified"])
            self.assertTrue(any("mimi_harness setup" in cmd for cmd in ssh_calls))
            self.assertTrue(any("/api/health" in cmd and "kill -0" in cmd for cmd in ssh_calls))
            stopped = mgr.control_runtime(spec, r1["job_id"], "stop")
            self.assertEqual(stopped["status"], "stopped")
            started = mgr.control_runtime(spec, r1["job_id"], "start")
            self.assertEqual(started, {"status": "running", "pid": 321})
            with self.assertRaises(CloudOnboardingError) as rejected:
                mgr.rollback_install_job(spec, r1["job_id"], requested_paths=["/tmp/unowned"])
            self.assertEqual(rejected.exception.code, "E_ROLLBACK_UNOWNED_PATH_FORBIDDEN")
            rolled_back = mgr.rollback_install_job(spec, r1["job_id"])
            self.assertEqual(rolled_back["rolled_back_paths"], r1["owned_paths"])
            self.assertFalse(mgr.get_state_snapshot()["hosts"][r1["host_key"]]["install_complete"])


            # Simulate interrupted install mid-way on a second host -> cleanup/rollback runs
            fp2 = _write_fake_known_hosts(root / "kh2", "vps.example.com")
            spec2 = HostImportSpec(host="vps.example.com", username="ubuntu", known_hosts_path=root / "kh2", role="byo_server")
            rollback_cmds: list[str] = []

            def crash_runner(argv, **_kwargs):
                if argv[0] == "ssh-keygen" and "-l" in argv:
                    return _cp(0, f"256 {fp2} vps.example.com (ED25519)\n")
                if argv[0] == "ssh-keygen":
                    return _cp(0, (root / "kh2").read_text(encoding="utf-8"))
                if argv[0] == "ssh":
                    remote_cmd = argv[-1]
                    if remote_cmd.startswith("uname -s"):
                        return _cp(0, "Linux\nx86_64\n")
                    if "mimi_harness setup" in remote_cmd:
                        raise RuntimeError("ssh_connection_dropped_mid_install")
                    if "rm -f" in remote_cmd:
                        rollback_cmds.append(remote_cmd)
                        return _cp(0, "")
                return _cp(1, "")

            mgr_crash = CloudOnboardingManager(state_path=root / "co_crash.json", runner=crash_runner)
            with self.assertRaises(RuntimeError):
                mgr_crash.import_and_install_host(spec2, observed_host_key_sha256=fp2)
            self.assertEqual(len(rollback_cmds), 1)
            snap = mgr_crash.get_state_snapshot()
            jobs = list(snap["install_jobs"].values())
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["state"], "rolled_back")
            self.assertEqual(snap["hosts"], {})


class CO03AdvisorDuplicateGuardAndRestartPersistenceTests(unittest.TestCase):
    def test_monthly_advisor_cps_disclosure_and_no_self_renting(self):
        skus = [
            CloudSKUOption(
                provider="tencent_cloud",
                sku_id="lighthouse-2c4g",
                vcpu=2,
                memory_gb=4,
                region="ap-shanghai",
                os_name="ubuntu-24.04",
                arch="x86_64",
                billing_cycle="monthly",
                live_monthly_price=None,
                currency=None,
                price_source="unquoted_offline",
                is_hardware_cvm=False,
                security_tier_estimate=TIER_GENERIC_VPS,
            )
        ]
        rec_no_cps = build_monthly_cloud_recommendation(skus=skus)
        self.assertFalse(rec_no_cps["self_rented"])
        self.assertTrue(rec_no_cps["requires_user_final_payment"])
        self.assertEqual(rec_no_cps["default_billing_cycle"], "monthly")
        self.assertFalse(rec_no_cps["cps_disclosure"]["cps_enabled"])
        self.assertIsNone(rec_no_cps["cps_disclosure"]["tracking_id"])
        self.assertTrue(rec_no_cps["candidates"][0]["is_baseline_test_candidate_only"])
        self.assertNotEqual(rec_no_cps["candidates"][0]["security_tier_before_attestation"], TIER_HARDWARE_CVM)

        rec_cps = build_monthly_cloud_recommendation(
            skus=skus,
            cps=CPSDisclosureConfig(enabled=True, provider="tencent_cloud", tracking_id="user-cps-42"),
        )
        self.assertTrue(rec_cps["cps_disclosure"]["cps_enabled"])
        self.assertEqual(rec_cps["cps_disclosure"]["tracking_id"], "user-cps-42")
        self.assertFalse(rec_cps["cps_disclosure"]["affects_ranking"])
        self.assertFalse(rec_cps["cps_disclosure"]["renewal_commission_promised"])

    def test_duplicate_purchase_guard_on_unknown_and_restart_persistence_and_skip(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "onboarding.json"
            mgr = CloudOnboardingManager(state_path=state_path)

            order = mgr.create_purchase_intent(
                intent_key="buy-monthly-shanghai-1",
                provider="tencent_cloud",
                sku_id="cvm-4c8g",
                region="ap-shanghai",
            )
            self.assertEqual(order["status"], "AWAITING_USER_PAYMENT")
            self.assertTrue(order["requires_user_payment"])
            self.assertFalse(order["self_rented"])

            # Timeout during provider readback -> UNKNOWN
            unknown = mgr.submit_payment_readback(
                order["order_id"],
                provider_probe=lambda _oid: (_ for _ in ()).throw(TimeoutError("gateway_timeout")),
            )
            self.assertEqual(unknown["status"], "UNKNOWN")

            # Restart client: load persisted state from disk
            restarted = CloudOnboardingManager(state_path=state_path)
            with self.assertRaises(DuplicatePurchaseBlockedError) as ctx_dup:
                restarted.create_purchase_intent(
                    intent_key="buy-monthly-shanghai-1",
                    provider="tencent_cloud",
                    sku_id="cvm-4c8g",
                    region="ap-shanghai",
                )
            self.assertEqual(ctx_dup.exception.code, "E_UNKNOWN_ORDER_RECONCILE_REQUIRED")

            # Reconcile UNKNOWN order with provider -> CONFIRMED
            reconciled = restarted.reconcile_order(
                order["order_id"],
                provider_probe=lambda _oid: {"status": "CONFIRMED", "instance_id": "ins-9988"},
            )
            self.assertEqual(reconciled["status"], "CONFIRMED")
            self.assertEqual(reconciled["instance_id"], "ins-9988")

            # Skip onboarding leaves local mode available
            mgr_skip = CloudOnboardingManager(state_path=Path(td) / "skip.json")
            skip_res = mgr_skip.skip_onboarding()
            self.assertEqual(skip_res["mode"], "local_only_skipped")
            self.assertTrue(skip_res["local_features_available"])


if __name__ == "__main__":
    unittest.main()
