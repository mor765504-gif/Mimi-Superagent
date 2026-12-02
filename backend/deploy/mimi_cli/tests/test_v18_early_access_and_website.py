"""VNext18 Tests: Early Access Waitlist, Anti-Abuse, Fail-Closed Apple TestFlight, & Website SPA."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = REPO_ROOT / "frontend"
WEBSITE_DIR = FRONTEND_DIR / "website"

for p in (str(REPO_ROOT), str(REPO_ROOT / "core"), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from deploy.mimi_cli.early_access import (  # noqa: E402
    ACCOUNT_AGE_AUTO_APPROVE_DAYS,
    AppleDeveloperBlockedError,
    AppleDeveloperConfig,
    EarlyAccessService,
    EmailVerificationRequiredError,
    GitHubOAuthConfig,
    InvalidApplicationError,
    InvalidConfigError,
    OAuthConfigBlockedError,
    RateLimitExceededError,
    STATUS_AUTO_APPROVED_PENDING_APPLE,
    STATUS_INVITED,
    STATUS_MANUAL_REVIEW_QUEUE,
    STATUS_REJECTED,
    WAIT_APPLE_DEVELOPER_PROGRAM,
    WAIT_OAUTH_CONFIG,
    build_self_hosted_docs_model,
    resolve_site_base_url,
)
from server.app import App, create_server  # noqa: E402
from server.features.early_access.feature import register as register_early_access  # noqa: E402


class EarlyAccessDomainAndConfigTests(unittest.TestCase):
    def test_site_base_url_is_configurable_and_zero_hardcoded_domains(self):
        prev = os.environ.pop("MIMI_SITE_BASE_URL", None)
        prev_pub = os.environ.pop("MIMI_PUBLIC_BASE_URL", None)
        try:
            self.assertEqual(resolve_site_base_url(), "")
            os.environ["MIMI_SITE_BASE_URL"] = "https://preview.example.org/"
            self.assertEqual(resolve_site_base_url(), "https://preview.example.org")
            self.assertEqual(
                resolve_site_base_url("http://127.0.0.1:18260/"),
                "http://127.0.0.1:18260",
            )
            with self.assertRaises(InvalidConfigError):
                resolve_site_base_url("ftp://bad.example.org")
            with self.assertRaises(InvalidConfigError):
                resolve_site_base_url("https://user:pass@bad.example.org")
        finally:
            if prev is not None:
                os.environ["MIMI_SITE_BASE_URL"] = prev
            else:
                os.environ.pop("MIMI_SITE_BASE_URL", None)
            if prev_pub is not None:
                os.environ["MIMI_PUBLIC_BASE_URL"] = prev_pub
            else:
                os.environ.pop("MIMI_PUBLIC_BASE_URL", None)

        forbidden_domains = ("yongen.com", "jeon.com")
        checked_files = [
            REPO_ROOT / "deploy/mimi_cli/early_access.py",
            REPO_ROOT / "frontend/server/features/early_access/__init__.py",
            REPO_ROOT / "frontend/server/features/early_access/feature.py",
            WEBSITE_DIR / "config.js",
            WEBSITE_DIR / "i18n.js",
            WEBSITE_DIR / "styles.css",
            WEBSITE_DIR / "app.js",
            WEBSITE_DIR / "index.html",
        ]
        for path in checked_files:
            content = path.read_text(encoding="utf-8").lower()
            for domain in forbidden_domains:
                self.assertNotIn(domain, content, f"Forbidden hardcoded domain {domain!r} in {path}")


class EarlyAccessWaitlistLogicTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_root = Path(self._tmp.name)
        self.fixed_now = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)
        self.svc = EarlyAccessService(
            self.state_root / "early_access.sqlite3",
            site_base_url="http://127.0.0.1:18260",
            apple_config=AppleDeveloperConfig(program_active=False),
            oauth_config=GitHubOAuthConfig(),
            max_per_github_id=3,
            max_per_ip=5,
            now_fn=lambda: self.fixed_now,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_90_day_account_age_threshold_and_voluntary_star_independence(self):
        # Exactly 90 days old + verified email + starred_repo=False -> WAITLIST_APPROVED_PENDING_APPLE
        created_90 = (self.fixed_now - timedelta(days=ACCOUNT_AGE_AUTO_APPROVE_DAYS)).isoformat()
        res_old = self.svc.apply(
            github_id=10001,
            github_login="veteran-dev",
            github_created_at=created_90,
            testflight_email="Veteran@Example.com",
            email_verified=True,
            device_model="iPhone 16 Pro",
            os_version="iOS 18.2",
            platform="ios",
            starred_repo=False,
            source_ip="10.0.0.1",
        )
        self.assertEqual(res_old["action"], "created")
        self.assertEqual(res_old["application"]["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)
        self.assertEqual(res_old["application"]["account_age_days"], 90)
        self.assertFalse(res_old["application"]["starred_repo"])
        self.assertIsNone(res_old["public_testflight_url"])
        self.assertEqual(res_old["blocked_reason"], WAIT_APPLE_DEVELOPER_PROGRAM)

        # 89 days old -> MANUAL_REVIEW_QUEUE even if starred_repo=True
        created_89 = (self.fixed_now - timedelta(days=ACCOUNT_AGE_AUTO_APPROVE_DAYS - 1)).isoformat()
        res_new = self.svc.apply(
            github_id=10002,
            github_login="https://github.com/newcomer-dev",
            github_created_at=created_89,
            testflight_email="newcomer@example.com",
            email_verified=True,
            device_model="MacBook Pro M3",
            os_version="macOS 15.2",
            platform="macos",
            starred_repo=True,
            source_ip="10.0.0.2",
        )
        self.assertEqual(res_new["application"]["github_login"], "newcomer-dev")
        self.assertEqual(res_new["application"]["status"], STATUS_MANUAL_REVIEW_QUEUE)
        self.assertEqual(res_new["application"]["account_age_days"], 89)

        # Self-hosted docs model never requires star or waitlist
        docs = build_self_hosted_docs_model(site_base_url=self.svc.site_base_url)
        self.assertTrue(docs["available"])
        self.assertFalse(docs["requires_github_star"])
        self.assertFalse(docs["requires_waitlist"])

    def test_duplicate_reapply_updates_existing_slot_without_spawning_duplicates(self):
        created_120 = (self.fixed_now - timedelta(days=120)).isoformat()
        first = self.svc.apply(
            github_id="20001",
            github_login="alice-gh",
            github_created_at=created_120,
            testflight_email="alice@example.com",
            email_verified=True,
            device_model="iPhone 15",
            os_version="iOS 18.0",
            starred_repo=False,
            source_ip="10.0.0.10",
        )
        second = self.svc.apply(
            github_id="20001",
            github_login="alice-gh",
            github_created_at=created_120,
            testflight_email="alice.new@example.com",
            email_verified=True,
            device_model="iPhone 16 Pro",
            os_version="iOS 18.2",
            starred_repo=False,
            source_ip="10.0.0.10",
        )
        self.assertEqual(second["action"], "updated")
        self.assertTrue(second["duplicate_reapply"])
        self.assertEqual(second["application"]["application_id"], first["application"]["application_id"])
        self.assertEqual(second["application"]["testflight_email"], "alice.new@example.com")
        self.assertEqual(second["application"]["device_model"], "iPhone 16 Pro")
        self.assertEqual(second["application"]["submission_count"], 2)
        self.assertEqual(self.svc.get_metrics()["total"], 1)

    def test_validation_and_email_verification_required(self):
        created_120 = (self.fixed_now - timedelta(days=120)).isoformat()
        with self.assertRaises(EmailVerificationRequiredError):
            self.svc.apply(
                github_id="30001",
                github_login="unverified-user",
                github_created_at=created_120,
                testflight_email="unverified@example.com",
                email_verified=False,
                device_model="iPhone 16",
                os_version="iOS 18.1",
            )
        with self.assertRaises(InvalidApplicationError):
            self.svc.apply(
                github_id="30002",
                github_login="future-user",
                github_created_at=(self.fixed_now + timedelta(days=1)).isoformat(),
                testflight_email="future@example.com",
                email_verified=True,
                device_model="iPhone 16",
                os_version="iOS 18.1",
            )
        with self.assertRaises(InvalidApplicationError):
            self.svc.apply(
                github_id="30003",
                github_login="settings",  # reserved GitHub path
                github_created_at=created_120,
                testflight_email="bad@example.com",
                email_verified=True,
                device_model="iPhone 16",
                os_version="iOS 18.1",
            )

    def test_rate_limiting_per_github_id_and_per_source_ip(self):
        created_120 = (self.fixed_now - timedelta(days=120)).isoformat()
        # max_per_github_id = 3
        for idx in range(3):
            self.svc.apply(
                github_id="40001",
                github_login="rate-gh",
                github_created_at=created_120,
                testflight_email="rate@example.com",
                email_verified=True,
                device_model=f"iPhone 16 #{idx}",
                os_version="iOS 18.2",
                source_ip=f"10.0.1.{idx + 1}",
            )
        with self.assertRaises(RateLimitExceededError) as ctx_gh:
            self.svc.apply(
                github_id="40001",
                github_login="rate-gh",
                github_created_at=created_120,
                testflight_email="rate@example.com",
                email_verified=True,
                device_model="iPhone 16 #4",
                os_version="iOS 18.2",
                source_ip="10.0.1.99",
            )
        self.assertEqual(ctx_gh.exception.code, "RATE_LIMIT_GITHUB_ID")

        # max_per_ip = 5 across distinct github_ids
        for idx in range(5):
            self.svc.apply(
                github_id=f"5000{idx}",
                github_login=f"ip-user-{idx}",
                github_created_at=created_120,
                testflight_email=f"u{idx}@example.com",
                email_verified=True,
                device_model="iPhone 16",
                os_version="iOS 18.2",
                source_ip="192.0.2.55",
            )
        with self.assertRaises(RateLimitExceededError) as ctx_ip:
            self.svc.apply(
                github_id="50009",
                github_login="ip-user-9",
                github_created_at=created_120,
                testflight_email="u9@example.com",
                email_verified=True,
                device_model="iPhone 16",
                os_version="iOS 18.2",
                source_ip="192.0.2.55",
            )
        self.assertEqual(ctx_ip.exception.code, "RATE_LIMIT_SOURCE_IP")

    def test_apple_blocked_fails_closed_and_oauth_fails_closed(self):
        created_120 = (self.fixed_now - timedelta(days=120)).isoformat()
        self.svc.apply(
            github_id="60001",
            github_login="queued-user",
            github_created_at=created_120,
            testflight_email="queued@example.com",
            email_verified=True,
            device_model="iPhone 16 Pro",
            os_version="iOS 18.2",
            starred_repo=False,
        )
        with self.assertRaises(AppleDeveloperBlockedError) as ctx:
            self.svc.invite_batch(limit=10, actor="admin-1")
        self.assertEqual(ctx.exception.code, WAIT_APPLE_DEVELOPER_PROGRAM)
        metrics = self.svc.get_metrics()
        self.assertEqual(metrics["invited"], 0)
        self.assertEqual(metrics["auto_approved_queued"], 1)
        self.assertEqual(metrics["blocked_reason"], WAIT_APPLE_DEVELOPER_PROGRAM)
        self.assertIsNone(metrics["public_testflight_url"])

        with self.assertRaises(OAuthConfigBlockedError) as oauth_ctx:
            self.svc.begin_github_oauth()
        self.assertEqual(oauth_ctx.exception.code, WAIT_OAUTH_CONFIG)

    def test_admin_review_and_active_apple_inviter_with_cold_reload(self):
        created_10 = (self.fixed_now - timedelta(days=10)).isoformat()
        created_120 = (self.fixed_now - timedelta(days=120)).isoformat()
        self.svc.apply(
            github_id="70001",
            github_login="young-acct",
            github_created_at=created_10,
            testflight_email="young@example.com",
            email_verified=True,
            device_model="iPad Pro",
            os_version="iPadOS 18.2",
            platform="ipados",
        )
        self.svc.apply(
            github_id="70002",
            github_login="rejected-acct",
            github_created_at=created_10,
            testflight_email="rej@example.com",
            email_verified=True,
            device_model="iPhone 15",
            os_version="iOS 18.1",
        )
        approved = self.svc.review_application(
            github_id="70001",
            decision="approve",
            reviewer="owner-1",
            note="verified community contributor",
        )
        self.assertEqual(approved["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)

        # Re-apply by admin-approved <90d user must NOT downgrade back to MANUAL_REVIEW_QUEUE
        reapplied = self.svc.apply(
            github_id="70001",
            github_login="young-acct",
            github_created_at=created_10,
            testflight_email="young@example.com",
            email_verified=True,
            device_model="iPad Pro M4",
            os_version="iPadOS 18.2",
            platform="ipados",
        )
        self.assertEqual(reapplied["application"]["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)

        rejected = self.svc.review_application(
            github_id="70002",
            decision="reject",
            reviewer="owner-1",
        )
        self.assertEqual(rejected["status"], STATUS_REJECTED)

        # Cold reload with active Apple inviter stub
        invited_calls = []

        def fake_asc_inviter(payload):
            invited_calls.append(payload)
            return {"status": "INVITED"}

        reloaded = EarlyAccessService(
            self.state_root / "early_access.sqlite3",
            apple_config=AppleDeveloperConfig(
                program_active=True,
                key_id="KEY123",
                issuer_id="ISSUER123",
                testflight_group_id="GRP123",
                team_id="TEAM123",
                asc_cli_inviter=fake_asc_inviter,
            ),
            now_fn=lambda: self.fixed_now,
        )
        reloaded.apply(
            github_id="70003",
            github_login="unstarred-vet",
            github_created_at=created_120,
            testflight_email="vet@example.com",
            email_verified=True,
            device_model="iPhone 16",
            os_version="iOS 18.2",
            starred_repo=False,
        )
        batch_res = reloaded.invite_batch(limit=10, actor="owner-1")
        self.assertEqual(batch_res["invited"], 2)
        self.assertEqual({c["github_id"] for c in invited_calls}, {"70001", "70003"})
        self.assertEqual(reloaded.get_application(github_id="70001")["status"], STATUS_INVITED)
        self.assertEqual(reloaded.get_application(github_id="70002")["status"], STATUS_REJECTED)


class EarlyAccessServerAndWebsiteTests(unittest.TestCase):
    def _build_app(self, state_root: Path, auth_state: dict, services_extra: dict | None = None):
        services = {
            "v18_state_root": state_root,
            "early_access_admins": ["admin-owner"],
            **(services_extra or {}),
        }
        app = App(root=FRONTEND_DIR, fixture=False, services=services)

        def auth_provider(req):
            hdr_principal = (req.headers or {}).get("X-Test-Principal")
            if not auth_state.get("authenticated", True):
                return {"authenticated": False}
            return {
                "authenticated": True,
                "principal": hdr_principal or auth_state.get("principal", "admin-owner"),
                "profile": "default",
            }

        app.set_auth_provider(auth_provider)
        register_early_access(app)
        return app

    def _http(self, base_url: str, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = {**(headers or {})}
        if data is not None:
            req_headers["Content-Type"] = "application/json"
        req = UrlRequest(f"{base_url}{path}", data=data, method=method, headers=req_headers)
        try:
            with urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as err:
            return err.code, dict(err.headers), err.read()

    def test_http_endpoints_auth_fail_closed_and_static_website_serving(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            auth_state = {"authenticated": False, "principal": "admin-owner"}
            app = self._build_app(state_root, auth_state)
            httpd = create_server(app, port=0)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{httpd.server_port}"

            try:
                # 1. Unauthenticated access denied
                st, _, raw = self._http(base_url, "GET", "/api/features/early_access/config")
                self.assertEqual(st, 401)
                self.assertEqual(json.loads(raw)["error"]["code"], "AUTH_REQUIRED")

                # 2. Authenticated config & status
                auth_state["authenticated"] = True
                st, _, raw = self._http(base_url, "GET", "/api/features/early_access/config")
                self.assertEqual(st, 200)
                cfg = json.loads(raw)
                self.assertFalse(cfg["apple_developer_program_active"])
                self.assertEqual(cfg["blocked_reason"], WAIT_APPLE_DEVELOPER_PROGRAM)
                self.assertIsNone(cfg["public_testflight_url"])
                self.assertFalse(cfg["star_required"])

                # 3. Apply (>=90d auto-queued & <90d manual review)
                old_created = (datetime.now(timezone.utc) - timedelta(days=150)).isoformat()
                new_created = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
                st, _, raw = self._http(
                    base_url,
                    "POST",
                    "/api/features/early_access/apply",
                    {
                        "github_id": "91001",
                        "github_login": "senior-user",
                        "github_created_at": old_created,
                        "testflight_email": "senior@example.com",
                        "email_verified": True,
                        "device_model": "iPhone 16 Pro",
                        "os_version": "iOS 18.2",
                        "starred_repo": False,
                    },
                )
                self.assertEqual(st, 200, raw)
                self.assertEqual(json.loads(raw)["application"]["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)

                st, _, raw = self._http(
                    base_url,
                    "POST",
                    "/api/features/early_access/apply",
                    {
                        "github_id": "91002",
                        "github_login": "junior-user",
                        "github_created_at": new_created,
                        "testflight_email": "junior@example.com",
                        "email_verified": True,
                        "device_model": "iPhone 15",
                        "os_version": "iOS 18.1",
                        "starred_repo": True,
                    },
                )
                self.assertEqual(st, 200, raw)
                self.assertEqual(json.loads(raw)["application"]["status"], STATUS_MANUAL_REVIEW_QUEUE)

                # 4. Non-admin denied on review / invite_batch / include_applications
                st, _, raw = self._http(
                    base_url,
                    "POST",
                    "/api/features/early_access/review",
                    {"github_id": "91002", "decision": "approve"},
                    headers={"X-Test-Principal": "regular-user"},
                )
                self.assertEqual(st, 403)
                self.assertEqual(json.loads(raw)["error"]["code"], "ADMIN_REQUIRED")

                # 5. Admin review succeeds; invite_batch fails closed with WAIT_APPLE_DEVELOPER_PROGRAM
                st, _, raw = self._http(
                    base_url,
                    "POST",
                    "/api/features/early_access/review",
                    {"github_id": "91002", "decision": "approve"},
                )
                self.assertEqual(st, 200, raw)
                self.assertEqual(json.loads(raw)["application"]["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)

                st, _, raw = self._http(
                    base_url,
                    "POST",
                    "/api/features/early_access/invite_batch",
                    {"limit": 20},
                )
                self.assertEqual(st, 409)
                err_payload = json.loads(raw)
                self.assertEqual(err_payload["error"]["code"], WAIT_APPLE_DEVELOPER_PROGRAM)
                self.assertEqual(err_payload["error"]["details"]["invited"], 0)

                # 6. OAuth start fails closed when unconfigured
                st, _, raw = self._http(base_url, "GET", "/api/features/early_access/oauth/start")
                self.assertEqual(st, 503)
                self.assertEqual(json.loads(raw)["error"]["code"], WAIT_OAUTH_CONFIG)

                # 7. Website static & SPA serving
                st, hdrs, body = self._http(base_url, "GET", "/api/features/early_access/site")
                self.assertEqual(st, 200)
                self.assertIn("text/html", hdrs.get("Content-Type", ""))
                html_text = body.decode("utf-8")
                self.assertIn('<base href="/api/features/early_access/site/">', html_text)
                self.assertIn("WAIT_APPLE_DEVELOPER_PROGRAM", html_text)

                for asset, expected_ct in (
                    ("config.js", "application/javascript"),
                    ("i18n.js", "application/javascript"),
                    ("styles.css", "text/css"),
                    ("app.js", "application/javascript"),
                    ("early-access", "text/html"),
                ):
                    st, hdrs, asset_bytes = self._http(
                        base_url,
                        "GET",
                        f"/api/features/early_access/site/{asset}",
                    )
                    self.assertEqual(st, 200, asset)
                    self.assertIn(expected_ct, hdrs.get("Content-Type", ""))
                    self.assertGreater(len(asset_bytes), 50)

                # Traversal blocked
                st, _, _ = self._http(base_url, "GET", "/api/features/early_access/site/..%2Fserver%2Fapp.py")
                self.assertEqual(st, 404)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_website_js_syntax_i18n_routes_and_config_via_node(self):
        for js_name in ("config.js", "i18n.js", "app.js"):
            proc = subprocess.run(
                ["node", "--check", str(WEBSITE_DIR / js_name)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

        node_script = """
        import assert from 'node:assert/strict';
        import './config.js';
        import './i18n.js';
        import './app.js';

        const cfg = globalThis.MimiSiteConfig;
        const i18n = globalThis.MimiSiteI18n;
        const app = globalThis.MimiWebsiteApp;

        // 1. Configurable MIMI_SITE_BASE_URL (default relative "")
        assert.strictEqual(cfg.MIMI_SITE_BASE_URL, '');
        assert.strictEqual(cfg.resolveApiUrl('/status'), '/api/features/early_access/status');
        assert.strictEqual(
          cfg.resolveApiUrl('/apply', 'https://custom-host.example/'),
          'https://custom-host.example/api/features/early_access/apply'
        );

        // 2. All 8 routes present & normalized
        const expectedPaths = ['/', '/mimi', '/download', '/early-access', '/docs', '/privacy', '/status', '/admin'];
        assert.deepStrictEqual(cfg.ROUTES.map(r => r.path), expectedPaths);
        assert.strictEqual(app.normalizeRoutePath('#/early-access'), '/early-access');
        assert.strictEqual(app.normalizeRoutePath('/api/features/early_access/site/admin'), '/admin');

        // 3. All 3 languages present with matching key coverage
        assert.deepStrictEqual(i18n.SUPPORTED_LANGS, ['zh-CN', 'zh-TW', 'en']);
        const enKeys = Object.keys(i18n.TRANSLATIONS.en).sort();
        for (const lang of i18n.SUPPORTED_LANGS) {
          assert.deepStrictEqual(Object.keys(i18n.TRANSLATIONS[lang]).sort(), enKeys, 'Mismatch keys for ' + lang);
        }
        assert.ok(i18n.t('zh-CN', 'banner.appleWaitTitle').includes('WAIT_APPLE_DEVELOPER_PROGRAM'));
        assert.ok(i18n.t('zh-TW', 'banner.appleWaitTitle').includes('WAIT_APPLE_DEVELOPER_PROGRAM'));
        assert.ok(i18n.t('en', 'banner.appleWaitTitle').includes('WAIT_APPLE_DEVELOPER_PROGRAM'));
        """
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", node_script],
            cwd=str(WEBSITE_DIR),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        # Also verify MIMI_SITE_BASE_URL env override in config.js
        env_with_base = {**os.environ, "MIMI_SITE_BASE_URL": "https://env-site.example/"}
        proc_env = subprocess.run(
            [
                "node",
                "--input-type=module",
                "-e",
                "import assert from 'node:assert/strict'; import './config.js'; assert.strictEqual(globalThis.MimiSiteConfig.MIMI_SITE_BASE_URL, 'https://env-site.example');",
            ],
            cwd=str(WEBSITE_DIR),
            env=env_with_base,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc_env.returncode, 0, proc_env.stderr)


if __name__ == "__main__":
    unittest.main()
