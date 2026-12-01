"""Tests for PAY01-PAY02: Payment Sandbox, Quote/Price Reconfirm, ACK-Loss UNKNOWN, MGRS E3/G12 & Redaction."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import unittest

from deploy.mimi_cli.payment_sandbox import (
    AckLostError,
    CrossUserPaymentIsolationError,
    DoubleChargePreventedError,
    MGRSE3G12Violation,
    PAYMENT_PROVIDERS,
    PaymentSandboxService,
    PriceChangeReconfirmRequiredError,
    QuoteExpiredError,
    SensitiveDataLeakageError,
    ServerAuthoritativeAmountMismatch,
    contains_sensitive_payment_fields,
    redact_sensitive_payment_data,
    sign_commerce_block,
    verify_commerce_block,
)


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


if __name__ == "__main__":
    unittest.main()
