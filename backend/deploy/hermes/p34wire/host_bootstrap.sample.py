"""P34-HOST installation contract for Hermes default only.

The implementation now lives in adapters/p34_host/assisthub_p34_host.py.
Install that package from the reviewed sidecar release, with its audited config,
private ingress state, separate Lark env, and scoped Core socket access. This file
is a review/reference shim, not a way to create authenticated events. Missing
configuration must fail closed; no env message id / RPC id / random UUID is an
acceptable substitute for the gateway's authenticated current turn.

The profile factories return canonical StdioBinding(handler, trusted_ingress).
The default ingress plugin supplies a signed per-call bridge. The privileged
canonical-handler subclasses verify it; the no-argument callback conservatively
returns None and supplies no cached identity. selected-provider env is passed explicitly
for P2; Lark credentials are read separately, never inherited from gateway env.
See README.md and SOCKET_ACCESS.md for the deployment and acceptance boundaries.
"""


def default_research(*, socket_path, scope, env):
    from adapters.p34_host.assisthub_p34_host import default_research as factory
    return factory(socket_path=socket_path, scope=scope, env=env)


def default_ebooks(*, socket_path, scope, env):
    from adapters.p34_host.assisthub_p34_host import default_ebooks as factory
    return factory(socket_path=socket_path, scope=scope, env=env)
