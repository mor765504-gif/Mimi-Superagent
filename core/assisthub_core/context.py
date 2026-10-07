"""Context registry: one confirmed row per host-bound owner/scope/subject.

The existing version field is the monotonic revision; legacy calls use
legacy/shared. Host binding never comes from model args.

"CUHK exchange application: submitted", "phone: iPhone 16 Pro sold". Only a confirmed
one-line summary is stored; the conversation it came from is not. upsert_context creates
or replaces the summary for a subject_key; close_context marks it historical. Each write
can carry a request_key. Matching upsert replays return already_recorded; contradictory
or unprovable replays return idempotency_conflict without changing state.

Commands run inside Core's single-writer transaction (Store.command) and return receipts
shaped like the task ones: {"applied": bool, "reason": str|None, "context": {...}}.
"""
from __future__ import annotations

import uuid
from datetime import timezone

from .tasks import TaskInputError, parse_due

LIFECYCLES = ("stable", "active", "temporary", "historical", "withdrawn")
IMPORTANCE = ("high", "medium", "low")
FIELDS = ("context_id", "subject_key", "domain", "summary", "lifecycle", "importance", "valid_until",
          "source", "source_ref", "version", "created_at", "updated_at", "owner_ref", "scope")
MAX_SUMMARY = 500


def _binding(args, owner_ref, scope):
    if {'owner_ref', 'scope'} & set(args):
        raise TaskInputError("host_bound_context")
    if any(not isinstance(value, str) or not value.strip() for value in (owner_ref, scope)):
        raise TaskInputError("context_binding_required")


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _row(conn, context_id):
    row = conn.execute("SELECT %s FROM context_items WHERE context_id = ?" % ", ".join(FIELDS),
                       (context_id,)).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def _by_subject(conn, subject_key, owner_ref, scope):
    row = conn.execute("SELECT context_id FROM context_items WHERE subject_key = ? AND owner_ref = ? AND scope = ?",
                       (subject_key, owner_ref, scope)).fetchone()
    return _row(conn, row[0]) if row else None


def _replayed(conn, request_key, owner_ref, scope):
    """Original durable event plus the current item, or None when the key is new."""
    if not request_key:
        return None
    fields = ("context_id", "command", "summary", "lifecycle", "version")
    row = conn.execute("SELECT %s FROM context_events WHERE request_key = ? AND owner_ref = ? AND scope = ?" %
                       ", ".join(fields),
                       (request_key, owner_ref, scope)).fetchone()
    if row is None:
        return None
    event = dict(zip(fields, row))
    event["context"] = _row(conn, event["context_id"])
    return event


def _log(conn, item, command, request_key, now):
    conn.execute("INSERT INTO context_events (context_id, command, summary, lifecycle, request_key, version, at, owner_ref, scope) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (item["context_id"], command, item["summary"], item["lifecycle"], request_key or None,
                  item["version"], _utc(now), item["owner_ref"], item["scope"]))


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


def upsert_context(conn, args, now, *, owner_ref="legacy", scope="shared"):
    _binding(args, owner_ref, scope)
    subject_key = _subject_key(args)
    item = _by_subject(conn, subject_key, owner_ref, scope)
    # Terminal withdrawal wins even over a replayed request or stale revision.
    if item is not None and item["lifecycle"] == "withdrawn":
        return {"applied": False, "reason": "withdrawn", "context": item}
    summary = " ".join(str(args.get("summary") or "").split())
    if not summary:
        raise TaskInputError("summary is required")
    if len(summary) > MAX_SUMMARY:
        raise TaskInputError("summary is longer than %d characters" % MAX_SUMMARY)
    lifecycle = _choice(args, "lifecycle", tuple(v for v in LIFECYCLES if v != "withdrawn"), "active")
    request_key = args.get("request_key") or None
    replayed = _replayed(conn, request_key, owner_ref, scope)
    if replayed is not None:
        # The current row may have changed since this event; it cannot prove the
        # original payload. Events omit these optional fields, so non-default
        # values (including hermes:mimi_memory source) cannot be safely replayed.
        unrepresented = (args.get("domain") or args.get("valid_until") or args.get("source_ref") or
                         (args.get("importance") or "medium") != "medium" or
                         (args.get("source") or "hermes") != "hermes")
        matches = (replayed["command"] in ("create", "update") and
                   replayed["context"]["subject_key"] == subject_key and
                   (replayed["summary"], replayed["lifecycle"]) == (summary, lifecycle) and
                   not unrepresented)
        return {"applied": False, "reason": "already_recorded" if matches else "idempotency_conflict",
                "context": replayed["context"]}
    importance = _choice(args, "importance", IMPORTANCE, "medium")
    valid_until, _ = parse_due(args.get("valid_until"))
    stamp = _utc(now)
    item = _by_subject(conn, subject_key, owner_ref, scope)
    if item is None:
        context_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO context_items (context_id, subject_key, domain, summary, lifecycle, importance, "
            "valid_until, source, source_ref, version, created_at, updated_at, owner_ref, scope) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
            (context_id, subject_key, args.get("domain") or None, summary, lifecycle, importance, valid_until,
             args.get("source") or "hermes", args.get("source_ref") or None, stamp, stamp, owner_ref, scope))
        item = _row(conn, context_id)
        _log(conn, item, "create", request_key, now)
        return {"applied": True, "reason": None, "context": item}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != item["version"]:
        return {"applied": False, "reason": "version_conflict", "context": item}
    if item["lifecycle"] == "historical" and expected is None:
        return {"applied": False, "reason": "closed", "context": item}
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


