"""Offline telemetry analysis. No application launcher or model access."""
import asyncio
import ctypes
import itertools
import json
import math
import os
import statistics
import sys
import time
from uuid import UUID
from collections import defaultdict
from pathlib import Path


MARKS = [
    "encode_start",
    "encode_end",
    "request",
    "upload_end",
    "headers",
    "first_token",
    "parsed",
]
FIELDS = set(
    MARKS
    + ["seq", "at", "shown", "received", "x", "y", "down", "connection_reused", "proxy"]
)
EXTRA_MARKS = {"reasoning_start", "arguments_start", "text_start", "completed_at", "first_action_ready", "base64_end", "policy_at", "build_end", "stream_end", "usage_at"}
FLAGS = ("connection_reused", "proxy", "protocol_h2", "protocol_h3", "preencode_hit")
COUNTERS = [
    "prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens",
    "image_tokens", "image_width", "image_height",
    "request_bytes",
    "response_bytes",
    "image_bytes",
    "encoded_bytes",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
]
VISUAL = ("visual_feedback_observed", "visual_feedback_unknown")
NETWORK = [
    "connection_reused",
    "proxy",
    "dns_ms",
    "connect_ms",
    "tls_ms",
    "request_send_ms",
    "ttfb_ms",
    "transaction_ms",
]
GROUPED = {"network", "frame", "decision", "validated", "post", "receipt"}
PERSISTENT_EVENTS = (
    "semantic_registered", "tracking_ready", "spatial_ready",
    "plan_invalidated", "target_unavailable",
)
EXTRA = set(PERSISTENT_EVENTS) | set(VISUAL) | {
    "request_started",
    "item_ready",
    "waiting_for_frame",
    "enqueued",
    "promoted",
    "early_grant",
    "reconciled",
    "receipt_unknown",
    "turn_failed",
    "observation_requested",
    "unchanged_after_input",
    "grid_unresolved",
    "authorized",
    "feedback",
    "feedback_deferred",
    "cancellation",
    "stale",
    "first_token",
    "intent",
    "stopped",
}
BOARD = [
    "overlay",
    "overlay_error",
    "ready",
    "visible",
    "down",
    "complete",
    "aborted",
    "expired",
    "missing_window",
    "bad_fixture",
    "unscored_input",
    "capture_error",
    "no_frame",
]


# Mirror the export boundary in RTSessionAudit. Raw board traces have a separate schema.
AUDIT_KINDS = frozenset("""
vision_ready request_started network decision turn_failed item_ready semantic_registered step_bound step_verified
spatial_ready post receipt receipt_unknown feedback visual_feedback_unknown plan_invalidated stale
cancellation task_completed stopped request_suppressed review_queued review_applied step_registered
review_rejected
tracking_ready target_unavailable detection_changed spatial_rejected proof_stale effect_confirmed
effect_rejected drain_finished visual_feedback_observed observation_requested feedback_deferred
authorized validated enqueued promoted early_grant reconciled waiting_for_frame
unchanged_after_input grid_unresolved first_token intent
""".split())
AUDIT_IDENTIFIERS = frozenset("""
seq action_id request_id demand_id intent_id instance_id solve_id solve_seq validated_seq
intent_version geometry_epoch target_epoch step frame_seq dependency predecessor predecessor_action
observation_version evidence_version phase_version state_version ordinal
""".split())
AUDIT_BOOLEANS = frozenset("""
unchanged_reuse provisional lookahead local ok independent sealed scope_verified pipelined early duplicate
target_changed relevant visual_feedback_observed visual_feedback_unknown recurring network_expired
initial_binding
""".split())
AUDIT_NUMBERS = frozenset("""
received at steps count down shown request encode_start encode_end base64_end preencode_hit upload_end
first_token first_action_ready parsed stream_end http_status not_sent invalid_stream
stream_parse_failure stream_trailer_failure stream_missing_completion tool_target_plan
tool_follow_target tool_click tool_done tool_stop tool_other item_rejected requested_none
output_mismatch reasoning_tokens input_tokens output_tokens cached_tokens
requested_high requested_low completed_commands final_calls no_command recurring_steps
missing_network missing_network_reports network_missing feedback_observed feedback_unknown
superseded headers body_start completed_at build_end policy_at usage_at reasoning_start
arguments_start text_start prompt_tokens completion_tokens total_tokens image_tokens image_width
image_height request_bytes response_bytes image_bytes encoded_bytes prompt_cache_hit_tokens
prompt_cache_miss_tokens connection_reused proxy protocol_h2 protocol_h3 dns_ms connect_ms tls_ms
request_send_ms ttfb_ms transaction_ms stream_final_mismatch stream_reconciliation_failure
stream_completion_failure stream_output_mismatch stream_item_rejected
stream_unknown_event missing_reports server_created model_mismatch
binding_pixels binding_components binding_area_rejected binding_fill_rejected
binding_aspect_rejected binding_accepted
""".split())
AUDIT_TAGS = {
    "click_basis": frozenset(["single_action", "needs_judgment", "no_safe_binding"]),
    "occluder": frozenset(["same_process", "external"]),
    "occlusion_layer": frozenset(["normal", "other"]),
    "occlusion_alpha": frozenset(["opaque", "translucent", "unknown"]),
    "occlusion_area": frozenset(["full", "under_one_percent", "partial"]),
    "editor_overlap": frozenset(["unknown", "inside", "outside"]),
    "keyboard_failure": frozenset(["route", "missing_focus", "focus_guard", "focus_changed", "window_scope", "window_metadata", "window_owner", "window_geometry", "window_hidden", "window_missing", "window_occluded", "permission", "foreground", "packet", "capture", "deadline"]),
    "input_failure": frozenset([
        "route", "missing_focus", "focus_guard", "focus_changed", "window_scope", "window_metadata",
        "window_owner", "window_geometry", "window_hidden", "window_missing", "window_occluded",
        "permission", "permission_screen", "permission_post", "foreground", "packet", "capture",
        "deadline", "closed", "source_display", "source_capture", "point_outside", "event_source",
        "workspace_route", "window_hit", "click_window", "bound_capture", "source_stale", "drag_scope",
        "entry_rejected"
    ]),
    "role": frozenset("""
        owner successor review""".split()),
    "cause": frozenset("""
        initial intent geometry lookahead next_action missing ambiguous no_safe_point effect_review
        plan_review lost_binding no_active_plan unobservable validation_failed absent""".split()),
    "method": frozenset("""
        explicit slq templateCenter axCenter""".split()),
    "delivery": frozenset("""
        delivered not_sent partial unknown failed posted queued""".split()),
    "level": frozenset("""
        L1 L2 L3""".split()),
    "requested_effort": frozenset("""
        high low none""".split()),
    "plan_kind": frozenset("""
        target_plan follow_target""".split()),
    "trigger": frozenset("""
        once appearance replacement relocation""".split()),
    "binding": frozenset("""
        predicate named template visual_rule ax_title explicit""".split()),
    "state": frozenset(["absent","ambiguous","unobservable","found"]),
    "binding_reason": frozenset(["no_pixels","no_components","filtered_area","filtered_fill",
        "filtered_aspect","multiple","fewer_than_pair","geometry","window_layer","ok"]),
    "condition": frozenset("""
        absent present delivery""".split()),
    "source": frozenset("""
        model observed_absent observed_present""".split()),
    "op": frozenset("""
        click rightClick doubleClick pressKey typeText scroll move mouseMove drag verify done stop
        target_plan follow_target""".split()),
    "reason": frozenset("""
        deadline limit done stop takeover target_closed target_exited feedback_unknown cancelled
        cancel product_code invalid_limits invalid_decision invalid_point declined stale_action
        receipt_timeout model_failed invalid_stream provider_failed lease_expired transport_failed
        post_failed partial_input capture_failed monitor_lost target_lost capture_error geometry
        absent ambiguous unobservable no_safe_point validation_failed missing lost_binding stale
        stale_before_down invalidated rejected mismatch unknown manual closed replaced inactive
        start_failed asr_failed stopped shape rule binding evidence reconcile""".split()),
    "status": frozenset("""
        delivered not_sent partial unknown failed posted queued""".split()),
    "completion_source": frozenset("""
        none model observed_absent observed_present""".split()),
}
EXTRA.update(AUDIT_KINDS - GROUPED)


