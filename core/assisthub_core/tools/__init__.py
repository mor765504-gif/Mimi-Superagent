"""AssistHub Lean Core Hermes-exposed tools (reads and internal task commands, P0/P1)."""
from ..contracts import NAMED_TOOLS

# The tools this Lean Core build exposes to Hermes over MCP (see tools/mcp_server.py and
# tools/registry.py:IMPLEMENTED_TOOLS, which this is a subset of). A subset of the frozen
# NAMED_TOOLS registry, which also lists tools well beyond Lean Core's current scope
# (record_task, stage_action, ...).
EXPOSED_TOOLS = ("cancel_event", "complete_task", "confirm_event", "get_ai_cost", "get_attendance", "get_brief",
                 "get_schedule", "get_source_health", "get_system_overview", "get_tasks", "get_waiting",
                 "plan_schedule", "record_event", "record_task", "record_waiting", "reschedule_task", "snooze",
                 "update_waiting")

assert set(EXPOSED_TOOLS) <= set(NAMED_TOOLS), "EXPOSED_TOOLS must be a subset of the frozen NAMED_TOOLS contract"
# Reads and internal task commands only (P0, plus P1 reschedule of the user's own task);
# nothing that sends, submits or acts outside Core (P2/P3) is exposed.
assert all(NAMED_TOOLS[name] in ("P0", "P1") for name in EXPOSED_TOOLS), "Lean Core exposes P0/P1 only"
