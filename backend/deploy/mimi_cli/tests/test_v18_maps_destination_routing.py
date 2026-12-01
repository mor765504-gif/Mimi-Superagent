"""Tests for WP-MAP Contract C1: Destination-aware Maps Routing, WAL SQLite & HTTP Loopback."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from deploy.mimi_cli.maps_routing import MapsRoutingService
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry, VERTICAL_ACTION_CONTRACTS
from frontend.server.app import App, create_server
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

    def test_missing_api_key_is_fail_closed_wait_auth_without_fake_pois(self):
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
            st,
            {
                "tencent_maps": {"configured": False, "auth_state": "WAIT_AUTH"},
                "google_maps": {"configured": False, "auth_state": "WAIT_AUTH"},
            },
        )

        cn_res = svc.query(
            principal="alice",
            profile="default",
            session_id="s-1",
            message_id="m-1",
            request_key="rk-cn-wait",
            query_type="search_poi",
            destination="北京国贸",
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
        self.assertEqual(st["tencent_maps"], {"configured": True, "auth_state": "READY"})
        self.assertEqual(st["google_maps"], {"configured": True, "auth_state": "READY"})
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
        self.assertEqual(st_body["google_maps"]["auth_state"], "WAIT_AUTH")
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
                "query_type": "search_poi",
                "destination": "深圳南山",
            },
        )
        self.assertEqual(q_code, 200)
        self.assertEqual(q_body["routed_provider"], "tencent_maps")
        self.assertEqual(q_body["items"][0]["name"], "腾讯滨海大厦")
        self.assertNotIn(secret_tc, json.dumps(q_body))

        # Readback by result_id
        r_code, r_body = _http_json(f"{base}/api/features/maps/results/{q_body['result_id']}")
        self.assertEqual(r_code, 200)
        self.assertEqual(r_body["result_id"], q_body["result_id"])
        self.assertNotIn(secret_tc, json.dumps(r_body))

        # 3. Cross-principal isolation: bob gets 404
        current_auth.update({"authenticated": True, "principal": "bob", "profile": "default"})
        iso_code, _ = _http_json(f"{base}/api/features/maps/results/{q_body['result_id']}")
        self.assertEqual(iso_code, 404)


if __name__ == "__main__":
    unittest.main()
