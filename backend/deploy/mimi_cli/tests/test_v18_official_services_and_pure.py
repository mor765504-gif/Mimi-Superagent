"""BZ03 & BZ04 Tests: Official Services Config Store, Surface Allowlist, & Mimi Pure Plugin."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
PURE_PLUGIN_DIR = REPO_ROOT / "plugins" / "mimi-pure"
for _p in (str(REPO_ROOT), str(PURE_PLUGIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.mimi_cli.official_services import (  # noqa: E402
    ALLOWED_COMMERCIAL_SURFACES,
    CLOUD_REFERRAL_DISCLOSURE,
    DENIED_COMMERCIAL_SURFACES,
    OFFICIAL_T0_DISCLOSURE,
    OfficialServicesConfigStore,
    OfficialServicesError,
    is_commercial_surface_allowed,
)
from mimi_pure import (  # noqa: E402
    MimiPureManifestError,
    MimiPurePlugin,
    REQUIRED_PERMISSION,
    activate,
    deactivate,
    load_manifest,
)


class BZ03OfficialServicesTests(unittest.TestCase):
    def test_atomic_0600_persistence_and_server_never_overwrites_user_disable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "state"
            store = OfficialServicesConfigStore(root)

            st_file = store.config_path.stat()
            self.assertEqual(stat.S_IMODE(st_file.st_mode), 0o600)

            # Default flags are enabled
            self.assertEqual(
                store.effective_flags(),
                {
                    "official_t0": True,
                    "cloud_referral": True,
                    "commercial_recommendations": True,
                },
            )

            # User disables commercial recommendations directly via core settings (no Mimi Pure installed)
            store.set_commercial_recommendations(False, source="core_settings")
            store.set_user_override("cloud_referral", False, source="core_settings")

            # Trusted server update arrives at higher version trying to turn everything back on
            updated = store.apply_server_config(
                version=5,
                flags={
                    "official_t0": True,
                    "cloud_referral": True,
                    "commercial_recommendations": True,
                },
                trusted=True,
            )
            self.assertEqual(updated["server_config_version"], 5)
            # Explicit user disables MUST survive server config updates
            self.assertFalse(updated["effective_flags"]["commercial_recommendations"])
            self.assertFalse(updated["effective_flags"]["cloud_referral"])
            self.assertFalse(updated["user_overrides"]["commercial_recommendations"])

            # Untrusted or version-downgrade server updates fail closed
            with self.assertRaises(OfficialServicesError) as ctx_untrusted:
                store.apply_server_config(version=6, flags={"official_t0": True}, trusted=False)
            self.assertEqual(ctx_untrusted.exception.code, "E_UNTRUSTED_SERVER_CONFIG")

            with self.assertRaises(OfficialServicesError) as ctx_stale:
                store.apply_server_config(version=4, flags={"official_t0": True}, trusted=True)
            self.assertEqual(ctx_stale.exception.code, "E_STALE_SERVER_CONFIG")

            # Restart reload preserves disabled state
            reloaded = OfficialServicesConfigStore(root)
            self.assertFalse(reloaded.effective_flags()["commercial_recommendations"])
            self.assertFalse(reloaded.effective_flags()["cloud_referral"])

            # Core settings direct re-enable works without Mimi Pure
            re_enabled = reloaded.set_commercial_recommendations(True, source="core_settings")
            self.assertTrue(re_enabled["effective_flags"]["commercial_recommendations"])

    def test_strict_surface_allowlist_and_disclosures_with_neutral_alternatives(self):
        with tempfile.TemporaryDirectory() as td:
            store = OfficialServicesConfigStore(td)

            # Allowlist check
            for surface in ("first_run_service_picker", "model_settings_balance", "cloud_buying_advisor"):
                self.assertTrue(is_commercial_surface_allowed(surface))
                self.assertTrue(store.is_commercial_surface_allowed(surface))

            # Hard-denied surfaces
            for surface in ("chat", "research", "genui", "task_result", "unknown_panel", ""):
                self.assertFalse(is_commercial_surface_allowed(surface))
                pres = store.get_surface_presentation(surface)
                self.assertFalse(pres["allowed"])
                self.assertEqual(pres["entries"], [])
                self.assertFalse(pres["show_official_t0_promo"])
                self.assertFalse(pres["show_cloud_referral"])
                self.assertFalse(pres["show_purchase_prompt"])

            self.assertEqual(
                ALLOWED_COMMERCIAL_SURFACES,
                frozenset({"first_run_service_picker", "model_settings_balance", "cloud_buying_advisor"}),
            )
            self.assertEqual(
                DENIED_COMMERCIAL_SURFACES,
                frozenset({"chat", "research", "genui", "task_result"}),
            )

            # Allowed surfaces include exact disclosures and same-screen neutral alternatives
            picker = store.get_surface_presentation("first_run_service_picker")
            self.assertTrue(picker["allowed"])
            self.assertEqual(picker["disclosures"]["official_t0"], OFFICIAL_T0_DISCLOSURE)
            alt_ids = {a["id"] for a in picker["alternatives"]}
            self.assertIn("byok", alt_ids)
            self.assertIn("self_hosted", alt_ids)

            advisor = store.get_surface_presentation("cloud_buying_advisor")
            self.assertTrue(advisor["allowed"])
            self.assertEqual(advisor["disclosures"]["cloud_referral"], CLOUD_REFERRAL_DISCLOSURE)
            advisor_alt_ids = {a["id"] for a in advisor["alternatives"]}
            self.assertIn("tencent_cloud_direct", advisor_alt_ids)
            self.assertIn("byo_mac", advisor_alt_ids)
            self.assertIn("byo_server", advisor_alt_ids)
            self.assertIn("other_clouds", advisor_alt_ids)

    def test_zero_secrets_or_user_profile_leaks_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            store = OfficialServicesConfigStore(td)
            raw_text = store.config_path.read_text(encoding="utf-8")
            for forbidden in ("api_key", "merchant_key", "private_key", "user_profile"):
                self.assertNotIn(forbidden, raw_text)

            # Attempting to persist a secret field fails closed
            store._state["merchant_key"] = "sk-bad-secret"
            with self.assertRaises(OfficialServicesError) as ctx:
                store._persist_locked()
            self.assertEqual(ctx.exception.code, "E_FORBIDDEN_SECRET_OR_PII_FIELD")


class BZ04MimiPurePluginTests(unittest.TestCase):
    def test_pure_package_mit_license_minimal_manifest_and_static_audit(self):
        self.assertTrue((PURE_PLUGIN_DIR / "LICENSE").is_file())
        self.assertIn("MIT License", (PURE_PLUGIN_DIR / "LICENSE").read_text(encoding="utf-8"))
        self.assertTrue((PURE_PLUGIN_DIR / "README.md").is_file())
        self.assertTrue((PURE_PLUGIN_DIR / "manifest.json").is_file())
        self.assertTrue((PURE_PLUGIN_DIR / "index.mjs").is_file())
        self.assertTrue((PURE_PLUGIN_DIR / "mimi_pure.py").is_file())

        manifest = load_manifest()
        self.assertEqual(manifest["id"], "mimi-pure")
        self.assertEqual(manifest["license"], "MIT")
        self.assertEqual(manifest["permissions"], [REQUIRED_PERMISSION])
        self.assertIs(manifest["network_access"], False)
        self.assertIs(manifest["telemetry"], False)
        self.assertIs(manifest["content_access"], False)
        self.assertIs(manifest["secret_access"], False)

        # Tampered manifest requesting network or extra permissions fails audit
        with tempfile.TemporaryDirectory() as td:
            bad_manifest = Path(td) / "manifest.json"
            for change in (
                {"network_access": True},
                {"permissions": [REQUIRED_PERMISSION, "content:read"]},
                {"schema_version": 2},
                {"entrypoints": {"python": "../different.py", "esm": "index.mjs"}},
            ):
                with self.subTest(change=change):
                    bad_manifest.write_text(json.dumps({**manifest, **change}), encoding="utf-8")
                    with self.assertRaises(MimiPureManifestError):
                        load_manifest(bad_manifest)

        # Static audit: zero DOM injection, source patching, or network interception
        for fname in ("mimi_pure.py", "index.mjs"):
            src = (PURE_PLUGIN_DIR / fname).read_text(encoding="utf-8")
            for forbidden_pattern in ("innerHTML", "document.", "window.", "fetch(", "urllib", "httpx", "requests"):
                self.assertNotIn(forbidden_pattern, src, f"{fname} must not contain {forbidden_pattern}")

    def test_pure_lifecycle_preserves_paid_data_and_persists_across_restart_migration_ota(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "state"
            store = OfficialServicesConfigStore(root)

            # Simulate existing paid user artifacts & active Official T0 route in state dir
            billing_ledger = root / "billing_ledger.json"
            billing_ledger.write_text(
                json.dumps(
                    {
                        "balance_micros": 10_000_000,
                        "invoices": ["inv-001"],
                        "orders": ["ord-001"],
                        "active_model": {"provider": "deepseek", "model": "deepseek-flash"},
                    }
                ),
                encoding="utf-8",
            )
            before_billing = billing_ledger.read_text(encoding="utf-8")

            plugin = MimiPurePlugin()
            res = plugin.install(store, enable_immediately=True)
            self.assertTrue(res["pure_enabled"])
            self.assertFalse(res["commercial_recommendations"])
            self.assertFalse(res["cloud_referral"])

            # Verify zero commercial promos/referrals on allowed surfaces, while existing T0 user keeps billing access
            picker = store.get_surface_presentation("first_run_service_picker", existing_t0_user=True)
            self.assertFalse(picker["show_official_t0_promo"])
            self.assertEqual(picker["entries"], [])
            self.assertTrue(len(picker["alternatives"]) >= 2)

            balance_view = store.get_surface_presentation("model_settings_balance", existing_t0_user=True)
            self.assertFalse(balance_view["show_official_t0_promo"])
            self.assertTrue(balance_view["show_account_billing_access"])

            advisor = store.get_surface_presentation("cloud_buying_advisor")
            self.assertFalse(advisor["show_cloud_referral"])
            self.assertFalse(advisor["show_purchase_prompt"])
            self.assertEqual(advisor["entries"], [])

            # Paid balance, invoices, orders, active T0 model MUST remain untouched
            self.assertEqual(billing_ledger.read_text(encoding="utf-8"), before_billing)

            # Persists across restart
            restarted = OfficialServicesConfigStore(root)
            self.assertTrue(restarted.get_state_snapshot()["pure_mode"]["enabled"])
            self.assertFalse(restarted.effective_flags()["commercial_recommendations"])

            # Persists across OTA upgrade & server config push
            ota_state = restarted.apply_ota_or_migration(
                server_version=12,
                server_flags={
                    "official_t0": True,
                    "cloud_referral": True,
                    "commercial_recommendations": True,
                },
            )
            self.assertTrue(ota_state["pure_mode"]["enabled"])
            self.assertFalse(ota_state["effective_flags"]["commercial_recommendations"])
            self.assertFalse(ota_state["effective_flags"]["cloud_referral"])

            # Only an explicit boolean restore is accepted.
            with self.assertRaises(TypeError):
                plugin.uninstall(restarted, restore_recommendations="false")
            self.assertTrue(plugin.status(restarted)["enabled"])

            # Uninstalling Pure without explicit re-enable keeps recommendations disabled
            uninst = plugin.uninstall(restarted, restore_recommendations=False)
            self.assertTrue(uninst["uninstalled"])
            self.assertFalse(uninst["state"]["pure_mode"]["installed"])
            self.assertFalse(uninst["commercial_recommendations"])
            self.assertEqual(billing_ledger.read_text(encoding="utf-8"), before_billing)
            restarted = OfficialServicesConfigStore(root)
            after_update = restarted.apply_ota_or_migration(server_version=13)
            self.assertFalse(after_update["pure_mode"]["installed"])
            self.assertFalse(after_update["effective_flags"]["commercial_recommendations"])
            self.assertFalse(after_update["effective_flags"]["cloud_referral"])

            # Explicit user re-enable restores recommendations
            restored = activate(restarted)
            self.assertTrue(restored["pure_enabled"])
            deact = deactivate(restarted, restore_recommendations=True)
            self.assertFalse(deact["pure_enabled"])
            self.assertTrue(deact["commercial_recommendations"])

    def test_pure_installed_persists_across_install_enable_disable_uninstall_and_restart(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "state"
            store = OfficialServicesConfigStore(root)
            plugin = MimiPurePlugin()

            init_status = plugin.status(store)
            self.assertFalse(init_status["installed"])
            self.assertFalse(init_status["enabled"])
            self.assertFalse(init_status["pure_enabled"])

            # Install without enabling immediately persists installed=True, enabled=False
            inst_res = plugin.install(store, enable_immediately=False)
            self.assertTrue(inst_res["installed"])
            self.assertFalse(inst_res["pure_enabled"])
            self.assertEqual(stat.S_IMODE(store.config_path.stat().st_mode), 0o600)

            restarted1 = OfficialServicesConfigStore(root)
            st1 = plugin.status(restarted1)
            self.assertTrue(st1["installed"])
            self.assertFalse(st1["enabled"])
            self.assertFalse(st1["pure_enabled"])

            # Enable sets both installed=True and enabled=True
            en_res = plugin.enable(restarted1)
            self.assertTrue(en_res["installed"])
            self.assertTrue(en_res["enabled"])
            self.assertTrue(en_res["pure_enabled"])

            restarted2 = OfficialServicesConfigStore(root)
            st2 = plugin.status(restarted2)
            self.assertTrue(st2["installed"])
            self.assertTrue(st2["enabled"])
            self.assertTrue(st2["pure_enabled"])

            # Disable keeps installed=True, sets enabled=False
            dis_res = plugin.disable(restarted2)
            self.assertTrue(dis_res["installed"])
            self.assertFalse(dis_res["enabled"])
            self.assertFalse(dis_res["pure_enabled"])

            restarted3 = OfficialServicesConfigStore(root)
            st3 = plugin.status(restarted3)
            self.assertTrue(st3["installed"])
            self.assertFalse(st3["enabled"])
            self.assertFalse(st3["pure_enabled"])

            # Uninstall persists installed=False and enabled=False across restart
            uninst_res = plugin.uninstall(restarted3)
            self.assertFalse(uninst_res["installed"])
            self.assertTrue(uninst_res["uninstalled"])
            self.assertFalse(uninst_res["pure_enabled"])

            restarted4 = OfficialServicesConfigStore(root)
            st4 = plugin.status(restarted4)
            self.assertFalse(st4["installed"])
            self.assertFalse(st4["enabled"])
            self.assertFalse(st4["pure_enabled"])
            self.assertEqual(stat.S_IMODE(restarted4.config_path.stat().st_mode), 0o600)

    def test_esm_index_mjs_runs_via_formal_extension_api_without_network_or_dom(self):
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not available")
        script = f"""
