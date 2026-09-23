"""Events, work blocks and planning runs.

Commands run inside Core's single writer (Store.command) and return receipts.

  record_event   a real commitment (class, meeting). FIXED is never moved by the planner.
  confirm_event  the user accepts a proposed work block; confirmed blocks are never moved.
  cancel_event   drop a commitment or a block.
  plan_schedule  re-plan: replace this run's unconfirmed future work blocks with a fresh
                 placement, and record what did not fit.

Replanning is a replacement, not an append: every later run supersedes the previous run's
unconfirmed future blocks, so a stale run can never leave ghost blocks behind.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from . import scheduling
from .tasks import LOCAL_TZ, TaskInputError

EVENT_FIELDS = ("event_id", "title", "starts_at", "ends_at", "kind", "status", "task_id", "plan_run_id",
                "source", "notes", "version", "created_at", "updated_at")
COMMITMENT_KINDS = ("FIXED", "SEMI_FIXED")


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _parse_instant(value, field):
    if not value:
        raise TaskInputError("%s is required" % field)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise TaskInputError("%s must be an ISO-8601 datetime with offset" % field) from None
    if dt.tzinfo is None:
        raise TaskInputError("%s needs a UTC offset (e.g. +08:00)" % field)
    return dt


def _row(conn, event_id):
    row = conn.execute("SELECT %s FROM events WHERE event_id = ?" % ", ".join(EVENT_FIELDS), (event_id,)).fetchone()
    return dict(zip(EVENT_FIELDS, row)) if row else None


def record_event(conn, args, now):
    title = str(args.get("title") or "").strip()
    if not title:
        raise TaskInputError("title is required")
    kind = args.get("kind") or "FIXED"
    if kind not in COMMITMENT_KINDS:
        raise TaskInputError("kind must be FIXED or SEMI_FIXED")
    starts_at = _parse_instant(args.get("starts_at"), "starts_at")
    ends_at = _parse_instant(args.get("ends_at"), "ends_at")
    if ends_at <= starts_at:
        raise TaskInputError("ends_at must be after starts_at")
    request_key = args.get("request_key") or None
    if request_key:
        row = conn.execute("SELECT event_id FROM events WHERE request_key = ?", (request_key,)).fetchone()
        if row:
            return {"applied": False, "reason": "already_recorded", "event": _row(conn, row[0])}
    clash = conn.execute(
        "SELECT event_id, title FROM events WHERE status = 'confirmed' AND kind IN ('FIXED','SEMI_FIXED') "
        "AND starts_at < ? AND ends_at > ?", (_utc(ends_at), _utc(starts_at))).fetchall()
    event_id = uuid.uuid4().hex
    stamp = _utc(now)
    conn.execute(
        "INSERT INTO events (event_id, title, starts_at, ends_at, kind, status, task_id, plan_run_id, source, "
        "notes, request_key, version, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 'confirmed', NULL, NULL, ?, ?, ?, 1, ?, ?)",
        (event_id, title, _utc(starts_at), _utc(ends_at), kind, args.get("source") or "hermes",
         args.get("notes") or None, request_key, stamp, stamp))
    receipt = {"applied": True, "reason": None, "event": _row(conn, event_id)}
    if clash:
        # recorded anyway: the commitment is a fact. The overlap is reported, not resolved.
        receipt["conflicts"] = [{"event_id": c[0], "title": c[1]} for c in clash]
    return receipt


def confirm_event(conn, args, now):
    event = _row(conn, str(args.get("event_id") or ""))
    if event is None:
        return {"applied": False, "reason": "not_found", "event": None}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != event["version"]:
        return {"applied": False, "reason": "version_conflict", "event": event}
    if event["status"] == "confirmed":
        return {"applied": False, "reason": "already_confirmed", "event": event}
    if event["status"] == "cancelled":
        return {"applied": False, "reason": "cancelled", "event": event}
    conn.execute("UPDATE events SET status = 'confirmed', version = ?, updated_at = ? WHERE event_id = ?",
                 (event["version"] + 1, _utc(now), event["event_id"]))
    return {"applied": True, "reason": None, "event": _row(conn, event["event_id"])}


def cancel_event(conn, args, now):
    event = _row(conn, str(args.get("event_id") or ""))
    if event is None:
        return {"applied": False, "reason": "not_found", "event": None}
    if event["status"] == "cancelled":
        return {"applied": False, "reason": "already_cancelled", "event": event}
    conn.execute("UPDATE events SET status = 'cancelled', version = ?, updated_at = ? WHERE event_id = ?",
                 (event["version"] + 1, _utc(now), event["event_id"]))
    return {"applied": True, "reason": None, "event": _row(conn, event["event_id"])}


def _open_tasks_for_planning(conn):
    rows = conn.execute(
        "SELECT task_id, title, due_at, due_kind, kind, estimate_minutes, earliest_start FROM tasks "
        "WHERE status = 'open' AND (snoozed_until IS NULL OR snoozed_until <= ?)",
        (_utc(datetime.now(timezone.utc)),)).fetchall()
    keys = ("task_id", "title", "due_at", "due_kind", "kind", "estimate_minutes", "earliest_start")
    return [dict(zip(keys, r)) for r in rows]


def _busy(conn, now):
    """Times already committed: confirmed commitments and confirmed work blocks."""
    rows = conn.execute(
        "SELECT starts_at, ends_at FROM events WHERE status = 'confirmed' AND ends_at > ?", (_utc(now),)).fetchall()
    return [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in rows]


def _already_booked(conn, now):
    """Minutes of future confirmed work blocks per task: already arranged, so a re-plan
    must not book that time a second time."""
    rows = conn.execute(
        "SELECT task_id, starts_at, ends_at FROM events "
        "WHERE kind = 'WORK_BLOCK' AND status = 'confirmed' AND ends_at > ?", (_utc(now),)).fetchall()
    booked = {}
    for task_id, starts_at, ends_at in rows:
        minutes = (datetime.fromisoformat(ends_at) - datetime.fromisoformat(starts_at)).total_seconds() / 60
        booked[task_id] = booked.get(task_id, 0) + int(minutes)
    return booked


def plan_schedule(conn, args, now):
    policy = args.get("policy") or {}
    horizon_days = int(args.get("horizon_days") or scheduling.DEFAULT_POLICY["horizon_days"])
    booked = _already_booked(conn, now)
    tasks = []
    for task in _open_tasks_for_planning(conn):
        done = booked.get(task["task_id"], 0)
        if done and task["estimate_minutes"] is not None:
            remaining = task["estimate_minutes"] - done
            if remaining < scheduling.DEFAULT_POLICY["min_block"]:
                continue  # already fully booked by confirmed blocks
            task = dict(task, estimate_minutes=remaining)
        elif done:
            continue  # no estimate but time is already booked: do not invent more
        tasks.append(task)
    result = scheduling.plan(now, tasks, _busy(conn, now), policy, horizon_days)

    plan_run_id = uuid.uuid4().hex
    stamp = _utc(now)
    # replacement, not append: this run owns the unconfirmed future blocks
    # an unconfirmed block that is already under way is not evidence of work done, so it
    # is replaced too; leaving it would get the same task planned a second time
    superseded = conn.execute(
        "DELETE FROM events WHERE kind = 'WORK_BLOCK' AND status = 'planned' AND ends_at > ?", (stamp,)).rowcount
    for block in result["blocks"]:
        conn.execute(
            "INSERT INTO events (event_id, title, starts_at, ends_at, kind, status, task_id, plan_run_id, source, "
            "notes, request_key, version, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'WORK_BLOCK', 'planned', ?, ?, 'planner', ?, NULL, 1, ?, ?)",
            (uuid.uuid4().hex, block["title"], block["starts_at"], block["ends_at"], block["task_id"],
             plan_run_id, "estimate assumed" if block["estimate_assumed"] else None, stamp, stamp))
    conn.execute(
        "INSERT INTO plan_runs (plan_run_id, started_at, horizon_start, horizon_end, blocks_made, unplaced_json, "
        "policy_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (plan_run_id, stamp, stamp, result["horizon_end"], len(result["blocks"]),
         json.dumps(result["unplaced"], ensure_ascii=False), json.dumps(result["policy"], ensure_ascii=False)))
    return {"applied": True, "reason": None, "plan_run_id": plan_run_id, "blocks_made": len(result["blocks"]),
            "superseded_blocks": superseded, "unplaced": result["unplaced"],
            "deferred": result.get("deferred", []), "horizon_end": result["horizon_end"]}


COMMANDS = {"record_event": record_event, "confirm_event": confirm_event, "cancel_event": cancel_event,
            "plan_schedule": plan_schedule}


def get_schedule(conn, now, days=2):
    """Commitments and work blocks from now to the end of the day ``days-1`` days ahead,
    plus what the latest planning run could not fit."""
    end = datetime.combine((now.astimezone(LOCAL_TZ) + timedelta(days=days - 1)).date(),
                           datetime.max.time(), LOCAL_TZ)
    rows = conn.execute(
        "SELECT %s FROM events WHERE status != 'cancelled' AND ends_at > ? AND starts_at <= ? "
        "ORDER BY starts_at" % ", ".join(EVENT_FIELDS), (_utc(now), _utc(end))).fetchall()
    items = [dict(zip(EVENT_FIELDS, r)) for r in rows]
    latest = conn.execute(
        "SELECT plan_run_id, started_at, unplaced_json FROM plan_runs ORDER BY started_at DESC LIMIT 1").fetchone()
    unplaced = json.loads(latest[2]) if latest else []
    return {"from": _utc(now), "to": _utc(end),
            "commitments": [i for i in items if i["kind"] in COMMITMENT_KINDS],
            "work_blocks": [i for i in items if i["kind"] == "WORK_BLOCK"],
            "unplaced": unplaced,
            "last_plan_run": {"plan_run_id": latest[0], "started_at": latest[1]} if latest else None}
