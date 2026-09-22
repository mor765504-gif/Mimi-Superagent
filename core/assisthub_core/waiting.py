"""Waiting items: what the user is waiting for from someone else.

The distinction the product cares about is kept explicit: "received" is not "done".
An answer can arrive and still leave the matter open (needs_more), and an item is only
closed when the user says it is finished.

Commands run inside Core's single-writer transaction (Store.waiting_command) and return
receipts shaped like the task ones: {"applied": bool, "reason": str|None, "waiting": {...}}.
Follow-up drafting is a separate, approval-controlled step: nothing here sends anything.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from .tasks import LOCAL_TZ, TaskInputError, due_instant, parse_due

OPEN_STATUSES = ("waiting", "needs_more", "received")
CLOSED_STATUSES = ("done", "cancelled")
STATUSES = OPEN_STATUSES + CLOSED_STATUSES
DEDUPE_WINDOW = timedelta(minutes=10)
QUIET_AFTER = timedelta(days=5)  # no movement for this long -> worth a nudge
FIELDS = ("waiting_id", "subject", "counterparty", "channel", "status", "since", "expect_by", "expect_kind",
          "last_event_at", "notes", "origin", "version", "created_at", "updated_at", "closed_at")


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _row(conn, waiting_id):
    row = conn.execute("SELECT %s FROM waiting WHERE waiting_id = ?" % ", ".join(FIELDS), (waiting_id,)).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def _log(conn, waiting_id, command, args, status, version, now):
    conn.execute("INSERT INTO waiting_events (waiting_id, command, args_json, status, version, at) "
                 "VALUES (?, ?, ?, ?, ?, ?)",
                 (waiting_id, command, json.dumps(args, ensure_ascii=False, sort_keys=True), status, version, _utc(now)))


def record_waiting(conn, args, now):
    subject = str(args.get("subject") or "").strip()
    if not subject:
        raise TaskInputError("subject is required")
    expect_by, expect_kind = parse_due(args.get("expect_by"))
    since = args.get("since")
    since = _utc(datetime.fromisoformat(str(since).replace("Z", "+00:00"))) if since else _utc(now)
    request_key = args.get("request_key") or None
    if request_key:
        row = conn.execute("SELECT waiting_id FROM waiting WHERE request_key = ?", (request_key,)).fetchone()
        if row:
            return {"applied": False, "reason": "already_recorded", "waiting": _row(conn, row[0])}
    else:
        row = conn.execute(
            "SELECT waiting_id FROM waiting WHERE status IN ('waiting','needs_more','received') "
            "AND lower(subject) = lower(?) AND created_at >= ?", (subject, _utc(now - DEDUPE_WINDOW))).fetchone()
        if row:
            return {"applied": False, "reason": "duplicate_within_window", "waiting": _row(conn, row[0])}
    waiting_id = uuid.uuid4().hex
    stamp = _utc(now)
    conn.execute(
        "INSERT INTO waiting (waiting_id, subject, counterparty, channel, status, since, expect_by, expect_kind, "
        "last_event_at, notes, origin, request_key, version, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 'waiting', ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
        (waiting_id, subject, args.get("counterparty") or None, args.get("channel") or None, since,
         expect_by, expect_kind, stamp, args.get("notes") or None, args.get("origin") or "hermes",
         request_key, stamp, stamp))
    _log(conn, waiting_id, "record_waiting", args, "waiting", 1, now)
    return {"applied": True, "reason": None, "waiting": _row(conn, waiting_id)}


def update_waiting(conn, args, now):
    """Move an item along: received, needs_more, done, cancelled, or back to waiting.
    Receiving a reply never closes the item by itself."""
    waiting_id = str(args.get("waiting_id") or "")
    if not waiting_id:
        raise TaskInputError("waiting_id is required")
    status = args.get("status")
    if status not in STATUSES:
        raise TaskInputError("status must be one of %s" % (STATUSES,))
    item = _row(conn, waiting_id)
    if item is None:
        return {"applied": False, "reason": "not_found", "waiting": None}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != item["version"]:
        return {"applied": False, "reason": "version_conflict", "waiting": item}
    if item["status"] == status and not args.get("note"):
        return {"applied": False, "reason": "already_in_that_status", "waiting": item}

    stamp = _utc(now)
    version = item["version"] + 1
    notes = item["notes"]
    if args.get("note"):
        notes = "%s\n%s" % (notes, args["note"]) if notes else str(args["note"])
    closed_at = stamp if status in CLOSED_STATUSES else None
    conn.execute(
        "UPDATE waiting SET status = ?, notes = ?, last_event_at = ?, closed_at = ?, version = ?, updated_at = ? "
        "WHERE waiting_id = ? AND version = ?",
        (status, notes, stamp, closed_at, version, stamp, waiting_id, item["version"]))
    _log(conn, waiting_id, "update_waiting", args, status, version, now)
    return {"applied": True, "reason": None, "waiting": _row(conn, waiting_id)}


COMMANDS = {"record_waiting": record_waiting, "update_waiting": update_waiting}


def open_waiting(conn, now):
    """Open items grouped for display.

    overdue     expected by a time that has passed and still not resolved
    quiet       nothing has happened for QUIET_AFTER: a follow-up may be worth drafting
    waiting     everything else still waiting
    needs_more  a reply arrived but something is still missing
    received    a reply arrived and the user has not said whether it settles the matter
    """
    rows = [dict(zip(FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM waiting WHERE status IN ('waiting','needs_more','received')" % ", ".join(FIELDS))]
    groups = {"overdue": [], "quiet": [], "waiting": [], "needs_more": [], "received": []}
    for item in rows:
        expect = due_instant(item["expect_by"], item["expect_kind"])
        if item["status"] == "received":
            groups["received"].append(item)
        elif expect is not None and expect < now and item["status"] in ("waiting", "needs_more"):
            groups["overdue"].append(item)
        elif datetime.fromisoformat(item["last_event_at"]) < now - QUIET_AFTER:
            groups["quiet"].append(item)
        elif item["status"] == "needs_more":
            groups["needs_more"].append(item)
        else:
            groups["waiting"].append(item)
    groups["overdue"].sort(key=lambda i: due_instant(i["expect_by"], i["expect_kind"]))
    for name in ("quiet", "waiting", "needs_more", "received"):
        groups[name].sort(key=lambda i: i["last_event_at"])
    return groups


__all__ = ["COMMANDS", "open_waiting", "record_waiting", "update_waiting", "STATUSES", "LOCAL_TZ"]
