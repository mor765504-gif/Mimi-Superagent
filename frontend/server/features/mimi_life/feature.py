"""UI26 feature boundary for Unified Mimi Life Engine (`/api/features/mimi_life/*`)."""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.mimi_life import (
    DEFERRED_OFFICIAL_API_PENDING,
    WAIT_COMMERCIAL_AUTH,
    WAIT_PLATFORM_AUTH,
    CrossUserLifeIsolationError,
    MimiLifeError,
    MimiLifeService,
    OrganicSortIntegrityError,
)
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
)


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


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
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-life-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def _require_json_object(request, ApiError) -> dict[str, Any]:
    body = request.json
    if body is None:
        return {}
    if not isinstance(body, Mapping):
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
    if "principal" in body or "profile" in body:
        raise ApiError(
            400,
            "SPOOFED_IDENTITY_FIELD_FORBIDDEN",
            "Client must not supply principal or profile; host auth is authoritative",
        )
    return dict(body)


def _query_param(request, key: str) -> str | None:
    raw = (request.query or {}).get(key)
    if isinstance(raw, list):
        return str(raw[0]).strip() if raw and raw[0] is not None else None
    if raw is not None:
        val = str(raw).strip()
        return val or None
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


def _map_life_error(exc: Exception, ApiError) -> Exception:
    if isinstance(exc, (CrossUserLifeIsolationError, CrossUserPaymentIsolationError)):
        return ApiError(403, getattr(exc, "code", "CROSS_USER_LIFE_ACCESS_DENIED"), "Cross-user access denied")
    if isinstance(exc, MGRSE3G12Violation):
        return ApiError(403, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, OrganicSortIntegrityError):
        return ApiError(400, exc.code, str(exc))
    if isinstance(exc, (DoubleChargePreventedError, PriceChangeReconfirmRequiredError)):
        return ApiError(409, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, QuoteExpiredError):
        return ApiError(410, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, (SensitiveDataLeakageError, ServerAuthoritativeAmountMismatch)):
        return ApiError(400, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, MimiLifeError):
        if exc.code in ("ORDER_NOT_FOUND", "OFFER_NOT_FOUND", "ADDRESS_NOT_FOUND", "UNKNOWN_ADAPTER"):
            return ApiError(404, exc.code, redact_sensitive_text(str(exc)))
        if exc.code == "SANDBOX_ONLY_MODE":
            return ApiError(403, exc.code, "Sandbox mode requires an explicit host fixture")
        if exc.code in (
            DEFERRED_OFFICIAL_API_PENDING,
            WAIT_COMMERCIAL_AUTH,
            WAIT_PLATFORM_AUTH,
            "SANDBOX_TRACKING_DISABLED",
            "CANNOT_CANCEL_COMPLETED_ORDER",
            "CANNOT_CANCEL_IN_FLIGHT_ORDER",
            "PAYMENT_REQUIRED_FOR_FULFILLMENT",
            "FULFILLMENT_TERMINAL",
            "INVALID_TRACKING_TRANSITION",
        ):
            return ApiError(409, exc.code, redact_sensitive_text(str(exc)))
        return ApiError(400, exc.code, redact_sensitive_text(str(exc)))
    if isinstance(exc, PaymentSandboxError):
        if exc.code == "ORDER_NOT_FOUND":
            return ApiError(404, "ORDER_NOT_FOUND", "Payment order not found")
        if exc.code == "SANDBOX_ONLY_MODE":
            return ApiError(403, "SANDBOX_ONLY_MODE", "Sandbox-only mode enforced")
        return ApiError(400, exc.code, redact_sensitive_text(str(exc)))
    return exc


