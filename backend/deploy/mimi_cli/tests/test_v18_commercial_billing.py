"""Tests for BZ01, BZ07-BZ11: Commercial Billing Ledger, Tariffs, Redemption, Migration & Top-Up Payments."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from deploy.mimi_cli.commercial_payments import (
    AmountMismatchError,
    CommercialPaymentService,
    CommercialWaitError,
    DoubleCreditPreventedError,
    LiveMerchantConfig,
    OrderAccessDeniedError,
    OrderStateError,
    SensitiveFieldForbiddenError,
    UntrustedClientSuccessError,
    WebhookReplayError,
    WebhookSignatureError,
    sign_webhook_payload,
)
from deploy.mimi_cli.hosted_metering import (
    AccountBillingLedger,
    ClientMetricRejectedError,
    CurrencyMismatchError,
    DEFAULT_TARIFF_VERSION,
    HostedMeteringService,
    InsufficientBalanceError,
    InviteGate,
    InviteRecord,
    LegacyMigrationError,
    MICRO_PER_CNY,
    PendingSettlementBlockedError,
    RedemptionCodeError,
    RedemptionRateLimitError,
    RefundNotAllowedError,
    TariffLossGuardError,
    decimal_to_micro,
    micro_to_decimal,
)


class _Clock:
    def __init__(self, start: datetime | None = None):
        self.now = start or datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class CommercialBillingTests(unittest.TestCase):
    def test_byok_and_self_hosted_require_zero_account_invite_or_network(self):
        gate = InviteGate()
        self.assertIsNone(gate.check_preflight("byok"))
        self.assertIsNone(gate.check_preflight("self_hosted"))

        with sqlite3.connect(":memory:") as conn:
            ledger = AccountBillingLedger(conn)
            svc = HostedMeteringService(conn, invite_gate=gate, account_ledger=ledger)
            self.assertIsNone(svc.preflight("byok"))
            self.assertIsNone(svc.preflight("self_hosted"))

            res_byok = ledger.reserve("nonexistent-local", idempotency_key="r-byok", billing_mode="byok")
            res_sh = ledger.reserve("nonexistent-sh", idempotency_key="r-sh", billing_mode="self_hosted")
            self.assertEqual(res_byok["status"], "not_required")
            self.assertEqual(res_sh["status"], "not_required")

    def test_rejects_float_nan_inf_negatives_wrong_currency_and_client_metrics(self):
        with sqlite3.connect(":memory:") as conn:
            ledger = AccountBillingLedger(conn)
            ledger.ensure_account("acct-1")

            with self.assertRaises(TypeError):
                decimal_to_micro(10.0)  # type: ignore[arg-type]
            with self.assertRaises(TypeError):
                ledger.credit_paid("acct-1", 10.0, idempotency_key="k-float")  # type: ignore[arg-type]
            with self.assertRaises(TypeError):
                ledger.grant_promo_credit("acct-1", 5.5, idempotency_key="k-float-promo")  # type: ignore[arg-type]
            with self.assertRaises(TypeError):
                ledger.reserve("acct-1", idempotency_key="k-res-float", reserve_cny=1.25)  # type: ignore[arg-type]

            for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), Decimal("-1.00"), Decimal("0")):
                with self.assertRaises(ValueError):
                    ledger.credit_paid("acct-1", bad, idempotency_key=f"k-bad-{bad}")

            with self.assertRaises(CurrencyMismatchError):
                ledger.credit_paid("acct-1", Decimal("10.00"), currency="USD", idempotency_key="k-usd")

            with self.assertRaises(ClientMetricRejectedError):
                ledger.reserve(
                    "acct-1",
                    idempotency_key="k-client-price",
                    reserve_cny=Decimal("1.00"),
                    client_supplied_price=Decimal("0.01"),
                )
            with self.assertRaises(ClientMetricRejectedError):
                ledger.reserve(
                    "acct-1",
                    idempotency_key="k-client-usage",
                    reserve_cny=Decimal("1.00"),
                    client_supplied_usage={"input_tokens": 1},
                )

    def test_seeded_tariff_pricing_reasoning_dedup_and_loss_guard(self):
        with sqlite3.connect(":memory:") as conn:
            ledger = AccountBillingLedger(conn)
            tariff = ledger.get_tariff(DEFAULT_TARIFF_VERSION)
            self.assertEqual(tariff.currency, "CNY")
            self.assertEqual(tariff.model, "deepseek-flash")
            self.assertEqual(tariff.input_cached_per_m_micro, 50_000)
            self.assertEqual(tariff.input_uncached_per_m_micro, 2_500_000)
            self.assertEqual(tariff.output_per_m_micro, 10_000_000)
            self.assertEqual(tariff.first_topup_micro, 10_000_000)

            # 1M cached (0.05) + 1M uncached (2.50) + 500k output incl. 200k reasoning (5.00) = 7.55 CNY
            ledger.credit_paid("acct-p", Decimal("20.00"), idempotency_key="top-p")
            res = ledger.reserve(
                "acct-p",
                idempotency_key="res-p1",
                reserve_cny=Decimal("10.00"),
            )
            stl = ledger.settle_reservation(
                res["reservation_id"],
                account_id="acct-p",
                idempotency_key="stl-p1",
                provider_request_id="req-ds-1",
                usage={
                    "prompt_tokens": 2_000_000,
                    "prompt_cache_hit_tokens": 1_000_000,
                    "completion_tokens": 500_000,
                    "completion_tokens_details": {"reasoning_tokens": 200_000},
                },
            )
            self.assertEqual(stl["settled_micro"], 7_550_000)
            self.assertEqual(stl["released_micro"], 2_450_000)
            self.assertEqual(stl["balance"]["paid_balance_micro"], 12_450_000)
            self.assertEqual(stl["balance"]["reserved_micro"], 0)

            # Duplicate provider_request_id never double-charges even with different idempotency_key
            dup = ledger.settle_reservation(
                res["reservation_id"],
                account_id="acct-p",
                idempotency_key="stl-p1-dup",
                provider_request_id="req-ds-1",
                usage={"prompt_tokens": 2_000_000, "completion_tokens": 500_000},
            )
            self.assertTrue(dup["idempotent_replay"])
            self.assertEqual(ledger.get_balance_summary("acct-p")["paid_balance_micro"], 12_450_000)

            # Loss-guard rejects publishing below wholesale peak
            with self.assertRaises(TariffLossGuardError):
                ledger.publish_tariff(
                    tariff_version="tariff_bad",
                    input_cached_per_m=Decimal("0.03"),
                    input_uncached_per_m=Decimal("2.50"),
                    output_per_m=Decimal("10.00"),
                )

            # Wholesale price spike triggers loss-guard alert and blocks new spend under that tariff
            lg = ledger.check_tariff_loss_guard(
                DEFAULT_TARIFF_VERSION,
                wholesale_peak=(Decimal("0.04"), Decimal("3.00"), Decimal("8.00")),
            )
            self.assertTrue(lg["loss_risk"])
            with self.assertRaises(TariffLossGuardError):
                ledger.reserve("acct-p", idempotency_key="res-blocked", reserve_cny=Decimal("1.00"))

    def test_bucket_spend_order_expiry_and_paid_only_refunds(self):
        clock = _Clock()
        with sqlite3.connect(":memory:") as conn:
            ledger = AccountBillingLedger(conn, clock=clock)
            # Paid: 10.00, Non-expiring promo: 3.00, Expiring promo (soonest): 2.00, Expiring promo (later): 4.00
            ledger.credit_paid("acct-b", Decimal("10.00"), idempotency_key="p-1")
            ledger.grant_promo_credit("acct-b", Decimal("3.00"), expires_at=None, idempotency_key="pr-nonexp", reason="beta")
            ledger.grant_promo_credit(
                "acct-b", Decimal("4.00"),
                expires_at=(clock() + timedelta(days=10)).isoformat(),
                idempotency_key="pr-late", reason="later",
            )
            ledger.grant_promo_credit(
                "acct-b", Decimal("2.00"),
                expires_at=(clock() + timedelta(days=2)).isoformat(),
                idempotency_key="pr-soon", reason="soon",
            )

            # Spend 3.50 -> must consume all 2.00 of soonest expiring promo + 1.50 of later expiring promo
            res = ledger.reserve("acct-b", idempotency_key="res-ord", reserve_cny=Decimal("5.00"))
            stl = ledger.settle_reservation(
                res["reservation_id"],
                account_id="acct-b",
                idempotency_key="stl-ord",
                actual_cost_cny=Decimal("3.50"),
            )
            self.assertEqual(stl["promo_deducted_micro"], 3_500_000)
            self.assertEqual(stl["paid_deducted_micro"], 0)
            bal = stl["balance"]
            self.assertEqual(bal["paid_balance_micro"], 10_000_000)
            self.assertEqual(bal["expiring_promo_micro"], 2_500_000)
            self.assertEqual(bal["non_expiring_promo_micro"], 3_000_000)

            # Advance clock past 10 days -> remaining 2.50 expiring promo expires and is excluded from available
            clock.advance(11 * 86400)
            bal_after_exp = ledger.get_balance_summary("acct-b")
            self.assertEqual(bal_after_exp["expired_promo_micro"], 2_500_000)
            self.assertEqual(bal_after_exp["promo_credit_micro"], 3_000_000)
            self.assertEqual(bal_after_exp["available_micro"], 13_000_000)

            # Refunds strictly limited to paid_balance_micro (10.00), never promo!
            with self.assertRaises(RefundNotAllowedError):
                ledger.debit_paid_for_refund("acct-b", Decimal("11.00"), idempotency_key="ref-over")
            ref_ok = ledger.debit_paid_for_refund("acct-b", Decimal("10.00"), idempotency_key="ref-ok")
            self.assertEqual(ref_ok["balance"]["paid_balance_micro"], 0)
            self.assertEqual(ref_ok["balance"]["promo_credit_micro"], 3_000_000)

    def test_redemption_codes_salted_hash_rate_limit_and_legacy_migration(self):
        clock = _Clock()
        with sqlite3.connect(":memory:") as conn:
            ledger = AccountBillingLedger(conn, clock=clock, redemption_max_failures=3, redemption_lockout_seconds=120)
            minted = ledger.mint_redemption_code(credit_cny=Decimal("5.00"), max_uses=2, label="launch-gift")
            raw_code = minted["code"]

            # Plaintext code MUST NOT appear anywhere in redemption_codes
            stored = conn.execute("SELECT code_hash, salt FROM redemption_codes WHERE code_id = ?", (minted["code_id"],)).fetchone()
            self.assertNotEqual(stored[0], raw_code)
            self.assertEqual(len(stored[0]), 64)

            c1 = ledger.redeem_code("acct-r1", raw_code)
            self.assertFalse(c1["idempotent_replay"])
            self.assertEqual(c1["balance"]["promo_credit_micro"], 5_000_000)

            # Idempotent re-claim by same account
            c1_rep = ledger.redeem_code("acct-r1", raw_code)
            self.assertTrue(c1_rep["idempotent_replay"])
            self.assertEqual(c1_rep["balance"]["promo_credit_micro"], 5_000_000)

            # Revoke stops new accounts from claiming
            ledger.revoke_redemption_code(minted["code_id"], reason="done")
            with self.assertRaises(RedemptionCodeError):
                ledger.redeem_code("acct-r2", raw_code)

            # Rate limiting after 3 bad attempts locks out account
            for _ in range(3):
                with self.assertRaises(RedemptionCodeError):
                    ledger.redeem_code("acct-brute", "WRONG-CODE")
            with self.assertRaises(RedemptionRateLimitError):
                ledger.redeem_code("acct-brute", "WRONG-CODE")

            # Legacy invite migration: refuses unverified or bare static code; migrates real verified balance losslessly
            inv = InviteRecord(code="legacy-vip-1", balance_usd=2.50, max_uses=5)
            with self.assertRaises(LegacyMigrationError):
                ledger.migrate_legacy_invite_balance("acct-mig", invite_record=inv, verified=False, fx_rate_to_cny=Decimal("7.2"))
            with self.assertRaises(LegacyMigrationError):
                ledger.migrate_legacy_invite_balance("acct-mig", invite_record=None, legacy_code="static-code", verified=True)
            with self.assertRaises(LegacyMigrationError):
                ledger.migrate_legacy_invite_balance("acct-mig", invite_record=inv, verified=True, fx_rate_to_cny=None)

            mig = ledger.migrate_legacy_invite_balance(
                "acct-mig",
                invite_record=inv,
                verified=True,
                source_currency="USD",
                fx_rate_to_cny=Decimal("7.20"),
            )
            self.assertEqual(mig["balance"]["promo_credit_micro"], 18_000_000)
            self.assertTrue(inv.revoked)
            self.assertEqual(inv.balance_usd, 0.0)

            # Re-migrating same code is idempotent (no double credit)
            inv_dup = InviteRecord(code="legacy-vip-1", balance_usd=2.50, max_uses=5)
            mig2 = ledger.migrate_legacy_invite_balance(
                "acct-mig",
                invite_record=inv_dup,
                verified=True,
                source_currency="USD",
                fx_rate_to_cny=Decimal("7.20"),
            )
            self.assertTrue(mig2["idempotent_replay"])
            self.assertEqual(mig2["balance"]["promo_credit_micro"], 18_000_000)

    def test_missing_usage_pending_settlement_blocks_spend_and_wal_cold_restart(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "billing.sqlite3"
            conn1 = sqlite3.connect(str(db_path), check_same_thread=False)
            ledger1 = AccountBillingLedger(conn1)
            mode = conn1.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")

            ledger1.credit_paid("acct-ps", Decimal("10.00"), idempotency_key="top-ps")
            res1 = ledger1.reserve("acct-ps", idempotency_key="res-ps-1", reserve_cny=Decimal("2.00"))
            # Missing usage stays pending_settlement (NEVER 0)
            stl_unk = ledger1.settle_reservation(
                res1["reservation_id"],
                account_id="acct-ps",
                idempotency_key="stl-unk-1",
                usage=None,
                attempt_id="att-unk-1",
            )
            self.assertEqual(stl_unk["status"], "pending_settlement")
            self.assertIsNone(stl_unk["cost_cny"])
            self.assertEqual(stl_unk["balance"]["reserved_micro"], 2_000_000)

            # Follow-up hosted spend is blocked until pending settlement is resolved
            with self.assertRaises(PendingSettlementBlockedError):
                ledger1.reserve("acct-ps", idempotency_key="res-ps-2", reserve_cny=Decimal("1.00"))

            # usage_ledger row written on same connection with cost_status='unknown' and cost_usd=NULL
            row = conn1.execute("SELECT cost_usd, cost_status FROM usage_ledger WHERE attempt_id = 'att-unk-1'").fetchone()
            self.assertEqual(row, (None, "unknown"))
            conn1.close()

            # Cold restart recovery + reconciliation
            conn2 = sqlite3.connect(str(db_path), check_same_thread=False)
            ledger2 = AccountBillingLedger(conn2)
            with self.assertRaises(PendingSettlementBlockedError):
                ledger2.reserve("acct-ps", idempotency_key="res-ps-3", reserve_cny=Decimal("1.00"))

            rec = ledger2.reconcile_pending_settlement(
                res1["reservation_id"],
                account_id="acct-ps",
                idempotency_key="rec-ps-1",
                usage={"prompt_tokens": 100_000, "completion_tokens": 50_000},
                resolution="settle",
            )
            self.assertEqual(rec["status"], "settled")
            # 0.1M * 2.50 + 0.05M * 10.00 = 0.25 + 0.50 = 0.75 CNY
            self.assertEqual(rec["settled_micro"], 750_000)
            self.assertEqual(rec["balance"]["paid_balance_micro"], 9_250_000)
            self.assertEqual(rec["balance"]["pending_settlement_count"], 0)

            # Subsequent reserve now succeeds!
            res_ok = ledger2.reserve("acct-ps", idempotency_key="res-ps-4", reserve_cny=Decimal("1.00"))
            self.assertEqual(res_ok["status"], "reserved")
            rel = ledger2.release_reservation(res_ok["reservation_id"], account_id="acct-ps")
            self.assertEqual(rel["status"], "released")
            self.assertEqual(rel["balance"]["reserved_micro"], 0)
            conn2.close()

    def test_commercial_payments_sandbox_lifecycle_security_and_concurrency(self):
        clock = _Clock()
        with sqlite3.connect(":memory:", check_same_thread=False) as conn:
            ledger = AccountBillingLedger(conn, clock=clock)
            pay = CommercialPaymentService(ledger, webhook_secret="whsec_test_local_only", clock=clock)

            # Live mode fails closed WAIT_COMMERCIAL without verified LiveMerchantConfig
            avail = pay.get_payment_availability(live=True)
            self.assertFalse(avail["available"])
            self.assertEqual(avail["status"], "WAIT_COMMERCIAL")
            with self.assertRaises(CommercialWaitError) as w_ctx:
                pay.create_topup_order("acct-pay", Decimal("10.00"), live=True)
            self.assertEqual(w_ctx.exception.code, "WAIT_COMMERCIAL")

            # First topup below 10.00 CNY rejected
            with self.assertRaises(AmountMismatchError):
                pay.create_topup_order("acct-pay", Decimal("5.00"))

            # Reject PAN/CVV fields
            with self.assertRaises(SensitiveFieldForbiddenError):
                pay.create_topup_order("acct-pay", Decimal("10.00"), metadata={"cvv": "999"})

            # Full sandbox lifecycle
            order = pay.create_topup_order("acct-pay", Decimal("10.00"), idempotency_key="ord-idem-1")
            oid = order["order_id"]

            # Out-of-order webhook before checkout rejected
            out_of_order_payload = {
                "event_id": "evt-ooo",
                "order_id": oid,
                "account_id": "acct-pay",
                "currency": "CNY",
                "amount_cny": "10.00",
                "status": "SUCCEEDED",
            }
            with self.assertRaises(OrderStateError):
                pay.handle_webhook(out_of_order_payload, sign_webhook_payload(out_of_order_payload, "whsec_test_local_only"))

            # Cross-account confirm rejected
            with self.assertRaises(OrderAccessDeniedError):
                pay.confirm_order(oid, account_id="other-user")

            pay.confirm_order(oid, account_id="acct-pay")
            chk = pay.create_sandbox_checkout(oid, account_id="acct-pay", return_url="https://app.local/success")
            self.assertTrue(chk["client_success_untrusted"])

            # Client redirect page NEVER settles order
            with self.assertRaises(UntrustedClientSuccessError):
                pay.complete_from_client_redirect(oid, account_id="acct-pay", query_params={"paid": "1"})

            # Bad signature, amount mismatch, currency mismatch rejected
            good_payload = {
                "event_id": "evt-ok-1",
                "order_id": oid,
                "account_id": "acct-pay",
                "currency": "CNY",
                "amount_cny": "10.00",
                "provider_order_ref": "prov-ref-1",
                "status": "SUCCEEDED",
            }
            with self.assertRaises(WebhookSignatureError):
                pay.handle_webhook(good_payload, "0" * 64)

            bad_amt = {**good_payload, "event_id": "evt-amt", "amount_cny": "9.99"}
            with self.assertRaises(AmountMismatchError):
                pay.handle_webhook(bad_amt, sign_webhook_payload(bad_amt, "whsec_test_local_only"))

            bad_cur = {**good_payload, "event_id": "evt-cur", "currency": "USD"}
            with self.assertRaises(AmountMismatchError):
                pay.handle_webhook(bad_cur, sign_webhook_payload(bad_cur, "whsec_test_local_only"))

            # Valid webhook credits atomically & issues receipt
            wh_res = pay.handle_webhook(good_payload, sign_webhook_payload(good_payload, "whsec_test_local_only"))
            self.assertEqual(wh_res["order"]["status"], "SUCCEEDED")
            self.assertEqual(wh_res["balance"]["paid_balance_micro"], 10 * MICRO_PER_CNY)
            self.assertEqual(wh_res["receipt"]["amount_cny"], "10.000000")

            # Replay rejected, zero double-credit
            with self.assertRaises(WebhookReplayError):
                pay.handle_webhook(good_payload, sign_webhook_payload(good_payload, "whsec_test_local_only"))
            self.assertEqual(ledger.get_balance_summary("acct-pay")["paid_balance_micro"], 10 * MICRO_PER_CNY)

            # Reconcile on already-succeeded order verifies without double credit
            rec = pay.reconcile_order_with_provider(
                oid,
                account_id="acct-pay",
                provider_query_fn=lambda _o: {"status": "SUCCEEDED", "currency": "CNY", "amount_cny": "10.00"},
            )
            self.assertTrue(rec["already_credited"])
            self.assertEqual(rec["balance"]["paid_balance_micro"], 10 * MICRO_PER_CNY)

            # Concurrent webhook race on a second order never double-credits
            ord2 = pay.create_topup_order("acct-pay", Decimal("10.00"), idempotency_key="ord-idem-2")
            oid2 = ord2["order_id"]
            pay.confirm_order(oid2, account_id="acct-pay")
            pay.create_sandbox_checkout(oid2, account_id="acct-pay")

            successes = []
            errors = []
            barrier = threading.Barrier(2)

            def _worker(idx: int):
                pl = {
                    "event_id": f"evt-race-{idx}",
                    "order_id": oid2,
                    "account_id": "acct-pay",
                    "currency": "CNY",
                    "amount_cny": "10.00",
                    "status": "SUCCEEDED",
                }
                sig = sign_webhook_payload(pl, "whsec_test_local_only")
                barrier.wait()
                try:
                    successes.append(pay.handle_webhook(pl, sig))
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=_worker, args=(1,))
            t2 = threading.Thread(target=_worker, args=(2,))
            t1.start(); t2.start()
            t1.join(); t2.join()
            self.assertEqual(len(successes), 1, msg=f"errors={errors!r}")
            self.assertEqual(len(errors), 1)
            self.assertEqual(ledger.get_balance_summary("acct-pay")["paid_balance_micro"], 20 * MICRO_PER_CNY)

            # Refund strictly limited to paid balance (grant 5.00 promo, spend 12.00 total: 5 promo + 7 paid -> only 13 paid left)
            ledger.grant_promo_credit("acct-pay", Decimal("5.00"), idempotency_key="promo-pay-1")
            res_spend = ledger.reserve("acct-pay", idempotency_key="res-spend-pay", reserve_cny=Decimal("12.00"))
            ledger.settle_reservation(res_spend["reservation_id"], account_id="acct-pay", idempotency_key="stl-sp", actual_cost_cny=Decimal("12.00"))
            # Remaining paid = 20 - 7 = 13.00; trying to refund both 10.00 orders (20.00) must fail on second!
            ref1 = pay.refund_order(oid, account_id="acct-pay", idempotency_key="ref-oid1")
            self.assertEqual(ref1["order"]["status"], "REFUNDED")
            self.assertEqual(ref1["balance"]["paid_balance_micro"], 3 * MICRO_PER_CNY)
            with self.assertRaises(Exception):
                pay.refund_order(oid2, account_id="acct-pay", idempotency_key="ref-oid2")

            # Live mode opens only when explicit LiveMerchantConfig is fully verified
            live_pay = CommercialPaymentService(
                ledger,
                live_mode_enabled=True,
                live_merchant_config=LiveMerchantConfig(
                    merchant_id="m-prod-1",
                    provider="alipay",
                    webhook_secret="prod-whsec-verified",
                    terms_verified=True,
                    provider_verified=True,
                    tax_invoicing_ready=True,
                    environment="prod",
                ),
            )
            self.assertTrue(live_pay.get_payment_availability(live=True)["available"])


if __name__ == "__main__":
    unittest.main()
