"""Lark cards for Share Intake. The adapter renders them (Hermes does not own Card JSON).

1. download card   first, as soon as the Markdown exists: filename, size, link, expiry
2. proposals card  what the analyzer found, with 确认 / 调整 / 忽略 buttons
3. result card     replaces the proposals card in place once something was decided

The button card uses the same card shape as Hermes's own approval cards, whose clicks
reach Hermes as `/card button {value}`. Every card also says the same thing can be
answered in plain text, so nothing depends on the click path alone.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

LOCAL_TZ = timezone(timedelta(hours=8))
SHOWN = 5  # proposals listed on the card; the rest are counted
TYPE_WORDS = {"context_update": "近况更新", "task": "任务", "waiting": "在等", "event": "日程", "ignore": "不记录"}


def _md(text):
    return (text or "").replace("[", "［").replace("]", "］").replace("\n", " ")


def _card(title, template, markdown, actions=None):
    elements = [{"tag": "markdown", "content": markdown}]
    if actions:
        elements.append({"tag": "action", "actions": actions})
    return {"config": {"wide_screen_mode": True, "update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": title}, "template": template},
            "elements": elements}


def _button(label, kind, value):
    return {"tag": "button", "text": {"tag": "plain_text", "content": label}, "type": kind, "value": value}


def _size(n):
    return "%d KB" % max(1, round(n / 1024)) if n >= 1024 else "%d B" % n


def download_card(meta, url, exp):
    until = datetime.fromtimestamp(exp, LOCAL_TZ).strftime("%H:%M")
    body = "**%s**\n%s\n\n[下载 Markdown](%s)\n\n<font color='grey'>下载链接 1 小时后失效（%s 前有效）。</font>" % (
        _md(meta["display_filename"]), _size(meta["size_bytes"]), url, until)
    return _card("📄 已转换为 Markdown", "blue", body)


def _line(n, p):
    extra = ""
    if p["type"] == "task" and p.get("due"):
        extra = "，截止 %s" % p["due"][:16].replace("T", " ")
    elif p["type"] == "event" and p.get("starts_at"):
        extra = "，%s" % p["starts_at"][:16].replace("T", " ")
    elif p["type"] == "waiting" and p.get("counterparty"):
        extra = "，等 %s" % _md(p["counterparty"])
    return "%d. **%s**\n　%s%s" % (n, _md(p["title"]), TYPE_WORDS[p["type"]], extra)


def proposals_card(pset):
    proposals = pset["proposals"]
    chosen = [p for p in proposals if p["recommended"]]
    others = [p for p in proposals if not p["recommended"]]
    numbered = {p["proposal_id"]: i for i, p in enumerate(chosen + others, 1)}
    value = {"share_intake": "", "snapshot_id": pset["snapshot_id"], "proposal_set_hash": pset["proposal_set_hash"]}
    if not proposals:
        return _card("🧠 我看完了", "grey", "我没发现需要进入日程、待办或近况档案的明确事项。")

    parts, shown = [], 0
    if chosen:
        lines = []
        for p in chosen[:SHOWN]:
            lines.append(_line(numbered[p["proposal_id"]], p))
        shown = len(lines)
        parts.append("建议加入 %d 项：\n%s" % (len(chosen), "\n".join(lines)))
    else:
        parts.append("没有我建议直接加入的事项。")
    room = max(0, SHOWN - shown)
    if others and room:
        lines = []
        for p in others[:room]:
            why = "仍属于讨论" if p["type"] != "event" or p["applicable"] else "没有明确时间"
            lines.append("%d. %s　<font color='grey'>%s</font>" % (numbered[p["proposal_id"]], _md(p["title"]), why))
        parts.append("另外发现 %d 项，我没有选中：\n%s" % (len(others), "\n".join(lines)))
    hidden = len(proposals) - min(len(proposals), SHOWN) + pset.get("dropped_count", 0)
    if hidden:
        parts.append("<font color='grey'>另有 %d 项低优先级候选。</font>" % hidden)
    if pset.get("analysis_truncated"):
        parts.append("<font color='grey'>对话太长，我只看了前面一部分。</font>")
    parts.append("<font color='grey'>也可以直接回复「确认」「忽略」，或说想改哪几项（比如「只加 1 和 3」）。</font>")

    actions = []
    if chosen:
        actions.append(_button("确认加入 %d 项" % len(chosen), "primary",
                               dict(value, share_intake="apply", proposal_ids=[p["proposal_id"] for p in chosen])))
    actions += [_button("调整", "default", dict(value, share_intake="adjust")),
                _button("忽略", "default", dict(value, share_intake="ignore"))]
    return _card("🧠 我看完了", "indigo", "\n\n".join(parts), actions)


def analysis_failed_card():
    return _card("🧠 内容判断失败", "orange",
                 "Markdown 已经生成（见上一张卡片）。\n\n内容判断这一步失败了，所以我没有生成任何待办或近况建议。")


OUTCOME_WORDS = {"context_update": "已更新近况", "task": "已加入任务", "waiting": "已记为在等", "event": "已加入日程"}


def result_card(results):
    """results: [{title, type, outcome: created|duplicate|failed, detail}]"""
    done = [r for r in results if r["outcome"] in ("created", "duplicate")]
    failed = [r for r in results if r["outcome"] == "failed"]
    lines = []
    for r in results:
        if r["outcome"] == "created":
            lines.append("✓ %s\n　%s" % (_md(r["title"]), OUTCOME_WORDS[r["type"]]))
        elif r["outcome"] == "duplicate":
            lines.append("✓ %s\n　之前已经加入过，没有重复创建" % _md(r["title"]))
        else:
            lines.append("✗ %s\n　没有写入：%s" % (_md(r["title"]), _md(r["detail"])))
    if failed and done:
        title, template = "已处理 %d 项，%d 项失败" % (len(results), len(failed)), "orange"
    elif failed:
        title, template = "没有写入", "red"
    else:
        title, template = "已加入 %d 项" % len(done), "green"
    return _card(title, template, "\n".join(lines))


def dismissed_card():
    return _card("已忽略", "grey", "这次分享里的内容都没有记录。")
