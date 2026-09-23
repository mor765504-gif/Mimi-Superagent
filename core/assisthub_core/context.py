"""Context registry: the user's current state, one row per subject.

"CUHK exchange application: submitted", "phone: iPhone 16 Pro sold". Only a confirmed
one-line summary is stored; the conversation it came from is not. upsert_context creates
or replaces the summary for a subject_key; close_context marks it historical. Each write
can carry a request_key, and a repeated key is answered with already_recorded instead of
a second change -- that is what makes a double-clicked confirmation harmless.

Commands run inside Core's single-writer transaction (Store.command) and return receipts
shaped like the task ones: {"applied": bool, "reason": str|None, "context": {...}}.
"""
from __future__ import annotations

import uuid
from datetime import timezone

from .tasks import TaskInputError, parse_due

LIFECYCLES = ("stable", "active", "temporary", "historical")
IMPORTANCE = ("high", "medium", "low")
FIELDS = ("context_id", "subject_key", "domain", "summary", "lifecycle", "importance", "valid_until",
          "source", "source_ref", "version", "created_at", "updated_at")
MAX_SUMMARY = 500


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _row(conn, context_id):
    row = conn.execute("SELECT %s FROM context_items WHERE context_id = ?" % ", ".join(FIELDS),
                       (context_id,)).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def _by_subject(conn, subject_key):
    row = conn.execute("SELECT context_id FROM context_items WHERE subject_key = ?", (subject_key,)).fetchone()
    return _row(conn, row[0]) if row else None


def _replayed(conn, request_key):
    """The item a request_key already changed, or None when the key is new."""
    if not request_key:
        return None
    row = conn.execute("SELECT context_id FROM context_events WHERE request_key = ?", (request_key,)).fetchone()
    return _row(conn, row[0]) if row else None


def _log(conn, item, command, request_key, now):
    conn.execute("INSERT INTO context_events (context_id, command, summary, lifecycle, request_key, version, at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (item["context_id"], command, item["summary"], item["lifecycle"], request_key or None,
                  item["version"], _utc(now)))


def _subject_key(args):
    key = str(args.get("subject_key") or "").strip().lower()
    if not key:
        raise TaskInputError("subject_key is required")
    return key


def _choice(args, name, allowed, default):
    value = args.get(name) or default
    if value not in allowed:
        raise TaskInputError("%s must be one of %s" % (name, allowed))
    return value


def upsert_context(conn, args, now):
    subject_key = _subject_key(args)
    summary = " ".join(str(args.get("summary") or "").split())
    if not summary:
        raise TaskInputError("summary is required")
    if len(summary) > MAX_SUMMARY:
        raise TaskInputError("summary is longer than %d characters" % MAX_SUMMARY)
    request_key = args.get("request_key") or None
    replayed = _replayed(conn, request_key)
    if replayed is not None:
        return {"applied": False, "reason": "already_recorded", "context": replayed}
    lifecycle = _choice(args, "lifecycle", LIFECYCLES, "active")
    importance = _choice(args, "importance", IMPORTANCE, "medium")
    valid_until, _ = parse_due(args.get("valid_until"))
    stamp = _utc(now)
    item = _by_subject(conn, subject_key)
    if item is None:
        context_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO context_items (context_id, subject_key, domain, summary, lifecycle, importance, "
            "valid_until, source, source_ref, version, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (context_id, subject_key, args.get("domain") or None, summary, lifecycle, importance, valid_until,
             args.get("source") or "hermes", args.get("source_ref") or None, stamp, stamp))
        item = _row(conn, context_id)
        _log(conn, item, "create", request_key, now)
        return {"applied": True, "reason": None, "context": item}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != item["version"]:
        return {"applied": False, "reason": "version_conflict", "context": item}
    if (item["summary"], item["lifecycle"], item["importance"], item["valid_until"]) == \
            (summary, lifecycle, importance, valid_until):
        return {"applied": False, "reason": "unchanged", "context": item}
    conn.execute(
        "UPDATE context_items SET domain = COALESCE(?, domain), summary = ?, lifecycle = ?, importance = ?, "
        "valid_until = ?, source = ?, source_ref = ?, version = ?, updated_at = ? "
        "WHERE context_id = ? AND version = ?",
        (args.get("domain") or None, summary, lifecycle, importance, valid_until, args.get("source") or "hermes",
         args.get("source_ref") or None, item["version"] + 1, stamp, item["context_id"], item["version"]))
    item = _row(conn, item["context_id"])
    _log(conn, item, "update", request_key, now)
    return {"applied": True, "reason": None, "context": item}


def close_context(conn, args, now):
    """The subject is no longer current: kept as historical, not deleted."""
    item = _by_subject(conn, _subject_key(args))
    if item is None:
        return {"applied": False, "reason": "not_found", "context": None}
    request_key = args.get("request_key") or None
    replayed = _replayed(conn, request_key)
    if replayed is not None:
        return {"applied": False, "reason": "already_recorded", "context": replayed}
    if item["lifecycle"] == "historical":
        return {"applied": False, "reason": "already_closed", "context": item}
    conn.execute("UPDATE context_items SET lifecycle = 'historical', version = ?, updated_at = ? "
                 "WHERE context_id = ? AND version = ?",
                 (item["version"] + 1, _utc(now), item["context_id"], item["version"]))
    item = _row(conn, item["context_id"])
    _log(conn, item, "close", request_key, now)
    return {"applied": True, "reason": None, "context": item}


COMMANDS = {"upsert_context": upsert_context, "close_context": close_context}


def get_context(conn, include_historical=False):
    """Current context, most important first; historical rows only on request."""
    where = "" if include_historical else "WHERE lifecycle != 'historical'"
    rows = [dict(zip(FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM context_items %s" % (", ".join(FIELDS), where))]
    rank = {name: i for i, name in enumerate(IMPORTANCE)}
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    rows.sort(key=lambda r: rank[r["importance"]])
    return rows


__all__ = ["COMMANDS", "close_context", "get_context", "upsert_context", "LIFECYCLES", "IMPORTANCE"]
