"""Pure-Python Unified Agent Loop (Zero Hermes Dependencies).

Executes the canonical deterministic loop:
  Compile Envelope (L1 Dynamic Capability Projection + G11 Dual-Slot Budget)
  -> Single-Boundary Privacy Redact (fail-closed coverage)
  -> Provider Stream (faithful reasoning.effort passthrough)
  -> StreamRestorer (cross-chunk buffering + mimi-ui attribute escaping + interruption truth)
  -> ExecutionModeGate (Dialogue stays open; Direct/Managed runs tools with L1 gates + PTC batching)
  -> ContextTracker Update & Budget Fuse
  -> Full JSONL Trace (persisted / request_included / step_observed separation)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from .authority import HarnessError
from .context_tracker import ContextTracker, EvidenceItem
from .contracts import (
    AuthorityContext,
    BudgetLimits,
    ContextEnvelope,
    ExecutionMode,
    OptionalSlot,
    RendererCapabilities,
    RequiredSlot,
    RunEvent,
    ToolCall,
    ToolResult,
)
from .effects import ToolExecutor
from .envelope import ContextEnvelopeCompiler
from .metering import UniversalUsageLedger, normalize_usage
from .policy import ExecutionModeGate, PolicyConfig, resolve_reasoning_effort
from .privacy.gateway import PrivacyGateway, PrivacyRefusal
from .providers import ProviderRoute, UnifiedProviderClient
from .scheduler import PTCBatcher


@dataclass
class TurnOutcome:
    run_id: str
    session_id: str
    status: str  # "completed" | "failed" | "cancelled" | "interrupted" | "approval_required"
    mode: ExecutionMode
    content: str
    steps_executed: int
    tool_calls_executed: int
    envelope: ContextEnvelope
    tool_results: list[ToolResult] = field(default_factory=list)
    events: list[RunEvent] = field(default_factory=list)
    trace_records: list[dict[str, Any]] = field(default_factory=list)
    error: Optional[str] = None
    error_code: Optional[str] = None
    usage: dict[str, Any] = field(default_factory=dict)
    privacy_stats: dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0


class UnifiedAgentLoop:
    """Single pure-Python execution loop for Dialogue, Direct Tool, and Managed Task turns."""

    def __init__(
        self,
        *,
        provider_client: UnifiedProviderClient,
        tool_executor: ToolExecutor,
        privacy_gateway: PrivacyGateway,
        envelope_compiler: Optional[ContextEnvelopeCompiler] = None,
        policy: Optional[PolicyConfig] = None,
        budgets: Optional[BudgetLimits] = None,
        trace_path: Optional[str | Path] = None,
        usage_ledger: Optional[UniversalUsageLedger] = None,
        subsystem: str = "main_agent",
    ) -> None:
        self.provider_client = provider_client
        self.tool_executor = tool_executor
        self.privacy_gateway = privacy_gateway
        self.envelope_compiler = envelope_compiler or ContextEnvelopeCompiler()
        self.policy = policy or PolicyConfig()
        self.budgets = budgets or BudgetLimits()
        self.trace_path = Path(trace_path) if trace_path else None
        self.usage_ledger = usage_ledger
        self.subsystem = subsystem
        self.ptc_batcher = PTCBatcher(self.tool_executor)

    def _append_trace(self, record: dict[str, Any], records_list: list[dict[str, Any]]) -> None:
        records_list.append(record)
        if self.trace_path is not None:
            self.trace_path.parent.mkdir(parents=True, exist_ok=True)
            with self.trace_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def run_turn(
        self,
        *,
        user_message: str,
        authority: AuthorityContext,
        route: ProviderRoute,
        renderer: Optional[RendererCapabilities] = None,
        history: Sequence[Mapping[str, Any]] = (),
        tracker: Optional[ContextTracker] = None,
        required_slots: Sequence[RequiredSlot] = (),
        optional_slots: Sequence[OptionalSlot] = (),
        caller_reasoning_effort: Optional[str] = None,
        approval_tokens: Optional[Mapping[str, str]] = None,
        run_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
        steer_queue: Optional[list[str]] = None,
        on_event: Optional[Callable[[RunEvent], None]] = None,
        subsystem: Optional[str] = None,
    ) -> TurnOutcome:
        started = time.monotonic()
        rid = run_id or ("run_" + secrets.token_hex(8))
        sid = authority.session_id
        rend = renderer or RendererCapabilities()
        ctx_tracker = tracker or ContextTracker()
        seq = 0
        events: list[RunEvent] = []
        trace_records: list[dict[str, Any]] = []
        all_tool_results: list[ToolResult] = []
        approval_map = dict(approval_tokens or {})

        def emit(event_type: str, payload: dict[str, Any]) -> RunEvent:
            nonlocal seq
            seq += 1
            ev = RunEvent(event_type=event_type, run_id=rid, session_id=sid, seq=seq, payload=payload)
            events.append(ev)
            if on_event is not None:
                on_event(ev)
            return ev

        # Build auto-injected optional evidence slots without duplicating prior injections
        auto_slots: list[OptionalSlot] = list(optional_slots)
        for item in ctx_tracker.select_for_auto_inject():
            auto_slots.append(
                OptionalSlot(
                    name=f"evidence:{item.ref}",
                    content=f"[{item.title} | {item.source}]\n{item.content}",
                    ref=item.ref,
                    max_chars=2000,
                    priority=20,
                )
            )

        envelope = self.envelope_compiler.compile(
            authority=authority,
            renderer=rend,
            registry=self.tool_executor.registry,
            policy=self.policy,
            required_slots=required_slots,
            optional_slots=auto_slots,
            tracker=ctx_tracker,
        )

        emit("run.started", {"session_id": sid, "run_id": rid, "status": "running", "rendering_digest": envelope.rendering_digest})

        working_messages: list[dict[str, Any]] = [dict(m) for m in history]
        working_messages.append({"role": "user", "content": user_message})

        tool_schemas = (
            self.tool_executor.registry.full_schemas()
            if not self.policy.progressive_tool_disclosure
            else [
                {
                    "name": entry["name"],
                    "description": entry["summary"],
                    "parameters": dict(self.tool_executor.registry.get(entry["name"]).schema)  # type: ignore[union-attr]
                    if self.tool_executor.registry.get(entry["name"]) is not None
                    else {"type": "object", "properties": {}},
                }
                for entry in self.tool_executor.registry.compact_catalog()
            ]
        )

        final_text_parts: list[str] = []
        mode = ExecutionMode.DIALOGUE
        steps = 0
        total_tool_calls = 0
        agg_privacy_stats: dict[str, Any] = {"placeholder_count": 0, "cache_hits": 0, "chunks_scanned": 0}
        agg_usage: dict[str, Any] = {
            "input": 0,
            "output": 0,
            "cacheRead": 0,
            "cacheWrite": 0,
            "totalTokens": 0,
            "input_tokens": 0,
            "cached_input_tokens": 0,
            "cache_write_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
            "cost": {"input": 0.0, "output": 0.0, "cacheRead": 0.0, "cacheWrite": 0.0, "total": 0.0},
            "known_steps": 0,
            "unknown_steps": 0,
        }
        effective_subsystem = subsystem or self.subsystem

        while steps < self.budgets.max_steps:
            if cancel_event is not None and cancel_event.is_set():
                emit("run.cancelled", {"session_id": sid, "run_id": rid, "status": "cancelled"})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="cancelled",
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            if (time.monotonic() - started) > self.budgets.max_wall_seconds:
                err_msg = f"Wall-time budget exceeded ({self.budgets.max_wall_seconds}s)"
                emit("run.failed", {"session_id": sid, "run_id": rid, "status": "failed", "error": err_msg})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="failed",
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    error=err_msg,
                    error_code="BUDGET_WALL_TIME_EXCEEDED",
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            # Inject any confirmed mid-run steering message before the next model step
            if steer_queue:
                while steer_queue:
                    steer_text = steer_queue.pop(0)
                    working_messages.append({"role": "user", "content": steer_text})
                    emit("run.steered", {"session_id": sid, "run_id": rid, "text": steer_text})

            steps += 1
            effort = resolve_reasoning_effort(
                self.policy,
                caller_reasoning_effort,
                stage="tool_step" if steps > 1 else "synthesis",
            )

            # Single-boundary local privacy redaction right before provider egress
            raw_before = {
                "instructions": envelope.rendered_prompt,
                "messages": working_messages,
            }
            try:
                redacted_bundle, pstats = self.privacy_gateway.redact_payload(
                    raw_before,
                    authority,
                    scene="inference",
                )
            except PrivacyRefusal as exc:
                emit("run.failed", {"session_id": sid, "run_id": rid, "status": "failed", "error": str(exc), "code": "PRIVACY_REFUSED"})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="failed",
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    error=str(exc),
                    error_code="PRIVACY_REFUSED",
                    privacy_stats=agg_privacy_stats,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            agg_privacy_stats["placeholder_count"] += pstats["placeholder_count"]
            agg_privacy_stats["cache_hits"] += pstats["cache_hits"]
            agg_privacy_stats["chunks_scanned"] += pstats["chunks_scanned"]

            restorer = self.privacy_gateway.create_stream_restorer(authority)
            step_text_chunks: list[str] = []
            pending_tool_calls: list[ToolCall] = []
            step_interrupted = False
            step_error: Optional[str] = None
            step_raw_usage: Optional[dict[str, Any]] = None
            step_started_at = datetime.now(timezone.utc).isoformat()
            step_t0 = time.monotonic()

            for chunk in self.provider_client.stream_turn(
                route,
                instructions=redacted_bundle["instructions"],
                messages=redacted_bundle["messages"],
                tools=tool_schemas,
                reasoning_effort=effort,
                max_output_tokens=self.budgets.max_output_tokens,
                raw_before_redact=raw_before,
            ):
                if cancel_event is not None and cancel_event.is_set():
                    step_interrupted = True
                    break
                if chunk.kind == "text_delta" and chunk.text:
                    restored_delta = restorer.feed(chunk.text)
                    if restored_delta:
                        step_text_chunks.append(restored_delta)
                        emit("text_delta", {"session_id": sid, "run_id": rid, "delta": restored_delta})
                elif chunk.kind == "tool_call" and chunk.tool_call:
                    tc = chunk.tool_call
                    pending_tool_calls.append(
                        ToolCall(
                            call_id=str(tc.get("call_id") or f"call_{steps}_{len(pending_tool_calls)}"),
                            tool_name=str(tc["tool_name"]),
                            arguments=dict(tc.get("arguments") or {}),
                            request_key=tc.get("request_key"),
                            approval_token=tc.get("approval_token") or approval_map.get(str(tc["tool_name"])),
                        )
                    )
                elif chunk.kind == "usage" and chunk.usage:
                    step_raw_usage = dict(chunk.usage)
                elif chunk.kind == "interrupted":
                    step_interrupted = True
                    step_error = chunk.error or "upstream_stream_interrupted"
                elif chunk.kind == "error":
                    step_error = chunk.error or "provider_error"
                    break

            step_duration_ms = round((time.monotonic() - step_t0) * 1000.0, 2)
            step_outcome = (
                "cancelled" if (cancel_event is not None and cancel_event.is_set())
                else ("interrupted" if step_interrupted else ("failed" if step_error is not None else "completed"))
            )
            if self.usage_ledger is not None:
                _, step_norm = self.usage_ledger.record_call(
                    attempt_id=f"{rid}:step:{steps}",
                    subsystem=effective_subsystem,
                    provider_id=route.provider_id,
                    requested_model=route.model_id,
                    response_model=route.model_id,
                    protocol=route.protocol,
                    base_url=route.base_url,
                    started_at=step_started_at,
                    raw_usage=step_raw_usage,
                    session_id=sid,
                    run_id=rid,
                    duration_ms=step_duration_ms,
                    outcome=step_outcome,
                )
            else:
                step_norm = normalize_usage(
                    step_raw_usage,
                    provider_id=route.provider_id,
                    protocol=route.protocol,
                    model_id=route.model_id,
                    base_url=route.base_url,
                )

            if step_norm.usage_status in ("known", "estimated"):
                agg_usage["known_steps"] += 1
                agg_usage["input"] += step_norm.input_non_cached or 0
                agg_usage["output"] += step_norm.output_tokens or 0
                agg_usage["cacheRead"] += step_norm.cached_input_tokens or 0
                agg_usage["cacheWrite"] += step_norm.cache_write_tokens or 0
                agg_usage["totalTokens"] += step_norm.total_tokens or 0
                agg_usage["input_tokens"] += step_norm.input_tokens or 0
                agg_usage["cached_input_tokens"] += step_norm.cached_input_tokens or 0
                agg_usage["cache_write_tokens"] += step_norm.cache_write_tokens or 0
                agg_usage["output_tokens"] += step_norm.output_tokens or 0
                agg_usage["reasoning_tokens"] += step_norm.reasoning_tokens or 0
                agg_usage["total_tokens"] += step_norm.total_tokens or 0
                if step_norm.cost_usd is not None:
                    agg_usage["cost"]["total"] = round(agg_usage["cost"]["total"] + step_norm.cost_usd, 8)
            else:
                agg_usage["unknown_steps"] += 1

            flush_info = restorer.flush(upstream_interrupted=step_interrupted)
            if flush_info["text"]:
                step_text_chunks.append(flush_info["text"])
                emit("text_delta", {"session_id": sid, "run_id": rid, "delta": flush_info["text"]})

            step_text = "".join(step_text_chunks)
            if step_text:
                final_text_parts.append(step_text)

            self._append_trace(
                {
                    "run_id": rid,
                    "session_id": sid,
                    "step": steps,
                    "persisted": True,
                    "request_included": True,
                    "step_observed": not step_interrupted and step_error is None,
                    "rendering_digest": envelope.rendering_digest,
                    "included_refs": list(envelope.included_refs),
                    "model": route.model_id,
                    "provider": route.provider_id,
                    "reasoning_effort": effort,
                    "privacy_stats": pstats,
                    "tool_call_count": len(pending_tool_calls),
                    "interrupted": step_interrupted,
                    "error": step_error,
                },
                trace_records,
            )

            if cancel_event is not None and cancel_event.is_set():
                emit("run.cancelled", {"session_id": sid, "run_id": rid, "status": "cancelled"})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="cancelled",
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    usage=agg_usage,
                    privacy_stats=agg_privacy_stats,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            if step_error is not None or step_interrupted:
                status = "interrupted" if step_interrupted else "failed"
                emit("run.failed", {"session_id": sid, "run_id": rid, "status": status, "interrupted": step_interrupted, "error": step_error})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status=status,
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    error=step_error,
                    error_code="UPSTREAM_INTERRUPTED" if step_interrupted else "PROVIDER_ERROR",
                    usage=agg_usage,
                    privacy_stats=agg_privacy_stats,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            # Classify mode deterministically (zero LLM classifier)
            step_mode = ExecutionModeGate.classify(
                planned_calls=pending_tool_calls,
                tool_descriptors={d.name: d for d in self.tool_executor.registry.descriptors()},
            )
            if step_mode == ExecutionMode.MANAGED_TASK or (mode == ExecutionMode.DIALOGUE and step_mode != ExecutionMode.DIALOGUE):
                mode = step_mode

            # Open Dialogue finishes naturally without forced extra steps
            if not pending_tool_calls:
                full_content = "".join(final_text_parts)
                emit("completed", {"session_id": sid, "run_id": rid, "status": "completed", "content": full_content, "mode": mode.value})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="completed",
                    mode=mode,
                    content=full_content,
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    usage=agg_usage,
                    privacy_stats=agg_privacy_stats,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            # Tool budget fuse
            if total_tool_calls + len(pending_tool_calls) > self.budgets.max_tool_calls:
                err_msg = f"Tool call budget exceeded ({total_tool_calls + len(pending_tool_calls)} > {self.budgets.max_tool_calls})"
                emit("run.failed", {"session_id": sid, "run_id": rid, "status": "failed", "error": err_msg})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="failed",
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    error=err_msg,
                    error_code="BUDGET_TOOL_CALLS_EXCEEDED",
                    usage=agg_usage,
                    privacy_stats=agg_privacy_stats,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            for call in pending_tool_calls:
                emit("tool_call", {"session_id": sid, "run_id": rid, "call_id": call.call_id, "tool_name": call.tool_name})

            # Execute via PTC parallel batcher when all calls are pure E0_READ_ONLY, otherwise sequentially
            step_results: list[ToolResult] = []
            try:
                if self.ptc_batcher.can_batch(pending_tool_calls):
                    step_results = self.ptc_batcher.execute_batch(pending_tool_calls, authority)
                else:
                    for call in pending_tool_calls:
                        step_results.append(self.tool_executor.execute(call, authority))
            except HarnessError as exc:
                ev_kind = "approval_required" if exc.code == "APPROVAL_REQUIRED" else "run.failed"
                emit(ev_kind, {"session_id": sid, "run_id": rid, "code": exc.code, "error": str(exc), "details": exc.details})
                return TurnOutcome(
                    run_id=rid,
                    session_id=sid,
                    status="approval_required" if exc.code == "APPROVAL_REQUIRED" else "failed",
                    mode=mode,
                    content="".join(final_text_parts),
                    steps_executed=steps,
                    tool_calls_executed=total_tool_calls,
                    envelope=envelope,
                    tool_results=all_tool_results,
                    events=events,
                    trace_records=trace_records,
                    error=str(exc),
                    error_code=exc.code,
                    usage=agg_usage,
                    privacy_stats=agg_privacy_stats,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

            total_tool_calls += len(step_results)
            all_tool_results.extend(step_results)
            working_messages.append(
                {
                    "role": "assistant",
                    "content": step_text,
                    "tool_calls": [
                        {"call_id": c.call_id, "name": c.tool_name, "arguments": dict(c.arguments)}
                        for c in pending_tool_calls
                    ],
                }
            )
            for res in step_results:
                emit("tool_result", {"session_id": sid, "run_id": rid, "call_id": res.call_id, "tool_name": res.tool_name, "status": res.status, "idempotent_replay": res.idempotent_replay})
                out_str = json.dumps(res.output, ensure_ascii=False, default=str) if not isinstance(res.output, str) else res.output
                ref = f"tool:{res.tool_name}:{res.call_id}"
                ctx_tracker.register(
                    EvidenceItem(ref=ref, source=res.tool_name, title=f"Tool result {res.tool_name}", content=out_str)
                )
                working_messages.append({"role": "tool", "name": res.tool_name, "tool_call_id": res.call_id, "content": out_str})

        # Step budget exhausted
        err_msg = f"Step budget exceeded ({self.budgets.max_steps} steps)"
        emit("run.failed", {"session_id": sid, "run_id": rid, "status": "failed", "error": err_msg})
        return TurnOutcome(
            run_id=rid,
            session_id=sid,
            status="failed",
            mode=mode,
            content="".join(final_text_parts),
            steps_executed=steps,
            tool_calls_executed=total_tool_calls,
            envelope=envelope,
            tool_results=all_tool_results,
            events=events,
            trace_records=trace_records,
            error=err_msg,
            error_code="BUDGET_STEPS_EXCEEDED",
            usage=agg_usage,
            privacy_stats=agg_privacy_stats,
            duration_ms=round((time.monotonic() - started) * 1000.0, 2),
        )
