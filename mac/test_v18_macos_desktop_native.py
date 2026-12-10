"""Real macOS unified B-shell compilation, signing, permanent A-shell deletion, and live acceptance tests."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
MAC_ROOT = REPO_ROOT / "mac"
BUILD_SH = MAC_ROOT / "build.sh"
MIMI_SWIFT = MAC_ROOT / "Mimi.swift"


class _AcceptanceHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        status, result = 200, {}
        if self.path == "/api/features/payment_handoff/dispatch":
            self.server.handoff_requests.append((payload, self.headers.get("Cookie")))
            if payload["handoff_id"] == "unavailable":
                status = 503
            elif payload["handoff_id"] == "denied":
                status, result = 403, {"error": {"code": "DEVICE_BINDING_MISMATCH"}}
            else:
                result = dict(payload, status="DISPATCHED_TO_DEVICE")
        elif self.path == "/native-bridge-receipt":
            self.server.bridge_receipts.append(payload)
        else:
            status = 404
        body = json.dumps(result).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        body = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<style>"
            "body{margin:0;}"
            "#app{display:grid;grid-template-columns:232px minmax(0,1fr) 290px;width:100vw;height:100vh;}"
            "#app.no-panel{grid-template-columns:232px minmax(0,1fr) 0;}"
            "#app.no-roster{grid-template-columns:0 minmax(0,1fr) 290px;}"
            "#app.no-roster.no-panel{grid-template-columns:0 minmax(0,1fr) 0;}"
            "#app.no-roster>#roster,#app.no-panel>#panel{visibility:hidden;overflow:hidden;padding:0;}"
            "</style></head>"
            "<body><div id='app' class='app'>"
            "<aside id='roster'></aside>"
            "<main class='sheet'><div id='thread'></div><div id='comp'></div></main>"
            "<aside id='panel'><div class='t-head'></div><div id='p-body'></div></aside>"
            "</div>"
            "<script>"
            "window.ui26 = { ready: true };"
            "window.__mimiDispatches = [];"
            "const record = (a, p) => fetch('/native-bridge-receipt', {"
            "  method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({a,p})"
            "});"
            "window.__mimiNativeDispatch = (a, p) => {"
            "  window.__mimiDispatches.push({a, p});"
            "  if (a.startsWith('payment_handoff_')) record(a, p);"
            "  const app = document.getElementById('app');"
            "  if (!app) return true;"
            "  if (a === 'toggle_sidebar') app.classList.toggle('no-roster');"
            "  if (a === 'toggle_backstage') {"
            "    if (p && typeof p.open === 'boolean') app.classList.toggle('no-panel', !p.open);"
            "    else app.classList.toggle('no-panel');"
            "  }"
            "  return true;"
            "};"
            "if (!location.search) addEventListener('load', async () => {"
            "  window.__mimiHost.openManualFallback('mimi://payment-handoff/return?"
            "handoff_id=fixture&order_id=order%26one&nonce=n%2B123&auth_context_hash=hash%3D1"
            "&paired_device_id=fixture-phone&status=PAID');"
            "  window.__mimiHost.openManualFallback('mimi://payment-handoff/return?"
            "handoff_id=ambiguous&handoff_id=duplicate');"
            "  for (const id of ['fixture', 'unavailable', 'denied']) {"
            "    webkit.messageHandlers.mimiHost.postMessage({op:'payment_handoff_to_phone',"
            "      handoff_id:id, paired_device_id:'fixture-phone'});"
            "  }"
            "  await record('map_capabilities', await window.__mimiHost.appleEcosystemCapabilities());"
            "  const invalid = await window.__mimiHost.appleMapsRoute({"
            "    originLat: 0, originLng: 1, destLat: 91, destLng: 1, transportType: 'walking'"
            "  });"
            "  await record('invalid_route', invalid);"
            "});"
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
    def test_swift_typecheck_and_permanent_ashell_deletion_preserved(self):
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
            "MimiWorkshopWindowController",
            "MimiOpeningSplashView",
            "MimiQuickLookHost",
            "buildUnifiedDesktopWindow",
            "NSToolbarDelegate",
            "buildNativeToolbar",
            "NSGlassEffectView",
            "NSVisualEffectView",
            "if #available(macOS 26.0, *)",
            "newChatToolbarAction",
            "togglePreviewToolbarAction",
            "window.__mimiNativeDispatch",
            "unifiedShell: true",
            "nativeToolbar: true",
            "openWorkshopWindow",
            "notifyWorkshopChanged",
            "setTheme",
            "--acceptance-capture",
            "--acceptance-mode",
            "r2-17scenes",
            "deferredVoiceAsrActions",
            "voiceAsrDeferred: true",
            "verifyIndependentCollapseInvariant",
            "MIMI_WPE_LIMA_INSTANCE",
            "LIMA_HOME",
            "isAllowlistedMapEmbedSubframe",
            "action.targetFrame?.isMainFrame",
            "import CoreLocation",
            "import MapKit",
            "MimiNativeAppleMapsEngine",
            "mimiAppleEcosystem",
            "appleMapsAvailable: true",
            "appleMapsSnapshot",
            "appleMapsSearch",
            "appleMapsRoute",
            "appleEcosystemCapabilities",
            "externalMapsAppLaunchedCount",
            "apple_maps_e2e",
            "SecItemCopyMatching",
            "SecItemAdd",
        ]:
            self.assertIn(required, swift, f"Missing expected symbol/contract: {required}")

        for forbidden in [
            "MimiSidebarViewController",
            "MimiFrontstageViewController",
            "MimiBackstageViewController",
            "MimiSplitViewController",
            "MimiComponentLabWindowController",
            "MimiTaskDetailPanel",
            "MimiFloatingNotificationPanel",
            "MimiNativeBeamOverlayView",
            "MimiFloatingToolbarView",
            "MimiSidebarRestoreButton",
            "backstageConsoleWeb",
            "data-mimi-desktop-native",
            "mimiDesktopNative",
            "mimi-surface",
            "surface=console",
            "sole_map_provider",
        ]:
            self.assertNotIn(forbidden, swift, f"Forbidden legacy A-shell remnant found: {forbidden}")

        build_sh = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn("-target arm64-apple-macos12.0", build_sh)
        self.assertIn("-framework MapKit", build_sh)
        self.assertIn("-framework CoreLocation", build_sh)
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
                env=os.environ | {
                    "MIMI_MACOS_BUNDLE_ID": "org.mimi.superagent.test.native",
                    "MIMI_CODESIGN_IDENTITY": "-",
                },
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(build_proc.returncode, 0, f"build.sh failed:\n{build_proc.stderr}\n{build_proc.stdout}")
            app = dest / "Mimi.app"
            app_bin = app / "Contents" / "MacOS" / "Mimi"
            self.assertTrue(app_bin.is_file())
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
            info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
            self.assertEqual(info["CFBundleIdentifier"], "org.mimi.superagent.test.native")
            self.assertEqual(info["CFBundleShortVersionString"], "1.8.0")
            self.assertEqual(info["CFBundleVersion"], "1800")
            self.assertEqual(info["CFBundleURLTypes"][0]["CFBundleURLSchemes"], ["mimi"])
            for key in ["NSLocationUsageDescription", "NSCalendarsUsageDescription", "NSContactsUsageDescription"]:
                self.assertTrue(info[key])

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
            server.handoff_requests = []
            server.bridge_receipts = []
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

            self.assertCountEqual(server.handoff_requests, [
                ({"handoff_id": handoff_id, "paired_device_id": "fixture-phone"}, "ui26_session=test_session_cookie")
                for handoff_id in ("fixture", "unavailable", "denied")
            ])
            returns = [r["p"] for r in server.bridge_receipts if r["a"] == "payment_handoff_return"]
            self.assertEqual(returns, [{
                "handoff_id": "fixture",
                "order_id": "order&one",
                "nonce": "n+123",
                "auth_context_hash": "hash=1",
                "paired_device_id": "fixture-phone",
                "status": "PAID",
                "state": "RETURNED_PENDING_MERCHANT_READBACK",
                "can_claim_paid": False,
            }])
            states = {r["p"]["handoff_id"]: r["p"] for r in server.bridge_receipts if r["a"] == "payment_handoff_state"}
            self.assertTrue(states["fixture"]["ok"])
            self.assertEqual(states["fixture"]["state"], "DISPATCHED_TO_DEVICE")
            self.assertFalse(states["fixture"]["can_claim_paid"])
            self.assertFalse(states["unavailable"]["ok"])
            self.assertEqual(states["unavailable"]["state"], "FALLBACK_MANUAL_TAKEOVER")
            self.assertEqual(states["unavailable"]["code"], "handoff_transport_required")
            self.assertFalse(states["denied"]["ok"])
            self.assertEqual(states["denied"]["code"], "DEVICE_BINDING_MISMATCH")
            capabilities = next(r["p"] for r in server.bridge_receipts if r["a"] == "map_capabilities")
            self.assertEqual(capabilities["native_map_provider"], "apple_maps")
            self.assertNotIn("sole_map_provider", capabilities)
            invalid_route = next(r["p"] for r in server.bridge_receipts if r["a"] == "invalid_route")
            self.assertEqual(invalid_route, {
                "ok": False, "provider": "apple_maps", "error": "invalid_or_unresolved_destination",
            })

            telemetry_file = capture_dir / "native_acceptance_telemetry.json"
            self.assertTrue(telemetry_file.is_file(), "Missing native_acceptance_telemetry.json")
            telemetry = json.loads(telemetry_file.read_text(encoding="utf-8"))

            self.assertTrue(telemetry.get("unified_shell"))
            self.assertTrue(telemetry.get("legacy_ashell_deleted"))

            geom = {g["label"]: g for g in telemetry["geometry"]}
            wide_active = geom["wide_1440x900_active_tasks"]
            self.assertEqual(wide_active["window_content_bounds"]["width"], 1440.0)
            self.assertEqual(wide_active["window_content_bounds"]["height"], 900.0)
            self.assertFalse(wide_active["backstage_collapsed"])
            self.assertAlmostEqual(wide_active["sidebar_bounds"]["width"], 232.0, delta=12.0)
            self.assertAlmostEqual(wide_active["backstage_bounds"]["width"], 290.0, delta=12.0)
            self.assertTrue(wide_active["backstage_under_35_pct"])
            self.assertGreaterEqual(wide_active["frontstage_bounds"]["width"], 800.0)

            compact = geom["compact_760x700_sidebar_collapsed"]
            self.assertTrue(compact["sidebar_collapsed"])

            bridge = telemetry["bridge_checks"]
            self.assertEqual(bridge["main_dataset_mimiWorkspace"], "unified")
            self.assertEqual(bridge["workshop_dataset_mimiWorkspace"], "workshop")
            self.assertTrue(bridge["unified_single_shell"])
            self.assertTrue(bridge["host_contract"]["unifiedShell"])
            self.assertGreaterEqual(bridge["host_contract"]["dispatches"], 1)

            collapse_check = telemetry["independent_collapse_check"]
            self.assertTrue(collapse_check["ok"], collapse_check)
            self.assertLessEqual(collapse_check["backstage_delta_pt"], 1.0)
            self.assertLessEqual(collapse_check["sidebar_delta_pt"], 1.0)

            r2_comp = telemetry["r2_compliance"]
            self.assertTrue(r2_comp["voice_asr_deferred"])
            self.assertEqual(r2_comp["native_mic_menu_entries"], 0)
            self.assertTrue(r2_comp["native_asr_dispatch_blocked"])
            self.assertTrue(r2_comp["audio_file_import_preserved"])
            self.assertTrue(r2_comp["independent_collapse_ok"])

            native_apis = telemetry.get("native_apis", {})
            self.assertTrue(native_apis.get("NSToolbar"), native_apis)
            self.assertGreaterEqual(native_apis.get("NSToolbarItemCount", 0), 4, native_apis)
            self.assertTrue(
                native_apis.get("NSGlassEffectView") or native_apis.get("NSVisualEffectView"),
                native_apis,
            )
            self.assertTrue(native_apis.get("fullscreen_supported"), native_apis)
            self.assertTrue(native_apis.get("resizable"), native_apis)

            self.assertGreater(telemetry["workshop_window_bounds"]["width"], 0.0)


if __name__ == "__main__":
    unittest.main()
