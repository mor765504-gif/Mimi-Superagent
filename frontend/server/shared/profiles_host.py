"""Optional I0 composition. Authority stays in the existing Core Store."""
import threading
from urllib.parse import quote
from assisthub_core.ui26_profiles import ProfilesService, ProfileError, NativeReadback
from server.shared.transport import ApiError


class ProfilesHost:
    def __init__(self, core_host, *, selectors, identity_for, scopes,
                 admission_transport=None, lineage_verifier=None):
        self.selectors, self.identity_for = dict(selectors), identity_for
        self.transport, self.verifier = admission_transport, lineage_verifier
        self.services, self.clients, self.ports = {}, {}, {}
        self.guard = threading.Lock()
        self.locks = {}
        for scope, config in scopes.items():
            if scope not in selectors:
                raise ValueError('profile_scope_requires_selector')
            config = dict(config)
            clients = config.pop('clients')
            port = config.pop('native_port')
            self.services[scope] = ProfilesService(core_host.store, principal=scope[0],
                core_profile=scope[1], native_port=port, **config)
            if set(self.services[scope]._bindings.values()) - set(clients):
                raise ValueError('profile_client_missing')
            self.clients[scope], self.ports[scope] = dict(clients), port

    def scope(self, identity):
        scope = (identity.get('principal'), identity.get('profile'))
        current = self.identity_for(self.selectors.get(scope)) if scope in self.selectors else None
        if not identity.get('authenticated') or not current or current.get('authenticated') is not True or (current.get('principal'), current.get('profile')) != scope:
            raise ApiError(401, 'AUTH_REQUIRED', 'Current host identity required')
        if scope not in self.services:
            raise ApiError(403, 'PROFILE_UNAVAILABLE', 'Profile scope unavailable')
        return scope

    def call(self, identity, operation, *args, **kwargs):
        scope = self.scope(identity)
        try:
            return getattr(self.services[scope], operation)(*args, **kwargs)
        except ProfileError as e:
            raise ApiError(e.status, e.code, 'Session authority: ' + e.code) from e

    def capture_authority(self, identity, sid):
        scope = self.scope(identity)
        return self.call(identity, 'capture_route_fence', self.ports[scope], sid)

    def bindings(self, identity):
        result = self.call(identity, 'bindings')
        configured = callable(self.transport) and result['issuer_configured']
        return {**result, 'chat_entry': {'configured': configured,
            'reason': None if configured else ('admission_unconfigured' if not callable(self.transport) else 'issuer_unconfigured')}}

    def provision(self, identity, bot_id, request_key, title='', bootstrap=False):
        scope = self.scope(identity)
        receipt = self.call(identity, 'bootstrap' if bootstrap else 'reserve', bot_id,
                            request_key, **({} if bootstrap else {'title': title}))
        return self._provision_receipt(identity, receipt)

    def _provision_receipt(self, identity, receipt, parent=None):
        scope = self.scope(identity)
        rid = receipt['route_id']
        with self.guard:
            lock = self.locks.setdefault((scope, rid), threading.Lock())
        with lock:
            port = self.ports[scope]
            r = self.call(identity, 'reservation', port, rid)
            if r['state'] == 'active':
                return {**receipt, **self.call(identity, 'resolve', r['effective_native_sid'])}
            client = self.clients[scope][r['hermes_profile']]
            path = '/api/sessions/' + quote(r['native_sid'], safe='')
            parent_config = self.services[scope].config_revision
            def check_parent():
                if parent:
                    current = self.call(identity, 'resolve', parent['resolved_alias_sid'])
                    authority = ('route_id', 'hermes_profile', 'authorization_generation')
                    if (any(current[k] != parent[k] for k in authority)
                            or self.services[scope].config_revision != parent_config):
                        raise ApiError(403, 'PARENT_AUTHORIZATION_CHANGED', 'Parent authority changed')
            def read():
                try:
                    result = client.open('GET', path)
                    row = result.get('session', result) if isinstance(result, dict) else None
                    if (not isinstance(row, dict) or row.get('id') != r['native_sid']
                            or (parent and row.get('parent_session_id') != parent['resolved_alias_sid'])):
                        raise ApiError(502, 'NATIVE_READBACK_MISMATCH', 'Exact native session readback required')
                    return True
                except ApiError as e:
                    if e.status == 404: return False
                    raise
            # No Store transaction spans native I/O. A precise 404 permits one
            # retry of atomic native create with the SAME persisted SID/title.
            try:
                exists = read()
            except ApiError as e:
                if e.status in (401, 403) or e.code in ('NATIVE_READBACK_MISMATCH', 'HERMES_PROTOCOL'): raise
                return {**receipt, 'state': r['state'], 'native_sid': None}
            retained = r['attempt_id'] is not None
            attempt = self.call(identity, 'mark_native_attempt', port, rid, r['revision'])
            outcome = 'unknown'
            if exists:
                outcome = 'owned_readback' if retained else 'collision'
            else:
                try:
                    check_parent()
                    self.call(identity, 'reservation', port, rid)
                    target = '/api/sessions/' + quote(parent['resolved_alias_sid'], safe='') + '/fork' if parent else '/api/sessions'
                    client.open('POST', target, {'id': r['native_sid'], **({'title': r['title']} if r['title'] else {})})
                    if read(): outcome = 'created'
                except ApiError as e:
                    # 409 on a first create is not retained creation provenance.
                    if e.status in (401, 403) or e.code in ('NATIVE_READBACK_MISMATCH', 'HERMES_PROTOCOL'): raise
                    if e.status == 409:
                        if not retained: outcome = 'collision'
                        else:
                            try:
                                if read(): outcome = 'owned_readback'
                            except ApiError as read_error:
                                if read_error.code in ('NATIVE_READBACK_MISMATCH', 'HERMES_PROTOCOL'): raise
                    # A lost 201 is reconciled on the next exact readback.
            check_parent()
            return {**receipt, **self.call(identity, 'complete_native', port,
                NativeReadback(rid, attempt['attempt_id'], r['native_sid'], r['hermes_profile'], outcome), attempt['revision'])}

    def create_session(self, identity, body):
        if not isinstance(body, dict) or set(body) - {'request_key', 'bot_id', 'title'}:
            raise ApiError(400, 'INVALID_SESSION', 'Only request key, seat and title are accepted')
        row = self.provision(identity, body.get('bot_id', 'mimi'), body.get('request_key'), body.get('title', ''))
        return (200 if row['state'] == 'active' else 202), {'route': row,
            'session': {'id': row['native_sid']} if row['state'] == 'active' else None}

    def native_for(self, identity):
        from server.shared.profile_transport import RoutedHermesClient
        self.scope(identity)
        return RoutedHermesClient(self, dict(identity))

    def observe(self, event, *, identity):
        self.scope(identity)
        parent, child = event.get('origin_session_id'), event.get('payload', {}).get('session_id')
        if not parent or not child or self.verifier is None: return
        route = self.call(identity, 'resolve', parent)
        if route['native_sid'] == child: return
        # Events keep the original alias across repeated compaction. Only the
        # current head may be advanced, after native lineage verification.
        parent = route['native_sid']
        scope = self.scope(identity)
        def verify(snapshot, old, new):
            self.scope(identity)
            return self.verifier(snapshot, old, new) is True
        self.call(identity, 'reconcile_lineage', self.ports[scope], route['route_id'],
                  parent, child, route['revision'], verify)


