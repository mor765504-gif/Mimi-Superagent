"""Unit tests for AssistHub Release Guard (ReleaseApprovalV1).

Tests contract validation, strict time validity windows, OpenSSH signature verification
with synthetic keys, safe artifact unpacking (path traversal, symlinks, zip bombs),
atomic CAS nonce lifecycle, replay prevention, and bounded execution.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
from typing import Tuple
import unittest
import zipfile

from deploy.ci.release_guard import (
    NonceStore,
    canonical_payload_bytes,
    execute_release_action,
    process_release_guard,
    validate_release_policy,
    validate_release_request,
    verify_and_unpack_artifact,
    verify_release_signature,
)


def sample_policy(tmp_dir: str) -> dict:
    return {
        "version": 1,
        "allowed_target_refs": ["refs/heads/main", "refs/tags/v*"],
        "allowed_services": {
            "assisthub-core": {
                "systemd_unit": "assisthub-core.service",
                "install_root": os.path.join(tmp_dir, "opt", "core"),
            },
            "assisthub-lean": {
                "systemd_unit": "assisthub-lean.service",
                "install_root": os.path.join(tmp_dir, "opt", "lean"),
            },
        },
        "allowed_signers_file": os.path.join(tmp_dir, "allowed_signers"),
        "allowed_principal": "owner@assisthub",
        "state_dir": os.path.join(tmp_dir, "state"),
        "max_artifact_size_bytes": 10 * 1024 * 1024,
        "max_extracted_size_bytes": 20 * 1024 * 1024,
        "max_file_count": 500,
        "max_validity_seconds": 86400,
    }


def sample_approval(now: int = 1700000000) -> dict:
    return {
        "version": 1,
        "target_ref": "refs/heads/main",
        "commit_sha": "a" * 40,
        "artifact_sha256": "b" * 64,
        "actions": ["install", "activate"],
        "service_ids": ["assisthub-core"],
        "expires_at": now + 3600,
        "nonce": "test-nonce-12345678",
    }


class TestReleasePolicyValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.policy = sample_policy(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_valid_policy(self):
        validate_release_policy(self.policy)

    def test_reject_extra_keys(self):
        p = dict(self.policy, extra_field=1)
        with self.assertRaises(ValueError):
            validate_release_policy(p)

    def test_reject_invalid_version(self):
        p = dict(self.policy, version=2)
        with self.assertRaises(ValueError):
            validate_release_policy(p)

    def test_reject_invalid_service_config(self):
        p = dict(self.policy)
        p["allowed_services"] = {"bad-svc": {"systemd_unit": "bad.service"}}  # missing install_root
        with self.assertRaises(ValueError):
            validate_release_policy(p)

    def test_reject_invalid_max_validity_seconds(self):
        for bad in [0, -1, "3600", 1.5]:
            p = dict(self.policy, max_validity_seconds=bad)
            with self.assertRaises(ValueError):
                validate_release_policy(p)


class TestReleaseApprovalValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.policy = sample_policy(self.tmp)
        self.now = 1700000000
        self.approval = sample_approval(self.now)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_valid_approval(self):
        norm = validate_release_request(self.approval, self.policy, now=self.now)
        self.assertEqual(norm["version"], 1)
        self.assertEqual(norm["commit_sha"], "a" * 40)
        self.assertEqual(norm["expires_at"], self.now + 3600)

    def test_valid_approval_default_now(self):
        # When now is omitted, should use current time
        app = dict(self.approval, expires_at=int(time.time()) + 1800)
        norm = validate_release_request(app, self.policy)
        self.assertGreater(norm["expires_at"], int(time.time()))

    def test_reject_unsupported_version(self):
        app = dict(self.approval, version=2)
        with self.assertRaises(ValueError):
            validate_release_request(app, self.policy, now=self.now)

    def test_reject_disallowed_target_ref(self):
        app = dict(self.approval, target_ref="refs/heads/feature-evil")
        with self.assertRaises(ValueError) as ctx:
            validate_release_request(app, self.policy, now=self.now)
        self.assertIn("does not match any allowed target ref", str(ctx.exception))

    def test_reject_invalid_commit_sha(self):
        for bad_sha in ["short", "g" * 40, "a" * 39, "a" * 41]:
            app = dict(self.approval, commit_sha=bad_sha)
            with self.assertRaises(ValueError):
                validate_release_request(app, self.policy, now=self.now)

    def test_reject_invalid_artifact_sha(self):
        for bad_sha in ["short", "z" * 64, "b" * 63]:
            app = dict(self.approval, artifact_sha256=bad_sha)
            with self.assertRaises(ValueError):
                validate_release_request(app, self.policy, now=self.now)

    def test_reject_unrecognized_action(self):
        for bad_act in ["restart_all", "delete_database", "sudo_sh", "reboot"]:
            app = dict(self.approval, actions=[bad_act])
            with self.assertRaises(ValueError):
                validate_release_request(app, self.policy, now=self.now)

    def test_reject_disallowed_service(self):
        app = dict(self.approval, service_ids=["arbitrary-daemon"])
        with self.assertRaises(ValueError) as ctx:
            validate_release_request(app, self.policy, now=self.now)
        self.assertIn("is not allowed by policy", str(ctx.exception))

    def test_reject_expired_approval(self):
        # Expiration at or before now
        for bad_exp in [self.now, self.now - 1, self.now - 3600]:
            app = dict(self.approval, expires_at=bad_exp)
            with self.assertRaises(ValueError) as ctx:
                validate_release_request(app, self.policy, now=self.now)
            self.assertIn("expired", str(ctx.exception))

    def test_reject_excessive_validity_window(self):
        # Expiration exceeding max_validity_seconds (86400)
        app = dict(self.approval, expires_at=self.now + 86401)
        with self.assertRaises(ValueError) as ctx:
            validate_release_request(app, self.policy, now=self.now)
        self.assertIn("validity window too long", str(ctx.exception))

    def test_reject_invalid_nonce(self):
        for bad_nonce in ["short", "bad characters!@#$", ""]:
            app = dict(self.approval, nonce=bad_nonce)
            with self.assertRaises(ValueError):
                validate_release_request(app, self.policy, now=self.now)


class TestSignatureVerification(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.key_path = os.path.join(self.tmp, "id_ed25519")
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", self.key_path, "-C", "synthetic_owner"],
            check=True,
            capture_output=True,
        )
        with open(f"{self.key_path}.pub", "r") as f:
            pub_key = f.read().strip()
        self.allowed_signers = os.path.join(self.tmp, "allowed_signers")
        with open(self.allowed_signers, "w") as f:
            f.write(f"owner@assisthub {pub_key}\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sign(self, data: bytes) -> bytes:
        doc = os.path.join(self.tmp, "doc.bin")
        with open(doc, "wb") as f:
            f.write(data)
        subprocess.run(
            ["ssh-keygen", "-Y", "sign", "-f", self.key_path, "-n", "assisthub-release-v1", doc],
            check=True,
            capture_output=True,
        )
        with open(f"{doc}.sig", "rb") as f:
            return f.read()

    def test_valid_signature_verifies(self):
        data = b"canonical-approval-payload"
        sig = self._sign(data)
        self.assertTrue(
            verify_release_signature(data, sig, self.allowed_signers, "owner@assisthub")
        )

    def test_tampered_payload_rejected(self):
        data = b"original-payload"
        sig = self._sign(data)
        with self.assertRaises(ValueError) as ctx:
            verify_release_signature(b"tampered-payload", sig, self.allowed_signers, "owner@assisthub")
        self.assertIn("verification failed", str(ctx.exception))

    def test_wrong_principal_rejected(self):
        data = b"test-payload"
        sig = self._sign(data)
        with self.assertRaises(ValueError):
            verify_release_signature(data, sig, self.allowed_signers, "attacker@evil.com")


class TestArtifactSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.policy = sample_policy(self.tmp)
        self.dest = os.path.join(self.tmp, "dest")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_zip(self, files_dict: dict) -> Tuple[str, str]:
        zip_path = os.path.join(self.tmp, "artifact.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            for name, content in files_dict.items():
                zf.writestr(name, content)
        with open(zip_path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        return zip_path, sha

    def test_valid_artifact_unpacks(self):
        zip_path, sha = self._make_zip({"app/index.py": b"print('hello')", "config.json": b"{}"})
        unpacked = verify_and_unpack_artifact(zip_path, sha, self.dest, self.policy)
        self.assertGreater(unpacked, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "app", "index.py")))

    def test_sha256_mismatch_rejected(self):
        zip_path, _ = self._make_zip({"a.txt": b"test"})
        with self.assertRaises(ValueError) as ctx:
            verify_and_unpack_artifact(zip_path, "0" * 64, self.dest, self.policy)
        self.assertIn("SHA-256 mismatch", str(ctx.exception))

    def test_path_traversal_in_zip_rejected(self):
        for bad_name in ["../escape.txt", "../../evil", "foo/../../bar"]:
            zip_path, sha = self._make_zip({bad_name: b"evil content"})
            with self.assertRaises(ValueError) as ctx:
                verify_and_unpack_artifact(zip_path, sha, self.dest, self.policy)
            self.assertIn("malicious path", str(ctx.exception))

    def test_absolute_path_in_zip_rejected(self):
        zip_path, sha = self._make_zip({"/etc/passwd": b"evil content"})
        with self.assertRaises(ValueError) as ctx:
            verify_and_unpack_artifact(zip_path, sha, self.dest, self.policy)
        self.assertIn("malicious path", str(ctx.exception))

    def test_symlink_in_zip_rejected(self):
        zip_path = os.path.join(self.tmp, "symlink.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zinfo = zipfile.ZipInfo("symlink_file")
            zinfo.create_system = 3  # Unix
            zinfo.external_attr = 0o120777 << 16  # Symlink
            zf.writestr(zinfo, "/etc/passwd")
        with open(zip_path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()

        with self.assertRaises(ValueError) as ctx:
            verify_and_unpack_artifact(zip_path, sha, self.dest, self.policy)
        self.assertIn("symlinks rejected", str(ctx.exception))

    def test_decompression_bomb_rejected(self):
        # Policy limit is 20MB extracted; generate 25MB of zeros compressed
        zip_path = os.path.join(self.tmp, "bomb.zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("big.bin", b"\x00" * (25 * 1024 * 1024))
        with open(zip_path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()

        with self.assertRaises(ValueError) as ctx:
            verify_and_unpack_artifact(zip_path, sha, self.dest, self.policy)
        self.assertIn("exceeded maximum extracted size limit", str(ctx.exception))


class TestNonceStoreAndReplay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = NonceStore(self.tmp)
        self.payload = sample_approval()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lookup_on_new_nonce_returns_none(self):
        res = self.store.lookup("nonce-001", "hash-abc")
        self.assertIsNone(res)

    def test_reserve_and_finalize_flow(self):
        self.store.reserve("nonce-001", "hash-abc", self.payload)
        receipt = self.store.finalize(
            "nonce-001", "hash-abc", self.payload, {"status": "SUCCESS", "services": {}}
        )
        self.assertEqual(receipt["status"], "COMPLETED")
        self.assertIn("completed_at", receipt)

        # Idempotent lookup returns completed receipt
        cached = self.store.lookup("nonce-001", "hash-abc")
        self.assertIsNotNone(cached)
        self.assertEqual(cached["status"], "COMPLETED")
        self.assertEqual(cached["execution"]["status"], "SUCCESS")

    def test_replay_with_different_payload_rejected(self):
        self.store.reserve("nonce-001", "hash-abc", self.payload)
        self.store.finalize("nonce-001", "hash-abc", self.payload, {})
        with self.assertRaises(ValueError) as ctx:
            self.store.lookup("nonce-001", "hash-different")
        self.assertIn("replay attack detected", str(ctx.exception))

    def test_concurrent_reservation_rejected(self):
        self.store.reserve("nonce-concurrent", "hash-abc", self.payload)
        # Immediate second reservation should raise RuntimeError
        with self.assertRaises(RuntimeError) as ctx:
            self.store.reserve("nonce-concurrent", "hash-abc", self.payload)
        self.assertIn("concurrent execution in progress", str(ctx.exception))

    def test_failed_execution_preserves_reconciliation_receipt(self):
        self.store.reserve("nonce-fail", "hash-abc", self.payload)
        self.store.release("nonce-fail", "execution error")
        # Failed effects retain their identity and block automatic re-execution.
        with self.assertRaisesRegex(RuntimeError, "reconciliation required"):
            self.store.lookup("nonce-fail", "hash-abc")
        with open(self.store._nonce_file("nonce-fail")) as f:
            record = json.load(f)
        self.assertEqual(record["status"], "RECONCILE_REQUIRED")
        self.assertEqual(record["error"], "execution error")
        self.assertTrue(record["attempt_id"])


class TestExecutionWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.policy = sample_policy(self.tmp)
        self.now = 1700000000
        self.approval = sample_approval(self.now)
        self.systemctl_calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_systemctl(self, args):
        self.systemctl_calls.append(list(args))
        return 0, "active"

    def test_dry_run_does_not_mutate_or_call_systemctl(self):
        res = execute_release_action(
            self.approval, self.policy, artifact_path="/tmp/fake.zip", dry_run=True, systemctl_runner=self.fake_systemctl, now=self.now
        )

        self.assertTrue(res["dry_run"])
        self.assertEqual(len(self.systemctl_calls), 0)

    def test_status_action(self):
        app = dict(self.approval, actions=["status"])
        res = execute_release_action(
            app, self.policy, dry_run=False, systemctl_runner=self.fake_systemctl, now=self.now
        )
        self.assertEqual(len(self.systemctl_calls), 1)
        self.assertEqual(self.systemctl_calls[0], ["is-active", "assisthub-core.service"])
        self.assertIn("assisthub-core", res["services"])

    def test_install_activate_rollback_flow(self):
        zip_path = os.path.join(self.tmp, "artifact.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("server.py", b"print('v1')")
        with open(zip_path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()

        # Phase 1: Install & Activate v1
        app_v1 = dict(self.approval, commit_sha="1" * 40, artifact_sha256=sha, actions=["install", "activate"])
        res_v1 = execute_release_action(
            app_v1, self.policy, artifact_path=zip_path, dry_run=False, systemctl_runner=self.fake_systemctl, now=self.now
        )
        core_root = self.policy["allowed_services"]["assisthub-core"]["install_root"]
        self.assertTrue(os.path.islink(os.path.join(core_root, "current")))
        self.assertEqual(
            os.path.realpath(os.path.join(core_root, "current")),
            os.path.realpath(os.path.join(core_root, "releases", "1" * 40)),
        )
        self.assertIn(["restart", "assisthub-core.service"], self.systemctl_calls)

        # Phase 2: Install & Activate v2
        self.systemctl_calls.clear()
        app_v2 = dict(self.approval, commit_sha="2" * 40, artifact_sha256=sha, actions=["install", "activate"])
        res_v2 = execute_release_action(
            app_v2, self.policy, artifact_path=zip_path, dry_run=False, systemctl_runner=self.fake_systemctl, now=self.now
        )
        self.assertEqual(
            os.path.realpath(os.path.join(core_root, "current")),
            os.path.realpath(os.path.join(core_root, "releases", "2" * 40)),
        )

        # Phase 3: Rollback
        self.systemctl_calls.clear()
        app_rb = dict(self.approval, commit_sha="2" * 40, actions=["rollback"])
        res_rb = execute_release_action(
            app_rb, self.policy, dry_run=False, systemctl_runner=self.fake_systemctl, now=self.now
        )
        self.assertEqual(
            os.path.realpath(os.path.join(core_root, "current")),
            os.path.realpath(os.path.join(core_root, "releases", "1" * 40)),
        )
        self.assertIn(["restart", "assisthub-core.service"], self.systemctl_calls)



class TestProcessReleaseGuardEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.policy = sample_policy(self.tmp)
        self.policy_file = os.path.join(self.tmp, "policy.json")
        with open(self.policy_file, "w") as f:
            json.dump(self.policy, f)

        # Setup SSH signing key
        self.key_path = os.path.join(self.tmp, "id_ed25519")
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", self.key_path, "-C", "owner"],
            check=True,
            capture_output=True,
        )
        with open(f"{self.key_path}.pub", "r") as f:
            pub_key = f.read().strip()
        with open(self.policy["allowed_signers_file"], "w") as f:
            f.write(f"owner@assisthub {pub_key}\n")

        self.now = 1700000000

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sign(self, data: bytes) -> bytes:
        doc = os.path.join(self.tmp, "doc.bin")
        with open(doc, "wb") as f:
            f.write(data)
        subprocess.run(
            ["ssh-keygen", "-Y", "sign", "-f", self.key_path, "-n", "assisthub-release-v1", doc],
            check=True,
            capture_output=True,
        )
        with open(f"{doc}.sig", "rb") as f:
            return f.read()

    def test_bad_signature_does_not_consume_nonce(self):
        app = sample_approval(self.now)
        app_file = os.path.join(self.tmp, "app.json")
        with open(app_file, "w") as f:
            json.dump(app, f)

        bad_sig = b"bad signature data"
        with self.assertRaises(ValueError):
            process_release_guard(
                self.policy_file,
                app_file,
                signature_input=bad_sig,
                dry_run=False,
                now=self.now,
            )

        # Nonce store must still have no record for this nonce
        store = NonceStore(self.policy["state_dir"])
        nfile = store._nonce_file(app["nonce"])
        self.assertFalse(os.path.exists(nfile))

    def test_end_to_end_signed_execution_and_idempotent_readback(self):
        zip_path = os.path.join(self.tmp, "art.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("test.txt", b"production")
        with open(zip_path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()

        app = sample_approval(self.now)
        app["artifact_sha256"] = sha
        app_file = os.path.join(self.tmp, "app.json")
        with open(app_file, "w") as f:
            json.dump(app, f)

        canonical = canonical_payload_bytes(validate_release_request(app, self.policy, now=self.now))
        sig = self._sign(canonical)

        calls = []
        def fake_sys(args):
            calls.append(list(args))
            return 0, "active"

        # First run: should execute and return SUCCESS
        res = process_release_guard(
            self.policy_file,
            app_file,
            signature_input=sig,
            artifact_path=zip_path,
            dry_run=False,
            now=self.now,
            systemctl_runner=fake_sys,
        )
        self.assertEqual(res["status"], "SUCCESS")
        self.assertIn("receipt", res)
        self.assertEqual(res["receipt"]["status"], "COMPLETED")

        # Second run with same approval & nonce: should return IDEMPOTENT_RECEIPT without re-running systemctl
        calls.clear()
        res2 = process_release_guard(
            self.policy_file,
            app_file,
            signature_input=sig,
            artifact_path=zip_path,
            dry_run=False,
            now=self.now,
            systemctl_runner=fake_sys,
        )
        self.assertEqual(res2["status"], "IDEMPOTENT_RECEIPT")
        self.assertEqual(res2["cached"]["status"], "COMPLETED")
        self.assertEqual(len(calls), 0)  # No duplicate execution!


if __name__ == "__main__":
    unittest.main()
