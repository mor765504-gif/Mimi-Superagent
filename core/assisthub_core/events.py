"""Timed commitments, legacy confirmed blocks and day planning runs.

Commands run inside Core's single writer (Store.command) and return receipts.

  record_event   a real commitment (class, meeting). FIXED is never moved by the planner.
  confirm_event  the user accepts a proposed work block; confirmed blocks are never moved.
  cancel_event   drop a commitment or a block.
  plan_schedule  replace distant planned dates; keep today/tomorrow locked.
  move_day_plan  explicitly move a task's pieces between dates.

Past unfinished dates are kept for the user to move. Future planner work blocks
are removed on the first day-level planning run; confirmed blocks remain intact.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from . import scheduling, day_plans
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


def _open_tasks_for_planning(conn, now):
    rows = conn.execute(
        "SELECT task_id, title, due_at, due_kind, kind, estimate_minutes, earliest_start FROM tasks "
        "WHERE status = 'open' AND (snoozed_until IS NULL OR snoozed_until <= ?)",
        (_utc(now),)).fetchall()
    keys = ("task_id", "title", "due_at", "due_kind", "kind", "estimate_minutes", "earliest_start")
    return [dict(zip(keys, r)) for r in rows]


def _commitments(conn):
    rows = conn.execute(
        "SELECT title,starts_at,ends_at,kind,source FROM events "
        "WHERE status='confirmed' AND kind IN ('FIXED','SEMI_FIXED')").fetchall()
    return [dict(zip(('title','starts_at','ends_at','kind','source'), r)) for r in rows]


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
    if not day_plans.available(conn):
        raise TaskInputError("day_plans migration is required before planning")
    policy = dict(scheduling.DEFAULT_POLICY, **(args.get("policy") or {}))
    horizon_days = int(args.get("horizon_days") or policy["horizon_days"])
    today = now.astimezone(LOCAL_TZ).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    stamp = _utc(now)
    commitments = _commitments(conn)
    latest = conn.execute('SELECT policy_json FROM plan_runs ORDER BY started_at DESC,rowid DESC LIMIT 1').fetchone()
    previous = json.loads(latest[0]) if latest else {}
    # Only newly recorded/changed commitments may disturb a user's locked dates.
    # Keep capacity metadata in the existing run ledger, not a second state table.
    windows = sorted({(c['starts_at'], c['ends_at'], c['kind'],
                       c['source'] == 'timetable' or c['title'].endswith(('Tutorial','Lecture')))
                      for c in commitments})
    previous_windows = {tuple(w) for w in previous.get('commitment_windows', [])}
    # Local dates touched by a newly recorded/changed commitment. Only those days
    # may have their locked plans re-planned.
    new_days = set()
    for start, end, _, _ in set(windows) - previous_windows:
        first = datetime.fromisoformat(start.replace('Z', '+00:00')).astimezone(LOCAL_TZ).date()
        last = datetime.fromisoformat(end.replace('Z', '+00:00')).astimezone(LOCAL_TZ).date()
        while first <= last:
            new_days.add(first.isoformat())
            first += timedelta(days=1)

    # A previously distant plan becomes stable when it enters today/tomorrow.
    conn.execute("UPDATE day_plans SET status='locked',updated_at=? "
                 "WHERE status='planned' AND plan_date BETWEEN ? AND ?",
                 (stamp, today.isoformat(), tomorrow))
    locked = conn.execute("SELECT plan_date,SUM(minutes) FROM day_plans WHERE status='locked' "
                          "AND plan_date>=? GROUP BY plan_date", (today.isoformat(),)).fetchall()
    # Today's capacity counts only the time still ahead; other days count whole.
    capacities = {day: scheduling.day_capacity(datetime.fromisoformat(day).date(), commitments, policy,
                                               now if day == today.isoformat() else None)
                  for day, _ in locked}
    changed_locked_days = sorted(day for day, minutes in locked
                                 if day in new_days and minutes - capacities[day] > 30)
    for day in changed_locked_days:
        conn.execute("DELETE FROM day_plans WHERE plan_date=? AND status IN ('planned','locked')", (day,))
    superseded_plans = conn.execute("DELETE FROM day_plans WHERE status='planned' AND plan_date>?",
                                   (tomorrow,)).rowcount

    # All retained rows consume task effort, including unfinished history and done
    # pieces. Past unfinished work is offered for manual moving, never duplicated.
    booked = _already_booked(conn, now)
    used = {}
    for task_id, day, minutes, status in conn.execute(
            "SELECT task_id,plan_date,minutes,status FROM day_plans WHERE status!='moved'"):
        booked[task_id] = booked.get(task_id, 0) + minutes
        if day >= today.isoformat() and status in ('planned', 'locked', 'done'):
            used[day] = used.get(day, 0) + minutes
    tasks = []
    for task in _open_tasks_for_planning(conn, now):
        estimate = task['estimate_minutes']
        remaining = (estimate if estimate is not None else policy['default_estimate_minutes']) - booked.get(task['task_id'], 0)
        if remaining > 0:
            tasks.append(dict(task, remaining_minutes=remaining, estimate_assumed=estimate is None))
    result = scheduling.plan(now, tasks, commitments, policy, horizon_days, used_per_day=used)

    plan_run_id = uuid.uuid4().hex
    superseded = conn.execute(
        "DELETE FROM events WHERE kind='WORK_BLOCK' AND source='planner' "
        "AND status='planned' AND ends_at>?", (stamp,)).rowcount
    for entry in result['day_plans']:
        day_plans.insert(conn, entry['task_id'], entry['plan_date'], entry['minutes'],
                         'locked' if entry['plan_date'] <= tomorrow else 'planned', plan_run_id, now)
    # Keep the existing run ledger: blocks_made is zero; no schema version is taken.
    for offset in range(horizon_days):
        day = today + timedelta(days=offset)
        capacities[day.isoformat()] = scheduling.day_capacity(day, commitments, policy)
    notices = sorted({d for d in previous.get('locked_day_notices', []) + changed_locked_days
                      if d >= today.isoformat()})
    run_policy = dict(result['policy'], changed_locked_days=changed_locked_days, locked_day_notices=notices,
                      commitment_windows=windows, day_capacities=capacities)
    conn.execute(
        "INSERT INTO plan_runs (plan_run_id,started_at,horizon_start,horizon_end,blocks_made,unplaced_json,policy_json) "
        "VALUES (?,?,?,?,?,?,?)", (plan_run_id, stamp, stamp, result['horizon_end'], 0,
                                  json.dumps(result['unplaced'], ensure_ascii=False),
                                  json.dumps(run_policy, ensure_ascii=False)))
    return {'applied': True, 'reason': None, 'plan_run_id': plan_run_id, 'blocks_made': 0,
            'day_plans_made': len(result['day_plans']), 'superseded_blocks': superseded,
            'superseded_day_plans': superseded_plans, 'changed_locked_days': changed_locked_days,
            'unplaced': result['unplaced'], 'deferred': result['deferred'], 'horizon_end': result['horizon_end']}


COMMANDS = {"record_event": record_event, "confirm_event": confirm_event, "cancel_event": cancel_event,
            "plan_schedule": plan_schedule, "move_day_plan": day_plans.move_day_plan}


def get_schedule(conn, now, days=2):
    """Commitments and day plans from now to the end of the day ``days-1`` days ahead,
    plus what the latest planning run could not fit."""
    end = datetime.combine((now.astimezone(LOCAL_TZ) + timedelta(days=days - 1)).date(),
                           datetime.max.time(), LOCAL_TZ)
    rows = conn.execute(
        "SELECT %s FROM events WHERE status != 'cancelled' AND ends_at > ? AND starts_at <= ? "
        "ORDER BY starts_at" % ", ".join(EVENT_FIELDS), (_utc(now), _utc(end))).fetchall()
    items = [dict(zip(EVENT_FIELDS, r)) for r in rows]
    latest = conn.execute(
        "SELECT plan_run_id, started_at, unplaced_json, policy_json FROM plan_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    unplaced = json.loads(latest[2]) if latest else []
    latest_policy = json.loads(latest[3]) if latest else {}
    notices = [d for d in latest_policy.get('locked_day_notices', latest_policy.get('changed_locked_days', []))
               if d >= now.astimezone(LOCAL_TZ).date().isoformat()]
    return {"from": _utc(now), "to": _utc(end),
            "commitments": [i for i in items if i["kind"] in COMMITMENT_KINDS],
            "day_plans": day_plans.grouped(conn, now.astimezone(LOCAL_TZ).date().isoformat(),
                                            end.astimezone(LOCAL_TZ).date().isoformat()),
            "unfinished_yesterday": day_plans.unfinished(conn, now.astimezone(LOCAL_TZ).date().isoformat()),
            "changed_locked_days": notices,
            "unplaced": unplaced,
            "last_plan_run": {"plan_run_id": latest[0], "started_at": latest[1]} if latest else None}
