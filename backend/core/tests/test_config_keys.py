"""Programmatic guard: every ASSISTHUB_* env var read by production code is a registered config key."""
import re
import tempfile
import unittest
from pathlib import Path

from assisthub_core.contracts import CONFIG_KEYS

ROOTS = [Path(__file__).resolve().parents[1] / "assisthub_core",
         Path(__file__).resolve().parents[2] / "adapters"]
PATTERN = re.compile(r"""["'](ASSISTHUB_[A-Z0-9_]+)["']""")
EXCLUDED_DIR_PARTS = frozenset({"tests", "__pycache__", "node_modules"})


def iter_production_source_files(roots=ROOTS):
    for root in roots:
        if not root.exists():
            continue
        candidates = sorted(list(root.rglob("*.py")) + list(root.rglob("*.mjs")))
        for f in candidates:
            rel_parts = f.relative_to(root).parts[:-1]
            if any(part in EXCLUDED_DIR_PARTS for part in rel_parts):
                continue
            yield f


def scan_used_config_keys(roots=ROOTS):
    used = set()
    for f in iter_production_source_files(roots):
        used |= set(PATTERN.findall(f.read_text(encoding="utf-8")))
    return used


class ConfigKeysRegisteredTest(unittest.TestCase):
    def test_no_unregistered_config_keys(self):
        used = scan_used_config_keys()
        self.assertIn("ASSISTHUB_SEARCH_MEDIA_TOOLS", CONFIG_KEYS)
        self.assertEqual(sorted(used - set(CONFIG_KEYS)), [],
                         "register new config keys in contracts.CONFIG_KEYS (controller decision)")

    def test_excludes_tests_fixtures_while_scanning_production_files(self):
        with tempfile.TemporaryDirectory(prefix="cfg-keys-scan-") as tmp:
            adapters_root = Path(tmp) / "adapters"
            prod_file = adapters_root / "sample_adapter" / "server.py"
            test_fixture = adapters_root / "sample_adapter" / "tests" / "fixture_env.py"
            prod_file.parent.mkdir(parents=True)
            test_fixture.parent.mkdir(parents=True)
            prod_file.write_text('val = os.environ.get("ASSISTHUB_SEARCH_MEDIA_TOOLS")\n', encoding="utf-8")
            test_fixture.write_text('canary = "ASSISTHUB_" + "SYNTHETIC_FIXTURE"\n'
                                    'raw = os.environ.get("ASSISTHUB_SPOOL_DIR")\n', encoding="utf-8")
            # Even a literal ASSISTHUB_* inside adapters/**/tests/ must be excluded from production scan.
            (adapters_root / "sample_adapter" / "tests" / "test_canary.py").write_text(
                'TEST_ONLY = "' + "ASSISTHUB" + '_TEST_FIXTURE_ONLY"\n',
                encoding="utf-8",
            )
            scanned = scan_used_config_keys([adapters_root])
            self.assertEqual(scanned, {"ASSISTHUB_SEARCH_MEDIA_TOOLS"})


if __name__ == "__main__":
    unittest.main()
