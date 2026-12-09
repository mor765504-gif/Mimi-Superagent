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

Exit codes: 0 ok, nothing to do yet, or delivery unknown (Lark retries with the same uuid;
WeCom records unknown and does not resend); 1 the delivery was rejected; 2 bad configuration.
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
from adapters.notify.webhook import WecomGroupWebhook

from . import card, feed

LOCAL_TZ = timezone(timedelta(hours=8))
SEND_FROM, SEND_UNTIL = time(9, 30), time(14, 0)  # later than that, it is no longer the morning news
MAX_ISSUE_RECORDS = 14
LARK_DEDUP_SECONDS = 3600


def _uuid(*parts):
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _record(state, now, kind, outcome, date, message_id=None, detail=None):
    state["deliveries"].append({"at": now.isoformat(), "kind": kind, "outcome": outcome,
                                "date": date, "message_id": message_id, "detail": detail})


def render_markdown(issue, test=False):
    """Render the existing issue selection (followed stories with summaries)."""
    title = "AI 早报 · %s" % issue["date"]
    if test:
        title = "【测试】" + title
    focus, others = [], []
    for section in issue["sections"]:
        for item in section["items"]:
            if card.families(item):
                focus.append((section["name"], item))
            else:
                others.append((section["name"], item))
    lines = ["# %s" % title, ""]
    if not focus and not others:
        lines.append("这期的目录没能解析出来（网页结构可能变了），请直接看全文。")
    else:
        lines.append("## 你关注的")
        if focus:
            for section, item in focus:
                lines.append("- [%s](%s) · %s" % (item["title"], item.get("url") or issue["link"], section))
                if item.get("summary"):
                    lines.append("  %s" % item["summary"])
        else:
            lines.append("今天没有 Grok、Claude、GPT、DeepSeek、Gemini 的消息。")
        if others:
            lines.extend(["", "## 其他 %d 条" % len(others)])
            for section, item in others:
                lines.append("- [%s](%s) · %s" % (item["title"], item.get("url") or issue["link"], section))
    lines.extend(["", "---", "[阅读全文](%s) · 来源：橘鸦AI早报" % issue["link"]])
    return "\n".join(lines)


def render_news(issue, test=False):
    """Render stories as WeCom news articles, retaining the issue link as fallback."""
    prefix = "【测试】" if test else ""
    articles = []
    for section in issue["sections"]:
        for item in section["items"]:
            title = prefix + item["title"]
            description = _truncate_utf8(item.get("summary") or section["name"], 512)
            articles.append({"title": _truncate_utf8(title, 128), "description": description,
                             "url": item.get("url") or issue["link"]})
    if not articles:
        articles = [{"title": prefix + "AI 早报 · " + issue["date"],
                     "description": "目录解析失败，请查看全文。", "url": issue["link"]}]
    return articles


def _truncate_utf8(value, limit):
    """Truncate to a UTF-8 byte budget, reserving room for a visible ellipsis."""
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    suffix = "…"
    prefix = encoded[:limit - len(suffix.encode("utf-8"))].decode("utf-8", errors="ignore")
    return prefix + suffix


