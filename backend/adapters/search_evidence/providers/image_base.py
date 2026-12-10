"""Image discovery port, candidate normalization, and resilient multi-provider composition.

Discovery returns response-only ImageCandidate dictionaries under capability/v1.
No image bytes are downloaded, decoded, cached, or visually verified during discovery:
`visual_verified` is strictly False unless a trusted host verifier explicitly attests
decoded/checked bytes, and `license` is populated ONLY when explicitly observed.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import datetime
import json
import re
from typing import Protocol, runtime_checkable

from adapters.capability_contracts import CapabilityResult, strip_model_supplied_bindings
from adapters.public_research.evidence import public_url
from ..evidence import canonical_url, normalized_text
from ._common import (
    authorization_error,
    cancelled,
    failure,
    positive_budget,
    public_scope,
    retrieved_now,
    timeout_budget,
)

VISUAL_CATEGORIES = frozenset((
    "exterior",
    "interior",
    "common_area",
    "product",
    "diagram",
    "screenshot",
    "other",
))

IMAGE_CANDIDATE_FIELDS = (
    "kind",
    "image_url",
    "source_url",
    "thumbnail_url",
    "title",
    "caption",
    "alt",
    "entity_hint",
    "visual_category",
    "width",
    "height",
    "license",
    "provider",
    "engine",
    "provider_rank",
    "query",
    "retrieved_at",
    "occurrences",
    "byte_sha256",
    "phash",
    "visual_verified",
    "cluster_id",
    "is_representative",
)

OCCURRENCE_FIELDS = (
    "provider",
    "engine",
    "query",
    "source_url",
    "provider_rank",
    "retrieved_at",
)

CANONICAL_ENGINES = {
    "google": "google",
    "google images": "google",
    "google_images": "google",
    "google.images": "google",
    "bing": "bing",
    "bing images": "bing",
    "bing_images": "bing",
    "bing.images": "bing",
    "brave": "brave",
    "brave.images": "brave",
    "brave images": "brave",
    "brave_images": "brave",
    "wikimedia": "wikimedia",
    "wikimedia commons": "wikimedia",
    "wikimedia_commons": "wikimedia",
    "duckduckgo": "duckduckgo",
    "duckduckgo images": "duckduckgo",
    "duckduckgo_images": "duckduckgo",
    "qwant": "qwant",
    "qwant images": "qwant",
    "qwant_images": "qwant",
}

_CATEGORY_ALIASES = {
    "exterior": "exterior",
    "facade": "exterior",
    "outside": "exterior",
    "building": "exterior",
    "interior": "interior",
    "room": "interior",
    "bedroom": "interior",
    "inside": "interior",
    "common_area": "common_area",
    "common-area": "common_area",
    "common area": "common_area",
    "lounge": "common_area",
    "lobby": "common_area",
    "pantry": "common_area",
    "product": "product",
    "hardware": "product",
    "device": "product",
    "diagram": "diagram",
    "chart": "diagram",
    "schematic": "diagram",
    "floorplan": "diagram",
    "floor_plan": "diagram",
    "architecture": "diagram",
    "screenshot": "screenshot",
    "screencap": "screenshot",
    "ui": "screenshot",
    "other": "other",
}

_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "screenshot",
        re.compile(
            r"(?:\b(?:screenshot|screencap|screen\s+capture|ui\s+preview|terminal\s+output|app\s+window)\b"
            r"|屏幕截图|界面截图|软件截图|截图)",
            re.IGNORECASE,
        ),
    ),
    (
        "diagram",
        re.compile(
            r"(?:\b(?:diagram|flowchart|schematic|floor\s*plan|site\s+plan|layout\s+plan|architecture\s+diagram"
            r"|block\s+diagram|system\s+diagram|infographic)\b"
            r"|示意图|架构图|流程图|平面图|户型图|结构图|拓扑图)",
            re.IGNORECASE,
        ),
    ),
    (
        "common_area",
        re.compile(
            r"(?:\b(?:common\s+area|common\s+room|student\s+lounge|lounge|pantry|shared\s+kitchen"
            r"|laundry\s+room|study\s+room|reading\s+room|corridor|lobby|recreation\s+room|courtyard)\b"
            r"|公共空间|公共区域|交谊厅|活动室|休息室|茶水间|共享厨房|自习室|洗衣房|大堂|走廊)",
            re.IGNORECASE,
        ),
    ),
    (
        "interior",
        re.compile(
            r"(?:\b(?:interior|bedroom|dorm\s+room|hostel\s+room|twin\s+room|single\s+room"
            r"|double\s+room|triple\s+room|quad\s+room|suite\s+interior|washroom|bathroom|inside\s+view)\b"
            r"|室内|房间|寝室|宿舍内|双人间|单人间|三人间|四人房|床位|书桌|卧室|内部环境)",
            re.IGNORECASE,
        ),
    ),
    (
        "exterior",
        re.compile(
            r"(?:\b(?:exterior|facade|building\s+exterior|building\s+view|outside\s+view"
            r"|aerial\s+view|front\s+entrance|campus\s+exterior)\b"
            r"|外观|外景|建筑外观|大楼外景|正门|鸟瞰|全景)",
            re.IGNORECASE,
        ),
    ),
    (
        "product",
        re.compile(
            r"(?:\b(?:product\s+photo|product\s+shot|product\s+view|unboxing|packaging"
            r"|front\s+panel|rear\s+panel|back\s+panel|chassis)\b"
            r"|产品图|实物图|机身|开箱|包装盒)",
            re.IGNORECASE,
        ),
    ),
)

_LICENSE_PLACEHOLDERS = frozenset((
    "",
    "-",
    "--",
    "n/a",
    "na",
    "none",
    "null",
    "unknown",
    "unspecified",
    "unverified",
    "undetermined",
    "not specified",
))

_RESOLUTION_RE = re.compile(r"^\s*(\d{1,5})\s*[x×X*]\s*(\d{1,5})\s*$")
_DIM_RE = re.compile(r"^\s*(\d{1,5})(?:\s*px)?\s*$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_PHASH_RE = re.compile(r"^[0-9a-fA-F]{16}$")


@runtime_checkable
class ImageSearchProvider(Protocol):
    """Port for bounded, replaceable image discovery providers (SEAM-V16 S1)."""

    name: str

    async def search_images(
        self,
        query: str,
        *,
        scope,
        budget,
        cancel=None,
    ) -> CapabilityResult: ...


def _clean_text(value: object, max_len: int) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else " " for ch in value)
    return normalized_text(cleaned)[:max_len]


def _valid_iso_timestamp(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.utcoffset() is None:
        return None
    return value.strip()


def canonicalize_engine(engine: object) -> str | None:
    """Normalize upstream engine identifiers (e.g. 'google images' -> 'google')."""
    if not isinstance(engine, str):
        return None
    cleaned = _clean_text(engine, 64).lower()
    if not cleaned:
        return None
    if cleaned in CANONICAL_ENGINES:
        return CANONICAL_ENGINES[cleaned]
    if re.fullmatch(r"[a-z0-9][a-z0-9._ -]{0,62}", cleaned):
        return cleaned.replace(" images", "").replace("_images", "").replace(".images", "").strip() or cleaned
    return None


def clean_license(value: object) -> str | None:
    """Preserve license ONLY when explicitly observed; reject placeholders."""
    if not isinstance(value, str):
        return None
    cleaned = _clean_text(value, 200)
    if not cleaned or cleaned.lower() in _LICENSE_PLACEHOLDERS:
        return None
    return cleaned


def _parse_single_dim(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 0 < value <= 65535 else None
    if isinstance(value, float):
        if value.is_integer() and 0 < int(value) <= 65535:
            return int(value)
        return None
    if isinstance(value, str):
        # Never treat CSS percentages like '100%' or 'auto' as pixel dimensions.
        match = _DIM_RE.match(value)
        if match:
            parsed = int(match.group(1))
            return parsed if 0 < parsed <= 65535 else None
    return None


def parse_dimensions(
    width: object = None,
    height: object = None,
    resolution: object = None,
) -> tuple[int | None, int | None]:
    """Parse explicit positive integer pixel dimensions or 'WxH' resolution."""
    w = _parse_single_dim(width)
    h = _parse_single_dim(height)
    if (w is None or h is None) and isinstance(resolution, str):
        match = _RESOLUTION_RE.match(resolution)
        if match:
            rw, rh = int(match.group(1)), int(match.group(2))
            if w is None and 0 < rw <= 65535:
                w = rw
            if h is None and 0 < rh <= 65535:
                h = rh
    return w, h


def canonical_public_image_url(url: object, domains: Sequence[str] = ()) -> str | None:
    """Validate public HTTP(S) target and canonicalize tracking parameters."""
    if not isinstance(url, str):
        return None
    candidate = url.strip()
    if (
        not candidate
        or len(candidate) > 4096
        or "\\" in candidate
        or any(ord(c) < 32 or ord(c) == 127 for c in candidate)
    ):
        return None
    if " " in candidate:
        candidate = candidate.replace(" ", "%20")
    try:
        canon = canonical_url(candidate)
    except ValueError:
        return None
    if not public_url(canon, domains):
        return None
    return canon


def infer_visual_category(*texts: object) -> str | None:
    """Conservatively infer a SEAM-V16 visual_category from observed image context."""
    combined = " ".join(_clean_text(t, 1000) for t in texts if isinstance(t, str) and t.strip())
    if not combined:
        return None
    for category, pattern in _CATEGORY_PATTERNS:
        if pattern.search(combined):
            return category
    return None


def _normalize_visual_category(
    explicit: object,
    *,
    caption: str,
    alt: str,
    title: str,
    infer: bool,
) -> str | None:
    if isinstance(explicit, str) and explicit.strip():
        key = _clean_text(explicit, 64).lower()
        if key in VISUAL_CATEGORIES:
            return key
        if key in _CATEGORY_ALIASES:
            return _CATEGORY_ALIASES[key]
    if infer:
        return infer_visual_category(caption, alt, title)
    return None


def _normalize_occurrence(
    raw_occ: Mapping,
    *,
    default_provider: str,
    default_engine: str | None,
    default_query: str,
    default_source_url: str,
    default_rank: int,
    default_retrieved_at: str,
    domains: Sequence[str],
) -> dict | None:
    if not isinstance(raw_occ, Mapping):
        return None
    prov = _clean_text(raw_occ.get("provider") or default_provider, 64)
    if not prov:
        return None
    eng_raw = raw_occ.get("engine", default_engine)
    eng = canonicalize_engine(eng_raw) if eng_raw is not None else None
    q_raw = raw_occ.get("query")
    query_str = _clean_text(q_raw, 8000) if isinstance(q_raw, str) else default_query
    src_raw = raw_occ.get("source_url")
    src = canonical_public_image_url(src_raw, domains) if src_raw is not None else default_source_url
    if not src:
        return None
    rank_raw = raw_occ.get("provider_rank")
    rank = rank_raw if type(rank_raw) is int and rank_raw >= 1 else default_rank
    stamp = _valid_iso_timestamp(raw_occ.get("retrieved_at")) or default_retrieved_at
    return {
        "provider": prov,
        "engine": eng,
        "query": query_str,
        "source_url": src,
        "provider_rank": rank,
        "retrieved_at": stamp,
    }


def normalize_image_candidate(
    raw: Mapping | None = None,
    *,
    image_url: str | None = None,
    source_url: str | None = None,
    thumbnail_url: str | None = None,
    title: str | None = None,
    caption: str | None = None,
    alt: str | None = None,
    entity_hint: str | None = None,
    visual_category: str | None = None,
    width: int | str | None = None,
    height: int | str | None = None,
    resolution: str | None = None,
    license: str | None = None,
    provider: str | None = None,
    engine: str | None = None,
    engines: Sequence[str] | None = None,
    provider_rank: int | None = None,
    query: str | None = None,
    retrieved_at: str | None = None,
    occurrences: Sequence[Mapping] | None = None,
    byte_sha256: str | None = None,
    phash: str | None = None,
    visual_verified: bool = False,
    cluster_id: str | None = None,
    is_representative: bool | None = None,
    domains: Sequence[str] = (),
    infer_category: bool = True,
    allow_visual_verified: bool = False,
    strict: bool = False,
) -> dict | None:
    """Normalize an ImageCandidate dict matching SEAM-V16 S1.

    Returns None (or raises ValueError if strict=True) when image_url, source_url,
    or provider is missing or fails public HTTP(S) URL safety checks.
    Never claims `visual_verified=True` without explicit host verification grant
    and actual `byte_sha256`. Never fabricates `license`.
    """
    if raw is not None and not isinstance(raw, Mapping):
        if strict:
            raise ValueError("invalid_image_candidate")
        return None
    data = dict(raw) if isinstance(raw, Mapping) else {}

    def pick(override, *keys):
        if override is not None:
            return override
        for key in keys:
            if key in data and data[key] is not None:
                return data[key]
        return None

    canon_img = canonical_public_image_url(
        pick(image_url, "image_url", "img_src", "src"),
        domains,
    )
    canon_src = canonical_public_image_url(
        pick(source_url, "source_url", "page_url", "url"),
        domains,
    )
    prov = _clean_text(pick(provider, "provider"), 64)
    if not canon_img or not canon_src or not prov:
        if strict:
            raise ValueError("unsafe_or_incomplete_image_candidate")
        return None

    raw_thumb = pick(thumbnail_url, "thumbnail_url", "thumbnail_src", "thumbnail")
    canon_thumb = canonical_public_image_url(raw_thumb, domains) if raw_thumb is not None else None
    if canon_thumb == canon_img:
        canon_thumb = None

    clean_title = _clean_text(pick(title, "title") or "", 300)
    clean_caption = _clean_text(pick(caption, "caption", "content", "snippet") or "", 1000)
    clean_alt = _clean_text(pick(alt, "alt") or "", 500)

    raw_entity = pick(entity_hint, "entity_hint")
    clean_entity = _clean_text(raw_entity, 300) if isinstance(raw_entity, str) else ""
    final_entity = clean_entity or None

    final_category = _normalize_visual_category(
        pick(visual_category, "visual_category"),
        caption=clean_caption,
        alt=clean_alt,
        title=clean_title,
        infer=infer_category,
    )

    final_w, final_h = parse_dimensions(
        pick(width, "width"),
        pick(height, "height"),
        pick(resolution, "resolution"),
    )

    final_license = clean_license(pick(license, "license"))

    raw_engine = pick(engine, "engine")
    raw_engines = pick(engines, "engines")
    engine_list: list[str] = []
    if isinstance(raw_engines, (list, tuple)):
        for item in raw_engines:
            ce = canonicalize_engine(item)
            if ce and ce not in engine_list:
                engine_list.append(ce)
    primary_engine = canonicalize_engine(raw_engine)
    if primary_engine is None and engine_list:
        primary_engine = engine_list[0]
    elif primary_engine and primary_engine not in engine_list:
        engine_list.insert(0, primary_engine)

    raw_rank = pick(provider_rank, "provider_rank", "rank")
    if isinstance(raw_rank, bool) or not isinstance(raw_rank, int) or raw_rank < 1:
        if raw_rank is not None and strict:
            raise ValueError("invalid_provider_rank")
        final_rank = 1
    else:
        final_rank = raw_rank

    raw_query = query if query is not None else data.get("query", "")
    if not isinstance(raw_query, str) or any(ord(c) < 32 or ord(c) == 127 for c in raw_query):
        if strict:
            raise ValueError("invalid_query")
        final_query = _clean_text(raw_query, 8000) if isinstance(raw_query, str) else ""
    else:
        final_query = raw_query.strip()[:8000]

    raw_stamp = pick(retrieved_at, "retrieved_at")
    if raw_stamp is not None:
        final_stamp = _valid_iso_timestamp(raw_stamp)
        if final_stamp is None:
            if strict:
                raise ValueError("invalid_retrieved_at")
            final_stamp = retrieved_now()
    else:
        final_stamp = retrieved_now()

    raw_sha = pick(byte_sha256, "byte_sha256")
    final_sha = raw_sha.lower() if isinstance(raw_sha, str) and _SHA256_RE.match(raw_sha) else None

    raw_phash = pick(phash, "phash")
    final_phash = raw_phash.lower() if isinstance(raw_phash, str) and _PHASH_RE.match(raw_phash) else None

    # Never claim visual verification without an explicit trusted host flag AND real byte hash.
    requested_verified = visual_verified if visual_verified is not False else bool(data.get("visual_verified") is True)
    final_verified = bool(allow_visual_verified and final_sha is not None and requested_verified is True)

    raw_cluster = pick(cluster_id, "cluster_id")
    clean_cluster = _clean_text(raw_cluster, 128) if isinstance(raw_cluster, str) else ""
    final_cluster = clean_cluster or None

    raw_rep = is_representative if is_representative is not None else data.get("is_representative")
    final_rep = raw_rep if isinstance(raw_rep, bool) else True

    final_occurrences: list[dict] = []
    seen_occ: set[str] = set()

    def add_occ(occ_dict: dict | None) -> None:
        if occ_dict is None:
            return
        key = json.dumps(occ_dict, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if key not in seen_occ:
            seen_occ.add(key)
            final_occurrences.append(occ_dict)

    raw_occs = occurrences if occurrences is not None else data.get("occurrences")
    if isinstance(raw_occs, (list, tuple)):
        for occ_item in raw_occs:
            add_occ(
                _normalize_occurrence(
                    occ_item,
                    default_provider=prov,
                    default_engine=primary_engine,
                    default_query=final_query,
                    default_source_url=canon_src,
                    default_rank=final_rank,
                    default_retrieved_at=final_stamp,
                    domains=domains,
                )
            )

    if engine_list and not final_occurrences:
        positions = data.get("positions")
        for idx_eng, eng_name in enumerate(engine_list):
            eng_rank = final_rank
            if (
                isinstance(positions, (list, tuple))
                and idx_eng < len(positions)
                and type(positions[idx_eng]) is int
                and positions[idx_eng] >= 1
            ):
                eng_rank = positions[idx_eng]
            add_occ({
                "provider": prov,
                "engine": eng_name,
                "query": final_query,
                "source_url": canon_src,
                "provider_rank": eng_rank,
                "retrieved_at": final_stamp,
            })

    if not final_occurrences:
        add_occ({
            "provider": prov,
            "engine": primary_engine,
            "query": final_query,
            "source_url": canon_src,
            "provider_rank": final_rank,
            "retrieved_at": final_stamp,
        })

    return {
        "kind": "image",
        "image_url": canon_img,
        "source_url": canon_src,
        "thumbnail_url": canon_thumb,
        "title": clean_title,
        "caption": clean_caption,
        "alt": clean_alt,
        "entity_hint": final_entity,
        "visual_category": final_category,
        "width": final_w,
        "height": final_h,
        "license": final_license,
        "provider": prov,
        "engine": primary_engine,
        "provider_rank": final_rank,
        "query": final_query,
        "retrieved_at": final_stamp,
        "occurrences": final_occurrences,
        "byte_sha256": final_sha,
        "phash": final_phash,
        "visual_verified": final_verified,
        "cluster_id": final_cluster,
        "is_representative": final_rep,
    }


def project_image_candidates(
    provider_name: str,
    rows: Sequence[Mapping],
    domains: Sequence[str] = (),
    *,
    query: str = "",
    retrieved_at: str | None = None,
    max_results: int = 100,
) -> tuple[list[dict], list[dict]]:
    """Project raw image rows into canonical ImageCandidates with explicit rejection gaps."""
    if not isinstance(rows, (list, tuple)) or len(rows) > 200:
        raise ValueError("invalid_image_candidates")
    candidates: list[dict] = []
    gaps: list[dict] = []
    stamp = _valid_iso_timestamp(retrieved_at) or retrieved_now()
    for idx, row in enumerate(rows, 1):
        if len(candidates) >= max_results:
            gaps.append({"provider": provider_name, "code": "page_truncated"})
            break
        if not isinstance(row, Mapping):
            gaps.append({"provider": provider_name, "code": "candidate_rejected"})
            continue
        raw_stamp = row.get("retrieved_at")
        if raw_stamp is not None and _valid_iso_timestamp(raw_stamp) is None:
            gaps.append({"provider": provider_name, "code": "candidate_timestamp_invalid"})
            continue
        rank = row.get("provider_rank", row.get("rank"))
        effective_rank = rank if type(rank) is int and rank >= 1 else idx
        cand = normalize_image_candidate(
            row,
            provider=provider_name,
            provider_rank=effective_rank,
            query=row.get("query") if isinstance(row.get("query"), str) else query,
            retrieved_at=raw_stamp if raw_stamp is not None else stamp,
            domains=domains,
            allow_visual_verified=False,
        )
        if cand is None:
            gaps.append({"provider": provider_name, "code": "candidate_rejected"})
            continue
        candidates.append(cand)
    return candidates, gaps


class ImageSearchService:
    """Trusted-host composition of bounded, partial-failure-resilient image providers."""

    def __init__(self, providers: Sequence[ImageSearchProvider]):
        self.providers = tuple(providers)
        names = [getattr(p, "name", None) for p in self.providers]
        if any(not isinstance(n, str) or not n.strip() for n in names) or len(set(names)) != len(names):
            raise ValueError("image providers require unique names")

    async def search_images(
        self,
        query: str,
        *,
        host_ctx: Mapping,
        mode: str = "coverage",
    ) -> CapabilityResult:
        try:
            cleaned_q = strip_model_supplied_bindings({"query": query})["query"]
            if isinstance(cleaned_q, Mapping):
                cleaned_q = cleaned_q.get("query")
            if (
                not isinstance(cleaned_q, str)
                or not cleaned_q.strip()
                or len(cleaned_q) > 8000
                or any(ord(c) < 32 or ord(c) == 127 for c in cleaned_q)
            ):
                raise ValueError("invalid_query")
            if mode not in ("lookup", "coverage"):
                raise ValueError("invalid_mode")
            if not isinstance(host_ctx, Mapping):
                raise ValueError("trusted_host_required")
            owner, task = host_ctx.get("owner_ref"), host_ctx.get("task_ref")
            if any(not isinstance(v, str) or not v.strip() for v in (owner, task)):
                raise ValueError("trusted_bindings_required")
            trusted_scope = deepcopy(host_ctx["scope"])
            domains = public_scope(trusted_scope)
            if not isinstance(host_ctx.get("budget"), Mapping):
                raise ValueError("invalid_budget")
            trusted_budget = deepcopy(dict(host_ctx["budget"]))
            limit = trusted_budget.get("provider_requests", len(self.providers))
            if type(limit) is not int or limit < 0:
                raise ValueError("invalid_budget")
            timeout = timeout_budget(trusted_budget)
            max_results = positive_budget(
                {"max_results": trusted_budget.get("max_results", 20)},
                "max_results",
                100,
            )
            cancel = host_ctx.get("cancel")
            if cancel is not None and not callable(getattr(cancel, "is_set", None)):
                raise ValueError("invalid_cancel")
        except (ValueError, KeyError, TypeError):
            return failure("image_search_service", "invalid_host_or_query")

        if not self.providers:
            return failure("image_search_service", "providers_unconfigured")

        candidates: list[dict] = []
        occurrences: list[dict] = []
        gaps: list[dict] = []
        usage_refs: list = []
        seen_occ: set[str] = set()
        calls = 0
        authorization_needed = False
        incomplete = False

        for provider in self.providers:
            if cancelled(cancel) or calls >= limit:
                incomplete = True
                code = "cancelled" if cancelled(cancel) else "budget_exhausted"
                gaps.append({"provider": provider.name, "code": code})
                break
            call_budget = deepcopy(trusted_budget)
            call_budget["provider_requests"] = limit - calls
            call_budget["max_results"] = max_results
            calls += 1
            try:
                reply = await asyncio.wait_for(
                    provider.search_images(
                        cleaned_q,
                        scope=deepcopy(trusted_scope),
                        budget=call_budget,
                        cancel=cancel,
                    ),
                    timeout,
                )
                if not isinstance(reply, CapabilityResult):
                    raise ValueError("invalid_provider_result")
                reply.validate()
                usage_refs.extend(reply.usage_refs)
                authorization_needed |= reply.status == "needs_authorization"
                for gap in reply.gaps:
                    gaps.append({
                        "provider": provider.name,
                        "code": reply.status,
                        "detail": strip_model_supplied_bindings(gap),
                    })
                if reply.status in ("ok", "partial"):
                    if not isinstance(reply.data, Mapping):
                        raise ValueError("invalid_provider_result")
                    raw_rows = reply.data.get("candidates", ())
                    rows, rejected = project_image_candidates(
                        provider.name,
                        raw_rows,
                        domains,
                        query=cleaned_q,
                        max_results=max_results,
                    )
                    gaps.extend(rejected)
                    candidates.extend(rows)
                    for row in rows:
                        for occ in row.get("occurrences", ()):
                            key = json.dumps(occ, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                            if key not in seen_occ:
                                seen_occ.add(key)
                                occurrences.append(occ)
                    if not rows and not rejected:
                        gaps.append({"provider": provider.name, "code": "no_candidates_unconfirmed"})
                    if reply.status == "partial" and not reply.gaps and not rejected:
                        gaps.append({"provider": provider.name, "code": "partial"})
                elif reply.status != "empty" and not reply.gaps:
                    gaps.append({"provider": provider.name, "code": reply.status})
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                gaps.append({"provider": provider.name, "code": "timeout"})
            except Exception as error:
                auth = authorization_error(error)
                authorization_needed |= auth
                gaps.append({
                    "provider": provider.name,
                    "code": "needs_authorization" if auth else "provider_failed",
                })

            if cancelled(cancel):
                incomplete = True
                gaps.append({"provider": provider.name, "code": "cancelled"})
                break
            if mode == "lookup" and candidates:
                break

        if not candidates and not gaps:
            return CapabilityResult("empty", None, (), (), tuple(usage_refs), None)
        status = (
            "partial"
            if candidates or incomplete
            else "needs_authorization"
            if authorization_needed
            else "unavailable"
        )
        if candidates and not gaps:
            status = "ok"
        data = {
            "candidates": candidates,
            "occurrences": occurrences,
            "body_read": False,
            "visual_verified": False,
        }
        return CapabilityResult(status, data, (), tuple(gaps), tuple(usage_refs), None)


async def discover_images(
    query: str,
    *,
    host_ctx: Mapping,
    providers: Sequence[ImageSearchProvider] | None = None,
    mode: str = "coverage",
) -> CapabilityResult:
    """Run resilient image discovery over host-supplied ImageSearchProvider instances."""
    if not isinstance(host_ctx, Mapping):
        return failure("image_search_service", "invalid_host_or_query")
    selected = providers if providers is not None else host_ctx.get("image_providers", ())
    try:
        service = ImageSearchService(selected)
    except (ValueError, TypeError):
        return failure("image_search_service", "invalid_providers")
    return await service.search_images(query, host_ctx=host_ctx, mode=mode)
