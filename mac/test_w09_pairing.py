"""W09 Mac WKWebView pairing, mimi_browser handoff bridge, and UI26 asset verification tests."""
import importlib.util
from pathlib import Path
import unittest


MAC_ROOT = Path(__file__).resolve().parent
REPO_ROOT = MAC_ROOT.parent


def load_release():
    spec = importlib.util.spec_from_file_location('mimi_release_w09', MAC_ROOT / 'release.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class MacW09PairingTests(unittest.TestCase):
    def setUp(self):
        self.swift_source = (MAC_ROOT / 'Mimi.swift').read_text(encoding='utf-8')

    def test_wkwebview_registers_mimi_host_and_notifications_with_loopback_origin_fence(self):
        self.assertTrue(
            'config.userContentController.add(self, name: "mimiNotifications")' in self.swift_source
            or ('let controller = config.userContentController' in self.swift_source
                and 'controller.add(self, name: "mimiNotifications")' in self.swift_source)
        )
        self.assertTrue(
            'config.userContentController.add(self, name: "mimiHost")' in self.swift_source
            or ('let controller = config.userContentController' in self.swift_source
                and 'controller.add(self, name: "mimiHost")' in self.swift_source)
        )
        self.assertIn('message.frameInfo.isMainFrame', self.swift_source)
        self.assertIn('message.frameInfo.securityOrigin.host == "127.0.0.1"', self.swift_source)
        self.assertIn('message.frameInfo.securityOrigin.port == 18260', self.swift_source)
        self.assertIn("contract: 'mimi-ui/1'", self.swift_source)

    def test_mimi_browser_activation_map_subframe_and_mimi_scheme_are_strictly_scoped(self):
        self.assertIn("activateBrowserApp(browserApp = 'mimi_browser')", self.swift_source)
        self.assertIn('guard body["browser_app"] == "mimi_browser" else { return }', self.swift_source)
        self.assertNotIn('ego_lite', self.swift_source)
        self.assertNotIn('ego lite.app', self.swift_source)
        self.assertIn('Mimi Browser.app', self.swift_source)
        self.assertIn('handleMimiScheme(url)', self.swift_source)
        self.assertIn('url.user == nil, url.password == nil, url.query == nil, url.fragment == nil', self.swift_source)
        self.assertIn('action.targetFrame?.isMainFrame', self.swift_source)
        self.assertIn('maps.google.com', self.swift_source)
        # Provider secret field is cleared immediately after capture and never printed
        self.assertIn('secret.stringValue = ""', self.swift_source)

    def test_paired_ui26_frontend_and_backend_roots_verified(self):
        self.assertIn('var frontendRoot: URL', self.swift_source)
        self.assertIn('func hasPairedUI26Assets() -> Bool', self.swift_source)
        self.assertIn('web/shell/main.js', self.swift_source)
        self.assertTrue((REPO_ROOT / 'frontend/index.html').is_file())
        self.assertTrue((REPO_ROOT / 'frontend/web/styles/vnext15.css').is_file())
        self.assertTrue((REPO_ROOT / 'frontend/web/shell/capability-center.js').is_file())
        self.assertTrue((REPO_ROOT / 'frontend/web/shared/browser_runtime/handoff.js').is_file())

    def test_release_dependency_report_probes_limactl_and_omits_legacy_browser_apps(self):
        release = load_release()
        report = release.dependency_report(None)
        self.assertNotIn('browser_apps', report)
        self.assertNotIn('agent-browser', report['tools'])
        self.assertNotIn('browser-use', report['tools'])
        self.assertIn('limactl', report['tools'])
        self.assertIsInstance(report['tools']['limactl']['available'], bool)


if __name__ == '__main__':
    unittest.main()
