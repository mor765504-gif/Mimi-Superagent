"""VNext18 Tests: Early Access Waitlist, Anti-Abuse, Fail-Closed Apple TestFlight, & Website SPA."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request as UrlRequest, build_opener, urlopen

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = REPO_ROOT / "frontend"
WEBSITE_DIR = FRONTEND_DIR / "website"

for p in (str(REPO_ROOT), str(REPO_ROOT / "core"), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from deploy.mimi_cli import apple_asc_config  # noqa: E402
from deploy.mimi_cli.early_access import (  # noqa: E402
    ACCOUNT_AGE_AUTO_APPROVE_DAYS,
    AppleDeveloperBlockedError,
    AppleDeveloperConfig,
    EarlyAccessError,
    EarlyAccessService,
    EmailVerificationRequiredError,
    GitHubOAuthConfig,
    InvalidApplicationError,
    InvalidConfigError,
    OAuthConfigBlockedError,
    OAUTH_CALLBACK_PATH,
    OAUTH_SESSION_TTL,
    OAUTH_STATE_TTL,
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


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _GitHubFetch:
    def __init__(self):
        self.calls = []
        self.used_codes = []
        self.profiles = {}

    def add(self, code, github_id, login, created_at, email):
        self.profiles[code] = (
            {"id": github_id, "login": login, "created_at": created_at},
            [{"email": email, "verified": True},
             {"email": "unverified@example.com", "verified": False}],
        )

    def __call__(self, request):
        self.calls.append(request)
        parsed = urlsplit(request.full_url)
        if parsed.netloc == "github.com":
            assert parsed.path == "/login/oauth/access_token"
            assert request.get_method() == "POST"
            form = parse_qs(request.data.decode("ascii"))
            assert form["client_id"] == ["test-client"]
            assert form["client_secret"] == ["test-secret"]
            assert "code_verifier" in form
            code = form["code"][0]
            self.used_codes.append(code)
            return {"access_token": "mock-" + code} if code in self.profiles else {"error": "bad_verification_code"}
        assert parsed.netloc == "api.github.com"
        assert request.get_method() == "GET"
        profile, emails = self.profiles[request.get_header("Authorization").removeprefix("Bearer mock-")]
        if parsed.path == "/user":
            return profile
        assert parsed.path == "/user/emails"
        return emails


class EarlyAccessDomainAndConfigTests(unittest.TestCase):
    def test_self_hosted_docs_commands_run_from_checkout(self):
        commands = {item["id"]: item["command"] for item in build_self_hosted_docs_model()["commands"]}
        with tempfile.TemporaryDirectory() as temporary_home:
            env = {
                **os.environ, "HOME": str(Path(temporary_home).resolve()),
                "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
            }
            for command_id, expected_key in (("clone_and_setup", "state"), ("doctor_check", "initialized")):
                run = subprocess.run(
                    ["/bin/sh", "-c", commands[command_id]], cwd=REPO_ROOT, env=env,
                    capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
                self.assertIn(expected_key, json.loads(run.stdout))

    def test_asc_env_and_keychain_inviter_dispatch_and_fail_closed(self):
        common = {
            "MIMI_APPLE_DEVELOPER_PROGRAM_ACTIVE": "1",
            "APPLE_CONNECT_APP_ID": "123456",
            "APPLE_TESTFLIGHT_GROUP_ID": "private-group",
            "MIMI_GITHUB_CLIENT_SECRET": "not-for-asc",
            "ASC_BEARER_TOKEN_COMMAND": "unexpected-override",
            "ASC_PROFILE": "fixture",
        }
        legacy = {
            "APPLE_APP_STORE_CONNECT_KEY_ID": "env-key",
            "APPLE_APP_STORE_CONNECT_ISSUER_ID": "env-issuer",
            "APPLE_APP_STORE_CONNECT_PRIVATE_KEY_B64": "fixture-key",
        }
        profile = {"name": "fixture", "keyId": "keychain-key", "storedIn": "keychain"}
        for stored, source, expected_key in (
            ([], legacy, "env-key"),
            ([profile], legacy, "keychain-key"),
            ([{**profile, "storedIn": "config"}], {}, ""),
            ([], {"ASC_KEY_ID": "partial", "APPLE_CONNECT_ISSUER_ID": "other"}, ""),
            ([], {}, ""),
        ):
            with self.subTest(expected_key=expected_key, stored=stored):
                responses = {
                    ("auth", "doctor"): {
                        "summary": {"errors": 0},
                        "sections": [{"title": "Storage", "checks": [
                            {"status": "ok", "message": "System keychain is available"},
                        ]}],
                    },
                    ("auth", "status"): {"credentials": stored, "environmentCredentialsComplete": True},
                    ("testflight", "testers"): {
                        "invitationId": "inv-1", "appId": "123456", "email": "tester@example.com",
                    },
                }

                def run_cli(argv, **kwargs):
                    return subprocess.CompletedProcess(argv, 0, json.dumps(responses[tuple(argv[1:3])]), "")

                with (
                    patch.dict(os.environ, {**common, **source}, clear=True),
                    patch.object(apple_asc_config.shutil, "which", return_value="/fixture/asc"),
                    patch.object(apple_asc_config.subprocess, "run", side_effect=run_cli) as run,
                    patch.object(apple_asc_config, "resolve_asc_credentials",
                                 wraps=apple_asc_config.resolve_asc_credentials) as resolve,
                ):
                    cfg = AppleDeveloperConfig.from_env()
                    self.assertEqual(cfg.key_id, expected_key)
                    expected = (True, None) if expected_key else (False, WAIT_APPLE_DEVELOPER_PROGRAM)
                    self.assertEqual(cfg.is_ready(), expected)
                    result = cfg.asc_cli_inviter({"testflight_email": "Tester@example.com"})
                    self.assertEqual(resolve.call_count, 2)
                    mutations = [call for call in run.call_args_list if call.args[0][1] == "testflight"]
                    if not expected_key:
                        self.assertEqual(result, {"status": "REJECTED", "reason": WAIT_APPLE_DEVELOPER_PROGRAM})
                        self.assertEqual(mutations, [])
                        continue
                    self.assertEqual(result, {"status": "INVITED", "invitation_id": "inv-1"})
                    self.assertEqual(len(mutations), 1)
                    args, kwargs = mutations[0]
                    self.assertEqual(args[0], [
                        "/fixture/asc", "testflight", "testers", "invite", "--app=123456",
                        "--email=tester@example.com", "--group=private-group", "--output", "json",
                    ])
                    self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
                    child_env = kwargs["env"]
                    self.assertNotIn("MIMI_GITHUB_CLIENT_SECRET", child_env)
                    self.assertNotIn("ASC_BEARER_TOKEN_COMMAND", child_env)
                    if stored:
                        self.assertEqual(child_env["ASC_PROFILE"], "fixture")
                        self.assertNotIn("ASC_KEY_ID", child_env)
                    else:
                        self.assertEqual(child_env["ASC_KEY_ID"], "env-key")
                        self.assertEqual(child_env["ASC_ISSUER_ID"], "env-issuer")
                        self.assertEqual(child_env["ASC_PRIVATE_KEY_B64"], "fixture-key")

    def test_asc_inviter_requires_matching_receipt_and_never_retries_uncertain_outcomes(self):
        env = {
            "MIMI_APPLE_DEVELOPER_PROGRAM_ACTIVE": "1",
            "ASC_APP_ID": "123456",
            "ASC_TESTFLIGHT_GROUP_ID": "private-group",
            "ASC_KEY_ID": "fixture-key",
            "ASC_ISSUER_ID": "fixture-issuer",
            "ASC_PRIVATE_KEY_B64": "fixture-private-key",
        }
        for failure, reason in (
            (subprocess.TimeoutExpired("asc", 60), "ASC_INVITE_TIMEOUT"),
            (subprocess.CompletedProcess([], 1, "", "private stderr"), "ASC_INVITE_FAILED"),
            (subprocess.CompletedProcess([], 0, "invalid json", ""), "ASC_INVITE_RECEIPT_MISSING"),
            (subprocess.CompletedProcess(
                [], 0, '{"invitationId":"inv-1","appId":"different-app","email":"tester@example.com"}', "",
            ), "ASC_INVITE_RECEIPT_MISSING"),
        ):
            with (
                self.subTest(reason=reason),
                patch.dict(os.environ, env, clear=True),
                patch.object(apple_asc_config.shutil, "which", return_value="/fixture/asc"),
                patch.object(apple_asc_config, "_keychain_credentials", return_value=None),
                patch.object(apple_asc_config.subprocess, "run", side_effect=[failure]) as run,
            ):
                cfg = AppleDeveloperConfig.from_env()
                self.assertEqual(cfg.is_ready(recheck_credentials=True), (True, None))
                self.assertEqual(
                    cfg.asc_cli_inviter({"testflight_email": "tester@example.com"}),
                    {"status": "UNKNOWN", "reason": reason},
                )
                run.assert_called_once()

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

    def test_oauth_pkce_and_session_survive_reload_and_expire(self):
        fetcher = _GitHubFetch()
        fetcher.add("ok", 19, "verified-user", "2020-01-01T00:00:00Z", "verified@example.com")
        config = GitHubOAuthConfig(client_id="test-client", client_secret="test-secret")

        def service():
            return EarlyAccessService(
                self.svc.db_path, site_base_url="https://example.org", oauth_config=config,
                oauth_fetcher=fetcher, now_fn=lambda: self.fixed_now,
            )

        callback = "https://example.org" + OAUTH_CALLBACK_PATH
        starter = service()
        flow, browser_nonce = starter.begin_github_oauth(redirect_uri=callback)
        oauth_query = parse_qs(urlsplit(flow["authorize_url"]).query)
        self.assertEqual(oauth_query["redirect_uri"], [callback])
        self.assertEqual(oauth_query["state"], [flow["state"]])
        self.assertEqual(oauth_query["code_challenge_method"], ["S256"])
        self.assertNotIn(browser_nonce, flow["authorize_url"])
        reloaded = service()
        with self.assertRaisesRegex(EarlyAccessError, "INVALID_OAUTH_STATE"):
            reloaded.finish_github_oauth(state=flow["state"], code="ok", browser_nonce="a" * 43)
        self.assertEqual(fetcher.calls, [])

        def redeem(svc):
            try:
                return svc.finish_github_oauth(state=flow["state"], code="ok", browser_nonce=browser_nonce)
            except EarlyAccessError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as workers:
            result = list(workers.map(redeem, (reloaded, starter)))
        self.assertEqual(result.count("INVALID_OAUTH_STATE"), 1)
        token, = [value for value in result if value != "INVALID_OAUTH_STATE"]
        self.assertEqual(fetcher.used_codes, ["ok"])
        form = parse_qs(fetcher.calls[0].data.decode("ascii"))
        self.assertEqual(form["redirect_uri"], [callback])
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest())
        self.assertEqual(oauth_query["code_challenge"], [challenge.decode().rstrip("=")])
        self.assertFalse(service().get_applicant_status(token=token)["found"])

        stale, stale_cookie = starter.begin_github_oauth()
        self.fixed_now += timedelta(seconds=OAUTH_STATE_TTL)
        with self.assertRaisesRegex(EarlyAccessError, "INVALID_OAUTH_STATE"):
            reloaded.finish_github_oauth(state=stale["state"], code="ok", browser_nonce=stale_cookie)
        self.assertEqual(fetcher.used_codes, ["ok"])
        self.fixed_now += timedelta(seconds=OAUTH_SESSION_TTL - OAUTH_STATE_TTL)
        with self.assertRaisesRegex(EarlyAccessError, "OAUTH_SESSION_REQUIRED"):
            reloaded.get_applicant_status(token=token)

        failed, failed_cookie = starter.begin_github_oauth()
        with self.assertRaisesRegex(EarlyAccessError, "OAUTH_EXCHANGE_FAILED"):
            reloaded.finish_github_oauth(state=failed["state"], code="invalid", browser_nonce=failed_cookie)
        with self.assertRaisesRegex(EarlyAccessError, "INVALID_OAUTH_STATE"):
            reloaded.finish_github_oauth(state=failed["state"], code="ok", browser_nonce=failed_cookie)

    def test_legacy_application_needs_reverification_and_unknown_invite_stays_fenced(self):
        created_at = (self.fixed_now - timedelta(days=20)).isoformat()
        legacy = self.svc.apply(
            github_id="19", github_login="verified-user", github_created_at=created_at,
            testflight_email="legacy@example.com", email_verified=True, device_model="iPhone 16", os_version="iOS 18",
        )["application"]
        self.svc.review_application(github_id="19", decision="approve")
        with sqlite3.connect(self.svc.db_path) as conn:
            conn.execute("ALTER TABLE early_access_applications DROP COLUMN identity_verified")

        invite_calls = []

        def unknown_invite(record):
            invite_calls.append(record)
            return {"status": "UNKNOWN", "reason": "ASC_INVITE_TIMEOUT"}

        config = AppleDeveloperConfig(
            program_active=True, key_id="key", issuer_id="issuer", team_id="team",
            testflight_group_id="group", asc_cli_inviter=unknown_invite,
        )
        fetcher = _GitHubFetch()
        fetcher.add("ok", 19, "verified-user", created_at, "verified@example.com")

        def service():
            return EarlyAccessService(
                self.svc.db_path, apple_config=config,
                oauth_config=GitHubOAuthConfig(client_id="test-client", client_secret="test-secret"),
                oauth_fetcher=fetcher, now_fn=lambda: self.fixed_now,
            )

        svc = service()
        self.assertFalse(svc.get_application(github_id="19")["identity_verified"])
        self.assertEqual(svc.invite_batch()["invited"], 0)
        self.assertFalse(invite_calls)
        flow, cookie = svc.begin_github_oauth()
        token = svc.finish_github_oauth(state=flow["state"], code="ok", browser_nonce=cookie)
        self.assertFalse(svc.get_applicant_status(token=token)["found"])
        verified = svc.apply_with_oauth(
            token=token, testflight_email="verified@example.com", device_model="iPhone 16", os_version="iOS 18",
        )["application"]
        self.assertEqual(verified["application_id"], legacy["application_id"])
        self.assertEqual(verified["status"], STATUS_MANUAL_REVIEW_QUEUE)
        self.assertIsNone(verified["review_decision"])
        self.assertTrue(svc.get_applicant_status(token=token)["found"])
        svc.review_application(github_id="19", decision="approve", reviewer="admin-owner")
        with ThreadPoolExecutor(max_workers=2) as workers:
            batches = list(workers.map(lambda instance: instance.invite_batch(), (svc, service())))
        self.assertEqual(sum(batch["invited"] for batch in batches), 0)
        failures = [record for batch in batches for record in batch["failed_records"]]
        self.assertEqual([item["status"] for item in failures], ["UNKNOWN"])
        self.assertEqual(service().invite_batch()["failed"], 0)
        self.assertEqual([call["testflight_email"] for call in invite_calls], ["verified@example.com"])
        with self.assertRaisesRegex(EarlyAccessError, "INVITE_RECONCILIATION_REQUIRED"):
            svc.review_application(github_id="19", decision="reject")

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

    def _http(self, base_url, method, path, body=None, headers=None, *, follow_redirects=True):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = {**(headers or {})}
        if data is not None:
            req_headers["Content-Type"] = "application/json"
        req = UrlRequest(f"{base_url}{path}", data=data, method=method, headers=req_headers)
        try:
            open_request = urlopen if follow_redirects else build_opener(_NoRedirect()).open
            with open_request(req, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as err:
            return err.code, dict(err.headers), err.read()

    @contextmanager
    def _server(self, *, admin_config=("admin-owner",), oauth_config=None, fetcher=None):
        auth = {"authenticated": False}
        with tempfile.TemporaryDirectory() as td:
            app = self._build_app(Path(td), auth, {
                "early_access_admins": admin_config,
                "apple_developer_config": AppleDeveloperConfig(),
                "github_oauth_config": oauth_config or GitHubOAuthConfig(),
                "early_access_oauth_fetcher": fetcher,
                "site_base_url": "",
            })

            @app.route("GET", "/api/features/test_host_boundary/private")
            def private_route(request):
                return {"principal": request.auth["principal"]}

            with create_server(app, port=0) as httpd:
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                try:
                    yield f"http://127.0.0.1:{httpd.server_port}", auth
                finally:
                    httpd.shutdown()
                    thread.join(timeout=5)

    def test_public_config_status_and_website_with_internal_auth_intact(self):
        prefix = "/api/features/early_access"
        with self._server() as (url, _):
            status, _, raw = self._http(url, "GET", prefix + "/config")
            self.assertEqual(status, 200)
            cfg = json.loads(raw)
            self.assertFalse(cfg["apple_developer_program_active"])
            self.assertEqual(cfg["blocked_reason"], WAIT_APPLE_DEVELOPER_PROGRAM)
            self.assertIsNone(cfg["public_testflight_url"])
            self.assertFalse(cfg["star_required"])
            status, _, raw = self._http(url, "GET", prefix + "/status")
            self.assertEqual(status, 200)
            self.assertNotIn("application", json.loads(raw))
            for route in ("/oauth/start", "/oauth/callback"):
                status, _, raw = self._http(url, "GET", prefix + route)
                self.assertEqual(status, 503)
                self.assertEqual(json.loads(raw)["error"]["code"], WAIT_OAUTH_CONFIG)
            status, _, _ = self._http(url, "GET", "/api/features/test_host_boundary/private")
            self.assertEqual(status, 401)
            status, hdrs, raw = self._http(url, "GET", prefix + "/site")
            self.assertEqual(status, 200)
            self.assertIn("text/html", hdrs.get("Content-Type", ""))
            self.assertIn(b'<base href="/api/features/early_access/site/">', raw)
            self.assertIn(b'id="apple-wait-banner"', raw)
            self.assertNotIn(b"WAIT_APPLE_DEVELOPER_PROGRAM", raw)
            for asset, content_type in (
                ("config.js", "application/javascript"),
                ("i18n.js", "application/javascript"),
                ("styles.css", "text/css"),
                ("app.js", "application/javascript"),
                ("early-access", "text/html"),
            ):
                status, hdrs, raw = self._http(url, "GET", f"{prefix}/site/{asset}")
                self.assertEqual(status, 200, asset)
                self.assertIn(content_type, hdrs.get("Content-Type", ""))
                self.assertGreater(len(raw), 50)
            status, _, _ = self._http(url, "GET", prefix + "/site/..%2Fserver%2Fapp.py")
            self.assertEqual(status, 404)
            status, _, _ = self._http(url, "POST", prefix + "/site")
            self.assertEqual(status, 405)

    def test_unconfigured_and_nonadmin_requests_fail_closed(self):
        prefix = "/api/features/early_access"
        with patch.dict(os.environ, {"MIMI_EARLY_ACCESS_ADMIN_TOKEN": "", "MIMI_EARLY_ACCESS_ADMINS": ""}):
            for admins in (None, ("another-owner",), ("admin-owner",)):
                with self.subTest(admins=admins), self._server(admin_config=admins) as (url, auth):
                    for authenticated in (False, True):
                        auth.update(authenticated=authenticated, principal="regular-user")
                        for method, route in (
                            ("POST", "/review"), ("POST", "/invite_batch"),
                            ("GET", "/status?include_applications=1"),
                            ("GET", "/site/%61dmin"), ("GET", "/site?asset=admin"),
                        ):
                            status, _, raw = self._http(
                                url, method, prefix + route, headers={
                                    "X-Early-Access-Admin-Token": "unconfigured",
                                    "Authorization": "Bearer applicant-token",
                                },
                            )
                            self.assertEqual(status, 403, (route, raw))
                            self.assertEqual(json.loads(raw)["error"]["code"], "ADMIN_REQUIRED")

    def test_admin_token_requires_trusted_host_identity(self):
        path = "/api/features/early_access/status?include_applications=1"
        with patch.dict(os.environ, {"MIMI_EARLY_ACCESS_ADMIN_TOKEN": "admin-secret"}):
            with self._server(admin_config=()) as (url, auth):
                header = {"X-Early-Access-Admin-Token": "admin-secret"}
                self.assertEqual(self._http(url, "GET", path, headers=header)[0], 403)
                auth.update(authenticated=True, principal="host-operator")
                self.assertEqual(self._http(url, "GET", path)[0], 403)
                status, _, raw = self._http(url, "GET", path, headers=header)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(raw)["applications"], [])

    def _start_oauth(self, url):
        status, headers, raw = self._http(url, "GET", "/api/features/early_access/oauth/start")
        self.assertEqual(status, 200, raw)
        self.assertIn("HttpOnly; SameSite=Lax", headers["Set-Cookie"])
        return json.loads(raw), headers["Set-Cookie"].split(";", 1)[0]

    def _login(self, url, *, code, method):
        flow, cookie = self._start_oauth(url)
        data = {"state": flow["state"], "code": code}
        if method == "GET":
            status, headers, raw = self._http(
                url, "GET", OAUTH_CALLBACK_PATH + "?" + urlencode(data), headers={"Cookie": cookie},
                follow_redirects=False,
            )
            self.assertEqual(status, 303, raw)
            self.assertEqual(headers["Location"], "/api/features/early_access/site/early-access")
            self.assertNotIn("mock-", str(headers))
        else:
            status, headers, raw = self._http(url, "POST", OAUTH_CALLBACK_PATH, data, {"Cookie": cookie})
            self.assertEqual(status, 200, raw)
            self.assertTrue(json.loads(raw)["oauth_session_token"])
            self.assertNotIn(b"mock-", raw)
        self.assertIn("HttpOnly; SameSite=Strict", headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";", 1)[0]

    def test_public_oauth_apply_owned_status_and_host_admin_operations(self):
        prefix = "/api/features/early_access"
        fetcher = _GitHubFetch()
        now = datetime.now(timezone.utc)
        fetcher.add("senior", 91001, "senior-user", (now - timedelta(days=150)).isoformat(), "senior@example.com")
        fetcher.add("junior", 91002, "junior-user", (now - timedelta(days=15)).isoformat(), "junior@example.com")
        cfg = GitHubOAuthConfig(client_id="test-client", client_secret="test-secret")
        with self._server(oauth_config=cfg, fetcher=fetcher) as (url, auth):
            status, _, raw = self._http(url, "GET", prefix + "/oauth/start?redirect_uri=https://example.com/callback")
            self.assertEqual(status, 400)
            self.assertEqual(json.loads(raw)["error"]["code"], "INVALID_OAUTH_REDIRECT")
            senior_cookie = self._login(url, code="senior", method="GET")
            junior_cookie = self._login(url, code="junior", method="POST")
            body = {"device_model": "iPhone 16", "os_version": "iOS 18.2", "testflight_email": "senior@example.com"}
            self.assertEqual(self._http(url, "POST", prefix + "/apply", body)[0], 401)
            for field, value in (
                ("github_id", "91001"), ("github_login", "senior-user"),
                ("github_created_at", "2020-01-01"), ("email_verified", True),
            ):
                status, _, raw = self._http(
                    url, "POST", prefix + "/apply", {**body, field: value}, {"Cookie": senior_cookie},
                )
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], "CLIENT_IDENTITY_FORBIDDEN")
            for email in ("unverified@example.com", "junior@example.com"):
                status, _, raw = self._http(
                    url, "POST", prefix + "/apply", {**body, "testflight_email": email}, {"Cookie": senior_cookie},
                )
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], "EMAIL_VERIFICATION_REQUIRED")

            token = senior_cookie.split("=", 1)[1]
            forged = token[:-1] + ("1" if token.endswith("0") else "0")
            self.assertEqual(
                self._http(url, "POST", prefix + "/apply", body, {"Authorization": "Bearer " + forged})[0], 401,
            )
            status, _, raw = self._http(url, "POST", prefix + "/apply", body, {"Authorization": "Bearer " + token})
            self.assertEqual(status, 200, raw)
            senior = json.loads(raw)["application"]
            self.assertEqual(senior["github_id"], "91001")
            self.assertEqual(senior["github_login"], "senior-user")
            self.assertTrue(senior["email_verified"])
            self.assertEqual(senior["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)
            self.assertNotIn("source_ip", senior)

            status, _, raw = self._http(
                url, "POST", prefix + "/apply",
                {**body, "testflight_email": "junior@example.com", "starred_repo": True},
                {"Cookie": junior_cookie},
            )
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["application"]["status"], STATUS_MANUAL_REVIEW_QUEUE)

            own_path = prefix + "/status?application_id=" + senior["application_id"]
            self.assertEqual(self._http(url, "GET", own_path)[0], 401)
            for route in (own_path, prefix + "/status?github_id=91001"):
                status, _, raw = self._http(url, "GET", route, headers={"Cookie": junior_cookie})
                self.assertEqual(status, 200)
                self.assertFalse(json.loads(raw)["found"])
                self.assertIsNone(json.loads(raw)["application"])
            status, _, raw = self._http(url, "GET", own_path, headers={"Cookie": senior_cookie})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["application"], senior)
            self.assertEqual(
                self._http(url, "GET", prefix + "/status?include_applications=1", headers={"Cookie": senior_cookie})[0],
                403,
            )

            auth["authenticated"] = True
            status, _, raw = self._http(
                url, "POST", prefix + "/review", {"github_id": "91002", "decision": "approve"},
            )
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["application"]["status"], STATUS_AUTO_APPROVED_PENDING_APPLE)
            status, _, raw = self._http(url, "GET", prefix + "/status?include_applications=yes")
            self.assertEqual(status, 200, raw)
            self.assertEqual(len(json.loads(raw)["applications"]), 2)
            status, _, raw = self._http(url, "POST", prefix + "/invite_batch", {"limit": 20})
            self.assertEqual(status, 409)
            failure = json.loads(raw)["error"]
            self.assertEqual(failure["code"], WAIT_APPLE_DEVELOPER_PROGRAM)
            self.assertEqual(failure["details"]["invited"], 0)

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
        for (const lang of i18n.SUPPORTED_LANGS) {
          const title = i18n.t(lang, 'banner.appleWaitTitle');
          assert.ok(title && title.length > 0, 'Missing appleWaitTitle for ' + lang);
          assert.ok(!title.includes('WAIT_APPLE_DEVELOPER_PROGRAM'), 'RR01 raw code leaked in ' + lang);
        }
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
