"""MCP stdio server for Hermes: the three Share Intake tools, proxied to the daemon.

Hermes never fetches the page, never sees the Markdown and never writes Core for this
flow; it passes the link, shows what comes back, and relays the user's decision.
Framing is the same newline-delimited JSON-RPC 2.0 as core's mcp_server.
SHARE_INTAKE_CHANNEL names the window this Hermes profile answers in (secretary | link);
the model never chooses it.
"""
from __future__ import annotations

import json
import os
import sys

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

PROTOCOL_VERSION = "2025-03-26"
CREATE_TIMEOUT_S = 240.0  # fetch 2x20s + 3s, model 2x90s: under this bound

TOOL_SPECS = [
    {"name": "link_intake_create", "description":
     "The user sent a link or Chinese share text from Bilibili, Douyin, YouTube, X, Reddit, Xiaohongshu, "
     "Instagram, TikTok, WeChat, ChatGPT, Claude or Gemini. Selects the existing platform provider, acquires "
     "original files and returns signed download links and delivery receipts. Do not use generic web fetch "
     "for these links. When cards_delivered=true, the download cards were already sent to this chat: "
     "report that receipt; do not download/re-send the files or ask for another delivery channel. "
     "An HTML/oEmbed-only result does not prove that the source has no media. "
     "Optional requested_outputs=['document'] reuses the native local document parser. "
     "Transcript/OCR are not wired to this channel's authorized persistent multimodal jobs. Translation is not implemented; "
     "other unsupported outputs return precise blockers without starting conversion. Original success does not mean conversion success.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "maxLength": 16384},
        "requested_outputs": {"type":"array","maxItems":7,"uniqueItems":True,
            "items":{"type":"string","enum":["document","transcript","summary","translation","ocr","evidence","frames"]}}},
                     "required": ["text"], "additionalProperties": False}},
    {"name": "share_intake_create", "description":
     "The user sent a ChatGPT share link (https://chatgpt.com/share/...). Converts it to Markdown, sends the "
     "download card and the suggestions card to the user's Lark chat, and returns the link, the proposals and "
     "proposal_set_hash. For other supported platform links use link_intake_create. Takes up to a few minutes.",
     "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"],
                     "additionalProperties": False}},
    {"name": "share_intake_apply", "description":
     "Write confirmed proposals into Core. Only after the user confirmed (button or words). proposal_ids: the "
     "ones the user chose; omit for the recommended ones. Returns one receipt per item: report exactly those.",
     "inputSchema": {"type": "object", "properties": {
         "snapshot_id": {"type": "string"}, "proposal_set_hash": {"type": "string"},
         "proposal_ids": {"type": ["array", "null"], "items": {"type": "string"}}},
         "required": ["snapshot_id", "proposal_set_hash"], "additionalProperties": False}},
    {"name": "share_intake_dismiss", "description": "The user chose to ignore these suggestions. Nothing is written.",
     "inputSchema": {"type": "object", "properties": {
         "snapshot_id": {"type": "string"}, "proposal_set_hash": {"type": "string"}},
         "required": ["snapshot_id", "proposal_set_hash"], "additionalProperties": False}},
]
OPS = {"link_intake_create": "link_create", "share_intake_create": "create", "share_intake_apply": "apply", "share_intake_dismiss": "dismiss"}


def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def handle_message(msg, client, channel="secretary"):
    if not isinstance(msg, dict):
        return _error(None, -32600, "invalid request")
    msg_id = msg.get("id")
    if isinstance(msg_id, bool) or not isinstance(msg_id, (str, int, float, type(None))):
        return _error(None, -32600, "invalid request id")
    method, params = msg.get("method"), msg.get("params", {})
    if msg.get("jsonrpc", "2.0") != "2.0" or not isinstance(method, str) or not method:
        return _error(msg_id, -32600, "invalid request")
    if not isinstance(params, dict):
        return _error(msg_id, -32602, "params must be an object")
    if method == "initialize":
        return _result(msg_id, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                                "serverInfo": {"name": "share-intake", "version": "1"}})
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOL_SPECS})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in OPS:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "unknown tool %r" % (name,)}}
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return _error(msg_id, -32602, "arguments must be an object")
        args = dict(arguments)
        if name in ("share_intake_create", "link_intake_create"):
            args["channel"] = channel  # which window's bot sends the cards: fixed per Hermes profile
        try:
            out, is_error = client.call(OPS[name], args), False
        except (CoreUnavailable, CoreError) as exc:
            out, is_error = {"status": "unavailable", "error": "share intake service unreachable: %s"
                             % type(exc).__name__}, True
        return _result(msg_id, {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                                "isError": is_error})
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": "method not found"}}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def serve(client, in_stream=None, out_stream=None, channel="secretary"):
    in_stream = in_stream if in_stream is not None else sys.stdin
    out_stream = out_stream if out_stream is not None else sys.stdout
    for line in in_stream:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            response = _error(None, -32700, "parse error")
        else:
            response = handle_message(msg, client, channel)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()


def main():
    serve(CoreClient(os.environ["SHARE_INTAKE_SOCKET"], timeout=CREATE_TIMEOUT_S),
          channel=os.environ.get("SHARE_INTAKE_CHANNEL") or "secretary")


if __name__ == "__main__":
    main()
