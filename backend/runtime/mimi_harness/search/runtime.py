"""Three-Way Parallel Search Runtime, RRF Fusion, Evidence Pool & Tool Mounting."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import time
from typing import Any, Optional, Sequence

from ..context_tracker import ContextTracker, EvidenceItem
from ..contracts import AuthorityContext, EffectLevel, EgressScope, ToolDescriptor
from ..effects import ToolRegistry
from .crawler import MimiWebCrawler
from .index import IsolatedSearchIndexes, SearchHit
from .providers import UrlDiscoveryProvider, VerticalProvider


@dataclass(frozen=True)
class SearchRuntimeResult:
    query: str
    hits: tuple[SearchHit, ...]
    evidence_refs: tuple[str, ...]
    source_counts: dict[str, int]
    speculative_prefetched: int = 0
    duration_ms: float = 0.0
    index_engine: str = "tantivy_rust"


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[SearchHit]],
    *,
    k: int = 60,
    limit: int = 10,
) -> list[SearchHit]:
    """Deterministic Reciprocal Rank Fusion deduplicating by canonical URL."""
    scores: dict[str, float] = {}
    best_hit: dict[str, SearchHit] = {}
    for hit_list in ranked_lists:
        for rank, hit in enumerate(hit_list, start=1):
            key = hit.url or hit.doc_id
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            if key not in best_hit or hit.score > best_hit[key].score:
                best_hit[key] = hit
    ordered_keys = sorted(scores.keys(), key=lambda key: scores[key], reverse=True)[:limit]
    fused: list[SearchHit] = []
    for key in ordered_keys:
        h = best_hit[key]
        fused.append(
            SearchHit(
                doc_id=h.doc_id,
                url=h.url,
                title=h.title,
                snippet=h.snippet,
                score=round(scores[key], 6),
                source=h.source,
                index_scope=h.index_scope,
                body=h.body,
                published_at=h.published_at,
                metadata=h.metadata,
            )
        )
    return fused


class SearchRuntime:
    """Mimi Three-Way Parallel Search Runtime (Autonomous Index || Vertical || Live Discovery)."""

    def __init__(
        self,
        *,
        indexes: IsolatedSearchIndexes,
        vertical_providers: Sequence[VerticalProvider] = (),
        discovery_providers: Sequence[UrlDiscoveryProvider] = (),
        crawler: Optional[MimiWebCrawler] = None,
        max_workers: int = 6,
    ) -> None:
        self.indexes = indexes
        self.vertical_providers = list(vertical_providers)
        self.discovery_providers = list(discovery_providers)
        self.crawler = crawler or MimiWebCrawler()
        self.max_workers = max(2, max_workers)

    def search(
        self,
        query: str,
        authority: AuthorityContext,
        *,
        tracker: Optional[ContextTracker] = None,
        limit: int = 8,
        include_private: bool = True,
        enable_vertical: bool = True,
        enable_live_discovery: bool = True,
        speculative_prefetch: bool = False,
    ) -> SearchRuntimeResult:
        t0 = time.monotonic()
        ranked_lists: list[list[SearchHit]] = []
        source_counts: dict[str, int] = {"autonomous_index": 0, "vertical": 0, "live_discovery": 0}
        discovered_urls: list[str] = []

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            fut_idx = pool.submit(
                self.indexes.search,
                query,
                authority,
                include_public=True,
                include_private=include_private,
                limit=limit,
            )
            vert_futs = [
                pool.submit(vp.search, query, limit=limit)
                for vp in (self.vertical_providers if enable_vertical else ())
            ]
            disc_futs = [
                pool.submit(dp.discover, query, limit=limit)
                for dp in (self.discovery_providers if enable_live_discovery else ())
            ]

            idx_hits = fut_idx.result()
            if idx_hits:
                ranked_lists.append(idx_hits)
                source_counts["autonomous_index"] = len(idx_hits)

            for vf in vert_futs:
                try:
                    vhits = vf.result()
                except Exception:
                    vhits = []
                if vhits:
                    ranked_lists.append(vhits)
                    source_counts["vertical"] += len(vhits)

            for df in disc_futs:
                try:
                    urls = df.result()
                except Exception:
                    urls = []
                discovered_urls.extend(urls)

        # Crawl discovered live URLs on demand (deduplicated)
        live_hits: list[SearchHit] = []
        unique_disc = list(dict.fromkeys(discovered_urls))[:limit]
        for url in unique_disc:
            try:
                page = self.crawler.fetch(url)
                if page.status_code < 400 and page.body:
                    doc_id = "live_" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
                    live_hits.append(
                        SearchHit(
                            doc_id=doc_id,
                            url=url,
                            title=page.title,
                            snippet=page.body[:240],
                            score=0.8,
                            source="live_discovery_crawl",
                            index_scope="live_discovery",
                            body=page.body,
                        )
                    )
            except Exception:
                continue
        if live_hits:
            ranked_lists.append(live_hits)
            source_counts["live_discovery"] = len(live_hits)

        fused = reciprocal_rank_fusion(ranked_lists, limit=limit)

        # Register into ContextTracker Evidence Pool
        ev_refs: list[str] = []
        if tracker is not None:
            for hit in fused:
                ref = f"search:{hit.index_scope}:{hit.doc_id}"
                tracker.register(
                    EvidenceItem(
                        ref=ref,
                        source=hit.url or hit.source,
                        title=hit.title,
                        content=hit.body or hit.snippet,
                        metadata={"score": hit.score, "index_scope": hit.index_scope, "url": hit.url},
                    )
                )
                ev_refs.append(ref)

        # Speculative prefetch is strictly OFF by default (only enabled for R1-R3 experiments)
        prefetched = 0
        if speculative_prefetch and tracker is not None:
            for hit in fused[:2]:
                if hit.url and len(hit.body) < 120:
                    try:
                        page = self.crawler.fetch(hit.url)
                        if page.body:
                            ref = f"prefetch:{hit.doc_id}"
                            tracker.register(
                                EvidenceItem(ref=ref, source=hit.url, title=page.title, content=page.body)
                            )
                            ev_refs.append(ref)
                            prefetched += 1
                    except Exception:
                        continue

        return SearchRuntimeResult(
            query=query,
            hits=tuple(fused),
            evidence_refs=tuple(ev_refs),
            source_counts=source_counts,
            speculative_prefetched=prefetched,
            duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            index_engine=self.indexes.public_index.engine,
        )


def mount_search_tools(
    registry: ToolRegistry,
    search_runtime: SearchRuntime,
    tracker: ContextTracker,
    *,
    speculative_prefetch: bool = False,
) -> None:
    """Mount search_query, evidence_read, and fetch_url with strict EgressScope boundaries."""

    def _search_handler(args: dict[str, Any], authority: AuthorityContext) -> dict[str, Any]:
        res = search_runtime.search(
            str(args.get("query") or ""),
            authority,
            tracker=tracker,
            limit=int(args.get("limit", 6)),
            include_private=bool(args.get("include_private", True)),
            speculative_prefetch=speculative_prefetch,
        )
        return {
            "query": res.query,
            "index_engine": res.index_engine,
            "source_counts": res.source_counts,
            "evidence_refs": list(res.evidence_refs),
            "hits": [
                {
                    "ref": f"search:{h.index_scope}:{h.doc_id}",
                    "title": h.title,
                    "url": h.url,
                    "snippet": h.snippet,
                    "score": h.score,
                    "scope": h.index_scope,
                }
                for h in res.hits
            ],
        }

    def _evidence_read_handler(args: dict[str, Any], authority: AuthorityContext) -> dict[str, Any]:
        return tracker.explicit_read(
            str(args["ref"]),
            start=int(args.get("start", 0)),
            end=int(args["end"]) if args.get("end") is not None else None,
        )

    def _fetch_url_handler(args: dict[str, Any], authority: AuthorityContext) -> dict[str, Any]:
        page = search_runtime.crawler.fetch(str(args["url"]))
        ref = "fetch:" + hashlib.sha256(page.url.encode("utf-8")).hexdigest()[:12]
        tracker.register(EvidenceItem(ref=ref, source=page.url, title=page.title, content=page.body))
        return {
            "ref": ref,
            "url": page.url,
            "status_code": page.status_code,
            "title": page.title,
            "snippet": page.body[:300],
            "needs_js_render": page.needs_js_render,
        }

    registry.mount(
        ToolDescriptor(
            name="search_query",
            summary="Search autonomous Tantivy CJK index, vertical feeds, and live URL discovery",
            schema={
                "type": "object",
                "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                "required": ["query"],
            },
            effect_level=EffectLevel.E0_READ_ONLY,
            egress_scope=EgressScope.EXTERNAL_NETWORK,
            group="search",
            handler=_search_handler,
        )
    )
    registry.mount(
        ToolDescriptor(
            name="evidence_read",
            summary="Read or re-read any registered evidence chunk by ref (always allowed)",
            schema={
                "type": "object",
                "properties": {
                    "ref": {"type": "string"},
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                },
                "required": ["ref"],
            },
            effect_level=EffectLevel.E0_READ_ONLY,
            egress_scope=EgressScope.LOCAL_ONLY,
            group="search",
            handler=_evidence_read_handler,
        )
    )
    registry.mount(
        ToolDescriptor(
            name="fetch_url",
            summary="Fetch a specific URL on demand and register extracted text into Evidence Pool",
            schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
            effect_level=EffectLevel.E0_READ_ONLY,
            egress_scope=EgressScope.EXTERNAL_NETWORK,
            group="search",
            handler=_fetch_url_handler,
        )
    )
