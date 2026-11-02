"""Cross-language proof that adapters/spool-node/spool.mjs's contentHash()
matches assisthub_core.contracts.content_hash() exactly.

This test IS the fixture generator: it computes expected hashes with the
real Python function and writes them to
adapters/spool-node/fixtures/hash_fixture.json, then (if `node` is on PATH)
runs adapters/spool-node/test_hash_fixture.mjs as a subprocess to check the
Node implementation against that same fixture. If node is unavailable the
node-side check is skipped cleanly -- the fixture is still (re)generated so
it stays in sync with contracts.py.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from assisthub_core import contracts as c

SPOOL_NODE_DIR = Path(__file__).resolve().parents[1] / "spool-node"
FIXTURE_PATH = SPOOL_NODE_DIR / "fixtures" / "hash_fixture.json"
NODE_TEST_SCRIPT = SPOOL_NODE_DIR / "test_hash_fixture.mjs"

# Deliberately ASCII-keyed, JSON-safe payloads: floats/unicode formatting
# quirks between Python's json.dumps and JS's JSON.stringify are a real risk
# for exotic values, so fixtures stick to values both serialize identically.
FIXTURE_PAYLOADS = [
    {},
    {"a": 1, "b": 2},
    {"b": 2, "a": 1},  # same as above after key sort -> same hash
    {"z": "hello world", "a": [1, 2, 3], "nested": {"x": True, "y": None}},
    {"unicode": "héllo θ 中文", "emoji": "\U0001f680"},
    {"num": 3.14159, "neg": -1, "flag": False},
    {"deep": {"list": [{"k": "v"}, {"k2": [1, 2, {"k3": None}]}]}},
    {"empty_list": [], "empty_obj": {}},
]


class HashFixtureTest(unittest.TestCase):
    def test_fixture_matches_contracts_content_hash(self):
        fixture = [{"payload": p, "expected_hash": c.content_hash(p)} for p in FIXTURE_PAYLOADS]
        FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE_PATH.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
        # Internal consistency: content_hash is deterministic regardless of
        # key order (the "b before a" case above proves canonicalisation).
        self.assertEqual(fixture[1]["expected_hash"], fixture[2]["expected_hash"])

    def test_node_spool_content_hash_matches_python(self):
        # test_fixture_matches_contracts_content_hash must run first to
        # (re)generate the fixture from the current contracts.py; unittest
        # runs test methods alphabetically within a class, and
        # "test_fixture_..." < "test_node_..." so that ordering holds.
        if shutil.which("node") is None:
            self.skipTest("node not available on PATH")
        self.assertTrue(FIXTURE_PATH.exists(), "fixture must be generated before the node check runs")
        result = subprocess.run(
            ["node", str(NODE_TEST_SCRIPT)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(
            result.returncode, 0,
            "node hash fixture check failed:\nstdout=%s\nstderr=%s" % (result.stdout, result.stderr),
        )


if __name__ == "__main__":
    unittest.main()
