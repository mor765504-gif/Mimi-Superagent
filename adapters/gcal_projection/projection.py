"""Core schedule -> Google Calendar, one reconcile pass.

Google is a projection, never the source of truth, and it is also a place the user
edits by hand. So:

  * Only events this adapter created are touched. Each carries a private
    extendedProperty assisthub_key, and its Google id is derived from that key, so a
    retried insert finds the event instead of duplicating it.
  * Before changing or deleting an event, its current etag is compared with the one
    recorded at the last write. A different etag, or an event that is gone, is drift:
    the user changed it on the phone. Drift is reported and that event is left alone;
    it is never overwritten and never promoted into Core.
  * After every write the response is read back (title, start, end). A mismatch is
    recorded as such, not as success.
  * Past events are history: they are not deleted when they drop out of the window.

Keys: a commitment is "event:<event_id>". A work block is keyed by its content
("block:<task_id>:<start>:<end>") because re-planning replaces block ids every run;
keying by content means an unchanged plan causes no calendar churn.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from .google import GoogleConflict, GoogleNotFound, GoogleRejected, GoogleUnknown

WINDOW_DAYS = 14
HISTORY_KEEP = timedelta(days=30)
MANAGED_NOTE = "由秘书（AssistHub）写入。在这里改动不会同步回秘书，秘书也不会覆盖你的改动。"


def _dt(ts):
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def google_id(key):
    # base32hex alphabet is 0-9a-v: lowercase hex is a valid subset
    return "ah" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:30]


def _body(key, summary, start, end, description):
    return {"id": google_id(key), "summary": summary, "status": "confirmed",
            "start": {"dateTime": _dt(start).astimezone(timezone.utc).isoformat()},
            "end": {"dateTime": _dt(end).astimezone(timezone.utc).isoformat()},
            "description": description,
            "extendedProperties": {"private": {"assisthub_key": key}},
            "reminders": {"useDefault": False, "overrides": []}}


def content_hash(body):
    fields = {k: body[k] for k in ("summary", "start", "end", "description")}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def desired_events(schedule):
    """get_schedule data -> {key: google event body}."""
    wanted = {}
    for e in schedule.get("commitments") or []:
        key = "event:%s" % e["event_id"]
        summary = e["title"] + ("（推断）" if e.get("source") == "timetable" else "")
        notes = "\n".join(x for x in (e.get("notes"), MANAGED_NOTE) if x)
        wanted[key] = _body(key, summary, e["starts_at"], e["ends_at"], notes)
    for b in schedule.get("work_blocks") or []:
        key = "block:%s:%s:%s" % (b["task_id"], b["starts_at"], b["ends_at"])
        summary = "▶ %s%s" % (b["title"], "" if b.get("status") == "confirmed" else "（待确认）")
        notes = "\n".join(x for x in ("秘书安排的工作时间块", b.get("notes"), MANAGED_NOTE) if x)
        wanted[key] = _body(key, summary, b["starts_at"], b["ends_at"], notes)
    return wanted


def readback_ok(sent, got):
    try:
        return (got.get("summary") == sent["summary"] and got.get("status", "confirmed") != "cancelled"
                and _dt(got["start"]["dateTime"]) == _dt(sent["start"]["dateTime"])
                and _dt(got["end"]["dateTime"]) == _dt(sent["end"]["dateTime"]))
    except (KeyError, TypeError, ValueError):
        return False


def plan_ops(state, wanted, now):
    """Pure: what a pass would do, without calling Google."""
    known = state.get("events", {})
    drift = state.get("drift", {})
    ops = []
    for key, body in wanted.items():
        if key in drift:
            ops.append(("skip_drift", key))
        elif key not in known:
            ops.append(("create", key))
        elif known[key]["hash"] != content_hash(body):
            ops.append(("update", key))
    for key, record in known.items():
        if key not in wanted and key not in drift and _dt(record["start"]) > now:
            ops.append(("delete", key))
    return ops


def reconcile(state, wanted, client, now):
    """One pass. Mutates ``state`` and returns a summary of outcomes per op."""
    state.setdefault("events", {})
    state.setdefault("drift", {})
    summary = {"created": 0, "updated": 0, "deleted": 0, "unchanged": 0, "drift": [], "readback_mismatch": [],
               "unknown": [], "rejected": []}
    ops = plan_ops(state, wanted, now)
    summary["unchanged"] = len(wanted) - sum(1 for op, _ in ops if op in ("create", "update", "skip_drift"))

    def remember(key, body, got):
        state["events"][key] = {"google_id": body["id"], "etag": got.get("etag"), "hash": content_hash(body),
                                "start": body["start"]["dateTime"]}

    def drifted(key, kind):
        state["drift"][key] = {"kind": kind, "at": now.isoformat()}
        summary["drift"].append({"key": key, "kind": kind})

    for op, key in ops:
        try:
            if op == "skip_drift":
                continue
            if op == "create":
                body = wanted[key]
                try:
                    got = client.insert(body)
                except GoogleConflict:
                    got = client.get(body["id"])  # a retried insert: adopt only if it is ours
                    if (got.get("extendedProperties", {}).get("private", {}).get("assisthub_key") != key):
                        drifted(key, "id_taken_by_other_event")
                        continue
                    if not readback_ok(body, got):
                        got = client.update(body["id"], body)
                if not readback_ok(body, got):
                    summary["readback_mismatch"].append(key)
                remember(key, body, got)
                summary["created"] += 1
            elif op == "update":
                body, record = wanted[key], state["events"][key]
                try:
                    current = client.get(record["google_id"])
                except GoogleNotFound:
                    current = {"status": "cancelled"}
                if current.get("status") == "cancelled":  # deleted on the phone
                    drifted(key, "deleted_on_google")
                    continue
                if current.get("etag") != record["etag"]:
                    drifted(key, "edited_on_google")
                    continue
                got = client.update(record["google_id"], body)
                if not readback_ok(body, got):
                    summary["readback_mismatch"].append(key)
                remember(key, body, got)
                summary["updated"] += 1
            elif op == "delete":
                record = state["events"][key]
                try:
                    current = client.get(record["google_id"])
                except GoogleNotFound:
                    current = {"status": "cancelled"}
                if current.get("status") == "cancelled":
                    state["events"].pop(key)  # already gone, nothing to protect
                    continue
                if current.get("etag") != record["etag"]:
                    drifted(key, "edited_on_google")
                    continue
                client.delete(record["google_id"])
                state["events"].pop(key)
                summary["deleted"] += 1
        except GoogleUnknown as exc:
            summary["unknown"].append({"key": key, "op": op, "detail": str(exc)})
        except GoogleRejected as exc:
            summary["rejected"].append({"key": key, "op": op, "detail": str(exc)})

    cutoff = now - HISTORY_KEEP
    for key in [k for k, r in state["events"].items() if _dt(r["start"]) < cutoff]:
        state["events"].pop(key)
    return summary