def _audit_event(event):
    if not isinstance(event, dict) or not isinstance(event.get("kind"), str):
        raise ValueError("invalid audit event")
    if event["kind"] not in AUDIT_KINDS:
        return None
    row = {"kind": event["kind"]}
    for key, value in event.items():
        if key in AUDIT_IDENTIFIERS and type(value) is int and 0 <= value < 2**63:
            row[key] = value
        elif key in AUDIT_BOOLEANS and type(value) is bool:
            row[key] = value
        elif key in AUDIT_NUMBERS and type(value) in (float, int) and -sys.float_info.max <= value <= sys.float_info.max:
            row[key] = value
        elif key in AUDIT_TAGS and isinstance(value, str) and value in AUDIT_TAGS[key]:
            row[key] = value
        elif key == "task_id" and isinstance(value, str):
            try:
                canonical = str(UUID(value))
            except ValueError:
                continue
            if canonical == value.lower():
                row[key] = canonical
    return row


def read_audit(envelope):
    """Read a decoded v1/v2 export, preserving event order and missing observations."""
    if not isinstance(envelope, dict) or type(envelope.get("version")) is not int or envelope["version"] not in (1, 2):
        raise ValueError("invalid audit version")
    if not isinstance(envelope.get("events"), list) or type(envelope.get("starts")) is not int:
        raise ValueError("invalid audit envelope")
    rows = [row for event in envelope["events"] if (row := _audit_event(event)) is not None]
    starts = sum(row["kind"] == "request_started" for row in rows)
    if starts != envelope["starts"]:
        raise ValueError("inconsistent audit starts")
    return {"version": envelope["version"], "starts": starts, "events": rows}


def request_timeline(rows):
    """Join one session's sanitized events. No claim about a hit or provider execution."""
    requests = defaultdict(lambda: defaultdict(list))
    frames = defaultdict(list)
    for row in rows:
        if "task_id" not in row or "intent_version" not in row:
            continue
        scope = row["task_id"], row["intent_version"]
        if row["kind"] == "vision_ready":
            frames[scope].append(row)
        if "request_id" in row:
            requests[scope + (row["request_id"],)][row["kind"]].append(row)

    result = []
    for (task, version, rid), events in requests.items():
        if len(events["request_started"]) != 1:
            continue
        start = events["request_started"][0]
        summary = dict(task_id=task, intent_version=version, request_id=rid,
                       encoded_while_inflight=[], first_down_before_completed=None,
                       first_down_before_eof=None)
        result.append(summary)
        if len(events["network"]) != 1 or events["turn_failed"]:
            continue
        net = events["network"][0]
        if (net.get("not_sent") or net.get("invalid_stream") or net.get("http_status") != 200
                or net.get("seq") != start.get("seq") or "seq" not in start
                or "request" not in net or "completed_at" not in net
                or net["request"] >= net["completed_at"]):
            continue
        # Prove a newer frame was received AND newly encoded inside the
        # request, without treating cache hits or frame submission as work.
        for f in frames[task, version]:
            if (f.get("geometry_epoch") == start.get("geometry_epoch") and "geometry_epoch" in start
                    and f.get("seq", -1) > start["seq"] and f.get("unchanged_reuse") is False
                    and all(k in f for k in ("received", "encode_start", "encode_end", "base64_end"))
                    and net["request"] < f["received"] <= f["encode_start"] < f["encode_end"]
                    <= f["base64_end"] < net["completed_at"]):
                summary["encoded_while_inflight"].append(f["seq"])
        if not events["post"] or len(events["reconciled"]) != 1 or "first_action_ready" not in net:
            continue
        first = events["post"][0]
        aid = first.get("action_id")
        if aid is None or sum(p.get("action_id") == aid for p in events["post"]) != 1:
            continue
        receipts = [r for r in events["receipt"] if r.get("action_id") == aid]
        if len(receipts) != 1:
            continue
        ack = receipts[0]
        if (ack.get("ok") is not True or ack.get("level") != "L1" or ack.get("delivery") != "delivered"
                or not all(k in first and first[k] == ack.get(k) for k in ("method", "seq", "geometry_epoch"))
                or "at" not in first or "at" not in ack or "down" not in ack
                or not 0 < net["request"] <= net["first_action_ready"] <= first["at"] <= ack["down"] <= ack["at"]):
            continue
        summary["first_down_before_completed"] = ack["down"] < net["completed_at"]
        if net.get("stream_end", 0) >= net["completed_at"]:
            summary["first_down_before_eof"] = ack["down"] < net["stream_end"]
    return result