def register(app):
    """Register `/api/features/mimi_life/*` routes on a UI26 `App` instance."""
    ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _authenticate(request) -> tuple[str, str]:
        if request.fixture:
            auth = request.auth or {}
            principal = str(auth.get("principal") or "fixture-owner").strip() or "fixture-owner"
            profile = str(auth.get("profile") or "default").strip() or "default"
            return principal, profile
        auth = request.auth
        if (
            not isinstance(auth, dict)
            or auth.get("authenticated") is not True
            or not isinstance(auth.get("principal"), str)
            or not auth["principal"].strip()
        ):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host identity is required")
        raw_profile = auth.get("profile")
        if raw_profile is not None and (not isinstance(raw_profile, str) or not raw_profile.strip()):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host profile must be a non-empty string")
        profile = raw_profile.strip() if isinstance(raw_profile, str) else "default"
        return auth["principal"].strip(), profile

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

    def _get_service() -> MimiLifeService:
        with init_lock:
            existing = app.services.get("mimi_life")
            if isinstance(existing, MimiLifeService):
                return existing
            state_root = _infer_state_root(app)
            existing_sbx = app.services.get("payment_sandbox")
            payment_sandbox = existing_sbx if isinstance(existing_sbx, PaymentSandboxService) else None
            svc = MimiLifeService(
                state_db_path=state_root / "mimi_life.sqlite3" if state_root is not None else ":memory:",
                payment_sandbox=payment_sandbox,
                seed_sandbox_catalog=app.fixture,
            )
            app.services["mimi_life"] = svc
            app.services.setdefault("payment_sandbox", svc.payment_sandbox)
            return svc

    def _preferred_region(principal: str, profile: str) -> str | None:
        lookup = app.services.get("mimi_life_region_provider")
        return lookup(principal, profile) if callable(lookup) else None

    @app.route("GET", "/api/features/mimi_life/adapters")
    def list_life_adapters(request):
        principal, profile = _authenticate(request)
        svc = _get_service()
        try:
            region = _query_param(request, "region") or _preferred_region(principal, profile)
            return svc.list_adapters(vertical=_query_param(request, "vertical"), region=region)
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("POST", "/api/features/mimi_life/search")
    def search_life_offers(request):
        principal, profile = _authenticate(request)
        body = _require_json_object(request, ApiError)
        svc = _get_service()
        try:
            action = str(body.get("action") or "search").strip().lower()
            if action == "compare" or ("offer_ids" in body and "query" not in body):
                return svc.compare_offers(body.get("offer_ids") or [])
            region = body.get("region") or body.get("country_code")
            if not region and not any(body.get(key) is not None for key in ("city", "lat", "lng")):
                region = _preferred_region(principal, profile)
            result = svc.search_offers(
                query=body.get("query"),
                vertical=body.get("vertical"),
                region=region,
                city=body.get("city"),
                lat=body.get("lat"),
                lng=body.get("lng"),
                adapter_id=body.get("adapter_id"),
                sort_by=str(body.get("sort_by") or "organic"),
                max_price_minor=body.get("max_price_minor"),
                coupon_only=bool(body.get("coupon_only", False)),
                limit=int(body.get("limit", 20)),
            )
            return _sanitize_outgoing_payload(result, ApiError)
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("POST", "/api/features/mimi_life/compare")
    def compare_life_offers(request):
        _authenticate(request)
        body = _require_json_object(request, ApiError)
        svc = _get_service()
        try:
            return svc.compare_offers(body.get("offer_ids") or [])
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/mimi_life/addresses")
    def list_life_addresses(request):
        principal, profile = _authenticate(request)
        svc = _get_service()
        return {"addresses": svc.list_addresses(principal=principal, profile=profile)}

    @app.route("POST", "/api/features/mimi_life/addresses")
    def add_life_address(request):
        principal, profile = _authenticate(request)
        body = _require_json_object(request, ApiError)
        svc = _get_service()
        try:
            return svc.add_address(
                principal=principal,
                profile=profile,
                label=str(body.get("label") or "Default"),
                recipient_name=str(body.get("recipient_name") or ""),
                contact_ref=str(body.get("contact_ref") or ""),
                country_code=str(body.get("country_code") or ""),
                city=str(body.get("city") or ""),
                line1=str(body.get("line1") or ""),
                line2=body.get("line2"),
                postal_code=body.get("postal_code"),
                lat=body.get("lat"),
                lng=body.get("lng"),
                is_default=bool(body.get("is_default", False)),
            )
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/mimi_life/cart")
    def get_life_cart(request):
        principal, profile = _authenticate(request)
        cart_id = _query_param(request, "cart_id") or "default"
        return _get_service().get_cart(principal=principal, profile=profile, cart_id=cart_id)

    @app.route("POST", "/api/features/mimi_life/cart")
    def mutate_life_cart(request):
        principal, profile = _authenticate(request)
        body = _require_json_object(request, ApiError)
        svc = _get_service()
        cart_id = str(body.get("cart_id") or "default").strip() or "default"
        action = str(body.get("action") or ("add" if "offer_id" in body else "get")).strip().lower()
        try:
            if action == "add":
                return svc.add_to_cart(
                    principal=principal,
                    profile=profile,
                    offer_id=str(body.get("offer_id") or ""),
                    quantity=int(body.get("quantity", 1)),
                    cart_id=cart_id,
                    claimed_unit_price_minor=body.get("claimed_unit_price_minor"),
                )
            if action == "remove":
                return svc.remove_from_cart(
                    principal=principal,
                    profile=profile,
                    offer_id=str(body.get("offer_id") or ""),
                    cart_id=cart_id,
                )
            if action == "clear":
                return svc.clear_cart(principal=principal, profile=profile, cart_id=cart_id)
            if action == "apply_coupon":
                return svc.apply_coupon(
                    principal=principal,
                    profile=profile,
                    coupon_code=body.get("coupon_code"),
                    cart_id=cart_id,
                )
            if action == "quote":
                return svc.quote_cart(
                    principal=principal,
                    profile=profile,
                    cart_id=cart_id,
                    address_id=body.get("address_id"),
                    payment_provider=str(body.get("payment_provider") or "stripe"),
                    sandbox_mode=bool(body.get("sandbox_mode", app.fixture)),
                )
            if action == "get":
                return svc.get_cart(principal=principal, profile=profile, cart_id=cart_id)
            raise ApiError(400, "INVALID_CART_ACTION", f"Unsupported cart action: {action}")
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/mimi_life/orders")
    def list_life_orders(request):
        principal, profile = _authenticate(request)
        orders = _get_service().list_orders(principal=principal, profile=profile)
        return _sanitize_outgoing_payload({"orders": orders}, ApiError)

    @app.route("POST", "/api/features/mimi_life/orders")
    def create_or_submit_life_order(request):
        principal, profile = _authenticate(request)
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        svc = _get_service()
        action = str(body.get("action") or ("submit" if (body.get("order_id") and body.get("takeover_nonce")) else "create")).strip().lower()
        try:
            if action == "submit":
                res = svc.submit_order(
                    order_id=str(body.get("order_id") or ""),
                    principal=principal,
                    profile=profile,
                    takeover_nonce=str(body.get("takeover_nonce") or ""),
                    idempotency_key=str(body.get("idempotency_key") or ""),
                    card_brand=body.get("card_brand"),
                    card_number=body.get("card_number") or body.get("pan"),
                    expiry=body.get("expiry"),
                    cvv=body.get("cvv") or body.get("cvc"),
                    cardholder=body.get("cardholder"),
                    actor="user",
                    user_authenticated=True,
                    model_approved=False,
                    payment_adapter=app.services.get("payment_sandbox_adapter"),
                )
                return _sanitize_outgoing_payload(res, ApiError)
            if action == "create":
                res = svc.create_order(
                    principal=principal,
                    profile=profile,
                    cart_id=str(body.get("cart_id") or "default"),
                    offer_id=body.get("offer_id"),
                    quantity=int(body.get("quantity", 1)),
                    address_id=body.get("address_id"),
                    payment_provider=str(body.get("payment_provider") or "stripe"),
                    execution_mode=str(body.get("execution_mode") or ("sandbox" if app.fixture else "live")),
                    claimed_total_minor=body.get("claimed_total_minor"),
                    actor="user",
                    user_authenticated=True,
                    model_approved=False,
                    clear_cart_after=bool(body.get("clear_cart_after", True)),
                )
                return _sanitize_outgoing_payload(res, ApiError)
            raise ApiError(400, "INVALID_ORDER_ACTION", f"Unsupported order action: {action}")
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc
        finally:
            _clear_sensitive_body_fields(body)

    @app.route("GET", "/api/features/mimi_life/orders/<order_id>")
    def get_life_order(request):
        principal, profile = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        try:
            order = _get_service().get_order(order_id=order_id, principal=principal, profile=profile)
            if order is None:
                raise ApiError(404, "ORDER_NOT_FOUND", "Mimi Life order not found")
            return _sanitize_outgoing_payload(order, ApiError)
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/mimi_life/orders/<order_id>/track")
    def get_life_order_tracking(request):
        principal, profile = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        try:
            tracking = _get_service().get_tracking(order_id=order_id, principal=principal, profile=profile)
            return _sanitize_outgoing_payload(tracking, ApiError)
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("GET", "/api/features/mimi_life/orders/<order_id>/after-sales")
    @app.route("GET", "/api/features/mimi_life/orders/<order_id>/refund")
    def get_life_order_after_sales(request):
        principal, profile = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        try:
            status = _get_service().get_after_sales(order_id=order_id, principal=principal, profile=profile)
            return _sanitize_outgoing_payload(status, ApiError)
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("POST", "/api/features/mimi_life/orders/<order_id>/track")
    def update_life_order_tracking(request):
        principal, profile = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        body = _require_json_object(request, ApiError)
        try:
            return _get_service().update_tracking(
                order_id=order_id,
                principal=principal,
                profile=profile,
                next_state=body.get("next_state"),
                advance=bool(body.get("advance", False)),
                note=body.get("note"),
                location_label=body.get("location_label"),
                lat=body.get("lat"),
                lng=body.get("lng"),
                eta_minutes=body.get("eta_minutes"),
            )
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc

    @app.route("POST", "/api/features/mimi_life/orders/<order_id>/cancel")
    def cancel_life_order(request):
        principal, profile = _authenticate(request)
        order_id = str((request.params or {}).get("order_id") or "").strip()
        if not order_id:
            raise ApiError(400, "INVALID_ORDER_ID", "order_id is required")
        body = _require_json_object(request, ApiError)
        _enforce_host_user_actor(body)
        try:
            res = _get_service().cancel_order(
                order_id=order_id,
                principal=principal,
                profile=profile,
                reason=str(body.get("reason") or "user_requested"),
                cancellation_fee_minor=int(body.get("cancellation_fee_minor", 0)),
                actor="user",
                user_authenticated=True,
                model_approved=False,
            )
            return _sanitize_outgoing_payload(res, ApiError)
        except Exception as exc:
            raise _map_life_error(exc, ApiError) from exc
