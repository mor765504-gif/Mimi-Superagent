"""The gateway reads raw YAML: materialize only the host-owned allowlists."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import yaml

OFFICE = Path(__file__).resolve().parents[1]


class RenderConfigTest(unittest.TestCase):
    def setUp(self):
        path = OFFICE / "render_config.py"
        self.assertTrue(path.is_file(), "gateway allowlists need explicit rendering")
        spec = importlib.util.spec_from_file_location("office_renderer", path)
        self.renderer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.renderer)

    def test_office_reads_only_group_chat_ids_and_materializes_list(self):
        with patch.dict(os.environ, {"ASSISTHUB_WECOM_GROUP_CHAT_IDS": " test-group-a, test-group-b ,test-group-a "}):
            config = self.renderer.render_config("wecom-office")
        wecom = config["platforms"]["wecom"]
        self.assertEqual(wecom["group_allow_from"], ["test-group-a", "test-group-b"])
        self.assertEqual(wecom["dm_policy"], "disabled")
        self.assertEqual(config["platform_toolsets"]["wecom"], ["web"])

    def test_missing_empty_wildcard_or_unresolved_group_ids_are_rejected(self):
        for value in (None, "", " ", ",", "*", "a,*", "wecom:group:*", "${OTHER}", "a,,b"):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True):
                if value is not None:
                    os.environ["ASSISTHUB_WECOM_GROUP_CHAT_IDS"] = value
                with self.assertRaises(ValueError):
                    self.renderer.render_config("wecom-office")

    def test_default_fragment_reads_single_owner_and_keeps_groups_disabled(self):
        with patch.dict(os.environ, {"ASSISTHUB_WECOM_OWNER_USERID": " test-owner "}):
            config = self.renderer.render_config("default")
        self.assertEqual(config["platforms"]["wecom"]["allow_from"], ["test-owner"])
        self.assertEqual(config["platforms"]["wecom"]["group_policy"], "disabled")
        self.assertIn("wecom_chat_guard", config["plugins"]["enabled"])

    def test_default_rejects_multiple_owners_and_platform_prefix_wildcards(self):
        for value in ("", "*", "wecom:user:*", "a,b", "${OTHER}"):
            with self.subTest(value=value), patch.dict(os.environ, {"ASSISTHUB_WECOM_OWNER_USERID": value}):
                with self.assertRaises(ValueError):
                    self.renderer.render_config("default")

    def test_cli_emits_parseable_config_without_credentials(self):
        env = {"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1",
               "ASSISTHUB_WECOM_GROUP_CHAT_IDS": "test-group", "WECOM_SECRET": "never-output-this"}
        process = subprocess.run([sys.executable, str(OFFICE / "render_config.py")],
                                 env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)
        config = yaml.safe_load(process.stdout)
        self.assertEqual(config["platforms"]["wecom"]["group_allow_from"], ["test-group"])
        self.assertNotIn("never-output-this", process.stdout + process.stderr)

    def test_cli_invalid_env_fails_without_emitting_partial_config(self):
        process = subprocess.run([sys.executable, str(OFFICE / "render_config.py")],
                                 env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"},
                                 capture_output=True, text=True, timeout=10)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(process.stdout, "")
        self.assertIn("ASSISTHUB_WECOM_GROUP_CHAT_IDS", process.stderr)
