"""VNext18 Early Access Waitlist, GitHub Verification & App Store Connect Orchestration.

Design & Security Invariants (`pleasehold`-inspired):
- Configurable `SITE_BASE_URL` / `PUBLIC_BASE_URL` (`MIMI_SITE_BASE_URL` env or explicit
  config; default relative `""`). Never hardcodes any production domain.
- Server-authoritative GitHub identity verification & 90-day account-age threshold
  (`ACCOUNT_AGE_AUTO_APPROVE_DAYS = 90`):
  * `>= 90` days + verified TestFlight email + rate-limit pass -> `WAITLIST_APPROVED_PENDING_APPLE`
  * `< 90` days + verified TestFlight email + rate-limit pass -> `MANUAL_REVIEW_QUEUE`
- One canonical active application per `github_id` (duplicate re-apply updates/returns
  the existing record cleanly without creating duplicate slots).
- SQLite-backed sliding-window rate limiting per `github_id` and per source IP, verified
  TestFlight email enforcement, and device/OS version recording.
- Voluntary GitHub Star flag (`starred_repo`) NEVER blocks self-hosted usage or
  early-access eligibility.
- Never publishes a public TestFlight URL. If Apple Developer Program / App Store
  Connect CLI credentials are inactive, batch invite orchestration fails closed with
  `WAIT_APPLE_DEVELOPER_PROGRAM` (zero fake invites, zero fake readiness banners).
- GitHub OAuth flow without configured credentials fails closed with `WAIT_OAUTH_CONFIG`.
"""
from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import threading
from typing import Any
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

try:
    from . import apple_asc_config
except ImportError:  # Older install payloads omit the ASC helper.
    apple_asc_config = None

try:
    from adapters.github_invite.contracts import (
        ORG_NAME as GITHUB_ORG_NAME,
        RESERVED_GITHUB_PATHS,
        _USERNAME_RE,
        extract_github_username,
    )
except ImportError:  # pragma: no cover
    GITHUB_ORG_NAME = "Mimi-personal-agent"
    RESERVED_GITHUB_PATHS = {
        "about", "features", "pricing", "join", "security", "customer-stories",
        "enterprise", "team", "readme", "topics", "collections", "trending",
        "events", "explore", "settings", "orgs", "organizations", "login",
        "signup", "search", "pulls", "issues", "notifications", "marketplace",
        "codespaces", "sponsors", "contact", "site", "dashboard", "stars",
    }
    _USERNAME_RE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9]|-(?=[a-zA-Z0-9])){0,38}")

    def extract_github_username(text: str) -> str | None:
        return None


SCHEMA_VERSION = "mimi-early-access/1"
ACCOUNT_AGE_AUTO_APPROVE_DAYS = 90
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 3600
DEFAULT_MAX_APPLICATIONS_PER_GITHUB_ID = 5
DEFAULT_MAX_APPLICATIONS_PER_IP = 10

STATUS_AUTO_APPROVED_PENDING_APPLE = "WAITLIST_APPROVED_PENDING_APPLE"
STATUS_MANUAL_REVIEW_QUEUE = "MANUAL_REVIEW_QUEUE"
STATUS_INVITED = "INVITED"
STATUS_REJECTED = "REJECTED"

WAIT_APPLE_DEVELOPER_PROGRAM = "WAIT_APPLE_DEVELOPER_PROGRAM"
WAIT_OAUTH_CONFIG = "WAIT_OAUTH_CONFIG"
OAUTH_CALLBACK_PATH = "/api/features/early_access/oauth/callback"
OAUTH_STATE_TTL = 600
OAUTH_SESSION_TTL = 1800
_OAUTH_NONCE_RE = re.compile(r"[A-Za-z0-9_-]{43}")

