"""Explicit trusted host factory contract; no synthetic ingress or default ports."""
import argparse
from dataclasses import dataclass
import importlib
import os
import re
import sys

from .mcp_stdio import run


@dataclass(frozen=True)
class StdioBinding:
    handler: object
    # Host callback called for each message, with no model JSON arguments.
    # Returns a fresh authenticated event key, or None to reject new work.
    trusted_ingress: object


def main(handler_type, *, scopes, dependency_check=None, argv=None):
    parser = argparse.ArgumentParser(description='Host-assembled P34 stdio MCP')
    parser.add_argument('--bootstrap', help='Trusted Python module:factory (not model input)')
    parser.add_argument('--socket')
    parser.add_argument('--scope', choices=scopes)
    args = parser.parse_args(argv)
    try:
        if not args.bootstrap:
            raise RuntimeError('host_bootstrap_required')
        if not args.socket or not args.scope:
            raise RuntimeError('host_socket_and_scope_required')
        if dependency_check is not None:
            dependency_check()
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*', args.bootstrap):
            raise RuntimeError('host_bootstrap_invalid')
        module, name = args.bootstrap.split(':')
        try:
            factory = getattr(importlib.import_module(module), name)
        except Exception:
            raise RuntimeError('host_bootstrap_unavailable') from None
        from adapters.intelligence.stdio_env import selected_luna_env
        env = selected_luna_env(os.environ)
        try:
            binding = factory(socket_path=args.socket, scope=args.scope, env=env)
        except Exception:
            raise RuntimeError('host_bootstrap_failed') from None
        if (not isinstance(binding, StdioBinding) or not isinstance(binding.handler, handler_type)
                or not callable(binding.trusted_ingress)):
            raise RuntimeError('host_binding_invalid')
        try:
            run(binding.handler, trusted_ingress=binding.trusted_ingress)
        except Exception:
            raise RuntimeError('stdio_host_runtime_failed') from None
        return 0
    except RuntimeError as error:
        print('p34wire startup: ' + str(error), file=sys.stderr)
        return 2
