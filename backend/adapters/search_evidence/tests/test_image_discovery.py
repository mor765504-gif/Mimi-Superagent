"""Unit and local-wire tests for VNext16 W04 image discovery providers.

Covers:
1. SEAM-V16 S1 `ImageCandidate` normalization, public URL safety, license &
   `visual_verified=False` honesty invariants (`image_base.py`).
2. `SearXNGImageProvider` & `SearXNGNativeHTTP` (`isinstance(..., NativeHTTP)`),
   optional `host_ctx['searxng_url']` / `SEARXNG_BASE_URL` configuration,
   `google`/`bing`/`brave`/`wikimedia` engine selection, unresponsive engine
   degradation, and stdlib socket/DNS/redirect/body/deadline bounds (`searxng_images.py`).
3. `extract_page_images` & `PageImageProvider` parsing `<figure>/<figcaption>`,
   `srcset` (including commas inside CDN URLs), `<picture>/<source>`, lazy-load
   attributes, and gallery containers while filtering OG/site logos, avatars,
   1x1 tracking pixels, and decorative UI icons (`page_images.py`).
4. Bounded timeouts, cooperative cancellation, partial-success resilience across
   providers, and zero regression to existing web search defaults.
"""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.capability_contracts import CapabilityResult
from adapters.p34_host.http import PinnedTransport, PublicHTTP
from adapters.search_evidence import mcp_server
from adapters.search_evidence.providers import (
    IMAGE_CANDIDATE_FIELDS,
    OCCURRENCE_FIELDS,
    SUPPORTED_IMAGE_ENGINES,
    VISUAL_CATEGORIES,
    ImageSearchProvider,
    ImageSearchService,
    PageImageProvider,
    SearXNGImageProvider,
    SearXNGNativeHTTP,
    discover_images,
    extract_page_images,
    infer_visual_category,
    normalize_image_candidate,
    parse_srcset,
    project_image_candidates,
    select_searxng_engines,
)
from adapters.search_evidence.providers.native_http import NativeHTTP, NativeHTTPError

STAMP = "2026-11-25T12:00:00+00:00"
SEARX_BASE = "https://searx.example.org"
SEARX_ENDPOINT = "https://searx.example.org/search"


def make_host_ctx(**overrides):
    ctx = {
        "owner_ref": "owner-w04",
        "task_ref": "task-w04",
        "scope": {"access": "public", "allowed_domains": []},
        "budget": {
            "provider_requests": 3,
            "timeout_s": 5.0,
            "max_bytes": 200_000,
            "max_results": 10,
        },
    }
    ctx.update(overrides)
    return ctx


class LocalSearXServer:
    """Deterministic loopback HTTP/1.1 server for testing SearXNGNativeHTTP."""

    def __init__(self, *, body=b'{"results":[]}', status=200, headers=None, delay=0.0, drip=False):
        self.body = body
        self.status = status
        self.extra = headers or {}
        self.delay = delay
        self.drip = drip
        self.calls = []
        state = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                state.calls.append({
                    "method": "GET",
                    "path": self.path,
                    "headers": dict(self.headers),
                })
                if state.delay:
                    time.sleep(state.delay)
                try:
                    payload = state.body(self.path) if callable(state.body) else state.body
                    self.send_response(state.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    for k, v in state.extra.items():
                        self.send_header(k, v)
                    self.end_headers()
                    if state.drip:
                        for b in payload:
                            self.wfile.write(bytes([b]))
                            self.wfile.flush()
                            time.sleep(0.02)
                    else:
                        self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

        class QuietServer(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *args):
                pass

        self.server = QuietServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.01),
            daemon=True,
        )
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)


class LoopbackPublicWire:
    """Trusted test-only wire seam routing pinned public target to LocalSearXServer."""

    def __init__(self, server: LocalSearXServer, *, peer: str = "93.184.216.34"):
        self.server = server
        self.peer = peer
        self.calls = []
        self.responses = []

    def open(self, url, *, pinned_ips, deadline, headers=None):
        self.calls.append({"url": url, "pins": pinned_ips, "headers": headers})
        parsed = urlsplit(url)
        assert parsed.scheme == "https" and parsed.hostname == "searx.example.org"
        local = (
            f"http://127.0.0.1:{self.server.server.server_port}"
            f"{parsed.path}?{parsed.query}"
        )
        reply = PinnedTransport().open(
            local,
            pinned_ips=("127.0.0.1",),
            deadline=deadline,
            headers=headers,
        )
        reply.peer_ip = self.peer
        self.responses.append(reply)
        return reply


