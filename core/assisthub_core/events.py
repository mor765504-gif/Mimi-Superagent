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

from . import scheduling, day_plans, planner_state, plan_patch
from .tasks import LOCAL_TZ, TaskInputError, due_instant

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


def _expected_version(args):
    expected = args.get("expected_version")
    if expected is not None and (type(expected) is not int or expected < 1):
        raise TaskInputError("expected_version must be a positive integer")
    return expected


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
    expected = _expected_version(args)
    event = _row(conn, str(args.get("event_id") or ""))
    if event is None:
        return {"applied": False, "reason": "not_found", "event": None}
    if expected is not None and expected != event["version"]:
        return {"applied": False, "reason": "version_conflict", "event": event}
    if event["status"] == "confirmed":
        return {"applied": False, "reason": "already_confirmed", "event": event}
    if event["status"] == "cancelled":
        return {"applied": False, "reason": "cancelled", "event": event}
    conn.execute("UPDATE events SET status = 'confirmed', version = ?, updated_at = ? WHERE event_id = ?",
                 (event["version"] + 1, _utc(now), event["event_id"]))
    return {"applied": True, "reason": None, "event": _row(conn, event["event_id"])}


def cancel_event(conn, args, now):
    expected = _expected_version(args)
    event = _row(conn, str(args.get("event_id") or ""))
    if event is None:
        return {"applied": False, "reason": "not_found", "event": None}
    if expected is not None and expected != event["version"]:
        return {"applied": False, "reason": "version_conflict", "event": event}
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


def snapshot_plan_schedule(conn, args, now):
    """Capture under caller-owned consistent read transaction; never mutate."""
    if not day_plans.available(conn):
        raise TaskInputError("day_plans migration is required before planning")
    return planner_state.build_snapshot(conn,now,args.get('policy'),args.get('horizon_days'))


def prepare_plan_schedule(conn, args, now):
    """Convenience snapshot + compute, without acquiring a lock/transaction.

    I0's Store must instead capture snapshot_plan_schedule under a brief read
    transaction, then release transaction AND lock before compute_plan_schedule.
    The compatibility command still computes under Store's transaction; this API
    does not claim that the current dispatcher has been rewired.
    """
    return compute_plan_schedule(snapshot_plan_schedule(conn,args,now))


