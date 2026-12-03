"""Tests for PAY03: Cross-Surface Payment & Auth Handoff (Mimi Life + Computer Use / WPE)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import json
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import unittest

from deploy.mimi_cli.payment_handoff import (
    AUTH_TYPES,
    CAPABILITY_ID,
    HANDOFF_KINDS,
    HANDOFF_STATES,
    PAYMENT_CHANNELS,
    REFERENCE_PROVENANCE,
    TASK_SURFACES,
    CrossPrincipalAccessError,
    InvalidHandoffStateError,
    MerchantReadbackError,
    NonceReplayError,
    PaymentHandoffError,
    PaymentHandoffService,
    UntrustedOriginError,
    classify_wpe_redirect,
    compute_auth_context_hash,
)
from deploy.mimi_cli.payment_sandbox import (
    MGRSE3G12Violation,
    SensitiveDataLeakageError,
    canonical_payload_json,
    verify_commerce_block,
)
from frontend.server.app import App, Request
from frontend.server.features.payment_handoff import register as register_payment_handoff
from server.shared.transport import ApiError


REPO_ROOT = Path(__file__).resolve().parents[3]


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class PaymentHandoffPAY03Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.svc = PaymentHandoffService(
            signing_key="test-pay03-hmac-key-v18",
            relay_base_url="https://relay.example.test",
            universal_link_base_url="https://links.example.test",
            clock=self.clock,
        )
        self.svc.register_paired_device(
            principal="user-alice",
            device_id="dev-alice-ios",
            platform="ios",
            device_name="Alice iPhone",
            reachable=True,
            installed_channels=PAYMENT_CHANNELS,
        )
        self.svc.register_paired_device(
            principal="user-bob",
            device_id="dev-bob-android",
            platform="android",
            device_name="Bob Pixel",
            reachable=True,
            installed_channels=PAYMENT_CHANNELS,
            app_package="com.merchant.wallet",
            signing_cert_sha256="a" * 64,
        )
        self.svc.register_merchant(
            merchant_id="merch-shop",
            merchant_name="Example Shop",
            merchant_origin="https://checkout.merchant.example",
            allowed_app_origins=("https://app.merchant.example",),
        )

    def test_capability_channels_auth_types_and_custody_separation(self):
        self.assertEqual(CAPABILITY_ID, "PAY03")
        self.assertEqual(
            PAYMENT_CHANNELS,
            ("wechat_pay", "alipay", "apple_pay", "google_pay", "saved_merchant_card", "raw_merchant_qr",
             "paypal", "shop_pay"),
        )
        self.assertEqual(HANDOFF_KINDS, ("payment", "auth"))
        self.assertEqual(AUTH_TYPES, ("oauth_login", "sms_otp", "bank_auth", "passkey"))
        self.assertIn("mimi_life", TASK_SURFACES)
        self.assertIn("computer_use", TASK_SURFACES)
        self.assertIn("wpe", TASK_SURFACES)
        self.assertEqual(
            HANDOFF_STATES,
            (
                "CREATED",
                "AWAITING_USER_APPROVAL",
                "DISPATCHED_TO_DEVICE",
                "LOCAL_CASHIER_OR_QR",
                "DEVICE_LAUNCHED",
                "RETURNED_PENDING_MERCHANT_READBACK",
                "CONFIRMED_PAID",
                "MERCHANT_FAILED",
                "RECONCILIATION_UNKNOWN",
                "FALLBACK_MANUAL_TAKEOVER",
                "CANCELLED",
                "EXPIRED",
            ),
        )
        for key in ("ios", "android", "macos", "wpe", "remote_relay"):
            self.assertIn(key, REFERENCE_PROVENANCE)

        # Reject Yongen custody or T0 top-up/subscription mixing (PAY01/PAY02)
        with self.assertRaises(PaymentHandoffError) as exc1:
            self.svc.create_session(
                "user-alice",
                order_id="ord-1",
                channel="wechat_pay",
                merchant_id="merch-shop",
                target_url="https://checkout.merchant.example/pay/1",
                amount_minor=1200,
                paired_device_id="dev-alice-ios",
                yongen_custody=True,
            )
        self.assertEqual(exc1.exception.code, "YONGEN_CUSTODY_FORBIDDEN")

        for forbidden_scope in ("t0_topup", "t0_subscription", "pay01", "pay02"):
            with self.assertRaises(PaymentHandoffError) as exc2:
                self.svc.create_session(
                    "user-alice",
                    order_id="ord-1",
                    channel="alipay",
                    merchant_id="merch-shop",
                    target_url="https://checkout.merchant.example/pay/1",
                    amount_minor=1200,
                    paired_device_id="dev-alice-ios",
                    billing_scope=forbidden_scope,
                )
            self.assertEqual(exc2.exception.code, "T0_BILLING_SCOPE_MIXING_FORBIDDEN")

        # Verify all 6 payment channels across Mimi Life + Computer Use / WPE
        for idx, ch in enumerate(PAYMENT_CHANNELS):
            surface = "mimi_life" if idx % 2 == 0 else "wpe"
            sess = self.svc.create_session(
                "user-alice",
                order_id=f"ord-ch-{idx}",
                task_id=f"task-{idx}",
                task_surface=surface,
                handoff_kind="payment",
                channel=ch,
                merchant_id="merch-shop",
                target_url=f"https://checkout.merchant.example/pay/{ch}",
                amount_minor=2500 + idx,
                currency="CNY",
                paired_device_id="dev-alice-ios",
            )
            rb = self.svc.get_session_readback(sess.handoff_id, principal="user-alice")
            self.assertEqual(rb["merchant_of_record"], "third_party_merchant")
            self.assertFalse(rb["yongen_custody"])
            self.assertTrue(rb["excluded_from_t0_topup"])
            self.assertEqual(rb["status"], "AWAITING_USER_APPROVAL")

    def test_origin_enforcement_context_binding_and_cross_principal_isolation(self):
        # Untrusted / spoofed origins MUST be rejected
        bad_urls = [
            "https://evil.example/pay/1",
            "https://checkout.merchant.example.evil.example/pay/1",
            "http://checkout.merchant.example/pay/1",
            "https://user:pass@checkout.merchant.example/pay/1",
            "javascript:alert(1)",
        ]
        for bad_url in bad_urls:
            with self.assertRaises(UntrustedOriginError):
                self.svc.create_session(
                    "user-alice",
                    order_id="ord-bad-url",
                    channel="wechat_pay",
                    merchant_id="merch-shop",
                    target_url=bad_url,
                    amount_minor=500,
                    paired_device_id="dev-alice-ios",
                )

        # Cross-principal device access MUST be denied
        with self.assertRaises(CrossPrincipalAccessError):
            self.svc.create_session(
                "user-alice",
                order_id="ord-cross-dev",
                channel="wechat_pay",
                merchant_id="merch-shop",
                target_url="https://checkout.merchant.example/pay/2",
                amount_minor=500,
                paired_device_id="dev-bob-android",
            )

        sess = self.svc.create_session(
            "user-alice",
            order_id="ord-bind-1",
            task_surface="computer_use",
            channel="alipay",
            merchant_id="merch-shop",
            target_url="https://checkout.merchant.example/pay/bind-1",
            amount_minor=1990,
            currency="CNY",
            paired_device_id="dev-alice-ios",
        )
        expected_hash = compute_auth_context_hash(
            principal="user-alice",
            order_id="ord-bind-1",
            handoff_id=sess.handoff_id,
            merchant_origin="https://checkout.merchant.example",
            handoff_kind="payment",
            channel_or_auth_type="alipay",
            amount_minor=1990,
            currency="CNY",
            task_id="task-default",
            task_surface="computer_use",
            paired_device_id="dev-alice-ios",
        )
        self.assertEqual(sess.auth_context_hash, expected_hash)

        # Cross-principal session access denied
        with self.assertRaises(CrossPrincipalAccessError):
            self.svc.get_session_readback(sess.handoff_id, principal="user-bob")
        with self.assertRaises(CrossPrincipalAccessError):
            self.svc.approve_handoff(sess.handoff_id, principal="user-bob", actor="user", user_authenticated=True)

    def test_mgrs_approval_required_and_sensitive_fields_blocked(self):
        # Sensitive fields (PAN / CVV / PIN) rejected on create
        with self.assertRaises(SensitiveDataLeakageError):
            self.svc.create_session(
                "user-alice",
                order_id="ord-pan",
                channel="saved_merchant_card",
                merchant_id="merch-shop",
                target_url="https://checkout.merchant.example/pay/pan",
                amount_minor=1000,
                paired_device_id="dev-alice-ios",
                metadata={"cvv": "842", "card_number": "4111111111110006"},
            )

        sess = self.svc.create_session(
            "user-alice",
            order_id="ord-mgrs",
            task_surface="wpe",
            channel="apple_pay",
            merchant_id="merch-shop",
            target_url="https://checkout.merchant.example/pay/mgrs",
            amount_minor=8800,
            paired_device_id="dev-alice-ios",
        )
        # Dispatch before approval blocked
        with self.assertRaises(MGRSE3G12Violation):
            self.svc.dispatch_handoff(sess.handoff_id, principal="user-alice")

        # Model / auto approval blocked
        for bad_actor in ("model", "assistant", "genui", "agent"):
            with self.assertRaises(MGRSE3G12Violation):
                self.svc.approve_handoff(
                    sess.handoff_id,
                    principal="user-alice",
                    actor=bad_actor,
                    user_authenticated=True,
                )
        with self.assertRaises(MGRSE3G12Violation):
            self.svc.approve_handoff(
                sess.handoff_id,
                principal="user-alice",
                actor="user",
                user_authenticated=False,
            )
        for flag in ("model_approved", "auto_approve", "skip_user_takeover"):
            with self.assertRaises(MGRSE3G12Violation):
                self.svc.approve_handoff(
                    sess.handoff_id,
                    principal="user-alice",
                    actor="user",
                    user_authenticated=True,
                    extra_flags={flag: True},
                )

    def test_critical_callback_never_marks_paid_requires_readback_and_blocks_nonce_replay(self):
        sess = self.svc.create_session(
            "user-alice",
            order_id="ord-flow-1",
            task_id="task-wpe-99",
            task_surface="wpe",
            handoff_kind="payment",
            channel="wechat_pay",
            merchant_id="merch-shop",
            target_url="https://checkout.merchant.example/pay/flow-1",
            app_launch_url="weixin://wap/pay?prepayid=123",
            amount_minor=3600,
            currency="CNY",
            paired_device_id="dev-alice-ios",
        )
        self.svc.approve_handoff(sess.handoff_id, principal="user-alice", actor="user", user_authenticated=True)
        dispatched = self.svc.dispatch_handoff(
            sess.handoff_id,
            principal="user-alice",
            mark_device_launched=True,
        )
        self.assertEqual(dispatched["status"], "DEVICE_LAUNCHED")
        self.assertTrue(dispatched["wpe_paused"])
        self.assertTrue(dispatched["passive_observation_paused"])
        nonce = dispatched["nonce"]
        self.assertTrue(nonce)

        # Tampered context hash / order_id / device rejected
        with self.assertRaises(PaymentHandoffError):
            self.svc.handle_app_return_callback(
                sess.handoff_id,
                principal="user-alice",
                order_id="ord-wrong",
                nonce=nonce,
                auth_context_hash=sess.auth_context_hash,
                paired_device_id="dev-alice-ios",
            )
        with self.assertRaises(PaymentHandoffError):
            self.svc.handle_app_return_callback(
                sess.handoff_id,
                principal="user-alice",
                order_id="ord-flow-1",
                nonce=nonce,
                auth_context_hash="deadbeef" * 8,
                paired_device_id="dev-alice-ios",
            )

        # CRITICAL: Even if callback claims paid=True and claimed_status="CONFIRMED_PAID",
        # state MUST transition strictly to RETURNED_PENDING_MERCHANT_READBACK!
        returned = self.svc.handle_app_return_callback(
            sess.handoff_id,
            principal="user-alice",
            order_id="ord-flow-1",
            nonce=nonce,
            auth_context_hash=sess.auth_context_hash,
            paired_device_id="dev-alice-ios",
            callback_url="mimi://handoff/return",
            claimed_status="CONFIRMED_PAID",
            paid=True,
        )
        self.assertEqual(returned["status"], "RETURNED_PENDING_MERCHANT_READBACK")
        self.assertFalse(returned["paid"])
        self.assertTrue(returned["requires_merchant_readback"])
        self.assertTrue(returned["callback_claims_ignored"])
        self.assertTrue(returned["nonce_spent"])
        self.assertIsNone(returned["nonce"])
        self.assertFalse(returned["task_resumed"])
        self.assertIsNone(returned["receipt_id"])

        # Replay of spent nonce MUST be rejected
        with self.assertRaises(NonceReplayError):
            self.svc.handle_app_return_callback(
                sess.handoff_id,
                principal="user-alice",
                order_id="ord-flow-1",
                nonce=nonce,
                auth_context_hash=sess.auth_context_hash,
                paired_device_id="dev-alice-ios",
            )

        # Missing merchant_order_readback verifier MUST fail closed
        with self.assertRaises(MerchantReadbackError) as exc_rb:
            self.svc.verify_merchant_order_readback(sess.handoff_id, principal="user-alice")
        self.assertEqual(exc_rb.exception.code, "WAIT_MERCHANT_READBACK")

        # Real merchant_order_readback from mismatched origin MUST fail closed
        with self.assertRaises(UntrustedOriginError):
            self.svc.verify_merchant_order_readback(
                sess.handoff_id,
                principal="user-alice",
                merchant_order_readback=lambda s: {
                    "order_id": s.order_id,
                    "merchant_origin": "https://evil.example",
                    "verified": True,
                    "merchant_status": "PAID",
                    "amount_minor": s.amount_minor,
                    "currency": s.currency,
                },
            )

        # Real merchant_order_readback confirming payment -> CONFIRMED_PAID + task resume + signed receipt
        confirmed = self.svc.verify_merchant_order_readback(
            sess.handoff_id,
            principal="user-alice",
            merchant_order_readback=lambda s: {
                "order_id": s.order_id,
                "merchant_origin": s.merchant_origin,
                "verified": True,
                "merchant_status": "PAID",
                "amount_minor": s.amount_minor,
                "currency": s.currency,
                "merchant_tx_id": "wx_tx_9001",
            },
        )
        self.assertEqual(confirmed["status"], "CONFIRMED_PAID")
        self.assertTrue(confirmed["paid"])
        self.assertTrue(confirmed["task_resumed"])
        self.assertFalse(confirmed["wpe_paused"])
        self.assertFalse(confirmed["passive_observation_paused"])
        self.assertEqual(confirmed["merchant_tx_id"], "wx_tx_9001")
        self.assertIsNotNone(confirmed["receipt_id"])
        self.assertTrue(verify_commerce_block(confirmed["receipt_block"], secret_key=self.svc.signing_key))
        self.assertFalse(confirmed["receipt_block"]["yongen_custody"])
        self.assertEqual(confirmed["receipt_block"]["merchant_of_record"], "third_party_merchant")

    def test_auth_handoff_all_types_and_readback_outcomes(self):
        for auth_type in AUTH_TYPES:
            sess = self.svc.create_session(
                "user-alice",
                order_id=f"auth-{auth_type}",
                task_surface="mimi_life",
                handoff_kind="auth",
                auth_type=auth_type,
                merchant_id="merch-shop",
                target_url=f"https://checkout.merchant.example/auth/{auth_type}",
                paired_device_id="dev-alice-ios",
            )
            self.svc.approve_handoff(sess.handoff_id, principal="user-alice", actor="user", user_authenticated=True)
            d = self.svc.dispatch_handoff(sess.handoff_id, principal="user-alice")
            r = self.svc.handle_app_return_callback(
                sess.handoff_id,
                principal="user-alice",
                order_id=sess.order_id,
                nonce=d["nonce"],
                auth_context_hash=sess.auth_context_hash,
                paired_device_id="dev-alice-ios",
                claimed_status="AUTH_VERIFIED",
                paid=True,
            )
            self.assertEqual(r["status"], "RETURNED_PENDING_MERCHANT_READBACK")
            self.assertFalse(r["auth_verified"])

            if auth_type == "sms_otp":
                # Timeout -> RECONCILIATION_UNKNOWN -> later MERCHANT_FAILED
                def _timeout(_s):
                    raise TimeoutError("merchant readback timeout")

                unk = self.svc.verify_merchant_order_readback(
                    sess.handoff_id,
                    principal="user-alice",
                    merchant_order_readback=_timeout,
                )
                self.assertEqual(unk["status"], "RECONCILIATION_UNKNOWN")
                failed = self.svc.verify_merchant_order_readback(
                    sess.handoff_id,
                    principal="user-alice",
                    merchant_order_readback=lambda s: {
                        "order_id": s.order_id,
                        "merchant_origin": s.merchant_origin,
                        "verified": False,
                        "merchant_status": "AUTH_FAILED",
                    },
                )
                self.assertEqual(failed["status"], "MERCHANT_FAILED")
                self.assertFalse(failed["auth_verified"])
                self.assertFalse(failed["task_resumed"])
                self.assertTrue(failed["passive_observation_paused"])
                cancelled = self.svc.cancel_handoff(sess.handoff_id, principal="user-alice")
                self.assertFalse(cancelled["passive_observation_paused"])
            else:
                ok = self.svc.verify_merchant_order_readback(
                    sess.handoff_id,
                    principal="user-alice",
                    merchant_order_readback=lambda s: {
                        "order_id": s.order_id,
                        "merchant_origin": s.merchant_origin,
                        "verified": True,
                        "merchant_status": "AUTH_VERIFIED",
                    },
                )
                self.assertEqual(ok["status"], "CONFIRMED_PAID")
                self.assertTrue(ok["auth_verified"])
                self.assertTrue(ok["task_resumed"])

    def test_automatic_fallback_preserves_cashier_and_qr_and_reconnect_resumes(self):
        sess = self.svc.create_session(
            "user-alice",
            order_id="ord-fb-1",
            task_surface="computer_use",
            channel="wechat_pay",
            merchant_id="merch-shop",
            target_url="https://checkout.merchant.example/cashier/fb-1",
            original_cashier_url="https://checkout.merchant.example/cashier/fb-1?mode=desktop",
            raw_merchant_qr_payload="https://checkout.merchant.example/qr/fb-1",
            paired_device_id="dev-alice-ios",
        )
        self.svc.approve_handoff(sess.handoff_id, principal="user-alice", actor="user", user_authenticated=True)

        # Target app not installed / device unreachable -> automatic FALLBACK_MANUAL_TAKEOVER
        fb = self.svc.dispatch_handoff(
            sess.handoff_id,
            principal="user-alice",
            device_reachable=False,
            app_installed=False,
        )
        self.assertEqual(fb["status"], "FALLBACK_MANUAL_TAKEOVER")
        self.assertTrue(fb["wpe_paused"])
        self.assertTrue(fb["passive_observation_paused"])
        self.assertFalse(fb["task_resumed"])
        meta = fb["fallback_metadata"]
        self.assertEqual(meta["original_cashier_url"], "https://checkout.merchant.example/cashier/fb-1?mode=desktop")
        self.assertEqual(meta["raw_merchant_qr_payload"], "https://checkout.merchant.example/qr/fb-1")
        self.assertTrue(meta["pause_task"])
        self.assertTrue(meta["reconnect_supported"])
        self.assertTrue(verify_commerce_block(meta["manual_takeover_gate"], secret_key=self.svc.signing_key))

        # Reconnect resume moves to RETURNED_PENDING_MERCHANT_READBACK (still NOT paid until readback!)
        resumed = self.svc.resume_after_reconnect(
            sess.handoff_id,
            principal="user-alice",
            paired_device_id="dev-alice-ios",
            actor="user",
            user_authenticated=True,
        )
        self.assertEqual(resumed["status"], "RETURNED_PENDING_MERCHANT_READBACK")
        self.assertFalse(resumed["task_resumed"])
        self.assertTrue(resumed["wpe_paused"])
        self.assertTrue(resumed["passive_observation_paused"])
        self.assertFalse(resumed["paid"])
        pending = self.svc.verify_merchant_order_readback(
            sess.handoff_id,
            principal="user-alice",
            merchant_order_readback=lambda s: {"order_id": s.order_id, "merchant_status": "PENDING"},
        )
        self.assertEqual(pending["status"], "RECONCILIATION_UNKNOWN")
        self.assertFalse(pending["task_resumed"])
        self.assertTrue(pending["wpe_paused"])
        self.assertTrue(pending["passive_observation_paused"])
        confirmed = self.svc.verify_merchant_order_readback(
            sess.handoff_id,
            principal="user-alice",
            merchant_order_readback=lambda s: {
                "order_id": s.order_id,
                "merchant_origin": s.merchant_origin,
                "amount_minor": s.amount_minor,
                "currency": s.currency,
                "merchant_status": "PAID",
                "verified": True,
            },
        )
        self.assertEqual(confirmed["status"], "CONFIRMED_PAID")
        self.assertTrue(confirmed["task_resumed"])
        self.assertFalse(confirmed["wpe_paused"])
        self.assertFalse(confirmed["passive_observation_paused"])

        # Local cashier / QR path also works cleanly
        sess2 = self.svc.create_session(
            "user-alice",
            order_id="ord-qr-local",
            task_surface="macos_desktop",
            channel="raw_merchant_qr",
            merchant_id="merch-shop",
            target_url="https://checkout.merchant.example/cashier/qr-local",
            raw_merchant_qr_payload="https://checkout.merchant.example/qr/local",
            paired_device_id="dev-alice-ios",
        )
        self.svc.approve_handoff(sess2.handoff_id, principal="user-alice", actor="user", user_authenticated=True)
        local_disp = self.svc.dispatch_handoff(sess2.handoff_id, principal="user-alice", prefer_local_cashier_or_qr=True)
        self.assertEqual(local_disp["status"], "LOCAL_CASHIER_OR_QR")

    def test_wpe_redirect_classifier(self):
        c1 = classify_wpe_redirect(
            "https://checkout.merchant.example/wechatpay/confirm",
            registered_merchant_origin="https://checkout.merchant.example",
        )
        self.assertTrue(c1["detected"])
        self.assertTrue(c1["trusted"])
        self.assertEqual(c1["handoff_kind"], "payment")
        self.assertEqual(c1["channel"], "wechat_pay")
        self.assertTrue(c1["pause_wpe_observation"])

        c2 = classify_wpe_redirect(
            "https://checkout.merchant.example/oauth2/authorize?client_id=mimi",
            registered_merchant_origin="https://checkout.merchant.example",
        )
        self.assertTrue(c2["detected"])
        self.assertTrue(c2["trusted"])
        self.assertEqual(c2["handoff_kind"], "auth")
        self.assertEqual(c2["auth_type"], "oauth_login")

        c_bad = classify_wpe_redirect(
            "https://phish.example/alipay/pay",
            registered_merchant_origin="https://checkout.merchant.example",
        )
        self.assertFalse(c_bad["trusted"])
        self.assertEqual(c_bad["action"], "BLOCK_UNTRUSTED_ORIGIN")

    def test_official_payment_redirects_bind_exact_origin_path_and_channel(self):
        merchant = "https://checkout.merchant.example"
        for url, channel in (
            ("https://paypal.com/checkoutnow?token=example", "paypal"),
            ("https://sandbox.paypal.com/checkoutnow", "paypal"),
            ("https://shop.app/pay/session", "shop_pay"),
            ("https://pay.shopify.com/checkout", "shop_pay"),
            ("https://wx.tenpay.com/cashier", "wechat_pay"),
            ("https://pay.weixin.qq.com/pay", "wechat_pay"),
            ("https://openapi.alipay.com/gateway.do", "alipay"),
            ("https://mclient.alipay.com/cashier", "alipay"),
            ("https://qr.alipay.com/qr", "alipay"),
        ):
            with self.subTest(url=url):
                result = classify_wpe_redirect(url, registered_merchant_origin=merchant, page_hints={"oauth": True})
                self.assertTrue(result["trusted"])
                self.assertTrue(result["pause_wpe_observation"])
                self.assertEqual(result["channel"], channel)
                sess = self.svc.create_session(
                    "user-alice", order_id="official-order", channel=channel, merchant_id="merch-shop",
                    target_url=url, app_launch_url=url, paired_device_id="dev-alice-ios",
                )
                self.assertEqual(sess.merchant_origin, merchant)
                self.assertEqual(sess.target_url, url)

        for url in (
            "https://paypal.evil.com/checkoutnow",
            "https://paypal.com.evil.com/checkoutnow",
            "https://evil.example/?next=https://paypal.com/checkoutnow",
            "https://paypal.com@evil.example/checkoutnow",
            "https://paypal.com:8443/checkoutnow",
            "https://paypal.com/checkoutnow-spoof",
            "https://paypal.com/checkoutnow/%2e%2e/account",
            "https://shop.app/profile",
        ):
            with self.subTest(spoof=url):
                result = classify_wpe_redirect(url, registered_merchant_origin=merchant)
                self.assertFalse(result["trusted"])
                self.assertEqual(result["action"], "BLOCK_UNTRUSTED_ORIGIN")
                with self.assertRaises(UntrustedOriginError):
                    self.svc.create_session(
                        "user-alice", order_id="spoof", channel="paypal", merchant_id="merch-shop",
                        target_url=url, paired_device_id="dev-alice-ios",
                    )
        with self.assertRaises(UntrustedOriginError):
            self.svc.create_session(
                "user-alice", order_id="mismatch", channel="shop_pay", merchant_id="merch-shop",
                target_url="https://paypal.com/checkoutnow", paired_device_id="dev-alice-ios",
            )

    def test_expired_handoffs_cannot_dispatch_or_reconnect(self):
        for reconnect in (False, True):
            with self.subTest(reconnect=reconnect):
                sess = self.svc.create_session(
                    "user-alice", order_id="expiry-test", channel="paypal", merchant_id="merch-shop",
                    target_url="https://paypal.com/checkoutnow", paired_device_id="dev-alice-ios",
                )
                self.svc.approve_handoff(sess.handoff_id, principal="user-alice", user_authenticated=True)
                if reconnect:
                    self.svc.trigger_fallback(sess.handoff_id, principal="user-alice")
                self.clock.now = sess.expires_at
                with self.assertRaises(PaymentHandoffError) as denied:
                    if reconnect:
                        self.svc.resume_after_reconnect(
                            sess.handoff_id, principal="user-alice", paired_device_id="dev-alice-ios",
                        )
                    else:
                        self.svc.dispatch_handoff(sess.handoff_id, principal="user-alice")
                self.assertEqual(denied.exception.code, "HANDOFF_EXPIRED")
                rb = self.svc.get_session_readback(sess.handoff_id, principal="user-alice")
                self.assertEqual(rb["status"], "EXPIRED")
                self.assertFalse(rb["paid"])
                self.assertFalse(rb["task_resumed"])
                self.assertIsNone(rb["dispatched_mode"])
                with self.assertRaises(PaymentHandoffError) as retry:
                    self.svc.dispatch_handoff(sess.handoff_id, principal="user-alice")
                self.assertEqual(retry.exception.code, "HANDOFF_EXPIRED")

    def test_sqlite_wal_persistence_and_cold_restart_replay_protection(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "payment_handoff.sqlite3"
            key_path = Path(td) / "payment_handoff_hmac.key"

            svc1 = PaymentHandoffService(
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

                svc1.register_paired_device(principal="user-1", device_id="dev-1", platform="android")
                svc1.register_merchant(
                    merchant_id="m-1",
                    merchant_name="M1",
                    merchant_origin="https://pay.m1.example",
                )
                sess = svc1.create_session(
                    "user-1",
                    order_id="ord-cold-1",
                    channel="google_pay",
                    merchant_id="m-1",
                    target_url="https://pay.m1.example/checkout",
                    amount_minor=4500,
                    paired_device_id="dev-1",
                )
                svc1.approve_handoff(sess.handoff_id, principal="user-1", actor="user", user_authenticated=True)
                disp = svc1.dispatch_handoff(sess.handoff_id, principal="user-1", mark_device_launched=True)
                spent_nonce = disp["nonce"]
                svc1.handle_app_return_callback(
                    sess.handoff_id,
                    principal="user-1",
                    order_id="ord-cold-1",
                    nonce=spent_nonce,
                    auth_context_hash=sess.auth_context_hash,
                    paired_device_id="dev-1",
                    paid=True,
                )
            finally:
                svc1.close()

            # Simulate a persisted pre-fix reconnect that prematurely cleared the pause.
            with sqlite3.connect(db_path) as conn:
                raw, = conn.execute("SELECT payload_json FROM handoff_sessions WHERE handoff_id = ?", (sess.handoff_id,)).fetchone()
                payload = json.loads(raw)
                payload.update(task_resumed=True, wpe_paused=False, passive_observation_paused=False)
                conn.execute(
                    "UPDATE handoff_sessions SET payload_json = ? WHERE handoff_id = ?",
                    (json.dumps(payload), sess.handoff_id),
                )
            self.clock.now = sess.expires_at
            svc2 = PaymentHandoffService(
                state_db_path=db_path,
                signing_key_path=key_path,
                clock=self.clock,
            )
            try:
                rb = svc2.get_session_readback(sess.handoff_id, principal="user-1")
                self.assertEqual(rb["status"], "RETURNED_PENDING_MERCHANT_READBACK")
                self.assertTrue(rb["nonce_spent"])
                self.assertFalse(rb["task_resumed"])
                self.assertTrue(rb["wpe_paused"])
                self.assertTrue(rb["passive_observation_paused"])

                # Replay after cold restart MUST still be rejected
                with self.assertRaises(NonceReplayError):
                    svc2.handle_app_return_callback(
                        sess.handoff_id,
                        principal="user-1",
                        order_id="ord-cold-1",
                        nonce=spent_nonce,
                        auth_context_hash=sess.auth_context_hash,
                        paired_device_id="dev-1",
                    )

                final = svc2.verify_merchant_order_readback(
                    sess.handoff_id,
                    principal="user-1",
                    merchant_order_readback=lambda s: {
                        "order_id": s.order_id,
                        "merchant_origin": s.merchant_origin,
                        "verified": True,
                        "merchant_status": "PAID",
                        "amount_minor": s.amount_minor,
                        "currency": s.currency,
                    },
                )
                self.assertEqual(final["status"], "CONFIRMED_PAID")
                self.assertTrue(verify_commerce_block(final["receipt_block"], secret_key=svc2.signing_key))
            finally:
                svc2.close()

    def test_http_feature_routes_payment_and_auth_handoff(self):
        with tempfile.TemporaryDirectory() as td:
            app = App(root=td, fixture=True)
            app.services["payment_handoff"] = self.svc
            app.services["payment_handoff_readback_verifier"] = lambda s: {
                "order_id": s.order_id,
                "merchant_origin": s.merchant_origin,
                "verified": True,
                "merchant_status": "AUTH_VERIFIED" if s.handoff_kind == "auth" else "PAID",
                "amount_minor": s.amount_minor,
                "currency": s.currency,
                "merchant_tx_id": f"tx-{s.order_id}",
            }
            register_payment_handoff(app)

            auth_alice = {"authenticated": True, "principal": "user-alice", "profile": "default"}
            auth_bob = {"authenticated": True, "principal": "user-bob", "profile": "default"}
            principals_by_header = {
                "Bearer tok-alice": auth_alice,
                "Bearer tok-bob": auth_bob,
            }
            app.set_auth_provider(lambda req: principals_by_header.get(req.headers.get("Authorization", "")))

            # Unauthenticated MUST return 401
            with self.assertRaises(ApiError) as unauth_err:
                app.handle(Request("GET", "/api/features/payment_handoff/sessions", {}, {}))
            self.assertEqual(unauth_err.exception.status, 401)

            # Create payment handoff session
            st, created = app.handle(Request(
                "POST",
                "/api/features/payment_handoff/sessions",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={
                    "order_id": "http-ord-1",
                    "task_surface": "wpe",
                    "handoff_kind": "payment",
                    "channel": "alipay",
                    "merchant_id": "merch-shop",
                    "target_url": "https://checkout.merchant.example/pay/http-1",
                    "amount_minor": 5200,
                    "currency": "CNY",
                    "paired_device_id": "dev-alice-ios",
                },
            ))
            self.assertEqual(st, 200)
            hid = created["handoff_id"]
            self.assertEqual(created["status"], "AWAITING_USER_APPROVAL")

            # MGRS block on model_approved=True
            with self.assertRaises(ApiError) as mgrs_err:
                app.handle(Request(
                    "POST",
                    "/api/features/payment_handoff/approve",
                    {},
                    {"Authorization": "Bearer tok-alice"},
                    json={"handoff_id": hid, "model_approved": True},
                ))
            self.assertEqual(mgrs_err.exception.status, 403)

            # Cross-principal read MUST fail 403
            with self.assertRaises(ApiError) as cross_err:
                app.handle(Request(
                    "GET",
                    "/api/features/payment_handoff/sessions",
                    {"handoff_id": [hid]},
                    {"Authorization": "Bearer tok-bob"},
                ))
            self.assertEqual(cross_err.exception.status, 403)

            def sign(scope):
                return hmac.digest(b"test-native-attestation-key", canonical_payload_json(scope).encode(), "sha256").hex()

            scope = {
                key: created[key] for key in (
                    "principal", "handoff_id", "auth_context_hash", "order_id", "merchant_origin",
                    "amount_minor", "currency", "nonce", "expires_at",
                )
            }
            scope["action"] = "payment_handoff.approve"
            proof = sign(scope)
            alice_headers = {"Authorization": "Bearer tok-alice"}
            approve_path = "/api/features/payment_handoff/approve"
            with self.assertRaises(ApiError) as unconfigured:
                app.handle(Request("POST", approve_path, {}, alice_headers, json={"handoff_id": hid, "approval_proof": proof}))
            self.assertEqual(unconfigured.exception.status, 403)
            app.services["payment_handoff_approval_verifier"] = (
                lambda assertion, expected: hmac.compare_digest(assertion, sign(expected))
            )

            for invalid_proof in (
                None, True, "invalid", {"host_verified": True}, sign({**scope, "amount_minor": 1}),
                sign({**scope, "merchant_origin": "https://wrong.example"}),
                sign({**scope, "nonce": "wrong-nonce"}), sign({**scope, "order_id": "another-order"}),
                sign({**scope, "currency": "USD"}), sign({**scope, "expires_at": "2026-12-31T00:00:00+00:00"}),
            ):
                with self.subTest(proof=invalid_proof), self.assertRaises(ApiError) as denied:
                    app.handle(Request("POST", approve_path, {}, alice_headers, json={
                        "handoff_id": hid, "approval_proof": invalid_proof, "user_authenticated": True,
                    }))
                self.assertEqual(denied.exception.status, 403)
            self.assertIsNone(self.svc.get_session_readback(hid, principal="user-alice")["user_approved_at"])

            # Approve -> Dispatch -> Callback (must stay RETURNED_PENDING_MERCHANT_READBACK) -> Readback
            st, _ = app.handle(Request(
                "POST",
                "/api/features/payment_handoff/approve",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={"handoff_id": hid, "actor": "user", "approval_proof": proof},
            ))
            self.assertEqual(st, 200)

            st, disp = app.handle(Request(
                "POST",
                "/api/features/payment_handoff/dispatch",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={"handoff_id": hid, "mark_device_launched": True},
            ))
            self.assertEqual(st, 200)
            self.assertEqual(disp["status"], "DEVICE_LAUNCHED")

            st, cb = app.handle(Request(
                "POST",
                "/api/features/payment_handoff/callback",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={
                    "handoff_id": hid,
                    "order_id": "http-ord-1",
                    "nonce": disp["nonce"],
                    "auth_context_hash": disp["auth_context_hash"],
                    "paired_device_id": "dev-alice-ios",
                    "claimed_status": "CONFIRMED_PAID",
                    "paid": True,
                },
            ))
            self.assertEqual(st, 200)
            self.assertEqual(cb["status"], "RETURNED_PENDING_MERCHANT_READBACK")
            self.assertFalse(cb["paid"])

            st, rb = app.handle(Request(
                "POST",
                "/api/features/payment_handoff/readback",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={"handoff_id": hid},
            ))
            self.assertEqual(st, 200)
            self.assertEqual(rb["status"], "CONFIRMED_PAID")
            self.assertTrue(rb["paid"])

            # Auth handoff route & redirect classifier & fallback
            st, auth_created = app.handle(Request(
                "POST",
                "/api/features/auth_handoff/sessions",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={
                    "order_id": "http-auth-1",
                    "task_surface": "computer_use",
                    "auth_type": "passkey",
                    "merchant_id": "merch-shop",
                    "target_url": "https://checkout.merchant.example/passkey/start",
                    "paired_device_id": "dev-alice-ios",
                },
            ))
            self.assertEqual(st, 200)
            self.assertEqual(auth_created["handoff_kind"], "auth")
            st, fb = app.handle(Request(
                "POST",
                "/api/features/auth_handoff/fallback",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={"handoff_id": auth_created["handoff_id"], "reason": "DEVICE_OFFLINE"},
            ))
            self.assertEqual(st, 200)
            self.assertEqual(fb["status"], "FALLBACK_MANUAL_TAKEOVER")

            with self.assertRaises(ApiError) as reconnect_denied:
                app.handle(Request(
                    "POST", "/api/features/auth_handoff/reconnect", {}, alice_headers,
                    json={"handoff_id": fb["handoff_id"], "paired_device_id": "dev-alice-ios",
                          "user_authenticated": True, "approval_proof": proof},
                ))
            self.assertEqual(reconnect_denied.exception.status, 403)
            self.assertEqual(
                self.svc.get_session_readback(fb["handoff_id"], principal="user-alice")["status"],
                "FALLBACK_MANUAL_TAKEOVER",
            )
            reconnect_scope = {key: fb[key] for key in scope if key != "action"}
            st, awaiting_readback = app.handle(Request(
                "POST", "/api/features/auth_handoff/reconnect", {}, alice_headers,
                json={"handoff_id": fb["handoff_id"], "paired_device_id": "dev-alice-ios",
                      "approval_proof": sign({**reconnect_scope, "action": "payment_handoff.reconnect"})},
            ))
            self.assertEqual(st, 200)
            self.assertEqual(awaiting_readback["status"], "RETURNED_PENDING_MERCHANT_READBACK")
            self.assertFalse(awaiting_readback["task_resumed"])
            self.assertTrue(awaiting_readback["wpe_paused"])

            cancel_body = {"handoff_id": fb["handoff_id"]}
            cancel_path = "/api/features/payment_handoff/cancel"
            with self.assertRaises(ApiError) as cancel_denied:
                app.handle(Request("POST", cancel_path, {}, {"Authorization": "Bearer tok-bob"}, json=cancel_body))
            self.assertEqual(cancel_denied.exception.status, 403)
            for _ in range(2):
                st, cancelled = app.handle(Request("POST", cancel_path, {}, alice_headers, json=cancel_body))
                self.assertEqual(st, 200)
                self.assertEqual(cancelled["status"], "CANCELLED")
                self.assertFalse(cancelled["passive_observation_paused"])

            devices_path = "/api/features/payment_handoff/devices"
            with self.assertRaises(ApiError) as devices_denied:
                app.handle(Request("GET", devices_path, {}, {}))
            self.assertEqual(devices_denied.exception.status, 401)
            for method in ("GET", "POST"):
                st, listed = app.handle(Request(method, devices_path, {}, alice_headers))
                self.assertEqual(st, 200)
                self.assertEqual([device["device_id"] for device in listed["devices"]], ["dev-alice-ios"])

            st, det = app.handle(Request(
                "POST",
                "/api/features/payment_handoff/detect_redirect",
                {},
                {"Authorization": "Bearer tok-alice"},
                json={
                    "url": "https://checkout.merchant.example/3ds/challenge",
                    "registered_merchant_origin": "https://checkout.merchant.example",
                },
            ))
            self.assertEqual(st, 200)
            self.assertEqual(det["handoff_kind"], "auth")
            self.assertEqual(det["auth_type"], "bank_auth")

            st, listed = app.handle(Request(
                "GET",
                "/api/features/payment_handoff/sessions",
                {},
                {"Authorization": "Bearer tok-alice"},
            ))
            self.assertEqual(st, 200)
            self.assertEqual(listed["count"], 2)

    def test_native_bridges_invariants_and_zero_hardcoded_domains(self):
        swift_path = REPO_ROOT / "ios/Mimi/PaymentHandoffBridge.swift"
        kt_path = REPO_ROOT / "android/app/src/main/kotlin/com/mimi/android/agent/handoff/PaymentHandoffBridge.kt"
        py_path = REPO_ROOT / "deploy/mimi_cli/payment_handoff.py"
        feat_path = REPO_ROOT / "frontend/server/features/payment_handoff/feature.py"

        swift_src = swift_path.read_text(encoding="utf-8")
        kt_src = kt_path.read_text(encoding="utf-8")
        py_src = py_path.read_text(encoding="utf-8")
        feat_src = feat_path.read_text(encoding="utf-8")

        for forbidden_domain in ("yongen.com", "jeon.com"):
            for src in (swift_src, kt_src, py_src, feat_src):
                self.assertNotIn(forbidden_domain, src)

        # Verify Swift bridge structure & optional swiftc typecheck
        self.assertIn("UIApplication.shared.open", swift_src)
        self.assertIn("NSUserActivity", swift_src)
        self.assertIn("RETURNED_PENDING_MERCHANT_READBACK", swift_src)
        self.assertIn("canClaimPaid: false", swift_src)
        if shutil.which("swiftc"):
            res = subprocess.run(
                ["swiftc", "-typecheck", str(swift_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

        # Verify Kotlin bridge structure
        self.assertIn("package com.mimi.android.agent.handoff", kt_src)
        self.assertIn("PackageManager.GET_SIGNING_CERTIFICATES", kt_src)
        self.assertIn("SHA-256", kt_src)
        self.assertIn("Intent.ACTION_VIEW", kt_src)
        self.assertIn("RETURNED_PENDING_MERCHANT_READBACK", kt_src)
        self.assertIn("canClaimPaid: Boolean = false", kt_src)


if __name__ == "__main__":
    unittest.main()
