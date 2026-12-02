"""PAY03: Cross-Surface Payment & Authentication Handoff Protocol (Mimi Life + Computer Use / WPE).

Design & Security Invariants:
- Capability `PAY03`: serves BOTH Mimi Life AND all Computer Use / WPE tasks.
- Supports third-party merchant payments across:
  `wechat_pay`, `alipay`, `apple_pay`, `google_pay`, `saved_merchant_card`, `raw_merchant_qr`,
  `paypal`, `shop_pay`.
- Supports generic authentication handoff via the same protocol (`handoff_kind="auth"`):
  `oauth_login`, `sms_otp`, `bank_auth`, `passkey`.
- Yongen Custody Separation:
  * `merchant_of_record == "third_party_merchant"`
  * `yongen_custody == False`
  * Strictly separate from T0 top-up/subscription (`PAY01`/`PAY02`).
- Origin & Cryptographic Binding:
  * URLs match the registered merchant/order origin or an allowlisted checkout endpoint
    for the selected payment channel. Callback and readback origins remain merchant-bound.
  * Every handoff session binds `order_id`, `handoff_id`, single-use `nonce`,
    `auth_context_hash`, and `paired_device_id`.
  * Spent nonces cannot be replayed; cross-principal device or session access is denied.
- MGRS E3/G12 & Sensitive Data Protection:
  * User approval requires `actor == "user"` and `user_authenticated is True`;
    `model_approved`, `auto_approve`, and `skip_user_takeover` are strictly blocked.
  * Reuses `payment_sandbox.py` redaction/detection (`redact_sensitive_text`,
    `contains_sensitive_payment_fields`, `redact_sensitive_payment_data`) so raw PAN,
    CVV, PIN, passwords, or secrets are never extracted, stored, or emitted.
- State Machine:
  `CREATED` -> `AWAITING_USER_APPROVAL` -> `DISPATCHED_TO_DEVICE` / `LOCAL_CASHIER_OR_QR`
  -> `DEVICE_LAUNCHED` -> `RETURNED_PENDING_MERCHANT_READBACK` ->
  `CONFIRMED_PAID` | `MERCHANT_FAILED` | `RECONCILIATION_UNKNOWN` | `FALLBACK_MANUAL_TAKEOVER` | `CANCELLED`.
  A handoff that expires before return moves to `EXPIRED` and cannot dispatch or reconnect.
- CRITICAL RULE:
  Mobile App / Universal Link / App Link return callback NEVER directly marks an order paid.
  It transitions strictly to `RETURNED_PENDING_MERCHANT_READBACK` and requires real
  `merchant_order_readback` verification before `CONFIRMED_PAID` + task resume + receipt emission.
"""
from __future__ import annotations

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
from typing import Any, Callable, Mapping
from urllib.parse import unquote, urlsplit
import uuid

from deploy.mimi_cli.payment_sandbox import (
    MGRSE3G12Violation,
    SensitiveDataLeakageError,
    _load_or_create_signing_key,
    _strip_payload_for_sensitivity_check,
    _strip_verified_hex_metadata,
    contains_sensitive_payment_fields,
    redact_sensitive_payment_data,
    redact_sensitive_text,
    sign_commerce_block,
    verify_commerce_block,
)

__all__ = [
    "AUTH_TYPES",
    "CAPABILITY_ID",
    "HANDOFF_KINDS",
    "HANDOFF_STATES",
    "PAYMENT_CHANNELS",
    "REFERENCE_PROVENANCE",
    "TASK_SURFACES",
    "CrossPrincipalAccessError",
    "InvalidHandoffStateError",
    "MerchantReadbackError",
    "NonceReplayError",
    "PairedDeviceRecord",
    "PaymentHandoffError",
    "PaymentHandoffService",
    "PaymentHandoffSession",
    "RegisteredMerchantRecord",
    "UntrustedOriginError",
    "classify_wpe_redirect",
    "compute_auth_context_hash",
    "normalize_origin",
]

CAPABILITY_ID = "PAY03"

HANDOFF_KINDS: tuple[str, ...] = ("payment", "auth")

PAYMENT_CHANNELS: tuple[str, ...] = (
    "wechat_pay",
    "alipay",
    "apple_pay",
    "google_pay",
    "saved_merchant_card",
    "raw_merchant_qr",
    "paypal",
    "shop_pay",
)

AUTH_TYPES: tuple[str, ...] = (
    "oauth_login",
    "sms_otp",
    "bank_auth",
    "passkey",
)

TASK_SURFACES: tuple[str, ...] = (
    "mimi_life",
    "computer_use",
    "wpe",
    "macos_desktop",
    "ios_app",
    "android_app",
)

HANDOFF_STATES: tuple[str, ...] = (
    "CREATED",
    "AWAITING_USER_APPROVAL",
    "DISPATCHED_TO_DEVICE",
    "LOCAL_CASHIER_OR_QR",
    "DEVICE_LAUNCHED",
    "RETURNED_PENDING_MERCHANT_READBACK",
    "CONFIRMED_PAID",
    "MERCHANT_FAILED",
    "RECONCILIATION_UNKNOWN",
    "FALLBACK_MANUAL_TAKEOVER",
    "CANCELLED",
    "EXPIRED",
)

TERMINAL_STATES: frozenset[str] = frozenset({
    "CONFIRMED_PAID",
    "MERCHANT_FAILED",
    "CANCELLED",
    "EXPIRED",
})

_VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({
        "AWAITING_USER_APPROVAL",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
    }),
    "AWAITING_USER_APPROVAL": frozenset({
        "DISPATCHED_TO_DEVICE",
        "LOCAL_CASHIER_OR_QR",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
        "EXPIRED",
    }),
    "DISPATCHED_TO_DEVICE": frozenset({
        "DEVICE_LAUNCHED",
        "RETURNED_PENDING_MERCHANT_READBACK",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
        "EXPIRED",
    }),
    "LOCAL_CASHIER_OR_QR": frozenset({
        "RETURNED_PENDING_MERCHANT_READBACK",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
        "EXPIRED",
    }),
    "DEVICE_LAUNCHED": frozenset({
        "RETURNED_PENDING_MERCHANT_READBACK",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
        "EXPIRED",
    }),
    "RETURNED_PENDING_MERCHANT_READBACK": frozenset({
        "CONFIRMED_PAID",
        "MERCHANT_FAILED",
        "RECONCILIATION_UNKNOWN",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
    }),
    "RECONCILIATION_UNKNOWN": frozenset({
        "CONFIRMED_PAID",
        "MERCHANT_FAILED",
        "FALLBACK_MANUAL_TAKEOVER",
        "CANCELLED",
    }),
    "FALLBACK_MANUAL_TAKEOVER": frozenset({
        "RETURNED_PENDING_MERCHANT_READBACK",
        "DISPATCHED_TO_DEVICE",
        "LOCAL_CASHIER_OR_QR",
        "CANCELLED",
        "EXPIRED",
    }),
    "CONFIRMED_PAID": frozenset(),
    "MERCHANT_FAILED": frozenset({"CANCELLED"}),
    "CANCELLED": frozenset(),
    "EXPIRED": frozenset({"CANCELLED"}),
}

_OFFICIAL_PAYMENT_ENDPOINTS = {
    "https://paypal.com": ("paypal", "/checkoutnow"),
    "https://www.paypal.com": ("paypal", "/checkoutnow"),
    "https://sandbox.paypal.com": ("paypal", ""),
    "https://www.sandbox.paypal.com": ("paypal", ""),
    "https://shop.app": ("shop_pay", "/pay"),
    "https://pay.shopify.com": ("shop_pay", ""),
    "https://wx.tenpay.com": ("wechat_pay", ""),
    "https://pay.weixin.qq.com": ("wechat_pay", ""),
    "https://openapi.alipay.com": ("alipay", ""),
    "https://mclient.alipay.com": ("alipay", ""),
    "https://qr.alipay.com": ("alipay", ""),
}

_FORBIDDEN_T0_SCOPES = frozenset({
    "t0_topup",
    "t0_subscription",
    "pay01",
    "pay02",
    "yongen_topup",
    "yongen_subscription",
})

_SAFE_HEX_KEYS = frozenset({
    "auth_context_hash",
    "nonce",
    "dispatch_nonce",
    "callback_nonce",
    "approval_nonce",
    "handoff_id",
    "order_id",
    "receipt_id",
    "host_signature",
    "signature_alg",
    "paired_device_id",
    "approval_signature",
})

