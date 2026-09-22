"""AssistHub Lean Core Hermes-exposed tools (read-only, P0)."""
from ..contracts import NAMED_TOOLS

# The tools this Lean Core build exposes to Hermes over MCP (see tools/mcp_server.py and
# tools/registry.py:IMPLEMENTED_TOOLS, which this is a subset of). A subset of the frozen
# NAMED_TOOLS registry, which also lists tools well beyond Lean Core's current scope
# (record_task, stage_action, ...).
EXPOSED_TOOLS = ("get_ai_cost", "get_attendance", "get_brief", "get_source_health", "get_system_overview")

assert set(EXPOSED_TOOLS) <= set(NAMED_TOOLS), "EXPOSED_TOOLS must be a subset of the frozen NAMED_TOOLS contract"
assert all(NAMED_TOOLS[name] == "P0" for name in EXPOSED_TOOLS), "Lean Core exposes P0 read tools only"
