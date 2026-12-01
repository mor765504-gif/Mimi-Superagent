"""PAY01-PAY02 Payment Sandbox, Sensitive-Field Redactor & MGRS E3/G12 User Takeover Gate."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets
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



def _format_sandbox_amount(minor: int, currency: str) -> str:
    # Accounted zero-decimal currencies in this sandbox. Provider wire units
    # are a separate contract and are not changed by this display helper.
    if currency in {"KRW", "JPY"}:
        return f"{minor} {currency}"
    major, fraction = divmod(minor, 100)
    return f"{major}.{fraction:02d} {currency}"


class PaymentSandboxService:
    """Server-authoritative sandbox payment & MGRS E3/G12 takeover coordinator."""

    def __init__(
        self,
        *,
        signing_key: str | None = None,
        clock: Callable[[], datetime] | None = None,
        quote_ttl_seconds: int = 300,
    ):
        self._signing_key = signing_key or secrets.token_hex(32)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._default_ttl = quote_ttl_seconds
        self._lock = threading.RLock()
        self._orders: dict[str, SandboxOrder] = {}
        self._by_idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._refund_idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._audit_log: list[dict[str, Any]] = []

    @property
    def signing_key(self) -> str:
        return self._signing_key

    def _log(self, event: str, data: dict[str, Any]) -> None:
        self._audit_log.append({
            "timestamp": self._clock().isoformat(),
            "event": event,
            "data": redact_sensitive_payment_data(data),
        })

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
    ) -> SandboxOrder:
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
            self._log("order.created", {
                "order_id": oid,
                "principal": order.principal,
                "provider": provider,
                "amount_minor": server_total,
                "currency": order.currency,
            })
        return order

    def build_checkout_summary_block(self, order_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            payload = {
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
            return sign_commerce_block(payload, secret_key=self._signing_key)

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

            self._log("order.price_changed", {
                "order_id": order.order_id,
                "previous_amount_minor": prev,
                "current_amount_minor": new_minor,
            })

            alert = {
                "type": "PriceChangeAlert",
                "order_ref": order.order_id,
                "provider": order.provider,
                "merchant_name": order.merchant_name,
                "currency": order.currency,
                "previous_amount_minor": prev,
                "current_amount_minor": new_minor,
                "previous_amount_display": _format_sandbox_amount(prev, order.currency),
                "current_amount_display": _format_sandbox_amount(new_minor, order.currency),
                "requires_reconfirmation": True,
                "sandbox_mode": order.sandbox_mode,
            }
            return sign_commerce_block(alert, secret_key=self._signing_key)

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

            gate_block = sign_commerce_block({
                "type": "UserTakeoverGate",
                "order_ref": order.order_id,
                "provider": order.provider,
                "merchant_id": order.merchant_id,
                "merchant_name": order.merchant_name,
                "amount_minor": order.amount_minor,
                "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
                "currency": order.currency,
                "takeover_nonce": nonce,
                "checkout_url": checkout_url or f"https://sandbox.mimi.local/checkout/{order.provider}/{order.order_id}",
                "pause_observation": True,
                "mgrs_policy": "E3_G12_USER_FINAL_TAKEOVER",
                "sandbox_mode": order.sandbox_mode,
            }, secret_key=self._signing_key)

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
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")

            challenge = order.active_challenge
            if challenge is None or challenge.consumed or challenge.takeover_nonce != takeover_nonce:
                raise MGRSE3G12Violation("invalid_or_consumed_takeover_nonce")
            if now >= challenge.expires_at:
                raise QuoteExpiredError(f"takeover_challenge_expired:{order.order_id}")
            if challenge.amount_minor != order.amount_minor or (order.price_reconfirm_required and challenge.amount_minor != order.amount_minor):
                raise PriceChangeReconfirmRequiredError("price_changed_after_challenge")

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
            )
            order.active_approval = approval
            self._log("order.takeover_confirmed", {
                "order_id": order.order_id,
                "approval_id": approval.approval_id,
                "amount_minor": order.amount_minor,
            })
            return approval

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
                return {**prior, "idempotent_replay": True}

            if order.status == "UNKNOWN":
                raise DoubleChargePreventedError("order_unknown_must_reconcile_not_recharge")
            if order.status == "SUCCEEDED":
                raise DoubleChargePreventedError("order_already_succeeded")
            if order.price_reconfirm_required:
                raise PriceChangeReconfirmRequiredError("price_change_must_be_reconfirmed")
            if self._clock() >= order.quote_expires_at:
                order.status = "EXPIRED"
                order.updated_at = self._clock().isoformat()
                raise QuoteExpiredError(f"quote_expired:{order.order_id}")

            self._verify_approval(order, approval)

            effect_id = hashlib.sha256(f"{order.order_id}:{idem}".encode("utf-8")).hexdigest()[:24]
            order.effect_id = effect_id
            order.idempotency_key = idem
            order.status = "PROCESSING"
            order.updated_at = self._clock().isoformat()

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
                res = {"status": "FAILED", "order_ref": order.order_id, "effect_id": effect_id, "sandbox_mode": order.sandbox_mode}
                self._by_idempotency[(order_id, idem)] = res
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
        }
        self._by_idempotency[(order.order_id, idempotency_key)] = res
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
        receipt_block = sign_commerce_block({
            "type": "PaymentReceipt",
            "receipt_id": order.receipt_id,
            "order_ref": order.order_id,
            "effect_id": effect_id,
            "provider": order.provider,
            "provider_tx_id": provider_tx_id,
            "merchant_id": order.merchant_id,
            "merchant_name": order.merchant_name,
            "amount_minor": order.amount_minor,
            "amount_display": _format_sandbox_amount(order.amount_minor, order.currency),
            "currency": order.currency,
            "provider_status": "succeeded",
            "issued_at": order.updated_at,
            "sandbox_mode": order.sandbox_mode,
        }, secret_key=self._signing_key)
        res = {
            "status": "SUCCEEDED",
            "order_ref": order.order_id,
            "receipt_id": order.receipt_id,
            "effect_id": effect_id,
            "provider_tx_id": provider_tx_id,
            "genui_block": receipt_block,
            "idempotent_replay": False,
        }
        self._by_idempotency[(order.order_id, idempotency_key)] = res
        self._log("order.succeeded", {
            "order_id": order.order_id,
            "receipt_id": order.receipt_id,
            "effect_id": effect_id,
            "amount_minor": order.amount_minor,
        })
        return res

    def reconcile_unknown_payment(
        self,
        order_id: str,
        *,
        principal: str,
        adapter: Callable[[str, str], dict[str, Any]],
    ) -> dict[str, Any]:
        """Reconcile an UNKNOWN order via provider readback by (order_id, effect_id); never double charges."""
        with self._lock:
            order = self._require_order(order_id, principal=principal)
            if order.status != "UNKNOWN" or not order.effect_id:
                raise PaymentSandboxError(f"order_not_in_unknown_state:{order.status}", code="NOT_UNKNOWN")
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
                if order.idempotency_key:
                    self._by_idempotency[(order.order_id, order.idempotency_key)] = res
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
            self._log("order.refunded", {"order_id": order.order_id, "refunded_minor": refund_amt})
            return res
