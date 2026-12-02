"""VNext18 Apple Ecosystem Services: Capability Matrix, MapKit JS ES256, Apple Maps, WeatherKit, Consent & ActivityKit."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import jwt

from .maps_routing import APPLE_MAPS, MapsRoutingService, _build_deep_link

try:
    from . import apple_asc_config
except ImportError:  # Older install payloads omit the ASC helper.
    apple_asc_config = None


WAIT_APPLE_DEVELOPER_PROGRAM = "WAIT_APPLE_DEVELOPER_PROGRAM"
USER_CONSENT_REQUIRED = "USER_CONSENT_REQUIRED"
NATIVE_READY = "NATIVE_READY"
CONFIGURED_READY = "READY"
DEFERRED_OPTIONAL = "DEFERRED_OPTIONAL"

DEFAULT_APPLE_MAPS_SERVER_BASE_URL = "https://maps-api.apple.com"
DEFAULT_WEATHERKIT_BASE_URL = "https://weatherkit.apple.com"

SUPPORTED_USE_CASES = frozenset({"delivery", "ride", "chat", "tasks", "general"})
CONSENT_GATED_CAPABILITIES = frozenset({"eventkit_calendar", "contacts", "core_location"})
LIVE_ACTIVITY_TYPES = frozenset({"delivery", "ride", "task"})
WEATHERKIT_DEFAULT_DATA_SETS = ("currentWeather", "forecastHourly", "forecastDaily")
WEATHERKIT_SUPPORTED_DATA_SETS = frozenset({
    "currentWeather",
    "forecastHourly",
    "forecastDaily",
    "forecastNextHour",
    "weatherAlerts",
})


@dataclass(frozen=True)
class CapabilitySpec:
    """Metadata descriptor for a global Apple Ecosystem capability row."""

    capability_id: str
    framework: str
    category: str  # "locally_wireable" | "credential_gated" | "deferred_optional"
    platform: str
    purpose: str
    user_consent_required: bool = False
    credential_gated: bool = False
    required_credentials: tuple[str, ...] = ()
    deferred: bool = False
    replaces_core_memory_models: bool = False
    gates_launch: bool = False


APPLE_ECOSYSTEM_CAPABILITIES: tuple[CapabilitySpec, ...] = (
    # Locally wireable / native-ready capabilities
    CapabilitySpec(
        capability_id="mapkit_native",
        framework="MapKit",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Native Apple Maps rendering, place lookup, and directions",
    ),
    CapabilitySpec(
        capability_id="quick_look",
        framework="Quick Look",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Native local document, image, and archive preview",
    ),
    CapabilitySpec(
        capability_id="vision_ocr",
        framework="Vision",
        category="locally_wireable",
        platform="ios_macos",
        purpose="On-device OCR text recognition for receipts, documents, and screenshots",
    ),
    CapabilitySpec(
        capability_id="core_location",
        framework="Core Location",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Device location lookup gated by OS location authorization",
        user_consent_required=True,
    ),
    CapabilitySpec(
        capability_id="eventkit_calendar",
        framework="EventKit",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Calendar events and reminders access strictly gated by explicit user consent",
        user_consent_required=True,
    ),
    CapabilitySpec(
        capability_id="contacts",
        framework="Contacts",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Address book lookup strictly gated by explicit user consent",
        user_consent_required=True,
    ),
    CapabilitySpec(
        capability_id="local_authentication",
        framework="LocalAuthentication",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Face ID / Touch ID / device passcode gate for MGRS sensitive approvals",
    ),
    CapabilitySpec(
        capability_id="keychain_vault",
        framework="Keychain",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Hardware-backed Keychain storage bridged to Mimi Vault",
    ),
    CapabilitySpec(
        capability_id="activity_kit",
        framework="ActivityKit",
        category="locally_wireable",
        platform="ios",
        purpose="Live Activities payload & local updates for delivery, ride, and task progress",
    ),
    CapabilitySpec(
        capability_id="app_intents",
        framework="App Intents",
        category="locally_wireable",
        platform="ios_macos",
        purpose="Shortcuts, Spotlight, and Siri system entry actions",
    ),
    # Credential-gated / external-dependency capabilities (fail closed until Apple Developer Program credentials)
    CapabilitySpec(
        capability_id="mapkit_js",
        framework="MapKit JS",
        category="credential_gated",
        platform="web",
        purpose="ES256 JWT token generator & web map embed contract",
        credential_gated=True,
        required_credentials=("APPLE_TEAM_ID", "APPLE_MAPKIT_KEY_ID", "APPLE_MAPKIT_PRIVATE_KEY"),
    ),
    CapabilitySpec(
        capability_id="apple_maps_server_api",
        framework="Apple Maps Server API",
        category="credential_gated",
        platform="server",
        purpose="Server-side place search and route planning across delivery, ride, chat, and tasks",
        credential_gated=True,
        required_credentials=("APPLE_TEAM_ID", "APPLE_MAPS_KEY_ID", "APPLE_MAPS_PRIVATE_KEY"),
    ),
    CapabilitySpec(
        capability_id="weatherkit",
        framework="WeatherKit",
        category="credential_gated",
        platform="server_ios_macos",
        purpose="Current, hourly, and daily weather forecasts across delivery, ride, chat, and tasks",
        credential_gated=True,
        required_credentials=(
            "APPLE_TEAM_ID",
            "APPLE_WEATHERKIT_KEY_ID",
            "APPLE_WEATHERKIT_SERVICE_ID",
            "APPLE_WEATHERKIT_PRIVATE_KEY",
        ),
    ),
    CapabilitySpec(
        capability_id="apns",
        framework="APNs",
        category="credential_gated",
        platform="server_ios_macos",
        purpose="Remote push notifications and remote Live Activity push updates",
        credential_gated=True,
        required_credentials=(
            "APPLE_TEAM_ID",
            "APPLE_APNS_KEY_ID",
            "APPLE_APNS_PRIVATE_KEY",
            "APPLE_BUNDLE_ID",
        ),
    ),
    CapabilitySpec(
        capability_id="xcode_cloud",
        framework="Xcode Cloud",
        category="credential_gated",
        platform="ci_cd",
        purpose="Managed Apple CI/CD build and signing pipeline",
        credential_gated=True,
        required_credentials=(
            "APPLE_TEAM_ID",
            "APPLE_APP_STORE_CONNECT_KEY_ID",
            "APPLE_APP_STORE_CONNECT_ISSUER_ID",
            "APPLE_APP_STORE_CONNECT_PRIVATE_KEY",
        ),
    ),
    CapabilitySpec(
        capability_id="developer_id",
        framework="Developer ID",
        category="credential_gated",
        platform="macos",
        purpose="macOS Developer ID signing and notarization",
        credential_gated=True,
        required_credentials=(
            "APPLE_TEAM_ID",
            "APPLE_DEVELOPER_ID_CERT",
            "APPLE_NOTARY_KEY_ID",
        ),
    ),
    CapabilitySpec(
        capability_id="testflight",
        framework="TestFlight",
        category="credential_gated",
        platform="ios_macos",
        purpose="External/internal beta distribution and TestFlight invites",
        credential_gated=True,
        required_credentials=(
            "APPLE_TEAM_ID",
            "APPLE_APP_STORE_CONNECT_KEY_ID",
            "APPLE_APP_STORE_CONNECT_ISSUER_ID",
            "APPLE_APP_STORE_CONNECT_PRIVATE_KEY",
        ),
    ),
    # Explicitly deferred optional capabilities (never replacing Core/Memory/Models, never gating launch)
    CapabilitySpec(
        capability_id="cloudkit",
        framework="CloudKit",
        category="deferred_optional",
        platform="ios_macos",
        purpose="Optional Apple cloud sync (deferred; does not replace Mimi Core/Memory/Models)",
        deferred=True,
        replaces_core_memory_models=False,
        gates_launch=False,
    ),
    CapabilitySpec(
        capability_id="foundation_models",
        framework="Foundation Models",
        category="deferred_optional",
        platform="ios_macos",
        purpose="Optional Apple Intelligence on-device adapter (deferred; does not replace Mimi Core/Memory/Models)",
        deferred=True,
        replaces_core_memory_models=False,
        gates_launch=False,
    ),
    CapabilitySpec(
        capability_id="homekit",
        framework="HomeKit",
        category="deferred_optional",
        platform="ios_macos",
        purpose="Optional smart-home accessory integration (deferred; does not gate launch)",
        deferred=True,
        replaces_core_memory_models=False,
        gates_launch=False,
    ),
)

_CAPABILITY_BY_ID: dict[str, CapabilitySpec] = {
    spec.capability_id: spec for spec in APPLE_ECOSYSTEM_CAPABILITIES
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _is_finite_coord(lat: Any, lng: Any) -> bool:
    return (
        isinstance(lat, (int, float))
        and not isinstance(lat, bool)
        and isinstance(lng, (int, float))
        and not isinstance(lng, bool)
        and math.isfinite(lat)
        and math.isfinite(lng)
        and -90.0 <= float(lat) <= 90.0
        and -180.0 <= float(lng) <= 180.0
    )


def _validate_use_case(use_case: str | None) -> str:
    clean = str(use_case or "general").strip().lower() or "general"
    if clean not in SUPPORTED_USE_CASES:
        raise ValueError(f"unsupported_use_case:{clean}")
    return clean


def _scrub_secret(text: str, *secrets_to_hide: str) -> str:
    cleaned = str(text or "")
    for secret in secrets_to_hide:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def _default_http_client(
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 10.0,
) -> tuple[int, bytes]:
    req = urllib.request.Request(
        url,
        data=body,
        headers=dict(headers or {}),
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def _normalize_base_url(raw: str | None, default: str) -> str:
    value = str(raw or "").strip() or default
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("invalid_base_url")
    return value.rstrip("/")


def _build_apple_maps_link(
    *,
    query: str = "",
    origin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> str:
    clean_query = str(query or "").strip()
    clean_origin = str(origin or "").strip()
    params: dict[str, str] = {}
    if clean_origin and clean_query:
        params["saddr"] = clean_origin
        params["daddr"] = clean_query
    elif _is_finite_coord(lat, lng) and not clean_query:
        params["ll"] = f"{float(lat)},{float(lng)}"
    elif clean_query:
        params["q"] = clean_query
        if _is_finite_coord(lat, lng):
            params["sll"] = f"{float(lat)},{float(lng)}"
    return f"https://maps.apple.com/?{urllib.parse.urlencode(params)}" if params else "https://maps.apple.com/"


def classify_apple_maps_destination(
    destination: str = "",
    *,
    region_hint: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> dict[str, str]:
    """Return the regional authority for an Apple Maps preview."""
    return MapsRoutingService.classify_destination(
        destination, lat=lat, lng=lng, region_hint=str(region_hint or "").strip().lower(),
    )


def build_apple_maps_chat_card(
    *,
    query: str,
    region_hint: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    country_code: str | None = None,
    name: str | None = None,
    address: str | None = None,
    result_id: str | None = None,
    use_case: str = "chat",
) -> dict[str, Any]:
    """Build a canonical `map_route` chat card payload for native Apple Maps rendering."""
    clean_query = str(query or "").strip()
    if not clean_query:
        raise ValueError("query_required")
    clean_use_case = _validate_use_case(use_case)
    if (lat is None) != (lng is None):
        raise ValueError("lat_and_lng_must_be_paired")
    if lat is not None and not _is_finite_coord(lat, lng):
        raise ValueError("invalid_coordinates")

    classified = classify_apple_maps_destination(
        clean_query,
        region_hint=region_hint,
        lat=float(lat) if lat is not None else None,
        lng=float(lng) if lng is not None else None,
    )
    map_url = _build_apple_maps_link(
        query=clean_query,
        lat=float(lat) if lat is not None else None,
        lng=float(lng) if lng is not None else None,
    )
    digest = hashlib.sha256(clean_query.encode("utf-8")).hexdigest()[:10]
    clean_result_id = str(result_id or "").strip() or f"apple-map-{digest}"
    card: dict[str, Any] = {
        "ok": True,
        "template": "map_route",
        "result_id": clean_result_id,
        "routed_provider": APPLE_MAPS,
        "provider": APPLE_MAPS,
        "native_preview_provider": APPLE_MAPS,
        "regional_map_provider": classified["provider"],
        "regional_map_url": _build_deep_link(classified["provider"], "search_poi", clean_query, lat=lat, lng=lng),
        "routing_reason": f"apple_maps_{classified['reason']}",
        "destination_region": classified["region"],
        "auth_state": "READY_DIRECT_URL",
        "status": "READY",
        "render_mode": "native_mapkit",
        "use_case": clean_use_case,
        "destination": clean_query,
        "query": clean_query,
        "map_url": map_url,
        "deep_link": map_url,
        "items": [],
        "route": None,
    }
    if isinstance(country_code, str) and country_code.strip():
        card["country_code"] = country_code.strip()
    if isinstance(name, str) and name.strip():
        card["name"] = name.strip()
    if isinstance(address, str) and address.strip():
        card["address"] = address.strip()
    if lat is not None and lng is not None:
        card["lat"] = float(lat)
        card["lng"] = float(lng)
    return card


def _read_key_material(inline_value: str | None, path_value: str | None) -> str:
    if isinstance(inline_value, str) and inline_value.strip():
        return inline_value.strip().replace("\\n", "\n")
    if isinstance(path_value, str) and path_value.strip():
        path = Path(path_value.strip()).expanduser()
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8").strip()
                if content:
                    return content
            except OSError:
                return ""
    return ""


def _sign_apple_es256_jwt(
    *,
    team_id: str,
    key_id: str,
    private_key_pem: str,
    ttl_seconds: int = 1800,
    subject: str | None = None,
    origin: str | None = None,
    extra_claims: dict[str, Any] | None = None,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Sign an ES256 Apple Developer JWT using a configured EC P-256 private key."""
    issued_at = int(now_ts if now_ts is not None else time.time())
    ttl = max(60, min(86400, int(ttl_seconds)))
    expires_at = issued_at + ttl

    try:
        loaded_key = serialization.load_pem_private_key(
            private_key_pem.encode("utf-8"),
            password=None,
        )
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid_apple_private_key") from exc

    if not isinstance(loaded_key, ec.EllipticCurvePrivateKey):
        raise ValueError("apple_private_key_must_be_ec")

    claims: dict[str, Any] = {
        "iss": team_id,
        "iat": issued_at,
        "exp": expires_at,
    }
    if subject:
        claims["sub"] = subject
    if origin:
        claims["origin"] = origin
    if extra_claims:
        claims.update(extra_claims)

    headers = {
        "alg": "ES256",
        "typ": "JWT",
        "kid": key_id,
    }
    token = jwt.encode(claims, loaded_key, algorithm="ES256", headers=headers)
    if isinstance(token, bytes):
        token = token.decode("utf-8")
    return {
        "token": token,
        "algorithm": "ES256",
        "team_id": team_id,
        "key_id": key_id,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "ttl_seconds": ttl,
        "origin": origin,
    }


