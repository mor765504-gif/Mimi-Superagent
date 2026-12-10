"""BZ14 Role-Separated Commercial Operations Controller & CLI.

Implements least-privilege, idempotent, audited commercial operations over
``AccountBillingLedger`` and ``CommercialPaymentService``:
- Roles: ``support_readonly``, ``billing_admin``, ``release_admin``, ``ops_auditor``.
- Environment isolation: ``sandbox`` / ``test`` vs ``prod`` cannot cross boundaries.
- Privacy boundary: explicitly forbids reading user chats, private files, or
  self-hosted environments; diagnostics require user consent and are redacted.
- No arbitrary balance overwrites; all credits/refunds are idempotent and audited.
- Tencent Cloud referral URL validation (``WAIT_REFERRAL`` when unverified) and
  confirmed-CPS-receipt recording (rejects click-based estimates).
- OTA channel / rollout / pause hooks and Official T0 capacity/rate-limit health.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import re
import sqlite3
from typing import Any, Callable, Sequence
from urllib.parse import urlparse
import uuid

from .commercial_payments import CommercialPaymentService
from .hosted_metering import (
    AccountBillingLedger,
    DEFAULT_CURRENCY,
    HostedMeteringError,
    decimal_to_micro,
    micro_to_decimal,
)

__all__ = [
    "OPS_ROLES",
    "OPS_ENVIRONMENTS",
    "CommercialOpsError",
    "OpsPermissionError",
    "EnvironmentIsolationError",
    "PrivacyBoundaryError",
    "ReferralValidationError",
    "CPSEstimateRejectedError",
    "OTAConfigError",
    "OpsActor",
    "CommercialOpsController",
    "build_ops_cli_parser",
    "run_ops_cli",
]

OPS_ROLES = frozenset({"support_readonly", "billing_admin", "release_admin", "ops_auditor"})
OPS_ENVIRONMENTS = frozenset({"sandbox", "test", "prod"})

_ALLOWED_TENCENT_HOSTS = frozenset({
    "cloud.tencent.com",
    "www.cloud.tencent.com",
    "intl.cloud.tencent.com",
    "buy.cloud.tencent.com",
    "curl.qcloud.com",
})

_FORBIDDEN_PRIVATE_KEYS = frozenset({
    "user_chats", "chat_history", "chat_transcript", "messages", "private_files",
    "local_files", "self_hosted_env", "env_vars", "ssh_private_key",
})
_SENSITIVE_REDACT_KEYS = frozenset({
    "secret", "token", "api_key", "apikey", "password", "passwd",
    "authorization", "cookie", "private_key", "pan", "cvv", "pin",
})
_SECRET_VAL_RE = re.compile(r"\b(?:sk_(?:live|test)_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._~+/-]{8,})\b")


class CommercialOpsError(HostedMeteringError):
    code = "COMMERCIAL_OPS_ERROR"


class OpsPermissionError(CommercialOpsError):
    code = "OPS_PERMISSION_DENIED"


class EnvironmentIsolationError(CommercialOpsError):
    code = "OPS_ENVIRONMENT_ISOLATION_VIOLATION"


class PrivacyBoundaryError(CommercialOpsError):
    code = "PRIVACY_BOUNDARY_FORBIDDEN"


class ReferralValidationError(CommercialOpsError):
    code = "INVALID_CLOUD_REFERRAL"


class CPSEstimateRejectedError(CommercialOpsError):
    code = "CPS_CLICK_ESTIMATE_REJECTED"


class OTAConfigError(CommercialOpsError):
    code = "INVALID_OTA_CONFIG"


@dataclass(frozen=True)
class OpsActor:
    actor_id: str
    role: str
    environment: str = "sandbox"

    def __post_init__(self) -> None:
        if not isinstance(self.actor_id, str) or not self.actor_id.strip():
            raise ValueError("actor_id_required")
        if self.role not in OPS_ROLES:
            raise OpsPermissionError(f"unknown_ops_role:{self.role}")
        if self.environment not in OPS_ENVIRONMENTS:
            raise EnvironmentIsolationError(f"unknown_environment:{self.environment}")


def _redact_support_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "[...]"
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        return _SECRET_VAL_RE.sub("[REDACTED]", value)
    if isinstance(value, list):
        return [_redact_support_value(v, depth=depth + 1) for v in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            kl = ks.lower()
            if kl in _FORBIDDEN_PRIVATE_KEYS:
                raise PrivacyBoundaryError(f"forbidden_private_context_key:{ks}")
            if any(tok in kl for tok in _SENSITIVE_REDACT_KEYS) and not kl.endswith("_ref"):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = _redact_support_value(v, depth=depth + 1)
        return out
    return str(value)


_OPS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ops_t0_health (
  environment         TEXT PRIMARY KEY,
  available           INTEGER NOT NULL DEFAULT 1,
  capacity_status     TEXT NOT NULL DEFAULT 'HEALTHY',
  rpm_limit           INTEGER NOT NULL DEFAULT 600,
  tpm_limit           INTEGER NOT NULL DEFAULT 1000000,
  active_utilization  INTEGER NOT NULL DEFAULT 0,
  rate_limit_active   INTEGER NOT NULL DEFAULT 0,
  loss_guard_blocked  INTEGER NOT NULL DEFAULT 0,
  upstream_provider   TEXT NOT NULL DEFAULT 'deepseek',
  notes               TEXT NOT NULL DEFAULT '',
  updated_by          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ops_cloud_referrals (
  referral_key   TEXT PRIMARY KEY,
  environment    TEXT NOT NULL,
  region         TEXT NOT NULL,
  product        TEXT NOT NULL,
  referral_url   TEXT,
  status         TEXT NOT NULL CHECK (status IN ('ACTIVE','WAIT_REFERRAL','DISABLED')),
  owner_verified INTEGER NOT NULL DEFAULT 0,
  updated_by     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ops_cps_receipts (
  receipt_id                TEXT PRIMARY KEY,
  environment               TEXT NOT NULL,
  order_ref                 TEXT NOT NULL,
  currency                  TEXT NOT NULL,
  confirmed_commission_micro INTEGER NOT NULL CHECK (confirmed_commission_micro >= 0),
  status                    TEXT NOT NULL CHECK (status IN ('CONFIRMED','VOIDED')),
  idempotency_key           TEXT UNIQUE NOT NULL,
  recorded_by               TEXT NOT NULL,
  recorded_at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ops_ota_channels (
  channel_key     TEXT PRIMARY KEY,
  environment     TEXT NOT NULL,
  channel         TEXT NOT NULL,
  rollout_percent INTEGER NOT NULL CHECK (rollout_percent >= 0 AND rollout_percent <= 100),
  paused          INTEGER NOT NULL DEFAULT 0,
  min_version     TEXT,
  notes           TEXT NOT NULL DEFAULT '',
  updated_by      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ops_support_tickets (
  ticket_id          TEXT PRIMARY KEY,
  environment        TEXT NOT NULL,
  account_id         TEXT NOT NULL,
  category           TEXT NOT NULL,
  summary            TEXT NOT NULL,
  diagnostics_json   TEXT,
  user_consent       INTEGER NOT NULL DEFAULT 0,
  status             TEXT NOT NULL DEFAULT 'OPEN',
  created_by         TEXT NOT NULL,
  created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ops_idempotency (
  idempotency_key TEXT PRIMARY KEY,
  action          TEXT NOT NULL,
  environment     TEXT NOT NULL,
  result_json     TEXT NOT NULL,
  created_at      TEXT NOT NULL
);
"""


