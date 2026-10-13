"""`python -m adapters.ai_daily`: push today's 橘鸦AI早报 to its own Lark bot, once a day.

Default is a dry run: fetch the feed, print the card for the newest issue, touch neither
Lark nor the state file. --send delivers today's issue (UTC+8 date) at most once; the
timer calls it several times in the morning because the publisher's time drifts, and
every call before the issue appears is a quiet no-op.

Environment (--send):
  ASSISTHUB_AI_DAILY_CHAT_ID       the private chat with the AI日报 bot
  ASSISTHUB_AI_DAILY_STATE         adapter state file
  FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_DOMAIN
                                   the AI日报 bot's own Lark app, not the secretary's;
                                   FEISHU_DOMAIN defaults to lark. Never printed.

Exit codes: 0 ok, nothing to do yet, or delivery unknown (the next run retries with the
same uuid); 1 the delivery was rejected; 2 bad configuration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, time, timedelta, timezone

from adapters.lark_status.lark import LarkClient, LarkRejected, LarkUnknown
from adapters.lark_status.state import StateStore

from . import card, feed

LOCAL_TZ = timezone(timedelta(hours=8))
SEND_FROM, SEND_UNTIL = time(9, 30), time(14, 0)  # later than that, it is no longer the morning news
MAX_ISSUE_RECORDS = 14


def _uuid(*parts):
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _record(state, now, kind, outcome, date, message_id=None, detail=None):
    state["deliveries"].append({"at": now.isoformat(), "kind": kind, "outcome": outcome,
                                "date": date, "message_id": message_id, "detail": detail})


def run_daily(fetch_raw, lark, store, chat_id, now=None, test=False):
    """One timer tick. A --test send posts the newest issue now and never counts as the day's."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(LOCAL_TZ)
    date = local.date().isoformat()
    with store.locked():
        state = store.load()
        state.setdefault("deliveries", [])
        days = state.setdefault("issues", {})
        record = days.get(date)
        if not test:
            if record and record["outcome"] == "ok":
                return {"issue": "already_sent", "date": date}
            if not SEND_FROM <= local.time() < SEND_UNTIL:
                return {"issue": "outside_window", "date": date}
        try:
            issues = feed.parse_feed(fetch_raw())
        except feed.FeedUnavailable as exc:
            return {"issue": "feed_unavailable", "date": date, "detail": str(exc)}
        issue = issues[0] if test and issues else next((i for i in issues if i["date"] == date), None)
        if issue is None:
            return {"issue": "not_published_yet", "date": date,
                    "newest": issues[0]["date"] if issues else None}
        target_chats = [c.strip() for c in (chat_id.split(",") if isinstance(chat_id, str) else chat_id) if c.strip()]
        outcomes = []
        message_ids = []
        rendered = card.render_issue(issue, test=test)
        for cid in target_chats:
            u = record.get("uuid") if (record and record.get("outcome") == "unknown") else None
            u = u or _uuid("ai-daily-test" if test else "ai-daily", cid, now.isoformat() if test else date)
            try:
                mid = lark.send_card(cid, rendered, u)
                outcomes.append("ok")
                message_ids.append(mid)
                _record(state, now, "test" if test else "issue", "ok", issue["date"], mid, None)
            except LarkUnknown as exc:
                outcomes.append("unknown")
                _record(state, now, "test" if test else "issue", "unknown", issue["date"], None, str(exc))
            except LarkRejected as exc:
                outcomes.append("rejected")
                _record(state, now, "test" if test else "issue", "rejected", issue["date"], None, str(exc))

        final_outcome = "ok" if "ok" in outcomes else ("unknown" if "unknown" in outcomes else "rejected")
        primary_msg_id = message_ids[0] if message_ids else None
        if not test:
            days[date] = {"outcome": final_outcome, "at": now.isoformat(),
                          "uuid": _uuid("ai-daily", target_chats[0] if target_chats else "", date),
                          "message_id": primary_msg_id}
            for old in sorted(days)[:-MAX_ISSUE_RECORDS]:
                del days[old]
        store.save(state)
        return {"issue": final_outcome, "date": issue["date"], "test": test,
                "items": sum(len(s["items"]) for s in issue["sections"])}


def main(argv=None, env=None, fetch_raw=None, lark=None):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="python -m adapters.ai_daily")
    parser.add_argument("--send", action="store_true", help="deliver today's issue and update the state file")
    parser.add_argument("--test", action="store_true", help="with --send: post the newest issue now, marked 【测试】")
    parser.add_argument("--feed-file", help="read the feed from a saved file instead of the network")
    args = parser.parse_args(argv)
    if args.test and not args.send:
        print("--test only applies to --send", file=sys.stderr)
        return 2
    if fetch_raw is None:
        if args.feed_file:
            def fetch_raw():
                with open(args.feed_file, "rb") as f:
                    return f.read()
        else:
            fetch_raw = feed.fetch

    if not args.send:
        try:
            issues = feed.parse_feed(fetch_raw())
        except feed.FeedUnavailable as exc:
            print("feed unavailable: %s" % exc, file=sys.stderr)
            return 0
        print(json.dumps(card.render_issue(issues[0]) if issues else None, ensure_ascii=False, indent=1))
        return 0

    required = ("ASSISTHUB_AI_DAILY_CHAT_ID", "ASSISTHUB_AI_DAILY_STATE", "FEISHU_APP_ID", "FEISHU_APP_SECRET")
    missing = [name for name in required if not env.get(name)]
    if missing:
        print("missing settings: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    lark = lark or LarkClient(env["FEISHU_APP_ID"], env["FEISHU_APP_SECRET"], env.get("FEISHU_DOMAIN") or "lark")
    summary = run_daily(fetch_raw, lark, StateStore(env["ASSISTHUB_AI_DAILY_STATE"]),
                        env["ASSISTHUB_AI_DAILY_CHAT_ID"], test=args.test)
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary.get("issue") == "rejected" else 0
