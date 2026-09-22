# Lean Core

- `assisthub_core/contracts.py`, `assisthub_core/schema_v1.sql`: **controller-owned** shared contracts
  (ingest envelope/receipt, named tool envelope, permissions P0–P3, usage ledger, schema v1, config keys).
  Lanes import them; they never define a second public interface. Changes go through the controller.
- stdlib only, Python ≥ 3.9.
- Test: `cd core && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .`

## Hermes-exposed tools (`assisthub_core/tools/`)

Three read-only P0 tools, each returning a `contracts.make_tool_response` envelope:

- `attendance.py` — `get_attendance`. `LegacyAttendanceAPI` is an HTTP GET to the existing
  assisthub-api `/v1/attendance` (transition source; base URL/token from env, HTTP call
  injected so tests use fakes). `CoreAttendance` is a stub for the not-yet-migrated Core
  tables and always reports `unknown` with a coverage gap.
- `source_health.py` — `get_source_health`. Maps `assisthub_ops` probe observations (an
  injected `reader()`, shaped like `store.PgStore.health_view()`) to a green/yellow/grey/red
  colour per AssistHub source. A stale or missing observation is yellow/grey, never green.
- `system_overview.py` — `get_system_overview`. Aggregates source health, the 3 tools'
  own availability, and pending counts; parent colour comes from CORE/IMPORTANT/OPTIONAL
  source tiers (a Lane B placeholder pending a controller-owned dependency registry).
- `feishu.py` — `is_allowed(open_id, allowlist_env, chat_type)`: pure allowlist guard,
  defense in depth in front of Hermes's own Feishu gateway allowlist. Denies on an empty
  env and denies every group chat; only a `p2p` (DM) chat_type can ever pass.
- `mcp_server.py` — `python -m assisthub_core.tools.mcp_server`: a stdlib-only MCP stdio
  server (newline-delimited JSON-RPC 2.0) exposing the 3 tools above to Hermes. See
  `hermes_config.sample.yaml` for the `mcp_servers:` snippet. Set `ASSISTHUB_MCP_FIXTURES`
  to a JSON file of `{tool_name: tool_response}` to run the server against canned
  responses instead of real backends (used by the subprocess round-trip tests).

Hermes mechanism notes (Hermes Agent v0.21.0, installed at `~/.hermes/hermes-agent`):
custom tools register via `mcp_servers:` (stdio or remote URL) in `~/.hermes/config.yaml`;
Feishu/Lark is a native gateway platform (websocket or webhook), with its own
`FEISHU_ALLOWED_USERS` / `FEISHU_GROUP_POLICY` allowlist in `~/.hermes/.env` that this
package's `is_allowed` duplicates defensively rather than relies on.