def normalize_apple_maps_place(
    raw: dict[str, Any],
    *,
    use_case: str = "general",
) -> dict[str, Any]:
    """Normalize a single Apple Maps Server API place/result item."""
    clean_use_case = _validate_use_case(use_case)
    coord = raw.get("coordinate") if isinstance(raw.get("coordinate"), dict) else {}
    lat = coord.get("latitude", raw.get("lat", raw.get("latitude")))
    lng = coord.get("longitude", raw.get("lng", raw.get("longitude")))
    addr_lines = raw.get("formattedAddressLines")
    if isinstance(addr_lines, list) and addr_lines:
        address = ", ".join(str(x).strip() for x in addr_lines if str(x).strip())
    else:
        address = str(raw.get("formattedAddress") or raw.get("address") or "").strip()

    name = str(raw.get("name") or raw.get("displayName") or address or "").strip()
    place_id = str(raw.get("id") or raw.get("muid") or "").strip()
    category = str(raw.get("poiCategory") or raw.get("category") or "").strip()
    country_code = str(raw.get("countryCode") or "").strip()
    map_url = str(
        raw.get("mapsUrl")
        or raw.get("url")
        or _build_apple_maps_link(
            query=name or address,
            lat=float(lat) if _is_finite_coord(lat, lng) else None,
            lng=float(lng) if _is_finite_coord(lat, lng) else None,
        )
    ).strip()

    return {
        "id": place_id,
        "name": name,
        "address": address,
        "lat": float(lat) if _is_finite_coord(lat, lng) else None,
        "lng": float(lng) if _is_finite_coord(lat, lng) else None,
        "category": category,
        "country_code": country_code,
        "provider": APPLE_MAPS,
        "use_case": clean_use_case,
        "map_url": map_url,
    }


