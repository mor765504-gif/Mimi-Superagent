"""Tests for Unified Mimi Life Engine (Delivery, Shopping, Ride), PAY03/MGRS & UI26 Feature Routes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from deploy.mimi_cli.mimi_life import (
    ADAPTER_REGISTRY,
    CrossUserLifeIsolationError,
    LIFE_VERTICALS,
    MimiLifeError,
    MimiLifeService,
    OrganicSortIntegrityError,
    PINNED_ADAPTERS,
    SOLE_MAP_ADAPTER_ID,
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


class MimiLifeUnitTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.svc = MimiLifeService(state_db_path=":memory:", clock=self.clock)

    def tearDown(self):
        self.svc.close()

    def test_all_section1_adapters_pinned_and_apple_maps_sole_map_choice(self):
        expected_ids = {
            "apple_maps",
            "dsh_shopping_mcp",
            "shopify_shop_cli",
            "shopify_ucp_cli",
            "mcp_dealfinder",
            "1688_utp",
            "shopee",
            "lazada",
            "coupang",
            "temu",
            "didi_official_skill",
            "uber",
            "grab",
            "meituan",
            "eleme",
            "jd_waimai",
            "foodpanda",
            "grabfood",
            "ubereats",
            "deliveroo",
            "computer_use",
        }
        self.assertEqual(set(ADAPTER_REGISTRY.keys()), expected_ids)
        self.assertEqual(len(PINNED_ADAPTERS), len(expected_ids))

        res = self.svc.list_adapters()
        self.assertEqual(res["sole_map_choice"], "apple_maps")
        self.assertEqual(SOLE_MAP_ADAPTER_ID, "apple_maps")
        self.assertEqual(res["fallback_adapter"], "computer_use")

        required_fields = {
            "adapter_id",
            "vertical",
            "region",
            "mode",
            "repo_candidate",
            "license_status",
            "verification_status",
            "fallback_to_computer_use",
            "credential_gate",
        }
        map_adapters = [a for a in res["adapters"] if a["vertical"] == "maps"]
        self.assertEqual([a["adapter_id"] for a in map_adapters], ["apple_maps"])

        for adapter in res["adapters"]:
            self.assertTrue(required_fields.issubset(adapter.keys()), f"Missing fields on {adapter['adapter_id']}")
            if adapter["adapter_id"] not in ("apple_maps", "computer_use"):
                self.assertIn(adapter["auth_state"], ("WAIT_COMMERCIAL_AUTH", "WAIT_PLATFORM_AUTH"))
                self.assertEqual(adapter["fallback"], "computer_use")
                self.assertFalse(adapter["live_ready"])

        # Custom configurable Apple Maps URL (no hardcoded production domain)
        custom_svc = MimiLifeService(
            state_db_path=":memory:",
            apple_maps_base_url="https://maps.example.test",
            clock=self.clock,
        )
        try:
            handoff = custom_svc.build_map_handoff(destination="Tokyo Station")
            self.assertEqual(handoff["map_provider"], "apple_maps")
            self.assertTrue(handoff["sole_map_choice"])
            self.assertTrue(handoff["map_url"].startswith("https://maps.example.test/?"))
        finally:
            custom_svc.close()

    def test_organic_search_never_distorted_by_commission_and_compare_offers(self):
        # Insert two competing delivery offers: low commission has HIGHER organic relevance & lower net price
        self.svc.upsert_offer({
            "offer_id": "offer-organic-best",
            "vertical": "delivery",
            "adapter_id": "meituan",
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
            "adapter_id": "eleme",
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

        search_res = self.svc.search_offers(query="Matcha Bowl", vertical="delivery", sort_by="organic")
        self.assertTrue(search_res["organic_sort_guaranteed"])
        self.assertFalse(search_res["commission_distorted"])
        self.assertEqual(search_res["sole_map_choice"], "apple_maps")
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
        all_res = self.svc.search_offers(limit=50)
        present_verticals = {o["vertical"] for o in all_res["offers"]}
        self.assertEqual(present_verticals, set(LIFE_VERTICALS))

    def test_honest_credential_and_commercial_gating_on_live_checkout(self):
        # Unconfigured commercial platform (meituan) must gate with WAIT_COMMERCIAL_AUTH + fallback=computer_use
        gated_order = self.svc.create_order(
            principal="alice",
            profile="default",
            offer_id="offer-del-meituan-bento",
            execution_mode="live",
            actor="user",
            user_authenticated=True,
        )
        self.assertEqual(gated_order["status"], "WAIT_COMMERCIAL_AUTH")
        self.assertEqual(gated_order["platform_gate_status"], "WAIT_COMMERCIAL_AUTH")
        self.assertEqual(gated_order["fallback"], "computer_use")
        self.assertFalse(gated_order["live_executed"])
        self.assertFalse(gated_order["pay03_handoff"]["ready"])

        # Platform-auth-gated adapter (didi_official_skill) returns WAIT_PLATFORM_AUTH + fallback=computer_use
        didi_gated = self.svc.create_order(
            principal="alice",
            profile="default",
            offer_id="offer-ride-didi-express",
            execution_mode="live",
            actor="user",
            user_authenticated=True,
        )
        self.assertEqual(didi_gated["status"], "WAIT_PLATFORM_AUTH")
        self.assertEqual(didi_gated["fallback"], "computer_use")
        self.assertFalse(didi_gated["live_executed"])

        # When both credentials and commercial auth are explicitly provided, adapter reports READY
        ready_svc = MimiLifeService(
            state_db_path=":memory:",
            credential_provider=lambda aid: aid == "meituan",
            commercial_auth_provider=lambda aid: aid == "meituan",
            clock=self.clock,
        )
        try:
            st = ready_svc.get_adapter_status("meituan")
            self.assertEqual(st["auth_state"], "READY")
            self.assertTrue(st["live_ready"])
            self.assertIsNone(st["fallback"])
        finally:
            ready_svc.close()

    def test_server_authoritative_cart_mgrs_gate_pay03_tracking_and_refund_on_cold_sqlite(self):
        with tempfile.TemporaryDirectory(prefix="mimi-life-test-") as td:
            db_path = Path(td) / "mimi_life.sqlite3"
            svc1 = MimiLifeService(state_db_path=db_path, clock=self.clock)
            try:
                # 1. Address book + Apple Maps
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
                self.assertEqual(addr["map_provider"], "apple_maps")
                self.assertTrue(addr["apple_maps_url"].startswith("https://maps.apple.com/"))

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
            svc2 = MimiLifeService(state_db_path=db_path, clock=self.clock)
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

                # Raw DB bytes must not contain PAN or CVV
                raw = db_path.read_bytes()
                self.assertNotIn(b"4111111111110006", raw)
                self.assertNotIn(b"739", raw)
            finally:
                svc2.close()

    def test_ride_tracking_lifecycle_to_completed_and_cancel_blocked_after_completion(self):
        ride_order = self.svc.create_order(
            principal="alice",
            profile="default",
            offer_id="offer-ride-uber-x",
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


class MimiLifeHttpLoopbackTests(unittest.TestCase):
    def test_http_routes_auth_principal_isolation_mgrs_and_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="mimi-life-http-") as td:
            current_auth: dict = {"authenticated": False}
            app = App(services={"v18_state_root": td})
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
            self.assertEqual(ad_body["sole_map_choice"], "apple_maps")
            self.assertEqual(ad_body["total"], 21)

            # Search endpoint (delivery / shopping / ride) + reject commission sort
            code, s_body = _http_json(
                f"{base}/api/features/mimi_life/search",
                method="POST",
                body={"vertical": "shopping", "sort_by": "organic"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(s_body["organic_sort_guaranteed"])
            self.assertGreaterEqual(s_body["total"], 2)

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
            self.assertEqual(live_body["fallback"], "computer_use")
            self.assertFalse(live_body["live_executed"])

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


if __name__ == "__main__":
    unittest.main()
