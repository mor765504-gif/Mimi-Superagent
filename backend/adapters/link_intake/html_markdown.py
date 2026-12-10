"""Clean-room lxml HTML-to-Markdown serializer for offline link intake.

First-party implementation (MIT). Zero third-party GPL dependencies.
Preserves headings, links, images, lists, blockquotes, fenced code blocks,
inline formatting, and raw literal markers without line wrapping.
"""
from __future__ import annotations

import re
from typing import Any
from lxml import html as dom

_BLOCK_TAGS = frozenset((
    "p", "div", "section", "article", "header", "footer", "aside", "main",
    "figure", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "blockquote", "pre", "hr", "table",
))


def _collapse_inline(text: str) -> str:
    return re.sub(r"[ \t\r\n]+", " ", text)


def _render_children(node: Any, *, in_pre: bool = False, list_indent: int = 0) -> str:
    parts: list[str] = []
    if node.text:
        parts.append(node.text if in_pre else _collapse_inline(node.text))
    for child in node:
        parts.append(_render_node(child, in_pre=in_pre, list_indent=list_indent))
        if child.tail:
            parts.append(child.tail if in_pre else _collapse_inline(child.tail))
    return "".join(parts)


def _render_list(node: Any, *, ordered: bool, list_indent: int) -> str:
    items: list[str] = []
    prefix_pad = "  " * list_indent
    idx = 0
    for child in node:
        tag = child.tag if isinstance(child.tag, str) else ""
        if tag != "li":
            rendered = _render_node(child, list_indent=list_indent).strip()
            if rendered:
                items.append(rendered)
            continue
        idx += 1
        marker = f"{idx}. " if ordered else "- "
        body = _render_children(child, list_indent=list_indent + 1).strip()
        lines = [line for line in body.splitlines() if line.strip() or len(body.splitlines()) == 1]
        if not lines:
            items.append(f"{prefix_pad}{marker}")
        else:
            first = f"{prefix_pad}{marker}{lines[0].strip()}"
            rest = [f"{prefix_pad}  {ln}" if not ln.startswith("  " * (list_indent + 1)) else ln for ln in lines[1:]]
            items.append("\n".join([first, *rest]))
    return "\n\n" + "\n".join(items) + "\n\n" if items else ""


def _render_node(node: Any, *, in_pre: bool = False, list_indent: int = 0) -> str:
    tag = node.tag.lower() if isinstance(node.tag, str) else ""
    if not tag:
        return _render_children(node, in_pre=in_pre, list_indent=list_indent)

    if tag == "pre":
        raw = "".join(node.itertext())
        raw = raw.strip("\r\n")
        return f"\n\n```\n{raw}\n```\n\n"

    if tag == "code":
        text = "".join(node.itertext())
        if in_pre:
            return text
        clean = text.strip()
        return f"`{clean}`" if clean else ""

    if tag == "br":
        return "\n"

    if tag == "hr":
        return "\n\n---\n\n"

    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        level = int(tag[1])
        inner = _render_children(node).strip()
        return f"\n\n{'#' * level} {inner}\n\n" if inner else ""

    if tag == "a":
        href = (node.get("href") or "").strip()
        label = _render_children(node).strip() or href
        return f"[{label}]({href})" if href else label

    if tag == "img":
        src = (node.get("src") or "").strip()
        alt = (node.get("alt") or src).strip()
        return f"![{alt}]({src})" if src else ""

    if tag in ("strong", "b"):
        inner = _render_children(node).strip()
        return f"**{inner}**" if inner else ""

    if tag in ("em", "i"):
        inner = _render_children(node).strip()
        return f"*{inner}*" if inner else ""

    if tag in ("s", "del"):
        inner = _render_children(node).strip()
        return f"~~{inner}~~" if inner else ""

    if tag == "ul":
        return _render_list(node, ordered=False, list_indent=list_indent)

    if tag == "ol":
        return _render_list(node, ordered=True, list_indent=list_indent)

    if tag == "blockquote":
        inner = _render_children(node).strip()
        if not inner:
            return ""
        quoted_lines = [f"> {line}" if line.strip() else ">" for line in inner.splitlines()]
        return "\n\n" + "\n".join(quoted_lines) + "\n\n"

    if tag in _BLOCK_TAGS:
        inner = _render_children(node, list_indent=list_indent).strip()
        return f"\n\n{inner}\n\n" if inner else ""

    return _render_children(node, in_pre=in_pre, list_indent=list_indent)


def html_to_markdown(html_or_tree: str | Any) -> str:
    """Convert an HTML fragment string or lxml Element to clean Markdown."""
    if isinstance(html_or_tree, str):
        if not html_or_tree.strip():
            return ""
        parser = dom.HTMLParser(no_network=True, remove_comments=True)
        root = dom.fragment_fromstring(html_or_tree, create_parent="div", parser=parser)
    else:
        root = html_or_tree
    raw_md = _render_node(root)
    # Normalize blank lines while preserving intentional fenced-code content lines
    lines = raw_md.splitlines()
    out: list[str] = []
    in_fence = False
    blank_run = 0
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            blank_run = 0
            out.append(line.rstrip())
            continue
        if in_fence:
            out.append(line.rstrip())
            continue
        if not stripped:
            blank_run += 1
            if blank_run == 1 and out:
                out.append("")
        else:
            blank_run = 0
            out.append(line.strip() if line.startswith(" ") and not line.startswith("  -") and not line.startswith("  1.") else line.rstrip())
    return "\n".join(out).strip() + ("\n" if out else "")
