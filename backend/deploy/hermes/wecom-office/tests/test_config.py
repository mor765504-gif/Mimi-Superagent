"""Validate the deployable office template's structural privacy boundary."""
from pathlib import Path
import unittest

import yaml

OFFICE = Path(__file__).resolve().parents[1]
FORBIDDEN = {
    "terminal", "file", "files", "mcp-assisthub-core", "google", "google_workspace",
    "google-workspace", "binance", "sre", "school", "moodle", "mimi-desk",
    "mcp-mimi-desk", "memory", "delegation", "hermes-cli", "all", "*",
}


class OfficeConfigTest(unittest.TestCase):
    def setUp(self):
        path = OFFICE / "config.sample.yaml"
        self.assertTrue(path.is_file(), "office config is not implemented")
        self.config = yaml.safe_load(path.read_text())

    def test_office_disables_dm_and_uses_env_group_allowlist(self):
        self.assertEqual(set(self.config["platforms"]), {"wecom"})
        wecom = self.config["platforms"]["wecom"]
        self.assertTrue(wecom["enabled"])
        self.assertEqual(wecom["dm_policy"], "disabled")
        self.assertEqual(wecom["group_policy"], "allowlist")
        self.assertEqual(wecom["group_allow_from"], "${ASSISTHUB_WECOM_GROUP_CHAT_IDS}")

    def test_all_toolset_surfaces_are_public_only(self):
        selections = [self.config["toolsets"], *self.config["platform_toolsets"].values()]
        for selection in selections:
            self.assertIsInstance(selection, list)
            self.assertFalse(FORBIDDEN.intersection(selection))
            self.assertEqual(set(selection), {"web"})
        self.assertEqual(self.config["mcp_servers"], {})

    def test_guard_enabled_and_private_memory_providers_disabled(self):
        plugins = self.config["plugins"]
        self.assertEqual(plugins["enabled"], ["wecom_chat_guard"])
        self.assertEqual(set(plugins["entries"]["wecom_chat_guard"]["settings"]["public_tools"]),
                         {"web_search", "web_extract"})
        self.assertFalse(self.config["memory"]["memory_enabled"])
        self.assertFalse(self.config["memory"]["user_profile_enabled"])
        self.assertEqual(self.config["memory"]["provider"], "")
        self.assertEqual(self.config["context"]["engine"], "compressor")
        self.assertTrue(plugins["entries"]["wecom_chat_guard"]["settings"]["require_wecom_context"])

    def test_group_persona_does_not_use_specific_person_names(self):
        soul = (OFFICE / "SOUL.office.md").read_text()
        self.assertNotIn("润先生", soul)

    def test_progress_off_is_string_and_streaming_stays_enabled(self):
        progress = self.config["display"]["platforms"]["wecom"]["tool_progress"]
        self.assertEqual(progress, "off")  # bare YAML 'off' becomes bool False
        self.assertTrue(self.config["streaming"]["enabled"])
