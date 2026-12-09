"""get_brief: the day's summary, assembled from other Core reads.

Pure assembly: every section is built from an already-fetched tool response or row
list, so a failing input only marks its own section, never the whole brief. A
section is ok / empty / unknown / unavailable with the same meaning as the tool
contract: empty only when the data is known and there is nothing to report.

Sections:
  schedule     today's commitments, day work and unfinished past work from Core (also projected to
               the dedicated Google Calendar)
  tasks        open secretary tasks: overdue and due today listed, the rest counted
  waiting      what the user is waiting for: overdue, quiet and just-received items
  actions      proposals waiting for the user's decision; nothing has happened yet
  attendance   this week's courses from get_attendance; today's = class_date today
  deadlines    Moodle assignments not submitted: overdue (last 7 days), due in 7 days
  system       parent colour and the yellow/red items from get_system_overview
  ai_cost      yesterday's known + estimated spend; unknown-cost calls counted, not zeroed
  mail         unread inbox mail from the last two days (promotions and notifications
               counted, not listed) and threads where the user wrote last and has had
               no reply for two days
  drive        files other people changed or shared with the user in the last day
  reconcile    optional, only when the caller supplies mail assessments: per-item
               judgements and per-mailbox coverage; "closed" only from write receipts
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..contracts import make_tool_response
from ..projections import is_submitted
from ..brief_revision import brief_revision, notification_state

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
    Exclude retired Moodle-origin tasks before dropping producer metadata, in
    canonical and legacy mode alike. Other origins and their titles are retained;
    this read projection never deletes or changes the underlying Core records."""
    if groups is None:
        return _section_from_error("tasks unreadable")
    brief_fields = ("task_id", "title", "due_at", "due_kind", "status", "version")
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
    fields = ("waiting_id", "subject", "counterparty", "expect_by", "expect_kind", "last_event_at",
              "status", "version")
    listed = {k: [{f: i.get(f) for f in fields} for i in groups.get(k) or []]
              for k in ("overdue", "quiet", "received")}
    status = "ok" if any(listed.values()) else "empty"
    return {"status": status, **listed, "waiting_count": len(groups.get("waiting") or []),
            "needs_more_count": len(groups.get("needs_more") or [])}


def schedule_section(schedule):
    """Today's timed commitments, day-assigned work and unresolved past work."""
    if schedule is None:
        return {"status": "unavailable", "error": "schedule unreadable", "today_commitments": [],
                "today_work": [], "unfinished_yesterday": [], "unplaced": []}
    today = datetime.fromisoformat(schedule['from']).astimezone(LOCAL_TZ).date().isoformat()
    commitments = schedule.get('commitments') or []
    work = schedule.get('day_plans', {}).get(today, [])
    unfinished = schedule.get('unfinished_yesterday') or []
    unplaced = schedule.get('unplaced') or []
    return {'status': 'ok' if commitments or work or unfinished or unplaced else 'empty',
            'today_commitments': commitments, 'today_work': work, 'unfinished_yesterday': unfinished,
            'unplaced': unplaced, 'changed_locked_days': schedule.get('changed_locked_days') or [],
            'last_plan_run': schedule.get('last_plan_run'),
            'lock_conflicts':schedule.get('lock_conflicts') or [],
            'gaps':['locked assignment conflicts with current constraints: %s on %s' %
                    (c['task_id'],c['plan_date']) for c in schedule.get('lock_conflicts') or []]}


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


MAIL_WINDOW = timedelta(hours=48)
NO_REPLY_AFTER = timedelta(days=2)
NO_REPLY_WINDOW = timedelta(days=14)
DRIVE_WINDOW = timedelta(hours=24)
BULK_LABELS = ("CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES", "CATEGORY_FORUMS")
MAIL_LISTED, NO_REPLY_LISTED, DRIVE_LISTED = 8, 5, 6


NOTICES_LISTED = 5
NOTICE_WORDS = ("change", "cancellation")


def mail_notices(extract_rows, now):
    """Changes and cancellations read from university mail that are still ahead. They
    are never applied automatically; the user decides."""
    notices = []
    for payload, _ in extract_rows or []:
        for item in payload.get("items") or []:
            when = _parse(item.get("starts_at") or item.get("due_at"))
            if item.get("kind") not in NOTICE_WORDS or item.get("for_user") == "no" or when is None or when < now:
                continue
            notices.append({"kind": item["kind"], "title": item.get("title"), "course": item.get("course"),
                            "when": when.isoformat(), "evidence": item.get("evidence"),
                            "subject": payload.get("subject")})
    notices.sort(key=lambda n: n["when"])
    return notices


