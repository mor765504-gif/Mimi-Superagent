"""Real macOS native desktop shell compilation, signing, and live acceptance tests."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
MAC_ROOT = REPO_ROOT / "mac"
BUILD_SH = MAC_ROOT / "build.sh"
MIMI_SWIFT = MAC_ROOT / "Mimi.swift"


class _AcceptanceHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = (
            "<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body><div id='app'>Mimi Test Host</div>"
            "<script>window.__mimiDispatches = [];"
            "window.__mimiNativeDispatch = (a, p) => { window.__mimiDispatches.push({a, p}); };"
            "</script></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002
        return


class MacOSDesktopNativeTests(unittest.TestCase):
    def test_swift_typecheck_and_security_contracts_preserved(self):
        swift = MIMI_SWIFT.read_text(encoding="utf-8")
        for required in [
            "DeviceAttestationHook",
            "--probe-mac-confidential",
            "--verify-local-login",
            "readLocalPassword",
            "18260",
            "mimiNotifications",
            "mimiHost",
            "About Mimi / 关于秘秘",
            "Mimi Browser",
            "NSSplitViewController",
            "NSGlassEffectContainerView",
            "NSGlassEffectView",
            "effectIsInteractive",
            "NSScrollEdgeEffectStyle",
            "MimiNativeBeamOverlayView",
            "MimiTaskDetailPanel",
            "MimiFloatingNotificationPanel",
            "MimiWorkshopWindowController",
            "MimiComponentLabWindowController",
            "window.__mimiNativeDispatch",
            "nativeDesktopShell: true",
            "syncShellState",
            "openTaskDetail",
            "emitBackstageNotification",
            "emitBeam",
            "openWorkshopWindow",
            "setTheme",
            "toggleBackstage",
            "--component-lab",
            "--acceptance-capture",
            "--acceptance-mode",
            "r2-17scenes",
            "savedSidebarWidth",
            "savedBackstageWidth",
            "deferredVoiceAsrActions",
            "voiceAsrDeferred: true",
            "verifyIndependentCollapseInvariant",
            "MIMI_WPE_LIMA_INSTANCE",
            "LIMA_HOME",
            "MimiAgentItem",
            "isAllowlistedMapEmbedSubframe",
            "action.targetFrame?.isMainFrame",
            "data-mimi-native-browser",
            ".enterprise-surface:not([hidden])",
        ]:
            self.assertIn(required, swift, f"Missing expected symbol/contract: {required}")

        build_sh = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn("-target arm64-apple-macos12.0", build_sh)
        self.assertIn("codesign --verify --deep --strict", build_sh)

    def test_signed_app_build_probe_and_live_acceptance_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dest = tmp_path / "out"
            dest.mkdir()
            test_home = tmp_path / "mimi_home"
            test_home.mkdir()

            build_proc = subprocess.run(
                [str(BUILD_SH), str(dest), "", str(test_home)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(build_proc.returncode, 0, f"build.sh failed:\n{build_proc.stderr}\n{build_proc.stdout}")
            app_bin = dest / "Mimi.app" / "Contents" / "MacOS" / "Mimi"
            self.assertTrue(app_bin.is_file())

            # 1. Confidential probe CLI
            probe = subprocess.run(
                [str(app_bin), "--probe-mac-confidential"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(probe.returncode, 0, probe.stderr)
            probe_json = json.loads(probe.stdout.strip())
            self.assertIn("secure_enclave_available", probe_json)
            self.assertIn("status", probe_json)

            # 2. Live acceptance capture mode against ephemeral loopback HTTP server
            server = ThreadingHTTPServer(("127.0.0.1", 0), _AcceptanceHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                capture_dir = tmp_path / "captures"
                cfg_path = tmp_path / "acceptance.json"
                cfg_path.write_text(
                    json.dumps(
                        {
                            "url": f"http://127.0.0.1:{port}/",
                            "cookie_value": "test_session_cookie",
                            "output_dir": str(capture_dir),
                            "capture_screens": True,
                        }
                    ),
                    encoding="utf-8",
                )
                run_proc = subprocess.run(
                    [str(app_bin), "--acceptance-capture", str(cfg_path)],
                    env=os.environ | {"MIMI_HOME": str(test_home)},
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                self.assertEqual(run_proc.returncode, 0, f"Acceptance run failed:\n{run_proc.stderr}\n{run_proc.stdout}")
            finally:
                server.shutdown()
                server.server_close()

            telemetry_file = capture_dir / "native_acceptance_telemetry.json"
            self.assertTrue(telemetry_file.is_file(), "Missing native_acceptance_telemetry.json")
            telemetry = json.loads(telemetry_file.read_text(encoding="utf-8"))

            # Verify native macOS 26/27 glass & scroll edge APIs (or honest fallback if < 26)
            self.assertIn(
                telemetry["glass_api_used"],
                {"NSGlassEffectContainerView+NSGlassEffectView", "NSVisualEffectView_fallback"},
            )
            self.assertEqual(telemetry["reduce_transparency_api_used"], "solid_reduce_transparency_fallback")
            self.assertTrue(
                telemetry["sidebar_scroll_edge_api"].startswith("NSSplitViewItemAccessoryViewController.preferredScrollEdgeEffectStyle")
                or telemetry["sidebar_scroll_edge_api"] == "NSScrollView_overlay_fallback_pre_macos26_1"
            )

            # Verify S03 / S04 primary nav items & 34pt row height
            nav_rows = telemetry["primary_nav_rows"]
            self.assertEqual([r["title"] for r in nav_rows], ["秘秘", "工坊", "资料库", "能力"])
            for r in nav_rows:
                self.assertEqual(r["height"], 34.0)

            # Verify S08 deduplication between Pinned and Recent
            self.assertEqual(telemetry["dedup_counts"], {"pinned": 1, "recent": 1})

            # Verify S10 More menu routes
            for route_title in [
                "今日简报",
                "任务追踪",
                "发现",
                "搜索",
                "组织架构",
                "记忆",
                "设置",
                "导入迁移",
                "收取链接",
                "新建 Agent",
                "独立工坊",
                "原生组件实验室",
            ]:
                self.assertIn(route_title, telemetry["more_menu_routes"])

            # Verify 3-pane responsive geometry & B03 default visibility
            geom = {g["label"]: g for g in telemetry["geometry"]}
            wide_empty = geom["wide_1440x900_empty_tasks"]
            self.assertEqual(wide_empty["window_content_bounds"]["width"], 1440.0)
            self.assertEqual(wide_empty["window_content_bounds"]["height"], 900.0)
            self.assertTrue(wide_empty["backstage_collapsed"])
            self.assertAlmostEqual(wide_empty["sidebar_bounds"]["width"], 232.0, delta=24.0)

            wide_active = geom["wide_1440x900_active_tasks"]
            self.assertFalse(wide_active["backstage_collapsed"])
            self.assertAlmostEqual(wide_active["backstage_bounds"]["width"], 290.0, delta=30.0)
            self.assertTrue(wide_active["backstage_under_35_pct"])
            self.assertGreaterEqual(wide_active["frontstage_bounds"]["width"], 800.0)

            narrow = geom["narrow_1024x768"]
            self.assertTrue(narrow["backstage_collapsed"])
            self.assertTrue(narrow["backstage_under_35_pct"])

            compact = geom["compact_760x700_sidebar_collapsed"]
            self.assertTrue(compact["sidebar_collapsed"])
            self.assertGreater(compact["restore_button_bounds"]["width"], 0.0)
            self.assertTrue(compact["backstage_collapsed"])

            # Verify JS <-> Swift bridge contracts & workshop dataset exclusion
            bridge = telemetry["bridge_checks"]
            self.assertEqual(bridge["main_dataset_mimiDesktopNative"], "macos")
            self.assertTrue(bridge["workshop_dataset_excluded"])
            self.assertTrue(bridge["host_contract"]["nativeDesktopShell"])
            self.assertGreaterEqual(bridge["host_contract"]["dispatches"], 1)

            # Verify B06 honest missing field "—" fallback and single frontstage floating panel inset
            rows = {r["id"]: r for r in telemetry["backstage_task_rows"]}
            self.assertEqual(rows["V2"]["status"], "—")
            self.assertEqual(rows["V2"]["assignee"], "—")
            self.assertEqual(rows["V2"]["time"], "—")
            self.assertLess(
                wide_active["frontstage_panel_bounds"]["width"],
                wide_active["frontstage_bounds"]["width"],
            )

            # Verify independent collapse invariant (LAYOUT_BASELINE.json) & first-release ASR deferment
            collapse_check = telemetry["independent_collapse_check"]
            self.assertTrue(collapse_check["ok"], collapse_check)
            self.assertLessEqual(collapse_check["backstage_delta_pt"], 0.5)
            self.assertLessEqual(collapse_check["sidebar_delta_pt"], 0.5)

            r2_comp = telemetry["r2_compliance"]
            self.assertTrue(r2_comp["voice_asr_deferred"])
            self.assertEqual(r2_comp["native_mic_menu_entries"], 0)
            self.assertTrue(r2_comp["native_asr_dispatch_blocked"])
            self.assertTrue(r2_comp["audio_file_import_preserved"])
            self.assertTrue(r2_comp["independent_collapse_ok"])

            # Verify Reduce Motion & no reload replay + secondary windows
            self.assertTrue(telemetry["reduce_motion_beam_telemetry"]["reduce_motion_honored"])
            self.assertFalse(telemetry["replay_on_reload"])
            self.assertGreater(telemetry["detail_panel_bounds"]["width"], 0.0)
            self.assertGreater(telemetry["notification_panel_bounds"]["width"], 0.0)
            self.assertGreater(telemetry["workshop_window_bounds"]["width"], 0.0)
            self.assertGreater(telemetry["component_lab_bounds"]["width"], 0.0)


if __name__ == "__main__":
    unittest.main()
