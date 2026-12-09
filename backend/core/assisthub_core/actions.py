"""Staged actions: propose, approve, execute.

Everything that changes something the user would want a say in goes through here:
moving a SEMI_FIXED commitment, drafting a follow-up for a waiting item, and later
external sends. Three separate facts are kept apart:

  staged     a proposal exists, nothing happened
  approved   the user agreed to THIS payload (the approval is bound to its hash, so an
             edited payload needs a new approval)
  done       it was executed and the receipt says what changed

A P2/P3 action needs a real approval (contracts.approval_satisfies); P0/P1 are internal
and execute on request. An action type with no implementation refuses to execute and
stays approved -- it never reports success it cannot prove.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import contracts as c
from .events import EVENT_FIELDS, _parse_instant
from .tasks import TaskInputError

# action_type -> permission level. move_event is the user's own calendar (P1); a
# follow-up leaves the system (P2) and needs an explicit or standing approval.
ACTION_LEVELS = {"move_event": "P1", "followup_draft": "P2"}
DEFAULT_TTL = timedelta(days=7)
FIELDS = ("id", "action_type", "level", "target", "body_hash", "state", "approval_json", "expires_at",
          "created_at", "updated_at", "payload_json", "subject_id", "summary", "receipt_json", "executed_at")


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _row(conn, action_id):
    row = conn.execute("SELECT %s FROM action_requests WHERE id = ?" % ", ".join(FIELDS), (action_id,)).fetchone()
    if row is None:
        return None
    item = dict(zip(FIELDS, row))
    item["payload"] = json.loads(item.pop("payload_json") or "{}")
    item["approval"] = json.loads(item.pop("approval_json") or "null")
    item["receipt"] = json.loads(item.pop("receipt_json") or "null")
    return item


def _action_id(action_type, target, body_hash):
    """Same proposal twice is the same row: staging is idempotent by content."""
    return c.content_hash({"t": action_type, "target": target, "body": body_hash})[7:39]


def stage_action(conn, args, now):
    action_type = args.get("action_type")
    if action_type not in ACTION_LEVELS:
        raise TaskInputError("action_type must be one of %s" % sorted(ACTION_LEVELS))
    payload = args.get("payload")
    if not isinstance(payload, dict) or not payload:
        raise TaskInputError("payload object is required")
    target = str(args.get("target") or "").strip()
    if not target:
        raise TaskInputError("target is required (who or what this acts on)")
    body_hash = c.content_hash(payload)
    action_id = _action_id(action_type, target, body_hash)
    existing = _row(conn, action_id)
    if existing:
        return {"applied": False, "reason": "already_staged", "action": existing}
    stamp = _utc(now)
    conn.execute(
        "INSERT INTO action_requests (id, action_type, level, target, body_hash, state, approval_json, "
        "expires_at, created_at, updated_at, payload_json, subject_id, summary) "
        "VALUES (?, ?, ?, ?, ?, 'staged', NULL, ?, ?, ?, ?, ?, ?)",
        (action_id, action_type, ACTION_LEVELS[action_type], target, body_hash,
         _utc(now + DEFAULT_TTL), stamp, stamp, json.dumps(payload, ensure_ascii=False, sort_keys=True),
         args.get("subject_id") or None, args.get("summary") or None))
    return {"applied": True, "reason": None, "action": _row(conn, action_id)}


def approve_action(conn, args, now):
    action = _row(conn, str(args.get("id") or ""))
    if action is None:
        return {"applied": False, "reason": "not_found", "action": None}
    if action["action_type"] == "secretary_skill_publish":
        return {"applied": False, "reason": "skill_approval_requires_host", "action": action}
    return _approve_staged_action(conn, action, args.get("approval"), now)


def _approve_staged_action(conn, action, approval, now):
    """Internal transition; skill host writes its proof in the same transaction."""
    if action["state"] != "staged":
        return {"applied": False, "reason": "not_staged", "action": action}
    if action["expires_at"] and action["expires_at"] <= _utc(now):
        conn.execute("UPDATE action_requests SET state = 'expired', updated_at = ? WHERE id = ?",
                     (_utc(now), action["id"]))
        return {"applied": False, "reason": "expired", "action": _row(conn, action["id"])}
    approval = approval or {"kind": "explicit"}
    if not c.approval_satisfies(action["level"], approval):
        return {"applied": False, "reason": "approval_insufficient", "action": action}
    approval = dict(approval, binding_hash=action["body_hash"], at=_utc(now))
    conn.execute("UPDATE action_requests SET state = 'approved', approval_json = ?, updated_at = ? WHERE id = ?",
                 (json.dumps(approval, ensure_ascii=False, sort_keys=True), _utc(now), action["id"]))
    return {"applied": True, "reason": None, "action": _row(conn, action["id"])}


def _execute_move_event(conn, action, now):
    payload = action["payload"]
    row = conn.execute("SELECT %s FROM events WHERE event_id = ?" % ", ".join(EVENT_FIELDS),
                       (payload.get("event_id"),)).fetchone()
    if row is None:
        return False, {"reason": "event_not_found"}
    event = dict(zip(EVENT_FIELDS, row))
    new_start, new_end = payload.get("new_starts_at"), payload.get("new_ends_at")
    try:
        start = _parse_instant(new_start, "new_starts_at")
        end = _parse_instant(new_end, "new_ends_at")
        start = start.astimezone(timezone.utc)
        end = end.astimezone(timezone.utc)
    except (TaskInputError, OverflowError):
        return False, {"reason": "invalid_new_times"}
    if start >= end:
        return False, {"reason": "invalid_new_times"}
    new_start, new_end = _utc(start), _utc(end)
    if event["kind"] == "FIXED":
        return False, {"reason": "fixed_events_are_not_moved"}
    if event["status"] == "cancelled":
        return False, {"reason": "event_cancelled"}
    conn.execute("UPDATE events SET starts_at = ?, ends_at = ?, version = ?, updated_at = ? WHERE event_id = ?",
                 (new_start, new_end, event["version"] + 1, _utc(now),
                  event["event_id"]))
    return True, {"event_id": event["event_id"], "from": {"starts_at": event["starts_at"], "ends_at": event["ends_at"]},
                  "to": {"starts_at": new_start, "ends_at": new_end}}


EXECUTORS = {"move_event": _execute_move_event}


def execute_approved_action(conn, args, now):
    action = _row(conn, str(args.get("id") or ""))
    if action is None:
        return {"applied": False, "reason": "not_found", "action": None}
    if action["state"] == "done":
        return {"applied": False, "reason": "already_done", "action": action}
    if action["state"] != "approved":
        return {"applied": False, "reason": "not_approved", "action": action}
    if (action["approval"] or {}).get("binding_hash") != action["body_hash"]:
        return {"applied": False, "reason": "approval_does_not_match_payload", "action": action}
    if action["expires_at"] and action["expires_at"] <= _utc(now):
        conn.execute("UPDATE action_requests SET state = 'expired', updated_at = ? WHERE id = ?",
                     (_utc(now), action["id"]))
        return {"applied": False, "reason": "expired", "action": _row(conn, action["id"])}
    executor = EXECUTORS.get(action["action_type"])
    if executor is None:
        # no send path exists yet: stay approved and say so rather than claim success
        return {"applied": False, "reason": "execution_not_implemented", "action": action}
    ok, receipt = executor(conn, action, now)
    state = "done" if ok else "failed"
    conn.execute("UPDATE action_requests SET state = ?, receipt_json = ?, executed_at = ?, updated_at = ? "
                 "WHERE id = ?", (state, json.dumps(receipt, ensure_ascii=False, sort_keys=True),
                                  _utc(now), _utc(now), action["id"]))
    return {"applied": ok, "reason": None if ok else receipt.get("reason"), "action": _row(conn, action["id"])}


def cancel_action(conn, args, now):
    """Withdraw a proposal or an approval before it runs. A finished action stays as it
    is: cancelling cannot undo something that already happened."""
    action = _row(conn, str(args.get("id") or ""))
    if action is None:
        return {"applied": False, "reason": "not_found", "action": None}
    if action["state"] in ("done", "failed", "expired"):
        return {"applied": False, "reason": "already_%s" % action["state"], "action": action}
    if action["action_type"] == "secretary_skill_publish" and action["state"] in ("executing", "unknown_effect"):
        # P6 claimed an external effect in a prior short transaction. The
        # publisher/readback must resolve it; cancellation cannot erase intent,
        # receipts or locks, nor imply that a running publish was prevented.
        reason = "execution_in_progress" if action["state"] == "executing" else "effect_unknown_use_recovery"
        return {"applied": False, "reason": reason, "action": action}
    receipt = {"reason": args.get("reason") or "cancelled by user", "cancelled_at": _utc(now)}
    conn.execute("UPDATE action_requests SET state = 'expired', receipt_json = ?, updated_at = ? WHERE id = ?",
                 (json.dumps(receipt, ensure_ascii=False, sort_keys=True), _utc(now), action["id"]))
    return {"applied": True, "reason": None, "action": _row(conn, action["id"])}


COMMANDS = {"stage_action": stage_action, "approve_action": approve_action,
            "execute_approved_action": execute_approved_action, "cancel_action": cancel_action}


def get_actions(conn, now, include_closed=False):
    """Staged and approved actions, newest first; expired ones are surfaced as expired."""
    states = ("staged", "approved") if not include_closed else \
        ("staged", "approved", "done", "failed", "expired", "unknown_effect")
    rows = conn.execute(
        "SELECT id FROM action_requests WHERE state IN (%s) ORDER BY created_at DESC"
        % ", ".join("?" * len(states)), states).fetchall()
    items = [_row(conn, r[0]) for r in rows]
    for item in items:
        if item["state"] in ("staged", "approved") and item["expires_at"] and item["expires_at"] <= _utc(now):
            item["state"] = "expired"
    return {"waiting_for_you": [i for i in items if i["state"] == "staged"],
            "approved": [i for i in items if i["state"] == "approved"],
            "other": [i for i in items if i["state"] not in ("staged", "approved")]}

# P6 uses a separate Core-owned two-phase executor: filesystem I/O must not run
# inside Store.command's SQLite transaction. No existing executor behavior changes.
ACTION_LEVELS['secretary_skill_publish'] = 'P2'
