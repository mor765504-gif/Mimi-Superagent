"""Offline host double: real handlers, no authenticated ingress or live ports."""
import os
import socket

from adapters.intelligence.client import client_from_env
from adapters.resources.mcp_bootstrap import StdioBinding


def _check(env):
    def forbidden(*args, **kwargs):
        raise AssertionError('network forbidden')
    socket.socket.connect = forbidden
    socket.create_connection = forbidden
    socket.getaddrinfo = forbidden
    if 'P34_AMBIENT_SECRET' in os.environ or 'AZURE_OPENAI_API_KEY' in os.environ:
        raise AssertionError('ambient secret leaked')
    client_from_env(env)  # Validate actual client configuration without calling it.


def research(*, socket_path, scope, env):
    from adapters.public_research.mcp_server import ResearchMCPServer
    from adapters.public_research.web import WebAdapter
    _check(env)
    return StdioBinding(ResearchMCPServer.from_core(socket_path, scope=scope,
                       web=WebAdapter(None), github=None), lambda: None)


def ebooks(*, socket_path, scope, env):
    from adapters.ebook_acquire.mcp_server import EbookMCPServer
    _check(env)
    return StdioBinding(EbookMCPServer.from_core(socket_path, scope=scope, sources=[]), lambda: None)


def invalid_binding(**kwargs):
    return object()


def raises_private_error(**kwargs):
    raise RuntimeError('DO-NOT-PRINT-PRIVATE-FACTORY-DETAILS')
