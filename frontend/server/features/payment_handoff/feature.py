"""UI26 feature boundary for PAY03 Payment & Authentication Handoff (`/api/features/payment_handoff/*` & `/api/features/auth_handoff/*`)."""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.payment_handoff import (
    CrossPrincipalAccessError,
    InvalidHandoffStateError,
    MerchantReadbackError,
    NonceReplayError,
    PaymentHandoffError,
    PaymentHandoffService,
    UntrustedOriginError,
    _SAFE_HEX_KEYS,
    classify_wpe_redirect,
)
from deploy.mimi_cli.payment_sandbox import (
    MGRSE3G12Violation,
    SensitiveDataLeakageError,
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
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-payment-handoff-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def _strip_for_sensitivity_check(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("signature_alg") == "hmac-sha256" and isinstance(value.get("host_signature"), str):
            value = _strip_verified_hex_metadata(value)
        return {
            k: _strip_for_sensitivity_check(v)
            for k, v in value.items()
            if not (k in _SAFE_HEX_KEYS and isinstance(v, str))
        }
    if isinstance(value, list):
        return [_strip_for_sensitivity_check(v) for v in value]
    return value


def _sanitize_outgoing_payload(payload: dict[str, Any], ApiError) -> dict[str, Any]:
    if contains_sensitive_payment_fields(_strip_for_sensitivity_check(payload)):
        raise ApiError(
            500,
            "SENSITIVE_PAYMENT_FIELD_FORBIDDEN",
            "Server refused to emit sensitive payment data",
        )
    return payload


def _extract_query_param(request, key: str) -> str:
    query = getattr(request, "query", None) or {}
    val = query.get(key)
    if isinstance(val, (list, tuple)):
        return str(val[0] or "").strip() if val else ""
    return str(val or "").strip()


def _resolve_handoff_id(request, body: Mapping[str, Any], ApiError) -> str:
    params = getattr(request, "params", None) or {}
    raw = params.get("handoff_id") or body.get("handoff_id") or _extract_query_param(request, "handoff_id")
    hid = str(raw or "").strip()
    if not hid:
        raise ApiError(400, "INVALID_HANDOFF_ID", "handoff_id is required")
    return hid


def _map_handoff_error(exc: Exception, ApiError) -> Exception:
    if isinstance(exc, CrossPrincipalAccessError):
        return ApiError(403, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, MGRSE3G12Violation):
        return ApiError(403, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, NonceReplayError):
        return ApiError(409, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, InvalidHandoffStateError):
        return ApiError(409, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, MerchantReadbackError):
        return ApiError(428, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, (UntrustedOriginError, SensitiveDataLeakageError)):
        return ApiError(400, getattr(exc, "code", "INVALID_REQUEST"), redact_sensitive_text(str(exc)))
    if isinstance(exc, PaymentHandoffError):
        if exc.code == "HANDOFF_NOT_FOUND":
            return ApiError(404, exc.code, "Handoff session not found")
        if exc.code == "HANDOFF_EXPIRED":
            return ApiError(410, exc.code, "Handoff session expired")
        return ApiError(400, exc.code, redact_sensitive_text(str(exc)))
    return exc


def register(app):
    """Register `/api/features/payment_handoff/*` and `/api/features/auth_handoff/*` routes."""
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
                "Model or auto-approval is forbidden",
            )

    def _get_service() -> PaymentHandoffService:
        with init_lock:
            svc = app.services.get("payment_handoff")
            if isinstance(svc, PaymentHandoffService):
                return svc
            state_root = _infer_state_root(app)
            if state_root is not None:
                svc = PaymentHandoffService(
                    state_db_path=state_root / "payment_handoff.sqlite3",
                    signing_key_path=state_root / "payment_handoff_hmac.key",
                )
            else:
                svc = PaymentHandoffService()
            app.services["payment_handoff"] = svc
            return svc

    def _approval_verifier(body: Mapping[str, Any]):
        return partial(
            verify_payment_approval,
            body.get("approval_proof"),
            verifier=app.services.get("payment_handoff_approval_verifier"),
        )

    def _create_session_handler(request, *, default_kind: str = "payment"):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        svc = _get_service()
        try:
            sess = svc.create_session(
                principal,
                order_id=str(body.get("order_id") or ""),
                task_id=str(body.get("task_id") or "task-default"),
                task_surface=str(body.get("task_surface") or "mimi_life"),
                handoff_kind=str(body.get("handoff_kind") or default_kind),
                channel=body.get("channel"),
                auth_type=body.get("auth_type"),
                merchant_id=str(body.get("merchant_id") or ""),
                merchant_name=str(body.get("merchant_name") or ""),
                merchant_origin=body.get("merchant_origin"),
                target_url=str(body.get("target_url") or ""),
                original_cashier_url=body.get("original_cashier_url"),
                raw_merchant_qr_payload=body.get("raw_merchant_qr_payload"),
                app_launch_url=body.get("app_launch_url"),
                amount_minor=body.get("amount_minor", 0),
                currency=str(body.get("currency") or "CNY"),
                paired_device_id=str(body.get("paired_device_id") or ""),
                billing_scope=str(body.get("billing_scope") or "third_party_merchant_handoff"),
                merchant_of_record=str(body.get("merchant_of_record") or "third_party_merchant"),
                yongen_custody=body.get("yongen_custody", False),
                metadata=body.get("metadata") if isinstance(body.get("metadata"), Mapping) else None,
            )
            return _sanitize_outgoing_payload(svc.get_session_readback(sess.handoff_id, principal=principal), ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _list_or_detail_handler(request, *, default_kind: str | None = None):
        principal = _authenticate(request)
        svc = _get_service()
        params = getattr(request, "params", None) or {}
        handoff_id = str(params.get("handoff_id") or _extract_query_param(request, "handoff_id")).strip()
        try:
            if handoff_id:
                return _sanitize_outgoing_payload(svc.get_session_readback(handoff_id, principal=principal), ApiError)
            kind_filter = _extract_query_param(request, "handoff_kind") or default_kind
            sessions = svc.list_sessions(principal=principal, handoff_kind=kind_filter or None)
            return _sanitize_outgoing_payload({"sessions": sessions, "count": len(sessions)}, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _approve_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        svc = _get_service()
        try:
            res = svc.approve_handoff(
                handoff_id,
                principal=principal,
                actor=str(body.get("actor") or "user"),
                approval_verifier=_approval_verifier(body),
                extra_flags=body,
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _dispatch_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        svc = _get_service()
        try:
            res = svc.dispatch_handoff(
                handoff_id,
                principal=principal,
                paired_device_id=body.get("paired_device_id"),
                prefer_local_cashier_or_qr=bool(body.get("prefer_local_cashier_or_qr", False)),
                mark_device_launched=bool(body.get("mark_device_launched", False)),
                device_reachable=body.get("device_reachable") if "device_reachable" in body else None,
                app_installed=body.get("app_installed") if "app_installed" in body else None,
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _callback_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        svc = _get_service()
        try:
            res = svc.handle_app_return_callback(
                handoff_id,
                principal=principal,
                order_id=str(body.get("order_id") or ""),
                nonce=str(body.get("nonce") or ""),
                auth_context_hash=str(body.get("auth_context_hash") or ""),
                paired_device_id=str(body.get("paired_device_id") or ""),
                callback_url=body.get("callback_url"),
                claimed_status=body.get("claimed_status") or body.get("status"),
                paid=body.get("paid"),
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _readback_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        svc = _get_service()
        verifier = app.services.get("payment_handoff_readback_verifier")
        try:
            res = svc.verify_merchant_order_readback(
                handoff_id,
                principal=principal,
                merchant_order_readback=verifier if callable(verifier) else None,
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _fallback_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        svc = _get_service()
        try:
            res = svc.trigger_fallback(
                handoff_id,
                principal=principal,
                reason=str(body.get("reason") or "CROSS_DEVICE_LINK_FAILED"),
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _reconnect_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        svc = _get_service()
        try:
            res = svc.resume_after_reconnect(
                handoff_id,
                principal=principal,
                paired_device_id=str(body.get("paired_device_id") or ""),
                actor=str(body.get("actor") or "user"),
                approval_verifier=_approval_verifier(body),
                connection_state=str(body.get("connection_state") or "reconnected"),
                manual_takeover_completed=body.get("manual_takeover_completed", True) is True,
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    def _cancel_handler(request):
        principal = _authenticate(request)
        body = _require_json_object(request, ApiError)
        handoff_id = _resolve_handoff_id(request, body, ApiError)
        try:
            res = _get_service().cancel_handoff(
                handoff_id, principal=principal, reason=str(body.get("reason") or "USER_CANCELLED"),
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/payment_handoff/devices")
    @app.route("POST", "/api/features/payment_handoff/devices")
    def _devices_handler(request):
        principal = _authenticate(request)
        devices = _get_service().list_paired_devices(principal=principal)
        return _sanitize_outgoing_payload({"devices": devices, "count": len(devices)}, ApiError)

    def _detect_redirect_handler(request):
        _authenticate(request)
        body = _require_json_object(request, ApiError)
        hints = body.get("page_hints") if isinstance(body.get("page_hints"), Mapping) else None
        try:
            res = classify_wpe_redirect(
                str(body.get("url") or ""),
                registered_merchant_origin=body.get("registered_merchant_origin"),
                page_hints=hints,
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_handoff_error(exc, ApiError) from exc

    for prefix, default_kind in (
        ("/api/features/payment_handoff", "payment"),
        ("/api/features/auth_handoff", "auth"),
    ):
        app.route("POST", f"{prefix}/sessions")(
            lambda req, _k=default_kind: _create_session_handler(req, default_kind=_k)
        )
        app.route("GET", f"{prefix}/sessions")(
            lambda req, _k=(None if default_kind == "payment" else "auth"): _list_or_detail_handler(req, default_kind=_k)
        )
        app.route("GET", f"{prefix}/sessions/<handoff_id>")(
            lambda req: _list_or_detail_handler(req)
        )
        app.route("POST", f"{prefix}/approve")(_approve_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/approve")(_approve_handler)
        app.route("POST", f"{prefix}/dispatch")(_dispatch_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/dispatch")(_dispatch_handler)
        app.route("POST", f"{prefix}/callback")(_callback_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/callback")(_callback_handler)
        app.route("POST", f"{prefix}/readback")(_readback_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/readback")(_readback_handler)
        app.route("POST", f"{prefix}/fallback")(_fallback_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/fallback")(_fallback_handler)
        app.route("POST", f"{prefix}/reconnect")(_reconnect_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/reconnect")(_reconnect_handler)
        app.route("POST", f"{prefix}/cancel")(_cancel_handler)
        app.route("POST", f"{prefix}/sessions/<handoff_id>/cancel")(_cancel_handler)
        app.route("POST", f"{prefix}/detect_redirect")(_detect_redirect_handler)
