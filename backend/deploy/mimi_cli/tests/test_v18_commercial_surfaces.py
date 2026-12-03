from tempfile import TemporaryDirectory
import unittest

from deploy.mimi_cli.official_services import OfficialServicesConfigStore


class CommercialSurfaceTests(unittest.TestCase):
    def test_service_promos_and_cloud_referrals_stay_on_their_own_surfaces(self):
        with TemporaryDirectory() as root:
            store = OfficialServicesConfigStore(root)

            for surface in ("first_run_service_picker", " model_settings_balance "):
                with self.subTest(surface=surface):
                    view = store.get_surface_presentation(surface)
                    self.assertTrue(view["allowed"])
                    self.assertTrue(view["show_official_t0_promo"])
                    self.assertTrue(view["show_purchase_prompt"])
                    self.assertFalse(view["show_cloud_referral"])
                    self.assertEqual([entry["id"] for entry in view["entries"]], ["official_t0"])

            advisor = store.get_surface_presentation("cloud_buying_advisor")
            self.assertTrue(advisor["allowed"])
            self.assertTrue(advisor["show_purchase_prompt"])
            self.assertTrue(advisor["show_cloud_referral"])
            self.assertFalse(advisor["show_official_t0_promo"])
            self.assertFalse(advisor["show_account_billing_access"])
            self.assertEqual([entry["id"] for entry in advisor["entries"]], ["tencent_cloud_referral"])

            store.set_user_override("cloud_referral", False)
            advisor = store.get_surface_presentation("cloud_buying_advisor")
            self.assertFalse(advisor["show_purchase_prompt"])
            self.assertEqual(advisor["entries"], [])
            self.assertIn("tencent_cloud_direct", {entry["id"] for entry in advisor["alternatives"]})

            for surface in ("chat", "research", "genui", "task_result", "shopping", "chat_cloud_buying_advisor"):
                with self.subTest(surface=surface):
                    view = store.get_surface_presentation(surface, existing_t0_user=True)
                    self.assertFalse(view["allowed"])
                    self.assertFalse(view["show_official_t0_promo"])
                    self.assertFalse(view["show_cloud_referral"])
                    self.assertFalse(view["show_purchase_prompt"])
                    self.assertFalse(view["show_account_billing_access"])
                    self.assertEqual(view["entries"], [])
                    self.assertEqual(view["disclosures"], {})

    def test_active_pure_suppresses_commercial_flags_and_preserves_billing(self):
        with TemporaryDirectory() as root:
            store = OfficialServicesConfigStore(root)
            store.set_pure_mode(True)
            store.set_user_override("commercial_recommendations", True)
            store.set_user_override("cloud_referral", True)
            store.apply_ota_or_migration(server_version=2, server_flags={"cloud_referral": True})
            store = OfficialServicesConfigStore(root)

            self.assertEqual(store.effective_flags(), {
                "official_t0": True,
                "commercial_recommendations": False,
                "cloud_referral": False,
            })
            for surface in ("first_run_service_picker", "model_settings_balance", "cloud_buying_advisor"):
                with self.subTest(surface=surface):
                    view = store.get_surface_presentation(surface, existing_t0_user=True)
                    self.assertTrue(view["pure_mode_enabled"])
                    self.assertEqual(view["entries"], [])
                    self.assertFalse(view["show_purchase_prompt"])
                    self.assertEqual(view["show_account_billing_access"], surface == "model_settings_balance")

            uninstalled = store.set_pure_installed(False)
            self.assertFalse(uninstalled["pure_mode"]["enabled"])
            self.assertFalse(uninstalled["effective_flags"]["commercial_recommendations"])
            self.assertFalse(uninstalled["effective_flags"]["cloud_referral"])
            restored = store.set_pure_mode(False, restore_recommendations=True)
            self.assertTrue(restored["effective_flags"]["commercial_recommendations"])
            self.assertTrue(restored["effective_flags"]["cloud_referral"])
