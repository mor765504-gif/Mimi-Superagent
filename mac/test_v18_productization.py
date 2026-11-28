"""VNext18 Productization & iOS Native Host Verification Tests."""
from pathlib import Path
import plistlib
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
MAC_ROOT = REPO_ROOT / 'mac'
IOS_ROOT = REPO_ROOT / 'ios'


class V18ProductizationAndIOSTests(unittest.TestCase):
    def test_mac_swift_removes_egolite_user_strings_and_adds_about_mimi(self):
        swift = (MAC_ROOT / 'Mimi.swift').read_text(encoding='utf-8')
        self.assertNotIn('EgoLite (', swift)
        self.assertNotIn('未找到 EgoLite', swift)
        self.assertNotIn('无法唤起 EgoLite', swift)
        self.assertIn('Mimi Browser', swift)
        self.assertIn('About Mimi / 关于秘秘', swift)
        self.assertIn('此为测试版，部分功能仅供预览。', swift)
        self.assertIn('AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。', swift)

    def test_setup_web_includes_product_notices(self):
        setup_py = (REPO_ROOT / 'deploy/mimi_cli/mimi_setup_web.py').read_text(encoding='utf-8')
        self.assertIn('此为测试版，部分功能仅供预览。', setup_py)
        self.assertIn('AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。', setup_py)

    def test_ios_project_files_and_app_store_contracts(self):
        required = [
            IOS_ROOT / 'project.yml',
            IOS_ROOT / 'Mimi.xcodeproj/project.pbxproj',
            IOS_ROOT / 'scripts/bundle_assets.sh',
            IOS_ROOT / 'Mimi/MimiApp.swift',
            IOS_ROOT / 'Mimi/MimiWebView.swift',
            IOS_ROOT / 'Mimi/SessionManager.swift',
            IOS_ROOT / 'Mimi/KeychainStore.swift',
            IOS_ROOT / 'Mimi/ShareAndFiles.swift',
            IOS_ROOT / 'Mimi/NotificationManager.swift',
            IOS_ROOT / 'Mimi/Info.plist',
            IOS_ROOT / 'Mimi/PrivacyInfo.xcprivacy',
            IOS_ROOT / 'MimiTests/MimiTests.swift',
            REPO_ROOT / '.github/workflows/ios-testflight.yml',
        ]
        for path in required:
            self.assertTrue(path.is_file(), f'Missing iOS/CI file: {path}')

        with (IOS_ROOT / 'Mimi/Info.plist').open('rb') as fh:
            info = plistlib.load(fh)
        self.assertFalse(info['ITSAppUsesNonExemptEncryption'])
        self.assertFalse(info['NSAppTransportSecurity']['NSAllowsArbitraryLoads'])
        self.assertEqual(info['CFBundleDisplayName'], 'Mimi')

        with (IOS_ROOT / 'Mimi/PrivacyInfo.xcprivacy').open('rb') as fh:
            privacy = plistlib.load(fh)
        self.assertFalse(privacy['NSPrivacyTracking'])
        self.assertEqual(privacy['NSPrivacyCollectedDataTypes'], [])

        app_swift = (IOS_ROOT / 'Mimi/MimiApp.swift').read_text(encoding='utf-8')
        self.assertIn('SessionManager(channel: "appstore")', app_swift)

        session_swift = (IOS_ROOT / 'Mimi/SessionManager.swift').read_text(encoding='utf-8')
        self.assertIn('components.scheme?.lowercased() == "https"', session_swift)
        self.assertIn('api/remote/session', session_swift)
        self.assertIn('api/remote/devices/revoke', session_swift)

        keychain_swift = (IOS_ROOT / 'Mimi/KeychainStore.swift').read_text(encoding='utf-8')
        self.assertIn('kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly', keychain_swift)


if __name__ == '__main__':
    unittest.main()