def normalize_apple_maps_places(
    payload: dict[str, Any],
    *,
    use_case: str = "general",
) -> list[dict[str, Any]]:
    """Normalize an Apple Maps Server API `/v1/search` payload into canonical items."""
    clean_use_case = _validate_use_case(use_case)
    raw_items = payload.get("results")
    if not isinstance(raw_items, list):
        raw_items = payload.get("places") if isinstance(payload.get("places"), list) else []
    return [
        normalize_apple_maps_place(row, use_case=clean_use_case)
        for row in raw_items
        if isinstance(row, dict)
    ]


def normalize_apple_maps_route(
    payload: dict[str, Any],
    *,
    origin: str = "",
    destination: str = "",
    transport_type: str = "Automobile",
    use_case: str = "general",
) -> dict[str, Any] | None:
    """Normalize an Apple Maps Server API `/v1/directions` payload into a canonical route."""
    clean_use_case = _validate_use_case(use_case)
    routes = payload.get("routes")
    if not isinstance(routes, list) or not routes:
        return None
    r0 = routes[0] if isinstance(routes[0], dict) else {}
    top_steps = payload.get("steps") if isinstance(payload.get("steps"), list) else []

    resolved_steps: list[dict[str, Any]] = []
    if isinstance(r0.get("stepIndexes"), list) and top_steps:
        for idx in r0["stepIndexes"]:
            if isinstance(idx, int) and 0 <= idx < len(top_steps) and isinstance(top_steps[idx], dict):
                resolved_steps.append(top_steps[idx])
    elif isinstance(r0.get("steps"), list):
        resolved_steps = [st for st in r0["steps"] if isinstance(st, dict)]

    normalized_steps = [
        {
            "instruction": str(st.get("instructions") or st.get("instruction") or "").strip(),
            "distance_m": st.get("distanceMeters", st.get("distance_m")),
            "duration_s": st.get("durationSeconds", st.get("duration_s")),
            "transport_type": str(st.get("transportType") or r0.get("transportType") or transport_type),
        }
        for st in resolved_steps
    ]

    resolved_transport = str(r0.get("transportType") or transport_type or "Automobile")
    return {
        "provider": APPLE_MAPS,
        "use_case": clean_use_case,
        "origin": str(origin or "").strip(),
        "destination": str(destination or "").strip(),
        "transport_type": resolved_transport,
        "distance_m": r0.get("distanceMeters", r0.get("distance_m")),
        "duration_s": r0.get("durationSeconds", r0.get("duration_s")),
        "summary": str(r0.get("name") or r0.get("summary") or resolved_transport),
        "steps": normalized_steps,
        "map_url": _build_apple_maps_link(query=destination, origin=origin),
    }


