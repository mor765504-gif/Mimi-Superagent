"""Tests for VNext18 iOS Apple Maps, AppleEcosystemBridge, PaymentHandoffBridge & Xcode wiring."""
from __future__ import annotations

import json
from pathlib import Path
import plistlib
import subprocess
import unittest

from deploy.mimi_cli.apple_services import AppleEcosystemService


REPO_ROOT = Path(__file__).resolve().parents[3]
IOS_DIR = REPO_ROOT / "ios" / "Mimi"
PBXPROJ_PATH = REPO_ROOT / "ios" / "Mimi.xcodeproj" / "project.pbxproj"
INFO_PLIST_PATH = IOS_DIR / "Info.plist"
APPLE_BRIDGE_PATH = IOS_DIR / "AppleEcosystemBridge.swift"
PAYMENT_BRIDGE_PATH = IOS_DIR / "PaymentHandoffBridge.swift"
MIMI_APP_PATH = IOS_DIR / "MimiApp.swift"
MIMI_WEBVIEW_PATH = IOS_DIR / "MimiWebView.swift"


class IOSAppleMapsWiringTests(unittest.TestCase):
    def test_plutil_lint_pbxproj_and_info_plist(self):
        for target in (PBXPROJ_PATH, INFO_PLIST_PATH):
            res = subprocess.run(
                ["plutil", "-lint", str(target)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"plutil -lint failed for {target}: {res.stdout}\n{res.stderr}",
            )

        with INFO_PLIST_PATH.open("rb") as fh:
            plist = plistlib.load(fh)
        for key in (
            "NSLocationWhenInUseUsageDescription",
            "NSFaceIDUsageDescription",
            "NSCalendarsUsageDescription",
            "NSContactsUsageDescription",
        ):
            val = plist.get(key)
            self.assertIsInstance(val, str, f"Missing Info.plist key: {key}")
            self.assertTrue(val.strip(), f"Empty Info.plist key: {key}")

    def test_pbxproj_compiles_bridges_in_mimi_target(self):
        res = subprocess.run(
            ["plutil", "-convert", "json", "-o", "-", str(PBXPROJ_PATH)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"plutil -convert json failed: {res.stderr}")
        pbx = json.loads(res.stdout)
        objects = pbx["objects"]

        mimi_target = next(
            (
                obj
                for obj in objects.values()
                if obj.get("isa") == "PBXNativeTarget" and obj.get("name") == "Mimi"
            ),
            None,
        )
        self.assertIsNotNone(mimi_target, "PBXNativeTarget 'Mimi' not found")

        sources_phase = next(
            (
                objects[pid]
                for pid in mimi_target["buildPhases"]
                if objects.get(pid, {}).get("isa") == "PBXSourcesBuildPhase"
            ),
            None,
        )
        self.assertIsNotNone(sources_phase, "PBXSourcesBuildPhase for target 'Mimi' not found")

        compiled_paths = set()
        for build_file_id in sources_phase["files"]:
            build_file = objects[build_file_id]
            file_ref_id = build_file["fileRef"]
            file_ref = objects[file_ref_id]
            compiled_paths.add(file_ref.get("path"))

        self.assertIn("AppleEcosystemBridge.swift", compiled_paths)
        self.assertIn("PaymentHandoffBridge.swift", compiled_paths)
        self.assertIn("MimiApp.swift", compiled_paths)
        self.assertIn("MimiWebView.swift", compiled_paths)

        mimi_group = next(
            (
                obj
                for obj in objects.values()
                if obj.get("isa") == "PBXGroup" and obj.get("path") == "Mimi"
            ),
            None,
        )
        self.assertIsNotNone(mimi_group, "PBXGroup 'Mimi' not found")
        group_paths = {objects[cid].get("path") for cid in mimi_group["children"]}
        self.assertIn("AppleEcosystemBridge.swift", group_paths)
        self.assertIn("PaymentHandoffBridge.swift", group_paths)

    def test_apple_ecosystem_bridge_snapshot_and_message_dispatch(self):
        source = APPLE_BRIDGE_PATH.read_text(encoding="utf-8")
        for expected in (
            "import MapKit",
            'public static let provider = "apple_maps"',
            "public func resolveAndSnapshot(",
            "CLGeocoder().geocodeAddressString",
            "MKLocalSearch(request:",
            "MKMapSnapshotter(options:",
            "UIGraphicsImageRenderer(",
            "https://maps.apple.com/",
            "cn_mainland",
            "hk_mo_tw",
            "overseas",
            "data:image/png;base64,",
            "public func estimateRoute(",
            "public func evaluatePolicy(",
            "public weak var webView: WKWebView?",
            "public var originAuthorizer: ((WKFrameInfo) -> Bool)?",
            'case "capabilities":',
            'case "setConsent":',
            'case "maps_search":',
            'case "maps_snapshot":',
            'case "maps_route":',
            'case "local_auth":',
            "window.__mimiAppleMapsResolve",
            "window.__mimiAppleEcosystemCallback",
            '"native_map_provider": AppleMapKitNativeHook.provider',
        ):
            self.assertIn(expected, source)

        geocode_pos = source.index("CLGeocoder().geocodeAddressString")
        search_pos = source.index("MKLocalSearch(request: request).start()", geocode_pos)
        self.assertLess(geocode_pos, search_pos)

    def test_apple_ecosystem_advertises_regional_maps_policy(self):
        for license_enabled, key, amap_active, amap_status in (
            ("false", "fixture-key", False, "WAIT_COMMERCIAL"),
            ("true", "", False, "WAIT_COMMERCIAL"),
            ("true", "fixture-key", True, "READY"),
        ):
            with self.subTest(license_enabled=license_enabled, key_configured=bool(key)):
                service = AppleEcosystemService(
                    state_db_path=":memory:",
                    credentials={
                        "AMAP_COMMERCIAL_LICENSE": license_enabled,
                        "AMAP_MAPS_KEY": key,
                    },
                )
                policy = service.get_capability_matrix(principal="fixture", profile="default")["map_selection"]
                self.assertEqual(policy["regional_providers"], {
                    "cn_mainland": "tencent_maps",
                    "overseas": "google_maps",
                })
                self.assertEqual(policy["native_preview_provider"], "apple_maps")
                self.assertIn("ios", policy["native_preview_platforms"])
                for provider in ("tencent_maps", "google_maps", "apple_maps"):
                    self.assertTrue(policy["providers"][provider]["active"], provider)
                self.assertEqual(policy["providers"]["amap"]["active"], amap_active)
                self.assertEqual(policy["providers"]["amap"]["status"], amap_status)

    def test_mimi_webview_registers_handlers_and_js_bridge_surface(self):
        source = MIMI_WEBVIEW_PATH.read_text(encoding="utf-8")
        for expected in (
            "lazy var appleEcosystemBridge = AppleEcosystemBridge()",
            "config.userContentController.add(context.coordinator.appleEcosystemBridge, name: AppleEcosystemBridge.messageHandlerName)",
            "context.coordinator.appleEcosystemBridge.webView = webView",
            "context.coordinator.appleEcosystemBridge.originAuthorizer",
            "SessionValidation.isAuthorizedOrigin",
            "window.__mimiAppleMapsPending",
            "window.__mimiAppleMapsResolve",
            "window.__mimiAppleEcosystemPending",
            "window.__mimiAppleEcosystemCallback",
            "const postEcosystem =",
            "15000",
            "appleMapsAvailable: true",
            "appleMapsSnapshot(opts = {})",
            "appleMapsSearch(opts = {})",
            "appleMapsRoute(opts = {})",
            "appleEcosystemCapabilities()",
            "appleSetConsent(capability, granted)",
            "message.body as? [String: Any]",
            'case "open_capabilities":',
            'case "manual_fallback":',
            'case "share":',
            'if message.name == "mimiNotifications"',
        ):
            self.assertIn(expected, source)

    def test_dedicated_payment_handoff_bridge_wires_launch_and_return(self):
        webview = MIMI_WEBVIEW_PATH.read_text(encoding="utf-8")
        for expected in (
            "paymentHandoff(opts = {})",
            "op: 'payment_handoff'",
            'case "payment_handoff":',
            "handlePaymentHandoff(body)",
            "paymentHandoffBridge: paymentHandoffBridge",
            "self.paymentHandoffBridge = paymentHandoffBridge",
            "paymentHandoffBridge.launchHandoff(request, session: self.session)",
            'dispatchHostEvent("mimi:payment-handoff",',
            '"can_claim_paid": false',
            'if host == "payment-handoff", path == "/return"',
            "onPaymentReturn(url)",
            "paymentHandoffBridge.returnEvent(for: session)",
            'dispatchHostEvent("mimi:payment-handoff-return",',
            '"requires_merchant_readback": event.requiresMerchantReadback',
            '"can_claim_paid": event.canClaimPaid',
        ):
            self.assertIn(expected, webview)

        app = MIMI_APP_PATH.read_text(encoding="utf-8")
        for expected in (
            "@StateObject private var paymentHandoff = PaymentHandoffBridge(",
            "paymentHandoffBridge: paymentHandoff",
            ".onOpenURL",
            "PaymentHandoffBridge.isCustomReturnURL(url)",
            "paymentHandoff.consumePendingReturn(url, session: session)",
            ".onContinueUserActivity(NSUserActivityTypeBrowsingWeb)",
            "paymentHandoff.handleUniversalLinkActivity(activity, session: session)",
            "paymentHandoff.submitReturnToHost(",
            "paymentHandoff.acknowledgeReturn(event)",
        ):
            self.assertIn(expected, app)

        bridge = PAYMENT_BRIDGE_PATH.read_text(encoding="utf-8")
        for expected in (
            "final class PaymentHandoffBridge",
            'case returnedPendingMerchantReadback = "RETURNED_PENDING_MERCHANT_READBACK"',
            "state: .returnedPendingMerchantReadback,",
            "requiresMerchantReadback: true,",
            "canClaimPaid: false,",
        ):
            self.assertIn(expected, bridge)

    def test_swiftc_parse_all_ios_swift_files(self):
        swift_files = sorted(str(p) for p in IOS_DIR.glob("*.swift"))
        self.assertGreater(len(swift_files), 5)
        res = subprocess.run(
            ["swiftc", "-parse", *swift_files],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"swiftc -parse failed:\n{res.stdout}\n{res.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
