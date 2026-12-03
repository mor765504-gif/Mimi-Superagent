"""Unit tests for English street address redaction and ST-C1/ST-A1 false-positive prevention."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import unittest

_REPO_ROOT = Path(__file__).resolve().parents[4]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.hermes.privacy_gateway.adapters import (  # noqa: E402
    build_bilingual_detector,
    build_detector,
    build_presidio_analyzer,
)
from deploy.hermes.privacy_gateway.seam01 import MimiPrivacyHook  # noqa: E402


class TestEnglishAddressRedaction(unittest.TestCase):
    def setUp(self):
        self.detector = build_bilingual_detector(strict_cn_id_checksum=True)
        self.hook = MimiPrivacyHook(detect=self.detector)
        self.scope = {
            "principal": "owner",
            "profile": "default",
            "account": "acct-addr",
            "lineage": "turn-addr",
            "auth_generation": "1",
        }

    def test_negative_st_c1_st_a1_and_code_identifiers_not_redacted(self):
        negative_samples = (
            "array of 3 objects ST-C1, ST-C2, ST-C3",
            "3 subtasks ST-A1/ST-A2/ST-A3",
            '{"id": "ST-C1", "count": 3, "items": ["ST-C1", "ST-C2", "ST-C3"]}',
            '"id": "ST-C1"',
            "Phase 3 Objects ST-C1 and ST-C2",
            "3 OBJECTS ST-C1, ST-C2",
            "3 SUBTASKS ST-A1/ST-A2/ST-A3",
            "3 Objects St-C1",
            "3 items in place and 2 steps on the way",
            "10 files on drive, 5 steps pl-1, 2 items dr-2, 4 modules ct-9, 10 files rd-01",
            "3 Files St.py",
            "3 ITEMS ST-N1 and ST-E",
            "count: 3\nMain St",
        )
        for text in negative_samples:
            hits = asyncio.run(self.detector(text))
            addr_hits = [(h.label, text[h.start:h.end]) for h in hits if h.label == "ADDRESS"]
            self.assertEqual(addr_hits, [], f"Unexpected ADDRESS hit for {text!r}: {addr_hits}")

            redacted, _ctx = self.hook.redact_request(
                {"messages": [{"role": "user", "content": text}]},
                scope=self.scope,
            )
            self.assertEqual(
                redacted["messages"][0]["content"],
                text,
                f"Text was unexpectedly redacted: {text!r} -> {redacted['messages'][0]['content']!r}",
            )

    def test_positive_real_english_and_hyphenated_street_addresses_redacted(self):
        positive_cases = (
            ("456 Saint-Germain St", "456 Saint-Germain St"),
            ("789 St-Laurent Blvd", "789 St-Laurent Blvd"),
            ("100 King St-North", "100 King St-North"),
            ("100 King St-North, Apt 2", "100 King St-North, Apt 2"),
            ("100 KING ST-NORTH", "100 KING ST-NORTH"),
            ("123 Main St, Apt 4B", "123 Main St, Apt 4B"),
            ("42 Baker Street", "42 Baker Street"),
            ("1500 Market Ave Suite 200", "1500 Market Ave Suite 200"),
            ("88 West-Side Rd", "88 West-Side Rd"),
            ("123 Oak Street.", "123 Oak Street"),
            ("1600 Pennsylvania Ave.", "1600 Pennsylvania Ave"),
            ("55 Fifth Ave #12A", "55 Fifth Ave #12A"),
            ("1234 N. Main St.", "1234 N. Main St"),
            ("99 St-Denis St", "99 St-Denis St"),
            ("200 5th Ave", "200 5th Ave"),
            ("12 3rd St, Suite 400", "12 3rd St, Suite 400"),
            ("123 MAIN ST", "123 MAIN ST"),
            ("456 SAINT-GERMAIN ST", "456 SAINT-GERMAIN ST"),
            ("200 Martin Luther King Jr. Blvd", "200 Martin Luther King Jr. Blvd"),
            ("123 O'Connor Rd", "123 O'Connor Rd"),
        )
        for sample, expected_core in positive_cases:
            prompt = f"Deliver parcel to {sample} before 5pm."
            hits = asyncio.run(self.detector(prompt))
            addr_spans = [prompt[h.start:h.end] for h in hits if h.label == "ADDRESS"]
            self.assertTrue(
                any(expected_core in span for span in addr_spans),
                f"Expected ADDRESS hit containing {expected_core!r} in {prompt!r}, got {addr_spans!r}",
            )

            redacted, ctx = self.hook.redact_request(
                {"messages": [{"role": "user", "content": prompt}]},
                scope=self.scope,
            )
            wire = redacted["messages"][0]["content"]
            self.assertNotIn(expected_core, wire, f"Raw address leaked in wire: {wire!r}")
            self.assertIn("<<MIMIPII_ADDRESS:", wire)
            self.assertEqual(self.hook.restore_response(wire, ctx), prompt)

    def test_mixed_st_c1_and_real_address_redacts_only_real_address(self):
        text = "Process 3 objects ST-C1, ST-C2, ST-C3 and ship to 456 Saint-Germain St and 100 King St-North."
        redacted, ctx = self.hook.redact_request(
            {"messages": [{"role": "user", "content": text}]},
            scope=self.scope,
        )
        wire = redacted["messages"][0]["content"]
        self.assertIn("3 objects ST-C1, ST-C2, ST-C3", wire)
        self.assertNotIn("456 Saint-Germain St", wire)
        self.assertNotIn("100 King St-North", wire)
        self.assertEqual(self.hook.restore_response(wire, ctx), text)

    def test_non_english_analyzer_clones_case_sensitive_address_recognizer(self):
        analyzer = build_presidio_analyzer(language="zh")
        detector = build_detector(analyzer=analyzer, language="zh")
        neg = asyncio.run(detector("array of 3 objects ST-C1, ST-C2, ST-C3"))
        self.assertEqual([h for h in neg if h.label == "ADDRESS"], [])
        pos = asyncio.run(detector("Address: 456 Saint-Germain St and 100 King St-North"))
        spans = ["Address: 456 Saint-Germain St and 100 King St-North"[h.start:h.end] for h in pos if h.label == "ADDRESS"]
        self.assertIn("456 Saint-Germain St", spans)
        self.assertIn("100 King St-North", spans)


if __name__ == "__main__":
    unittest.main()
