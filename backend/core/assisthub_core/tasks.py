"""Minimum secretary task state: the named task commands and the open-task read.

Command functions take a connection that is already inside Core's single-writer
transaction (Store.task_command) and return a receipt:
  {"applied": bool, "task": {...}, "reason": str|None, ...}
applied=False is a business answer (not found, version conflict, already done), never
a transport error, so the secretary can say plainly that nothing changed.

Times: every datetime must carry an offset; a bare YYYY-MM-DD is a date-only due date
(or, for snooze, the start of that day in LOCAL_TZ). Naive datetimes are rejected rather
than guessed.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone

LOCAL_TZ = timezone(timedelta(hours=8))
DEDUPE_WINDOW = timedelta(minutes=10)
TASK_FIELDS = ("task_id", "title", "notes", "due_at", "due_kind", "status", "snoozed_until", "origin",
               "version", "created_at", "updated_at", "completed_at", "kind", "estimate_minutes",
               "earliest_start")


class TaskInputError(ValueError):
    """Malformed command arguments (the caller's mistake, not a business outcome)."""


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def parse_due(value):
    """-> (due_at, due_kind) or (None, None)."""
    if value in (None, ""):
        return None, None
    text = str(value).strip()
    if len(text) == 10:
        try:
            return date.fromisoformat(text).isoformat(), "date"
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise TaskInputError("due must be YYYY-MM-DD or an ISO-8601 datetime with offset") from None
    if dt.tzinfo is None:
        raise TaskInputError("due datetime needs a UTC offset (e.g. +08:00)")
    return _utc(dt), "datetime"


def parse_until(value):
    due_at, kind = parse_due(value)
    if due_at is None:
        raise TaskInputError("until is required")
    if kind == "date":
        return _utc(datetime.combine(date.fromisoformat(due_at), datetime.min.time(), LOCAL_TZ))
    return due_at


def due_instant(due_at, due_kind):
    """A comparable instant: a date-only task is due at the end of that local day."""
    if due_at is None:
        return None
    if due_kind == "date":
        return datetime.combine(date.fromisoformat(due_at), datetime.max.time(), LOCAL_TZ)
    return datetime.fromisoformat(due_at)


def _row(conn, task_id):
    row = conn.execute("SELECT %s FROM tasks WHERE task_id = ?" % ", ".join(TASK_FIELDS), (task_id,)).fetchone()
    return dict(zip(TASK_FIELDS, row)) if row else None


def _log(conn, task_id, command, args, version, now):
    conn.execute("INSERT INTO task_events (task_id, command, args_json, version, at) VALUES (?, ?, ?, ?, ?)",
                 (task_id, command, json.dumps(args, ensure_ascii=False, sort_keys=True), version, _utc(now)))


def _title(args):
    title = str(args.get("title") or "").strip()
    if not title:
        raise TaskInputError("title is required")
    return title


def record_task(conn, args, now):
    title = _title(args)
    due_at, due_kind = parse_due(args.get("due"))
    request_key = args.get("request_key") or None
    if request_key:
        row = conn.execute("SELECT task_id FROM tasks WHERE request_key = ?", (request_key,)).fetchone()
        if row:
            return {"applied": False, "reason": "already_recorded", "task": _row(conn, row[0])}
    else:
        # a retried call without a key: same open title + due recorded moments ago is the same task
        since = _utc(now - DEDUPE_WINDOW)
        row = conn.execute(
            "SELECT task_id FROM tasks WHERE status = 'open' AND lower(title) = lower(?) "
            "AND due_at IS ? AND created_at >= ?", (title, due_at, since)).fetchone()
        if row:
            return {"applied": False, "reason": "duplicate_within_window", "task": _row(conn, row[0])}
    task_id = uuid.uuid4().hex
    stamp = _utc(now)
    conn.execute(
        "INSERT INTO tasks (task_id, title, notes, due_at, due_kind, status, origin, request_key, version, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, 1, ?, ?)",
        (task_id, title, args.get("notes") or None, due_at, due_kind, args.get("origin") or "hermes",
         request_key, stamp, stamp))
    _log(conn, task_id, "record_task", args, 1, now)
    return {"applied": True, "reason": None, "task": _row(conn, task_id)}


def _load_for_change(conn, args):
    task_id = str(args.get("task_id") or "")
    if not task_id:
        raise TaskInputError("task_id is required")
    task = _row(conn, task_id)
    if task is None:
        return None, {"applied": False, "reason": "not_found", "task": None}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != task["version"]:
        return None, {"applied": False, "reason": "version_conflict", "task": task}
    return task, None


def _update(conn, task, command, args, now, *, event_args=None, **fields):
    fields["version"] = task["version"] + 1
    fields["updated_at"] = _utc(now)
    sets = ", ".join("%s = ?" % k for k in fields)
    conn.execute("UPDATE tasks SET %s WHERE task_id = ? AND version = ?" % sets,
                 list(fields.values()) + [task["task_id"], task["version"]])
    _log(conn, task["task_id"], command, event_args if event_args is not None else args, fields["version"], now)
    return {"applied": True, "reason": None, "task": _row(conn, task["task_id"])}


def complete_task(conn, args, now):
    from .ui26_task_restore import task_replay
    replay = task_replay(conn, "complete_task", args)
    if replay is not None:
        return replay
    task, refusal = _load_for_change(conn, args)
    if refusal:
        return refusal
    if task["status"] == "done":
        return {"applied": False, "reason": "already_done", "task": task}
    from .ui26_task_restore import plan_snapshot
    event_args = dict(args, _ui26_restore_plans=plan_snapshot(conn, task["task_id"]))
    receipt = _update(conn, task, "complete_task", args, now, event_args=event_args, status="done", completed_at=_utc(now),
                      snoozed_until=None)
    from .day_plans import finish_task
    finish_task(conn, task["task_id"], now)
    return receipt


def snooze(conn, args, now):
    from .ui26_task_restore import task_replay
    replay = task_replay(conn, "snooze", args)
    if replay is not None:
        return replay
    until = parse_until(args.get("until"))
    task, refusal = _load_for_change(conn, args)
    if refusal:
        return refusal
    if task["status"] != "open":
        return {"applied": False, "reason": "not_open", "task": task}
    return _update(conn, task, "snooze", args, now, snoozed_until=until)


def reschedule_task(conn, args, now):
    from .ui26_task_restore import task_replay
    replay = task_replay(conn, "reschedule_task", args)
    if replay is not None:
        return replay
    if "due" not in args:
        raise TaskInputError("due is required (null clears it)")
    due_at, due_kind = parse_due(args.get("due"))
    task, refusal = _load_for_change(conn, args)
    if refusal:
        return refusal
    if task["status"] != "open":
        return {"applied": False, "reason": "not_open", "task": task}
    return _update(conn, task, "reschedule_task", args, now, due_at=due_at, due_kind=due_kind)


UPDATABLE = ("title", "notes", "estimate_minutes", "kind", "earliest_start")
TASK_KINDS = ("FIXED", "SEMI_FIXED", "MOVABLE")


def update_task(conn, args, now):
    """Set what planning needs: how long it takes, how movable it is, and the earliest
    it can start. Only the fields present in args change."""
    from .ui26_task_restore import task_replay
    replay = task_replay(conn, "update_task", args)
    if replay is not None:
        return replay
    fields = {}
    if "title" in args:
        fields["title"] = _title(args)
    if "notes" in args:
        fields["notes"] = args["notes"] or None
    if "estimate_minutes" in args:
        value = args["estimate_minutes"]
        if value is not None and (not isinstance(value, int) or value <= 0):
            raise TaskInputError("estimate_minutes must be a positive whole number of minutes")
        fields["estimate_minutes"] = value
    if "kind" in args:
        if args["kind"] not in TASK_KINDS:
            raise TaskInputError("kind must be one of %s" % (TASK_KINDS,))
        fields["kind"] = args["kind"]
    if "earliest_start" in args:
        value = args["earliest_start"]
        fields["earliest_start"] = parse_until(value) if value else None
    if not fields:
        raise TaskInputError("nothing to update; pass at least one of %s" % (UPDATABLE,))
    task, refusal = _load_for_change(conn, args)
    if refusal:
        return refusal
    if task["status"] != "open":
        return {"applied": False, "reason": "not_open", "task": task}
    return _update(conn, task, "update_task", args, now, **fields)


def reopen_task(conn, args, now):
    """Restore a completed task and only day-plan states changed by that completion."""
    from .ui26_task_restore import task_replay, restore_plans
    replay = task_replay(conn, "reopen_task", args)
    if replay is not None:
        return replay
    task, refusal = _load_for_change(conn, args)
    if refusal:
        return refusal
    if task["status"] != "done":
        return {"applied": False, "reason": "already_open", "task": task}
    restored = restore_plans(conn, task, now)
    receipt = _update(conn, task, "reopen_task", args, now, status="open", completed_at=None, snoozed_until=None)
    receipt["restored_plan_ids"] = restored
    return receipt


COMMANDS = {"record_task": record_task, "complete_task": complete_task, "snooze": snooze,
            "reschedule_task": reschedule_task, "update_task": update_task, "reopen_task": reopen_task}

from .ui26_task_restore import manage_event_tracking
COMMANDS["manage_event_tracking"] = manage_event_tracking


def open_tasks(conn, now, include_snoozed=False):
    """Open tasks grouped for display: overdue, today (LOCAL_TZ), upcoming, undated, snoozed."""
    rows = [dict(zip(TASK_FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM tasks WHERE status = 'open'" % ", ".join(TASK_FIELDS))]
    today_end = datetime.combine(now.astimezone(LOCAL_TZ).date(), datetime.max.time(), LOCAL_TZ)
    groups = {"overdue": [], "today": [], "upcoming": [], "undated": [], "snoozed": []}
    for task in rows:
        if task["snoozed_until"] and datetime.fromisoformat(task["snoozed_until"]) > now:
            groups["snoozed"].append(task)
            continue
        due = due_instant(task["due_at"], task["due_kind"])
        if due is None:
            groups["undated"].append(task)
        elif due < now:
            groups["overdue"].append(task)
        elif due <= today_end:
            groups["today"].append(task)
        else:
            groups["upcoming"].append(task)
    for name in ("overdue", "today", "upcoming"):
        groups[name].sort(key=lambda t: due_instant(t["due_at"], t["due_kind"]))
    groups["undated"].sort(key=lambda t: t["created_at"])
    if not include_snoozed:
        groups["snoozed"] = [{"task_id": t["task_id"], "title": t["title"], "snoozed_until": t["snoozed_until"]}
                             for t in groups["snoozed"]]
    return groups