REFERENCE_PROVENANCE: dict[str, dict[str, str]] = {
    "ios": {
        "pattern": "UIApplication.open + NSUserActivity Universal Links",
        "bridge": "ios/Mimi/PaymentHandoffBridge.swift",
        "invariant": "App return only transitions to RETURNED_PENDING_MERCHANT_READBACK",
    },
    "android": {
        "pattern": "Intent(ACTION_VIEW) + App Links + PackageManager signing-cert SHA-256 verification",
        "bridge": "android/app/src/main/kotlin/com/mimi/android/agent/handoff/PaymentHandoffBridge.kt",
        "invariant": "App return only transitions to RETURNED_PENDING_MERCHANT_READBACK",
    },
    "macos": {
        "pattern": "Local cashier window / raw merchant QR / send-to-paired-phone handoff",
        "bridge": "deploy/mimi_cli/payment_handoff.py",
        "invariant": "Sensitive input pauses passive screen/SSE observation",
    },
    "wpe": {
        "pattern": "WPE/Computer Use redirect classifier + pause/resume barrier",
        "bridge": "deploy/mimi_cli/payment_handoff.py#classify_wpe_redirect",
        "invariant": "Untrusted origin redirects blocked; WPE paused during user takeover",
    },
    "remote_relay": {
        "pattern": "Paired-device single-use nonce relay via configurable base URL",
        "bridge": "frontend/server/features/payment_handoff/feature.py",
        "invariant": "Zero hardcoded production domains; cross-principal device access denied",
    },
}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class PaymentHandoffError(RuntimeError):
    code: str = "PAYMENT_HANDOFF_ERROR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class UntrustedOriginError(PaymentHandoffError):
    code = "UNTRUSTED_MERCHANT_ORIGIN"


class NonceReplayError(PaymentHandoffError):
    code = "NONCE_REPLAY_DETECTED"


class CrossPrincipalAccessError(PermissionError):
    code: str = "CROSS_PRINCIPAL_DEVICE_ACCESS_DENIED"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class InvalidHandoffStateError(PaymentHandoffError):
    code = "INVALID_HANDOFF_STATE"


class MerchantReadbackError(PaymentHandoffError):
    code = "WAIT_MERCHANT_READBACK"


# ---------------------------------------------------------------------------
# Helpers & Origin / Context Binding
# ---------------------------------------------------------------------------

def _utc_now(clock: Callable[[], datetime] | None = None) -> datetime:
    dt = clock() if clock is not None else datetime.now(timezone.utc)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else (80 if scheme == "http" else -1)