def recurring_slq_evidence(rows):
    """Return linked L1 evidence only. Cannot attest provider identity, real input or hits."""
    requests = defaultdict(lambda: defaultdict(list))
    actions = defaultdict(lambda: defaultdict(list))
    bindings, solves = {}, {}
    node = ("intent_id", "step", "geometry_epoch")
    proof = (*node, "instance_id", "target_epoch", "solve_id", "solve_seq")
    identity = (*proof, "validated_seq", "request_id", "intent_version", "seq")
    for index, row in enumerate(rows):
        if "task_id" not in row or "request_id" not in row or "intent_version" not in row:
            continue
        scope = row["task_id"], row["intent_version"], row["request_id"]
        requests[scope][row["kind"]].append((index, row))
        if row["kind"] == "step_bound" and row.get("op") == "click" and row.get("binding") == "visual_rule":
            bindings.setdefault((scope, *(row.get(k) for k in node), row.get("instance_id"), row.get("trigger")), index)
        if row["kind"] == "spatial_ready" and row.get("method") == "slq":
            solves.setdefault((scope, *(row.get(k) for k in proof)), index)
        if "action_id" in row:
            actions[row["task_id"], row["action_id"]][row["kind"]].append((index, row))

    chains = defaultdict(list)
    for events in actions.values():
        stages = ("authorized", "validated", "post", "receipt")
        if any(len(events[k]) != 1 for k in stages) or events["proof_stale"] or events["receipt_unknown"]:
            continue
        (a, auth), (v, valid), (p, post), (r, receipt) = (events[k][0] for k in stages)
        if not (a < v < p < r and post.get("op") == "click" and post.get("delivery") in ("queued", "posted")
                and receipt.get("level") == "L1" and receipt.get("ok") is True
                and receipt.get("delivery") == "delivered" and receipt.get("down", 0) > 0):
            continue
        scope = post["task_id"], post["intent_version"], post["request_id"]
        req = requests[scope]
        if any(len(req[k]) != 1 for k in ("request_started", "network", "semantic_registered", "reconciled")):
            continue
        start, network, plan, reconciled = (req[k][0] for k in
            ("request_started", "network", "semantic_registered", "reconciled"))
        wire = network[1]
        if not (start[0] < plan[0] < reconciled[0] and start[1].get("role") in ("owner", "successor")
                and wire.get("http_status") == 200 and wire.get("tool_target_plan") == 1
                and wire.get("final_calls") == 1 and not req["turn_failed"]
                and plan[1].get("plan_kind") == "target_plan" and plan[1].get("recurring_steps", 0) > 0):
            continue
        def matches(row, keys):
            return all(k in post and post[k] == row.get(k) for k in keys)
        if not all(matches(row, identity) and row.get("local") is True and row.get("method") == "slq"
                   for row in (auth, valid, post, receipt)):
            continue
        steps = [(i, s) for i, s in req["step_registered"] if matches(s, node)]
        if len(steps) != 1:
            continue
        i, step = steps[0]
        if not (plan[0] < i < v and step.get("binding") == "visual_rule"
                and step.get("trigger") in ("appearance", "replacement", "relocation")
                and post["solve_seq"] <= post["validated_seq"]):
            continue
        bound = bindings.get((scope, *(post[k] for k in node), post["instance_id"], step["trigger"]), -1)
        solved = solves.get((scope, *(post[k] for k in proof)), -1)
        if not i < bound < solved < a:
            continue
        chains[(*scope, *(post[k] for k in node))].append((post, receipt["down"]))

    result = []
    for key, pairs in chains.items():
        posts = [post for post, _ in pairs]
        # Motion or an appearance-version change within one instance is not
        # evidence of a new instance. Replayed events cannot increase support.
        if len({p["solve_id"] for p in posts}) != len(posts) or any(
            t1 >= t2 or a["solve_seq"] >= b["solve_seq"] or a["target_epoch"] >= b["target_epoch"]
            for (a, t1), (b, t2) in zip(pairs, pairs[1:])
        ):
            continue
        result.append(dict(task_id=key[0], intent_version=key[1], request_id=key[2], intent_id=key[3],
                           action_ids=[p["action_id"] for p in posts],
                           instances=len({p["instance_id"] for p in posts})))
    return result


def repeated_demand_requests(rows):
    demands = [(r.get("task_id"), r["demand_id"]) for r in rows
               if r["kind"] == "request_started" and "demand_id" in r]
    return len(demands) - len(set(demands)) if demands else None


