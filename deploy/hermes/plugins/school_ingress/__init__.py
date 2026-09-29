"""Narrow host-only ingress port, NOT an installed Hermes hook/plugin yet.

The integration host constructs GatewayEvent from verified gateway metadata and
the current upload registry, then wraps THIS request's tool execution in turn().
Neither this module nor its trusted methods are MCP tools. A cross-process host
must implement authenticated event propagation; do not serialize this context
into model arguments or fall back to a previous event on missing metadata.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class GatewayEvent:
    sender: str
    chat: str
    profile: str
    event_id: str
    text: str
    artifact_ref: str
    selection: object = None


class TrustedSchoolIngress:
    def __init__(self, core_host, *, owner, chat):
        if not owner or not chat: raise ValueError('school_identity_unconfigured')
        self.core_host,self.owner,self.chat=core_host,owner,chat
        self._turn=ContextVar('school_trusted_turn',default=None)

    @contextmanager
    def turn(self,event):
        if (not isinstance(event,GatewayEvent) or event.sender!=self.owner or event.chat!=self.chat
                or event.profile!='secretary-school' or not event.event_id):
            raise ValueError('untrusted_school_event')
        # A turn owns its capability; a child async task cannot keep using a copied
        # context after the enclosing turn closes because the cell is invalidated.
        cell={'active':True,'key':None}
        token=self._turn.set(cell)
        try:
            cell['key']=self.core_host.trusted_enrollment(sender=event.sender,profile=event.profile,
                event_id=event.event_id,text=event.text,artifact_ref=event.artifact_ref,selection=event.selection)
            yield
        finally:
            cell['active']=False
            self._turn.reset(token)

    def enrollment_key(self):
        cell=self._turn.get()
        return cell['key'] if cell and cell['active'] else None


class PrivilegedSchoolCore:
    """Construct only inside the authenticated, Core-user gateway host.

    Explicit host path only: no environment discovery and no worker fallback.
    Never pass this object or socket access to the MCP process.
    """
    def __init__(self, host_socket_path=None):
        from assisthub_core.core_protocol import CoreClient, CoreError
        if not host_socket_path:
            raise CoreError('SERVICE_UNAVAILABLE', 'school_host_socket_unconfigured')
        self._client = CoreClient(host_socket_path)

    def register_artifact(self, **args):
        return self._client.learning_host('register_artifact', args)

    def trusted_enrollment(self, **args):
        return self._client.learning_host('trusted_enrollment', args)

    def skills_release(self, operation, args):
        # Confirmation and release dependencies belong to this privileged host.
        # This method is deliberately absent from the public MCP dispatch table.
        return self._client.skills_release(operation, args)
