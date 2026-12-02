"""PAY01-PAY02 Payment Sandbox, Sensitive-Field Redactor & MGRS E3/G12 User Takeover Gate."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
from typing import Any, Callable
import uuid


PAYMENT_PROVIDERS = (
    "stripe",
    "alipay_ai_pay",
    "visa_intelligent_commerce",
    "ap2",
    "ucp",
)

SANDBOX_CARD_BRANDS = (
    "visa",
    "mastercard",
    "unionpay",
)

ORDER_STATES = (
    "QUOTED",
    "PRICE_CHANGED_RECONFIRM_REQUIRED",
    "TAKEOVER_PENDING",
    "APPROVED",
    "PROCESSING",
    "UNKNOWN",
    "SUCCEEDED",
    "FAILED",
    "REFUNDED",
    "EXPIRED",
    "CANCELLED",
)

SENSITIVE_PAYMENT_KEYS = frozenset({
    "pan", "card_number", "cc_number", "account_number",
    "cvv", "cvc", "cvv2", "cid", "security_code",
    "pin", "card_pin", "atm_pin", "pay_password", "payment_password",
    "expiry", "exp_month", "exp_year", "track1", "track2",
    "password", "passwd", "pwd", "secret", "client_secret",
    "signing_key", "private_key", "api_key", "apikey",
    "access_token", "refresh_token", "token", "bearer",
    "iban", "routing_number", "bank_account_pin",
})

_SAFE_REF_KEYS = frozenset({
    "order_ref", "quote_ref", "product_ref", "receipt_ref",
    "credential_ref", "token_ref", "hosted_field_session_ref",
    "payment_method_last4", "last4",
})

_PAN_SEQ_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_CVV_KV_RE = re.compile(
    r"(?i)\b(cvv2?|cvc|pin|card_pin|atm_pin|security_code|pan|card_number|cc_number|"
    r"pay_password|payment_password|api_key|apikey|client_secret|signing_key|private_key|"
    r"access_token|refresh_token|password|passwd|secret)\s*[:=]\s*['\"]?([A-Za-z0-9_*-]{3,64})['\"]?"
)
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk_(?:live|test)_[A-Za-z0-9]{12,}|whsec_[A-Za-z0-9]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|"
    r"Bearer\s+[A-Za-z0-9._~+/-]{12,}=*)\b"
)


class PaymentSandboxError(RuntimeError):
    code: str = "PAYMENT_SANDBOX_ERROR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class ServerAuthoritativeAmountMismatch(PaymentSandboxError):
    code = "SERVER_AUTHORITATIVE_AMOUNT_MISMATCH"


class QuoteExpiredError(PaymentSandboxError):
    code = "QUOTE_EXPIRED"


class PriceChangeReconfirmRequiredError(PaymentSandboxError):
    code = "PRICE_CHANGE_RECONFIRM_REQUIRED"


class MGRSE3G12Violation(PermissionError):
    """Raised when model/GenUI attempts self-approval or bypasses user final takeover."""
    code = "MGRS_E3_G12_USER_TAKEOVER_REQUIRED"


class DoubleChargePreventedError(PaymentSandboxError):
    code = "UNKNOWN_RECONCILIATION_REQUIRED_NEVER_DOUBLE_CHARGE"


class AckLostError(TimeoutError):
    """Raised by adapter when payment ACK is lost after dispatch."""


class SensitiveDataLeakageError(PaymentSandboxError):
    code = "SENSITIVE_PAYMENT_FIELD_FORBIDDEN"


class CrossUserPaymentIsolationError(PermissionError):
    code = "CROSS_USER_PAYMENT_ACCESS_DENIED"


def _luhn_ok(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_sensitive_text(text: str) -> str:
    if not isinstance(text, str) or not text:
        return "" if text is None else str(text)

    def _mask_pan(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"[ -]", "", raw)
        if len(digits) >= 13 and (_luhn_ok(digits) or len(digits) >= 15):
            return "[REDACTED_PAN]"
        return raw

    out = _PAN_SEQ_RE.sub(_mask_pan, text)
    out = _CVV_KV_RE.sub(lambda m: f"{m.group(1)}=[REDACTED]", out)
    out = _SECRET_TOKEN_RE.sub("[REDACTED_SECRET]", out)
    return out


def contains_sensitive_payment_fields(value: Any, *, depth: int = 0) -> bool:
    if depth > 8 or value is None:
        return False
    if isinstance(value, str):
        return redact_sensitive_text(value) != value
    if isinstance(value, list):
        return any(contains_sensitive_payment_fields(v, depth=depth + 1) for v in value)
    if isinstance(value, dict):
        for k, v in value.items():
            key_low = str(k).strip().lower()
            if key_low not in _SAFE_REF_KEYS and not key_low.endswith("_ref"):
                if key_low in SENSITIVE_PAYMENT_KEYS:
                    return True
                if any(tok in key_low for tok in ("card_number", "cvv", "cvc", "card_pin", "pay_password", "private_key", "client_secret", "signing_key")):
                    return True
            if contains_sensitive_payment_fields(v, depth=depth + 1):
                return True
    return False


def redact_sensitive_payment_data(value: Any, *, depth: int = 0) -> Any:
    """Recursively redact PAN, CVV, PIN, secrets from model payloads, logs, and GenUI state."""
    if depth > 8:
        return "[...]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, list):
        return [redact_sensitive_payment_data(v, depth=depth + 1) for v in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            key_low = key_str.strip().lower()
            is_sensitive = (
                key_low not in _SAFE_REF_KEYS
                and not key_low.endswith("_ref")
                and (
                    key_low in SENSITIVE_PAYMENT_KEYS
                    or any(tok in key_low for tok in ("card_number", "cvv", "cvc", "card_pin", "pay_password", "private_key", "client_secret", "signing_key"))
                )
            )
            if is_sensitive:
                out[key_str] = "[REDACTED]"
            else:
                out[key_str] = redact_sensitive_payment_data(v, depth=depth + 1)
        return out
    return redact_sensitive_text(str(value))


def canonical_payload_json(payload: dict[str, Any]) -> str:
    clean = {k: v for k, v in payload.items() if k not in ("host_signature", "signature_alg")}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sign_commerce_block(payload: dict[str, Any], *, secret_key: str) -> dict[str, Any]:
    if not secret_key:
        raise ValueError("signing_key_required")
    if contains_sensitive_payment_fields(_strip_verified_hex_metadata(payload)):
        raise SensitiveDataLeakageError("cannot_sign_block_containing_sensitive_payment_fields")
    canonical = canonical_payload_json(payload)
    sig = hmac.new(secret_key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        **payload,
        "signature_alg": "hmac-sha256",
        "host_signature": sig,
    }


def _strip_verified_hex_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    """Exclude fixed-format hex digests/HMAC tags from PAN regex false-positives while rejecting arbitrary strings."""
    cleaned: dict[str, Any] = {}
    for k, v in payload.items():
        if k == "signature_alg" and v == "hmac-sha256":
            continue
        if k == "host_signature" and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v):
            continue
        if k == "auth_context_hash" and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v):
            continue
        if k == "takeover_nonce" and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{16,64}", v):
            continue
        if k == "effect_id" and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{12,64}", v):
            continue
        if k == "provider_tx_id" and isinstance(v, str) and re.fullmatch(r"(?:ap2|sbx_[a-z_]+)_[0-9a-f]{12,32}", v):
            continue
        cleaned[k] = v
    return cleaned


def verify_commerce_block_signature(
    payload: dict[str, Any],
    *,
    secret_key: str | None = None,
    verifier: Callable[[dict[str, Any]], bool] | None = None,
    require_verifier: bool = True,
) -> bool:
    """Verify commerce block HMAC signature; fails closed when verifier/secret_key is absent."""
    if not isinstance(payload, dict):
        return False
    sig = payload.get("host_signature")
    alg = payload.get("signature_alg")
    if not isinstance(sig, str) or not re.fullmatch(r"[0-9a-f]{64}", sig) or alg != "hmac-sha256":
        return False
    if contains_sensitive_payment_fields(_strip_verified_hex_metadata(payload)):
        return False

    if verifier is not None:
        if not callable(verifier):
            return False
        return verifier(payload) is True

    if isinstance(secret_key, str) and secret_key.strip():
        canonical = canonical_payload_json(payload)
        expected = hmac.new(secret_key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)

    # Never treat hex signature format alone as verified, whether require_verifier is True or False.
    if require_verifier:
        return False
    return False


def verify_commerce_block(payload: dict[str, Any], *, secret_key: str) -> bool:
    return verify_commerce_block_signature(payload, secret_key=secret_key, require_verifier=True)


def verify_payment_approval(
    proof: Any,
    expected: Mapping[str, Any],
    *,
    verifier: Callable[[Any, Mapping[str, Any]], bool] | None,
) -> bool:
    """Require a host verifier to authenticate the proof against the entire server scope."""
    if callable(verifier) and isinstance(proof, (str, Mapping)) and proof:
        try:
            if verifier(proof, expected) is True:
                return True
        except Exception:
            # A failed verification is a denial. Verifier errors may contain proof data.
            pass
    raise MGRSE3G12Violation("valid_host_user_approval_proof_required")


def _sanitize_sse_string(chunk: str) -> str:
    if "data:" in chunk:
        out_lines: list[str] = []
        for line in chunk.splitlines(keepends=True):
            if line.lstrip().startswith("data:"):
                prefix, rest = line.split("data:", 1)
                ending = "\n" if rest.endswith("\n") else ""
                body = rest.rstrip("\r\n").strip()
                if body.startswith("{") or body.startswith("["):
                    try:
                        parsed = json.loads(body)
                        clean_obj = redact_sensitive_payment_data(parsed)
                        out_lines.append(f"{prefix}data: {json.dumps(clean_obj, ensure_ascii=False, separators=(',', ':'))}{ending}")
                        continue
                    except Exception:
                        pass
                out_lines.append(f"{prefix}data: {redact_sensitive_text(rest.rstrip(chr(10) + chr(13)))}{ending}")
            else:
                out_lines.append(redact_sensitive_text(line))
        return "".join(out_lines)
    return redact_sensitive_text(chunk)


def _redact_split_string_chunks(chunks: list[str]) -> list[str]:
    """Redact PANs/secrets that may have been split across adjacent stream string chunks."""
    if len(chunks) <= 1:
        return chunks
    joined = "".join(chunks)
    if redact_sensitive_text(joined) == joined:
        return chunks

    spans: list[tuple[int, int, str]] = []
    for m in _PAN_SEQ_RE.finditer(joined):
        digits = re.sub(r"[ -]", "", m.group(0))
        if len(digits) >= 13 and (_luhn_ok(digits) or len(digits) >= 15):
            spans.append((m.start(), m.end(), "[REDACTED_PAN]"))
    for m in _CVV_KV_RE.finditer(joined):
        spans.append((m.start(), m.end(), f"{m.group(1)}=[REDACTED]"))
    for m in _SECRET_TOKEN_RE.finditer(joined):
        spans.append((m.start(), m.end(), "[REDACTED_SECRET]"))
    if not spans:
        return chunks

    # Compute chunk offsets and replace any overlapping sensitive span across boundaries.
    offsets: list[tuple[int, int]] = []
    pos = 0
    for c in chunks:
        offsets.append((pos, pos + len(c)))
        pos += len(c)

    out = list(chunks)
    for s_start, s_end, replacement in sorted(spans, reverse=True):
        first_hit = True
        for idx, (c_start, c_end) in enumerate(offsets):
            ov_start = max(s_start, c_start)
            ov_end = min(s_end, c_end)
            if ov_start < ov_end:
                local_start = ov_start - c_start
                local_end = ov_end - c_start
                rep = replacement if first_hit else ""
                first_hit = False
                out[idx] = out[idx][:local_start] + rep + out[idx][local_end:]
    return out


def _contains_unredacted_sensitive_fields(value: Any, *, depth: int = 0) -> bool:
    if depth > 8 or value is None:
        return False
    if isinstance(value, str):
        return redact_sensitive_text(value) != value
    if isinstance(value, list):
        return any(_contains_unredacted_sensitive_fields(v, depth=depth + 1) for v in value)
    if isinstance(value, dict):
        for k, v in value.items():
            key_low = str(k).strip().lower()
            is_sensitive_key = (
                key_low not in _SAFE_REF_KEYS
                and not key_low.endswith("_ref")
                and (
                    key_low in SENSITIVE_PAYMENT_KEYS
                    or any(tok in key_low for tok in ("card_number", "cvv", "cvc", "card_pin", "pay_password", "private_key", "client_secret", "signing_key"))
                )
            )
            if is_sensitive_key and v != "[REDACTED]":
                return True
            if _contains_unredacted_sensitive_fields(v, depth=depth + 1):
                return True
    return False


def sanitize_payment_history_and_stream(
    stream_chunks: Any = (),
    history_entries: Any = (),
    *,
    model_inputs: Any = None,
) -> dict[str, Any]:
    """Strip PAN, CVV, PIN, and secrets across SSE/stream chunks, conversation history, and model projections."""
    raw_stream = list(stream_chunks or ())
    raw_history = list(history_entries or ())

    sanitized_stream: list[Any] = []
    for chunk in raw_stream:
        if isinstance(chunk, str):
            sanitized_stream.append(_sanitize_sse_string(chunk))
        else:
            sanitized_stream.append(redact_sensitive_payment_data(chunk))

    if sanitized_stream and all(isinstance(c, str) for c in sanitized_stream):
        sanitized_stream = _redact_split_string_chunks(sanitized_stream)

    sanitized_history = [redact_sensitive_payment_data(entry) for entry in raw_history]
    projected_inputs = (
        redact_sensitive_payment_data(model_inputs)
        if model_inputs is not None
        else redact_sensitive_payment_data(sanitized_history)
    )

    return {
        "stream_chunks": sanitized_stream,
        "history_entries": sanitized_history,
        "model_inputs": projected_inputs,
        "contains_sensitive_remaining": (
            _contains_unredacted_sensitive_fields(sanitized_stream)
            or _contains_unredacted_sensitive_fields(sanitized_history)
            or _contains_unredacted_sensitive_fields(projected_inputs)
        ),
    }


@dataclass
class OrderItem:
    sku: str
    title: str
    quantity: int
    unit_price_minor: int

    @property
    def line_total_minor(self) -> int:
        return self.quantity * self.unit_price_minor


@dataclass
class TakeoverChallenge:
    challenge_id: str
    order_id: str
    principal: str
    takeover_nonce: str
    amount_minor: int
    currency: str
    merchant_id: str
    expires_at: datetime
    pause_passive_observation: bool = True
    consumed: bool = False


@dataclass
class UserTakeoverApproval:
    approval_id: str
    order_id: str
    principal: str
    takeover_nonce: str
    amount_minor: int
    currency: str
    actor: str
    user_authenticated: bool
    issued_at: str
    signature: str
    card_brand: str | None = None
    payment_method_last4: str | None = None


@dataclass
class SandboxOrder:
    order_id: str
    principal: str
    provider: str
    merchant_id: str
    merchant_name: str
    currency: str
    items: list[OrderItem]
    amount_minor: int
    previous_amount_minor: int | None
    status: str
    quote_expires_at: datetime
    created_at: str
    updated_at: str
    sandbox_mode: bool = True
    active_challenge: TakeoverChallenge | None = None
    active_approval: UserTakeoverApproval | None = None
    effect_id: str | None = None
    idempotency_key: str | None = None
    receipt_id: str | None = None
    provider_tx_id: str | None = None
    refunded_minor: int = 0
    passive_observation_paused: bool = False
    price_reconfirm_required: bool = False
    card_brand: str | None = None
    payment_method_last4: str | None = None
    supported_brands: tuple[str, ...] = SANDBOX_CARD_BRANDS
    charge_count: int = 0


def _format_sandbox_amount(minor: int, currency: str) -> str:
    # Accounted zero-decimal currencies in this sandbox. Provider wire units
    # are a separate contract and are not changed by this display helper.
    if currency in {"KRW", "JPY"}:
        return f"{minor} {currency}"
    major, fraction = divmod(minor, 100)
    return f"{major}.{fraction:02d} {currency}"


def _load_or_create_signing_key(signing_key_path: Path) -> str:
    path = signing_key_path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return existing
    generated = secrets.token_hex(32)
    fd = os.open(str(path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, generated.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return generated


def _strip_payload_for_sensitivity_check(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("signature_alg") == "hmac-sha256" and isinstance(value.get("host_signature"), str):
            return _strip_verified_hex_metadata(value)
        return {k: _strip_payload_for_sensitivity_check(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_payload_for_sensitivity_check(v) for v in value]
    return value


class PaymentSandboxService:
    """Server-authoritative sandbox payment & MGRS E3/G12 takeover coordinator."""

    def __init__(
        self,
        *,
        signing_key: str | None = None,
        signing_key_path: Path | str | None = None,
        state_db_path: Path | str | None = None,
        clock: Callable[[], datetime] | None = None,
        quote_ttl_seconds: int = 300,
        sandbox_mode: bool = True,
    ):
        if sandbox_mode is not True:
            raise PaymentSandboxError(
                "SANDBOX_ONLY_MODE: non-sandbox payment execution is forbidden",
                code="SANDBOX_ONLY_MODE",
            )
        self._sandbox_mode = True
        self._signing_key_path = Path(signing_key_path).expanduser().resolve() if signing_key_path is not None else None
        if isinstance(signing_key, str) and signing_key.strip():
            self._signing_key = signing_key
        elif self._signing_key_path is not None:
            self._signing_key = _load_or_create_signing_key(self._signing_key_path)
        else:
            self._signing_key = secrets.token_hex(32)
        self._state_db_path = Path(state_db_path).expanduser().resolve() if state_db_path is not None else None
        self._conn: sqlite3.Connection | None = None
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._default_ttl = quote_ttl_seconds
        self._lock = threading.RLock()
        self._orders: dict[str, SandboxOrder] = {}
        self._by_idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._refund_idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._audit_log: list[dict[str, Any]] = []
        if self._state_db_path is not None:
            self._init_sqlite_store(self._state_db_path)

    def _init_sqlite_store(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if not db_path.exists():
            fd = os.open(str(db_path), os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        os.chmod(db_path, 0o600)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sandbox_orders (
                order_id TEXT PRIMARY KEY,
                principal TEXT NOT NULL,
                provider TEXT NOT NULL,
                merchant_id TEXT NOT NULL,
                merchant_name TEXT NOT NULL,
                currency TEXT NOT NULL,
                items_json TEXT NOT NULL,
                amount_minor INTEGER NOT NULL,
                previous_amount_minor INTEGER,
                status TEXT NOT NULL,
                quote_expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                sandbox_mode INTEGER NOT NULL DEFAULT 1,
                active_challenge_json TEXT,
                active_approval_id TEXT,
                effect_id TEXT,
                idempotency_key TEXT,
                receipt_id TEXT,
                provider_tx_id TEXT,
                refunded_minor INTEGER NOT NULL DEFAULT 0,
                passive_observation_paused INTEGER NOT NULL DEFAULT 0,
                price_reconfirm_required INTEGER NOT NULL DEFAULT 0,
                card_brand TEXT,
                payment_method_last4 TEXT,
                supported_brands_json TEXT NOT NULL,
                charge_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sandbox_approvals (
                approval_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                principal TEXT NOT NULL,
                takeover_nonce TEXT NOT NULL,
                amount_minor INTEGER NOT NULL,
                currency TEXT NOT NULL,
                actor TEXT NOT NULL,
                user_authenticated INTEGER NOT NULL,
                issued_at TEXT NOT NULL,
                signature TEXT NOT NULL,
                card_brand TEXT,
                payment_method_last4 TEXT
            );
            CREATE TABLE IF NOT EXISTS sandbox_idempotency (
                order_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                kind TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (order_id, idempotency_key, kind)
            );
            CREATE TABLE IF NOT EXISTS sandbox_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event TEXT NOT NULL,
                data_json TEXT NOT NULL
            );
            """
        )
        self._conn.commit()
        self._load_from_sqlite()

    def _load_from_sqlite(self) -> None:
        if self._conn is None:
            return
        approvals_by_id: dict[str, UserTakeoverApproval] = {}
        for row in self._conn.execute("SELECT * FROM sandbox_approvals").fetchall():
            apr = UserTakeoverApproval(
                approval_id=row["approval_id"],
                order_id=row["order_id"],
                principal=row["principal"],
                takeover_nonce=row["takeover_nonce"],
                amount_minor=int(row["amount_minor"]),
                currency=row["currency"],
                actor=row["actor"],
                user_authenticated=bool(row["user_authenticated"]),
                issued_at=row["issued_at"],
                signature=row["signature"],
                card_brand=row["card_brand"],
                payment_method_last4=row["payment_method_last4"],
            )
            approvals_by_id[apr.approval_id] = apr

        for row in self._conn.execute("SELECT * FROM sandbox_orders").fetchall():
            raw_items = json.loads(row["items_json"])
            items = [
                OrderItem(
                    sku=str(it["sku"]),
                    title=str(it["title"]),
                    quantity=int(it["quantity"]),
                    unit_price_minor=int(it["unit_price_minor"]),
                )
                for it in raw_items
            ]
            challenge: TakeoverChallenge | None = None
            if row["active_challenge_json"]:
                ch_data = json.loads(row["active_challenge_json"])
                challenge = TakeoverChallenge(
                    challenge_id=ch_data["challenge_id"],
                    order_id=ch_data["order_id"],
                    principal=ch_data["principal"],
                    takeover_nonce=ch_data["takeover_nonce"],
                    amount_minor=int(ch_data["amount_minor"]),
                    currency=ch_data["currency"],
                    merchant_id=ch_data["merchant_id"],
                    expires_at=datetime.fromisoformat(ch_data["expires_at"]),
                    pause_passive_observation=bool(ch_data.get("pause_passive_observation", True)),
                    consumed=bool(ch_data.get("consumed", False)),
                )
            apr_id = row["active_approval_id"]
            brands_raw = json.loads(row["supported_brands_json"]) if row["supported_brands_json"] else list(SANDBOX_CARD_BRANDS)
            order = SandboxOrder(
                order_id=row["order_id"],
                principal=row["principal"],
                provider=row["provider"],
                merchant_id=row["merchant_id"],
                merchant_name=row["merchant_name"],
                currency=row["currency"],
                items=items,
                amount_minor=int(row["amount_minor"]),
                previous_amount_minor=row["previous_amount_minor"],
                status=row["status"],
                quote_expires_at=datetime.fromisoformat(row["quote_expires_at"]),
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                sandbox_mode=bool(row["sandbox_mode"]),
                active_challenge=challenge,
                active_approval=approvals_by_id.get(apr_id) if apr_id else None,
                effect_id=row["effect_id"],
                idempotency_key=row["idempotency_key"],
                receipt_id=row["receipt_id"],
                provider_tx_id=row["provider_tx_id"],
                refunded_minor=int(row["refunded_minor"]),
                passive_observation_paused=bool(row["passive_observation_paused"]),
                price_reconfirm_required=bool(row["price_reconfirm_required"]),
                card_brand=row["card_brand"],
                payment_method_last4=row["payment_method_last4"],
                supported_brands=tuple(str(b) for b in brands_raw),
                charge_count=int(row["charge_count"]),
            )
            self._orders[order.order_id] = order

        for row in self._conn.execute("SELECT order_id, idempotency_key, kind, result_json FROM sandbox_idempotency").fetchall():
            res = json.loads(row["result_json"])
            key = (row["order_id"], row["idempotency_key"])
            if row["kind"] == "refund":
                self._refund_idempotency[key] = res
            else:
                self._by_idempotency[key] = res

        for row in self._conn.execute("SELECT timestamp, event, data_json FROM sandbox_audit_log ORDER BY id ASC").fetchall():
            self._audit_log.append({
                "timestamp": row["timestamp"],
                "event": row["event"],
                "data": json.loads(row["data_json"]),
            })

    def _assert_safe_for_persistence(self, obj: Any) -> None:
        cleaned = _strip_payload_for_sensitivity_check(obj)
        if contains_sensitive_payment_fields(cleaned):
            raise SensitiveDataLeakageError("cannot_persist_sensitive_payment_data")

    def _persist_order(self, order: SandboxOrder) -> None:
        if self._conn is None:
            return
        items_payload = [
            {
                "sku": it.sku,
                "title": it.title,
                "quantity": it.quantity,
                "unit_price_minor": it.unit_price_minor,
            }
            for it in order.items
        ]
        challenge_payload = None
        if order.active_challenge is not None:
            ch = order.active_challenge
            challenge_payload = {
                "challenge_id": ch.challenge_id,
                "order_id": ch.order_id,
                "principal": ch.principal,
                "takeover_nonce": ch.takeover_nonce,
                "amount_minor": ch.amount_minor,
                "currency": ch.currency,
                "merchant_id": ch.merchant_id,
                "expires_at": ch.expires_at.isoformat(),
                "pause_passive_observation": ch.pause_passive_observation,
                "consumed": ch.consumed,
            }
        self._assert_safe_for_persistence({
            "items": items_payload,
            "card_brand": order.card_brand,
            "payment_method_last4": order.payment_method_last4,
        })
        self._conn.execute(
            """
            INSERT INTO sandbox_orders (
                order_id, principal, provider, merchant_id, merchant_name, currency,
                items_json, amount_minor, previous_amount_minor, status, quote_expires_at,
                created_at, updated_at, sandbox_mode, active_challenge_json, active_approval_id,
                effect_id, idempotency_key, receipt_id, provider_tx_id, refunded_minor,
                passive_observation_paused, price_reconfirm_required, card_brand,
                payment_method_last4, supported_brands_json, charge_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(order_id) DO UPDATE SET
                principal=excluded.principal,
                provider=excluded.provider,
                merchant_id=excluded.merchant_id,
                merchant_name=excluded.merchant_name,
                currency=excluded.currency,
                items_json=excluded.items_json,
                amount_minor=excluded.amount_minor,
                previous_amount_minor=excluded.previous_amount_minor,
                status=excluded.status,
                quote_expires_at=excluded.quote_expires_at,
                updated_at=excluded.updated_at,
                sandbox_mode=excluded.sandbox_mode,
                active_challenge_json=excluded.active_challenge_json,
                active_approval_id=excluded.active_approval_id,
                effect_id=excluded.effect_id,
                idempotency_key=excluded.idempotency_key,
                receipt_id=excluded.receipt_id,
                provider_tx_id=excluded.provider_tx_id,
                refunded_minor=excluded.refunded_minor,
                passive_observation_paused=excluded.passive_observation_paused,
                price_reconfirm_required=excluded.price_reconfirm_required,
                card_brand=excluded.card_brand,
                payment_method_last4=excluded.payment_method_last4,
                supported_brands_json=excluded.supported_brands_json,
                charge_count=excluded.charge_count
            """,
            (
                order.order_id,
                order.principal,
                order.provider,
                order.merchant_id,
                order.merchant_name,
                order.currency,
                json.dumps(items_payload, ensure_ascii=False),
                order.amount_minor,
                order.previous_amount_minor,
                order.status,
                order.quote_expires_at.isoformat(),
                order.created_at,
                order.updated_at,
                1 if order.sandbox_mode else 0,
                json.dumps(challenge_payload, ensure_ascii=False) if challenge_payload is not None else None,
                order.active_approval.approval_id if order.active_approval is not None else None,
                order.effect_id,
                order.idempotency_key,
                order.receipt_id,
                order.provider_tx_id,
                order.refunded_minor,
                1 if order.passive_observation_paused else 0,
                1 if order.price_reconfirm_required else 0,
                order.card_brand,
                order.payment_method_last4,
                json.dumps(list(order.supported_brands), ensure_ascii=False),
                order.charge_count,
            ),
        )
        self._conn.commit()

    def _persist_approval(self, approval: UserTakeoverApproval) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """
            INSERT OR REPLACE INTO sandbox_approvals (
                approval_id, order_id, principal, takeover_nonce, amount_minor, currency,
                actor, user_authenticated, issued_at, signature, card_brand, payment_method_last4
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval.approval_id,
                approval.order_id,
                approval.principal,
                approval.takeover_nonce,
                approval.amount_minor,
                approval.currency,
                approval.actor,
                1 if approval.user_authenticated else 0,
                approval.issued_at,
                approval.signature,
                approval.card_brand,
                approval.payment_method_last4,
            ),
        )
        self._conn.commit()

    def _persist_idempotency(self, order_id: str, idempotency_key: str, kind: str, result: dict[str, Any]) -> None:
        if self._conn is None:
            return
        self._assert_safe_for_persistence(result)
        self._conn.execute(
            """
            INSERT OR REPLACE INTO sandbox_idempotency (order_id, idempotency_key, kind, result_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                order_id,
                idempotency_key,
                kind,
                json.dumps(result, ensure_ascii=False),
                self._clock().isoformat(),
            ),
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @property
    def signing_key(self) -> str:
        return self._signing_key

    def _log(self, event: str, data: dict[str, Any]) -> None:
        entry = {
            "timestamp": self._clock().isoformat(),
            "event": event,
            "data": redact_sensitive_payment_data(data),
        }
        self._audit_log.append(entry)
        if self._conn is not None:
            self._conn.execute(
                "INSERT INTO sandbox_audit_log (timestamp, event, data_json) VALUES (?, ?, ?)",
                (entry["timestamp"], entry["event"], json.dumps(entry["data"], ensure_ascii=False)),
            )
            self._conn.commit()

    def get_audit_logs(self) -> list[dict[str, Any]]:
        return list(self._audit_log)

    def _require_order(self, order_id: str, *, principal: str) -> SandboxOrder:
        order = self._orders.get(order_id)
        if order is None:
            raise PaymentSandboxError(f"unknown_order:{order_id}", code="ORDER_NOT_FOUND")
        if order.principal != principal:
            raise CrossUserPaymentIsolationError("cross_user_order_access_denied")
        return order

    def create_order(
        self,
        principal: str,
        *,
        merchant_id: str,
        merchant_name: str,
        items: list[dict[str, Any]],
        currency: str = "USD",
        provider: str = "stripe",
        claimed_total_minor: int | None = None,
        quote_ttl_seconds: int | None = None,
        sandbox_mode: bool = True,
    ) -> SandboxOrder:
        if sandbox_mode is not True or self._sandbox_mode is not True:
            raise PaymentSandboxError(
                "SANDBOX_ONLY_MODE: non-sandbox payment execution is forbidden",
                code="SANDBOX_ONLY_MODE",
            )
        if provider not in PAYMENT_PROVIDERS:
            raise PaymentSandboxError(f"unsupported_payment_provider:{provider}", code="UNSUPPORTED_PROVIDER")
        if not isinstance(principal, str) or not principal.strip():
            raise PaymentSandboxError("principal_required", code="INVALID_PRINCIPAL")
        if not items or not isinstance(items, list):
            raise PaymentSandboxError("order_items_required", code="INVALID_ITEMS")

        parsed_items: list[OrderItem] = []
        server_total = 0
        for row in items:
            qty = int(row["quantity"])
            unit = int(row["unit_price_minor"])
            if qty <= 0 or unit < 0:
                raise PaymentSandboxError("invalid_item_quantity_or_price", code="INVALID_ITEMS")
            item = OrderItem(
                sku=str(row["sku"]),
                title=str(row["title"]),
                quantity=qty,
                unit_price_minor=unit,
            )
            parsed_items.append(item)
            server_total += item.line_total_minor

        if claimed_total_minor is not None and int(claimed_total_minor) != server_total:
            raise ServerAuthoritativeAmountMismatch(
                f"claimed_total={claimed_total_minor} != server_total={server_total}"
            )

        now = self._clock()
        ttl = quote_ttl_seconds if quote_ttl_seconds is not None else self._default_ttl
        oid = f"ord-{uuid.uuid4().hex[:12]}"
        order = SandboxOrder(
            order_id=oid,
            principal=principal.strip(),
            provider=provider,
            merchant_id=merchant_id,
            merchant_name=merchant_name,
            currency=currency.upper(),
            items=parsed_items,
            amount_minor=server_total,
            previous_amount_minor=None,
            status="QUOTED",
            quote_expires_at=now + timedelta(seconds=ttl),
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
            sandbox_mode=True,
        )
        with self._lock:
            self._orders[oid] = order
            self._persist_order(order)
            self._log("order.created", {
                "order_id": oid,
                "principal": order.principal,
                "provider": provider,
                "amount_minor": server_total,
                "currency": order.currency,
            })
        return order

    def _build_checkout_summary_payload(self, order: SandboxOrder) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "CheckoutSummary",
            "order_ref": order.order_id,
            "provider": order.provider,
            "merchant_id": order.merchant_id,
            "merchant_name": order.merchant_name,
            "amount_minor": order.amount_minor,
            "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
            "currency": order.currency,
            "quote_expires_at": order.quote_expires_at.isoformat(),
            "sandbox_mode": order.sandbox_mode,
            "status": order.status,
            "supported_brands": list(order.supported_brands),
            "items": [
                {
                    "sku": it.sku,
                    "title": it.title,
                    "quantity": it.quantity,
                    "unit_price_minor": it.unit_price_minor,
                }
                for it in order.items
            ],
        }
        if order.card_brand:
            payload["card_brand"] = order.card_brand
        if order.payment_method_last4:
            payload["payment_method_last4"] = order.payment_method_last4
        return sign_commerce_block(payload, secret_key=self._signing_key)

    def _build_takeover_gate_payload(
        self,
        order: SandboxOrder,
        *,
        takeover_nonce: str,
        checkout_url: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "UserTakeoverGate",
            "order_ref": order.order_id,
            "provider": order.provider,
            "merchant_id": order.merchant_id,
            "merchant_name": order.merchant_name,
            "amount_minor": order.amount_minor,
            "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
            "currency": order.currency,
            "takeover_nonce": takeover_nonce,
            "supported_brands": list(order.supported_brands),
            "pause_observation": True,
            "mgrs_policy": "E3_G12_USER_FINAL_TAKEOVER",
            "sandbox_mode": order.sandbox_mode,
        }
        if checkout_url:
            payload["checkout_url"] = checkout_url
        if order.card_brand:
            payload["card_brand"] = order.card_brand
        if order.payment_method_last4:
            payload["payment_method_last4"] = order.payment_method_last4
        return sign_commerce_block(payload, secret_key=self._signing_key)

    def _build_receipt_payload(self, order: SandboxOrder, *, issued_at: str | None = None) -> dict[str, Any]:
        effect_id = order.effect_id or ""
        receipt_id = order.receipt_id or f"rcpt-{effect_id[:12]}"
        provider_tx_id = order.provider_tx_id or f"sbx_{order.provider}_{effect_id[:12]}"
        payload: dict[str, Any] = {
            "type": "PaymentReceipt",
            "receipt_id": receipt_id,
            "order_ref": order.order_id,
            "effect_id": effect_id,
            "provider": order.provider,
            "provider_tx_id": provider_tx_id,
            "merchant_id": order.merchant_id,
            "merchant_name": order.merchant_name,
            "amount_minor": order.amount_minor,
            "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
            "currency": order.currency,
            "provider_status": "refunded" if order.status == "REFUNDED" else "succeeded",
            "issued_at": issued_at or order.updated_at,
            "sandbox_mode": order.sandbox_mode,
        }
        if order.card_brand:
            payload["card_brand"] = order.card_brand
        if order.payment_method_last4:
            payload["payment_method_last4"] = order.payment_method_last4
        return sign_commerce_block(payload, secret_key=self._signing_key)

    def _build_price_alert_payload(self, order: SandboxOrder, *, prev: int, curr: int) -> dict[str, Any]:
        return sign_commerce_block({
            "type": "PriceChangeAlert",
            "order_ref": order.order_id,
            "provider": order.provider,
            "merchant_name": order.merchant_name,
            "currency": order.currency,
            "previous_amount_minor": prev,
            "current_amount_minor": curr,
            "previous_amount_display": _format_sandbox_amount(prev, order.currency),
            "current_amount_display": _format_sandbox_amount(curr, order.currency),
            "requires_reconfirmation": True,
            "sandbox_mode": order.sandbox_mode,
        }, secret_key=self._signing_key)

    def build_checkout_summary_block(self, order_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            return self._build_checkout_summary_payload(order)

    def select_card_brand(self, order_id: str, *, principal: str, card_brand: str) -> SandboxOrder:
        """Select a sandbox card brand (`visa` / `mastercard` / `unionpay`) for an order."""
        brand = str(card_brand or "").strip().lower()
        if brand not in SANDBOX_CARD_BRANDS:
            raise PaymentSandboxError(f"unsupported_card_brand:{brand}", code="UNSUPPORTED_CARD_BRAND")
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if order.status == "UNKNOWN":
                raise DoubleChargePreventedError("order_in_unknown_state_reconcile_first")
            if order.status in ("SUCCEEDED", "REFUNDED", "CANCELLED"):
                raise PaymentSandboxError(
                    f"cannot_select_card_brand_in_state:{order.status}",
                    code="INVALID_ORDER_STATE",
                )
            now = self._clock()
            if order.status == "EXPIRED" or now >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = now.isoformat()
                self._persist_order(order)
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")
            order.card_brand = brand
            order.updated_at = now.isoformat()
            self._persist_order(order)
            self._log("order.card_brand_selected", {
                "order_id": order.order_id,
                "card_brand": brand,
            })
            return order

    def check_price_or_refresh(
        self,
        order_id: str,
        *,
        principal: str,
        provider_quote_minor: int,
    ) -> dict[str, Any] | None:
        """Compare server/merchant readback price; trigger PriceChangeAlert & invalidate approval on change."""
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            new_minor = int(provider_quote_minor)
            if new_minor < 0:
                raise PaymentSandboxError("negative_price_invalid", code="INVALID_PRICE")
            if new_minor == order.amount_minor:
                return None

            prev = order.amount_minor
            order.previous_amount_minor = prev
            order.amount_minor = new_minor
            order.active_approval = None
            order.active_challenge = None
            order.price_reconfirm_required = True
            order.status = "PRICE_CHANGED_RECONFIRM_REQUIRED"
            order.updated_at = self._clock().isoformat()
            self._persist_order(order)

            self._log("order.price_changed", {
                "order_id": order.order_id,
                "previous_amount_minor": prev,
                "current_amount_minor": new_minor,
            })

            return self._build_price_alert_payload(order, prev=prev, curr=new_minor)

    def request_user_takeover(
        self,
        order_id: str,
        *,
        principal: str,
        checkout_url: str | None = None,
        intent: str = "payment",
    ) -> tuple[TakeoverChallenge, dict[str, Any]]:
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if order.status == "UNKNOWN":
                raise DoubleChargePreventedError("order_in_unknown_state_reconcile_first")
            now = self._clock()
            if intent != "refund" and now >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = now.isoformat()
                self._persist_order(order)
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")
            if intent == "refund" and order.status != "SUCCEEDED":
                raise PaymentSandboxError(f"cannot_refund_order_in_state:{order.status}", code="INVALID_REFUND_STATE")

            nonce = secrets.token_hex(16)
            challenge = TakeoverChallenge(
                challenge_id=f"tk-{uuid.uuid4().hex[:10]}",
                order_id=order.order_id,
                principal=principal,
                takeover_nonce=nonce,
                amount_minor=order.amount_minor,
                currency=order.currency,
                merchant_id=order.merchant_id,
                expires_at=now + timedelta(seconds=self._default_ttl) if intent == "refund" else order.quote_expires_at,
                pause_passive_observation=True,
            )
            order.active_challenge = challenge
            order.passive_observation_paused = True
            if order.status != "SUCCEEDED":
                order.status = "TAKEOVER_PENDING"
            order.updated_at = now.isoformat()
            self._persist_order(order)

            gate_block = self._build_takeover_gate_payload(
                order,
                takeover_nonce=nonce,
                checkout_url=checkout_url,
            )

            self._log("order.takeover_requested", {
                "order_id": order.order_id,
                "challenge_id": challenge.challenge_id,
                "pause_passive_observation": True,
            })
            return challenge, gate_block

    @contextmanager
    def sensitive_input_guard(self, order_id: str, *, principal: str):
        """Pause passive observation & screenshot streaming while hosted payment fields are open."""
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            prev = order.passive_observation_paused
            order.passive_observation_paused = True
        try:
            yield {"order_id": order_id, "passive_observation_paused": True, "screenshot_streaming_paused": True}
        finally:
            with self._lock:
                order.passive_observation_paused = prev

    def sanitize_model_context(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Strip any sensitive payment input before passing context to model/GenUI history."""
        return redact_sensitive_payment_data(payload)

    def sanitize_payment_history_and_stream(
        self,
        stream_chunks: Any = (),
        history_entries: Any = (),
        *,
        model_inputs: Any = None,
    ) -> dict[str, Any]:
        """Strip PAN/CVV/PIN/secrets across SSE/stream chunks, conversation history, and model projections."""
        return sanitize_payment_history_and_stream(
            stream_chunks,
            history_entries,
            model_inputs=model_inputs,
        )

    def _validate_challenge_ready(self, order: SandboxOrder, *, takeover_nonce: str, now: datetime) -> TakeoverChallenge:
        challenge = order.active_challenge
        if challenge is None or challenge.consumed or challenge.takeover_nonce != takeover_nonce:
            raise MGRSE3G12Violation("invalid_or_consumed_takeover_nonce")
        if now >= challenge.expires_at:
            raise QuoteExpiredError(f"takeover_challenge_expired:{order.order_id}")
        if challenge.amount_minor != order.amount_minor or (order.price_reconfirm_required and challenge.amount_minor != order.amount_minor):
            raise PriceChangeReconfirmRequiredError("price_changed_after_challenge")
        return challenge

    def confirm_user_takeover(
        self,
        order_id: str,
        *,
        principal: str,
        takeover_nonce: str,
        actor: str = "user",
        user_authenticated: bool = False,
    ) -> UserTakeoverApproval:
        """MGRS E3/G12: ONLY authenticated user takeover issues payment approval; model/GenUI cannot."""
        if actor != "user":
            raise MGRSE3G12Violation(f"actor_cannot_self_approve_payment:{actor}")
        if user_authenticated is not True:
            raise MGRSE3G12Violation("user_authentication_required_for_payment_takeover")

        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if order.status == "UNKNOWN":
                raise DoubleChargePreventedError("order_in_unknown_state_reconcile_first")
            now = self._clock()
            if order.status != "SUCCEEDED" and now >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = now.isoformat()
                self._persist_order(order)
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")

            challenge = self._validate_challenge_ready(order, takeover_nonce=takeover_nonce, now=now)
            challenge.consumed = True
            order.price_reconfirm_required = False
            order.passive_observation_paused = False
            if order.status != "SUCCEEDED":
                order.status = "APPROVED"
            order.updated_at = now.isoformat()

            sig_input = f"{order.order_id}:{principal}:{takeover_nonce}:{order.amount_minor}:{order.currency}"
            sig = hmac.new(self._signing_key.encode("utf-8"), sig_input.encode("utf-8"), hashlib.sha256).hexdigest()
            approval = UserTakeoverApproval(
                approval_id=f"apr-{uuid.uuid4().hex[:10]}",
                order_id=order.order_id,
                principal=principal,
                takeover_nonce=takeover_nonce,
                amount_minor=order.amount_minor,
                currency=order.currency,
                actor="user",
                user_authenticated=True,
                issued_at=now.isoformat(),
                signature=sig,
                card_brand=order.card_brand,
                payment_method_last4=order.payment_method_last4,
            )
            order.active_approval = approval
            self._persist_approval(approval)
            self._persist_order(order)
            self._log("order.takeover_confirmed", {
                "order_id": order.order_id,
                "approval_id": approval.approval_id,
                "amount_minor": order.amount_minor,
            })
            return approval

    def _validate_sandbox_card_in_memory(
        self,
        *,
        card_brand: str,
        card_number: str,
        expiry: str,
        cvv: str,
        cardholder: str,
    ) -> tuple[str, str]:
        """Validate sandbox PAN prefix/Luhn, MM/YY expiry, CVV, cardholder in memory only; return (brand, last4)."""
        brand = str(card_brand or "").strip().lower()
        if brand not in SANDBOX_CARD_BRANDS:
            raise PaymentSandboxError(f"unsupported_card_brand:{brand}", code="UNSUPPORTED_CARD_BRAND")

        digits = re.sub(r"[\s-]+", "", str(card_number or ""))
        if not digits.isdigit() or not _luhn_ok(digits):
            raise PaymentSandboxError("invalid_sandbox_card_number", code="INVALID_CARD_NUMBER")

        prefix_ok = False
        if brand == "visa":
            prefix_ok = len(digits) == 16 and digits.startswith("4")
        elif brand == "mastercard":
            prefix_ok = len(digits) == 16 and (
                51 <= int(digits[:2]) <= 55 or 2221 <= int(digits[:4]) <= 2720
            )
        elif brand == "unionpay":
            prefix_ok = 16 <= len(digits) <= 19 and digits.startswith("62")
        if not prefix_ok:
            raise PaymentSandboxError(f"card_prefix_or_length_mismatch:{brand}", code="INVALID_CARD_NUMBER")

        exp_match = re.fullmatch(r"\s*(0[1-9]|1[0-2])\s*/\s*(\d{2})\s*", str(expiry or ""))
        if not exp_match:
            raise PaymentSandboxError("invalid_card_expiry_format", code="INVALID_CARD_EXPIRY")
        exp_month = int(exp_match.group(1))
        exp_year = 2000 + int(exp_match.group(2))
        now = self._clock()
        if (exp_year, exp_month) < (now.year, now.month):
            raise PaymentSandboxError("card_expired", code="INVALID_CARD_EXPIRY")

        cvv_clean = str(cvv or "").strip()
        if not re.fullmatch(r"\d{3,4}", cvv_clean):
            raise PaymentSandboxError("invalid_cvv", code="INVALID_CVV")

        holder_clean = str(cardholder or "").strip()
        if not holder_clean or len(holder_clean) > 128 or contains_sensitive_payment_fields(holder_clean):
            raise PaymentSandboxError("invalid_cardholder", code="INVALID_CARDHOLDER")

        last4 = digits[-4:]
        # Immediately discard raw PAN, CVV, expiry, and cardholder in caller scope.
        return brand, last4

    def submit_sandbox_takeover(
        self,
        order_id: str,
        *,
        principal: str,
        takeover_nonce: str,
        card_brand: str,
        card_number: str,
        expiry: str,
        cvv: str,
        cardholder: str,
        idempotency_key: str,
        actor: str = "user",
        user_authenticated: bool = True,
        adapter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        approval_verifier: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """Validate user takeover + sandbox card in memory, discard PAN/CVV/expiry, and execute idempotently."""
        if actor != "user":
            raise MGRSE3G12Violation(f"actor_cannot_submit_payment:{actor}")
        if approval_verifier is None and user_authenticated is not True:
            raise MGRSE3G12Violation("user_authentication_required_for_payment_takeover")

        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if not isinstance(takeover_nonce, str) or not takeover_nonce.strip():
                raise MGRSE3G12Violation("invalid_or_consumed_takeover_nonce")
            if approval_verifier is not None:
                challenge = order.active_challenge
                if challenge is None or takeover_nonce != challenge.takeover_nonce:
                    raise MGRSE3G12Violation("invalid_or_consumed_takeover_nonce")
                # The sandbox has no authoritative merchant web origin. The host
                # attests the server-owned sandbox merchant and provider instead.
                expected = {
                    "action": "payment_sandbox.submit",
                    "principal": principal,
                    "order_id": order.order_id,
                    "merchant_id": order.merchant_id,
                    "provider": order.provider,
                    "amount_minor": order.amount_minor,
                    "currency": order.currency,
                    "nonce": challenge.takeover_nonce,
                    "expires_at": challenge.expires_at.isoformat(),
                }
                if approval_verifier(expected) is not True or self._clock() >= challenge.expires_at:
                    raise MGRSE3G12Violation("valid_host_user_approval_proof_required")
            if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                raise PaymentSandboxError("idempotency_key_required", code="INVALID_IDEMPOTENCY_KEY")
            idem = idempotency_key.strip()
            prior = self._by_idempotency.get((order_id, idem))
            if prior is not None:
                if order.status == "UNKNOWN":
                    raise DoubleChargePreventedError("order_unknown_must_reconcile_not_recharge")
                expected_nonce = (
                    order.active_challenge.takeover_nonce
                    if order.active_challenge is not None
                    else (order.active_approval.takeover_nonce if order.active_approval is not None else None)
                )
                if expected_nonce is not None and takeover_nonce != expected_nonce:
                    raise MGRSE3G12Violation("invalid_or_consumed_takeover_nonce")
                return {
                    **prior,
                    "idempotent_replay": True,
                    "deduplicated": True,
                    "charge_count": order.charge_count,
                    "card_brand": order.card_brand,
                    "payment_method_last4": order.payment_method_last4,
                }

            if order.status == "UNKNOWN":
                raise DoubleChargePreventedError("order_unknown_must_reconcile_not_recharge")
            if order.status == "SUCCEEDED":
                raise DoubleChargePreventedError("order_already_succeeded")
            if order.price_reconfirm_required:
                raise PriceChangeReconfirmRequiredError("price_change_must_be_reconfirmed")
            now = self._clock()
            if now >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = now.isoformat()
                self._persist_order(order)
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")

            self._validate_challenge_ready(order, takeover_nonce=takeover_nonce, now=now)
            brand, last4 = self._validate_sandbox_card_in_memory(
                card_brand=card_brand,
                card_number=card_number,
                expiry=expiry,
                cvv=cvv,
                cardholder=cardholder,
            )
            # Clear local references to sensitive card inputs immediately.
            card_number = ""
            expiry = ""
            cvv = ""
            cardholder = ""

            order.card_brand = brand
            order.payment_method_last4 = last4
            approval = self.confirm_user_takeover(
                order_id,
                principal=principal,
                takeover_nonce=takeover_nonce,
                actor="user",
                user_authenticated=True,
            )
            result = self.execute_payment(
                order_id,
                principal=principal,
                approval=approval,
                idempotency_key=idem,
                actor="user",
                adapter=adapter,
            )
            return {
                **result,
                "deduplicated": bool(result.get("idempotent_replay", False)),
                "charge_count": order.charge_count,
                "card_brand": order.card_brand,
                "payment_method_last4": order.payment_method_last4,
            }

    def get_order_readback(self, order_id: str, *, principal: str) -> dict[str, Any]:
        """Return authoritative order state, card metadata, charge_count, and signed GenUI block."""
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            now = self._clock()
            if order.status in ("QUOTED", "TAKEOVER_PENDING", "APPROVED", "PRICE_CHANGED_RECONFIRM_REQUIRED") and now >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = now.isoformat()
                self._persist_order(order)

            readback: dict[str, Any] = {
                "order_id": order.order_id,
                "order_ref": order.order_id,
                "principal": order.principal,
                "provider": order.provider,
                "merchant_id": order.merchant_id,
                "merchant_name": order.merchant_name,
                "amount_minor": order.amount_minor,
                "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
                "currency": order.currency,
                "status": order.status,
                "sandbox_mode": order.sandbox_mode,
                "card_brand": order.card_brand,
                "payment_method_last4": order.payment_method_last4,
                "supported_brands": list(order.supported_brands),
                "charge_count": order.charge_count,
                "receipt_id": order.receipt_id,
                "effect_id": order.effect_id,
                "provider_tx_id": order.provider_tx_id,
                "quote_expires_at": order.quote_expires_at.isoformat(),
                "updated_at": order.updated_at,
            }

            if order.status == "SUCCEEDED" or order.status == "REFUNDED":
                cached = self._by_idempotency.get((order.order_id, order.idempotency_key or "")) if order.idempotency_key else None
                receipt_block = (
                    cached["genui_block"]
                    if cached and isinstance(cached.get("genui_block"), dict) and cached["genui_block"].get("type") == "PaymentReceipt"
                    else self._build_receipt_payload(order)
                )
                readback["genui_block"] = receipt_block
                readback["payment_receipt"] = receipt_block
            elif order.status == "TAKEOVER_PENDING" and order.active_challenge is not None and not order.active_challenge.consumed:
                gate_block = self._build_takeover_gate_payload(
                    order,
                    takeover_nonce=order.active_challenge.takeover_nonce,
                )
                readback["genui_block"] = gate_block
                readback["takeover_gate"] = gate_block
                readback["takeover_nonce"] = order.active_challenge.takeover_nonce
            elif order.status == "UNKNOWN":
                cached = self._by_idempotency.get((order.order_id, order.idempotency_key or "")) if order.idempotency_key else None
                if cached and isinstance(cached.get("genui_block"), dict):
                    readback["genui_block"] = cached["genui_block"]
                readback["reconcile_required"] = True
            elif order.status == "PRICE_CHANGED_RECONFIRM_REQUIRED" and order.previous_amount_minor is not None:
                readback["genui_block"] = self._build_price_alert_payload(
                    order,
                    prev=order.previous_amount_minor,
                    curr=order.amount_minor,
                )
            elif order.status == "QUOTED":
                readback["genui_block"] = self._build_checkout_summary_payload(order)

            return readback

    def _verify_approval(self, order: SandboxOrder, approval: UserTakeoverApproval | None) -> None:
        if approval is None or not isinstance(approval, UserTakeoverApproval):
            raise MGRSE3G12Violation("user_takeover_approval_missing")
        if approval.actor != "user" or not approval.user_authenticated:
            raise MGRSE3G12Violation("model_or_unauthenticated_approval_forbidden")
        if approval.order_id != order.order_id or approval.principal != order.principal:
            raise MGRSE3G12Violation("approval_order_or_principal_mismatch")
        if approval.amount_minor != order.amount_minor or approval.currency != order.currency:
            raise PriceChangeReconfirmRequiredError("approval_amount_stale_reconfirm_required")
        sig_input = f"{order.order_id}:{order.principal}:{approval.takeover_nonce}:{approval.amount_minor}:{order.currency}"
        expected = hmac.new(self._signing_key.encode("utf-8"), sig_input.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(approval.signature, expected):
            raise MGRSE3G12Violation("forged_takeover_approval_signature")

    def execute_payment(
        self,
        order_id: str,
        *,
        principal: str,
        approval: UserTakeoverApproval | None,
        idempotency_key: str,
        actor: str = "user",
        adapter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if actor != "user":
            raise MGRSE3G12Violation(f"actor_forbidden_from_executing_payment:{actor}")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise PaymentSandboxError("idempotency_key_required", code="INVALID_IDEMPOTENCY_KEY")
        idem = idempotency_key.strip()

        with self._lock:
            order = self._require_order(order_id, principal=principal)
            prior = self._by_idempotency.get((order_id, idem))
            if prior is not None:
                if order.status == "UNKNOWN":
                    raise DoubleChargePreventedError("order_unknown_must_reconcile_not_recharge")
                return {
                    **prior,
                    "idempotent_replay": True,
                    "deduplicated": True,
                    "charge_count": order.charge_count,
                }

            if order.status == "UNKNOWN":
                raise DoubleChargePreventedError("order_unknown_must_reconcile_not_recharge")
            if order.status == "SUCCEEDED":
                raise DoubleChargePreventedError("order_already_succeeded")
            if order.price_reconfirm_required:
                raise PriceChangeReconfirmRequiredError("price_change_must_be_reconfirmed")
            if self._clock() >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = self._clock().isoformat()
                self._persist_order(order)
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")

            self._verify_approval(order, approval)

            effect_id = hashlib.sha256(f"{order.order_id}:{idem}".encode("utf-8")).hexdigest()[:24]
            order.effect_id = effect_id
            order.idempotency_key = idem
            order.status = "PROCESSING"
            order.charge_count += 1
            order.updated_at = self._clock().isoformat()
            self._persist_order(order)

            dispatch_req = {
                "order_id": order.order_id,
                "effect_id": effect_id,
                "idempotency_key": idem,
                "provider": order.provider,
                "merchant_id": order.merchant_id,
                "amount_minor": order.amount_minor,
                "currency": order.currency,
                "sandbox_mode": order.sandbox_mode,
            }

            try:
                if adapter is None:
                    adapter_res = {
                        "status": "SUCCEEDED",
                        "provider_tx_id": f"sbx_{order.provider}_{effect_id[:12]}",
                    }
                else:
                    adapter_res = adapter(dispatch_req)
            except (AckLostError, TimeoutError):
                return self._mark_unknown(order, effect_id=effect_id, idempotency_key=idem, reason="ack_lost_or_timeout")

            status = str(adapter_res.get("status", "UNKNOWN")).upper()
            if status == "UNKNOWN":
                return self._mark_unknown(order, effect_id=effect_id, idempotency_key=idem, reason="provider_returned_unknown")
            if status in ("FAILED", "DECLINED"):
                order.status = "FAILED"
                order.updated_at = self._clock().isoformat()
                res = {
                    "status": "FAILED",
                    "order_ref": order.order_id,
                    "effect_id": effect_id,
                    "sandbox_mode": order.sandbox_mode,
                    "deduplicated": False,
                    "charge_count": order.charge_count,
                }
                self._by_idempotency[(order_id, idem)] = res
                self._persist_order(order)
                self._persist_idempotency(order_id, idem, "payment", res)
                return res

            return self._finalize_succeeded(
                order,
                effect_id=effect_id,
                idempotency_key=idem,
                provider_tx_id=str(adapter_res.get("provider_tx_id") or f"sbx_{effect_id[:12]}"),
            )

    def _mark_unknown(self, order: SandboxOrder, *, effect_id: str, idempotency_key: str, reason: str) -> dict[str, Any]:
        order.status = "UNKNOWN"
        order.updated_at = self._clock().isoformat()
        block = sign_commerce_block({
            "type": "PaymentUnknownReconcile",
            "order_ref": order.order_id,
            "effect_id": effect_id,
            "idempotency_key": idempotency_key,
            "provider": order.provider,
            "amount_minor": order.amount_minor,
            "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
            "currency": order.currency,
            "status": "UNKNOWN",
            "reason": reason,
            "reconcile_only": True,
            "never_double_charge": True,
            "sandbox_mode": order.sandbox_mode,
        }, secret_key=self._signing_key)
        res = {
            "status": "UNKNOWN",
            "order_ref": order.order_id,
            "effect_id": effect_id,
            "reconcile_required": True,
            "genui_block": block,
            "idempotent_replay": False,
            "deduplicated": False,
            "charge_count": order.charge_count,
        }
        self._by_idempotency[(order.order_id, idempotency_key)] = res
        self._persist_order(order)
        self._persist_idempotency(order.order_id, idempotency_key, "payment", res)
        self._log("order.ack_unknown", {"order_id": order.order_id, "effect_id": effect_id, "reason": reason})
        return res

    def _finalize_succeeded(
        self,
        order: SandboxOrder,
        *,
        effect_id: str,
        idempotency_key: str,
        provider_tx_id: str,
    ) -> dict[str, Any]:
        order.status = "SUCCEEDED"
        order.provider_tx_id = provider_tx_id
        order.receipt_id = f"rcpt-{effect_id[:12]}"
        order.updated_at = self._clock().isoformat()
        receipt_block = self._build_receipt_payload(order, issued_at=order.updated_at)
        res = {
            "status": "SUCCEEDED",
            "order_ref": order.order_id,
            "receipt_id": order.receipt_id,
            "effect_id": effect_id,
            "provider_tx_id": provider_tx_id,
            "genui_block": receipt_block,
            "idempotent_replay": False,
            "deduplicated": False,
            "charge_count": order.charge_count,
        }
        if order.card_brand:
            res["card_brand"] = order.card_brand
        if order.payment_method_last4:
            res["payment_method_last4"] = order.payment_method_last4
        self._by_idempotency[(order.order_id, idempotency_key)] = res
        self._persist_order(order)
        self._persist_idempotency(order.order_id, idempotency_key, "payment", res)
        self._log("order.succeeded", {
            "order_id": order.order_id,
            "receipt_id": order.receipt_id,
            "effect_id": effect_id,
            "amount_minor": order.amount_minor,
            **({"card_brand": order.card_brand} if order.card_brand else {}),
            **({"payment_method_last4": order.payment_method_last4} if order.payment_method_last4 else {}),
        })
        return res

    def reconcile_unknown_payment(
        self,
        order_id: str,
        *,
        principal: str,
        adapter: Callable[[str, str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Reconcile an UNKNOWN order via provider readback by (order_id, effect_id); never double charges."""
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if order.status != "UNKNOWN" or not order.effect_id:
                raise PaymentSandboxError(f"order_not_in_unknown_state:{order.status}", code="NOT_UNKNOWN")
            if not callable(adapter):
                return {
                    "status": "UNKNOWN",
                    "reconcile_required": True,
                    "reason": "WAIT_PROVIDER_RECONCILE",
                }
            readback = adapter(order.order_id, order.effect_id)
            provider_status = str(readback.get("status", "UNKNOWN")).upper()
            if provider_status == "SUCCEEDED":
                return self._finalize_succeeded(
                    order,
                    effect_id=order.effect_id,
                    idempotency_key=order.idempotency_key or order.effect_id,
                    provider_tx_id=str(readback.get("provider_tx_id") or f"sbx_{order.effect_id[:12]}"),
                )
            if provider_status in ("FAILED", "NOT_FOUND"):
                order.status = "FAILED"
                order.updated_at = self._clock().isoformat()
                res = {
                    "status": "FAILED",
                    "order_ref": order.order_id,
                    "effect_id": order.effect_id,
                    "reconcile_required": False,
                }
                self._persist_order(order)
                if order.idempotency_key:
                    self._by_idempotency[(order.order_id, order.idempotency_key)] = res
                    self._persist_idempotency(order.order_id, order.idempotency_key, "payment", res)
                return res
            return self._mark_unknown(
                order,
                effect_id=order.effect_id,
                idempotency_key=order.idempotency_key or order.effect_id,
                reason="still_unknown_after_reconcile",
            )

    def refund_payment(
        self,
        order_id: str,
        *,
        principal: str,
        approval: UserTakeoverApproval | None,
        idempotency_key: str,
        amount_minor: int | None = None,
        actor: str = "user",
        adapter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if actor != "user":
            raise MGRSE3G12Violation(f"actor_forbidden_from_refund:{actor}")
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if (order_id, idempotency_key) in self._refund_idempotency:
                return {**self._refund_idempotency[(order_id, idempotency_key)], "idempotent_replay": True}
            if order.status != "SUCCEEDED":
                raise PaymentSandboxError(f"cannot_refund_order_in_state:{order.status}", code="INVALID_REFUND_STATE")
            self._verify_approval(order, approval)
            refund_amt = order.amount_minor if amount_minor is None else int(amount_minor)
            if refund_amt <= 0 or order.refunded_minor + refund_amt > order.amount_minor:
                raise PaymentSandboxError("refund_exceeds_captured_amount", code="INVALID_REFUND_AMOUNT")
            if adapter is not None:
                adapter({
                    "order_id": order.order_id,
                    "effect_id": order.effect_id,
                    "amount_minor": refund_amt,
                    "idempotency_key": idempotency_key,
                })
            order.refunded_minor += refund_amt
            if order.refunded_minor == order.amount_minor:
                order.status = "REFUNDED"
            order.updated_at = self._clock().isoformat()
            res = {
                "status": "REFUNDED",
                "order_ref": order.order_id,
                "refunded_minor": refund_amt,
                "total_refunded_minor": order.refunded_minor,
                "idempotent_replay": False,
            }
            self._refund_idempotency[(order_id, idempotency_key)] = res
            self._persist_order(order)
            self._persist_idempotency(order_id, idempotency_key, "refund", res)
            self._log("order.refunded", {"order_id": order.order_id, "refunded_minor": refund_amt})
            return res
