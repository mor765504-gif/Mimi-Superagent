"""Tests for WP-MAP Contract C1: Destination-aware Maps Routing, WAL SQLite & HTTP Loopback."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

from deploy.mimi_cli.maps_routing import MapsRoutingService, WAIT_WEATHER_CREDENTIALS
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry, VERTICAL_ACTION_CONTRACTS
from frontend.server.app import App, create_server
from frontend.server.features.browser_runtime.feature import register as register_browser_runtime
from frontend.server.features.maps.feature import register as register_maps


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None):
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


class MapsRoutingUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="wp-map-")
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "maps_state.sqlite3"

    def test_destination_classification_cn_mainland_vs_overseas(self):
        svc = MapsRoutingService(state_db_path=self.db_path)

        cn_cases = [
            ("北京国贸", None, None, None),
            ("上海陆家嘴", None, None, None),
            ("深圳南山", None, None, None),
            ("Beijing Guomao", None, None, None),
            ("Shanghai Lujiazui", None, None, None),
            ("目标地点", None, 39.9042, 116.4074),
            ("科技园", None, 22.5333, 113.9304),
        ]
        for dest, origin, lat, lng in cn_cases:
            with self.subTest(dest=dest, lat=lat, lng=lng):
                res = svc.classify_destination(dest, origin=origin, lat=lat, lng=lng)
                self.assertEqual(res["region"], "cn_mainland")
                self.assertEqual(res["provider"], "tencent_maps")
                self.assertTrue(res["reason"])

        overseas_cases = [
            ("东京站", None, None, None),
            ("London Heathrow", None, None, None),
            ("New York", None, None, None),
            ("香港中环", None, None, None),
            ("Taipei 101", None, None, None),
            ("Destination", None, 35.6812, 139.7671),
            ("Destination", None, 51.4700, -0.4543),
            ("Destination", None, 22.2819, 114.1589),
        ]
        for dest, origin, lat, lng in overseas_cases:
            with self.subTest(dest=dest, lat=lat, lng=lng):
                res = svc.classify_destination(dest, origin=origin, lat=lat, lng=lng)
                self.assertEqual(res["region"], "overseas")
                self.assertEqual(res["provider"], "google_maps")
                self.assertTrue(res["reason"])

    def test_direct_url_mode_without_api_key_and_strict_wait_auth_when_required(self):
        http_calls = []

        def fail_if_called(*args, **kwargs):
            http_calls.append((args, kwargs))
            raise AssertionError("Upstream HTTP must not be called when API key is missing")

        svc = MapsRoutingService(
            state_db_path=self.db_path,
            tencent_key_provider=lambda: "",
            google_key_provider=lambda: None,
            http_client=fail_if_called,
        )
        st = svc.status()
        self.assertEqual(
            {provider: st[provider] for provider in ("tencent_maps", "google_maps")},
            {
                "tencent_maps": {
                    "configured": True,
                    "key_configured": False,
                    "direct_url_enabled": True,
                    "auth_state": "READY_DIRECT_URL",
                },
                "google_maps": {
                    "configured": True,
                    "key_configured": False,
                    "direct_url_enabled": True,
                    "auth_state": "READY_DIRECT_URL",
                },
            },
        )

        # Default (require_api_key=False): direct_url mode with zero upstream calls and zero fake POIs
        cn_direct = svc.query(
            principal="alice",
            profile="default",
            session_id="s-1",
            message_id="m-direct-1",
            request_key="rk-cn-direct",
            query_type="search_poi",
            destination="北京国贸",
        )
        self.assertEqual(cn_direct["routed_provider"], "tencent_maps")
        self.assertEqual(cn_direct["destination_region"], "cn_mainland")
        self.assertEqual(cn_direct["status"], "READY")
        self.assertEqual(cn_direct["auth_state"], "READY_DIRECT_URL")
        self.assertEqual(cn_direct["render_mode"], "direct_url")
        self.assertTrue(cn_direct["map_url"].startswith("https://map.qq.com/"))
        self.assertTrue(cn_direct["embed_url"].startswith("https://map.qq.com/"))
        self.assertEqual(cn_direct["deep_link"], cn_direct["map_url"])
        self.assertEqual(cn_direct["items"], [])
        self.assertIsNone(cn_direct["route"])
        self.assertEqual(cn_direct["error_code"], "")
        self.assertFalse(cn_direct["deduplicated"])

        for overseas_dest, rk in [("London Heathrow", "rk-gl-direct"), ("香港中环", "rk-hk-direct"), ("Taipei 101", "rk-tw-direct")]:
            overseas_direct = svc.query(
                principal="alice",
                profile="default",
                session_id="s-1",
                message_id=f"m-{rk}",
                request_key=rk,
                query_type="route_plan",
                destination=overseas_dest,
                origin="Central Station",
            )
            self.assertEqual(overseas_direct["routed_provider"], "google_maps")
            self.assertEqual(overseas_direct["destination_region"], "overseas")
            self.assertEqual(overseas_direct["status"], "READY")
            self.assertEqual(overseas_direct["auth_state"], "READY_DIRECT_URL")
            self.assertEqual(overseas_direct["render_mode"], "direct_url")
            self.assertTrue(overseas_direct["map_url"].startswith("https://www.google.com/maps/"))
            self.assertTrue(overseas_direct["embed_url"].startswith("https://maps.google.com/maps?"))
            self.assertIn("output=embed", overseas_direct["embed_url"])
            self.assertEqual(overseas_direct["items"], [])
            self.assertIsNone(overseas_direct["route"])
            self.assertEqual(overseas_direct["error_code"], "")

        # Strict require_api_key=True preserves fail-closed WAIT_AUTH behavior
        cn_res = svc.query(
            principal="alice",
            profile="default",
            session_id="s-1",
            message_id="m-1",
            request_key="rk-cn-wait",
            query_type="search_poi",
            destination="北京国贸",
            require_api_key=True,
        )
        self.assertEqual(cn_res["routed_provider"], "tencent_maps")
        self.assertEqual(cn_res["destination_region"], "cn_mainland")
        self.assertEqual(cn_res["auth_state"], "WAIT_AUTH")
        self.assertEqual(cn_res["status"], "WAIT_AUTH")
        self.assertEqual(cn_res["items"], [])
        self.assertIsNone(cn_res["route"])
        self.assertEqual(cn_res["error_code"], "MAP_API_KEY_MISSING")
        self.assertTrue(cn_res["deep_link"].startswith("https://map.qq.com/"))
        self.assertFalse(cn_res["deduplicated"])

        overseas_res = svc.query(
            principal="alice",
            profile="default",
            session_id="s-1",
            message_id="m-2",
            request_key="rk-gl-wait",
            query_type="route_plan",
            destination="London Heathrow",
            origin="Paddington Station",
            require_api_key=True,
        )
        self.assertEqual(overseas_res["routed_provider"], "google_maps")
        self.assertEqual(overseas_res["destination_region"], "overseas")
        self.assertEqual(overseas_res["auth_state"], "WAIT_AUTH")
        self.assertEqual(overseas_res["status"], "WAIT_AUTH")
        self.assertEqual(overseas_res["items"], [])
        self.assertIsNone(overseas_res["route"])
        self.assertEqual(overseas_res["error_code"], "MAP_API_KEY_MISSING")
        self.assertTrue(overseas_res["deep_link"].startswith("https://www.google.com/maps/"))
        self.assertEqual(len(http_calls), 0)

    def test_real_upstream_shapes_wal_persistence_cold_restart_replay_and_isolation(self):
        tencent_secret = "tc-secret-key-do-not-leak"
        google_secret = "gg-secret-key-do-not-leak"
        upstream_calls = []

        def fake_http(method, url, headers=None, body=None, timeout=10.0):
            upstream_calls.append((method, url, dict(headers or {}), body))
            if "apis.map.qq.com/ws/place/v1/search" in url:
                self.assertIn(tencent_secret, url)
                return 200, json.dumps({
                    "status": 0,
                    "message": "ok",
                    "data": [
                        {
                            "id": "poi-tc-1",
                            "title": "中国国际贸易中心",
                            "address": "北京市朝阳区建国门外大街1号",
                            "category": "商务楼宇",
                            "location": {"lat": 39.9087, "lng": 116.4585},
                            "_distance": 120,
                        }
                    ],
                }).encode("utf-8")
            if "apis.map.qq.com/ws/direction/v1/driving" in url:
                return 200, json.dumps({
                    "status": 0,
                    "result": {
                        "routes": [
                            {
                                "mode": "DRIVING",
                                "distance": 6400,
                                "duration": 18,
                                "steps": [{"instruction": "沿长安街向东行驶", "distance": 2100, "duration": 6}],
                            }
                        ]
                    },
                }).encode("utf-8")
            if "places.googleapis.com/v1/places:searchText" in url:
                self.assertEqual((headers or {}).get("X-Goog-Api-Key"), google_secret)
                return 200, json.dumps({
                    "places": [
                        {
                            "id": "ChIJ_tokyo_station",
                            "displayName": {"text": "Tokyo Station"},
                            "formattedAddress": "1 Chome Marunouchi, Chiyoda City, Tokyo",
                            "location": {"latitude": 35.6812, "longitude": 139.7671},
                            "rating": 4.4,
                            "googleMapsUri": "https://maps.google.com/?cid=12345",
                        }
                    ]
                }).encode("utf-8")
            if "routes.googleapis.com/directions/v2:computeRoutes" in url:
                return 200, json.dumps({
                    "routes": [
                        {
                            "distanceMeters": 24500,
                            "duration": "1800s",
                            "description": "M4",
                            "legs": [
                                {
                                    "steps": [
                                        {
                                            "navigationInstruction": {"instructions": "Head west on A40"},
                                            "distanceMeters": 1200,
                                            "staticDuration": "90s",
                                        }
                                    ]
                                }
                            ],
                        }
                    ]
                }).encode("utf-8")
            raise AssertionError(f"Unexpected upstream URL: {url}")

        svc = MapsRoutingService(
            state_db_path=self.db_path,
            tencent_key_provider=lambda: tencent_secret,
            google_key_provider=lambda: google_secret,
            http_client=fake_http,
        )

        st = svc.status()
        self.assertEqual(
            st["tencent_maps"],
            {
                "configured": True,
                "key_configured": True,
                "direct_url_enabled": True,
                "auth_state": "READY",
            },
        )
        self.assertEqual(
            st["google_maps"],
            {
                "configured": True,
                "key_configured": True,
                "direct_url_enabled": True,
                "auth_state": "READY",
            },
        )
        self.assertNotIn(tencent_secret, json.dumps(st))
        self.assertNotIn(google_secret, json.dumps(st))

        # 1. CN mainland POI search -> Tencent LBS
        tc_poi = svc.query(
            principal="alice",
            profile="private",
            session_id="sess-1",
            message_id="msg-1",
            request_key="rk-tc-poi-1",
            query_type="search_poi",
            destination="北京国贸",
        )
        self.assertEqual(tc_poi["routed_provider"], "tencent_maps")
        self.assertEqual(tc_poi["auth_state"], "READY")
        self.assertFalse(tc_poi["deduplicated"])
        self.assertEqual(len(tc_poi["items"]), 1)
        self.assertEqual(tc_poi["items"][0]["name"], "中国国际贸易中心")
        self.assertNotIn(tencent_secret, json.dumps(tc_poi))

        # 2. Overseas route plan -> Google Routes API
        gg_route = svc.query(
            principal="alice",
            profile="private",
            session_id="sess-1",
            message_id="msg-2",
            request_key="rk-gg-route-1",
            query_type="route_plan",
            destination="London Heathrow",
            origin="Paddington Station",
        )
        self.assertEqual(gg_route["routed_provider"], "google_maps")
        self.assertEqual(gg_route["auth_state"], "READY")
        self.assertIsNotNone(gg_route["route"])
        self.assertEqual(gg_route["route"]["distance_m"], 24500)
        self.assertEqual(gg_route["route"]["duration_s"], 1800)
        self.assertNotIn(google_secret, json.dumps(gg_route))

        # 3. Overseas POI search -> Google Places API
        gg_poi = svc.query(
            principal="alice",
            profile="private",
            session_id="sess-1",
            message_id="msg-3",
            request_key="rk-gg-poi-1",
            query_type="search_poi",
            destination="东京站",
        )
        self.assertEqual(gg_poi["routed_provider"], "google_maps")
        self.assertEqual(gg_poi["items"][0]["name"], "Tokyo Station")
        self.assertEqual(len(upstream_calls), 3)

        # Verify WAL mode and zero secret persistence in SQLite
        with sqlite3.connect(str(self.db_path)) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
        raw_db_text = self.db_path.read_bytes().decode("utf-8", errors="ignore")
        self.assertNotIn(tencent_secret, raw_db_text)
        self.assertNotIn(google_secret, raw_db_text)

        # 4. Cold restart: new instance with forbidden http_client
        def no_upstream(*args, **kwargs):
            raise AssertionError("Cold restart readback/replay must not call upstream HTTP")

        restarted = MapsRoutingService(
            state_db_path=self.db_path,
            tencent_key_provider=lambda: tencent_secret,
            google_key_provider=lambda: google_secret,
            http_client=no_upstream,
        )

        rb = restarted.get_result("alice", "private", tc_poi["result_id"])
        self.assertIsNotNone(rb)
        self.assertEqual(rb["result_id"], tc_poi["result_id"])
        self.assertEqual(rb["items"][0]["name"], "中国国际贸易中心")

        # Cross-principal & cross-profile isolation
        self.assertIsNone(restarted.get_result("bob", "private", tc_poi["result_id"]))
        self.assertIsNone(restarted.get_result("alice", "work", tc_poi["result_id"]))

        # Replay with same request_key returns deduplicated=True and 0 duplicate HTTP calls
        replay = restarted.query(
            principal="alice",
            profile="private",
            session_id="sess-1",
            message_id="msg-1",
            request_key="rk-tc-poi-1",
            query_type="search_poi",
            destination="北京国贸",
        )
        self.assertTrue(replay["deduplicated"])
        self.assertEqual(replay["result_id"], tc_poi["result_id"])
        self.assertEqual(replay["items"], tc_poi["items"])
        self.assertEqual(len(upstream_calls), 3)

    def test_regional_transit_subway_and_native_preview(self):
        calls = []

        def upstream(method, url, headers=None, body=None, timeout=10.0):
            parsed = urlsplit(url)
            params = parse_qs(parsed.query)
            calls.append(parsed.path)
            if parsed.path == "/ws/geocoder/v1/":
                location = ({"lat": 39.90, "lng": 116.39} if params["address"] == ["北京站"]
                            else {"lat": 39.91, "lng": 116.41})
                return {"status": 0, "result": {"location": location}}
            if parsed.path == "/ws/direction/v1/transit/":
                self.assertEqual(params["from"], ["39.9,116.39"])
                self.assertEqual(params["to"], ["39.91,116.41"])
                self.assertEqual(params["policy"], ["SUBWAY_FIRST"])
                return {"status": 0, "result": {"routes": [{
                    "distance": 3000, "duration": 12.5, "steps": [{
                        "mode": "TRANSIT", "lines": [{"title": "地铁2号线", "vehicle": "SUBWAY"}],
                    }],
                }]}}
            self.assertEqual(parsed.netloc, "routes.googleapis.com")
            self.assertEqual(json.loads(body)["travelMode"], "TRANSIT")
            self.assertEqual(json.loads(body)["transitPreferences"], {"allowedTravelModes": ["SUBWAY"]})
            self.assertIn("transitDetails", headers["X-Goog-FieldMask"])
            return {"routes": [{
                "distanceMeters": 1200, "duration": "300s", "legs": [{"steps": [{
                    "transitDetails": {"transitLine": {"nameShort": "B", "vehicle": {"type": "SUBWAY"}}},
                }]}],
            }]}

        keys = {"TENCENT_MAPS_KEY": "tencent-test", "GOOGLE_MAPS_API_KEY": "google-test"}
        svc = MapsRoutingService(state_db_path=self.db_path, credential_provider=keys.get, http_client=upstream)
        request = dict(principal="alice", profile="default", session_id="s", message_id=None, query_type="route_plan")
        mainland = svc.query(**request, request_key="cn", origin="北京站", destination="北京国贸",
                             client_platform="ios", travel_mode="subway")
        self.assertEqual(mainland["routed_provider"], "tencent_maps")
        self.assertEqual(mainland["native_preview_provider"], "apple_maps")
        self.assertEqual(mainland["route"]["duration_s"], 750)
        self.assertEqual(mainland["route"]["steps"][0]["transit_line"], "地铁2号线")
        cn_link = urlsplit(mainland["map_url"])
        self.assertEqual(cn_link.netloc, "map.qq.com")
        self.assertEqual(parse_qs(cn_link.query)["type"], ["bus"])

        for dest in ("Hong Kong Central", "Macau", "Taipei 101", "Paris Gare du Nord"):
            with self.subTest(destination=dest):
                overseas = svc.query(**request, request_key=dest, origin="Central Station", destination=dest,
                                     client_platform="macos", preferred_provider="apple_maps", travel_mode="subway")
                self.assertEqual(overseas["destination_region"], "overseas")
                self.assertEqual(overseas["routed_provider"], "google_maps")
                self.assertEqual(overseas["native_preview_provider"], "apple_maps")
                self.assertEqual(overseas["route"]["steps"][0]["vehicle_type"], "SUBWAY")
                self.assertTrue(overseas["map_url"].startswith("https://maps.google.com/?dirflg=r"))
        self.assertEqual(calls.count("/ws/direction/v1/transit/"), 1)
        self.assertEqual(calls.count("/directions/v2:computeRoutes"), 4)

    def test_link_only_apple_preference_and_route_modes(self):
        calls = []
        svc = MapsRoutingService(state_db_path=self.db_path, credential_provider=lambda _: None,
                                 http_client=lambda *args, **kwargs: calls.append(args))
        common = dict(principal="alice", profile="default", session_id="s", message_id=None,
                      query_type="route_plan", origin="Victoria Station", destination="London Heathrow")
        for mode in ("transit", "walking", "bicycling"):
            with self.subTest(mode=mode):
                result = svc.query(**common, request_key=mode, client_platform="android", travel_mode=mode)
                self.assertEqual(result["status"], "READY")
                self.assertNotIn("native_preview_provider", result)
                self.assertIsNone(result["route"])
                params = parse_qs(urlsplit(result["map_url"]).query)
                self.assertEqual(params["dirflg" if mode == "transit" else "travelmode"],
                                 ["r" if mode == "transit" else mode])
        apple = svc.query(**common, request_key="apple", client_platform="ios", preferred_provider="apple_maps",
                          travel_mode="walking")
        self.assertEqual(apple["routed_provider"], "apple_maps")
        self.assertEqual(apple["regional_map_provider"], "google_maps")
        self.assertTrue(apple["regional_map_url"].startswith("https://www.google.com/maps/dir/"))
        self.assertEqual(apple["render_mode"], "native_mapkit")
        self.assertEqual(parse_qs(urlsplit(apple["map_url"]).query)["dirflg"], ["w"])
        replay = svc.query(**common, request_key="apple", client_platform="ios", preferred_provider="apple_maps",
                           travel_mode="walking")
        self.assertEqual(replay, {**apple, "deduplicated": True})
        with self.assertRaisesRegex(ValueError, "request_key_conflict"):
            svc.query(**common, request_key="apple", client_platform="ios", preferred_provider="apple_maps")
        with self.assertRaisesRegex(ValueError, "unsupported_client_platform"):
            svc.query(**common, request_key="invalid", client_platform="desktop")
        self.assertEqual(calls, [])

    def test_amap_requires_commercial_license_and_key(self):
        seen = []

        def upstream(method, url, headers=None, body=None, timeout=10.0):
            parsed = urlsplit(url)
            params = parse_qs(parsed.query)
            seen.append(parsed.path)
            self.assertEqual(parsed.netloc, "restapi.amap.com")
            self.assertEqual(params["key"], ["amap-test"])
            if parsed.path == "/v3/geocode/geo":
                return {"status": "1", "geocodes": [{"location": "116.40,39.90", "citycode": "010"}]}
            self.assertEqual(parsed.path, "/v3/direction/transit/integrated")
            self.assertEqual(params["city"], ["010"])
            self.assertEqual(params["origin"], ["116.40,39.90"])
            return {"status": "1", "route": {"transits": [{
                "distance": "4000", "duration": "600",
                "segments": [{"bus": {"buslines": [{"name": "地铁1号线", "type": "地铁线路"}]}}],
            }]}}

        creds = {"AMAP_MAPS_KEY": "amap-test"}
        svc = MapsRoutingService(state_db_path=self.db_path, credential_provider=creds.get, http_client=upstream)
        route = dict(principal="alice", profile="default", session_id="s", message_id=None,
                     query_type="route_plan", origin="北京站", destination="北京国贸", preferred_provider="amap",
                     travel_mode="subway")
        key_only = svc.query(**route, request_key="key-only")
        creds.update(AMAP_COMMERCIAL_LICENSE="true", AMAP_MAPS_KEY="")
        license_only = svc.query(**route, request_key="license-only")
        for blocked in (key_only, license_only):
            self.assertEqual(blocked["status"], "WAIT_COMMERCIAL")
            self.assertEqual(blocked["map_url"], "")
            self.assertEqual(blocked["embed_url"], "")
            self.assertIsNone(blocked["route"])
        self.assertEqual(seen, [])
        creds["AMAP_MAPS_KEY"] = "amap-test"
        result = svc.query(**route, request_key="licensed")
        self.assertEqual(result["routed_provider"], "amap")
        self.assertEqual(result["route"]["duration_s"], 600)
        self.assertIn("mode=bus", result["map_url"])
        self.assertNotIn(creds["AMAP_MAPS_KEY"], json.dumps(result))
        self.assertEqual(seen, ["/v3/geocode/geo", "/v3/geocode/geo", "/v3/direction/transit/integrated"])

    def test_weather_waits_without_credentials_and_replays_observed_weather(self):
        rejected = False

        def upstream(method, url, headers=None, body=None, timeout=10.0):
            self.assertTrue(url.startswith("https://weather.googleapis.com/v1/currentConditions:lookup?"))
            self.assertEqual(parse_qs(urlsplit(url).query)["location.latitude"], ["35.68"])
            if rejected:
                return 403, {}
            return {"temperature": {"degrees": 0}, "weatherCondition": {"type": "CLEAR"}}

        creds = {}
        svc = MapsRoutingService(state_db_path=self.db_path, credential_provider=creds.get, http_client=upstream)
        request = dict(principal="alice", profile="default", session_id="s", message_id=None,
                       query_type="weather_now", destination="Tokyo", lat=35.68, lng=139.76)
        wait = svc.query(**request, request_key="missing")
        self.assertEqual(wait["status"], WAIT_WEATHER_CREDENTIALS)
        self.assertIsNone(wait["routed_provider"])
        self.assertEqual(wait["items"], [])
        self.assertIsNone(wait["weather"]["current"])
        creds["GOOGLE_WEATHER_API_KEY"] = "weather-test"
        ready = svc.query(**request, request_key="current")
        self.assertEqual(ready["weather"]["provider"], "google_maps")
        self.assertEqual(ready["items"][0]["temperature"], 0)
        self.assertEqual(ready["weather"]["hourly"], [])
        self.assertEqual(ready, svc.get_result("alice", "default", ready["result_id"]))
        rejected = True
        invalid = svc.query(**request, request_key="rejected")
        self.assertEqual(invalid["status"], WAIT_WEATHER_CREDENTIALS)
        self.assertEqual(invalid["items"], [])

    def test_old_default_request_replays_after_schema_upgrade(self):
        request = dict(principal="alice", profile="default", session_id="s", message_id=None,
                       request_key="old", query_type="search_poi", destination="London Bridge")
        svc = MapsRoutingService(state_db_path=self.db_path, credential_provider=lambda _: None)
        original = svc.query(**request)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("ALTER TABLE map_query_results DROP COLUMN routing_details_json")
        upgraded = MapsRoutingService(state_db_path=self.db_path, credential_provider=lambda _: None)
        replay = upgraded.query(**request)
        self.assertTrue(replay["deduplicated"])
        self.assertEqual(replay["result_id"], original["result_id"])
        self.assertEqual(replay["client_platform"], "web")
        self.assertEqual(replay["routed_provider"], "google_maps")
        self.assertEqual(replay["map_url"], original["map_url"])

    def test_native_service_registry_has_tencent_maps_vertical_contract(self):
        self.assertIn("tencent_maps", VERTICAL_ACTION_CONTRACTS)
        contract = VERTICAL_ACTION_CONTRACTS["tencent_maps"]
        self.assertTrue(contract["auth_required"])
        self.assertEqual(contract["manual_fallback_url"], "mimi://settings/connections/tencent_maps")
        self.assertEqual(
            set(contract["actions"]),
            {"search_poi", "route_plan", "geocode", "weather_now"},
        )
        registry = NativeServiceRegistry()
        tools = registry.discover_tools("tencent_maps")
        self.assertEqual({t["action"] for t in tools["tools"]}, {"search_poi", "route_plan", "geocode", "weather_now"})


class MapsFeatureHttpLoopbackTests(unittest.TestCase):
    def test_loopback_auth_query_readback_isolation_and_no_secret_leak(self):
        tmp = tempfile.TemporaryDirectory(prefix="wp-map-http-")
        self.addCleanup(tmp.cleanup)
        secret_tc = "tc-http-secret-xyz"
        current_auth = {"authenticated": False}

        def fake_http(method, url, headers=None, body=None, timeout=10.0):
            return 200, json.dumps({
                "status": 0,
                "data": [
                    {
                        "id": "sz-1",
                        "title": "腾讯滨海大厦",
                        "address": "深圳市南山区海天二路33号",
                        "location": {"lat": 22.5228, "lng": 113.9344},
                    }
                ],
            }).encode("utf-8")

        router = MapsRoutingService(
            state_db_path=Path(tmp.name) / "maps_state.sqlite3",
            tencent_key_provider=lambda: secret_tc,
            google_key_provider=lambda: "",
            http_client=fake_http,
        )
        app = App(services={"v18_state_root": tmp.name, "maps_router": router})
        app.set_auth_provider(lambda _req: dict(current_auth))
        register_maps(app)

        server = create_server(app, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=3)))
        base = f"http://127.0.0.1:{server.server_port}"

        # 1. Unauthenticated requests denied
        st_code, _ = _http_json(f"{base}/api/features/maps/status")
        self.assertEqual(st_code, 401)
        q_code, _ = _http_json(
            f"{base}/api/features/maps/query",
            method="POST",
            body={"request_key": "rk-1", "query_type": "search_poi", "destination": "深圳南山"},
        )
        self.assertEqual(q_code, 401)
        r_code, _ = _http_json(f"{base}/api/features/maps/results/map-nonexistent")
        self.assertEqual(r_code, 401)

        # 2. Authenticated as alice
        current_auth.update({"authenticated": True, "principal": "alice", "profile": "default"})
        st_code, st_body = _http_json(f"{base}/api/features/maps/status")
        self.assertEqual(st_code, 200)
        self.assertEqual(st_body["tencent_maps"]["auth_state"], "READY")
        self.assertTrue(st_body["tencent_maps"]["key_configured"])
        self.assertEqual(st_body["google_maps"]["auth_state"], "READY_DIRECT_URL")
        self.assertFalse(st_body["google_maps"]["key_configured"])
        self.assertTrue(st_body["google_maps"]["direct_url_enabled"])
        self.assertNotIn(secret_tc, json.dumps(st_body))

        # Spoofed principal field rejected
        bad_code, _ = _http_json(
            f"{base}/api/features/maps/query",
            method="POST",
            body={
                "principal": "mallory",
                "request_key": "rk-spoof",
                "query_type": "search_poi",
                "destination": "深圳南山",
            },
        )
        self.assertEqual(bad_code, 400)

        q_code, q_body = _http_json(
            f"{base}/api/features/maps/query",
            method="POST",
            body={
                "session_id": "s-http-1",
                "message_id": "m-http-1",
                "request_key": "rk-http-1",
                "client_platform": "macos",
                "preferred_provider": "auto",
                "travel_mode": "walking",
                "query_type": "search_poi",
                "destination": "深圳南山",
            },
        )
        self.assertEqual(q_code, 200)
        self.assertEqual(q_body["routed_provider"], "tencent_maps")
        self.assertEqual(q_body["native_preview_provider"], "apple_maps")
        self.assertEqual(q_body["travel_mode"], "walking")
        self.assertEqual(q_body["items"][0]["name"], "腾讯滨海大厦")
        self.assertNotIn(secret_tc, json.dumps(q_body))

        # Readback by result_id
        r_code, r_body = _http_json(f"{base}/api/features/maps/results/{q_body['result_id']}")
        self.assertEqual(r_code, 200)
        self.assertEqual(r_body, q_body)
        self.assertNotIn(secret_tc, json.dumps(r_body))

        # 3. Cross-principal isolation: bob gets 404
        current_auth.update({"authenticated": True, "principal": "bob", "profile": "default"})
        iso_code, _ = _http_json(f"{base}/api/features/maps/results/{q_body['result_id']}")
        self.assertEqual(iso_code, 404)

    def test_browser_runtime_map_preview_ssrf_allowlist_and_live_capture(self):
        current_auth = {"authenticated": False}
        app = App()
        app.set_auth_provider(lambda _req: dict(current_auth))
        register_browser_runtime(app)

        server = create_server(app, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=3)))
        base = f"http://127.0.0.1:{server.server_port}"

        # 1. Unauthenticated denied
        unauth_code, _ = _http_json(
            f"{base}/api/features/browser_runtime/map-preview",
            method="POST",
            body={"url": "https://map.qq.com/?type=search&word=Beijing"},
        )
        self.assertEqual(unauth_code, 401)

        current_auth.update({
            "authenticated": True,
            "principal": "alice",
            "profile": "default",
            "allowed_sessions": ["sess-map-1"],
        })

        # 2. SSRF & disallowed targets rejected with HTTP 400
        disallowed_urls = [
            "http://map.qq.com/?type=search&word=Beijing",
            "https://localhost/maps",
            "https://127.0.0.1/maps",
            "https://169.254.169.254/latest/meta-data/",
            "https://evil.com/maps",
            "https://map.qq.com.evil.com/?type=search&word=x",
            "https://user:pass@map.qq.com/?type=search&word=x",
            "https://www.google.com/search?q=tokyo",
            "https://map.qq.com:8443/?type=search&word=x",
            "javascript:alert(1)",
        ]
        for bad_url in disallowed_urls:
            with self.subTest(bad_url=bad_url):
                code, body = _http_json(
                    f"{base}/api/features/browser_runtime/map-preview",
                    method="POST",
                    body={"url": bad_url},
                )
                self.assertEqual(code, 400)
                self.assertEqual(body["error"]["code"], "BROWSER_BAD_REQUEST")

        # 3. Allowlist accepted cleanly when no browser backend is attached (no 500 crash)
        for allowed_url, expected_provider, secret in [
            ("https://map.qq.com/?type=search&word=Beijing&key=SECRET_TC", "tencent_maps", "SECRET_TC"),
            ("https://apis.map.qq.com/ws/place/v1/search?keyword=Beijing&key=SECRET_TC", "tencent_maps", "SECRET_TC"),
            ("https://m.map.qq.com/?type=search&word=Beijing&token=SECRET_TC", "tencent_maps", "SECRET_TC"),
            ("https://www.google.com/maps/search/?api=1&query=Tokyo&api_key=SECRET_GG", "google_maps", "SECRET_GG"),
            ("https://maps.google.com/maps?q=Tokyo&output=embed&token=SECRET_TK", "google_maps", "SECRET_TK"),
            ("https://maps.google.co.uk/maps?q=London&token=SECRET_TK", "google_maps", "SECRET_TK"),
            ("https://www.google.co.uk/maps/dir/?api=1&destination=London&api_key=SECRET_GG", "google_maps", "SECRET_GG"),
        ]:
            with self.subTest(allowed_url=allowed_url):
                code, body = _http_json(
                    f"{base}/api/features/browser_runtime/map-preview",
                    method="POST",
                    body={"url": allowed_url},
                )
                self.assertEqual(code, 200)
                self.assertFalse(body["ok"])
                self.assertEqual(body["error"], "browser_preview_unavailable")
                self.assertEqual(body["provider"], expected_provider)
                self.assertNotIn(secret, json.dumps(body))

        # Non-map Google hosts rejected with HTTP 400
        for rejected_google in (
            "https://accounts.google.com/ServiceLogin",
            "https://consent.google.com/m?continue=https://www.google.com/maps",
        ):
            with self.subTest(rejected_google=rejected_google):
                code, body = _http_json(
                    f"{base}/api/features/browser_runtime/map-preview",
                    method="POST",
                    body={"url": rejected_google},
                )
                self.assertEqual(code, 400)
                self.assertEqual(body["error"]["code"], "BROWSER_BAD_REQUEST")

        # 4. Live frame capture via attached browser_runtime backend (exec_browser_action)
        png_1x1 = (
            b"\x89PNG\r\n\x1a\n"
            b"\x00\x00\x00\rIHDR"
            + struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
            + b"\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        png_b64 = base64.b64encode(png_1x1).decode("ascii")

        class FakeBrowserBackend:
            def __init__(self):
                self.nav_url = None
                self.redirect_url = None

            def exec_browser_action(self, principal, profile, session_id, operation, payload):
                if operation == "navigate":
                    self.nav_url = payload["url"]
                    return {"outcome": "success"}, {"url": self.redirect_url or payload["url"]}
                if operation == "screenshot":
                    return {"outcome": "success"}, {
                        "mime_type": "image/png",
                        "data_base64": png_b64,
                        "viewport": {"width": 1, "height": 1},
                    }
                raise AssertionError(f"Unexpected op: {operation}")

        backend = FakeBrowserBackend()
        app.services["browser_runtime"] = backend

        ok_code, ok_body = _http_json(
            f"{base}/api/features/browser_runtime/map-preview",
            method="POST",
            body={"url": "https://map.qq.com/?type=search&word=Beijing&key=STRIP_ME"},
        )
        self.assertEqual(ok_code, 200)
        self.assertTrue(ok_body["ok"])
        self.assertEqual(ok_body["provider"], "tencent_maps")
        self.assertEqual(ok_body["final_url"], "https://map.qq.com/?type=search&word=Beijing")
        self.assertEqual(ok_body["frame"]["mime"], "image/png")
        self.assertEqual(ok_body["frame"]["data_base64"], png_b64)
        self.assertEqual(ok_body["width"], 1)
        self.assertEqual(ok_body["height"], 1)
        self.assertNotIn("STRIP_ME", backend.nav_url)

        # 5. Redirect off-allowlist refused with HTTP 400
        backend.redirect_url = "https://evil.com/phishing"
        redir_code, redir_body = _http_json(
            f"{base}/api/features/browser_runtime/map-preview",
            method="POST",
            body={"url": "https://www.google.com/maps/search/?api=1&query=Tokyo"},
        )
        self.assertEqual(redir_code, 400)
        self.assertEqual(redir_body["error"]["code"], "BROWSER_BAD_REQUEST")

        # 6. /api/features/browser_runtime/navigate validates auth, session & SSRF, and navigates valid URLs
        backend.redirect_url = None
        current_auth["authenticated"] = False
        unauth_nav_code, _ = _http_json(
            f"{base}/api/features/browser_runtime/navigate",
            method="POST",
            body={"session_id": "sess-map-1", "url": "https://map.qq.com/?type=search&word=Beijing"},
        )
        self.assertEqual(unauth_nav_code, 401)

        current_auth.update({
            "authenticated": True,
            "principal": "alice",
            "profile": "default",
            "allowed_sessions": ["sess-map-1"],
        })
        denied_nav_code, denied_nav_body = _http_json(
            f"{base}/api/features/browser_runtime/navigate",
            method="POST",
            body={"session_id": "sess-other", "url": "https://map.qq.com/?type=search&word=Beijing"},
        )
        self.assertEqual(denied_nav_code, 403)
        self.assertEqual(denied_nav_body["error"]["code"], "BROWSER_DENIED")

        for bad_nav in ("http://127.0.0.1:8080/", "http://localhost/status", "file:///etc/passwd", "javascript:alert(1)"):
            with self.subTest(bad_nav=bad_nav):
                bad_nav_code, bad_nav_body = _http_json(
                    f"{base}/api/features/browser_runtime/navigate",
                    method="POST",
                    body={"session_id": "sess-map-1", "url": bad_nav},
                )
                self.assertEqual(bad_nav_code, 400)
                self.assertEqual(bad_nav_body["error"]["code"], "BROWSER_BAD_REQUEST")

        ok_nav_code, ok_nav_body = _http_json(
            f"{base}/api/features/browser_runtime/navigate",
            method="POST",
            body={"session_id": "sess-map-1", "url": "https://map.qq.com/?type=search&word=Beijing"},
        )
        self.assertEqual(ok_nav_code, 200)
        self.assertTrue(ok_nav_body["ok"])
        self.assertEqual(ok_nav_body["session_id"], "sess-map-1")
        self.assertEqual(ok_nav_body["url"], "https://map.qq.com/?type=search&word=Beijing")
        self.assertEqual(backend.nav_url, "https://map.qq.com/?type=search&word=Beijing")

        # 7. /api/features/browser_runtime/input accepts type_text & scroll validation and maps WPE_OPERATION_UNSUPPORTED to 400
        class InputProxy:
            def __init__(self):
                self.events = []

            def call(self, op, body, _auth):
                if op == "input":
                    self.events.append(body)
                    if body.get("kind") == "key" and body.get("key") == "BadKey":
                        err = RuntimeError("unsupported key")
                        err.status = 400
                        err.code = "WPE_OPERATION_UNSUPPORTED"
                        raise err
                return {
                    "version": "browser-ui/1",
                    "handle": body["handle"],
                    "generation": body["generation"],
                    "control": "self",
                    "status": "confirmed",
                    "viewport": {"width": 960, "height": 540},
                }

        input_proxy = InputProxy()
        app.services["browser_runtime"] = input_proxy
        tt_code, _ = _http_json(
            f"{base}/api/features/browser_runtime/input",
            method="POST",
            body={"handle": "h1", "generation": 1, "kind": "type_text", "text": "北京国贸"},
        )
        self.assertEqual(tt_code, 200)
        sc_code, _ = _http_json(
            f"{base}/api/features/browser_runtime/input",
            method="POST",
            body={"handle": "h1", "generation": 1, "kind": "scroll", "dx": 0, "dy": 120},
        )
        self.assertEqual(sc_code, 200)
        unsup_code, unsup_body = _http_json(
            f"{base}/api/features/browser_runtime/input",
            method="POST",
            body={"handle": "h1", "generation": 1, "kind": "key", "key": "BadKey"},
        )
        self.assertEqual(unsup_code, 400)
        self.assertEqual(unsup_body["error"]["code"], "WPE_OPERATION_UNSUPPORTED")
        bad_scroll_code, _ = _http_json(
            f"{base}/api/features/browser_runtime/input",
            method="POST",
            body={"handle": "h1", "generation": 1, "kind": "scroll", "dx": True, "dy": 0},
        )
        self.assertEqual(bad_scroll_code, 400)


if __name__ == "__main__":
    unittest.main()
