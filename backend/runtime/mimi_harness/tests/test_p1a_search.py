"""P1-A Search Runtime Tests: Tantivy Rust CJK BM25, Public/Private Isolation, Warcio CC Ingest, 3-Way Fusion."""
from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest

from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from runtime.mimi_harness.authority import ExternalEgressPrivacyError
from runtime.mimi_harness.context_tracker import ContextTracker
from runtime.mimi_harness.contracts import AuthorityContext, ToolCall
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry
from runtime.mimi_harness.privacy.detectors import ExplicitAssetAndRegexDetector
from runtime.mimi_harness.privacy.gateway import PrivacyGateway
from runtime.mimi_harness.search.cc_ingest import CommonCrawlIngestor
from runtime.mimi_harness.search.crawler import MimiWebCrawler
from runtime.mimi_harness.search.index import IsolatedSearchIndexes, SearchDocument, TantivyCJKIndex
from runtime.mimi_harness.search.providers import RssAtomFeedProvider, SitemapDiscoveryProvider
from runtime.mimi_harness.search.runtime import SearchRuntime, mount_search_tools


def _build_test_warc(records: list[tuple[str, str]]) -> io.BytesIO:
    buf = io.BytesIO()
    writer = WARCWriter(buf, gzip=False)
    for url, html in records:
        payload = html.encode("utf-8")
        http_headers = StatusAndHeaders("200 OK", [("Content-Type", "text/html; charset=utf-8")], protocol="HTTP/1.1")
        rec = writer.create_warc_record(url, "response", payload=io.BytesIO(payload), http_headers=http_headers)
        try:
            writer.write_record(rec)
        finally:
            if getattr(rec, "raw_stream", None) is not None:
                rec.raw_stream.close()
    buf.seek(0)
    return buf


