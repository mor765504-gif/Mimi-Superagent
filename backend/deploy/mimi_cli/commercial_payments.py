"""BZ11 Commercial Top-Up Payments (Official T0 Sandbox & Fail-Closed Live Gate).

Completely independent from ``payment_sandbox.py`` (which handles agent-pays-for-user
PAY/E3 flows). This module manages user top-ups into ``AccountBillingLedger``:

- Live mode fails closed with ``WAIT_COMMERCIAL`` unless both ``live_mode_enabled=True``
  and a verified ``LiveMerchantConfig`` (merchant ID, webhook secret, provider,
  terms, and tax/invoicing readiness) are explicitly configured.
- All amounts are ``Decimal`` / integer micro-CNY (``float`` raises ``TypeError``).
- Never stores PAN/CVV/PIN/raw card credentials and never trusts client redirect
  success pages as payment proof.
- Lifecycle: ``create_topup_order`` -> ``confirm_order`` ->
  ``create_sandbox_checkout`` -> ``handle_webhook`` (HMAC-SHA256 verified) ->
  ``reconcile_order_with_provider`` -> atomic credit to ``paid_balance_micro`` ->
  invoice/receipt -> ``refund_order`` (strictly limited to paid balance).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import re
import sqlite3
from typing import Any, Callable
import uuid

from .hosted_metering import (
    AccountBillingLedger,
    CurrencyMismatchError,
    DEFAULT_CURRENCY,
    DEFAULT_TARIFF_VERSION,
    HostedMeteringError,
    RefundNotAllowedError,
    decimal_to_micro,
    micro_to_decimal,
)

__all__ = [
    "CommercialPaymentError",
    "CommercialWaitError",
    "OrderNotFoundError",
    "OrderAccessDeniedError",
    "OrderStateError",
    "WebhookSignatureError",
    "WebhookReplayError",
    "DoubleCreditPreventedError",
    "AmountMismatchError",
    "SensitiveFieldForbiddenError",
    "UntrustedClientSuccessError",
    "LiveMerchantConfig",
    "sign_webhook_payload",
    "verify_webhook_signature",
    "CommercialPaymentService",
]

_FORBIDDEN_PAYMENT_KEYS = frozenset({
    "pan", "card_number", "cc_number", "cvv", "cvc", "cvv2", "cid",
    "security_code", "pin", "card_pin", "pay_password", "track1", "track2",
    "expiry", "exp_month", "exp_year",
})
_PAN_DIGITS_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


class CommercialPaymentError(HostedMeteringError):
    code = "COMMERCIAL_PAYMENT_ERROR"


class CommercialWaitError(CommercialPaymentError):
    code = "WAIT_COMMERCIAL"


class OrderNotFoundError(CommercialPaymentError):
    code = "ORDER_NOT_FOUND"


class OrderAccessDeniedError(CommercialPaymentError):
    code = "ORDER_ACCESS_DENIED"


class OrderStateError(CommercialPaymentError):
    code = "INVALID_ORDER_STATE"


class WebhookSignatureError(CommercialPaymentError):
    code = "INVALID_WEBHOOK_SIGNATURE"


class WebhookReplayError(CommercialPaymentError):
    code = "WEBHOOK_REPLAY_REJECTED"


class DoubleCreditPreventedError(CommercialPaymentError):
    code = "DOUBLE_CREDIT_PREVENTED"


class AmountMismatchError(CommercialPaymentError):
    code = "ORDER_AMOUNT_OR_CURRENCY_MISMATCH"


class SensitiveFieldForbiddenError(CommercialPaymentError):
    code = "SENSITIVE_PAYMENT_FIELD_FORBIDDEN"


class UntrustedClientSuccessError(CommercialPaymentError):
    code = "UNTRUSTED_CLIENT_SUCCESS_PAGE"


@dataclass(frozen=True)
class LiveMerchantConfig:
    """Explicit verified merchant authorization required before live payments open."""

    merchant_id: str
    provider: str
    webhook_secret: str
    terms_verified: bool = False
    provider_verified: bool = False
    tax_invoicing_ready: bool = False
    environment: str = "prod"

    def is_ready(self) -> bool:
        return bool(
            isinstance(self.merchant_id, str)
            and self.merchant_id.strip()
            and isinstance(self.provider, str)
            and self.provider.strip()
            and isinstance(self.webhook_secret, str)
            and self.webhook_secret.strip()
            and self.terms_verified
            and self.provider_verified
            and self.tax_invoicing_ready
            and self.environment == "prod"
        )


def _assert_no_sensitive_fields(obj: Any, *, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_low = str(k).lower()
            if key_low in _FORBIDDEN_PAYMENT_KEYS:
                raise SensitiveFieldForbiddenError(f"forbidden_payment_field:{path}{key_low}")
            _assert_no_sensitive_fields(v, path=f"{path}{key_low}.")
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_sensitive_fields(item, path=path)
    elif isinstance(obj, str):
        # Reject raw 13-19 digit PAN sequences if Luhn-like or raw card dump
        for match in _PAN_DIGITS_RE.finditer(obj):
            digits = re.sub(r"\D", "", match.group(0))
            if 13 <= len(digits) <= 19:
                raise SensitiveFieldForbiddenError("forbidden_pan_sequence_detected")


def sign_webhook_payload(payload: dict[str, Any], secret: str) -> str:
    """Compute canonical HMAC-SHA256 hex signature for a webhook payload."""
    if not isinstance(secret, str) or not secret.strip():
        raise WebhookSignatureError("webhook_secret_required")
    body = {k: v for k, v in payload.items() if k != "signature"}
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), encoded, hashlib.sha256).hexdigest()


def verify_webhook_signature(payload: dict[str, Any], signature: str | None, secret: str | None) -> bool:
    """Fail-closed constant-time HMAC-SHA256 verification."""
    if not isinstance(secret, str) or not secret.strip():
        return False
    if not isinstance(signature, str) or not signature.strip():
        return False
    expected = sign_webhook_payload(payload, secret)
    return hmac.compare_digest(expected, signature.strip().lower())


_PAYMENTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS billing_webhook_events (
  event_id     TEXT PRIMARY KEY,
  order_id     TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  status       TEXT NOT NULL,
  received_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS billing_receipts (
  receipt_id         TEXT PRIMARY KEY,
  order_id           TEXT UNIQUE NOT NULL,
  account_id         TEXT NOT NULL,
  environment        TEXT NOT NULL,
  provider           TEXT NOT NULL,
  provider_order_ref TEXT,
  currency           TEXT NOT NULL,
  amount_micro       INTEGER NOT NULL,
  refunded_micro     INTEGER NOT NULL DEFAULT 0,
  status             TEXT NOT NULL,
  issued_at          TEXT NOT NULL
);
"""


