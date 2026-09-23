"""The 橘鸦AI早报 issue as a Lark card (JSON 2.0): every story, by section, as the
publisher wrote it -- a linked title and the publisher's own summary underneath. Nothing
is rewritten or ranked; the full issue is one link away."""
from __future__ import annotations

MAX_SUMMARY = 400  # summaries run 40-320 characters; this only guards a runaway one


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


def _section(section):
    return [{"tag": "markdown", "content": "### %s" % _md_text(section["name"])}] + \
        [{"tag": "markdown", "content": _item(item)} for item in section["items"]]


def render_issue(issue, test=False):
    title = "AI 早报 · %s" % issue["date"]
    if test:
        title = "【测试】" + title
    count = sum(len(s["items"]) for s in issue["sections"])
    elements = []
    if count:
        for i, section in enumerate(issue["sections"]):
            if i:
                elements.append({"tag": "hr"})
            elements += _section(section)
    else:
        elements = [{"tag": "markdown", "content": "这期的目录没能解析出来（网页结构可能变了），请直接看全文。"}]
    footer = "[阅读全文](%s)　<font color='grey'>来源：橘鸦AI早报 · %d 条</font>" % (issue["link"], count)
    elements += [{"tag": "hr"}, {"tag": "markdown", "content": footer}]
    header = {"title": {"tag": "plain_text", "content": title}, "template": "indigo" if count else "orange"}
    if count:
        header["subtitle"] = {"tag": "plain_text", "content": "%d 条 · %s" % (
            count, "、".join(s["name"] for s in issue["sections"]))}
    # the chat-list preview shows the lead story rather than repeating the date
    preview = issue["sections"][0]["items"][0]["title"] if count else title
    return {"schema": "2.0", "config": {"summary": {"content": preview}}, "header": header,
            "body": {"elements": elements}}
