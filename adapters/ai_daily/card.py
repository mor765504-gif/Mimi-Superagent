"""The 橘鸦AI早报 issue as a Lark card (JSON 2.0): the overview's headlines, by section, as
the publisher wrote them. Nothing is rewritten or ranked; the full issue is one link away."""
from __future__ import annotations


def _md_text(text):
    # brackets would break [title](url); keep the words, drop the markup meaning
    return (text or "").replace("[", "［").replace("]", "］").replace("\n", " ")


def _line(item):
    title = _md_text(item["title"])
    return "- [%s](%s)" % (title, item["url"]) if item.get("url") else "- " + title


def render_issue(issue, test=False):
    title = "AI 早报 · %s" % issue["date"]
    if test:
        title = "【测试】" + title
    count = sum(len(s["items"]) for s in issue["sections"])
    if count:
        elements = [{"tag": "markdown", "content": "**%s**\n%s" % (_md_text(s["name"]), "\n".join(map(_line, s["items"])))}
                    for s in issue["sections"]]
    else:
        elements = [{"tag": "markdown", "content": "这期的目录没能解析出来（网页结构可能变了），请直接看全文。"}]
    footer = "[阅读全文](%s)　<font color='grey'>来源：橘鸦AI早报 · %d 条</font>" % (issue["link"], count)
    elements += [{"tag": "hr"}, {"tag": "markdown", "content": footer}]
    return {"schema": "2.0", "config": {"summary": {"content": title}},
            "header": {"title": {"tag": "plain_text", "content": title}, "template": "indigo" if count else "orange"},
            "body": {"elements": elements}}