class CommercialPaymentService:
    """User commercial top-up payment lifecycle backed by AccountBillingLedger."""

    def __init__(
        self,
        ledger: AccountBillingLedger,
        *,
        webhook_secret: str = "sandbox-webhook-secret-local-only",
        live_mode_enabled: bool = False,
        live_merchant_config: LiveMerchantConfig | None = None,
        enforce_first_topup_min: bool = True,
        tariff_version: str = DEFAULT_TARIFF_VERSION,
        clock: Callable[[], str | datetime] | None = None,
    ):
        if not isinstance(ledger, AccountBillingLedger):
            raise TypeError("ledger must be an AccountBillingLedger instance")
        self.ledger = ledger
        self.conn: sqlite3.Connection = ledger.conn
        self._webhook_secret = webhook_secret
        self.live_mode_enabled = live_mode_enabled
        self.live_merchant_config = live_merchant_config
        self.enforce_first_topup_min = enforce_first_topup_min
        self.tariff_version = tariff_version
        self._clock = clock or ledger._clock
        self._init_tables()

    def _init_tables(self) -> None:
        with self.ledger._write_tx():
            self.conn.executescript(_PAYMENTS_SCHEMA_SQL)

    def _now(self) -> tuple[datetime, str]:
        if self._clock is None:
            dt = datetime.now(timezone.utc)
            return dt, dt.isoformat()
        raw = self._clock()
        if isinstance(raw, datetime):
            dt = raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return dt, dt.isoformat()

    def get_payment_availability(self, *, live: bool = False) -> dict[str, Any]:
        if not live:
            return {
                "available": True,
                "environment": "sandbox",
                "status": "SANDBOX_READY",
                "reason": None,
            }
        if not self.live_mode_enabled or self.live_merchant_config is None or not self.live_merchant_config.is_ready():
            return {
                "available": False,
                "environment": "prod",
                "status": "WAIT_COMMERCIAL",
                "reason": "live_merchant_authorization_and_terms_required",
            }
        return {
            "available": True,
            "environment": "prod",
            "status": "LIVE_READY",
            "merchant_id": self.live_merchant_config.merchant_id,
            "provider": self.live_merchant_config.provider,
        }

    def _require_live_if_needed(self, *, live: bool, environment: str) -> None:
        if live or environment == "prod":
            avail = self.get_payment_availability(live=True)
            if not avail["available"]:
                raise CommercialWaitError(
                    "WAIT_COMMERCIAL: live payment requires verified merchant config and live_mode_enabled=True",
                    code="WAIT_COMMERCIAL",
                )

    def _active_webhook_secret(self, environment: str) -> str:
        if environment == "prod":
            if self.live_merchant_config is None or not self.live_merchant_config.is_ready():
                raise CommercialWaitError("WAIT_COMMERCIAL: missing verified live webhook secret", code="WAIT_COMMERCIAL")
            return self.live_merchant_config.webhook_secret
        return self._webhook_secret

    def _order_dict(self, row: tuple[Any, ...]) -> dict[str, Any]:
        amt_micro = int(row[6])
        ref_micro = int(row[7])
        return {
            "order_id": row[0],
            "account_id": row[1],
            "order_type": row[2],
            "environment": row[3],
            "provider": row[4],
            "currency": row[5],
            "amount_micro": amt_micro,
            "amount_cny": str(micro_to_decimal(amt_micro)),
            "refunded_micro": ref_micro,
            "refunded_cny": str(micro_to_decimal(ref_micro)),
            "status": row[8],
            "idempotency_key": row[9],
            "provider_order_ref": row[10],
            "checkout_ref": row[11],
            "receipt_id": row[12],
            "confirmed_at": row[13],
            "expires_at": row[14],
            "settled_at": row[15],
            "metadata": json.loads(row[16]),
            "created_at": row[17],
            "updated_at": row[18],
        }

    def _get_order_locked(self, order_id: str) -> tuple[Any, ...]:
        row = self.conn.execute(
            """
            SELECT order_id, account_id, order_type, environment, provider, currency,
                   amount_micro, refunded_micro, status, idempotency_key,
                   provider_order_ref, checkout_ref, receipt_id,
                   confirmed_at, expires_at, settled_at, metadata_json, created_at, updated_at
            FROM billing_orders WHERE order_id = ?
            """,
            (order_id,),
        ).fetchone()
        if row is None:
            raise OrderNotFoundError(f"unknown_order:{order_id}")
        return row

    def get_order(self, order_id: str, *, account_id: str | None = None) -> dict[str, Any]:
        with self.ledger._lock:
            row = self._get_order_locked(order_id)
            if account_id is not None and row[1] != account_id:
                raise OrderAccessDeniedError("cross_account_order_access_denied")
            return self._order_dict(row)

    def create_topup_order(
        self,
        account_id: str,
        amount_cny: Decimal | int | str = Decimal("10.00"),
        *,
        currency: str = DEFAULT_CURRENCY,
        provider: str = "sandbox_alipay",
        idempotency_key: str | None = None,
        environment: str = "sandbox",
        live: bool = False,
        ttl_seconds: int = 900,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if currency != DEFAULT_CURRENCY:
            raise CurrencyMismatchError(f"unsupported_currency:{currency}")
        if metadata is not None:
            _assert_no_sensitive_fields(metadata)
        amount_micro = decimal_to_micro(amount_cny, allow_zero=False, field_name="amount_cny")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds_must_be_positive")
        self._require_live_if_needed(live=live, environment=environment)

        with self.ledger._write_tx():
            if idempotency_key is not None:
                existing = self.conn.execute(
                    "SELECT order_id, account_id FROM billing_orders WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    if existing[1] != account_id:
                        raise OrderAccessDeniedError("cross_account_order_idempotency_conflict")
                    return {**self.get_order(existing[0]), "idempotent_replay": True}

            self.ledger.ensure_account(account_id, currency=currency)
            if self.enforce_first_topup_min:
                prior_topup = self.conn.execute(
                    "SELECT 1 FROM billing_orders WHERE account_id = ? AND status IN ('SUCCEEDED', 'REFUNDED') LIMIT 1",
                    (account_id,),
                ).fetchone()
                if prior_topup is None:
                    tariff = self.ledger.get_tariff(self.tariff_version)
                    if amount_micro < tariff.first_topup_micro:
                        raise AmountMismatchError(
                            f"first_topup_below_minimum:{amount_micro}<{tariff.first_topup_micro}"
                        )

            now_dt, now_iso = self._now()
            expires_at = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
            # Split with '_' (outside _PAN_DIGITS_RE separator set [ -]) so 13-19 digit PAN regex never matches.
            order_hex = uuid.uuid4().hex
            order_id = f"ord-{order_hex[:8]}_{order_hex[8:14]}"
            self.conn.execute(
                """
                INSERT INTO billing_orders (
                  order_id, account_id, order_type, environment, provider, currency,
                  amount_micro, refunded_micro, status, idempotency_key,
                  provider_order_ref, checkout_ref, receipt_id,
                  confirmed_at, expires_at, settled_at, metadata_json, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    order_id, account_id, "topup", "prod" if live else environment, provider, currency,
                    amount_micro, 0, "CREATED", idempotency_key,
                    None, None, None,
                    None, expires_at, None,
                    json.dumps(metadata or {}, sort_keys=True, ensure_ascii=False),
                    now_iso, now_iso,
                ),
            )
            self.ledger.write_audit(
                actor=account_id,
                role="user",
                action="topup_order_created",
                target_type="order",
                target_id=order_id,
                environment="prod" if live else environment,
                idempotency_key=idempotency_key,
                details={"amount_micro": amount_micro, "currency": currency, "provider": provider},
            )
            return {**self.get_order(order_id), "idempotent_replay": False}

    def confirm_order(
        self,
        order_id: str,
        *,
        account_id: str,
        user_confirmed: bool = True,
    ) -> dict[str, Any]:
        if not user_confirmed:
            raise OrderStateError("explicit_user_confirmation_required")
        with self.ledger._write_tx():
            row = self._get_order_locked(order_id)
            if row[1] != account_id:
                raise OrderAccessDeniedError("cross_account_order_access_denied")
            now_dt, now_iso = self._now()
            if row[14] is not None and datetime.fromisoformat(row[14]) <= now_dt:
                self.conn.execute(
                    "UPDATE billing_orders SET status = 'EXPIRED', updated_at = ? WHERE order_id = ?",
                    (now_iso, order_id),
                )
                raise OrderStateError(f"order_expired:{order_id}")
            if row[8] == "CONFIRMED":
                return self._order_dict(row)
            if row[8] != "CREATED":
                raise OrderStateError(f"cannot_confirm_order_in_state:{row[8]}")
            self.conn.execute(
                "UPDATE billing_orders SET status = 'CONFIRMED', confirmed_at = ?, updated_at = ? WHERE order_id = ?",
                (now_iso, now_iso, order_id),
            )
            self.ledger.write_audit(
                actor=account_id,
                role="user",
                action="topup_order_confirmed",
                target_type="order",
                target_id=order_id,
                environment=row[3],
            )
            return self.get_order(order_id)

    def create_sandbox_checkout(
        self,
        order_id: str,
        *,
        account_id: str,
        return_url: str | None = None,
    ) -> dict[str, Any]:
        with self.ledger._write_tx():
            row = self._get_order_locked(order_id)
            if row[1] != account_id:
                raise OrderAccessDeniedError("cross_account_order_access_denied")
            now_dt, now_iso = self._now()
            if row[14] is not None and datetime.fromisoformat(row[14]) <= now_dt:
                self.conn.execute(
                    "UPDATE billing_orders SET status = 'EXPIRED', updated_at = ? WHERE order_id = ?",
                    (now_iso, order_id),
                )
                raise OrderStateError(f"order_expired:{order_id}")
            if row[8] == "CHECKOUT_PENDING":
                return {
                    "order_id": order_id,
                    "checkout_ref": row[11],
                    "provider_order_ref": row[10],
                    "status": "CHECKOUT_PENDING",
                    "client_success_untrusted": True,
                    "sandbox": row[3] != "prod",
                    "return_url": return_url,
                }
            if row[8] != "CONFIRMED":
                raise OrderStateError(f"order_must_be_confirmed_before_checkout:{row[8]}")

            checkout_ref = f"chk-{uuid.uuid4().hex[:12]}"
            provider_order_ref = f"prov-{uuid.uuid4().hex[:12]}"
            self.conn.execute(
                "UPDATE billing_orders SET status = 'CHECKOUT_PENDING', checkout_ref = ?, provider_order_ref = ?, updated_at = ? "
                "WHERE order_id = ?",
                (checkout_ref, provider_order_ref, now_iso, order_id),
            )
            return {
                "order_id": order_id,
                "account_id": account_id,
                "checkout_ref": checkout_ref,
                "provider_order_ref": provider_order_ref,
                "currency": row[5],
                "amount_cny": str(micro_to_decimal(int(row[6]))),
                "amount_micro": int(row[6]),
                "status": "CHECKOUT_PENDING",
                "client_success_untrusted": True,
                "sandbox": row[3] != "prod",
                "return_url": return_url,
            }

    def complete_from_client_redirect(self, order_id: str, *, account_id: str, query_params: dict[str, Any] | None = None) -> None:
        """Client success redirects are NEVER authoritative payment proof."""
        raise UntrustedClientSuccessError(
            f"client_redirect_cannot_settle_order:{order_id}"
        )

    def cancel_order(self, order_id: str, *, account_id: str, reason: str = "user_cancelled") -> dict[str, Any]:
        with self.ledger._write_tx():
            row = self._get_order_locked(order_id)
            if row[1] != account_id:
                raise OrderAccessDeniedError("cross_account_order_access_denied")
            if row[8] in ("SUCCEEDED", "REFUNDED"):
                raise OrderStateError(f"cannot_cancel_settled_order:{row[8]}")
            if row[8] == "CANCELLED":
                return self._order_dict(row)
            _, now_iso = self._now()
            self.conn.execute(
                "UPDATE billing_orders SET status = 'CANCELLED', updated_at = ? WHERE order_id = ?",
                (now_iso, order_id),
            )
            self.ledger.write_audit(
                actor=account_id,
                role="user",
                action="topup_order_cancelled",
                target_type="order",
                target_id=order_id,
                environment=row[3],
                details={"reason": reason},
            )
            return self.get_order(order_id)

    def _credit_and_issue_receipt_locked(
        self,
        *,
        order_row: tuple[Any, ...],
        provider_order_ref: str | None,
        source: str,
    ) -> dict[str, Any]:
        order_id = order_row[0]
        account_id = order_row[1]
        environment = order_row[3]
        provider = order_row[4]
        currency = order_row[5]
        amount_micro = int(order_row[6])
        now_dt, now_iso = self._now()

        # CAS guard prevents concurrent double-credit
        cur = self.conn.execute(
            "UPDATE billing_orders SET status = 'SUCCEEDED', provider_order_ref = COALESCE(?, provider_order_ref), "
            "settled_at = ?, updated_at = ? "
            "WHERE order_id = ? AND status IN ('CHECKOUT_PENDING', 'UNKNOWN_RECONCILE_REQUIRED')",
            (provider_order_ref, now_iso, now_iso, order_id),
        )
        if cur.rowcount != 1:
            raise DoubleCreditPreventedError(f"concurrent_or_duplicate_credit_blocked:{order_id}")

        amount_dec = micro_to_decimal(amount_micro)
        credit_res = self.ledger.credit_paid(
            account_id,
            amount_dec,
            currency=currency,
            idempotency_key=f"topup_credit:{order_id}",
            order_id=order_id,
            source_ref=provider_order_ref or order_id,
            actor="payment_service",
            environment=environment,
            metadata={"provider": provider, "source": source},
        )

        receipt_hex = uuid.uuid4().hex
        receipt_id = f"rcpt-{receipt_hex[:8]}_{receipt_hex[8:14]}"
        eff_prov_ref = provider_order_ref or order_row[10]
        self.conn.execute(
            """
            INSERT INTO billing_receipts (
              receipt_id, order_id, account_id, environment, provider,
              provider_order_ref, currency, amount_micro, refunded_micro, status, issued_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                receipt_id, order_id, account_id, environment, provider,
                eff_prov_ref, currency, amount_micro, 0, "ISSUED", now_iso,
            ),
        )
        self.conn.execute(
            "UPDATE billing_orders SET receipt_id = ?, updated_at = ? WHERE order_id = ?",
            (receipt_id, now_iso, order_id),
        )
        return {
            "order": self.get_order(order_id),
            "receipt": self.get_receipt(order_id),
            "balance": credit_res["balance"],
        }

    def handle_webhook(
        self,
        payload: dict[str, Any],
        signature: str,
        *,
        auto_credit: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("webhook_payload_must_be_dict")
        _assert_no_sensitive_fields(payload)

        order_id = payload.get("order_id")
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValueError("webhook_order_id_required")
        event_id = payload.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError("webhook_event_id_required")

        with self.ledger._write_tx():
            row = self._get_order_locked(order_id)
            secret = self._active_webhook_secret(row[3])
            if not verify_webhook_signature(payload, signature, secret):
                raise WebhookSignatureError("webhook_hmac_signature_verification_failed")

            # Replay check
            existing_evt = self.conn.execute(
                "SELECT event_id FROM billing_webhook_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if existing_evt is not None:
                raise WebhookReplayError(f"webhook_event_replay_rejected:{event_id}")

            # Validate account, currency, amount
            if payload.get("account_id") != row[1]:
                raise OrderAccessDeniedError("webhook_account_mismatch")
            if payload.get("currency") != row[5]:
                raise AmountMismatchError(f"webhook_currency_mismatch:{payload.get('currency')}!={row[5]}")
            if "amount_cny" in payload:
                payload_micro = decimal_to_micro(payload["amount_cny"], allow_zero=False, field_name="webhook_amount_cny")
            elif "amount_micro" in payload:
                amt_m = payload["amount_micro"]
                if isinstance(amt_m, bool) or not isinstance(amt_m, int):
                    raise TypeError("webhook_amount_micro_must_be_int")
                payload_micro = amt_m
            else:
                raise AmountMismatchError("webhook_amount_missing")

            if payload_micro != int(row[6]):
                raise AmountMismatchError(f"webhook_amount_mismatch:{payload_micro}!={row[6]}")

            now_dt, now_iso = self._now()
            if row[8] in ("CANCELLED", "EXPIRED"):
                raise OrderStateError(f"webhook_for_terminal_order:{row[8]}")
            if row[14] is not None and datetime.fromisoformat(row[14]) <= now_dt:
                self.conn.execute(
                    "UPDATE billing_orders SET status = 'EXPIRED', updated_at = ? WHERE order_id = ?",
                    (now_iso, order_id),
                )
                raise OrderStateError(f"webhook_for_expired_order:{order_id}")
            if row[8] in ("CREATED", "CONFIRMED"):
                raise OrderStateError(f"out_of_order_webhook_before_checkout:{row[8]}")
            if row[8] in ("SUCCEEDED", "REFUNDED"):
                raise DoubleCreditPreventedError(f"order_already_settled:{order_id}")

            payload_hash = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            self.conn.execute(
                "INSERT INTO billing_webhook_events (event_id, order_id, payload_hash, status, received_at) VALUES (?,?,?,?,?)",
                (event_id, order_id, payload_hash, str(payload.get("status", "UNKNOWN")), now_iso),
            )

            evt_status = str(payload.get("status", "")).upper()
            prov_ref = payload.get("provider_order_ref")
            if evt_status == "SUCCEEDED":
                if auto_credit:
                    res = self._credit_and_issue_receipt_locked(
                        order_row=row,
                        provider_order_ref=prov_ref,
                        source=f"webhook:{event_id}",
                    )
                    return {**res, "webhook_event_id": event_id, "reconciled": True}
                self.conn.execute(
                    "UPDATE billing_orders SET status = 'UNKNOWN_RECONCILE_REQUIRED', provider_order_ref = COALESCE(?, provider_order_ref), updated_at = ? "
                    "WHERE order_id = ?",
                    (prov_ref, now_iso, order_id),
                )
                return {"order": self.get_order(order_id), "webhook_event_id": event_id, "reconciled": False}
            elif evt_status == "FAILED":
                self.conn.execute(
                    "UPDATE billing_orders SET status = 'FAILED', updated_at = ? WHERE order_id = ?",
                    (now_iso, order_id),
                )
                return {"order": self.get_order(order_id), "webhook_event_id": event_id, "reconciled": True}
            else:
                self.conn.execute(
                    "UPDATE billing_orders SET status = 'UNKNOWN_RECONCILE_REQUIRED', updated_at = ? WHERE order_id = ?",
                    (now_iso, order_id),
                )
                return {"order": self.get_order(order_id), "webhook_event_id": event_id, "reconciled": False}

    def reconcile_order_with_provider(
        self,
        order_id: str,
        *,
        account_id: str | None = None,
        provider_query_fn: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        """Actively query provider status and reconcile pending/unknown orders without double-crediting."""
        with self.ledger._write_tx():
            row = self._get_order_locked(order_id)
            if account_id is not None and row[1] != account_id:
                raise OrderAccessDeniedError("cross_account_order_access_denied")
            order_dict = self._order_dict(row)
            resp = provider_query_fn(order_dict)
            if not isinstance(resp, dict):
                raise CommercialPaymentError("invalid_provider_reconcile_response")

            prov_status = str(resp.get("status", "")).upper()
            if "currency" in resp and resp["currency"] != row[5]:
                raise AmountMismatchError("reconcile_currency_mismatch")
            if "amount_cny" in resp:
                q_micro = decimal_to_micro(resp["amount_cny"], allow_zero=False, field_name="reconcile_amount_cny")
                if q_micro != int(row[6]):
                    raise AmountMismatchError("reconcile_amount_mismatch")

            _, now_iso = self._now()
            if row[8] in ("SUCCEEDED", "REFUNDED"):
                return {
                    "order": order_dict,
                    "receipt": self.get_receipt(order_id),
                    "already_credited": True,
                    "reconciled": True,
                    "balance": self.ledger.get_balance_summary(row[1]),
                }
            if row[8] in ("CANCELLED", "EXPIRED"):
                raise OrderStateError(f"cannot_reconcile_terminal_cancelled_or_expired_order:{row[8]}")

            if prov_status == "SUCCEEDED":
                res = self._credit_and_issue_receipt_locked(
                    order_row=row,
                    provider_order_ref=resp.get("provider_order_ref"),
                    source="provider_reconcile",
                )
                return {**res, "already_credited": False, "reconciled": True}
            if prov_status in ("FAILED", "CANCELLED", "EXPIRED"):
                self.conn.execute(
                    "UPDATE billing_orders SET status = ?, updated_at = ? WHERE order_id = ?",
                    (prov_status, now_iso, order_id),
                )
                return {
                    "order": self.get_order(order_id),
                    "already_credited": False,
                    "reconciled": True,
                    "balance": self.ledger.get_balance_summary(row[1]),
                }

            self.conn.execute(
                "UPDATE billing_orders SET status = 'UNKNOWN_RECONCILE_REQUIRED', updated_at = ? WHERE order_id = ?",
                (now_iso, order_id),
            )
            return {
                "order": self.get_order(order_id),
                "already_credited": False,
                "reconciled": False,
                "balance": self.ledger.get_balance_summary(row[1]),
            }

    def get_receipt(self, order_id: str, *, account_id: str | None = None) -> dict[str, Any] | None:
        with self.ledger._lock:
            row = self.conn.execute(
                """
                SELECT receipt_id, order_id, account_id, environment, provider,
                       provider_order_ref, currency, amount_micro, refunded_micro, status, issued_at
                FROM billing_receipts WHERE order_id = ?
                """,
                (order_id,),
            ).fetchone()
            if row is None:
                return None
            if account_id is not None and row[2] != account_id:
                raise OrderAccessDeniedError("cross_account_receipt_access_denied")
            return {
                "receipt_id": row[0],
                "order_id": row[1],
                "account_id": row[2],
                "environment": row[3],
                "sandbox": row[3] != "prod",
                "provider": row[4],
                "provider_order_ref": row[5],
                "currency": row[6],
                "amount_micro": int(row[7]),
                "amount_cny": str(micro_to_decimal(int(row[7]))),
                "refunded_micro": int(row[8]),
                "refunded_cny": str(micro_to_decimal(int(row[8]))),
                "status": row[9],
                "issued_at": row[10],
            }

    def refund_order(
        self,
        order_id: str,
        *,
        account_id: str,
        amount_cny: Decimal | int | str | None = None,
        reason: str = "user_requested",
        actor: str = "billing_admin",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        idem = idempotency_key or f"refund:{order_id}:{uuid.uuid4().hex[:8]}"
        with self.ledger._write_tx():
            row = self._get_order_locked(order_id)
            if row[1] != account_id:
                raise OrderAccessDeniedError("cross_account_order_access_denied")
            if row[8] not in ("SUCCEEDED", "REFUNDED"):
                raise OrderStateError(f"only_succeeded_orders_refundable:{row[8]}")

            order_amount = int(row[6])
            already_refunded = int(row[7])
            refundable_remaining = order_amount - already_refunded
            if refundable_remaining <= 0:
                raise RefundNotAllowedError(f"order_already_fully_refunded:{order_id}")

            if amount_cny is None:
                refund_micro = refundable_remaining
            else:
                refund_micro = decimal_to_micro(amount_cny, allow_zero=False, field_name="refund_amount_cny")
            if refund_micro > refundable_remaining:
                raise RefundNotAllowedError(
                    f"refund_exceeds_order_remaining:{refund_micro}>{refundable_remaining}"
                )

            refund_dec = micro_to_decimal(refund_micro)
            debit_res = self.ledger.debit_paid_for_refund(
                account_id,
                refund_dec,
                currency=row[5],
                idempotency_key=idem,
                order_id=order_id,
                actor=actor,
                reason=reason,
                environment=row[3],
            )
            _, now_iso = self._now()
            if not debit_res.get("idempotent_replay"):
                new_refunded = already_refunded + refund_micro
                new_status = "REFUNDED" if new_refunded >= order_amount else "SUCCEEDED"
                self.conn.execute(
                    "UPDATE billing_orders SET refunded_micro = ?, status = ?, updated_at = ? WHERE order_id = ?",
                    (new_refunded, new_status, now_iso, order_id),
                )
                self.conn.execute(
                    "UPDATE billing_receipts SET refunded_micro = ?, status = ? WHERE order_id = ?",
                    (new_refunded, "REFUNDED" if new_status == "REFUNDED" else "PARTIALLY_REFUNDED", order_id),
                )
            return {
                "order": self.get_order(order_id),
                "receipt": self.get_receipt(order_id),
                "refunded_micro": refund_micro,
                "refunded_cny": str(refund_dec),
                "idempotent_replay": bool(debit_res.get("idempotent_replay")),
                "balance": debit_res["balance"],
            }
