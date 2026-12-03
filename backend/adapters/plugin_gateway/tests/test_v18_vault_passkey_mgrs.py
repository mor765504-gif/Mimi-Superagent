"""VNext18 Tests for W14 Mimi Vault, W15 Passkey RP + Cookie/Password Input, and W16 MGRS Continuous Delegation."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fido2.cose import ES256
from fido2.utils import websafe_encode
import fido2.webauthn as wa

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
for p in (str(REPO_ROOT), str(CORE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from assisthub_core.tools.authority import HostAuthority, HostIdentity  # noqa: E402

from adapters.plugin_gateway.contracts import HostIdentityRef, PluginContractError  # noqa: E402
from adapters.plugin_gateway.security import (  # noqa: E402
    AuthorizedCookieImporter,
    CookieCandidate,
    CredentialBroker,
    DelegationStepRequest,
    HostAuthorityAdapter,
    InMemoryWpeCookieManager,
    MacOSKeychainBackend,
    MimiPasskeyRP,
    MimiVault,
    PasswordInjectionContract,
    RevocationFence,
    TempStoreKeychainBackend,
    is_vault_handle,
)
from adapters.plugin_gateway.security.vault import CardReferenceRecord  # noqa: E402


def _make_software_authenticator():
    priv = ec.generate_private_key(ec.SECP256R1())
    cose_key = ES256.from_cryptography_key(priv.public_key())
    cred_id = b"soft-auth-cred-" + os.urandom(8)
    aaguid = b"\x00" * 16
    attested = wa.AttestedCredentialData.create(aaguid, cred_id, cose_key)
    return priv, cred_id, attested


def _make_registration_response(
    *,
    priv,
    cred_id: bytes,
    attested: wa.AttestedCredentialData,
    challenge: str,
    origin: str,
    rp_id: str,
    sign_count: int = 1,
) -> dict:
    rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = wa.AuthenticatorData.FLAG.UP | wa.AuthenticatorData.FLAG.UV | wa.AuthenticatorData.FLAG.AT
    auth_data = wa.AuthenticatorData.create(rp_id_hash, flags, sign_count, attested)
    att_obj = wa.AttestationObject.create("none", auth_data, {})
    client_data = wa.CollectedClientData.create(
        type="webauthn.create",
        challenge=challenge,
        origin=origin,
    )
    return {
        "id": websafe_encode(cred_id),
        "rawId": websafe_encode(cred_id),
        "type": "public-key",
        "response": {
            "clientDataJSON": websafe_encode(client_data),
            "attestationObject": websafe_encode(att_obj),
        },
    }


def _make_authentication_response(
    *,
    priv,
    cred_id: bytes,
    challenge: str,
    origin: str,
    rp_id: str,
    sign_count: int = 2,
) -> dict:
    rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = wa.AuthenticatorData.FLAG.UP | wa.AuthenticatorData.FLAG.UV
    auth_data = wa.AuthenticatorData.create(rp_id_hash, flags, sign_count)
    client_data = wa.CollectedClientData.create(
        type="webauthn.get",
        challenge=challenge,
        origin=origin,
    )
    sig = priv.sign(auth_data + client_data.hash, ec.ECDSA(hashes.SHA256()))
    return {
        "id": websafe_encode(cred_id),
        "rawId": websafe_encode(cred_id),
        "type": "public-key",
        "response": {
            "clientDataJSON": websafe_encode(client_data),
            "authenticatorData": websafe_encode(auth_data),
            "signature": websafe_encode(sig),
        },
    }


class W14MimiVaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-vault-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key_dir = self.root / "keys"
        self.vault_file = self.root / "vault_sealed.json"

    def test_aead_sealing_temp_store_permissions_and_zero_secret_leakage(self):
        secret = "top-secret-api-token-xyz-998877"
        fence = RevocationFence()
        vault = MimiVault(
            backend=TempStoreKeychainBackend(self.key_dir),
            persistence_path=self.vault_file,
            revocation_fence=fence,
        )
        t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        meta = vault.store_secret(
            secret_value=secret,
            principal="user-1",
            profile="work",
            account="acct-a",
            origin="https://api.example.com",
            scope="credential.use",
            grant_id="grant-1",
            grant_generation=1,
            host_generation=1,
            ttl_seconds=120,
            label="work-api",
            now=t0,
        )
        self.assertTrue(is_vault_handle(meta.handle))
        self.assertTrue(meta.handle.startswith("vault://secrets/"))

        # Master key and sealed vault file permissions & zero plaintext on disk
        key_files = list(self.key_dir.glob("mk_*.key"))
        self.assertEqual(len(key_files), 1)
        self.assertEqual(stat.S_IMODE(key_files[0].stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.vault_file.stat().st_mode), 0o600)
        disk_text = self.vault_file.read_text(encoding="utf-8")
        self.assertNotIn(secret, disk_text)

        # Metadata, repr, and sanitized payloads never contain raw secret
        self.assertNotIn(secret, json.dumps(meta.to_dict()))
        self.assertNotIn(secret, repr(vault))
        vault.assert_zero_raw_secrets(meta.to_dict())
        scrubbed = vault.sanitize_payload({"msg": f"leaked {secret}", "password": secret, "handle": meta.handle})
        self.assertNotIn(secret, json.dumps(scrubbed))
        self.assertEqual(scrubbed["handle"], meta.handle)
        self.assertNotIn("password", scrubbed)

        # Exact scope/origin/generation resolves cleanly
        resolved = vault.resolve_secret(
            meta.handle,
            principal="user-1",
            profile="work",
            account="acct-a",
            origin="https://api.example.com:443",
            scope="credential.use",
            grant_id="grant-1",
            grant_generation=1,
            host_generation=1,
            now=t0 + timedelta(seconds=30),
        )
        self.assertEqual(resolved, secret)

        # Cross-principal/profile/account/origin/scope/grant denied
        for override in (
            {"principal": "user-2"},
            {"profile": "personal"},
            {"account": "acct-b"},
            {"origin": "https://evil.example.com"},
            {"scope": "password.fill"},
            {"grant_id": "grant-other"},
        ):
            kwargs = {
                "principal": "user-1",
                "profile": "work",
                "account": "acct-a",
                "origin": "https://api.example.com",
                "scope": "credential.use",
                "grant_id": "grant-1",
                "grant_generation": 1,
                "host_generation": 1,
                "now": t0 + timedelta(seconds=30),
                **override,
            }
            with self.assertRaises(PluginContractError) as ctx:
                vault.resolve_secret(meta.handle, **kwargs)
            self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # Expired fails closed with E_AUTH_EXPIRED
        with self.assertRaises(PluginContractError) as exp_ctx:
            vault.resolve_secret(
                meta.handle,
                principal="user-1",
                profile="work",
                account="acct-a",
                origin="https://api.example.com",
                scope="credential.use",
                grant_id="grant-1",
                grant_generation=1,
                host_generation=1,
                now=t0 + timedelta(seconds=121),
            )
        self.assertEqual(exp_ctx.exception.code, "E_AUTH_EXPIRED")

        # Tampering with sealed ciphertext fails AEAD verification
        with vault._lock:
            rec = vault._records[meta.handle]
            orig_ct = rec.ciphertext
            rec.ciphertext = bytes([orig_ct[0] ^ 0xFF]) + orig_ct[1:]
        with self.assertRaises(PluginContractError) as tag_ctx:
            vault.resolve_secret(
                meta.handle,
                principal="user-1",
                profile="work",
                account="acct-a",
                origin="https://api.example.com",
                scope="credential.use",
                grant_id="grant-1",
                grant_generation=1,
                host_generation=1,
                now=t0 + timedelta(seconds=10),
            )
        self.assertEqual(tag_ctx.exception.code, "E_GRANT_DENIED")

    def test_aba_generation_checks_revocation_and_restart_non_resurrection(self):
        fence = RevocationFence()
        vault = MimiVault(
            backend=TempStoreKeychainBackend(self.key_dir),
            persistence_path=self.vault_file,
            revocation_fence=fence,
        )
        t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        m1 = vault.store_secret(
            secret_value="secret-gen1",
            principal="u1",
            profile="default",
            account="a1",
            origin="https://app.example.com",
            scope="secret.use",
            grant_id="g-aba",
            grant_generation=1,
            host_generation=1,
            now=t0,
        )
        # Advance host generation to 2, then attempt ABA regression back to host_generation=1
        vault.advance_host_generation("u1", "default", "a1", 2)
        with self.assertRaises(PluginContractError) as aba_host:
            vault.resolve_secret(
                m1.handle,
                principal="u1",
                profile="default",
                account="a1",
                origin="https://app.example.com",
                scope="secret.use",
                grant_id="g-aba",
                grant_generation=1,
                host_generation=1,
                now=t0,
            )
        self.assertEqual(aba_host.exception.code, "E_STALE_GENERATION")

        # Fence grant_generation 1 and attempt ABA replay at grant_generation=1
        vault.fence_grant_generation("g-aba", 1)
        with self.assertRaises(PluginContractError) as aba_grant:
            vault.store_secret(
                secret_value="secret-aba-replay",
                principal="u1",
                profile="default",
                account="a1",
                origin="https://app.example.com",
                scope="secret.use",
                grant_id="g-aba",
                grant_generation=1,
                host_generation=2,
                now=t0,
            )
        self.assertEqual(aba_grant.exception.code, "E_STALE_GENERATION")

        # New grant generation 2 works, then immediate revocation via RevocationFence wipes & blocks
        m2 = vault.store_secret(
            secret_value="secret-gen2",
            principal="u1",
            profile="default",
            account="a1",
            origin="https://app.example.com",
            scope="secret.use",
            grant_id="g-aba-2",
            grant_generation=2,
            host_generation=2,
            now=t0,
        )
        fence.revoke("g-aba-2", reason="user_revoked")
        with self.assertRaises(PluginContractError) as rev_ctx:
            vault.resolve_secret(
                m2.handle,
                principal="u1",
                profile="default",
                account="a1",
                origin="https://app.example.com",
                scope="secret.use",
                grant_id="g-aba-2",
                grant_generation=2,
                host_generation=2,
                now=t0,
            )
        self.assertEqual(rev_ctx.exception.code, "E_GRANT_REVOKED")

        # Reload vault from disk: revoked handle & fenced generations cannot resurrect
        reloaded = MimiVault(
            backend=TempStoreKeychainBackend(self.key_dir),
            persistence_path=self.vault_file,
        )
        with self.assertRaises(PluginContractError) as reload_ctx:
            reloaded.resolve_secret(
                m2.handle,
                principal="u1",
                profile="default",
                account="a1",
                origin="https://app.example.com",
                scope="secret.use",
                grant_id="g-aba-2",
                grant_generation=2,
                host_generation=2,
                now=t0,
            )
        self.assertEqual(reload_ctx.exception.code, "E_GRANT_REVOKED")

    def test_macos_keychain_backend_abstraction_with_mocked_keyring(self):
        stored: dict[tuple[str, str], str] = {}

        class _FakeKeyring:
            @staticmethod
            def get_password(service, account):
                return stored.get((service, account))

            @staticmethod
            def set_password(service, account, value):
                stored[(service, account)] = value

            @staticmethod
            def delete_password(service, account):
                stored.pop((service, account), None)

        with patch.dict(sys.modules, {"keyring": _FakeKeyring}):
            vault = MimiVault(backend=MacOSKeychainBackend(use_keyring=True))
            meta = vault.store_secret(
                secret_value="kc-secret-value-123",
                principal="u1",
                profile="default",
                account="a1",
                origin="https://kc.example.com",
                scope="secret.use",
                grant_id="g-kc",
                grant_generation=1,
            )
            self.assertEqual(len(stored), 1)
            self.assertNotIn("kc-secret-value-123", next(iter(stored.values())))
            self.assertEqual(
                vault.resolve_secret(
                    meta.handle,
                    principal="u1",
                    profile="default",
                    account="a1",
                    origin="https://kc.example.com",
                    scope="secret.use",
                    grant_id="g-kc",
                    grant_generation=1,
                ),
                "kc-secret-value-123",
            )

    def test_macos_keychain_cli_never_passes_master_key_in_argv(self):
        raw_key = b"test-only-vault-master-key-00000"
        self.assertEqual(len(raw_key), 32)
        encoded = base64.urlsafe_b64encode(raw_key).decode("ascii")
        backend = MacOSKeychainBackend(use_keyring=False)
        service, account = 'service "with quotes"', "account\\with space's"
        with patch("adapters.plugin_gateway.security.vault.subprocess.run", autospec=True) as run:
            run.side_effect = [
                subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, encoded + "\n", ""),
                subprocess.CompletedProcess([], 0, "", ""),
            ]
            backend.store_master_key(service, account, raw_key)
            self.assertEqual(backend.load_master_key(service, account), raw_key)
            backend.delete_master_key(service, account)
            for call in run.call_args_list:
                argv = " ".join(call.args[0])
                self.assertNotIn(raw_key.decode("ascii"), argv)
                self.assertNotIn(encoded, argv)
            store = run.call_args_list[0]
            self.assertEqual(store.args[0], ["/usr/bin/security", "-i"])
            self.assertEqual(shlex.split(store.kwargs["input"]), [
                "add-generic-password", "-U", "-s", service, "-a", account, "-w", encoded,
            ])
            with self.assertRaisesRegex(PluginContractError, "Invalid Keychain identifier"):
                backend.store_master_key("service\nhelp", account, raw_key)
            self.assertEqual(run.call_count, 3)

    def test_card_reference_allowlist_at_model_and_vault_boundaries(self):
        vault = MimiVault(store_dir=self.key_dir, persistence_path=self.vault_file)
        record = {
            "card_ref": "card_ref_example", "network": "visa", "last4": "0042",
            "exp_month": 3, "exp_year": 2030, "billing_label": "Work", "token_ref": "network_ref_demo",
            "provider": "Test Provider", "status": "active",
        }
        binding = dict(principal="owner", profile="work", account="billing", origin="https://app.example.com",
                       grant_id="payment-grant", grant_generation=1)
        for field in ("pan", "card_number", "cvv", "cvc", "cvv2", "cid", "security_code", "pin", "track1", "track2"):
            with self.subTest(field=field):
                bad_record = dict(record, **{field: "never-return-this-value"})
                with self.assertRaisesRegex(PluginContractError, f"Forbidden card data field: {field}") as error:
                    vault.store_card_reference(bad_record, **binding)
                self.assertNotIn("never-return-this-value", str(error.exception))
                with self.assertRaisesRegex(PluginContractError, f"Forbidden card data field: {field}"):
                    vault.store_secret(secret_value=json.dumps(bad_record), scope="card.reference", **binding)
        for changes in ({"extra": "x"}, {"last4": "１２３４"}, {"exp_month": True}, {"exp_year": "2030"},
                        {"token_ref": {"pan": "x"}}, {"billing_label": "Work 4242-4242-4242-4242"}):
            with self.subTest(changes=changes), self.assertRaises(PluginContractError):
                CardReferenceRecord.from_mapping(record | changes)

        self.assertFalse(self.vault_file.exists())
        meta = vault.store_card_reference(CardReferenceRecord.from_mapping(record), **binding)
        self.assertTrue(meta.handle.startswith("vault://cards/"))
        self.assertNotIn(record["token_ref"], self.vault_file.read_text())
        reloaded = MimiVault(store_dir=self.key_dir, persistence_path=self.vault_file)
        self.assertEqual(reloaded.resolve_card_reference(meta.handle, **binding).to_dict(), record)
        with self.assertRaises(PluginContractError):
            reloaded.resolve_card_reference(meta.handle, **(binding | {"profile": "personal"}))

    def test_delete_and_purge_wipe_scoped_legacy_metadata_and_keep_tombstones(self):
        vault = MimiVault(store_dir=self.key_dir, persistence_path=self.vault_file)
        binding = dict(principal="purged-principal", profile="purged-profile", account="purged-account",
                       origin="https://delete.example.com", scope="secret.use", grant_id="purged-grant",
                       grant_generation=2, host_generation=3)
        second = binding | {"account": "other-purged-account"}
        other_scope = binding | {"principal": "other-user", "profile": "retained", "account": "other-account",
                                 "origin": "https://keep.example.com", "grant_id": "other-grant"}
        first = vault.store_secret(secret_value="first-literal", label="purged-label", **binding)
        another = vault.store_secret(secret_value="second-literal", **second)
        keep = vault.store_secret(secret_value="keep-literal", **other_scope)
        vault.revoke_handle(another.handle)

        # Verify migration using the previous persisted index representation.
        legacy = json.loads(self.vault_file.read_text())
        legacy.update(schema="mimi-vault/1", revoked_handles=[another.handle],
                      host_gen_high_water={"purged-principal|purged-profile|purged-account": 3},
                      grant_gen_high_water={"purged-grant": 2, "other-grant": 2},
                      fenced_grant_generations={"purged-grant": 2})
        self.vault_file.write_text(json.dumps(legacy))
        vault = MimiVault(store_dir=self.key_dir, persistence_path=self.vault_file)

        with self.assertRaisesRegex(PluginContractError, "Cross-scope"):
            vault.delete_handle(first.handle, principal=binding["principal"], profile=binding["profile"],
                                account=second["account"])
        with patch("adapters.plugin_gateway.security.vault.os.replace", side_effect=OSError("test write failure")):
            with self.assertRaises(OSError):
                vault.purge_scope(binding["principal"], binding["profile"])
        owner = {key: binding[key] for key in ("principal", "profile", "account")}
        self.assertEqual(vault.get_metadata(first.handle, **owner).label, "purged-label")
        self.assertTrue(vault.delete_handle(first.handle, **owner))
        self.assertFalse(vault.delete_handle(first.handle, **owner))
        self.assertEqual(vault.purge_scope(binding["principal"], binding["profile"]), 1)
        self.assertEqual(vault.purge_scope(binding["principal"], binding["profile"]), 0)

        raw_dump = self.vault_file.read_text()
        for value in (first.handle, another.handle, "purged-principal", "purged-profile", "purged-account",
                      "delete.example.com", "purged-grant", "purged-label"):
            self.assertNotIn(value, raw_dump)
        persisted = json.loads(raw_dump)
        self.assertEqual(len(persisted["deleted_handles"]), 2)
        for tombstone in persisted["deleted_handles"]:
            self.assertRegex(tombstone, r"^[a-f0-9]{64}$")
        # A stale record merged into the latest document cannot restore deleted metadata.
        persisted["records"].update({handle: legacy["records"][handle] for handle in (first.handle, another.handle)})
        self.vault_file.write_text(json.dumps(persisted))
        reloaded = MimiVault(store_dir=self.key_dir, persistence_path=self.vault_file)
        self.assertEqual(reloaded.resolve_secret(keep.handle, **other_scope), "keep-literal")
        for entry in (first, another):
            with self.assertRaises(PluginContractError) as denied:
                reloaded.resolve_secret(entry.handle, **binding)
            self.assertEqual(denied.exception.code, "E_GRANT_REVOKED")
            with self.assertRaises(PluginContractError):
                reloaded.get_metadata(entry.handle, **owner)
            with self.assertRaises(PluginContractError) as denied:
                reloaded.store_secret(secret_value="new-literal", handle=entry.handle, **other_scope)
            self.assertEqual(denied.exception.code, "E_GRANT_REVOKED")
        with self.assertRaises(PluginContractError) as stale:
            reloaded.store_secret(secret_value="new-literal", **binding)
        self.assertEqual(stale.exception.code, "E_STALE_GENERATION")

    def test_credential_broker_vault_http_transport_and_immediate_revocation(self):
        seen_auth_headers: list[str] = []
        raw_token = "mimi_vault_live_bearer_token_987654"

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                auth = self.headers.get("Authorization", "")
                seen_auth_headers.append(auth)
                body = json.dumps({"ok": True, "echo_auth": auth}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):  # noqa: A003
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        base_url = f"http://127.0.0.1:{server.server_port}"
        fence = RevocationFence()
        vault = MimiVault(backend=TempStoreKeychainBackend(self.key_dir), revocation_fence=fence)
        broker = CredentialBroker(revocation_fence=fence, vault=vault)
        hi = HostIdentityRef(principal="u1", profile="default", account="acct-1", task_scope="t1", generation=1)

        meta = broker.store_vault_credential(
            host_identity=hi,
            installation_id="inst-1",
            plugin_id="acme.vault-client",
            grant_id="grant-v1",
            generation=1,
            origin=base_url,
            access_token=raw_token,
        )
        self.assertTrue(is_vault_handle(meta.handle))

        conn = broker.acquire_vault_connection_handle(
            meta.handle,
            host_identity=hi,
            installation_id="inst-1",
            plugin_id="acme.vault-client",
            grant_id="grant-v1",
            generation=1,
            endpoint=f"{base_url}/api",
        )
        res = broker.invoke_authenticated_http(
            conn,
            host_identity=hi,
            url=f"{base_url}/api/items",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(seen_auth_headers, [f"Bearer {raw_token}"])
        # Echoed token in response body MUST be scrubbed!
        self.assertNotIn(raw_token, res.body_text)
        self.assertNotIn(raw_token, json.dumps(res.receipt))

        # Revoke grant -> immediate pre-transport failure with zero new server hits
        broker.revoke_grant("grant-v1", plugin_id="acme.vault-client")
        with self.assertRaises(PluginContractError) as rev_ctx:
            broker.invoke_authenticated_http(conn, host_identity=hi, url=f"{base_url}/api/items")
        self.assertEqual(rev_ctx.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(len(seen_auth_headers), 1)


class W15PasskeyAndCookiePasswordTests(unittest.TestCase):
    def test_mimi_passkey_rp_vs_third_party_takeover_antireplay_and_revocation(self):
        rp = MimiPasskeyRP(rp_id="mimi.local", allowed_origins=("https://mimi.local",))

        # Clear separation: Mimi's own RP vs third-party Passkey
        own = rp.classify_target("https://mimi.local", target_rp_id="mimi.local")
        self.assertTrue(own.is_mimi_rp)
        self.assertFalse(own.requires_user_takeover)
        self.assertEqual(own.action, "mimi_webauthn_rp")

        third_party = rp.classify_target("https://github.com", target_rp_id="github.com")
        self.assertFalse(third_party.is_mimi_rp)
        self.assertTrue(third_party.requires_user_takeover)
        self.assertEqual(third_party.action, "user_takeover")

        with self.assertRaises(PluginContractError) as tp_ctx:
            rp.begin_registration(
                principal="u1",
                profile="default",
                account="acct-1",
                user_display_name="Alice",
                origin="https://github.com",
            )
        self.assertEqual(tp_ctx.exception.code, "E_AUTH_REQUIRED")
        self.assertTrue(tp_ctx.exception.details.get("requires_user_takeover"))

        # Real WebAuthn registration with ES256 software authenticator
        priv, cred_id, attested = _make_software_authenticator()
        t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        reg_ch = rp.begin_registration(
            principal="u1",
            profile="default",
            account="acct-1",
            user_display_name="Alice",
            device_label="MacBook TouchID",
            origin="https://mimi.local",
            host_generation=1,
            now=t0,
        )
        reg_resp = _make_registration_response(
            priv=priv,
            cred_id=cred_id,
            attested=attested,
            challenge=reg_ch.public_key["challenge"],
            origin="https://mimi.local",
            rp_id="mimi.local",
            sign_count=1,
        )
        dev = rp.complete_registration(
            reg_ch.challenge_id,
            reg_resp,
            principal="u1",
            profile="default",
            account="acct-1",
            origin="https://mimi.local",
            host_generation=1,
            now=t0 + timedelta(seconds=5),
        )
        self.assertFalse(dev.revoked)
        self.assertEqual(dev.sign_count, 1)

        # Replay of registration challenge fails
        with self.assertRaises(PluginContractError) as reg_replay:
            rp.complete_registration(
                reg_ch.challenge_id,
                reg_resp,
                principal="u1",
                profile="default",
                account="acct-1",
                origin="https://mimi.local",
                host_generation=1,
                now=t0 + timedelta(seconds=6),
            )
        self.assertEqual(reg_replay.exception.code, "E_GRANT_DENIED")

        # Authentication ceremony succeeds & advances sign_count
        auth_ch = rp.begin_authentication(
            principal="u1",
            profile="default",
            account="acct-1",
            origin="https://mimi.local",
            host_generation=1,
            now=t0 + timedelta(seconds=10),
        )
        auth_resp = _make_authentication_response(
            priv=priv,
            cred_id=cred_id,
            challenge=auth_ch.public_key["challenge"],
            origin="https://mimi.local",
            rp_id="mimi.local",
            sign_count=2,
        )
        receipt = rp.complete_authentication(
            auth_ch.challenge_id,
            auth_resp,
            principal="u1",
            profile="default",
            account="acct-1",
            origin="https://mimi.local",
            host_generation=1,
            now=t0 + timedelta(seconds=12),
        )
        self.assertEqual(receipt.device_id, dev.device_id)
        self.assertEqual(receipt.sign_count, 2)

        # Anti-replay: reusing authentication challenge fails
        with self.assertRaises(PluginContractError) as auth_replay:
            rp.complete_authentication(
                auth_ch.challenge_id,
                auth_resp,
                principal="u1",
                profile="default",
                account="acct-1",
                origin="https://mimi.local",
                host_generation=1,
                now=t0 + timedelta(seconds=13),
            )
        self.assertEqual(auth_replay.exception.code, "E_GRANT_DENIED")

        # Strict origin / RP validation: wrong origin or wrong rp_id_hash fails
        bad_orig_ch = rp.begin_authentication(
            principal="u1",
            profile="default",
            account="acct-1",
            host_generation=1,
            now=t0 + timedelta(seconds=15),
        )
        bad_orig_resp = _make_authentication_response(
            priv=priv,
            cred_id=cred_id,
            challenge=bad_orig_ch.public_key["challenge"],
            origin="https://evil.example.com",
            rp_id="mimi.local",
            sign_count=3,
        )
        with self.assertRaises(PluginContractError) as bad_orig_ctx:
            rp.complete_authentication(
                bad_orig_ch.challenge_id,
                bad_orig_resp,
                principal="u1",
                profile="default",
                account="acct-1",
                origin="https://mimi.local",
                host_generation=1,
                now=t0 + timedelta(seconds=16),
            )
        self.assertEqual(bad_orig_ctx.exception.code, "E_GRANT_DENIED")

        # Sign-count rollback (cloned authenticator) fails
        clone_ch = rp.begin_authentication(
            principal="u1",
            profile="default",
            account="acct-1",
            host_generation=1,
            now=t0 + timedelta(seconds=20),
        )
        clone_resp = _make_authentication_response(
            priv=priv,
            cred_id=cred_id,
            challenge=clone_ch.public_key["challenge"],
            origin="https://mimi.local",
            rp_id="mimi.local",
            sign_count=2,
        )
        with self.assertRaises(PluginContractError) as clone_ctx:
            rp.complete_authentication(
                clone_ch.challenge_id,
                clone_resp,
                principal="u1",
                profile="default",
                account="acct-1",
                origin="https://mimi.local",
                host_generation=1,
                now=t0 + timedelta(seconds=21),
            )
        self.assertEqual(clone_ctx.exception.code, "E_GRANT_DENIED")

        # Device revocation invalidates pending challenges and blocks future authentication
        pending_before_revoke = rp.begin_authentication(
            principal="u1",
            profile="default",
            account="acct-1",
            device_id=dev.device_id,
            host_generation=2,
            now=t0 + timedelta(seconds=25),
        )
        revoked_meta = rp.revoke_device(dev.device_id, principal="u1", profile="default", account="acct-1")
        self.assertTrue(revoked_meta.revoked)

        with self.assertRaises(PluginContractError):
            rp.complete_authentication(
                pending_before_revoke.challenge_id,
                _make_authentication_response(
                    priv=priv,
                    cred_id=cred_id,
                    challenge=pending_before_revoke.public_key["challenge"],
                    origin="https://mimi.local",
                    rp_id="mimi.local",
                    sign_count=5,
                ),
                principal="u1",
                profile="default",
                account="acct-1",
                origin="https://mimi.local",
                host_generation=2,
                now=t0 + timedelta(seconds=26),
            )
        with self.assertRaises(PluginContractError) as after_rev:
            rp.begin_authentication(
                principal="u1",
                profile="default",
                account="acct-1",
                device_id=dev.device_id,
                host_generation=2,
                now=t0 + timedelta(seconds=27),
            )
        self.assertEqual(after_rev.exception.code, "E_GRANT_REVOKED")

    def test_authorized_cookie_import_validation_and_wpe_injection(self):
        vault = MimiVault()
        t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        future_exp = int((t0 + timedelta(hours=2)).timestamp())
        past_exp = int((t0 - timedelta(minutes=1)).timestamp())
        secret_cookie_val = "sess_cookie_secret_abc123xyz"

        good_cookie = CookieCandidate(
            name="__Host-session",
            value=secret_cookie_val,
            domain="app.example.com",
            path="/",
            secure=True,
            http_only=True,
            same_site="Lax",
            expiry=future_exp,
        )

        # Requires explicit user approval
        with self.assertRaises(PluginContractError) as no_approval:
            AuthorizedCookieImporter.authorize_and_seal(
                vault,
                cookies=[good_cookie],
                principal="u1",
                profile="work",
                account="acct-1",
                authorized_origin="https://app.example.com",
                grant_id="grant-ck1",
                explicit_user_approval=False,
                now=t0,
            )
        self.assertEqual(no_approval.exception.code, "E_GRANT_DENIED")

        # Reject invalid Secure, HttpOnly, domain, path, SameSite, and expired cookies
        bad_cases = [
            CookieCandidate(name="sid", value="v", domain="app.example.com", secure=False, http_only=True, same_site="Lax", expiry=future_exp),
            CookieCandidate(name="sid", value="v", domain="app.example.com", secure=True, http_only=False, same_site="Lax", expiry=future_exp),
            CookieCandidate(name="sid", value="v", domain=".com", secure=True, http_only=True, same_site="Lax", expiry=future_exp),
            CookieCandidate(name="sid", value="v", domain="evil.example.com", secure=True, http_only=True, same_site="Lax", expiry=future_exp),
            CookieCandidate(name="sid", value="v", domain="app.example.com", path="/../admin", secure=True, http_only=True, same_site="Lax", expiry=future_exp),
            CookieCandidate(name="sid", value="v", domain="app.example.com", secure=True, http_only=True, same_site="Invalid", expiry=future_exp),
            CookieCandidate(name="sid", value="v", domain="app.example.com", secure=True, http_only=True, same_site="Lax", expiry=past_exp),
        ]
        for bad in bad_cases:
            with self.assertRaises(PluginContractError):
                AuthorizedCookieImporter.authorize_and_seal(
                    vault,
                    cookies=[bad],
                    principal="u1",
                    profile="work",
                    account="acct-1",
                    authorized_origin="https://app.example.com",
                    grant_id="grant-ck1",
                    explicit_user_approval=True,
                    now=t0,
                )

        # Seal valid cookie -> zero raw cookie bytes in model/UI receipt
        bundle = AuthorizedCookieImporter.authorize_and_seal(
            vault,
            cookies=[good_cookie],
            principal="u1",
            profile="work",
            account="acct-1",
            authorized_origin="https://app.example.com",
            grant_id="grant-ck1",
            grant_generation=1,
            host_generation=1,
            explicit_user_approval=True,
            now=t0,
        )
        self.assertTrue(bundle.vault_handle.startswith("vault://cookies/"))
        self.assertNotIn(secret_cookie_val, json.dumps(bundle.to_dict()))
        vault.assert_zero_raw_secrets(bundle.to_dict())

        # Wrong WPE profile fails closed
        wrong_wpe = InMemoryWpeCookieManager(principal="u1", profile="personal")
        with self.assertRaises(PluginContractError) as wrong_prof:
            AuthorizedCookieImporter.inject_into_wpe(
                vault,
                vault_handle=bundle.vault_handle,
                wpe_cookie_manager=wrong_wpe,
                principal="u1",
                profile="work",
                account="acct-1",
                target_origin="https://app.example.com",
                grant_id="grant-ck1",
                grant_generation=1,
                now=t0,
            )
        self.assertEqual(wrong_prof.exception.code, "E_GRANT_DENIED")
        self.assertEqual(wrong_wpe.snapshot_for_host_test(), [])

        # Matching WPE profile & origin injects cleanly with zero cookie bytes in receipt
        good_wpe = InMemoryWpeCookieManager(principal="u1", profile="work")
        inj_receipt = AuthorizedCookieImporter.inject_into_wpe(
            vault,
            vault_handle=bundle.vault_handle,
            wpe_cookie_manager=good_wpe,
            principal="u1",
            profile="work",
            account="acct-1",
            target_origin="https://app.example.com",
            grant_id="grant-ck1",
            grant_generation=1,
            now=t0 + timedelta(seconds=10),
        )
        self.assertEqual(inj_receipt.injected_count, 1)
        self.assertNotIn(secret_cookie_val, json.dumps(inj_receipt.to_dict()))
        injected = good_wpe.snapshot_for_host_test()
        self.assertEqual(len(injected), 1)
        self.assertEqual(injected[0]["name"], "__Host-session")
        self.assertEqual(injected[0]["value"], secret_cookie_val)

        # Revoking grant stops subsequent injection immediately
        vault.revoke_grant("grant-ck1")
        with self.assertRaises(PluginContractError) as rev_inj:
            AuthorizedCookieImporter.inject_into_wpe(
                vault,
                vault_handle=bundle.vault_handle,
                wpe_cookie_manager=good_wpe,
                principal="u1",
                profile="work",
                account="acct-1",
                target_origin="https://app.example.com",
                grant_id="grant-ck1",
                grant_generation=1,
                now=t0 + timedelta(seconds=11),
            )
        self.assertEqual(rev_inj.exception.code, "E_GRANT_REVOKED")

    def test_controlled_password_injection_handle_contract(self):
        vault = MimiVault()
        pw_contract = PasswordInjectionContract(vault)
        raw_pw = "CorrectHorseBatteryStaple!99"
        t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)

        handle = pw_contract.issue_password_handle(
            password=raw_pw,
            principal="u1",
            profile="default",
            account="acct-1",
            origin="https://login.example.com",
            field_selector="input[type=password]",
            grant_id="grant-pw1",
            grant_generation=1,
            explicit_user_approval=True,
            max_uses=1,
            now=t0,
        )
        self.assertTrue(handle.vault_handle.startswith("vault://passwords/"))
        self.assertNotIn(raw_pw, json.dumps(handle.to_dict()))
        vault.assert_zero_raw_secrets(handle.to_dict())

        # Cross-origin injection is denied
        captured: list[tuple[str, str]] = []
        with self.assertRaises(PluginContractError) as cross_orig:
            pw_contract.inject_password(
                handle,
                target_origin="https://phishing.example.com",
                principal="u1",
                profile="default",
                account="acct-1",
                grant_id="grant-pw1",
                grant_generation=1,
                injector_callback=lambda sel, val: captured.append((sel, val)),
                now=t0 + timedelta(seconds=5),
            )
        self.assertEqual(cross_orig.exception.code, "E_GRANT_DENIED")
        self.assertEqual(captured, [])

        # Authorized injection delivers password strictly to callback and decrements uses_remaining
        receipt = pw_contract.inject_password(
            handle,
            target_origin="https://login.example.com",
            principal="u1",
            profile="default",
            account="acct-1",
            grant_id="grant-pw1",
            grant_generation=1,
            injector_callback=lambda sel, val: captured.append((sel, val)),
            now=t0 + timedelta(seconds=6),
        )
        self.assertEqual(receipt.uses_remaining, 0)
        self.assertNotIn(raw_pw, json.dumps(receipt.to_dict()))
        self.assertEqual(captured, [("input[type=password]", raw_pw)])

        # Second injection fails because max_uses=1
        with self.assertRaises(PluginContractError) as exhausted:
            pw_contract.inject_password(
                handle,
                target_origin="https://login.example.com",
                principal="u1",
                profile="default",
                account="acct-1",
                grant_id="grant-pw1",
                grant_generation=1,
                injector_callback=lambda sel, val: captured.append((sel, val)),
                now=t0 + timedelta(seconds=7),
            )
        self.assertEqual(exhausted.exception.code, "E_GRANT_REVOKED")


class W16MgrsContinuousDelegationTests(unittest.TestCase):
    def setUp(self):
        self.core = HostAuthority()
        self.identity = HostIdentity(
            principal="user-mgrs",
            profile="work",
            account="acct-primary",
            task_scope="task-invoice-sync",
            generation=1,
        )
        self.host_ref = self.core.register(
            current=lambda: self.identity,
            permits=lambda _ident, _dom, _op: True,
        )
        self.fence = RevocationFence()
        self.adapter = HostAuthorityAdapter(
            self.core,
            admin_permits=lambda _ident, _act, _pid: True,
            revocation_fence=self.fence,
        )
        self.t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        self.grant = self.adapter.register_continuous_delegation(
            self.host_ref,
            allowed_sites=("https://billing.example.com",),
            allowed_actions=("read_invoice", "download_pdf"),
            max_budget=5.0,
            ttl_seconds=300,
            now=self.t0,
        )

    def test_continuous_steps_and_all_boundary_takeovers_and_revocation(self):
        # 1. Steps inside active grant proceed continuously without per-step confirmation
        d1 = self.adapter.evaluate_continuous_delegation(
            self.host_ref,
            DelegationStepRequest(
                grant_id=self.grant.grant_id,
                site="https://billing.example.com",
                account="acct-primary",
                action="read_invoice",
                task_scope="task-invoice-sync",
                cost=2.0,
            ),
            now=self.t0 + timedelta(seconds=10),
        )
        self.assertEqual(d1.decision, "allow_continuous")
        self.assertTrue(d1.proceed_without_confirmation)
        self.assertFalse(d1.requires_takeover)
        self.assertAlmostEqual(d1.remaining_budget, 3.0)

        d2 = self.adapter.evaluate_continuous_delegation(
            self.host_ref,
            grant_id=self.grant.grant_id,
            site="https://billing.example.com",
            account="acct-primary",
            action="download_pdf",
            task_scope="task-invoice-sync",
            cost=1.5,
            now=self.t0 + timedelta(seconds=20),
        )
        self.assertEqual(d2.decision, "allow_continuous")
        self.assertTrue(d2.proceed_without_confirmation)
        self.assertAlmostEqual(d2.remaining_budget, 1.5)
        self.assertEqual(d2.steps_used, 2)

        # 2. Boundary crossings trigger MGRS takeover without consuming budget
        boundary_checks = [
            ({"account": "acct-secondary"}, "BOUNDARY_ACCOUNT"),
            ({"site": "https://other.example.com"}, "BOUNDARY_SITE"),
            ({"action": "delete_account"}, "BOUNDARY_ACTION"),
            ({"task_scope": "task-other"}, "BOUNDARY_TASK"),
            ({"cost": 2.0}, "BOUNDARY_BUDGET"),
            ({"now": self.t0 + timedelta(seconds=301)}, "BOUNDARY_EXPIRED"),
            ({"external_auth_prompt": True, "auth_prompt_kind": "passkey"}, "EXTERNAL_AUTH_PROMPT"),
        ]
        for overrides, expected_code in boundary_checks:
            kwargs = {
                "grant_id": self.grant.grant_id,
                "site": "https://billing.example.com",
                "account": "acct-primary",
                "action": "read_invoice",
                "task_scope": "task-invoice-sync",
                "cost": 1.0,
                "now": self.t0 + timedelta(seconds=30),
                **overrides,
            }
            dec = self.adapter.evaluate_continuous_delegation(self.host_ref, **kwargs)
            self.assertEqual(dec.decision, "require_takeover", msg=f"failed for {expected_code}")
            self.assertFalse(dec.proceed_without_confirmation)
            self.assertTrue(dec.requires_takeover)
            self.assertEqual(dec.reason_code, expected_code)
            self.assertAlmostEqual(dec.remaining_budget, 1.5)

        # 3. UNKNOWN effect triggers reconciliation + blocks subsequent steps until resolved
        unk = self.adapter.evaluate_continuous_delegation(
            self.host_ref,
            grant_id=self.grant.grant_id,
            site="https://billing.example.com",
            account="acct-primary",
            action="read_invoice",
            task_scope="task-invoice-sync",
            cost=0.5,
            effect_status="UNKNOWN",
            now=self.t0 + timedelta(seconds=40),
        )
        self.assertEqual(unk.decision, "require_reconciliation")
        self.assertTrue(unk.requires_takeover)
        self.assertTrue(unk.requires_reconciliation)
        self.assertEqual(unk.reason_code, "UNKNOWN_SIDE_EFFECT")
        self.assertIsNotNone(unk.reconciliation_record_id)

        blocked_after_unk = self.adapter.evaluate_continuous_delegation(
            self.host_ref,
            grant_id=self.grant.grant_id,
            site="https://billing.example.com",
            account="acct-primary",
            action="read_invoice",
            task_scope="task-invoice-sync",
            cost=0.5,
            now=self.t0 + timedelta(seconds=41),
        )
        self.assertEqual(blocked_after_unk.decision, "require_reconciliation")
        self.assertFalse(blocked_after_unk.proceed_without_confirmation)

        # Reconcile UNKNOWN -> continuous delegation resumes within remaining budget
        self.assertTrue(
            self.adapter.resolve_delegation_reconciliation(self.grant.grant_id, unk.reconciliation_record_id)
        )
        resumed = self.adapter.evaluate_continuous_delegation(
            self.host_ref,
            grant_id=self.grant.grant_id,
            site="https://billing.example.com",
            account="acct-primary",
            action="read_invoice",
            task_scope="task-invoice-sync",
            cost=0.5,
            now=self.t0 + timedelta(seconds=42),
        )
        self.assertEqual(resumed.decision, "allow_continuous")
        self.assertTrue(resumed.proceed_without_confirmation)

        # 4. Immediate revocation stops new effects immediately
        self.adapter.revoke_grant(self.grant.grant_id, reason="user_stop_now")
        after_rev = self.adapter.evaluate_continuous_delegation(
            self.host_ref,
            grant_id=self.grant.grant_id,
            site="https://billing.example.com",
            account="acct-primary",
            action="read_invoice",
            task_scope="task-invoice-sync",
            cost=0.5,
            now=self.t0 + timedelta(seconds=43),
        )
        self.assertEqual(after_rev.decision, "denied_revoked")
        self.assertFalse(after_rev.proceed_without_confirmation)
        self.assertTrue(after_rev.stopped)
        self.assertEqual(after_rev.reason_code, "E_GRANT_REVOKED")


if __name__ == "__main__":
    unittest.main()
