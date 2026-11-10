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
            def read():
                try:
                    result = client.open('GET', path)
                    row = result.get('session', result) if isinstance(result, dict) else None
                    if not isinstance(row, dict) or row.get('id') != r['native_sid']:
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
                if e.code in ('NATIVE_READBACK_MISMATCH', 'HERMES_PROTOCOL'): raise
                return {**receipt, 'state': r['state'], 'native_sid': None}
            retained = r['attempt_id'] is not None
            attempt = self.call(identity, 'mark_native_attempt', port, rid, r['revision'])
            outcome = 'unknown'
            if exists:
                outcome = 'owned_readback' if retained else 'collision'
            else:
                try:
                    client.open('POST', '/api/sessions', {'id': r['native_sid'], **({'title': r['title']} if r['title'] else {})})
                    if read(): outcome = 'created'
                except ApiError as e:
                    # 409 on a first create is not retained creation provenance.
                    if e.code in ('NATIVE_READBACK_MISMATCH', 'HERMES_PROTOCOL'): raise
                    if e.status == 409:
                        if not retained: outcome = 'collision'
                        else:
                            try:
                                if read(): outcome = 'owned_readback'
                            except ApiError as read_error:
                                if read_error.code in ('NATIVE_READBACK_MISMATCH', 'HERMES_PROTOCOL'): raise
                    # A lost 201 is reconciled on the next exact readback.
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
