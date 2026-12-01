"""Managed orchestration tools; disabled until the gateway is explicitly configured."""
# The plugin loader uses a generated module name. Share the exact context
# module imported by the native gateway hooks, not a second relative copy.
from copy import deepcopy
import json
from mimi_orchestration.gateway import METHODS, METHOD_DESCRIPTIONS, dispatch_tool


def register(ctx):
    for method, fields in METHODS.items():
        def handler(args, _method=method, **kwargs):
            effective_args = {} if args is None and not METHODS[_method] else args
            return dispatch_tool(_method, effective_args)
        ctx.register_tool(
            name='mimi_' + method, toolset='mimi_orchestration',
            schema={'name': 'mimi_' + method,
                    'description': METHOD_DESCRIPTIONS[method],
                    'parameters': {'type': 'object', 'properties': deepcopy(fields),
                                   'required': list(fields), 'additionalProperties': False}},
            handler=handler)
    from adapters.plugin_gateway.chat_tools import dispatch_current_chat_app
    ctx.register_tool(
        name='mimi_mcp_app_read', toolset='mimi_orchestration',
        schema={
            'name': 'mimi_mcp_app_read',
            'description': 'Request the read-only view from an already authorized MCP App. Use only a known exact tool key; this never connects or authorizes an app.',
            'parameters': {
                'type': 'object',
                'properties': {'tool_key': {'type': 'string'}, 'arguments': {'type': 'object'}},
                'required': ['tool_key', 'arguments'],
                'additionalProperties': False,
            },
        },
        handler=lambda args: json.dumps(dispatch_current_chat_app(args)),
    )