def mail_confirms(extract_rows, now):
    """Dated items the mail reader was unsure apply to the user. They never reach the
    calendar; the brief lists every one, with its evidence sentence, for the user to decide."""
    confirms = []
    for payload, _ in extract_rows or []:
        if payload.get("pipeline") != 2:  # pre-2026-09-23 extractions were reviewed once, by hand
            continue
        for item in payload.get("items") or []:
            if item.get("kind") in NOTICE_WORDS or item.get("for_user") in ("yes", "no"):
                continue
            when = _parse(item.get("starts_at") or item.get("due_at"))
            if when is not None and when < now:
                continue
            confirms.append({"kind": "confirm", "title": item.get("title"), "course": item.get("course"),
                             "when": when.isoformat() if when else None, "evidence": item.get("evidence"),
                             "subject": payload.get("subject"), "mail_id": payload.get("_mail_id")})
    confirms.sort(key=lambda n: (n["when"] is None, n["when"] or ""))
    return confirms


def mail_section(email_rows, thread_rows, now, window=MAIL_WINDOW, extract_rows=None):
    """rows: [(payload, occurred_at)], latest version per message / thread. Labels are as
    of the reader's last pass (every 15 minutes), so a mail read a moment ago may still
    show as unread."""
    if email_rows is None or thread_rows is None:
        return _section_from_error("gmail rows unreadable")
    if not email_rows and not thread_rows:
        return {"status": "unknown", "unread": [], "no_reply": [], "gaps": ["gmail: nothing in Core yet"],
                "confirm": mail_confirms(extract_rows, now)}
    unread, bulk = [], 0
    for payload, occurred_at in email_rows:
        at, labels = _parse(occurred_at), set(payload.get("labels") or [])
        if at is None or at < now - window or not {"INBOX", "UNREAD"} <= labels:
            continue
        if labels & set(BULK_LABELS):
            bulk += 1
            continue
        sender = payload.get("from") or {}
        unread.append({"from": sender.get("name") or sender.get("address"), "subject": payload.get("subject"),
                       "snippet": (payload.get("snippet") or "")[:80], "at": at.isoformat(),
                       "important": "IMPORTANT" in labels or "STARRED" in labels})
    unread.sort(key=lambda m: m["at"], reverse=True)
    unread.sort(key=lambda m: m["important"], reverse=True)  # stable: newest first within each
    no_reply = []
    for payload, occurred_at in thread_rows:
        at = _parse(payload.get("last_at") or occurred_at)
        if not payload.get("last_from_me") or at is None or not (now - NO_REPLY_WINDOW <= at <= now - NO_REPLY_AFTER):
            continue
        to = payload.get("to") or {}
        no_reply.append({"to": to.get("name") or to.get("address"), "subject": payload.get("subject"),
                         "last_at": at.isoformat()})
    no_reply.sort(key=lambda t: t["last_at"])
    notices = mail_notices(extract_rows, now)
    confirms = mail_confirms(extract_rows, now)  # never truncated: each one needs the user
    return {"status": "ok" if (unread or no_reply or notices or confirms) else "empty",
            "notices": notices[:NOTICES_LISTED], "confirm": confirms,
            "unread": unread[:MAIL_LISTED], "unread_more": max(0, len(unread) - MAIL_LISTED),
            "bulk_unread": bulk, "no_reply": no_reply[:NO_REPLY_LISTED],
            "no_reply_more": max(0, len(no_reply) - NO_REPLY_LISTED), "gaps": []}


def drive_section(file_rows, now, window=DRIVE_WINDOW):
    if file_rows is None:
        return _section_from_error("drive rows unreadable")
    if not file_rows:
        return {"status": "unknown", "items": [], "gaps": ["drive: nothing in Core yet"]}
    items = []
    for payload, occurred_at in file_rows:
        changed = _parse(payload.get("modified_at") or occurred_at)
        shared = _parse(payload.get("shared_with_me_at"))
        by_other = changed is not None and changed >= now - window and not payload.get("modified_by_me")
        newly_shared = shared is not None and shared >= now - window
        if not (by_other or newly_shared):
            continue
        items.append({"name": payload.get("name"), "link": payload.get("link"),
                      "by": payload.get("modified_by"), "at": (changed or shared).isoformat(),
                      "newly_shared": newly_shared})
    items.sort(key=lambda f: f["at"], reverse=True)
    return {"status": "ok" if items else "empty", "items": items[:DRIVE_LISTED],
            "more": max(0, len(items) - DRIVE_LISTED), "gaps": []}


RECONCILE_FIELDS = ("item_kind", "item_id", "assessment", "reason", "evidence_refs")


