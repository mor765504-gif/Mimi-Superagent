"""C1-backed ownership over the kernel's existing default-profile SessionDB."""
from contextlib import contextmanager
from deploy.mimi_cli.ui26_host import NativeSessionOwnership


class C1NativeSessionOwnership(NativeSessionOwnership):
    def __init__(self, profiles, native_db, principal, profile):
        from server.shared.profiles_host import ProfilesHost
        if profiles is not None and (type(profiles) is not ProfilesHost or (principal, profile) not in profiles.services):
            raise ValueError('current_c1_profiles_required')
        if not callable(getattr(native_db, '_read_all', None)) or not callable(getattr(native_db, '_execute_write', None)):
            raise ValueError('native_session_store_required')
        super().__init__({(principal, profile): native_db})
        self.profiles = profiles
        self.scope = (principal, profile)
        self.store = profiles.services[self.scope].store if profiles is not None else None

    def bind_profiles(self, profiles):
        from server.shared.profiles_host import ProfilesHost
        if self.profiles is not None or type(profiles) is not ProfilesHost or self.scope not in profiles.services:
            raise ValueError('current_c1_profiles_required')
        self.profiles = profiles
        self.store = profiles.services[self.scope].store

    def _route(self, identity, sid):
        if self.profiles.scope(identity) != self.scope:
            raise PermissionError('c1_scope_unavailable')
        service = self.profiles.services[self.scope]
        from assisthub_core.ui26_profiles import ProfileError
        try:
            with self.store._lock:
                route = service._public(service._resolve(sid))
        except ProfileError as exc:
            raise PermissionError('c1_current_default_session_required') from exc
        if (route['state'] != 'active' or not route['available'] or
                route['native_sid'] != sid or route['hermes_profile'] != 'default'):
            raise PermissionError('c1_current_default_session_required')
        return route

    def sessions(self, identity):
        if self.profiles.scope(identity) != self.scope:
            raise PermissionError('c1_scope_unavailable')
        service = self.profiles.services[self.scope]
        with self.store._lock:
            routes = [service._public(service._route(row[0])) for row in service.conn.execute(
                'SELECT route_id FROM ui26_profile_routes WHERE principal=? AND core_profile=?', self.scope)]
        candidates = [r['native_sid'] for r in routes if r['state'] == 'active' and r['available']
                      and r['hermes_profile'] == 'default' and r['native_sid']]
        db, _ = self._store(identity)
        return [sid for sid in candidates if db._read_all(
            "SELECT id FROM sessions WHERE id=? AND source='api_server'", (sid,))]

    def generation(self, identity, sid):
        route = self._route(identity, sid)
        return route['authorization_generation']

    @contextmanager
    def hold(self, identity, sid, generation=None):
        route = self._route(identity, sid)
        if generation is not None and route['authorization_generation'] != generation:
            raise PermissionError('c1_generation_changed')
        fence = self.profiles.capture_authority(identity, sid)
        facts = dict(identity, allowed_sessions=[sid])
        with fence.hold(self.store, facts, sid):
            current = self.profiles.services[self.scope]._resolve(sid)
            if (current['effective_native_sid'] != sid or current['hermes_profile'] != 'default' or
                    current['authorization_generation'] != route['authorization_generation']):
                raise PermissionError('c1_generation_changed')
            yield

    def validate_locked(self, sid, generation):
        current = self.profiles.services[self.scope]._resolve(sid)
        if (current['effective_native_sid'] != sid or current['hermes_profile'] != 'default' or
                current['authorization_generation'] != generation):
            raise PermissionError('c1_generation_changed')

    def inbox_message_locked(self, identity, sid, seat, generation, message_id):
        """Read native message while the caller holds this route's C1 fence.

        This method deliberately never acquires the non-reentrant Core Store
        lock. The caller must have entered ``hold(identity, sid, generation)``
        and must not call a Core RPC while holding it.
        """
        if ((identity.get('principal'), identity.get('profile')) != self.scope or
                identity.get('authenticated') is not True or
                sid not in (identity.get('allowed_sessions') or ()) or
                seat not in (identity.get('allowed_seats') or ()) or
                not isinstance(message_id, str) or not message_id.isdecimal()):
            raise PermissionError('inbox_scope_denied')
        service = self.profiles.services[self.scope]
        route = service._public(service._resolve(sid))
        if (route['state'] != 'active' or not route['available'] or
                route['native_sid'] != sid or route['hermes_profile'] != 'default' or
                route['bot_id'] != seat or route['authorization_generation'] != generation):
            raise PermissionError('inbox_route_changed')
        db, _ = self._store(identity)
        rows = db._read_all(
            "SELECT m.id,m.session_id,m.role,m.content FROM messages m "
            "JOIN sessions s ON s.id=m.session_id WHERE m.id=? AND m.session_id=? "
            "AND s.source='api_server'", (int(message_id), sid))
        if (len(rows) != 1 or rows[0]['role'] not in ('user', 'assistant') or
                not isinstance(rows[0]['content'], str) or not rows[0]['content'].strip()):
            raise PermissionError('inbox_message_unavailable')
        return dict(principal=self.scope[0], profile=self.scope[1], seat_id=seat,
                    session_id=sid, message_id=str(rows[0]['id']),
                    event_id=str(rows[0]['id']), title=rows[0]['content'],
                    content=rows[0]['content'])

    def message(self, identity, sid, event_id):
        if type(event_id) is not str or not event_id.isdecimal():
            raise PermissionError('native_message_id_required')
        db, _ = self._store(identity)
        with self.hold(identity, sid):
            rows = db._read_all('SELECT id,session_id,role,content FROM messages WHERE id=? AND session_id=?',
                                (int(event_id), sid))
        if len(rows) != 1 or rows[0]['role'] != 'user' or not isinstance(rows[0]['content'], str):
            raise PermissionError('current_native_user_message_required')
        return dict(id=str(rows[0]['id']), session_id=sid, role='user', content=rows[0]['content'])