ALLOWED_PLATFORMS: tuple[str, ...] = ("ios", "ipados", "macos", "self_hosted")
VALID_STATUSES: frozenset[str] = frozenset(
    {
        STATUS_AUTO_APPROVED_PENDING_APPLE,
        STATUS_MANUAL_REVIEW_QUEUE,
        STATUS_INVITED,
        STATUS_REJECTED,
    }
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_GITHUB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class EarlyAccessError(RuntimeError):
    """Base error with machine-readable code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status_code = status_code
        self.details = dict(details or {})
        super().__init__(f"{code}: {message}" if message else code)


class InvalidConfigError(EarlyAccessError):
    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, status_code=400, details=details)


class InvalidApplicationError(EarlyAccessError):
    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, status_code=400, details=details)


class EmailVerificationRequiredError(EarlyAccessError):
    def __init__(self, message: str = "Verified TestFlight email is required") -> None:
        super().__init__("EMAIL_VERIFICATION_REQUIRED", message, status_code=400)


class RateLimitExceededError(EarlyAccessError):
    def __init__(self, code: str, message: str, *, retry_after_seconds: int = 60) -> None:
        super().__init__(
            code,
            message,
            status_code=429,
            details={"retry_after_seconds": max(1, int(retry_after_seconds))},
        )


class ApplicationNotFoundError(EarlyAccessError):
    def __init__(self, message: str = "Early-access application not found") -> None:
        super().__init__("APPLICATION_NOT_FOUND", message, status_code=404)


class InvalidReviewActionError(EarlyAccessError):
    def __init__(self, message: str = "Review decision must be 'approve' or 'reject'") -> None:
        super().__init__("INVALID_REVIEW_ACTION", message, status_code=400)


class AppleDeveloperBlockedError(EarlyAccessError):
    def __init__(
        self,
        message: str = "Apple Developer Program / App Store Connect CLI credentials are not active",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            WAIT_APPLE_DEVELOPER_PROGRAM,
            message,
            status_code=409,
            details={"blocked": True, "blocked_reason": WAIT_APPLE_DEVELOPER_PROGRAM, **(details or {})},
        )


class OAuthConfigBlockedError(EarlyAccessError):
    def __init__(
        self,
        message: str = "GitHub OAuth client credentials are not configured",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            WAIT_OAUTH_CONFIG,
            message,
            status_code=503,
            details={"blocked": True, "blocked_reason": WAIT_OAUTH_CONFIG, **(details or {})},
        )


def resolve_site_base_url(explicit: str | None = None) -> str:
    """Resolve configurable site base URL (`MIMI_SITE_BASE_URL` / `MIMI_PUBLIC_BASE_URL`).

    Defaults to `""` (relative URLs) when unconfigured so no production domain is
    ever hardcoded.
    """
    if explicit is not None:
        raw = str(explicit).strip()
    else:
        raw = (
            os.environ.get("MIMI_SITE_BASE_URL")
            or os.environ.get("MIMI_PUBLIC_BASE_URL")
            or ""
        ).strip()
    if not raw:
        return ""
    if any(ch.isspace() for ch in raw):
        raise InvalidConfigError("INVALID_SITE_BASE_URL", "Site base URL must not contain whitespace")
    clean = raw.rstrip("/")
    parsed = urlsplit(clean)
    if parsed.scheme.lower() not in ("http", "https"):
        raise InvalidConfigError("INVALID_SITE_BASE_URL", "Site base URL must use http or https")
    if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise InvalidConfigError("INVALID_SITE_BASE_URL", "Site base URL must be a clean origin/base URL")
    return clean


def _parse_utc_timestamp(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise InvalidApplicationError("INVALID_GITHUB_PROFILE", "github_created_at is required")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise InvalidApplicationError(
                "INVALID_GITHUB_PROFILE",
                f"github_created_at must be valid ISO-8601 UTC timestamp: {exc}",
            ) from None
    else:
        raise InvalidApplicationError("INVALID_GITHUB_PROFILE", "github_created_at must be ISO-8601 string or datetime")

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def _normalize_github_id(raw: Any) -> str:
    if isinstance(raw, bool) or raw is None:
        raise InvalidApplicationError("INVALID_GITHUB_ID", "github_id is required")
    if isinstance(raw, int):
        if raw <= 0:
            raise InvalidApplicationError("INVALID_GITHUB_ID", "github_id must be positive")
        return str(raw)
    if isinstance(raw, str):
        clean = raw.strip()
        if not clean or not _GITHUB_ID_RE.fullmatch(clean):
            raise InvalidApplicationError("INVALID_GITHUB_ID", "github_id must be a valid non-empty identifier")
        if clean.isdigit() and int(clean) <= 0:
            raise InvalidApplicationError("INVALID_GITHUB_ID", "github_id must be positive")
        return clean
    raise InvalidApplicationError("INVALID_GITHUB_ID", "github_id must be a string or positive integer")


def _normalize_github_login(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidApplicationError("INVALID_GITHUB_LOGIN", "github_login is required")
    candidate = raw.strip().lstrip("@")
    if "/" in candidate or "github.com" in candidate.lower():
        extracted = extract_github_username(candidate)
        if not extracted:
            raise InvalidApplicationError("INVALID_GITHUB_LOGIN", "Invalid GitHub profile URL or login")
        candidate = extracted
    if not _USERNAME_RE.fullmatch(candidate) or candidate.lower() in RESERVED_GITHUB_PATHS:
        raise InvalidApplicationError("INVALID_GITHUB_LOGIN", "Invalid GitHub username")
    return candidate


def _normalize_email(raw: Any) -> str:
    if not isinstance(raw, str):
        raise InvalidApplicationError("INVALID_TESTFLIGHT_EMAIL", "testflight_email is required")
    clean = raw.strip().lower()
    if len(clean) > 254 or not _EMAIL_RE.fullmatch(clean):
        raise InvalidApplicationError("INVALID_TESTFLIGHT_EMAIL", "testflight_email must be a valid email address")
    return clean


def _normalize_short_field(raw: Any, *, field_name: str, max_len: int = 120) -> str:
    if not isinstance(raw, str):
        raise InvalidApplicationError("INVALID_DEVICE_INFO", f"{field_name} is required")
    clean = " ".join(raw.strip().split())
    if not clean:
        raise InvalidApplicationError("INVALID_DEVICE_INFO", f"{field_name} must not be empty")
    if len(clean) > max_len:
        raise InvalidApplicationError("INVALID_DEVICE_INFO", f"{field_name} exceeds {max_len} characters")
    return clean


def _normalize_platform(raw: Any) -> str:
    if raw is None or raw == "":
        return "ios"
    if not isinstance(raw, str):
        raise InvalidApplicationError("INVALID_PLATFORM", "platform must be a string")
    clean = raw.strip().lower()
    if clean not in ALLOWED_PLATFORMS:
        raise InvalidApplicationError(
            "INVALID_PLATFORM",
            f"platform must be one of: {', '.join(ALLOWED_PLATFORMS)}",
        )
    return clean


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class _AscTestFlightInviter:
    app_id: str
    group_id: str
    env: dict[str, str] = field(repr=False)

    def _client(self) -> apple_asc_config.AscCliClient | None:
        if apple_asc_config is None or not (self.app_id and self.group_id):
            return None
        try:
            return apple_asc_config.AscCliClient(self.env, timeout=60)
        except apple_asc_config.AscConfigurationError:
            return None

    def __call__(self, applicant: dict[str, Any]) -> Mapping[str, Any]:
        client = self._client()
        if client is None:
            return {"status": "REJECTED", "reason": WAIT_APPLE_DEVELOPER_PROGRAM}
        email = _normalize_email(applicant["testflight_email"])
        try:
            # Keep the explicit invitation and its receipt contract. The shared
            # client's testflight_invite method implements tester/group addition.
            receipt = client._run(
                "testflight", "testers", "invite",
                apple_asc_config._option("app", self.app_id),
                apple_asc_config._option("email", email),
                apple_asc_config._option("group", self.group_id),
            )
        except apple_asc_config.AscConfigurationError:
            return {"status": "REJECTED", "reason": WAIT_APPLE_DEVELOPER_PROGRAM}
        except apple_asc_config.AscCliError as exc:
            if isinstance(exc.__context__, OSError):
                return {"status": "REJECTED", "reason": "ASC_UNAVAILABLE"}
            if isinstance(exc.__context__, subprocess.TimeoutExpired):
                return {"status": "UNKNOWN", "reason": "ASC_INVITE_TIMEOUT"}
            if str(exc).endswith(("returned invalid JSON.", "returned an invalid receipt.")):
                return {"status": "UNKNOWN", "reason": "ASC_INVITE_RECEIPT_MISSING"}
            return {"status": "UNKNOWN", "reason": "ASC_INVITE_FAILED"}
        if (receipt.get("appId") != self.app_id or receipt.get("email") != email
                or not isinstance(receipt.get("invitationId"), str) or not receipt["invitationId"]):
            return {"status": "UNKNOWN", "reason": "ASC_INVITE_RECEIPT_MISSING"}
        return {"status": "INVITED", "invitation_id": receipt["invitationId"]}


@dataclass(frozen=True)
class AppleDeveloperConfig:
    """App Store Connect / TestFlight invitation configuration.

    Fails closed (`WAIT_APPLE_DEVELOPER_PROGRAM`) unless program membership and
    App Store Connect API credentials + key/inviter are active.
    """

    program_active: bool = False
    key_id: str = field(default="", repr=False)
    issuer_id: str = field(default="", repr=False)
    private_key_path: str = field(default="", repr=False)
    testflight_group_id: str = ""
    team_id: str = ""
    asc_cli_inviter: Callable[[dict[str, Any]], Mapping[str, Any]] | None = None
    _asc_credentials_ready: bool = False

    @classmethod
    def from_env(cls) -> "AppleDeveloperConfig":
        active = _env_truthy("MIMI_APPLE_DEVELOPER_PROGRAM_ACTIVE") or _env_truthy(
            "APPLE_DEVELOPER_PROGRAM_ACTIVE"
        )
        config = os.environ
        app_id = (config.get("ASC_APP_ID") or config.get("APPLE_CONNECT_APP_ID") or "").strip()
        group_id = (config.get("ASC_TESTFLIGHT_GROUP_ID") or config.get("APPLE_TESTFLIGHT_GROUP_ID") or "").strip()
        runtime_env = {"HOME", "PATH", "TMPDIR", "XDG_CONFIG_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR",
                       "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
        auth_names = apple_asc_config._AUTH_OVERRIDES if apple_asc_config is not None else ()
        env = {
            key: value for key, value in config.items()
            if key.startswith("ASC_") or key in runtime_env or key in auth_names
        }
        env.update(ASC_STRICT_AUTH="1", ASC_NO_TELEMETRY="1")
        inviter = _AscTestFlightInviter(app_id, group_id, env)
        client = inviter._client() if active else None
        credentials = client._credentials if client is not None else None
        return cls(
            program_active=active,
            key_id=credentials.key_id if credentials is not None else "",
            issuer_id=credentials.issuer_id if credentials is not None else "",
            private_key_path=credentials.private_key_path if credentials is not None else "",
            testflight_group_id=group_id,
            team_id=(config.get("APPLE_TEAM_ID") or "").strip(),
            asc_cli_inviter=inviter,
            _asc_credentials_ready=credentials is not None,
        )

    def is_ready(self, *, recheck_credentials: bool = False) -> tuple[bool, str | None]:
        if not (self.program_active and self.testflight_group_id and self.asc_cli_inviter):
            return False, WAIT_APPLE_DEVELOPER_PROGRAM
        if isinstance(self.asc_cli_inviter, _AscTestFlightInviter):
            ready = self.asc_cli_inviter._client() is not None if recheck_credentials else self._asc_credentials_ready
        else:
            ready = bool(self.key_id and self.issuer_id and self.team_id)
        return (True, None) if ready else (False, WAIT_APPLE_DEVELOPER_PROGRAM)


@dataclass(frozen=True)
class GitHubOAuthConfig:
    """GitHub OAuth application config. Never exposes secrets."""

    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    authorize_url: str = "https://github.com/login/oauth/authorize"
    token_url: str = "https://github.com/login/oauth/access_token"
    api_base_url: str = "https://api.github.com"
    scope: str = "read:user user:email"

    @classmethod
    def from_env(cls) -> "GitHubOAuthConfig":
        return cls(
            client_id=(os.environ.get("MIMI_GITHUB_CLIENT_ID") or os.environ.get("GITHUB_CLIENT_ID") or "").strip(),
            client_secret=(
                os.environ.get("MIMI_GITHUB_CLIENT_SECRET") or os.environ.get("GITHUB_CLIENT_SECRET") or ""
            ).strip(),
        )

    def is_configured(self) -> tuple[bool, str | None]:
        if self.client_id and self.client_secret:
            return True, None
        return False, WAIT_OAUTH_CONFIG

    def build_authorize_url(
        self, *, state: str, code_challenge: str, redirect_uri: str | None = None,
    ) -> str:
        ok, _ = self.is_configured()
        if not ok:
            raise OAuthConfigBlockedError()
        if not isinstance(state, str) or len(state.strip()) < 16:
            raise InvalidApplicationError("INVALID_OAUTH_STATE", "OAuth state must be at least 16 characters")
        params = {
            "client_id": self.client_id,
            "scope": self.scope,
            "state": state.strip(),
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if redirect_uri:
            params["redirect_uri"] = redirect_uri.strip()
        return f"{self.authorize_url}?{urlencode(params)}"


class _NoOAuthRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch_oauth_json(request: Request) -> Any:
    # Never forward a client secret or bearer credential to a redirect.
    with build_opener(_NoOAuthRedirects()).open(request, timeout=10) as response:
        raw = response.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError("GitHub response exceeded size limit")
    return json.loads(raw)


def _nonce_digest(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("ascii")).hexdigest()


def build_self_hosted_docs_model(*, site_base_url: str = "") -> dict[str, Any]:
    """Return structured self-hosted setup/docs/status model (zero Star/waitlist gates)."""
    return {
        "available": True,
        "requires_waitlist": False,
        "requires_github_star": False,
        "requires_central_account": False,
        "site_base_url": site_base_url,
        "docs_route": "/docs",
        "commands": [
            {
                "id": "clone_and_setup",
                "title": "Prepare Local Setup From the Example Config",
                "command": 'python3 -m deploy.mimi_cli install --root "$HOME/.mimi-self-hosted" --config "$PWD/deploy/mimi.example.json"',
            },
            {
                "id": "run_ui26_host",
                "title": "Run Local UI26 Host",
                "command": "python3 frontend/server/app.py --port 18260",
            },
            {
                "id": "doctor_check",
                "title": "Inspect Local Backend State",
                "command": 'python3 -m deploy.mimi_cli backend nodes --state-root "$HOME/.mimi-self-hosted"',
            },
        ],
        "supports_byok": True,
        "supports_custom_provider": True,
        "supports_tuf_ota_mirrors": True,
    }


class EarlyAccessService:
    """Persistent waitlist, anti-abuse verification, admin review & Apple fail-closed service."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        site_base_url: str | None = None,
        apple_config: AppleDeveloperConfig | None = None,
        oauth_config: GitHubOAuthConfig | None = None,
        oauth_fetcher: Callable[[Request], Any] | None = None,
        rate_limit_window_seconds: int = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
        max_per_github_id: int = DEFAULT_MAX_APPLICATIONS_PER_GITHUB_ID,
        max_per_ip: int = DEFAULT_MAX_APPLICATIONS_PER_IP,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            pass
        self.site_base_url = resolve_site_base_url(site_base_url)
        self.apple_config = apple_config if apple_config is not None else AppleDeveloperConfig.from_env()
        self.oauth_config = oauth_config if oauth_config is not None else GitHubOAuthConfig.from_env()
        self._oauth_fetcher = oauth_fetcher if oauth_fetcher is not None else _fetch_oauth_json
        self.rate_limit_window_seconds = max(1, int(rate_limit_window_seconds))
        self.max_per_github_id = max(1, int(max_per_github_id))
        self.max_per_ip = max(1, int(max_per_ip))
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS early_access_applications (
                        application_id TEXT PRIMARY KEY,
                        github_id TEXT NOT NULL UNIQUE,
                        github_login TEXT NOT NULL,
                        github_created_at TEXT NOT NULL,
                        account_age_days INTEGER NOT NULL,
                        testflight_email TEXT NOT NULL,
                        email_verified INTEGER NOT NULL,
                        device_model TEXT NOT NULL,
                        os_version TEXT NOT NULL,
                        platform TEXT NOT NULL,
                        starred_repo INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        review_decision TEXT,
                        reviewed_by TEXT,
                        review_note TEXT,
                        reviewed_at TEXT,
                        invited_at TEXT,
                        invite_batch_id TEXT,
                        source_ip TEXT NOT NULL,
                        submission_count INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS early_access_rate_limits (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        dimension TEXT NOT NULL,
                        key TEXT NOT NULL,
                        ts REAL NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_ea_rate_lookup
                        ON early_access_rate_limits (dimension, key, ts);

                    CREATE INDEX IF NOT EXISTS idx_ea_status_created
                        ON early_access_applications (status, created_at);

                    CREATE TABLE IF NOT EXISTS early_access_audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts TEXT NOT NULL,
                        action TEXT NOT NULL,
                        actor TEXT,
                        github_id TEXT,
                        status TEXT,
                        detail_json TEXT
                    );

                    CREATE TABLE IF NOT EXISTS early_access_oauth_states (
                        state_hash TEXT PRIMARY KEY,
                        browser_hash TEXT NOT NULL,
                        code_verifier TEXT NOT NULL,
                        redirect_uri TEXT,
                        expires_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_ea_oauth_state_expiry
                        ON early_access_oauth_states (expires_at);

                    CREATE TABLE IF NOT EXISTS early_access_oauth_sessions (
                        session_hash TEXT PRIMARY KEY,
                        github_id TEXT NOT NULL,
                        github_login TEXT NOT NULL,
                        github_created_at TEXT NOT NULL,
                        verified_emails TEXT NOT NULL,
                        expires_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_ea_oauth_session_expiry
                        ON early_access_oauth_sessions (expires_at);

                    CREATE TABLE IF NOT EXISTS early_access_invite_attempts (
                        application_id TEXT PRIMARY KEY REFERENCES early_access_applications,
                        batch_id TEXT NOT NULL,
                        started_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute("BEGIN IMMEDIATE")
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(early_access_applications)")}
                if "identity_verified" not in columns:
                    conn.execute(
                        "ALTER TABLE early_access_applications ADD COLUMN identity_verified INTEGER NOT NULL DEFAULT 0"
                    )
                conn.execute("COMMIT")
            finally:
                conn.close()
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "application_id": row["application_id"],
            "github_id": row["github_id"],
            "github_login": row["github_login"],
            "github_created_at": row["github_created_at"],
            "account_age_days": int(row["account_age_days"]),
            "testflight_email": row["testflight_email"],
            "email_verified": bool(row["email_verified"]),
            "identity_verified": bool(row["identity_verified"]),
            "device_model": row["device_model"],
            "os_version": row["os_version"],
            "platform": row["platform"],
            "starred_repo": bool(row["starred_repo"]),
            "status": row["status"],
            "review_decision": row["review_decision"],
            "reviewed_by": row["reviewed_by"],
            "review_note": row["review_note"],
            "reviewed_at": row["reviewed_at"],
            "invited_at": row["invited_at"],
            "invite_batch_id": row["invite_batch_id"],
            "source_ip": row["source_ip"],
            "submission_count": int(row["submission_count"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _audit(
        self,
        conn: sqlite3.Connection,
        *,
        action: str,
        actor: str | None,
        github_id: str | None,
        status: str | None,
        detail: Mapping[str, Any] | None = None,
        now_iso: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO early_access_audit_log (ts, action, actor, github_id, status, detail_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                now_iso,
                action,
                actor,
                github_id,
                status,
                json.dumps(dict(detail or {}), ensure_ascii=False, sort_keys=True),
            ),
        )

    def _check_and_record_rate_limit(
        self,
        conn: sqlite3.Connection,
        *,
        github_id: str,
        source_ip: str,
        now_epoch: float,
    ) -> None:
        cutoff = now_epoch - self.rate_limit_window_seconds
        conn.execute("DELETE FROM early_access_rate_limits WHERE ts < ?", (cutoff,))

        ip_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt, MIN(ts) AS oldest
            FROM early_access_rate_limits
            WHERE dimension = 'ip' AND key = ? AND ts >= ?
            """,
            (source_ip, cutoff),
        ).fetchone()
        if int(ip_row["cnt"]) >= self.max_per_ip:
            oldest = float(ip_row["oldest"] or now_epoch)
            retry_after = max(1, int(self.rate_limit_window_seconds - (now_epoch - oldest)))
            raise RateLimitExceededError(
                "RATE_LIMIT_SOURCE_IP",
                f"Too many applications from source IP {source_ip}",
                retry_after_seconds=retry_after,
            )

        gh_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt, MIN(ts) AS oldest
            FROM early_access_rate_limits
            WHERE dimension = 'github_id' AND key = ? AND ts >= ?
            """,
            (github_id, cutoff),
        ).fetchone()
        if int(gh_row["cnt"]) >= self.max_per_github_id:
            oldest = float(gh_row["oldest"] or now_epoch)
            retry_after = max(1, int(self.rate_limit_window_seconds - (now_epoch - oldest)))
            raise RateLimitExceededError(
                "RATE_LIMIT_GITHUB_ID",
                f"Too many applications for github_id {github_id}",
                retry_after_seconds=retry_after,
            )

        conn.execute(
            "INSERT INTO early_access_rate_limits (dimension, key, ts) VALUES ('ip', ?, ?)",
            (source_ip, now_epoch),
        )
        conn.execute(
            "INSERT INTO early_access_rate_limits (dimension, key, ts) VALUES ('github_id', ?, ?)",
            (github_id, now_epoch),
        )

    def get_public_config(self) -> dict[str, Any]:
        apple_ready, apple_reason = self.apple_config.is_ready()
        oauth_ready, oauth_reason = self.oauth_config.is_configured()
        return {
            "schema": SCHEMA_VERSION,
            "site_base_url": self.site_base_url,
            "public_base_url": self.site_base_url,
            "github_org": GITHUB_ORG_NAME,
            "account_age_auto_approve_days": ACCOUNT_AGE_AUTO_APPROVE_DAYS,
            "star_required": False,
            "star_is_voluntary": True,
            "public_testflight_url": None,
            "apple_developer_program_active": apple_ready,
            "blocked_reason": apple_reason,
            "github_oauth_configured": oauth_ready,
            "github_oauth_blocked_reason": oauth_reason,
            "allowed_platforms": list(ALLOWED_PLATFORMS),
            "rate_limits": {
                "window_seconds": self.rate_limit_window_seconds,
                "max_per_github_id": self.max_per_github_id,
                "max_per_ip": self.max_per_ip,
            },
            "self_hosted": build_self_hosted_docs_model(site_base_url=self.site_base_url),
        }

    def begin_github_oauth(self, *, redirect_uri: str | None = None) -> tuple[dict[str, Any], str]:
        """Create a browser-bound, single-use GitHub authorization request."""
        if not self.oauth_config.is_configured()[0]:
            raise OAuthConfigBlockedError()
        callback = self.site_base_url + OAUTH_CALLBACK_PATH if self.site_base_url else None
        if redirect_uri is not None and redirect_uri != callback:
            raise InvalidApplicationError("INVALID_OAUTH_REDIRECT", "OAuth callback URL must match server configuration")
        state = secrets.token_urlsafe(32)
        browser_nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
        url = self.oauth_config.build_authorize_url(
            state=state, code_challenge=challenge, redirect_uri=callback,
        )
        now = self._now_fn().timestamp()
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM early_access_oauth_states WHERE expires_at <= ?", (now,))
            conn.execute("DELETE FROM early_access_oauth_sessions WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT INTO early_access_oauth_states VALUES (?, ?, ?, ?, ?)",
                (_nonce_digest(state), _nonce_digest(browser_nonce), verifier, callback, now + OAUTH_STATE_TTL),
            )
        return {"authorize_url": url, "state": state, "scope": self.oauth_config.scope}, browser_nonce

    def _github_identity(self, *, code: str, pending: sqlite3.Row) -> tuple[str, str, str, set[str]]:
        cfg = self.oauth_config
        form = {"client_id": cfg.client_id, "client_secret": cfg.client_secret,
                "code": code, "code_verifier": pending["code_verifier"]}
        if pending["redirect_uri"]:
            form["redirect_uri"] = pending["redirect_uri"]
        try:
            token = self._oauth_fetcher(Request(
                cfg.token_url, data=urlencode(form).encode("ascii"),
                headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            ))
            access_token = token.get("access_token") if isinstance(token, Mapping) else None
            if not isinstance(access_token, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", access_token):
                raise EarlyAccessError("OAUTH_EXCHANGE_FAILED", "GitHub refused the authorization code", status_code=502)
            headers = {"Accept": "application/vnd.github+json", "Authorization": "Bearer " + access_token}
            api_base = cfg.api_base_url.rstrip("/")
            profile = self._oauth_fetcher(Request(api_base + "/user", headers=headers))
            if not isinstance(profile, Mapping) or type(profile.get("id")) is not int:
                raise ValueError("GitHub profile is missing its numeric ID")
            github_id = _normalize_github_id(profile["id"])
            login = _normalize_github_login(profile.get("login"))
            created_at = _parse_utc_timestamp(profile.get("created_at")).isoformat()
            verified_emails = set()
            for page in range(1, 11):
                emails = self._oauth_fetcher(Request(
                    f"{api_base}/user/emails?per_page=100&page={page}", headers=headers,
                ))
                if not isinstance(emails, list):
                    raise ValueError("GitHub email response is invalid")
                for email in emails:
                    if isinstance(email, Mapping) and email.get("verified") is True:
                        verified_emails.add(_normalize_email(email.get("email")))
                if len(emails) < 100:
                    return github_id, login, created_at, verified_emails
        except (OSError, HTTPException, ValueError, InvalidApplicationError):
            raise EarlyAccessError("OAUTH_PROVIDER_ERROR", "GitHub identity verification failed", status_code=502) from None
        raise EarlyAccessError("OAUTH_PROVIDER_ERROR", "GitHub email page limit exceeded", status_code=502)

    def _sign_oauth_session(self, nonce: str) -> str:
        message = f"mimi-early-access-session/1:{self.oauth_config.client_id}:{nonce}"
        return hmac.new(self.oauth_config.client_secret.encode(), message.encode(), hashlib.sha256).hexdigest()

    def finish_github_oauth(self, *, state: Any, code: Any, browser_nonce: Any, denied: bool = False) -> str:
        if not self.oauth_config.is_configured()[0]:
            raise OAuthConfigBlockedError()
        if not all(isinstance(value, str) and _OAUTH_NONCE_RE.fullmatch(value) for value in (state, browser_nonce)):
            raise InvalidApplicationError("INVALID_OAUTH_STATE", "OAuth state is missing or invalid")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = conn.execute(
                """DELETE FROM early_access_oauth_states
                   WHERE state_hash = ? AND browser_hash = ? AND expires_at > ?
                   RETURNING code_verifier, redirect_uri""",
                (_nonce_digest(state), _nonce_digest(browser_nonce), self._now_fn().timestamp()),
            ).fetchone()
        if pending is None:
            raise InvalidApplicationError("INVALID_OAUTH_STATE", "OAuth state is invalid, expired, or already used")
        if denied or not isinstance(code, str) or not code.strip() or len(code) > 1024:
            raise InvalidApplicationError("OAUTH_CODE_REQUIRED", "GitHub authorization did not return a code")
        github_id, login, created_at, verified_emails = self._github_identity(code=code, pending=pending)
        nonce = secrets.token_urlsafe(32)
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO early_access_oauth_sessions VALUES (?, ?, ?, ?, ?, ?)",
                (_nonce_digest(nonce), github_id, login, created_at, json.dumps(sorted(verified_emails)),
                 self._now_fn().timestamp() + OAUTH_SESSION_TTL),
            )
        return nonce + "." + self._sign_oauth_session(nonce)

    def _oauth_identity(self, token: str) -> sqlite3.Row:
        nonce, _, signature = (token or "").partition(".")
        if (self.oauth_config.is_configured()[0] and _OAUTH_NONCE_RE.fullmatch(nonce)
                and re.fullmatch(r"[0-9a-f]{64}", signature)
                and hmac.compare_digest(signature, self._sign_oauth_session(nonce))):
            with closing(self._connect()) as conn:
                identity = conn.execute(
                    "SELECT * FROM early_access_oauth_sessions WHERE session_hash = ? AND expires_at > ?",
                    (_nonce_digest(nonce), self._now_fn().timestamp()),
                ).fetchone()
            if identity is not None:
                return identity
        raise EarlyAccessError("OAUTH_SESSION_REQUIRED", "A valid GitHub OAuth session is required", status_code=401)

    def apply_with_oauth(self, *, token: str, testflight_email: Any, **application: Any) -> dict[str, Any]:
        identity = self._oauth_identity(token)
        result = self.apply(
            github_id=identity["github_id"], github_login=identity["github_login"],
            github_created_at=identity["github_created_at"], testflight_email=testflight_email,
            email_verified=_normalize_email(testflight_email) in json.loads(identity["verified_emails"]),
            **application,
        )
        result["application"] = self._applicant_record(result["application"])
        return result

    @staticmethod
    def _applicant_record(application: dict[str, Any]) -> dict[str, Any]:
        internal_fields = {"source_ip", "reviewed_by", "review_note", "invite_batch_id", "identity_verified"}
        return {key: value for key, value in application.items() if key not in internal_fields}

    def get_applicant_status(
        self, *, token: str, github_id: str | None = None, application_id: str | None = None,
    ) -> dict[str, Any]:
        identity = self._oauth_identity(token)
        result = self.get_status()
        application = None
        if github_id is None or github_id == identity["github_id"]:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    """SELECT * FROM early_access_applications
                       WHERE github_id = ? AND identity_verified = 1 AND (? IS NULL OR application_id = ?)""",
                    (identity["github_id"], application_id, application_id),
                ).fetchone()
            if row is not None:
                application = self._applicant_record(self._row_to_dict(row))
        return {**result, "application": application, "found": application is not None}

    def apply(
        self,
        *,
        github_id: Any,
        github_login: Any,
        github_created_at: str | datetime,
        testflight_email: Any,
        email_verified: bool,
        device_model: Any,
        os_version: Any,
        platform: Any = "ios",
        starred_repo: bool = False,
        source_ip: str = "127.0.0.1",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Submit or update an application with identity from a trusted server caller.

        Anti-abuse & fairness invariants:
        - `starred_repo` is strictly voluntary and never gates eligibility or queue status.
        - `github_created_at` determines account age against `now` (`>= 90` days ->
          `WAITLIST_APPROVED_PENDING_APPLE`, `< 90` days -> `MANUAL_REVIEW_QUEUE`).
        - One canonical application per `github_id` (re-apply updates existing record).
        - Rate limits enforced per `source_ip` and per `github_id`.
        """
        current_dt = (now or self._now_fn()).astimezone(timezone.utc)
        now_iso = current_dt.isoformat()
        now_epoch = current_dt.timestamp()

        clean_github_id = _normalize_github_id(github_id)
        clean_login = _normalize_github_login(github_login)
        created_dt = _parse_utc_timestamp(github_created_at)
        if created_dt > current_dt:
            raise InvalidApplicationError(
                "INVALID_GITHUB_PROFILE",
                "github_created_at cannot be in the future",
            )
        account_age_days = max(0, int((current_dt - created_dt).total_seconds() // 86400))

        clean_email = _normalize_email(testflight_email)
        if email_verified is not True:
            raise EmailVerificationRequiredError()

        clean_device = _normalize_short_field(device_model, field_name="device_model", max_len=120)
        clean_os = _normalize_short_field(os_version, field_name="os_version", max_len=64)
        clean_platform = _normalize_platform(platform)
        clean_starred = bool(starred_repo)
        clean_ip = str(source_ip or "127.0.0.1").strip()[:64] or "127.0.0.1"

        computed_status = (
            STATUS_AUTO_APPROVED_PENDING_APPLE
            if account_age_days >= ACCOUNT_AGE_AUTO_APPROVE_DAYS
            else STATUS_MANUAL_REVIEW_QUEUE
        )

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._check_and_record_rate_limit(
                    conn,
                    github_id=clean_github_id,
                    source_ip=clean_ip,
                    now_epoch=now_epoch,
                )

                existing = conn.execute(
                    "SELECT * FROM early_access_applications WHERE github_id = ?",
                    (clean_github_id,),
                ).fetchone()

                if existing is not None:
                    self._require_no_invite_attempt(conn, existing["application_id"])
                    existing_status = existing["status"]
                    legacy_reverification = not existing["identity_verified"] and existing_status != STATUS_INVITED
                    if existing_status == STATUS_INVITED:
                        next_status = STATUS_INVITED
                    elif legacy_reverification:
                        # Earlier review routes accepted unverified authority. Keep
                        # their audit history, but base eligibility on fresh facts.
                        next_status = computed_status
                        conn.execute(
                            """UPDATE early_access_applications
                               SET review_decision = NULL, reviewed_by = NULL, review_note = NULL, reviewed_at = NULL
                               WHERE application_id = ?""",
                            (existing["application_id"],),
                        )
                    elif existing["review_decision"] == "approve":
                        next_status = STATUS_AUTO_APPROVED_PENDING_APPLE
                    elif existing["review_decision"] == "reject":
                        next_status = STATUS_REJECTED
                    else:
                        next_status = computed_status

                    conn.execute(
                        """
                        UPDATE early_access_applications
                        SET github_login = ?,
                            github_created_at = ?,
                            account_age_days = ?,
                            testflight_email = ?,
                            email_verified = ?,
                            identity_verified = 1,
                            device_model = ?,
                            os_version = ?,
                            platform = ?,
                            starred_repo = ?,
                            status = ?,
                            source_ip = ?,
                            submission_count = submission_count + 1,
                            updated_at = ?
                        WHERE github_id = ?
                        """,
                        (
                            clean_login,
                            created_dt.isoformat(),
                            account_age_days,
                            clean_email,
                            1,
                            clean_device,
                            clean_os,
                            clean_platform,
                            1 if clean_starred else 0,
                            next_status,
                            clean_ip,
                            now_iso,
                            clean_github_id,
                        ),
                    )
                    updated_row = conn.execute(
                        "SELECT * FROM early_access_applications WHERE github_id = ?",
                        (clean_github_id,),
                    ).fetchone()
                    self._audit(
                        conn,
                        action="updated",
                        actor=clean_login,
                        github_id=clean_github_id,
                        status=next_status,
                        detail={"submission_count": int(updated_row["submission_count"]), "starred_repo": clean_starred},
                        now_iso=now_iso,
                    )
                    conn.execute("COMMIT")
                    app_dict = self._row_to_dict(updated_row)
                    action = "updated"
                    duplicate = True
                else:
                    app_id = "ea_" + secrets.token_hex(12)
                    conn.execute(
                        """
                        INSERT INTO early_access_applications (
                            application_id, github_id, github_login, github_created_at,
                            account_age_days, testflight_email, email_verified,
                            device_model, os_version, platform, starred_repo, status,
                            source_ip, submission_count, created_at, updated_at, identity_verified
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 1)
                        """,
                        (
                            app_id,
                            clean_github_id,
                            clean_login,
                            created_dt.isoformat(),
                            account_age_days,
                            clean_email,
                            1,
                            clean_device,
                            clean_os,
                            clean_platform,
                            1 if clean_starred else 0,
                            computed_status,
                            clean_ip,
                            now_iso,
                            now_iso,
                        ),
                    )
                    inserted_row = conn.execute(
                        "SELECT * FROM early_access_applications WHERE application_id = ?",
                        (app_id,),
                    ).fetchone()
                    self._audit(
                        conn,
                        action="applied",
                        actor=clean_login,
                        github_id=clean_github_id,
                        status=computed_status,
                        detail={"account_age_days": account_age_days, "starred_repo": clean_starred},
                        now_iso=now_iso,
                    )
                    conn.execute("COMMIT")
                    app_dict = self._row_to_dict(inserted_row)
                    action = "created"
                    duplicate = False
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

        apple_ready, apple_reason = self.apple_config.is_ready()
        return {
            "action": action,
            "duplicate_reapply": duplicate,
            "application": app_dict,
            "apple_developer_program_active": apple_ready,
            "blocked_reason": apple_reason,
            "public_testflight_url": None,
            "metrics": self.get_metrics(),
        }

    def get_metrics(self) -> dict[str, Any]:
        apple_ready, apple_reason = self.apple_config.is_ready()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS auto_approved_queued,
                        SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS manual_review,
                        SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS invited,
                        SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS rejected,
                        SUM(CASE WHEN starred_repo = 1 THEN 1 ELSE 0 END) AS starred_count
                    FROM early_access_applications
                    """,
                    (
                        STATUS_AUTO_APPROVED_PENDING_APPLE,
                        STATUS_MANUAL_REVIEW_QUEUE,
                        STATUS_INVITED,
                        STATUS_REJECTED,
                    ),
                ).fetchone()
            finally:
                conn.close()

        return {
            "total": int(rows["total"] or 0),
            "auto_approved_queued": int(rows["auto_approved_queued"] or 0),
            "manual_review": int(rows["manual_review"] or 0),
            "invited": int(rows["invited"] or 0),
            "rejected": int(rows["rejected"] or 0),
            "starred_count": int(rows["starred_count"] or 0),
            "apple_developer_program_active": apple_ready,
            "blocked_reason": apple_reason,
            "public_testflight_url": None,
        }

    def get_application(
        self,
        *,
        github_id: str | None = None,
        application_id: str | None = None,
    ) -> dict[str, Any]:
        if not github_id and not application_id:
            raise InvalidApplicationError("INVALID_QUERY", "github_id or application_id is required")
        with self._lock:
            conn = self._connect()
            try:
                if application_id:
                    row = conn.execute(
                        "SELECT * FROM early_access_applications WHERE application_id = ?",
                        (str(application_id).strip(),),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM early_access_applications WHERE github_id = ?",
                        (_normalize_github_id(github_id),),
                    ).fetchone()
            finally:
                conn.close()
        if row is None:
            raise ApplicationNotFoundError()
        return self._row_to_dict(row)

    def list_applications(
        self,
        *,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clean_limit = max(1, min(500, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                if status:
                    clean_status = str(status).strip()
                    if clean_status not in VALID_STATUSES:
                        raise InvalidApplicationError("INVALID_STATUS", f"Unknown status filter: {clean_status}")
                    rows = conn.execute(
                        """
                        SELECT * FROM early_access_applications
                        WHERE status = ?
                        ORDER BY created_at ASC
                        LIMIT ?
                        """,
                        (clean_status, clean_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM early_access_applications
                        ORDER BY created_at DESC
                        LIMIT ?
                        """,
                        (clean_limit,),
                    ).fetchall()
            finally:
                conn.close()
        return [self._row_to_dict(r) for r in rows]

    def get_status(
        self,
        *,
        github_id: str | None = None,
        application_id: str | None = None,
        include_applications: bool = False,
        status_filter: str | None = None,
    ) -> dict[str, Any]:
        config = self.get_public_config()
        metrics = self.get_metrics()
        result: dict[str, Any] = {
            **config,
            "metrics": metrics,
        }
        if github_id or application_id:
            try:
                result["application"] = self.get_application(
                    github_id=github_id,
                    application_id=application_id,
                )
                result["found"] = True
            except ApplicationNotFoundError:
                result["application"] = None
                result["found"] = False
        if include_applications:
            result["applications"] = self.list_applications(status=status_filter)
        return result

    def review_application(
        self,
        *,
        github_id: str | None = None,
        application_id: str | None = None,
        decision: str,
        reviewer: str = "admin",
        note: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not github_id and not application_id:
            raise InvalidApplicationError("INVALID_QUERY", "github_id or application_id is required")
        clean_decision = str(decision or "").strip().lower()
        if clean_decision not in ("approve", "reject"):
            raise InvalidReviewActionError()
        clean_reviewer = str(reviewer or "admin").strip()[:64] or "admin"
        clean_note = str(note or "").strip()[:300]
        now_iso = (now or self._now_fn()).astimezone(timezone.utc).isoformat()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if application_id:
                    row = conn.execute(
                        "SELECT * FROM early_access_applications WHERE application_id = ?",
                        (str(application_id).strip(),),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM early_access_applications WHERE github_id = ?",
                        (_normalize_github_id(github_id),),
                    ).fetchone()
                if row is None:
                    raise ApplicationNotFoundError()
                self._require_no_invite_attempt(conn, row["application_id"])
                if row["status"] == STATUS_INVITED:
                    raise InvalidReviewActionError("Cannot alter review decision for an already invited application")

                next_status = (
                    STATUS_AUTO_APPROVED_PENDING_APPLE
                    if clean_decision == "approve"
                    else STATUS_REJECTED
                )
                conn.execute(
                    """
                    UPDATE early_access_applications
                    SET status = ?,
                        review_decision = ?,
                        reviewed_by = ?,
                        review_note = ?,
                        reviewed_at = ?,
                        updated_at = ?
                    WHERE application_id = ?
                    """,
                    (
                        next_status,
                        clean_decision,
                        clean_reviewer,
                        clean_note,
                        now_iso,
                        now_iso,
                        row["application_id"],
                    ),
                )
                updated = conn.execute(
                    "SELECT * FROM early_access_applications WHERE application_id = ?",
                    (row["application_id"],),
                ).fetchone()
                self._audit(
                    conn,
                    action="reviewed",
                    actor=clean_reviewer,
                    github_id=row["github_id"],
                    status=next_status,
                    detail={"decision": clean_decision, "note": clean_note},
                    now_iso=now_iso,
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()
        return self._row_to_dict(updated)

    @staticmethod
    def _require_no_invite_attempt(conn: sqlite3.Connection, application_id: str) -> None:
        if conn.execute(
            "SELECT 1 FROM early_access_invite_attempts WHERE application_id = ?", (application_id,),
        ).fetchone():
            raise EarlyAccessError(
                "INVITE_RECONCILIATION_REQUIRED",
                "A TestFlight invitation is in progress or awaiting reconciliation",
                status_code=409,
            )

    def invite_batch(
        self,
        *,
        limit: int = 50,
        actor: str = "admin",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Issue TestFlight invitations for approved queued users.

        Fails closed with `WAIT_APPLE_DEVELOPER_PROGRAM` if Apple Developer Program
        / App Store Connect CLI credentials are not active.
        """
        clean_limit = max(1, min(500, int(limit)))
        clean_actor = str(actor or "admin").strip()[:64] or "admin"
        now_iso = (now or self._now_fn()).astimezone(timezone.utc).isoformat()

        apple_ready, apple_reason = self.apple_config.is_ready(recheck_credentials=True)
        if not apple_ready:
            metrics = self.get_metrics()
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    self._audit(
                        conn,
                        action="invite_batch_blocked",
                        actor=clean_actor,
                        github_id=None,
                        status=apple_reason,
                        detail={"queued_eligible": metrics["auto_approved_queued"], "invited": 0},
                        now_iso=now_iso,
                    )
                    conn.execute("COMMIT")
                finally:
                    conn.close()
            raise AppleDeveloperBlockedError(
                "Apple Developer Program / App Store Connect CLI credentials are not active; zero TestFlight invites issued",
                details={
                    "invited": 0,
                    "queued_eligible": metrics["auto_approved_queued"],
                    "public_testflight_url": None,
                },
            )

        inviter = self.apple_config.asc_cli_inviter
        if inviter is None:
            raise AppleDeveloperBlockedError(
                "App Store Connect CLI inviter is not configured",
                details={"invited": 0, "public_testflight_url": None},
            )

        batch_id = "tfb_" + secrets.token_hex(8)
        invited_records: list[dict[str, Any]] = []
        failed_records: list[dict[str, Any]] = []

        with closing(self._connect()) as conn:
            candidates = conn.execute(
                """SELECT application_id FROM early_access_applications AS app
                   WHERE status = ? AND identity_verified = 1 AND NOT EXISTS (
                       SELECT 1 FROM early_access_invite_attempts WHERE application_id = app.application_id
                   )
                   ORDER BY created_at ASC LIMIT ?""",
                (STATUS_AUTO_APPROVED_PENDING_APPLE, clean_limit),
            ).fetchall()

        for candidate in candidates:
            application_id = candidate["application_id"]
            with closing(self._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM early_access_applications WHERE application_id = ? AND status = ? AND identity_verified = 1",
                    (application_id, STATUS_AUTO_APPROVED_PENDING_APPLE),
                ).fetchone()
                if row is None or not conn.execute(
                    "INSERT OR IGNORE INTO early_access_invite_attempts VALUES (?, ?, ?)",
                    (application_id, batch_id, now_iso),
                ).rowcount:
                    continue
            # A crash or ambiguous CLI outcome leaves the claim for reconciliation.
            try:
                outcome = inviter(
                    {
                        "application_id": application_id,
                        "github_id": row["github_id"],
                        "github_login": row["github_login"],
                        "testflight_email": row["testflight_email"],
                        "testflight_group_id": self.apple_config.testflight_group_id,
                        "team_id": self.apple_config.team_id,
                    }
                )
            except Exception:
                outcome = {"status": "UNKNOWN", "reason": "INVITER_ERROR"}
            if not isinstance(outcome, Mapping):
                outcome = {"status": "UNKNOWN", "reason": "INVALID_INVITER_RESPONSE"}
            if outcome.get("status") != "INVITED":
                failed_status = "REJECTED" if outcome.get("status") == "REJECTED" else "UNKNOWN"
                reason = str(outcome.get("reason") or "INVITE_FAILED")
                with closing(self._connect()) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if failed_status == "REJECTED":
                        conn.execute(
                            "DELETE FROM early_access_invite_attempts WHERE application_id = ? AND batch_id = ?",
                            (application_id, batch_id),
                        )
                    self._audit(
                        conn, action="invite_batch_failed", actor=clean_actor, github_id=row["github_id"],
                        status=failed_status, detail={"batch_id": batch_id, "reason": reason}, now_iso=now_iso,
                    )
                failed_records.append(
                    {"application_id": application_id, "github_id": row["github_id"],
                     "status": failed_status, "reason": reason}
                )
                continue

            with closing(self._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                updated = conn.execute(
                    """UPDATE early_access_applications SET status = ?, invited_at = ?, invite_batch_id = ?, updated_at = ?
                       WHERE application_id = ? RETURNING *""",
                    (STATUS_INVITED, now_iso, batch_id, now_iso, application_id),
                ).fetchone()
                conn.execute(
                    "DELETE FROM early_access_invite_attempts WHERE application_id = ? AND batch_id = ?",
                    (application_id, batch_id),
                )
                self._audit(
                    conn, action="invite_batch_sent", actor=clean_actor, github_id=row["github_id"],
                    status=STATUS_INVITED, detail={"batch_id": batch_id, "invitation_id": outcome.get("invitation_id")},
                    now_iso=now_iso,
                )
                invited_records.append(self._row_to_dict(updated))

        return {
            "batch_id": batch_id,
            "invited": len(invited_records),
            "failed": len(failed_records),
            "invited_records": invited_records,
            "failed_records": failed_records,
            "public_testflight_url": None,
            "metrics": self.get_metrics(),
        }


__all__ = [
    "ACCOUNT_AGE_AUTO_APPROVE_DAYS",
    "ALLOWED_PLATFORMS",
    "AppleDeveloperBlockedError",
    "AppleDeveloperConfig",
    "ApplicationNotFoundError",
    "DEFAULT_MAX_APPLICATIONS_PER_GITHUB_ID",
    "DEFAULT_MAX_APPLICATIONS_PER_IP",
    "DEFAULT_RATE_LIMIT_WINDOW_SECONDS",
    "EarlyAccessError",
    "EarlyAccessService",
    "EmailVerificationRequiredError",
    "GITHUB_ORG_NAME",
    "GitHubOAuthConfig",
    "InvalidApplicationError",
    "InvalidConfigError",
    "InvalidReviewActionError",
    "OAuthConfigBlockedError",
    "RateLimitExceededError",
    "SCHEMA_VERSION",
    "STATUS_AUTO_APPROVED_PENDING_APPLE",
    "STATUS_INVITED",
    "STATUS_MANUAL_REVIEW_QUEUE",
    "STATUS_REJECTED",
    "VALID_STATUSES",
    "WAIT_APPLE_DEVELOPER_PROGRAM",
    "WAIT_OAUTH_CONFIG",
    "build_self_hosted_docs_model",
    "resolve_site_base_url",
]
