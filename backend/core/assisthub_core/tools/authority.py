"""Current host invocation authority. No registration operation exists on the wire.

References are bearer capabilities for trusted local transports, not identity claims
or an OS sandbox. Keep them out of browser/model context and business arguments.
"""
from dataclasses import dataclass
import secrets
import threading
import time


class AuthorityDenied(PermissionError):
    pass


# Exact reviewed names; registry remains the inventory of implemented tools.
_GROUPS = {
    'assistant': ('get_tasks', 'record_task', 'complete_task', 'snooze', 'reschedule_task', 'update_task', 'reopen_task', 'get_task_tracking', 'get_waiting', 'record_waiting', 'update_waiting', 'get_schedule', 'record_event', 'confirm_event', 'cancel_event', 'plan_schedule', 'move_day_plan', 'manage_event_tracking', 'get_actions', 'stage_action', 'approve_action', 'execute_approved_action', 'cancel_action', 'get_cases', 'record_case', 'update_case'),
    'memory': ('get_context', 'upsert_context', 'close_context', 'withdraw_context'),
    'office': ('get_inbox', 'get_email_thread', 'sync_email_items', 'reconcile_mail'),
    'school': ('get_attendance', 'get_moodle_assignments', 'sync_source_tasks', 'sync_source_events', 'sync_timetable', 'search_moodle', 'read_moodle', 'get_moodle_assignment_bundle', 'get_moodle_changes', 'export_moodle_materials'),
    'subscriptions': ('get_subscriptions', 'manage_subscription_reminder', 'record_subscription', 'record_subscription_observation'),
    'system': ('get_source_health', 'get_system_overview', 'get_ai_cost'),
    'summary': ('get_brief',),
}
CAPABILITIES = {name: (domain, name) for domain, names in _GROUPS.items() for name in names}
# No lossy mcp__ alias parsing. Native callers map original raw pairs explicitly.
BRIEF_INPUTS = ('get_tasks', 'get_waiting', 'get_schedule', 'get_actions', 'get_attendance',
                'get_moodle_assignments', 'get_inbox', 'get_ai_cost', 'get_system_overview', 'get_context')


@dataclass(frozen=True)
class HostIdentity:
    principal: str
    profile: str
    account: str
    task_scope: str
    generation: int


class HostAuthority:
    """Host constructs current() and permits(identity, domain, operation).

    Both callbacks must be local current-state projections (no network/Store lock).
    Identity changes invalidate existing references, including ABA generations.
    """
    def __init__(self):
        self._bindings = {}
        self._lock = threading.RLock()

    def register(self, *, current, permits, ttl=300, catalog=None):
        identity = current()
        if (type(identity) is not HostIdentity or not callable(permits) or
                any(type(x) is not str or not x for x in (identity.principal, identity.profile, identity.account, identity.task_scope)) or
                type(identity.generation) is not int or identity.generation < 1 or not 0 < ttl <= 86400):
            raise ValueError('invalid_host_authority_binding')
        ref = secrets.token_urlsafe(32)
        with self._lock:
            self._bindings[ref] = (identity, current, permits, time.monotonic() + ttl, frozenset(CAPABILITIES.values() if catalog is None else catalog))
        return ref

    def revoke(self, ref):
        with self._lock:
            self._bindings.pop(ref, None)

    def renew(self, ref, ttl=300):
        # Explicit host lease maintenance; never resurrect revoked/stale refs.
        self.identity(ref)
        if not 0 < ttl <= 86400: raise ValueError('invalid_ttl')
        with self._lock:
            row = self._bindings.get(ref)
            if row is None: raise AuthorityDenied('binding_revoked')
            self._bindings[ref] = (*row[:3], time.monotonic()+ttl, row[4])

    def proof(self, ref, nonce):
        import hmac, hashlib
        self.identity(ref)
        if type(nonce) is not str or not 16 <= len(nonce) <= 128:
            raise AuthorityDenied('invalid_connection_challenge')
        return hmac.new(ref.encode(), nonce.encode(), hashlib.sha256).hexdigest()

    def identity(self, ref):
        """Resolve a current host identity without granting an operation."""
        with self._lock:
            row = self._bindings.get(ref) if type(ref) is str else None
        try:
            if row is not None:
                identity, current, _, deadline, _ = row
                if time.monotonic() < deadline and current() == identity:
                    with self._lock:
                        if self._bindings.get(ref) is row:
                            return identity
        except Exception:
            pass
        raise AuthorityDenied('current_host_authority_required')

    def require(self, ref, capability):
        with self._lock:
            row = self._bindings.get(ref) if type(ref) is str else None
        try:
            if row is not None:
                identity, current, permits, deadline, catalog = row
                if (capability in catalog and time.monotonic() < deadline and current() == identity and
                        permits(identity, *capability) is True and current() == identity):
                    with self._lock:
                        if self._bindings.get(ref) is row:
                            return identity
        except Exception:
            pass
        raise AuthorityDenied('current_host_authority_required')

    def require_tool(self, ref, name):
        capability = CAPABILITIES.get(name)
        if capability is None:
            raise AuthorityDenied('unmapped_tool')
        identity = self.require(ref, capability)
        return identity

    def tool_names(self, ref, inventory):
        result = []
        for name in inventory:
            try:
                self.require_tool(ref, name)
                result.append(name)
            except AuthorityDenied:
                pass
        return result


def bind_local_client(server, *, current, permits, ttl=300, timeout=10):
    """Runnable trusted startup factory; server registers, client only carries ref."""
    from ..core_protocol import CoreClient
    ref = server.tool_authority.register(current=current, permits=permits, ttl=ttl)
    return CoreClient(server.socket_path, timeout=timeout, binding_ref=ref)

class GuardedWriter:
    """The only supported registry mutation port. Construct during host setup."""
    def __init__(self, store, authority, reference):
        from ..memory_service import _writer_fence
        if type(authority) is not HostAuthority:
            raise ValueError('local_current_authority_required')
        self.store, self.authority, self.reference = store, authority, reference
        self.fence = _writer_fence(store)

    def __call__(self, name, args, now, **binding):
        with self.fence:
            self.authority.require_tool(self.reference, name)
            return self.store.command(name, args, now, **binding)


class CoreAuthorityProxy:
    """Native host only: IPC validation outside Store/fences."""
    def __init__(self, socket_path):
        from ..core_protocol import CoreClient
        self.client = CoreClient(socket_path)

    def require(self, ref, capability):
        result = self.client.call('invocation_authority', dict(binding_ref=ref, capability=list(capability)))
        return HostIdentity(**result['identity'])

    def proof(self, ref, nonce):
        return self.client.call('invocation_authority', dict(binding_ref=ref, nonce=nonce))['proof']

    def require_tool(self, ref, name):
        return self.require(ref, CAPABILITIES[name])
