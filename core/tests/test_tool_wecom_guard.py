"""The Core DM guard must never turn a group or another user into the owner."""
import os
import unittest
from unittest.mock import patch

from assisthub_core.contracts import CONFIG_KEYS
from assisthub_core.tools.feishu import is_allowed


class WecomGuardTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"ASSISTHUB_WECOM_OWNER_USERID": "test-owner"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_wecom_owner_dm_is_allowed(self):
        self.assertTrue(is_allowed("test-owner", None, "dm", platform="wecom"))

    def test_wecom_non_owner_is_denied_even_in_feishu_allowlist(self):
        self.assertFalse(is_allowed("other-user", "other-user", "dm", platform="wecom"))

    def test_wecom_groups_and_wrong_chat_types_are_denied(self):
        for chat_type in ("group", "p2p", "", None, "unknown"):
            with self.subTest(chat_type=chat_type):
                self.assertFalse(is_allowed("test-owner", "test-owner", chat_type,
                                            platform="wecom"))

    def test_missing_blank_and_multiple_owner_settings_deny(self):
        for owner in ("", "  ", "test-owner,other-user", "*"):
            with self.subTest(owner=owner), patch.dict(
                    os.environ, {"ASSISTHUB_WECOM_OWNER_USERID": owner}):
                self.assertFalse(is_allowed("test-owner", "test-owner", "dm", platform="wecom"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(is_allowed("test-owner", "test-owner", "dm", platform="wecom"))

    def test_owner_setting_whitespace_is_trimmed_but_identity_is_exact(self):
        with patch.dict(os.environ, {"ASSISTHUB_WECOM_OWNER_USERID": " test-owner "}):
            self.assertTrue(is_allowed("test-owner", None, "dm", platform="wecom"))
            for sender in ("Test-owner", " test-owner ", "", None):
                with self.subTest(sender=sender):
                    self.assertFalse(is_allowed(sender, None, "dm", platform="wecom"))

    def test_platform_and_chat_type_cannot_borrow_each_others_authority(self):
        self.assertFalse(is_allowed("test-owner", "", "p2p"))
        self.assertFalse(is_allowed("test-owner", "test-owner", "dm"))
        for platform in ("other", "", None):
            with self.subTest(platform=platform):
                self.assertFalse(is_allowed("test-owner", "test-owner", "dm", platform=platform))

    def test_explicit_feishu_behavior_uses_only_existing_allowlist(self):
        self.assertTrue(is_allowed("ou_test", " ou_test , ou_other ", "p2p", platform="feishu"))
        self.assertFalse(is_allowed("test-owner", "ou_test", "p2p", platform="feishu"))
        self.assertFalse(is_allowed("ou_test", "ou_test", "group", platform="feishu"))

    def test_owner_config_key_is_documented(self):
        self.assertIn("ASSISTHUB_WECOM_OWNER_USERID", CONFIG_KEYS)
