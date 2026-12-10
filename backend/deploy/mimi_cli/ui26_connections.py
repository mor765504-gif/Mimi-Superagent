"""Host composition, not a second database writer or credential setup command."""
from adapters.ui26_connections import (
    BilibiliSource, CalendarSource, ConnectionService, GmailSource,
    RemoteWecomSource, SystemdUnit, WecomSource, ZoteroSource,
)


def compose(store, *, sources, grants, clock=None):
    """I0 calls within the existing Core service host with its existing Store.

    sources and grants are host maps keyed (principal, profile). No environment
    defaults, private-store reads, credential changes or external calls on boot.
    All five concrete adapters are imported here for actual host composition.
    """
    # Refuse sharing a mutable runtime/controller across owner/source boundaries.
    owners = set()
    controls = set()
    native_adapters = set()
    remote_bindings = set()
    for scope, entries in sources.items():
        if len(scope) != 2 or not all(isinstance(x, str) and x for x in scope):
            raise ValueError('source_scope_invalid')
        for source, runtime in entries.items():
            if id(runtime) in owners:
                raise ValueError('source_runtime_must_be_scope_owned')
            owners.add(id(runtime))
            if isinstance(runtime, WecomSource):
                if id(runtime.adapter) in native_adapters:
                    raise ValueError('wecom_adapter_must_be_scope_owned')
                native_adapters.add(id(runtime.adapter))
            if isinstance(runtime, RemoteWecomSource):
                if runtime.profile != scope[1] or source != 'wecom':
                    raise ValueError('wecom_remote_scope_mismatch')
                client = runtime.client
                key = client.binding_key
                if key in remote_bindings:
                    raise ValueError('wecom_adapter_must_be_scope_owned')
                remote_bindings.add(key)
            control = getattr(runtime, 'lifecycle', None)
            if isinstance(control, SystemdUnit):
                key = (control.user, control.unit)
                if key in controls:
                    raise ValueError('host_unit_must_be_source_dedicated')
                controls.add(key)
    return ConnectionService(store, sources, grants, **({'clock': clock} if clock else {}))


class ConnectionHost:
    """Exact proposed Core host-only op handler for I0 registration.

    selector is a host-configured opaque selector, never an owner assertion.
    Existing CoreServiceHost.call must forward only on its privileged socket.
    """
    def __init__(self, service, identities):
        self.service, self.identities = service, identities

    def call(self, request, *, privileged=False):
        from adapters.ui26_connections import ConnectionError
        from assisthub_core.preferences import PreferenceError
        try:
            return self._call(request, privileged=privileged)
        except (ConnectionError, PreferenceError) as exc:
            # Keep domain code/readback across Core's fixed generic IPC errors.
            return {'connection_error': {'status': exc.status, 'code': exc.code,
                                         'details': exc.details}}

    def _call(self, request, *, privileged=False):
        from adapters.ui26_connections import ConnectionError
        if not privileged:
            raise ConnectionError('host_channel_required', 403)
        if (not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}
                or not isinstance(request['selector'], str)
                or not isinstance(request['args'], dict)):
            raise ConnectionError('host_request_invalid', 400)
        identity = self.identities.get(request['selector'])
        if identity is None:
            raise ConnectionError('host_selector_unknown', 403)
        if request['operation'] == 'list' and not request['args']:
            return self.service.list(identity)
        if request['operation'] == 'capability_preferences' and not request['args']:
            return self.service.capability_preferences(identity)
        if request['operation'] == 'update_capability_preference':
            return self.service.update_capability_preference(identity, request['args'])
        if request['operation'] == 'action':
            return self.service.action(identity, request['args'])
        raise ConnectionError('host_operation_invalid', 400)