def clean(event, board=False):
    if not board and "events" in event and "kind" not in event:
        return read_audit(event)
    kind = event["kind"]
    if kind not in (BOARD if board else GROUPED | EXTRA):
        if board or not isinstance(kind, str):
            raise ValueError("unexpected event")
        return None
    fields = FIELDS.union(
        a + "_ms"
        for a in (
            "encode",
            "upload",
            "headers",
            "first_token",
            "parse",
            "request",
            "total",
            "dns",
            "connect",
            "tls",
            "ttft",
        )
    )
    if kind == "network":
        fields = {"seq", "at", "superseded", "not_sent", "http_status", "invalid_stream", "completed_commands",
                  "final_calls", "no_command", "output_mismatch", *NETWORK}
    else:
        fields.update(("model_ms", "decode_ms"))
    fields.update(
        [
            "count",
            "ordinal",
            "predecessor",
            "state_version",
            "intent_version",
            "frame_seq",
            "width",
            "height",
            "server_created",
            "model_mismatch",
        ]
    )
    if kind == "post":
        fields.update("slq_x slq_y slq_ox slq_oy slq_side slq_columns slq_a slq_b slq_history slq_holes slq_extract_ms slq_solve_ms".split())
    if not board:
        fields.update(COUNTERS, EXTRA_MARKS, FLAGS, MARKS, {"request_id", "action_id", "geometry_epoch", "target_epoch"})
    if board:
        fields = fields.union(
            [
                "pid",
                "window",
                "center_x", "center_y", "origin_x", "origin_y", "size_pt",
                "screen_w", "screen_h", "scale", "moving",
                "points",
                "pixels",
                "turn",
                "requested",
                "target",
                "input",
                "hits",
                "misses",
                "deadline",
            ]
        )
    row = {"kind": kind}
    for name in fields.intersection(event):
        value = event[name]
        if value is None and name in COUNTERS:
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("invalid number")
        if name in ("request_id", "action_id", "geometry_epoch", "target_epoch") and (value < 0 or int(value) != value):
            raise ValueError("invalid identifier")
        if (name in FLAGS or name == "superseded") and value not in (0, 1):
            raise ValueError("invalid flag")
        row[name] = value
    for name in (
        ("correct",)
        if board
        else ("ok", "independent", "sealed", "scope_verified", "pipelined", "early", "lookahead", "provisional", "duplicate", "target_changed", "relevant", *VISUAL)
    ):
        if name in event and type(event[name]) is bool:
            row[name] = event[name]
    if not board:
        # Never persist target_id, which may contain private application text.
        if event.get("task_id") is not None:
            if not isinstance(event["task_id"], str):
                raise ValueError("invalid task identifier")
            row["task_id"] = str(UUID(event["task_id"]))
        if kind == "post" and "local" in event:
            if type(event["local"]) is not bool:
                raise ValueError("invalid local flag")
            row["local"] = event["local"]
        if kind == "post" and event.get("op") == "click":
            row["op"] = "click"
        if event.get("level") in ("L1", "L3"):
            row["level"] = event["level"]
        if event.get("visual_state") in (
            "initial", "unchanged", "changed", "target_changed", "outside_target"
        ):
            row["visual_state"] = event["visual_state"]
    if not board:
        audit = _audit_event(event)
        if audit:
            row.update(audit)
    if kind == "stopped":
        row.setdefault("reason", "redacted")
    if "at" not in row:
        raise ValueError("missing timestamp")
    return row


