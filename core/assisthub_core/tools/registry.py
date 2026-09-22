"""Named tool registry hosted by Core (interface frozen by controller; body owned by Lane B).

Core's `tool` op calls call_tool(name, args, ctx) and returns its result, which
must pass contracts.validate_tool_response. `name` is already checked against
contracts.NAMED_TOOLS by the server.

ctx attributes:
  ctx.reader()  -> read-only sqlite3.Connection to the Core DB (caller closes it)
  ctx.now()     -> tz-aware UTC datetime
  ctx.env       -> mapping of registered config keys (contracts.CONFIG_KEYS)
"""
from datetime import datetime, timezone

from ..contracts import make_tool_response


class ToolContext:
    def __init__(self, reader, env, now=None):
        self.reader = reader
        self.env = env
        self.now = now or (lambda: datetime.now(timezone.utc))


def call_tool(name, args, ctx):
    return make_tool_response(name, "unavailable", ctx.now().isoformat(), error="not_implemented")