class ImageBaseSchemaTests(unittest.TestCase):
    def test_normalize_image_candidate_matches_seam_v16_s1_schema(self):
        cand = normalize_image_candidate(
            {
                "image_url": "https://cdn.example.org/photos/chih-hsing-hall.jpg?w=1600&utm_source=share&fbclid=abc123",
                "source_url": "https://www.na.cuhk.edu.hk/hostels/chih-hsing?gclid=xyz#section-2",
                "thumbnail_url": "https://cdn.example.org/photos/chih-hsing-hall-thumb.jpg?utm_medium=social",
                "title": "  Chih Hsing Hall  ",
                "caption": "Building exterior facade facing campus road",
                "alt": "Chih Hsing Hall exterior",
                "entity_hint": "Chih Hsing Hall (知行楼)",
                "width": "1600",
                "height": 1067,
                "license": "CC BY-SA 4.0",
                "provider": "searxng_images",
                "engine": "Google Images",
                "provider_rank": 2,
                "query": "CUHK New Asia Chih Hsing Hall",
                "retrieved_at": STAMP,
                "visual_verified": True,  # Untrusted claim MUST be forced False!
                "owner_ref": "attacker",
            }
        )
        self.assertIsNotNone(cand)
        self.assertEqual(tuple(cand.keys()), IMAGE_CANDIDATE_FIELDS)
        self.assertEqual(cand["kind"], "image")
        self.assertEqual(
            cand["image_url"],
            "https://cdn.example.org/photos/chih-hsing-hall.jpg?w=1600",
        )
        self.assertEqual(
            cand["source_url"],
            "https://www.na.cuhk.edu.hk/hostels/chih-hsing",
        )
        self.assertEqual(
            cand["thumbnail_url"],
            "https://cdn.example.org/photos/chih-hsing-hall-thumb.jpg",
        )
        self.assertEqual(cand["title"], "Chih Hsing Hall")
        self.assertEqual(cand["caption"], "Building exterior facade facing campus road")
        self.assertEqual(cand["alt"], "Chih Hsing Hall exterior")
        self.assertEqual(cand["entity_hint"], "Chih Hsing Hall (知行楼)")
        self.assertEqual(cand["visual_category"], "exterior")
        self.assertEqual((cand["width"], cand["height"]), (1600, 1067))
        self.assertEqual(cand["license"], "CC BY-SA 4.0")
        self.assertEqual(cand["provider"], "searxng_images")
        self.assertEqual(cand["engine"], "google")
        self.assertEqual(cand["provider_rank"], 2)
        self.assertEqual(cand["query"], "CUHK New Asia Chih Hsing Hall")
        self.assertEqual(cand["retrieved_at"], STAMP)
        self.assertFalse(cand["visual_verified"])
        self.assertIsNone(cand["byte_sha256"])
        self.assertIsNone(cand["phash"])
        self.assertIsNone(cand["cluster_id"])
        self.assertTrue(cand["is_representative"])
        self.assertNotIn("owner_ref", cand)
        self.assertEqual(len(cand["occurrences"]), 1)
        self.assertEqual(tuple(cand["occurrences"][0].keys()), OCCURRENCE_FIELDS)
        self.assertEqual(cand["occurrences"][0]["engine"], "google")
        self.assertEqual(cand["occurrences"][0]["provider_rank"], 2)

    def test_license_only_populated_when_explicitly_observed(self):
        for placeholder in (None, "", "   ", "unknown", "UNKNOWN", "N/A", "na", "none", "null", "unspecified", "-"):
            cand = normalize_image_candidate(
                image_url="https://example.org/img.jpg",
                source_url="https://example.org/page",
                provider="page_extract",
                license=placeholder,
                retrieved_at=STAMP,
            )
            self.assertIsNone(cand["license"], f"placeholder {placeholder!r} must become None")

    def test_visual_verified_never_true_without_explicit_host_grant_and_sha256(self):
        sha = "a" * 64
        ungranted = normalize_image_candidate(
            image_url="https://example.org/img.jpg",
            source_url="https://example.org/page",
            provider="page_extract",
            byte_sha256=sha,
            visual_verified=True,
            retrieved_at=STAMP,
        )
        self.assertFalse(ungranted["visual_verified"])
        self.assertEqual(ungranted["byte_sha256"], sha)

        no_bytes = normalize_image_candidate(
            image_url="https://example.org/img.jpg",
            source_url="https://example.org/page",
            provider="page_extract",
            visual_verified=True,
            allow_visual_verified=True,
            retrieved_at=STAMP,
        )
        self.assertFalse(no_bytes["visual_verified"])

        granted_with_bytes = normalize_image_candidate(
            image_url="https://example.org/img.jpg",
            source_url="https://example.org/page",
            provider="page_extract",
            byte_sha256=sha,
            visual_verified=True,
            allow_visual_verified=True,
            retrieved_at=STAMP,
        )
        self.assertTrue(granted_with_bytes["visual_verified"])

    def test_public_url_safety_rejects_private_data_javascript_and_disallowed_domains(self):
        unsafe_urls = (
            "http://127.0.0.1/a.jpg",
            "http://localhost/a.jpg",
            "http://10.0.0.5/a.jpg",
            "http://169.254.169.254/latest/meta-data",
            "https://internal.local/a.jpg",
            "data:image/png;base64,iVBORw0KGgo=",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "https://user:secret@example.org/a.jpg",
            "https://example.org:8443/a.jpg",
        )
        for bad in unsafe_urls:
            with self.subTest(bad=bad):
                self.assertIsNone(
                    normalize_image_candidate(
                        image_url=bad,
                        source_url="https://example.org/page",
                        provider="page_extract",
                    )
                )
                self.assertIsNone(
                    normalize_image_candidate(
                        image_url="https://example.org/good.jpg",
                        source_url=bad,
                        provider="page_extract",
                    )
                )
        # Unsafe thumbnail is dropped to None without failing a valid public candidate.
        cand = normalize_image_candidate(
            image_url="https://cuhk.edu.hk/photo.jpg",
            source_url="https://www.na.cuhk.edu.hk/hostel",
            thumbnail_url="http://127.0.0.1/image_proxy?url=x",
            provider="searxng_images",
            domains=("cuhk.edu.hk",),
            retrieved_at=STAMP,
        )
        self.assertIsNotNone(cand)
        self.assertIsNone(cand["thumbnail_url"])
        # Domain restriction rejects outside domains.
        self.assertIsNone(
            normalize_image_candidate(
                image_url="https://elsewhere.org/photo.jpg",
                source_url="https://www.na.cuhk.edu.hk/hostel",
                provider="searxng_images",
                domains=("cuhk.edu.hk",),
            )
        )

    def test_visual_category_inference_handles_cjk_and_english_without_wild_guessing(self):
        self.assertEqual(infer_visual_category("学思楼建筑外观"), "exterior")
        self.assertEqual(infer_visual_category("Standard double room interior 双人间"), "interior")
        self.assertEqual(infer_visual_category("Student lounge 公共空间交谊厅"), "common_area")
        self.assertEqual(infer_visual_category("System architecture diagram 架构图"), "diagram")
        self.assertEqual(infer_visual_category("macOS WKWebView 界面截图"), "screenshot")
        self.assertEqual(infer_visual_category("Front panel product photo 机身实物图"), "product")
        self.assertIsNone(infer_visual_category("Autumn 2026 announcement"))
        self.assertTrue(set(VISUAL_CATEGORIES) >= {
            "exterior", "interior", "common_area", "product", "diagram", "screenshot", "other"
        })

    def test_css_percentage_dimensions_are_not_treated_as_pixels(self):
        cand = normalize_image_candidate(
            image_url="https://example.org/banner.jpg",
            source_url="https://example.org/page",
            width="100%",
            height="auto",
            provider="page_extract",
            retrieved_at=STAMP,
        )
        self.assertIsNone(cand["width"])
        self.assertIsNone(cand["height"])


