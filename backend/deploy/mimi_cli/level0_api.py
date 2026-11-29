"""NS03 Level-0 API: programmatic task/session creation, commercial token auth, SSE resume, cancellation propagation & metering."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any, Callable, Iterator
import uuid

from .hosted_metering import (
    AccountBillingLedger,
    ClientMetricRejectedError,
    DEFAULT_TARIFF_VERSION,
)
from .native_service_registry import (
    GrantManager,
    NativeServiceRegistry,
    ServiceRegistryError,
)


class Level0APIError(RuntimeError):
    """Base error for Level-0 programmatic API."""
    status_code: int = 400
    code: str = "LEVEL0_API_ERROR"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class AuthenticationError(Level0APIError):
    status_code = 401
    code = "UNAUTHORIZED_ACCOUNT_TOKEN"


class ClientAssertionRejectedError(Level0APIError):
    status_code = 403
    code = "CLIENT_ASSERTION_REJECTED"


class SessionNotFoundError(Level0APIError):
    status_code = 404
    code = "SESSION_NOT_FOUND"


class TaskNotFoundError(Level0APIError):
    status_code = 404
    code = "TASK_NOT_FOUND"


class SessionAccessDeniedError(Level0APIError):
    status_code = 403
    code = "SESSION_ACCESS_DENIED"


class IdempotencyConflictError(Level0APIError):
    status_code = 409
    code = "IDEMPOTENCY_KEY_CONFLICT"


class ServiceScopeDeniedError(Level0APIError):
    status_code = 403
    code = "SERVICE_NOT_IN_SESSION_SCOPE"


class BudgetExceededError(Level0APIError):
    status_code = 402
    code = "SESSION_BUDGET_EXCEEDED"


_SENSITIVE_KEY_TOKENS = (
    "secret", "token", "password", "passwd", "api_key", "apikey",
    "credential", "authorization", "cookie", "private_key", "pan", "cvv", "pin",
)
_SAFE_COUNT_KEYS = frozenset({
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "reasoning_tokens",
    "token_verified",
})

CLIENT_MODES = ("byok", "self_hosted", "hosted_api", "hosted", "official_t0")
_COMMERCIAL_BILLING_MODES = frozenset({"hosted", "official_t0", "hosted_api"})
_TERMINAL_TASK_STATUSES = frozenset({"completed", "failed", "cancelled"})


@dataclass(frozen=True)
class VerifiedAccountContext:
    """Server-authoritative identity & billing projection verified from account token."""

    token_id: str
    account_id: str
    principal: str
    billing_mode: str
    route: str
    tariff_version: str
    issued_at: str
    expires_at: str


class AccountTokenVerifier:
    """HMAC-SHA256 server-side account token issuer & verifier (fail-closed)."""

    def __init__(
        self,
        signing_key: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ):
        if not isinstance(signing_key, str) or not signing_key.strip():
            raise ValueError("token_signing_key_must_be_nonempty")
        self._signing_key = signing_key.encode("utf-8")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._revoked_tokens: set[str] = set()
        self._lock = threading.Lock()

    def _b64url_encode(self, data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    def _b64url_decode(self, text: str) -> bytes:
        pad = "=" * (-len(text) % 4)
        return base64.urlsafe_b64decode((text + pad).encode("ascii"))

    def issue_token(
        self,
        *,
        account_id: str,
        principal: str,
        billing_mode: str = "hosted",
        route: str = "official_t0",
        tariff_version: str = DEFAULT_TARIFF_VERSION,
        ttl_seconds: int = 3600,
    ) -> str:
        if not isinstance(account_id, str) or not account_id.strip():
            raise ValueError("account_id_required")
        if not isinstance(principal, str) or not principal.strip():
            raise ValueError("principal_required")
        if billing_mode not in CLIENT_MODES:
            raise ValueError(f"unsupported_billing_mode:{billing_mode}")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds_must_be_positive")

        now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        exp = now + timedelta(seconds=ttl_seconds)
        payload = {
            "tid": f"tok-{uuid.uuid4().hex[:12]}",
            "account_id": account_id.strip(),
            "principal": principal.strip(),
            "billing_mode": billing_mode,
            "route": route,
            "tariff_version": tariff_version,
            "iat": now.isoformat(),
            "exp": exp.isoformat(),
        }
        raw_payload = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        encoded = self._b64url_encode(raw_payload)
        sig = hmac.new(self._signing_key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        return f"v1.{encoded}.{sig}"

    def revoke_token(self, token: str) -> None:
        ctx = self.verify_token(token)
        with self._lock:
            self._revoked_tokens.add(ctx.token_id)

    def verify_token(self, token: str | None) -> VerifiedAccountContext:
        if not isinstance(token, str) or not token.strip():
            raise AuthenticationError("missing_account_token")
        parts = token.strip().split(".")
        if len(parts) != 3 or parts[0] != "v1":
            raise AuthenticationError("malformed_account_token")
        _ver, encoded, sig = parts
        expected_sig = hmac.new(self._signing_key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_sig, sig.lower()):
            raise AuthenticationError("invalid_account_token_signature")
        try:
            payload = json.loads(self._b64url_decode(encoded).decode("utf-8"))
        except Exception as exc:
            raise AuthenticationError("corrupted_account_token_payload") from exc

        token_id = payload.get("tid")
        account_id = payload.get("account_id")
        principal = payload.get("principal")
        billing_mode = payload.get("billing_mode")
        route = payload.get("route")
        tariff_version = payload.get("tariff_version")
        iat = payload.get("iat")
        exp = payload.get("exp")
        if not all(isinstance(x, str) and x for x in (token_id, account_id, principal, billing_mode, route, tariff_version, iat, exp)):
            raise AuthenticationError("incomplete_account_token_claims")
        if billing_mode not in CLIENT_MODES:
            raise AuthenticationError(f"unsupported_token_billing_mode:{billing_mode}")

        with self._lock:
            if token_id in self._revoked_tokens:
                raise AuthenticationError("revoked_account_token")

        now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if exp_dt <= now:
            raise AuthenticationError("expired_account_token")

        return VerifiedAccountContext(
            token_id=token_id,
            account_id=account_id,
            principal=principal,
            billing_mode=billing_mode,
            route=route,
            tariff_version=tariff_version,
            issued_at=iat,
            expires_at=exp,
        )


def _redact_payload(value: Any, *, depth: int = 0) -> Any:
    """Strip secrets/credentials before emitting SSE frames or storing receipts."""
    if depth > 6:
        return "[...]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return [_redact_payload(v, depth=depth + 1) for v in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            low = key_str.lower()
            if (
                not low.endswith("_ref")
                and not low.endswith("_ref_id")
                and low not in _SAFE_COUNT_KEYS
                and not (low.endswith("_tokens") and isinstance(v, (int, float)) and not isinstance(v, bool))
                and any(tok in low for tok in _SENSITIVE_KEY_TOKENS)
            ):
                out[key_str] = "[REDACTED]"
            else:
                out[key_str] = _redact_payload(v, depth=depth + 1)
        return out
    return str(value)


def _canonical_request_hash(service_id: str, action: str, params: dict | None, discover_only: bool) -> str:
    body = {
        "service_id": service_id,
        "action": action,
        "params": params or {},
        "discover_only": bool(discover_only),
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def format_sse_frame(event: dict[str, Any]) -> str:
    """Format a Level-0 event dictionary as a wire-valid SSE frame."""
    event_id = str(event["event_id"])
    event_type = str(event["event_type"])
    safe_payload = _redact_payload(event)
    data_json = json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: {event_type}\ndata: {data_json}\n\n"


@dataclass
class Level0Session:
    session_id: str
    principal: str
    profile: str = "default"
    client_mode: str = "byok"  # 'byok' | 'self_hosted' | 'hosted_api' | 'hosted' | 'official_t0'
    budget_usd: float | None = None
    spent_usd: float = 0.0
    allowed_services: frozenset[str] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    status: str = "active"
    next_seq: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    account_id: str | None = None
    route: str = "local"
    tariff_version: str | None = None
    token_verified: bool = False


@dataclass
class Level0Task:
    task_id: str
    session_id: str
    principal: str
    service_id: str
    action: str
    discover_only: bool
    grant_id: str | None
    idempotency_key: str | None
    request_hash: str
    status: str  # 'created' | 'running' | 'cancelling' | 'completed' | 'wait_auth' | 'unverified' | 'unknown' | 'failed' | 'cancelled'
    result: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    error: str | None = None
    created_at: str = ""
    updated_at: str = ""
    reservation_id: str | None = None


class Level0APIService:
    """Programmatic Level-0 API controller reusing NativeServiceRegistry, GrantManager & AccountBillingLedger."""

    def __init__(
        self,
        registry: NativeServiceRegistry | None = None,
        *,
        grant_manager: GrantManager | None = None,
        metering_service: Any | None = None,
        billing_ledger: AccountBillingLedger | None = None,
        token_verifier: AccountTokenVerifier | None = None,
        require_verified_token: bool = False,
        clock: Callable[[], datetime] | None = None,
        state_db_path: str | Path | None = None,
    ):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.grant_manager = grant_manager or (registry.grants if registry is not None else GrantManager(clock=self._clock))
        self.registry = registry or NativeServiceRegistry(grant_manager=self.grant_manager, clock=self._clock)
        self.metering_service = metering_service
        self.billing_ledger = billing_ledger
        self.token_verifier = token_verifier
        self.require_verified_token = require_verified_token
        self._lock = threading.RLock()
        self._sessions: dict[str, Level0Session] = {}
        self._tasks: dict[str, Level0Task] = {}
        self._idempotency: dict[tuple[str, str, str], str] = {}
        self._usage_by_task: dict[str, dict[str, Any]] = {}
        self._usage_by_idem: dict[str, dict[str, Any]] = {}
        self._cancel_handles: dict[str, tuple[threading.Event, Callable[[str], Any] | None]] = {}
        self.state_db_path: Path | None = None
        self._db: sqlite3.Connection | None = None
        if state_db_path is not None:
            self._init_db(state_db_path)

    def _init_db(self, state_db_path: str | Path) -> None:
        path = Path(state_db_path).expanduser()
        if path.is_symlink():
            raise Level0APIError("state_db_symlink_forbidden", code="UNSAFE_STATE_DB")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            str(path),
            os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            st = os.fstat(fd)
            if st.st_uid != os.getuid():
                raise Level0APIError("state_db_owner_mismatch", code="UNSAFE_STATE_DB")
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        self.state_db_path = path
        self._db = sqlite3.connect(str(path), check_same_thread=False, timeout=10.0)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        with self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS l0_sessions ("
                "session_id TEXT PRIMARY KEY, principal TEXT NOT NULL, profile TEXT NOT NULL, "
                "client_mode TEXT NOT NULL, budget_usd REAL, spent_usd REAL NOT NULL, "
                "allowed_services_json TEXT, metadata_json TEXT NOT NULL, "
                "created_at TEXT NOT NULL, status TEXT NOT NULL, next_seq INTEGER NOT NULL, "
                "account_id TEXT, route TEXT NOT NULL DEFAULT 'local', tariff_version TEXT, token_verified INTEGER NOT NULL DEFAULT 0)"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS l0_tasks ("
                "task_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, principal TEXT NOT NULL, "
                "service_id TEXT NOT NULL, action TEXT NOT NULL, discover_only INTEGER NOT NULL, "
                "grant_id TEXT, idempotency_key TEXT, request_hash TEXT NOT NULL, status TEXT NOT NULL, "
                "result_json TEXT, receipt_json TEXT, error TEXT, "
                "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, reservation_id TEXT)"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS l0_idempotency ("
                "principal TEXT NOT NULL, session_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, "
                "task_id TEXT NOT NULL, PRIMARY KEY (principal, session_id, idempotency_key))"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS l0_events ("
                "session_id TEXT NOT NULL, seq INTEGER NOT NULL, event_id TEXT UNIQUE NOT NULL, "
                "event_type TEXT NOT NULL, timestamp TEXT NOT NULL, payload_json TEXT NOT NULL, "
                "PRIMARY KEY (session_id, seq))"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS l0_usage ("
                "dedup_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, session_id TEXT NOT NULL, "
                "principal TEXT NOT NULL, record_json TEXT NOT NULL)"
            )
            self._ensure_migration_columns_locked()
        self._load_state_locked()

    def _ensure_migration_columns_locked(self) -> None:
        if self._db is None:
            return
        sess_cols = {r[1] for r in self._db.execute("PRAGMA table_info(l0_sessions)").fetchall()}
        for col, ddl in (
            ("account_id", "TEXT"),
            ("route", "TEXT NOT NULL DEFAULT 'local'"),
            ("tariff_version", "TEXT"),
            ("token_verified", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in sess_cols:
                self._db.execute(f"ALTER TABLE l0_sessions ADD COLUMN {col} {ddl}")
        task_cols = {r[1] for r in self._db.execute("PRAGMA table_info(l0_tasks)").fetchall()}
        if "reservation_id" not in task_cols:
            self._db.execute("ALTER TABLE l0_tasks ADD COLUMN reservation_id TEXT")

    def _load_state_locked(self) -> None:
        if self._db is None:
            return
        for row in self._db.execute(
            "SELECT session_id, principal, profile, client_mode, budget_usd, spent_usd, "
            "allowed_services_json, metadata_json, created_at, status, next_seq, "
            "account_id, route, tariff_version, token_verified FROM l0_sessions"
        ).fetchall():
            allowed = frozenset(json.loads(row[6])) if row[6] is not None else None
            sess = Level0Session(
                session_id=row[0],
                principal=row[1],
                profile=row[2],
                client_mode=row[3],
                budget_usd=row[4],
                spent_usd=float(row[5]),
                allowed_services=allowed,
                metadata=json.loads(row[7]),
                created_at=row[8],
                status=row[9],
                next_seq=int(row[10]),
                events=[],
                account_id=row[11],
                route=row[12] or "local",
                tariff_version=row[13],
                token_verified=bool(row[14]),
            )
            self._sessions[sess.session_id] = sess

        for row in self._db.execute(
            "SELECT session_id, seq, event_id, event_type, timestamp, payload_json "
            "FROM l0_events ORDER BY session_id ASC, seq ASC"
        ).fetchall():
            sess = self._sessions.get(row[0])
            if sess is not None:
                sess.events.append({
                    "seq": int(row[1]),
                    "event_id": row[2],
                    "event_type": row[3],
                    "session_id": row[0],
                    "timestamp": row[4],
                    "payload": json.loads(row[5]),
                })

        for row in self._db.execute(
            "SELECT task_id, session_id, principal, service_id, action, discover_only, grant_id, "
            "idempotency_key, request_hash, status, result_json, receipt_json, error, "
            "created_at, updated_at, reservation_id FROM l0_tasks"
        ).fetchall():
            task = Level0Task(
                task_id=row[0],
                session_id=row[1],
                principal=row[2],
                service_id=row[3],
                action=row[4],
                discover_only=bool(row[5]),
                grant_id=row[6],
                idempotency_key=row[7],
                request_hash=row[8],
                status=row[9],
                result=json.loads(row[10]) if row[10] is not None else None,
                receipt=json.loads(row[11]) if row[11] is not None else None,
                error=row[12],
                created_at=row[13],
                updated_at=row[14],
                reservation_id=row[15],
            )
            self._tasks[task.task_id] = task

        for principal, sid, idem_key, tid in self._db.execute(
            "SELECT principal, session_id, idempotency_key, task_id FROM l0_idempotency"
        ).fetchall():
            self._idempotency[(principal, sid, idem_key)] = tid

        for dedup_key, task_id, _sid, _principal, rec_json in self._db.execute(
            "SELECT dedup_key, task_id, session_id, principal, record_json FROM l0_usage"
        ).fetchall():
            rec = json.loads(rec_json)
            self._usage_by_task[task_id] = rec
            self._usage_by_idem[dedup_key] = rec

    def _persist_session_locked(self, session: Level0Session) -> None:
        if self._db is None:
            return
        allowed_json = json.dumps(sorted(session.allowed_services)) if session.allowed_services is not None else None
        self._db.execute(
            "INSERT INTO l0_sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(session_id) DO UPDATE SET "
            "budget_usd=excluded.budget_usd, spent_usd=excluded.spent_usd, "
            "status=excluded.status, next_seq=excluded.next_seq, metadata_json=excluded.metadata_json",
            (
                session.session_id,
                session.principal,
                session.profile,
                session.client_mode,
                session.budget_usd,
                float(session.spent_usd),
                allowed_json,
                json.dumps(session.metadata, sort_keys=True, ensure_ascii=False),
                session.created_at,
                session.status,
                int(session.next_seq),
                session.account_id,
                session.route,
                session.tariff_version,
                1 if session.token_verified else 0,
            ),
        )

    def _persist_task_locked(self, task: Level0Task) -> None:
        if self._db is None:
            return
        safe_result = _redact_payload(task.result) if task.result is not None else None
        safe_receipt = _redact_payload(task.receipt) if task.receipt is not None else None
        self._db.execute(
            "INSERT INTO l0_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET "
            "status=excluded.status, result_json=excluded.result_json, "
            "receipt_json=excluded.receipt_json, error=excluded.error, "
            "updated_at=excluded.updated_at, reservation_id=excluded.reservation_id",
            (
                task.task_id,
                task.session_id,
                task.principal,
                task.service_id,
                task.action,
                1 if task.discover_only else 0,
                task.grant_id,
                task.idempotency_key,
                task.request_hash,
                task.status,
                json.dumps(safe_result, sort_keys=True, ensure_ascii=False) if safe_result is not None else None,
                json.dumps(safe_receipt, sort_keys=True, ensure_ascii=False) if safe_receipt is not None else None,
                task.error,
                task.created_at,
                task.updated_at,
                task.reservation_id,
            ),
        )
        if task.idempotency_key is not None:
            self._db.execute(
                "INSERT OR IGNORE INTO l0_idempotency VALUES (?,?,?,?)",
                (task.principal, task.session_id, task.idempotency_key, task.task_id),
            )

    def _persist_event_locked(self, event: dict[str, Any]) -> None:
        if self._db is None:
            return
        self._db.execute(
            "INSERT OR IGNORE INTO l0_events VALUES (?,?,?,?,?,?)",
            (
                event["session_id"],
                int(event["seq"]),
                event["event_id"],
                event["event_type"],
                event["timestamp"],
                json.dumps(_redact_payload(event["payload"]), sort_keys=True, ensure_ascii=False),
            ),
        )

    def _persist_usage_locked(self, dedup_key: str, record: dict[str, Any]) -> None:
        if self._db is None:
            return
        self._db.execute(
            "INSERT OR IGNORE INTO l0_usage VALUES (?,?,?,?,?)",
            (
                dedup_key,
                record["task_id"],
                record["session_id"],
                record["principal"],
                json.dumps(_redact_payload(record), sort_keys=True, ensure_ascii=False),
            ),
        )

    def _commit_locked(self) -> None:
        if self._db is not None:
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _now_iso(self) -> str:
        return self._clock().isoformat()

    def _emit(self, session: Level0Session, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        session.next_seq += 1
        event = {
            "seq": session.next_seq,
            "event_id": f"{session.session_id}:{session.next_seq}",
            "event_type": event_type,
            "session_id": session.session_id,
            "timestamp": self._now_iso(),
            "payload": _redact_payload(data),
        }
        session.events.append(event)
        self._persist_event_locked(event)
        self._persist_session_locked(session)
        return event

    def _resolve_auth(
        self,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        require_for_session: Level0Session | None = None,
    ) -> tuple[str, VerifiedAccountContext | None]:
        needs_token = (
            account_token is not None
            or self.require_verified_token
            or (require_for_session is not None and require_for_session.token_verified)
        )
        if not needs_token:
            if not isinstance(principal, str) or not principal.strip():
                raise Level0APIError("principal_required", code="INVALID_PRINCIPAL")
            return principal.strip(), None

        if self.token_verifier is None:
            raise AuthenticationError("account_token_verifier_not_configured")
        ctx = self.token_verifier.verify_token(account_token)
        if principal is not None and principal.strip() != ctx.principal:
            raise ClientAssertionRejectedError(
                "client_asserted_principal_mismatch_with_verified_token"
            )
        return ctx.principal, ctx

    def _require_session(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
    ) -> Level0Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFoundError(f"unknown_session:{session_id}")
        resolved_principal, ctx = self._resolve_auth(
            principal=principal,
            account_token=account_token,
            require_for_session=session,
        )
        if session.principal != resolved_principal:
            raise SessionAccessDeniedError("cross_user_session_access_denied")
        if ctx is not None and session.account_id is not None and session.account_id != ctx.account_id:
            raise SessionAccessDeniedError("cross_account_session_access_denied")
        return session

    def create_session(
        self,
        principal: str | None = None,
        *,
        account_token: str | None = None,
        profile: str = "default",
        client_mode: str | None = None,
        billing_mode: str | None = None,
        budget_usd: float | None = None,
        allowed_services: list[str] | tuple[str, ...] | set[str] | None = None,
        metadata: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        resolved_principal, ctx = self._resolve_auth(principal=principal, account_token=account_token)
        if ctx is not None:
            # Server-authoritative billing_mode/route/tariff from verified token!
            if client_mode is not None and client_mode != ctx.billing_mode:
                raise ClientAssertionRejectedError("client_billing_mode_override_forbidden")
            if billing_mode is not None and billing_mode != ctx.billing_mode:
                raise ClientAssertionRejectedError("client_billing_mode_override_forbidden")
            if account_id is not None and account_id != ctx.account_id:
                raise ClientAssertionRejectedError("client_account_id_override_forbidden")
            resolved_mode = ctx.billing_mode
            resolved_account_id: str | None = ctx.account_id
            resolved_route = ctx.route
            resolved_tariff = ctx.tariff_version
            token_verified = True
        else:
            resolved_mode = billing_mode or client_mode or "byok"
            resolved_account_id = account_id
            resolved_route = "official_t0" if resolved_mode in _COMMERCIAL_BILLING_MODES else "local"
            resolved_tariff = DEFAULT_TARIFF_VERSION if resolved_mode in _COMMERCIAL_BILLING_MODES else None
            token_verified = False

        if resolved_mode not in CLIENT_MODES:
            raise Level0APIError(f"invalid_client_mode:{resolved_mode}", code="INVALID_CLIENT_MODE")
        if budget_usd is not None and (isinstance(budget_usd, bool) or not isinstance(budget_usd, (int, float)) or budget_usd < 0):
            raise Level0APIError("budget_usd_must_be_nonnegative", code="INVALID_BUDGET")

        allowed_set = frozenset(allowed_services) if allowed_services is not None else None
        sid = f"l0s-{uuid.uuid4().hex[:12]}"
        now = self._now_iso()
        with self._lock:
            session = Level0Session(
                session_id=sid,
                principal=resolved_principal,
                profile=profile,
                client_mode=resolved_mode,
                budget_usd=float(budget_usd) if budget_usd is not None else None,
                allowed_services=allowed_set,
                metadata=_redact_payload(dict(metadata or {})),
                created_at=now,
                account_id=resolved_account_id,
                route=resolved_route,
                tariff_version=resolved_tariff,
                token_verified=token_verified,
            )
            self._sessions[sid] = session
            self._persist_session_locked(session)
            self._emit(session, "session.created", {
                "principal": session.principal,
                "account_id": session.account_id,
                "profile": session.profile,
                "client_mode": session.client_mode,
                "route": session.route,
                "tariff_version": session.tariff_version,
                "token_verified": session.token_verified,
                "budget_usd": session.budget_usd,
                "self_hosted_purchase_required": False,
            })
            self._commit_locked()
            return self._session_view(session)

    def _session_view(self, session: Level0Session) -> dict[str, Any]:
        return {
            "session_id": session.session_id,
            "principal": session.principal,
            "account_id": session.account_id,
            "profile": session.profile,
            "client_mode": session.client_mode,
            "route": session.route,
            "tariff_version": session.tariff_version,
            "token_verified": session.token_verified,
            "budget_usd": session.budget_usd,
            "spent_usd": round(session.spent_usd, 8),
            "allowed_services": sorted(session.allowed_services) if session.allowed_services is not None else None,
            "status": session.status,
            "created_at": session.created_at,
            "last_seq": session.next_seq,
        }

    def _task_view(self, task: Level0Task, *, idempotent_replay: bool = False) -> dict[str, Any]:
        return {
            "task_id": task.task_id,
            "session_id": task.session_id,
            "principal": task.principal,
            "service_id": task.service_id,
            "action": task.action,
            "discover_only": task.discover_only,
            "grant_id": task.grant_id,
            "idempotency_key": task.idempotency_key,
            "reservation_id": task.reservation_id,
            "status": task.status,
            "result": task.result,
            "receipt": task.receipt,
            "error": task.error,
            "idempotent_replay": idempotent_replay,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
        }

    def register_task_cancel_handle(
        self,
        task_id: str,
        *,
        cancel_event: threading.Event | None = None,
        cancel_callback: Callable[[str], Any] | None = None,
    ) -> threading.Event:
        with self._lock:
            ev = cancel_event or threading.Event()
            self._cancel_handles[task_id] = (ev, cancel_callback)
            return ev

    def _reject_client_commercial_assertions(
        self,
        session: Level0Session,
        *,
        account_token: str | None,
        usage: dict[str, Any] | None,
        price: Any,
        cost_usd: Any,
        cost_cny: Any,
        billing_mode: str | None,
    ) -> None:
        if price is not None or cost_usd is not None or cost_cny is not None:
            raise ClientAssertionRejectedError("client_supplied_price_forbidden")
        if billing_mode is not None and (session.token_verified or account_token is not None):
            if billing_mode != session.client_mode:
                raise ClientAssertionRejectedError("client_supplied_billing_mode_forbidden")
        if usage is not None and (session.token_verified or account_token is not None or self.require_verified_token):
            raise ClientAssertionRejectedError("client_supplied_usage_forbidden_in_verified_commercial_mode")

    def _preflight_reserve_locked(
        self,
        session: Level0Session,
        task: Level0Task,
        *,
        reserve_cny: Decimal | int | str | None,
        max_input_tokens: int,
        max_output_tokens: int,
    ) -> dict[str, Any] | None:
        if self.billing_ledger is None:
            return None
        if session.client_mode not in _COMMERCIAL_BILLING_MODES:
            return None
        acct_id = session.account_id
        if not acct_id:
            raise AuthenticationError("account_id_required_for_hosted_commercial_mode")
        res = self.billing_ledger.reserve(
            acct_id,
            idempotency_key=f"l0_res:{task.task_id}",
            session_id=session.session_id,
            task_id=task.task_id,
            attempt_id=task.task_id,
            route=session.route or "official_t0",
            tariff_version=session.tariff_version or DEFAULT_TARIFF_VERSION,
            reserve_cny=reserve_cny,
            max_input_tokens=None if reserve_cny is not None else max_input_tokens,
            max_output_tokens=None if reserve_cny is not None else max_output_tokens,
            billing_mode=session.client_mode,
        )
        task.reservation_id = res.get("reservation_id")
        return res

    def _settle_or_release_task_locked(
        self,
        session: Level0Session,
        task: Level0Task,
        *,
        outcome: str,  # 'ok' | 'wait_auth' | 'unverified' | 'unknown' | 'failed' | 'cancelled'
        upstream_usage: dict[str, Any] | None = None,
        provider: str = "deepseek",
        requested_model: str = "deepseek-flash",
        response_model: str | None = None,
        provider_request_id: str | None = None,
    ) -> dict[str, Any] | None:
        if self.billing_ledger is None or not task.reservation_id or not session.account_id:
            return None
        if outcome in ("wait_auth", "failed", "unverified") or (outcome == "cancelled" and upstream_usage is None):
            return self.billing_ledger.release_reservation(
                task.reservation_id,
                account_id=session.account_id,
                idempotency_key=f"l0_rel:{task.task_id}:{outcome}",
                reason=f"task_{outcome}",
            )
        if outcome == "unknown":
            # Unknown external effect MUST stay pending_settlement (never 0)
            return self.billing_ledger.settle_reservation(
                task.reservation_id,
                account_id=session.account_id,
                idempotency_key=f"l0_unk:{task.task_id}",
                usage=None,
                provider=provider,
                requested_model=requested_model,
                response_model=response_model,
                provider_request_id=provider_request_id,
                attempt_id=task.task_id,
                subsystem="level0_api",
            )
        # outcome == 'ok' or cancelled with partial executed usage
        return self.billing_ledger.settle_reservation(
            task.reservation_id,
            account_id=session.account_id,
            idempotency_key=f"l0_stl:{task.task_id}",
            usage=upstream_usage,
            provider=provider,
            requested_model=requested_model,
            response_model=response_model,
            provider_request_id=provider_request_id,
            attempt_id=task.task_id,
            subsystem="level0_api",
        )

    def create_task(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        service_id: str,
        action: str = "discover",
        params: dict[str, Any] | None = None,
        grant_id: str | None = None,
        idempotency_key: str | None = None,
        discover_only: bool = False,
        adapter: Callable[..., dict[str, Any]] | None = None,
        usage: dict[str, Any] | None = None,
        price: Any = None,
        cost_usd: Any = None,
        cost_cny: Any = None,
        billing_mode: str | None = None,
        reserve_cny: Decimal | int | str | None = None,
        max_input_tokens: int = 1000,
        max_output_tokens: int = 1000,
        cancel_event: threading.Event | None = None,
        cancel_callback: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            self._reject_client_commercial_assertions(
                session,
                account_token=account_token,
                usage=usage,
                price=price,
                cost_usd=cost_usd,
                cost_cny=cost_cny,
                billing_mode=billing_mode,
            )
            eff_principal = session.principal
            req_hash = _canonical_request_hash(service_id, action, params, discover_only)

            if idempotency_key is not None:
                if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                    raise Level0APIError("idempotency_key_invalid", code="INVALID_IDEMPOTENCY_KEY")
                idem_key = idempotency_key.strip()
                existing_tid = self._idempotency.get((eff_principal, session_id, idem_key))
                if existing_tid is not None:
                    existing = self._tasks[existing_tid]
                    if existing.request_hash != req_hash:
                        raise IdempotencyConflictError(
                            f"idempotency_key_conflict:{idem_key}"
                        )
                    return self._task_view(existing, idempotent_replay=True)
            else:
                idem_key = None

            if session.allowed_services is not None and service_id not in session.allowed_services:
                raise ServiceScopeDeniedError(
                    f"service_not_allowed_in_session:{service_id}"
                )

            if session.budget_usd is not None and session.spent_usd >= session.budget_usd:
                raise BudgetExceededError("session_budget_exhausted")

            tid = f"l0t-{uuid.uuid4().hex[:12]}"
            now = self._now_iso()
            task = Level0Task(
                task_id=tid,
                session_id=session_id,
                principal=eff_principal,
                service_id=service_id,
                action=action,
                discover_only=discover_only,
                grant_id=grant_id,
                idempotency_key=idem_key,
                request_hash=req_hash,
                status="created",
                created_at=now,
                updated_at=now,
            )
            self._tasks[tid] = task
            if idem_key is not None:
                self._idempotency[(eff_principal, session_id, idem_key)] = tid
            if cancel_event is not None or cancel_callback is not None:
                self.register_task_cancel_handle(tid, cancel_event=cancel_event, cancel_callback=cancel_callback)

            if not discover_only:
                try:
                    self._preflight_reserve_locked(
                        session,
                        task,
                        reserve_cny=reserve_cny,
                        max_input_tokens=max_input_tokens,
                        max_output_tokens=max_output_tokens,
                    )
                except Exception:
                    # Clean up unstarted task on preflight refusal so failed preflight cannot be replayed as success
                    self._tasks.pop(tid, None)
                    if idem_key is not None:
                        self._idempotency.pop((eff_principal, session_id, idem_key), None)
                    self._cancel_handles.pop(tid, None)
                    raise

            self._persist_task_locked(task)
            self._emit(session, "task.created", {
                "task_id": tid,
                "service_id": service_id,
                "action": action,
                "discover_only": discover_only,
                "idempotency_key": idem_key,
                "reservation_id": task.reservation_id,
            })

            if discover_only:
                discovery = self.registry.discover_tools(service_id, principal=eff_principal)
                task.status = "completed"
                task.result = discovery
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "mode": "discover_only",
                    "service_id": service_id,
                    "grant_required": False,
                }
                task.updated_at = self._now_iso()
                self._emit(session, "task.routed", {"task_id": tid, "mode": "discover_only", "service_id": service_id})
                self._emit(session, "task.completed", {"task_id": tid, "status": "completed", "receipt": task.receipt})
            elif cancel_event is not None and cancel_event.is_set():
                settlement = self._settle_or_release_task_locked(session, task, outcome="cancelled")
                task.status = "cancelled"
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "effect_status": "cancelled_before_execution",
                    "billing": settlement,
                }
                task.updated_at = self._now_iso()
                self._emit(session, "task.cancelled", {"task_id": tid, "service_id": service_id})
            else:
                try:
                    exec_res = self.registry.execute_action(
                        service_id,
                        action,
                        params or {},
                        principal=eff_principal,
                        grant_id=grant_id,
                        adapter=adapter,
                    )
                except ServiceRegistryError as exc:
                    self._settle_or_release_task_locked(session, task, outcome="failed")
                    task.status = "failed"
                    task.error = str(exc)
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.failed", {
                        "task_id": tid,
                        "service_id": service_id,
                        "action": action,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    })
                    self._persist_task_locked(task)
                    self._commit_locked()
                    raise

                self._emit(session, "task.routed", {
                    "task_id": tid,
                    "service_id": service_id,
                    "action": action,
                    "provenance": exec_res.provenance,
                    "is_official": exec_res.is_official,
                })
                exec_status = str(exec_res.status or "").upper()
                upstream_usage = None
                provider_req_id = None
                resp_model = None
                if isinstance(exec_res.data, dict):
                    inner = exec_res.data.get("payload") if isinstance(exec_res.data.get("payload"), dict) else {}
                    upstream_usage = (
                        exec_res.data.get("usage")
                        or exec_res.data.get("upstream_usage")
                        or inner.get("usage")
                        or inner.get("upstream_usage")
                    )
                    provider_req_id = (
                        exec_res.data.get("provider_request_id")
                        or exec_res.data.get("request_id")
                        or inner.get("provider_request_id")
                        or inner.get("request_id")
                    )
                    resp_model = exec_res.data.get("model") or inner.get("model")

                if exec_status == "WAIT_AUTH" or (exec_status != "OK" and exec_res.auth_state == "WAIT_AUTH"):
                    settlement = self._settle_or_release_task_locked(session, task, outcome="wait_auth")
                    task.status = "wait_auth"
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": "WAIT_AUTH",
                        "manual_fallback_url": exec_res.manual_fallback_url,
                        "billing": settlement,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.auth_required", {
                        "task_id": tid,
                        "service_id": service_id,
                        "auth_state": exec_res.auth_state,
                        "manual_fallback_url": exec_res.manual_fallback_url,
                    })
                elif exec_status == "OK":
                    settlement = self._settle_or_release_task_locked(
                        session,
                        task,
                        outcome="ok",
                        upstream_usage=upstream_usage,
                        response_model=resp_model,
                        provider_request_id=provider_req_id,
                    )
                    task.status = "completed"
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": "executed",
                        "service_id": service_id,
                        "action": action,
                        "grant_id": grant_id,
                        "provenance": exec_res.provenance,
                        "is_official": exec_res.is_official,
                        "billing": settlement,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.delta", {"task_id": tid, "data": exec_res.data})
                    self._emit(session, "task.receipt", {"task_id": tid, "receipt": task.receipt})
                    if settlement is not None:
                        self._emit(session, "metering.recorded", {
                            "task_id": tid,
                            "session_id": session_id,
                            "settlement": settlement,
                        })
                    self._emit(session, "task.completed", {"task_id": tid, "status": "completed"})
                elif exec_status in ("UNVERIFIED", "UNKNOWN"):
                    settlement = self._settle_or_release_task_locked(
                        session,
                        task,
                        outcome=exec_status.lower(),
                        upstream_usage=upstream_usage,
                    )
                    task.status = exec_status.lower()
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": exec_status,
                        "service_id": service_id,
                        "action": action,
                        "reason": exec_res.reason,
                        "billing": settlement,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.receipt", {"task_id": tid, "receipt": task.receipt})
                    self._emit(session, f"task.{task.status}", {
                        "task_id": tid,
                        "status": task.status,
                        "effect_status": exec_status,
                        "reason": exec_res.reason,
                    })
                else:
                    settlement = self._settle_or_release_task_locked(session, task, outcome="failed")
                    task.status = "failed"
                    task.error = exec_res.reason or f"execution_status:{exec_status}"
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": exec_status,
                        "service_id": service_id,
                        "action": action,
                        "billing": settlement,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.receipt", {"task_id": tid, "receipt": task.receipt})
                    self._emit(session, "task.failed", {
                        "task_id": tid,
                        "service_id": service_id,
                        "action": action,
                        "status": exec_status,
                        "error": task.error,
                    })

            self._persist_task_locked(task)
            if usage is not None:
                self.record_usage(
                    session_id,
                    tid,
                    principal=eff_principal,
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    tool_calls=usage.get("tool_calls", 1),
                    cost_usd=usage.get("cost_usd"),
                    billing_mode=usage.get("billing_mode", session.client_mode),
                    idempotency_key=idem_key or tid,
                )
            else:
                self._commit_locked()

            return self._task_view(task, idempotent_replay=False)

    def begin_task(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        service_id: str,
        action: str = "execute",
        params: dict[str, Any] | None = None,
        grant_id: str | None = None,
        idempotency_key: str | None = None,
        reserve_cny: Decimal | int | str | None = None,
        max_input_tokens: int = 1000,
        max_output_tokens: int = 1000,
        cancel_event: threading.Event | None = None,
        cancel_callback: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """Start an in-flight task with pre-flight reservation & registered executor cancel handle."""
        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            eff_principal = session.principal
            if session.allowed_services is not None and service_id not in session.allowed_services:
                raise ServiceScopeDeniedError(f"service_not_allowed_in_session:{service_id}")
            req_hash = _canonical_request_hash(service_id, action, params, False)
            if idempotency_key is not None:
                existing_tid = self._idempotency.get((eff_principal, session_id, idempotency_key.strip()))
                if existing_tid is not None:
                    existing = self._tasks[existing_tid]
                    if existing.request_hash != req_hash:
                        raise IdempotencyConflictError(f"idempotency_key_conflict:{idempotency_key}")
                    return self._task_view(existing, idempotent_replay=True)

            tid = f"l0t-{uuid.uuid4().hex[:12]}"
            now = self._now_iso()
            task = Level0Task(
                task_id=tid,
                session_id=session_id,
                principal=eff_principal,
                service_id=service_id,
                action=action,
                discover_only=False,
                grant_id=grant_id,
                idempotency_key=idempotency_key.strip() if idempotency_key else None,
                request_hash=req_hash,
                status="running",
                created_at=now,
                updated_at=now,
            )
            self._preflight_reserve_locked(
                session,
                task,
                reserve_cny=reserve_cny,
                max_input_tokens=max_input_tokens,
                max_output_tokens=max_output_tokens,
            )
            self._tasks[tid] = task
            if task.idempotency_key is not None:
                self._idempotency[(eff_principal, session_id, task.idempotency_key)] = tid
            self.register_task_cancel_handle(tid, cancel_event=cancel_event, cancel_callback=cancel_callback)
            self._persist_task_locked(task)
            self._emit(session, "task.created", {"task_id": tid, "service_id": service_id, "action": action})
            self._emit(session, "task.started", {"task_id": tid, "status": "running", "reservation_id": task.reservation_id})
            self._commit_locked()
            return self._task_view(task)

    def complete_task_execution(
        self,
        task_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        status: str = "completed",
        result: dict[str, Any] | None = None,
        executed_effects: list[dict[str, Any]] | dict[str, Any] | None = None,
        upstream_usage: dict[str, Any] | None = None,
        provider: str = "deepseek",
        requested_model: str = "deepseek-flash",
        response_model: str | None = None,
        provider_request_id: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Finalize an in-flight task, protecting terminal states against late receipts."""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"unknown_task:{task_id}")
            session = self._require_session(task.session_id, principal=principal, account_token=account_token)

            # Late receipts MUST NEVER overwrite a terminal state!
            if task.status in _TERMINAL_TASK_STATUSES:
                self._emit(session, "task.late_receipt_ignored", {
                    "task_id": task_id,
                    "terminal_status": task.status,
                    "attempted_status": status,
                })
                self._commit_locked()
                return {**self._task_view(task), "late_receipt_ignored": True}

            if task.status == "cancelling":
                # Preserve already-executed effects and settle/reconcile real usage.
                has_effects = bool(executed_effects) or upstream_usage is not None
                settlement = self._settle_or_release_task_locked(
                    session,
                    task,
                    outcome="cancelled" if not has_effects else ("ok" if upstream_usage is not None else "unknown"),
                    upstream_usage=upstream_usage,
                    provider=provider,
                    requested_model=requested_model,
                    response_model=response_model,
                    provider_request_id=provider_request_id,
                )
                task.status = "cancelled"
                task.result = _redact_payload(result) if result is not None else None
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "effect_status": "partial_executed_before_cancel" if has_effects else "cancelled_cleanly",
                    "executed_effects": _redact_payload(executed_effects),
                    "billing": settlement,
                }
                task.updated_at = self._now_iso()
                self._cancel_handles.pop(task_id, None)
                self._persist_task_locked(task)
                self._emit(session, "task.receipt", {"task_id": task_id, "receipt": task.receipt})
                self._emit(session, "task.cancelled", {
                    "task_id": task_id,
                    "service_id": task.service_id,
                    "had_executed_effects": has_effects,
                })
                self._commit_locked()
                return {**self._task_view(task), "late_receipt_ignored": False}

            norm_status = status.lower()
            if norm_status == "completed":
                settlement = self._settle_or_release_task_locked(
                    session,
                    task,
                    outcome="ok",
                    upstream_usage=upstream_usage,
                    provider=provider,
                    requested_model=requested_model,
                    response_model=response_model,
                    provider_request_id=provider_request_id,
                )
                task.status = "completed"
                task.result = _redact_payload(result) if result is not None else {}
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "effect_status": "executed",
                    "executed_effects": _redact_payload(executed_effects),
                    "billing": settlement,
                }
                self._emit(session, "task.receipt", {"task_id": task_id, "receipt": task.receipt})
                self._emit(session, "task.completed", {"task_id": task_id, "status": "completed"})
            elif norm_status == "unknown":
                settlement = self._settle_or_release_task_locked(session, task, outcome="unknown")
                task.status = "unknown"
                task.result = _redact_payload(result) if result is not None else None
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "effect_status": "UNKNOWN",
                    "billing": settlement,
                }
                self._emit(session, "task.unknown", {"task_id": task_id, "status": "unknown"})
            else:
                settlement = self._settle_or_release_task_locked(
                    session,
                    task,
                    outcome="failed" if not executed_effects else "unknown",
                    upstream_usage=upstream_usage,
                )
                task.status = "failed"
                task.error = error or f"execution_status:{norm_status}"
                task.result = _redact_payload(result) if result is not None else None
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "effect_status": "FAILED",
                    "executed_effects": _redact_payload(executed_effects),
                    "billing": settlement,
                }
                self._emit(session, "task.failed", {"task_id": task_id, "error": task.error})

            task.updated_at = self._now_iso()
            self._cancel_handles.pop(task_id, None)
            self._persist_task_locked(task)
            self._commit_locked()
            return {**self._task_view(task), "late_receipt_ignored": False}

    def get_task(
        self,
        task_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"unknown_task:{task_id}")
            session = self._sessions[task.session_id]
            resolved_principal, _ = self._resolve_auth(
                principal=principal,
                account_token=account_token,
                require_for_session=session,
            )
            if task.principal != resolved_principal:
                raise SessionAccessDeniedError("cross_user_task_access_denied")
            return self._task_view(task)

    def cancel_task(
        self,
        task_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"unknown_task:{task_id}")
            session = self._sessions[task.session_id]
            resolved_principal, _ = self._resolve_auth(
                principal=principal,
                account_token=account_token,
                require_for_session=session,
            )
            if task.principal != resolved_principal:
                raise SessionAccessDeniedError("cross_user_task_access_denied")

            if task.status in _TERMINAL_TASK_STATUSES or task.status == "cancelling":
                return self._task_view(task)

            handle = self._cancel_handles.get(task_id)
            if handle is not None:
                ev, cb = handle
                ev.set()
                if cb is not None:
                    cb(task_id)
                if task.status == "running":
                    task.status = "cancelling"
                    task.updated_at = self._now_iso()
                    self._persist_task_locked(task)
                    self._emit(session, "task.cancelling", {"task_id": task.task_id, "service_id": task.service_id})
                    self._commit_locked()
                    return self._task_view(task)

            if task.status == "running":
                task.status = "cancelling"
                task.updated_at = self._now_iso()
                self._persist_task_locked(task)
                self._emit(session, "task.cancelling", {"task_id": task.task_id, "service_id": task.service_id})
                self._commit_locked()
                return self._task_view(task)

            # Not running in an active executor -> immediate terminal cancelled + release reservation
            self._settle_or_release_task_locked(session, task, outcome="cancelled")
            task.status = "cancelled"
            task.updated_at = self._now_iso()
            self._cancel_handles.pop(task_id, None)
            self._persist_task_locked(task)
            self._emit(session, "task.cancelled", {"task_id": task.task_id, "service_id": task.service_id})
            self._commit_locked()
            return self._task_view(task)

    def _parse_resume_seq(self, session_id: str, *, after_seq: int = 0, last_event_id: str | None = None, cursor: int | str | None = None) -> int:
        start_seq = int(after_seq)
        for token in (last_event_id, cursor):
            if token is None:
                continue
            if isinstance(token, int) and not isinstance(token, bool):
                start_seq = max(start_seq, token)
                continue
            text = str(token).strip()
            if not text:
                continue
            if ":" in text:
                ev_sid, seq_str = text.split(":", 1)
                if ev_sid != session_id:
                    raise SessionAccessDeniedError("cursor_session_mismatch")
                start_seq = max(start_seq, int(seq_str))
            else:
                start_seq = max(start_seq, int(text))
        return start_seq

    def read_events_page(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        after_seq: int = 0,
        last_event_id: str | None = None,
        cursor: int | str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise Level0APIError("limit_must_be_positive_int", code="INVALID_STREAM_LIMIT")
        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            start_seq = self._parse_resume_seq(session_id, after_seq=after_seq, last_event_id=last_event_id, cursor=cursor)
            matching = [dict(e) for e in session.events if e["seq"] > start_seq]
            page = matching[:limit]
            has_more = len(matching) > limit
            next_cursor = page[-1]["event_id"] if page else (f"{session_id}:{start_seq}" if start_seq > 0 else None)
            return {
                "session_id": session_id,
                "events": page,
                "has_more": has_more,
                "next_cursor": next_cursor,
                "last_seq": session.next_seq,
            }

    def resume_session(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        after_seq: int = 0,
        last_event_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            start_seq = self._parse_resume_seq(session_id, after_seq=after_seq, last_event_id=last_event_id)
            events = [e for e in session.events if e["seq"] > start_seq]
            tasks = [self._task_view(t) for t in self._tasks.values() if t.session_id == session_id]
            return {
                "session": self._session_view(session),
                "tasks": tasks,
                "events": events,
                "last_seq": session.next_seq,
                "next_cursor": f"{session_id}:{session.next_seq}",
            }

    def stream_events(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        after_seq: int = 0,
        last_event_id: str | None = None,
        cursor: int | str | None = None,
        max_events: int | None = None,
        max_buffer: int = 1000,
    ) -> Iterator[str]:
        if isinstance(max_buffer, bool) or not isinstance(max_buffer, int) or max_buffer <= 0:
            raise Level0APIError("max_buffer_must_be_positive_int", code="INVALID_BACKPRESSURE_BOUND")
        if max_events is not None and (isinstance(max_events, bool) or not isinstance(max_events, int) or max_events <= 0):
            raise Level0APIError("max_events_must_be_positive_int", code="INVALID_BACKPRESSURE_BOUND")

        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            start_seq = self._parse_resume_seq(session_id, after_seq=after_seq, last_event_id=last_event_id, cursor=cursor)
            matching = [dict(e) for e in session.events if e["seq"] > start_seq]

        limit = min(max_events, max_buffer) if max_events is not None else max_buffer
        sliced = matching[:limit]
        for event in sliced:
            yield format_sse_frame(event)

    def record_usage(
        self,
        session_id: str,
        task_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        tool_calls: int = 1,
        cost_usd: float | None = None,
        billing_mode: str = "byok",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            eff_principal = session.principal
            if session.token_verified or account_token is not None:
                raise ClientAssertionRejectedError("client_record_usage_forbidden_in_verified_commercial_mode")
            dedup_key = f"{session_id}:{idempotency_key or task_id}"
            if dedup_key in self._usage_by_idem:
                return dict(self._usage_by_idem[dedup_key], idempotent_replay=True)

            if cost_usd is not None and (isinstance(cost_usd, bool) or not isinstance(cost_usd, (int, float)) or cost_usd < 0):
                raise Level0APIError("cost_usd_invalid", code="INVALID_COST")

            effective_cost = float(cost_usd) if cost_usd is not None else None
            cost_status = "known" if effective_cost is not None else "unknown"
            deducted = 0.0
            if effective_cost is not None and billing_mode == "hosted_api":
                if session.budget_usd is not None and session.spent_usd + effective_cost > session.budget_usd:
                    raise BudgetExceededError("session_budget_exceeded_on_metering")
                session.spent_usd = round(session.spent_usd + effective_cost, 8)
                deducted = effective_cost

            record = {
                "task_id": task_id,
                "session_id": session_id,
                "principal": eff_principal,
                "billing_mode": billing_mode,
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "total_tokens": int(prompt_tokens) + int(completion_tokens),
                "tool_calls": int(tool_calls),
                "cost_usd": effective_cost,
                "cost_status": cost_status,
                "deducted_usd": deducted,
                "idempotent_replay": False,
                "recorded_at": self._now_iso(),
            }
            self._usage_by_task[task_id] = record
            self._usage_by_idem[dedup_key] = record
            self._persist_usage_locked(dedup_key, record)
            self._emit(session, "metering.recorded", record)
            self._commit_locked()
            return dict(record)

    def get_metering_summary(
        self,
        session_id: str,
        *,
        principal: str | None = None,
        account_token: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal, account_token=account_token)
            records = [r for r in self._usage_by_task.values() if r["session_id"] == session_id]
            known_costs = [r["cost_usd"] for r in records if r["cost_usd"] is not None]
            account_balance = (
                self.billing_ledger.get_balance_summary(session.account_id)
                if (self.billing_ledger is not None and session.account_id is not None)
                else None
            )
            return {
                "session_id": session_id,
                "account_id": session.account_id,
                "client_mode": session.client_mode,
                "route": session.route,
                "tariff_version": session.tariff_version,
                "budget_usd": session.budget_usd,
                "spent_usd": round(session.spent_usd, 8),
                "total_prompt_tokens": sum(r["prompt_tokens"] for r in records),
                "total_completion_tokens": sum(r["completion_tokens"] for r in records),
                "total_tokens": sum(r["total_tokens"] for r in records),
                "total_tool_calls": sum(r["tool_calls"] for r in records),
                "known_cost_usd": round(sum(known_costs), 8) if known_costs else None,
                "unknown_cost_tasks": sum(1 for r in records if r["cost_usd"] is None),
                "records": list(records),
                "account_balance": account_balance,
                "billing_note": "self_hosted_and_byok_no_forced_purchase",
            }
