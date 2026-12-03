"""Tests for Unified Mimi Life Engine (Delivery, Shopping, Ride), PAY03/MGRS & UI26 Feature Routes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from deploy.mimi_cli.mimi_life import (
    CrossUserLifeIsolationError,
    LIFE_VERTICALS,
    MimiLifeError,
    MimiLifeService,
    OrganicSortIntegrityError,
)
from deploy.mimi_cli.payment_sandbox import (
    MGRSE3G12Violation,
    ServerAuthoritativeAmountMismatch,
)
from frontend.server.app import App, create_server
from frontend.server.features.mimi_life.feature import register as register_mimi_life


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


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class MimiLifeTestCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(
            os.environ,
            {key: val for key, val in os.environ.items() if not key.startswith("MIMI_LIFE_")},
            clear=True,
        ))


class MimiLifeUnitTests(MimiLifeTestCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        self.svc = MimiLifeService(state_db_path=":memory:", clock=self.clock, seed_sandbox_catalog=True)

    def tearDown(self):
        self.svc.close()

    def test_official_catalog_and_deferred_delivery(self):
        catalog = self.svc.list_adapters()
        entries = {item["adapter_id"]: item for item in catalog["adapters"]}
        self.assertIsNone(catalog["fallback_adapter"])
        self.assertTrue({"shopify_shop", "1688_utp", "didi_official_skill", "amap", "amap_ride",
                         "google_maps", "apple_maps"} <= entries.keys())
        self.assertEqual(entries["shopify_shop"]["mode"], "official_mcp")
        self.assertEqual(entries["1688_utp"]["auth_state"], "WAIT_COMMERCIAL_AUTH")
        self.assertEqual(entries["didi_official_skill"]["auth_state"], "WAIT_COMMERCIAL_AUTH")
        self.assertEqual(entries["amap_ride"]["auth_state"], "WAIT_COMMERCIAL_AUTH")
        self.assertEqual({k for k, item in entries.items() if item["vertical"] == "delivery"}, {
            "foodpanda", "grabfood", "uber_eats", "meituan_waimai", "taobao_shangou", "jd_waimai",
        })
        self.assertEqual(entries["meituan"]["vertical"], "local_life")
        self.assertNotEqual(entries["meituan"]["service_id"], entries["meituan_waimai"]["service_id"])
        approved_didi = MimiLifeService(
            state_db_path=":memory:", commercial_auth_provider=lambda adapter: adapter == "didi_official_skill",
        )
        self.addCleanup(approved_didi.close)
        self.assertEqual(approved_didi.get_adapter_status("didi_official_skill")["auth_state"], "WAIT_PLATFORM_AUTH")
        for forbidden in ("computer_use", "phone_agent", "browser_automation"):
            with self.assertRaisesRegex(MimiLifeError, "unknown_adapter"):
                self.svc.get_adapter_status(forbidden)
        for item in entries.values():
            self.assertIsNone(item["fallback"])
            self.assertFalse(item["automation_fallback_allowed"])
            if item["vertical"] == "delivery":
                self.assertEqual(item["auth_state"], "DEFERRED_OFFICIAL_API_PENDING")
                self.assertFalse(item["live_ready"])

    def test_region_filters_catalog_search_and_explicit_adapter(self):
        def ids(payload):
            return {item["adapter_id"] for item in payload["adapters"]}

        for location in ({"region": "CN"}, {"region": "mainland China"},
                         {"city": "Beijing"}, {"lat": 39.9, "lng": 116.4}):
            with self.subTest(location=location):
                result = self.svc.search_offers(**location)
                self.assertTrue({"didi_official_skill", "1688_utp", "amap"} <= ids(result))
                self.assertTrue({"google_maps", "shopify_shop", "grabfood"}.isdisjoint(ids(result)))
        for region in ("overseas", "international", "US", "HK", "KR"):
            with self.subTest(region=region):
                local = ids(self.svc.list_adapters(region=region))
                self.assertTrue({"shopify_shop", "google_maps", "apple_maps"} <= local)
                self.assertTrue({"didi_official_skill", "1688_utp", "meituan", "jd_waimai"}.isdisjoint(local))
                self.assertNotIn("grabfood", local)
        self.assertIn("grabfood", ids(self.svc.list_adapters(region="SG")))
        self.assertIn("foodpanda", ids(self.svc.list_adapters(region="HK")))
        self.assertIn("uber_eats", ids(self.svc.list_adapters(region="US")))
        self.assertEqual(self.svc.search_offers()["status"], "REGION_REQUIRED")
        self.assertEqual(self.svc.search_offers(region="ZZ")["adapters"], [])
        result = self.svc.search_offers(region="CN", adapter_id="shopify_shop")
        self.assertEqual(result["status"], "ADAPTER_UNAVAILABLE_IN_REGION")
        self.assertEqual(result["offers"], [])

    def test_production_search_waits_for_official_binding_and_never_seeds_offers(self):
        svc = MimiLifeService(state_db_path=":memory:")
        self.addCleanup(svc.close)
        result = svc.search_offers(region="US", vertical="shopping", query="keyboard")
        self.assertEqual(result["status"], "WAIT_PLATFORM_AUTH")
        self.assertEqual(result["offers"], [])
        self.assertIsNone(svc.get_offer("offer-shop-shopify-kbd"))
        delivery = svc.search_offers(region="CN", vertical="delivery", query="lunch")
        self.assertEqual(delivery["status"], "DEFERRED_OFFICIAL_API_PENDING")
        self.assertEqual(delivery["offers"], [])

    def test_shopify_search_calls_only_the_configured_official_mcp(self):
        svc = MimiLifeService(
            state_db_path=":memory:",
            base_url_provider=lambda adapter: "https://mcp.shop.com/" if adapter == "shopify_shop" else None,
        )
        self.addCleanup(svc.close)
        with patch("deploy.mimi_cli.mimi_life.HTTPSConnection") as transport:
            response = transport.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({
                "jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {
                    "products": [{"title": "Keyboard", "variants": [{
                        "id": "official-kbd", "seller": {"name": "Official merchant"},
                        "price": {"amount": 12900, "currency": "USD"},
                        "availability": {"available": True},
                    }]}],
                    "messages": [{"type": "warning", "content": "Availability is market-specific."}],
                }},
            }).encode()
            self.assertEqual(svc.search_offers(region="CN", vertical="shopping", query="keyboard")["offers"], [])
            transport.assert_not_called()
            with self.assertRaisesRegex(MimiLifeError, "sensitive_payment"):
                svc.search_offers(region="US", vertical="shopping", query="cvv=739")
            transport.assert_not_called()
            result = svc.search_offers(region="US", vertical="shopping", query="keyboard")
            args, kwargs = transport.return_value.request.call_args
            self.assertEqual(args[:2], ("POST", "/"))
            self.assertEqual(kwargs["headers"]["Mcp-Name"], "search_catalog")
            request = json.loads(kwargs["body"])
            self.assertEqual(request["params"]["arguments"]["catalog"]["context"]["address_country"], "US")
            transport.assert_called_once_with("mcp.shop.com", timeout=5)
            self.assertEqual(result["offers"][0]["adapter_id"], "shopify_shop")
            self.assertEqual(result["offers"][0]["catalog_mode"], "official_mcp")
            self.assertIsNone(result["offers"][0]["fallback"])
            self.assertFalse(result["adapters"][0]["live_ready"])
            self.assertEqual(result["warnings"], ["Availability is market-specific."])
            response.status = 302
            failed = svc.search_offers(region="US", vertical="shopping", query="keyboard")
            self.assertEqual(failed["status"], "UNVERIFIED")
            self.assertEqual(failed["offers"], [])

    def test_shopify_rejects_nonofficial_endpoint_and_requires_market(self):
        with patch("deploy.mimi_cli.mimi_life.HTTPSConnection") as transport:
            for endpoint, status in (
                ("https://mcp.shop.com.example.test", "WAIT_PLATFORM_AUTH"),
                ("https://mcp.shop.com", "COUNTRY_REQUIRED"),
            ):
                svc = MimiLifeService(state_db_path=":memory:", base_url_provider=lambda _: endpoint)
                self.addCleanup(svc.close)
                result = svc.search_offers(region="overseas", vertical="shopping", query="keyboard")
                self.assertEqual(result["status"], status)
                self.assertEqual(result["offers"], [])
            transport.assert_not_called()

    def test_organic_search_never_distorted_by_commission_and_compare_offers(self):
        # Insert two competing delivery offers: low commission has HIGHER organic relevance & lower net price
        self.svc.upsert_offer({
            "offer_id": "offer-organic-best",
            "vertical": "delivery",
            "adapter_id": "meituan_waimai",
            "region": "cn_mainland",
            "merchant_id": "m-best",
            "merchant_name": "Organic Kitchen",
            "title": "Matcha Bowl Special",
            "description": "Fresh salad bowl",
            "currency": "CNY",
            "base_price_minor": 3000,
            "discount_minor": 500,
            "coupon_code": "GREEN5",
            "coupon_discount_minor": 500,
            "delivery_or_service_fee_minor": 200,
            "eta_minutes": 20,
            "rating": 4.9,
            "relevance_score": 0.99,
            "commission_rate_bps": 0,
            "specs": {"cuisine": "Salad"},
        })
        self.svc.upsert_offer({
            "offer_id": "offer-high-commission",
            "vertical": "delivery",
            "adapter_id": "jd_waimai",
            "region": "cn_mainland",
            "merchant_id": "m-comm",
            "merchant_name": "High Commission Kitchen",
            "title": "Matcha Bowl Special Deluxe",
            "description": "Salad bowl",
            "currency": "CNY",
            "base_price_minor": 4500,
            "discount_minor": 200,
            "coupon_code": "BOWL1",
            "coupon_discount_minor": 100,
            "delivery_or_service_fee_minor": 400,
            "eta_minutes": 35,
            "rating": 4.4,
            "relevance_score": 0.70,
            "commission_rate_bps": 2500,  # 25% commission MUST NOT boost rank
            "specs": {"cuisine": "Salad"},
        })

        search_res = self.svc.search_offers(query="Matcha Bowl", vertical="delivery", region="CN", sort_by="organic")
        self.assertTrue(search_res["organic_sort_guaranteed"])
        self.assertFalse(search_res["commission_distorted"])
        self.assertIsNone(search_res["sole_map_choice"])
        ids = [o["offer_id"] for o in search_res["offers"]]
        self.assertEqual(ids[:2], ["offer-organic-best", "offer-high-commission"])

        # Commission-biased sorting is explicitly rejected
        with self.assertRaises(OrganicSortIntegrityError):
            self.svc.search_offers(query="Matcha", sort_by="commission")

        cmp_res = self.svc.compare_offers(["offer-high-commission", "offer-organic-best"])
        self.assertFalse(cmp_res["commission_distorted"])
        self.assertEqual(cmp_res["best_net_price_offer_id"], "offer-organic-best")
        self.assertEqual(cmp_res["best_savings_offer_id"], "offer-organic-best")
        self.assertEqual(cmp_res["fastest_eta_offer_id"], "offer-organic-best")

        # Unified search across all 3 verticals under one model
        all_res = self.svc.search_offers(region="CN", limit=50)
        present_verticals = {a["vertical"] for a in all_res["adapters"]}
        self.assertTrue(set(LIFE_VERTICALS) <= present_verticals)

    def test_live_checkout_never_uses_sandbox_even_with_credentials(self):
        svc = MimiLifeService(
            state_db_path=":memory:",
            credential_provider=lambda _: True,
            commercial_auth_provider=lambda _: True,
            seed_sandbox_catalog=True,
        )
        self.addCleanup(svc.close)
        scope = {"principal": "alice", "profile": "default"}
        for offer_id, expected in (
            ("offer-del-meituan-bento", "DEFERRED_OFFICIAL_API_PENDING"),
            ("offer-ride-didi-express", "DEFERRED_OFFICIAL_API_PENDING"),
            ("offer-shop-shopify-kbd", "DEFERRED_OFFICIAL_API_PENDING"),
        ):
            order = svc.create_order(offer_id=offer_id, execution_mode="live", **scope)
            self.assertEqual(order["status"], expected)
            self.assertIsNone(order["fallback"])
            self.assertFalse(order["live_executed"])
            self.assertIsNone(order["payment_order_id"])
            self.assertFalse(order["pay03_handoff"]["ready"])
            key = {**scope, "order_id": order["order_id"]}
            self.assertEqual(svc.get_tracking(**key)["readback_status"], "UNVERIFIED")
            self.assertEqual(svc.get_after_sales(**key)["refund_status"]["status"], "NOT_APPLICABLE")
            with self.assertRaisesRegex(MimiLifeError, expected):
                svc.cancel_order(**key)
            with self.assertRaises(MimiLifeError):
                svc.update_tracking(**key, advance=True)
            self.assertIsNone(svc.get_order(**key)["cancellation"])

    def test_legacy_live_sandbox_receipts_stay_unverified_after_reopen(self):
        with tempfile.TemporaryDirectory(prefix="mimi-life-legacy-") as td:
            path = Path(td) / "mimi_life.sqlite3"
            sandbox = MimiLifeService(state_db_path=path, seed_sandbox_catalog=True)
            user = {"principal": "alice", "profile": "default"}
            order = sandbox.create_order(offer_id="offer-shop-shopify-kbd", **user)
            sandbox.close()
            with sqlite3.connect(path) as conn:
                conn.execute(
                    """UPDATE life_orders SET execution_mode = 'live', adapter_id = 'shopify_shop_cli',
                       order_status = 'DELIVERED', fulfillment_status = 'DELIVERED',
                       platform_gate_status = 'READY', fallback_channel = 'computer_use'
                       WHERE order_id = ?""",
                    (order["order_id"],),
                )
                conn.execute(
                    "UPDATE catalog_offers SET adapter_id = 'shopify_shop_cli' WHERE offer_id = ?",
                    ("offer-shop-shopify-kbd",),
                )

            service = MimiLifeService(state_db_path=path)
            try:
                key = {**user, "order_id": order["order_id"]}
                fresh = service.get_order(**key)
                self.assertEqual(fresh["readback_status"], "UNVERIFIED")
                self.assertEqual(fresh["fulfillment_status"], "UNKNOWN")
                self.assertEqual(fresh["status"], "DEFERRED_OFFICIAL_API_PENDING")
                self.assertEqual(fresh["tracking_events"], [])
                self.assertEqual(fresh["refund_status"]["status"], "UNVERIFIED")
                self.assertIsNone(fresh["payment_order_id"])
                self.assertIsNone(fresh["takeover_nonce"])
                self.assertNotIn("computer_use", json.dumps(fresh))
                with self.assertRaises(MimiLifeError):
                    service.cancel_order(**key)
                with self.assertRaises(MimiLifeError):
                    service.update_tracking(**key, advance=True)
                self.assertIsNone(service.get_offer("offer-shop-shopify-kbd"))
                self.assertEqual(service.search_offers(region="US")["offers"], [])
            finally:
                service.close()

    def test_server_authoritative_cart_mgrs_gate_pay03_tracking_and_refund_on_cold_sqlite(self):
        with tempfile.TemporaryDirectory(prefix="mimi-life-test-") as td:
            db_path = Path(td) / "mimi_life.sqlite3"
            svc1 = MimiLifeService(state_db_path=db_path, clock=self.clock, seed_sandbox_catalog=True)
            try:
                # 1. Address book and mainland map routing
                addr = svc1.add_address(
                    principal="alice",
                    profile="default",
                    label="Office",
                    recipient_name="Alice",
                    contact_ref="user-ref-alice",
                    country_code="CN",
                    city="Beijing",
                    line1="Zhongguancun Ave 1",
                    lat=39.9834,
                    lng=116.3168,
                    is_default=True,
                )
                self.assertEqual(addr["map_provider"], "amap")
                self.assertIsNone(addr["apple_maps_url"])

                # Cross-user address isolation
                with self.assertRaises(Exception):
                    svc1.get_address(principal="bob", profile="default", address_id=addr["address_id"])

                # 2. Server-authoritative cart rejects tampered unit price
                with self.assertRaises(ServerAuthoritativeAmountMismatch):
                    svc1.add_to_cart(
                        principal="alice",
                        profile="default",
                        offer_id="offer-del-meituan-bento",
                        quantity=2,
                        claimed_unit_price_minor=1,
                    )

                cart = svc1.add_to_cart(
                    principal="alice",
                    profile="default",
                    offer_id="offer-del-meituan-bento",
                    quantity=2,
                )
                # (4200 - 600 - 500) * 2 + 400 fee = 3100 * 2 + 400 = 6600
                self.assertEqual(cart["total_minor"], 6600)

                quote = svc1.quote_cart(
                    principal="alice",
                    profile="default",
                    address_id=addr["address_id"],
                    payment_provider="alipay_ai_pay",
                )
                self.assertEqual(quote["server_total_minor"], 6600)
                self.assertEqual(quote["pay03_handoff"]["handoff_protocol"], "PAY03")
                self.assertTrue(quote["pay03_handoff"]["ready"])
                self.assertTrue(quote["pay03_handoff"]["model_self_approval_blocked"])

                # 3. MGRS blocks model self-approval on order creation
                with self.assertRaises(MGRSE3G12Violation):
                    svc1.create_order(
                        principal="alice",
                        profile="default",
                        address_id=addr["address_id"],
                        actor="model",
                    )
                with self.assertRaises(MGRSE3G12Violation):
                    svc1.create_order(
                        principal="alice",
                        profile="default",
                        address_id=addr["address_id"],
                        model_approved=True,
                    )

                order = svc1.create_order(
                    principal="alice",
                    profile="default",
                    address_id=addr["address_id"],
                    payment_provider="alipay_ai_pay",
                    execution_mode="sandbox",
                )
                self.assertEqual(order["total_minor"], 6600)
                self.assertEqual(order["order_status"], "TAKEOVER_PENDING")
                self.assertEqual(order["fulfillment_status"], "PAYMENT_PENDING")
                self.assertEqual(order["tracking_kind"], "delivery_tracking")
                self.assertIsNotNone(order["takeover_nonce"])

                # Cannot track delivery before payment succeeds
                with self.assertRaises(MimiLifeError) as ctx:
                    svc1.update_tracking(
                        order_id=order["order_id"],
                        principal="alice",
                        profile="default",
                        advance=True,
                    )
                self.assertEqual(ctx.exception.code, "PAYMENT_REQUIRED_FOR_FULFILLMENT")

                # Model cannot submit order
                with self.assertRaises(MGRSE3G12Violation):
                    svc1.submit_order(
                        order_id=order["order_id"],
                        principal="alice",
                        profile="default",
                        takeover_nonce=order["takeover_nonce"],
                        idempotency_key="idem-1",
                        actor="model",
                    )

                # User takeover + sandbox card execution via PaymentSandboxService
                submitted = svc1.submit_order(
                    order_id=order["order_id"],
                    principal="alice",
                    profile="default",
                    takeover_nonce=order["takeover_nonce"],
                    idempotency_key="idem-life-pay-1",
                    card_brand="visa",
                    card_number="4111111111110006",
                    expiry="11/29",
                    cvv="739",
                    cardholder="Alice Zhang",
                    actor="user",
                    user_authenticated=True,
                )
                self.assertEqual(submitted["payment_status"], "SUCCEEDED")
                self.assertEqual(submitted["fulfillment_status"], "CONFIRMED")
                self.assertEqual(submitted["pay03_handoff"]["payment_method_last4"], "0006")

                # Advance delivery_tracking transitions
                trk1 = svc1.update_tracking(
                    order_id=order["order_id"],
                    principal="alice",
                    profile="default",
                    advance=True,
                    note="Merchant accepted and preparing",
                )
                self.assertEqual(trk1["fulfillment_status"], "MERCHANT_PREPARING")
                trk2 = svc1.update_tracking(
                    order_id=order["order_id"],
                    principal="alice",
                    profile="default",
                    next_state="COURIER_ASSIGNED",
                    eta_minutes=15,
                )
                self.assertEqual(trk2["fulfillment_status"], "COURIER_ASSIGNED")
                self.assertEqual(trk2["eta_minutes"], 15)

                # Invalid jump from COURIER_ASSIGNED -> DELIVERED must fail closed
                with self.assertRaises(MimiLifeError) as jump_err:
                    svc1.update_tracking(
                        order_id=order["order_id"],
                        principal="alice",
                        profile="default",
                        next_state="DELIVERED",
                    )
                self.assertEqual(jump_err.exception.code, "INVALID_TRACKING_TRANSITION")
            finally:
                svc1.close()

            # Verify WAL mode on SQLite
            conn = sqlite3.connect(str(db_path))
            try:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(str(mode).lower(), "wal")
            finally:
                conn.close()

            # Cold restart reload & cancel with refund
            svc2 = MimiLifeService(state_db_path=db_path, clock=self.clock, seed_sandbox_catalog=True)
            try:
                reloaded = svc2.get_order(order_id=order["order_id"], principal="alice", profile="default")
                self.assertIsNotNone(reloaded)
                self.assertEqual(reloaded["fulfillment_status"], "COURIER_ASSIGNED")
                self.assertEqual(reloaded["total_minor"], 6600)

                # Cross-user order isolation
                with self.assertRaises(CrossUserLifeIsolationError):
                    svc2.get_order(order_id=order["order_id"], principal="bob", profile="default")

                # Cancel with refund status synchronized via PaymentSandboxService
                cancelled = svc2.cancel_order(
                    order_id=order["order_id"],
                    principal="alice",
                    profile="default",
                    reason="changed_mind",
                )
                self.assertEqual(cancelled["fulfillment_status"], "CANCELLED")
                self.assertEqual(cancelled["cancellation"]["reason"], "changed_mind")
                self.assertEqual(cancelled["refund_status"]["status"], "REFUNDED")
                self.assertEqual(cancelled["refund_status"]["refund_amount_minor"], 6600)

                # A three-digit substring can occur in an unrelated ID or coordinate.
                for filename in ("mimi_life.sqlite3", "payment_sandbox.sqlite3"):
                    for artifact in Path(td).glob(f"{filename}*"):
                        raw = artifact.read_bytes()
                        self.assertTrue(b"4111111111110006" not in raw, f"PAN in {artifact.name}")
                        self.assertTrue(b'"739"' not in raw, f"CVV value in {artifact.name}")
                        self.assertTrue(b'"cvv"' not in raw, f"CVV field in {artifact.name}")
            finally:
                svc2.close()

    def test_ride_tracking_lifecycle_to_completed_and_cancel_blocked_after_completion(self):
        ride_order = self.svc.create_order(
            principal="alice",
            profile="default",
            offer_id="offer-ride-didi-express",
            payment_provider="stripe",
            execution_mode="sandbox",
        )
        self.assertEqual(ride_order["tracking_kind"], "ride_tracking")
        self.svc.submit_order(
            order_id=ride_order["order_id"],
            principal="alice",
            profile="default",
            takeover_nonce=ride_order["takeover_nonce"],
            idempotency_key="idem-ride-1",
            actor="user",
            user_authenticated=True,
        )
        for expected in ("DRIVER_SEARCHING", "DRIVER_ASSIGNED", "DRIVER_ARRIVING", "ON_TRIP", "COMPLETED"):
            trk = self.svc.update_tracking(
                order_id=ride_order["order_id"],
                principal="alice",
                profile="default",
                advance=True,
            )
            self.assertEqual(trk["fulfillment_status"], expected)

        with self.assertRaises(MimiLifeError) as exc:
            self.svc.cancel_order(
                order_id=ride_order["order_id"],
                principal="alice",
                profile="default",
                reason="too_late",
            )
        self.assertEqual(exc.exception.code, "CANNOT_CANCEL_COMPLETED_ORDER")


class MimiLifeHttpLoopbackTests(MimiLifeTestCase):
    def test_http_routes_auth_principal_isolation_mgrs_and_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="mimi-life-http-") as td:
            current_auth: dict = {"authenticated": False}
            app = App(services={"state_root": td})
            app.set_auth_provider(lambda _req: dict(current_auth))
            register_mimi_life(app)

            server = create_server(app, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=3)))
            base = f"http://127.0.0.1:{server.server_port}"

            # 1. Unauthenticated requests fail closed with 401
            code, _ = _http_json(f"{base}/api/features/mimi_life/adapters")
            self.assertEqual(code, 401)
            code_cart, _ = _http_json(f"{base}/api/features/mimi_life/cart")
            self.assertEqual(code_cart, 401)

            # 2. Authenticate as alice
            current_auth.update({"authenticated": True, "principal": "alice", "profile": "default"})

            # Adapters endpoint
            code, ad_body = _http_json(f"{base}/api/features/mimi_life/adapters")
            self.assertEqual(code, 200)
            self.assertIsNone(ad_body["fallback_adapter"])

            # Search endpoint (delivery / shopping / ride) + reject commission sort
            code, s_body = _http_json(
                f"{base}/api/features/mimi_life/search",
                method="POST",
                body={"vertical": "shopping", "region": "US", "sort_by": "organic"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(s_body["organic_sort_guaranteed"])
            self.assertEqual(s_body["status"], "WAIT_PLATFORM_AUTH")
            self.assertEqual(s_body["offers"], [])
            for region, allowed, excluded in (
                ("CN", "didi_official_skill", "shopify_shop"),
                ("HK", "shopify_shop", "didi_official_skill"),
            ):
                status, local = _http_json(f"{base}/api/features/mimi_life/adapters?region={region}")
                self.assertEqual(status, 200)
                adapter_ids = {entry["adapter_id"] for entry in local["adapters"]}
                self.assertIn(allowed, adapter_ids)
                self.assertNotIn(excluded, adapter_ids)
            app.services["mimi_life_region_provider"] = lambda principal, profile: (
                "CN" if (principal, profile) == ("alice", "default") else None
            )
            code, local_food = _http_json(
                f"{base}/api/features/mimi_life/search", method="POST", body={"vertical": "delivery"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(local_food["region"], "cn_mainland")
            self.assertEqual(local_food["status"], "DEFERRED_OFFICIAL_API_PENDING")
            self.assertEqual(local_food["offers"], [])
            self.assertIn("meituan_waimai", {entry["adapter_id"] for entry in local_food["adapters"]})
            self.assertNotIn("meituan", {entry["adapter_id"] for entry in local_food["adapters"]})

            # Attach an explicit sandbox service to exercise PAY03 and persistence on loopback.
            production = app.services["mimi_life"]
            self.addCleanup(production.close)
            sandbox = MimiLifeService(state_db_path=Path(td) / "sandbox.sqlite3", seed_sandbox_catalog=True)
            self.addCleanup(sandbox.close)
            app.services["mimi_life"] = sandbox

            bad_sort_code, bad_sort_body = _http_json(
                f"{base}/api/features/mimi_life/search",
                method="POST",
                body={"sort_by": "commission"},
            )
            self.assertEqual(bad_sort_code, 400)
            self.assertEqual(bad_sort_body["error"]["code"], "ORGANIC_SORT_INTEGRITY_VIOLATION")

            # Spoofed principal field in JSON rejected
            spoof_code, _ = _http_json(
                f"{base}/api/features/mimi_life/cart",
                method="POST",
                body={"principal": "mallory", "action": "add", "offer_id": "offer-shop-shopify-kbd"},
            )
            self.assertEqual(spoof_code, 400)

            # Cart add + quote
            code, cart_body = _http_json(
                f"{base}/api/features/mimi_life/cart",
                method="POST",
                body={"action": "add", "offer_id": "offer-shop-shopify-kbd", "quantity": 1},
            )
            self.assertEqual(code, 200)
            self.assertEqual(cart_body["total_minor"], 12400)  # 14900 - 1500 - 1000

            code, quote_body = _http_json(
                f"{base}/api/features/mimi_life/cart",
                method="POST",
                body={"action": "quote", "payment_provider": "stripe"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(quote_body["pay03_handoff"]["handoff_protocol"], "PAY03")

            # Model self-approval forbidden (403)
            for bad_payload in (
                {"action": "create", "actor": "model"},
                {"action": "create", "model_approved": True},
                {"action": "create", "auto_approve": True},
            ):
                m_code, m_body = _http_json(
                    f"{base}/api/features/mimi_life/orders",
                    method="POST",
                    body=bad_payload,
                )
                self.assertEqual(m_code, 403)
                self.assertEqual(m_body["error"]["code"], "MGRS_E3_G12_USER_TAKEOVER_REQUIRED")

            # Live order on unconfigured adapter fails closed honestly with WAIT_PLATFORM_AUTH
            live_code, live_body = _http_json(
                f"{base}/api/features/mimi_life/orders",
                method="POST",
                body={
                    "action": "create",
                    "offer_id": "offer-shop-shopify-kbd",
                    "execution_mode": "live",
                },
            )
            self.assertEqual(live_code, 200)
            self.assertEqual(live_body["status"], "WAIT_PLATFORM_AUTH")
            self.assertIsNone(live_body["fallback"])
            self.assertFalse(live_body["live_executed"])
            live_url = f"{base}/api/features/mimi_life/orders/{live_body['order_id']}"
            code, tracking = _http_json(f"{live_url}/track")
            self.assertEqual(code, 200)
            self.assertEqual(tracking["fulfillment_status"], "UNKNOWN")
            self.assertEqual(tracking["readback_status"], "UNVERIFIED")
            code, error = _http_json(f"{live_url}/track", method="POST", body={"advance": True})
            self.assertEqual(code, 409)
            self.assertEqual(error["error"]["code"], "SANDBOX_TRACKING_DISABLED")
            code, error = _http_json(f"{live_url}/cancel", method="POST", body={})
            self.assertEqual(code, 409)
            self.assertEqual(error["error"]["code"], "WAIT_PLATFORM_AUTH")
            code, after_sales = _http_json(f"{live_url}/after-sales")
            self.assertEqual(code, 200)
            self.assertEqual(after_sales["status"], "UNVERIFIED")
            self.assertIsNone(after_sales["cancellation"])
            self.assertEqual(after_sales["refund_status"]["status"], "NOT_APPLICABLE")
            self.assertTrue(after_sales["official_support_url"].startswith("https://help.shop.app/"))

            # Create sandbox order from cart
            ord_code, ord_body = _http_json(
                f"{base}/api/features/mimi_life/orders",
                method="POST",
                body={"action": "create", "payment_provider": "stripe", "execution_mode": "sandbox"},
            )
            self.assertEqual(ord_code, 200)
            order_id = ord_body["order_id"]
            nonce = ord_body["takeover_nonce"]
            self.assertEqual(ord_body["order_status"], "TAKEOVER_PENDING")

            # Submit sandbox order with user takeover
            sub_code, sub_body = _http_json(
                f"{base}/api/features/mimi_life/orders",
                method="POST",
                body={
                    "action": "submit",
                    "order_id": order_id,
                    "takeover_nonce": nonce,
                    "idempotency_key": "http-idem-1",
                    "card_brand": "visa",
                    "card_number": "4111111111110006",
                    "expiry": "11/29",
                    "cvv": "739",
                    "cardholder": "Alice",
                },
            )
            self.assertEqual(sub_code, 200)
            self.assertEqual(sub_body["payment_status"], "SUCCEEDED")
            self.assertEqual(sub_body["fulfillment_status"], "CONFIRMED")
            self.assertNotIn("4111111111110006", json.dumps(sub_body))

            # Track transition
            trk_code, trk_body = _http_json(
                f"{base}/api/features/mimi_life/orders/{order_id}/track",
                method="POST",
                body={"advance": True, "note": "Packing at warehouse"},
            )
            self.assertEqual(trk_code, 200)
            self.assertEqual(trk_body["fulfillment_status"], "PACKING")

            trk_get_code, trk_get_body = _http_json(
                f"{base}/api/features/mimi_life/orders/{order_id}/track",
            )
            self.assertEqual(trk_get_code, 200)
            self.assertEqual(trk_get_body["fulfillment_status"], "PACKING")

            # Cross-principal isolation: bob gets 403 on alice's order track & cancel
            current_auth.update({"authenticated": True, "principal": "bob", "profile": "default"})
            bob_trk_code, _ = _http_json(f"{base}/api/features/mimi_life/orders/{order_id}/track")
            self.assertEqual(bob_trk_code, 403)
            bob_cxl_code, _ = _http_json(
                f"{base}/api/features/mimi_life/orders/{order_id}/cancel",
                method="POST",
                body={"reason": "hijack"},
            )
            self.assertEqual(bob_cxl_code, 403)
            for route in ("after-sales", "refund"):
                code, _ = _http_json(f"{base}/api/features/mimi_life/orders/{order_id}/{route}")
                self.assertEqual(code, 403)

            # Switch back to alice and cancel with refund
            current_auth.update({"authenticated": True, "principal": "alice", "profile": "default"})
            cxl_code, cxl_body = _http_json(
                f"{base}/api/features/mimi_life/orders/{order_id}/cancel",
                method="POST",
                body={"reason": "duplicate_order"},
            )
            self.assertEqual(cxl_code, 200)
            self.assertEqual(cxl_body["fulfillment_status"], "CANCELLED")
            self.assertEqual(cxl_body["refund_status"]["status"], "REFUNDED")
            self.assertEqual(cxl_body["refund_status"]["refund_amount_minor"], 12400)
            for route in ("after-sales", "refund"):
                code, status = _http_json(f"{base}/api/features/mimi_life/orders/{order_id}/{route}")
                self.assertEqual(code, 200)
                self.assertEqual(status["status"], "SANDBOX")
                self.assertEqual(status["refund_status"], cxl_body["refund_status"])
            code, replay = _http_json(
                f"{base}/api/features/mimi_life/orders/{order_id}/cancel", method="POST", body={},
            )
            self.assertEqual(code, 200)
            self.assertTrue(replay["idempotent_replay"])
            self.assertEqual(replay["refund_status"], cxl_body["refund_status"])


if __name__ == "__main__":
    unittest.main()
