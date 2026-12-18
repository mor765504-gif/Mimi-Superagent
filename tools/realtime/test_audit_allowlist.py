"""Keep the Swift audit producer and Python audit reader allowlists aligned.

Both sides fail closed: an unknown event kind or tag is silently dropped. That
protects privacy but turns a one-sided edit into missing evidence. This test
compares the source definitions directly, without requiring a Swift build.
"""

from pathlib import Path
import re
import unittest

from . import native_trials


ROOT = Path(__file__).resolve().parents[2]
AUDIT_SOURCE = ROOT / "mac" / "Realtime" / "SessionAudit.swift"


def swift_strings(text):
    return re.findall(r'"([^"\\]+)"', text)


def parse_swift_allowlists(source):
    kinds_match = re.search(
        r"private static let kinds: Set<String> = \[(.*?)\n    \]",
        source,
        re.S,
    )
    tags_match = re.search(
        r"private static let tags: \[String:Set<String>\] = \[(.*?)\n    \]",
        source,
        re.S,
    )
    if not kinds_match or not tags_match:
        raise AssertionError("SessionAudit allowlists were not found")
    kinds = set(swift_strings(kinds_match.group(1)))
    tags = {}
    for key, values in re.findall(r'"([a-z_]+)"\s*:\s*\[(.*?)\]', tags_match.group(1), re.S):
        tags[key] = set(swift_strings(values))
    return kinds, tags


class AuditAllowlistTests(unittest.TestCase):
    def test_swift_and_python_allowlists_match(self):
        kinds, tags = parse_swift_allowlists(AUDIT_SOURCE.read_text(encoding="utf-8"))
        self.assertEqual(kinds, set(native_trials.AUDIT_KINDS))
        self.assertEqual(set(tags), set(native_trials.AUDIT_TAGS))
        for key in sorted(tags):
            self.assertEqual(tags[key], set(native_trials.AUDIT_TAGS[key]), key)

    def test_binding_diagnostics_and_input_failure_are_exported(self):
        _, tags = parse_swift_allowlists(AUDIT_SOURCE.read_text(encoding="utf-8"))
        self.assertIn("binding_reason", tags)
        self.assertIn("input_failure", tags)
        self.assertIn("window_occluded", tags["input_failure"])
        self.assertIn("source_stale", tags["input_failure"])
        self.assertIn("filtered_area", tags["binding_reason"])
        self.assertIn("review_rejected", native_trials.AUDIT_KINDS)
        self.assertIn("shape", tags["reason"])
        for reason in ("manual", "closed", "replaced", "inactive", "start_failed", "asr_failed"):
            self.assertIn(reason, tags["reason"])


if __name__ == "__main__":
    unittest.main()
