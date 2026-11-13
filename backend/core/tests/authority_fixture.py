"""Explicit current trusted host binding for isolated business fixtures only."""
from assisthub_core.tools.authority import HostAuthority, HostIdentity, CAPABILITIES

def trusted_tools(names=None, *, principal="legacy", scope="shared", account="fixture-account"):

    allowed = frozenset(CAPABILITIES if names is None else names)
    authority = HostAuthority()
    identity = HostIdentity(principal, 'default', account, scope, 1)
    ref = authority.register(current=lambda:identity, permits=lambda i,d,o:o in allowed)
    return dict(authority=authority, binding_ref=ref)


def bind_server(server, *, principal='legacy', scope='shared'):
    from assisthub_core.tools.authority import bind_local_client, HostIdentity
    identity = HostIdentity(principal, 'default', 'fixture-account', scope, 1)
    return bind_local_client(server, current=lambda:identity, permits=lambda i,d,o:o in CAPABILITIES)


def school_binding(core, owner):
    authority=HostAuthority()
    identity=HostIdentity(owner,'secretary-school',core.moodle_gateway.host['account_ref'],core.tool_scope,1)
    ref=authority.register(current=lambda:identity,permits=lambda i,d,o:(d,o) in CAPABILITIES.values())
    core.tool_authority=authority
    return ref


def client_for(server, socket_path=None, **kwargs):
    client=bind_server(server,principal=server.tool_owner_ref,scope=server.tool_scope)
    if socket_path is not None:client.socket_path=str(socket_path)
    for key,value in kwargs.items():setattr(client,key,value)
    return client


def setup_school_runtime(core):
    from types import SimpleNamespace
    from assisthub_core.tools.authority import HostIdentity
    gateway=core.moodle_gateway
    identity=HostIdentity(core.moodle_gateway_owner_ref or core.tool_owner_ref,'secretary-school',
        gateway.host['account_ref'] if gateway else 'fixture-account',core.tool_scope,1)
    ref=core.tool_authority.register(current=lambda:identity,permits=lambda i,d,o:o in CAPABILITIES)
    return SimpleNamespace(reference=ref,close=lambda:core.tool_authority.revoke(ref))


def startup():
    import os
    from pathlib import Path
    from assisthub_core.server import main
    def setup(core):
        client=client_for(core)
        receipt=Path(os.environ['TEST_INVOCATION_RECEIPT'])
        receipt.write_text(client.binding_ref);receipt.chmod(0o600)
    main(trusted_host_setup=setup)


def setup_runtime_with_receipt(core):
    import os
    from pathlib import Path
    binding=setup_school_runtime(core)
    if os.environ.get('TEST_INVOCATION_RECEIPT'):
        receipt=Path(os.environ['TEST_INVOCATION_RECEIPT'])
        receipt.write_text(client_for(core).binding_ref);receipt.chmod(0o600)
    return binding
