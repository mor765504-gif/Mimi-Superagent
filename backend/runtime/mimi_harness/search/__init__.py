"""P1-A Three-Way Autonomous Search Runtime for Mimi Unified Harness.

Locked Architecture:
1. Autonomous Index: Tantivy-py Rust BM25 with CJK tokenization + strict physical
   public/private index isolation + Common Crawl URL Index & Warcio ingestion (10 GB budget).
2. Vertical Retrieval: Official API / RSS / ArXiv / Code providers.
3. Live URL Discovery: Pluggable UrlDiscoveryProvider (Sitemap/RSS/Link-following/optional
   external discovery — never making SearXNG/DDGS mandatory).

All crawling, text extraction, fusion, ranking, and Evidence Pool / ContextTracker
accounting remain owned by Mimi.
"""
from __future__ import annotations

from .cc_ingest import CommonCrawlIngestor, CorpusBudgetExceededError, extract_html_main_text
from .cjk import cjk_tokenize_to_whitespace
from .crawler import CrawledPage, MimiWebCrawler
from .index import IsolatedSearchIndexes, SearchDocument, SearchHit, TantivyCJKIndex
from .providers import (
    RssAtomFeedProvider,
    SitemapDiscoveryProvider,
    UrlDiscoveryProvider,
    VerticalProvider,
    parse_rss_or_atom,
    parse_sitemap_xml,
)
from .runtime import SearchRuntime, mount_search_tools

__all__ = [
    "CommonCrawlIngestor",
    "CorpusBudgetExceededError",
    "CrawledPage",
    "IsolatedSearchIndexes",
    "MimiWebCrawler",
    "RssAtomFeedProvider",
    "SearchDocument",
    "SearchHit",
    "SearchRuntime",
    "SitemapDiscoveryProvider",
    "TantivyCJKIndex",
    "UrlDiscoveryProvider",
    "VerticalProvider",
    "cjk_tokenize_to_whitespace",
    "extract_html_main_text",
    "mount_search_tools",
    "parse_rss_or_atom",
    "parse_sitemap_xml",
]
