"""Offline YAML parse checks. Run with python3.11; skip if PyYAML is absent."""

from pathlib import Path
import os
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    import yaml
except ModuleNotFoundError as exc:
    if exc.name != "yaml":
        raise
    yaml = None


ROOT = Path(__file__).resolve().parents[3]
FILES = (
    ROOT / "core/hermes_config.sample.yaml",
    Path(__file__).with_name("config.snippet.yaml"),
)


@unittest.skipIf(yaml is None, "PyYAML is not installed; YAML parsing was not verified")
class YamlParseCheck(unittest.TestCase):
    def test_sample_parses(self):
        self.assertIsInstance(yaml.safe_load(FILES[0].read_text(encoding="utf-8")), dict)

    def test_delegation_snippet_parses(self):
        self.assertIsInstance(yaml.safe_load(FILES[1].read_text(encoding="utf-8")), dict)


@unittest.skipIf(yaml is None, "PyYAML is not installed")
@unittest.skipUnless(
    os.environ.get("HERMES_DELEGATION_SOURCE_ROOT"),
    "Optional Hermes source smoke requires HERMES_DELEGATION_SOURCE_ROOT",
)
class HermesSourceSmoke(unittest.TestCase):
    def test_read_only_surface_and_thinking_wire_shape(self):
        """Exercise the actual resolver with unwanted servers present; no connections."""
        source = Path(os.environ["HERMES_DELEGATION_SOURCE_ROOT"]).expanduser().resolve()
        self.assertTrue((source / "tools/delegate_tool_toolsets.py").is_file())
        cfg = yaml.safe_load(FILES[1].read_text(encoding="utf-8"))
        cfg["mcp_servers"] = {
            name: {"command": "offline-placeholder"}
            for name in (
                "google-workspace-ro", "google-workspace-University-ro",
                "google-workspace", "assisthub-core",
            )
        }
        cfg["context"] = {"engine": "mimi_tavern"}

        def offline(*args, **kwargs):
            raise OSError("Network/server connections prohibited in this offline test")

        with tempfile.TemporaryDirectory(prefix="assisthub-deleg-check-") as task_home:
            with (
                patch.dict(os.environ, {"HERMES_HOME": task_home}),
                patch.object(sys, "path", [str(source), *sys.path]),
                patch.object(socket.socket, "connect", offline),
                patch.object(socket.socket, "connect_ex", offline),
                patch.object(socket, "getaddrinfo", offline),
            ):
                from hermes_cli.tools_config import _get_platform_tools
                from tools.delegate_tool_toolsets import _resolve_child_toolsets
                from hermes_constants import parse_reasoning_effort
                from providers import get_provider_profile

                expected = set(cfg["platform_toolsets"]["feishu"])
                actual = _get_platform_tools(cfg, "feishu")
                self.assertEqual(actual, expected)
                parent = SimpleNamespace(
                    enabled_toolsets=list(actual),
                    disabled_toolsets=cfg["agent"]["disabled_toolsets"],
                )
                child_enabled, _ = _resolve_child_toolsets(parent, None, "leaf")
                self.assertEqual(set(child_enabled), expected - {"delegation"})
                extra, top = get_provider_profile("deepseek").build_api_kwargs_extras(
                    reasoning_config=parse_reasoning_effort(cfg["delegation"]["reasoning_effort"]),
                    model=cfg["delegation"]["model"],
                )
                self.assertEqual(extra, {"thinking": {"type": "disabled"}})
                self.assertEqual(top, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
