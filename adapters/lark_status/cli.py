"""`python -m adapters.lark_status`: one status-card refresh, or with --brief the daily brief.

Default is a dry run: fetch the snapshot (or read --fixture), print the cards and the
transitions that would be pushed, touch neither Lark nor the state file. Only --send
talks to Lark, and it needs every setting below.

Environment:
  ASSISTHUB_CORE_SOCKET            Core socket (get_system_overview)
  ASSISTHUB_LARK_STATUS_CHAT_ID    the private chat that receives the cards (--send)
  ASSISTHUB_LARK_STATUS_STATE      adapter state file (--send)
  FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_DOMAIN
                                   the existing Lark app (same names Hermes uses);
                                   FEISHU_DOMAIN defaults to lark. Never printed.

Exit codes: 0 ok (including delivery-unknown, which the next run retries); 1 a delivery
was rejected; 2 bad configuration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import brief, card, views
from .lark import LarkClient, LarkRejected, LarkUnknown
from .state import StateStore, detect_transitions, is_older


def _uuid(*parts):
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def fetch_snapshot(core, now):
    try:
        return views.build_snapshot(core.tool("get_system_overview"), now=now)
    except (CoreUnavailable, CoreError) as exc:
        return views.build_snapshot(None, error="Core 不可达：%s" % type(exc).__name__, now=now)


def plan(snapshot, notified, now):
    transitions, colours = detect_transitions(notified, views.notifiable_items(snapshot))
    current = card.render_current(snapshot, now)
    notification = card.render_notification(transitions, snapshot, now) if transitions else None
    return current, notification, transitions, colours


def _record(state, now, kind, outcome, message_id=None, detail=None, as_of=None):
    state["deliveries"].append({"at": now.isoformat(), "kind": kind, "outcome": outcome,
                                "message_id": message_id, "detail": detail, "snapshot_as_of": as_of})


def _deliver_current(state, lark, chat_id, current_card, as_of, now):
    """Update the current card in place; send one only when there is none or Lark says the
    old one can no longer be updated. Returns 'ok', 'unknown' or 'rejected'."""
    ref = state["current"]
    if ref:
        try:
            lark.update_card(ref["message_id"], current_card)
            _record(state, now, "current_update", "ok", ref["message_id"], as_of=as_of)
            return "ok"
        except LarkUnknown as exc:
            _record(state, now, "current_update", "unknown", ref["message_id"], str(exc), as_of)
            return "unknown"
        except LarkRejected as exc:
            _record(state, now, "current_update", "rejected", ref["message_id"], str(exc), as_of)
            if not exc.replaceable:
                return "rejected"
    kind = "current_replace" if ref else "current_send"
    try:
        message_id = lark.send_card(chat_id, current_card, _uuid(kind, chat_id, as_of or ""))
    except LarkUnknown as exc:
        _record(state, now, kind, "unknown", None, str(exc), as_of)
        return "unknown"
    except LarkRejected as exc:
        _record(state, now, kind, "rejected", None, str(exc), as_of)
        return "rejected"
    state["current"] = {"message_id": message_id, "sent_at": now.isoformat()}
    _record(state, now, kind, "ok", message_id, as_of=as_of)
    return "ok"


def _deliver_notification(state, lark, chat_id, pending, now):
    try:
        message_id = lark.send_card(chat_id, pending["card"], pending["uuid"])
    except LarkUnknown as exc:
        _record(state, now, "notify", "unknown", None, str(exc), pending["as_of"])
        return "unknown"
    except LarkRejected as exc:
        _record(state, now, "notify", "rejected", None, str(exc), pending["as_of"])
        return "rejected"
    _record(state, now, "notify", "ok", message_id, as_of=pending["as_of"])
    return "ok"


def run_once(core, lark, store, chat_id, now=None):
    """One serialized refresh. Returns a summary dict (no card bodies, no secrets)."""
    now = now or datetime.now(timezone.utc)
    with store.locked():
        state = store.load()
        snapshot = fetch_snapshot(core, now)
        if snapshot["available"] and is_older(snapshot["as_of"], state["last_as_of"]):
            return {"action": "stale_skipped", "as_of": snapshot["as_of"], "last_as_of": state["last_as_of"]}

        current_card, notification, transitions, colours = plan(snapshot, state["notified"], now)
        summary = {"as_of": snapshot["as_of"], "available": snapshot["available"],
                   "transitions": [(t["key"], t["from"], t["to"]) for t in transitions]}

        summary["current"] = _deliver_current(state, lark, chat_id, current_card, snapshot["as_of"], now)
        if summary["current"] == "ok" and snapshot["available"]:
            state["last_as_of"] = snapshot["as_of"]

        # a notification whose delivery was unknown is retried first with the same uuid,
        # so Lark's one-hour dedupe keeps it from arriving twice
        pending = state["pending_notification"]
        if pending is None and notification is not None:
            pending = {"uuid": _uuid("notify", chat_id, snapshot["as_of"] or "",
                                     json.dumps(summary["transitions"])),
                       "card": notification, "as_of": snapshot["as_of"], "colours": colours}
        if pending is not None:
            summary["notification"] = _deliver_notification(state, lark, chat_id, pending, now)
            state["pending_notification"] = pending if summary["notification"] == "unknown" else None
            if summary["notification"] == "ok":
                state["notified"] = dict(state["notified"] or {}, **pending["colours"])
        elif state["notified"] is None or not transitions:
            state["notified"] = dict(state["notified"] or {}, **colours)
        store.save(state)
        return summary


MAX_BRIEF_RECORDS = 14


def fetch_brief(core):
    try:
        return core.tool("get_brief")
    except (CoreUnavailable, CoreError):
        return None


def run_brief(core, lark, store, chat_id, now=None, test=False):
    """Send the day's brief once per local date. A delivery-unknown send is retried with
    the same uuid (Lark delivers it at most once); a --test send never counts as the day's."""
    now = now or datetime.now(timezone.utc)
    date = now.astimezone(brief.LOCAL_TZ).date().isoformat()
    with store.locked():
        state = store.load()
        briefs = state.setdefault("briefs", {})
        record = briefs.get(date)
        if not test:
            if record and record["outcome"] == "ok":
                return {"brief": "already_sent", "date": date}
            if not brief.in_send_window(now):
                if not record:
                    briefs[date] = {"outcome": "missed_window", "at": now.isoformat(), "uuid": None}
                    store.save(state)
                return {"brief": "outside_window", "date": date}
        uuid = (record or {}).get("uuid") if record and record["outcome"] == "unknown" else None
        uuid = uuid or _uuid("brief-test" if test else "brief", chat_id, now.isoformat() if test else date)
        response = fetch_brief(core)
        card_ = brief.render_brief(response, now, test=test)
        kind = "brief_test" if test else "brief"
        try:
            message_id, outcome, detail = lark.send_card(chat_id, card_, uuid), "ok", None
        except LarkUnknown as exc:
            message_id, outcome, detail = None, "unknown", str(exc)
        except LarkRejected as exc:
            message_id, outcome, detail = None, "rejected", str(exc)
        _record(state, now, kind, outcome, message_id, detail, (response or {}).get("as_of"))
        if not test:
            briefs[date] = {"outcome": outcome, "at": now.isoformat(), "uuid": uuid, "message_id": message_id}
            for old in sorted(briefs)[:-MAX_BRIEF_RECORDS]:
                del briefs[old]
        store.save(state)
        return {"brief": outcome, "date": date, "test": test,
                "core": "ok" if response and response.get("status") != "unavailable" else "unavailable"}