def normalize_weatherkit_response(
    payload: dict[str, Any],
    *,
    lat: float,
    lng: float,
    use_case: str = "general",
) -> dict[str, Any]:
    """Normalize a WeatherKit REST API response across current, hourly, and daily datasets."""
    clean_use_case = _validate_use_case(use_case)
    current_raw = payload.get("currentWeather") if isinstance(payload.get("currentWeather"), dict) else None
    current: dict[str, Any] | None = None
    if current_raw is not None:
        current = {
            "as_of": current_raw.get("asOf"),
            "condition_code": current_raw.get("conditionCode"),
            "temperature_c": current_raw.get("temperature"),
            "apparent_temperature_c": current_raw.get("temperatureApparent"),
            "humidity": current_raw.get("humidity"),
            "wind_speed_kmh": current_raw.get("windSpeed"),
            "wind_direction_deg": current_raw.get("windDirection"),
            "precipitation_intensity": current_raw.get("precipitationIntensity"),
            "uv_index": current_raw.get("uvIndex"),
            "cloud_cover": current_raw.get("cloudCover"),
            "visibility_m": current_raw.get("visibility"),
            "daylight": current_raw.get("daylight"),
        }

    hourly_raw = (
        (payload.get("forecastHourly") or {}).get("hours")
        if isinstance(payload.get("forecastHourly"), dict)
        else []
    )
    hourly = [
        {
            "forecast_start": row.get("forecastStart"),
            "condition_code": row.get("conditionCode"),
            "temperature_c": row.get("temperature"),
            "apparent_temperature_c": row.get("temperatureApparent"),
            "precipitation_chance": row.get("precipitationChance"),
            "precipitation_amount_mm": row.get("precipitationAmount"),
            "wind_speed_kmh": row.get("windSpeed"),
            "humidity": row.get("humidity"),
            "uv_index": row.get("uvIndex"),
        }
        for row in (hourly_raw or [])
        if isinstance(row, dict)
    ]

    daily_raw = (
        (payload.get("forecastDaily") or {}).get("days")
        if isinstance(payload.get("forecastDaily"), dict)
        else []
    )
    daily = [
        {
            "forecast_start": row.get("forecastStart"),
            "condition_code": row.get("conditionCode"),
            "temperature_max_c": row.get("temperatureMax"),
            "temperature_min_c": row.get("temperatureMin"),
            "precipitation_chance": row.get("precipitationChance"),
            "precipitation_amount_mm": row.get("precipitationAmount"),
            "sunrise": row.get("sunrise"),
            "sunset": row.get("sunset"),
            "uv_index_max": row.get("uvIndexMax"),
        }
        for row in (daily_raw or [])
        if isinstance(row, dict)
    ]

    return {
        "provider": "weatherkit",
        "use_case": clean_use_case,
        "lat": float(lat),
        "lng": float(lng),
        "current": current,
        "hourly": hourly,
        "daily": daily,
    }


def build_live_activity_payload(
    *,
    activity_id: str,
    activity_type: str,
    title: str,
    status: str,
    progress: float | None = None,
    eta_seconds: int | None = None,
    subtitle: str | None = None,
    deep_link: str | None = None,
    attributes: dict[str, Any] | None = None,
    stale_after_seconds: int | None = None,
    relevance_score: float | None = None,
    apns_configured: bool = False,
) -> dict[str, Any]:
    """Build a structured ActivityKit Live Activity payload for delivery, ride, or task progress."""
    clean_id = str(activity_id or "").strip()
    if not clean_id:
        raise ValueError("activity_id_required")
    clean_type = str(activity_type or "").strip().lower()
    if clean_type not in LIVE_ACTIVITY_TYPES:
        raise ValueError(f"unsupported_activity_type:{clean_type}")
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("title_required")
    clean_status = str(status or "").strip()
    if not clean_status:
        raise ValueError("status_required")

    norm_progress: float | None = None
    if progress is not None:
        if isinstance(progress, bool) or not isinstance(progress, (int, float)) or not math.isfinite(progress):
            raise ValueError("invalid_progress")
        if not (0.0 <= float(progress) <= 1.0):
            raise ValueError("progress_out_of_range")
        norm_progress = round(float(progress), 4)

    norm_eta: int | None = None
    if eta_seconds is not None:
        if isinstance(eta_seconds, bool) or not isinstance(eta_seconds, int) or eta_seconds < 0:
            raise ValueError("invalid_eta_seconds")
        norm_eta = eta_seconds

    norm_relevance: float | None = None
    if relevance_score is not None:
        if (
            isinstance(relevance_score, bool)
            or not isinstance(relevance_score, (int, float))
            or not math.isfinite(relevance_score)
        ):
            raise ValueError("invalid_relevance_score")
        norm_relevance = round(max(0.0, min(100.0, float(relevance_score))), 2)

    now_epoch = int(time.time())
    stale_date_epoch = (
        now_epoch + max(60, int(stale_after_seconds))
        if stale_after_seconds is not None
        else None
    )

    clean_attributes = dict(attributes or {})
    content_state: dict[str, Any] = {
        "title": clean_title,
        "status": clean_status,
        "subtitle": str(subtitle or "").strip() or None,
        "progress": norm_progress,
        "eta_seconds": norm_eta,
        "updated_at": _utc_now_iso(),
    }

    aps_payload: dict[str, Any] = {
        "timestamp": now_epoch,
        "event": "update",
        "content-state": content_state,
    }
    if stale_date_epoch is not None:
        aps_payload["stale-date"] = stale_date_epoch
    if norm_relevance is not None:
        aps_payload["relevance-score"] = norm_relevance

    return {
        "ok": True,
        "capability": "activity_kit",
        "status": NATIVE_READY,
        "activity_id": clean_id,
        "activity_type": clean_type,
        "attributes_type": "MimiProgressActivityAttributes",
        "attributes": {
            "activity_id": clean_id,
            "activity_type": clean_type,
            "deep_link": str(deep_link).strip() if isinstance(deep_link, str) and deep_link.strip() else None,
            **clean_attributes,
        },
        "content_state": content_state,
        "aps": aps_payload,
        "local_update_ready": True,
        "apns_push_status": CONFIGURED_READY if apns_configured else WAIT_APPLE_DEVELOPER_PROGRAM,
    }


