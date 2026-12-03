"""MC02 + MC03 + MC06 Tests: Device Attestation, Workspace AEAD Crypto, & TEE Evidence."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.security.device_attestation import (
    AttestationPolicy,
    AttestationVerifier,
    DeviceAttestationRegistry,
    EvidenceEnvelope,
    probe_live_cvm_host,
    probe_secure_enclave_capability,
)
from adapters.plugin_gateway.security.vault import (
    InMemoryKeychainBackend,
    MimiVault,
    TempStoreKeychainBackend,
)
from adapters.plugin_gateway.security.workspace_crypto import (
    ENVELOPE_MAGIC,
    WorkspaceCryptoManager,
    build_workspace_aad,
    scan_plaintext_leaks,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _gen_p256():
    priv = ec.generate_private_key(ec.SECP256R1())
    pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv, pem


def _gen_ed25519():
    priv = ed25519.Ed25519PrivateKey.generate()
    pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv, pem


class MC02DeviceAttestationTests(unittest.TestCase):
    def test_secure_enclave_probe_reports_honest_fallback_without_entitlement(self):
        status = probe_secure_enclave_capability()
        # Python binary has no com.apple.application-identifier entitlement
        self.assertFalse(status.app_id_entitled)
        self.assertFalse(status.hardware_attested_storage)
        self.assertIn("fallback", status.status)

        swift_src = (REPO_ROOT / "mac" / "Mimi.swift").read_text(encoding="utf-8")
        self.assertIn("DeviceAttestationHook", swift_src)
        self.assertIn("com.apple.application-identifier", swift_src)
        self.assertIn("--probe-mac-confidential", swift_src)

    def test_ecdsa_p256_and_ed25519_challenge_response_anti_replay_expiry_and_revocation(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "devices.json"
            reg = DeviceAttestationRegistry(state_path=state_path)

            priv_p256, pem_p256 = _gen_p256()
            priv_ed, pem_ed = _gen_ed25519()

            # Reject claiming secure_enclave without verified entitlement
            with self.assertRaises(PluginContractError):
                reg.register_device(
                    device_id="dev-fake-se",
                    principal="owner",
                    profile="default",
                    workspace_id="ws-1",
                    algorithm="ecdsa-p256",
                    public_key_pem=pem_p256,
                    key_backing="secure_enclave",
                    entitlement_verified=False,
                )

            reg.register_device(
                device_id="dev-mac-1",
                principal="owner",
                profile="default",
                workspace_id="ws-1",
                algorithm="ecdsa-p256",
                public_key_pem=pem_p256,
                key_backing="keychain_software_fallback",
                entitlement_verified=False,
                label="My Mac mini",
            )
            reg.register_device(
                device_id="dev-ios-1",
                principal="owner",
                profile="default",
                workspace_id="ws-1",
                algorithm="ed25519",
                public_key_pem=pem_ed,
                key_backing="secure_enclave",
                entitlement_verified=True,
                label="My iPhone",
            )

            t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
            c1 = reg.issue_challenge(device_id="dev-mac-1", workspace_id="ws-1", audience="mimi", ttl_seconds=60, now=t0)
            sig1 = priv_p256.sign(c1.signing_payload(), ec.ECDSA(hashes.SHA256()))
            receipt1 = reg.verify_challenge_response(challenge_id=c1.challenge_id, signature=sig1, now=t0)
            self.assertEqual(receipt1.device_id, "dev-mac-1")
            self.assertFalse(receipt1.hardware_attested)

            # Replay same challenge MUST fail
            with self.assertRaises(PluginContractError) as ctx_replay:
                reg.verify_challenge_response(challenge_id=c1.challenge_id, signature=sig1, now=t0)
            self.assertEqual(ctx_replay.exception.code, "E_GRANT_REVOKED")

            # Ed25519 valid signature succeeds
            c2 = reg.issue_challenge(device_id="dev-ios-1", workspace_id="ws-1", audience="mimi", ttl_seconds=60, now=t0)
            sig2 = priv_ed.sign(c2.signing_payload())
            receipt2 = reg.verify_challenge_response(challenge_id=c2.challenge_id, signature=sig2, now=t0)
            self.assertTrue(receipt2.hardware_attested)

            # Forged signature MUST fail
            c3 = reg.issue_challenge(device_id="dev-mac-1", workspace_id="ws-1", audience="mimi", ttl_seconds=60, now=t0)
            forged_sig = b"\x00" * 64
            with self.assertRaises(PluginContractError) as ctx_forge:
                reg.verify_challenge_response(challenge_id=c3.challenge_id, signature=forged_sig, now=t0)
            self.assertEqual(ctx_forge.exception.code, "E_GRANT_DENIED")

            # Expired nonce MUST fail
            c4 = reg.issue_challenge(device_id="dev-mac-1", workspace_id="ws-1", audience="mimi", ttl_seconds=30, now=t0)
            sig4 = priv_p256.sign(c4.signing_payload(), ec.ECDSA(hashes.SHA256()))
            with self.assertRaises(PluginContractError) as ctx_exp:
                reg.verify_challenge_response(
                    challenge_id=c4.challenge_id,
                    signature=sig4,
                    now=t0 + timedelta(seconds=31),
                )
            self.assertEqual(ctx_exp.exception.code, "E_AUTH_EXPIRED")

            # Revoke device + verify persistence across restart
            self.assertTrue(reg.revoke_device("dev-mac-1", reason="lost_device"))
            reloaded = DeviceAttestationRegistry(state_path=state_path)
            with self.assertRaises(PluginContractError):
                reloaded.issue_challenge(device_id="dev-mac-1", workspace_id="ws-1")
            with self.assertRaises(PluginContractError):
                reloaded.register_device(
                    device_id="dev-mac-1",
                    principal="owner",
                    profile="default",
                    workspace_id="ws-1",
                    algorithm="ecdsa-p256",
                    public_key_pem=pem_p256,
                )


class MC03WorkspaceCryptoTests(unittest.TestCase):
    def test_aead_envelope_aad_binding_lock_fail_closed_and_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vault = MimiVault(backend=TempStoreKeychainBackend(root / "kc"))
            ws1_dir = root / "ws1"
            ws2_dir = root / "ws2"

            mgr1 = WorkspaceCryptoManager(
                profile_id="prof-a",
                workspace_id="ws-1",
                workspace_dir=ws1_dir,
                vault=vault,
            )
            mgr1.initialize_and_unlock()
            mgr1.write_encrypted_file("notes/secret.txt.mimienc", "top-secret-alpha")
            self.assertEqual(mgr1.read_encrypted_file("notes/secret.txt.mimienc"), b"top-secret-alpha")

            # Ciphertext on disk must have magic header and not contain plaintext
            raw_disk = (ws1_dir / "notes/secret.txt.mimienc").read_bytes()
            self.assertTrue(raw_disk.startswith(ENVELOPE_MAGIC))
            self.assertNotIn(b"top-secret-alpha", raw_disk)

            # Export recovery bundle before locking
            recovery_key = b"R" * 32
            bundle = mgr1.export_recovery_bundle(recovery_key)

            # Locked workspace MUST fail closed
            mgr1.lock()
            self.assertFalse(mgr1.is_unlocked)
            with self.assertRaises(PluginContractError) as ctx_lock:
                mgr1.read_encrypted_file("notes/secret.txt.mimienc")
            self.assertEqual(ctx_lock.exception.code, "E_AUTH_REQUIRED")
            self.assertEqual(ctx_lock.exception.details.get("reason"), "workspace_locked")

            # Re-unlock from Vault KEK works
            mgr1.unlock()
            self.assertEqual(mgr1.read_encrypted_file("notes/secret.txt.mimienc"), b"top-secret-alpha")

            # Cross-profile / cross-workspace transplant MUST fail AEAD verification
            mgr2 = WorkspaceCryptoManager(
                profile_id="prof-b",
                workspace_id="ws-1",
                workspace_dir=ws2_dir,
                vault=vault,
            )
            mgr2.initialize_and_unlock()
            self.assertNotEqual(
                build_workspace_aad("prof-a", "ws-1"),
                build_workspace_aad("prof-b", "ws-1"),
            )
            with self.assertRaises(PluginContractError):
                mgr2.decrypt_bytes(raw_disk)

            # User recovery after KEK deletion
            vault.delete_workspace_kek(profile_id="prof-a", workspace_id="ws-1")
            mgr1.lock()
            with self.assertRaises(PluginContractError):
                mgr1.unlock()
            mgr1.recover_with_bundle(bundle, recovery_key)
            self.assertEqual(mgr1.read_encrypted_file("notes/secret.txt.mimienc"), b"top-secret-alpha")

    def test_atomic_migration_rollback_on_crash_and_leak_scanner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws_dir = root / "ws"
            ws_dir.mkdir()
            (ws_dir / "a.txt").write_text("alpha-data", encoding="utf-8")
            (ws_dir / "sub/b.txt").parent.mkdir(parents=True)
            (ws_dir / "sub/b.txt").write_text("bravo-data", encoding="utf-8")

            vault = MimiVault(backend=InMemoryKeychainBackend())
            mgr = WorkspaceCryptoManager(
                profile_id="p1",
                workspace_id="w1",
                workspace_dir=ws_dir,
                vault=vault,
            )
            mgr.initialize_and_unlock()

            # Simulate crash after 1 file -> rollback restores BOTH original plaintext files
            with self.assertRaises(RuntimeError):
                mgr.migrate_plaintext_workspace(crash_after_files=1)
            rb = mgr.rollback_interrupted_migration()
            self.assertEqual(rb["status"], "rolled_back")
            self.assertEqual(rb["restored_files"], 2)
            self.assertEqual((ws_dir / "a.txt").read_text(encoding="utf-8"), "alpha-data")
            self.assertEqual((ws_dir / "sub/b.txt").read_text(encoding="utf-8"), "bravo-data")
            self.assertFalse((ws_dir / "a.txt.mimienc").exists())

            # Clean migration encrypts both and removes plaintext originals
            mig = mgr.migrate_plaintext_workspace()
            self.assertEqual(mig["migrated_files"], 2)
            self.assertFalse((ws_dir / "a.txt").exists())
            self.assertFalse((ws_dir / "sub/b.txt").exists())
            self.assertEqual(mgr.read_encrypted_file("a.txt.mimienc"), b"alpha-data")
            self.assertEqual(mgr.read_encrypted_file("sub/b.txt.mimienc"), b"bravo-data")

            # Leak scanner passes when workspace is encrypted and temp/logs/backups/exports are clean
            tmp_dir = root / "tmp"
            log_dir = root / "logs"
            bak_dir = root / "backups"
            exp_dir = root / "exports"
            for d in (tmp_dir, log_dir, bak_dir, exp_dir):
                d.mkdir()

            canary = "CANARY_SECRET_TOKEN_XYZ987"
            clean_rep = scan_plaintext_leaks(
                directories={
                    "workspace": ws_dir,
                    "temp": tmp_dir,
                    "logs": log_dir,
                    "backups": bak_dir,
                    "exports": exp_dir,
                },
                canary_secrets=[canary],
            )
            self.assertTrue(clean_rep.clean, f"Unexpected findings: {clean_rep.to_dict()}")

            # Create real SQLite DB in WAL mode + leak canary into WAL/log/export
            db_path = tmp_dir / "session.sqlite3"
            conn = sqlite3.connect(str(db_path))
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("CREATE TABLE t (v TEXT);")
            conn.execute("INSERT INTO t (v) VALUES (?);", (canary,))
            conn.commit()
            (log_dir / "debug.log").write_text(f"leaked={canary}\n", encoding="utf-8")
            (exp_dir / "dump.json").write_text(json.dumps({"token": canary}), encoding="utf-8")
            conn.close()

            dirty_rep = scan_plaintext_leaks(
                directories={
                    "workspace": ws_dir,
                    "temp": tmp_dir,
                    "logs": log_dir,
                    "backups": bak_dir,
                    "exports": exp_dir,
                },
                canary_secrets=[canary],
            )
            self.assertFalse(dirty_rep.clean)
            areas_flagged = {f.area for f in dirty_rep.findings}
            self.assertIn("temp", areas_flagged)
            self.assertIn("logs", areas_flagged)
            self.assertIn("exports", areas_flagged)


class MC06TEEAttestationTests(unittest.TestCase):
    def _make_signed_envelope(
        self,
        priv,
        *,
        platform: str = "amd_sev_snp",
        host_os: str = "linux",
        nonce: str = "nonce-123",
        measurement: str = "m-good-001",
        tcb_version: str = "1.55.2",
        signer_key_id: str = "amd-vcek-1",
        peer_fp: str = "fp-peer-abc",
        simulated: bool = False,
        now: datetime | None = None,
    ) -> EvidenceEnvelope:
        t0 = now or datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        env = EvidenceEnvelope(
            platform=platform,
            host_os=host_os,
            nonce=nonce,
            measurement=measurement,
            tcb_version=tcb_version,
            signer_key_id=signer_key_id,
            signer_algorithm="ecdsa-p256",
            report_signature="",
            peer_pubkey_fingerprint=peer_fp,
            issued_at=t0.isoformat().replace("+00:00", "Z"),
            expires_at=(t0 + timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
            simulated=simulated,
        )
        sig = priv.sign(env.canonical_report_bytes(), ec.ECDSA(hashes.SHA256()))
        return EvidenceEnvelope(**{**env.to_dict(), "report_signature": _b64u(sig)})

    def test_tee_verifier_accepts_valid_and_rejects_all_bad_cases(self):
        priv, pem = _gen_p256()
        other_priv, _ = _gen_p256()
        t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)

        policy = AttestationPolicy(
            expected_nonce="nonce-123",
            allowed_measurements=frozenset({"m-good-001"}),
            trusted_signing_keys={"amd-vcek-1": ("ecdsa-p256", pem)},
            min_tcb_version="1.55.0",
            expected_peer_pubkey_fingerprint="fp-peer-abc",
            require_hardware_cvm=True,
        )
        verifier = AttestationVerifier()

        valid = self._make_signed_envelope(priv, now=t0)
        v_ok = verifier.verify(valid, policy, now=t0)
        self.assertTrue(v_ok.verified)
        self.assertEqual(v_ok.security_tier, "HARDWARE_CVM")

        # Bad nonce
        v_nonce = verifier.verify(self._make_signed_envelope(priv, nonce="wrong", now=t0), policy, now=t0)
        self.assertFalse(v_nonce.verified)
        self.assertEqual(v_nonce.failure_reason, "bad_nonce")

        # Wrong measurement
        v_meas = verifier.verify(self._make_signed_envelope(priv, measurement="m-bad", now=t0), policy, now=t0)
        self.assertFalse(v_meas.verified)
        self.assertEqual(v_meas.failure_reason, "wrong_measurement")

        # Untrusted key
        v_key = verifier.verify(self._make_signed_envelope(priv, signer_key_id="rogue", now=t0), policy, now=t0)
        self.assertFalse(v_key.verified)
        self.assertEqual(v_key.failure_reason, "untrusted_signer_key")

        # Forged signature from wrong key
        v_sig = verifier.verify(self._make_signed_envelope(other_priv, now=t0), policy, now=t0)
        self.assertFalse(v_sig.verified)
        self.assertEqual(v_sig.failure_reason, "invalid_report_signature")

        # Expired report
        v_exp = verifier.verify(valid, policy, now=t0 + timedelta(minutes=6))
        self.assertFalse(v_exp.verified)
        self.assertEqual(v_exp.failure_reason, "expired_report")

        # Non-CVM Mac host claiming CVM MUST fail
        v_mac = verifier.verify(
            self._make_signed_envelope(priv, platform="mac_local", host_os="darwin", now=t0),
            policy,
            now=t0,
        )
        self.assertFalse(v_mac.verified)
        self.assertEqual(v_mac.security_tier, "UNVERIFIED")
        self.assertEqual(v_mac.failure_reason, "non_cvm_host_cannot_claim_hardware_cvm")

        # Simulated evidence MUST fail when hardware CVM required
        v_sim = verifier.verify(self._make_signed_envelope(priv, simulated=True, now=t0), policy, now=t0)
        self.assertFalse(v_sim.verified)
        self.assertEqual(v_sim.failure_reason, "simulated_evidence_rejected_for_hardware_cvm")

        # Live host probe on macOS reports honest WAIT_HOST
        live_probe = probe_live_cvm_host()
        self.assertEqual(live_probe["status"], "WAIT_HOST")
        self.assertFalse(live_probe["available"])


if __name__ == "__main__":
    unittest.main()
