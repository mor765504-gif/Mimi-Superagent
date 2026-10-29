"""Native source projection via host-owned volatile bindings.

Installation and registration are in-process host operations, not IPC APIs.
The host-side context holds the shared fence through the consumer effect.
The remote projection helper is only a sequential read and cannot fence effects.
"""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
import os
import threading

from assisthub_core.core_protocol import CoreSession
from deploy.mimi_cli.enterprise_binding import HostBinding, TrustedProjection, _valid, _text


class NativeEnterpriseIdentityBindings:
    """Host-owned mappings bound to an already verified, live material source.

    ``authority`` is the actual T01-P AuthorityPort for this principal. Host
    registration asserts mapping; source socket requests never register it.
    """
    def __init__(self, material_authority, *, fence=None, store=None):
        self.material_authority = material_authority
        self.fence = fence
        if fence is not None:
            from assisthub_core.notification_delivery import NotificationFence
            if (type(fence) is not NotificationFence or store is None or
                    os.path.realpath(fence.path) != os.path.realpath(store.db_path + '.notification-fence') or
                    material_authority.effect_fence is not None):
                raise ValueError('enterprise_fence_mismatch')
            # Install during host construction, before accepting requests.
            material_authority.effect_fence = fence
        self._entries = {}
        self._current = {}
        self._retired = set()
        self._generation = {}

    def register(self, native_binding, *, customer, principal, session, generation, role, authority):
        binding = HostBinding(customer, principal, session, generation)
        if not _valid(binding) or not _text(role) or not callable(getattr(authority, 'current', None)):
            raise ValueError('invalid_enterprise_host_binding')
        a = self.material_authority
        with a._fence(), a.lock:
            row = a._grant(native_binding)
            selector = native_binding['selector']
            if selector in self._retired or selector in self._entries:
                raise ValueError('native_source_already_used')
            native_key = (row['event']['sender'], row['event']['profile'])
            if generation <= self._generation.get(native_key, 0):
                raise ValueError('enterprise_generation_not_advanced')
            previous = self._current.get(native_key)
            if previous is not None:
                self._entries.pop(previous, None)
                self._retired.add(previous)
            self._entries[selector] = (dict(native_binding), native_key, binding, role, authority)
            self._current[native_key] = selector
            self._generation[native_key] = generation

    def revoke(self, selector):
        with self.material_authority._fence(), self.material_authority.lock:
            entry = self._entries.pop(selector, None)
            self._retired.add(selector)
            if entry and self._current.get(entry[1]) == selector:
                self._current.pop(entry[1])

    @contextmanager
    def session_context(self, selector):
        """Hold fence and material lock through the consumer transaction."""
        if self.fence is None or not _text(selector):
            yield None
            return
        try:
            from assisthub_core.enterprise_auth.grants import FencedAuthorityPort
        except ImportError:
            yield None
            return
        a = self.material_authority
        with a._fence(), a.lock:
            row = a.grants.get(selector)
            entry = self._entries.get(selector)
            if row is None or entry is None:
                yield None
                return
            provider = entry[4]
            if type(provider) is not FencedAuthorityPort or provider.effect_fence is not self.fence:
                yield None
                return
            try:
                a._grant(entry[0])
            except (PermissionError, ValueError):
                yield None
                return
            source = _HeldProjectionSource(self, selector)
            current = source.current()
            try:
                yield (source, current.binding) if current is not None else None
            finally:
                source.active = False

    def read(self, row):
        """Called with the material authority lock held; fresh authority each time."""
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
        entry = self._entries.get(row['binding']['selector'])
        if entry is None or entry[0] != row['binding'] or entry[1] != (row['event']['sender'], row['event']['profile']):
            return None
        _, _, binding, role, provider = entry
        try:
            snapshot = provider.current()
            if (not isinstance(snapshot, AuthoritySnapshot) or snapshot.principal != binding.principal or
                    type(snapshot.active) is not bool or type(snapshot.grants) is not tuple or
                    any(not isinstance(g, Grant) or not isinstance(g.expires_at, datetime) or
                        g.expires_at.tzinfo is None or g.expires_at.utcoffset() is None for g in snapshot.grants)):
                return None
            grants = []
            for grant in snapshot.grants:
                item = asdict(grant)
                item['expires_at'] = grant.expires_at.isoformat()
                grants.append(item)
            return {'version': 'enterprise-native-projection/1', 'binding': asdict(binding),
                    'role': role, 'authority': {'principal': snapshot.principal,
                                               'active': snapshot.active, 'grants': grants}}
        except Exception:
            return None


class NativeProjectionSource:
    def __init__(self, session, selector):
        if not isinstance(session, CoreSession):
            raise TypeError('held_core_session_required')
        if not _text(selector):
            raise ValueError('native_selector_required')
        self._session, self._selector = session, selector

    def current(self):
        try:
            value = self._session.material_authority('enterprise_projection', {'selector': self._selector})
            return _decode_projection(value)
        except Exception:
            return None


def _decode_projection(value):
    try:
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
        if (type(value) is not dict or set(value) != {'version', 'binding', 'role', 'authority'} or
                value['version'] != 'enterprise-native-projection/1' or not _text(value['role'])):
            return None
        b, a = value['binding'], value['authority']
        if (type(b) is not dict or set(b) != {'customer','principal','session','generation'} or
                type(a) is not dict or set(a) != {'principal','active','grants'} or
                type(a['active']) is not bool or type(a['grants']) is not list):
            return None
        binding = HostBinding(**b)
        if not _valid(binding) or a['principal'] != binding.principal:
            return None
        grants = []
        for item in a['grants']:
            if type(item) is not dict or set(item) != {'domain','principal','role','object_kind','object_id','action','expires_at','revoked'}:
                return None
            values = dict(item)
            values['expires_at'] = datetime.fromisoformat(values['expires_at'])
            grants.append(Grant(**values))
        return TrustedProjection(binding, value['role'], AuthoritySnapshot(a['principal'], a['active'], tuple(grants)))
    except Exception:
        return None

class _HeldProjectionSource:
    def __init__(self, bindings, selector):
        self.bindings, self.selector = bindings, selector
        self.active = True
        self.thread = threading.get_ident()

    def current(self):
        a = self.bindings.material_authority
        try:
            if not self.active or threading.get_ident() != self.thread:
                return None
            row = a.grants.get(self.selector)
            entry = self.bindings._entries.get(self.selector)
            if row is None or entry is None:
                return None
            a._grant(entry[0])
            return _decode_projection(self.bindings.read(row))
        except Exception:
            return None

    def native_profile(self):
        """Profile from the verified native source under the held context."""
        if self.current() is None:
            return None
        row = self.bindings.material_authority.grants.get(self.selector)
        return row['event']['profile'] if row is not None else None


@contextmanager
def native_session_context(session, selector):
    """Fail closed: an IPC projection cannot fence a later enterprise effect."""
    NativeProjectionSource(session, selector).current()
    yield None
