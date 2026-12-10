"""Hosted inference metering, invite-code redemption, and persistent account billing ledger.

Reuses ``assisthub_core.usage.{normalize, pricing, ledger, query}`` over an
injected ``sqlite3.Connection`` (the canonical ``usage_ledger`` table alongside
persistent WAL ``billing_*`` tables on the exact same connection—never a second
conflicting billing database).

Constraints enforced here (BZ01, BZ07–BZ10):
- ``byok`` and ``self_hosted`` modes require zero account, zero invite code,
  and zero central network.
- All commercial balances and tariffs use exact integer micro-units
  (``MICRO_PER_CNY = 1_000_000``) and ``Decimal``; ``float`` monetary values
  raise ``TypeError``, and ``NaN``/``Infinity``/negatives/wrong currency are
  rejected.
- Client-supplied prices or usage counts are rejected in commercial paths.
- Deterministic spend order: expiring promo (earliest expiry first) ->
  non-expiring promo -> paid balance. Refunds are strictly limited to
  ``paid_balance_micro``.
- Pre-flight atomic ``reserve()`` -> normalized/deduped upstream ``usage`` ->
  ``settle_reservation()`` and unused release, or ``release_reservation()`` on
  pre-call cancel/fail. Missing upstream usage remains ``pending_settlement``
  (never ``0``) and blocks unbounded follow-up hosted spend.
- Legacy ``InviteGate``, ``InviteRecord``, ``HostedTariffConfig``,
  ``HostedMeteringService``, ``make_usage_callback``, and
  ``build_hosted_runtime_config`` remain backwards-compatible.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from typing import Any, Callable, Iterator
import uuid

from assisthub_core.usage import ledger, normalize, pricing, query

from .chat_cli import UsageObservation

__all__ = [
    "MICRO_PER_CNY",
    "DEFAULT_CURRENCY",
    "DEFAULT_TARIFF_VERSION",
    "HostedMeteringError",
    "InviteRequiredError",
    "InvalidInviteError",
    "InsufficientBalanceError",
    "AccountNotFoundError",
    "CurrencyMismatchError",
    "PendingSettlementBlockedError",
    "RedemptionCodeError",
    "RedemptionRateLimitError",
    "TariffLossGuardError",
    "TariffNotFoundError",
    "ClientMetricRejectedError",
    "LegacyMigrationError",
    "RefundNotAllowedError",
    "ReservationError",
    "to_decimal",
    "decimal_to_micro",
    "micro_to_decimal",
    "TariffSpec",
    "NormalizedCommercialUsage",
    "normalize_commercial_usage",
    "AccountBillingLedger",
    "InviteRecord",
    "HostedTariffConfig",
    "MeteringResult",
    "InviteGate",
    "HostedMeteringService",
    "make_usage_callback",
    "build_hosted_runtime_config",
]

MICRO_PER_CNY = 1_000_000
DEFAULT_CURRENCY = "CNY"
DEFAULT_TARIFF_VERSION = "tariff_v1_cny_deepseek_flash"
_TOKENS_PER_MILLION = Decimal("1000000")
_MICRO_QUANT = Decimal("0.000001")
_FREE_MODES = frozenset({"byok", "self_hosted"})
_COMMERCIAL_MODES = frozenset({"hosted", "official_t0", "hosted_api"})


class HostedMeteringError(RuntimeError):
    """Base error for hosted inference invite gating and balance settlement."""

    code: str = "HOSTED_METERING_ERROR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class InviteRequiredError(HostedMeteringError):
    """Raised when hosted inference is requested without an invite code."""
    code = "INVITE_REQUIRED"


class InvalidInviteError(HostedMeteringError):
    """Raised when an invite code is unknown, revoked, or exhausted."""
    code = "INVALID_INVITE"


class InsufficientBalanceError(HostedMeteringError):
    """Raised when a hosted balance is <= 0 or below reserve/charge."""
    code = "INSUFFICIENT_BALANCE"


class AccountNotFoundError(HostedMeteringError):
    code = "ACCOUNT_NOT_FOUND"


class CurrencyMismatchError(HostedMeteringError):
    code = "CURRENCY_MISMATCH"


class PendingSettlementBlockedError(HostedMeteringError):
    code = "PENDING_SETTLEMENT_BLOCKED"


class RedemptionCodeError(HostedMeteringError):
    code = "REDEMPTION_CODE_ERROR"


class RedemptionRateLimitError(RedemptionCodeError):
    code = "REDEMPTION_RATE_LIMITED"


class TariffLossGuardError(HostedMeteringError):
    code = "TARIFF_LOSS_GUARD_TRIGGERED"


class TariffNotFoundError(HostedMeteringError):
    code = "TARIFF_NOT_FOUND"


class ClientMetricRejectedError(HostedMeteringError):
    code = "CLIENT_METRIC_REJECTED"


class LegacyMigrationError(HostedMeteringError):
    code = "LEGACY_MIGRATION_ERROR"


class RefundNotAllowedError(HostedMeteringError):
    code = "REFUND_NOT_ALLOWED"


class ReservationError(HostedMeteringError):
    code = "RESERVATION_ERROR"


def _utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now_dt().isoformat()


def _parse_dt(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    raise TypeError(f"unsupported_datetime_value:{type(value).__name__}")


def _resolve_clock(clock: Callable[[], str | datetime] | None) -> tuple[datetime, str]:
    if clock is None:
        dt = _utc_now_dt()
        return dt, dt.isoformat()
    raw = clock()
    dt = _parse_dt(raw)
    return dt, dt.isoformat()


def to_decimal(value: Decimal | int | str, *, field_name: str = "amount") -> Decimal:
    """Strictly convert int/str/Decimal to finite Decimal; reject float/bool/NaN/Inf."""
    if isinstance(value, bool):
        raise TypeError(f"{field_name}_cannot_be_bool")
    if isinstance(value, float):
        raise TypeError(f"{field_name}_cannot_be_float")
    if value is None:
        raise TypeError(f"{field_name}_cannot_be_none")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{field_name}_cannot_be_empty")
        try:
            dec = Decimal(stripped)
        except InvalidOperation as exc:
            raise ValueError(f"{field_name}_invalid_decimal:{value!r}") from exc
    else:
        raise TypeError(f"{field_name}_unsupported_type:{type(value).__name__}")

    if not dec.is_finite():
        raise ValueError(f"{field_name}_must_be_finite")
    return dec


def decimal_to_micro(
    value: Decimal | int | str,
    *,
    allow_zero: bool = True,
    allow_negative: bool = False,
    rounding: str = ROUND_HALF_UP,
    field_name: str = "amount",
) -> int:
    """Convert a strict monetary Decimal/int/str into integer micro-units."""
    dec = to_decimal(value, field_name=field_name)
    if not allow_negative and dec < 0:
        raise ValueError(f"{field_name}_cannot_be_negative")
    if not allow_zero and dec <= 0:
        raise ValueError(f"{field_name}_must_be_positive")
    scaled = dec * Decimal(MICRO_PER_CNY)
    micro = int(scaled.to_integral_value(rounding=rounding))
    if not allow_negative and micro < 0:
        raise ValueError(f"{field_name}_cannot_be_negative")
    if not allow_zero and micro <= 0:
        raise ValueError(f"{field_name}_must_be_positive")
    return micro


def micro_to_decimal(micro: int, *, field_name: str = "amount_micro") -> Decimal:
    """Convert integer micro-units into exact 6-decimal CNY Decimal."""
    if isinstance(micro, bool) or not isinstance(micro, int):
        raise TypeError(f"{field_name}_must_be_int")
    return (Decimal(micro) / Decimal(MICRO_PER_CNY)).quantize(_MICRO_QUANT)


def _hash_redemption_code(code: str, salt: str) -> str:
    normalized = code.strip()
    return hashlib.sha256(f"{salt}:{normalized}".encode("utf-8")).hexdigest()


def _strict_nonneg_int(value: Any, *, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ClientMetricRejectedError(f"{field_name}_must_be_int")
    if value < 0:
        raise ClientMetricRejectedError(f"{field_name}_must_be_nonnegative")
    return value


@dataclass(frozen=True)
class TariffSpec:
    """Versioned server-authoritative tariff in integer micro-CNY per 1M tokens."""

    tariff_version: str
    currency: str
    provider: str
    model: str
    input_cached_per_m_micro: int
    input_uncached_per_m_micro: int
    output_per_m_micro: int
    first_topup_micro: int
    wholesale_peak_cached_per_m_micro: int
    wholesale_peak_uncached_per_m_micro: int
    wholesale_peak_output_per_m_micro: int
    wholesale_offpeak_cached_per_m_micro: int
    wholesale_offpeak_uncached_per_m_micro: int
    wholesale_offpeak_output_per_m_micro: int
    active: bool
    loss_guard_blocked: bool
    effective_at: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "tariff_version": self.tariff_version,
            "currency": self.currency,
            "provider": self.provider,
            "model": self.model,
            "input_cached_per_m": str(micro_to_decimal(self.input_cached_per_m_micro)),
            "input_uncached_per_m": str(micro_to_decimal(self.input_uncached_per_m_micro)),
            "output_per_m": str(micro_to_decimal(self.output_per_m_micro)),
            "first_topup_cny": str(micro_to_decimal(self.first_topup_micro)),
            "input_cached_per_m_micro": self.input_cached_per_m_micro,
            "input_uncached_per_m_micro": self.input_uncached_per_m_micro,
            "output_per_m_micro": self.output_per_m_micro,
            "first_topup_micro": self.first_topup_micro,
            "wholesale_peak": [
                str(micro_to_decimal(self.wholesale_peak_cached_per_m_micro)),
                str(micro_to_decimal(self.wholesale_peak_uncached_per_m_micro)),
                str(micro_to_decimal(self.wholesale_peak_output_per_m_micro)),
            ],
            "wholesale_offpeak": [
                str(micro_to_decimal(self.wholesale_offpeak_cached_per_m_micro)),
                str(micro_to_decimal(self.wholesale_offpeak_uncached_per_m_micro)),
                str(micro_to_decimal(self.wholesale_offpeak_output_per_m_micro)),
            ],
            "active": self.active,
            "loss_guard_blocked": self.loss_guard_blocked,
            "effective_at": self.effective_at,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class NormalizedCommercialUsage:
    """Normalized upstream usage keeping cached/uncached/output/reasoning breakdown."""

    input_tokens: int | None
    cached_input_tokens: int | None
    uncached_input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    complete: bool
    raw_usage: dict[str, Any] | None


def normalize_commercial_usage(raw_usage: dict[str, Any] | None) -> NormalizedCommercialUsage:
    """Normalize upstream usage without treating missing counts as zero or double-counting reasoning."""
    if not raw_usage or not isinstance(raw_usage, dict):
        return NormalizedCommercialUsage(
            input_tokens=None,
            cached_input_tokens=None,
            uncached_input_tokens=None,
            output_tokens=None,
            reasoning_tokens=None,
            complete=False,
            raw_usage=None,
        )

    input_tokens = _strict_nonneg_int(
        raw_usage.get("input_tokens", raw_usage.get("prompt_tokens")),
        field_name="input_tokens",
    )
    output_tokens = _strict_nonneg_int(
        raw_usage.get("output_tokens", raw_usage.get("completion_tokens")),
        field_name="output_tokens",
    )

    cached_raw = raw_usage.get("cached_input_tokens")
    if cached_raw is None:
        cached_raw = raw_usage.get("prompt_cache_hit_tokens")
    if cached_raw is None:
        cached_raw = (raw_usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached_raw is None:
        cached_raw = (raw_usage.get("input_tokens_details") or {}).get("cached_tokens")
    cached_tokens = _strict_nonneg_int(cached_raw, field_name="cached_input_tokens")

    reasoning_raw = (raw_usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    if reasoning_raw is None:
        reasoning_raw = (raw_usage.get("output_tokens_details") or {}).get("reasoning_tokens")
    if reasoning_raw is None:
        reasoning_raw = raw_usage.get("reasoning_tokens")
    reasoning_tokens = _strict_nonneg_int(reasoning_raw, field_name="reasoning_tokens")

    if input_tokens is None or output_tokens is None:
        return NormalizedCommercialUsage(
            input_tokens=input_tokens,
            cached_input_tokens=cached_tokens,
            uncached_input_tokens=None,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            complete=False,
            raw_usage=dict(raw_usage),
        )

    effective_cached = cached_tokens or 0
    if effective_cached > input_tokens:
        raise ClientMetricRejectedError("cached_input_tokens_exceeds_input_tokens")
    if reasoning_tokens is not None and reasoning_tokens > output_tokens:
        # DeepSeek includes reasoning_tokens inside completion_tokens; if a provider
        # emitted reasoning separately outside completion_tokens, reject ambiguity.
        raise ClientMetricRejectedError("reasoning_tokens_exceeds_output_tokens")

    uncached = input_tokens - effective_cached
    return NormalizedCommercialUsage(
        input_tokens=input_tokens,
        cached_input_tokens=effective_cached,
        uncached_input_tokens=uncached,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        complete=True,
        raw_usage=dict(raw_usage),
    )


_BILLING_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS usage_ledger (
  attempt_id          TEXT PRIMARY KEY,
  subsystem           TEXT NOT NULL,
  provider            TEXT NOT NULL,
  requested_model     TEXT,
  response_model      TEXT,
  billing_mode        TEXT NOT NULL,
  request_id          TEXT,
  started_at          TEXT NOT NULL,
  input_tokens        INTEGER,
  cached_input_tokens INTEGER,
  output_tokens       INTEGER,
  cost_usd            REAL,
  cost_status         TEXT NOT NULL CHECK (cost_status IN ('known','estimated','unknown')),
  pricing_version     TEXT,
  raw_usage_json      TEXT,
  CHECK (cost_status <> 'unknown' OR cost_usd IS NULL)
);
CREATE INDEX IF NOT EXISTS usage_ledger_time ON usage_ledger (started_at);

CREATE TABLE IF NOT EXISTS billing_accounts (
  account_id               TEXT PRIMARY KEY,
  currency                 TEXT NOT NULL DEFAULT 'CNY',
  status                   TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','closed')),
  billing_mode             TEXT NOT NULL DEFAULT 'hosted',
  pending_settlement_count INTEGER NOT NULL DEFAULT 0 CHECK (pending_settlement_count >= 0),
  created_at               TEXT NOT NULL,
  updated_at               TEXT NOT NULL,
  metadata_json            TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS billing_buckets (
  bucket_id           TEXT PRIMARY KEY,
  account_id          TEXT NOT NULL REFERENCES billing_accounts(account_id),
  bucket_type         TEXT NOT NULL CHECK (bucket_type IN ('paid','promo')),
  currency            TEXT NOT NULL DEFAULT 'CNY',
  paid_balance_micro  INTEGER NOT NULL DEFAULT 0 CHECK (paid_balance_micro >= 0),
  promo_credit_micro  INTEGER NOT NULL DEFAULT 0 CHECK (promo_credit_micro >= 0),
  reserved_micro      INTEGER NOT NULL DEFAULT 0 CHECK (reserved_micro >= 0),
  expires_at          TEXT,
  source_ref          TEXT,
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL,
  CHECK (
    (bucket_type = 'paid' AND promo_credit_micro = 0 AND reserved_micro <= paid_balance_micro)
    OR (bucket_type = 'promo' AND paid_balance_micro = 0 AND reserved_micro <= promo_credit_micro)
  )
);
CREATE INDEX IF NOT EXISTS billing_buckets_acct ON billing_buckets (account_id, bucket_type, expires_at);

CREATE TABLE IF NOT EXISTS billing_tariffs (
  tariff_version                          TEXT PRIMARY KEY,
  currency                                TEXT NOT NULL,
  provider                                TEXT NOT NULL,
  model                                   TEXT NOT NULL,
  input_cached_per_m_micro                INTEGER NOT NULL CHECK (input_cached_per_m_micro >= 0),
  input_uncached_per_m_micro              INTEGER NOT NULL CHECK (input_uncached_per_m_micro >= 0),
  output_per_m_micro                      INTEGER NOT NULL CHECK (output_per_m_micro >= 0),
  first_topup_micro                       INTEGER NOT NULL CHECK (first_topup_micro >= 0),
  wholesale_peak_cached_per_m_micro       INTEGER NOT NULL CHECK (wholesale_peak_cached_per_m_micro >= 0),
  wholesale_peak_uncached_per_m_micro     INTEGER NOT NULL CHECK (wholesale_peak_uncached_per_m_micro >= 0),
  wholesale_peak_output_per_m_micro       INTEGER NOT NULL CHECK (wholesale_peak_output_per_m_micro >= 0),
  wholesale_offpeak_cached_per_m_micro    INTEGER NOT NULL CHECK (wholesale_offpeak_cached_per_m_micro >= 0),
  wholesale_offpeak_uncached_per_m_micro  INTEGER NOT NULL CHECK (wholesale_offpeak_uncached_per_m_micro >= 0),
  wholesale_offpeak_output_per_m_micro    INTEGER NOT NULL CHECK (wholesale_offpeak_output_per_m_micro >= 0),
  active                                  INTEGER NOT NULL DEFAULT 1,
  loss_guard_blocked                      INTEGER NOT NULL DEFAULT 0,
  effective_at                            TEXT NOT NULL,
  created_at                              TEXT NOT NULL,
  metadata_json                           TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS billing_reservations (
  reservation_id   TEXT PRIMARY KEY,
  account_id       TEXT NOT NULL REFERENCES billing_accounts(account_id),
  session_id       TEXT,
  task_id          TEXT,
  attempt_id       TEXT,
  idempotency_key  TEXT UNIQUE NOT NULL,
  currency         TEXT NOT NULL,
  tariff_version   TEXT NOT NULL REFERENCES billing_tariffs(tariff_version),
  route            TEXT NOT NULL,
  reserved_micro   INTEGER NOT NULL CHECK (reserved_micro >= 0),
  settled_micro    INTEGER NOT NULL DEFAULT 0 CHECK (settled_micro >= 0),
  released_micro   INTEGER NOT NULL DEFAULT 0 CHECK (released_micro >= 0),
  status           TEXT NOT NULL CHECK (status IN ('reserved','settled','released','pending_settlement')),
  allocation_json  TEXT NOT NULL,
  reason           TEXT,
  created_at       TEXT NOT NULL,
  updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS billing_res_acct ON billing_reservations (account_id, status);

CREATE TABLE IF NOT EXISTS billing_ledger_entries (
  entry_id             TEXT PRIMARY KEY,
  account_id           TEXT NOT NULL REFERENCES billing_accounts(account_id),
  idempotency_key      TEXT UNIQUE NOT NULL,
  entry_type           TEXT NOT NULL CHECK (entry_type IN (
    'topup','promo_grant','redemption','legacy_migration',
    'reserve','settle','release','refund','pending_settlement','adjustment'
  )),
  currency             TEXT NOT NULL,
  delta_micro          INTEGER NOT NULL,
  paid_delta_micro     INTEGER NOT NULL DEFAULT 0,
  promo_delta_micro    INTEGER NOT NULL DEFAULT 0,
  balance_after_micro  INTEGER NOT NULL CHECK (balance_after_micro >= 0),
  reservation_id       TEXT,
  usage_attempt_id     TEXT,
  provider_request_id  TEXT,
  tariff_version       TEXT,
  order_id             TEXT,
  metadata_json        TEXT NOT NULL DEFAULT '{}',
  created_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS billing_ledger_acct ON billing_ledger_entries (account_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS billing_ledger_provider_req
  ON billing_ledger_entries (provider_request_id)
  WHERE provider_request_id IS NOT NULL AND entry_type = 'settle';

CREATE TABLE IF NOT EXISTS redemption_codes (
  code_id          TEXT PRIMARY KEY,
  code_hash        TEXT UNIQUE NOT NULL,
  salt             TEXT NOT NULL,
  currency         TEXT NOT NULL DEFAULT 'CNY',
  credit_micro     INTEGER NOT NULL CHECK (credit_micro > 0),
  max_uses         INTEGER NOT NULL CHECK (max_uses > 0),
  used_count       INTEGER NOT NULL DEFAULT 0 CHECK (used_count >= 0),
  expires_at       TEXT,
  promo_expires_at TEXT,
  revoked          INTEGER NOT NULL DEFAULT 0,
  rate_limit_count INTEGER NOT NULL DEFAULT 0 CHECK (rate_limit_count >= 0),
  label            TEXT NOT NULL DEFAULT '',
  environment      TEXT NOT NULL DEFAULT 'sandbox',
  created_by       TEXT NOT NULL DEFAULT 'system',
  created_at       TEXT NOT NULL,
  revoked_at       TEXT
);

CREATE TABLE IF NOT EXISTS redemption_rate_limits (
  account_id        TEXT PRIMARY KEY,
  failed_attempts   INTEGER NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
  window_started_at TEXT NOT NULL,
  locked_until      TEXT
);

CREATE TABLE IF NOT EXISTS redemption_claims (
  claim_id        TEXT PRIMARY KEY,
  code_id         TEXT NOT NULL REFERENCES redemption_codes(code_id),
  account_id      TEXT NOT NULL REFERENCES billing_accounts(account_id),
  credit_micro    INTEGER NOT NULL CHECK (credit_micro > 0),
  bucket_id       TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  claimed_at      TEXT NOT NULL,
  UNIQUE (code_id, account_id)
);

CREATE TABLE IF NOT EXISTS billing_orders (
  order_id           TEXT PRIMARY KEY,
  account_id         TEXT NOT NULL REFERENCES billing_accounts(account_id),
  order_type         TEXT NOT NULL DEFAULT 'topup',
  environment        TEXT NOT NULL DEFAULT 'sandbox',
  provider           TEXT NOT NULL,
  currency           TEXT NOT NULL,
  amount_micro       INTEGER NOT NULL CHECK (amount_micro > 0),
  refunded_micro     INTEGER NOT NULL DEFAULT 0 CHECK (refunded_micro >= 0),
  status             TEXT NOT NULL,
  idempotency_key    TEXT UNIQUE,
  provider_order_ref TEXT,
  checkout_ref       TEXT,
  receipt_id         TEXT,
  confirmed_at       TEXT,
  expires_at         TEXT,
  settled_at         TEXT,
  metadata_json      TEXT NOT NULL DEFAULT '{}',
  created_at         TEXT NOT NULL,
  updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS billing_orders_acct ON billing_orders (account_id, status);

CREATE TABLE IF NOT EXISTS commercial_audit_log (
  audit_id        TEXT PRIMARY KEY,
  actor           TEXT NOT NULL,
  role            TEXT NOT NULL,
  action          TEXT NOT NULL,
  target_type     TEXT NOT NULL,
  target_id       TEXT NOT NULL,
  environment     TEXT NOT NULL DEFAULT 'sandbox',
  idempotency_key TEXT,
  details_json    TEXT NOT NULL DEFAULT '{}',
  created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS commercial_audit_time ON commercial_audit_log (created_at);
"""


