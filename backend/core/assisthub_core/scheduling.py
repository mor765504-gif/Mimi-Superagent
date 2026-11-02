"""Pure day-level planner. Windows define working time, never task clock times.

Capacity is the working-window time left after FIXED/SEMI_FIXED commitments, capped
by the day's cap (class day 4 h, other weekday 6 h, weekend 4 h). For today, windows
start at `now`. Work uses 30-minute units; earlier dates fill first.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from .tasks import LOCAL_TZ, due_instant

WEEKDAY_WINDOWS = [('09:00', '12:30'), ('14:00', '18:00'), ('19:30', '22:00')]
WEEKEND_WINDOWS = [('10:00', '12:30'), ('14:00', '18:00')]
DEFAULT_POLICY = {
    'windows': {str(d): WEEKDAY_WINDOWS if d < 5 else WEEKEND_WINDOWS for d in range(7)},
    'class_day_cap_minutes': 240,
    'weekday_cap_minutes': 360,
    'weekend_cap_minutes': 240,
    'default_estimate_minutes': 60,
    'horizon_days': 7,
    'lead_time_days': 10,
}


def _at(day, hhmm):
    hour, minute = (int(x) for x in hhmm.split(':'))
    return datetime.combine(day, time(hour, minute), LOCAL_TZ)


def _union_minutes(intervals):
    """Count occupied time once even when two commitments overlap."""
    merged = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return sum((end-start).total_seconds()/60 for start, end in merged)


def _commitments(busy):
    for item in busy:
        if isinstance(item, dict):
            if item.get('kind') not in ('FIXED', 'SEMI_FIXED') or item.get('status', 'confirmed') != 'confirmed':
                continue
            start = datetime.fromisoformat(item['starts_at'].replace('Z', '+00:00'))
            end = datetime.fromisoformat(item['ends_at'].replace('Z', '+00:00'))
            is_class = item.get('source') == 'timetable' or item.get('title', '').endswith(('Tutorial', 'Lecture'))
        else:  # compatibility for pure callers with anonymous busy intervals
            start, end = item
            is_class = False
        yield start.astimezone(LOCAL_TZ), end.astimezone(LOCAL_TZ), is_class


def day_capacity(day, busy, policy=None, now=None, deadline=None):
    policy = dict(DEFAULT_POLICY, **(policy or {}))
    windows = [(_at(day, start), _at(day, end)) for start, end in policy['windows'].get(str(day.weekday()), [])]
    if now is not None:
        # time already gone today is not capacity
        local_now = now.astimezone(LOCAL_TZ)
        windows = [(max(start, local_now), end) for start, end in windows if end > local_now]
    if deadline is not None:
        local_deadline = deadline.astimezone(LOCAL_TZ)
        windows = [(start, min(end, local_deadline)) for start, end in windows if start < local_deadline]
    commitments = list(_commitments(busy))
    midnight, next_midnight = _at(day, '00:00'), _at(day + timedelta(days=1), '00:00')
    has_class = any(is_class and start < next_midnight and end > midnight for start, end, is_class in commitments)
    cap = (policy['weekend_cap_minutes'] if day.weekday() >= 5 else
           policy['class_day_cap_minutes'] if has_class else policy['weekday_cap_minutes'])
    occupied = [(max(start, win_start), min(end, win_end)) for start, end, _ in commitments
                for win_start, win_end in windows if start < win_end and end > win_start]
    # The cap limits planned work; commitments only consume window time. Never
    # invent work outside the declared working part of a day.
    available = min(cap, _union_minutes(windows) - _union_minutes(occupied))
    return max(0, int(available // 30) * 30)


def _plan(now, tasks, busy, policy=None, horizon_days=None, used_per_day=None, existing_plans=()):
    """Return day_plans, unplaced/deferred minutes and the policy, without writes.

    Lead time and explicit earliest_start are respected in pass one. Tasks due
    inside the horizon may pull forward in pass two, retaining earliest_start.
    No split is below 30 minutes; a non-divisible estimate is rounded up once.
    """
    policy = dict(DEFAULT_POLICY, **(policy or {}))
    horizon_days = horizon_days or policy['horizon_days']
    start_day = now.astimezone(LOCAL_TZ).date()
    horizon_end = _at(start_day + timedelta(days=horizon_days), '00:00')
    days = [start_day + timedelta(days=i) for i in range(horizon_days)]
    commitments = list(busy)
    used = dict(used_per_day or {})
    remaining_capacity = {d.isoformat(): max(0, day_capacity(d, commitments, policy, now) -
                                             used.get(d.isoformat(), 0)) for d in days}
    candidates = [t for t in tasks if t.get('kind', 'MOVABLE') in ('MOVABLE', 'SEMI_FIXED')]
    candidates.sort(key=lambda t: (due_instant(t.get('due_at'), t.get('due_kind')) or horizon_end,
                                   -(t.get('estimate_minutes') or policy['default_estimate_minutes']), t['task_id']))
    plans, left = [], {}
    for task in candidates:
        estimate = task.get('estimate_minutes') or policy['default_estimate_minutes']
        # Retained pieces have already consumed multiples of 30. Round the total
        # estimate, then subtract booked effort, preserving totals across runs.
        remainder = task.get('remaining_minutes', estimate)
        remainder += (-estimate) % 30
        left[task['task_id']] = _place_stable(task, remainder, days, remaining_capacity, policy, plans, now, True,
                                      commitments, used, existing_plans)
    for task in candidates:
        remaining, placed = left[task['task_id']]
        due = due_instant(task.get('due_at'), task.get('due_kind'))
        if remaining > 0 and due is not None and due <= horizon_end:
            more, extra = _place_stable(task, remaining, days, remaining_capacity, policy, plans, now, False,
                                 commitments, used, existing_plans)
            left[task['task_id']] = more, placed + extra
    unplaced, deferred = [], []
    for task in candidates:
        remaining, placed = left[task['task_id']]
        if remaining <= 0:
            continue
        due = due_instant(task.get('due_at'), task.get('due_kind'))
        entry = {'task_id': task['task_id'], 'title': task['title'], 'missing_minutes': remaining,
                 'placed_minutes': placed, 'due_at': task.get('due_at'),
                 'estimate_assumed': task.get('estimate_assumed', task.get('estimate_minutes') is None)}
        if due is not None and due <= horizon_end:
            unplaced.append(dict(entry, reason='no_capacity_before_due'))
        elif due is not None:
            deferred.append(dict(entry, reason='before_lead_time'))
        else:
            unplaced.append(dict(entry, reason='no_capacity_in_horizon'))
    # Both passes may place the same task on one day; present one piece per day.
    grouped = {}
    for entry in plans:
        key = entry['plan_date'], entry['task_id']
        if key in grouped:
            grouped[key]['minutes'] += entry['minutes']
            grouped[key]['pulled_forward'] |= entry['pulled_forward']
        else:
            grouped[key] = entry
    return {'day_plans': sorted(grouped.values(), key=lambda p: (p['plan_date'], p['task_id'])),
            'unplaced': unplaced, 'deferred': deferred, 'policy': policy,
            'horizon_end': horizon_end.astimezone(timezone.utc).isoformat()}


def _place(task, remaining, days, capacity, policy, plans, now, lead_time, busy, used, limits=None):
    due = due_instant(task.get('due_at'), task.get('due_kind'))
    earliest = datetime.fromisoformat(task['earliest_start']) if task.get('earliest_start') else None
    if lead_time and due is not None:
        window_open = due - timedelta(days=policy['lead_time_days'])
        earliest = max(earliest, window_open) if earliest else window_open
    placed = 0
    for day in days:
        end = _at(day + timedelta(days=1), '00:00')
        # A day assignment is eligible if the user still has working time after
        # now/earliest and before due; it never specifies a task's clock times.
        begin = max(now, earliest) if earliest else now
        deadline = min(end, due) if due is not None else end
        eligible = any(max(_at(day, a), begin) < min(_at(day, b), deadline)
                       for a, b in policy['windows'].get(str(day.weekday()), []))
        if not eligible:
            continue
        day_key = day.isoformat()
        available = capacity[day_key]
        if due is not None or earliest is not None:
            # Day plans have no clock times. Charge retained work and both
            # placement passes against the same deadline-bounded capacity.
            hard_begin = max(now, datetime.fromisoformat(task['earliest_start'])) if task.get('earliest_start') else now
            before_due = day_capacity(day, busy, policy, hard_begin, deadline=due)
            available = min(available, max(0, before_due - used.get(day_key, 0)))
        if limits is not None:
            available = min(available, limits.get(day_key, 0))
        minutes = min(remaining, available) // 30 * 30
        if minutes < 30:
            continue
        plans.append({'task_id': task['task_id'], 'title': task['title'], 'plan_date': day_key,
                      'minutes': minutes, 'estimate_assumed': task.get('estimate_assumed', task.get('estimate_minutes') is None),
                      'pulled_forward': not lead_time})
        remaining -= minutes
        placed += minutes
        capacity[day_key] -= minutes
        used[day_key] = used.get(day_key, 0) + minutes
        if remaining <= 0:
            break
    return remaining, placed


def _place_stable(task, remaining, days, capacity, policy, plans, now, lead_time, busy, used, existing):
    limits={}
    for p in existing:
        if p['task_id']==task['task_id']:
            limits[p['plan_date']]=limits.get(p['plan_date'],0)+p['minutes']
    retained=0
    if limits and lead_time:
        # Preserve old pieces before placing newly needed effort. Lead time is a
        # soft preference; explicit earliest/due/capacity remain hard bounds.
        remaining,retained=_place(task,remaining,days,capacity,policy,plans,now,False,busy,used,limits)
        for p in plans:
            if p['task_id']==task['task_id']:
                p['pulled_forward']=False
    remaining,extra=_place(task,remaining,days,capacity,policy,plans,now,lead_time,busy,used)
    return remaining,retained+extra


def plan(now, tasks, busy, policy=None, horizon_days=None, used_per_day=None, existing_plans=()):
    """Hard feasibility, then due shortfall, then changed tasks and cross-day effort.

    Compare the deadline-first allocation with a prior-date-first allocation. The
    prior allocation wins only when it does not worsen deadline or total coverage.
    This is a deterministic bounded heuristic, not a global optimizer.
    """
    tasks, busy, existing = list(tasks), list(busy), list(existing_plans)
    baseline = _plan(now,tasks,busy,policy,horizon_days,used_per_day)
    if not existing:
        return baseline
    stable = _plan(now,tasks,busy,policy,horizon_days,used_per_day,existing)
    old = {}
    for p in existing:
        key=p['task_id'],p['plan_date']
        old[key]=old.get(key,0)+p['minutes']

    def score(result):
        # Compare by task identity, so moving a deficit between tasks cannot be
        # hidden by different-length lists of only missing tasks.
        missing={e['task_id']:e['missing_minutes'] for e in result['unplaced']}
        due_order=sorted(tasks,key=lambda t:(due_instant(t.get('due_at'),t.get('due_kind')) or
                         datetime.max.replace(tzinfo=timezone.utc),t['task_id']))
        risk=tuple(missing.get(t['task_id'],0) for t in due_order)
        new={(p['task_id'],p['plan_date']):p['minutes'] for p in result['day_plans']}
        keys=old.keys()|new.keys()
        changed={k[0] for k in keys if old.get(k,0)!=new.get(k,0)}
        movement=sum(abs(old.get(k,0)-new.get(k,0)) for k in keys)
        return risk, len(changed), movement
    return min((stable,baseline),key=score)
