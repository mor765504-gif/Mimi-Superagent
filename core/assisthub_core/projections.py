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
# A weekly pattern is only believed when it shows up repeatedly and dominates that
# class's history; the projected classes say they were inferred.
TIMETABLE_PREFIX = "timetable:"
PATTERN_MIN_WEEKS = 3
PATTERN_MAJORITY = 0.6
TIMETABLE_WEEKS_AHEAD = 2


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


def weekly_patterns(codes, min_weeks=PATTERN_MIN_WEEKS, majority=PATTERN_MAJORITY):
    """(course, activity, group) -> (weekday, time, seen, total) for classes that really
    do repeat. A class whose history is scattered across weekdays yields nothing rather
    than a guess."""
    seen = {}
    for source_event_id, payload in codes:
        start = _parse_class_start(payload.get("class_date"), payload.get("class_time"))
        if start is None or payload.get("status") != "verified":
            continue
        parts = str(source_event_id).split(":")
        key = tuple(parts[1:2] + parts[3:5])  # course, activity, group
        seen.setdefault(key, []).append(start)
    patterns = {}
    for key, starts in seen.items():
        slots = {}
        for start in starts:
            slots.setdefault((start.weekday(), start.time()), set()).add(start.date())
        (weekday, when), days = max(slots.items(), key=lambda item: len(item[1]))
        total = len({s.date() for s in starts})
        if len(days) >= min_weeks and len(days) >= majority * total:
            patterns[key] = (weekday, when, len(days), total)
    return patterns


def _mine(my_classes):
    """The user's own (course, activity, group) triples. Attendance codes cover every
    group in every course, so without this the timetable would be the whole cohort's."""
    mine = set()
    for entry in my_classes or []:
        course = entry.get("course_code")
        detail = entry.get("my_class") or entry
        activity, group = detail.get("activity_type"), detail.get("tutorial_group")
        if course and activity and group:
            mine.add((str(course), str(activity), str(group)))
    return mine


def sync_timetable(conn, args, now):
    """Project the next weeks of the user's own classes from the weekly pattern in past
    attendance codes.

    These are inferences, not facts from a timetable: they are recorded as SEMI_FIXED (so
    they can be moved or dropped without ceremony) and every one says what it was inferred
    from. A week that already has a real code-based class is left alone. Without the
    user's own class list nothing is projected: the codes cover every group, and guessing
    which ones are the user's would fill the calendar with other people's classes.
    """
    weeks = int(args.get("weeks_ahead") or TIMETABLE_WEEKS_AHEAD)
    rebuild = bool(args.get("rebuild"))
    mine = _mine(args.get("my_classes"))
    if not mine:
        return {"applied": False, "reason": "my_classes_unknown", "created": 0, "unchanged": 0, "patterns": 0}
    patterns = {key: value for key, value in weekly_patterns(_latest_attendance_codes(conn)).items()
                if tuple(str(part) for part in key) in mine}
    created = skipped = 0
    local_now = now.astimezone(_tasks.LOCAL_TZ)
    for (course, activity, group), (weekday, when, hits, total) in sorted(patterns.items()):
        for offset in range(weeks * 7):
            day = (local_now + timedelta(days=offset)).date()
            if day.weekday() != weekday:
                continue
            start = datetime.combine(day, when, _tasks.LOCAL_TZ)
            if start <= local_now:
                continue
            request_key = "%s%s:%s:%s:%s" % (TIMETABLE_PREFIX, course, activity, group, day.isoformat())
            clash = conn.execute(
                "SELECT 1 FROM events WHERE status != 'cancelled' AND request_key LIKE ? AND starts_at = ?",
                ("%" + course + "%", start.astimezone(timezone.utc).isoformat())).fetchone()
            # a cancelled projection stays cancelled: the user dropped that class on
            # purpose. `rebuild` is the explicit way to undo a bad projection run.
            seen = conn.execute(
                "SELECT status FROM events WHERE request_key = ?", (request_key,)).fetchone()
            if clash or (seen and not (rebuild and seen[0] == "cancelled")):
                skipped += 1
                continue
            if seen:
                conn.execute("DELETE FROM events WHERE request_key = ?", (request_key,))
            _events.record_event(conn, {
                "title": "%s %s" % (course, activity), "kind": "SEMI_FIXED", "source": "timetable",
                "starts_at": start.isoformat(),
                "ends_at": (start + timedelta(minutes=ASSUMED_CLASS_MINUTES)).isoformat(),
                "notes": "按过去 %d/%d 周的规律推断（每周%s %s）；时长按 %d 分钟估"
                         % (hits, total, "一二三四五六日"[weekday], when.strftime("%H:%M"), ASSUMED_CLASS_MINUTES),
                "request_key": request_key}, now)
            created += 1
    return {"applied": True, "reason": None, "created": created, "unchanged": skipped,
            "patterns": len(patterns)}


COMMANDS = {"sync_source_tasks": sync_source_tasks, "sync_source_events": sync_source_events,
            "sync_timetable": sync_timetable}
