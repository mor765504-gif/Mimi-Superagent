"""Source deadlines -> tasks, so planning works on the real work.

A Moodle assignment that is not submitted becomes a task with a deterministic
request_key, which makes the projection idempotent: running it again changes nothing.
It keeps the task in step with the source, and it never resurrects what the user closed:

  new unsubmitted assignment        -> a task is created (origin "moodle")
  its due date changed              -> the open projected task is rescheduled
  it is submitted                   -> the open projected task is completed, with a note
  the user completed it themselves  -> nothing; a submitted assignment is not re-opened
  a task the user recorded by hand  -> never touched (only projected tasks are)

Verified attendance codes also carry the class date and time, so upcoming classes are
projected into FIXED commitments. Their duration is not in the data and is labelled as
assumed on every event.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from . import events as _events
from . import tasks as _tasks

PROJECTION_PREFIX = "moodle-assignment:"
CLASS_PREFIX = "attendance-class:"
HORIZON = timedelta(days=120)
# An attendance code says when a class starts, not how long it runs. Two hours is the
# usual tutorial length here; every projected class says the duration was assumed.
ASSUMED_CLASS_MINUTES = 120
CLASS_WINDOW = timedelta(days=14)


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _latest_assignments(conn):
    rows = conn.execute(
        "SELECT e.idempotency_key, e.payload_json, e.occurred_at FROM source_events e "
        "JOIN (SELECT idempotency_key, MAX(version) AS v FROM source_events "
        "      WHERE source = 'moodle' AND kind = 'assignment' GROUP BY idempotency_key) m "
        "  ON e.idempotency_key = m.idempotency_key AND e.version = m.v").fetchall()
    return [(key, json.loads(payload), occurred_at) for key, payload, occurred_at in rows]


def _projected_task(conn, request_key):
    row = conn.execute(
        "SELECT task_id, status, due_at, due_kind, title FROM tasks WHERE request_key = ?", (request_key,)).fetchone()
    if row is None:
        return None
    return {"task_id": row[0], "status": row[1], "due_at": row[2], "due_kind": row[3], "title": row[4]}


def is_submitted(status_text):
    """Moodle's own wording. "Draft (not submitted)" and "No submissions ..." stay pending."""
    return bool(status_text) and status_text.strip().lower().startswith("submitted")


def sync_source_tasks(conn, args, now):
    """Bring projected tasks in line with the latest Moodle assignments."""
    created = updated = completed = skipped = 0
    horizon_end = now + HORIZON
    for key, payload, due_iso in _latest_assignments(conn):
        request_key = PROJECTION_PREFIX + key
        existing = _projected_task(conn, request_key)
        submitted = is_submitted(payload.get("submission_status"))
        title = payload.get("title") or key

        if submitted:
            if existing and existing["status"] == "open":
                _tasks.complete_task(conn, {"task_id": existing["task_id"]}, now)
                conn.execute("UPDATE tasks SET notes = COALESCE(notes || char(10), '') || ? WHERE task_id = ?",
                             ("Moodle 显示已提交（%s）" % _utc(now)[:10], existing["task_id"]))
                completed += 1
            else:
                skipped += 1
            continue

        due = datetime.fromisoformat(due_iso.replace("Z", "+00:00")) if due_iso else None
        if due is not None and due > horizon_end:
            skipped += 1  # too far out to be today's problem
            continue
        if existing is None:
            _tasks.record_task(conn, {"title": title, "due": _utc(due) if due else None,
                                      "origin": "moodle", "request_key": request_key,
                                      "notes": payload.get("url")}, now)
            created += 1
            continue
        if existing["status"] != "open":
            skipped += 1  # the user closed it; a re-run must not bring it back
            continue
        wanted_due = _utc(due) if due else None
        if existing["due_at"] != wanted_due:
            _tasks.reschedule_task(conn, {"task_id": existing["task_id"], "due": wanted_due}, now)
            updated += 1
        else:
            skipped += 1
    return {"applied": True, "reason": None, "created": created, "rescheduled": updated,
            "completed": completed, "unchanged": skipped}


def _parse_class_start(class_date, class_time):
    """'2026-09-23' + '10:00AM' -> aware datetime, or None when either is missing or odd."""
    if not class_date or not class_time:
        return None
    text = str(class_time).strip().upper().replace(" ", "")
    for fmt in ("%I:%M%p", "%H:%M"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        try:
            day = date.fromisoformat(str(class_date))
        except ValueError:
            return None
        return datetime.combine(day, parsed.time(), _tasks.LOCAL_TZ)
    return None


def _latest_attendance_codes(conn):
    rows = conn.execute(
        "SELECT e.source_event_id, e.payload_json FROM source_events e "
        "JOIN (SELECT idempotency_key, MAX(version) AS v FROM source_events "
        "      WHERE source = 'attendance' AND kind = 'attendance_code' GROUP BY idempotency_key) m "
        "  ON e.idempotency_key = m.idempotency_key AND e.version = m.v").fetchall()
    return [(sid, json.loads(payload)) for sid, payload in rows]


def sync_source_events(conn, args, now):
    """Verified attendance codes carry a class date and time: project the ones in the
    next two weeks into FIXED commitments so the day's schedule shows the classes.
    The duration is assumed and labelled; nothing else is inferred."""
    created = skipped = 0
    window_end = now + CLASS_WINDOW
    for source_event_id, payload in _latest_attendance_codes(conn):
        start = _parse_class_start(payload.get("class_date"), payload.get("class_time"))
        if start is None or payload.get("status") != "verified" or not (now <= start <= window_end):
            skipped += 1
            continue
        request_key = CLASS_PREFIX + source_event_id
        if conn.execute("SELECT 1 FROM events WHERE request_key = ?", (request_key,)).fetchone():
            skipped += 1
            continue
        # source_event_id is "<period>:<course>:<week>:<activity>:<group>"
        parts = str(source_event_id).split(":")
        title = " ".join(p for p in (parts[1:2] + parts[3:4]) if p) or str(source_event_id)
        _events.record_event(conn, {
            "title": title, "kind": "FIXED", "source": "attendance",
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(minutes=ASSUMED_CLASS_MINUTES)).isoformat(),
            "notes": "来自签到码；时长按 %d 分钟估" % ASSUMED_CLASS_MINUTES,
            "request_key": request_key}, now)
        created += 1
    return {"applied": True, "reason": None, "created": created, "unchanged": skipped}


COMMANDS = {"sync_source_tasks": sync_source_tasks, "sync_source_events": sync_source_events}
