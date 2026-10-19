"""Conservative presentation conversion for Lark brief cards, without mutating them."""
from __future__ import annotations

import re


# Protect literal code, scripts and URLs before recognizing presentation tags.
# This is deliberately not an HTML sanitizer: unknown tags and angle brackets
# are user content. A URL can itself contain e.g. <br> or an encoded tag.
_TOKENS = re.compile(
    r"(?P<literal>"
    r"(?P<fence>`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:(?P=fence)|\Z)"
    r"|(?P<ticks>`+)[^\n]*?(?P=ticks)"
    r"|<script\b[^>]*>[\s\S]*?(?:</script\s*>|\Z)"
    r"|\[[^\]\n]*\]\((?:[^()\n]|\([^()\n]*\))*\)"
    r"|https?://(?:(?!</font\s*>)[^\s])+"
    r")"
    r"|(?P<font><font\s+color\s*=\s*(?:'[^'<>]*'|\"[^\"<>]*\"|[\w#]+)\s*>|</font\s*>)"
    r"|(?P<br><br\s*/?>)",
    re.IGNORECASE,
)
_SECTION = re.compile(r"\A\*\*([^\n]+)\*\*\n+")


def _presentation_text(text):
    return _TOKENS.sub(lambda m: m[0] if m["literal"] is not None else
                       ("\n" if m["br"] is not None else ""), text)


def card_markdown(card):
    """Render visible card nodes with paragraph boundaries and ordinary headings.

    Only traverse the body/legacy elements and known visible container slots;
    config/summary is not a second body. Keep the existing 4000-character cap:
    larger briefs still require a separate delivery-protocol change.
    """
    if not isinstance(card, dict):
        return ""
    blocks = []
    compact_blocks = []

    def visit(node):
        if isinstance(node, list):
            for child in node:
                visit(child)
        elif isinstance(node, dict):
            if node.get("tag") in ("markdown", "plain_text", "lark_md"):
                content = node.get("content")
                if isinstance(content, str) and content.strip():
                    text = _presentation_text(content)
                    compact_blocks.append(text)
                    # Brief section labels occupy their own first line. Inline
                    # bold in the actual body, links and code remain unchanged.
                    text = _SECTION.sub(lambda m: "### " + m[1] + "\n\n", text, count=1)
                    blocks.append(text)
            else:
                for key in ("text", "elements", "columns", "fields"):
                    visit(node.get(key))

    header = card.get("header") or {}
    title = header.get("title") or (card.get("config") or {}).get("summary")
    if isinstance(title, dict):
        title = title.get("content")
    if isinstance(title, str) and title.strip():
        title = _presentation_text(title)
        blocks.append("## " + title)
        compact_blocks.append(title)
    body = card.get("body")
    visit(body.get("elements", []) if isinstance(body, dict) else card.get("elements", []))
    visit(card.get("footer"))
    text = "\n\n".join(blocks)
    if len(text) > 4000:
        # Never lose extra user content just to make room for our headings and
        # paragraph spacing. Oversized content retains the pre-existing cap.
        text = "\n".join(compact_blocks)
    return text[:4000]