def compute_plan_schedule(snapshot):
    """Pure host-side planner; no connection, network, files or state mutation."""
    now=datetime.fromisoformat(snapshot['evaluated_at'])
    policy=snapshot['policy']
    horizon=snapshot['horizon_days']
    basis=planner_state.snapshot_fingerprint(snapshot)
    previous=snapshot['previous']
    previous_policy=previous['policy'] if previous else {}
    common={k:snapshot[k] for k in ('policy','horizon_days','evaluated_at','valid_until','next_time_trigger')}
    if (previous_policy.get('planner_basis_hash')==basis and
            previous_policy.get('valid_until') and now < datetime.fromisoformat(previous_policy['valid_until'])):
        return dict(common,basis_hash=basis,noop=True,inserts=[],updates=[],retirements=[],change_reasons=[],
                    legacy_retirements=[],changed_locked_days=[],unplaced=previous['unplaced'],
                    deferred=previous_policy.get('deferred',[]),horizon_end=previous['horizon_end'],
                    lock_conflicts=previous_policy.get('lock_conflicts',[]))
    today=now.astimezone(LOCAL_TZ).date()
    tomorrow=(today+timedelta(days=1)).isoformat()
    commitments=[e for e in snapshot['events'] if e['status']=='confirmed' and e['kind'] in COMMITMENT_KINDS]
    windows=sorted({(c['starts_at'],c['ends_at'],c['kind'],
                    c['source']=='timetable' or c['title'].endswith(('Tutorial','Lecture'))) for c in commitments})
    old_windows={tuple(w) for w in previous_policy.get('commitment_windows',[])}
    new_days=set()
    for start,end,_,_ in set(windows)-old_windows:
        day=datetime.fromisoformat(start).astimezone(LOCAL_TZ).date()
        last=datetime.fromisoformat(end).astimezone(LOCAL_TZ).date()
        while day<=last:
            new_days.add(day.isoformat())
            day+=timedelta(days=1)
    existing=[dict(p) for p in snapshot['day_plans']]
    locked_totals={}
    for p in existing:
        if p['status']=='planned' and p['plan_date']<=tomorrow:
            p['status']='locked'
        if p['status']=='locked' and p['plan_date']>=today.isoformat():
            locked_totals[p['plan_date']]=locked_totals.get(p['plan_date'],0)+p['minutes']
    # Preserve explicit manual moves even on impacted days. Report their excess
    # capacity rather than silently overwriting the user's choice.
    impacted_days={day for day,minutes in locked_totals.items() if day in new_days and minutes-
        scheduling.day_capacity(datetime.fromisoformat(day).date(),commitments,policy,
                                now if day==today.isoformat() else None)>30}
    changed_days=sorted({p['plan_date'] for p in existing if p['status']=='locked' and not p['manual']
                         and p['plan_date'] in impacted_days})
    retained=[]
    movable=[]
    for p in existing:
        unlock=(p['status']=='locked' and p['plan_date'] in changed_days and not p['manual'])
        if p['status']=='planned' or unlock:
            movable.append(dict(p,status='planned'))
        else:
            retained.append(p)
    booked,used={},{}
    for event in snapshot['events']:
        if event['kind']=='WORK_BLOCK' and event['status']=='confirmed' and datetime.fromisoformat(event['ends_at'])>now:
            minutes=int((datetime.fromisoformat(event['ends_at'])-datetime.fromisoformat(event['starts_at'])).total_seconds()/60)
            booked[event['task_id']]=booked.get(event['task_id'],0)+minutes
    for p in retained:
        booked[p['task_id']]=booked.get(p['task_id'],0)+p['minutes']
        if p['plan_date']>=today.isoformat():
            used[p['plan_date']]=used.get(p['plan_date'],0)+p['minutes']
    lock_conflicts=[]
    task_map={t['task_id']:t for t in snapshot['tasks']}
    for p in retained:
        if p['status']!='locked' or p['plan_date']<today.isoformat():
            continue
        t=task_map[p['task_id']]
        day=datetime.fromisoformat(p['plan_date']).date()
        earliest=datetime.fromisoformat(t['earliest_start']) if t['earliest_start'] else None
        bound=max(now,earliest) if earliest else now
        available=scheduling.day_capacity(day,commitments,policy,bound,
                                           deadline=due_instant(t['due_at'],t['due_kind']))
        if used.get(p['plan_date'],0)>available:
            lock_conflicts.append({'plan_id':p['plan_id'],'task_id':p['task_id'],
                'plan_date':p['plan_date'],'reason':'locked_assignment_infeasible'})
    tasks=[]
    for t in snapshot['tasks']:
        if t['status']!='open' or (t['snoozed_until'] and datetime.fromisoformat(t['snoozed_until'])>now):
            continue
        estimate=t['estimate_minutes']
        remaining=(estimate if estimate is not None else policy['default_estimate_minutes'])-booked.get(t['task_id'],0)
        if remaining>0:
            tasks.append(dict(t,remaining_minutes=remaining,estimate_assumed=estimate is None))
    result=scheduling.plan(now,tasks,commitments,policy,horizon,used_per_day=used,existing_plans=movable)
    candidate=retained+[dict(p,status='locked' if p['plan_date']<=tomorrow else 'planned') for p in result['day_plans']]
    patch=plan_patch.diff_plan(snapshot['day_plans'],candidate,basis)
    legacy=[e['event_id'] for e in snapshot['events'] if e['kind']=='WORK_BLOCK' and
            e['status']=='planned' and e['source']=='planner' and datetime.fromisoformat(e['ends_at'])>now]
    notices=sorted({d for d in previous_policy.get('locked_day_notices',[])+changed_days if d>=today.isoformat()})
    capacities={(today+timedelta(days=i)).isoformat():
                scheduling.day_capacity(today+timedelta(days=i),commitments,policy) for i in range(horizon)}
    run_policy=dict(policy,changed_locked_days=changed_days,locked_day_notices=notices,
                    commitment_windows=windows,day_capacities=capacities,lock_conflicts=lock_conflicts)
    noop=(previous is not None and not any(patch[k] for k in ('inserts','updates','retirements')) and not legacy and
          previous['unplaced']==result['unplaced'] and previous_policy.get('deferred',[])==result['deferred'] and
          previous_policy.get('locked_day_notices',[])==notices and
          previous_policy.get('lock_conflicts',[])==lock_conflicts)
    return dict(patch,**common,noop=noop,legacy_retirements=legacy,run_policy=run_policy,
                changed_locked_days=changed_days,unplaced=result['unplaced'],deferred=result['deferred'],
                horizon_end=result['horizon_end'],lock_conflicts=lock_conflicts)


def plan_schedule(conn, args, now):
    """Compatibility path: CAS applies in Store's transaction; I0 wiring pending."""
    return plan_patch.apply_plan_patch(conn,prepare_plan_schedule(conn,args,now),now)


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
            "lock_conflicts": latest_policy.get("lock_conflicts", []),
            "unplaced": unplaced,
            "last_plan_run": {"plan_run_id": latest[0], "started_at": latest[1]} if latest else None}