class CommercialOpsController:
    """Role-separated, audited commercial ops controller."""

    def __init__(
        self,
        ledger: AccountBillingLedger,
        *,
        payment_service: CommercialPaymentService | None = None,
        environment: str = "sandbox",
        clock: Callable[[], str | datetime] | None = None,
    ):
        if environment not in OPS_ENVIRONMENTS:
            raise EnvironmentIsolationError(f"unknown_environment:{environment}")
        if ledger.default_environment != environment:
            raise EnvironmentIsolationError(
                f"ledger_environment_mismatch:{ledger.default_environment}!={environment}"
            )
        self.ledger = ledger
        self.conn: sqlite3.Connection = ledger.conn
        self.payment_service = payment_service or CommercialPaymentService(ledger)
        self.environment = environment
        self._clock = clock or ledger._clock
        self._init_tables()

    def _init_tables(self) -> None:
        with self.ledger._write_tx():
            self.conn.executescript(_OPS_SCHEMA_SQL)

    def _now_iso(self) -> str:
        if self._clock is None:
            return datetime.now(timezone.utc).isoformat()
        raw = self._clock()
        if isinstance(raw, datetime):
            dt = raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        return str(raw)

    def _authorize(self, actor: OpsActor, allowed_roles: frozenset[str] | set[str]) -> None:
        if not isinstance(actor, OpsActor):
            raise TypeError("actor_must_be_OpsActor")
        if actor.environment != self.environment:
            raise EnvironmentIsolationError(
                f"actor_environment_mismatch:{actor.environment}!={self.environment}"
            )
        if actor.role not in allowed_roles:
            raise OpsPermissionError(
                f"role_{actor.role}_not_authorized_for_operation:requires={sorted(allowed_roles)}"
            )

    def _check_idempotency_locked(self, action: str, idempotency_key: str | None) -> dict[str, Any] | None:
        if idempotency_key is None:
            return None
        row = self.conn.execute(
            "SELECT action, environment, result_json FROM ops_idempotency WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        if row[0] != action or row[1] != self.environment:
            raise CommercialOpsError(f"ops_idempotency_conflict:{idempotency_key}")
        res = json.loads(row[2])
        res["idempotent_replay"] = True
        return res

    def _save_idempotency_locked(self, action: str, idempotency_key: str | None, result: dict[str, Any]) -> None:
        if idempotency_key is None:
            return
        self.conn.execute(
            "INSERT OR IGNORE INTO ops_idempotency (idempotency_key, action, environment, result_json, created_at) "
            "VALUES (?,?,?,?,?)",
            (idempotency_key, action, self.environment, json.dumps(result, sort_keys=True, default=str), self._now_iso()),
        )

    # --- Explicit privacy-boundary guards (BZ14) ---

    def read_user_chats(self, actor: OpsActor, account_id: str) -> None:
        raise PrivacyBoundaryError("reading_user_chats_strictly_forbidden")

    def read_private_files(self, actor: OpsActor, account_id: str) -> None:
        raise PrivacyBoundaryError("reading_private_files_strictly_forbidden")

    def read_self_hosted_env(self, actor: OpsActor, account_id: str) -> None:
        raise PrivacyBoundaryError("reading_self_hosted_environment_strictly_forbidden")

    def get_account_entitlement_summary(
        self,
        actor: OpsActor,
        account_id: str,
        *,
        include_chats: bool = False,
        include_private_files: bool = False,
        include_self_hosted_env: bool = False,
    ) -> dict[str, Any]:
        if include_chats or include_private_files or include_self_hosted_env:
            raise PrivacyBoundaryError("ops_cannot_read_user_chats_private_files_or_self_hosted_env")
        self._authorize(actor, {"support_readonly", "billing_admin", "ops_auditor"})
        with self.ledger._lock:
            bal = self.ledger.get_balance_summary(account_id)
            orders = self.conn.execute(
                "SELECT order_id, status, amount_micro, refunded_micro, currency, environment, created_at "
                "FROM billing_orders WHERE account_id = ? AND environment = ? ORDER BY created_at DESC LIMIT 20",
                (account_id, self.environment),
            ).fetchall()
            pending_res = self.conn.execute(
                "SELECT reservation_id, reserved_micro, status, tariff_version, created_at "
                "FROM billing_reservations WHERE account_id = ? AND status = 'pending_settlement'",
                (account_id,),
            ).fetchall()
            self.ledger.write_audit(
                actor=actor.actor_id,
                role=actor.role,
                action="read_account_entitlement_summary",
                target_type="account",
                target_id=account_id,
                environment=self.environment,
                details={"privacy_scoped": True},
            )
            return {
                "environment": self.environment,
                "account_id": account_id,
                "balance": bal,
                "orders": [
                    {
                        "order_id": r[0],
                        "status": r[1],
                        "amount_cny": str(micro_to_decimal(int(r[2]))),
                        "refunded_cny": str(micro_to_decimal(int(r[3]))),
                        "currency": r[4],
                        "created_at": r[6],
                    }
                    for r in orders
                ],
                "pending_settlements": [
                    {
                        "reservation_id": r[0],
                        "reserved_cny": str(micro_to_decimal(int(r[1]))),
                        "status": r[2],
                        "tariff_version": r[3],
                        "created_at": r[4],
                    }
                    for r in pending_res
                ],
                "user_chats_accessed": False,
                "private_files_accessed": False,
                "self_hosted_env_accessed": False,
            }

    # --- Redemption & promo grants ---

    def mint_redemption_code(
        self,
        actor: OpsActor,
        *,
        credit_cny: Decimal | int | str,
        code: str | None = None,
        max_uses: int = 1,
        expires_at: str | None = None,
        promo_expires_at: str | None = None,
        label: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        with self.ledger._write_tx():
            prior = self._check_idempotency_locked("mint_redemption_code", idempotency_key)
            if prior is not None:
                return prior
            res = self.ledger.mint_redemption_code(
                code=code,
                credit_cny=credit_cny,
                max_uses=max_uses,
                expires_at=expires_at,
                promo_expires_at=promo_expires_at,
                label=label,
                actor=actor.actor_id,
                environment=self.environment,
                idempotency_key=idempotency_key,
            )
            res["idempotent_replay"] = False
            self._save_idempotency_locked("mint_redemption_code", idempotency_key, res)
            return res

    def revoke_redemption_code(
        self,
        actor: OpsActor,
        code_or_id: str,
        *,
        reason: str = "ops_revoked",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        with self.ledger._write_tx():
            prior = self._check_idempotency_locked("revoke_redemption_code", idempotency_key)
            if prior is not None:
                return prior
            res = self.ledger.revoke_redemption_code(
                code_or_id,
                actor=actor.actor_id,
                reason=reason,
                environment=self.environment,
                idempotency_key=idempotency_key,
            )
            res["idempotent_replay"] = False
            self._save_idempotency_locked("revoke_redemption_code", idempotency_key, res)
            return res

    def grant_promo_credit(
        self,
        actor: OpsActor,
        *,
        account_id: str,
        amount_cny: Decimal | int | str,
        reason: str,
        expires_at: str | None = None,
        idempotency_key: str,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("explicit_grant_reason_required")
        res = self.ledger.grant_promo_credit(
            account_id,
            amount_cny,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
            actor=actor.actor_id,
            reason=reason.strip(),
            environment=self.environment,
        )
        return res

    # --- Reconciliation & refunds ---

    def reconcile_order(
        self,
        actor: OpsActor,
        order_id: str,
        *,
        provider_query_fn: Callable[[dict[str, Any]], dict[str, Any]],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        order = self.payment_service.get_order(order_id)
        if order["environment"] != self.environment:
            raise EnvironmentIsolationError(
                f"order_environment_mismatch:{order['environment']}!={self.environment}"
            )
        res = self.payment_service.reconcile_order_with_provider(
            order_id,
            provider_query_fn=provider_query_fn,
        )
        self.ledger.write_audit(
            actor=actor.actor_id,
            role=actor.role,
            action="ops_reconcile_order",
            target_type="order",
            target_id=order_id,
            environment=self.environment,
            idempotency_key=idempotency_key,
            details={"status": res["order"]["status"], "already_credited": res.get("already_credited")},
        )
        return res

    def reconcile_pending_settlement(
        self,
        actor: OpsActor,
        reservation_id: str,
        *,
        account_id: str,
        idempotency_key: str,
        usage: dict[str, Any] | None = None,
        resolution: str = "settle",
        reason: str = "",
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        return self.ledger.reconcile_pending_settlement(
            reservation_id,
            account_id=account_id,
            idempotency_key=idempotency_key,
            usage=usage,
            resolution=resolution,
            actor=actor.actor_id,
            reason=reason,
            environment=self.environment,
        )

    def refund_order(
        self,
        actor: OpsActor,
        order_id: str,
        *,
        account_id: str,
        amount_cny: Decimal | int | str | None = None,
        reason: str = "ops_refund",
        idempotency_key: str,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        order = self.payment_service.get_order(order_id, account_id=account_id)
        if order["environment"] != self.environment:
            raise EnvironmentIsolationError(
                f"order_environment_mismatch:{order['environment']}!={self.environment}"
            )
        return self.payment_service.refund_order(
            order_id,
            account_id=account_id,
            amount_cny=amount_cny,
            reason=reason,
            actor=actor.actor_id,
            idempotency_key=idempotency_key,
        )

    def get_reconciliation_report(self, actor: OpsActor) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin", "ops_auditor"})
        with self.ledger._lock:
            orders = self.conn.execute(
                "SELECT status, COUNT(*), COALESCE(SUM(amount_micro), 0), COALESCE(SUM(refunded_micro), 0) "
                "FROM billing_orders WHERE environment = ? GROUP BY status",
                (self.environment,),
            ).fetchall()
            pending = self.conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(reserved_micro), 0) "
                "FROM billing_reservations WHERE status = 'pending_settlement'"
            ).fetchone()
            return {
                "environment": self.environment,
                "orders_by_status": {
                    r[0]: {
                        "count": int(r[1]),
                        "amount_cny": str(micro_to_decimal(int(r[2]))),
                        "refunded_cny": str(micro_to_decimal(int(r[3]))),
                    }
                    for r in orders
                },
                "pending_settlement_count": int(pending[0]),
                "pending_reserved_cny": str(micro_to_decimal(int(pending[1]))),
            }

    # --- Tariffs & loss guard ---

    def publish_tariff(
        self,
        actor: OpsActor,
        *,
        tariff_version: str,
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
        allow_below_cost: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        spec = self.ledger.publish_tariff(
            tariff_version=tariff_version,
            input_cached_per_m=input_cached_per_m,
            input_uncached_per_m=input_uncached_per_m,
            output_per_m=output_per_m,
            first_topup_cny=first_topup_cny,
            wholesale_peak=wholesale_peak,
            wholesale_offpeak=wholesale_offpeak,
            actor=actor.actor_id,
            environment=self.environment,
            allow_below_cost=allow_below_cost,
            idempotency_key=idempotency_key,
        )
        return spec.to_dict()

    def evaluate_tariff_loss_guard(
        self,
        actor: OpsActor,
        *,
        tariff_version: str,
        wholesale_peak: tuple[Decimal, Decimal, Decimal] | None = None,
        wholesale_offpeak: tuple[Decimal, Decimal, Decimal] | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        return self.ledger.check_tariff_loss_guard(
            tariff_version,
            wholesale_peak=wholesale_peak,
            wholesale_offpeak=wholesale_offpeak,
            actor=actor.actor_id,
            environment=self.environment,
        )

    # --- Official T0 capacity & rate-limit health ---

    def update_t0_capacity_health(
        self,
        actor: OpsActor,
        *,
        available: bool = True,
        capacity_status: str = "HEALTHY",
        rpm_limit: int = 600,
        tpm_limit: int = 1_000_000,
        active_utilization: int = 0,
        rate_limit_active: bool = False,
        loss_guard_blocked: bool = False,
        notes: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin", "release_admin"})
        if rpm_limit <= 0 or tpm_limit <= 0 or not (0 <= active_utilization <= 100):
            raise ValueError("invalid_capacity_or_utilization_bounds")
        with self.ledger._write_tx():
            now_iso = self._now_iso()
            self.conn.execute(
                """
                INSERT INTO ops_t0_health (
                  environment, available, capacity_status, rpm_limit, tpm_limit,
                  active_utilization, rate_limit_active, loss_guard_blocked,
                  upstream_provider, notes, updated_by, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(environment) DO UPDATE SET
                  available=excluded.available,
                  capacity_status=excluded.capacity_status,
                  rpm_limit=excluded.rpm_limit,
                  tpm_limit=excluded.tpm_limit,
                  active_utilization=excluded.active_utilization,
                  rate_limit_active=excluded.rate_limit_active,
                  loss_guard_blocked=excluded.loss_guard_blocked,
                  notes=excluded.notes,
                  updated_by=excluded.updated_by,
                  updated_at=excluded.updated_at
                """,
                (
                    self.environment, 1 if available else 0, capacity_status,
                    rpm_limit, tpm_limit, active_utilization,
                    1 if rate_limit_active else 0, 1 if loss_guard_blocked else 0,
                    "deepseek", notes, actor.actor_id, now_iso,
                ),
            )
            self.ledger.write_audit(
                actor=actor.actor_id,
                role=actor.role,
                action="update_t0_capacity_health",
                target_type="t0_health",
                target_id=self.environment,
                environment=self.environment,
                idempotency_key=idempotency_key,
                details={
                    "available": available,
                    "capacity_status": capacity_status,
                    "rate_limit_active": rate_limit_active,
                    "loss_guard_blocked": loss_guard_blocked,
                },
            )
            return self.get_t0_capacity_health(actor)

    def get_t0_capacity_health(self, actor: OpsActor) -> dict[str, Any]:
        self._authorize(actor, OPS_ROLES)
        with self.ledger._lock:
            row = self.conn.execute(
                "SELECT environment, available, capacity_status, rpm_limit, tpm_limit, "
                "active_utilization, rate_limit_active, loss_guard_blocked, upstream_provider, notes, updated_by, updated_at "
                "FROM ops_t0_health WHERE environment = ?",
                (self.environment,),
            ).fetchone()
            if row is None:
                return {
                    "environment": self.environment,
                    "available": True,
                    "capacity_status": "HEALTHY",
                    "rpm_limit": 600,
                    "tpm_limit": 1_000_000,
                    "active_utilization": 0,
                    "rate_limit_active": False,
                    "loss_guard_blocked": False,
                    "upstream_provider": "deepseek",
                    "notes": "default",
                }
            return {
                "environment": row[0],
                "available": bool(row[1]),
                "capacity_status": row[2],
                "rpm_limit": int(row[3]),
                "tpm_limit": int(row[4]),
                "active_utilization": int(row[5]),
                "rate_limit_active": bool(row[6]),
                "loss_guard_blocked": bool(row[7]),
                "upstream_provider": row[8],
                "notes": row[9],
                "updated_by": row[10],
                "updated_at": row[11],
            }

    # --- Tencent Cloud referral & confirmed CPS receipts (BZ05-06, BZ14) ---

    def configure_cloud_referral(
        self,
        actor: OpsActor,
        *,
        region: str,
        product: str,
        referral_url: str | None,
        owner_verified: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"billing_admin"})
        if not region.strip() or not product.strip():
            raise ReferralValidationError("region_and_product_required")

        if referral_url is None or not referral_url.strip() or not owner_verified:
            status = "WAIT_REFERRAL"
            stored_url = None
        else:
            parsed = urlparse(referral_url.strip())
            if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() not in _ALLOWED_TENCENT_HOSTS:
                raise ReferralValidationError(f"untrusted_tencent_referral_url:{referral_url}")
            status = "ACTIVE"
            stored_url = referral_url.strip()

        key = f"{self.environment}:{region.strip()}:{product.strip()}"
        with self.ledger._write_tx():
            now_iso = self._now_iso()
            self.conn.execute(
                """
                INSERT INTO ops_cloud_referrals (
                  referral_key, environment, region, product, referral_url,
                  status, owner_verified, updated_by, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(referral_key) DO UPDATE SET
                  referral_url=excluded.referral_url,
                  status=excluded.status,
                  owner_verified=excluded.owner_verified,
                  updated_by=excluded.updated_by,
                  updated_at=excluded.updated_at
                """,
                (
                    key, self.environment, region.strip(), product.strip(),
                    stored_url, status, 1 if owner_verified else 0, actor.actor_id, now_iso,
                ),
            )
            self.ledger.write_audit(
                actor=actor.actor_id,
                role=actor.role,
                action="configure_cloud_referral",
                target_type="cloud_referral",
                target_id=key,
                environment=self.environment,
                idempotency_key=idempotency_key,
                details={"status": status, "owner_verified": owner_verified},
            )
            return {
                "referral_key": key,
                "environment": self.environment,
                "region": region.strip(),
                "product": product.strip(),
                "referral_url": stored_url,
                "status": status,
                "owner_verified": owner_verified,
                "updated_at": now_iso,
            }

    def record_cps_receipt(
        self,
        actor: OpsActor,
        *,
        receipt_id: str,
        order_ref: str,
        confirmed_commission_cny: Decimal | int | str,
        currency: str = DEFAULT_CURRENCY,
        estimated_from_clicks: bool = False,
        click_count: int | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Record ONLY confirmed CPS receipts; reject click-based commission estimates."""
        self._authorize(actor, {"billing_admin"})
        if estimated_from_clicks or click_count is not None:
            raise CPSEstimateRejectedError("cps_commission_cannot_be_estimated_from_clicks")
        if not isinstance(receipt_id, str) or not receipt_id.strip():
            raise CPSEstimateRejectedError("confirmed_cps_receipt_id_required")
        if not isinstance(order_ref, str) or not order_ref.strip():
            raise CPSEstimateRejectedError("confirmed_cps_order_ref_required")
        if currency != DEFAULT_CURRENCY:
            raise CommercialOpsError(f"unsupported_currency:{currency}")

        comm_micro = decimal_to_micro(
            confirmed_commission_cny,
            allow_zero=True,
            field_name="confirmed_commission_cny",
        )
        idem = idempotency_key or f"cps:{self.environment}:{receipt_id.strip()}"

        with self.ledger._write_tx():
            existing = self.conn.execute(
                "SELECT receipt_id, order_ref, confirmed_commission_micro, status, recorded_at "
                "FROM ops_cps_receipts WHERE idempotency_key = ? OR receipt_id = ?",
                (idem, receipt_id.strip()),
            ).fetchone()
            if existing is not None:
                return {
                    "receipt_id": existing[0],
                    "order_ref": existing[1],
                    "confirmed_commission_micro": int(existing[2]),
                    "confirmed_commission_cny": str(micro_to_decimal(int(existing[2]))),
                    "status": existing[3],
                    "recorded_at": existing[4],
                    "idempotent_replay": True,
                }
            now_iso = self._now_iso()
            self.conn.execute(
                "INSERT INTO ops_cps_receipts "
                "(receipt_id, environment, order_ref, currency, confirmed_commission_micro, status, idempotency_key, recorded_by, recorded_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    receipt_id.strip(), self.environment, order_ref.strip(),
                    currency, comm_micro, "CONFIRMED", idem, actor.actor_id, now_iso,
                ),
            )
            self.ledger.write_audit(
                actor=actor.actor_id,
                role=actor.role,
                action="record_confirmed_cps_receipt",
                target_type="cps_receipt",
                target_id=receipt_id.strip(),
                environment=self.environment,
                idempotency_key=idem,
                details={"order_ref": order_ref.strip(), "confirmed_commission_micro": comm_micro},
            )
            return {
                "receipt_id": receipt_id.strip(),
                "order_ref": order_ref.strip(),
                "confirmed_commission_micro": comm_micro,
                "confirmed_commission_cny": str(micro_to_decimal(comm_micro)),
                "status": "CONFIRMED",
                "recorded_at": now_iso,
                "idempotent_replay": False,
            }

    # --- OTA channel / rollout / pause hooks ---

    def configure_ota_channel(
        self,
        actor: OpsActor,
        *,
        channel: str,
        rollout_percent: int,
        paused: bool = False,
        min_version: str | None = None,
        notes: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"release_admin"})
        if not isinstance(channel, str) or not channel.strip():
            raise OTAConfigError("ota_channel_required")
        if isinstance(rollout_percent, bool) or not isinstance(rollout_percent, int) or not (0 <= rollout_percent <= 100):
            raise OTAConfigError("rollout_percent_must_be_0_to_100")

        ch = channel.strip()
        key = f"{self.environment}:{ch}"
        with self.ledger._write_tx():
            prior = self._check_idempotency_locked("configure_ota_channel", idempotency_key)
            if prior is not None:
                return prior
            now_iso = self._now_iso()
            self.conn.execute(
                """
                INSERT INTO ops_ota_channels (
                  channel_key, environment, channel, rollout_percent, paused, min_version, notes, updated_by, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(channel_key) DO UPDATE SET
                  rollout_percent=excluded.rollout_percent,
                  paused=excluded.paused,
                  min_version=excluded.min_version,
                  notes=excluded.notes,
                  updated_by=excluded.updated_by,
                  updated_at=excluded.updated_at
                """,
                (key, self.environment, ch, rollout_percent, 1 if paused else 0, min_version, notes, actor.actor_id, now_iso),
            )
            self.ledger.write_audit(
                actor=actor.actor_id,
                role=actor.role,
                action="configure_ota_channel",
                target_type="ota_channel",
                target_id=key,
                environment=self.environment,
                idempotency_key=idempotency_key,
                details={"rollout_percent": rollout_percent, "paused": paused, "min_version": min_version},
            )
            out = {
                "environment": self.environment,
                "channel": ch,
                "rollout_percent": rollout_percent,
                "paused": paused,
                "min_version": min_version,
                "notes": notes,
                "updated_by": actor.actor_id,
                "updated_at": now_iso,
                "idempotent_replay": False,
            }
            self._save_idempotency_locked("configure_ota_channel", idempotency_key, out)
            return out

    def pause_ota_rollout(
        self,
        actor: OpsActor,
        *,
        channel: str,
        reason: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"release_admin"})
        ch = channel.strip()
        key = f"{self.environment}:{ch}"
        with self.ledger._write_tx():
            row = self.conn.execute(
                "SELECT rollout_percent, min_version FROM ops_ota_channels WHERE channel_key = ?",
                (key,),
            ).fetchone()
            pct = int(row[0]) if row else 0
            min_ver = row[1] if row else None
            return self.configure_ota_channel(
                actor,
                channel=ch,
                rollout_percent=pct,
                paused=True,
                min_version=min_ver,
                notes=f"PAUSED:{reason}",
                idempotency_key=idempotency_key,
            )

    def get_ota_status(self, actor: OpsActor, *, channel: str | None = None) -> list[dict[str, Any]]:
        self._authorize(actor, OPS_ROLES)
        with self.ledger._lock:
            if channel is not None:
                rows = self.conn.execute(
                    "SELECT channel, rollout_percent, paused, min_version, notes, updated_by, updated_at "
                    "FROM ops_ota_channels WHERE environment = ? AND channel = ?",
                    (self.environment, channel.strip()),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT channel, rollout_percent, paused, min_version, notes, updated_by, updated_at "
                    "FROM ops_ota_channels WHERE environment = ? ORDER BY channel ASC",
                    (self.environment,),
                ).fetchall()
            return [
                {
                    "environment": self.environment,
                    "channel": r[0],
                    "rollout_percent": int(r[1]),
                    "paused": bool(r[2]),
                    "min_version": r[3],
                    "notes": r[4],
                    "updated_by": r[5],
                    "updated_at": r[6],
                }
                for r in rows
            ]

    # --- Redacted support tickets ---

    def create_support_ticket(
        self,
        actor: OpsActor,
        *,
        account_id: str,
        category: str,
        summary: str,
        diagnostic_context: dict[str, Any] | None = None,
        user_consent: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._authorize(actor, {"support_readonly", "billing_admin"})
        if diagnostic_context is not None and not user_consent:
            raise PrivacyBoundaryError("diagnostic_context_requires_explicit_user_consent")
        safe_diag = _redact_support_value(diagnostic_context) if diagnostic_context is not None else None
        safe_summary = _redact_support_value(summary)

        with self.ledger._write_tx():
            prior = self._check_idempotency_locked("create_support_ticket", idempotency_key)
            if prior is not None:
                return prior
            tid = f"tkt-{uuid.uuid4().hex[:12]}"
            now_iso = self._now_iso()
            self.conn.execute(
                "INSERT INTO ops_support_tickets "
                "(ticket_id, environment, account_id, category, summary, diagnostics_json, user_consent, status, created_by, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    tid, self.environment, account_id, category, safe_summary,
                    json.dumps(safe_diag, sort_keys=True, ensure_ascii=False) if safe_diag is not None else None,
                    1 if user_consent else 0, "OPEN", actor.actor_id, now_iso,
                ),
            )
            self.ledger.write_audit(
                actor=actor.actor_id,
                role=actor.role,
                action="create_support_ticket",
                target_type="support_ticket",
                target_id=tid,
                environment=self.environment,
                idempotency_key=idempotency_key,
                details={"account_id": account_id, "category": category, "user_consent": user_consent},
            )
            out = {
                "ticket_id": tid,
                "environment": self.environment,
                "account_id": account_id,
                "category": category,
                "summary": safe_summary,
                "diagnostics": safe_diag,
                "user_consent": user_consent,
                "status": "OPEN",
                "created_at": now_iso,
                "idempotent_replay": False,
            }
            self._save_idempotency_locked("create_support_ticket", idempotency_key, out)
            return out

    def list_audit_logs(self, actor: OpsActor, *, limit: int = 100) -> list[dict[str, Any]]:
        self._authorize(actor, {"ops_auditor", "billing_admin", "release_admin"})
        with self.ledger._lock:
            rows = self.conn.execute(
                "SELECT audit_id, actor, role, action, target_type, target_id, environment, idempotency_key, details_json, created_at "
                "FROM commercial_audit_log WHERE environment = ? ORDER BY created_at DESC LIMIT ?",
                (self.environment, limit),
            ).fetchall()
            return [
                {
                    "audit_id": r[0],
                    "actor": r[1],
                    "role": r[2],
                    "action": r[3],
                    "target_type": r[4],
                    "target_id": r[5],
                    "environment": r[6],
                    "idempotency_key": r[7],
                    "details": json.loads(r[8]),
                    "created_at": r[9],
                }
                for r in rows
            ]


def build_ops_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mimi-commercial-ops")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--role", required=True, choices=sorted(OPS_ROLES))
    parser.add_argument("--env", default="sandbox", choices=sorted(OPS_ENVIRONMENTS))

    sub = parser.add_subparsers(dest="command", required=True)

    p_acct = sub.add_parser("account-summary")
    p_acct.add_argument("--account-id", required=True)

    p_mint = sub.add_parser("mint-code")
    p_mint.add_argument("--credit-cny", required=True)
    p_mint.add_argument("--max-uses", type=int, default=1)
    p_mint.add_argument("--label", default="")
    p_mint.add_argument("--idempotency-key", default=None)

    p_revoke = sub.add_parser("revoke-code")
    p_revoke.add_argument("--code-id", required=True)
    p_revoke.add_argument("--reason", default="ops_revoked")

    p_grant = sub.add_parser("grant-credit")
    p_grant.add_argument("--account-id", required=True)
    p_grant.add_argument("--amount-cny", required=True)
    p_grant.add_argument("--reason", required=True)
    p_grant.add_argument("--idempotency-key", required=True)

    p_t0 = sub.add_parser("t0-health")
    p_t0.add_argument("--capacity-status", default=None)
    p_t0.add_argument("--rate-limit-active", action="store_true")

    p_ota = sub.add_parser("ota-set")
    p_ota.add_argument("--channel", required=True)
    p_ota.add_argument("--rollout-percent", type=int, required=True)
    p_ota.add_argument("--paused", action="store_true")

    p_cps = sub.add_parser("cps-receipt")
    p_cps.add_argument("--receipt-id", required=True)
    p_cps.add_argument("--order-ref", required=True)
    p_cps.add_argument("--commission-cny", required=True)

    p_aud = sub.add_parser("audit-log")
    p_aud.add_argument("--limit", type=int, default=50)

    return parser


def run_ops_cli(argv: Sequence[str], *, controller: CommercialOpsController) -> dict[str, Any]:
    parser = build_ops_cli_parser()
    args = parser.parse_args(list(argv))
    actor = OpsActor(actor_id=args.actor, role=args.role, environment=args.env)

    if args.command == "account-summary":
        return controller.get_account_entitlement_summary(actor, args.account_id)
    if args.command == "mint-code":
        return controller.mint_redemption_code(
            actor,
            credit_cny=Decimal(args.credit_cny),
            max_uses=args.max_uses,
            label=args.label,
            idempotency_key=args.idempotency_key,
        )
    if args.command == "revoke-code":
        return controller.revoke_redemption_code(actor, args.code_id, reason=args.reason)
    if args.command == "grant-credit":
        return controller.grant_promo_credit(
            actor,
            account_id=args.account_id,
            amount_cny=Decimal(args.amount_cny),
            reason=args.reason,
            idempotency_key=args.idempotency_key,
        )
    if args.command == "t0-health":
        if args.capacity_status is not None or args.rate_limit_active:
            return controller.update_t0_capacity_health(
                actor,
                capacity_status=args.capacity_status or "HEALTHY",
                rate_limit_active=args.rate_limit_active,
            )
        return controller.get_t0_capacity_health(actor)
    if args.command == "ota-set":
        return controller.configure_ota_channel(
            actor,
            channel=args.channel,
            rollout_percent=args.rollout_percent,
            paused=args.paused,
        )
    if args.command == "cps-receipt":
        return controller.record_cps_receipt(
            actor,
            receipt_id=args.receipt_id,
            order_ref=args.order_ref,
            confirmed_commission_cny=Decimal(args.commission_cny),
        )
    if args.command == "audit-log":
        return {"logs": controller.list_audit_logs(actor, limit=args.limit)}
    raise CommercialOpsError(f"unknown_cli_command:{args.command}")
