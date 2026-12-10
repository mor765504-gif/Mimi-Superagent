"""On-Demand Web Fetcher & Scrapy-Compatible Crawler with SSRF Guard and Main-Text Extraction."""
from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import re
import time
from typing import Callable, Optional
from urllib.parse import urljoin, urlsplit

from .cc_ingest import extract_html_main_text

_LINK_RE = re.compile(r'href=["\'](https?://[^"\'\s<>]+|/[^"\'\s<>]+)["\']', re.IGNORECASE)


def _is_unsafe_host(hostname: str) -> bool:
    if not hostname:
        return True
    h = hostname.lower()
    if h in ("localhost", "localhost.localdomain") or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


@dataclass(frozen=True)
class CrawledPage:
    url: str
    status_code: int
    title: str
    body: str
    links: tuple[str, ...] = ()
    content_type: str = "text/html"
    needs_js_render: bool = False
    fetched_at: float = field(default_factory=time.time)


class MimiWebCrawler:
    """Tier-1 lightweight HTTP/Scrapy-compatible fetcher owned by Mimi Search & Web Runtime."""

    def __init__(
        self,
        *,
        http_fetch: Optional[Callable[[str], tuple[int, str, str]]] = None,
        allow_loopback_for_tests: bool = False,
        user_agent: str = "MimiCrawler/1.0 (+local-research)",
        timeout_seconds: float = 12.0,
    ) -> None:
        self._http_fetch = http_fetch
        self.allow_loopback_for_tests = allow_loopback_for_tests
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds

    def fetch(self, url: str) -> CrawledPage:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"invalid_crawl_url:{url}")
        if not self.allow_loopback_for_tests and _is_unsafe_host(parsed.hostname or ""):
            raise PermissionError(f"ssrf_blocked_host:{parsed.hostname}")

        if self._http_fetch is not None:
            status, content_type, raw_text = self._http_fetch(url)
        else:
            import httpx

            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True, headers={"User-Agent": self.user_agent}) as client:
                resp = client.get(url)
                status = int(resp.status_code)
                content_type = str(resp.headers.get("content-type") or "text/html")
                raw_text = resp.text

        if "html" in content_type.lower() or "<html" in raw_text[:256].lower():
            title, body = extract_html_main_text(raw_text)
            raw_links = _LINK_RE.findall(raw_text)
            resolved_links = tuple(dict.fromkeys(urljoin(url, lk) for lk in raw_links[:64]))
            # Heuristic: detect JS-shell SPAs that yield empty body without client rendering
            needs_js = (
                len(body) < 80
                and any(marker in raw_text.lower() for marker in ("enable javascript", "__next_data__", "id=\"root\"", "id=\"app\""))
            )
        else:
            title = url
            body = raw_text.strip()
            resolved_links = ()
            needs_js = False

        return CrawledPage(
            url=url,
            status_code=status,
            title=title or url,
            body=body,
            links=resolved_links,
            content_type=content_type,
            needs_js_render=needs_js,
        )