def run_daily(fetch_raw, lark, store, chat_id, now=None, test=False,
              backend="lark", wecom_format="markdown"):
    """One timer tick. A --test send posts the newest issue now and never counts as the day's."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(LOCAL_TZ)
    date = local.date().isoformat()
    target_chats = (list(dict.fromkeys(c.strip() for c in
                    (chat_id.split(",") if isinstance(chat_id, str) else chat_id) if c.strip()))
                    if backend == "lark" else [None])
    with store.locked():
        state = store.load()
        state.setdefault("deliveries", [])
        days = state.setdefault("issues", {})
        record = days.get(date)
        if not test:
            if record and record["outcome"] == "ok" and (
                    not record.get("targets") or all(record["targets"].get(cid, {}).get("outcome") == "ok"
                                                     for cid in target_chats)):
                return {"issue": "already_sent", "date": date}
            if backend == "wecom_webhook" and record and record["outcome"] == "unknown":
                return {"issue": "unknown", "date": date, "detail": "prior delivery outcome unknown"}
            if not SEND_FROM <= local.time() < SEND_UNTIL:
                return {"issue": "outside_window", "date": date}
        targets = dict(record.get("targets", {})) if record and backend == "lark" else {}
        binding = record.get("binding") if record and backend == "lark" and not test else None
        if not test and backend == "lark" and record and (record.get("outcome") == "unknown"
                or any(t.get("outcome") == "unknown" for t in targets.values())):
            if not targets or binding is None:
                return {"issue": "unknown", "date": date,
                        "detail": "legacy unknown has no original body binding"}
        if binding is not None:
            # send_card serializes with these exact settings. Refuse corrupt or
            # contradictory stored bytes instead of regenerating an old identity.
            try:
                issue = binding["issue"]
                content = binding["content"]
                rendered = json.loads(content)
                if (issue["date"] != date or not isinstance(rendered, dict)
                        or json.dumps(rendered, ensure_ascii=False) != content):
                    raise ValueError("invalid original binding")
            except (KeyError, TypeError, ValueError):
                return {"issue": "unknown", "date": date, "detail": "invalid original body binding"}
        else:
            try:
                issues = feed.parse_feed(fetch_raw())
            except feed.FeedUnavailable as exc:
                return {"issue": "feed_unavailable", "date": date, "detail": str(exc)}
            issue = issues[0] if test and issues else next((i for i in issues if i["date"] == date), None)
            if issue is None:
                return {"issue": "not_published_yet", "date": date,
                        "newest": issues[0]["date"] if issues else None}
            rendered = card.render_issue(issue, test=test) if backend == "lark" else None
            if backend == "lark" and not test:
                binding = {"issue": issue, "content": json.dumps(rendered, ensure_ascii=False)}
        outcomes = []
        message_ids = []
        for cid in target_chats:
            prior = targets.get(cid, {}) if backend == "lark" and not test else {}
            if prior.get("outcome") == "ok":
                outcomes.append("ok")
                continue
            if prior.get("outcome") == "unknown":
                try:
                    age = (now - datetime.fromisoformat(prior["at"])).total_seconds()
                except (KeyError, TypeError, ValueError):
                    age = LARK_DEDUP_SECONDS
                if not prior.get("uuid") or not 0 <= age < LARK_DEDUP_SECONDS:
                    outcomes.append("unknown")
                    continue
            u = prior.get("uuid") or _uuid("ai-daily-test" if test else "ai-daily",
                           cid if cid is not None else "wecom_webhook", now.isoformat() if test else date)
            if backend == "lark" and not test:
                # Checkpoint each target before sending. Retries retain the first
                # uncertain attempt time, including after process interruption.
                targets[cid] = dict(prior, outcome="unknown", uuid=u,
                                    at=prior.get("at", now.isoformat()))
                days[date] = dict(record or {}, outcome="unknown", targets=targets, binding=binding,
                                  at=(record or {}).get("at", now.isoformat()))
                store.save(state)
            mid = None
            try:
                if backend == "lark":
                    mid = lark.send_card(cid, json.loads(binding["content"]) if binding else rendered, u)
                    outcome, detail = "ok", None
                    message_ids.append(mid)
                else:
                    result = (lark.send_news(render_news(issue, test=test)) if wecom_format == "news"
                              else lark.send_markdown(render_markdown(issue, test=test)))
                    outcome, detail = result.outcome, {"http_status": result.http_status,
                                                        "errcode": result.errcode, "errmsg": result.errmsg}
                    mid = None
                outcomes.append(outcome)
                _record(state, now, "test" if test else "issue", outcome, issue["date"], mid, detail)
            except LarkUnknown as exc:
                outcomes.append("unknown")
                _record(state, now, "test" if test else "issue", "unknown", issue["date"], None, str(exc))
            except LarkRejected as exc:
                outcomes.append("rejected")
                _record(state, now, "test" if test else "issue", "rejected", issue["date"], None, str(exc))

            if backend == "lark" and not test:
                if prior.get("outcome") == "unknown" and outcomes[-1] == "rejected":
                    # A rejected retry does not settle the earlier lost response.
                    outcomes[-1] = "unknown"
                targets[cid].update(outcome=outcomes[-1], message_id=mid)
                store.save(state)

        final_outcome = "ok" if outcomes and all(o == "ok" for o in outcomes) else ("unknown" if "unknown" in outcomes else "rejected")
        primary_msg_id = message_ids[0] if message_ids else None
        if not test:
            uuid_target = target_chats[0] if target_chats else ""
            if uuid_target is None:
                uuid_target = "wecom_webhook"
            days[date] = {"outcome": final_outcome, "at": (record or {}).get("at", now.isoformat()),
                          "uuid": (record or {}).get("uuid") or _uuid("ai-daily", uuid_target, date),
                          "message_id": primary_msg_id}
            if backend == "lark":
                days[date]["targets"] = targets
                days[date]["binding"] = binding
            for old in sorted(days)[:-MAX_ISSUE_RECORDS]:
                if (days[old].get("outcome") != "unknown" and not any(
                        target.get("outcome") == "unknown" for target in days[old].get("targets", {}).values())):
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

    backend = env.get("ASSISTHUB_AI_DAILY_BACKEND", "lark")
    if backend not in ("lark", "wecom_webhook"):
        print("ASSISTHUB_AI_DAILY_BACKEND must be lark or wecom_webhook", file=sys.stderr)
        return 2
    wecom_format = env.get("ASSISTHUB_AI_DAILY_WECOM_FORMAT", "markdown")
    if wecom_format not in ("markdown", "news"):
        print("ASSISTHUB_AI_DAILY_WECOM_FORMAT must be markdown or news", file=sys.stderr)
        return 2
    required = (("ASSISTHUB_AI_DAILY_STATE", "ASSISTHUB_WECOM_GROUP_WEBHOOK_URL")
                if backend == "wecom_webhook" else
                ("ASSISTHUB_AI_DAILY_CHAT_ID", "ASSISTHUB_AI_DAILY_STATE", "FEISHU_APP_ID", "FEISHU_APP_SECRET"))
    missing = [name for name in required if not env.get(name)]
    if missing:
        print("missing settings: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    if backend == "lark":
        lark = lark or LarkClient(env["FEISHU_APP_ID"], env["FEISHU_APP_SECRET"], env.get("FEISHU_DOMAIN") or "lark")
        chat_id = env["ASSISTHUB_AI_DAILY_CHAT_ID"]
    else:
        lark = lark or WecomGroupWebhook(env["ASSISTHUB_WECOM_GROUP_WEBHOOK_URL"])
        chat_id = None
    summary = run_daily(fetch_raw, lark, StateStore(env["ASSISTHUB_AI_DAILY_STATE"]),
                        chat_id, test=args.test, backend=backend, wecom_format=wecom_format)
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary.get("issue") == "rejected" else 0
