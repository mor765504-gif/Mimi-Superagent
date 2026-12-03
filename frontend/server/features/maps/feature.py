"""UI26 feature boundary for destination-aware Maps Routing (`/api/features/maps/*`)."""
from __future__ import annotations

from collections.abc import Mapping
import math
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.maps_routing import MapsRoutingService, SUPPORTED_QUERY_TYPES


_ALLOWED_QUERY_FIELDS = frozenset({
    "session_id",
    "message_id",
    "request_key",
    "query_type",
    "destination",
    "origin",
    "lat",
    "lng",
    "client_platform",
    "preferred_provider",
    "travel_mode",
})

_router_init_lock = threading.RLock()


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
    root = Path(tempfile.mkdtemp(prefix="mimi-v18-maps-")).resolve()
    os.chmod(root, 0o700)
    app.services["v18_state_root"] = root
    return root


def _is_finite_coord(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def resolve_maps_router(app) -> MapsRoutingService:
    with _router_init_lock:
        existing = app.services.get("maps_router")
        if existing is not None:
            return existing
        router = MapsRoutingService(state_db_path=_infer_state_root(app) / "maps_state.sqlite3")
        app.services["maps_router"] = router
        return router


def register(app):
    """Register `/api/features/maps/*` routes on a UI26 `App` instance."""
    ApiError = _import_server_primitives()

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

    @app.route("GET", "/api/features/maps/status")
    def maps_status(request):
        _authenticate(request)
        return resolve_maps_router(app).status()

    @app.route("POST", "/api/features/maps/query")
    def maps_query(request):
        principal, profile = _authenticate(request)
        body = request.json
        if not isinstance(body, Mapping):
            raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
        unknown = set(body) - _ALLOWED_QUERY_FIELDS
        if unknown:
            raise ApiError(400, "INVALID_MAP_QUERY", f"Unsupported map query fields: {sorted(unknown)}")

        request_key = body.get("request_key")
        if not isinstance(request_key, str) or not request_key.strip():
            raise ApiError(400, "INVALID_MAP_QUERY", "request_key is required")

        query_type = body.get("query_type", "search_poi")
        if not isinstance(query_type, str) or query_type.strip() not in SUPPORTED_QUERY_TYPES:
            raise ApiError(400, "INVALID_MAP_QUERY", "Unsupported query_type")

        session_id = body.get("session_id", "default")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ApiError(400, "INVALID_MAP_QUERY", "session_id must be a non-empty string")

        message_id = body.get("message_id")
        if message_id is not None and (not isinstance(message_id, str) or not message_id.strip()):
            raise ApiError(400, "INVALID_MAP_QUERY", "message_id must be a non-empty string or null")

        destination = body.get("destination", "")
        if destination is not None and not isinstance(destination, str):
            raise ApiError(400, "INVALID_MAP_QUERY", "destination must be a string")
        destination = (destination or "").strip()

        origin = body.get("origin")
        if origin is not None and not isinstance(origin, str):
            raise ApiError(400, "INVALID_MAP_QUERY", "origin must be a string or null")

        lat = body.get("lat")
        lng = body.get("lng")
        if (lat is None) != (lng is None):
            raise ApiError(400, "INVALID_MAP_QUERY", "lat and lng must both be provided together")
        if lat is not None and (not _is_finite_coord(lat) or not _is_finite_coord(lng)):
            raise ApiError(400, "INVALID_MAP_QUERY", "lat and lng must be finite numbers")
        if not destination and lat is None:
            raise ApiError(400, "INVALID_MAP_QUERY", "destination or coordinates required")

        router = resolve_maps_router(app)
        try:
            return router.query(
                principal=principal,
                profile=profile,
                session_id=session_id.strip(),
                message_id=message_id.strip() if isinstance(message_id, str) else None,
                request_key=request_key.strip(),
                query_type=query_type.strip(),
                destination=destination,
                origin=origin.strip() if isinstance(origin, str) and origin.strip() else None,
                lat=float(lat) if lat is not None else None,
                lng=float(lng) if lng is not None else None,
                client_platform=body.get("client_platform", "web"),
                preferred_provider=body.get("preferred_provider", "auto"),
                travel_mode=body.get("travel_mode", "driving"),
                apple_service=app.services.get("apple_services"),
            )
        except ValueError as exc:
            msg = str(exc)
            if msg == "request_key_conflict":
                raise ApiError(409, "REQUEST_KEY_CONFLICT", "request_key conflict") from None
            raise ApiError(400, "INVALID_MAP_QUERY", msg) from None

    @app.route("GET", "/api/features/maps/results/<result_id>")
    def maps_result_get(request):
        principal, profile = _authenticate(request)
        result_id = str((request.params or {}).get("result_id") or "").strip()
        if not result_id:
            raise ApiError(400, "INVALID_MAP_RESULT_ID", "result_id is required")
        result = resolve_maps_router(app).get_result(principal, profile, result_id)
        if result is None:
            raise ApiError(404, "MAP_RESULT_NOT_FOUND", "Map result not found")
        return result