class AppleEcosystemService:
    """Global Apple Ecosystem registry, token signer, API normalizer, consent store, and ActivityKit builder."""

    def __init__(
        self,
        *,
        state_db_path: str | Path | None = None,
        credentials: dict[str, str] | None = None,
        credential_provider: Callable[[str], str | None] | None = None,
        maps_base_url: str | None = None,
        weatherkit_base_url: str | None = None,
        http_client: Any = None,
        timeout: float = 10.0,
    ) -> None:
        if state_db_path is None:
            base = os.environ.get("MIMI_V18_STATE_ROOT")
            root = Path(base) if base else Path(tempfile.gettempdir()) / "mimi-v18-apple-services"
            self.state_db_path: str | Path = root / "apple_services.sqlite3"
        elif str(state_db_path) == ":memory:":
            self.state_db_path = ":memory:"
        else:
            self.state_db_path = Path(state_db_path)

        self._explicit_credentials = dict(credentials or {})
        self._credential_provider = credential_provider
        self._maps_base_url = _normalize_base_url(
            maps_base_url or os.environ.get("APPLE_MAPS_SERVER_API_BASE_URL"),
            DEFAULT_APPLE_MAPS_SERVER_BASE_URL,
        )
        self._weatherkit_base_url = _normalize_base_url(
            weatherkit_base_url or os.environ.get("APPLE_WEATHERKIT_BASE_URL"),
            DEFAULT_WEATHERKIT_BASE_URL,
        )
        self._http_client = http_client or _default_http_client
        self._timeout = float(timeout)
        self._lock = threading.RLock()
        self._mem_conn: sqlite3.Connection | None = None
        if self.state_db_path != ":memory:":
            Path(self.state_db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self.state_db_path == ":memory:":
            if self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._mem_conn.row_factory = sqlite3.Row
            return self._mem_conn
        conn = sqlite3.connect(str(self.state_db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_schema(self) -> None:
        ddl = """
        CREATE TABLE IF NOT EXISTS apple_service_consents (
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            capability TEXT NOT NULL,
            granted INTEGER NOT NULL,
            scope TEXT,
            reason TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (principal, profile, capability)
        );
        """
        with self._lock:
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    conn.executescript(ddl)
            else:
                with closing(self._connect()) as conn, conn:
                    conn.executescript(ddl)

    def _get_cred(self, name: str) -> str:
        if name in self._explicit_credentials:
            val = self._explicit_credentials[name]
            return val.strip() if isinstance(val, str) else ""
        if callable(self._credential_provider):
            val = self._credential_provider(name)
            if isinstance(val, str) and val.strip():
                return val.strip()
        val = os.environ.get(name, "")
        return val.strip() if isinstance(val, str) else ""

    def _resolve_private_key(self, key_name: str, path_name: str) -> str:
        return _read_key_material(self._get_cred(key_name), self._get_cred(path_name))

    def _asc_credentials_ready(self) -> bool:
        if apple_asc_config is None:
            return False
        env = dict(os.environ)
        if self._explicit_credentials or self._credential_provider is not None:
            env.update((name, self._get_cred(name)) for name in apple_asc_config._AUTH_OVERRIDES)
        try:
            apple_asc_config.resolve_asc_credentials(env)
        except apple_asc_config.AscConfigurationError:
            return False
        return True

    def _credential_status_for(self, spec: CapabilitySpec) -> tuple[bool, list[str]]:
        missing: list[str] = []
        for req in spec.required_credentials:
            if req.endswith("_PRIVATE_KEY"):
                val = self._resolve_private_key(req, f"{req}_PATH")
            else:
                val = self._get_cred(req)
            if not val:
                missing.append(req)
        return (len(missing) == 0), missing

    def map_provider_policy(self) -> dict[str, Any]:
        """Expose the router's map provider policy alongside Apple capabilities."""
        return MapsRoutingService.map_provider_policy(bool(MapsRoutingService.licensed_amap_key(self._get_cred)))

    def get_capability_matrix(
        self,
        *,
        principal: str | None = None,
        profile: str | None = None,
    ) -> dict[str, Any]:
        """Return the complete global Apple Ecosystem capability matrix (Section 3)."""
        consent_map: dict[str, dict[str, Any]] = {}
        if principal and profile:
            consent_map = self.list_consents(principal, profile)

        asc_ready = self._asc_credentials_ready()
        team_ready = bool(self._get_cred("APPLE_TEAM_ID"))
        capabilities: dict[str, dict[str, Any]] = {}
        summary = {
            "locally_wireable": 0,
            "credential_gated_wait": 0,
            "credential_gated_ready": 0,
            "deferred_optional": 0,
        }

        for spec in APPLE_ECOSYSTEM_CAPABILITIES:
            entry: dict[str, Any] = {
                "capability_id": spec.capability_id,
                "framework": spec.framework,
                "category": spec.category,
                "platform": spec.platform,
                "purpose": spec.purpose,
                "user_consent_required": spec.user_consent_required,
                "credential_gated": spec.credential_gated,
                "deferred": spec.deferred,
                "replaces_core_memory_models": spec.replaces_core_memory_models,
                "gates_launch": spec.gates_launch,
            }
            if spec.category == "locally_wireable":
                summary["locally_wireable"] += 1
                entry["availability"] = NATIVE_READY
                if spec.user_consent_required:
                    c_info = consent_map.get(spec.capability_id)
                    granted = bool(c_info and c_info.get("granted"))
                    entry["consent_granted"] = granted
                    entry["status"] = NATIVE_READY if granted else USER_CONSENT_REQUIRED
                else:
                    entry["status"] = NATIVE_READY
            elif spec.category == "credential_gated":
                if spec.capability_id in ("xcode_cloud", "testflight"):
                    # Keep existing diagnostic names. ASC fields are one credential set.
                    missing = [] if team_ready else ["APPLE_TEAM_ID"]
                    if not asc_ready:
                        missing.extend(name for name in spec.required_credentials if name != "APPLE_TEAM_ID")
                    ok = not missing
                else:
                    ok, missing = self._credential_status_for(spec)
                entry["required_credentials"] = list(spec.required_credentials)
                entry["missing_credentials"] = missing
                entry["status"] = CONFIGURED_READY if ok else WAIT_APPLE_DEVELOPER_PROGRAM
                if ok:
                    summary["credential_gated_ready"] += 1
                else:
                    summary["credential_gated_wait"] += 1
            else:
                summary["deferred_optional"] += 1
                entry["status"] = DEFERRED_OPTIONAL

            capabilities[spec.capability_id] = entry

        return {
            "map_selection": self.map_provider_policy(),
            "endpoints": {
                "apple_maps_server_api_base_url": self._maps_base_url,
                "weatherkit_base_url": self._weatherkit_base_url,
            },
            "summary": summary,
            "capabilities": capabilities,
        }

    def generate_mapkit_token(
        self,
        *,
        origin: str | None = None,
        ttl_seconds: int = 1800,
        now_ts: int | None = None,
    ) -> dict[str, Any]:
        """Generate a real ES256 MapKit JS token, failing closed when Apple credentials are missing."""
        team_id = self._get_cred("APPLE_TEAM_ID")
        key_id = self._get_cred("APPLE_MAPKIT_KEY_ID")
        private_key = self._resolve_private_key(
            "APPLE_MAPKIT_PRIVATE_KEY",
            "APPLE_MAPKIT_PRIVATE_KEY_PATH",
        )

        missing: list[str] = []
        if not team_id:
            missing.append("APPLE_TEAM_ID")
        if not key_id:
            missing.append("APPLE_MAPKIT_KEY_ID")
        if not private_key:
            missing.append("APPLE_MAPKIT_PRIVATE_KEY")

        if missing:
            return {
                "ok": False,
                "status": WAIT_APPLE_DEVELOPER_PROGRAM,
                "capability": "mapkit_js",
                "missing_credentials": missing,
            }

        clean_origin = (
            str(origin).strip()
            if isinstance(origin, str) and origin.strip()
            else (self._get_cred("APPLE_MAPKIT_ORIGIN") or None)
        )
        try:
            signed = _sign_apple_es256_jwt(
                team_id=team_id,
                key_id=key_id,
                private_key_pem=private_key,
                ttl_seconds=ttl_seconds,
                origin=clean_origin,
                now_ts=now_ts,
            )
        except ValueError as exc:
            return {
                "ok": False,
                "status": "INVALID_APPLE_CREDENTIAL",
                "capability": "mapkit_js",
                "error_code": str(exc).upper(),
            }

        return {
            "ok": True,
            "status": CONFIGURED_READY,
            "capability": "mapkit_js",
            **signed,
        }

    def _invoke_json_http(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, Any]]:
        client = self._http_client
        if callable(client):
            raw = client(method, url, headers=headers or {}, body=body, timeout=self._timeout)
        elif hasattr(client, "request"):
            raw = client.request(method, url, headers=headers or {}, body=body, timeout=self._timeout)
        else:
            raise RuntimeError("invalid_http_client")

        if isinstance(raw, tuple) and len(raw) == 2:
            status_code, payload = int(raw[0]), raw[1]
        elif isinstance(raw, dict):
            status_code, payload = 200, raw
        else:
            raise RuntimeError("invalid_http_response")

        if isinstance(payload, (bytes, bytearray)):
            text = bytes(payload).decode("utf-8", errors="replace")
            parsed = json.loads(text) if text.strip() else {}
        elif isinstance(payload, str):
            parsed = json.loads(payload) if payload.strip() else {}
        elif isinstance(payload, dict):
            parsed = payload
        else:
            raise RuntimeError("invalid_http_payload")

        if not isinstance(parsed, dict):
            raise RuntimeError("invalid_json_object")
        return status_code, parsed

    def _resolve_maps_server_bearer(self) -> tuple[str | None, dict[str, Any] | None]:
        """Resolve an Apple Maps Server API bearer token or fail closed with WAIT_APPLE_DEVELOPER_PROGRAM."""
        team_id = self._get_cred("APPLE_TEAM_ID")
        key_id = self._get_cred("APPLE_MAPS_KEY_ID")
        private_key = self._resolve_private_key(
            "APPLE_MAPS_PRIVATE_KEY",
            "APPLE_MAPS_PRIVATE_KEY_PATH",
        )
        missing: list[str] = []
        if not team_id:
            missing.append("APPLE_TEAM_ID")
        if not key_id:
            missing.append("APPLE_MAPS_KEY_ID")
        if not private_key:
            missing.append("APPLE_MAPS_PRIVATE_KEY")

        if missing:
            return None, {
                "ok": False,
                "status": WAIT_APPLE_DEVELOPER_PROGRAM,
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "missing_credentials": missing,
            }

        try:
            signed = _sign_apple_es256_jwt(
                team_id=team_id,
                key_id=key_id,
                private_key_pem=private_key,
                ttl_seconds=1800,
            )
        except ValueError as exc:
            return None, {
                "ok": False,
                "status": "INVALID_APPLE_CREDENTIAL",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "error_code": str(exc).upper(),
            }

        auth_jwt = signed["token"]
        token_url = f"{self._maps_base_url}/v1/token"
        try:
            status_code, data = self._invoke_json_http(
                "GET",
                token_url,
                headers={"Authorization": f"Bearer {auth_jwt}"},
            )
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
            safe_type = _scrub_secret(type(exc).__name__, private_key, auth_jwt)
            return None, {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "error_code": f"APPLE_MAPS_TOKEN_FAILED:{safe_type}",
            }

        if status_code >= 400 or not isinstance(data.get("accessToken"), str) or not data["accessToken"].strip():
            return None, {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "error_code": f"APPLE_MAPS_TOKEN_HTTP_{status_code}",
            }
        return data["accessToken"].strip(), None

    def search_places(
        self,
        *,
        query: str,
        lat: float | None = None,
        lng: float | None = None,
        language: str = "en-US",
        use_case: str = "general",
    ) -> dict[str, Any]:
        """Search places via Apple Maps Server API; fails closed until Apple credentials exist."""
        clean_query = str(query or "").strip()
        if not clean_query:
            raise ValueError("query_required")
        clean_use_case = _validate_use_case(use_case)
        if (lat is None) != (lng is None):
            raise ValueError("lat_and_lng_must_be_paired")
        if lat is not None and not _is_finite_coord(lat, lng):
            raise ValueError("invalid_coordinates")

        params: dict[str, str] = {"q": clean_query, "lang": str(language or "en-US").strip() or "en-US"}
        if lat is not None:
            params["searchLocation"] = f"{float(lat)},{float(lng)}"
        return self._fetch_places("search", params, query=clean_query, lat=lat, lng=lng, use_case=clean_use_case)

    def geocode_place(
        self, *, query: str, lat: float | None = None, lng: float | None = None,
    ) -> dict[str, Any]:
        """Forward-geocode an address or reverse-geocode coordinates."""
        if query:
            endpoint, params = "geocode", {"q": query}
        elif _is_finite_coord(lat, lng):
            endpoint, params = "reverseGeocode", {"loc": f"{float(lat)},{float(lng)}"}
        else:
            raise ValueError("destination_or_coordinates_required")
        return self._fetch_places(endpoint, params, query=query, lat=lat, lng=lng, use_case="general")

    def _fetch_places(
        self, endpoint: str, params: dict[str, str], *, query: str, lat: float | None,
        lng: float | None, use_case: str,
    ) -> dict[str, Any]:
        map_url = _build_apple_maps_link(
            query=query,
            lat=lat,
            lng=lng,
        )

        access_token, err = self._resolve_maps_server_bearer()
        if err is not None:
            return {
                **err,
                "use_case": use_case,
                "query": query,
                "items": [],
                "map_url": map_url,
            }

        url = f"{self._maps_base_url}/v1/{endpoint}?{urllib.parse.urlencode(params)}"
        operation = "SEARCH" if endpoint == "search" else "GEOCODE"

        try:
            status_code, data = self._invoke_json_http(
                "GET",
                url,
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
            safe_type = _scrub_secret(type(exc).__name__, access_token or "")
            return {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "use_case": use_case,
                "query": query,
                "items": [],
                "map_url": map_url,
                "error_code": f"APPLE_MAPS_{operation}_FAILED:{safe_type}",
            }

        if status_code >= 400:
            return {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "use_case": use_case,
                "query": query,
                "items": [],
                "map_url": map_url,
                "error_code": f"APPLE_MAPS_{operation}_HTTP_{status_code}",
            }

        items = normalize_apple_maps_places(data, use_case=use_case)
        return {
            "ok": True,
            "status": CONFIGURED_READY,
            "capability": "apple_maps_server_api",
            "provider": APPLE_MAPS,
            "use_case": use_case,
            "query": query,
            "items": items,
            "map_url": map_url,
        }

    def plan_route(
        self,
        *,
        origin: str,
        destination: str,
        transport_type: str = "Automobile",
        language: str = "en-US",
        use_case: str = "general",
    ) -> dict[str, Any]:
        """Plan a route via Apple Maps Server API; fails closed until Apple credentials exist."""
        clean_origin = str(origin or "").strip()
        clean_dest = str(destination or "").strip()
        if not clean_origin or not clean_dest:
            raise ValueError("origin_and_destination_required")
        clean_use_case = _validate_use_case(use_case)
        clean_transport = str(transport_type or "Automobile").strip() or "Automobile"
        map_url = _build_apple_maps_link(query=clean_dest, origin=clean_origin)

        access_token, err = self._resolve_maps_server_bearer()
        if err is not None:
            return {
                **err,
                "use_case": clean_use_case,
                "origin": clean_origin,
                "destination": clean_dest,
                "route": None,
                "map_url": map_url,
            }

        params = urllib.parse.urlencode({
            "origin": clean_origin,
            "destination": clean_dest,
            "transportType": clean_transport,
            "lang": str(language or "en-US").strip() or "en-US",
        })
        url = f"{self._maps_base_url}/v1/directions?{params}"

        try:
            status_code, data = self._invoke_json_http(
                "GET",
                url,
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
            safe_type = _scrub_secret(type(exc).__name__, access_token or "")
            return {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "use_case": clean_use_case,
                "origin": clean_origin,
                "destination": clean_dest,
                "route": None,
                "map_url": map_url,
                "error_code": f"APPLE_MAPS_ROUTE_FAILED:{safe_type}",
            }

        if status_code >= 400:
            return {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "apple_maps_server_api",
                "provider": APPLE_MAPS,
                "use_case": clean_use_case,
                "origin": clean_origin,
                "destination": clean_dest,
                "route": None,
                "map_url": map_url,
                "error_code": f"APPLE_MAPS_ROUTE_HTTP_{status_code}",
            }

        route = normalize_apple_maps_route(
            data,
            origin=clean_origin,
            destination=clean_dest,
            transport_type=clean_transport,
            use_case=clean_use_case,
        )
        return {
            "ok": True,
            "status": CONFIGURED_READY,
            "capability": "apple_maps_server_api",
            "provider": APPLE_MAPS,
            "use_case": clean_use_case,
            "origin": clean_origin,
            "destination": clean_dest,
            "route": route,
            "map_url": map_url,
        }

    def get_weather(
        self,
        *,
        lat: float,
        lng: float,
        data_sets: tuple[str, ...] | list[str] = WEATHERKIT_DEFAULT_DATA_SETS,
        language: str = "en",
        country_code: str | None = None,
        use_case: str = "general",
    ) -> dict[str, Any]:
        """Compatibility entry point for the shared weather router."""
        router = MapsRoutingService(
            state_db_path=":memory:", credential_provider=self._get_cred,
            http_client=self._http_client, timeout=self._timeout,
        )
        return router.get_weather(
            lat=lat, lng=lng, data_sets=data_sets, language=language,
            country_code=country_code, use_case=use_case, apple_service=self,
        )

    def fetch_weatherkit(
        self,
        *,
        lat: float,
        lng: float,
        data_sets: tuple[str, ...] | list[str] = WEATHERKIT_DEFAULT_DATA_SETS,
        language: str = "en",
        country_code: str | None = None,
        use_case: str = "general",
    ) -> dict[str, Any]:
        """Fetch and normalize WeatherKit current/hourly/daily forecasts; fails closed until configured."""
        if not _is_finite_coord(lat, lng):
            raise ValueError("invalid_coordinates")
        clean_use_case = _validate_use_case(use_case)
        clean_sets = [str(ds).strip() for ds in (data_sets or WEATHERKIT_DEFAULT_DATA_SETS) if str(ds).strip()]
        if not clean_sets or any(ds not in WEATHERKIT_SUPPORTED_DATA_SETS for ds in clean_sets):
            raise ValueError("unsupported_weatherkit_data_sets")

        team_id = self._get_cred("APPLE_TEAM_ID")
        key_id = self._get_cred("APPLE_WEATHERKIT_KEY_ID")
        service_id = self._get_cred("APPLE_WEATHERKIT_SERVICE_ID")
        private_key = self._resolve_private_key(
            "APPLE_WEATHERKIT_PRIVATE_KEY",
            "APPLE_WEATHERKIT_PRIVATE_KEY_PATH",
        )

        missing: list[str] = []
        if not team_id:
            missing.append("APPLE_TEAM_ID")
        if not key_id:
            missing.append("APPLE_WEATHERKIT_KEY_ID")
        if not service_id:
            missing.append("APPLE_WEATHERKIT_SERVICE_ID")
        if not private_key:
            missing.append("APPLE_WEATHERKIT_PRIVATE_KEY")

        if missing:
            return {
                "ok": False,
                "status": WAIT_APPLE_DEVELOPER_PROGRAM,
                "capability": "weatherkit",
                "provider": "weatherkit",
                "use_case": clean_use_case,
                "lat": float(lat),
                "lng": float(lng),
                "missing_credentials": missing,
                "current": None,
                "hourly": [],
                "daily": [],
            }

        try:
            signed = _sign_apple_es256_jwt(
                team_id=team_id,
                key_id=key_id,
                private_key_pem=private_key,
                subject=service_id,
                extra_claims={"id": f"{team_id}.{service_id}"},
                ttl_seconds=1800,
            )
        except ValueError as exc:
            return {
                "ok": False,
                "status": "INVALID_APPLE_CREDENTIAL",
                "capability": "weatherkit",
                "provider": "weatherkit",
                "use_case": clean_use_case,
                "lat": float(lat),
                "lng": float(lng),
                "error_code": str(exc).upper(),
                "current": None,
                "hourly": [],
                "daily": [],
            }

        clean_lang = urllib.parse.quote(str(language or "en").strip() or "en", safe="-_")
        query_params: dict[str, str] = {"dataSets": ",".join(clean_sets)}
        if country_code and str(country_code).strip():
            query_params["countryCode"] = str(country_code).strip().upper()

        url = (
            f"{self._weatherkit_base_url}/api/v1/weather/"
            f"{clean_lang}/{float(lat)}/{float(lng)}?{urllib.parse.urlencode(query_params)}"
        )

        bearer = signed["token"]
        try:
            status_code, data = self._invoke_json_http(
                "GET",
                url,
                headers={"Authorization": f"Bearer {bearer}"},
            )
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
            safe_type = _scrub_secret(type(exc).__name__, private_key, bearer)
            return {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "weatherkit",
                "provider": "weatherkit",
                "use_case": clean_use_case,
                "lat": float(lat),
                "lng": float(lng),
                "error_code": f"WEATHERKIT_FAILED:{safe_type}",
                "current": None,
                "hourly": [],
                "daily": [],
            }

        if status_code >= 400:
            return {
                "ok": False,
                "status": "UPSTREAM_ERROR",
                "capability": "weatherkit",
                "provider": "weatherkit",
                "use_case": clean_use_case,
                "lat": float(lat),
                "lng": float(lng),
                "error_code": f"WEATHERKIT_HTTP_{status_code}",
                "current": None,
                "hourly": [],
                "daily": [],
            }

        normalized = normalize_weatherkit_response(
            data,
            lat=float(lat),
            lng=float(lng),
            use_case=clean_use_case,
        )
        next_hour = (data.get("forecastNextHour") or {}).get("minutes") or []
        alerts = (data.get("weatherAlerts") or {}).get("alerts") or []
        current = normalized["current"]
        if not current or (current["temperature_c"] is None and not current["condition_code"]):
            normalized["current"] = None
        delivered = {
            "currentWeather": normalized["current"],
            "forecastHourly": normalized["hourly"],
            "forecastDaily": normalized["daily"],
            "forecastNextHour": next_hour,
            "weatherAlerts": alerts,
        }
        available = [name for name in clean_sets if delivered[name]]
        missing_sets = [name for name in clean_sets if name not in available]
        if "forecastNextHour" in available:
            normalized["next_hour"] = next_hour
        if "weatherAlerts" in available:
            normalized["alerts"] = alerts
        return {
            "ok": bool(available),
            "status": CONFIGURED_READY if available else "UPSTREAM_ERROR",
            "capability": "weatherkit",
            "available_data_sets": available,
            "missing_data_sets": missing_sets,
            **normalized,
        }

    def set_consent(
        self,
        *,
        principal: str,
        profile: str,
        capability: str,
        granted: bool,
        scope: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Persist explicit user consent state for consent-gated Apple frameworks."""
        clean_principal = str(principal or "").strip()
        clean_profile = str(profile or "").strip()
        clean_cap = str(capability or "").strip()
        if not clean_principal or not clean_profile:
            raise ValueError("principal_and_profile_required")
        if clean_cap not in CONSENT_GATED_CAPABILITIES:
            raise ValueError(f"unsupported_consent_capability:{clean_cap}")
        if not isinstance(granted, bool):
            raise ValueError("granted_must_be_boolean")

        updated_at = _utc_now_iso()
        clean_scope = str(scope).strip() if isinstance(scope, str) and scope.strip() else None
        clean_reason = str(reason).strip() if isinstance(reason, str) and reason.strip() else None

        sql = """
        INSERT INTO apple_service_consents (
            principal, profile, capability, granted, scope, reason, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (principal, profile, capability) DO UPDATE SET
            granted = excluded.granted,
            scope = excluded.scope,
            reason = excluded.reason,
            updated_at = excluded.updated_at
        """
        params = (
            clean_principal,
            clean_profile,
            clean_cap,
            1 if granted else 0,
            clean_scope,
            clean_reason,
            updated_at,
        )
        with self._lock:
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    conn.execute(sql, params)
            else:
                with closing(self._connect()) as conn, conn:
                    conn.execute(sql, params)

        return {
            "ok": True,
            "capability": clean_cap,
            "granted": granted,
            "status": "GRANTED" if granted else USER_CONSENT_REQUIRED,
            "scope": clean_scope,
            "reason": clean_reason,
            "updated_at": updated_at,
        }

    def list_consents(self, principal: str, profile: str) -> dict[str, dict[str, Any]]:
        """List all consent-gated capability states scoped to (principal, profile)."""
        clean_principal = str(principal or "").strip()
        clean_profile = str(profile or "").strip()
        if not clean_principal or not clean_profile:
            raise ValueError("principal_and_profile_required")

        sql = """
        SELECT capability, granted, scope, reason, updated_at
        FROM apple_service_consents
        WHERE principal = ? AND profile = ?
        """
        with self._lock:
            if self.state_db_path == ":memory:":
                rows = self._connect().execute(sql, (clean_principal, clean_profile)).fetchall()
            else:
                with closing(self._connect()) as conn:
                    rows = conn.execute(sql, (clean_principal, clean_profile)).fetchall()

        stored = {row["capability"]: row for row in rows}
        result: dict[str, dict[str, Any]] = {}
        for cap in sorted(CONSENT_GATED_CAPABILITIES):
            row = stored.get(cap)
            if row is None:
                result[cap] = {
                    "capability": cap,
                    "granted": False,
                    "status": USER_CONSENT_REQUIRED,
                    "scope": None,
                    "reason": None,
                    "updated_at": None,
                }
            else:
                granted = bool(row["granted"])
                result[cap] = {
                    "capability": cap,
                    "granted": granted,
                    "status": "GRANTED" if granted else USER_CONSENT_REQUIRED,
                    "scope": row["scope"],
                    "reason": row["reason"],
                    "updated_at": row["updated_at"],
                }
        return result

    def check_consent(
        self,
        *,
        principal: str,
        profile: str,
        capability: str,
    ) -> dict[str, Any]:
        """Verify whether explicit user consent is granted; fails closed when absent or revoked."""
        clean_cap = str(capability or "").strip()
        if clean_cap not in CONSENT_GATED_CAPABILITIES:
            raise ValueError(f"unsupported_consent_capability:{clean_cap}")
        consents = self.list_consents(principal, profile)
        record = consents[clean_cap]
        if not record["granted"]:
            return {
                "ok": False,
                "status": USER_CONSENT_REQUIRED,
                **record,
            }
        return {
            "ok": True,
            "status": "GRANTED",
            **record,
        }

    def build_live_activity(
        self,
        *,
        activity_id: str,
        activity_type: str,
        title: str,
        status: str,
        progress: float | None = None,
        eta_seconds: int | None = None,
        subtitle: str | None = None,
        deep_link: str | None = None,
        attributes: dict[str, Any] | None = None,
        stale_after_seconds: int | None = None,
        relevance_score: float | None = None,
    ) -> dict[str, Any]:
        """Build a validated ActivityKit Live Activity payload with live APNs readiness check."""
        apns_ok, _ = self._credential_status_for(_CAPABILITY_BY_ID["apns"])
        return build_live_activity_payload(
            activity_id=activity_id,
            activity_type=activity_type,
            title=title,
            status=status,
            progress=progress,
            eta_seconds=eta_seconds,
            subtitle=subtitle,
            deep_link=deep_link,
            attributes=attributes,
            stale_after_seconds=stale_after_seconds,
            relevance_score=relevance_score,
            apns_configured=apns_ok,
        )

    def build_maps_chat_card(
        self,
        *,
        query: str,
        region_hint: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        country_code: str | None = None,
        name: str | None = None,
        address: str | None = None,
        result_id: str | None = None,
        use_case: str = "chat",
    ) -> dict[str, Any]:
        """Build a native Apple Maps chat card payload."""
        return build_apple_maps_chat_card(
            query=query,
            region_hint=region_hint,
            lat=lat,
            lng=lng,
            country_code=country_code,
            name=name,
            address=address,
            result_id=result_id,
            use_case=use_case,
        )
