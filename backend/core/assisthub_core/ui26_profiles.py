"""Durable owner-scoped web routes and server-only native turn admission.

Host constructs one service from trusted identity/configuration and an opaque
native port capability. No public auth dictionaries, sockets, environment reads,
network clients, key loading, or second Store. The capability is an in-process
composition boundary, NOT proof of socket credentials/UID. Future transport must
establish its peer independently before using it. Never serialize turn envelopes
to browsers. Body bytes must be the FINAL native wire body, after all rewrites.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import secrets
import time
import threading

from .contracts import canonical_json
from .groups import _text as group_text

PURPOSE = 'assisthub.ui26.native-turn.v1'
AUDIENCE = 'hermes.native.ui26'


class ProfileError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _require(condition, code, status=409):
    if not condition:
        raise ProfileError(status, code)


def _text(value, maximum=256):
    _require(isinstance(value, str) and bool(value.strip()) and len(value) <= maximum
             and not any(ord(c) < 32 for c in value), 'INVALID_INPUT', 400)
    return value


def _digest(value):
    return hashlib.sha256(canonical_json(value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class NativeReadback:
    """Host adapter observation, never parsed from browser JSON.

    owned_readback requires retained reservation/attempt provenance, not merely
    a native title/id/409. collision is terminal; unknown retains the reserved SID.
    Host may use created only for a successful create with exact readback.
    """
    route_id: str
    attempt_id: str
    native_sid: str
    hermes_profile: str
    outcome: str


class _RouteFence:
    """Host-only, single-use same-Store authorization linearization point.

    This object is not a browser ticket or admitted native turn. No callback,
    transaction, RPC or native history lookup occurs while hold owns Store lock.
    """
    __slots__ = ('_service', '_store', '_conn', '_scope', '_sid', '_route',
                 '_config', '_bindings', '_use', '_used')

    def __init__(self, service, sid, route):
        self._service, self._store, self._conn = service, service.store, service.conn
        self._scope = (service.principal, service.core_profile)
        self._sid = sid
        self._route = tuple(route[k] for k in ('route_id', 'revision', 'authorization_generation', 'hermes_profile'))
        self._config = service.config_revision
        self._bindings = tuple(sorted(service._bindings.items()))
        self._use, self._used = threading.Lock(), False

    @contextmanager
    def hold(self, store, identity, session_id):
        _require(self._use.acquire(blocking=False), 'FENCE_ALREADY_USED', 409)
        try:
            _require(not self._used, 'FENCE_ALREADY_USED', 409)
            self._used = True
            _require(store is self._store, 'FENCE_STORE_MISMATCH', 403)
            with store._lock:
                self._validate_locked(store, identity, session_id)
                yield
        finally:
            self._use.release()

    def _validate_locked(self, store, identity, session_id):
        _require(isinstance(identity, dict) and identity.get('authenticated') is True
                 and (identity.get('principal'), identity.get('profile')) == self._scope
                 and session_id == self._sid
                 and isinstance(identity.get('allowed_sessions'), (list, tuple))
                 and session_id in identity['allowed_sessions'], 'FENCE_SCOPE_MISMATCH', 403)
        service = self._service
        _require(service.store is store and service.conn is self._conn and store.conn is self._conn,
                 'FENCE_STORE_MISMATCH', 403)
        _require((service.principal, service.core_profile) == self._scope, 'FENCE_SCOPE_MISMATCH', 403)
        _require(service.config_revision == self._config
                 and tuple(sorted(service._bindings.items())) == self._bindings, 'CONFIG_CHANGED', 403)
        route = service._resolve(self._sid)
        _require(tuple(route[k] for k in ('route_id', 'revision', 'authorization_generation', 'hermes_profile'))
                 == self._route, 'ROUTE_FENCE_CHANGED', 409)

    def commit_attachment(self, store, identity, session_id, prepared, submission):
        """Consume this fence for the one fixed host attachment transaction."""
        from adapters.multimodal.ui26_materials import AttachmentCommit, commit_attachment_locked
        from .store import PreparedOriginal
        _require(type(prepared) is PreparedOriginal and type(submission) is AttachmentCommit,
                 'INVALID_ATTACHMENT_COMMIT', 400)
        _require(self._use.acquire(blocking=False), 'FENCE_ALREADY_USED', 409)
        try:
            _require(not self._used, 'FENCE_ALREADY_USED', 409)
            self._used = True
            _require(store is self._store, 'FENCE_STORE_MISMATCH', 403)
            with store._lock:
                self._validate_locked(store, identity, session_id)
                current = self._service._resolve(session_id)
                _require(current['effective_native_sid'] == session_id and current['hermes_profile'] == 'default',
                         'FENCE_SCOPE_MISMATCH', 403)
                _require(submission.binding == (identity['principal'], identity['profile'], session_id),
                         'FENCE_SCOPE_MISMATCH', 403)
                return commit_attachment_locked(store, prepared, submission)
        finally:
            self._use.release()

    def commit_materials_effect(self, store, identity, session_id, effect):
        """One fixed attachment effect at the current C1 linearization point."""
        from adapters.multimodal.ui26_materials import MaterialsEffect, materials_effect_locked
        _require(type(effect) is MaterialsEffect, 'INVALID_MATERIAL_EFFECT', 400)
        _require(self._use.acquire(blocking=False), 'FENCE_ALREADY_USED', 409)
        try:
            _require(not self._used, 'FENCE_ALREADY_USED', 409)
            self._used = True
            _require(store is self._store, 'FENCE_STORE_MISMATCH', 403)
            with store._lock:
                self._validate_locked(store, identity, session_id)
                current = self._service._resolve(session_id)
                _require(current['effective_native_sid'] == session_id and current['hermes_profile'] == 'default',
                         'FENCE_SCOPE_MISMATCH', 403)
                _require(effect.binding == (identity['principal'], identity['profile'], session_id),
                         'FENCE_SCOPE_MISMATCH', 403)
                return materials_effect_locked(store, effect)
        finally:
            self._use.release()


class ProfilesService:
    """Fixed host authority, distinct creation SID, current head and auth epoch.

    Routes.native_sid is immutable reservation provenance; public native_sid is
    the current effective head. revision fences routing/concurrency, whereas
    authorization_generation fences admitted operation authority. Rotation
    preserves that generation; revocation advances it. Pending envelopes require
    exact revision. Accepted operations require exact generation/current config.
    """
    def __init__(self, store, *, principal, core_profile, bindings,
                 config_revision, native_port, issuer_id=None, issuer_key=None,
                 clock=time.time):
        self.store, self.conn = store, store.conn
        self.principal, self.core_profile = _text(principal), _text(core_profile)
        _require(isinstance(bindings, dict) and set(bindings) <= {'mimi', 'a3'}
                 and all({'mimi': 'default', 'a3': 'maint'}[k] == v
                         for k, v in bindings.items()), 'INVALID_CONFIG', 400)
        self._bindings = dict(bindings)
        self.config_revision = _text(config_revision)
        _require(native_port is not None and not isinstance(native_port, (dict, str, bytes, bool, int)),
                 'INVALID_PORT', 400)
        self._port = native_port
        _require((issuer_id is None and issuer_key is None) or
                 (isinstance(issuer_id, str) and bool(issuer_id.strip()) and len(issuer_id) <= 256
                  and not any(ord(c) < 32 for c in issuer_id) and isinstance(issuer_key, bytes) and len(issuer_key) >= 32),
                 'INVALID_ISSUER_CONFIG', 400)
        self.issuer_id, self._key, self.clock = issuer_id, issuer_key, clock

    def _peer(self, port):
        _require(port is self._port, 'NATIVE_PORT_REQUIRED', 403)

    def _issuer(self):
        _require(self._key is not None, 'ISSUER_UNCONFIGURED', 503)

    def _now(self):
        stamp = self.clock()
        _require(type(stamp) in (int, float) and math.isfinite(stamp), 'INVALID_CLOCK', 503)
        return stamp

    @contextmanager
    def _transaction(self, write=True):
        with self.store._lock:
            _require(not self.conn.in_transaction, 'OUTERMOST_TRANSACTION_REQUIRED')
            self.conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield
                self.conn.execute('COMMIT')
            except BaseException:
                self.conn.execute('ROLLBACK')
                raise

    def _one(self, sql, args):
        cur = self.conn.execute(sql, args)
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row)) if row else None

    def _route(self, route_id):
        r = self._one('SELECT * FROM ui26_profile_routes WHERE route_id=? AND principal=? AND core_profile=?',
                      (route_id, self.principal, self.core_profile))
        _require(r is not None, 'ROUTE_NOT_FOUND', 404)
        return r

    def _available(self, r):
        return self._bindings.get(r['bot_id']) == r['hermes_profile']

    def _active(self, r, revision=None):
        _require(self._available(r), 'PROFILE_UNAVAILABLE', 403)
        _require(r['state'] == 'active', 'ROUTE_UNAVAILABLE', 403)
        if revision is not None:
            _require(type(revision) is int and revision == r['revision'], 'REVISION_CONFLICT')

    def _expected(self, r, revision):
        _require(type(revision) is int and revision == r['revision'], 'REVISION_CONFLICT')
        _require(self._available(r), 'PROFILE_UNAVAILABLE', 403)
        _require(r['state'] not in ('revoked', 'conflict'), 'ROUTE_UNAVAILABLE', 403)

    def _public(self, r):
        available = self._available(r)
        return {**{k: r[k] for k in ('route_id', 'bot_id', 'hermes_profile', 'state', 'revision', 'authorization_generation')},
                'available': available,
                'native_sid': r['effective_native_sid'] if available and r['state'] == 'active' else None}

    def bindings(self):
        """Read-only browser projection; never bootstrap on GET."""
        with self._transaction(False):
            routes = [self._public(self._route(row[0])) for row in self.conn.execute(
                'SELECT route_id FROM ui26_profile_routes WHERE principal=? AND core_profile=? ORDER BY created_at,route_id',
                (self.principal, self.core_profile)).fetchall()]
            allowed = [row[0] for row in self.conn.execute(
                "SELECT a.native_sid,r.bot_id,r.hermes_profile FROM ui26_profile_aliases a "
                "JOIN ui26_profile_routes r USING(route_id) WHERE r.principal=? AND "
                "r.core_profile=? AND r.state='active' AND a.hermes_profile=r.hermes_profile "
                "ORDER BY a.native_sid", (self.principal, self.core_profile)).fetchall()
                if self._bindings.get(row[1]) == row[2]]
            return {'bindings': dict(self._bindings), 'config_revision': self.config_revision,
                    'issuer_configured': self._key is not None, 'routes': routes, 'allowed_sessions': allowed}

    def resolve(self, native_sid):
        with self._transaction(False):
            sid = _text(native_sid)
            return {**self._public(self._resolve(sid)), 'resolved_alias_sid': sid}

    def capture_route_fence(self, port, native_sid):
        """Capture current owned route authority for one local host operation.

        The opaque native port is mandatory. Capture is outside the consumer's
        Store critical section; hold rechecks without starting a nested BEGIN.
        """
        self._peer(port)
        sid = _text(native_sid)
        with self.store._lock:
            return _RouteFence(self, sid, self._resolve(sid))

    def _resolve(self, sid):
        alias = self._one('SELECT * FROM ui26_profile_aliases WHERE native_sid=?', (sid,))
        _require(alias is not None, 'SESSION_UNAVAILABLE', 403)
        r = self._route(alias['route_id'])
        self._active(r)
        _require(alias['hermes_profile'] == r['hermes_profile'], 'PROFILE_MISMATCH', 403)
        return r

    def reserve(self, bot_id, request_key, *, title=''):
        return self._reserve('create', bot_id, request_key, title)

    def bootstrap(self, bot_id, request_key):
        return self._reserve('bootstrap', bot_id, request_key, '')

    def _reserve(self, operation, bot_id, request_key, title):
        bot_id, request_key = _text(bot_id), _text(request_key)
        _require(isinstance(title, str) and len(title) <= 80 and
                 not any(ord(c) < 32 for c in title), 'INVALID_INPUT', 400)
        fingerprint = _digest([operation, bot_id, title])
        with self._transaction():
            return self._reserve_locked(operation, bot_id, request_key, title, fingerprint)

    def _reserve_locked(self, operation, bot_id, request_key, title, fingerprint, native_sid=None):
        prior = self._one('SELECT * FROM ui26_profile_creates WHERE principal=? AND core_profile=? AND operation=? AND request_key=?',
                          (self.principal, self.core_profile, operation, request_key))
        if prior:
            _require(prior['fingerprint'] == fingerprint, 'REQUEST_KEY_REUSED')
            r = self._route(prior['route_id'])
        else:
            _require(bot_id in self._bindings, 'PROFILE_UNAVAILABLE', 403)
            r = self._one('SELECT * FROM ui26_profile_routes WHERE principal=? AND core_profile=? AND bot_id=? AND bootstrap_slot=?',
                          (self.principal, self.core_profile, bot_id, 'initial')) if operation == 'bootstrap' else None
            if r is None:
                rid, sid, now = 'route_' + secrets.token_hex(16), native_sid or 'ui26_' + secrets.token_hex(24), self._now()
                self.conn.execute('INSERT INTO ui26_profile_routes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (rid, self.principal, self.core_profile, bot_id, self._bindings[bot_id], sid, sid, 1,
                     'pending_native', 1, self.config_revision, title,
                     'initial' if operation == 'bootstrap' else None, None, now, now))
                self.conn.execute('INSERT INTO ui26_profile_aliases VALUES (?,?,?,?,?)',
                                  (sid, rid, self._bindings[bot_id], None, now))
                r = self._route(rid)
            self.conn.execute('INSERT INTO ui26_profile_creates VALUES (?,?,?,?,?,?,?)',
                (self.principal, self.core_profile, operation, request_key, fingerprint,
                 'create_' + secrets.token_hex(16), r['route_id']))
            prior = self._one('SELECT * FROM ui26_profile_creates WHERE principal=? AND core_profile=? AND operation=? AND request_key=?',
                              (self.principal, self.core_profile, operation, request_key))
        return {**self._public(r), 'operation_id': prior['operation_id']}

    def bind_group(self, port, groups, identity, resource_id, request_key):
        """Bind only a Core-owned reserved SID, using the original request key."""
        self._peer(port)
        request_key = group_text(request_key, 'request_key')
        _require(groups.store is self.store, 'GROUP_STORE_MISMATCH', 403)
        _require(identity.get('authenticated') is True and
                 (identity.get('principal'), identity.get('profile')) ==
                 (self.principal, self.core_profile), 'GROUP_SCOPE_MISMATCH', 403)
        with self._transaction():
            item = groups._get(self.conn, resource_id, self.principal, self.core_profile)
            _require(item['state'] != 'deleted', 'GROUP_DELETED', 410)
            request = self._one('SELECT * FROM ui26_group_requests WHERE owner_ref=? AND profile=? AND request_key=?',
                                (self.principal, self.core_profile, request_key))
            _require(request is not None and request['resource_id'] == resource_id
                     and request['receipt_json'] is None, 'GROUP_RESERVATION_REQUIRED', 403)
            parent = self._public(self._resolve(item['parent_session_id'])) if item['parent_session_id'] else None
            bot = parent['bot_id'] if parent else ('mimi' if 'mimi' in self._bindings else next(iter(self._bindings), None))
            _require(bot in self._bindings, 'PROFILE_UNAVAILABLE', 403)
            receipt_key = 'group:' + _digest([request_key])
            prior = self._one("SELECT * FROM ui26_profile_creates WHERE principal=? AND core_profile=? AND operation='create' AND request_key=?",
                              (self.principal, self.core_profile, receipt_key))
            if prior:
                # Core already checked the immutable original request body.
                # Keep its saved fingerprint, including receipts from older hosts.
                route = self._route(prior['route_id'])
                self._expected(route, route['revision'])
                _require(route['native_sid'] == item['session_id'] and route['bot_id'] == bot
                         and route['hermes_profile'] == self._bindings[bot]
                         and route['title'] == item['name'], 'GROUP_BINDING_MISMATCH', 403)
                _require(route['config_revision'] == self.config_revision, 'CONFIG_CHANGED', 403)
                return {**self._public(route), 'operation_id': prior['operation_id']}
            parent_authority = {k: parent[k] for k in
                                ('route_id', 'bot_id', 'hermes_profile', 'authorization_generation')} if parent else None
            fingerprint = _digest(['create', bot, item['name'], item['session_id'],
                                   item['parent_session_id'], parent_authority, self.config_revision])
            return self._reserve_locked('create', bot, receipt_key,
                                        item['name'], fingerprint, item['session_id'])

    def group_delete_receipt(self, port, sid, key, *, complete=False, revision=None):
        """Confirmed native delete and revocation share one durable Core commit."""
        self._peer(port)
        key = group_text(key, 'request_key')
        with self._transaction(complete):
            alias = self._one('SELECT * FROM ui26_profile_aliases WHERE native_sid=?', (sid,))
            _require(alias is not None, 'SESSION_UNAVAILABLE', 403)
            route = self._route(alias['route_id'])
            request = self._one('SELECT * FROM ui26_group_requests WHERE owner_ref=? AND profile=? AND request_key=?',
                                (self.principal, self.core_profile, key))
            receipt = json.loads(request['receipt_json']) if request and request['receipt_json'] else None
            _require(receipt and receipt['session_id'] == sid and receipt['state'] == 'deleted',
                     'GROUP_DELETE_REQUIRED', 403)
            receipt_key = 'group-delete:' + _digest([key])
            prior = self._one("SELECT * FROM ui26_profile_creates WHERE principal=? AND core_profile=? AND operation='create' AND request_key=?",
                              (self.principal, self.core_profile, receipt_key))
            if prior:
                _require(prior['route_id'] == route['route_id'] and
                         prior['fingerprint'] == _digest([sid, key]), 'REQUEST_KEY_REUSED')
                return True
            self._active(route, revision if complete else None)
            if not complete:
                return False
            self.conn.execute("UPDATE ui26_profile_routes SET state='revoked',revision=revision+1,authorization_generation=authorization_generation+1,updated_at=? WHERE route_id=?",
                              (self._now(), route['route_id']))
            self.conn.execute("UPDATE ui26_profile_turns SET state='invalidated' WHERE route_id=? AND state='issued'", (route['route_id'],))
            self.conn.execute('INSERT INTO ui26_profile_creates VALUES (?,?,?,?,?,?,?)',
                              (self.principal, self.core_profile, 'create', receipt_key, _digest([sid, key]),
                               'delete_' + secrets.token_hex(16), route['route_id']))
            return True

    def reservation(self, port, route_id):
        """Host-only provision target; native_sid is the ORIGINAL reserved SID.

        effective_native_sid is separate. Never provision a rotation head using
        a create receipt; original attempt/readback provenance stays unchanged.
        """
        self._peer(port)
        with self._transaction(False):
            r = self._route(route_id)
            self._expected(r, r['revision'])
            return {k: r[k] for k in ('route_id', 'native_sid', 'hermes_profile', 'revision', 'state', 'title', 'attempt_id', 'effective_native_sid', 'authorization_generation')}

    def mark_native_attempt(self, port, route_id, expected_revision):
        """Commit BEFORE external provision. Retries keep the same attempt/SID."""
        self._peer(port)
        with self._transaction():
            r = self._route(route_id)
            self._expected(r, expected_revision)
            _require(r['state'] != 'active', 'ALREADY_ACTIVE')
            if r['attempt_id'] is None:
                self.conn.execute("UPDATE ui26_profile_routes SET attempt_id=?,state='unknown_native_outcome',revision=revision+1,updated_at=? WHERE route_id=?",
                                  ('attempt_' + secrets.token_hex(16), self._now(), route_id))
            r = self._route(route_id)
            return {k: r[k] for k in ('route_id', 'native_sid', 'hermes_profile', 'revision', 'attempt_id')}

    def complete_native(self, port, observation, expected_revision):
        self._peer(port)
        _require(type(observation) is NativeReadback, 'TRUSTED_READBACK_REQUIRED', 403)
        with self._transaction():
            r = self._route(observation.route_id)
            self._expected(r, expected_revision)
            _require(r['attempt_id'] is not None and observation.attempt_id == r['attempt_id'], 'NATIVE_NOT_ATTEMPTED')
            _require(observation.native_sid == r['native_sid'] and observation.hermes_profile == r['hermes_profile'],
                     'READBACK_MISMATCH')
            _require(observation.outcome in ('created', 'owned_readback', 'collision', 'unknown'), 'INVALID_READBACK', 400)
            _require(r['state'] != 'active', 'ALREADY_ACTIVE')
            state = {'created': 'active', 'owned_readback': 'active', 'collision': 'conflict',
                     'unknown': 'unknown_native_outcome'}[observation.outcome]
            self.conn.execute('UPDATE ui26_profile_routes SET state=?,revision=revision+1,updated_at=? WHERE route_id=?',
                              (state, self._now(), r['route_id']))
            return self._public(self._route(r['route_id']))

    def reconcile_lineage(self, port, route_id, parent_sid, new_sid, expected_revision, verifier):
        """Host validator checks real native lineage outside Store lock/transaction.

        parent_sid MUST be the captured current effective head; only a new,
        unclaimed child can advance it. Replayed/ancestor/sibling/stale edges
        fail closed. Successful rotation advances revision, not auth generation.

        verifier(snapshot, parent_sid, new_sid) is trusted composition, NOT a JSON
        verified flag. Snapshot carries no mutable references or authority input.
        """
        self._peer(port)
        parent_sid, new_sid = _text(parent_sid), _text(new_sid)
        with self._transaction(False):
            r = self._resolve(parent_sid)
            _require(r['route_id'] == route_id, 'LINEAGE_MISMATCH', 403)
            self._active(r, expected_revision)
            _require(parent_sid == r['effective_native_sid'], 'LINEAGE_HEAD_CONFLICT')
            snapshot = {k: r[k] for k in ('route_id', 'revision', 'hermes_profile',
                        'effective_native_sid', 'authorization_generation')}
            snapshot['reserved_native_sid'] = r['native_sid']
        _require(callable(verifier) and verifier(dict(snapshot), parent_sid, new_sid) is True,
                 'LINEAGE_UNVERIFIED', 403)
        with self._transaction():
            r = self._resolve(parent_sid)
            _require(r['route_id'] == route_id, 'LINEAGE_MISMATCH', 403)
            self._active(r, expected_revision)
            _require(parent_sid == r['effective_native_sid'], 'LINEAGE_HEAD_CONFLICT')
            old = self._one('SELECT * FROM ui26_profile_aliases WHERE native_sid=?', (new_sid,))
            # Never move backwards to an owned ancestor or adopt a sibling.
            _require(old is None, 'ALIAS_CONFLICT')
            self.conn.execute('INSERT INTO ui26_profile_aliases VALUES (?,?,?,?,?)',
                              (new_sid, route_id, r['hermes_profile'], parent_sid, self._now()))
            self.conn.execute('UPDATE ui26_profile_routes SET effective_native_sid=?,revision=revision+1,updated_at=? WHERE route_id=?',
                              (new_sid, self._now(), route_id))
            return self._public(self._route(route_id))

    def revoke(self, port, route_id, expected_revision):
        self._peer(port)
        with self._transaction():
            r = self._route(route_id)
            _require(type(expected_revision) is int and r['revision'] == expected_revision, 'REVISION_CONFLICT')
            if r['state'] != 'revoked':
                self.conn.execute("UPDATE ui26_profile_routes SET state='revoked',revision=revision+1,authorization_generation=authorization_generation+1,updated_at=? WHERE route_id=?",
                                  (self._now(), route_id))
                self.conn.execute("UPDATE ui26_profile_turns SET state='invalidated' WHERE route_id=? AND state='issued'", (route_id,))
            return self._public(self._route(route_id))

    def _request(self, sid, method, path, body):
        _text(sid)
        _require(method == 'POST' and path in ('/api/sessions/' + sid + '/chat',
                 '/api/sessions/' + sid + '/chat/stream') and isinstance(body, bytes), 'INVALID_TURN_REQUEST', 400)
        return {'native_sid': sid, 'method': method, 'path': path,
                'body_digest': hashlib.sha256(body).hexdigest()}

    def _envelope(self, claims):
        return {'claims': claims, 'signature': hmac.new(self._key,
                canonical_json(claims).encode('utf-8'), hashlib.sha256).hexdigest()}

    def issue_turn(self, port, request_key, native_sid, method, path, body, *, ttl=60):
        """Server-only, purpose limited. No generic payload signing API."""
        self._peer(port)
        self._issuer()
        request_key = _text(request_key)
        _require(type(ttl) is int and 1 <= ttl <= 120, 'INVALID_TTL', 400)
        request = self._request(native_sid, method, path, body)
        with self._transaction():
            r = self._resolve(native_sid)
            _require(native_sid == r['effective_native_sid'], 'STALE_SESSION')
            intent = {**request, 'route_id': r['route_id'], 'revision': r['revision'],
                      'hermes_profile': r['hermes_profile'], 'authorization_generation': r['authorization_generation'], 'config_revision': self.config_revision, 'ttl': ttl}
            fingerprint = _digest(intent)
            prior = self._one('SELECT * FROM ui26_profile_turns WHERE principal=? AND core_profile=? AND request_key=?',
                              (self.principal, self.core_profile, request_key))
            if prior:
                _require(prior['fingerprint'] == fingerprint, 'REQUEST_KEY_REUSED')
                _require(prior['state'] == 'issued', 'TURN_ALREADY_ADMITTED')
                claims = json.loads(prior['claims_json'])
                _require(claims['expires_at'] > self._now(), 'TURN_EXPIRED', 403)
                _require(claims['issuer_id'] == self.issuer_id, 'ISSUER_CHANGED', 403)
                return self._envelope(claims)
            now, oid = self._now(), 'turn_' + secrets.token_hex(16)
            claims = {**intent, 'version': 1, 'purpose': PURPOSE, 'audience': AUDIENCE,
                      'issuer_id': self.issuer_id, 'principal': self.principal,
                      'core_profile': self.core_profile, 'operation_id': oid, 'event_id': oid,
                      'issued_at': now, 'expires_at': now + ttl, 'nonce': secrets.token_hex(24)}
            self.conn.execute('INSERT INTO ui26_profile_turns VALUES (?,?,?,?,?,?,?,?,NULL)',
                              (oid, self.principal, self.core_profile, request_key, fingerprint,
                               r['route_id'], canonical_json(claims), 'issued'))
            return self._envelope(claims)

    def _current_claims(self, claims, *, admission=False):
        _require(claims['principal'] == self.principal and claims['core_profile'] == self.core_profile,
                 'TURN_SCOPE_MISMATCH', 403)
        _require(claims['config_revision'] == self.config_revision, 'CONFIG_CHANGED', 403)
        r = self._resolve(claims['native_sid'])
        self._active(r, claims['revision'] if admission else None)
        _require(claims['authorization_generation'] == r['authorization_generation'], 'AUTHORIZATION_CHANGED', 403)
        _require(r['route_id'] == claims['route_id'] and r['hermes_profile'] == claims['hermes_profile'],
                 'TURN_ROUTE_MISMATCH', 403)
        return r

    def _descriptor(self, claims, *, admission=False):
        # native_sid/revision/method/path/digest describe the immutable admitted
        # request. effective_native_sid/routing_revision are CURRENT continuation
        # fields, not authorization to replay that request at a rewritten path.
        r = self._current_claims(claims, admission=admission)
        issued = {k: claims[k] for k in ('operation_id', 'event_id', 'principal', 'core_profile',
                'route_id', 'revision', 'authorization_generation', 'hermes_profile', 'native_sid', 'method', 'path', 'body_digest')}
        return {**issued, 'effective_native_sid': r['effective_native_sid'], 'routing_revision': r['revision']}

    def admit_turn(self, port, envelope, native_sid, hermes_profile, method, path, body):
        self._peer(port)
        self._issuer()
        request = self._request(native_sid, method, path, body)
        _require(isinstance(envelope, dict) and set(envelope) == {'claims', 'signature'} and
                 isinstance(envelope['claims'], dict) and isinstance(envelope['signature'], str), 'INVALID_ENVELOPE', 403)
        claims = envelope['claims']
        try:
            expected = self._envelope(claims)['signature']
            _require(hmac.compare_digest(expected, envelope['signature']), 'INVALID_SIGNATURE', 403)
            _require(claims['version'] == 1 and claims['purpose'] == PURPOSE and claims['audience'] == AUDIENCE
                     and claims['issuer_id'] == self.issuer_id, 'INVALID_PURPOSE', 403)
            _require(all(claims[k] == v for k, v in request.items()) and claims['hermes_profile'] == hermes_profile,
                     'TURN_REQUEST_MISMATCH', 403)
            with self._transaction():
                # Check time after acquiring the writer fence, at consumption.
                now = self._now()
                _require(claims['issued_at'] <= now < claims['expires_at'] and
                         0 < claims['expires_at'] - claims['issued_at'] <= 120, 'TURN_EXPIRED', 403)
                row = self._one('SELECT * FROM ui26_profile_turns WHERE operation_id=?', (claims['operation_id'],))
                _require(row is not None and row['claims_json'] == canonical_json(claims), 'TURN_UNKNOWN', 403)
                descriptor = self._descriptor(claims, admission=True)
                _require(row['state'] == 'issued', 'TURN_REPLAY', 403)
                self.conn.execute("UPDATE ui26_profile_turns SET state='admitted' WHERE operation_id=?", (row['operation_id'],))
                return descriptor
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ProfileError(403, 'INVALID_ENVELOPE') from None

    def validate_operation(self, port, operation_id):
        """Current effect/result/recovery gate; reference never admits a new turn.

        Caller must use at the actual effect/release boundary. C1 does not cancel
        existing background tasks or make external effects atomic with revocation.
        """
        self._peer(port)
        with self._transaction(False):
            row = self._one('SELECT * FROM ui26_profile_turns WHERE operation_id=? AND principal=? AND core_profile=?',
                            (operation_id, self.principal, self.core_profile))
            _require(row is not None, 'TURN_UNKNOWN', 403)
            _require(row['state'] in ('admitted', 'unknown', 'completed'), 'TURN_NOT_ADMITTED', 403)
            return {**self._descriptor(json.loads(row['claims_json'])),
                    'state': row['state'], 'result_ref': row['result_ref']}

    def record_outcome(self, port, operation_id, *, state, result_ref=None):
        self._peer(port)
        _require(state in ('unknown', 'completed') and (result_ref is None or
                 isinstance(result_ref, str) and result_ref.startswith('core-ref:') and len(result_ref) <= 256),
                 'INVALID_OUTCOME', 400)
        with self._transaction():
            row = self._one('SELECT * FROM ui26_profile_turns WHERE operation_id=? AND principal=? AND core_profile=?',
                            (operation_id, self.principal, self.core_profile))
            _require(row is not None, 'TURN_UNKNOWN', 403)
            _require(row['state'] in ('admitted', 'unknown', 'completed'), 'TURN_NOT_ADMITTED', 403)
            if row['state'] == 'completed':
                _require(state == 'completed' and result_ref == row['result_ref'], 'OUTCOME_CONFLICT')
            else:
                self.conn.execute('UPDATE ui26_profile_turns SET state=?,result_ref=? WHERE operation_id=?',
                                  (state, result_ref, operation_id))
            # Recording evidence is allowed after revocation; releasing it isn't.
            return {'operation_id': operation_id, 'state': state}
