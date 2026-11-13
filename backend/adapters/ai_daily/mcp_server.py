"""MCP stdio server for the AI日报 Hermes profile: read and search 橘鸦AI早报.

The feed carries the last ~10 issues with a summary per story, which is what the bot
answers from. Read-only: it fetches one public URL and never touches Core or Lark.
Same framing as core's mcp_server (newline-delimited JSON-RPC 2.0), stdlib only.

Test/offline seam: ASSISTHUB_AI_DAILY_FEED_FILE reads a saved feed instead of the network.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from . import feed

PROTOCOL_VERSION = "2025-03-26"
LOCAL_TZ = timezone(timedelta(hours=8))
CACHE_S = 600
MAX_HITS = 20

TOOL_SPECS = [
    {"name": "get_ai_daily", "description": "One issue of 橘鸦AI早报 (a Chinese daily AI news digest, published "
     "around 09:45 UTC+8): every story with its section, source link and the publisher's summary. date is "
     "YYYY-MM-DD; omit it for the newest issue. Only the last ~10 days are available.",
     "inputSchema": {"type": "object", "properties": {"date": {"type": ["string", "null"]}},
                     "additionalProperties": False}},
    {"name": "search_ai_daily", "description": "Find stories in the last ~10 issues whose title or summary "
     "contains every word of query (case-insensitive), newest first, with date, section, link and summary.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}},
                     "required": ["query"], "additionalProperties": False}},
]


class Source:
    def __init__(self, fetch_raw, clock=time.monotonic):
        self._fetch_raw, self._clock = fetch_raw, clock
        self._issues, self._at = None, 0.0

    def issues(self):
        if self._issues is None or self._clock() - self._at > CACHE_S:
            self._issues, self._at = feed.parse_feed(self._fetch_raw()), self._clock()
        return self._issues


def _available(issues):
    return [i["date"] for i in issues]


def get_ai_daily(source, date=None):
    issues = source.issues()
    if not issues:
        return {"status": "empty", "issue": None}
    if not date:
        return {"status": "ok", "issue": issues[0],
                "note": None if issues[0]["date"] == datetime.now(LOCAL_TZ).date().isoformat()
                else "today's issue is not out yet; this is the newest one"}
    issue = next((i for i in issues if i["date"] == date), None)
    if issue is None:
        return {"status": "not_found", "issue": None, "available_dates": _available(issues)}
    return {"status": "ok", "issue": issue}


def search_ai_daily(source, query):
    words = [w.lower() for w in (query or "").split()]
    if not words:
        return {"status": "bad_request", "error": "query is empty", "hits": []}
    issues, hits = source.issues(), []
    for issue in issues:
        for section in issue["sections"]:
            for item in section["items"]:
                text = ("%s %s" % (item["title"], item.get("summary") or "")).lower()
                if all(w in text for w in words):
                    hits.append(dict(item, date=issue["date"], section=section["name"]))
    return {"status": "ok" if hits else "empty", "hits": hits[:MAX_HITS],
            "more": max(0, len(hits) - MAX_HITS), "searched_dates": _available(issues)}


def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle_message(msg, source):
    if not isinstance(msg, dict):
        return _error(None, -32600, "invalid request")
    if "id" not in msg:
        return None
    msg_id, method, params = msg.get("id"), msg.get("method"), msg.get("params", {})
    if not isinstance(method, str):
        return _error(msg_id, -32600, "method must be a string")
    if not isinstance(params, dict):
        return _error(msg_id, -32602, "params must be an object")
    if method == "initialize":
        return _result(msg_id, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                                "serverInfo": {"name": "ai-daily", "version": "0.1"}})
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOL_SPECS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if not isinstance(args, dict):
            return _error(msg_id, -32602, "arguments must be an object")
        if name not in ("get_ai_daily", "search_ai_daily"):
            return _error(msg_id, -32602, "unknown tool %r" % (name,))
        if name == "get_ai_daily":
            valid = not (set(args) - {"date"}) and (args.get("date") is None or isinstance(args["date"], str))
        else:
            valid = set(args) == {"query"} and isinstance(args["query"], str)
        if not valid:
            return _error(msg_id, -32602, "invalid tool arguments")
        try:
            if name == "get_ai_daily":
                response = get_ai_daily(source, args.get("date"))
            else:
                response = search_ai_daily(source, args.get("query"))
        except feed.FeedUnavailable as exc:
            # unreadable is not "no news": say so, never answer as if empty
            response = {"status": "unavailable", "error": "feed unreadable: %s" % exc}
            return _result(msg_id, {"content": [{"type": "text", "text": json.dumps(response, ensure_ascii=False)}],
                                    "isError": True})
        return _result(msg_id, {"content": [{"type": "text", "text": json.dumps(response, ensure_ascii=False)}],
                                "isError": False})
    return _error(msg_id, -32601, "method not found: %s" % method)


def serve(source, in_stream=None, out_stream=None):
    in_stream = in_stream if in_stream is not None else sys.stdin
    out_stream = out_stream if out_stream is not None else sys.stdout
    for line in in_stream:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            response = _error(None, -32700, "parse error")
        else:
            response = handle_message(msg, source)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()


def main():
    path = os.environ.get("ASSISTHUB_AI_DAILY_FEED_FILE")
    if path:
        def fetch_raw():
            with open(path, "rb") as f:
                return f.read()
    else:
        fetch_raw = feed.fetch
    serve(Source(fetch_raw))


if __name__ == "__main__":
    main()
