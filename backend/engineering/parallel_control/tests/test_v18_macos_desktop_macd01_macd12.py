"""Tests for VNext18 macOS Native Desktop Acceptance & Closure Verifier (MACD01-MACD12)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / "core", ROOT / "frontend", ROOT / "deploy" / "hermes" / "plugins"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import macos_desktop_closure_verifier as mdcv  # noqa: E402
from tools.acceptance import run_vnext18_macos_desktop_acceptance as mda  # noqa: E402


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _init_clean_git_repo(repo_dir: Path) -> str:
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "test@mimi.invalid"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "fixture"], check=True, capture_output=True)
    proc = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _passing_cmd_runner(cmd, *, cwd, env, kind):
    return {
        "command": " ".join(str(c) for c in cmd),
        "exit_code": 0,
        "executed_assertions": 4,
        "passed": 4,
        "failed": 0,
        "errors": 0,
        "skipped_count": 0,
        "output_tail": "4 passed",
        "full_output": "4 passed",
    }


def _build_synthetic_workspace(base: Path) -> dict[str, object]:
    """Create an isolated clean git repo + acceptance dir + valid native receipt."""
    repo_dir = base / "repo"
    (repo_dir / "design-system" / "desktop").mkdir(parents=True)
    (repo_dir / "design-system" / "components").mkdir(parents=True)
    (repo_dir / "docs" / "plans" / "2026-11-28-v18-ios-testflight-motion" / "assets").mkdir(parents=True)

    shutil.copy2(ROOT / mdcv.DESKTOP_CONTRACT_REL, repo_dir / mdcv.DESKTOP_CONTRACT_REL)
    shutil.copy2(ROOT / mdcv.MOBILE_CONTRACT_REL, repo_dir / mdcv.MOBILE_CONTRACT_REL)
    ref_webp = ROOT / mda.REFERENCE_LAYOUT_REL
    if ref_webp.is_file():
        shutil.copy2(ref_webp, repo_dir / mda.REFERENCE_LAYOUT_REL)

    sha = _init_clean_git_repo(repo_dir)

    rdir = base / "runtime" / "receipts"
    acc_dir = base / "runtime" / "acceptance" / "v18-macos-desktop"
    rdir.mkdir(parents=True)
    acc_dir.mkdir(parents=True)

    desktop_contract = json.loads((repo_dir / mdcv.DESKTOP_CONTRACT_REL).read_text(encoding="utf-8"))
    artifact_sha256: dict[str, str] = {}

    # Create real non-empty screenshot/recording/html artifacts on disk
    telemetry_path = acc_dir / "native_acceptance_telemetry.json"
    telemetry_path.write_text(json.dumps({"runtime_kind": "macos_native_app_bundle"}), encoding="utf-8")
    artifact_sha256["native_acceptance_telemetry.json"] = _sha256_file(telemetry_path)

    shot_rel = "shots/native_main.png"
    shot_path = acc_dir / shot_rel
    shot_path.parent.mkdir(parents=True, exist_ok=True)
    shot_path.write_bytes(b"\x89PNG\r\n\x1a\nNATIVE_SCREENSHOT_BYTES")
    artifact_sha256[shot_rel] = _sha256_file(shot_path)

    beam_rel = "recordings/dispatch_beam_6stage.mov"
    beam_path = acc_dir / beam_rel
    beam_path.parent.mkdir(parents=True, exist_ok=True)
    beam_path.write_bytes(b"\x00\x00\x00\x18ftypqt  NATIVE_MOV_BYTES")
    artifact_sha256[beam_rel] = _sha256_file(beam_path)

    confirmed_32_audit = {
        cid: {"status": "VERIFIED", "screenshot": shot_rel}
        for cid in mdcv.EXPECTED_CHOICE_IDS
    }
    unfrozen_keys = [k for k, v in desktop_contract["unfrozen"].items() if v is None]
    unfrozen_candidates = {
        k: {"contract_value": None, "candidate_value": "cand-1", "status": "UNFROZEN — 待用户视觉确认"}
        for k in unfrozen_keys
    }

    unfrozen_html = mda.generate_unfrozen_review_html(
        acc_dir,
        desktop_contract,
        {"unfrozen_candidates": {k: {"candidate_value": "cand-1", "screenshot": shot_rel} for k in unfrozen_keys}},
        artifact_sha256,
    )
    artifact_sha256["unfrozen_candidates_review.html"] = _sha256_file(unfrozen_html)

    macd_evidence = {
        gid: {
            "ok": True,
            "screenshots": [shot_rel],
            "recordings": [beam_rel] if gid == "MACD08" else [],
            **({"real_6stage_dispatch": True, "component_lab_substituted": False} if gid == "MACD08" else {}),
        }
        for gid in mdcv.DESKTOP_GATE_IDS
    }

    receipt = {
        "schema": "v18-macos-native-desktop-acceptance/1",
        "candidate_sha": sha,
        "repo_head": sha,
        "output_dir": str(acc_dir),
        "runtime_kind": "macos_native_app_bundle",
        "mobile_contract_blob_sha1": mdcv.EXPECTED_MOBILE_CONTRACT_BLOB_SHA1,
        "mobile_contract_unchanged": True,
        "confirmed_choice_count": 32,
        "host": {"os_name": "macOS", "os_version": "27.2", "build_version": "26B123", "sdk_version": "27.2", "arch": "arm64"},
        "app_bundle": {
            "app_bundle_path": str(base / "Mimi.app"),
            "codesign_verified": True,
            "binary_sha256": "a" * 64,
        },
        "launch_result": {"exit_code": 0, "duration_ms": 1200},
        "telemetry_present": True,
        "native_apis": {
            "NSWindow": True,
            "NSSplitViewController": True,
            "NSGlassEffectView": True,
            "NSGlassEffectContainerView": True,
            "NSPanel": True,
            "NSMenu": True,
            "NSScrollEdgeEffect": True,
        },
        "geometry_measurements": {
            "ok": True,
            "scenarios": {
                "wide_1440_empty_home": {
                    "content_width_pt": 1440.0,
                    "sidebar_width_pt": 232.0,
                    "frontstage_width_pt": 1208.0,
                    "backstage_width_pt": 0.0,
                    "sidebar_fraction": 0.1611,
                    "frontstage_fraction": 0.8389,
                    "backstage_fraction": 0.0,
                    "backstage_visible": False,
                    "persistent_floating_main_panels": 1,
                },
                "wide_1440_active_tasks": {
                    "content_width_pt": 1440.0,
                    "sidebar_width_pt": 232.0,
                    "frontstage_width_pt": 918.0,
                    "backstage_width_pt": 290.0,
                    "sidebar_fraction": 0.1611,
                    "frontstage_fraction": 0.6375,
                    "backstage_fraction": 0.2014,
                    "backstage_visible": True,
                    "persistent_floating_main_panels": 1,
                },
                "narrow_1024_768": {
                    "content_width_pt": 1024.0,
                    "sidebar_width_pt": 200.0,
                    "frontstage_width_pt": 824.0,
                    "backstage_width_pt": 0.0,
                    "sidebar_fraction": 0.1953,
                    "frontstage_fraction": 0.8047,
                    "backstage_fraction": 0.0,
                    "backstage_visible": False,
                    "persistent_floating_main_panels": 1,
                },
                "compact_760_700": {
                    "content_width_pt": 760.0,
                    "sidebar_width_pt": 0.0,
                    "frontstage_width_pt": 760.0,
                    "backstage_width_pt": 0.0,
                    "sidebar_fraction": 0.0,
                    "frontstage_fraction": 1.0,
                    "backstage_fraction": 0.0,
                    "backstage_visible": False,
                    "persistent_floating_main_panels": 1,
                },
            },
            "violations": [],
        },
        "live_backend": {"genui": {"live_genui_status": "PASS", "model_id": "deepseek-flash"}},
        "unfrozen_candidates": unfrozen_candidates,
        "confirmed_32_audit": confirmed_32_audit,
        "macd_evidence": macd_evidence,
        "artifact_sha256": artifact_sha256,
    }
    index_html = mda.generate_index_html(acc_dir, receipt, desktop_contract)
    artifact_sha256["index.html"] = _sha256_file(index_html)
    receipt["review_artifacts"] = {
        "index_html": str(index_html),
        "index_html_sha256": artifact_sha256["index.html"],
        "unfrozen_candidates_review_html": str(unfrozen_html),
        "unfrozen_candidates_review_html_sha256": artifact_sha256["unfrozen_candidates_review.html"],
    }

    acc_receipt_path = rdir / "v18_macos_native_desktop_acceptance.json"
    acc_receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8")

    drill_path = rdir / "v18_clean_mac_install_drill.json"
    drill_path.write_text(json.dumps({"status": "PASS", "candidate_sha": sha}), encoding="utf-8")

    return {
        "repo_dir": repo_dir,
        "sha": sha,
        "rdir": rdir,
        "acc_dir": acc_dir,
        "acc_receipt_path": acc_receipt_path,
        "drill_path": drill_path,
        "shot_path": shot_path,
        "receipt": receipt,
    }


class MacOSDesktopClosureMACDTests(unittest.TestCase):
    def test_real_repo_contracts_and_blob_integrity(self):
        audit = mdcv.audit_desktop_and_mobile_contracts(ROOT)
        self.assertTrue(audit["ok"], audit)
        self.assertEqual(audit["confirmed_choice_count"], 32)
        self.assertEqual(audit["mobile_contract_blob_actual"], mdcv.EXPECTED_MOBILE_CONTRACT_BLOB_SHA1)
        self.assertTrue(audit["has_unfrozen_nulls"])
        self.assertEqual(len(audit["unfrozen_null_keys"]), 25)

    def test_positive_complete_native_receipt_passes_macd01_10_12_and_holds_macd11(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-pos-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            with mock.patch.object(
                mdcv,
                "check_paired_superagent_parity",
                return_value={"checked": True, "ok": True, "status": "PASS", "reason": "ok"},
            ):
                report = mdcv.verify_all_desktop_gates(
                    repo_root=ws["repo_dir"],
                    receipt_dir=ws["rdir"],
                    acceptance_receipt_path=ws["acc_receipt_path"],
                    acceptance_output_dir=ws["acc_dir"],
                    clean_install_drill_path=ws["drill_path"],
                    candidate_sha=ws["sha"],
                    command_runner=_passing_cmd_runner,
                )

            statuses = {gid: report["per_gate"][gid]["status"] for gid in mdcv.DESKTOP_GATE_IDS}
            for gid in ("MACD01", "MACD02", "MACD03", "MACD04", "MACD05", "MACD06", "MACD07", "MACD08", "MACD09", "MACD10", "MACD12"):
                self.assertEqual(statuses[gid], "PASS", f"{gid} unexpected status: {report['per_gate'][gid]}")
            self.assertEqual(statuses["MACD11"], "WAIT_USER_VISUAL_CONFIRM")
            self.assertFalse(report["promotion_ok"])

            contracts = mdcv.audit_desktop_and_mobile_contracts(ws["repo_dir"])
            for gid in mdcv.DESKTOP_GATE_IDS:
                gate_json = json.loads((ws["rdir"] / "gates" / f"{gid}.json").read_text(encoding="utf-8"))
                val = mdcv.validate_desktop_gate_receipt(
                    gate_json,
                    candidate_sha=ws["sha"],
                    contracts_audit=contracts,
                    receipt_dir=ws["rdir"],
                )
                self.assertTrue(val["ok"], f"{gid} 18-field validation failed: {val}")

    def test_negative_stale_candidate_sha_rejected_unverified(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-stale-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            receipt = json.loads(ws["acc_receipt_path"].read_text(encoding="utf-8"))
            receipt["candidate_sha"] = "0" * 40
            receipt["repo_head"] = "0" * 40
            ws["acc_receipt_path"].write_text(json.dumps(receipt), encoding="utf-8")
            ws["drill_path"].write_text(json.dumps({"status": "PASS", "candidate_sha": "0" * 40}), encoding="utf-8")

            report = mdcv.verify_all_desktop_gates(
                repo_root=ws["repo_dir"],
                receipt_dir=ws["rdir"],
                acceptance_receipt_path=ws["acc_receipt_path"],
                acceptance_output_dir=ws["acc_dir"],
                clean_install_drill_path=ws["drill_path"],
                candidate_sha=ws["sha"],
                command_runner=_passing_cmd_runner,
            )
            for gid in ("MACD01", "MACD02", "MACD03", "MACD04", "MACD05", "MACD06", "MACD07", "MACD08", "MACD09", "MACD10", "MACD11", "MACD12"):
                self.assertEqual(report["per_gate"][gid]["status"], "UNVERIFIED", f"{gid} must reject stale SHA")

    def test_negative_chrome_only_receipt_rejected_on_macd01_and_macd07(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-chrome-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            receipt = json.loads(ws["acc_receipt_path"].read_text(encoding="utf-8"))
            receipt["runtime_kind"] = "chrome_cdp_web_only"
            receipt["native_apis"]["NSGlassEffectView"] = False
            ws["acc_receipt_path"].write_text(json.dumps(receipt), encoding="utf-8")

            report = mdcv.verify_all_desktop_gates(
                repo_root=ws["repo_dir"],
                receipt_dir=ws["rdir"],
                acceptance_receipt_path=ws["acc_receipt_path"],
                acceptance_output_dir=ws["acc_dir"],
                clean_install_drill_path=ws["drill_path"],
                candidate_sha=ws["sha"],
                command_runner=_passing_cmd_runner,
            )
            self.assertEqual(report["per_gate"]["MACD01"]["status"], "FAIL")
            self.assertEqual(report["per_gate"]["MACD07"]["status"], "FAIL")

    def test_negative_35_percent_right_pane_geometry_fails_macd02(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-geom-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            receipt = json.loads(ws["acc_receipt_path"].read_text(encoding="utf-8"))
            receipt["geometry_measurements"]["scenarios"]["wide_1440_active_tasks"].update({
                "backstage_width_pt": 504.0,
                "backstage_fraction": 0.35,
                "frontstage_width_pt": 704.0,
                "frontstage_fraction": 0.4889,
            })
            ws["acc_receipt_path"].write_text(json.dumps(receipt), encoding="utf-8")

            report = mdcv.verify_all_desktop_gates(
                repo_root=ws["repo_dir"],
                receipt_dir=ws["rdir"],
                acceptance_receipt_path=ws["acc_receipt_path"],
                acceptance_output_dir=ws["acc_dir"],
                clean_install_drill_path=ws["drill_path"],
                candidate_sha=ws["sha"],
                command_runner=_passing_cmd_runner,
            )
            self.assertEqual(report["per_gate"]["MACD02"]["status"], "FAIL")
            reasons = " ".join(report["per_gate"]["MACD02"]["reasons"])
            self.assertIn("MACD02_RIGHT_PANE_EXCEEDS_25PCT", reasons)

    def test_negative_tampering_mobile_contract_blob_fails_macd06(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-mobile-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            mobile_path = ws["repo_dir"] / mdcv.MOBILE_CONTRACT_REL
            mobile_path.write_text(mobile_path.read_text(encoding="utf-8") + " ", encoding="utf-8")

            report = mdcv.verify_all_desktop_gates(
                repo_root=ws["repo_dir"],
                receipt_dir=ws["rdir"],
                acceptance_receipt_path=ws["acc_receipt_path"],
                acceptance_output_dir=ws["acc_dir"],
                clean_install_drill_path=ws["drill_path"],
                candidate_sha=ws["sha"],
                command_runner=_passing_cmd_runner,
            )
            self.assertEqual(report["per_gate"]["MACD06"]["status"], "FAIL")
            self.assertFalse(report["contracts_audit"]["mobile_contract_blob_ok"])

    def test_negative_corrupt_screenshot_sha256_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-corrupt-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            ws["shot_path"].write_bytes(b"TAMPERED_CORRUPTED_PNG_BYTES")

            report = mdcv.verify_all_desktop_gates(
                repo_root=ws["repo_dir"],
                receipt_dir=ws["rdir"],
                acceptance_receipt_path=ws["acc_receipt_path"],
                acceptance_output_dir=ws["acc_dir"],
                clean_install_drill_path=ws["drill_path"],
                candidate_sha=ws["sha"],
                command_runner=_passing_cmd_runner,
            )
            for gid in ("MACD01", "MACD02", "MACD03", "MACD04", "MACD05", "MACD07", "MACD08", "MACD11"):
                self.assertEqual(report["per_gate"][gid]["status"], "FAIL", f"{gid} must fail closed on corrupt SHA-256")

    def test_negative_claiming_macd11_pass_with_unfrozen_nulls_rejected(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-fp11-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            contracts = mdcv.audit_desktop_and_mobile_contracts(ws["repo_dir"])
            log_path = ws["rdir"] / "logs" / "MACD11.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("forged log\n", encoding="utf-8")

            forged = {
                "requirement_ref": "MACOS_DESKTOP_CLOSURE:MACD11",
                "requirement_revision": mdcv.REQUIREMENT_REVISION,
                "gate_id": "MACD11",
                "case_id": "V18-MACD11-DESKTOP",
                "candidate_sha": ws["sha"],
                "artifact_identity": f"assisthub-vnext18-macos:MACD11:{ws['sha'][:12]}",
                "environment": "host:darwin",
                "attempt_id": "forged-1",
                "expected": {"visual_confirm": True},
                "actual": {"claimed": "PASS"},
                "oracle_identity": mdcv.ORACLE_IDENTITY,
                "oracle_version": mdcv.ORACLE_VERSION,
                "evidence_level": "DEVICE_PASS",
                "evidence_refs": [mdcv.DESKTOP_CONTRACT_REL],
                "execution_observation": {
                    "executed": True,
                    "provenance_checked": True,
                    "product_entry_connected": True,
                    "entry_point_kind": "macos_native_app_bundle",
                    "verifier_isolated": True,
                    "execution_log_path": str(log_path),
                    "execution_log_sha256": _sha256_file(log_path),
                    "implementer": mdcv.IMPLEMENTER_IDENTITY,
                    "verifier": mdcv.ORACLE_IDENTITY,
                    "oracle_owner": mdcv.ORACLE_IDENTITY,
                },
                "status": "PASS",
                "reproducibility": {"deterministic": True},
                "downstream_impact": {"blocks_promotion": False},
            }
            res = mdcv.validate_desktop_gate_receipt(
                forged,
                candidate_sha=ws["sha"],
                contracts_audit=contracts,
                receipt_dir=ws["rdir"],
            )
            self.assertFalse(res["ok"])
            self.assertIn("FP_MACD11_PREMATURE_PASS_WITH_UNFROZEN_NULLS", res["violations"])

    def test_macd10_wait_auth_and_macd12_unverified_without_current_clean_drill(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-honest-") as tmp:
            ws = _build_synthetic_workspace(Path(tmp))
            receipt = json.loads(ws["acc_receipt_path"].read_text(encoding="utf-8"))
            receipt["live_backend"]["genui"] = {"live_genui_status": "WAIT_AUTH", "blocker": "DEEPSEEK_API_KEY_NOT_SET"}
            ws["acc_receipt_path"].write_text(json.dumps(receipt), encoding="utf-8")
            ws["drill_path"].write_text(json.dumps({"status": "PASS"}), encoding="utf-8")

            report = mdcv.verify_all_desktop_gates(
                repo_root=ws["repo_dir"],
                receipt_dir=ws["rdir"],
                acceptance_receipt_path=ws["acc_receipt_path"],
                acceptance_output_dir=ws["acc_dir"],
                clean_install_drill_path=ws["drill_path"],
                candidate_sha=ws["sha"],
                command_runner=_passing_cmd_runner,
            )
            self.assertEqual(report["per_gate"]["MACD10"]["status"], "WAIT_AUTH")
            self.assertEqual(report["per_gate"]["MACD12"]["status"], "UNVERIFIED")

    def test_acceptance_geometry_and_html_review_pack_helpers(self):
        with tempfile.TemporaryDirectory(prefix="v18-macd-html-") as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            contract = json.loads((ROOT / mdcv.DESKTOP_CONTRACT_REL).read_text(encoding="utf-8"))
            geom = mda.evaluate_geometry_and_reference(
                {
                    "geometry": {
                        "wide_1440_empty_home": {
                            "window_content_rect": {"width": 1440, "height": 900},
                            "sidebar_rect": {"width": 232, "height": 900},
                            "frontstage_rect": {"width": 1208, "height": 900},
                            "backstage_rect": {"width": 0, "height": 900},
                            "backstage_visible": False,
                            "persistent_floating_main_panels": 1,
                        },
                        "wide_1440_active_tasks": {
                            "window_content_rect": {"width": 1440, "height": 900},
                            "sidebar_rect": {"width": 232, "height": 900},
                            "frontstage_rect": {"width": 918, "height": 900},
                            "backstage_rect": {"width": 290, "height": 900},
                            "backstage_visible": True,
                            "persistent_floating_main_panels": 1,
                        },
                        "narrow_1024_768": {
                            "window_content_rect": {"width": 1024, "height": 768},
                            "sidebar_rect": {"width": 200, "height": 768},
                            "frontstage_rect": {"width": 824, "height": 768},
                            "backstage_rect": {"width": 0, "height": 768},
                            "backstage_visible": False,
                            "persistent_floating_main_panels": 1,
                        },
                    },
                    "sidebar_header_resize_audit": {
                        "ok": True,
                        "jump_1025_to_1024": {"ok": True},
                        "brand_header_1024_light": {"ok": True},
                        "brand_header_1024_dark": {"ok": True},
                        "brand_header_760_drawer": {"ok": True},
                    },
                    "sidebar_toggle_mimi_and_workshop": {"ok": True},
                },
                ROOT,
            )
            self.assertTrue(geom["ok"], geom)
            unfrozen_html = mda.generate_unfrozen_review_html(out_dir, contract, {}, {})
            text = unfrozen_html.read_text(encoding="utf-8")
            self.assertIn("UNFROZEN — 待用户视觉确认", text)
            for k in contract["unfrozen"]:
                self.assertIn(k, text)


if __name__ == "__main__":
    unittest.main()
