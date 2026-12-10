"""Way 2 (Vertical API / RSS / Scholar / Code) & Way 3 (Pluggable Live URL Discovery).

Explicitly avoids making SearXNG or DDGS a required dependency.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Callable, Optional, Protocol, Sequence
import xml.etree.ElementTree as ET

from .cjk import tokenize_cjk_mixed
from .index import SearchHit


class VerticalProvider(Protocol):
    name: str

    def search(self, query: str, *, limit: int = 5) -> list[SearchHit]:
        ...


class UrlDiscoveryProvider(Protocol):
    name: str

    def discover(self, query: str, *, limit: int = 5) -> list[str]:
        ...


def parse_rss_or_atom(xml_text: str, *, source_name: str = "rss") -> list[dict[str, str]]:
    """Parse RSS 2.0 or Atom XML feeds cleanly without external XML libraries."""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    items: list[dict[str, str]] = []

    # RSS 2.0 <channel><item>
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = (item.findtext("description") or "").strip()
        if title or link:
            items.append({"title": title, "url": link, "summary": desc, "source": source_name})

    # Atom <entry> (handles namespaced & unnamespaced)
    for elem in root.iter():
        if elem.tag.endswith("}entry") or elem.tag == "entry":
            title = ""
            link = ""
            summary = ""
            for child in elem:
                tag = child.tag.split("}")[-1]
                if tag == "title" and child.text:
                    title = child.text.strip()
                elif tag == "link":
                    href = child.attrib.get("href") or (child.text or "").strip()
                    if href and not link:
                        link = href.strip()
                elif tag in ("summary", "content") and child.text:
                    summary = child.text.strip()
            if title or link:
                items.append({"title": title, "url": link, "summary": summary, "source": source_name})
    return items


def parse_sitemap_xml(xml_text: str) -> list[str]:
    """Extract <loc> URLs from a standard XML sitemap."""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    urls: list[str] = []
    for elem in root.iter():
        if (elem.tag.endswith("}loc") or elem.tag == "loc") and elem.text:
            u = elem.text.strip()
            if u.startswith(("http://", "https://")):
                urls.append(u)
    return urls


class RssAtomFeedProvider:
    """Way 2 vertical provider searching curated RSS/Atom feeds (official blogs, arXiv, release feeds)."""

    def __init__(
        self,
        name: str,
        feed_urls: Sequence[str],
        *,
        fetch_fn: Optional[Callable[[str], str]] = None,
    ) -> None:
        self.name = name
        self.feed_urls = tuple(feed_urls)
        self._fetch_fn = fetch_fn

    def _fetch(self, url: str) -> str:
        if self._fetch_fn is not None:
            return self._fetch_fn(url)
        import httpx

        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return resp.text

    def search(self, query: str, *, limit: int = 5) -> list[SearchHit]:
        q_tokens = set(tokenize_cjk_mixed(query))
        if not q_tokens:
            return []
        scored: list[SearchHit] = []
        for feed_url in self.feed_urls:
            try:
                xml_text = self._fetch(feed_url)
                entries = parse_rss_or_atom(xml_text, source_name=self.name)
            except Exception:
                continue
            for entry in entries:
                haystack = set(tokenize_cjk_mixed(entry["title"] + " " + entry["summary"]))
                overlap = len(q_tokens & haystack)
                if overlap == 0:
                    continue
                score = overlap / max(1, len(q_tokens))
                doc_id = "vert_" + hashlib.sha256(entry["url"].encode("utf-8")).hexdigest()[:12]
                scored.append(
                    SearchHit(
                        doc_id=doc_id,
                        url=entry["url"],
                        title=entry["title"],
                        snippet=entry["summary"][:240],
                        score=round(score, 4),
                        source=self.name,
                        index_scope="vertical",
                        body=entry["summary"],
                    )
                )
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:limit]


class SitemapDiscoveryProvider:
    """Way 3 live URL discovery via official sitemaps & seed link matching (zero SearXNG/DDGS dependency)."""

    def __init__(
        self,
        sitemap_urls: Sequence[str],
        *,
        name: str = "sitemap_discovery",
        fetch_fn: Optional[Callable[[str], str]] = None,
    ) -> None:
        self.name = name
        self.sitemap_urls = tuple(sitemap_urls)
        self._fetch_fn = fetch_fn

    def _fetch(self, url: str) -> str:
        if self._fetch_fn is not None:
            return self._fetch_fn(url)
        import httpx

        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return resp.text

    def discover(self, query: str, *, limit: int = 5) -> list[str]:
        q_tokens = set(tokenize_cjk_mixed(query))
        if not q_tokens:
            return []
        candidates: list[tuple[int, str]] = []
        for sm_url in self.sitemap_urls:
            try:
                xml_text = self._fetch(sm_url)
                urls = parse_sitemap_xml(xml_text)
            except Exception:
                continue
            for u in urls:
                u_tokens = set(tokenize_cjk_mixed(u))
                score = len(q_tokens & u_tokens)
                if score > 0:
                    candidates.append((score, u))
        candidates.sort(key=lambda x: x[0], reverse=True)
        return [u for _, u in candidates[:limit]]


@dataclass
class CallableDiscoveryProvider:
    """Optional pluggable external URL discovery adapter (never mandatory)."""

    name: str
    discover_fn: Callable[[str, int], list[str]]

    def discover(self, query: str, *, limit: int = 5) -> list[str]:
        return list(self.discover_fn(query, limit))[:limit]