class SearXNGImageProviderTests(unittest.IsolatedAsyncioTestCase):
    def start_server(self, **kwargs) -> LocalSearXServer:
        srv = LocalSearXServer(**kwargs)
        self.addCleanup(srv.close)
        return srv

    def wired_provider(
        self,
        server: LocalSearXServer,
        *,
        ips=("93.184.216.34",),
        peer="93.184.216.34",
        **kwargs,
    ):
        wire = LoopbackPublicWire(server, peer=peer)
        dns_calls = []

        def resolver(hostname, port, *, deadline):
            dns_calls.append((hostname, port))
            return ips

        provider = SearXNGImageProvider(
            SEARX_BASE,
            transport=wire,
            resolver=resolver,
            **kwargs,
        )
        return provider, wire, dns_calls

    async def test_unconfigured_provider_cleanly_returns_unavailable_without_io(self):
        provider = SearXNGImageProvider(use_env=True)
        self.assertIsInstance(provider, ImageSearchProvider)
        with patch.dict("os.environ", {}, clear=False), \
             patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
            os_env_backup = None
            import os
            os_env_backup = os.environ.pop("SEARXNG_BASE_URL", None)
            try:
                reply = await provider.search_images(
                    "New Asia College hostel",
                    scope={"access": "public"},
                    budget={"timeout_s": 5, "max_results": 5, "max_bytes": 200_000},
                )
            finally:
                if os_env_backup is not None:
                    os.environ["SEARXNG_BASE_URL"] = os_env_backup
        self.assertEqual(reply.status, "unavailable")
        self.assertIsNone(reply.data)
        self.assertEqual(reply.gaps, ({"provider": "searxng_images", "code": "searxng_unconfigured"},))
        reply.validate()

    async def test_explicit_none_in_host_ctx_overrides_env_and_disables_cleanly(self):
        with patch.dict("os.environ", {"SEARXNG_BASE_URL": SEARX_BASE}):
            provider = SearXNGImageProvider(host_ctx={"searxng_url": None})
            reply = await provider.search_images(
                "query",
                scope={"access": "public"},
                budget={"timeout_s": 5, "max_results": 5},
            )
        self.assertEqual(reply.status, "unavailable")
        self.assertEqual(reply.gaps[0]["code"], "searxng_unconfigured")

    async def test_unsafe_searxng_urls_rejected_before_dns_or_wire(self):
        for bad_url in (
            "http://127.0.0.1:8080",
            "http://localhost:8888/search",
            "http://10.0.0.2/search",
            "https://user:pass@searx.example.org",
            "https://searx.example.org/search?api_key=secret",
            "ftp://searx.example.org",
        ):
            with self.subTest(bad_url=bad_url), \
                 patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
                provider = SearXNGImageProvider(bad_url)
                reply = await provider.search_images(
                    "query",
                    scope={"access": "public"},
                    budget={"timeout_s": 5, "max_results": 5},
                )
                self.assertEqual(reply.status, "unavailable")
                self.assertEqual(reply.gaps[0]["code"], "unsafe_endpoint")

    async def test_real_native_http_wire_queries_json_images_and_parses_multi_engine_results(self):
        searx_payload = {
            "query": "新亚书院 宿舍",
            "results": [
                {
                    "url": "https://www.na.cuhk.edu.hk/student-hostels/chih-hsing-hall?utm_source=google",
                    "title": "知行楼 Chih Hsing Hall - New Asia College",
                    "content": "知行楼建筑外观与草坪全景",
                    "img_src": "https://www.na.cuhk.edu.hk/wp-content/uploads/chih-hsing-exterior.jpg",
                    "thumbnail_src": "//www.na.cuhk.edu.hk/wp-content/uploads/chih-hsing-thumb.jpg",
                    "resolution": "1920x1080",
                    "engine": "google images",
                    "engines": ["google images", "bing images"],
                    "positions": [1, 3],
                },
                {
                    "url": "https://commons.wikimedia.org/wiki/File:New_Asia_Pavilion.jpg",
                    "title": "File:New Asia Pavilion.jpg",
                    "content": "Pavilion of Harmony common area",
                    "img_src": "https://upload.wikimedia.org/wikipedia/commons/1/12/New_Asia_Pavilion.jpg",
                    "thumbnail_src": "/image_proxy?url=local_only",
                    "width": 2048,
                    "height": 1365,
                    "license": "CC BY-SA 4.0",
                    "engine": "wikimedia",
                    "engines": ["wikimedia", "brave.images"],
                    "positions": [2, 1],
                },
            ],
            "unresponsive_engines": [],
        }
        srv = self.start_server(body=json.dumps(searx_payload, ensure_ascii=False).encode("utf-8"))
        port = SearXNGNativeHTTP(
            SEARX_BASE,
            transport=LoopbackPublicWire(srv),
            resolver=lambda host, port, *, deadline: ("93.184.216.34",),
        )
        self.assertIsInstance(port, NativeHTTP)
        self.assertIsInstance(port.http, PublicHTTP)

        provider, wire, dns_calls = self.wired_provider(
            srv,
            engines=SUPPORTED_IMAGE_ENGINES,
            available_engines=("google images", "bing images", "brave.images", "wikimedia"),
        )
        with patch.dict("os.environ", {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}):
            reply = await provider.search_images(
                "新亚书院 宿舍",
                scope={"access": "public"},
                budget={"timeout_s": 5, "max_results": 10, "max_bytes": 200_000},
            )

        self.assertEqual(reply.status, "ok")
        reply.validate()
        self.assertEqual(dns_calls, [("searx.example.org", 443)])
        self.assertEqual(len(srv.calls), 1)
        parsed_req = urlsplit(srv.calls[0]["path"])
        self.assertEqual(parsed_req.path, "/search")
        qs = parse_qs(parsed_req.query)
        self.assertEqual(qs["format"], ["json"])
        self.assertEqual(qs["categories"], ["images"])
        self.assertEqual(qs["q"], ["新亚书院 宿舍"])
        self.assertEqual(
            qs["engines"],
            ["google images,bing images,brave.images,wikimedia"],
        )
        req_headers_low = {k.lower() for k in srv.calls[0]["headers"]}
        self.assertFalse({"authorization", "cookie", "proxy-authorization"} & req_headers_low)

        cands = reply.data["candidates"]
        self.assertEqual(len(cands), 2)
        first, second = cands[0], cands[1]
        self.assertEqual(first["source_url"], "https://www.na.cuhk.edu.hk/student-hostels/chih-hsing-hall")
        self.assertEqual(first["thumbnail_url"], "https://www.na.cuhk.edu.hk/wp-content/uploads/chih-hsing-thumb.jpg")
        self.assertEqual((first["width"], first["height"]), (1920, 1080))
        self.assertIsNone(first["license"])
        self.assertEqual(first["engine"], "google")
        self.assertEqual(first["visual_category"], "exterior")
        self.assertFalse(first["visual_verified"])
        self.assertEqual(
            [(o["engine"], o["provider_rank"]) for o in first["occurrences"]],
            [("google", 1), ("bing", 3)],
        )

        # Relative `/image_proxy` on SearXNG is stripped to None while public Wikimedia image_url stays intact.
        self.assertIsNone(second["thumbnail_url"])
        self.assertEqual(second["license"], "CC BY-SA 4.0")
        self.assertEqual(second["engine"], "wikimedia")
        self.assertEqual(
            [(o["engine"], o["provider_rank"]) for o in second["occurrences"]],
            [("wikimedia", 2), ("brave", 1)],
        )

    async def test_env_and_host_ctx_configuration_and_engine_subset_selection(self):
        self.assertEqual(
            select_searxng_engines(
                ("google", "bing", "brave", "wikimedia"),
                available=("google images", "wikimedia", "duckduckgo text"),
            ),
            ("google images", "wikimedia"),
        )
        srv = self.start_server(body=b'{"results":[]}')
        wire = LoopbackPublicWire(srv)
        with patch.dict("os.environ", {"SEARXNG_BASE_URL": "https://searx.example.org/"}):
            provider = SearXNGImageProvider(
                transport=wire,
                resolver=lambda h, p, *, deadline: ("93.184.216.34",),
                available_engines=("wikimedia", "brave.images"),
            )
            reply = await provider.search_images(
                "campus map",
                scope={"access": "public"},
                budget={"timeout_s": 5, "max_results": 5},
            )
        self.assertEqual(reply.status, "empty")
        qs = parse_qs(urlsplit(srv.calls[0]["path"]).query)
        self.assertEqual(qs["engines"], ["brave.images,wikimedia"])

        # Instance supporting zero requested image engines cleanly reports unavailable.
        provider_none = SearXNGImageProvider(
            SEARX_BASE,
            engines=("google", "bing"),
            available_engines=("duckduckgo text",),
        )
        none_reply = await provider_none.search_images(
            "campus",
            scope={"access": "public"},
            budget={"timeout_s": 5, "max_results": 5},
        )
        self.assertEqual(none_reply.status, "unavailable")
        self.assertEqual(none_reply.gaps[0]["code"], "engines_unavailable")

    async def test_unresponsive_engines_never_masquerade_as_empty_and_preserve_partial_results(self):
        all_failed = self.start_server(
            body=json.dumps({
                "results": [],
                "unresponsive_engines": [["google images", "timeout internal detail"]],
            }).encode()
        )
        p_fail, _, _ = self.wired_provider(all_failed)
        r_fail = await p_fail.search_images(
            "query",
            scope={"access": "public"},
            budget={"timeout_s": 5, "max_results": 5},
        )
        self.assertEqual(r_fail.status, "unavailable")
        self.assertEqual(
            r_fail.gaps,
            ({"provider": "searxng_images", "code": "engine_unresponsive", "engine": "google"},),
        )
        self.assertNotIn("internal detail", str(r_fail.to_dict()))

        partial_srv = self.start_server(
            body=json.dumps({
                "results": [{
                    "url": "https://example.org/post",
                    "title": "Valid photo",
                    "img_src": "https://example.org/photo.jpg",
                    "engine": "wikimedia",
                }],
                "unresponsive_engines": [["brave.images", "HTTP 503"]],
            }).encode()
        )
        p_part, _, _ = self.wired_provider(partial_srv)
        r_part = await p_part.search_images(
            "query",
            scope={"access": "public"},
            budget={"timeout_s": 5, "max_results": 5},
        )
        self.assertEqual(r_part.status, "partial")
        self.assertEqual(len(r_part.data["candidates"]), 1)
        self.assertIn("engine_unresponsive", [g["code"] for g in r_part.gaps])

    async def test_wire_security_private_dns_redirects_body_limit_status_and_timeout(self):
        srv = self.start_server()
        # Private/loopback DNS answers refused before wire.
        for bad_ips in (("127.0.0.1",), ("93.184.216.34", "10.0.0.1"), ("169.254.169.254",)):
            p, wire, _ = self.wired_provider(srv, ips=bad_ips)
            reply = await p.search_images(
                "query",
                scope={"access": "public"},
                budget={"timeout_s": 5, "max_results": 5},
            )
            self.assertEqual(reply.status, "unavailable")
            self.assertEqual(reply.gaps[0]["code"], "unsafe_address")
            self.assertEqual(wire.calls, [])

        # Redirects blocked, error bodies never leaked, timeouts enforced.
        cases = [
            (self.start_server(status=302, headers={"Location": "http://127.0.0.1/admin"}), "unavailable", "redirect_blocked", {}),
            (self.start_server(status=401, body=b"secret-auth-token"), "needs_authorization", "needs_authorization", {}),
            (self.start_server(status=429, body=b"rate-token"), "unavailable", "rate_limited", {}),
            (self.start_server(status=502, body=b"upstream-trace"), "unavailable", "http_error", {}),
            (self.start_server(body=b"x" * 205_000), "unavailable", "body_limit", {"max_bytes": 200_000}),
            (self.start_server(body=b"not-json"), "unavailable", "response_invalid", {}),
            (self.start_server(delay=0.2), "unavailable", "timeout", {"timeout_s": 0.05}),
        ]
        for case_srv, exp_status, exp_code, extra_budget in cases:
            p, _, _ = self.wired_provider(case_srv)
            budget = {"timeout_s": 2, "max_results": 5, "max_bytes": 200_000, **extra_budget}
            reply = await p.search_images("query", scope={"access": "public"}, budget=budget)
            self.assertEqual(reply.status, exp_status)
            self.assertEqual(reply.gaps[0]["code"], exp_code)
            serialized = str(reply.to_dict())
            for secret in ("secret-auth-token", "rate-token", "upstream-trace"):
                self.assertNotIn(secret, serialized)

        # Zero budget or out-of-range timeout (>30s) never starts a wire call.
        clean_srv = self.start_server()
        p_clean, wire_clean, dns_clean = self.wired_provider(clean_srv)
        exhausted = await p_clean.search_images(
            "query",
            scope={"access": "public"},
            budget={"provider_requests": 0, "timeout_s": 2, "max_results": 5},
        )
        self.assertEqual(exhausted.status, "partial")
        self.assertEqual(exhausted.gaps[0]["code"], "budget_exhausted")
        bad_timeout = await p_clean.search_images(
            "query",
            scope={"access": "public"},
            budget={"timeout_s": 31, "max_results": 5},
        )
        self.assertEqual(bad_timeout.status, "unavailable")
        self.assertEqual(bad_timeout.gaps[0]["code"], "invalid_request_or_budget")
        self.assertEqual((wire_clean.calls, dns_clean, clean_srv.calls), ([], [], []))

        # 1x1 pixel returned by upstream engine is rejected rather than promoted.
        pixel_srv = self.start_server(
            body=json.dumps({
                "results": [{
                    "url": "https://example.org/page",
                    "title": "Tracker",
                    "img_src": "https://example.org/t.gif",
                    "resolution": "1x1",
                    "engine": "bing images",
                }],
            }).encode()
        )
        p_pix, _, _ = self.wired_provider(pixel_srv)
        pix_reply = await p_pix.search_images(
            "query",
            scope={"access": "public"},
            budget={"timeout_s": 2, "max_results": 5},
        )
        self.assertEqual(pix_reply.status, "unavailable")
        self.assertEqual(pix_reply.gaps[0]["code"], "candidate_rejected")

        # SearXNGNativeHTTP rejects non-images categories or credential headers directly.
        native_port = SearXNGNativeHTTP(
            SEARX_BASE,
            transport=LoopbackPublicWire(srv),
            resolver=lambda h, p, *, deadline: ("93.184.216.34",),
        )
        with self.assertRaises(NativeHTTPError):
            await native_port.get(
                SEARX_ENDPOINT,
                params={"q": "x", "format": "json", "categories": "general"},
                headers={"Accept": "application/json"},
                timeout_s=1,
                max_bytes=1000,
            )
        with self.assertRaises(NativeHTTPError):
            await native_port.get(
                SEARX_ENDPOINT,
                params={"q": "x", "format": "json", "categories": "images"},
                headers={"Accept": "application/json", "Authorization": "Bearer secret"},
                timeout_s=1,
                max_bytes=1000,
            )


