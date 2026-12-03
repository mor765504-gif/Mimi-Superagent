"""UI26 feature boundary for VNext18 commercial services, billing, Pure mode, and Cloud Advisor."""
from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
import importlib.util
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.affiliate_engine import build_tencent_product_advisor_plan
from deploy.mimi_cli.cloud_onboarding import (
    CloudOnboardingError,
    CloudOnboardingManager,
    CloudSKUOption,
)
from deploy.mimi_cli.commercial_payments import (
    AmountMismatchError,
    CommercialPaymentError,
    CommercialPaymentService,
    CommercialWaitError,
    DoubleCreditPreventedError,
    OrderAccessDeniedError,
    OrderNotFoundError,
    OrderStateError,
    SensitiveFieldForbiddenError,
    WebhookReplayError,
    WebhookSignatureError,
)
from deploy.mimi_cli.hosted_metering import (
    AccountBillingLedger,
    ClientMetricRejectedError,
    DEFAULT_TARIFF_VERSION,
    HostedMeteringError,
    MICRO_PER_CNY,
    RedemptionCodeError,
    RedemptionRateLimitError,
    decimal_to_micro,
    micro_to_decimal,
)
from deploy.mimi_cli.mimi_onboarding import FirstRunFlow
from deploy.mimi_cli.official_services import (
    OfficialServicesConfigStore,
    OfficialServicesError,
)


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


