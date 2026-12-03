"""Optional, replaceable SearXNG JSON image provider over NativeHTTP.

Queries a host-configured public SearXNG `/search?format=json&categories=images`
endpoint via `SearXNGNativeHTTP` (a `NativeHTTP` subclass reusing `PublicHTTP`,
`PinnedTransport`, isolated subprocess DNS, redirect refusal, and byte/deadline
caps). When neither `host_ctx['searxng_url']` nor `SEARXNG_BASE_URL` is configured,
`search_images` cleanly returns `CapabilityResult('unavailable', ...)` with zero
network I/O so default web search and page image extraction continue uninterrupted.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
import json
import os
import re
import time
from urllib.parse import urlencode, urlsplit, urlunsplit

from adapters.capability_contracts import CapabilityResult
from adapters.p34_host.http import PinnedTransport, PublicHTTP
from adapters.public_research.evidence import public_url
from ._academic import reject_constant
from ._common import (
    authorization_error,
    cancelled,
    failure,
    positive_budget,
    public_scope,
    retrieved_now,
    timeout_budget,
)
from .image_base import (
     canonicalize_engine,
    clean_license,
    normalize_image_candidate,
    parse_dimensions,
)
from .native_http import NativeHTTP, NativeHTTPError, resolve

SUPPORTED_IMAGE_ENGINES = ("google", "bing", "brave", "wikimedia")

SEARXNG_ENGINE_WIRE_NAMES = {
    "google": "google images",
    "google images": "google images",
    "google_images": "google images",
    "google.images": "google images",
    "bing": "bing images",
    "bing images": "bing images",
    "bing_images": "bing images",
    "bing.images": "bing images",
    "brave": "brave.images",
    "brave.images": "brave.images",
    "brave images": "brave.images",
    "brave_images": "brave.images",
    "wikimedia": "wikimedia",
    "wikimedia commons": "wikimedia",
    "wikimedia_commons": "wikimedia",
    "duckduckgo": "duckduckgo images",
    "duckduckgo images": "duckduckgo images",
    "qwant": "qwant images",
    "qwant images": "qwant images",
}

MAX_SEARXNG_BYTES = 500_000
DEFAULT_SEARXNG_BYTES = 200_000
DEFAULT_MAX_RESULTS = 20
DEFAULT_TIMEOUT_S = 10.0
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "AssistHub-SearchEvidence/1.0",
}

_ENGINE_PARAM_RE = re.compile(r"^[A-Za-z0-9_., -]{1,256}$")


def normalize_searxng_endpoint(raw_url: object) -> str:
    """Validate a host-configured SearXNG base/search URL and normalize to `/search`."""
    if not isinstance(raw_url, str):
        raise ValueError("invalid_endpoint")
    candidate = raw_url.strip()
    if (
        not candidate
        or len(candidate) > 2048
        or "\\" in candidate
        or any(ord(c) <= 32 or ord(c) == 127 for c in candidate)
    ):
        raise ValueError("unsafe_endpoint")
    parsed = urlsplit(candidate)
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("unsafe_endpoint")
    if not public_url(candidate):
        raise ValueError("unsafe_endpoint")
    host = parsed.hostname.lower().rstrip(".")
    if ":" in host:
        host = "[" + host + "]"
    port = parsed.port
    if port is not None and not (
        (parsed.scheme.lower() == "https" and port == 443)
        or (parsed.scheme.lower() == "http" and port == 80)
    ):
        host += ":" + str(port)
    path = (parsed.path or "").rstrip("/")
    if not path.endswith("/search"):
        path = path + "/search"
    return urlunsplit((parsed.scheme.lower(), host, path, "", ""))


def _parse_engine_tokens(values: object) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        items = [part.strip() for part in values.split(",") if part.strip()]
    elif isinstance(values, (list, tuple, set, frozenset)):
        items = [str(part).strip() for part in values if isinstance(part, str) and part.strip()]
    else:
        raise ValueError("invalid_engines")
    return items


def select_searxng_engines(
    requested: Sequence[str] | str | None = None,
    *,
    available: Sequence[str] | str | None = None,
) -> tuple[str, ...]:
    """Select SearXNG wire engine names (`google`/`bing`/`brave`/`wikimedia`, etc.).

    When `available` is provided (engines supported by the configured SearXNG
    instance), filters to the intersection supported by that instance.
    """
    req_tokens = _parse_engine_tokens(requested) if requested is not None else list(SUPPORTED_IMAGE_ENGINES)
    avail_canon: set[str] | None = None
    avail_wire_by_canon: dict[str, str] = {}
    if available is not None:
        avail_canon = set()
        for tok in _parse_engine_tokens(available):
            low = tok.lower()
            if low in SEARXNG_ENGINE_WIRE_NAMES:
                canon = canonicalize_engine(low)
                if canon:
                    avail_canon.add(canon)
                    avail_wire_by_canon.setdefault(canon, tok if "." in tok or " " in tok else SEARXNG_ENGINE_WIRE_NAMES[low])
            elif re.fullmatch(r"[a-z0-9._ -]{1,64}", low) and not low.endswith(" text"):
                canon = canonicalize_engine(low)
                if canon in SUPPORTED_IMAGE_ENGINES:
                    avail_canon.add(canon)
                    avail_wire_by_canon.setdefault(canon, SEARXNG_ENGINE_WIRE_NAMES[canon])

    selected: list[str] = []
    for tok in req_tokens:
        low = tok.lower()
        canon = canonicalize_engine(low)
        if not canon:
            continue
        if avail_canon is not None and canon not in avail_canon:
            continue
        wire = avail_wire_by_canon.get(canon) or SEARXNG_ENGINE_WIRE_NAMES.get(low) or SEARXNG_ENGINE_WIRE_NAMES.get(canon)
        if wire is None:
            if re.fullmatch(r"[a-z0-9._ -]{1,64}", low):
                wire = low
            else:
                continue
        if wire not in selected:
            selected.append(wire)
    return tuple(selected)


class SearXNGNativeHTTP(NativeHTTP):
    """Bounded anonymous GET bound to one configured public SearXNG `/search` URL."""

    def __init__(self, base_url: str, *, transport=None, resolver=None):
        self.endpoint = normalize_searxng_endpoint(base_url)
        self.provider = "searxng_images"
        self.http = PublicHTTP(
            transport=transport if transport is not None else PinnedTransport(),
            resolver=resolver if resolver is not None else resolve,
        )

    async def get(self, url, *, params, headers, timeout_s, max_bytes):
        if not isinstance(url, str) or url != self.endpoint:
            raise NativeHTTPError("invalid_endpoint")
        try:
            timeout_budget({"timeout_s": timeout_s})
            positive_budget({"max_bytes": max_bytes}, "max_bytes", MAX_SEARXNG_BYTES)
            if not isinstance(params, Mapping):
                raise ValueError("invalid_params")
            allowed_keys = {"q", "format", "categories", "engines", "pageno"}
            required_keys = {"q", "format", "categories"}
            if not required_keys.issubset(params.keys()) or not set(params.keys()).issubset(allowed_keys):
                raise ValueError("invalid_params")
            clean_params: dict[str, object] = {}
            query = params["q"]
            if (
                not isinstance(query, str)
                or not query.strip()
                or len(query) > 8000
                or any(ord(c) < 32 or ord(c) == 127 for c in query)
            ):
                raise ValueError("invalid_params")
            if params["format"] != "json" or params["categories"] != "images":
                raise ValueError("invalid_params")
            clean_params["q"] = query
            clean_params["format"] = "json"
            clean_params["categories"] = "images"
            if "engines" in params:
                eng = params["engines"]
                if not isinstance(eng, str) or not _ENGINE_PARAM_RE.fullmatch(eng):
                    raise ValueError("invalid_params")
                clean_params["engines"] = eng
            if "pageno" in params:
                clean_params["pageno"] = positive_budget(params, "pageno", 50)
            if not isinstance(headers, Mapping):
                raise ValueError("invalid_headers")
            headers_dict = dict(headers)
            if (
                any(
                    not isinstance(k, str)
                    or k.lower() not in ("accept", "user-agent")
                    or not isinstance(v, str)
                    or not v.strip()
                    or len(v) > 512
                    or any(ord(c) < 32 or ord(c) == 127 for c in v)
                    for k, v in headers_dict.items()
                )
                or len({k.lower() for k in headers_dict}) != len(headers_dict)
            ):
                raise ValueError("invalid_headers")
            target = self.endpoint + "?" + urlencode(clean_params)
        except (ValueError, TypeError, UnicodeError):
            raise NativeHTTPError("invalid_request") from None

        deadline = time.monotonic() + timeout_s
        return await asyncio.to_thread(self._get, target, headers_dict, max_bytes, deadline)


def _protocol_url(raw: object) -> str | None:
    """Upgrade protocol-relative '//host/path' URLs returned by upstream engines."""
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if val.startswith("//") and not val.startswith("///"):
        return "https:" + val
    return val


class SearXNGImageProvider:
    """Optional SearXNG image discovery provider (`format=json&categories=images`)."""

    name = "searxng_images"

    def __init__(
        self,
        searxng_url: str | Mapping | object | None = None,
        *,
        http=None,
        host_ctx: Mapping | None = None,
        engines: Sequence[str] | str | None = None,
        available_engines: Sequence[str] | str | None = None,
        use_env: bool = True,
        transport=None,
        resolver=None,
    ):
        # Support flexible construction: positional URL, positional host_ctx, or positional HTTP port.
        if isinstance(searxng_url, Mapping) and host_ctx is None:
            host_ctx = searxng_url
            searxng_url = None
        elif (
            searxng_url is not None
            and not isinstance(searxng_url, str)
            and callable(getattr(searxng_url, "get", None))
            and http is None
        ):
            http = searxng_url
            searxng_url = None

        self._explicit_http = http
        self._explicit_url = searxng_url
        self._host_ctx = dict(host_ctx) if isinstance(host_ctx, Mapping) else None
        self._engines = engines
        self._available_engines = available_engines
        self._use_env = use_env
        self._transport = transport
        self._resolver = resolver

    def _resolve_port_and_engines(self, call_host_ctx: Mapping | None = None):
        ctx = dict(self._host_ctx or {})
        if isinstance(call_host_ctx, Mapping):
            ctx.update(call_host_ctx)

        req_engines = self._engines
        if req_engines is None and "searxng_engines" in ctx:
            req_engines = ctx["searxng_engines"]
        if req_engines is None and self._use_env:
            env_eng = os.environ.get("SEARXNG_IMAGE_ENGINES")
            if env_eng and env_eng.strip():
                req_engines = env_eng

        avail_engines = self._available_engines
        if avail_engines is None and "searxng_available_engines" in ctx:
            avail_engines = ctx["searxng_available_engines"]

        engines_param: str | None = None
        if req_engines is not None or avail_engines is not None:
            chosen = select_searxng_engines(req_engines, available=avail_engines)
            if not chosen:
                return None, None, None, "engines_unavailable"
            engines_param = ",".join(chosen)

        http = self._explicit_http
        if http is None and "searxng_http" in ctx:
            if ctx["searxng_http"] is None:
                return None, None, None, "searxng_unconfigured"
            http = ctx["searxng_http"]

        raw_url = self._explicit_url
        if raw_url is None:
            if "searxng_url" in ctx:
                raw_url = ctx["searxng_url"]
                if raw_url is None or (isinstance(raw_url, str) and not raw_url.strip()):
                    if http is None:
                        return None, None, None, "searxng_unconfigured"
            elif self._use_env:
                raw_url = os.environ.get("SEARXNG_BASE_URL")

        if http is not None:
            if isinstance(raw_url, str) and raw_url.strip():
                try:
                    endpoint = normalize_searxng_endpoint(raw_url)
                except ValueError:
                    return None, None, None, "unsafe_endpoint"
            else:
                endpoint = getattr(http, "endpoint", "https://searx.example.org/search")
            return http, endpoint, engines_param, None

        if raw_url is None or (isinstance(raw_url, str) and not raw_url.strip()):
            return None, None, None, "searxng_unconfigured"

        try:
            native_port = SearXNGNativeHTTP(
                raw_url,
                transport=self._transport,
                resolver=self._resolver,
            )
        except ValueError:
            return None, None, None, "unsafe_endpoint"
        return native_port, native_port.endpoint, engines_param, None

    async def search_images(
        self,
        query: str,
        *,
        scope,
        budget,
        cancel=None,
        host_ctx: Mapping | None = None,
    ) -> CapabilityResult:
        if cancelled(cancel):
            return failure(self.name, "cancelled", "partial")

        http, endpoint, engines_param, config_gap = self._resolve_port_and_engines(host_ctx)
        if config_gap is not None:
            return failure(self.name, config_gap, "unavailable")

        try:
            if (
                not isinstance(query, str)
                or not query.strip()
                or len(query) > 8000
                or any(ord(c) < 32 or ord(c) == 127 for c in query)
            ):
                raise ValueError("invalid_query")
            domains = public_scope(scope)
            if not isinstance(budget, Mapping):
                raise ValueError("invalid_budget")
            if "provider_requests" in budget:
                req_limit = budget["provider_requests"]
                if type(req_limit) is not int or req_limit < 0:
                    raise ValueError("invalid_budget")
                if req_limit == 0:
                    return failure(self.name, "budget_exhausted", "partial")
            max_key = "max_results" if "max_results" in budget else ("limit" if "limit" in budget else None)
            maximum = (
                positive_budget(budget, max_key, 100)
                if max_key is not None
                else DEFAULT_MAX_RESULTS
            )
            max_bytes = (
                positive_budget(budget, "max_bytes", MAX_SEARXNG_BYTES)
                if "max_bytes" in budget
                else DEFAULT_SEARXNG_BYTES
            )
            timeout = (
                timeout_budget(budget)
                if "timeout_s" in budget
                else DEFAULT_TIMEOUT_S
            )
            pageno = (
                positive_budget(budget, "pageno", 50)
                if "pageno" in budget
                else None
            )
        except (ValueError, TypeError, KeyError):
            return failure(self.name, "invalid_request_or_budget")

        params: dict[str, object] = {
            "q": query.strip(),
            "format": "json",
            "categories": "images",
        }
        if engines_param is not None:
            params["engines"] = engines_param
        if pageno is not None:
            params["pageno"] = pageno

        try:
            response = await asyncio.wait_for(
                http.get(
                    endpoint,
                    params=params,
                    headers=dict(HEADERS),
                    timeout_s=timeout,
                    max_bytes=max_bytes,
                ),
                timeout,
            )
            status = response.status
            if status in (401, 403):
                return failure(self.name, "needs_authorization", "needs_authorization")
            if status == 429:
                return failure(self.name, "rate_limited")
            if 300 <= status < 400:
                return failure(self.name, "redirect_blocked")
            if status != 200:
                return failure(self.name, "http_error")
            body = response.body
            if not isinstance(body, bytes):
                raise ValueError("invalid_body")
            if len(body) > max_bytes:
                return failure(self.name, "body_limit")

            payload = json.loads(body, parse_constant=reject_constant)
            if not isinstance(payload, Mapping) or "error" in payload or "errors" in payload:
                raise ValueError("invalid_envelope")
            raw_results = payload.get("results")
            if not isinstance(raw_results, list) or len(raw_results) > 500:
                raise ValueError("invalid_results")

            gaps: list[dict] = []
            unresponsive = payload.get("unresponsive_engines")
            if isinstance(unresponsive, list):
                for entry in unresponsive[:32]:
                    eng_raw = entry[0] if isinstance(entry, (list, tuple)) and entry else entry
                    eng_name = canonicalize_engine(eng_raw)
                    gap = {"provider": self.name, "code": "engine_unresponsive"}
                    if eng_name:
                        gap["engine"] = eng_name
                    gaps.append(gap)

            stamp = retrieved_now()
            clean_query = query.strip()
            candidates: list[dict] = []
            for rank, item in enumerate(raw_results, 1):
                if len(candidates) >= maximum:
                    gaps.append({"provider": self.name, "code": "page_truncated"})
                    break
                if not isinstance(item, Mapping):
                    gaps.append({"provider": self.name, "code": "candidate_rejected"})
                    continue
                img_src = _protocol_url(item.get("img_src") or item.get("image"))
                src_url = _protocol_url(item.get("url") or item.get("source_url"))
                thumb_src = _protocol_url(item.get("thumbnail_src") or item.get("thumbnail"))
                w, h = parse_dimensions(item.get("width"), item.get("height"), item.get("resolution"))
                # Filter explicit 1x1 tracking pixels even if returned by an upstream engine.
                if (w is not None and w <= 1) or (h is not None and h <= 1):
                    gaps.append({"provider": self.name, "code": "candidate_rejected"})
                    continue
                cand = normalize_image_candidate(
                    item,
                    image_url=img_src,
                    source_url=src_url,
                    thumbnail_url=thumb_src,
                    title=item.get("title") if isinstance(item.get("title"), str) else "",
                    caption=item.get("content") if isinstance(item.get("content"), str) else (
                        item.get("caption") if isinstance(item.get("caption"), str) else ""
                    ),
                    alt=item.get("alt") if isinstance(item.get("alt"), str) else "",
                    width=w,
                    height=h,
                    license=clean_license(item.get("license")),
                    provider=self.name,
                    engine=item.get("engine") if isinstance(item.get("engine"), str) else None,
                    engines=item.get("engines") if isinstance(item.get("engines"), (list, tuple)) else None,
                    provider_rank=rank,
                    query=clean_query,
                    retrieved_at=stamp,
                    domains=domains,
                    allow_visual_verified=False,
                )
                if cand is None:
                    gaps.append({"provider": self.name, "code": "candidate_rejected"})
                    continue
                candidates.append(cand)

            if cancelled(cancel):
                gaps.append({"provider": self.name, "code": "cancelled"})

            if not raw_results and not gaps:
                return CapabilityResult("empty", None, (), (), (), None)

            if not candidates:
                if not gaps:
                    gaps.append({"provider": self.name, "code": "no_candidates_unconfirmed"})
                status_out = "partial" if cancelled(cancel) else "unavailable"
                return CapabilityResult(status_out, None, (), tuple(gaps), (), None)

            status_out = "partial" if gaps else "ok"
            return CapabilityResult(
                status_out,
                {
                    "candidates": candidates,
                    "body_read": False,
                    "visual_verified": False,
                },
                (),
                tuple(gaps),
                (),
                None,
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            code = getattr(
                error,
                "status_code",
                getattr(getattr(error, "response", None), "status_code", None),
            )
            if authorization_error(error):
                return failure(self.name, "needs_authorization", "needs_authorization")
            if code == 429:
                return failure(self.name, "rate_limited")
            if isinstance(error, TimeoutError):
                return failure(self.name, "timeout")
            if isinstance(error, NativeHTTPError):
                return failure(self.name, error.code)
            return failure(
                self.name,
                "transport_failed" if isinstance(error, OSError) else "response_invalid",
            )
