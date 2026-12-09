"""W09 Mac WKWebView pairing, EgoLite handoff bridge, and UI26 asset verification tests."""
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
        self.assertIn('config.userContentController.add(self, name: "mimiNotifications")', self.swift_source)
        self.assertIn('config.userContentController.add(self, name: "mimiHost")', self.swift_source)
        self.assertIn('message.frameInfo.isMainFrame', self.swift_source)
        self.assertIn('message.frameInfo.securityOrigin.host == "127.0.0.1"', self.swift_source)
        self.assertIn('message.frameInfo.securityOrigin.port == 18260', self.swift_source)
        self.assertIn("contract: 'mimi-ui/1'", self.swift_source)

    def test_egolite_activation_and_mimi_scheme_are_strictly_scoped(self):
        self.assertIn('guard body["browser_app"] == "ego_lite" else { return }', self.swift_source)
        self.assertIn('/Applications/ego lite.app', self.swift_source)
        self.assertIn('handleMimiScheme(url)', self.swift_source)
        self.assertIn('url.user == nil, url.password == nil, url.query == nil, url.fragment == nil', self.swift_source)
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

    def test_release_dependency_report_includes_egolite(self):
        release = load_release()
        report = release.dependency_report(None)
        self.assertIn('EgoLite', report['browser_apps'])
        self.assertEqual(
            report['browser_apps']['EgoLite']['path'],
            '/Applications/ego lite.app/Contents/MacOS/ego lite',
        )
        self.assertIsInstance(report['browser_apps']['EgoLite']['executable'], bool)


if __name__ == '__main__':
    unittest.main()