def normalize_origin(
    url_or_origin: str,
    *,
    allow_loopback_http: bool = True,
) -> str:
    """Validate and normalize an origin string to `scheme://host[:port]`."""
    if not isinstance(url_or_origin, str) or not url_or_origin.strip():
        raise UntrustedOriginError("Origin or URL must be a non-empty string")
    raw = url_or_origin.strip()
    if "\\" in raw or any(c.isspace() or ord(c) < 32 for c in raw):
        raise UntrustedOriginError("Origin or URL contains invalid characters")
    parsed = urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        raise UntrustedOriginError(f"Unsupported URL scheme: {scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise UntrustedOriginError("URL must not contain embedded userinfo credentials")
    host = (parsed.hostname or "").lower()
    if not host:
        raise UntrustedOriginError("URL must contain a valid hostname")
    if scheme == "http":
        if not (allow_loopback_http and host in ("127.0.0.1", "localhost", "::1")):
            raise UntrustedOriginError("Plain HTTP origins are forbidden except loopback")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UntrustedOriginError("Invalid port in URL") from exc
    if port is None or port == _default_port(scheme):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _official_payment_channel(origin: str, path: str) -> str | None:
    endpoint = _OFFICIAL_PAYMENT_ENDPOINTS.get(origin)
    if endpoint is None:
        return None
    channel, path_prefix = endpoint
    if path_prefix:
        if path != path_prefix and not path.startswith(f"{path_prefix}/"):
            return None
        decoded_path = unquote(path)
        if "\\" in decoded_path or any(part in (".", "..") for part in decoded_path.split("/")):
            return None
    return channel


def _validate_url_against_origins(
    url: str,
    allowed_origins: tuple[str, ...],
    *,
    allow_loopback_http: bool = True,
    label: str = "target_url",
    official_payment_channel: str | None = None,
) -> str:
    if not isinstance(url, str) or not url.strip():
        raise UntrustedOriginError(f"{label} must be a non-empty URL")
    clean = url.strip()
    parsed = urlsplit(clean)
    if parsed.scheme.lower() in ("javascript", "data", "vbscript", "file"):
        raise UntrustedOriginError(f"Forbidden URL scheme in {label}: {parsed.scheme!r}")
    origin = normalize_origin(clean, allow_loopback_http=allow_loopback_http)
    official_channel = _official_payment_channel(origin, parsed.path)
    if origin not in allowed_origins and (official_channel is None or official_channel != official_payment_channel):
        raise UntrustedOriginError(
            f"{label} origin {origin!r} does not match registered merchant origins {list(allowed_origins)}"
        )
    return clean


def _validate_app_launch_url(
    app_launch_url: str,
    *,
    allowed_origins: tuple[str, ...],
    allowed_native_schemes: tuple[str, ...] = (),
    allow_loopback_http: bool = True,
    official_payment_channel: str | None = None,
) -> str:
    clean = app_launch_url.strip()
    parsed = urlsplit(clean)
    scheme = (parsed.scheme or "").lower()
    if scheme in ("javascript", "data", "vbscript", "file", ""):
        raise UntrustedOriginError(f"Forbidden app_launch_url scheme: {scheme!r}")
    if scheme in ("http", "https"):
        return _validate_url_against_origins(
            clean,
            allowed_origins,
            allow_loopback_http=allow_loopback_http,
            label="app_launch_url",
            official_payment_channel=official_payment_channel,
        )
    if scheme not in allowed_native_schemes:
        raise UntrustedOriginError(
            f"Native app_launch_url scheme {scheme!r} is not authorized for this channel"
        )
    return clean


def compute_auth_context_hash(
    *,
    principal: str,
    order_id: str,
    handoff_id: str,
    merchant_origin: str,
    handoff_kind: str,
    channel_or_auth_type: str,
    amount_minor: int,
    currency: str,
    task_id: str,
    task_surface: str,
    paired_device_id: str,
) -> str:
    """Compute canonical SHA-256 binding hash across principal, order, handoff, merchant, and device."""
    canonical = json.dumps(
        {
            "principal": principal,
            "order_id": order_id,
            "handoff_id": handoff_id,
            "merchant_origin": merchant_origin,
            "handoff_kind": handoff_kind,
            "channel_or_auth_type": channel_or_auth_type,
            "amount_minor": amount_minor,
            "currency": currency,
            "task_id": task_id,
            "task_surface": task_surface,
            "paired_device_id": paired_device_id,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _channel_allowed_native_schemes(handoff_kind: str, channel: str | None, auth_type: str | None) -> tuple[str, ...]:
    if handoff_kind == "payment":
        if channel == "wechat_pay":
            return ("weixin", "wechat")
        if channel == "alipay":
            return ("alipays", "alipay")
        return ()
    return ()


def _strip_handoff_hex_for_check(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("signature_alg") == "hmac-sha256" and isinstance(value.get("host_signature"), str):
            value = _strip_verified_hex_metadata(value)
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if k in _SAFE_HEX_KEYS and isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._:-]{6,128}", v):
                continue
            cleaned[k] = _strip_handoff_hex_for_check(v)
        return cleaned
    if isinstance(value, list):
        return [_strip_handoff_hex_for_check(v) for v in value]
    return _strip_payload_for_sensitivity_check(value)


def _assert_no_sensitive_fields(value: Any, *, reason: str = "sensitive_payment_field_forbidden") -> None:
    cleaned = _strip_handoff_hex_for_check(value)
    if contains_sensitive_payment_fields(cleaned):
        raise SensitiveDataLeakageError(reason)


def _enforce_mgrs_user_actor(
    *,
    actor: str,
    user_authenticated: bool,
    extra_flags: Mapping[str, Any] | None = None,
) -> None:
    if str(actor or "").strip().lower() != "user":
        raise MGRSE3G12Violation(f"actor_cannot_approve_handoff:{actor}")
    if user_authenticated is not True:
        raise MGRSE3G12Violation("user_authentication_required_for_handoff")
    flags = extra_flags or {}
    if flags.get("model_approved") is True or flags.get("auto_approve") is True or flags.get("skip_user_takeover") is True:
        raise MGRSE3G12Violation("model_or_auto_approval_forbidden")


# ---------------------------------------------------------------------------
# WPE Redirect Classifier
# ---------------------------------------------------------------------------

_REDIRECT_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "payment",
        "wechat_pay",
        "MOBILE_OR_QR_HANDOFF",
        re.compile(r"(?:^weixin://|^wechat://|wx\.tenpay\.com|pay\.weixin\.qq\.com|wechatpay|wxpay)", re.I),
    ),
    (
        "payment",
        "alipay",
        "MOBILE_OR_QR_HANDOFF",
        re.compile(r"(?:^alipays?://|openapi\.alipay\.com|mclient\.alipay\.com|qr\.alipay\.com|alipay)", re.I),
    ),
    (
        "payment",
        "apple_pay",
        "LOCAL_OR_IOS_HANDOFF",
        re.compile(r"(?:apple-pay|applepay|apple\.com/apple-pay)", re.I),
    ),
    (
        "payment",
        "google_pay",
        "LOCAL_OR_ANDROID_HANDOFF",
        re.compile(r"(?:pay\.google\.com|google-pay|googlepay)", re.I),
    ),
    (
        "payment",
        "raw_merchant_qr",
        "QR_HANDOFF",
        re.compile(r"(?:qr[_-]?pay|cashier[_-]?qr|scan[_-]?to[_-]?pay|qr_code=)", re.I),
    ),
    (
        "auth",
        "passkey",
        "PASSKEY_AUTH_HANDOFF",
        re.compile(r"(?:webauthn|passkey|fido2)", re.I),
    ),
    (
        "auth",
        "bank_auth",
        "BANK_AUTH_HANDOFF",
        re.compile(r"(?:3ds|three-d-secure|acs|bank[-_]?auth|sca[-_]?challenge)", re.I),
    ),
    (
        "auth",
        "sms_otp",
        "SMS_OTP_HANDOFF",
        re.compile(r"(?:sms[-_]?otp|otp[-_]?verify|phone[-_]?verify|2fa/sms)", re.I),
    ),
    (
        "auth",
        "oauth_login",
        "OAUTH_HANDOFF",
        re.compile(r"(?:oauth2?|/authorize\b|oidc|sso/login|casdoor)", re.I),
    ),
    (
        "payment",
        "saved_merchant_card",
        "LOCAL_CASHIER_OR_QR",
        re.compile(r"(?:saved[-_]?card|merchant[-_]?pay|/checkout\b|/cashier\b)", re.I),
    ),
)


def classify_wpe_redirect(
    url: str,
    *,
    registered_merchant_origin: str | None = None,
    page_hints: Mapping[str, Any] | None = None,
    allow_loopback_http: bool = True,
) -> dict[str, Any]:
    """Classify a WPE / Computer Use browser redirect URL into PAY03 handoff metadata."""
    if not isinstance(url, str) or not url.strip():
        return {
            "detected": False,
            "trusted": False,
            "action": "IGNORE_EMPTY",
            "handoff_kind": None,
            "channel": None,
            "auth_type": None,
            "redacted_url": "",
        }
    clean = url.strip()
    redacted_url = redact_sensitive_text(clean)
    parsed = urlsplit(clean)
    scheme = (parsed.scheme or "").lower()
    if scheme in ("javascript", "data", "vbscript", "file"):
        return {
            "detected": True,
            "trusted": False,
            "action": "BLOCK_UNTRUSTED_ORIGIN",
            "reason": "FORBIDDEN_SCHEME",
            "handoff_kind": None,
            "channel": None,
            "auth_type": None,
            "redacted_url": redacted_url,
        }

    trusted = True
    origin: str | None = None
    official_channel: str | None = None
    if scheme in ("http", "https"):
        try:
            origin = normalize_origin(clean, allow_loopback_http=allow_loopback_http)
        except UntrustedOriginError as exc:
            return {
                "detected": True,
                "trusted": False,
                "action": "BLOCK_UNTRUSTED_ORIGIN",
                "reason": exc.code,
                "handoff_kind": None,
                "channel": None,
                "auth_type": None,
                "redacted_url": redacted_url,
            }
        official_channel = _official_payment_channel(origin, parsed.path)
        if registered_merchant_origin:
            expected_origin = normalize_origin(
                registered_merchant_origin,
                allow_loopback_http=allow_loopback_http,
            )
            if origin != expected_origin and official_channel is None:
                trusted = False

    hints_str = ""
    if page_hints:
        hints_str = json.dumps(redact_sensitive_payment_data(dict(page_hints)), ensure_ascii=False)
    haystack = f"{clean} {hints_str}"

    matched_kind: str | None = None
    matched_subtype: str | None = None
    matched_action = "NO_HANDOFF_NEEDED"
    if official_channel is not None:
        matched_kind = "payment"
        matched_subtype = official_channel
        matched_action = (
            "LOCAL_CASHIER_OR_QR" if official_channel in ("paypal", "shop_pay") else "MOBILE_OR_QR_HANDOFF"
        )
    else:
        for kind, subtype, action, pattern in _REDIRECT_RULES:
            if pattern.search(haystack):
                matched_kind = kind
                matched_subtype = subtype
                matched_action = action
                break

    if not trusted:
        return {
            "detected": True,
            "trusted": False,
            "action": "BLOCK_UNTRUSTED_ORIGIN",
            "reason": "ORIGIN_MISMATCH",
            "origin": origin,
            "registered_merchant_origin": registered_merchant_origin,
            "handoff_kind": matched_kind,
            "channel": matched_subtype if matched_kind == "payment" else None,
            "auth_type": matched_subtype if matched_kind == "auth" else None,
            "redacted_url": redacted_url,
        }

    return {
        "detected": matched_kind is not None,
        "trusted": True,
        "action": matched_action,
        "origin": origin,
        "handoff_kind": matched_kind,
        "channel": matched_subtype if matched_kind == "payment" else None,
        "auth_type": matched_subtype if matched_kind == "auth" else None,
        "pause_wpe_observation": matched_kind is not None,
        "redacted_url": redacted_url,
    }


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass
class PairedDeviceRecord:
    device_id: str
    principal: str
    platform: str  # "ios" | "android" | "macos" | "web"
    device_name: str
    reachable: bool = True
    installed_channels: tuple[str, ...] = PAYMENT_CHANNELS
    app_package: str | None = None
    signing_cert_sha256: str | None = None
    revoked: bool = False
    registered_at: str = ""


@dataclass
class RegisteredMerchantRecord:
    merchant_id: str
    merchant_name: str
    merchant_origin: str
    allowed_app_origins: tuple[str, ...] = ()
    registered_at: str = ""


@dataclass
class PaymentHandoffSession:
    handoff_id: str
    order_id: str
    principal: str
    task_id: str
    task_surface: str
    handoff_kind: str  # "payment" | "auth"
    channel: str | None
    auth_type: str | None
    merchant_id: str
    merchant_name: str
    merchant_origin: str
    allowed_app_origins: tuple[str, ...]
    target_url: str
    original_cashier_url: str
    raw_merchant_qr_payload: str | None
    app_launch_url: str | None
    amount_minor: int
    currency: str
    paired_device_id: str
    auth_context_hash: str
    nonce: str
    nonce_spent: bool
    status: str
    merchant_of_record: str = "third_party_merchant"
    yongen_custody: bool = False
    billing_scope: str = "third_party_merchant_handoff"
    excluded_from_t0_topup: bool = True
    passive_observation_paused: bool = False
    wpe_paused: bool = False
    task_resumed: bool = False
    user_approved_at: str | None = None
    approval_actor: str | None = None
    dispatched_mode: str | None = None
    fallback_reason: str | None = None
    fallback_metadata: dict[str, Any] | None = None
    callback_received_at: str | None = None
    callback_claims_ignored: bool = False
    merchant_readback_status: str | None = None
    merchant_tx_id: str | None = None
    receipt_id: str | None = None
    receipt_block: dict[str, Any] | None = None
    expires_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(minutes=15))
    created_at: str = ""
    updated_at: str = ""


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PaymentHandoffService:
    """PAY03 Coordinator for Mimi Life + Computer Use / WPE third-party payment & auth handoff."""

    def __init__(
        self,
        *,
        signing_key: str | None = None,
        signing_key_path: Path | str | None = None,
        state_db_path: Path | str | None = None,
        relay_base_url: str | None = None,
        app_return_scheme: str = "mimi",
        universal_link_base_url: str | None = None,
        session_ttl_seconds: int = 900,
        allow_loopback_http: bool = True,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._clock = lambda: _utc_now(clock)
        self._session_ttl_seconds = max(30, int(session_ttl_seconds))
        self._allow_loopback_http = bool(allow_loopback_http)
        self._app_return_scheme = (app_return_scheme or "mimi").strip().lower()

        env_relay = os.environ.get("MIMI_HANDOFF_RELAY_URL", "").strip()
        raw_relay = relay_base_url if relay_base_url is not None else env_relay
        self._relay_base_url = (
            normalize_origin(raw_relay, allow_loopback_http=self._allow_loopback_http)
            if raw_relay
            else None
        )

        env_ul = os.environ.get("MIMI_HANDOFF_UNIVERSAL_LINK_BASE_URL", "").strip()
        raw_ul = universal_link_base_url if universal_link_base_url is not None else env_ul
        self._universal_link_base_url = (
            normalize_origin(raw_ul, allow_loopback_http=self._allow_loopback_http)
            if raw_ul
            else None
        )

        if signing_key:
            self._signing_key = signing_key
        elif signing_key_path is not None:
            self._signing_key = _load_or_create_signing_key(Path(signing_key_path))
        else:
            self._signing_key = secrets.token_hex(32)

        self._devices: dict[str, PairedDeviceRecord] = {}
        self._merchants: dict[str, RegisteredMerchantRecord] = {}
        self._sessions: dict[str, PaymentHandoffSession] = {}
        self._spent_nonces: set[str] = set()
        self._audit_log: list[dict[str, Any]] = []
        self._conn: sqlite3.Connection | None = None

        if state_db_path is not None:
            self._init_sqlite_store(Path(state_db_path))
            self._load_from_sqlite()

    @property
    def signing_key(self) -> str:
        return self._signing_key

    @property
    def capability_id(self) -> str:
        return CAPABILITY_ID

    @property
    def relay_base_url(self) -> str | None:
        return self._relay_base_url

    @property
    def universal_link_base_url(self) -> str | None:
        return self._universal_link_base_url

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    # ------------------------------------------------------------------
    # SQLite WAL Persistence (0o600)
    # ------------------------------------------------------------------

    def _init_sqlite_store(self, db_path: Path) -> None:
        resolved = db_path.expanduser().resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(resolved.parent, 0o700)
        except OSError:
            pass
        conn = sqlite3.connect(str(resolved), check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            os.chmod(resolved, 0o600)
        except OSError:
            pass
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoff_devices (
                device_id TEXT PRIMARY KEY,
                principal TEXT NOT NULL,
                platform TEXT NOT NULL,
                device_name TEXT NOT NULL,
                reachable INTEGER NOT NULL,
                installed_channels_json TEXT NOT NULL,
                app_package TEXT,
                signing_cert_sha256 TEXT,
                revoked INTEGER NOT NULL,
                registered_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoff_merchants (
                merchant_id TEXT PRIMARY KEY,
                merchant_name TEXT NOT NULL,
                merchant_origin TEXT NOT NULL,
                allowed_app_origins_json TEXT NOT NULL,
                registered_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoff_sessions (
                handoff_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoff_spent_nonces (
                nonce_hash TEXT PRIMARY KEY,
                handoff_id TEXT NOT NULL,
                spent_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoff_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event TEXT NOT NULL,
                data_json TEXT NOT NULL
            )
            """
        )
        self._conn = conn

    def _load_from_sqlite(self) -> None:
        if self._conn is None:
            return
        for row in self._conn.execute("SELECT * FROM handoff_devices"):
            dev = PairedDeviceRecord(
                device_id=row["device_id"],
                principal=row["principal"],
                platform=row["platform"],
                device_name=row["device_name"],
                reachable=bool(row["reachable"]),
                installed_channels=tuple(json.loads(row["installed_channels_json"])),
                app_package=row["app_package"],
                signing_cert_sha256=row["signing_cert_sha256"],
                revoked=bool(row["revoked"]),
                registered_at=row["registered_at"],
            )
            self._devices[dev.device_id] = dev

        for row in self._conn.execute("SELECT * FROM handoff_merchants"):
            merch = RegisteredMerchantRecord(
                merchant_id=row["merchant_id"],
                merchant_name=row["merchant_name"],
                merchant_origin=row["merchant_origin"],
                allowed_app_origins=tuple(json.loads(row["allowed_app_origins_json"])),
                registered_at=row["registered_at"],
            )
            self._merchants[merch.merchant_id] = merch

        for row in self._conn.execute("SELECT payload_json FROM handoff_sessions"):
            raw = json.loads(row["payload_json"])
            raw["expires_at"] = datetime.fromisoformat(raw["expires_at"])
            raw["allowed_app_origins"] = tuple(raw.get("allowed_app_origins") or ())
            sess = PaymentHandoffSession(**raw)
            if sess.task_resumed and sess.status != "CONFIRMED_PAID":
                # Repair sessions persisted by the old reconnect path.
                sess.task_resumed = False
                if sess.status != "CANCELLED":
                    sess.wpe_paused = True
                    sess.passive_observation_paused = True
            self._sessions[sess.handoff_id] = sess

        for row in self._conn.execute("SELECT nonce_hash FROM handoff_spent_nonces"):
            self._spent_nonces.add(row["nonce_hash"])

        for row in self._conn.execute("SELECT timestamp, event, data_json FROM handoff_audit_log ORDER BY id ASC"):
            self._audit_log.append({
                "timestamp": row["timestamp"],
                "event": row["event"],
                "data": json.loads(row["data_json"]),
            })

    def _persist_device(self, dev: PairedDeviceRecord) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """
            INSERT INTO handoff_devices (
                device_id, principal, platform, device_name, reachable,
                installed_channels_json, app_package, signing_cert_sha256, revoked, registered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                principal=excluded.principal,
                platform=excluded.platform,
                device_name=excluded.device_name,
                reachable=excluded.reachable,
                installed_channels_json=excluded.installed_channels_json,
                app_package=excluded.app_package,
                signing_cert_sha256=excluded.signing_cert_sha256,
                revoked=excluded.revoked
            """,
            (
                dev.device_id,
                dev.principal,
                dev.platform,
                dev.device_name,
                1 if dev.reachable else 0,
                json.dumps(list(dev.installed_channels), ensure_ascii=False),
                dev.app_package,
                dev.signing_cert_sha256,
                1 if dev.revoked else 0,
                dev.registered_at,
            ),
        )

    def _persist_merchant(self, merch: RegisteredMerchantRecord) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """
            INSERT INTO handoff_merchants (
                merchant_id, merchant_name, merchant_origin, allowed_app_origins_json, registered_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(merchant_id) DO UPDATE SET
                merchant_name=excluded.merchant_name,
                merchant_origin=excluded.merchant_origin,
                allowed_app_origins_json=excluded.allowed_app_origins_json
            """,
            (
                merch.merchant_id,
                merch.merchant_name,
                merch.merchant_origin,
                json.dumps(list(merch.allowed_app_origins), ensure_ascii=False),
                merch.registered_at,
            ),
        )

    def _persist_session(self, sess: PaymentHandoffSession) -> None:
        payload = {
            "handoff_id": sess.handoff_id,
            "order_id": sess.order_id,
            "principal": sess.principal,
            "task_id": sess.task_id,
            "task_surface": sess.task_surface,
            "handoff_kind": sess.handoff_kind,
            "channel": sess.channel,
            "auth_type": sess.auth_type,
            "merchant_id": sess.merchant_id,
            "merchant_name": sess.merchant_name,
            "merchant_origin": sess.merchant_origin,
            "allowed_app_origins": list(sess.allowed_app_origins),
            "target_url": sess.target_url,
            "original_cashier_url": sess.original_cashier_url,
            "raw_merchant_qr_payload": sess.raw_merchant_qr_payload,
            "app_launch_url": sess.app_launch_url,
            "amount_minor": sess.amount_minor,
            "currency": sess.currency,
            "paired_device_id": sess.paired_device_id,
            "auth_context_hash": sess.auth_context_hash,
            "nonce": sess.nonce,
            "nonce_spent": sess.nonce_spent,
            "status": sess.status,
            "merchant_of_record": sess.merchant_of_record,
            "yongen_custody": sess.yongen_custody,
            "billing_scope": sess.billing_scope,
            "excluded_from_t0_topup": sess.excluded_from_t0_topup,
            "passive_observation_paused": sess.passive_observation_paused,
            "wpe_paused": sess.wpe_paused,
            "task_resumed": sess.task_resumed,
            "user_approved_at": sess.user_approved_at,
            "approval_actor": sess.approval_actor,
            "dispatched_mode": sess.dispatched_mode,
            "fallback_reason": sess.fallback_reason,
            "fallback_metadata": sess.fallback_metadata,
            "callback_received_at": sess.callback_received_at,
            "callback_claims_ignored": sess.callback_claims_ignored,
            "merchant_readback_status": sess.merchant_readback_status,
            "merchant_tx_id": sess.merchant_tx_id,
            "receipt_id": sess.receipt_id,
            "receipt_block": sess.receipt_block,
            "expires_at": sess.expires_at.isoformat(),
            "created_at": sess.created_at,
            "updated_at": sess.updated_at,
        }
        _assert_no_sensitive_fields(payload, reason="cannot_persist_sensitive_handoff_data")
        if self._conn is None:
            return
        self._conn.execute(
            """
            INSERT INTO handoff_sessions (handoff_id, payload_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(handoff_id) DO UPDATE SET
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (sess.handoff_id, json.dumps(payload, ensure_ascii=False), sess.updated_at),
        )

    def _mark_nonce_spent(self, nonce: str, *, handoff_id: str) -> None:
        nonce_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
        if nonce_hash in self._spent_nonces:
            raise NonceReplayError("Single-use handoff nonce has already been spent")
        self._spent_nonces.add(nonce_hash)
        if self._conn is not None:
            self._conn.execute(
                "INSERT INTO handoff_spent_nonces (nonce_hash, handoff_id, spent_at) VALUES (?, ?, ?)",
                (nonce_hash, handoff_id, self._clock().isoformat()),
            )

    def _log(self, event: str, data: Mapping[str, Any]) -> None:
        safe_data = redact_sensitive_payment_data(dict(data))
        entry = {
            "timestamp": self._clock().isoformat(),
            "event": event,
            "data": safe_data,
        }
        self._audit_log.append(entry)
        if self._conn is not None:
            self._conn.execute(
                "INSERT INTO handoff_audit_log (timestamp, event, data_json) VALUES (?, ?, ?)",
                (entry["timestamp"], event, json.dumps(safe_data, ensure_ascii=False)),
            )

    def get_audit_logs(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_log)

    # ------------------------------------------------------------------
    # Paired Device & Merchant Registration
    # ------------------------------------------------------------------

    def register_paired_device(
        self,
        *,
        principal: str,
        device_id: str,
        platform: str = "ios",
        device_name: str = "User Phone",
        reachable: bool = True,
        installed_channels: tuple[str, ...] | list[str] = PAYMENT_CHANNELS,
        app_package: str | None = None,
        signing_cert_sha256: str | None = None,
    ) -> PairedDeviceRecord:
        if not principal or not str(principal).strip():
            raise PaymentHandoffError("principal is required", code="INVALID_PRINCIPAL")
        if not device_id or not str(device_id).strip():
            raise PaymentHandoffError("device_id is required", code="INVALID_DEVICE_ID")
        clean_principal = str(principal).strip()
        clean_device_id = str(device_id).strip()
        clean_platform = str(platform or "ios").strip().lower()
        if clean_platform not in ("ios", "android", "macos", "web"):
            raise PaymentHandoffError(f"Unsupported device platform: {clean_platform}", code="INVALID_PLATFORM")
        with self._lock:
            existing = self._devices.get(clean_device_id)
            if existing is not None and existing.principal != clean_principal:
                raise CrossPrincipalAccessError("Device ID is already paired to another principal")
            rec = PairedDeviceRecord(
                device_id=clean_device_id,
                principal=clean_principal,
                platform=clean_platform,
                device_name=str(device_name or clean_device_id).strip(),
                reachable=bool(reachable),
                installed_channels=tuple(str(c).strip() for c in installed_channels),
                app_package=app_package.strip() if isinstance(app_package, str) and app_package.strip() else None,
                signing_cert_sha256=(
                    signing_cert_sha256.strip().lower()
                    if isinstance(signing_cert_sha256, str) and signing_cert_sha256.strip()
                    else None
                ),
                revoked=False,
                registered_at=self._clock().isoformat(),
            )
            self._devices[clean_device_id] = rec
            self._persist_device(rec)
            self._log("device.registered", {
                "device_id": rec.device_id,
                "principal": rec.principal,
                "platform": rec.platform,
            })
            return rec

    def register_merchant(
        self,
        *,
        merchant_id: str,
        merchant_name: str,
        merchant_origin: str,
        allowed_app_origins: tuple[str, ...] | list[str] = (),
    ) -> RegisteredMerchantRecord:
        if not merchant_id or not str(merchant_id).strip():
            raise PaymentHandoffError("merchant_id is required", code="INVALID_MERCHANT_ID")
        norm_origin = normalize_origin(merchant_origin, allow_loopback_http=self._allow_loopback_http)
        norm_app_origins = tuple(
            normalize_origin(o, allow_loopback_http=self._allow_loopback_http)
            for o in (allowed_app_origins or ())
        )
        with self._lock:
            rec = RegisteredMerchantRecord(
                merchant_id=str(merchant_id).strip(),
                merchant_name=str(merchant_name or merchant_id).strip(),
                merchant_origin=norm_origin,
                allowed_app_origins=tuple(dict.fromkeys((norm_origin, *norm_app_origins))),
                registered_at=self._clock().isoformat(),
            )
            self._merchants[rec.merchant_id] = rec
            self._persist_merchant(rec)
            self._log("merchant.registered", {
                "merchant_id": rec.merchant_id,
                "merchant_origin": rec.merchant_origin,
            })
            return rec

    def list_paired_devices(self, *, principal: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "device_id": dev.device_id,
                    "device_name": dev.device_name,
                    "platform": dev.platform,
                    "reachable": dev.reachable,
                    "installed_channels": list(dev.installed_channels),
                }
                for dev in self._devices.values()
                if dev.principal == principal and not dev.revoked
            ]

    def _require_device_for_principal(self, device_id: str, *, principal: str) -> PairedDeviceRecord:
        dev = self._devices.get(device_id)
        if dev is None:
            raise CrossPrincipalAccessError(
                f"Paired device {device_id!r} is not registered",
                code="PAIRED_DEVICE_NOT_FOUND",
            )
        if dev.principal != principal:
            raise CrossPrincipalAccessError(
                f"Device {device_id!r} belongs to another principal",
                code="CROSS_PRINCIPAL_DEVICE_ACCESS_DENIED",
            )
        if dev.revoked:
            raise CrossPrincipalAccessError(
                f"Paired device {device_id!r} has been revoked",
                code="PAIRED_DEVICE_REVOKED",
            )
        return dev

    def _require_session(self, handoff_id: str, *, principal: str) -> PaymentHandoffSession:
        sess = self._sessions.get(handoff_id)
        if sess is None:
            raise PaymentHandoffError(f"Handoff session not found: {handoff_id}", code="HANDOFF_NOT_FOUND")
        if sess.principal != principal:
            raise CrossPrincipalAccessError(
                "Cross-principal handoff session access denied",
                code="CROSS_PRINCIPAL_SESSION_ACCESS_DENIED",
            )
        return sess

    def _transition(self, sess: PaymentHandoffSession, next_state: str) -> None:
        if next_state not in HANDOFF_STATES:
            raise InvalidHandoffStateError(f"Unknown handoff state: {next_state}")
        allowed = _VALID_TRANSITIONS.get(sess.status, frozenset())
        if next_state not in allowed:
            raise InvalidHandoffStateError(
                f"Illegal state transition {sess.status} -> {next_state} for {sess.handoff_id}"
            )
        sess.status = next_state
        sess.updated_at = self._clock().isoformat()

    def _require_unexpired(self, sess: PaymentHandoffSession) -> None:
        if sess.status != "EXPIRED" and self._clock() < sess.expires_at:
            return
        if "EXPIRED" in _VALID_TRANSITIONS[sess.status]:
            self._transition(sess, "EXPIRED")
            self._persist_session(sess)
            self._log("handoff.expired", {"handoff_id": sess.handoff_id})
        raise PaymentHandoffError("Handoff session expired", code="HANDOFF_EXPIRED")

    def _verify_user_approval(
        self,
        sess: PaymentHandoffSession,
        verifier: Callable[[Mapping[str, Any]], bool] | None,
        *,
        action: str,
        user_authenticated: bool,
    ) -> bool:
        if verifier is None:
            return user_authenticated
        return verifier({
            "action": action,
            "principal": sess.principal,
            "handoff_id": sess.handoff_id,
            "auth_context_hash": sess.auth_context_hash,
            "order_id": sess.order_id,
            "merchant_origin": sess.merchant_origin,
            "amount_minor": sess.amount_minor,
            "currency": sess.currency,
            "nonce": sess.nonce,
            "expires_at": sess.expires_at.isoformat(),
        })

    # ------------------------------------------------------------------
    # Session Lifecycle
    # ------------------------------------------------------------------

    def create_session(
        self,
        principal: str,
        *,
        order_id: str,
        task_id: str = "task-default",
        task_surface: str = "mimi_life",
        handoff_kind: str = "payment",
        channel: str | None = None,
        auth_type: str | None = None,
        merchant_id: str,
        merchant_name: str = "",
        merchant_origin: str | None = None,
        target_url: str,
        original_cashier_url: str | None = None,
        raw_merchant_qr_payload: str | None = None,
        app_launch_url: str | None = None,
        amount_minor: int = 0,
        currency: str = "CNY",
        paired_device_id: str,
        billing_scope: str = "third_party_merchant_handoff",
        merchant_of_record: str = "third_party_merchant",
        yongen_custody: bool = False,
        metadata: Mapping[str, Any] | None = None,
    ) -> PaymentHandoffSession:
        if not principal or not str(principal).strip():
            raise PaymentHandoffError("principal is required", code="INVALID_PRINCIPAL")
        clean_principal = str(principal).strip()

        # Yongen custody & T0 billing separation guard
        if yongen_custody is not False:
            raise PaymentHandoffError(
                "PAY03 third-party handoff never holds Yongen custody",
                code="YONGEN_CUSTODY_FORBIDDEN",
            )
        if str(merchant_of_record or "").strip() != "third_party_merchant":
            raise PaymentHandoffError(
                "merchant_of_record must be 'third_party_merchant'",
                code="INVALID_MERCHANT_OF_RECORD",
            )
        if str(billing_scope or "").strip().lower() in _FORBIDDEN_T0_SCOPES:
            raise PaymentHandoffError(
                "PAY03 handoff is strictly separate from T0 top-up/subscription (PAY01/PAY02)",
                code="T0_BILLING_SCOPE_MIXING_FORBIDDEN",
            )

        if not order_id or not str(order_id).strip():
            raise PaymentHandoffError("order_id is required", code="INVALID_ORDER_ID")
        clean_order_id = str(order_id).strip()

        clean_surface = str(task_surface or "mimi_life").strip().lower()
        if clean_surface not in TASK_SURFACES:
            raise PaymentHandoffError(f"Unsupported task_surface: {clean_surface}", code="INVALID_TASK_SURFACE")

        clean_kind = str(handoff_kind or "payment").strip().lower()
        if clean_kind not in HANDOFF_KINDS:
            raise PaymentHandoffError(f"Unsupported handoff_kind: {clean_kind}", code="INVALID_HANDOFF_KIND")

        clean_channel: str | None = None
        clean_auth_type: str | None = None
        if clean_kind == "payment":
            clean_channel = str(channel or "").strip().lower()
            if clean_channel not in PAYMENT_CHANNELS:
                raise PaymentHandoffError(f"Unsupported payment channel: {clean_channel}", code="INVALID_CHANNEL")
            if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor < 0:
                raise PaymentHandoffError("amount_minor must be a non-negative integer", code="INVALID_AMOUNT")
        else:
            clean_auth_type = str(auth_type or "").strip().lower()
            if clean_auth_type not in AUTH_TYPES:
                raise PaymentHandoffError(f"Unsupported auth_type: {clean_auth_type}", code="INVALID_AUTH_TYPE")
            amount_minor = 0

        _assert_no_sensitive_fields({
            "target_url": target_url,
            "original_cashier_url": original_cashier_url,
            "raw_merchant_qr_payload": raw_merchant_qr_payload,
            "app_launch_url": app_launch_url,
            "metadata": dict(metadata or {}),
        })

        with self._lock:
            self._require_device_for_principal(str(paired_device_id).strip(), principal=clean_principal)
            clean_device_id = str(paired_device_id).strip()

            clean_merchant_id = str(merchant_id or "").strip()
            if not clean_merchant_id:
                raise PaymentHandoffError("merchant_id is required", code="INVALID_MERCHANT_ID")
            registered_merchant = self._merchants.get(clean_merchant_id)
            if registered_merchant is not None:
                resolved_origin = registered_merchant.merchant_origin
                if merchant_origin is not None:
                    claimed_origin = normalize_origin(merchant_origin, allow_loopback_http=self._allow_loopback_http)
                    if claimed_origin != resolved_origin:
                        raise UntrustedOriginError(
                            f"merchant_origin {claimed_origin!r} does not match registered {resolved_origin!r}"
                        )
                allowed_origins = registered_merchant.allowed_app_origins or (resolved_origin,)
                resolved_merchant_name = merchant_name or registered_merchant.merchant_name
            else:
                if not merchant_origin:
                    raise UntrustedOriginError("merchant_origin is required for unregistered merchant")
                resolved_origin = normalize_origin(merchant_origin, allow_loopback_http=self._allow_loopback_http)
                allowed_origins = (resolved_origin,)
                resolved_merchant_name = merchant_name or clean_merchant_id

            validated_target_url = _validate_url_against_origins(
                target_url,
                (resolved_origin,),
                allow_loopback_http=self._allow_loopback_http,
                label="target_url",
                official_payment_channel=clean_channel,
            )
            validated_cashier_url = _validate_url_against_origins(
                original_cashier_url or validated_target_url,
                (resolved_origin,),
                allow_loopback_http=self._allow_loopback_http,
                label="original_cashier_url",
                official_payment_channel=clean_channel,
            )
            validated_qr: str | None = None
            if raw_merchant_qr_payload is not None and str(raw_merchant_qr_payload).strip():
                qr_str = str(raw_merchant_qr_payload).strip()
                if qr_str.lower().startswith(("http://", "https://", "javascript:", "data:", "vbscript:", "file:")):
                    validated_qr = _validate_url_against_origins(
                        qr_str,
                        allowed_origins,
                        allow_loopback_http=self._allow_loopback_http,
                        label="raw_merchant_qr_payload",
                        official_payment_channel=clean_channel,
                    )
                else:
                    validated_qr = qr_str

            validated_app_url: str | None = None
            if app_launch_url is not None and str(app_launch_url).strip():
                validated_app_url = _validate_app_launch_url(
                    str(app_launch_url),
                    allowed_origins=allowed_origins,
                    allowed_native_schemes=_channel_allowed_native_schemes(clean_kind, clean_channel, clean_auth_type),
                    allow_loopback_http=self._allow_loopback_http,
                    official_payment_channel=clean_channel,
                )

            now = self._clock()
            handoff_id = f"hoff-{uuid.uuid4().hex[:14]}"
            nonce = secrets.token_hex(24)
            subtype = clean_channel if clean_kind == "payment" else clean_auth_type
            auth_context_hash = compute_auth_context_hash(
                principal=clean_principal,
                order_id=clean_order_id,
                handoff_id=handoff_id,
                merchant_origin=resolved_origin,
                handoff_kind=clean_kind,
                channel_or_auth_type=subtype or "",
                amount_minor=amount_minor,
                currency=str(currency or "CNY").strip().upper(),
                task_id=str(task_id or "task-default").strip(),
                task_surface=clean_surface,
                paired_device_id=clean_device_id,
            )

            sess = PaymentHandoffSession(
                handoff_id=handoff_id,
                order_id=clean_order_id,
                principal=clean_principal,
                task_id=str(task_id or "task-default").strip(),
                task_surface=clean_surface,
                handoff_kind=clean_kind,
                channel=clean_channel,
                auth_type=clean_auth_type,
                merchant_id=clean_merchant_id,
                merchant_name=resolved_merchant_name,
                merchant_origin=resolved_origin,
                allowed_app_origins=allowed_origins,
                target_url=validated_target_url,
                original_cashier_url=validated_cashier_url,
                raw_merchant_qr_payload=validated_qr,
                app_launch_url=validated_app_url,
                amount_minor=amount_minor,
                currency=str(currency or "CNY").strip().upper(),
                paired_device_id=clean_device_id,
                auth_context_hash=auth_context_hash,
                nonce=nonce,
                nonce_spent=False,
                status="CREATED",
                expires_at=now + timedelta(seconds=self._session_ttl_seconds),
                created_at=now.isoformat(),
                updated_at=now.isoformat(),
            )
            self._transition(sess, "AWAITING_USER_APPROVAL")
            sess.passive_observation_paused = True
            sess.wpe_paused = clean_surface in ("computer_use", "wpe")
            self._sessions[sess.handoff_id] = sess
            self._persist_session(sess)
            self._log("handoff.created", {
                "handoff_id": sess.handoff_id,
                "order_id": sess.order_id,
                "principal": sess.principal,
                "handoff_kind": sess.handoff_kind,
                "channel": sess.channel,
                "auth_type": sess.auth_type,
                "task_surface": sess.task_surface,
                "merchant_origin": sess.merchant_origin,
                "paired_device_id": sess.paired_device_id,
                "status": sess.status,
            })
            return sess

    def approve_handoff(
        self,
        handoff_id: str,
        *,
        principal: str,
        actor: str = "user",
        user_authenticated: bool = False,
        extra_flags: Mapping[str, Any] | None = None,
        approval_verifier: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """MGRS E3/G12 user approval gate (never model/auto-approved)."""
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            _enforce_mgrs_user_actor(
                actor=actor,
                user_authenticated=self._verify_user_approval(
                    sess, approval_verifier, action="payment_handoff.approve", user_authenticated=user_authenticated,
                ),
                extra_flags=extra_flags,
            )
            self._require_unexpired(sess)
            if sess.status != "AWAITING_USER_APPROVAL":
                raise InvalidHandoffStateError(
                    f"Cannot approve handoff in state {sess.status}"
                )
            now = self._clock()
            sess.user_approved_at = now.isoformat()
            sess.approval_actor = "user"
            sess.updated_at = now.isoformat()
            self._persist_session(sess)
            self._log("handoff.user_approved", {
                "handoff_id": sess.handoff_id,
                "order_id": sess.order_id,
                "actor": "user",
            })
            return self.get_session_readback(handoff_id, principal=principal)

    def dispatch_handoff(
        self,
        handoff_id: str,
        *,
        principal: str,
        paired_device_id: str | None = None,
        prefer_local_cashier_or_qr: bool = False,
        mark_device_launched: bool = False,
        device_reachable: bool | None = None,
        app_installed: bool | None = None,
    ) -> dict[str, Any]:
        """Dispatch approved handoff to paired mobile device or local cashier/QR, or fallback on failure."""
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            self._require_unexpired(sess)
            if sess.user_approved_at is None or sess.approval_actor != "user":
                raise MGRSE3G12Violation("User approval required before dispatching handoff")
            target_device_id = (paired_device_id or sess.paired_device_id).strip()
            if target_device_id != sess.paired_device_id:
                raise CrossPrincipalAccessError(
                    "Dispatch device_id does not match session paired_device_id",
                    code="DEVICE_BINDING_MISMATCH",
                )
            dev = self._require_device_for_principal(target_device_id, principal=principal)

            if sess.status not in ("AWAITING_USER_APPROVAL", "FALLBACK_MANUAL_TAKEOVER"):
                raise InvalidHandoffStateError(f"Cannot dispatch handoff from state {sess.status}")

            # Automatic fallback when device is unreachable or required mobile app isn't installed
            reachable = dev.reachable if device_reachable is None else bool(device_reachable)
            required_channel = sess.channel
            installed = (
                (required_channel is None or required_channel in dev.installed_channels)
                if app_installed is None
                else bool(app_installed)
            )
            if not prefer_local_cashier_or_qr and (not reachable or not installed):
                reason = "DEVICE_UNREACHABLE" if not reachable else "TARGET_APP_NOT_INSTALLED"
                return self.trigger_fallback(
                    handoff_id,
                    principal=principal,
                    reason=reason,
                )

            if prefer_local_cashier_or_qr or sess.channel == "raw_merchant_qr":
                self._transition(sess, "LOCAL_CASHIER_OR_QR")
                sess.dispatched_mode = "local_cashier_or_qr"
            else:
                self._transition(sess, "DISPATCHED_TO_DEVICE")
                sess.dispatched_mode = "remote_device" if dev.platform in ("ios", "android") else "local_device"
                if mark_device_launched:
                    self._transition(sess, "DEVICE_LAUNCHED")

            sess.passive_observation_paused = True
            if sess.task_surface in ("computer_use", "wpe"):
                sess.wpe_paused = True
            self._persist_session(sess)
            self._log("handoff.dispatched", {
                "handoff_id": sess.handoff_id,
                "status": sess.status,
                "dispatched_mode": sess.dispatched_mode,
                "paired_device_id": sess.paired_device_id,
            })
            return self.get_session_readback(handoff_id, principal=principal)

    def mark_device_launched(self, handoff_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            self._require_unexpired(sess)
            self._transition(sess, "DEVICE_LAUNCHED")
            self._persist_session(sess)
            self._log("handoff.device_launched", {
                "handoff_id": sess.handoff_id,
                "paired_device_id": sess.paired_device_id,
            })
            return self.get_session_readback(handoff_id, principal=principal)

    def handle_app_return_callback(
        self,
        handoff_id: str,
        *,
        principal: str,
        order_id: str,
        nonce: str,
        auth_context_hash: str,
        paired_device_id: str,
        callback_url: str | None = None,
        claimed_status: str | None = None,
        paid: bool | None = None,
    ) -> dict[str, Any]:
        """Handle Mobile App / Universal Link / App Link return.

        CRITICAL INVARIANT: This method NEVER marks an order paid!
        It strictly transitions to `RETURNED_PENDING_MERCHANT_READBACK` and requires
        real `merchant_order_readback` verification before `CONFIRMED_PAID`.
        """
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            self._require_device_for_principal(paired_device_id, principal=principal)

            if str(order_id).strip() != sess.order_id:
                raise PaymentHandoffError("order_id binding mismatch", code="ORDER_BINDING_MISMATCH")
            if str(paired_device_id).strip() != sess.paired_device_id:
                raise CrossPrincipalAccessError("paired_device_id binding mismatch", code="DEVICE_BINDING_MISMATCH")
            if not hmac.compare_digest(str(auth_context_hash or "").strip(), sess.auth_context_hash):
                raise PaymentHandoffError("auth_context_hash binding mismatch", code="CONTEXT_HASH_MISMATCH")

            if not nonce or not hmac.compare_digest(str(nonce).strip(), sess.nonce):
                raise NonceReplayError("Invalid handoff nonce")
            if sess.nonce_spent:
                raise NonceReplayError("Single-use handoff nonce has already been spent")

            if callback_url is not None and str(callback_url).strip():
                cb_str = str(callback_url).strip()
                parsed = urlsplit(cb_str)
                cb_scheme = (parsed.scheme or "").lower()
                if cb_scheme in ("http", "https"):
                    allowed_cb = list(sess.allowed_app_origins)
                    if self._universal_link_base_url:
                        allowed_cb.append(self._universal_link_base_url)
                    if self._relay_base_url:
                        allowed_cb.append(self._relay_base_url)
                    _validate_url_against_origins(
                        cb_str,
                        tuple(dict.fromkeys(allowed_cb)),
                        allow_loopback_http=self._allow_loopback_http,
                        label="callback_url",
                    )
                elif cb_scheme != self._app_return_scheme:
                    raise UntrustedOriginError(f"Untrusted callback URL scheme: {cb_scheme!r}")

            now = self._clock()
            self._require_unexpired(sess)

            # Spend single-use nonce atomically before state change
            self._mark_nonce_spent(sess.nonce, handoff_id=sess.handoff_id)
            sess.nonce_spent = True

            # Allow callback from DISPATCHED_TO_DEVICE, DEVICE_LAUNCHED, LOCAL_CASHIER_OR_QR, or FALLBACK_MANUAL_TAKEOVER
            if sess.status == "DISPATCHED_TO_DEVICE":
                self._transition(sess, "DEVICE_LAUNCHED")
            self._transition(sess, "RETURNED_PENDING_MERCHANT_READBACK")
            sess.callback_received_at = now.isoformat()
            # Explicitly ignore any client/app-link claim of "paid"
            sess.callback_claims_ignored = bool(claimed_status or paid is not None)
            self._persist_session(sess)
            self._log("handoff.app_return_received", {
                "handoff_id": sess.handoff_id,
                "order_id": sess.order_id,
                "status": sess.status,
                "callback_claims_ignored": sess.callback_claims_ignored,
                "requires_merchant_readback": True,
            })
            return self.get_session_readback(handoff_id, principal=principal)

    def verify_merchant_order_readback(
        self,
        handoff_id: str,
        *,
        principal: str,
        merchant_order_readback: Callable[[PaymentHandoffSession], Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Verify authoritative merchant order/auth status before confirming paid & resuming task."""
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            if sess.status == "CONFIRMED_PAID":
                return self.get_session_readback(handoff_id, principal=principal)
            if sess.status not in ("RETURNED_PENDING_MERCHANT_READBACK", "RECONCILIATION_UNKNOWN"):
                raise InvalidHandoffStateError(
                    f"Merchant readback requires RETURNED_PENDING_MERCHANT_READBACK or RECONCILIATION_UNKNOWN, got {sess.status}"
                )
            if merchant_order_readback is None or not callable(merchant_order_readback):
                raise MerchantReadbackError(
                    "Real merchant_order_readback verifier is not configured",
                    code="WAIT_MERCHANT_READBACK",
                )

            try:
                raw_result = merchant_order_readback(sess)
            except TimeoutError as exc:
                self._transition(sess, "RECONCILIATION_UNKNOWN")
                sess.merchant_readback_status = "UNKNOWN_TIMEOUT"
                self._persist_session(sess)
                self._log("handoff.readback_unknown", {
                    "handoff_id": sess.handoff_id,
                    "error": str(exc),
                })
                return self.get_session_readback(handoff_id, principal=principal)

            if not isinstance(raw_result, Mapping):
                self._transition(sess, "RECONCILIATION_UNKNOWN")
                sess.merchant_readback_status = "INVALID_READBACK"
                self._persist_session(sess)
                return self.get_session_readback(handoff_id, principal=principal)

            _assert_no_sensitive_fields(dict(raw_result), reason="sensitive_data_in_merchant_readback")

            # Verify origin binding if merchant readback includes an origin
            rb_origin = raw_result.get("merchant_origin")
            if rb_origin:
                norm_rb_origin = normalize_origin(str(rb_origin), allow_loopback_http=self._allow_loopback_http)
                if norm_rb_origin != sess.merchant_origin:
                    raise UntrustedOriginError(
                        f"Merchant readback origin {norm_rb_origin!r} does not match {sess.merchant_origin!r}"
                    )

            # Verify order_id matches
            rb_order = raw_result.get("order_id")
            if rb_order and str(rb_order).strip() != sess.order_id:
                raise PaymentHandoffError("Merchant readback order_id mismatch", code="ORDER_BINDING_MISMATCH")

            verified = raw_result.get("verified") is True
            merchant_status = str(raw_result.get("merchant_status") or "").strip().upper()
            sess.merchant_readback_status = merchant_status or "UNKNOWN"
            if raw_result.get("merchant_tx_id"):
                sess.merchant_tx_id = str(raw_result["merchant_tx_id"]).strip()

            if verified and merchant_status in ("PAID", "CONFIRMED", "SUCCEEDED", "AUTH_VERIFIED"):
                if sess.handoff_kind == "payment":
                    rb_amount = raw_result.get("amount_minor")
                    if rb_amount is not None and int(rb_amount) != sess.amount_minor:
                        raise PaymentHandoffError(
                            "Merchant readback amount mismatch",
                            code="READBACK_AMOUNT_MISMATCH",
                        )
                    rb_currency = raw_result.get("currency")
                    if rb_currency and str(rb_currency).strip().upper() != sess.currency:
                        raise PaymentHandoffError(
                            "Merchant readback currency mismatch",
                            code="READBACK_CURRENCY_MISMATCH",
                        )
                self._transition(sess, "CONFIRMED_PAID")
                sess.passive_observation_paused = False
                sess.wpe_paused = False
                sess.task_resumed = True
                now_iso = self._clock().isoformat()
                sess.receipt_id = f"rcpt-{uuid.uuid4().hex[:12]}"
                receipt_payload = {
                    "type": "PaymentHandoffReceipt",
                    "capability_id": CAPABILITY_ID,
                    "receipt_id": sess.receipt_id,
                    "handoff_id": sess.handoff_id,
                    "order_id": sess.order_id,
                    "principal": sess.principal,
                    "task_id": sess.task_id,
                    "task_surface": sess.task_surface,
                    "handoff_kind": sess.handoff_kind,
                    "channel": sess.channel,
                    "auth_type": sess.auth_type,
                    "merchant_id": sess.merchant_id,
                    "merchant_origin": sess.merchant_origin,
                    "merchant_of_record": sess.merchant_of_record,
                    "yongen_custody": False,
                    "amount_minor": sess.amount_minor,
                    "currency": sess.currency,
                    "merchant_tx_id": sess.merchant_tx_id,
                    "paired_device_id": sess.paired_device_id,
                    "auth_context_hash": sess.auth_context_hash,
                    "task_resumed": True,
                    "issued_at": now_iso,
                }
                sess.receipt_block = sign_commerce_block(receipt_payload, secret_key=self._signing_key)
                self._persist_session(sess)
                self._log("handoff.confirmed_paid", {
                    "handoff_id": sess.handoff_id,
                    "order_id": sess.order_id,
                    "receipt_id": sess.receipt_id,
                    "task_resumed": True,
                })
            elif merchant_status in ("FAILED", "DECLINED", "CANCELLED", "AUTH_FAILED"):
                self._transition(sess, "MERCHANT_FAILED")
                self._persist_session(sess)
                self._log("handoff.merchant_failed", {
                    "handoff_id": sess.handoff_id,
                    "merchant_status": merchant_status,
                })
            else:
                if sess.status != "RECONCILIATION_UNKNOWN":
                    self._transition(sess, "RECONCILIATION_UNKNOWN")
                self._persist_session(sess)
                self._log("handoff.reconciliation_unknown", {
                    "handoff_id": sess.handoff_id,
                    "merchant_status": merchant_status or "UNKNOWN",
                })

            return self.get_session_readback(handoff_id, principal=principal)

    def trigger_fallback(
        self,
        handoff_id: str,
        *,
        principal: str,
        reason: str = "CROSS_DEVICE_LINK_FAILED",
    ) -> dict[str, Any]:
        """Enter FALLBACK_MANUAL_TAKEOVER, pausing WPE/Computer Use and preserving cashier URL / QR."""
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            if sess.status != "FALLBACK_MANUAL_TAKEOVER":
                self._transition(sess, "FALLBACK_MANUAL_TAKEOVER")
            sess.fallback_reason = str(reason or "CROSS_DEVICE_LINK_FAILED").strip()
            sess.passive_observation_paused = True
            sess.wpe_paused = True
            sess.task_resumed = False

            gate_payload = {
                "type": "ManualTakeoverGate",
                "capability_id": CAPABILITY_ID,
                "handoff_id": sess.handoff_id,
                "order_id": sess.order_id,
                "principal": sess.principal,
                "actor_required": "user",
                "merchant_origin": sess.merchant_origin,
                "original_cashier_url": sess.original_cashier_url,
                "raw_merchant_qr_payload": sess.raw_merchant_qr_payload,
                "paired_device_id": sess.paired_device_id,
                "auth_context_hash": sess.auth_context_hash,
                "wpe_paused": True,
                "pause_passive_observation": True,
                "reason": sess.fallback_reason,
            }
            signed_gate = sign_commerce_block(gate_payload, secret_key=self._signing_key)
            sess.fallback_metadata = {
                "reason": sess.fallback_reason,
                "original_cashier_url": sess.original_cashier_url,
                "raw_merchant_qr_payload": sess.raw_merchant_qr_payload,
                "manual_takeover_gate": signed_gate,
                "pause_task": True,
                "wpe_paused": True,
                "passive_observation_paused": True,
                "reconnect_supported": True,
            }
            self._persist_session(sess)
            self._log("handoff.fallback_manual_takeover", {
                "handoff_id": sess.handoff_id,
                "reason": sess.fallback_reason,
                "wpe_paused": True,
            })
            return self.get_session_readback(handoff_id, principal=principal)

    def resume_after_reconnect(
        self,
        handoff_id: str,
        *,
        principal: str,
        paired_device_id: str,
        actor: str = "user",
        user_authenticated: bool = True,
        connection_state: str = "reconnected",
        manual_takeover_completed: bool = True,
        approval_verifier: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """Restore the cashier or move a completed manual takeover to merchant readback."""
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            _enforce_mgrs_user_actor(
                actor=actor,
                user_authenticated=self._verify_user_approval(
                    sess, approval_verifier, action="payment_handoff.reconnect", user_authenticated=user_authenticated,
                ),
            )
            self._require_unexpired(sess)
            self._require_device_for_principal(paired_device_id, principal=principal)
            if paired_device_id.strip() != sess.paired_device_id:
                raise CrossPrincipalAccessError("paired_device_id binding mismatch", code="DEVICE_BINDING_MISMATCH")
            if sess.status != "FALLBACK_MANUAL_TAKEOVER":
                raise InvalidHandoffStateError(
                    f"resume_after_reconnect requires FALLBACK_MANUAL_TAKEOVER, got {sess.status}"
                )
            if manual_takeover_completed:
                self._transition(sess, "RETURNED_PENDING_MERCHANT_READBACK")
                sess.callback_received_at = self._clock().isoformat()
            else:
                self._transition(sess, "LOCAL_CASHIER_OR_QR")
            self._persist_session(sess)
            self._log("handoff.reconnected", {
                "handoff_id": sess.handoff_id,
                "connection_state": connection_state,
                "status": sess.status,
                "task_resumed": sess.task_resumed,
            })
            return self.get_session_readback(handoff_id, principal=principal)

    def cancel_handoff(self, handoff_id: str, *, principal: str, reason: str = "USER_CANCELLED") -> dict[str, Any]:
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            if sess.status == "CANCELLED":
                return self.get_session_readback(handoff_id, principal=principal)
            clean_reason = str(reason or "USER_CANCELLED").strip()
            _assert_no_sensitive_fields({"reason": clean_reason})
            self._transition(sess, "CANCELLED")
            sess.passive_observation_paused = False
            sess.wpe_paused = False
            sess.fallback_reason = clean_reason
            self._persist_session(sess)
            self._log("handoff.cancelled", {
                "handoff_id": sess.handoff_id,
                "reason": sess.fallback_reason,
            })
            return self.get_session_readback(handoff_id, principal=principal)

    # ------------------------------------------------------------------
    # Readback & Listing
    # ------------------------------------------------------------------

    def get_session_readback(self, handoff_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            sess = self._require_session(handoff_id, principal=principal)
            payload: dict[str, Any] = {
                "capability_id": CAPABILITY_ID,
                "handoff_id": sess.handoff_id,
                "order_id": sess.order_id,
                "principal": sess.principal,
                "task_id": sess.task_id,
                "task_surface": sess.task_surface,
                "handoff_kind": sess.handoff_kind,
                "channel": sess.channel,
                "auth_type": sess.auth_type,
                "merchant_id": sess.merchant_id,
                "merchant_name": sess.merchant_name,
                "merchant_origin": sess.merchant_origin,
                "target_url": sess.target_url,
                "original_cashier_url": sess.original_cashier_url,
                "raw_merchant_qr_payload": sess.raw_merchant_qr_payload,
                "app_launch_url": sess.app_launch_url,
                "amount_minor": sess.amount_minor,
                "currency": sess.currency,
                "paired_device_id": sess.paired_device_id,
                "auth_context_hash": sess.auth_context_hash,
                "nonce": None if sess.nonce_spent else sess.nonce,
                "nonce_spent": sess.nonce_spent,
                "status": sess.status,
                "paid": sess.status == "CONFIRMED_PAID" and sess.handoff_kind == "payment",
                "auth_verified": sess.status == "CONFIRMED_PAID" and sess.handoff_kind == "auth",
                "requires_merchant_readback": sess.status in (
                    "RETURNED_PENDING_MERCHANT_READBACK",
                    "RECONCILIATION_UNKNOWN",
                ),
                "callback_claims_ignored": sess.callback_claims_ignored,
                "merchant_of_record": sess.merchant_of_record,
                "yongen_custody": sess.yongen_custody,
                "billing_scope": sess.billing_scope,
                "excluded_from_t0_topup": sess.excluded_from_t0_topup,
                "passive_observation_paused": sess.passive_observation_paused,
                "wpe_paused": sess.wpe_paused,
                "task_resumed": sess.task_resumed,
                "user_approved_at": sess.user_approved_at,
                "approval_actor": sess.approval_actor,
                "dispatched_mode": sess.dispatched_mode,
                "fallback_reason": sess.fallback_reason,
                "fallback_metadata": sess.fallback_metadata,
                "callback_received_at": sess.callback_received_at,
                "merchant_readback_status": sess.merchant_readback_status,
                "merchant_tx_id": sess.merchant_tx_id,
                "receipt_id": sess.receipt_id,
                "receipt_block": sess.receipt_block,
                "relay_base_url": self._relay_base_url,
                "universal_link_base_url": self._universal_link_base_url,
                "reference_provenance": REFERENCE_PROVENANCE,
                "created_at": sess.created_at,
                "updated_at": sess.updated_at,
                "expires_at": sess.expires_at.isoformat(),
            }
            _assert_no_sensitive_fields(payload, reason="sensitive_data_in_readback")
            return payload

    def list_sessions(
        self,
        *,
        principal: str,
        handoff_kind: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for sess in self._sessions.values():
                if sess.principal != principal:
                    continue
                if handoff_kind and sess.handoff_kind != handoff_kind:
                    continue
                out.append(self.get_session_readback(sess.handoff_id, principal=principal))
            return out
