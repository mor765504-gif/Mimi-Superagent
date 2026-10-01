"""C2 equivalent fixation of the Core MCP tool surface.

The allow-set equals the surface exposed on 2026-10-01; this file is the second, reviewed
copy of it. Changing either side without the other fails here.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from assisthub_core import tools
from assisthub_core.contracts import NAMED_TOOLS
from assisthub_core.tools import mcp_server as srv

CORE_DIR = Path(__file__).resolve().parents[1]

# Reviewed 2026-10-01 against EXPOSED_TOOLS at 4825cad: 34 named + 4 subscription tools.
FROZEN = frozenset({
    "approve_action", "cancel_action", "cancel_event", "close_context", "complete_task", "confirm_event",
    "execute_approved_action", "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_context",
    "get_email_thread", "get_inbox", "get_moodle_assignments", "get_schedule", "get_source_health",
    "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event",
    "record_task", "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events",
    "sync_source_tasks", "sync_timetable", "update_task", "update_waiting", "upsert_context",
    "get_subscriptions", "record_subscription", "record_subscription_observation",
    "manage_subscription_reminder",
})
SUBSCRIPTION_WRITES = {"record_subscription", "record_subscription_observation", "manage_subscription_reminder"}


def _tools_list_names():
    resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)
    return [t["name"] for t in resp["result"]["tools"]]


class FrozenToolSurfaceTest(unittest.TestCase):
    def test_allow_set_is_the_reviewed_surface(self):
        self.assertEqual(len(FROZEN), 38)
        self.assertEqual(tools.ALLOWED_TOOLS, FROZEN)

    def test_exposed_tools_and_specs_equal_the_allow_set(self):
        self.assertEqual(len(tools.EXPOSED_TOOLS), len(set(tools.EXPOSED_TOOLS)))
        self.assertEqual(set(tools.EXPOSED_TOOLS), FROZEN)
        self.assertEqual({spec["name"] for spec in srv.TOOL_SPECS}, FROZEN)

    def test_tools_list_equals_the_allow_set(self):
        names = _tools_list_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), FROZEN)

    def test_subscription_write_tools_stay_exposed_pending_user_decision(self):
        # Suspending them is a separate, not yet approved switch; fixation must not hide them.
        self.assertLessEqual(SUBSCRIPTION_WRITES, tools.ALLOWED_TOOLS)
        self.assertLessEqual(SUBSCRIPTION_WRITES, set(tools.EXPOSED_TOOLS))
        self.assertLessEqual(SUBSCRIPTION_WRITES, set(_tools_list_names()))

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
        self.assertEqual(set(out["listed"]), FROZEN)
        self.assertEqual(out["call"]["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
