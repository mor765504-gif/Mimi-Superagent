"""The 橘鸦AI早报 RSS feed (https://daily.juya.uk/rss.xml), parsed into plain issues.

One issue per day, published around 09:45 UTC+8. Each item's ``content:encoded`` holds
the whole issue as HTML: an h2 「概览」 whose h3 sections list one line per story
(``title ↗ #n``), then one h2 per section with an h3 per story and a blockquote summary.
This module keeps both: the overview drives the card, the summaries answer questions.

The parser reads only that structure. When the publisher changes it, ``parse_issue``
returns an issue with no sections instead of guessing, and the card says so.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

FEED_URL = "https://daily.juya.uk/rss.xml"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NUMBER_RE = re.compile(r"#(\d+)")


class FeedUnavailable(Exception):
    pass


def fetch(url=FEED_URL, timeout_s=20.0):
    try:
        with urlopen(Request(url, headers={"User-Agent": "assisthub-ai-daily/1"}), timeout=timeout_s) as resp:
            return resp.read()
    except HTTPError as exc:
        raise FeedUnavailable("http %d" % exc.code) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise FeedUnavailable("network: %s" % type(exc).__name__) from None


class _IssueHTML(HTMLParser):
    """Collects h2/h3 headings, list items and blockquotes with their first link."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []  # (kind, text, first_href)
        self._kind, self._text, self._href, self._depth = None, [], None, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("h2", "h3", "li", "blockquote") and self._kind is None:
            self._kind, self._text, self._href, self._depth = tag, [], None, 0
        elif tag == self._kind:
            self._depth += 1
        if tag == "a" and self._kind and self._href is None:
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag != self._kind:
            return
        if self._depth:
            self._depth -= 1
            return
        text = re.sub(r"\s+", " ", "".join(self._text)).strip()
        self.blocks.append((self._kind, text, self._href))
        self._kind = None

    def handle_data(self, data):
        if self._kind:
            self._text.append(data)


def _number(text):
    match = NUMBER_RE.search(text or "")
    return int(match.group(1)) if match else None


def _clean_title(text):
    return NUMBER_RE.sub("", text or "").replace("↗", "").strip()


def parse_issue(date, link, html):
    """-> {date, link, sections: [{name, items: [{n, title, url, summary}]}]}"""
    parser = _IssueHTML()
    parser.feed(html or "")
    sections, summaries, in_overview, current, last_n = [], {}, False, None, None
    for kind, text, href in parser.blocks:
        if kind == "h2":
            in_overview, current, last_n = text == "概览", None, None
        elif kind == "h3" and in_overview:
            current = {"name": text, "items": []}
            sections.append(current)
        elif kind == "li" and in_overview and current is not None:
            current["items"].append({"n": _number(text), "title": _clean_title(text), "url": href})
        elif kind == "h3":
            last_n = _number(text)
        elif kind == "blockquote" and last_n is not None and last_n not in summaries:
            summaries[last_n] = text
    for section in sections:
        for item in section["items"]:
            item["summary"] = summaries.get(item["n"])
    return {"date": date, "link": link, "sections": [s for s in sections if s["items"]]}


def parse_feed(raw):
    """RSS bytes -> issues, newest first. Items whose title is not a date are skipped."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise FeedUnavailable("unparseable feed: %s" % exc) from None
    issues = []
    for item in root.findall("channel/item"):
        date = (item.findtext("title") or "").strip()
        if not DATE_RE.match(date):
            continue
        issues.append(parse_issue(date, (item.findtext("link") or "").strip(), item.findtext(CONTENT)))
    issues.sort(key=lambda i: i["date"], reverse=True)
    return issues
