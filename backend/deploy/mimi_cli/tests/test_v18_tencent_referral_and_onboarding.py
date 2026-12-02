"""BZ02, BZ05 & BZ06 Tests: Tencent CPS Validation, WAIT_REFERRAL, Confirmed Receipts & FirstRunFlow."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
PURE_PLUGIN_DIR = REPO_ROOT / "plugins" / "mimi-pure"
for _p in (str(REPO_ROOT), str(PURE_PLUGIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.mimi_cli.cloud_onboarding import (  # noqa: E402
    CPS_STATUS_DISABLED,
    CPS_STATUS_VERIFIED,
    CPS_STATUS_WAIT_REFERRAL,
    CloudOnboarding,
    CloudOnboardingError,
    CloudOnboardingManager,
    CloudSKUOption,
    TENCENT_REFERRAL_DISCLOSURE,
    TencentCPSReferral,
    build_tencent_cloud_advisor_plan,
    validate_tencent_cps_url,
)
from deploy.mimi_cli.mac_confidential import TIER_GENERIC_VPS  # noqa: E402
from deploy.mimi_cli.mimi_onboarding import FirstRunFlow, OFFICIAL_MODEL, OFFICIAL_PROVIDER  # noqa: E402
from deploy.mimi_cli.official_services import OfficialServicesConfigStore  # noqa: E402
from mimi_pure import MimiPurePlugin  # noqa: E402


def _sample_skus(region: str = "ap-shanghai") -> list[CloudSKUOption]:
    return [
        CloudSKUOption(
            provider="tencent_cloud",
            sku_id="lighthouse-2c4g",
            vcpu=2,
            memory_gb=4,
            region=region,
            os_name="ubuntu-24.04",
            arch="x86_64",
            billing_cycle="monthly",
            live_monthly_price=None,
            currency="CNY",
            price_source="unquoted_offline",
            is_hardware_cvm=False,
            security_tier_estimate=TIER_GENERIC_VPS,
        )
    ]


class BZ05BZ06TencentCPSAndReceiptsTests(unittest.TestCase):
    def test_cvd_is_tencent_virtual_desktop_and_no_product_claims_attestation(self):
        for product in ("cvm", "lighthouse", "cvd"):
            plan = build_tencent_cloud_advisor_plan(skus=_sample_skus(), product=product)
            self.assertEqual(plan["referral"]["product"], product)
            self.assertIs(plan["referral"]["confidential_compute_verified"], False)
            self.assertIs(plan["candidates"][0]["confidential_compute_verified"], False)
        self.assertEqual(plan["referral"]["product_name"], "Tencent Cloud Virtual Desktop (CVD)")
        self.assertEqual(plan["official_non_referral_url"], "https://cloud.tencent.com/product/cvd")
        with self.assertRaises(CloudOnboardingError):
            validate_tencent_cps_url("https://cloud.tencent.com/product/cvm", product="cvd", region="ap-shanghai")

    def test_validate_tencent_cps_url_region_product_and_hijack_checks(self):
        # Valid CN personal CPS URL
        ok_cn = validate_tencent_cps_url(
            "https://cloud.tencent.com/act/cps/redirect?redirect=https%3A%2F%2Fcloud.tencent.com%2Fproduct%2Fcvm&from=12345",
            product="cvm",
            region="ap-shanghai",
            authorized_by_user=True,
        )
        self.assertTrue(ok_cn["valid"])
        self.assertEqual(ok_cn["channel"], "cn")

        # Valid INTL CPS URL
        ok_intl = validate_tencent_cps_url(
            "https://intl.cloud.tencent.com/product/lighthouse?region=ap-singapore&cps_key=abc",
            product="lighthouse",
            region="ap-singapore",
            authorized_by_user=True,
        )
        self.assertTrue(ok_intl["valid"])
        self.assertEqual(ok_intl["channel"], "intl")

        # Reject non-HTTPS
        with self.assertRaises(CloudOnboardingError) as ctx:
            validate_tencent_cps_url(
                "http://cloud.tencent.com/product/cvm",
                product="cvm",
                region="ap-shanghai",
                authorized_by_user=True,
            )
        self.assertEqual(ctx.exception.code, "E_CPS_NON_HTTPS")

        # Reject arbitrary / lookalike domains
        for bad_url in (
            "https://evil.example.com/cvm",
            "https://cloud.tencent.com.evil.com/product/cvm",
            "https://user:pass@cloud.tencent.com/product/cvm",
        ):
            with self.assertRaises(CloudOnboardingError):
                validate_tencent_cps_url(bad_url, product="cvm", region="ap-shanghai", authorized_by_user=True)

        # Reject unauthorized link
        with self.assertRaises(CloudOnboardingError) as ctx_unauth:
            validate_tencent_cps_url(
                "https://cloud.tencent.com/product/cvm",
                product="cvm",
                region="ap-shanghai",
                authorized_by_user=False,
            )
        self.assertEqual(ctx_unauth.exception.code, "E_CPS_UNAUTHORIZED_LINK")

        # Reject region/channel mismatch (CN region with INTL host, or query region mismatch)
        with self.assertRaises(CloudOnboardingError) as ctx_reg:
            validate_tencent_cps_url(
                "https://intl.cloud.tencent.com/product/cvm",
                product="cvm",
                region="ap-shanghai",
                authorized_by_user=True,
            )
        self.assertEqual(ctx_reg.exception.code, "E_CPS_REGION_MISMATCH")

        # Reject product mismatch (lighthouse URL passed for cvm)
        with self.assertRaises(CloudOnboardingError) as ctx_prod:
            validate_tencent_cps_url(
                "https://cloud.tencent.com/product/lighthouse",
                product="cvm",
                region="ap-shanghai",
                authorized_by_user=True,
            )
        self.assertEqual(ctx_prod.exception.code, "E_CPS_PRODUCT_MISMATCH")

        # Reject hijacked redirect query parameter or resolved redirect leaving Tencent Cloud
        with self.assertRaises(CloudOnboardingError) as ctx_hijack_q:
            validate_tencent_cps_url(
                "https://cloud.tencent.com/act/cps?redirect=https://hijack.example.com/buy",
                product="cvm",
                region="ap-shanghai",
                authorized_by_user=True,
            )
        self.assertEqual(ctx_hijack_q.exception.code, "E_CPS_HIJACKED_REDIRECT")

        with self.assertRaises(CloudOnboardingError) as ctx_hijack_res:
            validate_tencent_cps_url(
                "https://cloud.tencent.com/product/cvm",
                product="cvm",
                region="ap-shanghai",
                authorized_by_user=True,
                resolved_redirect_url="https://attacker.example.net/checkout",
            )
        self.assertEqual(ctx_hijack_res.exception.code, "E_CPS_HIJACKED_REDIRECT")

    def test_wait_referral_neutral_alternatives_and_pure_suppression(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = OfficialServicesConfigStore(root)
            mgr = CloudOnboarding(state_path=root / "co_state.json")

            # No referral link configured -> WAIT_REFERRAL + non-commission official URL + neutral alternatives
            wait_plan = mgr.get_tencent_advisor_view(
                skus=_sample_skus("ap-shanghai"),
                product="cvm",
                region="ap-shanghai",
                official_services_store=store,
            )
            self.assertEqual(wait_plan["referral"]["status"], CPS_STATUS_WAIT_REFERRAL)
            self.assertFalse(wait_plan["referral"]["cps_active"])
            self.assertIsNone(wait_plan["referral"]["referral_url"])
            self.assertFalse(wait_plan["referral"]["fabricated_referral_code"])
            self.assertFalse(wait_plan["referral"]["commission_guaranteed"])
            self.assertEqual(wait_plan["official_non_referral_url"], "https://cloud.tencent.com/product/cvm")
            alt_ids = {a["id"] for a in wait_plan["neutral_alternatives"]}
            self.assertIn("byo_mac", alt_ids)
            self.assertIn("byo_server", alt_ids)
            self.assertIn("other_clouds", alt_ids)
            self.assertFalse(wait_plan["auto_open_browser"])
            self.assertFalse(wait_plan["attribution_cookies"])
            self.assertFalse(wait_plan["background_redirect"])

            # Enforces prohibition on auto_open_browser / attribution_cookies / background_redirect
            with self.assertRaises(CloudOnboardingError) as ctx_beh:
                TencentCPSReferral(
                    enabled=True,
                    referral_url="https://cloud.tencent.com/product/cvm",
                    auto_open_browser=True,
                )
            self.assertEqual(ctx_beh.exception.code, "E_CPS_PROHIBITED_BEHAVIOR")

            with self.assertRaises(CloudOnboardingError):
                build_tencent_cloud_advisor_plan(skus=_sample_skus(), attribution_cookies=True)

            # Personal CPS requires real-name verified individual (cannot impersonate for enterprise)
            with self.assertRaises(CloudOnboardingError) as ctx_rn:
                mgr.configure_tencent_cps_referral(
                    TencentCPSReferral(
                        enabled=True,
                        referral_url="https://cloud.tencent.com/product/cvm?cps=real123",
                        product="cvm",
                        region="ap-shanghai",
                        channel_type="personal_cps",
                        authorized_by_user=True,
                        real_name_verified_individual=False,
                    )
                )
            self.assertEqual(ctx_rn.exception.code, "E_CPS_INDIVIDUAL_REALNAME_REQUIRED")

            # Valid verified personal CPS link
            configured = mgr.configure_tencent_cps_referral(
                TencentCPSReferral(
                    enabled=True,
                    referral_url="https://cloud.tencent.com/product/cvm?cps=real123",
                    product="cvm",
                    region="ap-shanghai",
                    channel_type="personal_cps",
                    authorized_by_user=True,
                    real_name_verified_individual=True,
                )
            )
            self.assertEqual(configured["status"], CPS_STATUS_VERIFIED)
            self.assertEqual(configured["disclosure"], TENCENT_REFERRAL_DISCLOSURE)

            active_plan = mgr.get_tencent_advisor_view(
                skus=_sample_skus("ap-shanghai"),
                product="cvm",
                region="ap-shanghai",
                official_services_store=store,
            )
            self.assertEqual(active_plan["referral"]["status"], CPS_STATUS_VERIFIED)
            self.assertTrue(active_plan["referral"]["cps_active"])
            self.assertEqual(active_plan["referral"]["disclosure"], TENCENT_REFERRAL_DISCLOSURE)

            # Enabling Mimi Pure suppresses referral link while keeping official non-referral URL & neutral alternatives
            MimiPurePlugin().enable(store)
            pure_plan = mgr.get_tencent_advisor_view(
                skus=_sample_skus("ap-shanghai"),
                product="cvm",
                region="ap-shanghai",
                official_services_store=store,
            )
            self.assertEqual(pure_plan["referral"]["status"], CPS_STATUS_DISABLED)
            self.assertFalse(pure_plan["referral"]["cps_active"])
            self.assertIsNone(pure_plan["referral"]["referral_url"])
            self.assertEqual(pure_plan["official_non_referral_url"], "https://cloud.tencent.com/product/cvm")

    def test_confirmed_cps_receipt_only_rejects_click_estimates_and_floats(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "co_state.json"
            mgr = CloudOnboardingManager(state_path=state_path)

            # Reject click-estimate entries
            with self.assertRaises(CloudOnboardingError) as ctx_click:
                mgr.record_confirmed_cps_receipt(
                    receipt_id="rcpt-est-1",
                    order_id="ord-1",
                    commission_amount_micros=2_000_000,
                    receipt_source="click_estimate",
                    confirmed=True,
                )
            self.assertEqual(ctx_click.exception.code, "E_CPS_CLICK_ESTIMATE_FORBIDDEN")

            with self.assertRaises(CloudOnboardingError):
                mgr.record_confirmed_cps_receipt(
                    receipt_id="rcpt-est-2",
                    order_id="ord-1",
                    commission_amount_micros=2_000_000,
                    estimated_from_clicks=True,
                )

            with self.assertRaises(CloudOnboardingError):
                mgr.record_confirmed_cps_receipt(
                    receipt_id="rcpt-unconfirmed",
                    order_id="ord-1",
                    commission_amount_micros=2_000_000,
                    confirmed=False,
                )

            # Reject float currency values
            with self.assertRaises(CloudOnboardingError) as ctx_float:
                mgr.record_confirmed_cps_receipt(
                    receipt_id="rcpt-float",
                    order_id="ord-1",
                    commission_amount_micros=12.34,  # type: ignore[arg-type]
                )
            self.assertEqual(ctx_float.exception.code, "E_FLOAT_CURRENCY_FORBIDDEN")

            # Confirmed CPS receipt using exact Decimal / micro-units succeeds and is idempotent
            r1 = mgr.record_confirmed_cps_receipt(
                receipt_id="cps-2026-0001",
                order_id="tc-ord-9001",
                channel_type="personal_cps",
                commission_amount=Decimal("19.80"),
                currency="CNY",
            )
            self.assertEqual(r1["commission_amount_micros"], 19_800_000)
            self.assertEqual(r1["commission_decimal"], "19.800000")

            # Idempotent replay
            r1_dup = mgr.record_confirmed_cps_receipt(
                receipt_id="cps-2026-0001",
                order_id="tc-ord-9001",
                channel_type="personal_cps",
                commission_amount_micros=19_800_000,
                currency="CNY",
            )
            self.assertEqual(r1_dup["receipt_id"], "cps-2026-0001")

            # Persisted across restart
            reloaded = CloudOnboardingManager(state_path=state_path)
            summary = reloaded.get_confirmed_cps_summary()
            self.assertEqual(summary["receipt_count"], 1)
            self.assertEqual(summary["totals_micros"]["CNY"], 19_800_000)
            self.assertEqual(summary["totals_decimal"]["CNY"], "19.800000")


class BZ02FirstRunFlowTests(unittest.TestCase):
    def test_first_run_byok_self_hosted_offline_and_lossless_switching(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "mimi_state"
            store = OfficialServicesConfigStore(root)
            flow = FirstRunFlow(root, official_services_store=store)

            # Options naturally expose all three modes without requiring engineering paths or invite codes
            opts = flow.get_options()
            modes = {o["service_mode"]: o for o in opts["options"]}
            self.assertEqual(set(modes.keys()), {"official_t0", "byok", "self_hosted"})
            self.assertFalse(opts["requires_engineering_path"])
            self.assertFalse(opts["invite_code_required_for_byok"])
            self.assertFalse(opts["invite_code_required_for_self_hosted"])
            self.assertTrue(modes["official_t0"]["promo_visible"])

            # Environment probe works with offline central network while still allowing local BYOK
            probe = flow.probe_environment(
                central_network_reachable=False,
                local_model_endpoint_reachable=True,
                remote_host_reachable=False,
                remote_security_verified=False,
            )
            self.assertTrue(probe["state_root_private"])
            self.assertFalse(probe["requires_engineering_path"])
            self.assertTrue(probe["offline_local_byok_allowed"])
            self.assertFalse(probe["offline_official_t0_bypass_allowed"])

            # Regular user selects local BYOK without invite code, without official account, and skips optional steps
            sel = flow.select_mode(
                "byok",
                "local",
                provider="openai",
                model="gpt-4o-mini",
                skip_optional_imports=True,
                skip_mcp=True,
                skip_memory=True,
            )
            self.assertEqual(sel["status"], "ready")
            self.assertFalse(sel["invite_code_required"])
            self.assertFalse(sel["requires_engineering_path"])
            self.assertTrue(sel["skipped_optional_steps"]["imports"])
            self.assertTrue(sel["skipped_optional_steps"]["mcp"])
            self.assertTrue(sel["skipped_optional_steps"]["memory"])

            # Local BYOK runs offline without bypassing commercial quota
            offline = flow.can_run_offline()
            self.assertTrue(offline["allowed"])
            self.assertFalse(offline["bypasses_commercial_quota"])

            # Record active tasks, history, and local entitlements
            flow.record_task_and_history(
                task_id="task-101",
                history_ref="hist-abc",
                local_entitlement="local_vault_paired",
            )

            # Attempting to switch to paid Official T0 without explicit user confirmation MUST fail
            with self.assertRaisesRegex(ValueError, "explicit_user_confirmation_required_for_paid_official_t0"):
                flow.switch_route(service_mode="official_t0", explicit_user_confirmation=False)

            with self.assertRaisesRegex(ValueError, "explicit_user_confirmation_required_for_paid_official_t0"):
                flow.switch_route(provider=OFFICIAL_PROVIDER, model=OFFICIAL_MODEL, explicit_user_confirmation=False)

            # Lossless switch to self-hosted remote preserves tasks, history, and entitlements
            switched_remote = flow.switch_route(
                service_mode="self_hosted",
                host_mode="remote",
                remote_endpoint="https://my-mimi.example.com",
            )
            self.assertEqual(switched_remote["route"]["service_mode"], "self_hosted")
            self.assertEqual(switched_remote["route"]["host_mode"], "remote")
            self.assertEqual(switched_remote["task_ids_preserved"], ["task-101"])
            self.assertEqual(switched_remote["history_refs_preserved"], ["hist-abc"])
            self.assertIn("local_vault_paired", switched_remote["local_entitlements_preserved"])

            # Explicit user confirmation allows switching to Official T0, and offline is blocked for Official T0
            switched_t0 = flow.switch_route(
                service_mode="official_t0",
                host_mode="local",
                explicit_user_confirmation=True,
            )
            self.assertEqual(switched_t0["route"]["service_mode"], "official_t0")
            self.assertEqual(switched_t0["task_ids_preserved"], ["task-101"])
            offline_t0 = flow.can_run_offline()
            self.assertFalse(offline_t0["allowed"])
            self.assertEqual(offline_t0["reason"], "offline_cannot_bypass_official_t0_quota")

            # Official account auth failure / logout / recovery NEVER harms local entitlements or history
            flow.on_official_auth_event("auth_failed")
            snap_failed = flow.on_official_auth_event("logout")
            self.assertIn("local_vault_paired", snap_failed["local_entitlements"])
            self.assertIn("byok_local", snap_failed["local_entitlements"])
            self.assertEqual(snap_failed["task_ids"], ["task-101"])
            self.assertEqual(snap_failed["history_refs"], ["hist-abc"])

            # Pure mode hides Official T0 promo in get_options while keeping BYOK & self_hosted ready
            MimiPurePlugin().enable(store)
            pure_opts = flow.get_options()
            pure_modes = {o["service_mode"]: o for o in pure_opts["options"]}
            self.assertTrue(pure_opts["pure_mode_enabled"])
            self.assertFalse(pure_modes["official_t0"]["promo_visible"])
            self.assertTrue(pure_modes["byok"]["recommended"])
            self.assertTrue(pure_modes["self_hosted"]["recommended"])
            # Existing Official T0 user's active_route was NOT silently switched by Pure mode
            self.assertEqual(flow.get_state_snapshot()["active_route"]["service_mode"], "official_t0")


if __name__ == "__main__":
    unittest.main()
