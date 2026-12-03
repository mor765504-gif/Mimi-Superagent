"""Loopback HTTP tests for `/api/features/payment_sandbox/*` routes."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for p in (str(REPO_ROOT), str(REPO_ROOT / "core"), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from deploy.mimi_cli.payment_sandbox import (  # noqa: E402
    AckLostError,
    PaymentSandboxService,
    verify_commerce_block,
)
from server.app import App, create_server  # noqa: E402
from server.features.payment_sandbox.feature import register as register_payment_sandbox  # noqa: E402


class PaymentSandboxServerTests(unittest.TestCase):
    def _build_app(self, state_root: Path, auth_state: dict, services_extra: dict | None = None):
        services = {"v18_state_root": state_root, **(services_extra or {})}
        app = App(root=FRONTEND_DIR, fixture=False, services=services)

        def auth_provider(req):
            hdr_principal = (req.headers or {}).get("X-Test-Principal")
            if not auth_state.get("authenticated", True):
                return {"authenticated": False}
            return {
                "authenticated": True,
                "principal": hdr_principal or auth_state.get("principal", "owner-1"),
                "profile": "default",
            }

        app.set_auth_provider(auth_provider)
        app.register_features()
        if "payment_sandbox" not in app.features:
            register_payment_sandbox(app)
        return app

    def _start_server(self, app: App):
        httpd = create_server(app, port=0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        return httpd, thread

    def _http_json(
        self,
        base_url: str,
        method: str,
        path: str,
        body: dict | None = None,
        headers: dict | None = None,
    ) -> tuple[int, dict, str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = {"Accept": "application/json", **(headers or {})}
        if data is not None:
            req_headers["Content-Type"] = "application/json"
        req = UrlRequest(f"{base_url}{path}", data=data, method=method, headers=req_headers)
        try:
            with urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw), raw
        except HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw), raw

    def test_all_five_endpoints_auth_cross_principal_spoof_non_echo_and_cold_restart(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            auth_state = {"authenticated": True, "principal": "user-1"}
            app1 = self._build_app(state_root, auth_state)
            httpd1, thread1 = self._start_server(app1)
            base_url1 = f"http://127.0.0.1:{httpd1.server_port}"

            try:
                # 1. Unauthenticated denial across all 5 endpoints (even if body spoofs actor="user")
                auth_state["authenticated"] = False
                for method, path, payload in (
                    ("POST", "/api/features/payment_sandbox/orders", {"items": [{"sku": "s1", "title": "Desk", "quantity": 1, "unit_price_minor": 5000}]}),
                    ("GET", "/api/features/payment_sandbox/orders/ord-none", None),
                    ("POST", "/api/features/payment_sandbox/orders/ord-none/select-method", {"card_brand": "visa"}),
                    ("POST", "/api/features/payment_sandbox/orders/ord-none/submit", {"actor": "user", "user_authenticated": True}),
                    ("POST", "/api/features/payment_sandbox/orders/ord-none/reconcile", {}),
                ):
                    st, err_body, _ = self._http_json(base_url1, method, path, payload)
                    self.assertEqual(st, 401, (method, path, err_body))
                    self.assertEqual(err_body["error"]["code"], "AUTH_REQUIRED")

                # 2. Authenticated order creation (POST /orders)
                auth_state["authenticated"] = True
                st, created, raw_created = self._http_json(
                    base_url1,
                    "POST",
                    "/api/features/payment_sandbox/orders",
                    {
                        "merchant_id": "m-shop",
                        "merchant_name": "KeyShop",
                        "currency": "CNY",
                        "provider": "alipay_ai_pay",
                        "items": [{"sku": "kbd-1", "title": "Keyboard", "quantity": 1, "unit_price_minor": 19900}],
                    },
                )
                self.assertEqual(st, 200, raw_created)
                order_id = created["order_id"]
                nonce = created["takeover_nonce"]
                self.assertEqual(created["status"], "TAKEOVER_PENDING")
                self.assertEqual(created["amount_minor"], 19900)
                self.assertEqual(created["supported_brands"], ["visa", "mastercard", "unionpay"])
                self.assertEqual(created["genui_block"]["type"], "UserTakeoverGate")

                # 3. GET readback
                st, rb, _ = self._http_json(base_url1, "GET", f"/api/features/payment_sandbox/orders/{order_id}")
                self.assertEqual(st, 200)
                self.assertEqual(rb["order_id"], order_id)
                self.assertEqual(rb["status"], "TAKEOVER_PENDING")

                # 4. Cross-principal denial (user-2 cannot read, select-method, submit, or reconcile user-1's order)
                for method, path, payload in (
                    ("GET", f"/api/features/payment_sandbox/orders/{order_id}", None),
                    ("POST", f"/api/features/payment_sandbox/orders/{order_id}/select-method", {"card_brand": "visa"}),
                    ("POST", f"/api/features/payment_sandbox/orders/{order_id}/submit", {
                        "takeover_nonce": nonce,
                        "card_brand": "visa",
                        "card_number": "4111111111110006",
                        "expiry": "11/29",
                        "cvv": "739",
                        "cardholder": "Attacker",
                        "idempotency_key": "idem-xuser",
                    }),
                    ("POST", f"/api/features/payment_sandbox/orders/{order_id}/reconcile", {}),
                ):
                    st, err_body, _ = self._http_json(
                        base_url1,
                        method,
                        path,
                        payload,
                        headers={"X-Test-Principal": "user-2"},
                    )
                    self.assertEqual(st, 403, (method, path, err_body))
                    self.assertEqual(err_body["error"]["code"], "CROSS_USER_PAYMENT_ACCESS_DENIED")

                # 5. Model/body actor="agent" spoofing denial
                for spoofed_actor in ("agent", "model", "genui", "assistant"):
                    st, err_body, raw_err = self._http_json(
                        base_url1,
                        "POST",
                        f"/api/features/payment_sandbox/orders/{order_id}/submit",
                        {
                            "actor": spoofed_actor,
                            "takeover_nonce": nonce,
                            "card_brand": "unionpay",
                            "card_number": "6221260000000000001",
                            "expiry": "11/29",
                            "cvv": "879",
                            "cardholder": "Model Spoof",
                            "idempotency_key": "idem-spoof",
                        },
                    )
                    self.assertEqual(st, 403, raw_err)
                    self.assertEqual(err_body["error"]["code"], "MGRS_E3_G12_USER_TAKEOVER_REQUIRED")
                    self.assertNotIn("6221260000000000001", raw_err)
                    self.assertNotIn("879", raw_err)

                # 6. Select method (UnionPay)
                st, selected, _ = self._http_json(
                    base_url1,
                    "POST",
                    f"/api/features/payment_sandbox/orders/{order_id}/select-method",
                    {"card_brand": "unionpay"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(selected["card_brand"], "unionpay")

                # 7. Authenticated user submit -> SUCCEEDED, PAN/CVV/expiry never echoed
                secret_pan = "6221260000000000001"
                secret_cvv = "879"
                secret_exp = "11/29"
                secret_holder = "Zhang Wei"
                st, submitted, raw_submitted = self._http_json(
                    base_url1,
                    "POST",
                    f"/api/features/payment_sandbox/orders/{order_id}/submit",
                    {
                        "takeover_nonce": nonce,
                        "card_brand": "unionpay",
                        "card_number": secret_pan,
                        "expiry": secret_exp,
                        "cvv": secret_cvv,
                        "cardholder": secret_holder,
                        "idempotency_key": "idem-http-1",
                    },
                )
                self.assertEqual(st, 200, raw_submitted)
                self.assertEqual(submitted["status"], "SUCCEEDED")
                self.assertEqual(submitted["card_brand"], "unionpay")
                self.assertEqual(submitted["payment_method_last4"], "0001")
                self.assertEqual(submitted["charge_count"], 1)
                self.assertFalse(submitted["deduplicated"])
                self.assertEqual(submitted["genui_block"]["type"], "PaymentReceipt")
                for forbidden in (secret_pan, "622126", secret_cvv, secret_exp, secret_holder):
                    self.assertNotIn(forbidden, raw_submitted)

                # 8. Idempotent replay over HTTP returns deduplicated=True and charge_count=1
                st, replay, raw_replay = self._http_json(
                    base_url1,
                    "POST",
                    f"/api/features/payment_sandbox/orders/{order_id}/submit",
                    {
                        "takeover_nonce": nonce,
                        "card_brand": "unionpay",
                        "card_number": secret_pan,
                        "expiry": secret_exp,
                        "cvv": secret_cvv,
                        "cardholder": secret_holder,
                        "idempotency_key": "idem-http-1",
                    },
                )
                self.assertEqual(st, 200, raw_replay)
                self.assertTrue(replay["deduplicated"])
                self.assertEqual(replay["charge_count"], 1)
                self.assertEqual(replay["receipt_id"], submitted["receipt_id"])
            finally:
                app1.services["payment_sandbox"].close()
                httpd1.shutdown()
                httpd1.server_close()
                thread1.join(timeout=2)

            # 9. Cold restart: brand-new App + PaymentSandboxService pointing at same state_root
            app2 = self._build_app(state_root, auth_state)
            httpd2, thread2 = self._start_server(app2)
            base_url2 = f"http://127.0.0.1:{httpd2.server_port}"
            try:
                st, rb_after, raw_after = self._http_json(
                    base_url2,
                    "GET",
                    f"/api/features/payment_sandbox/orders/{order_id}",
                )
                self.assertEqual(st, 200, raw_after)
                self.assertEqual(rb_after["status"], "SUCCEEDED")
                self.assertEqual(rb_after["card_brand"], "unionpay")
                self.assertEqual(rb_after["payment_method_last4"], "0001")
                self.assertEqual(rb_after["charge_count"], 1)
                self.assertEqual(rb_after["genui_block"]["type"], "PaymentReceipt")
                svc2: PaymentSandboxService = app2.services["payment_sandbox"]
                self.assertTrue(verify_commerce_block(rb_after["genui_block"], secret_key=svc2.signing_key))
                for forbidden in ("6221260000000000001", "622126", "879", "11/29", "Zhang Wei"):
                    self.assertNotIn(forbidden, raw_after)
            finally:
                app2.services["payment_sandbox"].close()
                httpd2.shutdown()
                httpd2.server_close()
                thread2.join(timeout=2)

    def test_unknown_reconcile_route_transitions_unknown_to_succeeded_without_double_charge(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            auth_state = {"authenticated": True, "principal": "user-1"}

            def ack_lost(_req):
                raise AckLostError("ack_lost_simulated")

            app = self._build_app(state_root, auth_state, {"payment_sandbox_adapter": ack_lost})
            httpd, thread = self._start_server(app)
            base_url = f"http://127.0.0.1:{httpd.server_port}"
            try:
                st, created, _ = self._http_json(
                    base_url,
                    "POST",
                    "/api/features/payment_sandbox/orders",
                    {
                        "merchant_id": "m-1",
                        "merchant_name": "KeyShop",
                        "currency": "USD",
                        "items": [{"sku": "s1", "title": "Cable", "quantity": 1, "unit_price_minor": 2500}],
                    },
                )
                self.assertEqual(st, 200)
                order_id = created["order_id"]
                nonce = created["takeover_nonce"]

                st, sub, _ = self._http_json(
                    base_url,
                    "POST",
                    f"/api/features/payment_sandbox/orders/{order_id}/submit",
                    {
                        "takeover_nonce": nonce,
                        "card_brand": "visa",
                        "card_number": "4111111111110006",
                        "expiry": "11/29",
                        "cvv": "739",
                        "cardholder": "Bob",
                        "idempotency_key": "idem-rec-1",
                    },
                )
                self.assertEqual(st, 200)
                self.assertEqual(sub["status"], "UNKNOWN")
                self.assertEqual(sub["charge_count"], 1)

                st, rec, _ = self._http_json(
                    base_url,
                    "POST",
                    f"/api/features/payment_sandbox/orders/{order_id}/reconcile",
                    {},
                )
                self.assertEqual(st, 200)
                self.assertEqual(rec["status"], "SUCCEEDED")
                self.assertTrue(rec["reconciled"])
                self.assertEqual(rec["charge_count"], 1)
                self.assertEqual(rec["genui_block"]["type"], "PaymentReceipt")
            finally:
                app.services["payment_sandbox"].close()
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
