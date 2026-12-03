"""VNext18 A01–A04 Tests: Unified Mimi Account Authority, Real Cryptographic OIDC/OAuth2 IdP,
WeChat Capability Separation, HostSessions Integration, Offline Passkey Continuity, & Account Deletion.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from fido2.cose import ES256
from fido2.utils import websafe_encode
import fido2.webauthn as wa
import jwt

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = REPO_ROOT / "frontend"
for p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from server.app import App, Request, Response  # noqa: E402
from server.auth.host import HostSessions  # noqa: E402
from server.features.account_auth.feature import register as register_account_auth  # noqa: E402
from server.shared.transport import ApiError  # noqa: E402

from adapters.plugin_gateway.contracts import PluginContractError  # noqa: E402
from adapters.plugin_gateway.security.vault import MimiVault  # noqa: E402
from deploy.mimi_cli.account_auth import (  # noqa: E402
    AccountAuthAuthority,
    AccountAuthError,
    AccountDeletionBlockedError,
    AccountDeletionConfirmationRequiredError,
    AccountLinkError,
    CasdoorProviderRegistry,
    CommercialEntitlementError,
    DevicePairingError,
    DisallowedScopeError,
    OAuthCallbackError,
    OAuthProviderConfig,
    OAuthStateError,
    ProviderCapabilities,
    ProviderConfigError,
    ProviderSurfaceError,
    RedirectUriError,
    SessionAuthError,
    TokenVerificationError,
    build_default_registry,
    compute_pkce_challenge,
)


# ---------------------------------------------------------------------------
# Ephemeral Real Cryptographic OIDC + OAuth2 Server (RSA RS256 + Ed25519 EdDSA)
# ---------------------------------------------------------------------------

def _b64u_int(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_bytes(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


class EphemeralOIDCServer:
    """Local ThreadingHTTPServer implementing real JWKS, RS256/EdDSA ID tokens, PKCE S256, and OAuth2 userinfo."""

    def __init__(self) -> None:
        self.rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.rsa_kid = "rsa-key-1"
        pub_num = self.rsa_priv.public_key().public_numbers()
        self.rsa_jwk = {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": self.rsa_kid,
            "n": _b64u_int(pub_num.n),
            "e": _b64u_int(pub_num.e),
        }

        self.ed_priv = ed25519.Ed25519PrivateKey.generate()
        self.ed_kid = "ed-key-1"
        self.ed_jwk = {
            "kty": "OKP",
            "crv": "Ed25519",
            "use": "sig",
            "alg": "EdDSA",
            "kid": self.ed_kid,
            "x": _b64u_bytes(self.ed_priv.public_key().public_bytes_raw()),
        }

        self.lock = threading.RLock()
        self.codes: dict[str, dict] = {}
        self.access_tokens: dict[str, dict] = {}
        self.override_token_hook = None  # optional test tamper hook

        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def _send_json(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path == "/.well-known/jwks":
                    self._send_json(200, {"keys": [parent.rsa_jwk, parent.ed_jwk]})
                    return
                if parsed.path == "/api/userinfo":
                    auth = self.headers.get("Authorization", "")
                    if not auth.startswith("Bearer "):
                        self._send_json(401, {"error": "unauthorized"})
                        return
                    tok = auth[7:].strip()
                    with parent.lock:
                        user = parent.access_tokens.get(tok)
                    if user is None:
                        self._send_json(401, {"error": "invalid_token"})
                        return
                    self._send_json(200, user)
                    return
                self._send_json(404, {"error": "not_found"})

            def do_POST(self):  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path != "/api/login/oauth/access_token":
                    self._send_json(404, {"error": "not_found"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                form = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
                code = form.get("code", "")
                with parent.lock:
                    entry = parent.codes.pop(code, None)
                if entry is None:
                    self._send_json(400, {"error": "invalid_grant"})
                    return
                if form.get("client_id") != entry["client_id"] or form.get("client_secret") != entry["client_secret"]:
                    self._send_json(401, {"error": "invalid_client"})
                    return
                if form.get("redirect_uri") != entry["redirect_uri"]:
                    self._send_json(400, {"error": "invalid_redirect_uri"})
                    return
                verifier = form.get("code_verifier", "")
                if compute_pkce_challenge(verifier) != entry["code_challenge"]:
                    self._send_json(400, {"error": "invalid_pkce_verifier"})
                    return

                access_tok = f"at_{secrets.token_hex(16)}"
                refresh_tok = f"rt_{secrets.token_hex(16)}"
                with parent.lock:
                    parent.access_tokens[access_tok] = entry["userinfo"]

                resp: dict = {
                    "access_token": access_tok,
                    "refresh_token": refresh_tok,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                }
                if entry.get("openid"):
                    resp["openid"] = entry["openid"]
                if entry.get("unionid"):
                    resp["unionid"] = entry["unionid"]

                if entry["issue_id_token"]:
                    now_ts = int(entry["now_ts"])
                    claims = {
                        "iss": entry["issuer"],
                        "aud": entry["client_id"],
                        "sub": entry["sub"],
                        "nonce": entry["nonce"],
                        "iat": now_ts,
                        "exp": entry.get("exp_ts", now_ts + 600),
                        "name": entry["userinfo"].get("name"),
                        "email": entry["userinfo"].get("email"),
                        "email_verified": entry["userinfo"].get("email_verified", False),
                    }
                    if entry.get("unionid"):
                        claims["unionid"] = entry["unionid"]
                    if entry["alg"] == "EdDSA":
                        id_tok = jwt.encode(
                            claims,
                            parent.ed_priv,
                            algorithm="EdDSA",
                            headers={"kid": parent.ed_kid},
                        )
                    else:
                        id_tok = jwt.encode(
                            claims,
                            parent.rsa_priv,
                            algorithm="RS256",
                            headers={"kid": parent.rsa_kid},
                        )
                    resp["id_token"] = id_tok

                if parent.override_token_hook is not None:
                    resp = parent.override_token_hook(resp, entry)

                self._send_json(200, resp)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._server.server_port
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)

    def simulate_authorize(
        self,
        authorization_url: str,
        *,
        client_secret: str,
        sub: str,
        userinfo: dict | None = None,
        alg: str = "RS256",
        issue_id_token: bool = True,
        openid: str | None = None,
        unionid: str | None = None,
        now_ts: int | None = None,
        exp_ts: int | None = None,
    ) -> dict[str, str]:
        parsed = urlsplit(authorization_url)
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        code = f"code_{secrets.token_hex(12)}"
        ts = int(now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp())
        with self.lock:
            self.codes[code] = {
                "client_id": qs["client_id"],
                "client_secret": client_secret,
                "redirect_uri": qs["redirect_uri"],
                "code_challenge": qs["code_challenge"],
                "nonce": qs["nonce"],
                "sub": sub,
                "issuer": self.base_url,
                "alg": alg,
                "issue_id_token": issue_id_token,
                "openid": openid,
                "unionid": unionid,
                "userinfo": dict(userinfo or {"sub": sub, "openid": openid or sub, "name": "Test User"}),
                "now_ts": ts,
                "exp_ts": exp_ts if exp_ts is not None else ts + 600,
            }
        return {"code": code, "state": qs["state"], "redirect_uri": qs["redirect_uri"]}


# ---------------------------------------------------------------------------
# Software WebAuthn Authenticator Helpers (for real fido2 passkey tests)
# ---------------------------------------------------------------------------

def _make_software_authenticator():
    priv = ec.generate_private_key(ec.SECP256R1())
    cose_key = ES256.from_cryptography_key(priv.public_key())
    cred_id = b"mimi-passkey-" + os.urandom(8)
    attested = wa.AttestedCredentialData.create(b"\x00" * 16, cred_id, cose_key)
    return priv, cred_id, attested


def _make_registration_response(*, priv, cred_id: bytes, attested, challenge: str, origin: str, rp_id: str, sign_count: int = 1) -> dict:
    rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = wa.AuthenticatorData.FLAG.UP | wa.AuthenticatorData.FLAG.UV | wa.AuthenticatorData.FLAG.AT
    auth_data = wa.AuthenticatorData.create(rp_id_hash, flags, sign_count, attested)
    att_obj = wa.AttestationObject.create("none", auth_data, {})
    client_data = wa.CollectedClientData.create(type="webauthn.create", challenge=challenge, origin=origin)
    return {
        "id": websafe_encode(cred_id),
        "rawId": websafe_encode(cred_id),
        "type": "public-key",
        "response": {
            "clientDataJSON": websafe_encode(client_data),
            "attestationObject": websafe_encode(att_obj),
        },
    }


def _make_authentication_response(*, priv, cred_id: bytes, challenge: str, origin: str, rp_id: str, sign_count: int = 2) -> dict:
    rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = wa.AuthenticatorData.FLAG.UP | wa.AuthenticatorData.FLAG.UV
    auth_data = wa.AuthenticatorData.create(rp_id_hash, flags, sign_count)
    client_data = wa.CollectedClientData.create(type="webauthn.get", challenge=challenge, origin=origin)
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


class _DummyRequest:
    def __init__(self, headers: dict[str, str]):
        self.headers = headers


# ---------------------------------------------------------------------------
# Test Suite
# ---------------------------------------------------------------------------

class AccountAuthA01ToA04Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-auth-")
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "auth.sqlite3"
        self.idp = EphemeralOIDCServer()
        self.addCleanup(self.idp.close)
        self.now_dt = datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)
        self.redirect_desktop = "http://127.0.0.1:8787/auth/callback"
        self.redirect_ios = "mimi://auth/callback"
        self.secret_val = "super-secret-oauth-client-secret-999"

        self.registry = self._make_sandbox_registry()
        self.auth = AccountAuthAuthority(
            self.db_path,
            registry=self.registry,
            clock=lambda: self.now_dt,
        )
        self.addCleanup(self.auth.close)

    def _make_sandbox_registry(self) -> CasdoorProviderRegistry:
        base = self.idp.base_url
        overrides = {
            "google": OAuthProviderConfig(
                provider_id="google",
                display_name="Google",
                region_group="international",
                protocol="casdoor_oidc",
                issuer=base,
                authorization_endpoint=f"{base}/login/oauth/authorize",
                token_endpoint=f"{base}/api/login/oauth/access_token",
                userinfo_endpoint=f"{base}/api/userinfo",
                jwks_uri=f"{base}/.well-known/jwks",
                client_id="cid-google",
                client_secret=self.secret_val,
                allowed_redirect_uris=(self.redirect_desktop, self.redirect_ios),
                default_scopes=("openid", "profile"),
                allowed_scopes=frozenset({"openid", "profile", "email"}),
                use_oidc_id_token=True,
                environment="sandbox",
                casdoor_org="mimi",
                casdoor_app="mimi-app",
                capabilities=ProviderCapabilities(
                    supported_surfaces=("desktop_web", "macos_native", "ios_native", "android_native", "cli"),
                ),
            ),
            "apple": OAuthProviderConfig(
                provider_id="apple",
                display_name="Sign in with Apple",
                region_group="international",
                protocol="casdoor_oidc",
                issuer=base,
                authorization_endpoint=f"{base}/login/oauth/authorize",
                token_endpoint=f"{base}/api/login/oauth/access_token",
                jwks_uri=f"{base}/.well-known/jwks",
                client_id="cid-apple",
                client_secret=self.secret_val,
                allowed_redirect_uris=(self.redirect_desktop, self.redirect_ios),
                default_scopes=("openid", "name", "email"),
                allowed_scopes=frozenset({"openid", "profile", "name", "email"}),
                use_oidc_id_token=True,
                environment="sandbox",
                capabilities=ProviderCapabilities(
                    supported_surfaces=("ios_native", "macos_native", "desktop_web", "android_native"),
                ),
            ),
            "qq": OAuthProviderConfig(
                provider_id="qq",
                display_name="QQ",
                region_group="domestic",
                protocol="oauth2",
                issuer=base,
                authorization_endpoint=f"{base}/login/oauth/authorize",
                token_endpoint=f"{base}/api/login/oauth/access_token",
                userinfo_endpoint=f"{base}/api/userinfo",
                client_id="cid-qq",
                client_secret=self.secret_val,
                allowed_redirect_uris=(self.redirect_desktop, self.redirect_ios),
                default_scopes=("get_user_info",),
                allowed_scopes=frozenset({"openid", "profile", "get_user_info"}),
                use_oidc_id_token=False,
                environment="sandbox",
                capabilities=ProviderCapabilities(
                    supported_surfaces=("desktop_web", "macos_native", "ios_native", "android_native"),
                ),
            ),
            "wechat_web_qr": OAuthProviderConfig(
                provider_id="wechat_web_qr",
                display_name="WeChat Web QR",
                region_group="domestic",
                protocol="oauth2",
                issuer=base,
                authorization_endpoint=f"{base}/login/oauth/authorize",
                token_endpoint=f"{base}/api/login/oauth/access_token",
                userinfo_endpoint=f"{base}/api/userinfo",
                client_id="cid-wx-web",
                client_secret=self.secret_val,
                allowed_redirect_uris=(self.redirect_desktop,),
                default_scopes=("snsapi_login",),
                allowed_scopes=frozenset({"openid", "profile", "snsapi_login"}),
                use_oidc_id_token=False,
                environment="sandbox",
                capabilities=ProviderCapabilities(
                    supported_surfaces=("desktop_web", "macos_native"),
                    supports_desktop_web_qr=True,
                ),
            ),
            "wechat_in_app": OAuthProviderConfig(
                provider_id="wechat_in_app",
                display_name="WeChat In-App",
                region_group="domestic",
                protocol="oauth2",
                issuer=base,
                authorization_endpoint=f"{base}/login/oauth/authorize",
                token_endpoint=f"{base}/api/login/oauth/access_token",
                userinfo_endpoint=f"{base}/api/userinfo",
                client_id="cid-wx-h5",
                client_secret=self.secret_val,
                allowed_redirect_uris=(self.redirect_desktop,),
                default_scopes=("snsapi_userinfo",),
                allowed_scopes=frozenset({"openid", "snsapi_base", "snsapi_userinfo"}),
                use_oidc_id_token=False,
                environment="sandbox",
                capabilities=ProviderCapabilities(
                    supported_surfaces=("wechat_in_app_browser",),
                    supports_wechat_in_app=True,
                ),
            ),
            "wechat_mobile_sdk": OAuthProviderConfig(
                provider_id="wechat_mobile_sdk",
                display_name="WeChat Mobile SDK",
                region_group="domestic",
                protocol="oauth2",
                issuer=base,
                authorization_endpoint=f"{base}/login/oauth/authorize",
                token_endpoint=f"{base}/api/login/oauth/access_token",
                userinfo_endpoint=f"{base}/api/userinfo",
                client_id="cid-wx-sdk",
                client_secret=self.secret_val,
                allowed_redirect_uris=(self.redirect_ios,),
                default_scopes=("snsapi_userinfo",),
                allowed_scopes=frozenset({"openid", "snsapi_userinfo"}),
                use_oidc_id_token=False,
                environment="sandbox",
                capabilities=ProviderCapabilities(
                    supported_surfaces=("ios_native", "android_native"),
                    supports_native_mobile_sdk=True,
                ),
            ),
        }
        return build_default_registry(casdoor_endpoint=base, overrides=overrides)

    # ------------------------------------------------------------------
    # 1. SQLite WAL, 0600 permissions, & HostSessions integration
    # ------------------------------------------------------------------
    def test_sqlite_wal_0600_permissions_and_host_sessions_integration(self):
        mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
        self.assertEqual(mode, 0o600)

        conn = sqlite3.connect(str(self.db_path))
        try:
            journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(journal.lower(), "wal")
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            for req in (
                "mimi_accounts",
                "account_identities",
                "account_sessions",
                "device_pairings",
                "oauth_transactions",
                "auth_audit_log",
            ):
                self.assertIn(req, tables)
        finally:
            conn.close()

        # Login with Google OIDC
        req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        cb = self.idp.simulate_authorize(
            req.authorization_url,
            client_secret=self.secret_val,
            sub="google-sub-001",
            userinfo={"name": "Alice", "email": "alice@example.com", "email_verified": True},
            now_ts=int(self.now_dt.timestamp()),
        )
        res = self.auth.complete_oauth_callback(**cb)
        self.assertTrue(res.created_new_account)

        # Verify raw session token is hashed (NOT stored in plaintext)
        conn = sqlite3.connect(str(self.db_path))
        try:
            row = conn.execute(
                "SELECT token_hash FROM account_sessions WHERE session_id = ?",
                (res.session.session_id,),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertNotEqual(row[0], res.raw_session_token)
            self.assertEqual(row[0], hashlib.sha256(res.raw_session_token.encode()).hexdigest())
        finally:
            conn.close()

        # HostSessions integration
        hs: HostSessions = self.auth.make_host_sessions(
            default_profile="work",
            allowed_seats_for=lambda acct: [f"seat:{acct}"],
        )
        # Forged header without valid session -> anonymous
        anon = hs(_DummyRequest({"X-Principal": res.account.account_id, "X-Account-Id": res.account.account_id}))
        self.assertFalse(anon["authenticated"])
        self.assertIsNone(anon["principal"])

        # Valid Bearer token -> authenticated
        facts_bearer = hs(_DummyRequest({"Authorization": f"Bearer {res.raw_session_token}"}))
        self.assertTrue(facts_bearer["authenticated"])
        self.assertEqual(facts_bearer["principal"], res.account.account_id)
        self.assertEqual(facts_bearer["profile"], "work")
        self.assertEqual(facts_bearer["allowed_seats"], [f"seat:{res.account.account_id}"])

        # Valid Cookie -> authenticated
        facts_cookie = hs(_DummyRequest({"Cookie": f"mimi_session={res.raw_session_token}"}))
        self.assertTrue(facts_cookie["authenticated"])
        self.assertEqual(facts_cookie["principal"], res.account.account_id)

        # Session rotation invalidates old token immediately
        new_sess, new_tok = self.auth.rotate_session(res.raw_session_token)
        self.assertEqual(new_sess.generation, 2)
        self.assertFalse(hs(_DummyRequest({"Authorization": f"Bearer {res.raw_session_token}"}))["authenticated"])
        self.assertTrue(hs(_DummyRequest({"Authorization": f"Bearer {new_tok}"}))["authenticated"])

        # Logout revokes session
        self.auth.logout(new_tok)
        self.assertFalse(hs(_DummyRequest({"Authorization": f"Bearer {new_tok}"}))["authenticated"])

    # ------------------------------------------------------------------
    # 2. Full Real Flows: Google (RS256), Apple (EdDSA), QQ, WeChat Variants
    # ------------------------------------------------------------------
    def test_full_oidc_and_oauth2_flows_google_apple_qq_wechat_variants(self):
        now_ts = int(self.now_dt.timestamp())

        # Google RS256 OIDC + returning login
        g1_req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        g1_cb = self.idp.simulate_authorize(
            g1_req.authorization_url,
            client_secret=self.secret_val,
            sub="g-user-42",
            alg="RS256",
            userinfo={"name": "Grace", "email": "grace@example.com", "email_verified": True},
            now_ts=now_ts,
        )
        g1 = self.auth.complete_oauth_callback(**g1_cb)
        self.assertTrue(g1.created_new_account)

        g2_req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        g2_cb = self.idp.simulate_authorize(
            g2_req.authorization_url,
            client_secret=self.secret_val,
            sub="g-user-42",
            alg="RS256",
            userinfo={"name": "Grace", "email": "grace@example.com", "email_verified": True},
            now_ts=now_ts,
        )
        g2 = self.auth.complete_oauth_callback(**g2_cb)
        self.assertFalse(g2.created_new_account)
        self.assertEqual(g2.account.account_id, g1.account.account_id)

        # Apple EdDSA OIDC on iOS native
        a_req = self.auth.begin_oauth_login("apple", redirect_uri=self.redirect_ios, client_surface="ios_native")
        a_cb = self.idp.simulate_authorize(
            a_req.authorization_url,
            client_secret=self.secret_val,
            sub="apple-sub-009",
            alg="EdDSA",
            userinfo={"name": "Apple User", "email": "priv@privaterelay.appleid.com", "email_verified": True},
            now_ts=now_ts,
        )
        a_res = self.auth.complete_oauth_callback(**a_cb)
        self.assertTrue(a_res.created_new_account)
        self.assertNotEqual(a_res.account.account_id, g1.account.account_id)

        # QQ OAuth2 + userinfo
        q_req = self.auth.begin_oauth_login("qq", redirect_uri=self.redirect_desktop, client_surface="desktop_web")
        q_cb = self.idp.simulate_authorize(
            q_req.authorization_url,
            client_secret=self.secret_val,
            sub="qq-openid-777",
            openid="qq-openid-777",
            issue_id_token=False,
            userinfo={"openid": "qq-openid-777", "nickname": "QQ小秘"},
            now_ts=now_ts,
        )
        q_res = self.auth.complete_oauth_callback(**q_cb)
        self.assertTrue(q_res.created_new_account)
        self.assertEqual(q_res.identity.subject, "qq-openid-777")

        # WeChat Web QR + WeChat Mobile SDK sharing verified unionid -> same Mimi account
        w_web_req = self.auth.begin_oauth_login(
            "wechat_web_qr", redirect_uri=self.redirect_desktop, client_surface="desktop_web"
        )
        w_web_cb = self.idp.simulate_authorize(
            w_web_req.authorization_url,
            client_secret=self.secret_val,
            sub="wx-open-web-1",
            openid="wx-open-web-1",
            unionid="wx-union-shared-1",
            issue_id_token=False,
            userinfo={"openid": "wx-open-web-1", "unionid": "wx-union-shared-1", "nickname": "微信用户"},
            now_ts=now_ts,
        )
        w_web = self.auth.complete_oauth_callback(**w_web_cb)
        self.assertTrue(w_web.created_new_account)

        w_sdk_req = self.auth.begin_oauth_login(
            "wechat_mobile_sdk", redirect_uri=self.redirect_ios, client_surface="ios_native"
        )
        w_sdk_cb = self.idp.simulate_authorize(
            w_sdk_req.authorization_url,
            client_secret=self.secret_val,
            sub="wx-open-sdk-2",
            openid="wx-open-sdk-2",
            unionid="wx-union-shared-1",
            issue_id_token=False,
            userinfo={"openid": "wx-open-sdk-2", "unionid": "wx-union-shared-1", "nickname": "微信用户"},
            now_ts=now_ts,
        )
        w_sdk = self.auth.complete_oauth_callback(**w_sdk_cb)
        self.assertFalse(w_sdk.created_new_account)
        self.assertEqual(w_sdk.account.account_id, w_web.account.account_id)

        # WeChat In-App Browser
        w_h5_req = self.auth.begin_oauth_login(
            "wechat_in_app", redirect_uri=self.redirect_desktop, client_surface="wechat_in_app_browser"
        )
        w_h5_cb = self.idp.simulate_authorize(
            w_h5_req.authorization_url,
            client_secret=self.secret_val,
            sub="wx-open-h5-9",
            openid="wx-open-h5-9",
            unionid="wx-union-other-9",
            issue_id_token=False,
            userinfo={"openid": "wx-open-h5-9", "unionid": "wx-union-other-9", "nickname": "H5用户"},
            now_ts=now_ts,
        )
        w_h5 = self.auth.complete_oauth_callback(**w_h5_cb)
        self.assertNotEqual(w_h5.account.account_id, w_web.account.account_id)

    # ------------------------------------------------------------------
    # 3. WeChat Surface Separation, Explicit Region Switcher, Apple 4.8/5.1.1
    # ------------------------------------------------------------------
    def test_wechat_surface_separation_region_switcher_and_apple_4_8(self):
        # Never pretend WeChat web QR works on native iOS/Android or in-app browser
        with self.assertRaises(ProviderSurfaceError):
            self.auth.begin_oauth_login("wechat_web_qr", redirect_uri=self.redirect_desktop, client_surface="ios_native")
        with self.assertRaises(ProviderSurfaceError):
            self.auth.begin_oauth_login("wechat_web_qr", redirect_uri=self.redirect_desktop, client_surface="android_native")
        with self.assertRaises(ProviderSurfaceError):
            self.auth.begin_oauth_login("wechat_in_app", redirect_uri=self.redirect_desktop, client_surface="desktop_web")
        with self.assertRaises(ProviderSurfaceError):
            self.auth.begin_oauth_login("wechat_mobile_sdk", redirect_uri=self.redirect_ios, client_surface="desktop_web")

        # Domestic vs International entry options + explicit switching (never IP-locked)
        dom_web = self.registry.get_login_entry_options(
            region="domestic", client_surface="desktop_web", client_ip="8.8.8.8"
        )
        self.assertFalse(dom_web["ip_geo_locked"])
        self.assertTrue(dom_web["explicit_region_switcher"])
        self.assertIn("qq", dom_web["provider_ids"])
        self.assertIn("wechat_web_qr", dom_web["provider_ids"])
        self.assertNotIn("wechat_mobile_sdk", dom_web["provider_ids"])

        intl_ios = self.registry.get_login_entry_options(
            region="international", client_surface="ios_native", client_ip="114.114.114.114"
        )
        self.assertIn("google", intl_ios["provider_ids"])
        self.assertIn("apple", intl_ios["provider_ids"])
        self.assertTrue(intl_ios["apple_4_8_compliant"])
        self.assertTrue(intl_ios["apple_5_1_1_deletion_supported"])

        # Domestic iOS also enforces Apple 4.8 alongside QQ/WeChat Mobile SDK
        dom_ios = self.registry.get_login_entry_options(region="domestic", client_surface="ios_native")
        self.assertIn("wechat_mobile_sdk", dom_ios["provider_ids"])
        self.assertIn("apple", dom_ios["provider_ids"])
        self.assertNotIn("wechat_web_qr", dom_ios["provider_ids"])
        self.assertTrue(dom_ios["apple_4_8_compliant"])

    # ------------------------------------------------------------------
    # 4. Security Negative Tests & Zero Secret Leakage
    # ------------------------------------------------------------------
    def test_security_csrf_open_redirect_expired_replay_alg_none_nonce_and_scopes(self):
        # Open redirect rejected
        with self.assertRaises(RedirectUriError):
            self.auth.begin_oauth_login("google", redirect_uri="https://evil.example.com/steal")
        with self.assertRaises(RedirectUriError):
            self.auth.begin_oauth_login("google", redirect_uri="javascript:alert(1)")
        with self.assertRaises(RedirectUriError):
            self.auth.begin_oauth_login("google", redirect_uri=f"{self.redirect_desktop}?extra=1")

        # Forbidden content/mail/drive scopes rejected
        for bad_scope in (
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/drive",
            "wechat.messages",
            "qq.messages",
        ):
            with self.assertRaises(DisallowedScopeError):
                self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop, scopes=("openid", bad_scope))

        # Unknown state (CSRF) rejected
        with self.assertRaises(OAuthStateError):
            self.auth.complete_oauth_callback(state="forged-csrf-state", code="c1", redirect_uri=self.redirect_desktop)

        # State replay rejected
        req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        cb = self.idp.simulate_authorize(
            req.authorization_url,
            client_secret=self.secret_val,
            sub="replay-user",
            now_ts=int(self.now_dt.timestamp()),
        )
        self.auth.complete_oauth_callback(**cb)
        with self.assertRaises(OAuthStateError):
            self.auth.complete_oauth_callback(**cb)

        # Expired state rejected & cannot be replayed
        exp_req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        exp_cb = self.idp.simulate_authorize(
            exp_req.authorization_url,
            client_secret=self.secret_val,
            sub="exp-user",
            now_ts=int(self.now_dt.timestamp()),
        )
        self.now_dt = self.now_dt + timedelta(seconds=600)
        with self.assertRaises(OAuthStateError):
            self.auth.complete_oauth_callback(**exp_cb)
        with self.assertRaises(OAuthStateError):
            self.auth.complete_oauth_callback(**exp_cb)

        # User denial callback issues NO session
        deny_req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        with self.assertRaises(OAuthCallbackError):
            self.auth.complete_oauth_callback(
                state=deny_req.state,
                redirect_uri=self.redirect_desktop,
                error="access_denied",
                error_description="user cancelled",
            )

        # alg=none JWT rejected
        def _tamper_alg_none(resp: dict, entry: dict) -> dict:
            hdr = _b64u_bytes(json.dumps({"alg": "none", "typ": "JWT"}).encode())
            pl = _b64u_bytes(
                json.dumps({
                    "iss": entry["issuer"],
                    "aud": entry["client_id"],
                    "sub": entry["sub"],
                    "nonce": entry["nonce"],
                    "exp": int(self.now_dt.timestamp()) + 600,
                }).encode()
            )
            resp["id_token"] = f"{hdr}.{pl}."
            return resp

        self.idp.override_token_hook = _tamper_alg_none
        try:
            r_alg = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
            cb_alg = self.idp.simulate_authorize(
                r_alg.authorization_url,
                client_secret=self.secret_val,
                sub="alg-none-attacker",
                now_ts=int(self.now_dt.timestamp()),
            )
            with self.assertRaises(TokenVerificationError) as ctx:
                self.auth.complete_oauth_callback(**cb_alg)
            self.assertEqual(ctx.exception.code, "E_ALG_NONE_REJECTED")
        finally:
            self.idp.override_token_hook = None

        # Wrong nonce rejected
        def _tamper_nonce(resp: dict, entry: dict) -> dict:
            claims = {
                "iss": entry["issuer"],
                "aud": entry["client_id"],
                "sub": entry["sub"],
                "nonce": "wrong-nonce",
                "exp": int(self.now_dt.timestamp()) + 600,
            }
            resp["id_token"] = jwt.encode(claims, self.idp.rsa_priv, algorithm="RS256", headers={"kid": self.idp.rsa_kid})
            return resp

        self.idp.override_token_hook = _tamper_nonce
        try:
            r_nonce = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
            cb_nonce = self.idp.simulate_authorize(
                r_nonce.authorization_url,
                client_secret=self.secret_val,
                sub="nonce-attacker",
                now_ts=int(self.now_dt.timestamp()),
            )
            with self.assertRaises(TokenVerificationError) as ctx:
                self.auth.complete_oauth_callback(**cb_nonce)
            self.assertEqual(ctx.exception.code, "E_NONCE_MISMATCH")
        finally:
            self.idp.override_token_hook = None

        # Wrong issuer, wrong audience, expired exp, and wrong signing key rejected
        rogue_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for label, hook_fn in (
            (
                "wrong_iss",
                lambda resp, entry: {
                    **resp,
                    "id_token": jwt.encode(
                        {
                            "iss": "https://evil-idp.example.com",
                            "aud": entry["client_id"],
                            "sub": entry["sub"],
                            "nonce": entry["nonce"],
                            "exp": int(self.now_dt.timestamp()) + 600,
                        },
                        self.idp.rsa_priv,
                        algorithm="RS256",
                        headers={"kid": self.idp.rsa_kid},
                    ),
                },
            ),
            (
                "wrong_aud",
                lambda resp, entry: {
                    **resp,
                    "id_token": jwt.encode(
                        {
                            "iss": entry["issuer"],
                            "aud": "other-app-client-id",
                            "sub": entry["sub"],
                            "nonce": entry["nonce"],
                            "exp": int(self.now_dt.timestamp()) + 600,
                        },
                        self.idp.rsa_priv,
                        algorithm="RS256",
                        headers={"kid": self.idp.rsa_kid},
                    ),
                },
            ),
            (
                "expired_exp",
                lambda resp, entry: {
                    **resp,
                    "id_token": jwt.encode(
                        {
                            "iss": entry["issuer"],
                            "aud": entry["client_id"],
                            "sub": entry["sub"],
                            "nonce": entry["nonce"],
                            "exp": int(self.now_dt.timestamp()) - 120,
                        },
                        self.idp.rsa_priv,
                        algorithm="RS256",
                        headers={"kid": self.idp.rsa_kid},
                    ),
                },
            ),
            (
                "bad_sig",
                lambda resp, entry: {
                    **resp,
                    "id_token": jwt.encode(
                        {
                            "iss": entry["issuer"],
                            "aud": entry["client_id"],
                            "sub": entry["sub"],
                            "nonce": entry["nonce"],
                            "exp": int(self.now_dt.timestamp()) + 600,
                        },
                        rogue_rsa,
                        algorithm="RS256",
                        headers={"kid": self.idp.rsa_kid},
                    ),
                },
            ),
            (
                "missing_id_token",
                lambda resp, _entry: {k: v for k, v in resp.items() if k != "id_token"},
            ),
        ):
            self.idp.override_token_hook = hook_fn
            try:
                r_bad = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
                cb_bad = self.idp.simulate_authorize(
                    r_bad.authorization_url,
                    client_secret=self.secret_val,
                    sub=f"attacker-{label}",
                    now_ts=int(self.now_dt.timestamp()),
                )
                with self.assertRaises(TokenVerificationError, msg=f"Expected rejection for {label}"):
                    self.auth.complete_oauth_callback(**cb_bad)
            finally:
                self.idp.override_token_hook = None

        # Verify code_verifier is wiped after transaction consumption
        conn = sqlite3.connect(str(self.db_path))
        try:
            leftover = conn.execute(
                "SELECT COUNT(*) FROM oauth_transactions WHERE consumed = 1 AND code_verifier IS NOT NULL"
            ).fetchone()[0]
            self.assertEqual(leftover, 0)
        finally:
            conn.close()

        # Verify secrets / refresh tokens NEVER appear in repr, public dict, or audit logs
        g_cfg = self.registry.get("google")
        self.assertNotIn(self.secret_val, repr(g_cfg))
        self.assertNotIn(self.secret_val, json.dumps(g_cfg.to_public_dict()))
        audit_dump = json.dumps(self.auth.list_audit_events(limit=200))
        self.assertNotIn(self.secret_val, audit_dump)
        self.assertNotIn("rt_", audit_dump)
        self.assertNotIn("mimi_sess_", audit_dump)

    # ------------------------------------------------------------------
    # 5. Cross-User Isolation, No Email Auto-Merge, & Explicit Link/Unlink
    # ------------------------------------------------------------------
    def test_cross_user_isolation_no_email_auto_merge_and_explicit_linking(self):
        now_ts = int(self.now_dt.timestamp())
        # User A signs in with Google (shared@example.com)
        ga_req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        ga_cb = self.idp.simulate_authorize(
            ga_req.authorization_url,
            client_secret=self.secret_val,
            sub="google-alice",
            userinfo={"name": "Alice", "email": "shared@example.com", "email_verified": True},
            now_ts=now_ts,
        )
        res_a = self.auth.complete_oauth_callback(**ga_cb)

        # User B signs in with Apple with IDENTICAL verified email & nickname -> MUST NOT auto-merge!
        ab_req = self.auth.begin_oauth_login("apple", redirect_uri=self.redirect_desktop)
        ab_cb = self.idp.simulate_authorize(
            ab_req.authorization_url,
            client_secret=self.secret_val,
            sub="apple-bob",
            userinfo={"name": "Alice", "email": "shared@example.com", "email_verified": True},
            now_ts=now_ts,
        )
        res_b = self.auth.complete_oauth_callback(**ab_cb)
        self.assertNotEqual(res_a.account.account_id, res_b.account.account_id)

        # Linking requires proof of BOTH active session AND new provider callback
        link_req = self.auth.begin_oauth_link(res_a.raw_session_token, "qq", redirect_uri=self.redirect_desktop)
        link_cb = self.idp.simulate_authorize(
            link_req.authorization_url,
            client_secret=self.secret_val,
            sub="qq-alice-1",
            openid="qq-alice-1",
            issue_id_token=False,
            userinfo={"openid": "qq-alice-1", "nickname": "AliceQQ"},
            now_ts=now_ts,
        )
        # Missing active session -> rejected
        with self.assertRaises(AccountLinkError):
            self.auth.complete_oauth_callback(**link_cb)

        # Cross-session link takeover (User B submitting session B for User A's link tx) -> rejected
        cross_link_req = self.auth.begin_oauth_link(res_a.raw_session_token, "qq", redirect_uri=self.redirect_desktop)
        cross_link_cb = self.idp.simulate_authorize(
            cross_link_req.authorization_url,
            client_secret=self.secret_val,
            sub="qq-alice-1",
            openid="qq-alice-1",
            issue_id_token=False,
            userinfo={"openid": "qq-alice-1", "nickname": "AliceQQ"},
            now_ts=now_ts,
        )
        with self.assertRaises(AccountLinkError):
            self.auth.complete_oauth_callback(**cross_link_cb, active_session_token=res_b.raw_session_token)

        # Valid link with User A's session
        link_req2 = self.auth.begin_oauth_link(res_a.raw_session_token, "qq", redirect_uri=self.redirect_desktop)
        link_cb2 = self.idp.simulate_authorize(
            link_req2.authorization_url,
            client_secret=self.secret_val,
            sub="qq-alice-1",
            openid="qq-alice-1",
            issue_id_token=False,
            userinfo={"openid": "qq-alice-1", "nickname": "AliceQQ"},
            now_ts=now_ts,
        )
        linked = self.auth.complete_oauth_callback(**link_cb2, active_session_token=res_a.raw_session_token)
        self.assertEqual(linked.account.account_id, res_a.account.account_id)
        self.assertEqual(len(self.auth.list_identities(res_a.raw_session_token)), 2)

        # User B trying to link User A's already-bound QQ identity -> rejected!
        hijack_req = self.auth.begin_oauth_link(res_b.raw_session_token, "qq", redirect_uri=self.redirect_desktop)
        hijack_cb = self.idp.simulate_authorize(
            hijack_req.authorization_url,
            client_secret=self.secret_val,
            sub="qq-alice-1",
            openid="qq-alice-1",
            issue_id_token=False,
            userinfo={"openid": "qq-alice-1", "nickname": "AliceQQ"},
            now_ts=now_ts,
        )
        with self.assertRaises(AccountLinkError) as ctx:
            self.auth.complete_oauth_callback(**hijack_cb, active_session_token=res_b.raw_session_token)
        self.assertEqual(ctx.exception.code, "E_IDENTITY_ALREADY_BOUND")

        # Unlink QQ succeeds, but unlinking last remaining identity (Google) is blocked
        self.auth.unlink_identity(res_a.raw_session_token, identity_id=linked.identity.identity_id)
        remaining = self.auth.list_identities(res_a.raw_session_token)
        self.assertEqual(len(remaining), 1)
        with self.assertRaises(AccountLinkError):
            self.auth.unlink_identity(res_a.raw_session_token, identity_id=remaining[0].identity_id)

    # ------------------------------------------------------------------
    # 6. Concurrent First-Time Signup Idempotency
    # ------------------------------------------------------------------
    def test_concurrent_first_time_signup_idempotent(self):
        now_ts = int(self.now_dt.timestamp())
        callbacks = []
        for _ in range(8):
            r = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
            cb = self.idp.simulate_authorize(
                r.authorization_url,
                client_secret=self.secret_val,
                sub="concurrent-user-001",
                userinfo={"name": "Concurrent", "email": "conc@example.com"},
                now_ts=now_ts,
            )
            callbacks.append(cb)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda c: self.auth.complete_oauth_callback(**c), callbacks))

        account_ids = {r.account.account_id for r in results}
        self.assertEqual(len(account_ids), 1)
        self.assertEqual(sum(1 for r in results if r.created_new_account), 1)

    # ------------------------------------------------------------------
    # 7. Device Pairing, Unbinding, & Cold-Restart Persistence
    # ------------------------------------------------------------------
    def test_device_pairing_unbinding_and_cold_restart_persistence(self):
        now_ts = int(self.now_dt.timestamp())
        r1 = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        cb1 = self.idp.simulate_authorize(
            r1.authorization_url, client_secret=self.secret_val, sub="dev-user-1", now_ts=now_ts
        )
        u1 = self.auth.complete_oauth_callback(**cb1, device_label="Alice MacBook", platform="macos_native")

        r2 = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        cb2 = self.idp.simulate_authorize(
            r2.authorization_url, client_secret=self.secret_val, sub="dev-user-2", now_ts=now_ts
        )
        u2 = self.auth.complete_oauth_callback(**cb2)

        assert u1.device is not None
        # Cross-user unbind rejected
        with self.assertRaises(DevicePairingError):
            self.auth.unbind_device(u2.raw_session_token, device_id=u1.device.device_id)

        # Pair second device & cold restart
        dev2 = self.auth.pair_device(u1.raw_session_token, device_label="Alice iPhone", platform="ios_native")
        self.auth.close()

        restarted = AccountAuthAuthority(self.db_path, registry=self.registry, clock=lambda: self.now_dt)
        self.addCleanup(restarted.close)
        devices = restarted.list_devices(u1.raw_session_token)
        self.assertEqual(len(devices), 2)

        # Unbind initial device revokes its session
        restarted.unbind_device(u1.raw_session_token, device_id=u1.device.device_id)
        with self.assertRaises(SessionAuthError):
            restarted.verify_session_token(u1.raw_session_token)
        self.assertEqual(dev2.account_id, u1.account.account_id)

    # ------------------------------------------------------------------
    # 8. Local Passkey & Local Account Offline Continuity (No T0 Bypass)
    # ------------------------------------------------------------------
    def test_local_passkey_and_local_account_offline_continuity_no_t0_bypass(self):
        priv, cred_id, attested = _make_software_authenticator()
        origin = "https://mimi.local"
        rp_id = "mimi.local"

        reg_ch = self.auth.begin_local_passkey_signup(display_name="Offline Owner", device_label="Mac TouchID", origin=origin)
        reg_resp = _make_registration_response(
            priv=priv,
            cred_id=cred_id,
            attested=attested,
            challenge=reg_ch["publicKey"]["challenge"],
            origin=origin,
            rp_id=rp_id,
            sign_count=1,
        )
        signup = self.auth.complete_local_passkey_signup(reg_ch["challenge_id"], reg_resp, origin=origin)
        self.assertTrue(signup.created_new_account)
        self.assertEqual(signup.account.hosted_balance_micros, 0)

        # Local account offline registration too
        local_acct = self.auth.register_local_account(username="selfhost-admin", passphrase="strong-passphrase-123")
        self.assertTrue(local_acct.created_new_account)

        # Shut down central OIDC IdP & cold-restart authority -> offline local auth still works!
        self.idp.close()
        self.auth.close()

        offline_auth = AccountAuthAuthority(self.db_path, registry=self.registry, clock=lambda: self.now_dt)
        self.addCleanup(offline_auth.close)

        auth_ch = offline_auth.begin_local_passkey_login(account_id=signup.account.account_id, origin=origin)
        auth_resp = _make_authentication_response(
            priv=priv,
            cred_id=cred_id,
            challenge=auth_ch["publicKey"]["challenge"],
            origin=origin,
            rp_id=rp_id,
            sign_count=2,
        )
        pk_login = offline_auth.complete_local_passkey_login(
            account_id=signup.account.account_id,
            challenge_id=auth_ch["challenge_id"],
            response=auth_resp,
            origin=origin,
        )
        self.assertEqual(pk_login.account.account_id, signup.account.account_id)

        la_login = offline_auth.authenticate_local_account(
            username="selfhost-admin", passphrase="strong-passphrase-123"
        )
        self.assertEqual(la_login.account.account_id, local_acct.account.account_id)

        # Commercial T0 balance CANNOT be bypassed by offline local auth
        with self.assertRaises(CommercialEntitlementError):
            offline_auth.require_commercial_t0_balance(pk_login.raw_session_token, required_micros=100)

        offline_auth.set_hosted_balance_micros(signup.account.account_id, 500)
        acct_ok = offline_auth.require_commercial_t0_balance(pk_login.raw_session_token, required_micros=100)
        self.assertEqual(acct_ok.hosted_balance_micros, 500)

    def test_passkey_http_ceremony_and_account_scoped_revocation(self):
        origin, rp_id = "https://mimi.local", "mimi.local"
        authority = self.auth

        def make_app(auth):
            app = App(services={"account_auth": auth})
            # ProductRuntime authenticates the local host independently of the Mimi account.
            app.set_auth_provider(lambda _req: {"authenticated": True, "principal": "host-owner", "profile": "default"})
            register_account_auth(app)
            return app

        app = make_app(authority)

        def call(path, body=None, token=None, *, site=origin):
            headers = {"Origin": site}
            if token:
                headers["Cookie"] = f"mimi_session={token}"
            request = Request("GET" if path == "devices" else "POST", f"/api/features/auth/passkey/{path}",
                              {}, headers, body)
            status, result = app.handle(request)
            self.assertEqual(status, 200)
            return result

        def registration_proof(options, authenticator):
            priv, cred_id, attested = authenticator
            return {
                "challenge_id": options["challenge_id"],
                "response": _make_registration_response(priv=priv, cred_id=cred_id, attested=attested,
                                                        challenge=options["publicKey"]["challenge"],
                                                        origin=origin, rp_id=rp_id),
            }

        def assertion(options, authenticator, *, auth_origin=origin, auth_rp=rp_id, counter=2):
            priv, cred_id, _ = authenticator
            return {
                "account_id": options["account"],
                "challenge_id": options["challenge_id"],
                "response": _make_authentication_response(priv=priv, cred_id=cred_id,
                                                          challenge=options["publicKey"]["challenge"],
                                                          origin=auth_origin, rp_id=auth_rp, sign_count=counter),
            }

        def denied(status, code, path, body=None, token=None, *, site=origin):
            with self.assertRaises(ApiError) as error:
                call(path, body, token, site=site)
            self.assertEqual(error.exception.status, status)
            self.assertEqual(error.exception.code, code)

        denied(400, "E_PASSKEY_PROOF_REQUIRED", "verify", {"offline_fallback": True, "request_key": "test"})
        denied(401, "AUTH_REQUIRED", "devices")
        denied(401, "AUTH_REQUIRED", "revoke", {"device_id": "arbitrary"})
        denied(403, "E_PASSKEY_ORIGIN_DENIED", "register/begin", {"display_name": "User"}, site="https://third.example")
        denied(403, "E_PASSKEY_ORIGIN_DENIED", "register/begin", {"display_name": "User", "target_rp_id": "third.example"})
        denied(403, "E_PASSKEY_ORIGIN_DENIED", "register/begin", {"display_name": "User", "origin": "https://third.example"})

        auth_one = _make_software_authenticator()
        challenge = call("register/begin", {"display_name": "Passkey User"})
        signup = call("register/complete", registration_proof(challenge, auth_one))
        self.assertIsInstance(signup, Response)
        signup_body = json.loads(signup.body)
        self.assertTrue(signup_body["authenticated"])
        account_id = signup_body["account"]["account_id"]
        token = signup_body["session_token"]
        self.assertIn(f"mimi_session={token}", signup.headers["Set-Cookie"])
        self.assertEqual(signup.headers["Cache-Control"], "no-store")

        auth_two = _make_software_authenticator()
        options = call("register/begin", {"device_label": "Second key"}, token)
        enroll = call("register/complete", registration_proof(options, auth_two), token)
        device_id = enroll["device"]["device_id"]
        self.assertEqual({d["device_id"] for d in call("devices", token=token)["devices"]},
                         {signup_body["device"]["device_id"], device_id})

        other = authority.register_local_account(username="other-person", passphrase="strong-test-phrase-123")
        denied(403, "E_CROSS_ACCOUNT_DENIED", "verify/begin", {"account_id": other.account.account_id}, token)
        denied(404, "E_DEVICE_NOT_FOUND", "revoke", {"device_id": device_id}, other.raw_session_token)

        options = call("verify/begin", {"account_id": account_id})
        denied(403, "E_PASSKEY_ORIGIN_DENIED", "verify", assertion(options, auth_two, auth_origin="https://third.example"))
        denied(403, "E_GRANT_DENIED", "verify", assertion(options, auth_two, auth_rp="third.example"))
        options = call("verify/begin", {}, token)
        proof = assertion(options, auth_two)
        login = json.loads(call("verify", proof).body)
        self.assertTrue(login["authenticated"])
        self.assertEqual(login["account"]["account_id"], account_id)
        denied(403, "E_GRANT_DENIED", "verify", proof)

        pending = call("verify/begin", {}, token)
        revoked = call("revoke", {"device_id": device_id}, token)
        self.assertTrue(revoked["device"]["revoked"])
        denied(403, "E_GRANT_DENIED", "verify", assertion(pending, auth_two, counter=3))
        with self.assertRaises(SessionAuthError):
            authority.verify_session_token(login["session_token"])

        authority.close()
        restarted = AccountAuthAuthority(self.db_path, registry=self.registry, clock=lambda: self.now_dt)
        self.addCleanup(restarted.close)
        app = make_app(restarted)
        self.assertEqual([d["device_id"] for d in call("devices", token=token)["devices"]],
                         [signup_body["device"]["device_id"]])
        options = call("verify/begin", {"account_id": account_id})
        denied(403, "E_GRANT_DENIED", "verify", assertion(options, auth_two, counter=3))
        options = call("verify/begin", {"account_id": account_id})
        self.assertTrue(json.loads(call("verify", assertion(options, auth_one)).body)["authenticated"])

    def test_passkey_routes_require_trusted_host_in_normal_mode(self):
        app = App(services={"account_auth": self.auth})
        register_account_auth(app)
        request = Request("POST", "/api/features/auth/passkey/register/begin", {},
                          {"Origin": "https://mimi.local"}, {"display_name": "Untrusted"})
        with self.assertRaises(ApiError) as denied:
            app.handle(request)
        self.assertEqual(denied.exception.status, 401)
        self.assertEqual(denied.exception.code, "AUTH_REQUIRED")

    def test_account_auth_rejects_model_and_service_credentials(self):
        for provider in ("openai", "openai-codex", "google-drive"):
            with self.subTest(provider=provider), self.assertRaises(ProviderConfigError) as denied:
                self.auth.begin_oauth_login(provider, redirect_uri=self.redirect_desktop)
            self.assertEqual(denied.exception.code, "E_UNKNOWN_PROVIDER")
        host_sessions = self.auth.make_host_sessions()
        for token in ("sk-fixture-model-key", "fixture-codex-oauth-token", "fixture-drive-token"):
            self.assertFalse(host_sessions(_DummyRequest({"Authorization": f"Bearer {token}"}))["authenticated"])

    def test_sign_out_revokes_the_bound_passkey_and_all_bound_sessions(self):
        purges = []
        root = "https://mimi.local"
        self.auth.close()
        with AccountAuthAuthority(self.db_path, vault_purge_hook=purges.append) as auth:
            owner = auth.register_local_account(username="signout-owner", passphrase="local-fixture-passphrase")
            other = auth.register_local_account(username="signout-other", passphrase="local-fixture-passphrase")
            account_id = owner.account.account_id
            token = owner.raw_session_token
            priv, cred_id, attested = _make_software_authenticator()

            def registration(challenge):
                return _make_registration_response(
                    priv=priv, cred_id=cred_id, attested=attested, origin=root, rp_id="mimi.local",
                    challenge=challenge["publicKey"]["challenge"],
                )

            def login(authority, challenge, count):
                proof = _make_authentication_response(
                    priv=priv, cred_id=cred_id, origin=root, rp_id="mimi.local", sign_count=count,
                    challenge=challenge["publicKey"]["challenge"],
                )
                return authority.complete_local_passkey_login(
                    account_id=account_id, challenge_id=challenge["challenge_id"], response=proof,
                )

            challenge = auth.enroll_local_passkey(token)
            auth.complete_local_passkey_enrollment(token, challenge["challenge_id"], registration(challenge))
            first = login(auth, auth.begin_local_passkey_login(account_id=account_id), 2)
            second = login(auth, auth.begin_local_passkey_login(account_id=account_id), 3)
            with AccountAuthAuthority(self.db_path) as stale:
                pending = stale.begin_local_passkey_login(account_id=account_id)
                self.assertTrue(auth.logout(first.raw_session_token).revoked)
                with self.assertRaises(SessionAuthError) as denied:
                    login(stale, pending, 4)
                self.assertEqual(denied.exception.code, "E_PASSKEY_REVOKED")
            with self.assertRaises(SessionAuthError):
                auth.verify_session_token(second.raw_session_token)
            self.assertTrue(auth.list_devices(token)[0].revoked)
            auth.verify_session_token(other.raw_session_token)
            self.assertEqual(purges, [account_id])

        with AccountAuthAuthority(self.db_path, vault_purge_hook=purges.append) as restarted:
            signup = restarted.begin_local_passkey_signup(display_name="Re-pair attempt")
            with self.assertRaises(DevicePairingError) as denied:
                restarted.complete_local_passkey_signup(signup["challenge_id"], registration(signup))
            self.assertEqual(denied.exception.code, "E_PASSKEY_REVOKED")
            challenge = restarted.enroll_local_passkey(token)
            with self.assertRaises(DevicePairingError) as denied:
                restarted.complete_local_passkey_enrollment(token, challenge["challenge_id"], registration(challenge))
            self.assertEqual(denied.exception.code, "E_PASSKEY_REVOKED")
        self.assertEqual(purges, [account_id])

    def test_bulk_sign_out_revokes_passkeys_through_logout_route(self):
        purges = []
        self.auth.close()
        with AccountAuthAuthority(self.db_path, vault_purge_hook=purges.append) as auth:
            priv, cred_id, attested = _make_software_authenticator()
            challenge = auth.begin_local_passkey_signup(display_name="Bulk sign-out")
            proof = _make_registration_response(
                priv=priv, cred_id=cred_id, attested=attested, challenge=challenge["publicKey"]["challenge"],
                origin="https://mimi.local", rp_id="mimi.local",
            )
            owner = auth.complete_local_passkey_signup(challenge["challenge_id"], proof)
            account_id = owner.account.account_id
            app = App(services={"account_auth": auth})
            register_account_auth(app)
            status, response = app.handle(Request(
                "POST", "/api/features/auth/logout", {},
                {"Cookie": f"mimi_session={owner.raw_session_token}"}, {"revoke_all": True},
            ))
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(response.body)["revoked_count"], 1)
            self.assertIn("Max-Age=0", response.headers["Set-Cookie"])
            with sqlite3.connect(self.db_path) as conn:
                self.assertEqual(conn.execute(
                    "SELECT revoked FROM device_pairings WHERE account_id = ?", (account_id,),
                ).fetchone()[0], 1)
            self.assertEqual(purges, [account_id])

    # ------------------------------------------------------------------
    # 9. Account Deletion Blocking, Disclosure, & Legal Billing Audit Retention
    # ------------------------------------------------------------------
    def test_account_deletion_blocking_disclosure_and_billing_audit_retention(self):
        purges = []
        self.auth.close()
        self.auth = AccountAuthAuthority(
            self.db_path, registry=self.registry, clock=lambda: self.now_dt, vault_purge_hook=purges.append,
        )
        self.addCleanup(self.auth.close)
        req = self.auth.begin_oauth_login("google", redirect_uri=self.redirect_desktop)
        cb = self.idp.simulate_authorize(
            req.authorization_url,
            client_secret=self.secret_val,
            sub="delete-me-user",
            now_ts=int(self.now_dt.timestamp()),
        )
        res = self.auth.complete_oauth_callback(**cb)
        acct_id = res.account.account_id
        tok = res.raw_session_token

        # Record legal billing audit entry (integer micro-units)
        self.auth.record_billing_audit(
            acct_id,
            event_kind="charge_settled",
            amount_micros=2_500_000,
            currency="USD",
            reference_id="inv_001",
        )

        # Block on in-flight task
        self.auth.set_account_obligations(acct_id, in_flight_tasks=1)
        with self.assertRaises(AccountDeletionBlockedError):
            self.auth.delete_account(tok, acknowledge_billing_audit_retention=True)

        # Block on pending billing / refund
        self.auth.set_account_obligations(acct_id, in_flight_tasks=0, pending_billing_count=1)
        with self.assertRaises(AccountDeletionBlockedError):
            self.auth.delete_account(tok, acknowledge_billing_audit_retention=True)

        self.auth.set_account_obligations(acct_id, pending_billing_count=0, pending_refund_count=1)
        with self.assertRaises(AccountDeletionBlockedError):
            self.auth.delete_account(tok, acknowledge_billing_audit_retention=True)

        # Clear blockers -> requires explicit billing audit retention disclosure acknowledgement
        self.auth.set_account_obligations(acct_id, in_flight_tasks=0, pending_billing_count=0, pending_refund_count=0)
        with self.assertRaises(AccountDeletionConfirmationRequiredError):
            self.auth.delete_account(tok, acknowledge_billing_audit_retention=False)
        self.assertEqual(purges, [])
        self.auth.verify_session_token(tok)

        # Confirm deletion
        deleted = self.auth.delete_account(tok, acknowledge_billing_audit_retention=True)
        self.assertEqual(deleted["status"], "deleted")
        self.assertTrue(deleted["billing_audit_retained"])
        self.assertEqual(deleted["retained_billing_records"], 1)
        self.assertEqual(purges, [acct_id])

        # Session & HostSessions immediately fail closed; billing audit remains preserved
        hs = self.auth.make_host_sessions()
        self.assertFalse(hs(_DummyRequest({"Authorization": f"Bearer {tok}"}))["authenticated"])
        audits = self.auth.list_billing_audit(acct_id)
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0].amount_micros, 2_500_000)

    def test_deletion_rechecks_local_obligations_after_external_preflight(self):
        purges = []
        self.auth.close()
        with AccountAuthAuthority(self.db_path) as writer:
            owner = writer.register_local_account(username="pending-owner", passphrase="local-fixture-passphrase")

            def preflight(account_id):
                writer.set_account_obligations(account_id, in_flight_tasks=1)
                return {}

            with AccountAuthAuthority(
                self.db_path, deletion_preflight_hook=preflight, vault_purge_hook=purges.append,
            ) as auth:
                with self.assertRaises(AccountDeletionBlockedError) as blocked:
                    auth.delete_account(owner.raw_session_token, acknowledge_billing_audit_retention=True)
                self.assertEqual(blocked.exception.details["in_flight_tasks"], 1)
                auth.verify_session_token(owner.raw_session_token)
        self.assertEqual(purges, [])

    def test_deletion_vault_purge_recovers_after_restart_and_preserves_other_scopes(self):
        self.auth.close()
        root = Path(self.tmp.name)
        vault_options = {"store_dir": root / "keys", "persistence_path": root / "vault.json"}
        vault = MimiVault(**vault_options)
        purges = []

        def failing_purge(account_id):
            purges.append(account_id)
            raise OSError("private callback detail")

        with AccountAuthAuthority(self.db_path, vault_purge_hook=failing_purge) as auth:
            priv, cred_id, attested = _make_software_authenticator()
            challenge = auth.begin_local_passkey_signup(display_name="Deleting owner")
            proof = _make_registration_response(
                priv=priv, cred_id=cred_id, attested=attested, challenge=challenge["publicKey"]["challenge"],
                origin="https://mimi.local", rp_id="mimi.local",
            )
            owner = auth.complete_local_passkey_signup(challenge["challenge_id"], proof)
            account_id = owner.account.account_id
            binding = dict(
                principal=account_id, profile="local", account=account_id,
                origin="https://fixture.example", scope="secret.use", grant_id="owner-grant", grant_generation=1,
            )
            other = binding | {"principal": "other-account", "account": "other-account", "grant_id": "other-grant"}
            removed = vault.store_secret(secret_value="owner-fixture-secret", **binding)
            kept = vault.store_secret(secret_value="other-fixture-secret", **other)
            with self.assertRaises(AccountAuthError) as pending:
                auth.delete_account(owner.raw_session_token, acknowledge_billing_audit_retention=True)
            self.assertEqual(pending.exception.code, "E_VAULT_PURGE_PENDING")
            self.assertNotIn("private callback detail", str(pending.exception))
            self.assertEqual(auth.get_account(account_id).status, "deleted")
            with self.assertRaises(SessionAuthError):
                auth.verify_session_token(owner.raw_session_token)
            self.assertEqual(purges, [account_id])

        def purge(account_id):
            purges.append(account_id)
            vault.purge_scope(account_id, "local")

        vault = MimiVault(**vault_options)
        with AccountAuthAuthority(self.db_path, vault_purge_hook=purge) as restarted:
            with self.assertRaises(SessionAuthError):
                restarted.begin_local_passkey_login(account_id=account_id)
            signup = restarted.begin_local_passkey_signup(display_name="Re-pair deleted credential")
            proof = _make_registration_response(
                priv=priv, cred_id=cred_id, attested=attested, challenge=signup["publicKey"]["challenge"],
                origin="https://mimi.local", rp_id="mimi.local",
            )
            with self.assertRaises(DevicePairingError) as revoked:
                restarted.complete_local_passkey_signup(signup["challenge_id"], proof)
            self.assertEqual(revoked.exception.code, "E_PASSKEY_REVOKED")
            restarted.retry_pending_vault_purges()
        self.assertEqual(purges, [account_id, account_id])
        vault = MimiVault(**vault_options)
        with self.assertRaises(PluginContractError) as revoked:
            vault.resolve_secret(removed.handle, **binding)
        self.assertEqual(revoked.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(vault.resolve_secret(kept.handle, **other), "other-fixture-secret")

    # ------------------------------------------------------------------
    # 10. Honest Provider Readiness Reporting (WAIT_AUTH / WAIT_PROVIDER)
    # ------------------------------------------------------------------
    def test_honest_provider_readiness_wait_auth_wait_provider(self):
        default_reg = build_default_registry()
        summary = default_reg.evaluate_readiness_summary()
        self.assertFalse(summary["third_party_production_login_pass"])
        self.assertTrue(summary["local_offline_ready"])
        for pid in ("qq", "wechat_web_qr", "wechat_in_app", "wechat_mobile_sdk", "google", "apple"):
            self.assertEqual(summary["providers"][pid]["status"], "WAIT_AUTH")
            self.assertFalse(summary["providers"][pid]["production_login_pass"])
        self.assertEqual(summary["providers"]["local_passkey"]["status"], "LOCAL_READY")

        # Sandbox-verified providers NEVER mark third-party production login PASS
        sandbox_summary = self.registry.evaluate_readiness_summary()
        self.assertFalse(sandbox_summary["third_party_production_login_pass"])
        self.assertEqual(sandbox_summary["providers"]["google"]["status"], "WAIT_PROVIDER")
        self.assertTrue(sandbox_summary["providers"]["google"]["sandbox_integrated"])
        self.assertFalse(sandbox_summary["providers"]["google"]["production_login_pass"])

        # Production credentials without review approval -> WAIT_PROVIDER
        unreviewed_prod = OAuthProviderConfig(
            provider_id="google",
            display_name="Google",
            region_group="international",
            protocol="oidc",
            issuer="https://accounts.google.com",
            authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
            token_endpoint="https://oauth2.googleapis.com/token",
            jwks_uri="https://www.googleapis.com/oauth2/v3/certs",
            client_id="live-client-id",
            client_secret="live-client-secret",
            allowed_redirect_uris=("https://mimi.example.com/callback",),
            environment="production",
            review_approved=False,
            consent_published=False,
            real_live_verified=False,
        )
        rd = unreviewed_prod.evaluate_readiness()
        self.assertEqual(rd.status, "WAIT_PROVIDER")
        self.assertFalse(rd.production_login_pass)


if __name__ == "__main__":
    unittest.main()
