"""UI26 feature boundary for MGRS E3/G12 Payment Sandbox takeover, method selection, submit, and readback."""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.payment_sandbox import (
    CrossUserPaymentIsolationError,
    DoubleChargePreventedError,
    MGRSE3G12Violation,
    PaymentSandboxError,
    PaymentSandboxService,
    PriceChangeReconfirmRequiredError,
    QuoteExpiredError,
    SensitiveDataLeakageError,
    ServerAuthoritativeAmountMismatch,
    _strip_verified_hex_metadata,
    contains_sensitive_payment_fields,
    redact_sensitive_text,
    verify_payment_approval,
)


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


def _require_json_object(request, ApiError) -> dict[str, Any]:
    body = request.json
    if body is None:
        return {}
    if not isinstance(body, Mapping):
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
    return dict(body)


def _infer_state_root(app) -> Path | None:
    explicit = app.services.get("v18_state_root") or app.services.get("state_root")
    if explicit:
        root = Path(explicit).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        return root
    if not app.fixture:
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-payment-sandbox-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def _strip_for_sensitivity_check(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("signature_alg") == "hmac-sha256" and isinstance(value.get("host_signature"), str):
            return _strip_verified_hex_metadata(value)
        return {k: _strip_for_sensitivity_check(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_for_sensitivity_check(v) for v in value]
    return value


def _sanitize_outgoing_payload(payload: dict[str, Any], ApiError) -> dict[str, Any]:
    """Fail closed if any sensitive card field would ever be echoed in an HTTP response."""
    if contains_sensitive_payment_fields(_strip_for_sensitivity_check(payload)):
        raise ApiError(
            500,
            "SENSITIVE_PAYMENT_FIELD_FORBIDDEN",
            "Server refused to emit sensitive payment data",
        )
    return payload


def _clear_sensitive_body_fields(body: dict[str, Any]) -> None:
    for key in (
        "card_number",
        "pan",
        "cc_number",
        "account_number",
        "cvv",
        "cvv2",
        "cvc",
        "cid",
        "security_code",
        "expiry",
        "exp_month",
        "exp_year",
        "pin",
        "card_pin",
        "atm_pin",
        "pay_password",
        "payment_password",
    ):
        body.pop(key, None)


def _map_sandbox_error(exc: Exception, ApiError) -> Exception:
    if isinstance(exc, CrossUserPaymentIsolationError):
        return ApiError(403, exc.code, "Cross-user payment order access denied")
    if isinstance(exc, MGRSE3G12Violation):
        return ApiError(403, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, DoubleChargePreventedError):
        return ApiError(409, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, PriceChangeReconfirmRequiredError):
        return ApiError(409, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, QuoteExpiredError):
        return ApiError(410, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, (SensitiveDataLeakageError, ServerAuthoritativeAmountMismatch)):
        return ApiError(400, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, PaymentSandboxError):
        if exc.code == "ORDER_NOT_FOUND":
            return ApiError(404, "ORDER_NOT_FOUND", "Payment order not found")
        if exc.code == "SANDBOX_ONLY_MODE":
            return ApiError(403, "SANDBOX_ONLY_MODE", "Sandbox-only mode enforced")
        if exc.code == "NOT_UNKNOWN":
            return ApiError(409, "NOT_UNKNOWN", "Order is not in UNKNOWN state")
        return ApiError(400, exc.code, redact_sensitive_text(str(exc)))
    return exc


def register(app):
    """Register `/api/features/payment_sandbox/*` routes on a UI26 `App` instance."""
    ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _authenticate(request) -> str:
        auth = request.auth
        if (
            not isinstance(auth, dict)
            or auth.get("authenticated") is not True
            or not isinstance(auth.get("principal"), str)
            or not auth["principal"].strip()
        ):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host identity is required")
        return auth["principal"].strip()

    def _enforce_host_user_actor(body: Mapping[str, Any]) -> None:
        if "actor" in body:
            raw_actor = str(body.get("actor") or "").strip().lower()
            if raw_actor != "user":
                raise ApiError(
                    403,
                    "MGRS_E3_G12_USER_TAKEOVER_REQUIRED",
                    "Only authenticated host user takeover is permitted",
                )
        if (
            body.get("model_approved") is True
            or body.get("auto_approve") is True
            or body.get("skip_user_takeover") is True
        ):
            raise ApiError(
                403,
                "MGRS_E3_G12_USER_TAKEOVER_REQUIRED",
                "Model self-approval is forbidden",
            )

    def _get_service() -> PaymentSandboxService:
        with init_lock:
            svc = app.services.get("payment_sandbox")
            if isinstance(svc, PaymentSandboxService):
                return svc
            state_root = _infer_state_root(app)
            if state_root is not None:
                svc = PaymentSandboxService(
                    state_db_path=state_root / "payment_sandbox.sqlite3",
                    signing_key_path=state_root / "payment_sandbox_hmac.key",
                )
            else:
                svc = PaymentSandboxService()
            app.services["payment_sandbox"] = svc
            return svc

    @app.route("POST", "/api/features/payment_sandbox/orders")
    def create_sandbox_order(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        svc = _get_service()
        try:
            order = svc.create_order(
                principal,
                merchant_id=str(body.get("merchant_id") or "sandbox-merchant"),
                merchant_name=str(body.get("merchant_name") or "Mimi Sandbox Merchant"),
                items=body.get("items") or [],
                currency=str(body.get("currency") or "USD"),
                provider=str(body.get("provider") or "stripe"),
                claimed_total_minor=body.get("claimed_total_minor"),
                quote_ttl_seconds=body.get("quote_ttl_seconds"),
                sandbox_mode=body.get("sandbox_mode", True) if "sandbox_mode" in body else True,
            )
            if body.get("card_brand"):
                svc.select_card_brand(order.order_id, principal=principal, card_brand=str(body["card_brand"]))
            if body.get("request_takeover", True) is not False:
                svc.request_user_takeover(
                    order.order_id,
                    principal=principal,
                    checkout_url=body.get("checkout_url"),
                )
            return _sanitize_outgoing_payload(svc.get_order_readback(order.order_id, principal=principal), ApiError)
        except Exception as exc:
            raise _map_sandbox_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/payment_sandbox/orders/<order_id>")
    def get_sandbox_order(request):
        principal = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        svc = _get_service()
        try:
            return _sanitize_outgoing_payload(svc.get_order_readback(order_id, principal=principal), ApiError)
        except Exception as exc:
            raise _map_sandbox_error(exc, ApiError) from exc

    @app.route("POST", "/api/features/payment_sandbox/orders/<order_id>/select-method")
    def select_sandbox_method(request):
        principal = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        svc = _get_service()
        try:
            svc.select_card_brand(
                order_id,
                principal=principal,
                card_brand=str(body.get("card_brand") or ""),
            )
            return _sanitize_outgoing_payload(svc.get_order_readback(order_id, principal=principal), ApiError)
        except Exception as exc:
            raise _map_sandbox_error(exc, ApiError) from exc

    @app.route("POST", "/api/features/payment_sandbox/orders/<order_id>/submit")
    def submit_sandbox_order(request):
        principal = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        svc = _get_service()
        try:
            result = svc.submit_sandbox_takeover(
                order_id,
                principal=principal,
                takeover_nonce=str(body.get("takeover_nonce") or ""),
                card_brand=str(body.get("card_brand") or ""),
                card_number=str(body.get("card_number") or body.get("pan") or ""),
                expiry=str(body.get("expiry") or ""),
                cvv=str(body.get("cvv") or body.get("cvc") or ""),
                cardholder=str(body.get("cardholder") or ""),
                idempotency_key=str(body.get("idempotency_key") or ""),
                actor="user",
                approval_verifier=partial(
                    verify_payment_approval,
                    body.get("approval_proof"),
                    verifier=app.services.get("payment_sandbox_approval_verifier"),
                ),
                adapter=app.services.get("payment_sandbox_adapter"),
            )
            readback = svc.get_order_readback(order_id, principal=principal)
            response = {
                **readback,
                **result,
                "deduplicated": bool(result.get("deduplicated", False)),
                "charge_count": int(result.get("charge_count", readback.get("charge_count", 0))),
            }
            return _sanitize_outgoing_payload(response, ApiError)
        except Exception as exc:
            raise _map_sandbox_error(exc, ApiError) from exc
        finally:
            _clear_sensitive_body_fields(body)

    @app.route("POST", "/api/features/payment_sandbox/orders/<order_id>/reconcile")
    def reconcile_sandbox_order(request):
        principal = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        svc = _get_service()
        adapter = app.services.get("payment_sandbox_reconcile_adapter")
        try:
            readback_before = svc.get_order_readback(order_id, principal=principal)
            if readback_before.get("status") == "SUCCEEDED":
                return _sanitize_outgoing_payload({**readback_before, "reconciled": True}, ApiError)
            res = svc.reconcile_unknown_payment(order_id, principal=principal, adapter=adapter)
            readback_after = svc.get_order_readback(order_id, principal=principal)
            return _sanitize_outgoing_payload({
                **readback_after, **res, "reconciled": res["status"] != "UNKNOWN",
            }, ApiError)
        except Exception as exc:
            raise _map_sandbox_error(exc, ApiError) from exc
