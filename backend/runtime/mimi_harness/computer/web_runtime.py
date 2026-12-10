"""Three-Tier On-Demand Web Runtime (Scrapy/HTTP -> optional Lightpanda -> lazy Chromium/Playwright).

Core principle:
  VM resident != Chromium resident.
Chromium + Playwright Persistent Context is ONLY launched when Tier 1 HTTP cannot
satisfy the page (JS-heavy SPA, authenticated site, or interactive control) and is
automatically released after idle TTL while preserving persistent profile state on disk.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional

from ..search.crawler import CrawledPage, MimiWebCrawler


@dataclass(frozen=True)
class WebBrowseResult:
    url: str
    tier_used: str  # "http_scrapy" | "lightpanda" | "chromium_playwright"
    status_code: int
    title: str
    body: str
    links: tuple[str, ...] = ()
    escalated_reason: Optional[str] = None
    duration_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


class LightpandaAdapter:
    """Optional Tier-2 lightweight JS browser candidate (off by default in Round 1)."""

    def __init__(
        self,
        *,
        cdp_endpoint: Optional[str] = None,
        fetch_fn: Optional[Callable[[str], CrawledPage]] = None,
        enabled: bool = False,
    ) -> None:
        self.cdp_endpoint = cdp_endpoint
        self._fetch_fn = fetch_fn
        self.enabled = enabled and (fetch_fn is not None or bool(cdp_endpoint))

    def is_available(self) -> bool:
        return self.enabled

    def fetch(self, url: str) -> CrawledPage:
        if not self.enabled:
            raise RuntimeError("lightpanda_backend_not_enabled")
        if self._fetch_fn is not None:
            return self._fetch_fn(url)
        raise RuntimeError("lightpanda_cdp_runtime_not_connected")


class PlaywrightChromiumManager:
    """Lazy on-demand Chromium + Playwright Persistent Context manager with idle auto-stop."""

    def __init__(
        self,
        profile_dir: str | Path,
        *,
        idle_ttl_seconds: float = 300.0,
        render_fn: Optional[Callable[[str, Path], CrawledPage]] = None,
    ) -> None:
        self.profile_dir = Path(profile_dir).expanduser().resolve()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.idle_ttl_seconds = idle_ttl_seconds
        self._render_fn = render_fn
        self._lock = threading.RLock()
        self._running = False
        self._launch_count = 0
        self._last_used_at: float = 0.0
        self._pw: Any = None
        self._context: Any = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def launch_count(self) -> int:
        with self._lock:
            return self._launch_count

    def ensure_started(self) -> None:
        with self._lock:
            if self._running:
                self._last_used_at = time.monotonic()
                return
            if self._render_fn is None:
                from playwright.sync_api import sync_playwright  # type: ignore[import-untyped]

                self._pw = sync_playwright().start()
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=True,
                )
            self._running = True
            self._launch_count += 1
            self._last_used_at = time.monotonic()

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            if self._context is not None:
                try:
                    self._context.close()
                except Exception:
                    pass
                self._context = None
            if self._pw is not None:
                try:
                    self._pw.stop()
                except Exception:
                    pass
                self._pw = None
            self._running = False

    def reap_if_idle(self, *, now: Optional[float] = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            if self._running and (ts - self._last_used_at) >= self.idle_ttl_seconds:
                self.stop()
                return True
            return False

    def browse(self, url: str) -> CrawledPage:
        self.ensure_started()
        with self._lock:
            self._last_used_at = time.monotonic()
            if self._render_fn is not None:
                return self._render_fn(url, self.profile_dir)
            page = self._context.new_page()
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=20_000)
                status = resp.status if resp is not None else 200
                title = page.title()
                body = page.inner_text("body")
                return CrawledPage(url=url, status_code=status, title=title, body=body, needs_js_render=False)
            finally:
                page.close()


class WebRuntime:
    """Escalating 3-tier Web Runtime: Tier 1 HTTP/Scrapy -> optional Lightpanda -> lazy Chromium."""

    def __init__(
        self,
        *,
        crawler: Optional[MimiWebCrawler] = None,
        lightpanda: Optional[LightpandaAdapter] = None,
        chromium: Optional[PlaywrightChromiumManager] = None,
    ) -> None:
        self.crawler = crawler or MimiWebCrawler()
        self.lightpanda = lightpanda or LightpandaAdapter(enabled=False)
        self.chromium = chromium

    def browse(
        self,
        url: str,
        *,
        requires_login: bool = False,
        require_interactive: bool = False,
    ) -> WebBrowseResult:
        t0 = time.monotonic()

        # Login or interactive flows escalate directly to Chromium Persistent Context
        if requires_login or require_interactive:
            if self.chromium is None:
                raise RuntimeError("chromium_backend_required_for_login_or_interactive")
            page = self.chromium.browse(url)
            return WebBrowseResult(
                url=page.url,
                tier_used="chromium_playwright",
                status_code=page.status_code,
                title=page.title,
                body=page.body,
                links=page.links,
                escalated_reason="login_or_interactive",
                duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )

        # Tier 1: Lightweight HTTP/Scrapy fetch (default)
        page = self.crawler.fetch(url)
        if not page.needs_js_render and page.status_code < 400:
            return WebBrowseResult(
                url=page.url,
                tier_used="http_scrapy",
                status_code=page.status_code,
                title=page.title,
                body=page.body,
                links=page.links,
                duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )

        # Tier 2 (optional candidate): Lightpanda headless JS without full Chromium
        if self.lightpanda.is_available():
            lp_page = self.lightpanda.fetch(url)
            if lp_page.status_code < 400 and lp_page.body:
                return WebBrowseResult(
                    url=lp_page.url,
                    tier_used="lightpanda",
                    status_code=lp_page.status_code,
                    title=lp_page.title,
                    body=lp_page.body,
                    links=lp_page.links,
                    escalated_reason="js_required_tier2",
                    duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
                )

        # Tier 3: On-demand Chromium + Playwright Persistent Context
        if self.chromium is not None:
            cr_page = self.chromium.browse(url)
            return WebBrowseResult(
                url=cr_page.url,
                tier_used="chromium_playwright",
                status_code=cr_page.status_code,
                title=cr_page.title,
                body=cr_page.body,
                links=cr_page.links,
                escalated_reason="js_required_tier3",
                duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )

        # Graceful return of Tier 1 result if higher tiers are unmounted
        return WebBrowseResult(
            url=page.url,
            tier_used="http_scrapy",
            status_code=page.status_code,
            title=page.title,
            body=page.body,
            links=page.links,
            escalated_reason="js_needed_no_browser_mounted",
            duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
        )
