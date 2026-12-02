"""UI26 feature boundary for Apple Ecosystem Services (`/api/features/apple_services/*`)."""
from __future__ import annotations

from collections.abc import Mapping
import math
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.apple_services import (
    AppleEcosystemService,
    CONSENT_GATED_CAPABILITIES,
    LIVE_ACTIVITY_TYPES,
    SUPPORTED_USE_CASES,
    WEATHERKIT_DEFAULT_DATA_SETS,
    WEATHERKIT_SUPPORTED_DATA_SETS,
    build_apple_maps_chat_card,
)

from ..maps.feature import resolve_maps_router

_BASE = "/api/features/apple_services"

_ALLOWED_TOKEN_FIELDS = frozenset({"origin", "ttl_seconds"})
_ALLOWED_SEARCH_FIELDS = frozenset({"query", "lat", "lng", "language", "use_case"})
_ALLOWED_ROUTE_FIELDS = frozenset({"origin", "destination", "transport_type", "language", "use_case"})
_ALLOWED_CHAT_CARD_FIELDS = frozenset({
    "query",
    "region_hint",
    "lat",
    "lng",
    "country_code",
    "name",
    "address",
    "result_id",
    "use_case",
})
_ALLOWED_WEATHER_FIELDS = frozenset({"lat", "lng", "data_sets", "language", "country_code", "use_case"})
_ALLOWED_LIVE_ACTIVITY_FIELDS = frozenset({
    "activity_id",
    "activity_type",
    "title",
    "status",
    "progress",
    "eta_seconds",
    "subtitle",
    "deep_link",
    "attributes",
    "stale_after_seconds",
    "relevance_score",
})
_ALLOWED_CONSENT_FIELDS = frozenset({"capability", "granted", "scope", "reason"})


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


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
    root = Path(tempfile.mkdtemp(prefix="mimi-v18-apple-services-")).resolve()
    os.chmod(root, 0o700)
    app.services["v18_state_root"] = root
    return root


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _first_query_arg(query: Mapping[str, Any] | None, key: str) -> str | None:
    if not isinstance(query, Mapping):
        return None
    raw = query.get(key)
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    if raw is None:
        return None
    cleaned = str(raw).strip()
    return cleaned or None