class AccountBillingLedger:
    """Persistent WAL SQLite commercial billing ledger over the shared Core connection."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        clock: Callable[[], str | datetime] | None = None,
        default_environment: str = "sandbox",
        max_open_pending_settlements: int = 0,
        redemption_max_failures: int = 5,
        redemption_lockout_seconds: int = 300,
    ):
        if not isinstance(conn, sqlite3.Connection):
            raise TypeError("conn must be an injected sqlite3.Connection")
        self.conn = conn
        self._clock = clock
        self.default_environment = default_environment
        self.max_open_pending_settlements = max_open_pending_settlements
        self.redemption_max_failures = redemption_max_failures
        self.redemption_lockout_seconds = redemption_lockout_seconds
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._init_schema()

    def _now(self) -> tuple[datetime, str]:
        return _resolve_clock(self._clock)

    @contextmanager
    def _write_tx(self) -> Iterator[None]:
        with self._lock:
            is_outer = self._tx_depth == 0
            started_here = False
            if is_outer and not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
                started_here = True
            self._tx_depth += 1
            try:
                yield
            except BaseException:
                self._tx_depth -= 1
                if started_here and self.conn.in_transaction:
                    self.conn.rollback()
                raise
            else:
                self._tx_depth -= 1
                if is_outer and self.conn.in_transaction:
                    self.conn.commit()

    def _init_schema(self) -> None:
        with self._lock:
            if not self.conn.in_transaction:
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(_BILLING_SCHEMA_SQL)
            self._seed_default_tariff_locked()
            if self.conn.in_transaction:
                self.conn.commit()

    def _seed_default_tariff_locked(self) -> None:
        existing = self.conn.execute(
            "SELECT 1 FROM billing_tariffs WHERE tariff_version = ?",
            (DEFAULT_TARIFF_VERSION,),
        ).fetchone()
        if existing is not None:
            return
        _, now_iso = self._now()
        self.conn.execute(
            """
            INSERT INTO billing_tariffs (
              tariff_version, currency, provider, model,
              input_cached_per_m_micro, input_uncached_per_m_micro, output_per_m_micro,
              first_topup_micro,
              wholesale_peak_cached_per_m_micro, wholesale_peak_uncached_per_m_micro, wholesale_peak_output_per_m_micro,
              wholesale_offpeak_cached_per_m_micro, wholesale_offpeak_uncached_per_m_micro, wholesale_offpeak_output_per_m_micro,
              active, loss_guard_blocked, effective_at, created_at, metadata_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                DEFAULT_TARIFF_VERSION,
                DEFAULT_CURRENCY,
                "deepseek",
                "deepseek-flash",
                decimal_to_micro(Decimal("0.05")),
                decimal_to_micro(Decimal("2.50")),
                decimal_to_micro(Decimal("10.00")),
                decimal_to_micro(Decimal("10.00")),
                decimal_to_micro(Decimal("0.04")),
                decimal_to_micro(Decimal("2.00")),
                decimal_to_micro(Decimal("8.00")),
                decimal_to_micro(Decimal("0.02")),
                decimal_to_micro(Decimal("1.00")),
                decimal_to_micro(Decimal("4.00")),
                1,
                0,
                now_iso,
                now_iso,
                json.dumps({"note": "v18_initial_deepseek_flash_cny"}, sort_keys=True),
            ),
        )

    def write_audit(
        self,
        *,
        actor: str,
        role: str,
        action: str,
        target_type: str,
        target_id: str,
        environment: str | None = None,
        idempotency_key: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> str:
        audit_id = f"aud-{uuid.uuid4().hex[:16]}"
        _, now_iso = self._now()
        with self._write_tx():
            self.conn.execute(
                """
                INSERT INTO commercial_audit_log (
                  audit_id, actor, role, action, target_type, target_id,
                  environment, idempotency_key, details_json, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    audit_id,
                    actor,
                    role,
                    action,
                    target_type,
                    target_id,
                    environment or self.default_environment,
                    idempotency_key,
                    json.dumps(details or {}, sort_keys=True, ensure_ascii=False, default=str),
                    now_iso,
                ),
            )
        return audit_id

    def _tariff_from_row(self, row: tuple[Any, ...]) -> TariffSpec:
        return TariffSpec(
            tariff_version=row[0],
            currency=row[1],
            provider=row[2],
            model=row[3],
            input_cached_per_m_micro=int(row[4]),
            input_uncached_per_m_micro=int(row[5]),
            output_per_m_micro=int(row[6]),
            first_topup_micro=int(row[7]),
            wholesale_peak_cached_per_m_micro=int(row[8]),
            wholesale_peak_uncached_per_m_micro=int(row[9]),
            wholesale_peak_output_per_m_micro=int(row[10]),
            wholesale_offpeak_cached_per_m_micro=int(row[11]),
            wholesale_offpeak_uncached_per_m_micro=int(row[12]),
            wholesale_offpeak_output_per_m_micro=int(row[13]),
            active=bool(row[14]),
            loss_guard_blocked=bool(row[15]),
            effective_at=row[16],
            created_at=row[17],
        )

    def get_tariff(self, tariff_version: str = DEFAULT_TARIFF_VERSION) -> TariffSpec:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT tariff_version, currency, provider, model,
                       input_cached_per_m_micro, input_uncached_per_m_micro, output_per_m_micro,
                       first_topup_micro,
                       wholesale_peak_cached_per_m_micro, wholesale_peak_uncached_per_m_micro, wholesale_peak_output_per_m_micro,
                       wholesale_offpeak_cached_per_m_micro, wholesale_offpeak_uncached_per_m_micro, wholesale_offpeak_output_per_m_micro,
                       active, loss_guard_blocked, effective_at, created_at
                FROM billing_tariffs WHERE tariff_version = ?
                """,
                (tariff_version,),
            ).fetchone()
            if row is None:
                raise TariffNotFoundError(f"unknown_tariff:{tariff_version}")
            return self._tariff_from_row(row)

    def check_tariff_loss_guard(
        self,
        tariff_version: str = DEFAULT_TARIFF_VERSION,
        *,
        wholesale_peak: tuple[Decimal, Decimal, Decimal] | None = None,
        wholesale_offpeak: tuple[Decimal, Decimal, Decimal] | None = None,
        actor: str = "system",
        environment: str | None = None,
    ) -> dict[str, Any]:
        with self._write_tx():
            tariff = self.get_tariff(tariff_version)
            if wholesale_peak is not None:
                peak_tuple = (
                    decimal_to_micro(wholesale_peak[0], field_name="wholesale_peak_cached"),
                    decimal_to_micro(wholesale_peak[1], field_name="wholesale_peak_uncached"),
                    decimal_to_micro(wholesale_peak[2], field_name="wholesale_peak_output"),
                )
            else:
                peak_tuple = (
                    tariff.wholesale_peak_cached_per_m_micro,
                    tariff.wholesale_peak_uncached_per_m_micro,
                    tariff.wholesale_peak_output_per_m_micro,
                )
            if wholesale_offpeak is not None:
                offpeak_tuple = (
                    decimal_to_micro(wholesale_offpeak[0], field_name="wholesale_offpeak_cached"),
                    decimal_to_micro(wholesale_offpeak[1], field_name="wholesale_offpeak_uncached"),
                    decimal_to_micro(wholesale_offpeak[2], field_name="wholesale_offpeak_output"),
                )
            else:
                offpeak_tuple = (
                    tariff.wholesale_offpeak_cached_per_m_micro,
                    tariff.wholesale_offpeak_uncached_per_m_micro,
                    tariff.wholesale_offpeak_output_per_m_micro,
                )

            violations: list[str] = []
            if tariff.input_cached_per_m_micro < peak_tuple[0]:
                violations.append("input_cached_below_wholesale_peak")
            if tariff.input_uncached_per_m_micro < peak_tuple[1]:
                violations.append("input_uncached_below_wholesale_peak")
            if tariff.output_per_m_micro < peak_tuple[2]:
                violations.append("output_below_wholesale_peak")
            if tariff.input_cached_per_m_micro < offpeak_tuple[0]:
                violations.append("input_cached_below_wholesale_offpeak")
            if tariff.input_uncached_per_m_micro < offpeak_tuple[1]:
                violations.append("input_uncached_below_wholesale_offpeak")
            if tariff.output_per_m_micro < offpeak_tuple[2]:
                violations.append("output_below_wholesale_offpeak")

            loss_risk = len(violations) > 0
            if wholesale_peak is not None or wholesale_offpeak is not None or loss_risk != tariff.loss_guard_blocked:
                self.conn.execute(
                    """
                    UPDATE billing_tariffs
                    SET wholesale_peak_cached_per_m_micro = ?,
                        wholesale_peak_uncached_per_m_micro = ?,
                        wholesale_peak_output_per_m_micro = ?,
                        wholesale_offpeak_cached_per_m_micro = ?,
                        wholesale_offpeak_uncached_per_m_micro = ?,
                        wholesale_offpeak_output_per_m_micro = ?,
                        loss_guard_blocked = ?
                    WHERE tariff_version = ?
                    """,
                    (
                        peak_tuple[0], peak_tuple[1], peak_tuple[2],
                        offpeak_tuple[0], offpeak_tuple[1], offpeak_tuple[2],
                        1 if loss_risk else 0,
                        tariff_version,
                    ),
                )
            if loss_risk:
                self.write_audit(
                    actor=actor,
                    role="billing_admin" if actor != "system" else "system",
                    action="tariff_loss_guard_alert",
                    target_type="tariff",
                    target_id=tariff_version,
                    environment=environment,
                    details={"violations": violations},
                )
            return {
                "tariff_version": tariff_version,
                "loss_risk": loss_risk,
                "loss_guard_blocked": loss_risk,
                "violations": violations,
            }

    def publish_tariff(
        self,
        *,
        tariff_version: str,
        currency: str = DEFAULT_CURRENCY,
        provider: str = "deepseek",
        model: str = "deepseek-flash",
        input_cached_per_m: Decimal | int | str,
        input_uncached_per_m: Decimal | int | str,
        output_per_m: Decimal | int | str,
        first_topup_cny: Decimal | int | str = Decimal("10.00"),
        wholesale_peak: tuple[Decimal | int | str, Decimal | int | str, Decimal | int | str] = (
            Decimal("0.04"), Decimal("2.00"), Decimal("8.00")
        ),
        wholesale_offpeak: tuple[Decimal | int | str, Decimal | int | str, Decimal | int | str] = (
            Decimal("0.02"), Decimal("1.00"), Decimal("4.00")
        ),
        effective_at: str | None = None,
        actor: str = "billing_admin",
        environment: str | None = None,
        allow_below_cost: bool = False,
        idempotency_key: str | None = None,
    ) -> TariffSpec:
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        c_micro = decimal_to_micro(input_cached_per_m, field_name="input_cached_per_m")
        u_micro = decimal_to_micro(input_uncached_per_m, field_name="input_uncached_per_m")
        o_micro = decimal_to_micro(output_per_m, field_name="output_per_m")
        ft_micro = decimal_to_micro(first_topup_cny, field_name="first_topup_cny")
        wp = tuple(decimal_to_micro(x, field_name="wholesale_peak") for x in wholesale_peak)
        wo = tuple(decimal_to_micro(x, field_name="wholesale_offpeak") for x in wholesale_offpeak)

        below_cost = c_micro < wp[0] or u_micro < wp[1] or o_micro < wp[2]
        if below_cost and not allow_below_cost:
            raise TariffLossGuardError(
                f"retail_tariff_below_wholesale_peak:{tariff_version}"
            )

        with self._write_tx():
            existing = self.conn.execute(
                "SELECT tariff_version FROM billing_tariffs WHERE tariff_version = ?",
                (tariff_version,),
            ).fetchone()
            if existing is not None:
                return self.get_tariff(tariff_version)
            _, now_iso = self._now()
            eff = effective_at or now_iso
            self.conn.execute(
                """
                INSERT INTO billing_tariffs (
                  tariff_version, currency, provider, model,
                  input_cached_per_m_micro, input_uncached_per_m_micro, output_per_m_micro,
                  first_topup_micro,
                  wholesale_peak_cached_per_m_micro, wholesale_peak_uncached_per_m_micro, wholesale_peak_output_per_m_micro,
                  wholesale_offpeak_cached_per_m_micro, wholesale_offpeak_uncached_per_m_micro, wholesale_offpeak_output_per_m_micro,
                  active, loss_guard_blocked, effective_at, created_at, metadata_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    tariff_version, currency, provider, model,
                    c_micro, u_micro, o_micro, ft_micro,
                    wp[0], wp[1], wp[2],
                    wo[0], wo[1], wo[2],
                    1, 1 if below_cost else 0, eff, now_iso,
                    json.dumps({"actor": actor}, sort_keys=True),
                ),
            )
            self.write_audit(
                actor=actor,
                role="billing_admin",
                action="tariff_published",
                target_type="tariff",
                target_id=tariff_version,
                environment=environment,
                idempotency_key=idempotency_key,
                details={"currency": currency, "model": model, "loss_guard_blocked": below_cost},
            )
            return self.get_tariff(tariff_version)

    def calculate_usage_cost_micro(
        self,
        *,
        input_tokens: int,
        cached_input_tokens: int,
        output_tokens: int,
        tariff_version: str = DEFAULT_TARIFF_VERSION,
        rounding: str = ROUND_HALF_UP,
    ) -> tuple[int, dict[str, Any]]:
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (input_tokens, cached_input_tokens, output_tokens)):
            raise ClientMetricRejectedError("token_counts_must_be_nonnegative_ints")
        if cached_input_tokens > input_tokens:
            raise ClientMetricRejectedError("cached_input_tokens_exceeds_input_tokens")

        tariff = self.get_tariff(tariff_version)
        uncached = input_tokens - cached_input_tokens

        cached_cny = (Decimal(cached_input_tokens) * micro_to_decimal(tariff.input_cached_per_m_micro)) / _TOKENS_PER_MILLION
        uncached_cny = (Decimal(uncached) * micro_to_decimal(tariff.input_uncached_per_m_micro)) / _TOKENS_PER_MILLION
        output_cny = (Decimal(output_tokens) * micro_to_decimal(tariff.output_per_m_micro)) / _TOKENS_PER_MILLION
        total_cny = cached_cny + uncached_cny + output_cny
        cost_micro = decimal_to_micro(total_cny, rounding=rounding, field_name="calculated_cost")
        return cost_micro, {
            "tariff_version": tariff.tariff_version,
            "currency": tariff.currency,
            "input_tokens": input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "uncached_input_tokens": uncached,
            "output_tokens": output_tokens,
            "cost_cny": str(micro_to_decimal(cost_micro)),
            "cost_micro": cost_micro,
        }

    def estimate_max_cost_micro(
        self,
        *,
        input_tokens: int,
        max_output_tokens: int,
        cached_input_tokens: int = 0,
        tariff_version: str = DEFAULT_TARIFF_VERSION,
    ) -> int:
        cost_micro, _ = self.calculate_usage_cost_micro(
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=max_output_tokens,
            tariff_version=tariff_version,
            rounding=ROUND_CEILING,
        )
        return cost_micro

    def ensure_account(
        self,
        account_id: str,
        *,
        currency: str = DEFAULT_CURRENCY,
        billing_mode: str = "hosted",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(account_id, str) or not account_id.strip():
            raise ValueError("account_id_required")
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        aid = account_id.strip()
        with self._write_tx():
            row = self.conn.execute(
                "SELECT account_id, currency, status, billing_mode, pending_settlement_count, created_at, updated_at "
                "FROM billing_accounts WHERE account_id = ?",
                (aid,),
            ).fetchone()
            if row is not None:
                if row[1] != currency:
                    raise CurrencyMismatchError(f"account_currency_mismatch:{row[1]}!={currency}")
                return self.get_balance_summary(aid)
            _, now_iso = self._now()
            self.conn.execute(
                "INSERT INTO billing_accounts (account_id, currency, status, billing_mode, pending_settlement_count, created_at, updated_at, metadata_json) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    aid,
                    currency,
                    "active",
                    billing_mode,
                    0,
                    now_iso,
                    now_iso,
                    json.dumps(metadata or {}, sort_keys=True, ensure_ascii=False),
                ),
            )
            return self.get_balance_summary(aid)

    def _require_account_locked(self, account_id: str, *, currency: str | None = None) -> tuple[Any, ...]:
        row = self.conn.execute(
            "SELECT account_id, currency, status, billing_mode, pending_settlement_count, created_at, updated_at "
            "FROM billing_accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if row is None:
            raise AccountNotFoundError(f"unknown_billing_account:{account_id}")
        if currency is not None and row[1] != currency:
            raise CurrencyMismatchError(f"account_currency_mismatch:{row[1]}!={currency}")
        return row

    def get_balance_summary(self, account_id: str) -> dict[str, Any]:
        with self._lock:
            acct = self._require_account_locked(account_id)
            now_dt, _ = self._now()
            rows = self.conn.execute(
                "SELECT bucket_id, bucket_type, paid_balance_micro, promo_credit_micro, reserved_micro, expires_at "
                "FROM billing_buckets WHERE account_id = ?",
                (account_id,),
            ).fetchall()

            paid_total = 0
            paid_reserved = 0
            expiring_promo_total = 0
            expiring_promo_reserved = 0
            non_expiring_promo_total = 0
            non_expiring_promo_reserved = 0
            expired_promo_total = 0

            for _bid, btype, paid_m, promo_m, res_m, exp_at in rows:
                if btype == "paid":
                    paid_total += int(paid_m)
                    paid_reserved += int(res_m)
                else:
                    if exp_at is not None and _parse_dt(exp_at) <= now_dt:
                        expired_promo_total += int(promo_m)
                    elif exp_at is not None:
                        expiring_promo_total += int(promo_m)
                        expiring_promo_reserved += int(res_m)
                    else:
                        non_expiring_promo_total += int(promo_m)
                        non_expiring_promo_reserved += int(res_m)

            promo_active = expiring_promo_total + non_expiring_promo_total
            reserved_total = paid_reserved + expiring_promo_reserved + non_expiring_promo_reserved
            paid_avail = paid_total - paid_reserved
            promo_avail = promo_active - (expiring_promo_reserved + non_expiring_promo_reserved)
            avail_total = paid_avail + promo_avail

            return {
                "account_id": acct[0],
                "currency": acct[1],
                "status": acct[2],
                "billing_mode": acct[3],
                "pending_settlement_count": int(acct[4]),
                "paid_balance_micro": paid_total,
                "promo_credit_micro": promo_active,
                "expiring_promo_micro": expiring_promo_total,
                "non_expiring_promo_micro": non_expiring_promo_total,
                "expired_promo_micro": expired_promo_total,
                "reserved_micro": reserved_total,
                "paid_available_micro": paid_avail,
                "promo_available_micro": promo_avail,
                "available_micro": avail_total,
                "paid_balance_cny": str(micro_to_decimal(paid_total)),
                "promo_credit_cny": str(micro_to_decimal(promo_active)),
                "reserved_cny": str(micro_to_decimal(reserved_total)),
                "available_cny": str(micro_to_decimal(avail_total)),
                "created_at": acct[5],
                "updated_at": acct[6],
            }

    def _insert_ledger_entry_locked(
        self,
        *,
        account_id: str,
        idempotency_key: str,
        entry_type: str,
        currency: str,
        delta_micro: int,
        paid_delta_micro: int,
        promo_delta_micro: int,
        reservation_id: str | None = None,
        usage_attempt_id: str | None = None,
        provider_request_id: str | None = None,
        tariff_version: str | None = None,
        order_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        summary = self.get_balance_summary(account_id)
        bal_after = summary["paid_balance_micro"] + summary["promo_credit_micro"]
        entry_id = f"ble-{uuid.uuid4().hex[:16]}"
        _, now_iso = self._now()
        self.conn.execute(
            """
            INSERT INTO billing_ledger_entries (
              entry_id, account_id, idempotency_key, entry_type, currency,
              delta_micro, paid_delta_micro, promo_delta_micro, balance_after_micro,
              reservation_id, usage_attempt_id, provider_request_id, tariff_version,
              order_id, metadata_json, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                entry_id,
                account_id,
                idempotency_key,
                entry_type,
                currency,
                delta_micro,
                paid_delta_micro,
                promo_delta_micro,
                bal_after,
                reservation_id,
                usage_attempt_id,
                provider_request_id,
                tariff_version,
                order_id,
                json.dumps(metadata or {}, sort_keys=True, ensure_ascii=False, default=str),
                now_iso,
            ),
        )
        return {
            "entry_id": entry_id,
            "account_id": account_id,
            "idempotency_key": idempotency_key,
            "entry_type": entry_type,
            "currency": currency,
            "delta_micro": delta_micro,
            "paid_delta_micro": paid_delta_micro,
            "promo_delta_micro": promo_delta_micro,
            "balance_after_micro": bal_after,
            "created_at": now_iso,
        }

    def _get_existing_entry_locked(self, idempotency_key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT entry_id, account_id, idempotency_key, entry_type, currency,
                   delta_micro, paid_delta_micro, promo_delta_micro, balance_after_micro, created_at
            FROM billing_ledger_entries WHERE idempotency_key = ?
            """,
            (idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        return {
            "entry_id": row[0],
            "account_id": row[1],
            "idempotency_key": row[2],
            "entry_type": row[3],
            "currency": row[4],
            "delta_micro": int(row[5]),
            "paid_delta_micro": int(row[6]),
            "promo_delta_micro": int(row[7]),
            "balance_after_micro": int(row[8]),
            "created_at": row[9],
            "idempotent_replay": True,
        }

    def credit_paid(
        self,
        account_id: str,
        amount_cny: Decimal | int | str,
        *,
        currency: str = DEFAULT_CURRENCY,
        idempotency_key: str,
        order_id: str | None = None,
        source_ref: str | None = None,
        actor: str = "system",
        environment: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not idempotency_key or not isinstance(idempotency_key, str):
            raise ValueError("idempotency_key_required")
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        amount_micro = decimal_to_micro(amount_cny, allow_zero=False, field_name="amount_cny")

        with self._write_tx():
            existing = self._get_existing_entry_locked(idempotency_key)
            if existing is not None:
                if existing["account_id"] != account_id:
                    raise PermissionError("cross_account_idempotency_key_conflict")
                return {**existing, "balance": self.get_balance_summary(account_id)}

            self.ensure_account(account_id, currency=currency)
            _, now_iso = self._now()
            paid_row = self.conn.execute(
                "SELECT bucket_id FROM billing_buckets WHERE account_id = ? AND bucket_type = 'paid' LIMIT 1",
                (account_id,),
            ).fetchone()
            if paid_row is None:
                bucket_id = f"bkt-paid-{uuid.uuid4().hex[:12]}"
                self.conn.execute(
                    """
                    INSERT INTO billing_buckets (
                      bucket_id, account_id, bucket_type, currency,
                      paid_balance_micro, promo_credit_micro, reserved_micro,
                      expires_at, source_ref, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (bucket_id, account_id, "paid", currency, amount_micro, 0, 0, None, source_ref, now_iso, now_iso),
                )
            else:
                bucket_id = paid_row[0]
                self.conn.execute(
                    "UPDATE billing_buckets SET paid_balance_micro = paid_balance_micro + ?, updated_at = ? WHERE bucket_id = ?",
                    (amount_micro, now_iso, bucket_id),
                )

            entry = self._insert_ledger_entry_locked(
                account_id=account_id,
                idempotency_key=idempotency_key,
                entry_type="topup",
                currency=currency,
                delta_micro=amount_micro,
                paid_delta_micro=amount_micro,
                promo_delta_micro=0,
                order_id=order_id,
                metadata=metadata,
            )
            self.write_audit(
                actor=actor,
                role="system" if actor == "system" else "billing_admin",
                action="credit_paid_balance",
                target_type="account",
                target_id=account_id,
                environment=environment,
                idempotency_key=idempotency_key,
                details={"amount_micro": amount_micro, "order_id": order_id, "bucket_id": bucket_id},
            )
            return {**entry, "idempotent_replay": False, "bucket_id": bucket_id, "balance": self.get_balance_summary(account_id)}

    def grant_promo_credit(
        self,
        account_id: str,
        amount_cny: Decimal | int | str,
        *,
        currency: str = DEFAULT_CURRENCY,
        expires_at: str | None = None,
        idempotency_key: str,
        entry_type: str = "promo_grant",
        source_ref: str | None = None,
        actor: str = "billing_admin",
        reason: str = "",
        environment: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not idempotency_key or not isinstance(idempotency_key, str):
            raise ValueError("idempotency_key_required")
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        if entry_type not in ("promo_grant", "redemption", "legacy_migration"):
            raise ValueError(f"invalid_promo_entry_type:{entry_type}")
        amount_micro = decimal_to_micro(amount_cny, allow_zero=False, field_name="amount_cny")
        if expires_at is not None:
            _parse_dt(expires_at)

        with self._write_tx():
            existing = self._get_existing_entry_locked(idempotency_key)
            if existing is not None:
                if existing["account_id"] != account_id:
                    raise PermissionError("cross_account_idempotency_key_conflict")
                return {**existing, "balance": self.get_balance_summary(account_id)}

            self.ensure_account(account_id, currency=currency)
            _, now_iso = self._now()
            bucket_id = f"bkt-promo-{uuid.uuid4().hex[:12]}"
            self.conn.execute(
                """
                INSERT INTO billing_buckets (
                  bucket_id, account_id, bucket_type, currency,
                  paid_balance_micro, promo_credit_micro, reserved_micro,
                  expires_at, source_ref, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (bucket_id, account_id, "promo", currency, 0, amount_micro, 0, expires_at, source_ref, now_iso, now_iso),
            )
            entry = self._insert_ledger_entry_locked(
                account_id=account_id,
                idempotency_key=idempotency_key,
                entry_type=entry_type,
                currency=currency,
                delta_micro=amount_micro,
                paid_delta_micro=0,
                promo_delta_micro=amount_micro,
                metadata={**(metadata or {}), "reason": reason, "expires_at": expires_at, "bucket_id": bucket_id},
            )
            self.write_audit(
                actor=actor,
                role="billing_admin" if actor != "system" else "system",
                action=f"grant_{entry_type}",
                target_type="account",
                target_id=account_id,
                environment=environment,
                idempotency_key=idempotency_key,
                details={"amount_micro": amount_micro, "expires_at": expires_at, "reason": reason, "bucket_id": bucket_id},
            )
            return {**entry, "idempotent_replay": False, "bucket_id": bucket_id, "balance": self.get_balance_summary(account_id)}

    def debit_paid_for_refund(
        self,
        account_id: str,
        amount_cny: Decimal | int | str,
        *,
        currency: str = DEFAULT_CURRENCY,
        idempotency_key: str,
        order_id: str | None = None,
        actor: str = "billing_admin",
        reason: str = "refund",
        environment: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not idempotency_key or not isinstance(idempotency_key, str):
            raise ValueError("idempotency_key_required")
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        amount_micro = decimal_to_micro(amount_cny, allow_zero=False, field_name="refund_amount_cny")

        with self._write_tx():
            existing = self._get_existing_entry_locked(idempotency_key)
            if existing is not None:
                if existing["account_id"] != account_id:
                    raise PermissionError("cross_account_idempotency_key_conflict")
                return {**existing, "balance": self.get_balance_summary(account_id)}

            self._require_account_locked(account_id, currency=currency)
            summary = self.get_balance_summary(account_id)
            if summary["paid_available_micro"] < amount_micro:
                raise RefundNotAllowedError(
                    f"refund_exceeds_available_paid_balance:{summary['paid_available_micro']}<{amount_micro}"
                )

            _, now_iso = self._now()
            paid_rows = self.conn.execute(
                "SELECT bucket_id, paid_balance_micro, reserved_micro FROM billing_buckets "
                "WHERE account_id = ? AND bucket_type = 'paid' ORDER BY created_at ASC",
                (account_id,),
            ).fetchall()
            remaining = amount_micro
            for bid, paid_m, res_m in paid_rows:
                avail = int(paid_m) - int(res_m)
                if avail <= 0:
                    continue
                take = min(remaining, avail)
                cur = self.conn.execute(
                    "UPDATE billing_buckets SET paid_balance_micro = paid_balance_micro - ?, updated_at = ? "
                    "WHERE bucket_id = ? AND (paid_balance_micro - reserved_micro) >= ?",
                    (take, now_iso, bid, take),
                )
                if cur.rowcount != 1:
                    raise RefundNotAllowedError("concurrent_paid_balance_conflict")
                remaining -= take
                if remaining == 0:
                    break
            if remaining > 0:
                raise RefundNotAllowedError("insufficient_paid_balance_for_refund")

            entry = self._insert_ledger_entry_locked(
                account_id=account_id,
                idempotency_key=idempotency_key,
                entry_type="refund",
                currency=currency,
                delta_micro=-amount_micro,
                paid_delta_micro=-amount_micro,
                promo_delta_micro=0,
                order_id=order_id,
                metadata={**(metadata or {}), "reason": reason},
            )
            self.write_audit(
                actor=actor,
                role="billing_admin" if actor != "system" else "system",
                action="refund_paid_balance",
                target_type="account",
                target_id=account_id,
                environment=environment,
                idempotency_key=idempotency_key,
                details={"amount_micro": amount_micro, "order_id": order_id, "reason": reason},
            )
            return {**entry, "idempotent_replay": False, "balance": self.get_balance_summary(account_id)}

    def mint_redemption_code(
        self,
        *,
        code: str | None = None,
        credit_cny: Decimal | int | str,
        currency: str = DEFAULT_CURRENCY,
        max_uses: int = 1,
        expires_at: str | None = None,
        promo_expires_at: str | None = None,
        label: str = "",
        actor: str = "billing_admin",
        environment: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        if isinstance(max_uses, bool) or not isinstance(max_uses, int) or max_uses <= 0:
            raise ValueError("max_uses_must_be_positive_int")
        credit_micro = decimal_to_micro(credit_cny, allow_zero=False, field_name="credit_cny")
        if expires_at is not None:
            _parse_dt(expires_at)
        if promo_expires_at is not None:
            _parse_dt(promo_expires_at)

        raw_code = (code if code is not None else f"MIMI-{secrets.token_hex(6).upper()}").strip()
        if not raw_code:
            raise ValueError("redemption_code_must_be_nonempty")
        salt = secrets.token_hex(16)
        code_hash = _hash_redemption_code(raw_code, salt)
        code_id = f"rc-{uuid.uuid4().hex[:12]}"
        env_name = environment or self.default_environment

        with self._write_tx():
            _, now_iso = self._now()
            # Ensure no duplicate code exists across existing hashes
            for (existing_salt, existing_hash) in self.conn.execute("SELECT salt, code_hash FROM redemption_codes").fetchall():
                if hmac.compare_digest(_hash_redemption_code(raw_code, existing_salt), existing_hash):
                    raise RedemptionCodeError("redemption_code_already_exists")
            self.conn.execute(
                """
                INSERT INTO redemption_codes (
                  code_id, code_hash, salt, currency, credit_micro, max_uses, used_count,
                  expires_at, promo_expires_at, revoked, rate_limit_count, label,
                  environment, created_by, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    code_id, code_hash, salt, currency, credit_micro, max_uses, 0,
                    expires_at, promo_expires_at, 0, 0, label, env_name, actor, now_iso,
                ),
            )
            self.write_audit(
                actor=actor,
                role="billing_admin",
                action="mint_redemption_code",
                target_type="redemption_code",
                target_id=code_id,
                environment=env_name,
                idempotency_key=idempotency_key,
                details={"credit_micro": credit_micro, "max_uses": max_uses, "expires_at": expires_at, "label": label},
            )
            return {
                "code_id": code_id,
                "code": raw_code,  # Returned once at mint; stored only as salted SHA-256 hash.
                "code_hash": code_hash,
                "currency": currency,
                "credit_micro": credit_micro,
                "credit_cny": str(micro_to_decimal(credit_micro)),
                "max_uses": max_uses,
                "expires_at": expires_at,
                "promo_expires_at": promo_expires_at,
                "environment": env_name,
                "created_at": now_iso,
            }

    def revoke_redemption_code(
        self,
        code_or_id: str,
        *,
        actor: str = "billing_admin",
        reason: str = "revoked",
        environment: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        with self._write_tx():
            row = self._find_redemption_row_locked(code_or_id)
            if row is None:
                raise RedemptionCodeError(f"redemption_code_not_found:{code_or_id}")
            code_id = row[0]
            _, now_iso = self._now()
            self.conn.execute(
                "UPDATE redemption_codes SET revoked = 1, revoked_at = ? WHERE code_id = ?",
                (now_iso, code_id),
            )
            self.write_audit(
                actor=actor,
                role="billing_admin",
                action="revoke_redemption_code",
                target_type="redemption_code",
                target_id=code_id,
                environment=environment or row[12],
                idempotency_key=idempotency_key,
                details={"reason": reason},
            )
            return {"code_id": code_id, "revoked": True, "revoked_at": now_iso}

    def _find_redemption_row_locked(self, code_or_id: str) -> tuple[Any, ...] | None:
        if not isinstance(code_or_id, str) or not code_or_id.strip():
            return None
        needle = code_or_id.strip()
        row = self.conn.execute(
            """
            SELECT code_id, code_hash, salt, currency, credit_micro, max_uses, used_count,
                   expires_at, promo_expires_at, revoked, rate_limit_count, label, environment
            FROM redemption_codes WHERE code_id = ?
            """,
            (needle,),
        ).fetchone()
        if row is not None:
            return row
        for cand in self.conn.execute(
            """
            SELECT code_id, code_hash, salt, currency, credit_micro, max_uses, used_count,
                   expires_at, promo_expires_at, revoked, rate_limit_count, label, environment
            FROM redemption_codes
            """
        ).fetchall():
            if hmac.compare_digest(_hash_redemption_code(needle, cand[2]), cand[1]):
                return cand
        return None

    def _record_redemption_failure_locked(self, account_id: str, now_dt: datetime) -> None:
        row = self.conn.execute(
            "SELECT failed_attempts, window_started_at, locked_until FROM redemption_rate_limits WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        now_iso = now_dt.isoformat()
        if row is None:
            self.conn.execute(
                "INSERT INTO redemption_rate_limits (account_id, failed_attempts, window_started_at, locked_until) VALUES (?,?,?,?)",
                (account_id, 1, now_iso, None),
            )
            return
        attempts = int(row[0]) + 1
        locked_until = None
        if attempts >= self.redemption_max_failures:
            locked_until = (now_dt + timedelta(seconds=self.redemption_lockout_seconds)).isoformat()
        self.conn.execute(
            "UPDATE redemption_rate_limits SET failed_attempts = ?, locked_until = ? WHERE account_id = ?",
            (attempts, locked_until, account_id),
        )

    def redeem_code(
        self,
        account_id: str,
        code: str,
        *,
        idempotency_key: str | None = None,
        environment: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(code, str) or not code.strip():
            raise RedemptionCodeError("redemption_code_required")
        env_name = environment or self.default_environment

        with self._write_tx():
            self.ensure_account(account_id)
            now_dt, now_iso = self._now()

            rl_row = self.conn.execute(
                "SELECT failed_attempts, locked_until FROM redemption_rate_limits WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            if rl_row is not None and rl_row[1] is not None and _parse_dt(rl_row[1]) > now_dt:
                raise RedemptionRateLimitError(f"redemption_rate_limited_until:{rl_row[1]}")

            row = self._find_redemption_row_locked(code)
            if row is None:
                self._record_redemption_failure_locked(account_id, now_dt)
                # Commit the failure counter even though we raise!
                if self.conn.in_transaction:
                    self.conn.commit()
                raise RedemptionCodeError("invalid_redemption_code")

            (
                code_id, _code_hash, _salt, currency, credit_micro, max_uses, used_count,
                expires_at, promo_expires_at, revoked, _rl_count, label, code_env,
            ) = row

            if code_env != env_name:
                raise RedemptionCodeError(f"redemption_code_environment_mismatch:{code_env}!={env_name}")

            # Check idempotent claim for this account first
            prior_claim = self.conn.execute(
                "SELECT claim_id, credit_micro, bucket_id, claimed_at FROM redemption_claims WHERE code_id = ? AND account_id = ?",
                (code_id, account_id),
            ).fetchone()
            if prior_claim is not None:
                return {
                    "claim_id": prior_claim[0],
                    "code_id": code_id,
                    "account_id": account_id,
                    "credit_micro": int(prior_claim[1]),
                    "credit_cny": str(micro_to_decimal(int(prior_claim[1]))),
                    "bucket_id": prior_claim[2],
                    "claimed_at": prior_claim[3],
                    "idempotent_replay": True,
                    "balance": self.get_balance_summary(account_id),
                }

            if int(revoked):
                self.conn.execute(
                    "UPDATE redemption_codes SET rate_limit_count = rate_limit_count + 1 WHERE code_id = ?",
                    (code_id,),
                )
                self._record_redemption_failure_locked(account_id, now_dt)
                if self.conn.in_transaction:
                    self.conn.commit()
                raise RedemptionCodeError(f"redemption_code_revoked:{code_id}")

            if expires_at is not None and _parse_dt(expires_at) <= now_dt:
                self.conn.execute(
                    "UPDATE redemption_codes SET rate_limit_count = rate_limit_count + 1 WHERE code_id = ?",
                    (code_id,),
                )
                self._record_redemption_failure_locked(account_id, now_dt)
                if self.conn.in_transaction:
                    self.conn.commit()
                raise RedemptionCodeError(f"redemption_code_expired:{code_id}")

            cur = self.conn.execute(
                "UPDATE redemption_codes SET used_count = used_count + 1 "
                "WHERE code_id = ? AND revoked = 0 AND used_count < max_uses",
                (code_id,),
            )
            if cur.rowcount != 1:
                self.conn.execute(
                    "UPDATE redemption_codes SET rate_limit_count = rate_limit_count + 1 WHERE code_id = ?",
                    (code_id,),
                )
                self._record_redemption_failure_locked(account_id, now_dt)
                if self.conn.in_transaction:
                    self.conn.commit()
                raise RedemptionCodeError(f"redemption_code_exhausted:{code_id}")

            # Reset rate-limit failure count on success
            self.conn.execute("DELETE FROM redemption_rate_limits WHERE account_id = ?", (account_id,))

            idem = idempotency_key or f"redeem:{code_id}:{account_id}"
            credit_dec = micro_to_decimal(int(credit_micro))
            grant_res = self.grant_promo_credit(
                account_id,
                credit_dec,
                currency=currency,
                expires_at=promo_expires_at,
                idempotency_key=idem,
                entry_type="redemption",
                source_ref=code_id,
                actor=account_id,
                reason=f"redemption_code:{label or code_id}",
                environment=env_name,
                metadata={"code_id": code_id},
            )
            claim_id = f"clm-{uuid.uuid4().hex[:12]}"
            self.conn.execute(
                "INSERT INTO redemption_claims (claim_id, code_id, account_id, credit_micro, bucket_id, idempotency_key, claimed_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (claim_id, code_id, account_id, int(credit_micro), grant_res["bucket_id"], idem, now_iso),
            )
            return {
                "claim_id": claim_id,
                "code_id": code_id,
                "account_id": account_id,
                "credit_micro": int(credit_micro),
                "credit_cny": str(credit_dec),
                "bucket_id": grant_res["bucket_id"],
                "claimed_at": now_iso,
                "idempotent_replay": False,
                "balance": self.get_balance_summary(account_id),
            }

    def migrate_legacy_invite_balance(
        self,
        account_id: str,
        *,
        invite_record: InviteRecord | None = None,
        legacy_code: str | None = None,
        verified: bool = False,
        source_currency: str = "USD",
        fx_rate_to_cny: Decimal | int | str | None = None,
        actor: str = "system",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Losslessly migrate a verified legacy InviteRecord balance; never invent value from static code."""
        if invite_record is None or not isinstance(invite_record, InviteRecord):
            raise LegacyMigrationError("verified_legacy_invite_record_required_cannot_invent_from_code")
        if legacy_code is not None and legacy_code.strip() != invite_record.code:
            raise LegacyMigrationError("legacy_code_mismatch")
        if not verified:
            raise LegacyMigrationError("legacy_balance_must_be_verified_before_migration")
        if invite_record.revoked:
            raise LegacyMigrationError(f"legacy_invite_revoked:{invite_record.code}")

        idem = idempotency_key or f"legacy_migrate:{invite_record.code}"
        with self._write_tx():
            existing = self._get_existing_entry_locked(idem)
            if existing is not None:
                if existing["account_id"] != account_id:
                    raise PermissionError("cross_account_legacy_migration_conflict")
                return {
                    **existing,
                    "legacy_code": invite_record.code,
                    "balance": self.get_balance_summary(account_id),
                }

            raw_bal = Decimal(str(invite_record.balance_usd))
            if not raw_bal.is_finite() or raw_bal <= 0:
                raise LegacyMigrationError("legacy_invite_has_no_positive_balance")

            if source_currency == DEFAULT_CURRENCY:
                cny_amount = raw_bal
            elif source_currency == "USD":
                if fx_rate_to_cny is None:
                    raise LegacyMigrationError("explicit_fx_rate_required_for_usd_migration")
                rate_dec = to_decimal(fx_rate_to_cny, field_name="fx_rate_to_cny")
                if rate_dec <= 0:
                    raise ValueError("fx_rate_to_cny_must_be_positive")
                cny_amount = raw_bal * rate_dec
            else:
                raise CurrencyMismatchError(f"unsupported_legacy_currency:{source_currency}")

            res = self.grant_promo_credit(
                account_id,
                cny_amount.quantize(_MICRO_QUANT, rounding=ROUND_HALF_UP),
                currency=DEFAULT_CURRENCY,
                expires_at=None,
                idempotency_key=idem,
                entry_type="legacy_migration",
                source_ref=invite_record.code,
                actor=actor,
                reason=f"legacy_invite_migration:{invite_record.code}",
                metadata={
                    "legacy_code": invite_record.code,
                    "source_currency": source_currency,
                    "source_balance": str(raw_bal),
                    "fx_rate_to_cny": str(fx_rate_to_cny) if fx_rate_to_cny is not None else "1",
                },
            )
            invite_record.metadata["migrated_to_account"] = account_id
            invite_record.metadata["migrated_idempotency_key"] = idem
            invite_record.balance_usd = 0.0
            invite_record.revoked = True
            return {**res, "legacy_code": invite_record.code}

    def reserve(
        self,
        account_id: str,
        *,
        reservation_id: str | None = None,
        idempotency_key: str,
        session_id: str | None = None,
        task_id: str | None = None,
        attempt_id: str | None = None,
        route: str = "official_t0",
        tariff_version: str = DEFAULT_TARIFF_VERSION,
        reserve_cny: Decimal | int | str | None = None,
        reserve_micro: int | None = None,
        max_input_tokens: int | None = None,
        max_output_tokens: int | None = None,
        currency: str = DEFAULT_CURRENCY,
        billing_mode: str = "hosted",
        client_supplied_price: Any = None,
        client_supplied_usage: Any = None,
    ) -> dict[str, Any]:
        """Pre-flight atomic reservation using deterministic bucket spend order."""
        if client_supplied_price is not None or client_supplied_usage is not None:
            raise ClientMetricRejectedError("client_supplied_price_or_usage_forbidden")
        if billing_mode in _FREE_MODES:
            return {
                "reservation_id": None,
                "account_id": account_id,
                "billing_mode": billing_mode,
                "status": "not_required",
                "reserved_micro": 0,
                "idempotent_replay": False,
            }
        if not idempotency_key or not isinstance(idempotency_key, str):
            raise ValueError("idempotency_key_required")
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")

        if reserve_micro is not None:
            if isinstance(reserve_micro, bool) or not isinstance(reserve_micro, int):
                raise TypeError("reserve_micro_must_be_int")
            if reserve_micro < 0:
                raise ValueError("reserve_micro_must_be_nonnegative")
            target_micro = reserve_micro
        elif reserve_cny is not None:
            target_micro = decimal_to_micro(reserve_cny, allow_zero=True, rounding=ROUND_CEILING, field_name="reserve_cny")
        elif max_input_tokens is not None and max_output_tokens is not None:
            target_micro = self.estimate_max_cost_micro(
                input_tokens=max_input_tokens,
                max_output_tokens=max_output_tokens,
                tariff_version=tariff_version,
            )
        else:
            raise ValueError("reserve_cny_or_token_bounds_required")

        with self._write_tx():
            existing = self.conn.execute(
                """
                SELECT reservation_id, account_id, tariff_version, route, reserved_micro,
                       settled_micro, released_micro, status, allocation_json
                FROM billing_reservations WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing[1] != account_id:
                    raise PermissionError("cross_account_reservation_idempotency_conflict")
                return {
                    "reservation_id": existing[0],
                    "account_id": existing[1],
                    "tariff_version": existing[2],
                    "route": existing[3],
                    "reserved_micro": int(existing[4]),
                    "settled_micro": int(existing[5]),
                    "released_micro": int(existing[6]),
                    "status": existing[7],
                    "allocations": json.loads(existing[8]),
                    "idempotent_replay": True,
                }

            acct = self._require_account_locked(account_id, currency=currency)
            if acct[2] != "active":
                raise HostedMeteringError(f"account_not_active:{acct[2]}")
            if int(acct[4]) > self.max_open_pending_settlements:
                raise PendingSettlementBlockedError(
                    f"pending_settlement_blocks_new_spend:count={acct[4]}"
                )

            tariff = self.get_tariff(tariff_version)
            if tariff.currency != currency:
                raise CurrencyMismatchError(f"tariff_currency_mismatch:{tariff.currency}!={currency}")
            if tariff.loss_guard_blocked or not tariff.active:
                raise TariffLossGuardError(f"tariff_blocked_or_inactive:{tariff_version}")

            now_dt, now_iso = self._now()
            # Deterministic spend order:
            # 1) Expiring promo (earliest expires_at first)
            # 2) Non-expiring promo (oldest created_at first)
            # 3) Paid bucket
            bucket_rows = self.conn.execute(
                """
                SELECT bucket_id, bucket_type, paid_balance_micro, promo_credit_micro, reserved_micro, expires_at, created_at
                FROM billing_buckets
                WHERE account_id = ? AND currency = ?
                """,
                (account_id, currency),
            ).fetchall()

            ordered_buckets: list[tuple[int, str, str, str, int]] = []
            for bid, btype, paid_m, promo_m, res_m, exp_at, created_at in bucket_rows:
                if btype == "promo":
                    if exp_at is not None and _parse_dt(exp_at) <= now_dt:
                        continue  # Expired promo cannot be spent
                    avail = int(promo_m) - int(res_m)
                    tier = 0 if exp_at is not None else 1
                    sort_exp = _parse_dt(exp_at).isoformat() if exp_at is not None else "9999"
                else:
                    avail = int(paid_m) - int(res_m)
                    tier = 2
                    sort_exp = "9999"
                if avail > 0:
                    ordered_buckets.append((tier, sort_exp, created_at, bid, btype, avail))

            ordered_buckets.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
            total_available = sum(item[5] for item in ordered_buckets)
            if total_available < target_micro:
                raise InsufficientBalanceError(
                    f"insufficient_available_balance:{total_available}<{target_micro}"
                )

            allocations: list[dict[str, Any]] = []
            needed = target_micro
            for _tier, _exp, _created, bid, btype, avail in ordered_buckets:
                if needed == 0:
                    break
                take = min(needed, avail)
                check_col = "paid_balance_micro" if btype == "paid" else "promo_credit_micro"
                cur = self.conn.execute(
                    f"UPDATE billing_buckets SET reserved_micro = reserved_micro + ?, updated_at = ? "
                    f"WHERE bucket_id = ? AND ({check_col} - reserved_micro) >= ?",
                    (take, now_iso, bid, take),
                )
                if cur.rowcount != 1:
                    raise InsufficientBalanceError("concurrent_reservation_conflict")
                allocations.append({
                    "bucket_id": bid,
                    "bucket_type": btype,
                    "reserved_micro": take,
                })
                needed -= take

            res_id = reservation_id or f"res-{uuid.uuid4().hex[:14]}"
            self.conn.execute(
                """
                INSERT INTO billing_reservations (
                  reservation_id, account_id, session_id, task_id, attempt_id,
                  idempotency_key, currency, tariff_version, route,
                  reserved_micro, settled_micro, released_micro, status,
                  allocation_json, reason, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    res_id, account_id, session_id, task_id, attempt_id,
                    idempotency_key, currency, tariff_version, route,
                    target_micro, 0, 0, "reserved",
                    json.dumps(allocations, sort_keys=True), None, now_iso, now_iso,
                ),
            )
            self._insert_ledger_entry_locked(
                account_id=account_id,
                idempotency_key=f"res_hold:{idempotency_key}",
                entry_type="reserve",
                currency=currency,
                delta_micro=0,
                paid_delta_micro=0,
                promo_delta_micro=0,
                reservation_id=res_id,
                usage_attempt_id=attempt_id,
                tariff_version=tariff_version,
                metadata={"reserved_micro": target_micro, "route": route, "session_id": session_id, "task_id": task_id},
            )
            return {
                "reservation_id": res_id,
                "account_id": account_id,
                "tariff_version": tariff_version,
                "route": route,
                "reserved_micro": target_micro,
                "reserved_cny": str(micro_to_decimal(target_micro)),
                "status": "reserved",
                "allocations": allocations,
                "idempotent_replay": False,
                "balance": self.get_balance_summary(account_id),
            }

    def _record_core_usage_row_locked(
        self,
        *,
        attempt_id: str,
        subsystem: str,
        provider: str,
        requested_model: str,
        response_model: str | None,
        billing_mode: str,
        request_id: str | None,
        started_at: str,
        norm: NormalizedCommercialUsage,
        cost_cny_micro: int | None,
        tariff_version: str | None,
    ) -> None:
        raw_payload = dict(norm.raw_usage or {})
        if cost_cny_micro is not None:
            raw_payload.setdefault("commercial_billing", {})
            raw_payload["commercial_billing"] = {
                "currency": DEFAULT_CURRENCY,
                "cost_cny": str(micro_to_decimal(cost_cny_micro)),
                "cost_micro": cost_cny_micro,
                "tariff_version": tariff_version,
            }
        rec = {
            "attempt_id": attempt_id,
            "subsystem": subsystem,
            "provider": provider,
            "requested_model": requested_model,
            "response_model": response_model,
            "billing_mode": "api" if billing_mode in _COMMERCIAL_MODES or billing_mode == "byok" else "unknown",
            "request_id": request_id,
            "started_at": started_at,
            "input_tokens": norm.input_tokens,
            "cached_input_tokens": norm.cached_input_tokens,
            "output_tokens": norm.output_tokens,
            "cost_usd": None if cost_cny_micro is None else float(micro_to_decimal(cost_cny_micro)),
            "cost_status": "known" if (norm.complete and cost_cny_micro is not None) else "unknown",
            "pricing_version": tariff_version if (norm.complete and cost_cny_micro is not None) else None,
            "raw_usage": raw_payload if raw_payload else None,
        }
        # Write via canonical ledger helper without nested commit surprises
        row = ledger._row_from(rec)
        row["started_at"] = ledger.utc_iso(row["started_at"])
        sql = "INSERT OR IGNORE INTO usage_ledger (%s) VALUES (%s)" % (
            ", ".join(ledger._COLUMNS), ", ".join("?" for _ in ledger._COLUMNS)
        )
        self.conn.execute(sql, [row[c] for c in ledger._COLUMNS])

    def settle_reservation(
        self,
        reservation_id: str,
        *,
        account_id: str,
        idempotency_key: str,
        usage: dict[str, Any] | None = None,
        actual_cost_cny: Decimal | int | str | None = None,
        provider: str = "deepseek",
        requested_model: str = "deepseek-flash",
        response_model: str | None = None,
        provider_request_id: str | None = None,
        attempt_id: str | None = None,
        subsystem: str = "level0_api",
        started_at: str | None = None,
        client_supplied_price: Any = None,
    ) -> dict[str, Any]:
        """Settle reservation from verified upstream usage, releasing unused reserve."""
        if client_supplied_price is not None:
            raise ClientMetricRejectedError("client_supplied_price_forbidden")
        if not idempotency_key or not isinstance(idempotency_key, str):
            raise ValueError("idempotency_key_required")

        with self._write_tx():
            # Idempotency check by ledger idempotency_key or provider_request_id or attempt_id
            existing_entry = self._get_existing_entry_locked(idempotency_key)
            if existing_entry is not None:
                if existing_entry["account_id"] != account_id:
                    raise PermissionError("cross_account_settlement_conflict")
                res_row = self.conn.execute(
                    "SELECT status, reserved_micro, settled_micro, released_micro FROM billing_reservations WHERE reservation_id = ?",
                    (reservation_id,),
                ).fetchone()
                return {
                    "reservation_id": reservation_id,
                    "account_id": account_id,
                    "status": res_row[0] if res_row else "settled",
                    "settled_micro": int(res_row[2]) if res_row else 0,
                    "released_micro": int(res_row[3]) if res_row else 0,
                    "idempotent_replay": True,
                    "balance": self.get_balance_summary(account_id),
                }

            if provider_request_id is not None:
                dup_req = self.conn.execute(
                    "SELECT reservation_id, account_id, delta_micro FROM billing_ledger_entries "
                    "WHERE provider_request_id = ? AND entry_type = 'settle'",
                    (provider_request_id,),
                ).fetchone()
                if dup_req is not None:
                    if dup_req[1] != account_id:
                        raise PermissionError("cross_account_provider_request_conflict")
                    return {
                        "reservation_id": dup_req[0],
                        "account_id": account_id,
                        "status": "settled",
                        "settled_micro": abs(int(dup_req[2])),
                        "released_micro": 0,
                        "idempotent_replay": True,
                        "balance": self.get_balance_summary(account_id),
                    }

            res_row = self.conn.execute(
                """
                SELECT account_id, currency, tariff_version, route, reserved_micro,
                       settled_micro, released_micro, status, allocation_json, attempt_id
                FROM billing_reservations WHERE reservation_id = ?
                """,
                (reservation_id,),
            ).fetchone()
            if res_row is None:
                raise ReservationError(f"unknown_reservation:{reservation_id}")
            if res_row[0] != account_id:
                raise PermissionError("cross_account_reservation_access_denied")

            currency = res_row[1]
            tariff_version = res_row[2]
            reserved_micro = int(res_row[4])
            status = res_row[7]
            allocations = json.loads(res_row[8])
            eff_attempt_id = attempt_id or res_row[9] or f"att-{uuid.uuid4().hex[:12]}"
            _, now_iso = self._now()
            eff_started = started_at or now_iso

            if status == "settled":
                return {
                    "reservation_id": reservation_id,
                    "account_id": account_id,
                    "status": "settled",
                    "settled_micro": int(res_row[5]),
                    "released_micro": int(res_row[6]),
                    "idempotent_replay": True,
                    "balance": self.get_balance_summary(account_id),
                }
            if status == "released":
                raise ReservationError(f"reservation_already_released:{reservation_id}")

            norm = normalize_commercial_usage(usage)
            if not norm.complete and actual_cost_cny is None:
                # Missing upstream usage: stay pending_settlement (NEVER 0) and block follow-up spend!
                self._record_core_usage_row_locked(
                    attempt_id=eff_attempt_id,
                    subsystem=subsystem,
                    provider=provider,
                    requested_model=requested_model,
                    response_model=response_model,
                    billing_mode="hosted",
                    request_id=provider_request_id,
                    started_at=eff_started,
                    norm=norm,
                    cost_cny_micro=None,
                    tariff_version=tariff_version,
                )
                if status != "pending_settlement":
                    self.conn.execute(
                        "UPDATE billing_reservations SET status = 'pending_settlement', reason = 'missing_upstream_usage', updated_at = ? "
                        "WHERE reservation_id = ?",
                        (now_iso, reservation_id),
                    )
                    self.conn.execute(
                        "UPDATE billing_accounts SET pending_settlement_count = pending_settlement_count + 1, updated_at = ? "
                        "WHERE account_id = ?",
                        (now_iso, account_id),
                    )
                self._insert_ledger_entry_locked(
                    account_id=account_id,
                    idempotency_key=idempotency_key,
                    entry_type="pending_settlement",
                    currency=currency,
                    delta_micro=0,
                    paid_delta_micro=0,
                    promo_delta_micro=0,
                    reservation_id=reservation_id,
                    usage_attempt_id=eff_attempt_id,
                    provider_request_id=provider_request_id,
                    tariff_version=tariff_version,
                    metadata={"reason": "missing_upstream_usage", "reserved_micro": reserved_micro},
                )
                return {
                    "reservation_id": reservation_id,
                    "account_id": account_id,
                    "status": "pending_settlement",
                    "reserved_micro": reserved_micro,
                    "settled_micro": 0,
                    "released_micro": 0,
                    "cost_cny": None,
                    "idempotent_replay": False,
                    "balance": self.get_balance_summary(account_id),
                }

            if actual_cost_cny is not None:
                actual_micro = decimal_to_micro(actual_cost_cny, allow_zero=True, field_name="actual_cost_cny")
                breakdown = {"tariff_version": tariff_version, "cost_micro": actual_micro}
            else:
                actual_micro, breakdown = self.calculate_usage_cost_micro(
                    input_tokens=norm.input_tokens or 0,
                    cached_input_tokens=norm.cached_input_tokens or 0,
                    output_tokens=norm.output_tokens or 0,
                    tariff_version=tariff_version,
                )

            if actual_micro > reserved_micro:
                # Try covering overage from remaining available buckets in deterministic order
                overage = actual_micro - reserved_micro
                summary = self.get_balance_summary(account_id)
                if summary["available_micro"] < overage:
                    raise InsufficientBalanceError(
                        f"settlement_exceeds_reserved_and_available:{actual_micro}>{reserved_micro}+{summary['available_micro']}"
                    )

            # 1) Consume from reserved allocations and release unused holds
            need_from_res = min(actual_micro, reserved_micro)
            paid_delta = 0
            promo_delta = 0
            for alloc in allocations:
                bid = alloc["bucket_id"]
                btype = alloc["bucket_type"]
                held = int(alloc["reserved_micro"])
                consume = min(need_from_res, held)
                need_from_res -= consume
                col = "paid_balance_micro" if btype == "paid" else "promo_credit_micro"
                cur = self.conn.execute(
                    f"UPDATE billing_buckets "
                    f"SET {col} = {col} - ?, reserved_micro = reserved_micro - ?, updated_at = ? "
                    f"WHERE bucket_id = ? AND {col} >= ? AND reserved_micro >= ?",
                    (consume, held, now_iso, bid, consume, held),
                )
                if cur.rowcount != 1:
                    raise ReservationError(f"bucket_settlement_cas_failed:{bid}")
                if btype == "paid":
                    paid_delta -= consume
                else:
                    promo_delta -= consume

            # 2) If actual_micro > reserved_micro, debit remaining overage in deterministic order
            overage_left = max(0, actual_micro - reserved_micro)
            if overage_left > 0:
                now_dt, _ = self._now()
                b_rows = self.conn.execute(
                    "SELECT bucket_id, bucket_type, paid_balance_micro, promo_credit_micro, reserved_micro, expires_at, created_at "
                    "FROM billing_buckets WHERE account_id = ? AND currency = ?",
                    (account_id, currency),
                ).fetchall()
                ordered: list[tuple[int, str, str, str, str, int]] = []
                for bid, btype, paid_m, promo_m, res_m, exp_at, created_at in b_rows:
                    if btype == "promo":
                        if exp_at is not None and _parse_dt(exp_at) <= now_dt:
                            continue
                        avail = int(promo_m) - int(res_m)
                        tier = 0 if exp_at is not None else 1
                        sort_exp = _parse_dt(exp_at).isoformat() if exp_at is not None else "9999"
                    else:
                        avail = int(paid_m) - int(res_m)
                        tier = 2
                        sort_exp = "9999"
                    if avail > 0:
                        ordered.append((tier, sort_exp, created_at, bid, btype, avail))
                ordered.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
                for _t, _e, _c, bid, btype, avail in ordered:
                    if overage_left == 0:
                        break
                    take = min(overage_left, avail)
                    col = "paid_balance_micro" if btype == "paid" else "promo_credit_micro"
                    cur = self.conn.execute(
                        f"UPDATE billing_buckets SET {col} = {col} - ?, updated_at = ? "
                        f"WHERE bucket_id = ? AND ({col} - reserved_micro) >= ?",
                        (take, now_iso, bid, take),
                    )
                    if cur.rowcount != 1:
                        raise InsufficientBalanceError("concurrent_overage_debit_failed")
                    if btype == "paid":
                        paid_delta -= take
                    else:
                        promo_delta -= take
                    overage_left -= take
                if overage_left > 0:
                    raise InsufficientBalanceError("insufficient_balance_for_overage")

            released_micro = max(0, reserved_micro - actual_micro)
            self.conn.execute(
                "UPDATE billing_reservations SET status = 'settled', settled_micro = ?, released_micro = ?, updated_at = ? "
                "WHERE reservation_id = ?",
                (actual_micro, released_micro, now_iso, reservation_id),
            )
            if status == "pending_settlement":
                self.conn.execute(
                    "UPDATE billing_accounts SET pending_settlement_count = MAX(0, pending_settlement_count - 1), updated_at = ? "
                    "WHERE account_id = ?",
                    (now_iso, account_id),
                )

            self._record_core_usage_row_locked(
                attempt_id=eff_attempt_id,
                subsystem=subsystem,
                provider=provider,
                requested_model=requested_model,
                response_model=response_model,
                billing_mode="hosted",
                request_id=provider_request_id,
                started_at=eff_started,
                norm=norm,
                cost_cny_micro=actual_micro,
                tariff_version=tariff_version,
            )
            entry = self._insert_ledger_entry_locked(
                account_id=account_id,
                idempotency_key=idempotency_key,
                entry_type="settle",
                currency=currency,
                delta_micro=-actual_micro,
                paid_delta_micro=paid_delta,
                promo_delta_micro=promo_delta,
                reservation_id=reservation_id,
                usage_attempt_id=eff_attempt_id,
                provider_request_id=provider_request_id,
                tariff_version=tariff_version,
                metadata={**breakdown, "released_micro": released_micro, "reasoning_tokens": norm.reasoning_tokens},
            )
            return {
                "reservation_id": reservation_id,
                "account_id": account_id,
                "status": "settled",
                "reserved_micro": reserved_micro,
                "settled_micro": actual_micro,
                "released_micro": released_micro,
                "paid_deducted_micro": -paid_delta,
                "promo_deducted_micro": -promo_delta,
                "cost_cny": str(micro_to_decimal(actual_micro)),
                "entry_id": entry["entry_id"],
                "usage_attempt_id": eff_attempt_id,
                "idempotent_replay": False,
                "balance": self.get_balance_summary(account_id),
            }

    def release_reservation(
        self,
        reservation_id: str,
        *,
        account_id: str,
        idempotency_key: str | None = None,
        reason: str = "cancelled_before_execution",
    ) -> dict[str, Any]:
        """Release held funds on pre-call cancel or pre-execution failure."""
        idem = idempotency_key or f"release:{reservation_id}"
        with self._write_tx():
            res_row = self.conn.execute(
                "SELECT account_id, currency, tariff_version, reserved_micro, status, allocation_json "
                "FROM billing_reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
            if res_row is None:
                raise ReservationError(f"unknown_reservation:{reservation_id}")
            if res_row[0] != account_id:
                raise PermissionError("cross_account_reservation_access_denied")
            if res_row[4] == "released":
                return {
                    "reservation_id": reservation_id,
                    "account_id": account_id,
                    "status": "released",
                    "released_micro": int(res_row[3]),
                    "idempotent_replay": True,
                    "balance": self.get_balance_summary(account_id),
                }
            if res_row[4] == "settled":
                raise ReservationError(f"cannot_release_settled_reservation:{reservation_id}")

            _, now_iso = self._now()
            allocations = json.loads(res_row[5])
            reserved_micro = int(res_row[3])
            for alloc in allocations:
                bid = alloc["bucket_id"]
                held = int(alloc["reserved_micro"])
                cur = self.conn.execute(
                    "UPDATE billing_buckets SET reserved_micro = reserved_micro - ?, updated_at = ? "
                    "WHERE bucket_id = ? AND reserved_micro >= ?",
                    (held, now_iso, bid, held),
                )
                if cur.rowcount != 1:
                    raise ReservationError(f"bucket_release_cas_failed:{bid}")

            self.conn.execute(
                "UPDATE billing_reservations SET status = 'released', released_micro = ?, reason = ?, updated_at = ? "
                "WHERE reservation_id = ?",
                (reserved_micro, reason, now_iso, reservation_id),
            )
            if res_row[4] == "pending_settlement":
                self.conn.execute(
                    "UPDATE billing_accounts SET pending_settlement_count = MAX(0, pending_settlement_count - 1), updated_at = ? "
                    "WHERE account_id = ?",
                    (now_iso, account_id),
                )
            self._insert_ledger_entry_locked(
                account_id=account_id,
                idempotency_key=idem,
                entry_type="release",
                currency=res_row[1],
                delta_micro=0,
                paid_delta_micro=0,
                promo_delta_micro=0,
                reservation_id=reservation_id,
                tariff_version=res_row[2],
                metadata={"released_micro": reserved_micro, "reason": reason},
            )
            return {
                "reservation_id": reservation_id,
                "account_id": account_id,
                "status": "released",
                "released_micro": reserved_micro,
                "idempotent_replay": False,
                "balance": self.get_balance_summary(account_id),
            }

    def reconcile_pending_settlement(
        self,
        reservation_id: str,
        *,
        account_id: str,
        idempotency_key: str,
        usage: dict[str, Any] | None = None,
        provider: str = "deepseek",
        requested_model: str = "deepseek-flash",
        response_model: str | None = None,
        provider_request_id: str | None = None,
        resolution: str = "settle",
        actor: str = "billing_admin",
        reason: str = "",
        environment: str | None = None,
    ) -> dict[str, Any]:
        with self._write_tx():
            res_row = self.conn.execute(
                "SELECT account_id, status FROM billing_reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
            if res_row is None:
                raise ReservationError(f"unknown_reservation:{reservation_id}")
            if res_row[0] != account_id:
                raise PermissionError("cross_account_reservation_access_denied")
            if res_row[1] in ("settled", "released"):
                return {
                    "reservation_id": reservation_id,
                    "account_id": account_id,
                    "status": res_row[1],
                    "idempotent_replay": True,
                    "balance": self.get_balance_summary(account_id),
                }
            if resolution == "release_confirmed_not_executed":
                out = self.release_reservation(
                    reservation_id,
                    account_id=account_id,
                    idempotency_key=idempotency_key,
                    reason=reason or "reconciled_not_executed",
                )
            elif resolution == "settle":
                norm = normalize_commercial_usage(usage)
                if not norm.complete:
                    raise ClientMetricRejectedError("reconcile_settle_requires_complete_usage")
                out = self.settle_reservation(
                    reservation_id,
                    account_id=account_id,
                    idempotency_key=idempotency_key,
                    usage=usage,
                    provider=provider,
                    requested_model=requested_model,
                    response_model=response_model,
                    provider_request_id=provider_request_id,
                )
            else:
                raise ValueError(f"unsupported_resolution:{resolution}")

            self.write_audit(
                actor=actor,
                role="billing_admin",
                action="reconcile_pending_settlement",
                target_type="reservation",
                target_id=reservation_id,
                environment=environment,
                idempotency_key=idempotency_key,
                details={"account_id": account_id, "resolution": resolution, "reason": reason, "status": out["status"]},
            )
            return out


def _map_billing_mode(obs_billing_mode: str) -> str:
    """Map SEAM-01 billing_mode ('byok'|'self_hosted'|'hosted'|'unknown') to Core BILLING_MODES."""
    if obs_billing_mode in ("byok", "self_hosted", "hosted", "official_t0"):
        return "api"
    return "unknown"


@dataclass
class InviteRecord:
    """In-memory invite code state for legacy hosted inference compatibility."""
    code: str
    balance_usd: float
    max_uses: int | None = None
    used_count: int = 0
    revoked: bool = False
    label: str = ""
    created_at: str = field(default_factory=_utc_now_iso)
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class HostedTariffConfig:
    """Explicitly configurable hosted tariff settings (config_only=True)."""
    config_only: bool = True
    price_table: dict | None = None
    unconfirmed_providers: frozenset[str] | None = None
    reserve_usd: float = 0.0
    log_byok_usage: bool = True
    billing_note: str = "config_only_no_live_payment"


@dataclass(frozen=True)
class MeteringResult:
    """Outcome of recording a UsageObservation."""
    attempt_id: str
    idempotency_key: str
    billing_mode: str
    cost_usd: float | None
    cost_status: str
    deducted_usd: float | None
    balance_after_usd: float | None
    ledger_written: bool
    idempotent_replay: bool
    usage_record: dict


class InviteGate:
    """Optional promo/invite-code gate for hosted inference; BYOK & self_hosted never gated."""

    def __init__(self, invites: dict[str, InviteRecord] | None = None):
        self._invites: dict[str, InviteRecord] = dict(invites or {})

    def create_invite(
        self,
        code: str | None = None,
        *,
        balance_usd: float,
        max_uses: int | None = None,
        label: str = "",
        metadata: dict | None = None,
    ) -> InviteRecord:
        if isinstance(balance_usd, bool) or not isinstance(balance_usd, (int, float)) or balance_usd < 0:
            raise ValueError("balance_usd_must_be_nonnegative_number")
        if max_uses is not None and (isinstance(max_uses, bool) or not isinstance(max_uses, int) or max_uses <= 0):
            raise ValueError("max_uses_must_be_positive_int")
        resolved_code = (code if code is not None else f"mimi-inv-{uuid.uuid4().hex[:10]}").strip()
        if not resolved_code:
            raise ValueError("invite_code_must_be_nonempty")
        if resolved_code in self._invites:
            raise ValueError(f"invite_code_already_exists:{resolved_code}")
        record = InviteRecord(
            code=resolved_code,
            balance_usd=round(float(balance_usd), 8),
            max_uses=max_uses,
            label=label,
            metadata=dict(metadata or {}),
        )
        self._invites[resolved_code] = record
        return record

    def get_invite(self, code: str) -> InviteRecord | None:
        return self._invites.get(code)

    def revoke_invite(self, code: str) -> InviteRecord:
        record = self._invites.get(code)
        if record is None:
            raise InvalidInviteError(f"invite_code_not_found:{code}")
        record.revoked = True
        return record

    def validate_invite(
        self,
        code: str | None,
        *,
        min_balance_usd: float = 0.0,
        require_positive_balance: bool = True,
    ) -> InviteRecord:
        if not isinstance(code, str) or not code.strip():
            raise InviteRequiredError("invite_code_required_for_hosted_mode")
        normalized = code.strip()
        record = self._invites.get(normalized)
        if record is None:
            raise InvalidInviteError(f"invite_code_not_found:{normalized}")
        if record.revoked:
            raise InvalidInviteError(f"invite_code_revoked:{normalized}")
        if record.max_uses is not None and record.used_count >= record.max_uses:
            raise InvalidInviteError(f"invite_code_exhausted:{normalized}")
        if require_positive_balance and record.balance_usd <= 0.0:
            raise InsufficientBalanceError(f"insufficient_hosted_balance:{record.balance_usd}")
        if record.balance_usd < min_balance_usd:
            raise InsufficientBalanceError(
                f"hosted_balance_below_reserve:{record.balance_usd}<{min_balance_usd}"
            )
        return record

    def check_preflight(
        self,
        billing_mode: str,
        invite_code: str | None = None,
        *,
        min_balance_usd: float = 0.0,
    ) -> InviteRecord | None:
        # BZ01: BYOK and self_hosted require zero account, zero invite code, zero central network.
        if billing_mode in _FREE_MODES:
            return None
        if billing_mode == "hosted":
            return self.validate_invite(
                invite_code,
                min_balance_usd=min_balance_usd,
                require_positive_balance=True,
            )
        raise HostedMeteringError(f"unsupported_hosted_billing_mode:{billing_mode}")


class HostedMeteringService:
    """Meters UsageObservation events into Core usage_ledger with optional AccountBillingLedger."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        invite_gate: InviteGate | None = None,
        tariff_config: HostedTariffConfig | None = None,
        clock: Callable[[], str | datetime] | None = None,
        account_ledger: AccountBillingLedger | None = None,
    ):
        if not isinstance(conn, sqlite3.Connection):
            raise TypeError("conn must be an injected sqlite3.Connection using usage_ledger schema")
        self.conn = conn
        self.invite_gate = invite_gate if invite_gate is not None else InviteGate()
        self.tariff_config = tariff_config if tariff_config is not None else HostedTariffConfig()
        self._clock = clock or _utc_now_iso
        self.account_ledger = account_ledger
        self._settled_by_key: dict[str, MeteringResult] = {}
        self._settled_by_attempt: dict[str, MeteringResult] = {}

    def _clock_iso(self) -> str:
        _, now_iso = _resolve_clock(self._clock)
        return now_iso

    def preflight(self, billing_mode: str, invite_code: str | None = None) -> InviteRecord | None:
        if billing_mode in _FREE_MODES:
            return None
        return self.invite_gate.check_preflight(
            billing_mode,
            invite_code,
            min_balance_usd=self.tariff_config.reserve_usd,
        )

    def _replay_result(self, prior: MeteringResult, obs: UsageObservation) -> MeteringResult:
        deducted = 0.0 if prior.billing_mode in _FREE_MODES else (0.0 if prior.cost_usd is not None else None)
        return MeteringResult(
            attempt_id=obs.attempt_id,
            idempotency_key=obs.idempotency_key,
            billing_mode=prior.billing_mode,
            cost_usd=prior.cost_usd,
            cost_status=prior.cost_status,
            deducted_usd=deducted,
            balance_after_usd=prior.balance_after_usd,
            ledger_written=False,
            idempotent_replay=True,
            usage_record=dict(prior.usage_record),
        )

    def _normalize_and_price(self, obs: UsageObservation, *, started_at: str) -> dict:
        raw_usage = dict(obs.raw_usage) if isinstance(obs.raw_usage, dict) else {}
        if obs.prompt_tokens is not None and "prompt_tokens" not in raw_usage and "input_tokens" not in raw_usage:
            raw_usage["prompt_tokens"] = obs.prompt_tokens
        if (
            obs.completion_tokens is not None
            and "completion_tokens" not in raw_usage
            and "output_tokens" not in raw_usage
        ):
            raw_usage["completion_tokens"] = obs.completion_tokens

        rec = normalize.from_generic_usage(
            raw_usage if raw_usage else None,
            attempt_id=obs.attempt_id,
            subsystem=obs.subsystem,
            provider=obs.provider,
            requested_model=obs.requested_model,
            response_model=obs.observed_model,
            billing_mode=_map_billing_mode(obs.billing_mode),
            request_id=obs.request_id,
            started_at=started_at,
        )
        return pricing.price(
            rec,
            table=self.tariff_config.price_table,
            unconfirmed=self.tariff_config.unconfirmed_providers,
        )

    def record_observation(
        self,
        obs: UsageObservation,
        *,
        invite_code: str | None = None,
        started_at: str | None = None,
    ) -> MeteringResult:
        if obs.idempotency_key and obs.idempotency_key in self._settled_by_key:
            return self._replay_result(self._settled_by_key[obs.idempotency_key], obs)
        if obs.attempt_id in self._settled_by_attempt:
            return self._replay_result(self._settled_by_attempt[obs.attempt_id], obs)

        invite: InviteRecord | None = None
        if obs.billing_mode == "hosted":
            invite = self.invite_gate.validate_invite(
                invite_code,
                min_balance_usd=self.tariff_config.reserve_usd,
                require_positive_balance=True,
            )

        priced = self._normalize_and_price(obs, started_at=started_at or self._clock_iso())
        cost_usd = priced["cost_usd"]
        cost_status = priced["cost_status"]

        if obs.billing_mode == "hosted":
            assert invite is not None
            if cost_usd is not None and invite.balance_usd < cost_usd:
                raise InsufficientBalanceError(
                    f"hosted_balance_below_charge:{invite.balance_usd}<{cost_usd}"
                )
            wrote = ledger.record(self.conn, priced)
            if not wrote:
                result = MeteringResult(
                    attempt_id=obs.attempt_id,
                    idempotency_key=obs.idempotency_key,
                    billing_mode=obs.billing_mode,
                    cost_usd=cost_usd,
                    cost_status=cost_status,
                    deducted_usd=0.0 if cost_usd is not None else None,
                    balance_after_usd=invite.balance_usd,
                    ledger_written=False,
                    idempotent_replay=True,
                    usage_record=priced,
                )
            else:
                if cost_usd is not None:
                    bal_dec = Decimal(str(invite.balance_usd)) - Decimal(str(cost_usd))
                    invite.balance_usd = float(bal_dec.quantize(Decimal("0.00000001")))
                    deducted_usd: float | None = cost_usd
                else:
                    deducted_usd = None
                invite.used_count += 1
                result = MeteringResult(
                    attempt_id=obs.attempt_id,
                    idempotency_key=obs.idempotency_key,
                    billing_mode=obs.billing_mode,
                    cost_usd=cost_usd,
                    cost_status=cost_status,
                    deducted_usd=deducted_usd,
                    balance_after_usd=invite.balance_usd,
                    ledger_written=True,
                    idempotent_replay=False,
                    usage_record=priced,
                )
        elif obs.billing_mode in _FREE_MODES:
            wrote = ledger.record(self.conn, priced) if self.tariff_config.log_byok_usage else False
            result = MeteringResult(
                attempt_id=obs.attempt_id,
                idempotency_key=obs.idempotency_key,
                billing_mode=obs.billing_mode,
                cost_usd=cost_usd,
                cost_status=cost_status,
                deducted_usd=0.0,
                balance_after_usd=None,
                ledger_written=wrote,
                idempotent_replay=False,
                usage_record=priced,
            )
        else:
            wrote = ledger.record(self.conn, priced)
            result = MeteringResult(
                attempt_id=obs.attempt_id,
                idempotency_key=obs.idempotency_key,
                billing_mode=obs.billing_mode,
                cost_usd=cost_usd,
                cost_status=cost_status,
                deducted_usd=None,
                balance_after_usd=None,
                ledger_written=wrote,
                idempotent_replay=False,
                usage_record=priced,
            )

        if obs.idempotency_key:
            self._settled_by_key[obs.idempotency_key] = result
        self._settled_by_attempt[obs.attempt_id] = result
        return result

    def get_cost_summary(self, since: str, until: str, *, group_by: str | None = None) -> dict:
        return query.get_ai_cost(self.conn, since, until, group_by=group_by)


def make_usage_callback(
    service: HostedMeteringService,
    *,
    invite_code: str | None = None,
) -> Callable[[UsageObservation], MeteringResult]:
    """Build a SEAM-01 ``usage_callback`` for ``chat_cli.StandaloneChatRuntime``."""

    def _callback(obs: UsageObservation) -> MeteringResult:
        return service.record_observation(obs, invite_code=invite_code)

    return _callback


def build_hosted_runtime_config(
    *,
    invite_code: str | None = None,
    invite_gate: InviteGate | None = None,
    provider: str = "deepseek",
    model: str = "deepseek-flash",
    tariff_config: HostedTariffConfig | None = None,
) -> dict:
    """Build a config-only hosted-mode config projection without inventing credentials."""
    cfg_tariff = tariff_config or HostedTariffConfig(config_only=True)
    if invite_gate is not None:
        invite_gate.validate_invite(
            invite_code,
            min_balance_usd=cfg_tariff.reserve_usd,
            require_positive_balance=True,
        )
    elif not isinstance(invite_code, str) or not invite_code.strip():
        raise InviteRequiredError("invite_code_required_for_hosted_mode")

    return {
        "provider": provider,
        "model": model,
        "provider_route": {"kind": "hosted"},
        "hosted_metering": {
            "config_only": cfg_tariff.config_only,
            "pricing_version": pricing.PRICING_VERSION,
            "reserve_usd": cfg_tariff.reserve_usd,
            "invite_code_present": True,
        },
    }
