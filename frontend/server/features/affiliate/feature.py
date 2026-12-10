"""UI26 feature boundary for Cross-Platform Affiliate & Cloud Execution Environments (`/api/features/affiliate/*`)."""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.affiliate_engine import LEDGER_STATUS_ESTIMATED, AffiliateEngine, AffiliateError
from deploy.mimi_cli.cloud_onboarding import CloudOnboardingError
from deploy.mimi_cli.official_services import OfficialServicesConfigStore


_PROGRAM_AUTH_FIELDS = frozenset({
    "approved", "onboarding_status", "partner_id", "tracking_id", "tracking_param_name",
    "commission_bps", "currency", "channel_type", "allowed_hosts", "tencent_referral",
    "resolved_redirect_url",
})


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


def _first_query(query: Mapping[str, Any] | None, key: str, default: str | None = None) -> str | None:
    if not isinstance(query, Mapping):
        return default
    val = query.get(key)
    if val is None:
        return default
    if isinstance(val, (list, tuple)):
        return str(val[0]) if val else default
    return str(val)


def _parse_bool_flag(raw: Any, *, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    return default


def _infer_state_root(app) -> Path:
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
    cloud = app.services.get("cloud_onboarding")
    if cloud is not None and hasattr(cloud, "state_path"):
        return Path(cloud.state_path).resolve().parent
    root = Path(tempfile.mkdtemp(prefix="mimi-v18-affiliate-")).resolve()
    os.chmod(root, 0o700)
    app.services["v18_state_root"] = root
    return root


def register(app):
    """Register `/api/features/affiliate/*` routes on a UI26 `App` instance."""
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
        profile = raw_profile.strip() if isinstance(raw_profile, str) and raw_profile.strip() else "default"
        return auth["principal"].strip(), profile

    def _require_billing_admin(request, principal: str, profile: str) -> None:
        # The transport projects only the authenticated host identity. Roles
        # come from the deployment's trusted Ops resolver for that identity.
        resolve_role = app.services.get("affiliate_ops_role_for")
        if not request.fixture and callable(resolve_role) and resolve_role(principal, profile) == "billing_admin":
            return
        raise ApiError(403, "BILLING_ADMIN_REQUIRED", "Billing administrator role is required")

    def _resolve_engine() -> AffiliateEngine:
        with init_lock:
            existing = app.services.get("affiliate_engine")
            if existing is not None:
                return existing
            state_root = _infer_state_root(app)
            official = app.services.get("official_services")
            if official is None:
                official = OfficialServicesConfigStore(state_root)
                app.services["official_services"] = official
            engine = AffiliateEngine(
                state_db_path=state_root / "affiliate_state.sqlite3",
                official_services_store=official,
            )
            app.services["affiliate_engine"] = engine
            return engine

    app.services["resolve_affiliate_engine"] = _resolve_engine

    def _require_json_object(request) -> dict[str, Any]:
        body = request.json
        if body is None:
            return {}
        if not isinstance(body, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        return dict(body)

    def _raise_mapped_error(exc: AffiliateError | CloudOnboardingError) -> None:
        if isinstance(exc, AffiliateError):
            status = {
                "E_LEDGER_ENTRY_NOT_FOUND": 404,
                "E_ATTRIBUTION_KEY_CONFLICT": 409,
            }.get(exc.code, 400)
            raise ApiError(status, exc.code, str(exc), exc.details) from None
        raise ApiError(400, exc.code, str(exc), exc.details) from None

    @app.route("GET", "/api/features/affiliate/programs")
    def affiliate_programs(request):
        _authenticate(request)
        engine = _resolve_engine()
        category = _first_query(request.query, "category")
        region = _first_query(request.query, "region")
        include_reserved = _parse_bool_flag(_first_query(request.query, "include_reserved"), default=True)
        pure_mode = _parse_bool_flag(_first_query(request.query, "pure_mode"), default=False)
        programs = engine.list_programs(
            category=category,
            region=region,
            include_reserved=include_reserved,
            pure_mode=pure_mode,
        )
        return {
            "count": len(programs),
            "pure_mode": pure_mode,
            "programs": programs,
        }

    @app.route("POST", "/api/features/affiliate/resolve")
    def affiliate_resolve(request):
        principal, profile = _authenticate(request)
        engine = _resolve_engine()
        body = _require_json_object(request)

        pure_mode = bool(body.get("pure_mode", False))
        offers = body.get("offers")
        if offers is not None:
            if not isinstance(offers, list):
                raise ApiError(400, "INVALID_INPUT", "offers must be a list")
            try:
                return engine.rank_offers(offers, pure_mode=pure_mode)
            except AffiliateError as exc:
                _raise_mapped_error(exc)

        program_id = body.get("program_id")
        target_url = body.get("target_url")
        region = body.get("region") or "US"
        if not isinstance(program_id, str) or not program_id.strip():
            raise ApiError(400, "INVALID_INPUT", "program_id is required")
        if not isinstance(target_url, str) or not target_url.strip():
            raise ApiError(400, "INVALID_INPUT", "target_url is required")

        try:
            return engine.resolve_link(
                program_id=program_id.strip(),
                target_url=target_url.strip(),
                region=str(region).strip(),
                principal=principal,
                profile=profile,
                surface=body.get("surface"),
                pure_mode=pure_mode,
                product=str(body.get("product") or "cvm"),
                resolved_redirect_url=body.get("resolved_redirect_url"),
                idempotency_key=body.get("idempotency_key"),
            )
        except (AffiliateError, CloudOnboardingError) as exc:
            _raise_mapped_error(exc)

    @app.route("GET", "/api/features/affiliate/attribution")
    def affiliate_attribution_get(request):
        principal, _profile = _authenticate(request)
        engine = _resolve_engine()
        token = _first_query(request.query, "attribution_token")
        if token:
            rec = engine.get_attribution(token)
            if rec is None:
                raise ApiError(404, "ATTRIBUTION_NOT_FOUND", "Attribution token not found")
            return rec
        program_id = _first_query(request.query, "program_id")
        limit_raw = _first_query(request.query, "limit", "100")
        try:
            limit = int(limit_raw or 100)
        except ValueError:
            raise ApiError(400, "INVALID_INPUT", "limit must be an integer") from None
        items = engine.list_attributions(principal=principal, program_id=program_id, limit=limit)
        return {"count": len(items), "attributions": items}

    @app.route("POST", "/api/features/affiliate/attribution")
    def affiliate_attribution_post(request):
        principal, profile = _authenticate(request)
        engine = _resolve_engine()
        body = _require_json_object(request)
        token = body.get("attribution_token")
        if isinstance(token, str) and token.strip() and not body.get("target_url"):
            rec = engine.get_attribution(token.strip())
            if rec is None:
                raise ApiError(404, "ATTRIBUTION_NOT_FOUND", "Attribution token not found")
            return rec

        program_id = body.get("program_id")
        target_url = body.get("target_url")
        if not isinstance(program_id, str) or not program_id.strip() or not isinstance(target_url, str) or not target_url.strip():
            raise ApiError(400, "INVALID_INPUT", "program_id and target_url (or attribution_token) are required")
        try:
            return engine.resolve_link(
                program_id=program_id.strip(),
                target_url=target_url.strip(),
                region=str(body.get("region") or "US").strip(),
                principal=principal,
                profile=profile,
                surface=body.get("surface"),
                pure_mode=bool(body.get("pure_mode", False)),
                product=str(body.get("product") or "cvm"),
                resolved_redirect_url=body.get("resolved_redirect_url"),
                idempotency_key=body.get("idempotency_key"),
            )
        except (AffiliateError, CloudOnboardingError) as exc:
            _raise_mapped_error(exc)

    @app.route("GET", "/api/features/affiliate/ledger")
    def affiliate_ledger_get(request):
        principal, _profile = _authenticate(request)
        engine = _resolve_engine()
        program_id = _first_query(request.query, "program_id")
        return engine.get_ledger_summary(principal=principal, program_id=program_id)

    @app.route("GET", "/api/features/affiliate/admin/program_auth")
    def affiliate_program_auth_get(request):
        _require_billing_admin(request, *_authenticate(request))
        engine = _resolve_engine()
        program_id = _first_query(request.query, "program_id")
        try:
            if program_id is not None:
                return engine.get_program_auth(program_id)
            programs = engine.list_programs()
            return {"count": len(programs), "programs": programs}
        except AffiliateError as exc:
            _raise_mapped_error(exc)

    @app.route("POST", "/api/features/affiliate/admin/program_auth")
    def affiliate_program_auth_post(request):
        _require_billing_admin(request, *_authenticate(request))
        body = _require_json_object(request)
        program_id = body.pop("program_id", None)
        if not isinstance(program_id, str) or not program_id.strip():
            raise ApiError(400, "INVALID_INPUT", "program_id is required")
        if body.keys() - _PROGRAM_AUTH_FIELDS:
            raise ApiError(400, "INVALID_INPUT", "Unsupported program authorization field")
        if body.get("onboarding_status") is None and body.get("approved") is None:
            raise ApiError(400, "INVALID_INPUT", "onboarding_status or approved is required")
        try:
            return _resolve_engine().configure_program_auth(program_id, **body)
        except (AffiliateError, CloudOnboardingError) as exc:
            _raise_mapped_error(exc)

    @app.route("POST", "/api/features/affiliate/ledger")
    def affiliate_ledger_post(request):
        principal, profile = _authenticate(request)
        body = _require_json_object(request)
        action = str(body.get("action") or "record").strip().lower()
        status = str(body.get("status") or LEDGER_STATUS_ESTIMATED).strip().upper()
        if action in {"confirm", "reconcile_settlement"} or (action == "record" and status != LEDGER_STATUS_ESTIMATED):
            _require_billing_admin(request, principal, profile)
        engine = _resolve_engine()
        try:
            if action == "confirm":
                entry_id = str(body.get("entry_id") or "").strip()
                receipt_id = str(body.get("receipt_id") or "").strip()
                if not entry_id:
                    raise ApiError(400, "INVALID_INPUT", "entry_id is required")
                return engine.confirm_commission(
                    entry_id,
                    receipt_id=receipt_id,
                    confirmed_micros=body.get("confirmed_micros"),
                )
            if action == "reconcile_settlement":
                items = body.get("items")
                if not isinstance(items, list):
                    raise ApiError(400, "INVALID_INPUT", "items must be a list")
                return engine.reconcile_settlement(
                    batch_id=str(body.get("batch_id") or "").strip(),
                    program_id=str(body.get("program_id") or "").strip(),
                    currency=str(body.get("currency") or "USD").strip(),
                    items=items,
                    reported_total_micros=body.get("reported_total_micros"),
                )
            if action == "record":
                return engine.record_commission_entry(
                    program_id=str(body.get("program_id") or "").strip(),
                    order_ref=str(body.get("order_ref") or "").strip(),
                    principal=principal,
                    profile=profile,
                    region=str(body.get("region") or "US").strip(),
                    order_amount_micros=body.get("order_amount_micros"),
                    order_amount=body.get("order_amount"),
                    commission_micros=body.get("commission_micros"),
                    commission_amount=body.get("commission_amount"),
                    currency=body.get("currency"),
                    attribution_token=body.get("attribution_token"),
                    status=status,
                    source=str(body.get("source") or "order_event").strip(),
                    receipt_id=body.get("receipt_id"),
                )
            raise ApiError(400, "INVALID_ACTION", f"Unsupported ledger action: {action!r}")
        except AffiliateError as exc:
            _raise_mapped_error(exc)

    @app.route("POST", "/api/features/affiliate/clawback")
    def affiliate_clawback(request):
        _require_billing_admin(request, *_authenticate(request))
        engine = _resolve_engine()
        body = _require_json_object(request)
        try:
            return engine.clawback_commission(
                clawback_id=str(body.get("clawback_id") or "").strip(),
                entry_id=body.get("entry_id"),
                program_id=body.get("program_id"),
                order_ref=body.get("order_ref"),
                reason=str(body.get("reason") or "refund").strip(),
                clawback_micros=body.get("clawback_micros"),
            )
        except AffiliateError as exc:
            _raise_mapped_error(exc)

    @app.route("GET", "/api/features/affiliate/execution_environments")
    def affiliate_execution_environments(request):
        _authenticate(request)
        engine = _resolve_engine()
        platform = _first_query(request.query, "platform", "macos") or "macos"
        region = _first_query(request.query, "region", "ap-shanghai") or "ap-shanghai"
        product = _first_query(request.query, "product", "cvm") or "cvm"
        pure_mode = _parse_bool_flag(_first_query(request.query, "pure_mode"), default=False)
        ios_promo = _parse_bool_flag(_first_query(request.query, "ios_cloud_promo_enabled"), default=False)
        hw_verified = _parse_bool_flag(_first_query(request.query, "hardware_attestation_verified"), default=False)
        evidence = None
        if hw_verified:
            tee_type = _first_query(request.query, "tee_type")
            measurement = _first_query(request.query, "measurement")
            if tee_type and measurement:
                evidence = {"tee_type": tee_type, "measurement": measurement}
        try:
            return engine.build_execution_environments_convergence(
                platform=platform,
                region=region,
                product=product,
                pure_mode=pure_mode,
                ios_cloud_promo_enabled=ios_promo,
                hardware_attestation_verified=hw_verified,
                attestation_evidence=evidence,
            )
        except (AffiliateError, CloudOnboardingError) as exc:
            _raise_mapped_error(exc)