def _load_mimi_pure_module():
    mod = sys.modules.get("mimi_pure")
    if mod is not None:
        return mod
    repo_root = Path(__file__).resolve().parents[4]
    plugin_path = repo_root / "plugins" / "mimi-pure" / "mimi_pure.py"
    if not plugin_path.is_file():
        paired_path = repo_root / "backend" / "plugins" / "mimi-pure" / "mimi_pure.py"
        if paired_path.is_file():
            plugin_path = paired_path
    spec = importlib.util.spec_from_file_location("mimi_pure", plugin_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load mimi_pure plugin from {plugin_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mimi_pure"] = mod
    spec.loader.exec_module(mod)
    return mod


_FORBIDDEN_CLIENT_FIELDS = frozenset({
    "account_id",
    "principal",
    "balance",
    "paid_balance_micro",
    "promo_credit_micro",
    "available_micro",
    "price",
    "usage",
    "tokens",
    "cost_micro",
})

_FORBIDDEN_REDEEM_FIELDS = _FORBIDDEN_CLIENT_FIELDS | frozenset({
    "credit_cny",
    "credit_micro",
    "amount",
    "amount_cny",
    "amount_micro",
})


def _first_query(query: Mapping[str, Any] | None, key: str, default: str | None = None) -> str | None:
    if not isinstance(query, Mapping):
        return default
    val = query.get(key)
    if val is None:
        return default
    if isinstance(val, (list, tuple)):
        return str(val[0]) if val else default
    return str(val)


def _require_json_object(request, ApiError) -> dict[str, Any]:
    body = request.json
    if body is None:
        return {}
    if not isinstance(body, Mapping):
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
    return dict(body)


def _reject_forbidden_fields(body: Mapping[str, Any], forbidden: frozenset[str], ApiError) -> None:
    bad = sorted(k for k in body.keys() if str(k).strip().lower() in forbidden)
    if bad:
        raise ApiError(
            400,
            "CLIENT_METRIC_REJECTED",
            f"Client-supplied authoritative fields are forbidden: {', '.join(bad)}",
        )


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
    official = app.services.get("official_services")
    if official is not None and hasattr(official, "state_root"):
        return Path(official.state_root).resolve()
    flow = app.services.get("first_run_flow")
    if flow is not None and hasattr(flow, "root"):
        return Path(flow.root).resolve()
    cloud = app.services.get("cloud_onboarding")
    if cloud is not None and hasattr(cloud, "state_path"):
        return Path(cloud.state_path).resolve().parent
    auth = app.services.get("account_auth")
    if auth is not None and hasattr(auth, "_db_path"):
        return Path(auth._db_path).resolve().parent
    if not app.fixture:
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-commercial-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def register(app):
    """Register `/api/features/commercial/*` routes on a UI26 `App` instance."""
    ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _authenticate(request) -> str:
        if request.fixture:
            return str(request.auth.get("principal") or "fixture-owner")
        auth = request.auth
        if (
            not isinstance(auth, dict)
            or auth.get("authenticated") is not True
            or not isinstance(auth.get("principal"), str)
            or not auth["principal"].strip()
        ):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host identity is required")
        return auth["principal"].strip()

    def _resolve_services() -> dict[str, Any]:
        with init_lock:
            services = app.services
            state_root = _infer_state_root(app)

            official = services.get("official_services")
            if official is None:
                if state_root is None:
                    raise ApiError(503, "FEATURE_UNAVAILABLE", "official_services is not configured")
                official = OfficialServicesConfigStore(state_root)
                services["official_services"] = official

            ledger = services.get("billing_ledger")
            if ledger is None:
                if state_root is None:
                    raise ApiError(503, "FEATURE_UNAVAILABLE", "billing_ledger is not configured")
                conn = services.get("billing_conn")
                if conn is None:
                    db_path = state_root / "commercial_billing.sqlite3"
                    if not db_path.exists():
                        fd = os.open(str(db_path), os.O_CREAT | os.O_RDWR, 0o600)
                        os.close(fd)
                    os.chmod(db_path, 0o600)
                    conn = sqlite3.connect(str(db_path), check_same_thread=False)
                    services["billing_conn"] = conn
                ledger = AccountBillingLedger(conn)
                services["billing_ledger"] = ledger

            payments = services.get("commercial_payments")
            if payments is None:
                payments = CommercialPaymentService(ledger)
                services["commercial_payments"] = payments

            cloud = services.get("cloud_onboarding")
            if cloud is None:
                if state_root is None:
                    raise ApiError(503, "FEATURE_UNAVAILABLE", "cloud_onboarding is not configured")
                cloud = CloudOnboardingManager(state_path=state_root / "cloud_onboarding.json")
                services["cloud_onboarding"] = cloud

            flow = services.get("first_run_flow")
            if flow is None:
                if state_root is None:
                    raise ApiError(503, "FEATURE_UNAVAILABLE", "first_run_flow is not configured")
                flow = FirstRunFlow(state_root, official_services_store=official)
                services["first_run_flow"] = flow

            pure = services.get("mimi_pure")
            if pure is None:
                pure_mod = _load_mimi_pure_module()
                pure = pure_mod.MimiPurePlugin()
                services["mimi_pure"] = pure

            return {
                "official_services": official,
                "billing_ledger": ledger,
                "commercial_payments": payments,
                "cloud_onboarding": cloud,
                "first_run_flow": flow,
                "mimi_pure": pure,
            }

    def _tencent_advisor(svc, *, skus, product="cvm", region="ap-shanghai"):
        official = svc["official_services"]
        options = {"skus": skus, "product": product, "region": region, "official_services_store": official}
        engine = app.services.get("affiliate_engine")
        if engine is None:
            resolve_engine = app.services.get("resolve_affiliate_engine")
            if resolve_engine is not None:
                engine = resolve_engine()
        if engine is not None:
            return engine.get_tencent_advisor_view(**options)
        neutral_advisor = build_tencent_product_advisor_plan(**options)
        if product == "cvd":
            return neutral_advisor
        advisor = svc["cloud_onboarding"].get_tencent_advisor_view(**options)
        if (advisor["referral"].get("product"), advisor["referral"].get("region")) != (product, region):
            return neutral_advisor
        return {**neutral_advisor, **advisor}

    def _account_orders(ledger: AccountBillingLedger, account_id: str) -> list[dict[str, Any]]:
        with ledger._lock:
            rows = ledger.conn.execute(
                """
                SELECT order_id, status, environment, provider, currency, amount_micro,
                       refunded_micro, receipt_id, created_at, settled_at
                FROM billing_orders
                WHERE account_id = ?
                ORDER BY created_at DESC
                LIMIT 50
                """,
                (account_id,),
            ).fetchall()
        return [
            {
                "order_id": r[0],
                "status": r[1],
                "environment": r[2],
                "provider": r[3],
                "currency": r[4],
                "amount_micro": int(r[5]),
                "amount_cny": str(micro_to_decimal(int(r[5]))),
                "refunded_micro": int(r[6]),
                "receipt_id": r[7],
                "created_at": r[8],
                "settled_at": r[9],
            }
            for r in rows
        ]

    def _account_invoices(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "invoice_id": o.get("receipt_id") or o["order_id"],
                "order_id": o["order_id"],
                "status": o["status"],
                "currency": o["currency"],
                "amount_micros": int(o["amount_micro"]),
                "amount_cny": o["amount_cny"],
                "created_at": o["created_at"],
                "settled_at": o.get("settled_at"),
            }
            for o in orders
        ]

    def _account_ledger_items(ledger: AccountBillingLedger, account_id: str) -> list[dict[str, Any]]:
        with ledger._lock:
            rows = ledger.conn.execute(
                """
                SELECT entry_id, entry_type, currency, delta_micro, paid_delta_micro,
                       promo_delta_micro, balance_after_micro, order_id, created_at
                FROM billing_ledger_entries
                WHERE account_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 20
                """,
                (account_id,),
            ).fetchall()
        return [
            {
                "entry_id": r[0],
                "entry_type": r[1],
                "provider": r[1],
                "billing_mode": "hosted",
                "currency": r[2],
                "cost_micros": abs(int(r[3])),
                "delta_micro": int(r[3]),
                "paid_delta_micro": int(r[4]),
                "promo_delta_micro": int(r[5]),
                "balance_after_micro": int(r[6]),
                "order_id": r[7],
                "created_at": r[8],
            }
            for r in rows
        ]

    @app.route("GET", "/api/features/commercial/overview")
    def overview(request):
        account_id = _authenticate(request)
        svc = _resolve_services()
        official: OfficialServicesConfigStore = svc["official_services"]
        ledger: AccountBillingLedger = svc["billing_ledger"]
        payments: CommercialPaymentService = svc["commercial_payments"]
        flow: FirstRunFlow = svc["first_run_flow"]
        pure = svc["mimi_pure"]

        surface = (_first_query(request.query, "surface", "model_settings_balance") or "model_settings_balance").strip()
        ledger.ensure_account(account_id)
        bal = ledger.get_balance_summary(account_id)
        tariff = ledger.get_tariff(DEFAULT_TARIFF_VERSION).to_dict()
        flow_state = flow.get_state_snapshot()
        active_route = flow_state.get("active_route") or {}
        existing_t0_user = (
            active_route.get("service_mode") == "official_t0"
            or bal["paid_balance_micro"] > 0
            or bal["promo_credit_micro"] > 0
        )
        presentation = official.get_surface_presentation(surface, existing_t0_user=existing_t0_user)
        pure_status = pure.status(official)
        advisor = _tencent_advisor(svc, skus=())

        orders = _account_orders(ledger, account_id)
        return {
            "account_id": account_id,
            "surface": surface,
            "presentation": presentation,
            "tariff": {
                **tariff,
                "micro_per_cny": MICRO_PER_CNY,
            },
            "balance": {
                "currency": bal["currency"],
                "paid_balance_micro": bal["paid_balance_micro"],
                "promo_credit_micro": bal["promo_credit_micro"],
                "expiring_promo_micro": bal["expiring_promo_micro"],
                "non_expiring_promo_micro": bal["non_expiring_promo_micro"],
                "available_micro": bal["available_micro"],
                "reserved_micro": bal["reserved_micro"],
                "paid_balance_cny": bal["paid_balance_cny"],
                "promo_credit_cny": bal["promo_credit_cny"],
                "available_cny": bal["available_cny"],
                "reserved_cny": bal["reserved_cny"],
            },
            "orders": orders,
            "invoices": _account_invoices(orders),
            "usage": {
                "currency": bal["currency"],
                "items": _account_ledger_items(ledger, account_id),
            },
            "pure": pure_status,
            "tencent_referral": advisor["referral"],
            "first_run_flow": flow_state,
            "payment_availability": payments.get_payment_availability(live=False),
        }

    @app.route("POST", "/api/features/commercial/onboarding")
    def onboarding(request):
        account_id = _authenticate(request)
        svc = _resolve_services()
        ledger: AccountBillingLedger = svc["billing_ledger"]
        flow: FirstRunFlow = svc["first_run_flow"]

        body = _require_json_object(request, ApiError)
        _reject_forbidden_fields(body, _FORBIDDEN_CLIENT_FIELDS, ApiError)

        action = body.get("action")
        probe_result = None
        if action == "probe" or body.get("probe", True):
            probe_result = flow.probe_environment(
                central_network_reachable=bool(body.get("central_network_reachable", True)),
                local_model_endpoint_reachable=bool(body.get("local_model_endpoint_reachable", True)),
                remote_host_reachable=bool(body.get("remote_host_reachable", False)),
                remote_security_verified=bool(body.get("remote_security_verified", False)),
            )
            if action == "probe":
                return {
                    "ok": True,
                    "action": "probe",
                    "probe": probe_result,
                    "options": flow.get_options(),
                    "state": flow.get_state_snapshot(),
                }

        flow_state = flow.get_state_snapshot()
        has_active_route = flow_state.get("active_route") is not None
        use_switch = (action == "switch") or (action is None and has_active_route)

        try:
            if use_switch:
                result = flow.switch_route(
                    service_mode=body.get("service_mode"),
                    host_mode=body.get("host_mode"),
                    provider=body.get("provider"),
                    model=body.get("model"),
                    remote_endpoint=body.get("remote_endpoint"),
                    explicit_user_confirmation=bool(body.get("explicit_user_confirmation", False)),
                )
            else:
                service_mode = body.get("service_mode")
                if not isinstance(service_mode, str) or not service_mode.strip():
                    raise ApiError(400, "INVALID_INPUT", "service_mode is required")
                ledger.ensure_account(account_id)
                bal = ledger.get_balance_summary(account_id)
                result = flow.select_mode(
                    service_mode.strip(),
                    host_mode=body.get("host_mode"),
                    provider=body.get("provider"),
                    model=body.get("model"),
                    workspace=body.get("workspace"),
                    remote_endpoint=body.get("remote_endpoint"),
                    has_official_account=(True if request.fixture else request.auth.get("authenticated") is True),
                    has_official_balance_or_quota=bal["available_micro"] > 0,
                    skip_optional_imports=bool(body.get("skip_optional_imports", True)),
                    skip_mcp=bool(body.get("skip_mcp", True)),
                    skip_memory=bool(body.get("skip_memory", True)),
                )
        except ValueError as exc:
            msg = str(exc)
            code = "EXPLICIT_CONFIRMATION_REQUIRED" if "explicit_user_confirmation" in msg else "ONBOARDING_INVALID"
            raise ApiError(400, code, msg) from None

        return {
            "ok": True,
            "action": "switch" if use_switch else "select",
            "result": result,
            "probe": probe_result,
            "options": flow.get_options(),
            "state": flow.get_state_snapshot(),
        }

    @app.route("POST", "/api/features/commercial/pure")
    def pure_mode(request):
        account_id = _authenticate(request)
        svc = _resolve_services()
        official: OfficialServicesConfigStore = svc["official_services"]
        ledger: AccountBillingLedger = svc["billing_ledger"]
        flow: FirstRunFlow = svc["first_run_flow"]
        pure = svc["mimi_pure"]

        body = _require_json_object(request, ApiError)
        _reject_forbidden_fields(body, _FORBIDDEN_CLIENT_FIELDS, ApiError)

        action = str(body.get("action") or "").strip().lower()
        if not action and "enabled" in body:
            action = "set_commercial_recommendations"

        try:
            if action == "install":
                res = pure.install(
                    official,
                    enable_immediately=bool(body.get("enable_immediately", True)),
                )
            elif action == "enable":
                res = pure.enable(official)
            elif action == "disable":
                res = pure.disable(
                    official,
                    restore_recommendations=bool(body.get("restore_recommendations", False)),
                )
            elif action == "uninstall":
                res = pure.uninstall(
                    official,
                    restore_recommendations=bool(body.get("restore_recommendations", False)),
                )
            elif action == "set_commercial_recommendations":
                enabled = body.get("enabled")
                if type(enabled) is not bool:
                    raise ApiError(400, "INVALID_INPUT", "enabled must be a boolean")
                res = official.set_commercial_recommendations(enabled, source="core_settings")
            else:
                raise ApiError(
                    400,
                    "INVALID_ACTION",
                    "action must be one of install, enable, disable, uninstall, set_commercial_recommendations",
                )
        except OfficialServicesError as exc:
            raise ApiError(400, exc.code, str(exc)) from None

        ledger.ensure_account(account_id)
        bal = ledger.get_balance_summary(account_id)
        orders = _account_orders(ledger, account_id)
        active_route = flow.get_state_snapshot().get("active_route")

        return {
            "ok": True,
            "action": action,
            "result": res,
            "pure": pure.status(official),
            "preserved": {
                "balance": bal,
                "orders": orders,
                "active_route": active_route,
            },
        }

    @app.route("POST", "/api/features/commercial/redeem")
    def redeem(request):
        account_id = _authenticate(request)
        svc = _resolve_services()
        ledger: AccountBillingLedger = svc["billing_ledger"]

        body = _require_json_object(request, ApiError)
        _reject_forbidden_fields(body, _FORBIDDEN_REDEEM_FIELDS, ApiError)

        code = body.get("code")
        if not isinstance(code, str) or not code.strip():
            raise ApiError(400, "INVALID_REDEMPTION_CODE", "Non-empty redemption code is required")
        idem = body.get("idempotency_key")
        if idem is not None and (not isinstance(idem, str) or not idem.strip()):
            raise ApiError(400, "INVALID_INPUT", "idempotency_key must be a non-empty string")

        try:
            res = ledger.redeem_code(account_id, code.strip(), idempotency_key=idem)
            orders = _account_orders(ledger, account_id)
            return {
                **res,
                "orders": orders,
                "invoices": _account_invoices(orders),
                "usage": {
                    "currency": res.get("currency") or "CNY",
                    "items": _account_ledger_items(ledger, account_id),
                },
            }
        except RedemptionRateLimitError as exc:
            raise ApiError(429, exc.code, str(exc)) from None
        except RedemptionCodeError as exc:
            raise ApiError(400, exc.code, str(exc)) from None
        except HostedMeteringError as exc:
            raise ApiError(400, exc.code, str(exc)) from None

    @app.route("POST", "/api/features/commercial/orders")
    def create_order(request):
        account_id = _authenticate(request)
        svc = _resolve_services()
        payments: CommercialPaymentService = svc["commercial_payments"]

        body = _require_json_object(request, ApiError)
        _reject_forbidden_fields(
            body,
            _FORBIDDEN_CLIENT_FIELDS | frozenset({"status", "receipt_id", "refunded_micro", "settled_at"}),
            ApiError,
        )

        raw_amount = body.get("amount_cny", "10.00")
        if isinstance(raw_amount, (float, bool)):
            raise ApiError(400, "INVALID_AMOUNT", "Float/bool currency amounts are forbidden; use string or integer")
        try:
            decimal_to_micro(raw_amount, allow_zero=False, field_name="amount_cny")
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "INVALID_AMOUNT", str(exc)) from None

        live = bool(body.get("live", False))
        environment = str(body.get("environment") or ("prod" if live else "sandbox")).strip()
        provider = str(body.get("provider") or "sandbox_alipay").strip()
        idem = body.get("idempotency_key")
        metadata = body.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise ApiError(400, "INVALID_INPUT", "metadata must be a JSON object")

        try:
            order = payments.create_topup_order(
                account_id,
                Decimal(str(raw_amount).strip()) if not isinstance(raw_amount, int) else raw_amount,
                provider=provider,
                idempotency_key=idem,
                environment=environment,
                live=live,
                metadata=metadata,
            )
            checkout = None
            auto_checkout = bool(body.get("auto_checkout", True))
            if auto_checkout and order["status"] in ("CREATED", "CONFIRMED", "CHECKOUT_PENDING"):
                if order["status"] == "CREATED":
                    order = payments.confirm_order(order["order_id"], account_id=account_id, user_confirmed=True)
                checkout = payments.create_sandbox_checkout(order["order_id"], account_id=account_id)
                order = payments.get_order(order["order_id"], account_id=account_id)
        except CommercialWaitError as exc:
            raise ApiError(503, "WAIT_COMMERCIAL", str(exc)) from None
        except SensitiveFieldForbiddenError as exc:
            raise ApiError(400, exc.code, str(exc)) from None
        except OrderAccessDeniedError as exc:
            raise ApiError(403, exc.code, str(exc)) from None
        except (AmountMismatchError, OrderStateError, HostedMeteringError) as exc:
            raise ApiError(400, exc.code, str(exc)) from None
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "INVALID_AMOUNT", str(exc)) from None

        status = 200 if order.get("idempotent_replay") else 201
        ledger: AccountBillingLedger = svc["billing_ledger"]
        orders = _account_orders(ledger, account_id)
        return status, {
            "order_id": order["order_id"],
            "status": order["status"],
            "environment": order["environment"],
            "currency": order["currency"],
            "amount_micro": order["amount_micro"],
            "amount_cny": order["amount_cny"],
            "order": order,
            "checkout": checkout,
            "orders": orders,
            "invoices": _account_invoices(orders),
            "usage": {
                "currency": order["currency"],
                "items": _account_ledger_items(ledger, account_id),
            },
        }

    @app.route("POST", "/api/features/commercial/orders/webhook")
    def order_webhook(request):
        principal = _authenticate(request)
        svc = _resolve_services()
        payments: CommercialPaymentService = svc["commercial_payments"]

        body = _require_json_object(request, ApiError)
        order_id = body.get("order_id")
        if not isinstance(order_id, str) or not order_id.strip():
            raise ApiError(400, "INVALID_WEBHOOK", "order_id is required")

        signature = (
            request.headers.get("X-Mimi-Signature")
            or request.headers.get("x-mimi-signature")
            or request.headers.get("X-Webhook-Signature")
            or request.headers.get("x-webhook-signature")
            or body.get("signature")
        )
        if not isinstance(signature, str) or not signature.strip():
            raise ApiError(401, "INVALID_WEBHOOK_SIGNATURE", "HMAC-SHA256 webhook signature is required")

        try:
            if not request.fixture:
                payments.get_order(order_id.strip(), account_id=principal)
            return payments.handle_webhook(body, signature.strip())
        except WebhookSignatureError as exc:
            raise ApiError(401, exc.code, str(exc)) from None
        except OrderAccessDeniedError as exc:
            raise ApiError(403, exc.code, str(exc)) from None
        except OrderNotFoundError as exc:
            raise ApiError(404, exc.code, str(exc)) from None
        except (WebhookReplayError, DoubleCreditPreventedError) as exc:
            raise ApiError(409, exc.code, str(exc)) from None
        except CommercialWaitError as exc:
            raise ApiError(503, "WAIT_COMMERCIAL", str(exc)) from None
        except (
            AmountMismatchError,
            OrderStateError,
            SensitiveFieldForbiddenError,
            CommercialPaymentError,
            ClientMetricRejectedError,
            ValueError,
            TypeError,
        ) as exc:
            raise ApiError(400, getattr(exc, "code", "INVALID_WEBHOOK"), str(exc)) from None

    @app.route("GET", "/api/features/commercial/cloud-advisor")
    def cloud_advisor(request):
        _authenticate(request)
        svc = _resolve_services()
        official: OfficialServicesConfigStore = svc["official_services"]

        product = (_first_query(request.query, "product", "cvm") or "cvm").strip().lower()
        region = (_first_query(request.query, "region", "ap-shanghai") or "ap-shanghai").strip().lower()
        default_sku = CloudSKUOption(
            provider="tencent_cloud",
            sku_id="cvm.s5.small2",
            vcpu=1,
            memory_gb=2,
            region=region,
            os_name="Ubuntu 22.04",
            arch="x86_64",
            billing_cycle="monthly",
            live_monthly_price=None,
            currency=None,
            price_source="unquoted_offline",
            is_hardware_cvm=False,
            security_tier_estimate="generic_vps",
            notes="Live price requires direct provider quote; monthly billing default",
        )
        try:
            advisor = _tencent_advisor(svc, skus=[default_sku] if product == "cvm" else (), product=product, region=region)
        except CloudOnboardingError as exc:
            raise ApiError(400, exc.code, str(exc), exc.details) from None

        presentation = official.get_surface_presentation("cloud_buying_advisor")
        return {
            **advisor,
            "presentation": presentation,
        }

    @app.route("GET", "/api/features/commercial/summary")
    def commercial_summary(request):
        account_id = _authenticate(request)
        svc = _resolve_services()
        official: OfficialServicesConfigStore = svc["official_services"]
        ledger: AccountBillingLedger = svc["billing_ledger"]
        pure = svc["mimi_pure"]
        ledger.ensure_account(account_id)
        bal = ledger.get_balance_summary(account_id)
        pure_status = (
            pure.status(official)
            if hasattr(pure, "status")
            else {"installed": False, "enabled": False, "pure_enabled": False}
        )
        official_snap = official.get_state_snapshot() if hasattr(official, "get_state_snapshot") else {}
        return {
            "surface": "model_settings_balance",
            "pure": pure_status,
            "pure_mode": pure_status,
            "official_services": official_snap,
            "balance": bal,
        }
