"""Source deadlines -> tasks, so planning works on the real work.

A Moodle assignment that is not submitted becomes a task with a deterministic
request_key, which makes the projection idempotent: running it again changes nothing.
It keeps the task in step with the source, and it never resurrects what the user closed:

  new unsubmitted assignment        -> a task is created (origin "moodle")
  its due date changed              -> a visible source-bound review candidate
  it is submitted                   -> the open projected task is completed, with a note
  the user completed it themselves  -> nothing; a submitted assignment is not re-opened
  a task the user recorded by hand  -> never touched (only projected tasks are)

Verified attendance codes also carry the class date and time, so upcoming classes are
projected into FIXED commitments. Their duration is not in the data and is labelled as
assumed on every event.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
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


def latest_source_events(conn, source, kind):
    """Fenced latest; read-only historical schemas retain their legacy behavior."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='source_event_latest'").fetchone():
        return conn.execute('SELECT * FROM source_event_latest WHERE source=? AND kind=?', (source, kind)).fetchall()
    return conn.execute(
        'SELECT e.* FROM source_events e JOIN '
        '(SELECT idempotency_key,MAX(version) v FROM source_events WHERE source=? AND kind=? GROUP BY idempotency_key) m '
        'ON e.idempotency_key=m.idempotency_key AND e.version=m.v', (source, kind)).fetchall()


def _latest_assignments(conn):
    return [(r['idempotency_key'], json.loads(r['payload_json']), r['occurred_at'])
            for r in latest_source_events(conn, 'moodle', 'assignment')]


def _projected_task(conn, request_key):
    row = conn.execute(
        "SELECT task_id, status, due_at, due_kind, title, version FROM tasks WHERE request_key = ?", (request_key,)).fetchone()
    if row is None:
        return None
    return {"task_id": row[0], "status": row[1], "due_at": row[2], "due_kind": row[3], "title": row[4], "version": row[5]}


def is_submitted(status_text):
    """Moodle's own wording. "Draft (not submitted)" and "No submissions ..." stay pending."""
    return bool(status_text) and status_text.strip().lower().startswith("submitted")


def _observation_ref(row):
    return {field: row[field] for field in ("source", "idempotency_key", "version", "content_hash")}


def _due_review(existing, wanted, ref, *, evidence=None, reason="review_required"):
    # Mapping a source to a task identifies a candidate; it does NOT prove who
    # last chose the task due date. Historical task_events cannot establish that.
    return {"type": "due_mismatch", "task_id": existing["task_id"] if existing else None,
            "expected_version": existing["version"] if existing else None,
            "current_due": existing["due_at"] if existing else None,
            "proposed_due": wanted, "observation_ref": ref, "evidence": evidence,
            "reason": reason}


def sync_source_tasks(conn, args, now):
    """Bring projected tasks in line with the latest Moodle assignments."""
    created = updated = completed = skipped = 0
    review = []
    horizon_end = now + HORIZON
    for source_row in latest_source_events(conn, 'moodle', 'assignment'):
        key, payload, due_iso = source_row['idempotency_key'], json.loads(source_row['payload_json']), source_row['occurred_at']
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
            review.append(_due_review(existing, wanted_due, _observation_ref(source_row),
                                      evidence=payload.get("url")))
        else:
            skipped += 1
    result = {"applied": True, "reason": None, "created": created, "rescheduled": updated,
              "completed": completed, "unchanged": skipped}
    if review:
        result["review"] = sorted(review, key=lambda item: (item["task_id"], item["observation_ref"]["idempotency_key"]))
    return result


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
    return [(r['source_event_id'], json.loads(r['payload_json']))
            for r in latest_source_events(conn, 'attendance', 'attendance_code')]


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
                "SELECT event_id,status,source,kind FROM events WHERE request_key = ?", (request_key,)).fetchone()
            if clash or (seen and not (rebuild and seen[1] == "cancelled"
                                      and seen[2] == "timetable" and seen[3] == "SEMI_FIXED")):
                skipped += 1
                continue
            event_args = {
                "title": "%s %s" % (course, activity), "kind": "SEMI_FIXED", "source": "timetable",
                "starts_at": start.isoformat(),
                "ends_at": (start + timedelta(minutes=ASSUMED_CLASS_MINUTES)).isoformat(),
                "notes": "按过去 %d/%d 周的规律推断（每周%s %s）；时长按 %d 分钟估"
                         % (hits, total, "一二三四五六日"[weekday], when.strftime("%H:%M"), ASSUMED_CLASS_MINUTES),
                "request_key": request_key}
            if seen:
                # Reactivate the same identity. Historical tracking and request
                # receipts retain their references; the new version invalidates
                # handled markers bound to the old cancelled projection.
                conn.execute(
                    "UPDATE events SET status='confirmed',starts_at=?,ends_at=?,notes=?,"
                    "version=version+1,updated_at=? WHERE event_id=?",
                    (_utc(start), _utc(start + timedelta(minutes=ASSUMED_CLASS_MINUTES)),
                     event_args["notes"], _utc(now), seen[0]))
            else:
                _events.record_event(conn, event_args, now)
            created += 1
    return {"applied": True, "reason": None, "created": created, "unchanged": skipped,
            "patterns": len(patterns)}


