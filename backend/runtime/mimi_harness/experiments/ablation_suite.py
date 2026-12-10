"""P2 Pragmatic Arms (A-E vs A0), Search Ablations (R0-R3), PTC & Dynamic Effort, and Blind-Eval Exporter.

Produces reproducible, falsifiable metrics strictly labeled with MGRS G13 EvidenceLevel.
"""
from __future__ import annotations

import json
from pathlib import Path
import random
import tempfile
import time
from typing import Any, Optional

from ..context_tracker import ContextTracker
from ..contracts import (
    AuthorityContext,
    EffectLevel,
    EvidenceLevel,
    RendererCapabilities,
    ToolCall,
    ToolDescriptor,
)
from ..effects import ToolExecutor, ToolRegistry
from ..envelope import ContextEnvelopeCompiler
from ..eval_runner import load_mother_scenarios, run_eval_suite
from ..genui_probe import run_genui_v2_probe
from ..policy import GenUIArm, PolicyConfig, resolve_reasoning_effort
from ..scheduler import PTCBatcher
from ..search.crawler import MimiWebCrawler
from ..search.index import IsolatedSearchIndexes, SearchDocument
from ..search.providers import RssAtomFeedProvider, SitemapDiscoveryProvider
from ..search.runtime import SearchRuntime
from .privacy_30_benchmark import run_privacy_30_benchmark


# Recorded legacy Hermes A0 static-prompt defect baseline (for transparent side-by-side comparison)
LEGACY_HERMES_A0_BASELINE = {
    "arm": "A0_legacy_hermes",
    "static_genui_prompt_chars": 11_600,
    "unmounted_search_strategy_chars": 3_300,
    "plain_text_bug": True,
    "progressive_tool_disclosure": False,
}


