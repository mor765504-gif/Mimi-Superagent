"""Tests for VNext18 Apple Ecosystem Services, ES256 MapKit JS, Maps/WeatherKit, Consent, ActivityKit & HTTP Feature."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any
import unittest
import urllib.error
import urllib.request

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import jwt

from deploy.mimi_cli.apple_services import (
    APPLE_ECOSYSTEM_CAPABILITIES,
    AppleEcosystemService,
    CANCELLED_DUPLICATE_MAP_PROCUREMENT,
    DEFERRED_OPTIONAL,
    DUPLICATE_MAP_PROCUREMENTS,
    NATIVE_READY,
    SOLE_FIRST_VERSION_MAP_PROVIDER,
    USER_CONSENT_REQUIRED,
    WAIT_APPLE_DEVELOPER_PROGRAM,
    build_live_activity_payload,
    normalize_apple_maps_places,
    normalize_apple_maps_route,
    normalize_weatherkit_response,
)
from frontend.server.app import App, create_server
from frontend.server.features.apple_services.feature import register as register_apple_services


def _generate_ephemeral_ec_p256_pair() -> tuple[str, Any]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    return pem, private_key.public_key()


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    headers: dict | None = None,
) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class AppleServicesUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-apple-")
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "apple_services.sqlite3"
        # Ensure clean env without accidental Apple credentials during tests
        self._env_backup = {
            k: os.environ.pop(k, None)
            for k in list(os.environ.keys())
            if k.startswith("APPLE_")
        }
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._env_backup.items():
            if v is not None:
                os.environ[k] = v

    def test_sole_map_selection_and_complete_section3_capability_matrix(self):
        svc = AppleEcosystemService(state_db_path=self.db_path)
        matrix = svc.get_capability_matrix(principal="alice", profile="default")

        self.assertEqual(matrix["sole_first_version_map_provider"], SOLE_FIRST_VERSION_MAP_PROVIDER)
        self.assertEqual(SOLE_FIRST_VERSION_MAP_PROVIDER, "apple_maps")
        providers = matrix["map_selection"]["providers"]
        self.assertTrue(providers["apple_maps"]["active"])
        self.assertEqual(providers["apple_maps"]["status"], "SELECTED_SOLE_PROVIDER")
        for dup in DUPLICATE_MAP_PROCUREMENTS:
            self.assertFalse(providers[dup]["active"])
            self.assertEqual(providers[dup]["status"], CANCELLED_DUPLICATE_MAP_PROCUREMENT)
        self.assertEqual(
            set(DUPLICATE_MAP_PROCUREMENTS),
            {"google_maps", "tencent_maps", "custom_map_database"},
        )

        caps = matrix["capabilities"]
        self.assertEqual(len(caps), len(APPLE_ECOSYSTEM_CAPABILITIES))

        locally_wireable_ready = {
            "mapkit_native",
            "quick_look",
            "vision_ocr",
            "local_authentication",
            "keychain_vault",
            "activity_kit",
            "app_intents",
        }
        for cap_id in locally_wireable_ready:
            self.assertEqual(caps[cap_id]["category"], "locally_wireable")
            self.assertEqual(caps[cap_id]["status"], NATIVE_READY)

        consent_gated = {"core_location", "eventkit_calendar", "contacts"}
        for cap_id in consent_gated:
            self.assertEqual(caps[cap_id]["category"], "locally_wireable")
            self.assertTrue(caps[cap_id]["user_consent_required"])
            self.assertFalse(caps[cap_id]["consent_granted"])
            self.assertEqual(caps[cap_id]["status"], USER_CONSENT_REQUIRED)

        credential_gated = {
            "mapkit_js",
            "apple_maps_server_api",
            "weatherkit",
            "apns",
            "xcode_cloud",
            "developer_id",
            "testflight",
        }
        for cap_id in credential_gated:
            self.assertEqual(caps[cap_id]["category"], "credential_gated")
            self.assertEqual(caps[cap_id]["status"], WAIT_APPLE_DEVELOPER_PROGRAM)
            self.assertTrue(caps[cap_id]["missing_credentials"])

        deferred = {"cloudkit", "foundation_models", "homekit"}
        for cap_id in deferred:
            self.assertEqual(caps[cap_id]["category"], "deferred_optional")
            self.assertEqual(caps[cap_id]["status"], DEFERRED_OPTIONAL)
            self.assertFalse(caps[cap_id]["replaces_core_memory_models"])
            self.assertFalse(caps[cap_id]["gates_launch"])

    def test_mapkit_js_token_fails_closed_without_credentials_and_signs_es256_when_configured(self):
        svc_missing = AppleEcosystemService(state_db_path=self.db_path)
        missing_res = svc_missing.generate_mapkit_token(origin="https://app.example.test")
        self.assertEqual(
            missing_res,
            {
                "ok": False,
                "status": WAIT_APPLE_DEVELOPER_PROGRAM,
                "capability": "mapkit_js",
                "missing_credentials": [
                    "APPLE_TEAM_ID",
                    "APPLE_MAPKIT_KEY_ID",
                    "APPLE_MAPKIT_PRIVATE_KEY",
                ],
            },
        )

        # Invalid private key must fail closed without leaking secret
        secret_bad = "NOT-A-VALID-KEY-SECRET-XYZ"
        svc_bad = AppleEcosystemService(
            state_db_path=self.db_path,
            credentials={
                "APPLE_TEAM_ID": "TEAM123456",
                "APPLE_MAPKIT_KEY_ID": "KEY1234567",
                "APPLE_MAPKIT_PRIVATE_KEY": secret_bad,
            },
        )
        bad_res = svc_bad.generate_mapkit_token()
        self.assertFalse(bad_res["ok"])
        self.assertEqual(bad_res["status"], "INVALID_APPLE_CREDENTIAL")
        self.assertNotIn(secret_bad, json.dumps(bad_res))

        # Valid ephemeral EC P-256 key produces verifiable ES256 JWT
        priv_pem, pub_key = _generate_ephemeral_ec_p256_pair()
        svc_ok = AppleEcosystemService(
            state_db_path=self.db_path,
            credentials={
                "APPLE_TEAM_ID": "TEAM999888",
                "APPLE_MAPKIT_KEY_ID": "MKKEY11223",
                "APPLE_MAPKIT_PRIVATE_KEY": priv_pem,
            },
        )
        fixed_iat = 1_790_000_000
        res = svc_ok.generate_mapkit_token(
            origin="https://mimi.local.test",
            ttl_seconds=900,
            now_ts=fixed_iat,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "READY")
        self.assertEqual(res["algorithm"], "ES256")
        self.assertEqual(res["ttl_seconds"], 900)

        header = jwt.get_unverified_header(res["token"])
        self.assertEqual(header["alg"], "ES256")
        self.assertEqual(header["kid"], "MKKEY11223")

        decoded = jwt.decode(
            res["token"],
            pub_key,
            algorithms=["ES256"],
            options={"verify_exp": False},
        )
        self.assertEqual(decoded["iss"], "TEAM999888")
        self.assertEqual(decoded["iat"], fixed_iat)
        self.assertEqual(decoded["exp"], fixed_iat + 900)
        self.assertEqual(decoded["origin"], "https://mimi.local.test")

        # Live clock token validates iat & exp directly with zero bypassed claim checks
        live_res = svc_ok.generate_mapkit_token(origin="https://mimi.local.test", ttl_seconds=300)
        live_decoded = jwt.decode(live_res["token"], pub_key, algorithms=["ES256"])
        self.assertEqual(live_decoded["iss"], "TEAM999888")

        # MapKit JS becomes READY in matrix, while unconfigured WeatherKit/APNs remain WAIT_APPLE_DEVELOPER_PROGRAM
        matrix = svc_ok.get_capability_matrix()
        self.assertEqual(matrix["capabilities"]["mapkit_js"]["status"], "READY")
        self.assertEqual(matrix["capabilities"]["weatherkit"]["status"], WAIT_APPLE_DEVELOPER_PROGRAM)
        self.assertEqual(matrix["capabilities"]["apns"]["status"], WAIT_APPLE_DEVELOPER_PROGRAM)

    def test_apple_maps_server_api_fail_closed_and_normalizes_across_use_cases(self):
        http_calls: list[tuple[str, str]] = []

        def fail_if_called(method, url, **kwargs):
            http_calls.append((method, url))
            raise AssertionError("Must not invoke upstream HTTP when credentials are missing")

        svc_missing = AppleEcosystemService(state_db_path=self.db_path, http_client=fail_if_called)
        search_wait = svc_missing.search_places(query="Central Station", use_case="ride")
        self.assertFalse(search_wait["ok"])
        self.assertEqual(search_wait["status"], WAIT_APPLE_DEVELOPER_PROGRAM)
        self.assertEqual(search_wait["provider"], "apple_maps")
        self.assertEqual(search_wait["use_case"], "ride")
        self.assertEqual(search_wait["items"], [])
        self.assertEqual(
            search_wait["missing_credentials"],
            ["APPLE_TEAM_ID", "APPLE_MAPS_KEY_ID", "APPLE_MAPS_PRIVATE_KEY"],
        )

        route_wait = svc_missing.plan_route(
            origin="Warehouse A",
            destination="Customer Hub B",
            use_case="delivery",
        )
        self.assertFalse(route_wait["ok"])
        self.assertEqual(route_wait["status"], WAIT_APPLE_DEVELOPER_PROGRAM)
        self.assertIsNone(route_wait["route"])
        self.assertEqual(len(http_calls), 0)

        # Pure normalization checks across delivery, ride, chat, and tasks
        for uc in ("delivery", "ride", "chat", "tasks"):
            places = normalize_apple_maps_places(
                {
                    "results": [
                        {
                            "id": "muid-101",
                            "name": "One Apple Park Way",
                            "formattedAddressLines": ["1 Apple Park Way", "Cupertino, CA"],
                            "coordinate": {"latitude": 37.3346, "longitude": -122.0090},
                            "poiCategory": "Campus",
                            "countryCode": "US",
                        }
                    ]
                },
                use_case=uc,
            )
            self.assertEqual(len(places), 1)
            self.assertEqual(places[0]["provider"], "apple_maps")
            self.assertEqual(places[0]["use_case"], uc)
            self.assertEqual(places[0]["address"], "1 Apple Park Way, Cupertino, CA")

            route = normalize_apple_maps_route(
                {
                    "routes": [
                        {
                            "name": "I-280 S",
                            "distanceMeters": 12400,
                            "durationSeconds": 780,
                            "transportType": "Automobile",
                            "stepIndexes": [0, 1],
                        }
                    ],
                    "steps": [
                        {"instructions": "Head south", "distanceMeters": 400, "durationSeconds": 45},
                        {"instructions": "Merge onto I-280 S", "distanceMeters": 12000, "durationSeconds": 735},
                    ],
                },
                origin="Origin A",
                destination="Dest B",
                use_case=uc,
            )
            self.assertIsNotNone(route)
            assert route is not None
            self.assertEqual(route["provider"], "apple_maps")
            self.assertEqual(route["use_case"], uc)
            self.assertEqual(route["distance_m"], 12400)
            self.assertEqual(route["duration_s"], 780)
            self.assertEqual(len(route["steps"]), 2)

        # Configured mocked upstream flow using custom configurable maps_base_url
        priv_pem, pub_key = _generate_ephemeral_ec_p256_pair()
        seen_urls: list[str] = []

        def mock_http(method, url, headers=None, body=None, timeout=10.0):
            seen_urls.append(url)
            auth = (headers or {}).get("Authorization", "")
            self.assertTrue(auth.startswith("Bearer "))
            token = auth.split(" ", 1)[1]
            if url.endswith("/v1/token"):
                decoded = jwt.decode(token, pub_key, algorithms=["ES256"], options={"verify_exp": False})
                self.assertEqual(decoded["iss"], "TEAMMAPS1")
                return 200, {"accessToken": "maps-access-tok-1", "expiresInSeconds": 1800}
            self.assertEqual(token, "maps-access-tok-1")
            if "/v1/search" in url:
                return 200, {
                    "results": [
                        {
                            "id": "p-1",
                            "name": "Cupertino Depot",
                            "formattedAddressLines": ["100 Main St"],
                            "coordinate": {"latitude": 37.323, "longitude": -122.032},
                        }
                    ]
                }
            if "/v1/directions" in url:
                return 200, {
                    "routes": [
                        {
                            "name": "Local Road",
                            "distanceMeters": 3200,
                            "durationSeconds": 360,
                            "steps": [{"instructions": "Turn left", "distanceMeters": 3200, "durationSeconds": 360}],
                        }
                    ]
                }
            return 404, {}

        svc_ok = AppleEcosystemService(
            state_db_path=self.db_path,
            credentials={
                "APPLE_TEAM_ID": "TEAMMAPS1",
                "APPLE_MAPS_KEY_ID": "MAPSKEY1",
                "APPLE_MAPS_PRIVATE_KEY": priv_pem,
            },
            maps_base_url="https://maps-proxy.internal.test",
            http_client=mock_http,
        )
        s_res = svc_ok.search_places(query="Cupertino Depot", lat=37.323, lng=-122.032, use_case="delivery")
        self.assertTrue(s_res["ok"])
        self.assertEqual(s_res["items"][0]["name"], "Cupertino Depot")
        self.assertEqual(s_res["items"][0]["use_case"], "delivery")

        r_res = svc_ok.plan_route(origin="Point A", destination="Point B", use_case="tasks")
        self.assertTrue(r_res["ok"])
        self.assertEqual(r_res["route"]["distance_m"], 3200)
        self.assertEqual(r_res["route"]["use_case"], "tasks")
        self.assertTrue(all(u.startswith("https://maps-proxy.internal.test/") for u in seen_urls))

    def test_weatherkit_fail_closed_and_normalization(self):
        def fail_if_called(*args, **kwargs):
            raise AssertionError("WeatherKit must not call HTTP when credentials are missing")

        svc_missing = AppleEcosystemService(state_db_path=self.db_path, http_client=fail_if_called)
        res_wait = svc_missing.get_weather(lat=37.7749, lng=-122.4194, use_case="chat")
        self.assertFalse(res_wait["ok"])
        self.assertEqual(res_wait["status"], WAIT_APPLE_DEVELOPER_PROGRAM)
        self.assertEqual(
            res_wait["missing_credentials"],
            [
                "APPLE_TEAM_ID",
                "APPLE_WEATHERKIT_KEY_ID",
                "APPLE_WEATHERKIT_SERVICE_ID",
                "APPLE_WEATHERKIT_PRIVATE_KEY",
            ],
        )
        self.assertIsNone(res_wait["current"])
        self.assertEqual(res_wait["hourly"], [])
        self.assertEqual(res_wait["daily"], [])

        priv_pem, pub_key = _generate_ephemeral_ec_p256_pair()

        def mock_weather_http(method, url, headers=None, body=None, timeout=10.0):
            self.assertTrue(url.startswith("https://weather-proxy.internal.test/api/v1/weather/en/37.7749/-122.4194"))
            token = (headers or {})["Authorization"].split(" ", 1)[1]
            decoded = jwt.decode(token, pub_key, algorithms=["ES256"], options={"verify_exp": False})
            self.assertEqual(decoded["iss"], "TEAMWK1")
            self.assertEqual(decoded["sub"], "com.mimi.weatherkit")
            self.assertEqual(decoded["id"], "TEAMWK1.com.mimi.weatherkit")
            return 200, {
                "currentWeather": {
                    "asOf": "2026-12-02T12:00:00Z",
                    "conditionCode": "Clear",
                    "temperature": 18.5,
                    "temperatureApparent": 18.0,
                    "humidity": 0.55,
                    "windSpeed": 11.2,
                },
                "forecastHourly": {
                    "hours": [
                        {
                            "forecastStart": "2026-12-02T13:00:00Z",
                            "conditionCode": "MostlyClear",
                            "temperature": 19.0,
                            "precipitationChance": 0.05,
                        }
                    ]
                },
                "forecastDaily": {
                    "days": [
                        {
                            "forecastStart": "2026-12-02T00:00:00Z",
                            "conditionCode": "Clear",
                            "temperatureMax": 21.0,
                            "temperatureMin": 12.0,
                            "precipitationChance": 0.1,
                        }
                    ]
                },
            }

        svc_ok = AppleEcosystemService(
            state_db_path=self.db_path,
            credentials={
                "APPLE_TEAM_ID": "TEAMWK1",
                "APPLE_WEATHERKIT_KEY_ID": "WKKEY1",
                "APPLE_WEATHERKIT_SERVICE_ID": "com.mimi.weatherkit",
                "APPLE_WEATHERKIT_PRIVATE_KEY": priv_pem,
            },
            weatherkit_base_url="https://weather-proxy.internal.test",
            http_client=mock_weather_http,
        )
        w_res = svc_ok.get_weather(lat=37.7749, lng=-122.4194, use_case="delivery")
        self.assertTrue(w_res["ok"])
        self.assertEqual(w_res["status"], "READY")
        self.assertEqual(w_res["use_case"], "delivery")
        self.assertEqual(w_res["current"]["temperature_c"], 18.5)
        self.assertEqual(len(w_res["hourly"]), 1)
        self.assertEqual(w_res["daily"][0]["temperature_max_c"], 21.0)

        norm = normalize_weatherkit_response({}, lat=10.0, lng=20.0, use_case="tasks")
        self.assertIsNone(norm["current"])
        self.assertEqual(norm["hourly"], [])
        self.assertEqual(norm["daily"], [])

    def test_consent_guards_persistence_and_cross_user_isolation(self):
        svc = AppleEcosystemService(state_db_path=self.db_path)

        for cap in ("eventkit_calendar", "contacts", "core_location"):
            chk = svc.check_consent(principal="alice", profile="default", capability=cap)
            self.assertFalse(chk["ok"])
            self.assertEqual(chk["status"], USER_CONSENT_REQUIRED)
            self.assertFalse(chk["granted"])

        granted = svc.set_consent(
            principal="alice",
            profile="default",
            capability="eventkit_calendar",
            granted=True,
            scope="read_upcoming_events",
            reason="schedule check",
        )
        self.assertTrue(granted["ok"])
        self.assertEqual(granted["status"], "GRANTED")

        # Cold restart check via new instance on same SQLite DB
        svc_restarted = AppleEcosystemService(state_db_path=self.db_path)
        chk_alice = svc_restarted.check_consent(
            principal="alice",
            profile="default",
            capability="eventkit_calendar",
        )
        self.assertTrue(chk_alice["ok"])
        self.assertTrue(chk_alice["granted"])

        # Isolated from other principal and other profile
        chk_bob = svc_restarted.check_consent(
            principal="bob",
            profile="default",
            capability="eventkit_calendar",
        )
        self.assertFalse(chk_bob["ok"])
        self.assertEqual(chk_bob["status"], USER_CONSENT_REQUIRED)

        chk_alice_work = svc_restarted.check_consent(
            principal="alice",
            profile="work",
            capability="eventkit_calendar",
        )
        self.assertFalse(chk_alice_work["ok"])

        # Revoke works
        svc_restarted.set_consent(
            principal="alice",
            profile="default",
            capability="eventkit_calendar",
            granted=False,
        )
        revoked = svc_restarted.check_consent(
            principal="alice",
            profile="default",
            capability="eventkit_calendar",
        )
        self.assertFalse(revoked["ok"])
        self.assertEqual(revoked["status"], USER_CONSENT_REQUIRED)

    def test_activity_kit_payload_builder(self):
        for act_type in ("delivery", "ride", "task"):
            payload = build_live_activity_payload(
                activity_id=f"act-{act_type}",
                activity_type=act_type,
                title=f"Mimi {act_type}",
                status="in_progress",
                progress=0.45,
                eta_seconds=300,
                subtitle="On the way",
                deep_link="mimi://task/123",
                stale_after_seconds=600,
                relevance_score=85.0,
            )
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["status"], NATIVE_READY)
            self.assertEqual(payload["activity_type"], act_type)
            self.assertEqual(payload["apns_push_status"], WAIT_APPLE_DEVELOPER_PROGRAM)
            self.assertEqual(payload["aps"]["content-state"]["progress"], 0.45)

        with self.assertRaises(ValueError):
            build_live_activity_payload(
                activity_id="a1",
                activity_type="invalid_type",
                title="Test",
                status="running",
            )
        with self.assertRaises(ValueError):
            build_live_activity_payload(
                activity_id="a2",
                activity_type="task",
                title="Test",
                status="running",
                progress=1.5,
            )

    def test_swift_bridge_contains_required_hooks_and_consent_guards(self):
        repo_root = Path(__file__).resolve().parents[3]
        swift_path = repo_root / "ios" / "Mimi" / "AppleEcosystemBridge.swift"
        self.assertTrue(swift_path.is_file())
        source = swift_path.read_text(encoding="utf-8")
        for expected_symbol in (
            "AppleMapKitNativeHook",
            "AppleCoreLocationHook",
            "AppleQuickLookHook",
            "AppleVisionOCRHook",
            "AppleEventKitHook",
            "AppleContactsHook",
            "AppleLocalAuthMGRSHook",
            "AppleKeychainVaultBridge",
            "AppleActivityKitHook",
            "AppleAppIntentsHook",
            "AppleConsentGuard",
            "WAIT_APPLE_DEVELOPER_PROGRAM",
            "CANCELLED_DUPLICATE_MAP_PROCUREMENT",
        ):
            self.assertIn(expected_symbol, source)


class AppleServicesFeatureHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-apple-http-")
        self.addCleanup(self.tmp.cleanup)
        self.state_root = Path(self.tmp.name)
        self._env_backup = {
            k: os.environ.pop(k, None)
            for k in list(os.environ.keys())
            if k.startswith("APPLE_")
        }
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._env_backup.items():
            if v is not None:
                os.environ[k] = v

    def _start_server(self, *, fixture: bool = False, apple_service: AppleEcosystemService | None = None):
        services: dict[str, Any] = {"v18_state_root": str(self.state_root)}
        if apple_service is not None:
            services["apple_services"] = apple_service
        app = App(fixture=fixture, services=services)
        if not fixture:
            app.set_auth_provider(
                lambda req: (
                    {
                        "authenticated": True,
                        "principal": "alice",
                        "profile": "default",
                        "mode": "test",
                    }
                    if req.headers.get("X-Test-User") == "alice"
                    else {"authenticated": False}
                )
            )
        register_apple_services(app)
        server = create_server(app, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_auth_required_and_all_seven_routes_end_to_end(self):
        priv_pem, pub_key = _generate_ephemeral_ec_p256_pair()

        def mock_http(method, url, headers=None, body=None, timeout=10.0):
            if url.endswith("/v1/token"):
                return 200, {"accessToken": "maps-tok", "expiresInSeconds": 1800}
            if "/v1/search" in url:
                return 200, {
                    "results": [
                        {
                            "id": "p-http-1",
                            "name": "Station A",
                            "formattedAddressLines": ["1 Station Plaza"],
                            "coordinate": {"latitude": 35.68, "longitude": 139.76},
                        }
                    ]
                }
            if "/v1/directions" in url:
                return 200, {
                    "routes": [
                        {
                            "name": "Route 1",
                            "distanceMeters": 1500,
                            "durationSeconds": 240,
                            "steps": [{"instructions": "Go straight", "distanceMeters": 1500, "durationSeconds": 240}],
                        }
                    ]
                }
            if "/api/v1/weather/" in url:
                return 200, {
                    "currentWeather": {"conditionCode": "Cloudy", "temperature": 16.0},
                    "forecastHourly": {"hours": []},
                    "forecastDaily": {"days": []},
                }
            return 404, {}

        svc = AppleEcosystemService(
            state_db_path=self.state_root / "apple_services.sqlite3",
            credentials={
                "APPLE_TEAM_ID": "TEAMHTTP1",
                "APPLE_MAPKIT_KEY_ID": "MKHTTP1",
                "APPLE_MAPKIT_PRIVATE_KEY": priv_pem,
                "APPLE_MAPS_KEY_ID": "MAPSHTTP1",
                "APPLE_MAPS_PRIVATE_KEY": priv_pem,
                "APPLE_WEATHERKIT_KEY_ID": "WKHTTP1",
                "APPLE_WEATHERKIT_SERVICE_ID": "com.mimi.wk",
                "APPLE_WEATHERKIT_PRIVATE_KEY": priv_pem,
            },
            http_client=mock_http,
        )
        base = self._start_server(fixture=False, apple_service=svc)

        # Unauthenticated must be rejected
        code_unauth, _ = _http_json(f"{base}/api/features/apple_services/matrix")
        self.assertEqual(code_unauth, 401)

        hdrs = {"X-Test-User": "alice"}

        # 1. /matrix
        code, matrix = _http_json(f"{base}/api/features/apple_services/matrix", headers=hdrs)
        self.assertEqual(code, 200)
        self.assertEqual(matrix["sole_first_version_map_provider"], "apple_maps")
        self.assertEqual(matrix["capabilities"]["apns"]["status"], WAIT_APPLE_DEVELOPER_PROGRAM)

        # 2. /mapkit/token (GET & POST)
        code, tok_get = _http_json(
            f"{base}/api/features/apple_services/mapkit/token?origin=https://web.local",
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(tok_get["ok"])
        decoded = jwt.decode(tok_get["token"], pub_key, algorithms=["ES256"], options={"verify_exp": False})
        self.assertEqual(decoded["origin"], "https://web.local")

        code, tok_post = _http_json(
            f"{base}/api/features/apple_services/mapkit/token",
            method="POST",
            body={"origin": "https://post.local", "ttl_seconds": 600},
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertEqual(tok_post["ttl_seconds"], 600)

        # 3. /maps/search
        code, search_res = _http_json(
            f"{base}/api/features/apple_services/maps/search",
            method="POST",
            body={"query": "Station A", "use_case": "ride"},
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(search_res["ok"])
        self.assertEqual(search_res["items"][0]["name"], "Station A")

        # 4. /maps/route
        code, route_res = _http_json(
            f"{base}/api/features/apple_services/maps/route",
            method="POST",
            body={"origin": "A", "destination": "B", "use_case": "delivery"},
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(route_res["ok"])
        self.assertEqual(route_res["route"]["distance_m"], 1500)

        # 5. /weather (POST & GET)
        code, weather_post = _http_json(
            f"{base}/api/features/apple_services/weather",
            method="POST",
            body={"lat": 35.68, "lng": 139.76, "use_case": "chat"},
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(weather_post["ok"])
        self.assertEqual(weather_post["current"]["temperature_c"], 16.0)

        code, weather_get = _http_json(
            f"{base}/api/features/apple_services/weather?lat=35.68&lng=139.76&use_case=tasks",
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertEqual(weather_get["use_case"], "tasks")

        # 6. /live_activity
        code, la_res = _http_json(
            f"{base}/api/features/apple_services/live_activity",
            method="POST",
            body={
                "activity_id": "deliv-1",
                "activity_type": "delivery",
                "title": "Order #42",
                "status": "arriving",
                "progress": 0.8,
                "eta_seconds": 120,
            },
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(la_res["ok"])
        self.assertEqual(la_res["apns_push_status"], WAIT_APPLE_DEVELOPER_PROGRAM)

        # 7. /consent (GET & POST)
        code, c_get_before = _http_json(
            f"{base}/api/features/apple_services/consent?capability=contacts",
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertFalse(c_get_before["ok"])
        self.assertEqual(c_get_before["status"], USER_CONSENT_REQUIRED)

        code, c_post = _http_json(
            f"{base}/api/features/apple_services/consent",
            method="POST",
            body={"capability": "contacts", "granted": True, "scope": "lookup"},
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(c_post["granted"])

        code, c_get_after = _http_json(
            f"{base}/api/features/apple_services/consent",
            headers=hdrs,
        )
        self.assertEqual(code, 200)
        self.assertTrue(c_get_after["consents"]["contacts"]["granted"])

        # Validation error checks
        code_bad, _ = _http_json(
            f"{base}/api/features/apple_services/maps/search",
            method="POST",
            body={"query": "X", "lat": 10.0},
            headers=hdrs,
        )
        self.assertEqual(code_bad, 400)

    def test_unconfigured_http_routes_fail_closed_with_wait_apple_developer_program(self):
        base = self._start_server(fixture=True)
        code, tok = _http_json(f"{base}/api/features/apple_services/mapkit/token")
        self.assertEqual(code, 200)
        self.assertFalse(tok["ok"])
        self.assertEqual(tok["status"], WAIT_APPLE_DEVELOPER_PROGRAM)

        code, s_res = _http_json(
            f"{base}/api/features/apple_services/maps/search",
            method="POST",
            body={"query": "Airport", "use_case": "chat"},
        )
        self.assertEqual(code, 200)
        self.assertFalse(s_res["ok"])
        self.assertEqual(s_res["status"], WAIT_APPLE_DEVELOPER_PROGRAM)

        code, r_res = _http_json(
            f"{base}/api/features/apple_services/maps/route",
            method="POST",
            body={"origin": "Home", "destination": "Airport", "use_case": "ride"},
        )
        self.assertEqual(code, 200)
        self.assertFalse(r_res["ok"])
        self.assertEqual(r_res["status"], WAIT_APPLE_DEVELOPER_PROGRAM)

        code, w_res = _http_json(
            f"{base}/api/features/apple_services/weather",
            method="POST",
            body={"lat": 37.3346, "lng": -122.0090, "use_case": "general"},
        )
        self.assertEqual(code, 200)
        self.assertFalse(w_res["ok"])
        self.assertEqual(w_res["status"], WAIT_APPLE_DEVELOPER_PROGRAM)


if __name__ == "__main__":
    unittest.main()
