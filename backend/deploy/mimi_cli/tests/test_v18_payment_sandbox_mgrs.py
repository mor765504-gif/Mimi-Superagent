"""Tests for PAY01-PAY02: Payment Sandbox, Quote/Price Reconfirm, ACK-Loss UNKNOWN, MGRS E3/G12 & Redaction."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile
import unittest

from deploy.mimi_cli.payment_sandbox import (
    AckLostError,
    CrossUserPaymentIsolationError,
    DoubleChargePreventedError,
    MGRSE3G12Violation,
    PAYMENT_PROVIDERS,
    PaymentSandboxError,
    PaymentSandboxService,
    PriceChangeReconfirmRequiredError,
    QuoteExpiredError,
    SANDBOX_CARD_BRANDS,
    SensitiveDataLeakageError,
    ServerAuthoritativeAmountMismatch,
    canonical_payload_json,
    contains_sensitive_payment_fields,
    redact_sensitive_payment_data,
    sign_commerce_block,
    verify_commerce_block,
)
from frontend.server.app import App, Request
from frontend.server.features.payment_sandbox import register as register_payment_sandbox
from server.shared.transport import ApiError


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 11, 28, 15, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class PaymentSandboxMGRSTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.svc = PaymentSandboxService(signing_key="test-host-hmac-key-v18", clock=self.clock, quote_ttl_seconds=300)
        self.items = [{"sku": "sku-1", "title": "Mechanical Keyboard", "quantity": 2, "unit_price_minor": 4950}]

    def test_supported_providers_and_server_authoritative_amount(self):
        for p in ("stripe", "alipay_ai_pay", "visa_intelligent_commerce", "ap2", "ucp"):
            self.assertIn(p, PAYMENT_PROVIDERS)

        # Tampered claimed_total_minor from model/client is rejected
        with self.assertRaises(ServerAuthoritativeAmountMismatch):
            self.svc.create_order(
                "user-1",
                merchant_id="m-1",
                merchant_name="KeyShop",
                items=self.items,
                currency="USD",
                provider="stripe",
                claimed_total_minor=100,
            )

        order = self.svc.create_order(
            "user-1",
            merchant_id="m-1",
            merchant_name="KeyShop",
            items=self.items,
            currency="USD",
            provider="stripe",
            claimed_total_minor=9900,
        )
        self.assertEqual(order.amount_minor, 9900)
        summary = self.svc.build_checkout_summary_block(order.order_id, principal="user-1")
        self.assertTrue(verify_commerce_block(summary, secret_key=self.svc.signing_key))
        self.assertEqual(summary["amount_minor"], 9900)

    def test_takeover_gate_does_not_invent_checkout_url(self):
        order = self.svc.create_order(
            "user-1", merchant_id="m-1", merchant_name="KeyShop",
            items=self.items, currency="USD", provider="stripe",
        )
        _, gate = self.svc.request_user_takeover(order.order_id, principal="user-1")
        self.assertTrue(verify_commerce_block(gate, secret_key=self.svc.signing_key))
        self.assertNotIn("checkout_url", gate)
        self.assertEqual(order.status, "TAKEOVER_PENDING")
        self.assertIsNone(order.active_approval)

    def test_http_submit_requires_bound_host_attestation_and_reconcile_requires_provider(self):
        def lose_ack(_request):
            raise AckLostError("sandbox ACK lost")

        def sign(scope):
            return hmac.digest(b"test-sandbox-host-attestation-key", canonical_payload_json(scope).encode(), "sha256").hex()

        app = App(fixture=True, services={
            "payment_sandbox": self.svc,
            "payment_sandbox_adapter": lose_ack,
        })
        app.set_auth_provider(lambda _: {"authenticated": True, "principal": "user-1"})
        register_payment_sandbox(app)
        orders_path = "/api/features/payment_sandbox/orders"

        def post(path, body=None):
            return app.handle(Request("POST", path, {}, {}, json=body))

        _, created = post(orders_path, {"items": self.items})
        order_id = created["order_id"]
        nonce = created["takeover_nonce"]
        scope = {
            "action": "payment_sandbox.submit",
            "principal": "user-1",
            "order_id": order_id,
            "merchant_id": created["merchant_id"],
            "provider": created["provider"],
            "amount_minor": created["amount_minor"],
            "currency": created["currency"],
            "nonce": nonce,
            "expires_at": created["quote_expires_at"],
        }
        body = {
            "user_authenticated": True,
            "takeover_nonce": nonce,
            "card_brand": "visa",
            "card_number": "4111111111110006",
            "expiry": "11/29",
            "cvv": "739",
            "cardholder": "Sandbox Tester",
            "idempotency_key": "http-attestation-test",
        }
        submit_path = f"{orders_path}/{order_id}/submit"
        with self.assertRaises(ApiError) as unconfigured:
            post(submit_path, {**body, "approval_proof": sign(scope)})
        self.assertEqual(unconfigured.exception.status, 403)

        app.services["payment_sandbox_approval_verifier"] = (
            lambda assertion, expected: hmac.compare_digest(assertion, sign(expected))
        )
        for bad_proof in (
            None, True, "invalid", sign({**scope, "principal": "user-2"}),
            sign({**scope, "merchant_id": "another-merchant"}),
            sign({**scope, "amount_minor": 1}), sign({**scope, "nonce": "earlier-challenge"}),
        ):
            with self.subTest(proof=bad_proof):
                with self.assertRaises(ApiError) as denied:
                    post(submit_path, {**body, "approval_proof": bad_proof})
                self.assertEqual(denied.exception.status, 403)
                self.assertNotIn(body["card_number"], str(denied.exception))
                rb = self.svc.get_order_readback(order_id, principal="user-1")
                self.assertEqual(rb["status"], "TAKEOVER_PENDING")
                self.assertEqual(rb["charge_count"], 0)

        st, submitted = post(submit_path, {**body, "approval_proof": sign(scope)})
        self.assertEqual((st, submitted["status"], submitted["charge_count"]), (200, "UNKNOWN", 1))
        reconcile_path = f"{orders_path}/{order_id}/reconcile"
        for _ in range(2):
            st, waiting = post(reconcile_path)
            self.assertEqual((st, waiting["status"], waiting["reason"]), (200, "UNKNOWN", "WAIT_PROVIDER_RECONCILE"))
            self.assertEqual(waiting["effect_id"], submitted["effect_id"])
            self.assertEqual(waiting["charge_count"], 1)
            self.assertTrue(waiting["reconcile_required"])
            self.assertFalse(waiting["reconciled"])
            self.assertIsNone(waiting["receipt_id"])
            self.assertEqual(waiting["genui_block"]["type"], "PaymentUnknownReconcile")

        def provider_readback(oid, effect_id):
            self.assertEqual((oid, effect_id), (order_id, submitted["effect_id"]))
            return {"status": "SUCCEEDED", "provider_tx_id": "sandbox-confirmed-tx"}

        app.services["payment_sandbox_reconcile_adapter"] = provider_readback
        st, reconciled = post(reconcile_path)
        self.assertEqual((st, reconciled["status"], reconciled["charge_count"]), (200, "SUCCEEDED", 1))
        self.assertTrue(reconciled["reconciled"])
        self.assertEqual(reconciled["genui_block"]["type"], "PaymentReceipt")
        with self.assertRaises(ApiError) as replay_denied:
            post(submit_path, body)
        self.assertEqual(replay_denied.exception.status, 403)
        st, replay = post(submit_path, {**body, "approval_proof": sign(scope)})
        self.assertEqual((st, replay["receipt_id"], replay["charge_count"]), (200, reconciled["receipt_id"], 1))
        self.assertTrue(replay["deduplicated"])

    def test_mgrs_e3_g12_mandatory_user_takeover_and_cross_user_isolation(self):
        order = self.svc.create_order(
            "user-1",
            merchant_id="m-1",
            merchant_name="KeyShop",
            items=self.items,
            currency="USD",
            provider="alipay_ai_pay",
        )
        challenge, gate = self.svc.request_user_takeover(order.order_id, principal="user-1")
        self.assertTrue(verify_commerce_block(gate, secret_key=self.svc.signing_key))
        self.assertTrue(gate["pause_observation"])
        self.assertTrue(order.passive_observation_paused)

        # Model / GenUI / unauthenticated user CANNOT self-approve
        for bad_actor in ("model", "genui", "assistant"):
            with self.assertRaises(MGRSE3G12Violation):
                self.svc.confirm_user_takeover(
                    order.order_id,
                    principal="user-1",
                    takeover_nonce=challenge.takeover_nonce,
                    actor=bad_actor,
                    user_authenticated=True,
                )
        with self.assertRaises(MGRSE3G12Violation):
            self.svc.confirm_user_takeover(
                order.order_id,
                principal="user-1",
                takeover_nonce=challenge.takeover_nonce,
                actor="user",
                user_authenticated=False,
            )

        # Executing without approval or with actor='model' fails
        with self.assertRaises(MGRSE3G12Violation):
            self.svc.execute_payment(order.order_id, principal="user-1", approval=None, idempotency_key="pay-1")

        # Cross-user takeover rejected
        with self.assertRaises(CrossUserPaymentIsolationError):
            self.svc.confirm_user_takeover(
                order.order_id,
                principal="user-2",
                takeover_nonce=challenge.takeover_nonce,
                actor="user",
                user_authenticated=True,
            )

        # Valid user takeover succeeds
        approval = self.svc.confirm_user_takeover(
            order.order_id,
            principal="user-1",
            takeover_nonce=challenge.takeover_nonce,
            actor="user",
            user_authenticated=True,
        )
        self.assertFalse(order.passive_observation_paused)
        with self.assertRaises(MGRSE3G12Violation):
            self.svc.execute_payment(order.order_id, principal="user-1", approval=approval, idempotency_key="pay-1", actor="model")

        res = self.svc.execute_payment(order.order_id, principal="user-1", approval=approval, idempotency_key="pay-1", actor="user")
        self.assertEqual(res["status"], "SUCCEEDED")
        self.assertTrue(verify_commerce_block(res["genui_block"], secret_key=self.svc.signing_key))

    def test_quote_expiry_and_price_change_reconfirmation(self):
        order = self.svc.create_order(
            "user-1",
            merchant_id="m-1",
            merchant_name="KeyShop",
            items=self.items,
            currency="USD",
            provider="visa_intelligent_commerce",
            quote_ttl_seconds=60,
        )
        challenge1, _ = self.svc.request_user_takeover(order.order_id, principal="user-1")
        approval1 = self.svc.confirm_user_takeover(
            order.order_id, principal="user-1", takeover_nonce=challenge1.takeover_nonce, actor="user", user_authenticated=True
        )

        # Price changes before execute: invalidates prior approval & emits signed PriceChangeAlert
        alert = self.svc.check_price_or_refresh(order.order_id, principal="user-1", provider_quote_minor=10500)
        self.assertIsNotNone(alert)
        self.assertTrue(verify_commerce_block(alert, secret_key=self.svc.signing_key))
        self.assertEqual(alert["previous_amount_minor"], 9900)
        self.assertEqual(alert["current_amount_minor"], 10500)

        with self.assertRaises(PriceChangeReconfirmRequiredError):
            self.svc.execute_payment(order.order_id, principal="user-1", approval=approval1, idempotency_key="pay-pc-1")

        # User must re-confirm after price change
        challenge2, _ = self.svc.request_user_takeover(order.order_id, principal="user-1")
        approval2 = self.svc.confirm_user_takeover(
            order.order_id, principal="user-1", takeover_nonce=challenge2.takeover_nonce, actor="user", user_authenticated=True
        )

        # Advance past quote expiry -> rejected
        self.clock.advance(61)
        with self.assertRaises(QuoteExpiredError):
            self.svc.execute_payment(order.order_id, principal="user-1", approval=approval2, idempotency_key="pay-pc-2")

    def test_ack_loss_unknown_reconciliation_never_double_charges(self):
        order = self.svc.create_order(
            "user-1",
            merchant_id="m-1",
            merchant_name="KeyShop",
            items=self.items,
            currency="USD",
            provider="ap2",
        )
        ch, _ = self.svc.request_user_takeover(order.order_id, principal="user-1")
        apr = self.svc.confirm_user_takeover(
            order.order_id, principal="user-1", takeover_nonce=ch.takeover_nonce, actor="user", user_authenticated=True
        )

        charge_calls = []

        def ack_lost_adapter(req):
            charge_calls.append(req)
            raise AckLostError("network_timeout_after_dispatch")

        res = self.svc.execute_payment(
            order.order_id, principal="user-1", approval=apr, idempotency_key="idem-ack-1", adapter=ack_lost_adapter
        )
        self.assertEqual(res["status"], "UNKNOWN")
        self.assertTrue(res["reconcile_required"])
        self.assertTrue(verify_commerce_block(res["genui_block"], secret_key=self.svc.signing_key))
        self.assertEqual(len(charge_calls), 1)

        # Retrying payment while UNKNOWN MUST be blocked (never double charge!)
        with self.assertRaises(DoubleChargePreventedError):
            self.svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="idem-ack-1")
        with self.assertRaises(DoubleChargePreventedError):
            self.svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="idem-ack-2")
        self.assertEqual(len(charge_calls), 1)

        # Reconcile reads back actual provider result by (order_id, effect_id)
        reconciled = self.svc.reconcile_unknown_payment(
            order.order_id,
            principal="user-1",
            adapter=lambda oid, eid: {"status": "SUCCEEDED", "provider_tx_id": f"ap2_{eid}"},
        )
        self.assertEqual(reconciled["status"], "SUCCEEDED")
        self.assertTrue(verify_commerce_block(reconciled["genui_block"], secret_key=self.svc.signing_key))
        self.assertEqual(len(charge_calls), 1)

        # Refund requires user takeover and respects captured amount
        rch, _ = self.svc.request_user_takeover(order.order_id, principal="user-1", intent="refund")
        with self.assertRaises(MGRSE3G12Violation):
            self.svc.refund_payment(order.order_id, principal="user-1", approval=None, idempotency_key="ref-1")
        rapr = self.svc.confirm_user_takeover(
            order.order_id, principal="user-1", takeover_nonce=rch.takeover_nonce, actor="user", user_authenticated=True
        )
        ref_res = self.svc.refund_payment(order.order_id, principal="user-1", approval=rapr, idempotency_key="ref-1")
        self.assertEqual(ref_res["status"], "REFUNDED")

    def test_sensitive_field_redactor_and_observation_pause(self):
        raw_payload = {
            "order_ref": "ord-123",
            "card_number": "4111-1111-1111-1111",
            "cvv": "789",
            "pin": "1234",
            "pay_password": "secret-pay-pw",
            "note": "User typed pan=4111111111111111 cvv=321 sk_live_abcdefghijklmnop",
        }
        self.assertTrue(contains_sensitive_payment_fields(raw_payload))
        with self.assertRaises(SensitiveDataLeakageError):
            sign_commerce_block({"type": "CheckoutSummary", **raw_payload}, secret_key=self.svc.signing_key)

        redacted = self.svc.sanitize_model_context(raw_payload)
        serialized = json.dumps(redacted)
        self.assertNotIn("4111", serialized)
        self.assertNotIn("789", serialized)
        self.assertNotIn("1234", serialized)
        self.assertNotIn("secret-pay-pw", serialized)
        self.assertNotIn("sk_live_", serialized)
        self.assertEqual(redacted["order_ref"], "ord-123")

        order = self.svc.create_order(
            "user-1", merchant_id="m-1", merchant_name="KeyShop", items=self.items, currency="USD", provider="ucp"
        )
        self.assertFalse(order.passive_observation_paused)
        with self.svc.sensitive_input_guard(order.order_id, principal="user-1") as guard:
            self.assertTrue(guard["passive_observation_paused"])
            self.assertTrue(guard["screenshot_streaming_paused"])
            self.assertTrue(order.passive_observation_paused)
        self.assertFalse(order.passive_observation_paused)

    def test_quotes_takeover_and_reconfirmation_display_currency_units(self):
        for currency, unit, expected, next_expected in (
            ("KRW", 2610000, "2610000 KRW", "2610100 KRW"),
            ("JPY", 500, "500 JPY", "600 JPY"),
            ("USD", 500, "5.00 USD", "6.00 USD"),
            ("CNY", 500, "5.00 CNY", "6.00 CNY"),
        ):
            with self.subTest(currency=currency):
                items = [{"sku": "sku", "title": "Fixture", "quantity": 1, "unit_price_minor": unit}]
                order = self.svc.create_order("user-1", merchant_id="test", merchant_name="Fixture", items=items, currency=currency)
                quote = self.svc.build_checkout_summary_block(order.order_id, principal="user-1")
                self.assertEqual((quote["amount_minor"], quote["amount_display"]), (unit, expected))
                _, gate = self.svc.request_user_takeover(order.order_id, principal="user-1")
                self.assertEqual((gate["amount_minor"], gate["amount_display"]), (unit, expected))
                alert = self.svc.check_price_or_refresh(order.order_id, principal="user-1", provider_quote_minor=unit + 100)
                self.assertEqual(alert["previous_amount_display"], expected)
                self.assertEqual(alert["current_amount_display"], next_expected)
                challenge, _ = self.svc.request_user_takeover(order.order_id, principal="user-1")
                approval = self.svc.confirm_user_takeover(
                    order.order_id, principal="user-1", takeover_nonce=challenge.takeover_nonce,
                    actor="user", user_authenticated=True,
                )
                receipt = self.svc.execute_payment(
                    order.order_id, principal="user-1", approval=approval, idempotency_key="currency-test"
                )["genui_block"]
                self.assertEqual((receipt["amount_minor"], receipt["amount_display"]), (unit + 100, next_expected))

    def test_python_signed_receipt_validates_in_node_validate_mjs(self):
        order = self.svc.create_order(
            "user-1", merchant_id="m-1", merchant_name="KeyShop", items=self.items, currency="USD", provider="stripe"
        )
        ch, _ = self.svc.request_user_takeover(order.order_id, principal="user-1")
        apr = self.svc.confirm_user_takeover(
            order.order_id, principal="user-1", takeover_nonce=ch.takeover_nonce, actor="user", user_authenticated=True
        )
        res = self.svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="xlang-1")
        receipt = res["genui_block"]

        backend = Path(__file__).resolve().parents[3]
        product = backend.parent if backend.name == "backend" else backend
        validate_mjs = product / "frontend" / "web" / "shared" / "genui" / "validate.mjs"
        proc = subprocess.run(
            ["node", str(validate_mjs)],
            input=json.dumps({
                "operation": "validate_commerce",
                "commerce_block": receipt,
                "secret_key": self.svc.signing_key,
            }),
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["valid"], out["diagnostics"])

        # Tamper amount -> Node validator MUST reject
        tampered = {**receipt, "amount_minor": 1}
        proc_bad = subprocess.run(
            ["node", str(validate_mjs)],
            input=json.dumps({
                "operation": "validate_commerce",
                "commerce_block": tampered,
                "secret_key": self.svc.signing_key,
            }),
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc_bad.returncode, 0, proc_bad.stderr)
        out_bad = json.loads(proc_bad.stdout)
        self.assertFalse(out_bad["valid"])
        self.assertIn("payment_block_signature_invalid", out_bad["diagnostics"])

    def test_sandbox_mode_false_denied_fail_closed(self):
        with self.assertRaises(PaymentSandboxError) as ctx_init:
            PaymentSandboxService(sandbox_mode=False)
        self.assertEqual(ctx_init.exception.code, "SANDBOX_ONLY_MODE")

        with self.assertRaises(PaymentSandboxError) as ctx_order:
            self.svc.create_order(
                "user-1",
                merchant_id="m-1",
                merchant_name="KeyShop",
                items=self.items,
                currency="USD",
                sandbox_mode=False,
            )
        self.assertEqual(ctx_order.exception.code, "SANDBOX_ONLY_MODE")

    def test_sandbox_card_brands_luhn_prefix_expiry_cvv_validation(self):
        self.assertEqual(SANDBOX_CARD_BRANDS, ("visa", "mastercard", "unionpay"))

        valid_cards = [
            ("visa", "4111 1111 1111 0006", "11/29", "739", "0006"),
            ("mastercard", "5500-0000-0000-0004", "08/30", "842", "0004"),
            ("mastercard", "2221000000000009", "09/29", "9142", "0009"),
            ("unionpay", "6200000000000005", "12/28", "651", "0005"),
            ("unionpay", "6221260000000000001", "05/31", "4821", "0001"),
        ]
        for idx, (brand, pan, exp, cvv, last4) in enumerate(valid_cards):
            with self.subTest(brand=brand, idx=idx):
                order = self.svc.create_order(
                    "user-1",
                    merchant_id="m-1",
                    merchant_name="KeyShop",
                    items=self.items,
                    currency="CNY" if brand == "unionpay" else "USD",
                    provider="stripe",
                )
                selected = self.svc.select_card_brand(order.order_id, principal="user-1", card_brand=brand)
                self.assertEqual(selected.card_brand, brand)
                summary = self.svc.build_checkout_summary_block(order.order_id, principal="user-1")
                self.assertEqual(summary["card_brand"], brand)
                self.assertEqual(summary["supported_brands"], ["visa", "mastercard", "unionpay"])

                ch, gate = self.svc.request_user_takeover(order.order_id, principal="user-1")
                self.assertTrue(verify_commerce_block(gate, secret_key=self.svc.signing_key))
                self.assertEqual(gate["supported_brands"], ["visa", "mastercard", "unionpay"])

                res = self.svc.submit_sandbox_takeover(
                    order.order_id,
                    principal="user-1",
                    takeover_nonce=ch.takeover_nonce,
                    card_brand=brand,
                    card_number=pan,
                    expiry=exp,
                    cvv=cvv,
                    cardholder="Zhang San",
                    idempotency_key=f"idem-brand-{idx}",
                )
                self.assertEqual(res["status"], "SUCCEEDED")
                self.assertEqual(res["card_brand"], brand)
                self.assertEqual(res["payment_method_last4"], last4)
                self.assertEqual(res["charge_count"], 1)
                self.assertFalse(res["deduplicated"])
                self.assertTrue(verify_commerce_block(res["genui_block"], secret_key=self.svc.signing_key))
                self.assertEqual(res["genui_block"]["card_brand"], brand)
                self.assertEqual(res["genui_block"]["payment_method_last4"], last4)

        # Reject invalid Luhn, mismatched brand prefix, expired date, bad CVV, empty cardholder
        bad_cases = [
            ("visa", "4111111111110007", "11/29", "739", "Alice", "INVALID_CARD_NUMBER"),  # bad Luhn
            ("visa", "5500000000000004", "11/29", "739", "Alice", "INVALID_CARD_NUMBER"),  # MC PAN for Visa
            ("mastercard", "4111111111110006", "11/29", "739", "Alice", "INVALID_CARD_NUMBER"),  # Visa PAN for MC
            ("unionpay", "4111111111110006", "11/29", "739", "Alice", "INVALID_CARD_NUMBER"),  # Visa PAN for UnionPay
            ("unionpay", "620000000000005", "11/29", "739", "Alice", "INVALID_CARD_NUMBER"),  # 15 digits too short
            ("visa", "4111111111110006", "01/25", "739", "Alice", "INVALID_CARD_EXPIRY"),  # expired
            ("visa", "4111111111110006", "13/29", "739", "Alice", "INVALID_CARD_EXPIRY"),  # invalid month
            ("visa", "4111111111110006", "11/29", "12", "Alice", "INVALID_CVV"),  # short CVV
            ("visa", "4111111111110006", "11/29", "739", "   ", "INVALID_CARDHOLDER"),  # empty holder
        ]
        order_err = self.svc.create_order(
            "user-1", merchant_id="m-1", merchant_name="KeyShop", items=self.items, currency="USD",
        )
        ch_err, _ = self.svc.request_user_takeover(order_err.order_id, principal="user-1")
        for brand, pan, exp, cvv, holder, expected_code in bad_cases:
            with self.subTest(expected_code=expected_code, brand=brand, pan_prefix=pan[:4]):
                with self.assertRaises(PaymentSandboxError) as exc_ctx:
                    self.svc.submit_sandbox_takeover(
                        order_err.order_id,
                        principal="user-1",
                        takeover_nonce=ch_err.takeover_nonce,
                        card_brand=brand,
                        card_number=pan,
                        expiry=exp,
                        cvv=cvv,
                        cardholder=holder,
                        idempotency_key="idem-bad",
                    )
                self.assertEqual(exc_ctx.exception.code, expected_code)
        # Challenge remains unconsumed after card validation failure
        self.assertEqual(self.svc.get_order_readback(order_err.order_id, principal="user-1")["status"], "TAKEOVER_PENDING")

    def test_cold_sqlite_restart_readback_idempotent_replay_and_zero_pan_cvv_leak(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "payment_sandbox.sqlite3"
            key_path = Path(td) / "payment_sandbox_hmac.key"

            svc1 = PaymentSandboxService(
                state_db_path=db_path,
                signing_key_path=key_path,
                clock=self.clock,
            )
            try:
                self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)
                conn = sqlite3.connect(str(db_path))
                try:
                    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                    self.assertEqual(str(mode).lower(), "wal")
                finally:
                    conn.close()

                order = svc1.create_order(
                    "user-1",
                    merchant_id="m-union",
                    merchant_name="UnionShop",
                    items=self.items,
                    currency="CNY",
                    provider="alipay_ai_pay",
                )
                svc1.select_card_brand(order.order_id, principal="user-1", card_brand="unionpay")
                ch, _ = svc1.request_user_takeover(order.order_id, principal="user-1")

                pending_rb = svc1.get_order_readback(order.order_id, principal="user-1")
                self.assertEqual(pending_rb["status"], "TAKEOVER_PENDING")
                self.assertEqual(pending_rb["genui_block"]["type"], "UserTakeoverGate")
                self.assertEqual(pending_rb["charge_count"], 0)

                secret_pan = "6221260000000000001"
                secret_cvv = "9472"
                secret_exp = "11/29"
                secret_holder = "Li Si"

                res1 = svc1.submit_sandbox_takeover(
                    order.order_id,
                    principal="user-1",
                    takeover_nonce=ch.takeover_nonce,
                    card_brand="unionpay",
                    card_number=secret_pan,
                    expiry=secret_exp,
                    cvv=secret_cvv,
                    cardholder=secret_holder,
                    idempotency_key="idem-cold-1",
                )
                self.assertEqual(res1["status"], "SUCCEEDED")
                self.assertEqual(res1["charge_count"], 1)
                self.assertFalse(res1["deduplicated"])
                self.assertEqual(res1["card_brand"], "unionpay")
                self.assertEqual(res1["payment_method_last4"], "0001")
            finally:
                svc1.close()

            # Cold restart with fresh PaymentSandboxService pointing to same SQLite & HMAC key files
            svc2 = PaymentSandboxService(
                state_db_path=db_path,
                signing_key_path=key_path,
                clock=self.clock,
            )
            try:
                rb2 = svc2.get_order_readback(order.order_id, principal="user-1")
                self.assertEqual(rb2["status"], "SUCCEEDED")
                self.assertEqual(rb2["card_brand"], "unionpay")
                self.assertEqual(rb2["payment_method_last4"], "0001")
                self.assertEqual(rb2["charge_count"], 1)
                self.assertEqual(rb2["receipt_id"], res1["receipt_id"])
                self.assertEqual(rb2["effect_id"], res1["effect_id"])
                self.assertEqual(rb2["genui_block"]["type"], "PaymentReceipt")
                self.assertTrue(verify_commerce_block(rb2["genui_block"], secret_key=svc2.signing_key))

                # Idempotent replay after cold restart MUST NOT double-charge
                replay = svc2.submit_sandbox_takeover(
                    order.order_id,
                    principal="user-1",
                    takeover_nonce=ch.takeover_nonce,
                    card_brand="unionpay",
                    card_number=secret_pan,
                    expiry=secret_exp,
                    cvv=secret_cvv,
                    cardholder=secret_holder,
                    idempotency_key="idem-cold-1",
                )
                self.assertTrue(replay["deduplicated"])
                self.assertTrue(replay["idempotent_replay"])
                self.assertEqual(replay["charge_count"], 1)
                self.assertEqual(replay["receipt_id"], res1["receipt_id"])
                self.assertEqual(replay["effect_id"], res1["effect_id"])

                # Audit logs must never contain PAN, CVV, expiry, or cardholder
                audit_dump = json.dumps(svc2.get_audit_logs(), ensure_ascii=False)
                for forbidden in (secret_pan, "622126", secret_cvv, secret_exp, secret_holder):
                    self.assertNotIn(forbidden, audit_dump)
            finally:
                svc2.close()

            # Raw-byte scan of SQLite DB + WAL/SHM files must show ZERO PAN/CVV/expiry strings
            hex_tokens = {
                res1["effect_id"].encode("ascii"),
                res1["genui_block"]["host_signature"].encode("ascii"),
                ch.takeover_nonce.encode("ascii"),
            }
            for candidate in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
                if candidate.exists():
                    raw_bytes = candidate.read_bytes()
                    scrubbed = raw_bytes
                    for tok in hex_tokens:
                        scrubbed = scrubbed.replace(tok, b"<HEX>")
                    for secret in (b"6221260000000000001", b"622126", b"9472", b"11/29", b"Li Si"):
                        self.assertNotIn(secret, scrubbed, f"Sensitive bytes {secret!r} leaked in {candidate.name}")


if __name__ == "__main__":
    unittest.main()