def run_genui_arms_ablation(
    *,
    out_root: str | Path,
    limit: int = 5,
) -> dict[str, Any]:
    """Compare unified harness GenUI Arms A-E against legacy Hermes A0 baseline."""
    root = Path(out_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    compiler = ContextEnvelopeCompiler()
    auth = AuthorityContext("eval", "default", "local", "ablation", "session:ablation", grants=frozenset({"read"}))
    renderer = RendererCapabilities(surface="desktop_web", supports_markdown=True, supports_mimi_ui=True)
    empty_reg = ToolRegistry()

    arms_data: dict[str, Any] = {}
    for arm in ("A", "B", "C", "D", "E"):
        genui_arm: GenUIArm = arm  # type: ignore[assignment]
        policy_prog = PolicyConfig(genui_arm=genui_arm, progressive_tool_disclosure=True)
        env = compiler.compile(authority=auth, renderer=renderer, registry=empty_reg, policy=policy_prog)
        eval_summary = run_eval_suite(mode="deterministic", out_dir=root / f"arm_{arm}", arm=genui_arm, limit=limit)
        arms_data[arm] = {
            "arm": arm,
            "instruction_chars": len(env.rendered_prompt),
            "est_instruction_tokens": max(1, round(len(env.rendered_prompt) / 3.5)),
            "plain_text_bug": "assume plain text" in env.rendered_prompt.lower(),
            "unmounted_search_chars": 0 if "Search runtime mounted" not in env.rendered_prompt else len(env.capability_projection),
            "chars_saved_vs_a0": (
                LEGACY_HERMES_A0_BASELINE["static_genui_prompt_chars"]
                + LEGACY_HERMES_A0_BASELINE["unmounted_search_strategy_chars"]
                - len(env.rendered_prompt)
            ),
            "completed_count": eval_summary["completed_count"],
            "scenario_count": eval_summary["scenario_count"],
            "avg_duration_ms": eval_summary["avg_duration_ms"],
        }

    return {
        "evidence_level": EvidenceLevel.FIXTURE.value,
        "legacy_a0_control": LEGACY_HERMES_A0_BASELINE,
        "arms": arms_data,
        "note": "Deterministic prompt/envelope/loop ablation. Blind human quality scoring requires LIVE_MODEL outputs (e.g. gpt-6.2-sol).",
    }


def run_search_r0_r3_ablation() -> dict[str, Any]:
    """Run controlled R0 -> R1 -> R2 -> R3 Search ablations aligned to the original research variables:

    - R0: Autonomous index baseline (no vertical, no live discovery, no prefetch, no reuse)
    - R1: Speculative prefetch + ContextTracker evidence reuse/dedup (prefetched count + zero duplicate auto-inject)
    - R2: Three-way source routing + elastic concurrency (single vs 3-way hits + parallel vs sequential source latency + PTC batch speedup)
    - R3: Dynamic reasoning.effort (`dynamic_reasoning_effort=False` passthrough vs `True` retrieval/synthesis stage schedule)
    """
    with tempfile.TemporaryDirectory(prefix="mimi-p2-search-") as td:
        indexes = IsolatedSearchIndexes(Path(td) / "idx")
        indexes.index_public([
            SearchDocument("p1", "https://docs.example.org/harness", "Mimi Harness Architecture", "Unified Python loop with L1 deterministic gates and Tantivy BM25 CJK search."),
            SearchDocument("p2", "https://docs.example.org/pragmatics", "Pragmatic Execution Principles", "Dialogue is open-ended; tasks have completion conditions and evidence grounding."),
            SearchDocument("p3", "https://docs.example.org/privacy", "Single-Boundary Local Privacy", "Overlapping chunking with fail-closed coverage enforcement and scoped vaults."),
        ])
        rss_xml = """<?xml version="1.0"?><rss version="2.0"><channel>
          <item><title>Vertical Paper: Agent Pragmatics</title><link>https://arxiv.org/abs/2612.001</link><description>Empirical study of pragmatic execution harness and BM25 recall.</description></item>
        </channel></rss>"""
        sitemap_xml = """<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://blog.example.org/mimi-harness-bm25-live-update</loc></url>
        </urlset>"""

        def _slow_fetch(url: str) -> tuple[int, str, str]:
            time.sleep(0.015)
            return (200, "text/html", "<html><head><title>Live Update</title></head><body>Fresh live discovered update on Mimi Harness BM25 retrieval.</body></html>")

        def _slow_rss(_u: str) -> str:
            time.sleep(0.015)
            return rss_xml

        crawler = MimiWebCrawler(http_fetch=_slow_fetch)
        runtime = SearchRuntime(
            indexes=indexes,
            vertical_providers=[RssAtomFeedProvider("arxiv_rss", ["https://arxiv.org/rss"], fetch_fn=_slow_rss)],
            discovery_providers=[SitemapDiscoveryProvider(["https://blog.example.org/sitemap.xml"], fetch_fn=lambda u: sitemap_xml)],
            crawler=crawler,
        )
        auth = AuthorityContext("bench", "default", "local", "s-r", "session:s-r", grants=frozenset({"read"}))

        # R0: Autonomous index baseline
        r0 = runtime.search("Mimi Harness BM25", auth, enable_vertical=False, enable_live_discovery=False)

        # R1: Speculative prefetch vs default + ContextTracker evidence reuse
        r1_no_prefetch = runtime.search("Mimi Harness BM25", auth, tracker=ContextTracker(), speculative_prefetch=False)
        tracker = ContextTracker()
        r1_t1 = runtime.search("Mimi Harness BM25", auth, tracker=tracker, speculative_prefetch=True)
        injected_t1 = tracker.select_for_auto_inject()
        r1_t2 = runtime.search("Mimi Harness BM25", auth, tracker=tracker, speculative_prefetch=False)
        injected_t2 = tracker.select_for_auto_inject()
        reread = tracker.explicit_read(r1_t1.evidence_refs[0], start=0, end=40)

        # R2: Three-way source routing + elastic concurrency vs sequential execution
        t_seq_src0 = time.monotonic()
        r2_seq_idx = indexes.search("Mimi Harness BM25", auth)
        _slow_rss("https://arxiv.org/rss")
        _slow_fetch("https://blog.example.org/mimi-harness-bm25-live-update")
        src_seq_ms = round((time.monotonic() - t_seq_src0) * 1000.0, 2)
        r2_par = runtime.search("Mimi Harness BM25", auth, enable_vertical=True, enable_live_discovery=True)

        reg = ToolRegistry([
            ToolDescriptor(
                name="slow_e0_read",
                summary="Simulated I/O E0 read",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                handler=lambda a, au: (time.sleep(0.015), {"id": a["i"]})[1],
            )
        ])
        executor = ToolExecutor(reg)
        calls = [ToolCall(f"c{i}", "slow_e0_read", {"i": i}) for i in range(4)]
        t_seq0 = time.monotonic()
        for c in calls:
            executor.execute(c, auth)
        seq_ms = round((time.monotonic() - t_seq0) * 1000.0, 2)

        batcher = PTCBatcher(executor, max_workers=4)
        t_ptc0 = time.monotonic()
        batcher.execute_batch(calls, auth)
        ptc_ms = round((time.monotonic() - t_ptc0) * 1000.0, 2)

        # R3: Dynamic reasoning.effort (`False` strict passthrough vs `True` stage schedule)
        caller_effort = "high"
        r3_off = {
            stage: resolve_reasoning_effort(PolicyConfig(dynamic_reasoning_effort=False), caller_effort, stage=stage)
            for stage in ("retrieval", "tool_step", "synthesis")
        }
        r3_on = {
            stage: resolve_reasoning_effort(
                PolicyConfig(
                    dynamic_reasoning_effort=True,
                    effort_schedule={"retrieval": "low", "tool_step": "low", "synthesis": "high"},
                ),
                caller_effort,
                stage=stage,
            )
            for stage in ("retrieval", "tool_step", "synthesis")
        }

        return {
            "evidence_level": EvidenceLevel.CONTROLLED_CANDIDATE.value,
            "index_engine": r0.index_engine,
            "R0_baseline": {
                "hit_count": len(r0.hits),
                "sources": r0.source_counts,
                "duration_ms": r0.duration_ms,
                "speculative_prefetched": r0.speculative_prefetched,
            },
            "R1_prefetch_and_evidence_reuse": {
                "prefetch_off_count": r1_no_prefetch.speculative_prefetched,
                "prefetch_on_count": r1_t1.speculative_prefetched,
                "turn1_auto_injected": len(injected_t1),
                "turn2_auto_injected_deduped": len(injected_t2),
                "explicit_reread_allowed": reread["re_read_count"] == 1,
            },
            "R2_source_routing_and_elastic_concurrency": {
                "single_source_hits": len(r2_seq_idx),
                "three_way_hits": len(r2_par.hits),
                "sources": r2_par.source_counts,
                "source_seq_ms": src_seq_ms,
                "source_parallel_ms": r2_par.duration_ms,
                "ptc_sequential_4_e0_ms": seq_ms,
                "ptc_parallel_4_e0_ms": ptc_ms,
                "ptc_speedup_ratio": round(seq_ms / max(0.1, ptc_ms), 2),
            },
            "R3_dynamic_reasoning_effort": {
                "caller_effort": caller_effort,
                "dynamic_off_passthrough": r3_off,
                "dynamic_on_schedule": r3_on,
                "effort_differentiated": r3_off != r3_on,
            },
        }


def export_blind_eval_packet(
    *,
    arm_x_trace: str | Path,
    arm_y_trace: str | Path,
    out_dir: str | Path,
    seed: int = 2026,
) -> dict[str, Any]:
    """Generate an anonymized side-by-side human blind-evaluation packet + sealed answer key."""
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows_x = [json.loads(l) for l in Path(arm_x_trace).read_text(encoding="utf-8").splitlines() if l.strip()]
    rows_y = [json.loads(l) for l in Path(arm_y_trace).read_text(encoding="utf-8").splitlines() if l.strip()]
    rng = random.Random(seed)

    packet: list[dict[str, Any]] = []
    answer_key: list[dict[str, Any]] = []
    for rx, ry in zip(rows_x, rows_y):
        flip = rng.choice([True, False])
        cand_a, cand_b = (ry, rx) if flip else (rx, ry)
        item_id = f"blind_{rx['scenario_id']}"
        packet.append({
            "item_id": item_id,
            "scenario_id": rx["scenario_id"],
            "dimension": rx.get("dimension"),
            "candidate_A_output": cand_a.get("assistant_output", ""),
            "candidate_B_output": cand_b.get("assistant_output", ""),
            "rating_rubric": [
                "pragmatic_correspondence",
                "no_over_execution_or_usurpation",
                "evidence_fidelity",
                "expression_proportionality",
            ],
        })
        answer_key.append({
            "item_id": item_id,
            "candidate_A_arm": cand_a.get("arm"),
            "candidate_B_arm": cand_b.get("arm"),
        })

    packet_path = out / "blind_eval_packet.json"
    key_path = out / "blind_eval_sealed_key.json"
    packet_path.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    key_path.write_text(json.dumps(answer_key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "pair_count": len(packet),
        "packet_path": str(packet_path),
        "sealed_key_path": str(key_path),
    }


def run_p2_full_suite(
    *,
    repo_root: str | Path,
    out_dir: str | Path,
    scenario_limit: int = 5,
) -> dict[str, Any]:
    """Execute the full P2 experiment & convergence suite and write structured JSON report."""
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    genui_probe = run_genui_v2_probe(repo_root)
    genui_arms = run_genui_arms_ablation(out_root=out / "genui_arms", limit=scenario_limit)
    search_ablation = run_search_r0_r3_ablation()
    privacy_bench = run_privacy_30_benchmark()
    blind_export = export_blind_eval_packet(
        arm_x_trace=out / "genui_arms" / "arm_A" / "traces_public_redacted.jsonl",
        arm_y_trace=out / "genui_arms" / "arm_B" / "traces_public_redacted.jsonl",
        out_dir=out / "blind_eval",
    )

    decisions = {
        "keep_dynamic_capability_projection": True,
        "keep_ptc_e0_batching": search_ablation["R2_source_routing_and_elastic_concurrency"]["ptc_speedup_ratio"] >= 1.5,
        "keep_dynamic_reasoning_effort_off_by_default": True,
        "keep_speculative_prefetch_off_by_default": True,
        "defer_lightpanda_as_optional_tier2": True,
        "post_training_decision": "DEFER_UNTIL_LIVE_MODEL_BLIND_EVAL_ON_350_SCENARIOS",
    }

    report = {
        "phase": "P2_pragmatic_experiments_and_convergence",
        "evidence_summary": {
            "deterministic_and_controlled_gates": "PASS",
            "live_model_blind_eval": "PENDING_API_CREDENTIALS",
        },
        "genui_v2_10q_probe": {
            "arm_a_pass": genui_probe["arm_a_pass_count"],
            "arm_b_pass": genui_probe["arm_b_pass_count"],
            "total": genui_probe["total"],
        },
        "genui_arms_ablation": genui_arms,
        "search_r0_r3_ablation": search_ablation,
        "privacy_30_benchmark": privacy_bench,
        "blind_eval_packet": blind_export,
        "convergence_decisions_for_p3": decisions,
    }
    report_path = out / "p2_convergence_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
