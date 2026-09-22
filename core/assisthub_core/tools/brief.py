"""get_brief: the day's summary, assembled from other Core reads.

Pure assembly: every section is built from an already-fetched tool response or row
list, so a failing input only marks its own section, never the whole brief. A
section is ok / empty / unknown / unavailable with the same meaning as the tool
contract: empty only when the data is known and there is nothing to report.

Sections:
  schedule     today's commitments and planned work blocks from Core; Google Calendar
               projection is still missing, which stays a declared gap
  tasks        open secretary tasks: overdue and due today listed, the rest counted
  waiting      what the user is waiting for: overdue, quiet and just-received items
  actions      proposals waiting for the user's decision; nothing has happened yet
  attendance   this week's courses from get_attendance; today's = class_date today
  deadlines    Moodle assignments not submitted: overdue (last 7 days), due in 7 days
  system       parent colour and the yellow/red items from get_system_overview
  ai_cost      yesterday's known + estimated spend; unknown-cost calls counted, not zeroed
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..contracts import make_tool_response
from ..projections import is_submitted

LOCAL_TZ = timezone(timedelta(hours=8))
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
SOON = timedelta(days=7)
OVERDUE_WINDOW = timedelta(days=7)


def local_day_bounds(now):
    """[start, end) of today in LOCAL_TZ, as aware datetimes."""
    start = now.astimezone(LOCAL_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _parse(ts):
    if not ts:
        return None
    try:
        value = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _section_from_error(error):
    return {"status": "unavailable", "error": error or "unavailable", "items": []}


def attendance_section(response, today):
    if response is None or response["status"] == "unavailable":
        return _section_from_error((response or {}).get("error"))
    data = response.get("data") or {}
    courses = data.get("courses") or []
    today_iso = today.isoformat()
    items = [dict(c, is_today=(c.get("class_date") == today_iso)) for c in courses]
    items.sort(key=lambda c: (not c["is_today"], c.get("course_code") or ""))
    return {"status": response["status"], "week": data.get("week"), "items": items,
            "gaps": list(response.get("coverage_gaps") or [])}


def deadlines_section(rows, now, moodle_color=None):
    """rows: [(payload dict, occurred_at iso)] -- latest version per assignment."""
    if rows is None:
        return _section_from_error("moodle rows unreadable")
    overdue, soon, later, undated = [], [], 0, 0
    for payload, occurred_at in rows:
        if is_submitted(payload.get("submission_status")):
            continue
        due = _parse(occurred_at)
        if due is None:
            undated += 1
            continue
        entry = {"title": payload.get("title"), "course_id": payload.get("course_external_id"),
                 "due_at": due.isoformat(), "submission_status": payload.get("submission_status"),
                 "url": payload.get("url")}
        if now - OVERDUE_WINDOW <= due < now:
            overdue.append(entry)
        elif now <= due < now + SOON:
            soon.append(entry)
        elif due >= now + SOON:
            later += 1
    overdue.sort(key=lambda e: e["due_at"])
    soon.sort(key=lambda e: e["due_at"])
    gaps = []
    if not rows:
        gaps.append("moodle: no assignments in Core")
    if moodle_color not in (None, "green"):
        gaps.append("moodle source is %s: assignments may be out of date" % moodle_color)
    if gaps:
        status = "unknown"
    else:
        status = "ok" if (overdue or soon) else "empty"
    return {"status": status, "overdue": overdue, "due_soon": soon, "later_count": later,
            "undated_count": undated, "gaps": gaps}


def system_section(response):
    if response is None or response["status"] == "unavailable":
        return _section_from_error((response or {}).get("error"))
    data = response["data"]
    problems = []
    for name, entry in sorted((data.get("sources") or {}).items()):
        if entry.get("color") in ("yellow", "red"):
            problems.append({"name": name, "color": entry["color"], "reason": entry.get("reason_code")})
    for cid, entry in sorted((data.get("engineering") or {}).items()):
        if entry.get("color") in ("yellow", "red"):
            problems.append({"name": cid, "color": entry["color"],
                             "reason": entry.get("summary") or entry.get("reason_code")})
    return {"status": "ok", "parent_color": data.get("parent_color"), "problems": problems,
            "moodle_color": ((data.get("sources") or {}).get("moodle") or {}).get("color")}


def cost_section(response, ledger_ever_used=True):
    """``ledger_ever_used`` False means Core's usage ledger has never recorded a call:
    an empty day then says nothing about real spend, so the section is unknown, not empty."""
    if response is None or response["status"] == "unavailable":
        return _section_from_error((response or {}).get("error"))
    data = response.get("data") or {}
    status, gaps = response["status"], []
    if status == "empty" and not ledger_ever_used:
        status = "unknown"
        gaps.append("usage ledger has never recorded a call: model spend is not reported to Core yet")
    return {"status": status, "gaps": gaps, "ledger_ever_used": ledger_ever_used,
            "since": data.get("since"), "until": data.get("until"),
            "call_count": data.get("call_count", 0),
            "cost_usd": round((data.get("known_cost_usd") or 0) + (data.get("estimated_cost_usd") or 0), 6),
            "estimated_part_usd": data.get("estimated_cost_usd") or 0,
            "unknown_cost_calls": data.get("unknown_cost_calls", 0)}


def tasks_section(groups):
    """Open tasks from tasks.open_tasks: overdue and today listed, the rest counted.
    Tasks projected from Moodle are left out here because the deadlines section already
    lists that assignment; showing both would read as two separate things to do."""
    if groups is None:
        return _section_from_error("tasks unreadable")
    brief_fields = ("task_id", "title", "due_at", "due_kind")
    groups = {k: [t for t in (v or []) if t.get("origin") != "moodle"] for k, v in groups.items()}
    listed = {k: [{f: t.get(f) for f in brief_fields} for t in groups.get(k) or []] for k in ("overdue", "today")}
    status = "ok" if (listed["overdue"] or listed["today"]) else "empty"
    return {"status": status, **listed, "upcoming_count": len(groups.get("upcoming") or []),
            "undated_count": len(groups.get("undated") or []), "snoozed_count": len(groups.get("snoozed") or [])}


def waiting_section(groups):
    """Open waiting items: overdue and quiet ones listed (a follow-up may be worth
    drafting), the rest counted. 'received' is listed separately: a reply arrived and
    the user has not said whether it settles the matter."""
    if groups is None:
        return _section_from_error("waiting unreadable")
    fields = ("waiting_id", "subject", "counterparty", "expect_by", "last_event_at")
    listed = {k: [{f: i.get(f) for f in fields} for i in groups.get(k) or []]
              for k in ("overdue", "quiet", "received")}
    status = "ok" if any(listed.values()) else "empty"
    return {"status": status, **listed, "waiting_count": len(groups.get("waiting") or []),
            "needs_more_count": len(groups.get("needs_more") or [])}


def schedule_section(schedule):
    """Today's commitments and planned work blocks from Core. Google Calendar is not
    connected yet, so this is Core's own plan: it will not appear on the phone calendar."""
    if schedule is None:
        return {"status": "unavailable", "error": "schedule unreadable", "items": []}
    fields = ("event_id", "title", "starts_at", "ends_at", "kind", "status", "task_id")
    items = [{f: e.get(f) for f in fields} for e in schedule["commitments"] + schedule["work_blocks"]]
    items.sort(key=lambda e: e["starts_at"])
    return {"status": "ok" if items else "empty", "items": items,
            "unplaced": schedule.get("unplaced") or [],
            "gaps": ["not projected to Google Calendar yet"]}


