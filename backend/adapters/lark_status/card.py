"""Render a status snapshot as Lark Card JSON 2.0.

Two cards:
  current card       functional view first (schedule on top), engineering view in a
                     collapsed panel, both from the same snapshot; update_multi so it can
                     be updated in place.
  notification card  the colour transitions that triggered a push.

Times are shown in DISPLAY_TZ. The footer separates Core's snapshot time from the time
this card was rendered, and every row separates check time from data time.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

DISPLAY_TZ = timezone(timedelta(hours=8))
MAX_CARD_BYTES = 30 * 1024  # Lark limit for card content on send and update
DOTS = {"green": "🟢", "yellow": "🟡", "red": "🔴", "grey": "⚪"}
HEADER_TEMPLATE = {"green": "green", "yellow": "yellow", "red": "red", "grey": "grey"}
OVERALL_WORDS = {"green": "正常", "yellow": "注意", "red": "故障", "grey": "未知"}


def _dt(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def _clock(ts):
    value = _dt(ts)
    return value.astimezone(DISPLAY_TZ).strftime("%m-%d %H:%M") if value else "—"


def ago(ts, now):
    """Human relative time; shared with the brief card."""
    value = _dt(ts)
    if value is None:
        return "无记录"
    seconds = max(0, (now - value).total_seconds())
    if seconds < 90:
        return "刚刚"
    if seconds < 3600:
        return "%d 分钟前" % round(seconds / 60)
    if seconds < 48 * 3600:
        return "%d 小时前" % round(seconds / 3600)
    return "%d 天前" % round(seconds / 86400)


# Preserve complete evidence links when shortening display text. The full card is
# measured with the same serialization as LarkClient, including JSON escaping.
_LINK = re.compile(r"\[[^\]\n]*\]\(https?://[^\s)]+\)|https?://[^\s<>)\]]+")


def _shorten(value, limit):
    text = str(value)
    if limit is None or len(text) <= limit:
        return text
    marker = "…（内容已截断）"
    links = []
    for match in _LINK.finditer(text):
        link = match.group()
        if link not in links and len("\n".join(links + [link])) <= limit // 2:
            links.append(link)
    suffix = marker + ("\n" + "\n".join(links) if links else "")
    end = max(0, limit - len(suffix))
    for match in _LINK.finditer(text):
        if match.start() < end < match.end():
            end = match.start()
            break
    return text[:end] + suffix


def _fit_card(build):
    card = build(None)
    limit = 4096
    while len(json.dumps(card, ensure_ascii=False).encode("utf-8")) > MAX_CARD_BYTES:
        if limit < 64:
            raise ValueError("status card exceeds serialized UTF-8 budget")
        card = build(limit)
        limit //= 2
    return card


def _row(item, now, with_data_time=True, limit=None):
    head = "%s **%s**　%s" % (DOTS.get(item["color"], "⚪"), _shorten(item["label"], limit), _shorten(item["state"], limit))
    detail = []
    if item["lifecycle"] != "planned":
        detail.append("检查 %s" % ago(item.get("checked_at"), now))
        if with_data_time:
            detail.append("新数据 %s" % ago(item.get("data_updated_at"), now))
    if item.get("reason"):
        detail.append(_shorten(item["reason"], limit))
    return head + ("\n<font color='grey'>%s</font>" % " · ".join(detail) if detail else "")


def _engineering_markdown(snapshot, now, limit=None, detail_limit=None):
    lines = ["**来源组件**"]
    lines += [_row(i, now, with_data_time=False, limit=detail_limit) for i in snapshot["source_components"]] or ["无"]
    lines += ["", "**基础组件**"]
    lines += [_row(i, now, with_data_time=False, limit=detail_limit) for i in snapshot["infra"]] or ["无"]
    tools = snapshot["tools"]
    if tools:
        up = [n for n, ok in sorted(tools.items()) if ok]
        down = [n for n, ok in sorted(tools.items()) if not ok]
        lines += ["", "**命名工具** 可用 %d / %d" % (len(up), len(tools))]
        if down:
            lines.append("<font color='red'>不可用：%s</font>" % _shorten("、".join(down), detail_limit))
    if snapshot["coverage_gaps"]:
        lines += ["", "**覆盖缺口**"] + ["- %s" % _shorten(g, detail_limit) for g in snapshot["coverage_gaps"]]
    if limit is not None and len(lines) > limit:
        lines = lines[:limit] + ["…（工程明细过长，已截断）"]
    return "\n".join(lines)


def _footer(snapshot, now):
    return "<font color='grey'>Core 快照 %s · 卡片生成 %s</font>" % (
        _clock(snapshot.get("as_of")), now.astimezone(DISPLAY_TZ).strftime("%m-%d %H:%M"))


def render_current(snapshot, now):
    color = snapshot["parent_color"] if snapshot["available"] else "grey"
    overall = OVERALL_WORDS[color] if snapshot["available"] else "无法读取"

    def build(limit):
        if snapshot["available"]:
            body = ["\n".join(_row(i, now, limit=limit) for i in snapshot["functional"])]
            if snapshot["pending_count"]:
                body.append("待处理 **%d** 项" % snapshot["pending_count"])
        else:
            body = ["🔴 **无法读取系统状态**\n<font color='grey'>%s</font>\n"
                    "下面的状态都不可信，直到 Core 恢复。" %
                    _shorten(snapshot.get("error") or "unknown", limit)]
        elements = [{"tag": "markdown", "content": text} for text in body]
        if snapshot["available"]:
            elements.append({
                "tag": "collapsible_panel", "expanded": False,
                "header": {"title": {"tag": "markdown", "content": "**工程视图**"}},
                "elements": [{"tag": "markdown", "content":
                              _engineering_markdown(snapshot, now,
                                  limit=max(1, limit // 128) if limit is not None else None,
                                  detail_limit=limit)}],
            })
        elements += [{"tag": "hr"}, {"tag": "markdown", "content": _footer(snapshot, now)}]
        return {
            "schema": "2.0",
            "config": {"update_multi": True, "summary": {"content": "系统状态：%s" % overall}},
            "header": {"title": {"tag": "plain_text", "content": "秘书系统状态"},
                       "subtitle": {"tag": "plain_text", "content": "整体：%s" % overall},
                       "template": HEADER_TEMPLATE[color]},
            "body": {"elements": elements},
        }

    return _fit_card(build)


def render_notification(transitions, snapshot, now):
    worst = max((t["to"] for t in transitions), key=lambda c: {"green": 0, "grey": 0, "yellow": 1, "red": 2}[c])
    recovered = all(t["kind"] == "recovered" for t in transitions)
    color = "green" if recovered else worst
    title = "已恢复" if recovered else "状态变差"

    def build(limit):
        lines = []
        for t in transitions:
            line = "%s **%s**　%s → %s" % (DOTS[t["to"]], _shorten(t["label"], limit),
                                          OVERALL_WORDS.get(t["from"], "未知"), OVERALL_WORDS.get(t["to"], "未知"))
            if t.get("reason"):
                line += "\n<font color='grey'>%s</font>" % _shorten(t["reason"], limit)
            lines.append(line)
        return {
            "schema": "2.0",
            "config": {"summary": {"content": _shorten("%s：%s" %
                       (title, "、".join(t["label"] for t in transitions)), limit)}},
            "header": {"title": {"tag": "plain_text", "content": title}, "template": HEADER_TEMPLATE[color]},
            "body": {"elements": [{"tag": "markdown", "content": "\n".join(lines)},
                                  {"tag": "hr"}, {"tag": "markdown", "content": _footer(snapshot, now)}]},
        }

    return _fit_card(build)
