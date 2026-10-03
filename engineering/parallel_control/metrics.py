"""Auditable usage deltas and elapsed times from P1 events (no price inference).

Usage counters are cumulative since the explicitly selected scope began. A
session-scoped counter is differenced across attempts; attempt-scoped counters
are independent. All outcomes count, including failures, review and handoff.
Missing/regressed/conflicting counters poison their total rather than becoming 0.
Occurrence time alone measures latency; observed_at is never substituted.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
from .contracts import Contract, ControlResult, Event


@dataclass(frozen=True, kw_only=True)
class UsageRecord(Contract):
    record_id: str
    session_id: str
    attempt_id: str
    task_id: str | None
    observed_at: float
    counter_scope: str
    role: str
    tokens: int | None
    calls: int | None
    extra_cost: float | None
    subscription_usage: float | None
    opportunity_cost: float | None
    currency: str | None
    billing_mode: str
    current_context_tokens: int | None = None
    outcome: str | None = None


MetricReport = ControlResult
CONTROL_ROLES = frozenset(("c0", "c1", "luna", "handoff", "bootstrap"))
COUNTERS = ("tokens", "calls", "extra_cost", "subscription_usage", "opportunity_cost")


def _control(role):
    lowered = role.lower()
    return lowered in CONTROL_ROLES or lowered.startswith(("c1-", "luna-"))


def _valid(value, integer=False):
    return type(value) in ((int,) if integer else (int, float)) and math.isfinite(value) and value >= 0


def _duration(start, finish):
    if start is None or finish is None or finish < start:
        return None
    return finish - start


def _timeline(events):
    unique, limitations = {}, []
    for event in events:
        if not isinstance(event, Event):
            raise TypeError("expected P1 Event")
        if event.event_id in unique and unique[event.event_id] != event:
            limitations.append("conflicting_event:" + event.event_id)
        else:
            unique[event.event_id] = event
    grouped = defaultdict(list)
    for event in unique.values():
        if event.task_id:
            grouped[event.task_id].append(event)
    times, accepted, first_passes, integration_tasks = {}, 0, 0, 0
    human_actions, recurrence, handoff = 0, 0, {}
    for task, chain in grouped.items():
        # Canonical seq is observation order. Use actual occurrence for timing;
        # a late-arriving start may precede a previously observed finish.
        chain.sort(key=lambda e: (e.occurred_at is None,
                                 e.occurred_at if e.occurred_at is not None else 0, e.seq))
        stamps, starts, processing = {}, {}, []
        wait_starts, waits = {}, {"user_pause": [], "environment_wait": []}
        integration_result = None
        for event in chain:
            kind = event.event_type.lower()
            stamp = event.occurred_at
            if kind in ("task_ready", "task_started", "task_accepted"):
                stamps.setdefault(kind, stamp)
            if kind == "task_started":
                starts.setdefault(event.attempt_id, stamp)
            if kind in ("task_finished", "attempt_failed", "attempt_cancelled"):
                processing.append(_duration(starts.pop(event.attempt_id, None), stamp))
            for wait in waits:
                if kind == wait + "_started":
                    wait_starts[wait] = stamp
                elif kind == wait + "_ended":
                    waits[wait].append(_duration(wait_starts.pop(wait, None), stamp))
            if kind in ("integration_pass", "integration_fail") and integration_result is None:
                integration_result = kind == "integration_pass"
            human_actions += kind == "human_action"
            recurrence += kind == "defect_recurrence"
            if kind == "handoff_started":
                handoff.setdefault(task, {})["start"] = stamp
            elif kind == "handoff_finished":
                handoff.setdefault(task, {})["finish"] = stamp
        if "task_accepted" in stamps:
            accepted += 1
        if integration_result is not None:
            integration_tasks += 1
            first_passes += integration_result
        task_times = {
            "delivery_seconds": _duration(stamps.get("task_ready"), stamps.get("task_accepted")),
            "queue_seconds": _duration(stamps.get("task_ready"), stamps.get("task_started")),
            "processing_seconds": (sum(processing) if processing and not starts
                                   and all(t is not None for t in processing) else None),
        }
        for wait, durations in waits.items():
            task_times[wait + "_seconds"] = (None if wait in wait_starts or any(t is None for t in durations)
                                             else sum(durations))
        if any(v is None for v in task_times.values()):
            limitations.append("missing_or_invalid_task_times:" + task)
        times[task] = task_times
    recovery = {task: _duration(stamps.get("start"), stamps.get("finish"))
                for task, stamps in handoff.items()}
    if any(v is None for v in recovery.values()):
        limitations.append("missing_handoff_times")
    return {"task_times": times, "successful_tasks": accepted,
            "first_integration_pass_rate": first_passes / integration_tasks if integration_tasks else None,
            "human_interventions": human_actions, "human_active_seconds": None,
            "defect_recurrences": recurrence, "recurrence_rate": None,
            "handoff_recovery_seconds": recovery,
            "limitations": limitations}


def summarize_metrics(events: list[Event], usage: list[UsageRecord]) -> MetricReport:
    report = _timeline(events)
    limitations = report["limitations"]
    totals, unknown = dict.fromkeys(COUNTERS, 0), set()
    per_attempt, control_tokens, control_calls = defaultdict(int), 0, 0
    records, groups, context, context_times = {}, defaultdict(list), {}, {}
    conflict = False
    for record in usage:
        if not isinstance(record, UsageRecord):
            raise TypeError("expected immutable UsageRecord")
        if record.record_id in records:
            if records[record.record_id] != record:
                conflict = True
                limitations.append("conflicting_usage_id:" + record.record_id)
            continue
        records[record.record_id] = record
        if (not record.session_id or not record.attempt_id or not record.record_id
                or record.counter_scope not in ("session", "attempt")):
            conflict = True
            limitations.append("missing_usage_scope")
            continue
        scope = (record.session_id, None if record.counter_scope == "session" else record.attempt_id)
        groups[scope].append(record)
    # Mixed scope within one session is ambiguous: it can count the same usage twice.
    scopes = defaultdict(set)
    for record in records.values():
        scopes[record.session_id].add(record.counter_scope)
    if any(len(kinds) > 1 for kinds in scopes.values()):
        conflict = True
        limitations.append("mixed_counter_scope")
    currencies = set()
    snapshots = 0
    for scope, chain in groups.items():
        chain.sort(key=lambda r: (r.observed_at, r.record_id))
        previous, stamps = dict.fromkeys(COUNTERS, 0), {}
        for record in chain:
            # Mirrored cumulative observations are not additional consumption.
            identity = (tuple(getattr(record, key) for key in COUNTERS), record.role,
                        record.attempt_id, record.currency, record.billing_mode,
                        record.current_context_tokens)
            if record.observed_at in stamps:
                if stamps[record.observed_at] != identity:
                    conflict = True
                    limitations.append("conflicting_usage_observation:" + record.session_id)
                continue
            stamps[record.observed_at] = identity
            snapshots += 1
            if record.observed_at >= context_times.get(record.session_id, -math.inf):
                context_times[record.session_id] = record.observed_at
                sample = record.current_context_tokens
                context[record.session_id] = sample if _valid(sample, True) else None
            for name in COUNTERS:
                value, old = getattr(record, name), previous[name]
                if not _valid(value, name in ("tokens", "calls")) or old is None or value < old:
                    unknown.add(name)
                    previous[name] = None
                    limitations.append("unknown_or_regressed_" + name + ":" + record.record_id)
                    continue
                delta = value - old
                totals[name] += delta
                previous[name] = value
                if name == "tokens":
                    per_attempt[record.attempt_id] += delta
                    if _control(record.role):
                        control_tokens += delta
                elif name == "calls" and _control(record.role):
                    control_calls += delta
                if name in ("extra_cost", "opportunity_cost"):
                    if record.currency:
                        currencies.add(record.currency)
                    else:
                        unknown.add(name)
                        limitations.append("missing_currency:" + record.record_id)
    if not usage:
        unknown.update(COUNTERS)
        limitations.append("usage_unavailable")
    if conflict:
        unknown.update(COUNTERS)
        context = dict.fromkeys(context)
    if len(currencies) > 1:
        unknown.update(("extra_cost", "opportunity_cost"))
        limitations.append("mixed_currencies")
    # Control proportions require a complete denominator and trustworthy deltas.
    tokens = None if "tokens" in unknown else totals["tokens"]
    calls = None if "calls" in unknown else totals["calls"]
    extra = None if "extra_cost" in unknown else totals["extra_cost"]
    report.update(total_tokens=tokens, known_tokens=totals["tokens"], total_calls=calls,
                  tokens_by_attempt=dict(per_attempt), control_tokens=None if tokens is None else control_tokens,
                  tokens_by_attempt_complete=tokens is not None,
                  control_calls=None if calls is None else control_calls,
                  control_token_share=control_tokens / tokens if tokens else None,
                  control_call_share=control_calls / calls if calls else None,
                  extra_cost=extra, known_extra_cost=totals["extra_cost"],
                  subscription_usage=None if "subscription_usage" in unknown else totals["subscription_usage"],
                  opportunity_cost=None if "opportunity_cost" in unknown else totals["opportunity_cost"],
                  currency=next(iter(currencies)) if len(currencies) == 1 else None,
                  cost_per_successful_task=extra / report["successful_tasks"] if extra is not None and report["successful_tasks"] else None,
                  current_context_by_session=context, distinct_usage_snapshots=snapshots,
                  limitation_scope="offline projection; no model or production measurements")
    limitations.extend(("human_active_time_unavailable", "regression_population_unavailable"))
    report["limitations"] = tuple(dict.fromkeys(limitations))
    return MetricReport(status="unknown" if unknown else "ok", revision=0, data=report)
