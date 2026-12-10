"""P0 Contract Tests: Privacy Gateway, Overlapping Chunking, Strict Timeout Fail-Closed, SSE Restorer, HashSpanCache."""
from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import time
import unittest

from runtime.mimi_harness.contracts import AuthorityContext
from runtime.mimi_harness.privacy.detectors import (
    AstrlinkOnnxDetector,
    DetectedSpan,
    DetectorTimeoutError,
    ExplicitAssetAndRegexDetector,
    PfServeSubprocessDetector,
    decode_pf_serve_response,
    encode_pf_serve_request,
)
from runtime.mimi_harness.privacy.gateway import (
    PrivacyCoverageIncompleteError,
    PrivacyGateway,
    PrivacyPolicy,
    ScopedVault,
    chunk_text_overlapping,
)
from runtime.mimi_harness.privacy.span_cache import HashSpanCache


class TestPrivacyGateway(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.auth_a = AuthorityContext(
            principal="alice",
            profile="default",
            account="local",
            session_id="s1",
            scope="session:s1",
            authority_generation=1,
        )
        self.auth_b = AuthorityContext(
            principal="bob",
            profile="default",
            account="local",
            session_id="s2",
            scope="session:s2",
            authority_generation=1,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_stable_placeholders_and_scoped_vault_isolation(self) -> None:
        gw = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])
        r1 = gw.redact_text("Contact alice@secret.io and 13800138000", self.auth_a)
        r2 = gw.redact_text("Again alice@secret.io", self.auth_a)
        self.assertNotIn("alice@secret.io", r1.redacted_text)
        self.assertNotIn("13800138000", r1.redacted_text)
        # Same scope produces exact same placeholder (Prompt Cache stability)
        tok1 = [w for w in r1.redacted_text.split() if w.startswith("<<MIMIPII_EMAIL:")][0]
        tok2 = [w for w in r2.redacted_text.split() if w.startswith("<<MIMIPII_EMAIL:")][0]
        self.assertEqual(tok1, tok2)

        # Alice restores her token; Bob CANNOT restore Alice's token; revoked Alice CANNOT restore old gen
        self.assertEqual(gw.restore_text(f"Hi {tok1}", self.auth_a), "Hi alice@secret.io")
        self.assertEqual(gw.restore_text(f"Hi {tok1}", self.auth_b), f"Hi {tok1}")
        revoked_a = self.auth_a.with_revocation()
        self.assertEqual(gw.restore_text(f"Hi {tok1}", revoked_a), f"Hi {tok1}")

    def test_explicit_private_asset_and_watchlist_deterministic_blocking(self) -> None:
        det = ExplicitAssetAndRegexDetector(
            watchlist={"Project-Helios-Q4-Acquisition": "CONFIDENTIAL_PROJECT"},
            private_assets=("internal-board-deck-2026.pdf",),
        )
        gw = PrivacyGateway(detectors=[det])
        text = "Review Project-Helios-Q4-Acquisition in internal-board-deck-2026.pdf and [[MIMI_PRIVATE_ASSET:salary_sheet]]"
        res = gw.redact_text(text, self.auth_a)
        self.assertNotIn("Project-Helios-Q4-Acquisition", res.redacted_text)
        self.assertNotIn("internal-board-deck-2026.pdf", res.redacted_text)
        self.assertNotIn("salary_sheet", res.redacted_text)
        self.assertEqual(res.placeholder_count, 3)
        self.assertEqual(gw.restore_text(res.redacted_text, self.auth_a), text)

    def test_overlapping_chunking_and_cross_chunk_merge(self) -> None:
        # Place sensitive email squarely across chunk boundary
        prefix = "A" * 110 + " "
        secret = "boundary.secret@example.com"
        suffix = " " + "B" * 110
        text = prefix + secret + suffix
        chunks = chunk_text_overlapping(text, max_chars=128, overlap_chars=48)
        self.assertGreaterEqual(len(chunks), 2)

        gw = PrivacyGateway(
            detectors=[ExplicitAssetAndRegexDetector()],
            policies={"inference": PrivacyPolicy(scene="inference", max_chunk_chars_override=128, min_overlap_chars=48)},
        )
        res = gw.redact_text(text, self.auth_a)
        self.assertNotIn(secret, res.redacted_text)
        self.assertEqual(res.placeholder_count, 1)
        self.assertEqual(gw.restore_text(res.redacted_text, self.auth_a), text)

    def test_strict_coverage_fail_closed_on_timeout_fixes_magpie_gap(self) -> None:
        # Simulate slow local model exceeding timeout (Magpie masking.go used to degrade to regex-only!)
        def _slow_model(chunk: str, deadline: float | None) -> list[DetectedSpan]:
            raise DetectorTimeoutError("simulated_2s_timeout")

        det_regex = ExplicitAssetAndRegexDetector()
        det_slow = AstrlinkOnnxDetector(infer_fn=_slow_model, required=True)
        gw = PrivacyGateway(
            detectors=[det_regex, det_slow],
            policies={"inference": PrivacyPolicy(scene="inference", strict_coverage=True, timeout_seconds=1.0)},
        )
        with self.assertRaises(PrivacyCoverageIncompleteError):
            gw.redact_text("张三和李四讨论了内部收购计划", self.auth_a, scene="inference")

    def test_pf_serve_binary_protocol_with_cjk_utf8_offsets(self) -> None:
        text = "请把张三的手机号发给王五"
        # Compute UTF-8 byte offsets for "张三"
        b_start = len("请把".encode("utf-8"))
        b_end = len("请把张三".encode("utf-8"))
        req = encode_pf_serve_request([text])
        self.assertGreater(len(req), 8)

        # Craft exact pf-serve binary response: status=0, count=1, span(b_start, b_end, 0.98, "PERSON")
        label_b = b"PERSON"
        resp = (
            struct.pack("<I", 0)
            + struct.pack("<I", 1)
            + struct.pack("<iifB", b_start, b_end, 0.98, len(label_b))
            + label_b
        )
        decoded = decode_pf_serve_response(resp, [text])
        self.assertEqual(len(decoded[0]), 1)
        sp = decoded[0][0]
        self.assertEqual(text[sp.start : sp.end], "张三")
        self.assertEqual(sp.label, "PERSON")

        pf_det = PfServeSubprocessDetector(transport_fn=lambda req_b, dl: resp)
        gw = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector(), pf_det])
        res = gw.redact_text(text, self.auth_a)
        self.assertNotIn("张三", res.redacted_text)
        self.assertEqual(gw.restore_text(res.redacted_text, self.auth_a), text)

    def test_stream_restorer_cross_chunk_mimi_ui_escaping_and_interruption(self) -> None:
        vault = ScopedVault(b"vault-secret-32-bytes-test-key!!")
        # Sensitive value containing quotes & angle brackets that would break mimi-ui attributes
        dangerous_name = 'ACME "Alpha" <Corp> & Co'
        token = vault.tokenize(self.auth_a, "PRIVATE_ASSET", dangerous_name)

        gw = PrivacyGateway(vault=vault)
        restorer = gw.create_stream_restorer(self.auth_a)

        stream_text = (
            f"Plain text: {token}\n"
            f"```mimi-ui\n"
            f'<Card title="{token}">\n'
            f"  <Text>{token}</Text>\n"
            f"</Card>\n"
            f"```\n"
        )
        # Feed 3 characters at a time so tokens split arbitrarily across chunks!
        chunks_out: list[str] = []
        for i in range(0, len(stream_text), 3):
            chunks_out.append(restorer.feed(stream_text[i : i + 3]))
        flushed = restorer.flush(upstream_interrupted=False)
        full = "".join(chunks_out) + flushed["text"]

        self.assertFalse(flushed["interrupted"])
        self.assertEqual(flushed["restored_count"], 3)
        # Outside attribute -> raw value restored
        self.assertIn(f"Plain text: {dangerous_name}", full)
        # Inside mimi-ui attribute -> HTML-attribute escaped so markup cannot break!
        self.assertIn('title="ACME &quot;Alpha&quot; &lt;Corp&gt; &amp; Co"', full)
        # Inside tag body (not attribute) -> readable text
        self.assertIn(f"<Text>{dangerous_name}</Text>", full)

        # Upstream interruption preserved honestly
        r_drop = gw.create_stream_restorer(self.auth_a)
        r_drop.feed("partial <<MIMIPII_EMAIL:123")
        drop_flush = r_drop.flush(upstream_interrupted=True)
        self.assertTrue(drop_flush["interrupted"])
        self.assertIn("<<MIMIPII_EMAIL:123", drop_flush["text"])

    def test_hash_span_cache_never_persists_raw_text(self) -> None:
        cache_path = self.root / "spans.sqlite3"
        cache = HashSpanCache(cache_path)
        gw = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()], span_cache=cache)
        secret_email = "topsecret.founder@hidden-corp.io"
        r1 = gw.redact_text(f"Reach {secret_email} now", self.auth_a)
        r2 = gw.redact_text(f"Reach {secret_email} now", self.auth_a)
        self.assertEqual(r1.cache_hits, 0)
        self.assertEqual(r2.cache_hits, 1)
        cache.close()

        raw_db_bytes = cache_path.read_bytes()
        self.assertNotIn(b"topsecret.founder", raw_db_bytes)
        self.assertNotIn(b"hidden-corp.io", raw_db_bytes)


if __name__ == "__main__":
    unittest.main()
