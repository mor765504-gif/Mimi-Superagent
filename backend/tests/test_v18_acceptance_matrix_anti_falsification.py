"""Fail-closed unit tests verifying the VNext18 acceptance matrix forbids blanket or ungrounded PASSes."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "tools/acceptance/run_vnext18_full_feature_acceptance.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("run_vnext18_full_feature_acceptance", MODULE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestV18AcceptanceMatrixAntiFalsification(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_module()

    def _base_inputs(self, *, f07_status: str = "WAIT_AUTH", lima_running: bool = True, f20_wpe_ok: bool = False):
        sha = "0eaa069c838cc810fc6e41491444f04b2dbc7ad6"
        group_map = {
            "F06": {
                "status": "PASS",
                "screenshot_refs": [
                    {"rel_path": "screenshots/f06_cap_preset_cn.png", "sha256": "a" * 64},
                    {"rel_path": "screenshots/f06_cap_preset_global.png", "sha256": "b" * 64},
                ],
                "transcript_refs": [{"rel_path": "transcripts/f06.txt", "sha256": "c" * 64}],
            },
            "F07": {
                "status": f07_status,
                "external_blocker": "DEEPSEEK_API_KEY_NOT_SET" if f07_status != "PASS" else None,
                "screenshot_refs": [
                    {"rel_path": "screenshots/f07_genui_light.png", "sha256": "d" * 64},
                ],
            },
            "F08": {
                "status": "PASS",
                "screenshot_refs": [
                    {"rel_path": "screenshots/f08_approval_light.png", "sha256": "e" * 64},
                    {"rel_path": "screenshots/f08_live_modal.png", "sha256": "1" * 64},
                    {"rel_path": "screenshots/f08_live_denied.png", "sha256": "2" * 64},
                ],
            },
            "F09": {
                "status": "PASS",
                "screenshot_refs": [
                    {"rel_path": "screenshots/f09_beam_dark.png", "sha256": "f" * 64},
                    {"rel_path": "screenshots/f09_live_workshop.png", "sha256": "3" * 64},
                ],
            },
            "F11": {"status": "WAIT_PROVIDER", "external_blocker": "OIDC external IdP not configured"},
            "F12": {"status": "WAIT_COMMERCIAL", "external_blocker": "Live checkout returns 503"},
            "F17": {
                "status": "PASS",
                "transcript_refs": [{"rel_path": "transcripts/f17_cli.txt", "sha256": "4" * 64}],
            },
        }
        f06_audit = {"audit": {"brand_registry_count": 24, "brand_hit_count": 24, "generic_fallback_count": 1}}
        extra_routes = {
            "transcript": {"rel_path": "transcripts/extra_routes_live.txt", "sha256": "5" * 64},
            "summary": {
                "groups_handoffs": {"group_id": "g1"},
                "mimi_memory": {"remember_applied": True},
                "personal_migration": {"migration_id": "m1"},
                "attachments": {"material_ref": "att1"},
                "notifications": {"read_ok": True},
                "plugins": {"invoke_ok": True},
                "browser_runtime_and_routines": {"browser_context": "unconfigured", "routines_count": 0},
            },
        }
        host_probes = {
            "lima_guest_running": lima_running,
            "f20_wpe_ok": f20_wpe_ok,
            "xcode_app_exists": False,
        }
        return sha, group_map, f06_audit, extra_routes, host_probes

    def test_no_blanket_pass_and_zero_missing_visual_on_pass(self) -> None:
        sha, group_map, f06_audit, extra_routes, host_probes = self._base_inputs()
        matrix = self.mod._build_platform_state_case_matrix(
            candidate_sha=sha,
            group_map=group_map,
            f06_audit=f06_audit,
            extra_routes=extra_routes,
            host_probes=host_probes,
        )
        self.assertEqual(matrix["schema"], "vnext18-feature-platform-state-case-matrix/2")
        self.assertTrue(matrix["anti_falsification_enforced"])
        by_key = {(c["domain"], c["feature_id"], c["platform"], c["state"]): c for c in matrix["cases"]}

        # Untested features MUST NOT be PASS or VERIFIED_HOST_ROUTE.
        self.assertEqual(by_key[("web_feature", "plugin_apps", "web_chrome_cdp", "normal")]["status"], "NOT_EXECUTED")
        self.assertEqual(by_key[("web_feature", "preferences", "web_chrome_cdp", "normal")]["status"], "NOT_EXECUTED")
        # Parent WAIT_* features MUST NOT be PASS.
        self.assertEqual(by_key[("web_feature", "gu_renderer", "web_chrome_cdp", "normal")]["status"], "WAIT_AUTH")
        self.assertEqual(by_key[("web_feature", "account_auth", "web_chrome_cdp", "normal")]["status"], "WAIT_PROVIDER")
        self.assertEqual(by_key[("web_feature", "commercial", "web_chrome_cdp", "success")]["status"], "WAIT_COMMERCIAL")
        # Pure HTTP extra routes MUST be HOST_HTTP_API_ONLY, never LIVE_SHELL_CHROME_CDP PASS.
        mem_row = by_key[("server_feature", "mimi_memory", "web_chrome_cdp", "normal")]
        self.assertEqual(mem_row["status"], "VERIFIED_HTTP_API_ONLY")
        self.assertEqual(mem_row["execution_surface"], "HOST_HTTP_API_ONLY")
        self.assertEqual(by_key[("server_feature", "mimi_memory", "web_chrome_cdp", "loading")]["status"], "NOT_EXECUTED")
        # Unconfigured browser_runtime HTTP probe MUST NOT be PASS.
        br_row = by_key[("server_feature", "browser_runtime", "web_chrome_cdp", "normal")]
        self.assertEqual(br_row["status"], "UNCONFIGURED_API_ONLY")
        # Running Lima VM alone MUST NEVER award PASS on linux_wpe_lima.
        self.assertEqual(by_key[("web_feature", "browser_runtime", "linux_wpe_lima", "normal")]["status"], "UNVERIFIED_WPE_UI")
        self.assertEqual(by_key[("mimi_cli_subcommand", "plugins", "linux_wpe_lima", "normal")]["status"], "UNVERIFIED_WPE_UI")
        # CLI ops/ota ONLY PASS in state=normal, not loading/error/etc.
        self.assertEqual(by_key[("mimi_cli_subcommand", "ops", "web_chrome_cdp", "normal")]["status"], "PASS")
        self.assertEqual(by_key[("mimi_cli_subcommand", "ops", "web_chrome_cdp", "error")]["status"], "NOT_EXECUTED")
        # F08/F09 PASS rows MUST use live shots, never Component Lab fixture shots, and ZERO PASS rows lack artifacts/visuals.
        pass_rows = [c for c in matrix["cases"] if c["status"] == "PASS"]
        self.assertGreater(len(pass_rows), 0)
        for row in pass_rows:
            self.assertTrue(row["artifact_refs"], row)
            if not row.get("visual_not_applicable"):
                self.assertFalse(row["missing_visual_reference"], row)
                for ref in row["artifact_refs"]:
                    self.assertFalse(self.mod._is_component_lab_shot(ref), (row, ref))

    def test_invariant_rejects_empty_artifact_duplicate_sha_and_cross_sha(self) -> None:
        sha = "0eaa069c838cc810fc6e41491444f04b2dbc7ad6"
        # 1. Empty artifacts on PASS -> raises
        with self.assertRaisesRegex(AssertionError, "PASS_EMPTY_ARTIFACTS"):
            self.mod._assert_matrix_anti_falsification_invariants({
                "candidate_sha": sha,
                "cases": [{
                    "domain": "web_feature", "feature_id": "approval", "platform": "web_chrome_cdp",
                    "state": "normal", "status": "PASS", "execution_surface": "LIVE_CHROME_CDP_REAL_BACKEND",
                    "artifact_refs": [], "missing_visual_reference": True,
                }],
            })
        # 2. Duplicate visual SHA256 across two PASS cells -> raises
        dup_ref = [{"rel_path": "screenshots/shared.png", "sha256": "9" * 64, "candidate_sha": sha}]
        with self.assertRaisesRegex(AssertionError, "PASS_DUPLICATE_VISUAL_SHA256"):
            self.mod._assert_matrix_anti_falsification_invariants({
                "candidate_sha": sha,
                "cases": [
                    {"domain": "web_feature", "feature_id": "a", "platform": "web_chrome_cdp", "state": "normal",
                     "status": "PASS", "execution_surface": "LIVE_CHROME_CDP_REAL_BACKEND",
                     "artifact_refs": dup_ref, "missing_visual_reference": False},
                    {"domain": "web_feature", "feature_id": "b", "platform": "web_chrome_cdp", "state": "normal",
                     "status": "PASS", "execution_surface": "LIVE_CHROME_CDP_REAL_BACKEND",
                     "artifact_refs": dup_ref, "missing_visual_reference": False},
                ],
            })
        # 3. Cross-SHA artifact on PASS -> raises
        with self.assertRaisesRegex(AssertionError, "PASS_CROSS_SHA_ARTIFACT"):
            self.mod._assert_matrix_anti_falsification_invariants({
                "candidate_sha": sha,
                "cases": [{
                    "domain": "web_feature", "feature_id": "a", "platform": "macos_wkwebview", "state": "normal",
                    "status": "PASS", "execution_surface": "REAL_INSTALLED_MACOS_APP",
                    "artifact_refs": [{"rel_path": "r2.png", "sha256": "8" * 64, "candidate_sha": "72cc5398a"}],
                    "missing_visual_reference": False,
                }],
            })
        # 4. Component Lab fixture shot attached to LIVE_CHROME_CDP -> raises
        with self.assertRaisesRegex(AssertionError, "PASS_LAB_SHOT_IN_LIVE_CHROME"):
            self.mod._assert_matrix_anti_falsification_invariants({
                "candidate_sha": sha,
                "cases": [{
                    "domain": "web_feature", "feature_id": "workshop_deliver", "platform": "web_chrome_cdp",
                    "state": "normal", "status": "PASS", "execution_surface": "LIVE_CHROME_CDP_LOOPBACK_SANDBOX",
                    "artifact_refs": [{"rel_path": "screenshots/f09_beam_dark.png", "sha256": "7" * 64, "candidate_sha": sha}],
                    "missing_visual_reference": False,
                }],
            })

    def test_wpe_pass_requires_f20_ok_and_real_wpe_surface(self) -> None:
        sha, group_map, f06_audit, extra_routes, host_probes = self._base_inputs(lima_running=True, f20_wpe_ok=False)
        ext = [{
            "domain": "web_feature",
            "feature_id": "browser_runtime",
            "platform": "linux_wpe_lima",
            "state": "normal",
            "status": "PASS",
            "execution_surface": "LIVE_WPE_LIMA_UI",
            "artifact_refs": [{"rel_path": "wpe_live.png", "sha256": "6" * 64, "candidate_sha": sha}],
        }]
        matrix_blocked = self.mod._build_platform_state_case_matrix(
            candidate_sha=sha, group_map=group_map, f06_audit=f06_audit,
            extra_routes=extra_routes, host_probes=host_probes, executed_records=ext,
        )
        row_blocked = next(
            c for c in matrix_blocked["cases"]
            if (c["domain"], c["feature_id"], c["platform"], c["state"]) == ("web_feature", "browser_runtime", "linux_wpe_lima", "normal")
        )
        self.assertEqual(row_blocked["status"], "UNVERIFIED_WPE_UI")

        host_probes["f20_wpe_ok"] = True
        matrix_ok = self.mod._build_platform_state_case_matrix(
            candidate_sha=sha, group_map=group_map, f06_audit=f06_audit,
            extra_routes=extra_routes, host_probes=host_probes, executed_records=ext,
        )
        row_ok = next(
            c for c in matrix_ok["cases"]
            if (c["domain"], c["feature_id"], c["platform"], c["state"]) == ("web_feature", "browser_runtime", "linux_wpe_lima", "normal")
        )
        self.assertEqual(row_ok["status"], "PASS")
        self.assertEqual(row_ok["execution_surface"], "LIVE_WPE_LIMA_UI")
        self.assertFalse(row_ok["missing_visual_reference"])


if __name__ == "__main__":
    unittest.main()