class PageImageExtractionTests(unittest.TestCase):
    def test_extracts_figures_srcset_galleries_and_filters_logos_avatars_pixels_icons(self):
        html = """<!doctype html>
        <html>
        <head>
          <title>New Asia College Hostels Overview</title>
          <meta property="og:image" content="https://www.na.cuhk.edu.hk/assets/og-default.jpg">
        </head>
        <body>
          <header class="site-header" role="banner">
            <img src="/assets/site-logo.png" alt="College Logo" width="240" height="80">
          </header>
          <nav>
            <img src="/assets/nav-banner.jpg" alt="Navigation promo" width="600" height="200">
          </nav>
          <main>
            <div class="author-card">
              <img class="author-avatar" src="https://avatars.githubusercontent.com/u/99999?v=4" alt="Author" width="96" height="96">
              <img src="/images/author-photo.jpg" alt="Staff avatar" width="120" height="120">
            </div>

            <h2>Chih Hsing Hall (知行楼)</h2>
            <figure>
              <img
                src="https://res.cloudinary.com/cuhk/image/upload/w_400,c_fill/chih-hsing-ext.jpg"
                srcset="
                  https://res.cloudinary.com/cuhk/image/upload/w_400,c_fill/chih-hsing-ext.jpg 400w,
                  http://127.0.0.1/private-2400.jpg 2400w,
                  https://res.cloudinary.com/cuhk/image/upload/w_1600,c_fill/chih-hsing-ext.jpg 1600w,
                  https://res.cloudinary.com/cuhk/image/upload/w_800,c_fill/chih-hsing-ext.jpg 800w
                "
                alt="Chih Hsing Hall building facade"
                width="800"
                height="500"
              >
              <figcaption>
                知行楼建筑外观（摄于新亚道）
                <a rel="license" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
              </figcaption>
            </figure>

            <h2>Xuesi Hall (学思楼)</h2>
            <figure>
              <figcaption>学思楼标准双人间室内书桌与床位</figcaption>
              <picture>
                <source type="image/svg+xml" srcset="/icons/placeholder.svg 2000w">
                <source type="image/webp" srcset="/photos/xuesi-room-640.webp 640w, /photos/xuesi-room-1440.webp 1440w">
                <img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" data-src="/photos/xuesi-room-640.webp" alt="Xuesi twin room" class="lazy loading">
              </picture>
            </figure>

            <h2>Daisy Li Hall (利国伟夫人堂)</h2>
            <div class="photo-gallery" aria-label="Daisy Li Hall Facilities">
              <div class="gallery-item">
                <a href="/photos/daisy-lounge-full.jpg">
                  <img src="/photos/daisy-lounge-thumb.jpg" alt="Student lounge" width="400" height="300">
                </a>
                <div class="gallery-caption">二楼学生公共空间交谊厅与共享厨房</div>
              </div>
              <div class="gallery-item">
                <img src="/photos/google-pixel-9-pro-desk.jpg" alt="Desk setup with Google Pixel 9 Pro" width="1200" height="900">
                <span class="caption">书桌实拍样例</span>
              </div>
            </div>

            <figure>
              <img src="/diagrams/hostel-floorplan.svg" alt="Hostel floor plan diagram">
              <figcaption>Floor plan schematic of typical wing</figcaption>
            </figure>

            <!-- Noise that MUST be filtered out -->
            <img src="/track/1x1.gif" width="1" height="1" alt="">
            <img src="/images/promo.jpg" style="width: 1px; height: 1px;" alt="pixel">
            <img src="/blank.gif" alt="">
            <img src="/static/icons/chevron-right.svg" alt="Next">
            <img src="/assets/ui-icon-share.png" class="btn-icon" width="24" height="24" alt="Share">
            <img src="/assets/decorative-wave.svg" role="presentation" alt="">
            <img src="/assets/og-image.jpg" alt="Share banner" width="1200" height="630">
            <div style="display: none;">
              <img src="/photos/hidden-draft.jpg" alt="Hidden draft" width="1000" height="800">
            </div>
          </main>
          <footer>
            <img src="/assets/footer-badge.png" alt="Footer badge" width="300" height="100">
          </footer>
        </body>
        </html>
        """
        items = extract_page_images(
            html,
            "https://www.na.cuhk.edu.hk/hostels/overview?utm_campaign=fall26",
            query="新亚书院 宿舍 对比",
            retrieved_at=STAMP,
        )
        self.assertEqual(len(items), 5)
        self.assertEqual([c["provider_rank"] for c in items], [1, 2, 3, 4, 5])
        for c in items:
            self.assertEqual(c["kind"], "image")
            self.assertEqual(c["provider"], "page_extract")
            self.assertIsNone(c["engine"])
            self.assertEqual(c["source_url"], "https://www.na.cuhk.edu.hk/hostels/overview")
            self.assertFalse(c["visual_verified"])

        # 1. Cloudinary srcset highest-width public URL (1600w chosen, 127.0.0.1 2400w rejected, 400w thumb kept).
        self.assertEqual(
            items[0]["image_url"],
            "https://res.cloudinary.com/cuhk/image/upload/w_1600,c_fill/chih-hsing-ext.jpg",
        )
        self.assertEqual(
            items[0]["thumbnail_url"],
            "https://res.cloudinary.com/cuhk/image/upload/w_400,c_fill/chih-hsing-ext.jpg",
        )
        self.assertEqual((items[0]["width"], items[0]["height"]), (1600, 1000))
        self.assertEqual(items[0]["entity_hint"], "Chih Hsing Hall (知行楼)")
        self.assertEqual(items[0]["visual_category"], "exterior")
        self.assertEqual(items[0]["license"], "CC BY 4.0")
        self.assertIn("知行楼建筑外观", items[0]["caption"])

        # 2. <figcaption> BEFORE <picture> + lazy data URI in src + class="lazy loading" preserved.
        self.assertEqual(
            items[1]["image_url"],
            "https://www.na.cuhk.edu.hk/photos/xuesi-room-1440.webp",
        )
        self.assertEqual(
            items[1]["thumbnail_url"],
            "https://www.na.cuhk.edu.hk/photos/xuesi-room-640.webp",
        )
        self.assertEqual(items[1]["entity_hint"], "Xuesi Hall (学思楼)")
        self.assertEqual(items[1]["caption"], "学思楼标准双人间室内书桌与床位")
        self.assertEqual(items[1]["visual_category"], "interior")
        self.assertIsNone(items[1]["license"])

        # 3. Gallery item with wrapping <a href="...-full.jpg"> upgrades image_url and keeps thumb.
        self.assertEqual(
            items[2]["image_url"],
            "https://www.na.cuhk.edu.hk/photos/daisy-lounge-full.jpg",
        )
        self.assertEqual(
            items[2]["thumbnail_url"],
            "https://www.na.cuhk.edu.hk/photos/daisy-lounge-thumb.jpg",
        )
        self.assertEqual(items[2]["entity_hint"], "Daisy Li Hall (利国伟夫人堂)")
        self.assertEqual(items[2]["caption"], "二楼学生公共空间交谊厅与共享厨房")
        self.assertEqual(items[2]["visual_category"], "common_area")

        # 4. Sibling gallery item has its own caption (no cross-item bleed) & 'google-pixel-9-pro' is NOT misfiltered as 1x1 pixel!
        self.assertEqual(
            items[3]["image_url"],
            "https://www.na.cuhk.edu.hk/photos/google-pixel-9-pro-desk.jpg",
        )
        self.assertEqual(items[3]["caption"], "书桌实拍样例")

        # 5. Captioned architectural/floorplan SVG inside <figure> IS kept as diagram while UI chevron SVG was filtered.
        self.assertEqual(
            items[4]["image_url"],
            "https://www.na.cuhk.edu.hk/diagrams/hostel-floorplan.svg",
        )
        self.assertEqual(items[4]["visual_category"], "diagram")

    def test_parse_srcset_handles_density_descriptors_and_unsafe_page_url(self):
        cands = parse_srcset(
            "/img/card@1x.png 1x, /img/card@2x.png 2x",
            "https://github.com/org/repo",
        )
        self.assertEqual([c["url"] for c in cands], [
            "https://github.com/img/card@2x.png",
            "https://github.com/img/card@1x.png",
        ])
        self.assertEqual(extract_page_images("<img src='/a.jpg'>", "http://127.0.0.1/local"), [])

    def test_unclosed_figure_and_duplicate_same_page_urls_merge_cleanly(self):
        sloppy_html = """
        <html><body>
          <img src="https://example.org/room.jpg" width="1200" height="800">
          <figure>
            <img src="https://example.org/room.jpg" alt="Twin room interior">
            <figcaption>Unclosed figure caption at EOF
        """
        items = extract_page_images(sloppy_html, "https://example.org/hostel", query="room", retrieved_at=STAMP)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["provider_rank"], 1)
        self.assertEqual((items[0]["width"], items[0]["height"]), (1200, 800))
        self.assertEqual(items[0]["alt"], "Twin room interior")
        self.assertEqual(items[0]["caption"], "Unclosed figure caption at EOF")
        self.assertEqual(items[0]["visual_category"], "interior")

    def test_project_image_candidates_rejects_bad_timestamp_and_truncates_cleanly(self):
        rows = [
            {
                "image_url": "https://example.org/1.jpg",
                "source_url": "https://example.org/p",
                "retrieved_at": "not-a-timestamp",
            },
            {
                "image_url": "https://example.org/2.jpg",
                "source_url": "https://example.org/p",
                "retrieved_at": STAMP,
            },
            {
                "image_url": "https://example.org/3.jpg",
                "source_url": "https://example.org/p",
                "retrieved_at": STAMP,
            },
        ]
        cands, gaps = project_image_candidates("searxng_images", rows, max_results=1)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["image_url"], "https://example.org/2.jpg")
        self.assertEqual(cands[0]["provider_rank"], 2)
        self.assertEqual(
            [g["code"] for g in gaps],
            ["candidate_timestamp_invalid", "page_truncated"],
        )


class ResilienceAndBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_partial_success_resilience_when_searxng_fails_or_is_unconfigured(self):
        html = """
        <html><head><title>Repo Docs</title></head><body>
          <h2>Architecture Overview</h2>
          <figure>
            <img src="https://user-images.githubusercontent.com/1/arch-screenshot.png" alt="UI screenshot" width="1280" height="800">
            <figcaption>Main workspace UI screenshot</figcaption>
          </figure>
        </body></html>
        """
        unconfigured_searx = SearXNGImageProvider(host_ctx={"searxng_url": None})
        page_provider = PageImageProvider(
            [{"url": "https://github.com/example/project", "html": html}]
        )
        self.assertIsInstance(page_provider, ImageSearchProvider)

        reply = await discover_images(
            "example project screenshot",
            host_ctx=make_host_ctx(),
            providers=[unconfigured_searx, page_provider],
            mode="coverage",
        )
        self.assertEqual(reply.status, "partial")
        reply.validate()
        self.assertEqual(len(reply.data["candidates"]), 1)
        self.assertEqual(
            reply.data["candidates"][0]["image_url"],
            "https://user-images.githubusercontent.com/1/arch-screenshot.png",
        )
        self.assertEqual(reply.data["candidates"][0]["visual_category"], "screenshot")
        self.assertFalse(reply.data["visual_verified"])
        self.assertEqual(reply.gaps[0]["provider"], "searxng_images")

        # Exploding provider also never breaks subsequent provider results.
        class ExplodingImageProvider:
            name = "broken_images"

            async def search_images(self, query, *, scope, budget, cancel=None):
                raise RuntimeError("private internal traceback")

        reply2 = await ImageSearchService([ExplodingImageProvider(), page_provider]).search_images(
            "example project screenshot",
            host_ctx=make_host_ctx(),
            mode="coverage",
        )
        self.assertEqual(reply2.status, "partial")
        self.assertEqual(len(reply2.data["candidates"]), 1)
        self.assertEqual(reply2.gaps[0], {"provider": "broken_images", "code": "provider_failed"})
        self.assertNotIn("private internal traceback", str(reply2.to_dict()))

    async def test_timeout_cancellation_and_model_binding_stripping(self):
        class SlowImageProvider:
            name = "slow_images"

            async def search_images(self, query, *, scope, budget, cancel=None):
                await asyncio.sleep(1.0)
                return CapabilityResult("empty", None, (), (), (), None)

        page_provider = PageImageProvider([
            {
                "url": "https://example.org/gallery",
                "html": '<figure><img src="https://example.org/item.jpg" width="800" height="600"><figcaption>Product photo</figcaption></figure>',
            }
        ])
        ctx = make_host_ctx(budget={"provider_requests": 2, "timeout_s": 0.04, "max_results": 5})
        reply = await discover_images(
            {"query": "camera", "owner_ref": "injected-attacker", "credential_ref": "stolen"},
            host_ctx=ctx,
            providers=[SlowImageProvider(), page_provider],
        )
        self.assertEqual(reply.status, "partial")
        self.assertEqual(reply.gaps[0], {"provider": "slow_images", "code": "timeout"})
        self.assertEqual(len(reply.data["candidates"]), 1)
        self.assertEqual(reply.data["candidates"][0]["query"], "camera")

        # Cooperative cancel after first provider stops second provider while keeping partial candidates.
        cancel_event = asyncio.Event()

        class CancellingFirstProvider:
            name = "first_images"

            async def search_images(self, query, *, scope, budget, cancel=None):
                res = await page_provider.search_images(query, scope=scope, budget=budget, cancel=cancel)
                cancel_event.set()
                return res

        second_calls = []

        class UnusedSecondProvider:
            name = "second_images"

            async def search_images(self, query, *, scope, budget, cancel=None):
                second_calls.append(query)
                return CapabilityResult("empty", None, (), (), (), None)

        cancelled_reply = await discover_images(
            "camera",
            host_ctx=make_host_ctx(cancel=cancel_event),
            providers=[CancellingFirstProvider(), UnusedSecondProvider()],
        )
        self.assertEqual(cancelled_reply.status, "partial")
        self.assertEqual(len(cancelled_reply.data["candidates"]), 1)
        self.assertEqual(second_calls, [])
        self.assertIn("cancelled", [g["code"] for g in cancelled_reply.gaps])

        # Pre-cancelled makes zero calls.
        pre_cancel = asyncio.Event()
        pre_cancel.set()
        pre_reply = await discover_images(
            "camera",
            host_ctx=make_host_ctx(cancel=pre_cancel),
            providers=[UnusedSecondProvider()],
        )
        self.assertEqual(pre_reply.status, "partial")
        self.assertEqual(second_calls, [])

    def test_existing_web_search_default_providers_remain_untouched(self):
        providers = mcp_server.default_providers({})
        self.assertEqual([p.name for p in providers], ["ddg_html", "openalex", "crossref"])

    async def test_page_image_provider_fetch_port_enforces_redirect_safety_and_partial_resilience(self):
        class FakeFetchPort:
            async def fetch(self, url, *, host_ctx, budget):
                if "unsafe-redirect" in url:
                    return {
                        "status_code": 200,
                        "final_url": "http://127.0.0.1/internal",
                        "redirect_chain": [url, "http://127.0.0.1/internal"],
                        "mime": "text/html",
                        "body": b'<img src="https://example.org/leak.jpg" width="800" height="600">',
                    }
                return {
                    "status_code": 200,
                    "final_url": url,
                    "redirect_chain": (),
                    "mime": "text/html; charset=utf-8",
                    "body": (
                        b'<html><body><figure><img src="https://example.org/campus-ext.jpg" '
                        b'width="1200" height="800"><figcaption>Building exterior</figcaption>'
                        b'</figure></body></html>'
                    ),
                }

        ctx = make_host_ctx()
        unconf = await PageImageProvider().search_images(
            "campus",
            scope={"access": "public"},
            budget=ctx["budget"],
        )
        self.assertEqual(unconf.status, "unavailable")
        self.assertEqual(unconf.gaps[0]["code"], "page_sources_unconfigured")

        prov = PageImageProvider(
            fetch_port=FakeFetchPort(),
            urls=("https://example.org/unsafe-redirect", "https://example.org/campus"),
            host_ctx=ctx,
        )
        res = await prov.search_images("campus", scope={"access": "public"}, budget=ctx["budget"])
        self.assertEqual(res.status, "partial")
        self.assertEqual(len(res.data["candidates"]), 1)
        self.assertEqual(res.data["candidates"][0]["image_url"], "https://example.org/campus-ext.jpg")
        self.assertEqual(res.gaps, ({"provider": "page_extract", "code": "unsafe_redirect"},))


if __name__ == "__main__":
    unittest.main()