def concurrency_evidence(rows):
    """Count causal overlaps, never treating a scheduled task as a network send."""
    starts, reconciled, promoted, posts, receipts = {}, {}, {}, {}, {}
    grants, completion_start = {}, {}
    invalid_tails = set()
    early_confirmed = 0
    calls, parsed, frames, admitted = {}, {}, {}, []
    uploads, headers = {}, {}
    violations = []
    children = defaultdict(list)
    for row in rows:
        kind, rid, at = row["kind"], row.get("request_id"), row["at"]
        if kind == "frame" and "shown" in row:
            frames[row["seq"]] = row["shown"]
        if rid is None:
            continue
        if kind == "request_started":
            starts[rid] = row
            if "predecessor" in row:
                children[row["predecessor"]].append(rid)
        if kind == "turn_failed" or row.get("invalid_stream"):
            invalid_tails.add(rid)
        if kind in {"network", "decision"}:
            if "completed_at" in row:
                completion_start[rid] = row["completed_at"]
            if "request" in row:
                calls[rid] = row["request"]
            if "parsed" in row:
                parsed[rid] = row["parsed"]
            if "upload_end" in row:
                uploads[rid] = row["upload_end"]
            if "headers" in row and row.get("http_status") == 200:
                headers[rid] = row["headers"]
        if kind == "enqueued":
            admitted.append(row)
        if kind == "reconciled":
            reconciled[rid] = at
        if kind == "early_grant":
            if rid in grants:
                violations.append("duplicate_early_grant")
            grants[rid] = row
        if kind == "promoted":
            promoted[rid] = at
        if "action_id" not in row:
            continue
        key = rid, row["action_id"]
        if kind == "post":
            if key in posts:
                violations.append("duplicate_post")
            posts[key] = row
        elif kind == "receipt":
            if key in receipts:
                violations.append("duplicate_receipt")
            receipts[key] = row

    before_receipt = before_tail = before_both = queued = 0
    dispatch_overlap = response_overlap = missing_transport = missing_completion = 0
    for item in admitted:
        if any(key[0] == item["request_id"] and key in receipts
               and post.get("ordinal", -1) < item.get("ordinal", -1)
               and post["at"] < item["at"] < receipts[key]["at"] for key, post in posts.items()):
            queued += 1

    for parent, ids in children.items():
        for child in ids:
            start = starts[child]
            attempts = [(key, row) for key, row in posts.items()
                        if key[0] == parent and row["at"] < start["at"]]
            if not attempts:
                violations.append("missing_predecessor_post")
                continue
            key, prior = max(attempts, key=lambda pair: pair[1]["at"])
            ack = receipts.get(key, {})
            shown = frames.get(start.get("seq"))
            if sum(starts[n]["at"] > prior["at"] for n in ids if n <= child) > 1:
                violations.append("duplicate_successor")
            prefix = []
            for (rid, _), row in posts.items():
                if rid != child:
                    continue
                if row.get("early"):
                    grant = grants.get(child, {})
                    preceding = [(k, p) for k, p in posts.items() if k[0] == parent]
                    safe = (
                        grant.get("predecessor") == parent and grant["at"] <= row["at"]
                        and ack.get("ok") and shown is not None and "down" in ack and ack["down"] < shown
                        and prior.get("sealed") and row.get("ordinal") == len(prefix) and row.get("op") == "click"
                        and row.get("independent") and row.get("scope_verified")
                        and all(p.get("early") and p.get("independent") and p.get("scope_verified")
                                and not p.get("sealed") and p["at"] <= row["at"]
                                and any(axis in row and axis in p and abs(row[axis]-p[axis]) > 32
                                        for axis in ("x", "y"))
                                for p in prefix)
                        and all(p.get("op") == "click" and p.get("independent") and p.get("scope_verified")
                                and receipts.get(k, {}).get("ok") and receipts[k]["at"] <= grant["at"]
                                and any(axis in row and axis in p and abs(row[axis]-p[axis]) > 32
                                        for axis in ("x", "y"))
                                for k, p in preceding)
                    )
                    if not safe:
                        violations.append("unsafe_early_input")
                    elif parent in invalid_tails or parent not in reconciled:
                        violations.append("unreconciled_early_parent")
                    elif parent in completion_start and receipts.get((rid, row["action_id"]), {}).get("ok"):
                        down = receipts[rid, row["action_id"]].get("down")
                        if down is not None and row["at"] <= down < completion_start[parent]:
                            early_confirmed += 1
                    prefix.append(row)
                    continue
                prefix.append(row)
                if not (ack.get("ok") and parent in reconciled and child in promoted
                        and parent in parsed and shown is not None and "down" in ack
                        and ack["down"] < shown and max(ack["at"], parsed[parent]) <= reconciled[parent]
                        <= promoted[child] <= row["at"]):
                    violations.append("premature_successor_input")
            dispatch = calls.get(child)
            if dispatch is None or shown is None or not ack.get("ok") or "down" not in ack:
                missing_transport += 1
                continue
            if not ack["down"] < shown <= dispatch:
                continue
            # request is recorded BEFORE URLSession.resume(). Distinguish
            # dispatch from confirmed upload and from a local protocol reply.
            completed = completion_start.get(parent)
            if completed is None:
                missing_completion += 1
            else:
                gate = min(ack["at"], completed)
                dispatch_overlap += int(dispatch < gate)
                if child in headers:
                    response_overlap += int(dispatch <= headers[child] < gate)
            sent = uploads.get(child)
            if sent is None or sent < dispatch:
                missing_transport += 1
                continue
            before_receipt += int(sent < ack["at"])
            if completed is not None:
                before_tail += int(sent < completed)
                before_both += int(sent < min(ack["at"], completed))
    for (rid, _), row in posts.items():
        if row.get("early") and (rid not in grants or "predecessor" not in starts.get(rid, {})):
            violations.append("orphan_early_input")
    return dict(
        early_grants=len(grants), independent_inputs_before_parent_completion=early_confirmed,
        admitted_during_l1=queued, successor_sends_before_l1=before_receipt,
        successor_sends_before_completion=before_tail, successor_sends_before_both=before_both,
        successor_dispatches_before_both=dispatch_overlap,
        successor_responses_before_both=response_overlap, missing_upload_evidence=missing_transport,
        missing_completion_evidence=missing_completion,
        lookahead_attempts=sum(map(len, children.values())), violations=violations,
        overlap=("INVALID" if violations else "OBSERVED" if (before_receipt or before_tail)
                 else "UNVERIFIED" if missing_transport or missing_completion else "NOT_OBSERVED"),
    )


