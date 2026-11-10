"""Context registry: one confirmed row per host-bound owner/scope/subject.

Row versions fence subject writes; context event IDs track scope revisions.
Legacy calls use legacy/shared. Host binding never comes from model args.

"CUHK exchange application: submitted", "phone: iPhone 16 Pro sold". Only a confirmed
one-line summary is stored; the conversation it came from is not. upsert_context creates
or replaces the summary for a subject_key; close_context marks it historical. Each write
can carry a request_key. Matching upsert replays return already_recorded; contradictory
or unprovable replays return idempotency_conflict without changing state.

Commands run inside Core's single-writer transaction (Store.command) and return receipts
shaped like the task ones: {"applied": bool, "reason": str|None, "context": {...}}.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from .tasks import TaskInputError, due_instant, parse_due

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
    fields = ("context_id", "command", "summary", "lifecycle", "version", "request_digest")
    row = conn.execute("SELECT %s FROM context_events WHERE request_key = ? AND owner_ref = ? AND scope = ?" %
                       ", ".join(fields),
                       (request_key, owner_ref, scope)).fetchone()
    if row is None:
        return None
    event = dict(zip(fields, row))
    event["context"] = _row(conn, event["context_id"])
    return event


def request_digest(operation, args, *, owner_ref, scope):
    """SHA-256 of the complete normalized request, excluding its replay key.

    Wire contract: sorted compact ASCII JSON, UTF-8, lowercase hex SHA-256.
    Omitted and explicit defaults/nulls normalize alike. CAS and host binding
    are part of identity. Only this commitment is persisted, so withdrawal
    does not retain a second plaintext copy of forgotten content.
    """
    _binding(args, owner_ref, scope)
    if operation not in COMMANDS:
        raise TaskInputError("unknown_context_operation")
    payload = {"subject_key": _subject_key(args)}
    if operation == "upsert_context":
        payload.update(
            summary=" ".join(str(args.get("summary") or "").split()),
            domain=args.get("domain") or None,
            lifecycle=_choice(args, "lifecycle", tuple(v for v in LIFECYCLES if v != "withdrawn"), "active"),
            importance=_choice(args, "importance", IMPORTANCE, "medium"),
            valid_until=parse_due(args.get("valid_until"))[0],
            source=args.get("source") or "hermes", source_ref=args.get("source_ref") or None)
    normalized = {"operation": operation, "payload": payload,
                  "expected_version": args.get("expected_version"),
                  "expected_scope_revision": args.get("expected_scope_revision"),
                  "owner_ref": owner_ref, "scope": scope}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("utf-8")).hexdigest()


def replay_status(conn, idempotency_key, payload_digest, *, owner_ref, scope):
    """Host-bound durable lookup; old events without a commitment fail closed.

    A withdrawn subject cannot acknowledge an old create/correct/close as a
    successful replay. The withdrawal request itself remains replayable.
    """
    _binding({}, owner_ref, scope)
    event = _replayed(conn, idempotency_key, owner_ref, scope)
    if event is None:
        return {"state": "unknown"}
    matches = event["request_digest"] is not None and event["request_digest"] == payload_digest
    if event["context"]["lifecycle"] == "withdrawn" and event["command"] != "withdraw":
        matches = False
    return {"state": "recorded" if matches else "conflict"}


def replay_context(conn, operation, args, *, owner_ref, scope):
    """Return a no-effect replay/withdrawal receipt before revision or row CAS."""
    item = _by_subject(conn, _subject_key(args), owner_ref, scope)
    if operation != "withdraw_context" and item is not None and item["lifecycle"] == "withdrawn":
        return {"applied": False, "reason": "withdrawn", "context": item}
    event = _replayed(conn, args.get("request_key"), owner_ref, scope)
    if event is None:
        return None
    digest = request_digest(operation, args, owner_ref=owner_ref, scope=scope)
    matches = event["request_digest"] is not None and event["request_digest"] == digest
    return {"applied": False, "reason": "already_recorded" if matches else "idempotency_conflict",
            "context": event["context"]}


def _log(conn, item, command, args, now, operation):
    conn.execute("INSERT INTO context_events (context_id, command, summary, lifecycle, request_key, version, at, owner_ref, scope, request_digest) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (item["context_id"], command, item["summary"], item["lifecycle"], args.get("request_key") or None,
                  item["version"], _utc(now), item["owner_ref"], item["scope"],
                  request_digest(operation, args, owner_ref=item["owner_ref"], scope=item["scope"])))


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
    replayed = replay_context(conn, "upsert_context", args, owner_ref=owner_ref, scope=scope)
    if replayed is not None:
        return replayed
    importance = _choice(args, "importance", IMPORTANCE, "medium")
    valid_until, _ = parse_due(args.get("valid_until"))
    stamp = _utc(now)
    item = _by_subject(conn, subject_key, owner_ref, scope)
    if item is None:
        if args.get('expected_version') is not None and args['expected_version'] != 0:
            return {"applied": False, "reason": "version_conflict", "context": None}
        context_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO context_items (context_id, subject_key, domain, summary, lifecycle, importance, "
            "valid_until, source, source_ref, version, created_at, updated_at, owner_ref, scope) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
            (context_id, subject_key, args.get("domain") or None, summary, lifecycle, importance, valid_until,
             args.get("source") or "hermes", args.get("source_ref") or None, stamp, stamp, owner_ref, scope))
        item = _row(conn, context_id)
        _log(conn, item, "create", args, now, "upsert_context")
        return {"applied": True, "reason": None, "context": item}
    expected = args.get("expected_version")
    if expected is not None and int(expected) != item["version"]:
        return {"applied": False, "reason": "version_conflict", "context": item}
    if item["lifecycle"] == "historical" and expected is None:
        return {"applied": False, "reason": "closed", "context": item}
    domain = args.get("domain") or item["domain"]
    source = args.get("source") or "hermes"
    source_ref = args.get("source_ref") or None
    if (item["summary"], item["lifecycle"], item["importance"], item["valid_until"],
            item["domain"], item["source"], item["source_ref"]) == \
            (summary, lifecycle, importance, valid_until, domain, source, source_ref):
        return {"applied": False, "reason": "unchanged", "context": item}
    conn.execute(
        "UPDATE context_items SET domain = COALESCE(?, domain), summary = ?, lifecycle = ?, importance = ?, "
        "valid_until = ?, source = ?, source_ref = ?, version = ?, updated_at = ? "
        "WHERE context_id = ? AND version = ?",
        (domain, summary, lifecycle, importance, valid_until, source,
         source_ref, item["version"] + 1, stamp, item["context_id"], item["version"]))
    item = _row(conn, item["context_id"])
    _log(conn, item, "update", args, now, "upsert_context")
    return {"applied": True, "reason": None, "context": item}


def close_context(conn, args, now, *, owner_ref="legacy", scope="shared"):
    """The subject is no longer current: kept as historical, not deleted."""
    _binding(args, owner_ref, scope)
    item = _by_subject(conn, _subject_key(args), owner_ref, scope)
    if item is None:
        return {"applied": False, "reason": "not_found", "context": None}
    if item["lifecycle"] == "withdrawn":
        return {"applied": False, "reason": "withdrawn", "context": item}
    replayed = replay_context(conn, "close_context", args, owner_ref=owner_ref, scope=scope)
    if replayed is not None:
        return replayed
    expected = args.get("expected_version")
    if expected is not None and int(expected) != item["version"]:
        return {"applied": False, "reason": "version_conflict", "context": item}
    if item["lifecycle"] == "historical":
        return {"applied": False, "reason": "already_closed", "context": item}
    conn.execute("UPDATE context_items SET lifecycle = 'historical', version = ?, updated_at = ? "
                 "WHERE context_id = ? AND version = ?",
                 (item["version"] + 1, _utc(now), item["context_id"], item["version"]))
    item = _row(conn, item["context_id"])
    _log(conn, item, "close", args, now, "close_context")
    return {"applied": True, "reason": None, "context": item}


def withdraw_context(conn, args, now, *, owner_ref="legacy", scope="shared"):
    """Forget content permanently, retaining only the scoped revision/replay tombstone."""
    _binding(args, owner_ref, scope)
    item = _by_subject(conn, _subject_key(args), owner_ref, scope)
    expected = args.get("expected_version")
    replayed = replay_context(conn, "withdraw_context", args, owner_ref=owner_ref, scope=scope)
    if replayed is not None:
        return replayed
    if expected is None:
        raise TaskInputError("expected_version_required")
    if item is None:
        return {"applied": False, "reason": "not_found", "context": None}
    if type(expected) is not int or expected < 1:
        raise TaskInputError("expected_version must be a positive integer")
    if expected != item["version"]:
        return {"applied": False, "reason": "version_conflict", "context": item}
    if item["lifecycle"] == "withdrawn":
        return {"applied": False, "reason": "withdrawn", "context": item}
    conn.execute("UPDATE context_items SET lifecycle='withdrawn', summary='[withdrawn]', "
                 "domain=NULL, source_ref=NULL, valid_until=NULL, version=version+1, updated_at=? "
                 "WHERE context_id=? AND version=?",
                 (_utc(now), item["context_id"], expected))
    conn.execute("UPDATE context_events SET summary='[withdrawn]' WHERE context_id=?", (item["context_id"],))
    item = _row(conn, item["context_id"])
    _log(conn, item, "withdraw", args, now, "withdraw_context")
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


def get_memory_snapshot(conn, *, owner_ref, scope, now=None):
    """Host-bound read: active facts and content-free withdrawal metadata.

    One SELECT keeps the event revision and rows in the same SQLite snapshot,
    including when invoked on a read-only connection outside a transaction.
    """
    _binding({}, owner_ref, scope)
    now = now or datetime.now(timezone.utc)
    rows = conn.execute(
        "SELECT revision.scope_revision, %s FROM "
        "(SELECT COALESCE(MAX(id), 0) AS scope_revision FROM context_events "
        "WHERE owner_ref=? AND scope=?) AS revision "
        "LEFT JOIN context_items AS item ON item.owner_ref=? AND item.scope=? "
        "AND item.lifecycle != 'historical' ORDER BY item.subject_key" %
        ", ".join("item." + field for field in FIELDS),
        (owner_ref, scope, owner_ref, scope)).fetchall()
    facts, tombstones = [], []
    for row in rows:
        item = dict(zip(FIELDS, row[1:]))
        if item['context_id'] is None:
            continue
        if item['lifecycle'] == 'withdrawn':
            tombstones.append({field: item[field] for field in ('subject_key', 'version', 'updated_at')})
        else:
            valid_until, kind = parse_due(item['valid_until'])
            if valid_until is None or due_instant(valid_until, kind) > now:
                facts.append(item)
    return dict(owner_ref=owner_ref, scope=scope, scope_revision=str(rows[0][0]),
                facts=facts, tombstones=tombstones)


__all__ = ["COMMANDS", "close_context", "withdraw_context", "get_context", "get_memory_snapshot",
           "upsert_context", "request_digest", "replay_status", "LIFECYCLES", "IMPORTANCE"]
