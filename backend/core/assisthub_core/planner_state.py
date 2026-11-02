"""Read-only canonical planning snapshot; content identity and time validity differ."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from . import scheduling
from .tasks import LOCAL_TZ, due_instant, TaskInputError


def _rows(conn, sql, args=()):
    cursor = conn.execute(sql, args)
    keys = [column[0] for column in cursor.description]
    return [dict(zip(keys, row)) for row in cursor]


def _dt(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _utc(value):
    return value.astimezone(timezone.utc).isoformat()


def snapshot_fingerprint(snapshot):
    """D03: ignore clocks, row versions, ledger/usage and unrelated context."""
    semantic = {key: snapshot[key] for key in
                ('tasks', 'events', 'day_plans', 'policy', 'timezone', 'horizon_days')}
    return hashlib.sha256(json.dumps(semantic, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


def snapshot_valid(snapshot, now):
    return _dt(snapshot['evaluated_at']) <= now < _dt(snapshot['valid_until'])


def read_snapshot_basis(conn, policy, horizon_days):
    """Canonical rows only: short transaction/CAS read, without time computation."""
    tasks = _rows(conn, 'SELECT task_id,title,due_at,due_kind,status,kind,estimate_minutes,'
                  'earliest_start,snoozed_until FROM tasks WHERE status=\'open\' '
                  'OR task_id IN (SELECT task_id FROM day_plans WHERE status!=\'moved\') ORDER BY task_id')
    events = _rows(conn, "SELECT event_id,title,starts_at,ends_at,kind,status,task_id,source FROM events "
                   "WHERE status='confirmed' OR (kind='WORK_BLOCK' AND source='planner' AND status='planned') "
                   'ORDER BY event_id')
    plans = _rows(conn, "SELECT p.plan_id,p.task_id,p.plan_date,p.minutes,p.status,"
                  "EXISTS (SELECT 1 FROM day_plans m WHERE m.task_id=p.task_id AND m.status='moved' "
                  "AND m.updated_at=p.created_at AND m.plan_run_id IS p.plan_run_id) AS manual "
                  "FROM day_plans p WHERE p.status!='moved' ORDER BY p.plan_date,p.task_id,p.plan_id")
    latest = conn.execute('SELECT plan_run_id,policy_json,unplaced_json,horizon_end FROM plan_runs '
                          'ORDER BY started_at DESC,rowid DESC LIMIT 1').fetchone()
    previous = {'plan_run_id': latest[0], 'policy':json.loads(latest[1]),
                'unplaced':json.loads(latest[2]), 'horizon_end':latest[3]} if latest else None
    return {'tasks':tasks,'events':events,'day_plans':plans,'policy':policy,'timezone':'+08:00',
            'horizon_days':horizon_days,'previous':previous}


def build_snapshot(conn, now, policy=None, horizon_days=None):
    if now.tzinfo is None:
        raise TaskInputError('planning clock requires a UTC offset')
    policy = dict(scheduling.DEFAULT_POLICY, **(policy or {}))
    horizon_days = int(horizon_days or policy['horizon_days'])
    if horizon_days < 1 or horizon_days > 366:
        raise TaskInputError('horizon_days must be between 1 and 366')
    basis=read_snapshot_basis(conn,policy,horizon_days)
    tasks,events=basis['tasks'],basis['events']
    local = now.astimezone(LOCAL_TZ)
    midnight = local.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
    triggers = [midnight]
    for task in tasks:
        due = due_instant(task['due_at'],task['due_kind'])
        values = [due, due-timedelta(days=policy['lead_time_days']) if due else None]
        values += [_dt(task[k]) if task[k] else None for k in ('earliest_start','snoozed_until')]
        triggers += [v for v in values if v is not None and v > now]
    for event in events:
        triggers += [_dt(event[k]) for k in ('starts_at','ends_at') if _dt(event[k]) > now]
    # Today's rounded, capped capacity is monotone as now advances. Find the first
    # second at which any relevant bounded capacity drops; never reuse past it.
    busy = [e for e in events if e['kind'] in ('FIXED','SEMI_FIXED')]
    deadlines = {None} | {due_instant(t['due_at'],t['due_kind']) for t in tasks if t['status']=='open'}
    for deadline in deadlines:
        def capacity(at):
            return scheduling.day_capacity(local.date(), busy, policy, at, deadline=deadline)
        current = capacity(now)
        span = math.ceil((midnight-now).total_seconds())
        if current <= 0 or capacity(midnight) >= current:
            continue
        lo, hi = 0, span
        while hi-lo > 1:
            mid=(lo+hi)//2
            if capacity(now+timedelta(seconds=mid)) < current:
                hi=mid
            else:
                lo=mid
        # Round down to the known safe second. If capacity changes immediately,
        # one microsecond is the safe exclusive validity boundary.
        triggers.append(now+timedelta(seconds=lo) if lo else now+timedelta(microseconds=1))
    trigger = min(triggers)
    return dict(basis,evaluated_at=_utc(now),valid_until=_utc(trigger),next_time_trigger=_utc(trigger))
