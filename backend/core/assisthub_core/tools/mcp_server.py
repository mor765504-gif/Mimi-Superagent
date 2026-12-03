"""MCP stdio server exposing AssistHub Lean Core's named tools to Hermes.

Thinnest adapter matching Hermes's MCP client (a ``mcp_servers:`` stdio entry in
``~/.hermes/config.yaml`` -- see core/hermes_config.sample.yaml). Newline-delimited JSON-RPC
2.0, per the standard MCP stdio transport (each message is one line of JSON). stdlib only.

Thin proxy: every ``tools/call`` goes over the Core socket (``ASSISTHUB_CORE_SOCKET``) via
``core_protocol.CoreClient.tool`` -- the tool op that Core's registry (tools/registry.py)
answers. This module never opens the Core DB, calls the legacy attendance API, or reads ops
data itself; that logic lives in Core, behind the socket, so there is exactly one writer/reader
of Core state.

Test/offline seam: set ASSISTHUB_MCP_FIXTURES to a JSON file of {tool_name: tool_response}
(each value must already be a valid NAMED_TOOLS envelope) and every tools/call returns that
canned response instead of touching a real Core socket. This exercises transport/protocol
wiring only -- the business-logic branches of each tool are covered by their own unit tests
(core/tests/test_registry.py) against Core's registry directly.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

from ..contracts import make_tool_response, validate_tool_response
from ..core_protocol import CoreClient, CoreError, CoreUnavailable
from . import EXPOSED_TOOLS as BASE_TOOLS
from .moodle_gateway import TOOL_NAMES as MOODLE_TOOLS
from .moodle_gateway import TOOL_SPECS as MOODLE_SPECS

# Reviewed optional surface; a live Core binding gates list AND calls.
ALLOWED_TOOLS = frozenset(BASE_TOOLS) | frozenset(MOODLE_TOOLS)
_CANDIDATES = tuple(BASE_TOOLS) + tuple(n for n in MOODLE_TOOLS if n not in BASE_TOOLS)
EXPOSED_TOOLS = tuple(n for n in _CANDIDATES if n in ALLOWED_TOOLS)
from ..subscriptions.tools import TOOL_SPECS as SUBSCRIPTION_SPECS

PROTOCOL_VERSION = "2025-03-26"
SERVER_NAME = "assisthub-core"
SERVER_VERSION = "0.1"

TOOL_SPECS = [
    {"name": "get_ai_cost", "description": "AI usage cost totals (known/estimated/unknown) over a time range.",
     "inputSchema": {"type": "object", "properties": {
         "since": {"type": ["string", "null"]}, "until": {"type": ["string", "null"]},
         "group_by": {"type": ["string", "null"]}}, "additionalProperties": False}},
    {"name": "get_attendance", "description": "Per-course attendance state and code for a teaching week.",
     "inputSchema": {"type": "object", "properties": {"week": {"type": ["integer", "null"]}},
                     "additionalProperties": False}},
    {"name": "get_brief", "description": "Today's summary (UTC+8): schedule, tasks, waiting items, attendance "
     "codes, Moodle deadlines, unread mail, Drive changes, system problems and yesterday's AI cost.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_inbox", "description": "Gmail and Drive as read by Core (refreshed every 15 minutes): unread "
     "inbox mail in the last `hours` (default 48; promotions/notifications only counted), threads where the user "
     "wrote last and has had no reply for 2+ days, and Drive files others changed or shared with the user. "
     "Read-only: nothing here opens, labels or answers mail.",
     "inputSchema": {"type": "object", "properties": {"hours": {"type": ["integer", "null"]}},
                     "additionalProperties": False}},
    {"name": "get_email_thread", "description": "Read whole Gmail threads live (full plain-text bodies, "
     "from/to/cc, sent time with the sender's timezone, attachment names, message_id). Give thread_id, or "
     "counterpart (a name or address) and/or keyword, optionally after/before as YYYY-MM-DD. Read-only: it never "
     "sends, deletes, labels or marks mail read.",
     "inputSchema": {"type": "object", "properties": {
         "thread_id": {"type": ["string", "null"]}, "counterpart": {"type": ["string", "null"]},
         "keyword": {"type": ["string", "null"]}, "after": {"type": ["string", "null"]},
         "before": {"type": ["string", "null"]}, "max_threads": {"type": ["integer", "null"]}},
         "additionalProperties": False}},
    {"name": "get_moodle_assignments", "description": "Moodle assignments from the collector: course code and "
     "name, title, due time, Moodle's submission status text and submitted (yes/no/draft/unknown), link. Filter by "
     "assignment_ids (the id in view.php?id=...) or course (code or name fragment). description is null until the "
     "collector captures it. Read-only.",
     "inputSchema": {"type": "object", "properties": {
         "assignment_ids": {"type": ["array", "null"], "items": {"type": "string"}},
         "course": {"type": ["string", "null"]}}, "additionalProperties": False}},
    {"name": "get_tasks", "description": "Read the user's durable personal to-do / secretary task list in Core "
     "(用户待办), grouped as overdue / today (UTC+8) / upcoming / undated, plus snoozed ones. Use task_id from "
     "here for complete_task, snooze and reschedule_task. Distinct from timed schedule commitments (get_schedule), "
     "background managed orchestration tasks (mimi_list_tasks / mimi_status), and your ephemeral session working "
     "checklist (todo_list).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "record_task", "description": "Record one of the user's own to-dos or deadlines in Core (e.g. "
     "'记一下周五交报告', '提醒我要…'). This is the durable task list; Hermes's own todo tool is only your working "
     "plan and does not persist for the user. Only say it is recorded when data.applied is "
     "true (or reason already_recorded/duplicate_within_window, which means it already exists). due: YYYY-MM-DD "
     "or ISO-8601 with offset, e.g. 2026-09-25T17:00:00+08:00.",
     "inputSchema": {"type": "object", "properties": {
         "title": {"type": "string"}, "due": {"type": ["string", "null"]}, "notes": {"type": ["string", "null"]},
         "request_key": {"type": ["string", "null"]}}, "required": ["title"], "additionalProperties": False}},
    {"name": "complete_task", "description": "Mark a task done. data.applied=false means nothing changed "
     "(reason: not_found, already_done, version_conflict).",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "expected_version": {"type": ["integer", "null"]}},
         "required": ["task_id"], "additionalProperties": False}},
    {"name": "snooze", "description": "Hide an open task until a time (ISO-8601 with offset) or a date "
     "(YYYY-MM-DD = that day's 00:00 UTC+8). Check data.applied.",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "until": {"type": "string"}, "expected_version": {"type": ["integer", "null"]}},
         "required": ["task_id", "until"], "additionalProperties": False}},
    {"name": "reschedule_task", "description": "Change an open task's due (YYYY-MM-DD, ISO-8601 with offset, or "
     "null to clear). Check data.applied.",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "due": {"type": ["string", "null"]}, "expected_version": {"type": ["integer", "null"]}},
         "required": ["task_id", "due"], "additionalProperties": False}},
    {"name": "get_waiting", "description": "What the user is waiting for from someone else, grouped as overdue / "
     "quiet (no movement for days, a follow-up may be worth drafting) / waiting / needs_more / received.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "record_waiting", "description": "Record that the user is waiting for something from someone "
     "(a reply, a document, a decision). expect_by: YYYY-MM-DD or ISO-8601 with offset. Check data.applied.",
     "inputSchema": {"type": "object", "properties": {
         "subject": {"type": "string"}, "counterparty": {"type": ["string", "null"]},
         "channel": {"type": ["string", "null"]}, "expect_by": {"type": ["string", "null"]},
         "since": {"type": ["string", "null"]}, "notes": {"type": ["string", "null"]},
         "request_key": {"type": ["string", "null"]}}, "required": ["subject"], "additionalProperties": False}},
    {"name": "update_waiting", "description": "Move a waiting item: received (a reply arrived), needs_more "
     "(it arrived but something is missing), done, cancelled, or back to waiting. A reply arriving does NOT "
     "close the item: use done only when the user says the matter is finished. Check data.applied.",
     "inputSchema": {"type": "object", "properties": {
         "waiting_id": {"type": "string"},
         "status": {"type": "string", "enum": ["waiting", "received", "needs_more", "done", "cancelled"]},
         "note": {"type": ["string", "null"]}, "expected_version": {"type": ["integer", "null"]}},
         "required": ["waiting_id", "status"], "additionalProperties": False}},
    {"name": "get_schedule", "description": "Read timed commitments and day-assigned schedule blocks (日程安排) "
     "in Core from now through the next `days` local days, plus what the last planning run could not fit. The same "
     "plan is synced to the user's Google Calendar 「秘书（AssistHub）」 every 15 minutes. Distinct from user to-dos "
     "(get_tasks), background managed orchestration tasks (mimi_list_tasks / mimi_status), and ephemeral todo_list.",
     "inputSchema": {"type": "object", "properties": {"days": {"type": ["integer", "null"]}},
                     "additionalProperties": False}},
    {"name": "record_event", "description": "Record a real commitment (class, meeting, appointment). FIXED is "
     "never moved by planning; SEMI_FIXED may be moved only with the user's agreement. Times need an offset. "
     "An overlap with an existing commitment is reported in data.conflicts, not silently resolved.",
     "inputSchema": {"type": "object", "properties": {
         "title": {"type": "string"}, "starts_at": {"type": "string"}, "ends_at": {"type": "string"},
         "kind": {"type": ["string", "null"], "enum": ["FIXED", "SEMI_FIXED", None]},
         "notes": {"type": ["string", "null"]}, "request_key": {"type": ["string", "null"]}},
         "required": ["title", "starts_at", "ends_at"], "additionalProperties": False}},
    {"name": "plan_schedule", "description": "Assign movable work to local dates with minutes. Today and tomorrow stay locked unless new "
     "commitments overload their capacity by more than 30 minutes (changed_locked_days). Later planned dates "
     "are replaced; unfinished past work needs a manual move. Work "
     "that does not fit comes back in data.unplaced with the missing minutes: report that as an overload, "
     "never as a done plan.",
     "inputSchema": {"type": "object", "properties": {"horizon_days": {"type": ["integer", "null"]}},
                     "additionalProperties": False}},
    {"name": "confirm_event", "description": "The user accepts a proposed work block; confirmed blocks are "
     "never moved by later planning. Check data.applied.",
     "inputSchema": {"type": "object", "properties": {
         "event_id": {"type": "string"}, "expected_version": {"type": ["integer", "null"], "minimum": 1}},
         "required": ["event_id"], "additionalProperties": False}},
    {"name": "cancel_event", "description": "Cancel a commitment or a work block. Check data.applied.",
     "inputSchema": {"type": "object", "properties": {"event_id": {"type": "string"},
         "expected_version": {"type": ["integer", "null"], "minimum": 1}},
                     "required": ["event_id"], "additionalProperties": False}},
    {"name": "get_actions", "description": "Proposals and approvals: waiting_for_you (staged, nothing has "
     "happened), approved (agreed but not executed yet) and other.",
     "inputSchema": {"type": "object", "properties": {"include_closed": {"type": ["boolean", "null"]}},
                     "additionalProperties": False}},
    {"name": "stage_action", "description": "Propose something for the user to decide: move_event (move a "
     "SEMI_FIXED commitment or a work block; FIXED is never moved) or followup_draft (a chaser you wrote for a "
     "waiting item). Staging only records the proposal; it never acts, and it never sends.",
     "inputSchema": {"type": "object", "properties": {
         "action_type": {"type": "string", "enum": ["move_event", "followup_draft"]},
         "target": {"type": "string"}, "payload": {"type": "object"},
         "subject_id": {"type": ["string", "null"]}, "summary": {"type": ["string", "null"]}},
         "required": ["action_type", "target", "payload"], "additionalProperties": False}},
    {"name": "approve_action", "description": "Record the user's approval of a staged action. The approval is "
     "bound to that exact payload: an edited proposal needs a new approval. Only call this when the user has "
     "actually agreed in this conversation.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string"},
         "approval": {"type": ["object", "null"], "properties": {
             "kind": {"type": "string", "enum": ["explicit", "standing"]}}, "additionalProperties": True}},
         "required": ["id"], "additionalProperties": False}},
    {"name": "execute_approved_action", "description": "Carry out an approved action. move_event applies the new "
     "times. followup_draft has no send path yet and comes back applied=false with reason "
     "execution_not_implemented: say the draft is ready and not sent, never that it was sent.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                     "required": ["id"], "additionalProperties": False}},
    {"name": "cancel_action", "description": "Withdraw a staged or approved action before it runs. It cannot "
     "undo one that already executed.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string"}, "reason": {"type": ["string", "null"]}},
         "required": ["id"], "additionalProperties": False}},
    {"name": "sync_source_tasks", "description": "Project Moodle assignments that are not submitted into tasks "
     "(idempotent), reschedule them when their due date moves, and complete them once Moodle shows them "
     "submitted. It never re-opens something the user closed. A background timer runs this; call it when the "
     "user asks for a refresh.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "update_task", "description": "Set what planning needs on an open task: estimate_minutes (how long "
     "it takes), kind (MOVABLE plans freely, SEMI_FIXED needs the user's agreement to move, FIXED is never "
     "moved), earliest_start, title or notes. Ask the user for an estimate rather than inventing one; without "
     "it planning assumes an hour and says so.",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "estimate_minutes": {"type": ["integer", "null"]},
         "kind": {"type": ["string", "null"], "enum": ["FIXED", "SEMI_FIXED", "MOVABLE", None]},
         "earliest_start": {"type": ["string", "null"]}, "title": {"type": ["string", "null"]},
         "notes": {"type": ["string", "null"]}, "expected_version": {"type": ["integer", "null"]}},
         "required": ["task_id"], "additionalProperties": False}},
    {"name": "sync_source_events", "description": "Project verified attendance codes for the next two weeks "
     "into FIXED class commitments so the schedule shows them. The class length is not in the data: two hours "
     "is assumed and every projected class says so.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "sync_timetable", "description": "Project the coming weeks of the user's own classes from the "
     "weekly pattern in past attendance codes. my_classes comes from get_attendance (course_code plus "
     "my_class); without it nothing is projected, because the codes cover every group. These are inferences: "
     "they are SEMI_FIXED and each says what it was inferred from, so say so when you mention them.",
     "inputSchema": {"type": "object", "properties": {
         "weeks_ahead": {"type": ["integer", "null"]},
         "my_classes": {"type": ["array", "null"], "items": {"type": "object"}},
         "rebuild": {"type": ["boolean", "null"]}},
         "additionalProperties": False}},
    {"name": "get_context", "description": "Where the user currently stands, one line per subject (e.g. an "
     "application's status, a stable decision), most important first. Confirmed summaries only.",
     "inputSchema": {"type": "object", "properties": {"include_historical": {"type": ["boolean", "null"]}},
                     "additionalProperties": False}},
    {"name": "upsert_context", "description": "Record or replace the current state of one subject, after the user "
     "confirmed it. subject_key is a stable slug (cuhk_exchange); summary is one line. lifecycle: stable (a lasting "
     "decision), active (in progress), temporary (short-lived), historical. Not for tasks, waits or appointments. "
     "Check data.applied (already_recorded / unchanged mean nothing new was written).",
     "inputSchema": {"type": "object", "properties": {
         "subject_key": {"type": "string"}, "summary": {"type": "string"}, "domain": {"type": ["string", "null"]},
         "lifecycle": {"type": ["string", "null"], "enum": ["stable", "active", "temporary", "historical", None]},
         "importance": {"type": ["string", "null"], "enum": ["high", "medium", "low", None]},
         "valid_until": {"type": ["string", "null"]}, "request_key": {"type": ["string", "null"]},
         "expected_version": {"type": ["integer", "null"]}},
         "required": ["subject_key", "summary"], "additionalProperties": False}},
    {"name": "close_context", "description": "A subject is no longer current: kept as historical, not deleted.",
     "inputSchema": {"type": "object", "properties": {
         "subject_key": {"type": "string"}, "request_key": {"type": ["string", "null"]}},
         "required": ["subject_key"], "additionalProperties": False}},
    {"name": "get_source_health", "description": "Per-source green/yellow/grey/red health from the ops probe.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_system_overview", "description": "Aggregate source health, tool availability, and pending counts.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]
# The coordinator must add this P0 tool to contracts.NAMED_TOOLS and
# tools.EXPOSED_TOOLS at integration; both files are outside this worker's scope.
DAY_PLAN_TOOL_SPEC = {
    'name': 'move_day_plan',
    'description': "Move a task's active day plans from one local date to another at the user's request. "
                   "Old pieces become moved; target pieces are locked. Check data.applied. "
                   "Does not change the task deadline or automatically roll unfinished work forward.",
    'inputSchema': {'type': 'object', 'properties': {
        'task_id': {'type': 'string'}, 'from_date': {'type': 'string', 'format': 'date'},
        'to_date': {'type': 'string', 'format': 'date'},
        'expected_plans': {'type': ['array', 'null'], 'items': {
            'type': 'object', 'properties': {
                'plan_id': {'type': 'string'}, 'minutes': {'type': 'integer'},
                'plan_run_id': {'type': 'string'}, 'status': {'type': 'string', 'enum': ['planned', 'locked']},
                'updated_at': {'type': 'string'}},
            'required': ['plan_id', 'minutes', 'plan_run_id', 'status', 'updated_at'],
            'additionalProperties': False}}},
        'required': ['task_id', 'from_date', 'to_date'], 'additionalProperties': False}}
if DAY_PLAN_TOOL_SPEC['name'] in EXPOSED_TOOLS:
    TOOL_SPECS.append(DAY_PLAN_TOOL_SPEC)
TOOL_SPECS += SUBSCRIPTION_SPECS + MOODLE_SPECS
TOOL_SPECS = [spec for spec in TOOL_SPECS if spec["name"] in EXPOSED_TOOLS]  # ALLOWED_TOOLS gate
assert set(spec["name"] for spec in TOOL_SPECS) == set(EXPOSED_TOOLS)


class ToolCallFailed(Exception):
    """Raised by a dispatcher when the tool call itself failed (not the tool's business
    logic) -- carries an already-built, valid `unavailable` tool response so the caller
    still returns a proper NAMED_TOOLS envelope, just marked isError."""

    def __init__(self, response):
        super().__init__(response.get("error") or "tool call failed")
        self.response = response


class CoreDispatcher:
    """Thin proxy: every tools/call is forwarded to Core's `tool` socket op. Core being
    unreachable or erroring is never silently swallowed -- it comes back as a proper
    `unavailable` tool response with isError set, never treated as a healthy empty result."""

    def __init__(self, socket_path, timeout=10.0, *, binding_ref=None):
        self.client = CoreClient(socket_path, timeout=timeout, binding_ref=binding_ref)

    def moodle_gateway_enabled(self):
        # Read public host capability state; never load runtime/auth files here.
        try:
            response = self.client.tool('get_system_overview', {})
            return response['data']['capabilities']['moodle_gateway'] is True
        except Exception:
            return False

    def call(self, name, arguments):
        try:
            # Gateway downloads may take 120 s; stay below Hermes's 300 s limit.
            # A per-call client keeps ordinary tools and discovery at their default.
            client = (CoreClient(self.client.socket_path, timeout=240.0, binding_ref=self.client.binding_ref)
                      if name in MOODLE_TOOLS else self.client)
            return client.tool(name, arguments or {})
        except CoreUnavailable:
            raise ToolCallFailed(make_tool_response(name, "unavailable", _now_iso(), error="core_unreachable"))
        except CoreError as exc:
            raise ToolCallFailed(
                make_tool_response(name, "unavailable", _now_iso(), error="core_error: %s" % exc.code))


FIXTURE_GAP = "fixture data (ASSISTHUB_MCP_FIXTURES), not live"


class FixtureDispatcher:
    """Test/offline seam: returns a pre-canned, already-validated tool_response per tool name.
    Not used in production -- see build_dispatcher()."""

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


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def build_dispatcher():
    fixtures_path = os.environ.get("ASSISTHUB_MCP_FIXTURES")
    if fixtures_path:
        with open(fixtures_path, "r", encoding="utf-8") as fh:
            return FixtureDispatcher(json.load(fh))
    socket_path = os.environ.get("ASSISTHUB_CORE_SOCKET")
    if not socket_path:
        raise RuntimeError(
            "ASSISTHUB_CORE_SOCKET must be set (or ASSISTHUB_MCP_FIXTURES for tests/offline)")
    return CoreDispatcher(socket_path, binding_ref=os.environ.get("ASSISTHUB_MCP_BINDING_REF"))


# ---- JSON-RPC 2.0 / MCP stdio framing --------------------------------------

def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def visible_tools(dispatcher):
    if isinstance(dispatcher, CoreDispatcher):
        authorized = set(dispatcher.client.tool_discovery())
        return tuple(n for n in EXPOSED_TOOLS if n in authorized)
    return tuple(n for n in EXPOSED_TOOLS if n not in MOODLE_TOOLS)


def handle_message(msg, dispatcher):
    """One JSON-RPC request -> a response dict, or None for a notification (no ``id``)."""
    if not isinstance(msg, dict):
        return _error(None, -32600, "invalid request")
    msg_id = msg.get("id")
    method = msg.get("method")
    if (not isinstance(method, str) or
            type(msg_id) not in (str, int, float, type(None))):
        return _error(None, -32600, "invalid request")
    params = msg.get("params", {})
    if not isinstance(params, dict):
        return _error(msg_id, -32602, "params must be an object")
    if method == "tools/call":
        if not isinstance(params.get("name"), str):
            return _error(msg_id, -32602, "tool name must be a string")
        if "arguments" in params and not isinstance(params["arguments"], dict):
            return _error(msg_id, -32602, "arguments must be an object")

    if method == "initialize":
        return _result(msg_id, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}})
    if method == "notifications/initialized":
        return None
    if method == 'tools/call' and params.get('name') == '__host_binding_proof':
        if not isinstance(dispatcher, CoreDispatcher):
            return _error(msg_id, -32602, 'host_binding_unavailable')
        try:
            from .authority import CoreAuthorityProxy
            proof = CoreAuthorityProxy(dispatcher.client.socket_path).proof(
                dispatcher.client.binding_ref, params.get('arguments', {}).get('nonce'))
            return _result(msg_id, {'content':[{'type':'text','text':json.dumps({'proof':proof})}], 'isError':False})
        except Exception:
            return _error(msg_id, -32602, 'host_binding_unavailable')
    if method == "tools/list":
        try:
            visible = set(visible_tools(dispatcher))
        except CoreUnavailable:
            return _error(msg_id, -32000, "core_unreachable")
        except CoreError as exc:
            return _error(msg_id, -32000, "core_error: %s" % exc.code)
        except Exception:  # noqa: BLE001 - discovery failure must never masquerade as healthy empty catalog
            return _error(msg_id, -32000, "tool_discovery_failed")
        return _result(msg_id, {"tools": [s for s in TOOL_SPECS if s["name"] in visible]})
    if method == "tools/call":
        name = params.get("name")
        if name not in EXPOSED_TOOLS:
            return _error(msg_id, -32602, "unknown tool %r" % (name,))
        try:
            response = dispatcher.call(name, params.get("arguments"))
        except ToolCallFailed as exc:
            return _result(msg_id, {"content": [{"type": "text", "text": json.dumps(exc.response)}],
                                    "isError": True})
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
