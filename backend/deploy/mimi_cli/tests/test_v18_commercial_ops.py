"""Tests for BZ14: Role-Separated, Audited, Privacy-Bounded Commercial Ops Controller & CLI."""
from __future__ import annotations

from decimal import Decimal
import sqlite3
import unittest

from deploy.mimi_cli.commercial_ops import (
    CPSEstimateRejectedError,
    CommercialOpsController,
    EnvironmentIsolationError,
    OpsActor,
    OpsPermissionError,
    PrivacyBoundaryError,
    ReferralValidationError,
    run_ops_cli,
)
from deploy.mimi_cli.commercial_payments import CommercialPaymentService
from deploy.mimi_cli.hosted_metering import AccountBillingLedger, TariffLossGuardError


class CommercialOpsTests(unittest.TestCase):
    def _setup_controller(self, env: str = "sandbox"):
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        ledger = AccountBillingLedger(conn, default_environment=env)
        pay = CommercialPaymentService(ledger)
        ops = CommercialOpsController(ledger, payment_service=pay, environment=env)
        return conn, ledger, pay, ops

    def test_role_separation_and_least_privilege(self):
        conn, ledger, _pay, ops = self._setup_controller("sandbox")
        try:
            ledger.credit_paid("acct-1", Decimal("10.00"), idempotency_key="top-1")
            support = OpsActor("sup-1", "support_readonly", "sandbox")
            billing = OpsActor("bil-1", "billing_admin", "sandbox")
            release = OpsActor("rel-1", "release_admin", "sandbox")
            auditor = OpsActor("aud-1", "ops_auditor", "sandbox")

            # Support can read redacted entitlement summary & create consented ticket, CANNOT mutate credits/tariffs/OTA
            summary = ops.get_account_entitlement_summary(support, "acct-1")
            self.assertEqual(summary["balance"]["paid_balance_micro"], 10_000_000)
            self.assertFalse(summary["user_chats_accessed"])
            with self.assertRaises(OpsPermissionError):
                ops.mint_redemption_code(support, credit_cny=Decimal("5.00"))
            with self.assertRaises(OpsPermissionError):
                ops.grant_promo_credit(support, account_id="acct-1", amount_cny=Decimal("5.00"), reason="x", idempotency_key="k1")
            with self.assertRaises(OpsPermissionError):
                ops.configure_ota_channel(support, channel="stable", rollout_percent=10)

            # Billing admin can mint codes, grant promo, reconcile, publish tariffs; CANNOT mutate OTA
            minted = ops.mint_redemption_code(billing, credit_cny=Decimal("5.00"), idempotency_key="ops-mint-1")
            minted_rep = ops.mint_redemption_code(billing, credit_cny=Decimal("5.00"), idempotency_key="ops-mint-1")
            self.assertTrue(minted_rep["idempotent_replay"])
            self.assertEqual(minted["code_id"], minted_rep["code_id"])
            with self.assertRaises(OpsPermissionError):
                ops.configure_ota_channel(billing, channel="stable", rollout_percent=50)

            # Release admin can configure & pause OTA, CANNOT mint credits or refund
            ota = ops.configure_ota_channel(release, channel="testflight", rollout_percent=25, min_version="1.8.0")
            self.assertEqual(ota["rollout_percent"], 25)
            paused = ops.pause_ota_rollout(release, channel="testflight", reason="regression_check")
            self.assertTrue(paused["paused"])
            with self.assertRaises(OpsPermissionError):
                ops.mint_redemption_code(release, credit_cny=Decimal("5.00"))

            # Auditor can read audit logs & reconciliation report, CANNOT mutate anything
            logs = ops.list_audit_logs(auditor)
            self.assertTrue(len(logs) >= 3)
            rep = ops.get_reconciliation_report(auditor)
            self.assertEqual(rep["environment"], "sandbox")
            with self.assertRaises(OpsPermissionError):
                ops.update_t0_capacity_health(auditor, capacity_status="DEGRADED")

            # No arbitrary set_balance method exists
            self.assertFalse(hasattr(ops, "set_balance"))
            self.assertFalse(hasattr(ledger, "set_balance"))
        finally:
            conn.close()

    def test_privacy_boundary_and_environment_isolation(self):
        conn, ledger, _pay, ops = self._setup_controller("sandbox")
        try:
            ledger.ensure_account("acct-p")
            support = OpsActor("sup-1", "support_readonly", "sandbox")
            prod_billing = OpsActor("bil-prod", "billing_admin", "prod")

            # Environment isolation blocks prod actor from touching sandbox controller
            with self.assertRaises(EnvironmentIsolationError):
                ops.mint_redemption_code(prod_billing, credit_cny=Decimal("5.00"))

            # Privacy boundary forbids reading user chats, private files, or self-hosted env
            with self.assertRaises(PrivacyBoundaryError):
                ops.read_user_chats(support, "acct-p")
            with self.assertRaises(PrivacyBoundaryError):
                ops.read_private_files(support, "acct-p")
            with self.assertRaises(PrivacyBoundaryError):
                ops.read_self_hosted_env(support, "acct-p")
            with self.assertRaises(PrivacyBoundaryError):
                ops.get_account_entitlement_summary(support, "acct-p", include_chats=True)

            # Support ticket diagnostics require consent & reject raw chat keys & redact secrets
            with self.assertRaises(PrivacyBoundaryError):
                ops.create_support_ticket(
                    support, account_id="acct-p", category="billing",
                    summary="help", diagnostic_context={"error_code": "E1"}, user_consent=False,
                )
            with self.assertRaises(PrivacyBoundaryError):
                ops.create_support_ticket(
                    support, account_id="acct-p", category="billing",
                    summary="help", diagnostic_context={"chat_transcript": "hello"}, user_consent=True,
                )
            tkt = ops.create_support_ticket(
                support,
                account_id="acct-p",
                category="billing",
                summary="failed with token sk_live_1234567890abcdef",
                diagnostic_context={"api_key": "secret-val", "request_ref": "req-1"},
                user_consent=True,
            )
            self.assertNotIn("sk_live_1234567890abcdef", tkt["summary"])
            self.assertEqual(tkt["diagnostics"]["api_key"], "[REDACTED]")
            self.assertEqual(tkt["diagnostics"]["request_ref"], "req-1")
        finally:
            conn.close()

    def test_tencent_referral_cps_receipt_tariff_health_and_cli(self):
        conn, ledger, pay, ops = self._setup_controller("sandbox")
        try:
            billing = OpsActor("bil-1", "billing_admin", "sandbox")

            # Unverified / missing referral URL stays WAIT_REFERRAL (never invents links)
            wait_ref = ops.configure_cloud_referral(
                billing, region="ap-shanghai", product="lighthouse", referral_url=None, owner_verified=False
            )
            self.assertEqual(wait_ref["status"], "WAIT_REFERRAL")
            self.assertIsNone(wait_ref["referral_url"])

            # Untrusted domain or non-HTTPS rejected
            with self.assertRaises(ReferralValidationError):
                ops.configure_cloud_referral(
                    billing, region="ap-shanghai", product="lighthouse",
                    referral_url="http://evil.example.com/cps", owner_verified=True,
                )

            ok_ref = ops.configure_cloud_referral(
                billing, region="ap-shanghai", product="lighthouse",
                referral_url="https://cloud.tencent.com/act/cps/redirect?redirect=1234", owner_verified=True,
            )
            self.assertEqual(ok_ref["status"], "ACTIVE")

            # CPS receipt rejects click estimates and accepts confirmed Decimal receipts idempotently
            with self.assertRaises(CPSEstimateRejectedError):
                ops.record_cps_receipt(
                    billing, receipt_id="cps-1", order_ref="tc-ord-1",
                    confirmed_commission_cny=Decimal("12.50"), estimated_from_clicks=True,
                )
            with self.assertRaises(CPSEstimateRejectedError):
                ops.record_cps_receipt(
                    billing, receipt_id="cps-1", order_ref="tc-ord-1",
                    confirmed_commission_cny=Decimal("12.50"), click_count=100,
                )
            cps1 = ops.record_cps_receipt(
                billing, receipt_id="cps-confirmed-1", order_ref="tc-ord-1",
                confirmed_commission_cny=Decimal("24.00"),
            )
            self.assertEqual(cps1["confirmed_commission_micro"], 24_000_000)
            cps_rep = ops.record_cps_receipt(
                billing, receipt_id="cps-confirmed-1", order_ref="tc-ord-1",
                confirmed_commission_cny=Decimal("24.00"),
            )
            self.assertTrue(cps_rep["idempotent_replay"])

            # Tariff publish + loss guard
            with self.assertRaises(TariffLossGuardError):
                ops.publish_tariff(
                    billing, tariff_version="tariff_v2_bad",
                    input_cached_per_m=Decimal("0.01"),
                    input_uncached_per_m=Decimal("2.50"),
                    output_per_m=Decimal("10.00"),
                )
            pub = ops.publish_tariff(
                billing, tariff_version="tariff_v2_ok",
                input_cached_per_m=Decimal("0.06"),
                input_uncached_per_m=Decimal("2.80"),
                output_per_m=Decimal("11.00"),
            )
            self.assertEqual(pub["tariff_version"], "tariff_v2_ok")

            # CLI parser smoke test
            cli_grant = run_ops_cli(
                [
                    "--actor", "bil-cli", "--role", "billing_admin", "--env", "sandbox",
                    "grant-credit", "--account-id", "acct-cli", "--amount-cny", "10.00",
                    "--reason", "qa_seed", "--idempotency-key", "cli-grant-1",
                ],
                controller=ops,
            )
            self.assertEqual(cli_grant["balance"]["promo_credit_micro"], 10_000_000)

            cli_sum = run_ops_cli(
                ["--actor", "sup-cli", "--role", "support_readonly", "--env", "sandbox", "account-summary", "--account-id", "acct-cli"],
                controller=ops,
            )
            self.assertEqual(cli_sum["balance"]["promo_credit_micro"], 10_000_000)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
