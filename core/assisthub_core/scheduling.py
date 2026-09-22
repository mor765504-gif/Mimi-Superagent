"""The planner: turn open movable work into concrete work blocks, or report the gap.

Pure. It takes the current time, the open tasks, the times already committed, and a
policy, and returns blocks to create plus what did not fit and why. It never writes,
never moves a confirmed block, and never treats blank calendar space as available:
capacity comes only from the declared working windows and the daily cap.

Policy (all times local, minutes):
  windows            per-weekday list of (start "HH:MM", end "HH:MM"); 0 = Monday
  daily_cap_minutes  most planned work per local day
  min_block/max_block, buffer_minutes between blocks
  default_estimate_minutes  used when a task has no estimate, and flagged as assumed
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from .tasks import LOCAL_TZ, due_instant

WEEKDAY_WINDOWS = [("09:00", "12:30"), ("14:00", "18:00"), ("19:30", "22:00")]
WEEKEND_WINDOWS = [("10:00", "12:30"), ("14:00", "18:00")]
DEFAULT_POLICY = {
    "windows": {str(d): (WEEKDAY_WINDOWS if d < 5 else WEEKEND_WINDOWS) for d in range(7)},
    "daily_cap_minutes": 300,
    "min_block": 30,
    "max_block": 120,
    "buffer_minutes": 10,
    "default_estimate_minutes": 60,
    "horizon_days": 7,
}


def _local(dt):
    return dt.astimezone(LOCAL_TZ)


def _at(day, hhmm):
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime.combine(day, time(hour, minute), LOCAL_TZ)


def _overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and b_start < a_end


def free_slots(now, policy, busy, horizon_days):
    """Windows in the horizon that are not already committed, oldest first.
    ``busy`` is a list of (start, end) aware datetimes."""
    slots = []
    start_day = _local(now).date()
    for offset in range(horizon_days):
        day = start_day + timedelta(days=offset)
        for window_start, window_end in policy["windows"].get(str(day.weekday()), []):
            begin, end = _at(day, window_start), _at(day, window_end)
            begin = max(begin, _local(now))
            if end <= begin:
                continue
            pieces = [(begin, end)]
            for busy_start, busy_end in busy:
                next_pieces = []
                for piece_start, piece_end in pieces:
                    if not _overlaps(piece_start, piece_end, busy_start, busy_end):
                        next_pieces.append((piece_start, piece_end))
                        continue
                    if piece_start < busy_start:
                        next_pieces.append((piece_start, busy_start))
                    if busy_end < piece_end:
                        next_pieces.append((busy_end, piece_end))
                pieces = next_pieces
            slots.extend(pieces)
    slots.sort()
    return slots


def _minutes(start, end):
    return int((end - start).total_seconds() // 60)


def plan(now, tasks, busy, policy=None, horizon_days=None):
    """tasks: open task rows (task_id, title, due_at, due_kind, kind, estimate_minutes,
    earliest_start). busy: (start, end) pairs already committed, including confirmed
    work blocks. Returns {"blocks": [...], "unplaced": [...], "policy": policy}."""
    policy = dict(DEFAULT_POLICY, **(policy or {}))
    horizon_days = horizon_days or policy["horizon_days"]
    horizon_end = _at(_local(now).date() + timedelta(days=horizon_days), "00:00")
    slots = free_slots(now, policy, list(busy), horizon_days)
    used_per_day = {}

    candidates = [t for t in tasks if t.get("kind", "MOVABLE") in ("MOVABLE", "SEMI_FIXED")]
    candidates.sort(key=lambda t: (due_instant(t.get("due_at"), t.get("due_kind")) or horizon_end,
                                   -(t.get("estimate_minutes") or policy["default_estimate_minutes"])))

    blocks, unplaced = [], []
    for task in candidates:
        assumed = task.get("estimate_minutes") is None
        remaining = task.get("estimate_minutes") or policy["default_estimate_minutes"]
        due = due_instant(task.get("due_at"), task.get("due_kind"))
        earliest = datetime.fromisoformat(task["earliest_start"]) if task.get("earliest_start") else None
        placed = 0
        index = 0
        while index < len(slots) and remaining > 0:
            slot_start, slot_end = slots[index]
            start = max(slot_start, earliest) if earliest else slot_start
            end_limit = min(slot_end, due) if due is not None else slot_end
            available = _minutes(start, end_limit)
            day = _local(start).date().isoformat()
            day_left = policy["daily_cap_minutes"] - used_per_day.get(day, 0)
            if available < policy["min_block"] or day_left < policy["min_block"] \
                    or (due is not None and start >= due):
                index += 1
                continue
            length = min(remaining, policy["max_block"], available, day_left)
            block_end = start + timedelta(minutes=length)
            blocks.append({"task_id": task["task_id"], "title": task["title"],
                           "starts_at": start.astimezone(timezone.utc).isoformat(),
                           "ends_at": block_end.astimezone(timezone.utc).isoformat(),
                           "minutes": length, "estimate_assumed": assumed})
            used_per_day[day] = used_per_day.get(day, 0) + length
            remaining -= length
            placed += length
            # the rest of this slot stays available for the same task and later tasks
            rest_start = block_end + timedelta(minutes=policy["buffer_minutes"])
            if _minutes(rest_start, slot_end) >= policy["min_block"]:
                slots[index] = (rest_start, slot_end)
            else:
                slots.pop(index)
        if remaining > 0:
            reason = "no_capacity_before_due" if due is not None and due <= horizon_end else "no_capacity_in_horizon"
            unplaced.append({"task_id": task["task_id"], "title": task["title"], "missing_minutes": remaining,
                             "placed_minutes": placed, "reason": reason,
                             "due_at": task.get("due_at"), "estimate_assumed": assumed})
    blocks.sort(key=lambda b: b["starts_at"])
    return {"blocks": blocks, "unplaced": unplaced, "policy": policy,
            "horizon_end": horizon_end.astimezone(timezone.utc).isoformat()}
