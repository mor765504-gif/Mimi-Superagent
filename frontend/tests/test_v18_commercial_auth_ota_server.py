"""End-to-end ThreadingHTTPServer tests for VNext18 commercial, account_auth, and ota features."""
from __future__ import annotations

import base64
from functools import partial
import hashlib
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for p in (str(REPO_ROOT), str(REPO_ROOT / "core"), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from deploy.mimi_cli.account_auth import (  # noqa: E402
    AccountAuthAuthority,
    OAuthProviderConfig,
    ProviderCapabilities,
    build_default_registry,
    compute_pkce_challenge,
)
from deploy.mimi_cli.commercial_payments import sign_webhook_payload  # noqa: E402
from deploy.mimi_cli.ota_client import OtaClient  # noqa: E402
from deploy.mimi_cli.ota_publisher import AdminAuthRegistry, OtaPublisher  # noqa: E402
from server.app import App, create_server  # noqa: E402


def _b64u_int(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


class _EphemeralOIDCIdP:
    """Ephemeral real RS256 OIDC + PKCE IdP over ThreadingHTTPServer."""

    def __init__(self) -> None:
        self.rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.rsa_kid = "v18-rsa-1"
        pub = self.rsa_priv.public_key().public_numbers()
        self.jwk = {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": self.rsa_kid,
            "n": _b64u_int(pub.n),
            "e": _b64u_int(pub.e),
        }
        self.lock = threading.RLock()
        self.codes: dict[str, dict] = {}
        self.access_tokens: dict[str, dict] = {}

        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def _send_json(self, status: int, payload: dict) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path == "/.well-known/jwks":
                    self._send_json(200, {"keys": [parent.jwk]})
                    return
                if parsed.path == "/userinfo":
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
                if parsed.path != "/token":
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
                if form.get("redirect_uri") != entry["redirect_uri"]:
                    self._send_json(400, {"error": "redirect_uri_mismatch"})
                    return
                if entry.get("code_challenge"):
                    verifier = form.get("code_verifier", "")
                    if compute_pkce_challenge(verifier) != entry["code_challenge"]:
                        self._send_json(400, {"error": "invalid_pkce_verifier"})
                        return
                now = int(time.time())
                claims = {
                    "iss": parent.issuer,
                    "aud": entry["client_id"],
                    "sub": entry["sub"],
                    "nonce": entry["nonce"],
                    "name": entry["name"],
                    "email": entry["email"],
                    "email_verified": True,
                    "iat": now,
                    "exp": now + 300,
                }
                id_token = jwt.encode(
                    claims,
                    parent.rsa_priv,
                    algorithm="RS256",
                    headers={"kid": parent.rsa_kid},
                )
                access_tok = f"idp_acc_{code}"
                with parent.lock:
                    parent.access_tokens[access_tok] = {
                        "sub": entry["sub"],
                        "name": entry["name"],
                        "email": entry["email"],
                        "email_verified": True,
                    }
                self._send_json(200, {
                    "token_type": "Bearer",
                    "access_token": access_tok,
                    "id_token": id_token,
                    "expires_in": 300,
                })

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.issuer = self.base_url
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def issue_code(self, *, auth_url: str, sub: str, name: str, email: str) -> str:
        qs = parse_qs(urlsplit(auth_url).query)
        code = f"code_{len(self.codes) + 1}_{sub}"
        with self.lock:
            self.codes[code] = {
                "client_id": qs["client_id"][0],
                "redirect_uri": qs["redirect_uri"][0],
                "nonce": qs["nonce"][0],
                "code_challenge": qs.get("code_challenge", [None])[0],
                "sub": sub,
                "name": name,
                "email": email,
            }
        return code

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args):  # noqa: A002
        return


def _build_ota_release(work_dir: Path, *, version: str, healthy: bool = True) -> tuple[Path, Path]:
    rel_dir = work_dir / f"rel-{version}-{'good' if healthy else 'bad'}"
    if rel_dir.exists():
        shutil.rmtree(rel_dir)
    rel_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": version,
        "platform": "darwin",
        "arch": "arm64",
        "candidate_sha": f"cand-{version}",
        "paired_sha": f"pair-{version}",
        "db_schema_version": 1,
        "migration_id": f"mig-{version}",
    }
    (rel_dir / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    if healthy:
        health_py = f"import json\nprint(json.dumps({{'status': 'healthy', 'version': {version!r}}}))\n"
    else:
        health_py = (
            "import json, sys\n"
            f"print(json.dumps({{'status': 'unhealthy', 'version': {version!r}}}))\n"
            "sys.exit(1)\n"
        )
    (rel_dir / "health.py").write_text(health_py, encoding="utf-8")
    archive = work_dir / f"mimi-{version}-darwin-arm64.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        for f in sorted(rel_dir.rglob("*")):
            tf.add(f, arcname=str(f.relative_to(rel_dir)))
    return rel_dir, archive


class V18ServerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="v18-server-", dir="/private/tmp")
        self.base = Path(self._tmp.name).resolve()
        self.state_root = self.base / "state"
        self.state_root.mkdir(mode=0o700)

        self.idp = _EphemeralOIDCIdP()
        self.addCleanup(self.idp.close)

        self.tuf_repo = self.base / "tuf_repo"
        self.pub_auth = AdminAuthRegistry()
        self.pub_auth.register(
            "release-bot",
            "pub-token-1",
            ("repo:init", "release:publish", "channel:promote", "rollout:manage", "channel:pause", "release:revoke"),
        )
        self.publisher = OtaPublisher(
            repo_dir=self.tuf_repo,
            state_dir=self.base / "pub_state",
            offline_keys_dir=self.base / "offline_keys",
            online_keys_dir=self.base / "online_keys",
            auth_registry=self.pub_auth,
        )
        self.publisher.initialize_repo(actor="release-bot", token="pub-token-1", idempotency_key="init-1")

        tuf_handler = partial(_QuietHandler, directory=str(self.tuf_repo))
        self.tuf_server = ThreadingHTTPServer(("127.0.0.1", 0), tuf_handler)
        self.tuf_thread = threading.Thread(target=self.tuf_server.serve_forever, daemon=True)
        self.tuf_thread.start()
        self.addCleanup(self._stop_tuf)
        thost, tport = self.tuf_server.server_address
        self.tuf_url = f"http://{thost}:{tport}"

        rel_n_dir, _ = _build_ota_release(self.base / "build", version="1.0.0", healthy=True)
        self.ota_client = OtaClient(
            install_root=self.state_root / "ota",
            repo_urls=[self.tuf_url],
            channel="alpha",
            platform="darwin",
            arch="arm64",
            instance_id="inst-v18-test",
        )
        self.ota_client.bootstrap_installation(
            version="1.0.0",
            release_dir=rel_n_dir,
            trusted_root_bytes=(self.tuf_repo / "metadata" / "root.json").read_bytes(),
        )
        self.ota_client.store.register_pure_plugin(
            plugin_id="mimi-pure",
            version="1.0.0",
            config={"commercial_recommendations": False},
            state={"enabled": True},
            enabled=True,
        )

        # Configure registry with ephemeral OIDC provider on qq + second sandbox provider on google
        self.redirect_uri = "http://127.0.0.1/callback"
        qq_sandbox = OAuthProviderConfig(
            provider_id="qq",
            display_name="QQ (Sandbox OIDC)",
            region_group="domestic",
            protocol="oidc",
            issuer=self.idp.issuer,
            authorization_endpoint=f"{self.idp.base_url}/authorize",
            token_endpoint=f"{self.idp.base_url}/token",
            userinfo_endpoint=f"{self.idp.base_url}/userinfo",
            jwks_uri=f"{self.idp.base_url}/.well-known/jwks",
            client_id="mimi-qq-client",
            client_secret="mimi-qq-secret",
            allowed_redirect_uris=(self.redirect_uri,),
            default_scopes=("openid", "profile"),
            pkce_required=True,
            use_oidc_id_token=True,
            environment="sandbox",
            capabilities=ProviderCapabilities(supported_surfaces=("desktop_web", "macos_native")),
        )
        google_sandbox = OAuthProviderConfig(
            provider_id="google",
            display_name="Google (Sandbox OIDC)",
            region_group="international",
            protocol="oidc",
            issuer=self.idp.issuer,
            authorization_endpoint=f"{self.idp.base_url}/authorize",
            token_endpoint=f"{self.idp.base_url}/token",
            userinfo_endpoint=f"{self.idp.base_url}/userinfo",
            jwks_uri=f"{self.idp.base_url}/.well-known/jwks",
            client_id="mimi-google-client",
            client_secret="mimi-google-secret",
            allowed_redirect_uris=(self.redirect_uri,),
            default_scopes=("openid", "profile"),
            pkce_required=True,
            use_oidc_id_token=True,
            environment="sandbox",
            capabilities=ProviderCapabilities(supported_surfaces=("desktop_web", "macos_native")),
        )
        registry = build_default_registry(overrides={"qq": qq_sandbox, "google": google_sandbox})
        self.authority = AccountAuthAuthority(
            db_path=self.state_root / "account_auth.sqlite3",
            registry=registry,
        )

        self.app = App(
            services={
                "v18_state_root": self.state_root,
                "account_auth": self.authority,
                "ota_client": self.ota_client,
            }
        )
        self.app.register_features()
        self.http_server = create_server(self.app, port=0)
        self.http_thread = threading.Thread(target=self.http_server.serve_forever, daemon=True)
        self.http_thread.start()
        self.addCleanup(self._stop_http)
        self.port = self.http_server.server_port
        self.base_url = f"http://127.0.0.1:{self.port}"

    def _stop_tuf(self) -> None:
        self.tuf_server.shutdown()
        self.tuf_server.server_close()

    def _stop_http(self) -> None:
        self.http_server.shutdown()
        self.http_server.server_close()
        self.authority.close()
        conn = self.app.services.get("billing_conn")
        if conn is not None:
            conn.close()
        self._tmp.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        opener=None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        hdrs = {"Accept": "application/json", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
            hdrs["Origin"] = self.base_url
        req = Request(self.base_url + path, data=data, method=method, headers=hdrs)
        open_fn = opener.open if opener is not None else urlopen
        try:
            with open_fn(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            payload = json.loads(err.read().decode("utf-8"))
            err.close()
            return err.code, payload

    def _login_user(self, *, sub: str, name: str, email: str, provider_id: str = "qq"):
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        st, start_data = self._request(
            "POST",
            "/api/features/auth/start",
            {"provider_id": provider_id, "redirect_uri": self.redirect_uri, "client_surface": "desktop_web"},
            opener=opener,
        )
        self.assertEqual(st, 200, start_data)
        code = self.idp.issue_code(auth_url=start_data["authorization_url"], sub=sub, name=name, email=email)
        st, cb_data = self._request(
            "POST",
            "/api/features/auth/callback",
            {
                "state": start_data["state"],
                "redirect_uri": self.redirect_uri,
                "code": code,
                "provider_id": provider_id,
                "device_label": f"{name}-mac",
                "platform": "macos",
            },
            opener=opener,
        )
        self.assertEqual(st, 200, cb_data)
        self.assertTrue(any(c.name == "mimi_session" for c in jar))
        return opener, cb_data

    def test_unauthenticated_fail_closed_and_public_provider_readiness(self) -> None:
        protected = [
            ("GET", "/api/features/commercial/overview", None),
            ("GET", "/api/features/commercial/summary", None),
            ("POST", "/api/features/commercial/onboarding", {"service_mode": "byok"}),
            ("POST", "/api/features/commercial/pure", {"action": "enable"}),
            ("POST", "/api/features/commercial/redeem", {"code": "X"}),
            ("POST", "/api/features/commercial/orders", {"amount_cny": "10.00"}),
            ("POST", "/api/features/commercial/orders/webhook", {"order_id": "ord-1"}),
            ("GET", "/api/features/commercial/cloud-advisor", None),
            ("GET", "/api/features/auth/session", None),
            ("POST", "/api/features/auth/logout", {}),
            ("POST", "/api/features/auth/devices/revoke", {"device_id": "dev-1"}),
            ("POST", "/api/features/auth/unlink", {"identity_id": "id-1"}),
            ("POST", "/api/features/auth/delete", {"acknowledge_billing_audit_retention": True}),
            ("GET", "/api/features/ota/status", None),
            ("POST", "/api/features/ota/check", {}),
            ("POST", "/api/features/ota/install", {}),
            ("POST", "/api/features/ota/rollback", {}),
            ("PATCH", "/api/features/ota/config", {"auto_update": False}),
        ]
        for method, path, body in protected:
            with self.subTest(method=method, path=path):
                status, payload = self._request(method, path, body)
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload["error"]["code"], "AUTH_REQUIRED")

        # Public provider discovery with domestic/international switcher & honest readiness
        st, dom = self._request("GET", "/api/features/auth/providers?region=domestic&client_surface=desktop_web")
        self.assertEqual(st, 200)
        self.assertTrue(dom["explicit_region_switcher"])
        self.assertFalse(dom["ip_geo_locked"])
        self.assertIn("qq", dom["provider_ids"])
        self.assertIn("wechat_web_qr", dom["provider_ids"])
        self.assertNotIn("wechat_in_app", dom["provider_ids"])
        self.assertNotIn("wechat_mobile_sdk", dom["provider_ids"])
        self.assertIn("local_passkey", dom["provider_ids"])
        self.assertIn("local_account", dom["provider_ids"])

        all_map = {p["provider_id"]: p for p in dom["all_providers"]}
        self.assertEqual(
            set(all_map),
            {"qq", "wechat_web_qr", "wechat_in_app", "wechat_mobile_sdk", "google", "apple", "local_passkey", "local_account"},
        )
        self.assertEqual(all_map["qq"]["readiness"]["status"], "WAIT_PROVIDER")
        self.assertEqual(all_map["apple"]["readiness"]["status"], "WAIT_AUTH")
        self.assertEqual(all_map["local_passkey"]["readiness"]["status"], "LOCAL_READY")
        self.assertEqual(all_map["local_account"]["readiness"]["status"], "LOCAL_READY")

        st, intl_web = self._request("GET", "/api/features/auth/providers?region=international&client_surface=desktop_web")
        self.assertEqual(st, 200)
        self.assertIn("google", intl_web["provider_ids"])
        self.assertIn("apple", intl_web["provider_ids"])

        st, intl = self._request("GET", "/api/features/auth/providers?region=international&client_surface=ios_native")
        self.assertEqual(st, 200)
        self.assertTrue(intl["apple_4_8_compliant"])
        self.assertIn("apple", intl["provider_ids"])

        # Reject unlisted redirect_uri
        st, bad = self._request(
            "POST",
            "/api/features/auth/start",
            {"provider_id": "qq", "redirect_uri": "https://evil.example/cb"},
        )
        self.assertEqual(st, 400)
        self.assertEqual(bad["error"]["code"], "E_INVALID_REDIRECT_URI")

    def test_end_to_end_auth_commercial_pure_tencent_ota_and_isolation(self) -> None:
        # 1. Login User A via ephemeral OIDC IdP
        opener_a, login_a = self._login_user(sub="user-a-sub", name="Alice", email="alice@example.com")
        acct_a = login_a["account"]["account_id"]
        dev_a = login_a["device"]["device_id"]

        # Replay of OAuth state must fail closed
        st, sess_a = self._request("GET", "/api/features/auth/session", opener=opener_a)
        self.assertEqual(st, 200)
        self.assertEqual(sess_a["account"]["account_id"], acct_a)
        self.assertEqual(len(sess_a["identities"]), 1)
        self.assertEqual(len(sess_a["devices"]), 1)

        # Link second identity (google) to User A, then unlink it
        st, link_start = self._request(
            "POST",
            "/api/features/auth/start",
            {"provider_id": "google", "redirect_uri": self.redirect_uri, "flow_type": "link"},
            opener=opener_a,
        )
        self.assertEqual(st, 200, link_start)
        link_code = self.idp.issue_code(
            auth_url=link_start["authorization_url"],
            sub="user-a-google-sub",
            name="Alice Google",
            email="alice@gmail.com",
        )
        st, link_cb = self._request(
            "POST",
            "/api/features/auth/callback",
            {
                "state": link_start["state"],
                "redirect_uri": self.redirect_uri,
                "code": link_code,
                "provider_id": "google",
            },
            opener=opener_a,
        )
        self.assertEqual(st, 200, link_cb)
        self.assertEqual(link_cb["account"]["account_id"], acct_a)
        google_ident_id = link_cb["identity"]["identity_id"]

        st, unlink_res = self._request(
            "POST",
            "/api/features/auth/unlink",
            {"identity_id": google_ident_id},
            opener=opener_a,
        )
        self.assertEqual(st, 200, unlink_res)
        # Cannot unlink last remaining identity
        last_ident_id = sess_a["identities"][0]["identity_id"]
        st, unlink_last = self._request(
            "POST",
            "/api/features/auth/unlink",
            {"identity_id": last_ident_id},
            opener=opener_a,
        )
        self.assertEqual(st, 409)
        self.assertEqual(unlink_last["error"]["code"], "E_CANNOT_UNLINK_LAST_IDENTITY")

        # 2. Login User B & test cross-user isolation
        opener_b, login_b = self._login_user(sub="user-b-sub", name="Bob", email="bob@example.com")
        self.assertNotEqual(login_b["account"]["account_id"], acct_a)
        st, cross_dev = self._request(
            "POST",
            "/api/features/auth/devices/revoke",
            {"device_id": dev_a},
            opener=opener_b,
        )
        self.assertEqual(st, 403, cross_dev)
        self.assertEqual(cross_dev["error"]["code"], "E_CROSS_ACCOUNT_DENIED")

        # 3. Commercial overview & strict surface allowlist
        st, ov = self._request("GET", "/api/features/commercial/overview", opener=opener_a)
        self.assertEqual(st, 200)
        self.assertEqual(ov["tariff"]["input_cached_per_m"], "0.050000")
        self.assertEqual(ov["tariff"]["input_uncached_per_m"], "2.500000")
        self.assertEqual(ov["tariff"]["output_per_m"], "10.000000")
        self.assertEqual(ov["tariff"]["first_topup_cny"], "10.000000")
        self.assertEqual(ov["tencent_referral"]["status"], "WAIT_REFERRAL")
        self.assertFalse(ov["tencent_referral"]["auto_open_browser"])
        for denied_surface in ("chat", "research", "genui", "task_result"):
            st, denied_ov = self._request("GET", f"/api/features/commercial/overview?surface={denied_surface}", opener=opener_a)
            self.assertEqual(st, 200)
            self.assertFalse(denied_ov["presentation"]["allowed"])
            self.assertFalse(denied_ov["presentation"]["show_official_t0_promo"])
            self.assertEqual(denied_ov["presentation"]["entries"], [])

        # 4. Onboarding: select BYOK local -> reject silent switch to Official T0 -> explicit switch
        st, ob1 = self._request(
            "POST",
            "/api/features/commercial/onboarding",
            {
                "action": "select",
                "service_mode": "byok",
                "host_mode": "local",
                "skip_optional_imports": True,
                "skip_mcp": True,
                "skip_memory": True,
            },
            opener=opener_a,
        )
        self.assertEqual(st, 200, ob1)
        self.assertEqual(ob1["state"]["active_route"]["service_mode"], "byok")

        st, silent_t0 = self._request(
            "POST",
            "/api/features/commercial/onboarding",
            {"action": "switch", "service_mode": "official_t0", "explicit_user_confirmation": False},
            opener=opener_a,
        )
        self.assertEqual(st, 400, silent_t0)
        self.assertEqual(silent_t0["error"]["code"], "EXPLICIT_CONFIRMATION_REQUIRED")

        st, explicit_t0 = self._request(
            "POST",
            "/api/features/commercial/onboarding",
            {"action": "switch", "service_mode": "official_t0", "explicit_user_confirmation": True},
            opener=opener_a,
        )
        self.assertEqual(st, 200, explicit_t0)
        self.assertEqual(explicit_t0["state"]["active_route"]["service_mode"], "official_t0")

        # 5. Redeem code & negative security (reject client-supplied balance/price)
        ledger = self.app.services["billing_ledger"]
        minted = ledger.mint_redemption_code(credit_cny="5.00", code="V18-PROMO-5")
        st, bad_redeem = self._request(
            "POST",
            "/api/features/commercial/redeem",
            {"code": minted["code"], "balance": 999999, "credit_cny": "9999"},
            opener=opener_a,
        )
        self.assertEqual(st, 400)
        self.assertEqual(bad_redeem["error"]["code"], "CLIENT_METRIC_REJECTED")

        st, ok_redeem = self._request(
            "POST",
            "/api/features/commercial/redeem",
            {"code": minted["code"]},
            opener=opener_a,
        )
        self.assertEqual(st, 200, ok_redeem)
        self.assertEqual(ok_redeem["credit_micro"], 5_000_000)
        self.assertEqual(ok_redeem["balance"]["promo_credit_micro"], 5_000_000)

        # 6. Top-up orders: live WAIT_COMMERCIAL, float rejection, sandbox checkout + HMAC webhook + cross-user 403
        st, live_err = self._request(
            "POST",
            "/api/features/commercial/orders",
            {"amount_cny": "10.00", "live": True},
            opener=opener_a,
        )
        self.assertEqual(st, 503, live_err)
        self.assertEqual(live_err["error"]["code"], "WAIT_COMMERCIAL")

        st, float_err = self._request(
            "POST",
            "/api/features/commercial/orders",
            {"amount_cny": 10.5},
            opener=opener_a,
        )
        self.assertEqual(st, 400, float_err)
        self.assertEqual(float_err["error"]["code"], "INVALID_AMOUNT")

        st, ord_res = self._request(
            "POST",
            "/api/features/commercial/orders",
            {},  # defaults to 10.00 CNY sandbox
            opener=opener_a,
        )
        self.assertEqual(st, 201, ord_res)
        order_id = ord_res["order_id"]
        self.assertEqual(ord_res["amount_micro"], 10_000_000)
        self.assertEqual(ord_res["status"], "CHECKOUT_PENDING")

        webhook_body = {
            "event_id": "evt-v18-001",
            "order_id": order_id,
            "account_id": acct_a,
            "currency": "CNY",
            "amount_cny": "10.00",
            "status": "SUCCEEDED",
            "provider_order_ref": "alipay-sb-001",
        }
        sig = sign_webhook_payload(webhook_body, "sandbox-webhook-secret-local-only")

        # Bad signature rejected
        st, bad_sig = self._request(
            "POST",
            "/api/features/commercial/orders/webhook",
            webhook_body,
            opener=opener_a,
            headers={"X-Mimi-Signature": "deadbeef"},
        )
        self.assertEqual(st, 401, bad_sig)
        self.assertEqual(bad_sig["error"]["code"], "INVALID_WEBHOOK_SIGNATURE")

        # Cross-user webhook rejected with 403
        st, cross_wh = self._request(
            "POST",
            "/api/features/commercial/orders/webhook",
            webhook_body,
            opener=opener_b,
            headers={"X-Mimi-Signature": sig},
        )
        self.assertEqual(st, 403, cross_wh)
        self.assertEqual(cross_wh["error"]["code"], "ORDER_ACCESS_DENIED")

        # Valid webhook settles order and credits paid_balance_micro
        st, wh_ok = self._request(
            "POST",
            "/api/features/commercial/orders/webhook",
            webhook_body,
            opener=opener_a,
            headers={"X-Mimi-Signature": sig},
        )
        self.assertEqual(st, 200, wh_ok)
        self.assertEqual(wh_ok["balance"]["paid_balance_micro"], 10_000_000)
        self.assertEqual(wh_ok["balance"]["promo_credit_micro"], 5_000_000)

        # Replay rejected
        st, replay_wh = self._request(
            "POST",
            "/api/features/commercial/orders/webhook",
            webhook_body,
            opener=opener_a,
            headers={"X-Mimi-Signature": sig},
        )
        self.assertEqual(st, 409, replay_wh)

        # 7. Tencent Cloud Advisor + Pure mode preserving balances/orders/active T0 route
        st, adv = self._request("GET", "/api/features/commercial/cloud-advisor?product=cvm&region=ap-shanghai", opener=opener_a)
        self.assertEqual(st, 200, adv)
        self.assertFalse(adv["self_rented"])
        self.assertEqual(adv["default_billing_cycle"], "monthly")
        self.assertFalse(adv["auto_open_browser"])
        self.assertEqual(adv["referral"]["status"], "WAIT_REFERRAL")
        self.assertTrue(len(adv["neutral_alternatives"]) >= 3)

        st, pure_res = self._request(
            "POST",
            "/api/features/commercial/pure",
            {"action": "enable"},
            opener=opener_a,
        )
        self.assertEqual(st, 200, pure_res)
        self.assertTrue(pure_res["pure"]["pure_enabled"])
        self.assertEqual(pure_res["preserved"]["balance"]["paid_balance_micro"], 10_000_000)
        self.assertEqual(pure_res["preserved"]["balance"]["promo_credit_micro"], 5_000_000)
        self.assertEqual(len(pure_res["preserved"]["orders"]), 1)
        self.assertEqual(pure_res["preserved"]["active_route"]["service_mode"], "official_t0")

        st, adv_pure = self._request("GET", "/api/features/commercial/cloud-advisor", opener=opener_a)
        self.assertEqual(st, 200)
        self.assertEqual(adv_pure["referral"]["status"], "DISABLED_BY_USER_OR_PURE")

        st, ov_pure = self._request("GET", "/api/features/commercial/overview", opener=opener_a)
        self.assertEqual(st, 200)
        self.assertFalse(ov_pure["presentation"]["show_official_t0_promo"])
        self.assertTrue(ov_pure["presentation"]["show_account_billing_access"])

        # 8. Ephemeral TUF HTTP N -> N+1 OTA upgrade + Pure preservation + rollback
        _, arch_n1 = _build_ota_release(self.base / "build", version="1.0.1", healthy=True)
        self.publisher.publish_release(
            actor="release-bot",
            token="pub-token-1",
            artifact_path=arch_n1,
            version="1.0.1",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-1.0.1",
            paired_sha="pair-1.0.1",
            min_compatible_version="1.0.0",
            db_schema_version=1,
            migration_id="mig-1.0.1",
            release_notes="V18 N+1 release",
            idempotency_key="pub-1.0.1",
        )

        st, ota_st = self._request("GET", "/api/features/ota/status", opener=opener_a)
        self.assertEqual(st, 200, ota_st)
        self.assertEqual(ota_st["current_version"], "1.0.0")
        self.assertTrue(ota_st["self_ota_allowed"])

        st, cfg_res = self._request(
            "PATCH",
            "/api/features/ota/config",
            {"auto_update": False, "channel": "alpha"},
            opener=opener_a,
        )
        self.assertEqual(st, 200, cfg_res)
        self.assertFalse(cfg_res["auto_update"])

        st, chk = self._request("POST", "/api/features/ota/check", {}, opener=opener_a)
        self.assertEqual(st, 200, chk)
        self.assertTrue(chk["update_available"])
        self.assertEqual(chk["candidate"]["version"], "1.0.1")

        st, inst = self._request("POST", "/api/features/ota/install", {"manual": True}, opener=opener_a)
        self.assertEqual(st, 200, inst)
        self.assertEqual(inst["status"], "updated")
        self.assertEqual(inst["active_version"], "1.0.1")
        self.assertEqual(inst["recovery"]["plugins_count"], 1)

        # Pure mode & paid balance preserved after OTA N -> N+1!
        st, ov_after_ota = self._request("GET", "/api/features/commercial/overview", opener=opener_a)
        self.assertEqual(st, 200)
        self.assertTrue(ov_after_ota["pure"]["pure_enabled"])
        self.assertEqual(ov_after_ota["balance"]["paid_balance_micro"], 10_000_000)

        # Explicit rollback N+1 -> N
        st, rb = self._request("POST", "/api/features/ota/rollback", {}, opener=opener_a)
        self.assertEqual(st, 200, rb)
        self.assertEqual(rb["status"], "rolled_back")
        self.assertEqual(rb["active_version"], "1.0.0")

        # Bad N+2 release triggers automatic rollback in install_update
        _, arch_bad = _build_ota_release(self.base / "build", version="1.0.2", healthy=False)
        self.publisher.publish_release(
            actor="release-bot",
            token="pub-token-1",
            artifact_path=arch_bad,
            version="1.0.2",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-1.0.2",
            paired_sha="pair-1.0.2",
            min_compatible_version="1.0.0",
            db_schema_version=1,
            migration_id="mig-1.0.2",
            release_notes="Bad release",
            idempotency_key="pub-1.0.2",
        )
        st, bad_inst = self._request("POST", "/api/features/ota/install", {"manual": True}, opener=opener_a)
        self.assertEqual(st, 200, bad_inst)
        self.assertEqual(bad_inst["status"], "rolled_back")
        self.assertEqual(bad_inst["active_version"], "1.0.0")

        # 9. Logout invalidates session
        st, lo = self._request("POST", "/api/features/auth/logout", {}, opener=opener_a)
        self.assertEqual(st, 200, lo)
        st, post_lo = self._request("GET", "/api/features/auth/session", opener=opener_a)
        self.assertEqual(st, 401, post_lo)

        # 10. Account deletion disclosure gate + success on User B
        st, del_no_ack = self._request(
            "POST",
            "/api/features/auth/delete",
            {"acknowledge_billing_audit_retention": False},
            opener=opener_b,
        )
        self.assertEqual(st, 400, del_no_ack)
        self.assertEqual(del_no_ack["error"]["code"], "E_DELETION_DISCLOSURE_REQUIRED")

        st, del_ok = self._request(
            "POST",
            "/api/features/auth/delete",
            {"acknowledge_billing_audit_retention": True},
            opener=opener_b,
        )
        self.assertEqual(st, 200, del_ok)
        st, post_del = self._request("GET", "/api/features/auth/session", opener=opener_b)
        self.assertEqual(st, 401)

    def test_ios_ota_platform_guard_and_cli_ops_ota_subcommands(self) -> None:
        # iOS platform guard
        orig_platform = self.ota_client.platform
        self.ota_client.platform = "ios"
        try:
            opener, _ = self._login_user(sub="ios-sub", name="IosUser", email="ios@example.com")
            st, ota_st = self._request("GET", "/api/features/ota/status", opener=opener)
            self.assertEqual(st, 200)
            self.assertFalse(ota_st["self_ota_allowed"])
            self.assertEqual(ota_st["platform_guard"], "APP_STORE_TESTFLIGHT_MANAGED")

            for ep in ("/api/features/ota/check", "/api/features/ota/install", "/api/features/ota/rollback"):
                st, err = self._request("POST", ep, {}, opener=opener)
                self.assertEqual(st, 403, err)
                self.assertEqual(err["error"]["code"], "APP_STORE_TESTFLIGHT_MANAGED")
        finally:
            self.ota_client.platform = orig_platform

        # CLI ops & ota subcommands
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), str(REPO_ROOT / "core"), str(FRONTEND_DIR)])
        ops_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "deploy.mimi_cli",
                "ops",
                "--root",
                str(self.state_root),
                "--",
                "--actor",
                "ops-admin-1",
                "--role",
                "billing_admin",
                "--env",
                "sandbox",
                "mint-code",
                "--credit-cny",
                "12.00",
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ops_proc.returncode, 0, ops_proc.stderr)
        ops_out = json.loads(ops_proc.stdout)
        self.assertEqual(ops_out["credit_cny"], "12.000000")

        ota_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "deploy.mimi_cli",
                "ota",
                "status",
                "--root",
                str(self.state_root / "ota"),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ota_proc.returncode, 0, ota_proc.stderr)
        ota_out = json.loads(ota_proc.stdout)
        self.assertEqual(ota_out["current_version"], "1.0.0")

    def test_lazy_v18_state_root_composition_and_state_replay_rejection(self) -> None:
        lazy_root = self.base / "lazy_state"
        lazy_app = App(services={"v18_state_root": lazy_root})
        lazy_app.register_features()
        self.assertTrue({"account_auth", "commercial", "ota"}.issubset(set(lazy_app.features)))

        bare_app = App()
        bare_app.register_features()
        self.assertTrue({"account_auth", "commercial", "ota"}.isdisjoint(set(bare_app.features)))

        srv = create_server(lazy_app, port=0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            with urlopen(f"{url}/api/features/auth/providers", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                data = json.load(resp)
                self.assertIn("qq", {p["provider_id"] for p in data["all_providers"]})
            with self.assertRaises(HTTPError) as err:
                urlopen(f"{url}/api/features/commercial/overview", timeout=5)
            self.assertEqual(err.exception.code, 401)
            err.exception.close()

            # Verify OAuth state replay fails closed on primary server
            st, sdata = self._request(
                "POST",
                "/api/features/auth/start",
                {"provider_id": "qq", "redirect_uri": self.redirect_uri},
            )
            self.assertEqual(st, 200)
            code = self.idp.issue_code(
                auth_url=sdata["authorization_url"],
                sub="replay-sub",
                name="Replay",
                email="replay@example.com",
            )
            st1, _ = self._request(
                "POST",
                "/api/features/auth/callback",
                {"state": sdata["state"], "redirect_uri": self.redirect_uri, "code": code, "provider_id": "qq"},
            )
            self.assertEqual(st1, 200)
            st2, err2 = self._request(
                "POST",
                "/api/features/auth/callback",
                {"state": sdata["state"], "redirect_uri": self.redirect_uri, "code": code, "provider_id": "qq"},
            )
            self.assertEqual(st2, 400)
            self.assertEqual(err2["error"]["code"], "E_INVALID_OR_REPLAYED_STATE")
        finally:
            srv.shutdown()
            srv.server_close()
            auth = lazy_app.services.get("account_auth")
            if auth is not None:
                auth.close()
            conn = lazy_app.services.get("billing_conn")
            if conn is not None:
                conn.close()

    def test_commercial_summary_200_pure_install_restart_and_privacy_settings_persistence(self) -> None:
        from deploy.mimi_cli.official_services import OfficialServicesConfigStore

        opener_a, _ = self._login_user(sub="summary-user", name="Sum", email="sum@example.com")

        # GET /api/features/commercial/summary returns HTTP 200 (not 500)
        st, summary = self._request("GET", "/api/features/commercial/summary", opener=opener_a)
        self.assertEqual(st, 200, summary)
        self.assertEqual(summary["surface"], "model_settings_balance")
        self.assertIn("balance", summary)
        self.assertIn("paid_balance_micro", summary["balance"])
        self.assertFalse(summary["pure"]["installed"])
        self.assertFalse(summary["pure"]["enabled"])
        self.assertFalse(summary["pure"]["pure_enabled"])
        self.assertIn("effective_flags", summary["official_services"])

        # Install -> Disable -> Enable -> Cold Restart -> Uninstall -> Cold Restart
        st, inst = self._request("POST", "/api/features/commercial/pure", {"action": "install", "enable_immediately": False}, opener=opener_a)
        self.assertEqual(st, 200, inst)
        self.assertTrue(inst["pure"]["installed"])
        self.assertFalse(inst["pure"]["enabled"])
        self.assertFalse(inst["pure"]["pure_enabled"])

        st, en = self._request("POST", "/api/features/commercial/pure", {"action": "enable"}, opener=opener_a)
        self.assertEqual(st, 200, en)
        self.assertTrue(en["pure"]["installed"])
        self.assertTrue(en["pure"]["enabled"])
        self.assertTrue(en["pure"]["pure_enabled"])

        st, sum_en = self._request("GET", "/api/features/commercial/summary", opener=opener_a)
        self.assertEqual(st, 200, sum_en)
        self.assertTrue(sum_en["pure"]["installed"])
        self.assertTrue(sum_en["pure"]["pure_enabled"])
        self.assertFalse(sum_en["official_services"]["effective_flags"]["commercial_recommendations"])

        cold_store = OfficialServicesConfigStore(self.state_root)
        cold_snap = cold_store.get_state_snapshot()
        self.assertTrue(cold_snap["pure_mode"]["installed"])
        self.assertTrue(cold_snap["pure_mode"]["enabled"])

        st, uninst = self._request("POST", "/api/features/commercial/pure", {"action": "uninstall"}, opener=opener_a)
        self.assertEqual(st, 200, uninst)
        self.assertFalse(uninst["pure"]["installed"])
        self.assertFalse(uninst["pure"]["enabled"])
        self.assertFalse(uninst["pure"]["pure_enabled"])

        cold_store_after = OfficialServicesConfigStore(self.state_root)
        cold_snap_after = cold_store_after.get_state_snapshot()
        self.assertFalse(cold_snap_after["pure_mode"]["installed"])
        self.assertFalse(cold_snap_after["pure_mode"]["enabled"])

        # Preferences PrivacyGatewaySettingsStore lazy construction passes v18_state_root / privacy-settings.json
        priv_root = self.base / "priv_state"
        priv_root.mkdir(mode=0o700)
        from server.app import Request as ServerRequest

        app1 = App(services={"v18_state_root": priv_root})
        app1.set_auth_provider(lambda _req: {"authenticated": True, "principal": "alice", "profile": "default"})
        app1.register_features()
        try:
            st1, p1 = app1.handle(ServerRequest("PATCH", "/api/features/preferences/privacy", {}, {}, json={"enabled": False, "expected_version": 0}))
            self.assertEqual(st1, 200, p1)
            self.assertEqual(p1["version"], 1)
            self.assertTrue((priv_root / "privacy-settings.json").is_file())
        finally:
            if app1.services.get("account_auth"):
                app1.services["account_auth"].close()
            if app1.services.get("billing_conn"):
                app1.services["billing_conn"].close()

        app2 = App(services={"v18_state_root": priv_root})
        app2.set_auth_provider(lambda _req: {"authenticated": True, "principal": "alice", "profile": "default"})
        app2.register_features()
        try:
            st2, p2 = app2.handle(ServerRequest("GET", "/api/features/preferences/privacy", {}, {}))
            self.assertEqual(st2, 200, p2)
            self.assertEqual(p2["version"], 1)
        finally:
            if app2.services.get("account_auth"):
                app2.services["account_auth"].close()
            if app2.services.get("billing_conn"):
                app2.services["billing_conn"].close()


if __name__ == "__main__":
    unittest.main()
