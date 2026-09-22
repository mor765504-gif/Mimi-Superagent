"""MCP stdio server exposing AssistHub Lean Core's three read-only P0 tools to Hermes.

Thinnest adapter matching Hermes's MCP client (a ``mcp_servers:`` stdio entry in
``~/.hermes/config.yaml`` -- see core/hermes_config.sample.yaml). Newline-delimited JSON-RPC
2.0, per the standard MCP stdio transport (each message is one line of JSON). stdlib only.

Test/offline seam: set ASSISTHUB_MCP_FIXTURES to a JSON file of {tool_name: tool_response}
(each value must already be a valid NAMED_TOOLS envelope) and every tools/call returns that
canned response instead of touching a real backend. This exercises transport/protocol wiring
only -- the business-logic branches of each tool are covered by their own unit tests
(test_tool_attendance.py, test_tool_source_health.py, test_tool_system_overview.py).
"""
from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..contracts import validate_tool_response
from . import EXPOSED_TOOLS
from .attendance import CoreAttendance, LegacyAttendanceAPI, get_attendance
from .source_health import build_source_health
from .system_overview import get_system_overview

PROTOCOL_VERSION = "2025-03-26"
SERVER_NAME = "assisthub-core"
SERVER_VERSION = "0.1"

TOOL_SPECS = [
    {"name": "get_attendance", "description": "Per-course attendance state and code for a teaching week.",
     "inputSchema": {"type": "object", "properties": {"week": {"type": ["integer", "null"]}},
                     "additionalProperties": False}},
    {"name": "get_source_health", "description": "Per-source green/yellow/grey/red health from the ops probe.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_system_overview", "description": "Aggregate source health, tool availability, and pending counts.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]
assert tuple(spec["name"] for spec in TOOL_SPECS) == EXPOSED_TOOLS


def _urllib_http_get(url, headers, timeout_s):
    """Real transport for LegacyAttendanceAPI. A connection failure raises (network_error);
    an HTTP error status is returned as data, matching the provider contract."""
    try:
        with urlopen(Request(url, headers=headers), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except URLError as exc:
        raise ConnectionError(str(exc.reason)) from exc


def default_attendance_provider():
    """LegacyAttendanceAPI when ASSISTHUB_LEGACY_API_BASE is configured, else the CoreAttendance
    stub -- never silently calls a network endpoint that was not explicitly configured."""
    base_url = os.environ.get("ASSISTHUB_LEGACY_API_BASE")
    if not base_url:
        return CoreAttendance()
    return LegacyAttendanceAPI(base_url, os.environ.get("ASSISTHUB_LEGACY_API_TOKEN", ""), _urllib_http_get)


def _empty_reader():
    """Default ops-health reader: no snapshot wired yet -> every source reports grey/unknown,
    never a fabricated green. See source_health.py for the reader contract."""
    return []


class Dispatcher:
    """Routes tools/call to the real tool functions."""

    def __init__(self, attendance_provider=None, health_reader=None, available_tools=EXPOSED_TOOLS,
                pending_counts=None):
        self.attendance_provider = attendance_provider or default_attendance_provider()
        self.health_reader = health_reader or _empty_reader
        self.available_tools = available_tools
        self.pending_counts = pending_counts or {}

    def call(self, name, arguments):
        arguments = arguments or {}
        if name == "get_attendance":
            return get_attendance(self.attendance_provider, week=arguments.get("week"))
        if name == "get_source_health":
            return build_source_health(self.health_reader)
        if name == "get_system_overview":
            return get_system_overview(self.health_reader, self.available_tools, pending_counts=self.pending_counts)
        raise KeyError(name)


FIXTURE_GAP = "fixture data (ASSISTHUB_MCP_FIXTURES), not live"


class FixtureDispatcher:
    """Test/offline seam: returns a pre-canned, already-validated tool_response per tool name."""

    def __init__(self, fixtures):
        self.fixtures = fixtures

    def call(self, name, arguments):
        if name not in self.fixtures:
            raise KeyError(name)
        # Never let canned data pass as live: mark it, and an "empty" with a gap is "unknown".
        resp = dict(self.fixtures[name])
        resp["coverage_gaps"] = list(resp.get("coverage_gaps") or []) + [FIXTURE_GAP]
        if resp.get("status") == "empty":
            resp["status"] = "unknown"
        return validate_tool_response(resp)


def build_dispatcher():
    fixtures_path = os.environ.get("ASSISTHUB_MCP_FIXTURES")
    if fixtures_path:
        with open(fixtures_path, "r", encoding="utf-8") as fh:
            return FixtureDispatcher(json.load(fh))
    return Dispatcher()


# ---- JSON-RPC 2.0 / MCP stdio framing --------------------------------------

def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle_message(msg, dispatcher):
    """One JSON-RPC request -> a response dict, or None for a notification (no ``id``)."""
    msg_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "initialize":
        return _result(msg_id, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}})
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOL_SPECS})
    if method == "tools/call":
        name = params.get("name")
        if name not in EXPOSED_TOOLS:
            return _error(msg_id, -32602, "unknown tool %r" % (name,))
        try:
            response = dispatcher.call(name, params.get("arguments"))
        except Exception as exc:  # noqa: BLE001 - a tool failure is a tool error, not a dead server
            return _result(msg_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        return _result(msg_id, {"content": [{"type": "text", "text": json.dumps(response)}], "isError": False})
    if msg_id is None:
        return None  # unrecognised notification: ignore, do not answer
    return _error(msg_id, -32601, "method not found: %s" % method)


def serve(dispatcher, in_stream=None, out_stream=None):
    in_stream = in_stream if in_stream is not None else sys.stdin
    out_stream = out_stream if out_stream is not None else sys.stdout
    for line in in_stream:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out_stream.write(json.dumps(_error(None, -32700, "parse error")) + "\n")
            out_stream.flush()
            continue
        response = handle_message(msg, dispatcher)
        if response is not None:
            out_stream.write(json.dumps(response) + "\n")
            out_stream.flush()


def main():
    serve(build_dispatcher())


if __name__ == "__main__":
    main()
