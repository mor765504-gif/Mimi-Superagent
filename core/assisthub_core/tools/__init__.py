"""AssistHub Lean Core Hermes-exposed tools (reads and internal task commands, P0/P1)."""
from ..contracts import NAMED_TOOLS
from ..subscriptions.tools import NAMES as SUBSCRIPTION_TOOLS

# The tools this Lean Core build exposes to Hermes over MCP (see tools/mcp_server.py and
# tools/registry.py:IMPLEMENTED_TOOLS, which this is a subset of). A subset of the frozen
# NAMED_TOOLS registry, which also lists tools well beyond Lean Core's current scope
# (record_task, stage_action, ...).
#
# ALLOWED_TOOLS is the reviewed allow-set (convergence C2, "equivalent fixation"): it equals the
# surface exposed on 2026-10-01, so it changes nothing Hermes can call today. A candidate below
# (including anything a module such as subscriptions appends) reaches Hermes only if it is also
# named here; core/tests/test_tool_allowlist.py holds the second, reviewed copy.
# PENDING USER DECISION (not approved): suspending the three subscription write tools
# record_subscription, record_subscription_observation and manage_subscription_reminder. That is a
# separate switch; until the user decides they stay allowed and exposed.
ALLOWED_TOOLS = frozenset({
    "approve_action", "cancel_action", "cancel_event", "close_context", "complete_task", "confirm_event",
    "execute_approved_action", "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_context",
    "get_email_thread", "get_inbox", "get_moodle_assignments", "get_schedule", "get_source_health",
    "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event",
    "record_task", "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events",
    "sync_source_tasks", "sync_timetable", "update_task", "update_waiting", "upsert_context",
    "get_subscriptions", "record_subscription", "record_subscription_observation",
    "manage_subscription_reminder",
})


def allowed(names):
    """The names that are in ALLOWED_TOOLS, in their given order."""
    return tuple(name for name in names if name in ALLOWED_TOOLS)


_CANDIDATES = ("approve_action", "cancel_action", "cancel_event", "complete_task", "confirm_event", "execute_approved_action",
               "close_context", "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_context", "get_email_thread", "get_inbox", "get_moodle_assignments", "get_schedule", "get_source_health",
               "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event", "record_task",
               "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events", "sync_source_tasks",
               "sync_timetable", "update_task", "update_waiting", "upsert_context")

_CANDIDATES += SUBSCRIPTION_TOOLS
EXPOSED_TOOLS = allowed(_CANDIDATES)

assert set(EXPOSED_TOOLS) == ALLOWED_TOOLS, "every allowed tool must have an implemented candidate"

assert set(EXPOSED_TOOLS) <= set(NAMED_TOOLS), "EXPOSED_TOOLS must be a subset of the frozen NAMED_TOOLS contract"
# Reads, internal state commands, and the approval machinery. approve_action and
# execute_approved_action are themselves P2: they do not act on their own, they carry the
# user's approval, and an action with no implementation refuses to execute.
assert all(NAMED_TOOLS[name] in ("P0", "P1", "P2") for name in EXPOSED_TOOLS), "no P3 tool is exposed"
