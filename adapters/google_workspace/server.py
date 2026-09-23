"""MCP stdio server: Gmail, Drive and Calendar for Hermes, read on demand.

The same model the user talks to decides what to look for: it searches the mailbox,
opens the mail, threads and attachments it needs, and answers from what it read --
the way ChatGPT's Google connectors work. Nothing is pre-digested or limited to a
sender list. Newline-delimited JSON-RPC 2.0, stdlib only.

  ASSISTHUB_GOOGLE_CREDENTIALS   authorized-user JSON (Calendar + Gmail + Drive consent)
"""
from __future__ import annotations

import json
import os
import sys

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleUnknown
from . import tools

PROTOCOL_VERSION = "2025-03-26"
SERVER_NAME = "google-workspace"


def _obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


S, I, B = {"type": "string"}, {"type": ["integer", "null"]}, {"type": ["boolean", "null"]}
OS = {"type": ["string", "null"]}
LABELS = {"type": ["array", "null"], "items": {"type": "string", "enum": list(tools.LABELS_ALLOWED)}}

TOOL_SPECS = [
    {"name": "gmail_search", "description": (
        "Search the user's whole Gmail (all folders, any sender, any date) with Gmail search syntax, e.g. "
        "'cuhk', 'yonsei offer', 'from:cuhk.edu.hk after:2026/06/01', 'subject:interview has:attachment'. "
        "Returns sender, subject, date and snippet per message. For a question about a topic, try several "
        "queries (names, abbreviations, both languages), then open the relevant mail with gmail_read or "
        "gmail_thread before answering; never answer a timeline question from snippets alone."),
     "inputSchema": _obj({"query": S, "max_results": I, "page_token": OS}, ["query"])},
    {"name": "gmail_read", "description": "Full text of one email with its attachment list.",
     "inputSchema": _obj({"message_id": S}, ["message_id"])},
    {"name": "gmail_thread", "description": "Every message of a conversation, in order, with full text.",
     "inputSchema": _obj({"thread_id": S}, ["thread_id"])},
    {"name": "gmail_attachment", "description": (
        "Text of one attachment (PDF, Word, text, calendar invite) of an email, by its file name as listed by "
        "gmail_read. Offer letters and schedules often live in attachments."),
     "inputSchema": _obj({"message_id": S, "filename": S}, ["message_id", "filename"])},
    {"name": "gmail_draft", "description": (
        "Create a Gmail draft (optionally as a reply to a message). Nothing is sent. Show the user the draft."),
     "inputSchema": _obj({"to": S, "subject": OS, "body": S, "cc": OS, "reply_to_message_id": OS},
                         ["to", "body"])},
    {"name": "gmail_send_draft", "description": (
        "Send a draft. Only after the user has read the draft and explicitly said to send it in this "
        "conversation; then pass user_confirmed=true. Otherwise it refuses."),
     "inputSchema": _obj({"draft_id": S, "user_confirmed": B}, ["draft_id"])},
    {"name": "gmail_modify", "description": (
        "Mark messages read/unread (UNREAD), archive (remove INBOX), star (STARRED) or mark important. "
        "Nothing is deleted."),
     "inputSchema": _obj({"message_ids": {"type": "array", "items": S}, "add_labels": LABELS,
                          "remove_labels": LABELS}, ["message_ids"])},
    {"name": "drive_search", "description": (
        "Search the user's Google Drive (own files, shared with them, shared drives) by words in the name or "
        "content, or with Drive query syntax."),
     "inputSchema": _obj({"query": S, "max_results": I, "page_token": OS}, ["query"])},
    {"name": "drive_read", "description": "Text of a Drive file: Docs, Slides, Sheets (CSV), PDF, Word, text.",
     "inputSchema": _obj({"file_id": S}, ["file_id"])},
    {"name": "calendar_events", "description": (
        "Events on every Google Calendar the user has (their own, university, the secretary's) between "
        "time_min and time_max (ISO-8601 with offset; default now to 30 days ahead), optionally filtered by "
        "words."),
     "inputSchema": _obj({"time_min": OS, "time_max": OS, "query": OS, "max_results": I})},
]
HANDLERS = {spec["name"]: getattr(tools, spec["name"]) for spec in TOOL_SPECS}


def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle_message(msg, api_factory):
    msg_id, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return _result(msg_id, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                                "serverInfo": {"name": SERVER_NAME, "version": "0.1"}})
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOL_SPECS})
    if method == "tools/call":
        handler = HANDLERS.get(params.get("name"))
        if handler is None:
            return _error(msg_id, -32602, "unknown tool %r" % (params.get("name"),))
        args = {k: v for k, v in (params.get("arguments") or {}).items() if v is not None}
        try:
            data = handler(api_factory(), **args)
        except (GoogleError, GoogleUnknown, TypeError, ValueError, KeyError) as exc:
            return _result(msg_id, {"content": [{"type": "text", "text": "error: %s" % exc}], "isError": True})
        return _result(msg_id, {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                                "isError": False})
    if msg_id is None:
        return None
    return _error(msg_id, -32601, "method not found: %s" % method)


def serve(api_factory, in_stream=None, out_stream=None):
    in_stream, out_stream = in_stream or sys.stdin, out_stream or sys.stdout
    for line in in_stream:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            response = _error(None, -32700, "parse error")
        else:
            response = handle_message(msg, api_factory)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()


def main():
    path = os.environ.get("ASSISTHUB_GOOGLE_CREDENTIALS")
    api = {}

    def api_factory():  # one client per process: the access token is reused across calls
        if "client" not in api:
            with open(path, encoding="utf-8") as f:
                api["client"] = GoogleApi(json.load(f), timeout_s=30.0)
        return api["client"]
    serve(api_factory)