EMAIL_DEADLINE_PREFIX = "email-deadline:"
EMAIL_EVENT_PREFIX = "email-event:"
EMAIL_MIN_CONFIDENCE = 0.6
EMAIL_TASK_HORIZON = timedelta(days=120)
EMAIL_EVENT_HORIZON = timedelta(days=60)
ASSUMED_EVENT_MINUTES = 60
MOODLE_SAME_DUE = timedelta(hours=36)


def _norm(text):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", str(text or "").lower()).strip()


def _similar(a, b):
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    if len(a) >= 6 and len(b) >= 6 and (a in b or b in a):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


def _instant(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else None


def _key(*parts):
    return hashlib.sha1("|".join(str(p or "") for p in parts).encode("utf-8")).hexdigest()[:16]


def _latest_extracts(conn):
    extracts = [(r['source_event_id'], json.loads(r['payload_json']), _observation_ref(r))
                for r in latest_source_events(conn, 'gmail', 'email_extract')]
    extracts.sort(key=lambda row: row[2]['idempotency_key'])
    return extracts


def _moodle_covers(conn, title, due):
    """Moodle's own date is exact: an email about the same assignment adds nothing."""
    for _, payload, due_iso in _latest_assignments(conn):
        moodle_due = _instant(due_iso)
        if moodle_due and abs(moodle_due - due) <= MOODLE_SAME_DUE and _similar(payload.get("title"), title):
            return True
    return False


def _mail_note(meta, item, extra=""):
    sender = (meta.get("from") or "").split("<")[0].strip().strip('"') or meta.get("from")
    return "来自邮件「%s」（%s）：%s%s" % (meta.get("subject"), sender, item.get("evidence"), extra)


def _titled(item):
    title, course = item["title"], item.get("course")
    return "%s %s" % (course, title) if course and course.lower() not in title.lower() else title


def sync_email_items(conn, args, now):
    """Dated items read from university mail -> tasks (deadlines) and SEMI_FIXED
    commitments (events). Existing-task due mismatches are review-only with actual
    source identity; competing initial claims are unresolved, never latest-arrival
    arbitration. Moodle covers equivalent initial assignments; an event already in
    the schedule under a similar title is not added twice. Changes and cancellations are
    never applied here: they are counted and shown to the user. Uncertain items are
    returned as confirm notices, never projected into tasks or commitments."""
    deadlines, events = {}, {}
    low = notices = 0
    confirm, review = [], []
    for message_id, meta, observation in _latest_extracts(conn):
        for item in meta.get("items") or []:
            if item.get("for_user") == "no":
                low += 1
            elif item.get("for_user") != "yes":
                when = item.get("starts_at") or item.get("due_at")
                instant = _instant(when)
                if instant is not None and instant >= now:
                    confirm.append({"kind": "confirm", "title": item.get("title"), "when": when,
                                    "evidence": item.get("evidence"), "subject": meta.get("subject"),
                                    "mail_id": message_id})
                    notices += 1
            elif (item.get("confidence") or 0) < EMAIL_MIN_CONFIDENCE:
                low += 1
            elif item.get("kind") == "deadline":
                deadlines.setdefault(_key(item.get("course"), _norm(item["title"])), []).append((item, meta, observation))
            elif item.get("kind") == "event":
                start = item.get("starts_at") or item.get("due_at")
                events[_key(item.get("course"), _norm(item["title"]), (start or "")[:16])] = (item, meta)
            else:
                notices += 1
    counts = {"created": 0, "rescheduled": 0, "events_created": 0, "covered": 0, "out_of_range": 0,
              "unchanged": 0}
    for key, claims in sorted(deadlines.items()):
        request_key = EMAIL_DEADLINE_PREFIX + key
        existing = _projected_task(conn, request_key)
        eligible = []
        for item, meta, observation in claims:
            due = _instant(item.get("due_at"))
            if due is None or not (now < due <= now + EMAIL_TASK_HORIZON):
                counts["out_of_range"] += 1
                continue
            eligible.append((item, meta, observation, _utc(due)))
        if not eligible:
            continue
        if existing is not None:
            if existing["status"] != "open":
                counts["unchanged"] += 1
                continue
            different = [claim for claim in eligible if claim[3] != existing["due_at"]]
            if different:
                for item, meta, observation, wanted in different:
                    review.append(_due_review(existing, wanted, observation, evidence=item.get("evidence")))
            else:
                counts["unchanged"] += 1
            continue
        if len({claim[3] for claim in eligible}) > 1:
            for item, meta, observation, wanted in eligible:
                review.append(_due_review(None, wanted, observation, evidence=item.get("evidence"), reason="ambiguous_due"))
            continue
        # Equivalent claims do not need arrival arbitration. Deterministic
        # source order chooses display provenance only, never a competing date.
        item, meta, observation, wanted = eligible[0]
        if _moodle_covers(conn, item["title"], _instant(wanted)):
            counts["covered"] += 1
            continue
        _tasks.record_task(conn, {"title": _titled(item), "due": wanted, "origin": "email",
                                  "request_key": request_key, "notes": _mail_note(meta, item)}, now)
        counts["created"] += 1
    for key, (item, meta) in events.items():
        start = _instant(item.get("starts_at") or item.get("due_at"))
        if start is None or not (now < start <= now + EMAIL_EVENT_HORIZON):
            counts["out_of_range"] += 1
            continue
        request_key = EMAIL_EVENT_PREFIX + key
        if conn.execute("SELECT 1 FROM events WHERE request_key = ?", (request_key,)).fetchone():
            counts["unchanged"] += 1
            continue
        end = _instant(item.get("ends_at"))
        assumed = end is None or end <= start
        if assumed:
            end = start + timedelta(minutes=ASSUMED_EVENT_MINUTES)
        nearby = conn.execute(
            "SELECT title FROM events WHERE status != 'cancelled' AND starts_at < ? AND ends_at > ?",
            (_utc(end), _utc(start))).fetchall()
        if any(_similar(row[0], item["title"]) or (item.get("course") and item["course"] in row[0])
               for row in nearby):
            counts["covered"] += 1
            continue
        extra = ("；地点 %s" % item["location"] if item.get("location") else "") + \
                ("；时长按 %d 分钟估" % ASSUMED_EVENT_MINUTES if assumed else "")
        _events.record_event(conn, {"title": _titled(item), "kind": "SEMI_FIXED", "source": "email",
                                    "starts_at": start.isoformat(), "ends_at": end.isoformat(),
                                    "notes": _mail_note(meta, item, extra), "request_key": request_key}, now)
        counts["events_created"] += 1
    confirm.sort(key=lambda notice: _instant(notice["when"]))
    result = dict(counts, applied=True, reason=None, low_confidence=low, notices=notices, confirm=confirm)
    if review:
        result["review"] = sorted(review, key=lambda item: (item["task_id"] or "", item["observation_ref"]["idempotency_key"]))
    return result


COMMANDS = {"sync_source_tasks": sync_source_tasks, "sync_source_events": sync_source_events,
            "sync_timetable": sync_timetable, "sync_email_items": sync_email_items}