def metrics(board, runtime):
    from .visual_test import summarize

    score = summarize(board)
    total = score["hits"] + score["misses"]
    score["accuracy"] = score["hits"] / total if total else None
    total += score["unfinished"]
    score["accuracy_including_unfinished"] = score["hits"] / total if total else None
    start = board[-1]["deadline"] - 60
    end = board[-1]["deadline"]
    groups = defaultdict(dict)
    starts, stale, cancelled = {}, set(), set()
    runtime = list(runtime)
    action_ids = defaultdict(set)
    actions = defaultdict(dict)
    observed = set()
    observed_ids = set()
    for row in runtime:
        if "action_id" in row and "request_id" in row:
            action_ids[row["request_id"]].add(row["action_id"])
    for row in runtime:
        kind = row["kind"]
        rid = row.get("request_id", row.get("action_id"))
        identity = ("request", rid) if rid is not None else row.get(
            "seq", (row.get("intent_version"), row["at"])
        )
        # Legacy single-action traces may omit the ID on the receipt.
        if kind in {"validated", "post", "receipt", "feedback", "visual_feedback_observed"}:
            aid = row.get("action_id")
            if aid is None and action_ids.get(rid):
                if len(action_ids[rid]) != 1:
                    raise ValueError("ambiguous action")
                aid = next(iter(action_ids[rid]))
            action = (identity, aid)
            if (start <= row["at"] < end and ("seq" in row or rid is not None)
                    and (kind == "visual_feedback_observed"
                         or (kind == "feedback" and row.get("visual_feedback_observed")))):
                observed.add(action)
                if aid is not None:
                    observed_ids.add(action)
        if kind not in GROUPED:
            if kind == "request_started":
                starts.setdefault(identity, row["at"])
                groups[kind].setdefault(identity, row)
            elif kind == "stale":
                stale.add(identity)
            elif kind == "cancellation":
                cancelled.add(identity)
            continue
        group = groups[kind]
        seq = row["seq"] if kind == "frame" else identity
        if kind in {"validated", "post", "receipt"}:
            seq = action
            actions[identity][action] = None
        if kind == "network" and seq in group:
            previous = group[seq]
            common = (previous.keys() & row.keys()) - {"at"}
            if any(previous[k] != row[k] for k in common):
                raise ValueError("conflicting network metrics")
            row = {**previous, **row}
        elif seq in group and group[seq] != row:
            raise ValueError("conflicting sequence")
        group[seq] = row
    # Legacy decisions carry a later transport timestamp for the same start.
    requests = {
        seq: row["request"]
        for seq, row in groups["decision"].items()
        if "request" in row
    }
    for identity, row in groups["network"].items():
        if "request" in row:
            requests.setdefault(identity, row["request"])
    # The network clock is authoritative. Preparation can precede turn 1.
    for identity, at in starts.items():
        requests.setdefault(identity, at)
    superseded = {key for key, row in groups["network"].items() if row.get("superseded")}
    scheduled = requests.keys() | superseded
    not_sent = {key for key, row in groups["network"].items() if row.get("not_sent")}
    for key in superseded | not_sent:
        requests.pop(key, None)
    scored = {seq for seq, at in requests.items() if start <= at < end}
    posts = {seq for seq, row in groups["post"].items() if start <= row["at"] < end}
    local = {key for key, post in groups["post"].items() if post.get("local")}
    # Feedback may cross the warm-up boundary. Count an identified event
    # only when its corresponding action belongs to this scoring window.
    observed -= observed_ids - posts
    missing = len(posts - groups["receipt"].keys())
    failed = sum(
        not groups["receipt"][seq]["ok"] for seq in posts & groups["receipt"].keys()
    )
    samples = defaultdict(list)

    connections = []
    clicks = {}
    decisions = []
    pending = []

    def span(a, b, data):
        if a in data and b in data and start <= data[a] <= data[b]:
            samples[a + "_to_" + b].append((data[b] - data[a]) * 1000)

    timed = ((k, v) for k, v in groups["decision"].items() if "request" in v)
    ordered = sorted(timed, key=lambda pair: pair[1]["request"])
    overlap = eligible = 0
    parsed_pairs = early_posts = early_downs = 0
    for i, (seq, decision) in enumerate(ordered):
        if seq not in scored:
            continue
        frame_id = decision.get("seq", decision.get("frame_seq"))
        frame = groups["frame"].get(frame_id, {})
        late = groups["network"].get(seq, {})
        decision = {**late, **decision}
        begin = starts.get(seq, decision.get("encode_start", decision["request"]))
        decisions.append((frame_id, begin, decision["at"]))
        network = {
            k: v for source in (decision, late) for k, v in source.items()
            if k in NETWORK or k in FLAGS
        }
        connections.append(network)
        for name, value in network.items():
            if name.endswith("_ms"):
                samples[name[:-3]].append(value)
        for name in (
            "encode",
            "upload",
            "headers",
            "first_token",
            "parse",
            "request",
            "total",
            "ttft",
            "model",
            "decode",
        ):
            if name + "_ms" in decision:
                samples[name].append(decision[name + "_ms"])
        data = {**frame, **decision, "decision": decision["at"]}
        for a, b in (
            ("encode_end", "base64_end"), ("base64_end", "build_end"),
            ("policy_at", "build_end"), ("build_end", "request"),
            ("parsed", "stream_end"), ("request", "usage_at"),
        ):
            span(a, b, data)
        if seq in starts:
            data["request_started"] = begin
            span("request_started", "request", data)
            finish = data.get("base64_end", data.get("encode_end"))
            lo = data.get("encode_start")
            if lo is not None and finish is not None and lo <= finish <= data["request"]:
                hidden = max(0, min(begin, finish) - lo)
                samples["preencode_overlap"].append(hidden * 1000)
                samples["encode_critical"].append((finish - lo - hidden) * 1000)
        for a, b in itertools.pairwise(["shown", "received", *MARKS, "decision"]):
            span(a, b, data)
        span("request", "parsed", data)
        request_data = data
        for action in actions[seq]:
            if action in local:
                continue
            data = dict(request_data, action_id=action[1])
            if action in groups["validated"]:
                data["validated"] = groups["validated"][action]["at"]
            if action in groups["post"]:
                data["post"] = groups["post"][action]["at"]
                receipt = groups["receipt"].get(action)
                if receipt:
                    pending.append((frame_id, data["post"], receipt["at"]))
                if receipt and receipt["ok"]:
                    data["receipt"] = receipt["at"]
                    if "down" in receipt:
                        data["down"] = receipt["down"]
                        if action in posts and "parsed" in data:
                            parsed_pairs += 1
                            early_posts += int(data["post"] < data["parsed"])
                            early_downs += int(data["down"] < data["parsed"])
                            samples["post_minus_parsed"].append((data["post"] - data["parsed"]) * 1000)
                            span("first_action_ready", "parsed", data)
                            span("first_action_ready", "post", data)
                        clicks[action] = (data, groups["post"][action], network)
                    if i + 1 < len(ordered):
                        nxt = ordered[i + 1][1]["request"]
                        if data["post"] <= nxt < end:
                            eligible += 1
                            overlap += int(nxt < receipt["at"])
                            span("post", "next_request", dict(data, next_request=nxt))
            for a, b in itertools.pairwise(["decision", "post", "down", "receipt"]):
                span(a, b, data)
            span("decision", "validated", data)
            span("validated", "down", data)
            span("shown", "down", data)

    # A local dispatch can outlive its originating request's scoring window.
    # Only use the current frame and measured action timestamps.
    timings = []
    for action in sorted(local & posts, key=lambda k: groups["post"][k]["at"]):
        post = groups["post"][action]
        receipt = groups["receipt"].get(action)
        frame_id = post.get("seq", post.get("frame_seq"))
        data = dict(seq=frame_id, request_id=post.get("request_id"),
                    action_id=action[1], post=post["at"])
        frame = groups["frame"].get(frame_id, {})
        for mark in ("shown", "received"):
            if mark in frame:
                data[mark] = frame[mark]
        if action in groups["validated"]:
            data["validated"] = groups["validated"][action]["at"]
        if receipt:
            data["receipt"] = receipt["at"]
            pending.append((frame_id, post["at"], receipt["at"]))
            if receipt["ok"] and "down" in receipt:
                data["down"] = receipt["down"]
                clicks[action] = (data, post, {})
        timing = {k: data[k] for k in ("request_id", "action_id", "seq")}
        timing["ok"] = receipt["ok"] if receipt else None
        for a, b in (("shown", "down"), ("validated", "down"), ("post", "down"),
                     ("down", "receipt"), ("post", "receipt")):
            span(a, b, data)
            timing[f"{a}_to_{b}_ms"] = (
                (data[b] - data[a]) * 1000
                if a in data and b in data and start <= data[a] <= data[b] else None
            )
        timings.append(timing)

    def concurrent(intervals):
        return sum(
            any(
                other != seq and lo <= frame["received"] < hi
                for other, lo, hi in intervals
            )
            for seq, frame in groups["frame"].items()
            if start <= frame.get("received", -1) < end
            and frame.get("shown", start) >= start
        )

    hits = []
    visible = {r["turn"]: r["shown"] for r in board if r["kind"] == "visible"}
    for row in board:
        if row["kind"] != "down" or row["turn"] <= 0:
            continue
        span("input", "down", row)
        if not row["correct"]:
            continue
        shown = visible[row["turn"]]
        hit = {"turn": row["turn"], "seq": None, "segments_ms": None}
        hits.append(hit)
        # CGEvent is constructed before dispatch. Its input timestamp can
        # precede runtime down. Require a unique point within the turn.
        matches = []
        for seq, (data, post, network) in clicks.items():
            if not shown <= data["post"] <= data["down"] <= row["down"]:
                continue
            if "input" in row and not data["post"] <= row["input"] <= row["down"]:
                continue
            if all(
                k in post and k in row and abs(post[k] + 0.5 - row[k]) <= 1
                for k in ("x", "y")
            ):
                matches.append(seq)
        if len(matches) != 1:
            continue
        seq = matches[0]
        data, _, network = clicks[seq]
        marks = dict(data, visible=shown, board_down=row["down"])
        if marks.get("shown", -1) < shown:
            marks.pop("shown", None)
            marks.pop("received", None)
        chain = [
            "visible",
            "shown",
            "received",
            *MARKS,
            "decision",
            "post",
            "down",
            "receipt",
        ]
        parts = {
            "body_upload": network.get("request_send_ms"),
            "ttfb": network.get("ttfb_ms"),
        }
        for a, b in [
            *itertools.pairwise(chain),
            ("request", "parsed"),
            ("decision", "validated"),
            ("validated", "down"),
            ("down", "board_down"),
            ("visible", "board_down"),
            ("upload_end", "first_token"),
        ]:
            value = None
            if a in marks and b in marks and shown <= marks[a] <= marks[b]:
                value = (marks[b] - marks[a]) * 1000
            parts[a + "_to_" + b] = value
        # Signed because the board callback can precede completion.
        parts["board_down_minus_receipt"] = (row["down"] - data["receipt"]) * 1000
        hit.update(seq=data.get("seq"), request_id=data.get("request_id"),
                   action_id=data["action_id"], segments_ms=parts)
        for name, value in parts.items():
            if value is not None:
                samples["hit_" + name].append(value)

    connection = {
        k: {
            "observed": sum(k in c for c in connections),
            "count": sum(c.get(k) == 1 for c in connections),
        }
        for k in FLAGS
    }
    for k in NETWORK[2:]:
        values = [c[k] for c in connections if k in c]
        connection[k] = {
            "n": len(values),
            "mean": statistics.mean(values) if values else None,
        }
    for name in COUNTERS:
        values = []
        for seq in scored:
            value = (
                groups["network"]
                .get(seq, {})
                .get(name, groups["decision"].get(seq, {}).get(name))
            )
            if value is not None and value >= 0:
                values.append(value)
        connection[name] = {
            "n": len(values),
            "mean": statistics.mean(values) if values else None,
            "total": sum(values) if values else None,
            "expected": len(scored),
            "missing": len(scored) - len(values),
            "coverage": len(values) / len(scored) if scored else None,
        }
    pairs = []
    for key in scored:
        row = {**groups["decision"].get(key, {}), **groups["network"].get(key, {})}
        h = row.get("prompt_cache_hit_tokens", -1)
        m = row.get("prompt_cache_miss_tokens", -1)
        if m < 0 and 0 <= h <= row.get("prompt_tokens", -1):
            m = row["prompt_tokens"] - h
        if min(h, m) >= 0:
            pairs.append((h, m))
    tokens = sum(h + m for h, m in pairs)
    for name in COUNTERS:
        if name.endswith("_tokens"):
            counter = connection[name]
            counter["per_success"] = (
                counter["total"] / score["hits"]
                if score["hits"] and scored and not counter["missing"] else None
            )
    for row in board:
        if row["kind"] == "down" and row["turn"] and row["correct"]:
            samples["l2_visible_to_down"].append((row["down"] - row["shown"]) * 1000)
    delivered = sorted(
        (row["down"], row["at"]) for row in groups["receipt"].values()
        if row.get("ok") and start <= row.get("down", -1) < end
    )
    for prev, current in itertools.pairwise(delivered):
        span("receipt", "next_down", {"receipt": prev[1], "next_down": current[0]})
        span("action", "next_action", {"action": prev[0], "next_action": current[0]})
    # Repeated requests on the identical observation and intent are a measurable
    # subset of repeated work. Missing provider usage must stay unknown.
    seen, repeated = set(), []
    for identity, row in sorted(starts.items(), key=lambda pair: pair[1]):
        if identity not in scored:
            continue
        req = groups["request_started"].get(identity, {})
        if "seq" not in req or "intent_version" not in req:
            continue
        observation = req["seq"], req["intent_version"]
        if observation in seen:
            repeated.append(groups["network"].get(identity, {}).get("reasoning_tokens"))
        seen.add(observation)
    window = [r for r in runtime if start <= r["at"] < end]
    persistent = {
        kind: sum(r["kind"] == kind for r in window)
        for kind in (*PERSISTENT_EVENTS, "observation_requested")
    }
    persistent.update(
        requests=len(scored),
        session_requests=len(starts),
        linked_slq_l1=recurring_slq_evidence(runtime),
        request_timeline=request_timeline(runtime),
        session_registrations=sum(r["kind"] == "semantic_registered" for r in runtime),
        session_snapshots=sum(r["kind"] == "observation_requested" for r in runtime),
        local_posts=len(timings),
        local_receipts=sum(t["ok"] is not None for t in timings),
        local_ok=sum(t["ok"] is True for t in timings),
        # Exact post replays collapse in groups. Explicit duplicate flags
        # are producer observations and may describe other event types.
        deduplicated_posts=sum(r["kind"] == "post" and r.get("local") is True
                               for r in window) - len(timings),
        duplicate_events=sum(r.get("duplicate") is True for r in window),
        per_action=timings,
    )
    return dict(
        score,
        persistent=persistent,
        repeated_demand_requests=repeated_demand_requests(
            groups["request_started"][key] for key in starts if key in scored
        ),
        repeated_frame_requests=len(repeated) if seen else None,
        repeated_frame_reasoning_tokens=sum(repeated) if seen and None not in repeated else None,
        hits_per_second=score["hits"] / 60,
        l1_ok=len(posts) - missing - failed,
        l3_observed=len(observed),
        concurrency=concurrency_evidence(runtime),
        parsed_action_pairs=parsed_pairs,
        posts_before_parsed=early_posts,
        downs_before_parsed=early_downs,
        posted_actions=len(posts),
        orphan_receipts=sum(
            start <= r["at"] < end and k not in groups["post"]
            for k, r in groups["receipt"].items()
        ),
        validated_without_post=sum(
            start <= r["at"] < end and k not in groups["post"]
            for k, r in groups["validated"].items()
        ),
        posts_without_decision=sum(k[0] not in groups["decision"] for k in posts),
        missing_down=sum(
            groups["receipt"][k]["ok"] and "down" not in groups["receipt"][k]
            for k in posts & groups["receipt"].keys()
        ),
        l2_hits=score["hits"],
        l2_matched=sum(h["segments_ms"] is not None for h in hits),
        missing_usage=connection["total_tokens"]["missing"],
        cache_pairs=len(pairs),
        cache_hit_rate=sum(h for h, _ in pairs) / tokens if tokens else None,
        scheduled_requests=len(scheduled),
        superseded=len(superseded),
        unique_requests=len(requests),
        unique_starts=len(starts),
        cancelled=len(cancelled),
        stale=len(stale),
        stale_reject_rate=len(stale.intersection(requests)) / len(requests)
        if requests
        else None,
        scored_requests=len(scored),
        connection=connection,
        per_hit=hits,
        frames_during_decision=concurrent(decisions),
        frames_during_pending_receipt=concurrent(pending),
        receipt_dispatch_overlap=overlap,
        receipt_dispatch_pairs=eligible,
        missing_receipts=missing,
        failed_receipts=failed,
        segments_ms={
            k: {
                "n": len(v),
                "mean": statistics.mean(v),
                "median": statistics.median(v),
                **{f"p{p}": sorted(v)[math.ceil(p * len(v) / 100) - 1] for p in (90, 95, 99)},
            }
            for k, v in samples.items()
        },
    )


