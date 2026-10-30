"""Day plan persistence; mutations use Core's existing single-writer transaction.

The pending migration must be integrated before planning is enabled. Reads on an
older database remain usable while the coordinator assigns its schema version.
"""
import uuid
from datetime import date, timezone

from .tasks import TaskInputError


def available(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='day_plans'").fetchone() is not None


def finish_task(conn, task_id, now):
    if available(conn):
        conn.execute("UPDATE day_plans SET status='done', updated_at=? "
                     "WHERE task_id=? AND status IN ('planned','locked')",
                     (now.astimezone(timezone.utc).isoformat(), task_id))


def insert(conn, task_id, plan_date, minutes, status, plan_run_id, now):
    plan_id = uuid.uuid4().hex
    stamp = now.astimezone(timezone.utc).isoformat()
    conn.execute("INSERT INTO day_plans (plan_id,task_id,plan_date,minutes,status,plan_run_id,created_at,updated_at) "
                 "VALUES (?,?,?,?,?,?,?,?)", (plan_id, task_id, plan_date, minutes, status, plan_run_id, stamp, stamp))
    return plan_id


def _date(value, field):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        raise TaskInputError('%s must be YYYY-MM-DD' % field) from None
    return value


def move_day_plan(conn, args, now):
    task_id = str(args.get('task_id') or '')
    if not task_id:
        raise TaskInputError('task_id is required')
    source, target = (_date(args.get(k), k) for k in ('from_date', 'to_date'))
    if source == target:
        return {'applied': False, 'reason': 'same_date'}
    task = conn.execute('SELECT status FROM tasks WHERE task_id=?', (task_id,)).fetchone()
    if not task:
        return {'applied': False, 'reason': 'not_found'}
    if task[0] != 'open':
        return {'applied': False, 'reason': 'not_open'}
    rows = conn.execute("SELECT plan_id,minutes,plan_run_id,status,updated_at FROM day_plans "
                        "WHERE task_id=? AND plan_date=? AND status IN ('planned','locked')",
                        (task_id, source)).fetchall()
    basis = args.get('expected_plans')
    current = sorted([dict(plan_id=r[0], minutes=r[1], plan_run_id=r[2], status=r[3], updated_at=r[4])
                      for r in rows], key=lambda p: p['plan_id'])
    if basis is not None:
        fields = {'plan_id', 'minutes', 'plan_run_id', 'status', 'updated_at'}
        if not isinstance(basis, list) or any(
            not isinstance(p, dict) or set(p) != fields or type(p['minutes']) is not int
            or any(not isinstance(p[k], str) for k in ('plan_id', 'plan_run_id', 'status', 'updated_at'))
            or p['status'] not in ('planned', 'locked') for p in basis
        ):
            raise TaskInputError('expected_plans must be a list of plan snapshots')
        if sorted(basis, key=lambda p: p['plan_id']) != current:
            return {'applied': False, 'reason': 'version_conflict', 'current_plans': current}
    if not rows:
        return {'applied': False, 'reason': 'no_active_plans'}
    stamp = now.astimezone(timezone.utc).isoformat()
    conn.execute("UPDATE day_plans SET status='moved',updated_at=? "
                 "WHERE task_id=? AND plan_date=? AND status IN ('planned','locked')", (stamp, task_id, source))
    plan_ids = [insert(conn, task_id, target, r[1], 'locked', r[2], now) for r in rows]
    return {'applied': True, 'reason': None, 'task_id': task_id, 'from_date': source,
            'to_date': target, 'minutes': sum(r[1] for r in rows), 'plan_ids': plan_ids}


def grouped(conn, start, end):
    groups = {}
    if available(conn):
        for row in rows(conn, 'p.plan_date >= ? AND p.plan_date <= ?', (start, end)):
            groups.setdefault(row['plan_date'], []).append(row)
    return groups


def rows(conn, where, params):
    # where is supplied only by module callers, never by tool input.
    keys = ('plan_id', 'task_id', 'plan_date', 'title', 'minutes', 'due_at', 'status', 'estimate_assumed')
    result = conn.execute("SELECT p.plan_id,p.task_id,p.plan_date,t.title,p.minutes,t.due_at,p.status,"
                          "t.estimate_minutes IS NULL FROM day_plans p JOIN tasks t ON p.task_id=t.task_id "
                          "WHERE p.status IN ('planned','locked') AND " + where +
                          " ORDER BY p.plan_date,t.due_at,t.task_id,p.plan_id", params).fetchall()
    return [dict(zip(keys, r), estimate_assumed=bool(r[-1])) for r in result]


def unfinished(conn, today):
    # Include all unresolved past days, so an older missed item is not silently lost.
    return rows(conn, 'p.plan_date < ?', (today,)) if available(conn) else []