class GroupProfileSessions:
    """Host-only group effects using Core-owned reservations and profile routes."""
    def __init__(self, host, core, identity, history_projector=None):
        self.host, self.core, self.identity = host, core, dict(identity)
        self.history_projector = history_projector

    def provision(self, item, request_key=None):
        scope = self.host.scope(self.identity)
        if item['state'] == 'active':
            return self.host.call(self.identity, 'resolve', item['session_id'])
        receipt = self.host.call(self.identity, 'bind_group', self.host.ports[scope],
                                 self.core, self.identity, item['resource_id'], request_key)
        parent = self.host.call(self.identity, 'resolve', item['parent_session_id']) if item['parent_session_id'] else None
        result = self.host._provision_receipt(self.identity, receipt, parent)
        if result['state'] != 'active':
            raise ApiError(503, 'GROUP_NATIVE_OUTCOME_UNKNOWN', 'Read back using the original request key')
        return result

    def _target(self, sid):
        scope = self.host.scope(self.identity)
        item = self.core.call('session_binding', {'session_id': sid}, self.identity)
        if item is None:
            raise ApiError(403, 'GROUP_SESSION_REQUIRED', 'Owned group session required')
        route = self.host.call(self.identity, 'resolve', sid)
        return scope, item, route, self.host.clients[scope][route['hermes_profile']]

    def _recheck(self, sid, route):
        current = self.host.call(self.identity, 'resolve', sid)
        if current != route:
            raise ApiError(403, 'SESSION_AUTHORIZATION_CHANGED', 'Session authority changed during native effect')

    def _effect_lock(self, sid):
        scope = self.host.scope(self.identity)
        with self.host.guard:
            return self.host.locks.setdefault(('group-effect', scope, sid), threading.Lock())

    def rename(self, sid, name):
        with self._effect_lock(sid):
            return self._rename(sid, name)

    def _rename(self, sid, name):
        _, item, route, client = self._target(sid)
        if item['state'] != 'active' or item['name'] != name:
            raise ApiError(409, 'GROUP_CHANGED', 'Current group title required')
        path = '/api/sessions/' + quote(sid, safe='')
        row = client.open('GET', path)['session']
        self._recheck(sid, route)
        if row.get('id') != sid:
            raise ApiError(502, 'NATIVE_READBACK_MISMATCH', 'Exact native session required')
        if row.get('title') != name:
            client.open('PATCH', path, {'title': name})
            row = client.open('GET', path)['session']
        self._recheck(sid, route)
        if row.get('id') != sid or row.get('title') != name:
            raise ApiError(502, 'NATIVE_READBACK_MISMATCH', 'Title readback required')
        return row

    def delete(self, sid, request_key=None):
        with self._effect_lock(sid):
            return self._delete(sid, request_key)

    def _delete(self, sid, request_key):
        scope = self.host.scope(self.identity)
        port = self.host.ports[scope]
        if self.host.call(self.identity, 'group_delete_receipt', port, sid, request_key):
            return {'id': sid, 'deleted': True, 'already_absent': True}
        _, item, route, client = self._target(sid)
        if item['state'] != 'deleted':
            raise ApiError(409, 'GROUP_DELETE_REQUIRED', 'Core deletion required')
        path = '/api/sessions/' + quote(sid, safe='')
        def present():
            try:
                row = client.open('GET', path)['session']
                if row.get('id') != sid:
                    raise ApiError(502, 'NATIVE_READBACK_MISMATCH', 'Exact native session required')
                return True
            except ApiError as error:
                if error.status == 404:
                    return False
                raise
        exists = present()
        self._recheck(sid, route)
        if exists:
            try:
                client.open('DELETE', path)
            except ApiError as error:
                if error.status != 404:
                    raise
            if present():
                raise ApiError(502, 'DELETE_NOT_CONFIRMED', 'Session is still present')
        self._recheck(sid, route)
        self.host.call(self.identity, 'group_delete_receipt', port, sid, request_key,
                       complete=True, revision=route['revision'])
        return {'id': sid, 'deleted': True}

    def messages(self, sid):
        result = self.host.native_for(self.identity).open('GET', '/api/sessions/' + quote(sid, safe='') + '/messages')
        return self.history_projector(result) if self.history_projector else result