def _dry_run(snapshot, now, notified=None):
    current_card, notification, transitions, _ = plan(snapshot, notified, now)
    return {"current_card": current_card, "notification_card": notification,
            "transitions": transitions, "snapshot": snapshot}


def main(argv=None, env=None, core=None, lark=None):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="python -m adapters.lark_status")
    parser.add_argument("--send", action="store_true", help="deliver to Lark and update the state file")
    parser.add_argument("--fixture", help="render from a saved tool response (dry run only)")
    parser.add_argument("--brief", action="store_true", help="the daily brief instead of the status card")
    parser.add_argument("--test", action="store_true", help="with --brief --send: a marked test brief, "
                        "sent now and not counted as the day's brief")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    if args.test and not (args.brief and args.send):
        print("--test only applies to --brief --send", file=sys.stderr)
        return 2

    if args.brief and args.fixture:
        with open(args.fixture, encoding="utf-8") as f:
            response = json.load(f)
        at = card._dt(response.get("as_of")) or now
        print(json.dumps(brief.render_brief(response, at), ensure_ascii=False, indent=1))
        return 0

    if args.fixture:
        if args.send:
            print("--fixture is preview only; it cannot be combined with --send", file=sys.stderr)
            return 2
        with open(args.fixture, encoding="utf-8") as f:
            response = json.load(f)
        snapshot = views.build_snapshot(response, now=now)
        # a fixture is a moment in the past: show ages relative to it, not to today
        as_of = card._dt(snapshot["as_of"]) or now
        print(json.dumps(_dry_run(snapshot, as_of), ensure_ascii=False, indent=1))
        return 0

    socket_path = env.get("ASSISTHUB_CORE_SOCKET")
    if core is None and not socket_path:
        print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
        return 2
    core = core or CoreClient(socket_path)
    if args.brief and not args.send:
        print(json.dumps(brief.render_brief(fetch_brief(core), now), ensure_ascii=False, indent=1))
        return 0
    if not args.send:
        print(json.dumps(_dry_run(fetch_snapshot(core, now), now), ensure_ascii=False, indent=1))
        return 0

    required = ("ASSISTHUB_LARK_STATUS_CHAT_ID", "ASSISTHUB_LARK_STATUS_STATE", "FEISHU_APP_ID", "FEISHU_APP_SECRET")
    missing = [name for name in required if not env.get(name)]
    if missing:
        print("missing settings: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    lark = lark or LarkClient(env["FEISHU_APP_ID"], env["FEISHU_APP_SECRET"], env.get("FEISHU_DOMAIN") or "lark")
    store = StateStore(env["ASSISTHUB_LARK_STATUS_STATE"])
    if args.brief:
        summary = run_brief(core, lark, store, env["ASSISTHUB_LARK_STATUS_CHAT_ID"], now, test=args.test)
        print(json.dumps(summary, ensure_ascii=False))
        return 1 if summary.get("brief") == "rejected" else 0
    summary = run_once(core, lark, store, env["ASSISTHUB_LARK_STATUS_CHAT_ID"], now)
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if "rejected" in (summary.get("current"), summary.get("notification")) else 0