def register(app):
    """Register `/api/features/apple_services/*` routes on a UI26 `App` instance."""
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
            or not isinstance(auth.get("profile"), str)
            or not auth["profile"].strip()
        ):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host identity is required")
        return auth["principal"].strip(), auth["profile"].strip()

    def _resolve_service() -> AppleEcosystemService:
        with init_lock:
            existing = app.services.get("apple_services")
            if existing is not None:
                return existing
            state_root = _infer_state_root(app)
            service = AppleEcosystemService(state_db_path=state_root / "apple_services.sqlite3")
            app.services["apple_services"] = service
            return service

    def _require_json_object(request, allowed_fields: frozenset[str], error_code: str) -> dict[str, Any]:
        body = request.json
        if body is None:
            return {}
        if not isinstance(body, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        unknown = set(body) - allowed_fields
        if unknown:
            raise ApiError(400, error_code, f"Unsupported fields: {sorted(unknown)}")
        return dict(body)

    @app.route("GET", f"{_BASE}/matrix")
    def apple_services_matrix(request):
        principal, profile = _authenticate(request)
        return _resolve_service().get_capability_matrix(principal=principal, profile=profile)

    def _handle_mapkit_token(request):
        _authenticate(request)
        origin: str | None = None
        ttl_seconds = 1800
        if request.method == "POST":
            body = _require_json_object(request, _ALLOWED_TOKEN_FIELDS, "INVALID_MAPKIT_TOKEN_REQUEST")
            if body.get("origin") is not None:
                if not isinstance(body["origin"], str) or not body["origin"].strip():
                    raise ApiError(400, "INVALID_MAPKIT_TOKEN_REQUEST", "origin must be a non-empty string")
                origin = body["origin"].strip()
            if body.get("ttl_seconds") is not None:
                ttl_val = body["ttl_seconds"]
                if isinstance(ttl_val, bool) or not isinstance(ttl_val, int):
                    raise ApiError(400, "INVALID_MAPKIT_TOKEN_REQUEST", "ttl_seconds must be an integer")
                ttl_seconds = ttl_val
        else:
            origin = _first_query_arg(request.query, "origin")
            ttl_raw = _first_query_arg(request.query, "ttl_seconds")
            if ttl_raw is not None:
                try:
                    ttl_seconds = int(ttl_raw)
                except ValueError:
                    raise ApiError(400, "INVALID_MAPKIT_TOKEN_REQUEST", "ttl_seconds must be an integer") from None
        return _resolve_service().generate_mapkit_token(origin=origin, ttl_seconds=ttl_seconds)

    @app.route("GET", f"{_BASE}/mapkit/token")
    def apple_services_mapkit_token_get(request):
        return _handle_mapkit_token(request)

    @app.route("POST", f"{_BASE}/mapkit/token")
    def apple_services_mapkit_token_post(request):
        return _handle_mapkit_token(request)

    @app.route("POST", f"{_BASE}/maps/search")
    def apple_services_maps_search(request):
        _authenticate(request)
        if not isinstance(request.json, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        body = _require_json_object(request, _ALLOWED_SEARCH_FIELDS, "INVALID_APPLE_MAPS_SEARCH")
        query = body.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ApiError(400, "INVALID_APPLE_MAPS_SEARCH", "query is required")

        lat = body.get("lat")
        lng = body.get("lng")
        if (lat is None) != (lng is None):
            raise ApiError(400, "INVALID_APPLE_MAPS_SEARCH", "lat and lng must both be provided together")
        if lat is not None and (not _is_finite_number(lat) or not _is_finite_number(lng)):
            raise ApiError(400, "INVALID_APPLE_MAPS_SEARCH", "lat and lng must be finite numbers")

        language = body.get("language", "en-US")
        if not isinstance(language, str) or not language.strip():
            raise ApiError(400, "INVALID_APPLE_MAPS_SEARCH", "language must be a non-empty string")

        use_case = body.get("use_case", "general")
        if not isinstance(use_case, str) or use_case.strip().lower() not in SUPPORTED_USE_CASES:
            raise ApiError(400, "INVALID_APPLE_MAPS_SEARCH", "Unsupported use_case")

        try:
            return _resolve_service().search_places(
                query=query.strip(),
                lat=float(lat) if lat is not None else None,
                lng=float(lng) if lng is not None else None,
                language=language.strip(),
                use_case=use_case.strip().lower(),
            )
        except ValueError as exc:
            raise ApiError(400, "INVALID_APPLE_MAPS_SEARCH", str(exc)) from None

    @app.route("POST", f"{_BASE}/maps/route")
    def apple_services_maps_route(request):
        _authenticate(request)
        if not isinstance(request.json, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        body = _require_json_object(request, _ALLOWED_ROUTE_FIELDS, "INVALID_APPLE_MAPS_ROUTE")

        origin = body.get("origin")
        destination = body.get("destination")
        if not isinstance(origin, str) or not origin.strip() or not isinstance(destination, str) or not destination.strip():
            raise ApiError(400, "INVALID_APPLE_MAPS_ROUTE", "origin and destination are required")

        transport_type = body.get("transport_type", "Automobile")
        if not isinstance(transport_type, str) or not transport_type.strip():
            raise ApiError(400, "INVALID_APPLE_MAPS_ROUTE", "transport_type must be a non-empty string")

        language = body.get("language", "en-US")
        if not isinstance(language, str) or not language.strip():
            raise ApiError(400, "INVALID_APPLE_MAPS_ROUTE", "language must be a non-empty string")

        use_case = body.get("use_case", "general")
        if not isinstance(use_case, str) or use_case.strip().lower() not in SUPPORTED_USE_CASES:
            raise ApiError(400, "INVALID_APPLE_MAPS_ROUTE", "Unsupported use_case")

        try:
            return _resolve_service().plan_route(
                origin=origin.strip(),
                destination=destination.strip(),
                transport_type=transport_type.strip(),
                language=language.strip(),
                use_case=use_case.strip().lower(),
            )
        except ValueError as exc:
            raise ApiError(400, "INVALID_APPLE_MAPS_ROUTE", str(exc)) from None

    @app.route("POST", f"{_BASE}/maps/chat_card")
    def apple_services_maps_chat_card(request):
        _authenticate(request)
        if not isinstance(request.json, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        body = _require_json_object(request, _ALLOWED_CHAT_CARD_FIELDS, "INVALID_APPLE_MAPS_CHAT_CARD")

        query = body.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", "query is required")

        region_hint = body.get("region_hint")
        if region_hint is not None:
            if not isinstance(region_hint, str) or region_hint.strip().lower() not in ("cn_mainland", "overseas"):
                raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", "region_hint must be cn_mainland or overseas")
            region_hint = region_hint.strip().lower()

        lat = body.get("lat")
        lng = body.get("lng")
        if (lat is None) != (lng is None):
            raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", "lat and lng must both be provided together")
        if lat is not None and (not _is_finite_number(lat) or not _is_finite_number(lng)):
            raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", "lat and lng must be finite numbers")

        use_case = body.get("use_case", "chat")
        if not isinstance(use_case, str) or use_case.strip().lower() not in SUPPORTED_USE_CASES:
            raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", "Unsupported use_case")

        for str_field in ("country_code", "name", "address", "result_id"):
            val = body.get(str_field)
            if val is not None and not isinstance(val, str):
                raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", f"{str_field} must be a string or null")

        try:
            return build_apple_maps_chat_card(
                query=query.strip(),
                region_hint=region_hint,
                lat=float(lat) if lat is not None else None,
                lng=float(lng) if lng is not None else None,
                country_code=body.get("country_code"),
                name=body.get("name"),
                address=body.get("address"),
                result_id=body.get("result_id"),
                use_case=use_case.strip().lower(),
            )
        except ValueError as exc:
            raise ApiError(400, "INVALID_APPLE_MAPS_CHAT_CARD", str(exc)) from None

    def _handle_weather(request):
        _authenticate(request)
        if request.method == "POST":
            if not isinstance(request.json, Mapping):
                raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
            body = _require_json_object(request, _ALLOWED_WEATHER_FIELDS, "INVALID_WEATHER_REQUEST")
            lat = body.get("lat")
            lng = body.get("lng")
            data_sets = body.get("data_sets", list(WEATHERKIT_DEFAULT_DATA_SETS))
            language = body.get("language", "en")
            country_code = body.get("country_code")
            use_case = body.get("use_case", "general")
        else:
            lat_raw = _first_query_arg(request.query, "lat")
            lng_raw = _first_query_arg(request.query, "lng")
            if lat_raw is None or lng_raw is None:
                raise ApiError(400, "INVALID_WEATHER_REQUEST", "lat and lng are required")
            try:
                lat = float(lat_raw)
                lng = float(lng_raw)
            except ValueError:
                raise ApiError(400, "INVALID_WEATHER_REQUEST", "lat and lng must be finite numbers") from None
            ds_raw = _first_query_arg(request.query, "data_sets")
            data_sets = (
                [part.strip() for part in ds_raw.split(",") if part.strip()]
                if ds_raw
                else list(WEATHERKIT_DEFAULT_DATA_SETS)
            )
            language = _first_query_arg(request.query, "language") or "en"
            country_code = _first_query_arg(request.query, "country_code")
            use_case = _first_query_arg(request.query, "use_case") or "general"

        if not _is_finite_number(lat) or not _is_finite_number(lng):
            raise ApiError(400, "INVALID_WEATHER_REQUEST", "lat and lng must be finite numbers")
        if not isinstance(data_sets, list) or not data_sets or any(
            not isinstance(ds, str) or ds.strip() not in WEATHERKIT_SUPPORTED_DATA_SETS
            for ds in data_sets
        ):
            raise ApiError(400, "INVALID_WEATHER_REQUEST", "Unsupported weatherkit data_sets")
        if not isinstance(language, str) or not language.strip():
            raise ApiError(400, "INVALID_WEATHER_REQUEST", "language must be a non-empty string")
        if country_code is not None and (not isinstance(country_code, str) or not country_code.strip()):
            raise ApiError(400, "INVALID_WEATHER_REQUEST", "country_code must be a non-empty string or null")
        if not isinstance(use_case, str) or use_case.strip().lower() not in SUPPORTED_USE_CASES:
            raise ApiError(400, "INVALID_WEATHER_REQUEST", "Unsupported use_case")

        try:
            service = _resolve_service()
            return resolve_maps_router(app).get_weather(
                lat=float(lat),
                lng=float(lng),
                data_sets=[ds.strip() for ds in data_sets],
                language=language.strip(),
                country_code=country_code.strip() if isinstance(country_code, str) else None,
                use_case=use_case.strip().lower(),
                apple_service=service,
            )
        except ValueError as exc:
            raise ApiError(400, "INVALID_WEATHER_REQUEST", str(exc)) from None

    @app.route("GET", f"{_BASE}/weather")
    def apple_services_weather_get(request):
        return _handle_weather(request)

    @app.route("POST", f"{_BASE}/weather")
    def apple_services_weather_post(request):
        return _handle_weather(request)

    @app.route("POST", f"{_BASE}/live_activity")
    def apple_services_live_activity(request):
        _authenticate(request)
        if not isinstance(request.json, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        body = _require_json_object(request, _ALLOWED_LIVE_ACTIVITY_FIELDS, "INVALID_LIVE_ACTIVITY")

        activity_id = body.get("activity_id")
        activity_type = body.get("activity_type")
        title = body.get("title")
        status = body.get("status")
        if not isinstance(activity_id, str) or not activity_id.strip():
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", "activity_id is required")
        if not isinstance(activity_type, str) or activity_type.strip().lower() not in LIVE_ACTIVITY_TYPES:
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", "activity_type must be delivery, ride, or task")
        if not isinstance(title, str) or not title.strip():
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", "title is required")
        if not isinstance(status, str) or not status.strip():
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", "status is required")

        attributes = body.get("attributes")
        if attributes is not None and not isinstance(attributes, Mapping):
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", "attributes must be an object or null")

        stale_after = body.get("stale_after_seconds")
        if stale_after is not None and (isinstance(stale_after, bool) or not isinstance(stale_after, int)):
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", "stale_after_seconds must be an integer or null")

        try:
            return _resolve_service().build_live_activity(
                activity_id=activity_id.strip(),
                activity_type=activity_type.strip().lower(),
                title=title.strip(),
                status=status.strip(),
                progress=body.get("progress"),
                eta_seconds=body.get("eta_seconds"),
                subtitle=body.get("subtitle"),
                deep_link=body.get("deep_link"),
                attributes=dict(attributes) if isinstance(attributes, Mapping) else None,
                stale_after_seconds=stale_after,
                relevance_score=body.get("relevance_score"),
            )
        except ValueError as exc:
            raise ApiError(400, "INVALID_LIVE_ACTIVITY", str(exc)) from None

    @app.route("GET", f"{_BASE}/consent")
    def apple_services_consent_get(request):
        principal, profile = _authenticate(request)
        capability = _first_query_arg(request.query, "capability")
        svc = _resolve_service()
        if capability is not None:
            if capability not in CONSENT_GATED_CAPABILITIES:
                raise ApiError(400, "INVALID_CONSENT_CAPABILITY", f"Unsupported consent capability: {capability}")
            return svc.check_consent(principal=principal, profile=profile, capability=capability)
        return {
            "principal": principal,
            "profile": profile,
            "consents": svc.list_consents(principal, profile),
        }

    @app.route("POST", f"{_BASE}/consent")
    def apple_services_consent_post(request):
        principal, profile = _authenticate(request)
        if not isinstance(request.json, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        body = _require_json_object(request, _ALLOWED_CONSENT_FIELDS, "INVALID_CONSENT_REQUEST")
        capability = body.get("capability")
        granted = body.get("granted")
        if not isinstance(capability, str) or capability.strip() not in CONSENT_GATED_CAPABILITIES:
            raise ApiError(400, "INVALID_CONSENT_CAPABILITY", "Unsupported consent capability")
        if not isinstance(granted, bool):
            raise ApiError(400, "INVALID_CONSENT_REQUEST", "granted must be a boolean")
        scope = body.get("scope")
        if scope is not None and not isinstance(scope, str):
            raise ApiError(400, "INVALID_CONSENT_REQUEST", "scope must be a string or null")
        reason = body.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise ApiError(400, "INVALID_CONSENT_REQUEST", "reason must be a string or null")

        return _resolve_service().set_consent(
            principal=principal,
            profile=profile,
            capability=capability.strip(),
            granted=granted,
            scope=scope,
            reason=reason,
        )