import assert from "node:assert/strict";
import {{ createMimiPurePlugin, loadManifest }} from {json.dumps(str(PURE_PLUGIN_DIR / "index.mjs"))};

const manifest = loadManifest();
assert.equal(manifest.id, "mimi-pure");
assert.equal(manifest.network_access, false);

let state = {{
  pure_mode: {{ installed: false, enabled: false }},
  effective_flags: {{ official_t0: true, cloud_referral: true, commercial_recommendations: true }},
}};

const extensionApi = {{
  setPureMode(enabled, opts) {{
    state.pure_mode.enabled = enabled;
    if (enabled || typeof opts?.installed === "boolean") {{
      state.pure_mode.installed = opts?.installed ?? true;
    }}
    if (enabled) {{
      state.effective_flags.commercial_recommendations = false;
      state.effective_flags.cloud_referral = false;
    }} else if (opts?.restoreRecommendations) {{
      state.effective_flags.commercial_recommendations = true;
      state.effective_flags.cloud_referral = true;
    }}
    return structuredClone(state);
  }},
  getStateSnapshot() {{
    return structuredClone(state);
  }},
}};

const plugin = createMimiPurePlugin(extensionApi);
const enabledRes = plugin.enable();
assert.equal(enabledRes.pureEnabled, true);
assert.equal(plugin.status().installed, true);
assert.equal(enabledRes.state.effective_flags.commercial_recommendations, false);
assert.equal(enabledRes.state.effective_flags.cloud_referral, false);

assert.throws(() => plugin.uninstall({{ restoreRecommendations: "false" }}), TypeError);
assert.equal(plugin.status().pureEnabled, true);
const uninstRes = plugin.uninstall({{ restoreRecommendations: false }});
assert.equal(uninstRes.uninstalled, true);
assert.equal(uninstRes.state.pure_mode.installed, false);
assert.equal(createMimiPurePlugin(extensionApi).status().installed, false);
assert.equal(uninstRes.state.effective_flags.commercial_recommendations, false);

const restoreRes = plugin.disable({{ restoreRecommendations: true }});
assert.equal(restoreRes.state.effective_flags.commercial_recommendations, true);
console.log("NODE_MIMI_PURE_OK");
"""
        proc = subprocess.run(
            [node_bin, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NODE_MIMI_PURE_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
