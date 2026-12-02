"""Tests for V18 Section 5 & 6: Unified Affiliate Engine, Pure Mode, SQLite Ledger, and Cloud Env Convergence."""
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

from deploy.mimi_cli.affiliate_engine import (
    AFFILIATE_PROGRAMS,
    AUTH_STATUS_AUTHORIZED,
    AUTH_STATUS_DISABLED_PURE,
    AUTH_STATUS_SURFACE_DENIED,
    AUTH_STATUS_UNSUPPORTED_REGION,
    AUTH_STATUS_WAIT_COMMERCIAL,
    AUTH_STATUS_WAIT_REFERRAL,
    AffiliateEngine,
    AffiliateError,
    IOS_CLOUD_PROMO_WAIT_STATUS,
    LEDGER_STATUS_CLAWED_BACK,
    LEDGER_STATUS_CONFIRMED,
    LEDGER_STATUS_ESTIMATED,
    LEDGER_STATUS_SETTLED_PAID,
    ONBOARDING_STATUSES,
    SignedApiLinkTransformAdapter,
    strip_affiliate_params,
)
from deploy.mimi_cli.cloud_onboarding import CloudOnboardingError, CloudOnboardingManager, TencentCPSReferral
from deploy.mimi_cli.mac_confidential import TIER_GENERIC_VPS, TIER_HARDWARE_CVM
from deploy.mimi_cli.official_services import OfficialServicesConfigStore
from frontend.server.app import App, create_server
from frontend.server.features.affiliate.feature import register as register_affiliate
from frontend.server.features.commercial.feature import register as register_commercial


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


class AffiliateEngineUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-aff-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.official = OfficialServicesConfigStore(self.root)
        self.db_path = self.root / "affiliate_state.sqlite3"
        self.engine = AffiliateEngine(state_db_path=self.db_path, official_services_store=self.official)

    def test_all_section6_programs_registered_and_region_routed(self):
        expected_ids = {
            "taobao_union",
            "jd_union",
            "pdd_jinbao",
            "amazon_associates",
            "ebay_epn",
            "temu_affiliate",
            "shopee_affiliate",
            "lazada_affiliate",
            "involve_asia",
            "coupang_partners",
            "awin",
            "cj",
            "impact",
            "rakuten",
            "foodpanda_affiliate",
            "ubereats_affiliate",
            "uber_affiliate",
            "tencent_cloud_cps",
            "travel",
            "hotel",
            "saas",
            "shopify_affiliate",
            "shopify_collabs",
            "partnerstack",
            "aliexpress_portals",
            "1688_fenxiaoke",
            "didi_cps",
            "amap_ride_cps",
            "meituan_union",
            "eleme_cps",
            "fliggy_cps",
            "grab_affiliate",
            "alibaba_cloud_cps",
            "tencent_cloud_intl_referral",
            "tencent_cloud_cvd",
            "digitalocean_referral",
        }
        self.assertEqual(set(AFFILIATE_PROGRAMS.keys()), expected_ids)

        cn_shopping = self.engine.route_eligible_programs(region="CN", category="domestic_shopping")
        self.assertEqual(
            {p["program_id"] for p in cn_shopping["eligible_programs"]},
            {"taobao_union", "jd_union", "pdd_jinbao", "1688_fenxiaoke"},
        )

        kr_shopping = self.engine.route_eligible_programs(region="KR", category="korea_shopping")
        self.assertEqual(
            [p["program_id"] for p in kr_shopping["eligible_programs"]],
            ["coupang_partners"],
        )

        sea = self.engine.route_eligible_programs(region="SG", category="sea_shopping")
        self.assertEqual(
            {p["program_id"] for p in sea["eligible_programs"]},
            {"shopee_affiliate", "lazada_affiliate", "involve_asia"},
        )

        # Reserved slots appear with WAIT_COMMERCIAL_AUTH
        reserved = [p for p in self.engine.list_programs() if p["reserved"]]
        self.assertEqual({p["program_id"] for p in reserved}, {"travel", "hotel", "saas"})
        for item in reserved:
            self.assertEqual(item["auth_status"], AUTH_STATUS_WAIT_COMMERCIAL)

        programs = {item["program_id"]: item for item in self.engine.list_programs()}
        self.assertEqual(programs["meituan_union"]["entity_eligibility"], "enterprise_only")
        self.assertEqual(programs["tencent_cloud_cps"]["entity_eligibility"], "individual_only")
        self.assertEqual(programs["jd_union"]["entity_eligibility"], "enterprise_for_high_api")
        self.assertEqual(programs["alibaba_cloud_cps"]["entity_eligibility"], "both")
        self.assertEqual(programs["tencent_cloud_cvd"]["auth_status"], AUTH_STATUS_WAIT_REFERRAL)
        self.assertTrue(all(item["onboarding_status"] == "NOT_APPLIED" for item in programs.values()))

    def test_onboarding_lifecycle_and_legacy_approval_migration(self):
        for status in sorted(ONBOARDING_STATUSES):
            result = self.engine.configure_program_auth(
                "amazon_associates", onboarding_status=status, tracking_id="sandbox-20",
            )
            self.assertEqual(result["onboarding_status"], status)
            expected = AUTH_STATUS_AUTHORIZED if status == "APPROVED" else AUTH_STATUS_WAIT_COMMERCIAL
            self.assertEqual(result["status"], expected)
            self.assertEqual(self.engine.get_program_auth("amazon_associates"), result)

        with self.assertRaises(AffiliateError):
            self.engine.configure_program_auth("amazon_associates", approved=True, onboarding_status="REJECTED")
        with self.assertRaises(AffiliateError):
            self.engine.configure_program_auth("amazon_associates", onboarding_status="APPROVED")

        self.engine.configure_program_auth("amazon_associates", approved=True, tracking_id="sandbox-20")
        self.engine.configure_program_auth("ebay_epn", approved=False)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("ALTER TABLE program_auth_configs DROP COLUMN onboarding_status")
        migrated = AffiliateEngine(state_db_path=self.db_path)
        self.assertEqual(migrated.get_program_auth("amazon_associates")["onboarding_status"], "APPROVED")
        self.assertEqual(migrated.get_program_auth("amazon_associates")["status"], AUTH_STATUS_AUTHORIZED)
        self.assertEqual(migrated.get_program_auth("ebay_epn")["onboarding_status"], "WAIT_COMMERCIAL_AUTH")

    def test_signed_api_adapter_requires_configuration_and_validates_redirect_host(self):
        args = {
            "program_id": "jd_union", "region": "CN",
            "target_url": "https://item.jd.com/123.html?sku=123&rid=stale",
        }
        clean_url = "https://item.jd.com/123.html?sku=123"
        auth = self.engine.configure_program_auth("jd_union", approved=True, partner_id="sandbox")
        self.assertEqual(auth["status"], AUTH_STATUS_WAIT_COMMERCIAL)
        wait = self.engine.resolve_link(**args, resolved_redirect_url="https://u.jd.com/request-supplied")
        self.assertEqual(wait["resolved_url"], clean_url)
        self.assertFalse(wait["affiliate_applied"])
        self.assertIsNone(wait["attribution_token"])

        calls = []
        redirect = "https://u.jd.com/sandbox-generated"

        def generate_signed_link(url, token):
            calls.append((url, token))
            return redirect

        configured = AffiliateEngine(
            state_db_path=self.db_path,
            link_transforms={"jd_union": SignedApiLinkTransformAdapter(generate_signed_link)},
        )
        result = configured.resolve_link(**args, idempotency_key="jd-once")
        self.assertEqual(result["status"], AUTH_STATUS_AUTHORIZED)
        self.assertEqual(result["resolved_url"], redirect)
        self.assertEqual(calls, [(clean_url, result["attribution_token"])])
        self.assertEqual(configured.resolve_link(**args, idempotency_key="jd-once")["attribution_token"], result["attribution_token"])
        self.assertEqual(configured.resolve_link(**args, pure_mode=True, idempotency_key="jd-once")["resolved_url"], clean_url)
        self.assertEqual(len(calls), 1)

        for unsafe in ("https://u.jd.com.evil.example/a", "http://u.jd.com/a", "https://item.jd.com/123?pid=fake"):
            with self.subTest(url=unsafe):
                redirect = unsafe
                refused = configured.resolve_link(**args)
                self.assertEqual(refused["status"], AUTH_STATUS_WAIT_COMMERCIAL)
                self.assertEqual(refused["resolved_url"], clean_url)
                self.assertIsNone(refused["attribution_token"])

        configured.configure_program_auth("jd_union", onboarding_status="SUSPENDED")
        suspended = configured.resolve_link(**args, idempotency_key="jd-once")
        self.assertEqual(suspended["status"], AUTH_STATUS_WAIT_COMMERCIAL)
        self.assertEqual(suspended["resolved_url"], clean_url)

    def test_fail_closed_without_commercial_auth_and_surface_denial(self):
        # Unconfigured program never fabricates commission rate or tracking link
        res = self.engine.resolve_link(
            program_id="amazon_associates",
            target_url="https://www.amazon.com/dp/B00123456?q=laptop&tag=stale-20&utm_source=old",
            region="US",
            principal="alice",
        )
        self.assertEqual(res["status"], AUTH_STATUS_WAIT_COMMERCIAL)
        self.assertFalse(res["affiliate_applied"])
        self.assertIsNone(res["attribution_token"])
        self.assertIsNone(res["commission_bps"])
        self.assertEqual(res["resolved_url"], "https://www.amazon.com/dp/B00123456?q=laptop")

        # Tencent Cloud CPS without referral fails closed with WAIT_REFERRAL + neutral alternatives
        tc_wait = self.engine.resolve_link(
            program_id="tencent_cloud_cps",
            target_url="https://cloud.tencent.com/product/cvm",
            region="CN",
            principal="alice",
            product="cvm",
        )
        self.assertEqual(tc_wait["status"], AUTH_STATUS_WAIT_REFERRAL)
        self.assertFalse(tc_wait["affiliate_applied"])
        self.assertEqual(tc_wait["official_direct_url"], "https://cloud.tencent.com/product/cvm")
        self.assertTrue(len(tc_wait["neutral_alternatives"]) >= 4)

        # Denied surface (chat/research/genui) hard-blocks commercial tracking even when authorized
        self.engine.configure_program_auth(
            "amazon_associates",
            approved=True,
            tracking_id="mimi-test-20",
            commission_bps=400,
        )
        denied = self.engine.resolve_link(
            program_id="amazon_associates",
            target_url="https://www.amazon.com/dp/B00123456",
            region="US",
            surface="chat",
        )
        self.assertEqual(denied["status"], AUTH_STATUS_SURFACE_DENIED)
        self.assertFalse(denied["affiliate_applied"])
        self.assertIsNone(denied["attribution_token"])

        # Secret fields and non-HTTPS URLs rejected fail-closed
        with self.assertRaises(AffiliateError) as ctx_secret:
            self.engine.configure_program_auth(
                "jd_union",
                approved=True,
                partner_id="jd-123",
                extra_metadata={"api_key": "secret-should-never-store"},
            )
        self.assertEqual(ctx_secret.exception.code, "E_FORBIDDEN_SECRET_FIELD")

        with self.assertRaises(AffiliateError) as ctx_http:
            self.engine.resolve_link(
                program_id="jd_union",
                target_url="http://item.jd.com/12345.html",
                region="CN",
            )
        self.assertEqual(ctx_http.exception.code, "E_NON_HTTPS_URL")

    def test_authorized_resolution_tencent_integration_and_pure_mode_ranking_invariance(self):
        # Configure Amazon Associates + Tencent Cloud CPS
        self.engine.configure_program_auth(
            "amazon_associates",
            approved=True,
            tracking_id="mimi-assoc-20",
            commission_bps=500,
        )
        ok = self.engine.resolve_link(
            program_id="amazon_associates",
            target_url="https://www.amazon.com/dp/B0999?k=ssd&utm_medium=cpc",
            region="US",
            principal="alice",
            surface="cloud_buying_advisor",
            idempotency_key="idem-amz-1",
        )
        self.assertEqual(ok["status"], AUTH_STATUS_AUTHORIZED)
        self.assertTrue(ok["affiliate_applied"])
        self.assertIn("tag=mimi-assoc-20", ok["resolved_url"])
        self.assertIn(f"ascsubtag={ok['attribution_token']}", ok["resolved_url"])
        self.assertNotIn("utm_medium", ok["resolved_url"])

        # Idempotent replay returns exact same attribution token
        replay = self.engine.resolve_link(
            program_id="amazon_associates",
            target_url="https://www.amazon.com/dp/B0999?k=ssd&utm_medium=cpc",
            region="US",
            principal="alice",
            surface="cloud_buying_advisor",
            idempotency_key="idem-amz-1",
        )
        self.assertEqual(replay["attribution_token"], ok["attribution_token"])
        self.assertTrue(replay["idempotent_replay"])

        # Tencent Cloud CPS integrates validate_tencent_cps_url (rejects hijacked redirect)
        with self.assertRaises(CloudOnboardingError):
            self.engine.configure_program_auth(
                "tencent_cloud_cps",
                approved=True,
                tencent_referral=TencentCPSReferral(
                    enabled=True,
                    referral_url="https://cloud.tencent.com/act/cps/redirect?target=https://evil.example/steal",
                    product="cvm",
                    region="ap-shanghai",
                    channel_type="personal_cps",
                    authorized_by_user=True,
                    real_name_verified_individual=True,
                ),
            )

        self.engine.configure_program_auth(
            "tencent_cloud_cps",
            approved=True,
            commission_bps=1500,
            tencent_referral=TencentCPSReferral(
                enabled=True,
                referral_url="https://cloud.tencent.com/act/cps/cvm?from=mimi_user_cps",
                product="cvm",
                region="ap-shanghai",
                channel_type="personal_cps",
                authorized_by_user=True,
                real_name_verified_individual=True,
            ),
        )
        tc_ok = self.engine.resolve_link(
            program_id="tencent_cloud_cps",
            target_url="https://cloud.tencent.com/product/cvm",
            region="CN",
            principal="alice",
            product="cvm",
        )
        self.assertEqual(tc_ok["status"], AUTH_STATUS_AUTHORIZED)
        self.assertTrue(tc_ok["affiliate_applied"])
        self.assertFalse(tc_ok["auto_open_browser"])
        self.assertFalse(tc_ok["attribution_cookies"])
        self.assertFalse(tc_ok["background_redirect"])

        # Pure mode strips affiliate parameters & preserves identical natural ranking regardless of commission
        offers = [
            {
                "offer_id": "offer_low_comm_best_rank",
                "organic_rank": 1,
                "program_id": "jd_union",
                "commission_bps": 50,
                "url": "https://item.jd.com/111.html?sku=111&utm_source=jd_aff&rid=999",
            },
            {
                "offer_id": "offer_high_comm_worst_rank",
                "organic_rank": 3,
                "program_id": "amazon_associates",
                "commission_bps": 2000,
                "url": "https://www.amazon.com/dp/B222?k=ssd&tag=mimi-assoc-20&ascsubtag=attr_1",
            },
            {
                "offer_id": "offer_mid_rank",
                "organic_rank": 2,
                "program_id": "taobao_union",
                "commission_bps": 100,
                "url": "https://item.taobao.com/item.htm?id=333&ali_trackid=xyz&spm=1.2",
            },
        ]
        normal_ranked = self.engine.rank_offers(offers, pure_mode=False)
        pure_ranked = self.engine.rank_offers(offers, pure_mode=True)
        self.assertEqual(
            [o["offer_id"] for o in normal_ranked["offers"]],
            ["offer_low_comm_best_rank", "offer_mid_rank", "offer_high_comm_worst_rank"],
        )
        self.assertEqual(
            [o["offer_id"] for o in pure_ranked["offers"]],
            [o["offer_id"] for o in normal_ranked["offers"]],
        )
        for o in pure_ranked["offers"]:
            self.assertFalse(o["affiliate_applied"])
            self.assertIsNone(o["commission_bps"])
            self.assertNotIn("tag=", o["url"])
            self.assertNotIn("utm_source=", o["url"])
            self.assertNotIn("ali_trackid=", o["url"])
        self.assertEqual(
            pure_ranked["offers"][1]["url"],
            "https://item.taobao.com/item.htm?id=333",
        )

        # OfficialServicesConfigStore Pure mode automatically propagates to resolve_link
        self.official.set_pure_mode(True)
        pure_res = self.engine.resolve_link(
            program_id="amazon_associates",
            target_url="https://www.amazon.com/dp/B0999?k=ssd&tag=mimi-assoc-20&ascsubtag=abc",
            region="US",
            principal="alice",
        )
        self.assertEqual(pure_res["status"], AUTH_STATUS_DISABLED_PURE)
        self.assertFalse(pure_res["affiliate_applied"])
        self.assertTrue(pure_res["pure_mode"])
        self.assertEqual(pure_res["resolved_url"], "https://www.amazon.com/dp/B0999?k=ssd")

    def test_strict_ledger_statuses_reconciliation_and_refund_clawback(self):
        # Verify WAL mode on SQLite
        with sqlite3.connect(str(self.db_path)) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

        self.engine.configure_program_auth(
            "coupang_partners",
            approved=True,
            tracking_id="AF12345",
            commission_bps=300,
            currency="KRW",
        )

        # Float currency rejected
        with self.assertRaises(AffiliateError) as ctx_float:
            self.engine.record_commission_entry(
                program_id="coupang_partners",
                order_ref="ord-float",
                order_amount=100.5,  # type: ignore[arg-type]
            )
        self.assertEqual(ctx_float.exception.code, "E_FLOAT_CURRENCY_FORBIDDEN")

        # Cannot record CONFIRMED without verified receipt_id
        with self.assertRaises(AffiliateError) as ctx_rcpt:
            self.engine.record_commission_entry(
                program_id="coupang_partners",
                order_ref="ord-no-rcpt",
                order_amount_micros=10_000_000,
                status=LEDGER_STATUS_CONFIRMED,
            )
        self.assertEqual(ctx_rcpt.exception.code, "E_CONFIRMED_REQUIRES_RECEIPT")

        # Create 3 entries: e1 stays ESTIMATED, e2 -> CONFIRMED -> SETTLED_PAID, e3 -> CONFIRMED -> CLAWED_BACK
        e1 = self.engine.record_commission_entry(
            program_id="coupang_partners",
            order_ref="kr-ord-1",
            principal="alice",
            region="KR",
            order_amount_micros=100_000_000,  # 100.000000 KRW -> 3% = 3_000_000
        )
        e2 = self.engine.record_commission_entry(
            program_id="coupang_partners",
            order_ref="kr-ord-2",
            principal="alice",
            region="KR",
            order_amount_micros=200_000_000,  # 6_000_000
        )
        e3 = self.engine.record_commission_entry(
            program_id="coupang_partners",
            order_ref="kr-ord-3",
            principal="alice",
            region="KR",
            order_amount_micros=50_000_000,  # 1_500_000
        )
        self.assertEqual(e1["status"], LEDGER_STATUS_ESTIMATED)
        self.assertEqual(e1["commission_micros"], 3_000_000)

        e2_conf = self.engine.confirm_commission(e2["entry_id"], receipt_id="cp-rcpt-2")
        e3_conf = self.engine.confirm_commission(e3["entry_id"], receipt_id="cp-rcpt-3")
        self.assertEqual(e2_conf["status"], LEDGER_STATUS_CONFIRMED)
        self.assertEqual(e3_conf["status"], LEDGER_STATUS_CONFIRMED)

        # Before settlement: ESTIMATED != CONFIRMED != SETTLED_PAID
        pre_summary = self.engine.get_ledger_summary(principal="alice")
        self.assertTrue(pre_summary["estimated_is_not_confirmed"])
        self.assertTrue(pre_summary["estimated_is_not_paid"])
        self.assertTrue(pre_summary["confirmed_is_not_paid"])
        self.assertEqual(pre_summary["totals_by_status"][LEDGER_STATUS_ESTIMATED], {"KRW": 3_000_000})
        self.assertEqual(pre_summary["totals_by_status"][LEDGER_STATUS_CONFIRMED], {"KRW": 7_500_000})
        self.assertEqual(pre_summary["totals_by_status"][LEDGER_STATUS_SETTLED_PAID], {})

        # Reconcile settlement batch: settle e2, clawback e3, and flag e1 as unconfirmed_estimated
        batch = self.engine.reconcile_settlement(
            batch_id="batch-kr-001",
            program_id="coupang_partners",
            currency="KRW",
            items=[
                {"entry_id": e2["entry_id"], "amount_micros": 6_000_000, "action": "SETTLE"},
                {"entry_id": e3["entry_id"], "amount_micros": 1_500_000, "action": "CLAWBACK", "reason": "customer_refund"},
            ],
            reported_total_micros=4_500_000,
        )
        self.assertEqual(batch["status"], "RECONCILED")
        self.assertEqual(batch["net_payable_micros"], 4_500_000)
        self.assertEqual(batch["discrepancy_micros"], 0)

        # Post-settlement clawback on SETTLED_PAID e2 also works and is idempotent
        cb_e2 = self.engine.clawback_commission(
            clawback_id="cb-post-settle-2",
            entry_id=e2["entry_id"],
            reason="chargeback",
        )
        self.assertEqual(cb_e2["status"], LEDGER_STATUS_CLAWED_BACK)
        cb_e2_replay = self.engine.clawback_commission(
            clawback_id="cb-post-settle-2",
            entry_id=e2["entry_id"],
            reason="chargeback",
        )
        self.assertTrue(cb_e2_replay["idempotent_replay"])

        # CLAWED_BACK cannot be confirmed again
        with self.assertRaises(AffiliateError) as ctx_cb:
            self.engine.confirm_commission(e3["entry_id"], receipt_id="cp-rcpt-fake")
        self.assertEqual(ctx_cb.exception.code, "E_CLAWED_BACK_IMMUTABLE")

        post_summary = self.engine.get_ledger_summary(principal="alice")
        self.assertEqual(post_summary["totals_by_status"][LEDGER_STATUS_ESTIMATED], {"KRW": 3_000_000})
        self.assertEqual(post_summary["totals_by_status"][LEDGER_STATUS_CONFIRMED], {})
        self.assertEqual(post_summary["totals_by_status"][LEDGER_STATUS_SETTLED_PAID], {})
        self.assertEqual(post_summary["totals_by_status"][LEDGER_STATUS_CLAWED_BACK], {"KRW": 7_500_000})

    def test_section5_execution_environments_convergence_ios_gate_and_cvm_attestation(self):
        # Default macOS + ordinary VM (no hardware attestation)
        macos_env = self.engine.build_execution_environments_convergence(
            platform="macos",
            region="ap-shanghai",
            product="cvm",
        )
        self.assertTrue(macos_env["zero_server_reselling"])
        self.assertTrue(macos_env["no_mimi_cloud_subscription"])
        self.assertFalse(macos_env["mimi_cloud_subscription_offered"])
        self.assertFalse(macos_env["self_rented"])
        self.assertFalse(macos_env["confidential_compute_verified"])
        self.assertEqual(
            [e["id"] for e in macos_env["environments"]],
            ["local_pc", "byo_server", "tencent_cloud_direct"],
        )
        for env in macos_env["environments"]:
            self.assertFalse(env["self_rented"])
            self.assertTrue(env["no_mimi_cloud_subscription"])
            self.assertFalse(env["confidential_compute_verified"])
        byo = macos_env["environments"][1]
        self.assertEqual(byo["security_tier"], TIER_GENERIC_VPS)
        self.assertFalse(byo["ssh_install_plan"]["tofu_allowed"])
        self.assertTrue(byo["disconnect_recovery_plan"]["duplicate_purchase_blocked_while_unknown"])

        # iOS third-party cloud promo entry MUST fail closed behind WAIT_APPLE_REVIEW_CONFIRMATION
        ios_gated = self.engine.build_execution_environments_convergence(
            platform="ios",
            region="ap-shanghai",
            ios_cloud_promo_enabled=False,
            tencent_referral=TencentCPSReferral(
                enabled=True,
                referral_url="https://cloud.tencent.com/act/cps/cvm?from=mimi",
                product="cvm",
                region="ap-shanghai",
                channel_type="personal_cps",
                authorized_by_user=True,
                real_name_verified_individual=True,
            ),
        )
        self.assertFalse(ios_gated["ios_cloud_promo_allowed"])
        self.assertEqual(ios_gated["ios_cloud_promo_status"], IOS_CLOUD_PROMO_WAIT_STATUS)
        tc_guidance = ios_gated["environments"][2]["official_setup_guidance"]
        self.assertFalse(tc_guidance["ios_promo_visible"])
        self.assertFalse(tc_guidance["referral"]["cps_active"])
        self.assertIsNone(tc_guidance["referral"]["referral_url"])

        # Hardware attestation verified with SNP/TDX measurement upgrades confidential_compute_verified=True
        attested = self.engine.build_execution_environments_convergence(
            platform="macos",
            region="ap-shanghai",
            hardware_attestation_verified=True,
            attestation_evidence={"tee_type": "AMD_SEV_SNP", "measurement": "sha384:abcd1234"},
        )
        self.assertTrue(attested["confidential_compute_verified"])
        self.assertEqual(attested["environments"][2]["security_tier"], TIER_HARDWARE_CVM)
        self.assertTrue(attested["environments"][2]["confidential_compute_verified"])


class AffiliateFeatureHttpLoopbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-aff-http-")
        self.addCleanup(self.tmp.cleanup)
        self.state_root = Path(self.tmp.name)
        self.current_auth: dict[str, object] = {"authenticated": False}
        self.ops_roles = {("ops-1", "default"): "billing_admin", ("support-1", "default"): "support_readonly"}
        self.app = App(services={
            "v18_state_root": str(self.state_root),
            "affiliate_ops_role_for": lambda principal, profile: self.ops_roles.get((principal, profile)),
        })
        self.app.set_auth_provider(lambda _req: dict(self.current_auth))
        register_affiliate(self.app)
        register_commercial(self.app)
        self.server = create_server(self.app, port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.auth_headers: dict[str, str] = {}

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_http_endpoints_end_to_end_and_auth_required(self):
        # Unauthenticated rejected
        st_unauth, body_unauth = _http_json(self._url("/api/features/affiliate/programs"))
        self.assertEqual(st_unauth, 401)
        self.assertEqual(body_unauth["error"]["code"], "AUTH_REQUIRED")

        # Authenticate host identity
        self.current_auth = {"authenticated": True, "principal": "alice", "profile": "default"}

        # 1. GET /programs
        st, progs = _http_json(self._url("/api/features/affiliate/programs?region=KR"), headers=self.auth_headers)
        self.assertEqual(st, 200)
        pids = {p["program_id"] for p in progs["programs"]}
        self.assertIn("coupang_partners", pids)
        self.assertIn("uber_affiliate", pids)

        # 2. POST /resolve (fail-closed WAIT_COMMERCIAL_AUTH before approval)
        st, res_wait = _http_json(
            self._url("/api/features/affiliate/resolve"),
            method="POST",
            headers=self.auth_headers,
            body={
                "program_id": "shopee_affiliate",
                "target_url": "https://shopee.sg/item/123?q=mouse&utm_source=stale",
                "region": "SG",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(res_wait["status"], AUTH_STATUS_WAIT_COMMERCIAL)
        self.assertFalse(res_wait["affiliate_applied"])
        self.assertEqual(res_wait["resolved_url"], "https://shopee.sg/item/123?q=mouse")

        # Authorize a parameter-based network and resolve + attribution lookup
        engine: AffiliateEngine = self.app.services["affiliate_engine"]
        engine.configure_program_auth(
            "ebay_epn",
            approved=True,
            tracking_id="sandbox-epn",
            commission_bps=600,
        )
        st, res_ok = _http_json(
            self._url("/api/features/affiliate/attribution"),
            method="POST",
            headers=self.auth_headers,
            body={
                "program_id": "ebay_epn",
                "target_url": "https://www.ebay.com/itm/123",
                "region": "US",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(res_ok["status"], AUTH_STATUS_AUTHORIZED)
        self.assertIn("campid=sandbox-epn", res_ok["resolved_url"])
        token = res_ok["attribution_token"]
        self.assertTrue(token.startswith("attr_"))

        st, attr_get = _http_json(
            self._url(f"/api/features/affiliate/attribution?attribution_token={token}"),
            headers=self.auth_headers,
        )
        self.assertEqual(st, 200)
        self.assertEqual(attr_get["attribution_token"], token)

        # 3. POST /ledger -> record ESTIMATED, confirm CONFIRMED, reconcile SETTLED_PAID, then POST /clawback
        st, led_est = _http_json(
            self._url("/api/features/affiliate/ledger"),
            method="POST",
            headers=self.auth_headers,
            body={
                "action": "record",
                "program_id": "ebay_epn",
                "order_ref": "sg-ord-100",
                "region": "US",
                "order_amount": "100.00",
                "attribution_token": token,
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(led_est["status"], LEDGER_STATUS_ESTIMATED)
        self.assertEqual(led_est["commission_micros"], 6_000_000)

        spoofed_headers = {"X-Role": "billing_admin", "X-Webhook-Signature": "unverified"}
        restricted_requests = (
            ("POST", "ledger", {"action": "confirm", "entry_id": led_est["entry_id"]}),
            ("POST", "ledger", {"action": "reconcile_settlement", "items": []}),
            ("POST", "ledger", {"action": "record", "status": "CONFIRMED", "role": "billing_admin", "receipt_id": "fake"}),
            ("POST", "clawback", {"entry_id": led_est["entry_id"]}),
            ("GET", "admin/program_auth", None),
            ("POST", "admin/program_auth", {"program_id": "ebay_epn", "approved": True}),
        )
        for principal, profile in (("alice", "default"), ("support-1", "default"), ("ops-1", "consumer")):
            self.current_auth.update(principal=principal, profile=profile)
            for method, path, body in restricted_requests:
                with self.subTest(principal=principal, profile=profile, method=method, path=path, body=body):
                    status, denied = _http_json(
                        self._url(f"/api/features/affiliate/{path}"),
                        method=method, headers=spoofed_headers, body=body,
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(denied["error"]["code"], "BILLING_ADMIN_REQUIRED")

        self.current_auth.update(principal="ops-1", profile="default")
        st, led_conf = _http_json(
            self._url("/api/features/affiliate/ledger"),
            method="POST",
            headers=self.auth_headers,
            body={
                "action": "confirm",
                "entry_id": led_est["entry_id"],
                "receipt_id": "shp-rcpt-100",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(led_conf["status"], LEDGER_STATUS_CONFIRMED)

        st, batch = _http_json(
            self._url("/api/features/affiliate/ledger"),
            method="POST",
            headers=self.auth_headers,
            body={
                "action": "reconcile_settlement",
                "batch_id": "batch-sg-1",
                "program_id": "ebay_epn",
                "currency": "USD",
                "items": [{"entry_id": led_est["entry_id"], "amount_micros": 6_000_000, "action": "SETTLE"}],
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(batch["status"], "RECONCILED")

        self.current_auth["principal"] = "alice"
        st, led_sum = _http_json(self._url("/api/features/affiliate/ledger"), headers=self.auth_headers)
        self.assertEqual(st, 200)
        self.assertEqual(led_sum["totals_by_status"][LEDGER_STATUS_SETTLED_PAID], {"USD": 6_000_000})
        self.assertEqual(led_sum["totals_by_status"][LEDGER_STATUS_ESTIMATED], {})

        # 4. POST /clawback
        self.current_auth["principal"] = "ops-1"
        st, cb = _http_json(
            self._url("/api/features/affiliate/clawback"),
            method="POST",
            headers=self.auth_headers,
            body={
                "clawback_id": "cb-sg-100",
                "entry_id": led_est["entry_id"],
                "reason": "order_refunded",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(cb["status"], LEDGER_STATUS_CLAWED_BACK)

        # 5. GET /execution_environments
        st, env_data = _http_json(
            self._url("/api/features/affiliate/execution_environments?platform=ios&region=ap-shanghai"),
            headers=self.auth_headers,
        )
        self.assertEqual(st, 200)
        self.assertEqual(env_data["server_compare"]["view"], "ServerCompare")
        self.assertEqual(env_data["environment_setup"]["view"], "EnvironmentSetup")
        self.assertEqual(env_data["ios_cloud_promo_status"], IOS_CLOUD_PROMO_WAIT_STATUS)
        self.assertFalse(env_data["confidential_compute_verified"])
        self.assertTrue(env_data["zero_server_reselling"])
        self.assertTrue(env_data["no_mimi_cloud_subscription"])
        self.assertEqual(strip_affiliate_params("https://www.amazon.com/dp/B1?tag=x&q=1"), "https://www.amazon.com/dp/B1?q=1")

    def test_commercial_routes_use_affiliate_config_and_distinguish_cloud_products(self):
        self.current_auth = {"authenticated": True, "principal": "ops-1", "profile": "default"}
        admin_url = self._url("/api/features/affiliate/admin/program_auth")
        advisor_url = self._url("/api/features/commercial/cloud-advisor")
        overview_url = self._url("/api/features/commercial/overview")
        legacy = CloudOnboardingManager(state_path=self.state_root / "cloud_onboarding.json")
        legacy.configure_tencent_cps_referral(TencentCPSReferral(
            enabled=True, referral_url="https://cloud.tencent.com/act/cps/cvm?from=legacy-fixture",
            authorized_by_user=True, real_name_verified_individual=True,
        ))
        self.app.services["cloud_onboarding"] = legacy
        self.assertNotIn("affiliate_engine", self.app.services)

        status, view = _http_json(advisor_url)
        self.assertEqual(status, 200, view)
        self.assertEqual(view["referral"]["status"], AUTH_STATUS_WAIT_REFERRAL)
        self.assertIsNone(view["referral"]["referral_url"])
        engine = self.app.services["affiliate_engine"]

        referral_url = "https://cloud.tencent.com/act/cps/cvm?from=gateway-fixture"
        status, configured = _http_json(admin_url, method="POST", body={
            "program_id": "tencent_cloud_cps",
            "onboarding_status": "APPROVED",
            "tencent_referral": {
                "enabled": True, "referral_url": referral_url,
                "authorized_by_user": True, "real_name_verified_individual": True,
            },
        })
        self.assertEqual(status, 200, configured)
        self.assertEqual(configured["status"], AUTH_STATUS_AUTHORIZED)
        self.assertEqual(_http_json(f"{admin_url}?program_id=tencent_cloud_cps"), (200, configured))
        self.assertNotIn("tencent_referral", configured)
        self.assertIs(self.app.services["affiliate_engine"], engine)

        status, view = _http_json(overview_url)
        self.assertEqual(status, 200, view)
        self.assertEqual(view["tencent_referral"]["status"], "VERIFIED_REFERRAL")
        self.assertEqual(view["tencent_referral"]["referral_url"], referral_url)

        for product, name, suffix in (
            ("cvm", "Cloud Virtual Machine (CVM)", "/product/cvm"),
            ("lighthouse", "Lighthouse", "/product/lighthouse"),
            ("cvd", "Cloud Virtual Desktop (CVD)", "/product/cvd"),
        ):
            with self.subTest(product=product):
                status, view = _http_json(f"{advisor_url}?product={product}")
                self.assertEqual(status, 200, view)
                self.assertEqual(view["product_name"], name)
                self.assertTrue(view["official_non_referral_url"].endswith(suffix))
                if product != "cvm":
                    self.assertEqual(view["referral"]["status"], AUTH_STATUS_WAIT_REFERRAL)
                    self.assertEqual(view["candidates"], [])
        status, other_region = _http_json(f"{advisor_url}?region=ap-singapore")
        self.assertEqual(status, 200, other_region)
        self.assertIsNone(other_region["referral"]["referral_url"])

        official = self.app.services["official_services"]
        official.set_pure_mode(True)
        status, view = _http_json(advisor_url)
        self.assertEqual(status, 200, view)
        self.assertEqual(view["referral"]["status"], "DISABLED_BY_USER_OR_PURE")
        self.assertIsNone(view["referral"]["referral_url"])
        official.set_pure_mode(False)

        status, suspended = _http_json(admin_url, method="POST", body={
            "program_id": "tencent_cloud_cps", "onboarding_status": "SUSPENDED",
        })
        self.assertEqual(status, 200, suspended)
        self.assertEqual(suspended["status"], AUTH_STATUS_WAIT_REFERRAL)
        self.assertIsNone(_http_json(advisor_url)[1]["referral"]["referral_url"])


if __name__ == "__main__":
    unittest.main()
