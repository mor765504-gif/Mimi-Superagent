"""AssistHub Lean Core Hermes-exposed tools (reads and internal task commands, P0/P1)."""
from ..contracts import NAMED_TOOLS
from ..subscriptions.tools import NAMES as SUBSCRIPTION_TOOLS

# The tools this Lean Core build exposes to Hermes over MCP (see tools/mcp_server.py and
# tools/registry.py:IMPLEMENTED_TOOLS, which this is a subset of). A subset of the frozen
# NAMED_TOOLS registry, which also lists tools well beyond Lean Core's current scope
# (record_task, stage_action, ...).
EXPOSED_TOOLS = ("approve_action", "cancel_action", "cancel_event", "complete_task", "confirm_event", "execute_approved_action",
                 "close_context", "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_context", "get_email_thread", "get_inbox", "get_moodle_assignments", "get_schedule", "get_source_health",
                 "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event", "record_task",
                 "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events", "sync_source_tasks",
                 "sync_timetable", "update_task", "update_waiting", "upsert_context")

EXPOSED_TOOLS += SUBSCRIPTION_TOOLS

assert set(EXPOSED_TOOLS) <= set(NAMED_TOOLS), "EXPOSED_TOOLS must be a subset of the frozen NAMED_TOOLS contract"
# Reads, internal state commands, and the approval machinery. approve_action and
# execute_approved_action are themselves P2: they do not act on their own, they carry the
# user's approval, and an action with no implementation refuses to execute.
assert all(NAMED_TOOLS[name] in ("P0", "P1", "P2") for name in EXPOSED_TOOLS), "no P3 tool is exposed"
