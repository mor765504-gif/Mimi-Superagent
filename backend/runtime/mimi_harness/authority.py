"""L1 Authority, Host-Signed Approval Tokens, Write-Root Guard, and SQLite Idempotency Ledger.

Consolidates MGRS 0.1 invariants G01, G02, G04, G09, G10 into a single pure-Python
enforcement module with zero Hermes ContextVar monkeypatches.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Any, Mapping, Optional

from .contracts import AuthorityContext, EffectLevel


class HarnessError(RuntimeError):
    """Base error with machine-readable code for L1 deterministic gates."""

    def __init__(self, code: str, message: str, *, status: int = 403, details: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = dict(details or {})


class UnmountedToolError(HarnessError):
    def __init__(self, tool_name: str) -> None:
        super().__init__(
            "TOOL_NOT_MOUNTED",
            f"Tool '{tool_name}' is not mounted in the current runtime (G09: discovery != authorization)",
            status=403,
            details={"tool_name": tool_name},
        )


class AuthorityDeniedError(HarnessError):
    def __init__(self, message: str, *, code: str = "AUTHORITY_DENIED", details: Optional[dict[str, Any]] = None) -> None:
        super().__init__(code, message, status=403, details=details)


class WriteBoundaryError(HarnessError):
    def __init__(self, target_path: str, allowed_roots: tuple[str, ...]) -> None:
        super().__init__(
            "WRITE_BOUNDARY_VIOLATION",
            f"Path '{target_path}' escapes allowed writable roots",
            status=403,
            details={"target_path": target_path, "allowed_roots": list(allowed_roots)},
        )


class ApprovalRequiredError(HarnessError):
    def __init__(
        self,
        tool_name: str,
        effect_level: EffectLevel,
        request_key: str,
        reason: str = "Host-signed approval token required",
    ) -> None:
        super().__init__(
            "APPROVAL_REQUIRED",
            f"{reason} for {effect_level.value} tool '{tool_name}'",
            status=403,
            details={
                "tool_name": tool_name,
                "effect_level": effect_level.value,
                "request_key": request_key,
            },
        )


class ExternalEgressPrivacyError(HarnessError):
    def __init__(self, tool_name: str, reason: str) -> None:
        super().__init__(
            "EXTERNAL_EGRESS_PRIVACY_BLOCKED",
            f"Privacy egress policy blocked tool '{tool_name}': {reason}",
            status=403,
            details={"tool_name": tool_name, "reason": reason},
        )


class UnknownEffectStateError(HarnessError):
    def __init__(self, request_key: str, tool_name: str) -> None:
        super().__init__(
            "EFFECT_STATE_UNKNOWN_RECONCILE_REQUIRED",
            f"Idempotency key '{request_key}' for tool '{tool_name}' is in UNKNOWN state; "
            "blind retry under a new key is forbidden (G04). Reconcile first.",
            status=409,
            details={"request_key": request_key, "tool_name": tool_name},
        )


class BudgetExceededBlocked(HarnessError):
    def __init__(self, message: str, *, details: Optional[dict[str, Any]] = None) -> None:
        super().__init__("BUDGET_EXCEEDED_BLOCKED", message, status=422, details=details)


def canonical_request_key(
    authority: AuthorityContext,
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    key_fields: tuple[str, ...] = (),
    explicit_key: Optional[str] = None,
) -> str:
    """Compute a deterministic request_key for E1-E3 idempotency accounting."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    if key_fields:
        subset = {k: arguments.get(k) for k in key_fields}
    else:
        subset = dict(arguments)
    payload = {
        "principal": authority.principal,
        "profile": authority.profile,
        "session_id": authority.session_id,
        "tool": tool_name,
        "args": subset,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "rk_" + hashlib.sha256(encoded).hexdigest()[:24]


def check_writable_roots(
    arguments: Mapping[str, Any],
    writable_path_fields: tuple[str, ...],
    writable_roots: tuple[str, ...],
) -> None:
    """Verify every declared write-path argument resolves inside AuthorityContext.writable_roots."""
    if not writable_path_fields:
        return
    if not writable_roots:
        raise WriteBoundaryError("<any>", ())
    resolved_roots = tuple(Path(r).expanduser().resolve() for r in writable_roots)
    for field_name in writable_path_fields:
        if field_name not in arguments or arguments[field_name] is None:
            continue
        raw_val = arguments[field_name]
        paths = [raw_val] if isinstance(raw_val, str) else list(raw_val) if isinstance(raw_val, (list, tuple)) else []
        for raw_path in paths:
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            candidate = Path(raw_path).expanduser().resolve()
            if not any(candidate == root or root in candidate.parents for root in resolved_roots):
                raise WriteBoundaryError(str(candidate), tuple(str(r) for r in resolved_roots))


class ApprovalVerifier:
    """Host-owned HMAC-SHA256 issuer & verifier for E2/E3 approval tokens.

    Every token is cryptographically bound to (principal, profile, session_id,
    authority_generation, tool_name, request_key, allow_external_demask, expires_at).
    Bumping authority_generation immediately invalidates all prior tokens.
    """

    def __init__(self, secret_key: Optional[bytes] = None) -> None:
        self._secret = secret_key if secret_key is not None else secrets.token_bytes(32)

    def _sign(self, body: str) -> str:
        return hmac.new(self._secret, body.encode("utf-8"), hashlib.sha256).hexdigest()

    def issue(
        self,
        *,
        authority: AuthorityContext,
        tool_name: str,
        request_key: str,
        ttl_seconds: float = 300.0,
        allow_external_demask: bool = False,
    ) -> str:
        claims = {
            "p": authority.principal,
            "pr": authority.profile,
            "s": authority.session_id,
            "g": authority.authority_generation,
            "t": tool_name,
            "k": request_key,
            "d": bool(allow_external_demask),
            "exp": round(time.time() + ttl_seconds, 3),
        }
        body = json.dumps(claims, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        sig = self._sign(body)
        return f"{body}.{sig}"

    def verify(
        self,
        token: Optional[str],
        *,
        authority: AuthorityContext,
        tool_name: str,
        request_key: str,
        require_external_demask: bool = False,
    ) -> dict[str, Any]:
        if not token or not isinstance(token, str) or "." not in token:
            raise ApprovalRequiredError(tool_name, EffectLevel.E2_EXTERNAL_IRREVERSIBLE, request_key, "Missing approval token")
        body, sig = token.rsplit(".", 1)
        expected = self._sign(body)
        if not hmac.compare_digest(sig, expected):
            raise ApprovalRequiredError(tool_name, EffectLevel.E2_EXTERNAL_IRREVERSIBLE, request_key, "Invalid approval signature")
        try:
            claims = json.loads(body)
        except Exception as exc:
            raise ApprovalRequiredError(tool_name, EffectLevel.E2_EXTERNAL_IRREVERSIBLE, request_key, "Malformed approval token") from exc
        if not isinstance(claims, dict):
            raise ApprovalRequiredError(tool_name, EffectLevel.E2_EXTERNAL_IRREVERSIBLE, request_key, "Malformed approval claims")
        if float(claims.get("exp", 0)) < time.time():
            raise ApprovalRequiredError(tool_name, EffectLevel.E2_EXTERNAL_IRREVERSIBLE, request_key, "Approval token expired")
        if (
            claims.get("p") != authority.principal
            or claims.get("pr") != authority.profile
            or claims.get("s") != authority.session_id
            or claims.get("g") != authority.authority_generation
            or claims.get("t") != tool_name
            or claims.get("k") != request_key
        ):
            raise ApprovalRequiredError(
                tool_name,
                EffectLevel.E2_EXTERNAL_IRREVERSIBLE,
                request_key,
                "Approval token scope or authority_generation mismatch",
            )
        if require_external_demask and not claims.get("d"):
            raise ExternalEgressPrivacyError(
                tool_name,
                "Approval token does not authorize external placeholder restoration",
            )
        return claims


class IdempotencyLedger:
    """Single-writer SQLite idempotency ledger enforcing MGRS G04.

    States: IN_FLIGHT | SUCCEEDED | FAILED | UNKNOWN.
    - SUCCEEDED -> replay cached receipt without re-executing side effects.
    - UNKNOWN / IN_FLIGHT -> refuse execution until explicit reconcile() settles state.
    """

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        if self._db_path != ":memory:":
            p = Path(self._db_path)
            p.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self._db_path != ":memory:":
            try:
                os.chmod(self._db_path, 0o600)
            except OSError:
                pass
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_ledger (
                request_key TEXT PRIMARY KEY,
                tool_name TEXT NOT NULL,
                effect_level TEXT NOT NULL,
                authority_generation INTEGER NOT NULL,
                status TEXT NOT NULL,
                result_json TEXT,
                error TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if getattr(self, "_conn", None) is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None  # type: ignore[assignment]

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def get(self, request_key: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM idempotency_ledger WHERE request_key = ?",
                (request_key,),
            ).fetchone()
            if row is None:
                return None
            rec = dict(row)
            if rec.get("result_json") is not None:
                rec["result"] = json.loads(rec["result_json"])
            else:
                rec["result"] = None
            return rec

    def reserve(
        self,
        *,
        request_key: str,
        tool_name: str,
        effect_level: EffectLevel,
        authority_generation: int,
    ) -> tuple[str, Optional[dict[str, Any]]]:
        """Atomically inspect or reserve a request_key.

        Returns ("proceed", None) when newly reserved, or ("replay", existing_record)
        when already SUCCEEDED. Raises UnknownEffectStateError if UNKNOWN or IN_FLIGHT.
        """
        now = time.time()
        with self._lock:
            existing = self.get(request_key)
            if existing is not None:
                status = existing["status"]
                if status == "SUCCEEDED":
                    return ("replay", existing)
                if status in ("UNKNOWN", "IN_FLIGHT"):
                    raise UnknownEffectStateError(request_key, existing["tool_name"])
                # FAILED is explicitly settled; permit controlled retry under the same key
                self._conn.execute(
                    """
                    UPDATE idempotency_ledger
                    SET status = 'IN_FLIGHT', authority_generation = ?, error = NULL, updated_at = ?
                    WHERE request_key = ?
                    """,
                    (authority_generation, now, request_key),
                )
                self._conn.commit()
                return ("proceed", None)
            self._conn.execute(
                """
                INSERT INTO idempotency_ledger
                    (request_key, tool_name, effect_level, authority_generation, status, result_json, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'IN_FLIGHT', NULL, NULL, ?, ?)
                """,
                (request_key, tool_name, effect_level.value, authority_generation, now, now),
            )
            self._conn.commit()
            return ("proceed", None)

    def mark_succeeded(self, request_key: str, result: Any) -> None:
        now = time.time()
        encoded = json.dumps(result, ensure_ascii=False, default=str)
        with self._lock:
            self._conn.execute(
                """
                UPDATE idempotency_ledger
                SET status = 'SUCCEEDED', result_json = ?, error = NULL, updated_at = ?
                WHERE request_key = ?
                """,
                (encoded, now, request_key),
            )
            self._conn.commit()

    def mark_failed(self, request_key: str, error: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE idempotency_ledger
                SET status = 'FAILED', error = ?, updated_at = ?
                WHERE request_key = ?
                """,
                (error, now, request_key),
            )
            self._conn.commit()

    def mark_unknown(self, request_key: str, reason: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE idempotency_ledger
                SET status = 'UNKNOWN', error = ?, updated_at = ?
                WHERE request_key = ?
                """,
                (reason, now, request_key),
            )
            self._conn.commit()

    def reconcile(
        self,
        request_key: str,
        *,
        observed_status: str,
        result: Any = None,
        error: Optional[str] = None,
    ) -> dict[str, Any]:
        """Explicitly settle an UNKNOWN or IN_FLIGHT record after external readback."""
        if observed_status not in ("SUCCEEDED", "FAILED"):
            raise ValueError("reconcile observed_status must be SUCCEEDED or FAILED")
        if observed_status == "SUCCEEDED":
            self.mark_succeeded(request_key, result)
        else:
            self.mark_failed(request_key, error or "reconciled_failed")
        rec = self.get(request_key)
        assert rec is not None
        return rec

    def mark_inflight_unknown_on_cold_start(self) -> list[str]:
        """Cold-start safety: any IN_FLIGHT record becomes UNKNOWN rather than blindly rerunning."""
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT request_key FROM idempotency_ledger WHERE status = 'IN_FLIGHT'"
            ).fetchall()
            keys = [row["request_key"] for row in rows]
            if keys:
                self._conn.execute(
                    """
                    UPDATE idempotency_ledger
                    SET status = 'UNKNOWN', error = 'process_restarted_while_in_flight', updated_at = ?
                    WHERE status = 'IN_FLIGHT'
                    """,
                    (now,),
                )
                self._conn.commit()
            return keys
