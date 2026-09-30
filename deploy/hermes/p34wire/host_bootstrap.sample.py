"""REVIEW TEMPLATE ONLY; assisthub_p34_host is NOT installed by this package.

The operator must implement _host_integrations and install an audited copy as
/opt/assisthub-lean/p34-host/assisthub_p34_host.py (root-owned, not Hermes-writable).
This sample deliberately fails closed. Never replace the resolver with cached
HERMES_SESSION_MESSAGE_ID, a constant event key, or a model-supplied request_key.
"""
from adapters.resources.mcp_bootstrap import StdioBinding


def _host_integrations(*, scope, env):
    """Implement outside P34-WIRE using the authenticated host integration.

    Return a host object with:
      trusted_ingress: no-argument callback resolving the CURRENT authenticated
        event and scope out of band; returns its stable idempotency key or None.
      context: P2 ExecutionContext with trusted owner/profile/task_scope and ONLY
        search_repositories/fetch_public_text permissions; manage per-event context
        and cancellation in host code, never derive authority from model output.
      usage_sink: durable P2 usage sink (Core submit + private recovery spool).
      github: GitHubAdapter over bounded GET-only/no-redirect host HTTP; public
        mode needs no GitHub token (construct with environ={}, no owned allowlist).
      public_text: PublicTextPort enforcing public DNS on EVERY target/redirect,
        byte/time limits and domain policy, without general web search.
      sources: actual P4 metadata/source adapters, with explicit optional P2/P3
        bindings if used; EbookService does not auto-attach an identity executor.
      download_transport, resolver, temp_dir: P4 bounded downloader ports and a
        private writable temp directory; never a login/DRM/purchase bypass.
      documents: narrow current-chat document upload/send/readback port, with its
        OWN trusted authorization/credential access, not broad gateway env reuse.

    env contains only validated selected-provider P2 configuration. Pass it to
    make_execution_port(env=env); do not read arbitrary inherited os.environ.
    No callback may authenticate itself merely because --scope says frugal.
    """
    raise NotImplementedError('P34 host integrations must be implemented and reviewed')


def _research(*, socket_path, scope, env):
    from adapters.public_research.intelligence import make_execution_port
    from adapters.public_research.mcp_server import ResearchMCPServer
    from adapters.public_research.web import WebAdapter
    host = _host_integrations(scope=scope, env=env)
    execution = make_execution_port(context=host.context, usage_sink=host.usage_sink,
        env=env, github=host.github, public_text=host.public_text)
    handler = ResearchMCPServer.from_core(socket_path, scope=scope,
        web=WebAdapter(execution, host.public_text), github=host.github)
    # If no research execution transport is enabled, deliberately use
    # WebAdapter(None): unknown + unavailable + web_search_unavailable persists.
    return StdioBinding(handler, host.trusted_ingress)


def secretary_research(*, socket_path, scope, env):
    if scope != 'secretary':
        raise ValueError('host scope mismatch')
    return _research(socket_path=socket_path, scope=scope, env=env)


def frugal_research(*, socket_path, scope, env):
    if scope != 'frugal':
        raise ValueError('host scope mismatch')
    return _research(socket_path=socket_path, scope=scope, env=env)


def frugal_ebooks(*, socket_path, scope, env):
    from adapters.ebook_acquire.mcp_server import EbookMCPServer
    if scope != 'frugal':
        raise ValueError('host scope mismatch')
    host = _host_integrations(scope=scope, env=env)
    handler = EbookMCPServer.from_core(socket_path, scope=scope, sources=host.sources,
        transport=host.download_transport, resolver=host.resolver,
        temp_dir=host.temp_dir, documents=host.documents)
    return StdioBinding(handler, host.trusted_ingress)