def task_reader():
    """Darwin PROC_PIDTASKINFO only. No command line or environment access."""
    if sys.platform != "darwin":
        return None
    try:
        scale = (ctypes.c_uint32 * 2)()
        if ctypes.CDLL(None).mach_timebase_info(scale) or not all(scale):
            return None
        info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    except (OSError, AttributeError):
        return None
    info.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    # proc_taskinfo starts with virtual size, RSS, total user/system Mach ticks.
    buf = (ctypes.c_uint64 * 12)()

    def read(pid):
        size = ctypes.sizeof(buf)
        if info(pid, 4, 0, buf, size) == size:
            return (buf[2] + buf[3]) * scale[0] // scale[1], buf[1]
        return None

    return read


async def observe(proc, samples):
    read = task_reader()
    if read is None:
        return
    while proc.returncode is None:
        value = read(proc.pid)
        if value is not None:
            samples.append((time.monotonic(), *value))
        await asyncio.sleep(0.25)


def process_metrics(samples, deadline):
    # CACurrentMediaTime and Darwin monotonic both use mach_absolute_time.
    rows = [r for r in samples if deadline - 60 <= r[0] <= deadline]
    seconds = cpu = None
    if len(rows) >= 2:
        seconds = rows[-1][0] - rows[0][0]
        delta = rows[-1][1] - rows[0][1]
        if seconds > 0 and delta >= 0:
            cpu = delta / 1e9 / seconds * 100  # one fully occupied core = 100%
    return {
        "samples": len(rows),
        "observed_seconds": seconds,
        "cpu_percent": cpu,
        "peak_rss_bytes": max((r[2] for r in rows), default=None),
    }


class RoundFailure(Exception):
    """Only fixed diagnostic labels, never child output."""


def early_stop(board, runtime):
    stops = [r for r in runtime if r["kind"] == "stopped"]
    if any(r["reason"] == "takeover" for r in stops):
        raise RoundFailure("takeover")
    start = next((r.get("shown") for r in board
                  if r["kind"] == "visible" and r["turn"] == 1), None)
    if len(stops) == 1 and start is not None:
        stop = stops[0]
        # A rejected post can race the timer. Let the board report its own
        # final count, retaining the runtime failure separately below.
        if stop["reason"] in {"deadline", "post_failed"} and stop["at"] >= start + 60:
            return stop
        if (stop["reason"] in {"feedback_unknown", "model_failed", "invalid_stream", "provider_failed", "transport_failed", "done"}
                and start <= stop["at"] < start + 60):
            return stop
    return None