class TestP1ASearchRuntime(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.auth_alice = AuthorityContext("alice", "default", "local", "s1", "session:s1", grants=frozenset({"read"}))
        self.auth_bob = AuthorityContext("bob", "default", "local", "s2", "session:s2", grants=frozenset({"read"}))

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_tantivy_rust_cjk_bm25_and_strict_public_private_isolation(self) -> None:
        indexes = IsolatedSearchIndexes(self.root / "indexes")
        self.assertEqual(indexes.public_index.engine, "tantivy_rust")

        indexes.index_public([
            SearchDocument(
                doc_id="pub_1",
                url="https://docs.example.org/pragmatics",
                title="语用学与自然语言执行系统",
                body="秘秘统一内核强调以发生依据与语用效力判断语言行为，支持 Tantivy 中文全文检索。",
                domain="docs.example.org",
            ),
            SearchDocument(
                doc_id="pub_2",
                url="https://docs.example.org/japanese",
                title="日本語の検索エンジン設計",
                body="全文検索と形態素あるいはバイグラム分割による高精度リコール。",
                domain="docs.example.org",
            ),
        ])
        indexes.index_private(
            self.auth_alice,
            [
                SearchDocument(
                    doc_id="priv_alice_1",
                    url="file:///private/alice-roadmap.md",
                    title="Alice 内部架构路线图",
                    body="秘秘统一内核的 Alice 私人笔记：绝密代号极光计划。",
                    source="private_notes",
                )
            ],
        )

        # CJK Chinese query finds public + Alice's private doc for Alice
        alice_hits = indexes.search("秘秘统一内核 极光计划", self.auth_alice)
        self.assertTrue(any(h.doc_id == "priv_alice_1" for h in alice_hits))
        self.assertTrue(any(h.doc_id == "pub_1" for h in alice_hits))

        # Bob NEVER sees Alice's private index (strict physical partition isolation!)
        bob_hits = indexes.search("秘秘统一内核 极光计划", self.auth_bob)
        self.assertFalse(any(h.doc_id == "priv_alice_1" for h in bob_hits))
        self.assertTrue(any(h.doc_id == "pub_1" for h in bob_hits))

        # Japanese query hits Japanese doc
        ja_hits = indexes.search("全文検索 バイグラム", self.auth_bob)
        self.assertTrue(any(h.doc_id == "pub_2" for h in ja_hits))

    def test_warcio_common_crawl_ingestion_domain_filter_and_budget_cap(self) -> None:
        pub_idx = TantivyCJKIndex(self.root / "cc_pub")
        warc_buf = _build_test_warc([
            ("https://arxiv.org/abs/2611.00001", "<html><head><title>Pragmatic Harness Paper</title></head><body><p>Deterministic L1 verification for agent harnesses.</p></body></html>"),
            ("https://spam.invalid/ad", "<html><head><title>Spam</title></head><body><p>Should be skipped by domain filter.</p></body></html>"),
            ("https://arxiv.org/abs/2611.00002", "<html><head><title>Huge Doc</title></head><body><p>" + ("X" * 5000) + "</p></body></html>"),
        ])
        ingestor = CommonCrawlIngestor(
            pub_idx,
            allowed_domains=("arxiv.org",),
            max_corpus_bytes=1024,  # Small test cap verifying budget enforcement
        )
        stats = ingestor.ingest_warc_stream(warc_buf)
        self.assertTrue(stats.used_warcio)
        self.assertEqual(stats.skipped_domain, 1)
        self.assertEqual(stats.documents_indexed, 1)
        self.assertTrue(stats.budget_reached)

        hits = pub_idx.search("Deterministic L1 verification")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].url, "https://arxiv.org/abs/2611.00001")

    def test_three_way_parallel_fusion_evidence_pool_and_egress_privacy(self) -> None:
        indexes = IsolatedSearchIndexes(self.root / "threeway")
        indexes.index_public([
            SearchDocument(
                doc_id="idx_1",
                url="https://docs.python.org/tantivy-guide",
                title="Tantivy Guide",
                body="Autonomous Rust BM25 search index for local corpora.",
            )
        ])

        rss_xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel>
          <item>
            <title>Tantivy Release Notes 2026</title>
            <link>https://releases.example.org/tantivy-2026</link>
            <description>Fast Rust BM25 indexing and CJK retrieval benchmark.</description>
          </item>
        </channel></rss>"""

        sitemap_xml = """<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://blog.example.org/tantivy-bm25-deep-dive</loc></url>
        </urlset>"""

        def _fake_crawl(url: str) -> tuple[int, str, str]:
            return (200, "text/html", "<html><head><title>Tantivy Deep Dive</title></head><body>Live discovered article about Tantivy BM25 ranking.</body></html>")

        runtime = SearchRuntime(
            indexes=indexes,
            vertical_providers=[RssAtomFeedProvider("official_rss", ["https://releases.example.org/rss"], fetch_fn=lambda u: rss_xml)],
            discovery_providers=[SitemapDiscoveryProvider(["https://blog.example.org/sitemap.xml"], fetch_fn=lambda u: sitemap_xml)],
            crawler=MimiWebCrawler(http_fetch=_fake_crawl),
        )
        tracker = ContextTracker()
        registry = ToolRegistry()
        mount_search_tools(registry, runtime, tracker, speculative_prefetch=False)

        privacy = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])
        executor = ToolExecutor(registry, privacy_gateway=privacy)

        # Clean query executes 3-way parallel fusion & populates Evidence Pool
        res = executor.execute(ToolCall("c1", "search_query", {"query": "Tantivy BM25"}), self.auth_alice)
        self.assertEqual(res.status, "succeeded")
        self.assertEqual(res.output["source_counts"]["autonomous_index"], 1)
        self.assertEqual(res.output["source_counts"]["vertical"], 1)
        self.assertEqual(res.output["source_counts"]["live_discovery"], 1)
        self.assertEqual(len(res.output["hits"]), 3)

        # Explicit re-read works even after auto-injection
        first_ref = res.output["evidence_refs"][0]
        tracker.select_for_auto_inject()
        self.assertEqual(tracker.select_for_auto_inject(), [])  # auto-inject deduplicates
        read_res = executor.execute(ToolCall("c2", "evidence_read", {"ref": first_ref, "start": 0, "end": 40}), self.auth_alice)
        self.assertEqual(read_res.status, "succeeded")
        self.assertEqual(read_res.output["re_read_count"], 1)

        # Privacy placeholder in external search_query is BLOCKED (EgressScope.EXTERNAL_NETWORK)
        red = privacy.redact_text("search alice@secret.io", self.auth_alice)
        with self.assertRaises(ExternalEgressPrivacyError):
            executor.execute(ToolCall("c3", "search_query", {"query": red.redacted_text}), self.auth_alice)


if __name__ == "__main__":
    unittest.main()