def close_context(conn, args, now, *, owner_ref="legacy", scope="shared"):
    """The subject is no longer current: kept as historical, not deleted."""
    _binding(args, owner_ref, scope)
    item = _by_subject(conn, _subject_key(args), owner_ref, scope)
    if item is None:
        return {"applied": False, "reason": "not_found", "context": None}
    if item["lifecycle"] == "withdrawn":
        return {"applied": False, "reason": "withdrawn", "context": item}
    request_key = args.get("request_key") or None
    replayed = _replayed(conn, request_key, owner_ref, scope)
    if replayed is not None:
        matches = replayed["command"] == "close" and replayed["context_id"] == item["context_id"]
        return {"applied": False, "reason": "already_recorded" if matches else "idempotency_conflict",
                "context": replayed["context"]}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != item["version"]:
        return {"applied": False, "reason": "version_conflict", "context": item}
    if item["lifecycle"] == "historical":
        return {"applied": False, "reason": "already_closed", "context": item}
    conn.execute("UPDATE context_items SET lifecycle = 'historical', version = ?, updated_at = ? "
                 "WHERE context_id = ? AND version = ?",
                 (item["version"] + 1, _utc(now), item["context_id"], item["version"]))
    item = _row(conn, item["context_id"])
    _log(conn, item, "close", request_key, now)
    return {"applied": True, "reason": None, "context": item}


def withdraw_context(conn, args, now, *, owner_ref="legacy", scope="shared"):
    """Forget content permanently, retaining only the scoped revision/replay tombstone."""
    _binding(args, owner_ref, scope)
    item = _by_subject(conn, _subject_key(args), owner_ref, scope)
    if item is None:
        return {"applied": False, "reason": "not_found", "context": None}
    request_key = args.get("request_key") or None
    replayed = _replayed(conn, request_key, owner_ref, scope)
    if replayed is not None:
        matches = replayed["command"] == "withdraw" and replayed["context_id"] == item["context_id"]
        return {"applied": False, "reason": "already_recorded" if matches else "idempotency_conflict",
                "context": replayed["context"]}
    if item["lifecycle"] == "withdrawn":
        return {"applied": False, "reason": "withdrawn", "context": item}
    conn.execute("UPDATE context_items SET lifecycle='withdrawn', summary='[withdrawn]', "
                 "domain=NULL, source_ref=NULL, valid_until=NULL, version=version+1, updated_at=? "
                 "WHERE context_id=? AND version=?",
                 (_utc(now), item["context_id"], item["version"]))
    conn.execute("UPDATE context_events SET summary='[withdrawn]' WHERE context_id=?", (item["context_id"],))
    item = _row(conn, item["context_id"])
    _log(conn, item, "withdraw", request_key, now)
    return {"applied": True, "reason": None, "context": item}


COMMANDS = {"upsert_context": upsert_context, "close_context": close_context,
            "withdraw_context": withdraw_context}


def get_context(conn, include_historical=False, *, owner_ref="legacy", scope="shared"):
    """Current context, most important first; historical rows only on request."""
    _binding({}, owner_ref, scope)
    where = "WHERE owner_ref = ? AND scope = ? AND lifecycle != 'withdrawn'"
    if not include_historical:
        where += " AND lifecycle != 'historical'"
    rows = [dict(zip(FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM context_items %s" % (", ".join(FIELDS), where), (owner_ref, scope))]
    rank = {name: i for i, name in enumerate(IMPORTANCE)}
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    rows.sort(key=lambda r: rank[r["importance"]])
    return rows


__all__ = ["COMMANDS", "close_context", "withdraw_context", "get_context", "upsert_context", "LIFECYCLES", "IMPORTANCE"]