def reconcile_section(assessments, coverage, receipts=None):
    """Projection of reconcile_assess.assess_mail output. matched is only a proposal;
    the user is told something was closed for them only from reconcile_mail receipts."""
    if assessments is None:
        return _section_from_error("reconcile assessments unavailable")
    coverage = coverage or {}
    gaps = []
    if not coverage:
        gaps.append("no mailbox coverage supplied")
    rows = []
    for account in sorted(coverage, key=str):
        entry = coverage[account] or {}
        rows.append({"account": account, "watermark": entry.get("watermark"),
                     "observed_at": entry.get("observed_at"), "complete": entry.get("complete") is True,
                     "error": entry.get("error"), "last_success": entry.get("last_success")})
        if entry.get("error"):
            gaps.append("%s: mailbox read failed (%s)" % (account, entry["error"]))
        elif entry.get("complete") is not True:
            gaps.append("%s: mailbox coverage incomplete" % account)
    listed = {name: [{f: a.get(f) for f in RECONCILE_FIELDS} for a in assessments if a.get("assessment") == name]
              for name in ("matched", "suspected", "unresolved")}
    counts = {name: sum(1 for a in assessments if a.get("assessment") == name)
              for name in ("matched", "suspected", "checked_no_evidence", "unresolved")}
    receipts = receipts or {}
    closed = {"completed": list(receipts.get("completed") or []), "received": list(receipts.get("received") or [])}
    status = "unknown" if gaps else ("ok" if listed["suspected"] or listed["unresolved"] or listed["matched"]
                                     or closed["completed"] or closed["received"] else "empty")
    return {"status": status, "counts": counts, "matched_proposed": listed["matched"],
            "suspected": listed["suspected"], "unresolved": listed["unresolved"],
            "closed_by_receipt": closed, "coverage": rows, "gaps": gaps}


def get_brief(now, moodle_rows, attendance_response, overview_response, cost_response, ledger_ever_used=True,
              task_groups=None, waiting_groups=None, schedule=None, actions=None, google_rows=None,
              reconcile=None, canonical_inputs=None, last_notified_revision=None, section_overrides=None):
    today = now.astimezone(LOCAL_TZ).date()
    system = system_section(overview_response)
    sections = {
        "schedule": schedule_section(schedule),
        "tasks": tasks_section(task_groups),
        "waiting": waiting_section(waiting_groups),
        "actions": actions_section(actions),
        "attendance": attendance_section(attendance_response, today),
        "deadlines": (deadlines_section(moodle_rows, now, system.get("moodle_color")) if canonical_inputs is None
                      else {"status":"empty","overdue":[],"due_soon":[],"gaps":[],
                            "authority":"canonical_tasks"}),
        "system": system,
        "ai_cost": cost_section(cost_response, ledger_ever_used),
    }
    if canonical_inputs is not None:
        pending = canonical_inputs['pending_interpretations']
        sections['interpretation'] = {'status':'unknown' if canonical_inputs['gaps'] else 'empty',
            'pending_count':len(pending),'pending':pending,
            'source_freshness':canonical_inputs['source_freshness'],'gaps':canonical_inputs['gaps']}
        sections['mail'] = {'status':'unknown' if any(p['source']=='gmail' for p in pending) else 'empty',
                           'authority':'canonical_tasks_waiting_events','gaps':[]}
        if google_rows is not None:
            sections['drive'] = drive_section(google_rows.get('file'), now)
    if google_rows is not None and canonical_inputs is None:  # legacy compatibility only
        sections["mail"] = mail_section(google_rows.get("email"), google_rows.get("sent_thread"), now,
                                        extract_rows=google_rows.get("email_extract"))
        sections["drive"] = drive_section(google_rows.get("file"), now)
    if reconcile is not None and canonical_inputs is None:  # legacy compatibility only
        sections["reconcile"] = reconcile_section(reconcile.get("assessments"), reconcile.get("coverage"),
                                                  reconcile.get("receipts"))
    if canonical_inputs is None:
        sections['interpretation'] = {'status':'unknown','pending_count':None,
                                     'gaps':['canonical interpretation coverage not wired']}
    if section_overrides:
        sections.update(section_overrides)
    gaps = []
    for name, section in sections.items():
        if section["status"] == "unavailable":
            gaps.append("%s: unavailable (%s)" % (name, section.get("error")))
        gaps += ["%s: %s" % (name, g) for g in section.get("gaps") or []]
    data = {"date": today.isoformat(), "weekday": WEEKDAYS[today.weekday()], "timezone": "+08:00",
            **sections}
    pending = (len(sections["deadlines"].get("overdue") or []) + len(sections["deadlines"].get("due_soon") or [])
               + len(sections["tasks"].get("overdue") or []) + len(sections["tasks"].get("today") or []))
    revision=brief_revision(data,canonical_inputs)
    data['revision']=revision
    data['notification']=notification_state(revision,last_notified_revision)
    if canonical_inputs is not None:
        pending += len(canonical_inputs['pending_interpretations'])
    return make_tool_response("get_brief", "unknown" if gaps else "ok", now.isoformat(), data=data,
                              coverage_gaps=gaps, pending_count=pending)
