"""Reviewed Core MCP tool surface (convergence C2).

The 2026-10-01 legacy surface plus five reviewed, host-gated Moodle tools (WIRE-I0b).
This file is the second, reviewed copy; changing either side alone fails here.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from assisthub_core import tools
from assisthub_core.contracts import NAMED_TOOLS
from assisthub_core.tools import mcp_server as srv
from assisthub_core.tools.moodle_gateway import TOOL_NAMES
OPTIONAL = frozenset({'search_moodle', 'read_moodle', 'get_moodle_assignment_bundle',
                      'get_moodle_changes', 'export_moodle_materials'})

CORE_DIR = Path(__file__).resolve().parents[1]

# Reviewed 2026-10-01: 34 named tools + get_subscriptions (three subscription writes suspended).
LEGACY_FROZEN = frozenset({
    "approve_action", "cancel_action", "cancel_event", "close_context", "complete_task", "confirm_event",
    "execute_approved_action", "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_context",
    "get_email_thread", "get_inbox", "get_moodle_assignments", "get_schedule", "get_source_health",
    "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event",
    "record_task", "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events",
    "sync_source_tasks", "sync_timetable", "update_task", "update_waiting", "upsert_context",
    "get_subscriptions",
})
FROZEN = LEGACY_FROZEN | OPTIONAL
SUBSCRIPTION_WRITES = {"record_subscription", "record_subscription_observation", "manage_subscription_reminder"}


def _tools_list_names():
    resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)
    return [t["name"] for t in resp["result"]["tools"]]


class FrozenToolSurfaceTest(unittest.TestCase):
    def test_allow_set_is_the_reviewed_surface(self):
        self.assertEqual(len(LEGACY_FROZEN), 35)
        self.assertEqual(len(FROZEN), 40)
        self.assertEqual(frozenset(TOOL_NAMES), OPTIONAL)
        self.assertEqual(tools.ALLOWED_TOOLS, FROZEN)

    def test_exposed_tools_and_specs_equal_the_allow_set(self):
        self.assertEqual(len(tools.EXPOSED_TOOLS), len(set(tools.EXPOSED_TOOLS)))
        self.assertEqual(set(tools.EXPOSED_TOOLS), FROZEN)
        self.assertEqual({spec["name"] for spec in srv.TOOL_SPECS}, FROZEN | OPTIONAL)
        self.assertEqual(srv.ALLOWED_TOOLS, FROZEN | OPTIONAL)
        self.assertEqual(set(srv.EXPOSED_TOOLS), FROZEN | OPTIONAL)

    def test_tools_list_equals_the_allow_set(self):
        names = _tools_list_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), LEGACY_FROZEN)

    def test_subscription_write_tools_are_suspended(self):
        # User decision 2026-10-01: not exposed to Hermes and rejected by tools/call.
        self.assertFalse(SUBSCRIPTION_WRITES & tools.ALLOWED_TOOLS)
        self.assertFalse(SUBSCRIPTION_WRITES & set(tools.EXPOSED_TOOLS))
        self.assertFalse(SUBSCRIPTION_WRITES & set(_tools_list_names()))
        self.assertIn("get_subscriptions", tools.EXPOSED_TOOLS)
        for name in sorted(SUBSCRIPTION_WRITES):
            resp = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                       "params": {"name": name, "arguments": {}}}, None)
            self.assertIn("error", resp, name)

    def test_filter_drops_names_outside_the_allow_set(self):
        self.assertEqual(tools.allowed(("get_brief", "find_ebooks", "get_tasks")), ("get_brief", "get_tasks"))

    def test_new_named_tool_is_not_exposed_until_allowed(self):
        """A NAMED_TOOLS entry wired into a candidate list (here the subscription module, which
        is appended wholesale) still does not reach tools/list or tools/call."""
        new = "find_ebooks"
        self.assertIn(new, NAMED_TOOLS)
        self.assertNotIn(new, FROZEN)
        code = (
            "import json\n"
            "from assisthub_core.subscriptions import tools as st\n"
            "st.NAMES = st.NAMES + (%r,)\n"
            "st.TOOL_SPECS = st.TOOL_SPECS + [{'name': %r, 'description': 'x',"
            " 'inputSchema': {'type': 'object', 'properties': {}}}]\n"
            "from assisthub_core import tools\n"
            "from assisthub_core.tools import mcp_server as srv\n"
            "listed = [t['name'] for t in srv.handle_message({'id': 1, 'method': 'tools/list'}, None)['result']['tools']]\n"
            "call = srv.handle_message({'id': 2, 'method': 'tools/call', 'params': {'name': %r}}, None)\n"
            "print(json.dumps({'exposed': list(tools.EXPOSED_TOOLS), 'listed': listed, 'call': call}))\n"
        ) % (new, new, new)
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                              env={"PYTHONPATH": str(CORE_DIR), "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertNotIn(new, out["exposed"])
        self.assertNotIn(new, out["listed"])
        self.assertEqual(set(out["listed"]), LEGACY_FROZEN)
        self.assertEqual(out["call"]["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
