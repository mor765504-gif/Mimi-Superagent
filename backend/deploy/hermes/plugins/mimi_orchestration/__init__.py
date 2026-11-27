"""Managed orchestration tools; disabled until the gateway is explicitly configured."""
# The plugin loader uses a generated module name. Share the exact context
# module imported by the native gateway hooks, not a second relative copy.
from copy import deepcopy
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
