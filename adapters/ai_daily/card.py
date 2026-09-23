"""The 橘鸦AI早报 issue as a Lark card (JSON 2.0).

The user follows five model families. Stories about them come first, each with its
linked title and the publisher's own summary; everything else sits in a collapsed panel,
titles only. Nothing is rewritten or ranked beyond that split; the full issue is one link
away.
"""
from __future__ import annotations

import re

MAX_SUMMARY = 400  # summaries run 40-320 characters; this only guards a runaway one

# family -> words naming it: a model or its maker. The title decides; the summary is read
# only when the title names none of them, and then only its first sentence, where the
# subject is -- later sentences compare with other models ("优于 DeepSeek-OCR").
FOCUS = {
    "Grok": ("grok", "xai"),
    "Claude": ("claude", "anthropic"),
    "GPT": ("gpt", "chatgpt", "openai", "codex", "sam altman"),
    "DeepSeek": ("deepseek", "深度求索"),
    "Gemini": ("gemini", "gemma", "google", "谷歌", "deepmind"),
}


def _mentions(text, word):
    # latin words need word boundaries ("xai" must not match "spacexai"'s neighbours by
    # accident, "gpt" must not match inside another token); CJK has no such boundaries
    if word.isascii():
        return re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(word), text) is not None
    return word in text


def _named(text):
    return [name for name, words in FOCUS.items() if any(_mentions(text, w) for w in words)]


def families(item):
    found = _named((item.get("title") or "").lower())
    if found:
        return found
    first = re.split(r"[。；！？]", (item.get("summary") or "").lower(), maxsplit=1)[0]
    return _named(first)


def _md_text(text):
    # brackets would break [title](url); keep the words, drop the markup meaning
    return (text or "").replace("[", "［").replace("]", "］").replace("\n", " ")


def _item(item):
    title = "**%s**" % _md_text(item["title"])
    if item.get("url"):
        title = "[%s](%s)" % (title, item["url"])
    summary = _md_text(item.get("summary"))
    if len(summary) > MAX_SUMMARY:
        summary = summary[:MAX_SUMMARY].rstrip() + "…"
    return title + ("\n<font color='grey'>%s</font>" % summary if summary else "")


def _other_line(item):
    title = _md_text(item["title"])
    return "- [%s](%s)" % (title, item["url"]) if item.get("url") else "- " + title


def render_issue(issue, test=False):
    title = "AI 早报 · %s" % issue["date"]
    if test:
        title = "【测试】" + title
    count = sum(len(s["items"]) for s in issue["sections"])
    focus, others = [], []
    for section in issue["sections"]:
        for item in section["items"]:
            names = families(item)
            (focus if names else others).append((section["name"], item, names))

    if not count:
        elements = [{"tag": "markdown", "content": "这期的目录没能解析出来（网页结构可能变了），请直接看全文。"}]
    else:
        elements = [{"tag": "markdown", "content": "### 你关注的"}]
        if focus:
            elements += [{"tag": "markdown", "content": "%s\n<font color='grey'>%s · %s</font>" % (
                _item(item), "、".join(names), _md_text(section))} for section, item, names in focus]
        else:
            elements.append({"tag": "markdown", "content": "今天没有 Grok、Claude、GPT、DeepSeek、Gemini 的消息。"})
        if others:
            lines = []
            for section in issue["sections"]:
                rest = [item for name, item, _ in others if name == section["name"]]
                if rest:
                    lines.append("**%s**\n%s" % (_md_text(section["name"]), "\n".join(map(_other_line, rest))))
            elements.append({"tag": "collapsible_panel", "expanded": False,
                             "header": {"title": {"tag": "markdown", "content": "**其他 %d 条**" % len(others)}},
                             "elements": [{"tag": "markdown", "content": "\n\n".join(lines)}]})
    footer = "[阅读全文](%s)　<font color='grey'>来源：橘鸦AI早报 · 共 %d 条</font>" % (issue["link"], count)
    elements += [{"tag": "hr"}, {"tag": "markdown", "content": footer}]
    header = {"title": {"tag": "plain_text", "content": title},
              "template": ("indigo" if focus else "grey") if count else "orange"}
    if count:
        header["subtitle"] = {"tag": "plain_text", "content": "关注 %d 条 · 其他 %d 条" % (len(focus), len(others))}
    # the chat-list preview shows the lead story you follow rather than repeating the date
    preview = focus[0][1]["title"] if focus else title
    return {"schema": "2.0", "config": {"summary": {"content": preview}}, "header": header,
            "body": {"elements": elements}}
