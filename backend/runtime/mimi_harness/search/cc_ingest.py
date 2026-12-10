"""Common Crawl Columnar URL Index Filter + Warcio WARC Ingestion Pipeline.

Locked boundary:
- Default initial corpus budget = 10 GB (`DEFAULT_CORPUS_BUDGET_BYTES`).
- Filters target domains via Common Crawl URL Index (Parquet/DuckDB when available
  or CDX/JSONL index files), then streams WARC payloads with `warcio.ArchiveIterator`.
- Extracts main text, deduplicates by canonical content SHA-256, and indexes ONLY
  into the public TantivyCJKIndex.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
from typing import BinaryIO, Iterable, Optional, Sequence
from urllib.parse import urlsplit

from .index import SearchDocument, TantivyCJKIndex

DEFAULT_CORPUS_BUDGET_BYTES = 10 * 1024 * 1024 * 1024  # 10 GB initial budget


class CorpusBudgetExceededError(RuntimeError):
    """Raised or recorded when WARC ingestion reaches the configured byte budget."""


class _MainTextExtractor(HTMLParser):
    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "nav", "footer"})

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        cleaned = data.strip()
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        else:
            self.text_parts.append(cleaned)


def extract_html_main_text(html_bytes_or_str: bytes | str) -> tuple[str, str]:
    """Return (title, main_text) from raw HTML with scripts/styles stripped."""
    if isinstance(html_bytes_or_str, bytes):
        text = html_bytes_or_str.decode("utf-8", errors="replace")
    else:
        text = html_bytes_or_str
    parser = _MainTextExtractor()
    parser.feed(text)
    parser.close()
    title = re.sub(r"\s+", " ", " ".join(parser.title_parts)).strip()
    body = re.sub(r"\s+", " ", " ".join(parser.text_parts)).strip()
    return title, body


@dataclass(frozen=True)
class IngestStats:
    records_seen: int
    documents_indexed: int
    bytes_indexed: int
    skipped_domain: int
    skipped_duplicate: int
    budget_reached: bool
    used_warcio: bool


class CommonCrawlIngestor:
    """Streams Common Crawl URL Index records & WARC archives into a public TantivyCJKIndex."""

    def __init__(
        self,
        target_index: TantivyCJKIndex,
        *,
        allowed_domains: Sequence[str] = (),
        max_corpus_bytes: int = DEFAULT_CORPUS_BUDGET_BYTES,
    ) -> None:
        self.target_index = target_index
        self.allowed_domains = tuple(d.lower().lstrip(".") for d in allowed_domains if d.strip())
        self.max_corpus_bytes = max(1, int(max_corpus_bytes))
        self._seen_hashes: set[str] = set()
        self._bytes_used = 0

    def _domain_allowed(self, url: str) -> bool:
        if not self.allowed_domains:
            return True
        host = (urlsplit(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in self.allowed_domains)

    def filter_cdx_index(self, cdx_lines: Iterable[str]) -> list[dict[str, str]]:
        """Filter Common Crawl CDX/JSONL URL index entries by allowed domains before downloading WARC ranges."""
        selected: list[dict[str, str]] = []
        for raw in cdx_lines:
            line = raw.strip()
            if not line:
                continue
            # Support both pure JSONL and standard CDX 'urlkey timestamp {json}' format
            json_part = line[line.find("{") :] if "{" in line else line
            try:
                rec = json.loads(json_part)
            except Exception:
                continue
            url = str(rec.get("url") or "")
            if not url or not self._domain_allowed(url):
                continue
            if str(rec.get("status", "200")) != "200":
                continue
            selected.append(
                {
                    "url": url,
                    "filename": str(rec.get("filename") or ""),
                    "offset": str(rec.get("offset") or "0"),
                    "length": str(rec.get("length") or "0"),
                }
            )
        return selected

    def ingest_warc_stream(self, stream: BinaryIO) -> IngestStats:
        """Read WARC response records via warcio.ArchiveIterator and index into public TantivyCJKIndex."""
        from warcio.archiveiterator import ArchiveIterator  # type: ignore[import-untyped]

        records_seen = 0
        docs_batch: list[SearchDocument] = []
        skipped_domain = 0
        skipped_dup = 0
        budget_reached = False

        for record in ArchiveIterator(stream):
            if record.rec_type != "response":
                continue
            records_seen += 1
            url = str(record.rec_headers.get_header("WARC-Target-URI") or "")
            if not url or not self._domain_allowed(url):
                skipped_domain += 1
                continue
            raw_payload = record.content_stream().read()
            title, body = extract_html_main_text(raw_payload)
            if not body:
                continue
            content_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
            if content_sha in self._seen_hashes:
                skipped_dup += 1
                continue
            body_bytes = len(body.encode("utf-8"))
            if self._bytes_used + body_bytes > self.max_corpus_bytes:
                budget_reached = True
                break
            self._seen_hashes.add(content_sha)
            self._bytes_used += body_bytes
            domain = (urlsplit(url).hostname or "").lower()
            docs_batch.append(
                SearchDocument(
                    doc_id="cc_" + content_sha[:16],
                    url=url,
                    title=title or url,
                    body=body,
                    source="common_crawl_warc",
                    domain=domain,
                )
            )

        indexed = self.target_index.add_documents(docs_batch)
        return IngestStats(
            records_seen=records_seen,
            documents_indexed=indexed,
            bytes_indexed=self._bytes_used,
            skipped_domain=skipped_domain,
            skipped_duplicate=skipped_dup,
            budget_reached=budget_reached,
            used_warcio=True,
        )

    def ingest_warc_file(self, warc_path: str | Path) -> IngestStats:
        with Path(warc_path).open("rb") as fh:
            return self.ingest_warc_stream(fh)