def actions_section(response):
    """Proposals waiting for the user: a move of a SEMI_FIXED commitment, a follow-up
    draft. Nothing here has happened yet."""
    if response is None or response.get("status") == "unavailable":
        return _section_from_error((response or {}).get("error"))
    data = response.get("data") or {}
    fields = ("id", "action_type", "level", "target", "summary", "subject_id")
    staged = [{f: a.get(f) for f in fields} for a in data.get("waiting_for_you") or []]
    return {"status": "ok" if staged else "empty", "waiting_for_you": staged,
            "approved_count": len(data.get("approved") or [])}


def get_brief(now, moodle_rows, attendance_response, overview_response, cost_response, ledger_ever_used=True,
              task_groups=None, waiting_groups=None, schedule=None, actions=None):
    today = now.astimezone(LOCAL_TZ).date()
    system = system_section(overview_response)
    sections = {
        "schedule": schedule_section(schedule),
        "tasks": tasks_section(task_groups),
        "waiting": waiting_section(waiting_groups),
        "actions": actions_section(actions),
        "attendance": attendance_section(attendance_response, today),
        "deadlines": deadlines_section(moodle_rows, now, system.get("moodle_color")),
        "system": system,
        "ai_cost": cost_section(cost_response, ledger_ever_used),
    }
    gaps = []
    for name, section in sections.items():
        if section["status"] == "unavailable":
            gaps.append("%s: unavailable (%s)" % (name, section.get("error")))
        gaps += ["%s: %s" % (name, g) for g in section.get("gaps") or []]
    data = {"date": today.isoformat(), "weekday": WEEKDAYS[today.weekday()], "timezone": "+08:00",
            **sections}
    pending = (len(sections["deadlines"].get("overdue") or []) + len(sections["deadlines"].get("due_soon") or [])
               + len(sections["tasks"].get("overdue") or []) + len(sections["tasks"].get("today") or []))
    return make_tool_response("get_brief", "unknown" if gaps else "ok", now.isoformat(), data=data,
                              coverage_gaps=gaps, pending_count=pending)
