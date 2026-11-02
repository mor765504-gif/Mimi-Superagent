"""Programmatic guard: every ASSISTHUB_* env var read by code is a registered config key."""
import re
import unittest
from pathlib import Path

from assisthub_core.contracts import CONFIG_KEYS

ROOTS = [Path(__file__).resolve().parents[1] / "assisthub_core",
         Path(__file__).resolve().parents[2] / "adapters"]
PATTERN = re.compile(r"""["'](ASSISTHUB_[A-Z0-9_]+)["']""")


class ConfigKeysRegisteredTest(unittest.TestCase):
    def test_no_unregistered_config_keys(self):
        used = set()
        for root in ROOTS:
            for f in list(root.rglob("*.py")) + list(root.rglob("*.mjs")) if root.exists() else []:
                used |= set(PATTERN.findall(f.read_text(encoding="utf-8")))
        self.assertEqual(sorted(used - set(CONFIG_KEYS)), [],
                         "register new config keys in contracts.CONFIG_KEYS (controller decision)")


if __name__ == "__main__":
    unittest.main()
