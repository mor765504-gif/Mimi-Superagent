"""Core group/side mappings on the existing single-writer Store.

Host identity only. Hermes remains the session/history authority. Pending schema
is installed by I0, never silently from a browser request or this constructor.
"""
from datetime import datetime, timezone
import hashlib
import json
import uuid


class GroupError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details


def _text(value, field, maximum=256):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise GroupError(400, 'INVALID_INPUT', field + ' must be a nonempty string')
    return value.strip()


def _identity(identity):
    if not isinstance(identity, dict) or not identity.get('authenticated'):
        raise GroupError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
    return _text(identity.get('principal'), 'principal'), _text(identity.get('profile'), 'profile')


def _members(value, identity):
    if not isinstance(value, list) or len(value) > 256:
        raise GroupError(400, 'INVALID_MEMBERS', 'Expected seat_id array')
    values = sorted(set(_text(x, 'seat_id', 128) for x in value))
    if not set(values).issubset(identity.get('allowed_seats') or []):
        raise GroupError(403, 'SEAT_ACCESS_DENIED', 'Seat is not authorized by the host')
    return values


class GroupsService:
    """Concrete in-process Core service: call(operation,payload,identity).

    Use the SAME Store as CoreServiceHost. dispatch holds that Store's writer
    lock through the dispatch admission callback, ordering membership removal
    against new admissions. Callback must return an admission receipt promptly,
    not stream or wait for an entire model run, and must not re-enter Store.
    """
    OPERATIONS = frozenset(('list', 'get', 'reserve', 'activate', 'update', 'delete', 'session_access', 'session_binding'))

    def __init__(self, store):
        self.store = store

    def _get(self, conn, resource_id, owner, profile):
        row = conn.execute('SELECT * FROM ui26_groups WHERE resource_id=? AND owner_ref=? AND profile=?',
                           (resource_id, owner, profile)).fetchone()
        if row is None:
            raise GroupError(404, 'GROUP_NOT_FOUND', 'Group or side chat not found')
        columns = [x[0] for x in conn.execute('SELECT * FROM ui26_groups LIMIT 0').description]
        result = dict(zip(columns, row))
        result['members'] = json.loads(result.pop('members_json'))
        result['group_id' if result['kind'] == 'group' else 'side_id'] = result['resource_id']
        # Owner is enforced here; no owner labels cross back to the browser.
        result.pop('owner_ref')
        result.pop('profile')
        return result

    def _access(self, conn, session_id, owner, profile, identity):
        if session_id in (identity.get('allowed_sessions') or []):
            return {'session_id': session_id}
        row = conn.execute("SELECT resource_id FROM ui26_groups WHERE session_id=? AND owner_ref=? AND profile=? AND state='active'",
                           (session_id, owner, profile)).fetchone()
        if row is None:
            raise GroupError(403, 'SESSION_ACCESS_DENIED', 'Session is not authorized')
        return {'session_id': session_id}

    def call(self, operation, payload, identity):
        owner, profile = _identity(identity)
        if operation not in self.OPERATIONS or not isinstance(payload, dict):
            raise GroupError(400, 'INVALID_OPERATION', 'Unknown group operation')
        allowed = {
            'list': set(), 'get': {'resource_id'}, 'session_access': {'session_id'}, 'session_binding': {'session_id'},
            'reserve': {'kind','name','members','parent_session_id','fork_basis','request_key'},
            'activate': {'resource_id'}, 'update': {'resource_id','name','members','expected_version','request_key'},
            'delete': {'resource_id','expected_version','request_key'},
        }[operation]
        if set(payload) - allowed:
            raise GroupError(400, 'INVALID_INPUT', 'Unexpected operation fields')
        # Capture this thread's pre-existing ownership, before reentering the
        # existing fence; acquiring it here is not proof the caller held it.
        from .memory_service import _WriterFence
        writer_fence = self.store._lock
        caller_held = (isinstance(writer_fence, _WriterFence) and
                       getattr(writer_fence.local, 'depth', 0) > 0)
        with writer_fence:
            conn = self.store.conn
            if conn.in_transaction:
                if operation not in ('list','get','session_access','session_binding'):
                    raise RuntimeError('group_write_requires_outermost_transaction')
                if not caller_held:
                    raise RuntimeError('group_read_requires_held_writer_fence')
                return self._call(conn, operation, payload, identity, owner, profile)
            conn.execute('BEGIN' if operation in ('list','get','session_access','session_binding') else 'BEGIN IMMEDIATE')
            try:
                result = self._call(conn, operation, payload, identity, owner, profile)
                conn.execute('COMMIT')
                return result
            except BaseException:
                conn.execute('ROLLBACK')
                raise

    def _call(self, conn, operation, p, identity, owner, profile):
        if operation == 'list':
            return [self._get(conn, row[0], owner, profile) for row in conn.execute(
                "SELECT resource_id FROM ui26_groups WHERE owner_ref=? AND profile=? AND state='active' ORDER BY created_at,resource_id", (owner, profile)).fetchall()]
        if operation == 'get':
            return self._get(conn, _text(p.get('resource_id'), 'resource_id'), owner, profile)
        if operation == 'session_binding':
            sid=_text(p.get('session_id'), 'session_id')
            row=conn.execute('SELECT resource_id FROM ui26_groups WHERE session_id=? AND owner_ref=? AND profile=?', (sid,owner,profile)).fetchone()
            return self._get(conn,row[0],owner,profile) if row else None
        if operation == 'session_access':
            return self._access(conn, _text(p.get('session_id'), 'session_id'), owner, profile, identity)
        stamp = datetime.now(timezone.utc).isoformat()
        if operation == 'activate':
            item = self._get(conn, _text(p.get('resource_id'), 'resource_id'), owner, profile)
            if item['state'] == 'deleted':
                raise GroupError(410, 'GROUP_DELETED', 'Resource was deleted')
            conn.execute("UPDATE ui26_groups SET state='active',updated_at=? WHERE resource_id=?", (stamp, item['resource_id']))
            return self._get(conn, item['resource_id'], owner, profile)
        key = _text(p.get('request_key'), 'request_key')
        fingerprint = hashlib.sha256(json.dumps([operation, p], sort_keys=True, separators=(',',':')).encode()).hexdigest()
        prior = conn.execute('SELECT fingerprint,resource_id,receipt_json FROM ui26_group_requests WHERE owner_ref=? AND profile=? AND request_key=?', (owner, profile, key)).fetchone()
        if prior:
            if prior[0] != fingerprint:
                raise GroupError(409, 'REQUEST_KEY_REUSED', 'Request key belongs to different input')
            return json.loads(prior[2]) if prior[2] else self._get(conn, prior[1], owner, profile)
        if operation == 'reserve':
            kind, name = p.get('kind'), _text(p.get('name'), 'name', 80)
            if kind not in ('group','side'):
                raise GroupError(400, 'INVALID_KIND', 'Expected group or side')
            members = _members(p.get('members', []), identity)
            if kind == 'side' and members:
                raise GroupError(400, 'INVALID_MEMBERS', 'Side chat has no group members')
            parent, basis = p.get('parent_session_id'), p.get('fork_basis')
            if parent:
                parent = _text(parent, 'parent_session_id')
                self._access(conn, parent, owner, profile, identity)
                if kind != 'side' or basis != 'all_messages_at_fork':
                    raise GroupError(400, 'INVALID_FORK', 'Hermes supports a full-history side fork only')
            elif basis is not None:
                raise GroupError(400, 'INVALID_FORK', 'Fork requires parent_session_id')
            rid = ('group_' if kind == 'group' else 'side_') + uuid.uuid4().hex
            sid = 'ui26_' + uuid.uuid4().hex
            conn.execute('INSERT INTO ui26_groups VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         (rid,owner,profile,kind,sid,name,json.dumps(members),parent,basis,'pending',1,stamp,stamp))
            receipt = None  # reserve replay returns current provisioning state
        else:
            rid = _text(p.get('resource_id'), 'resource_id')
            item = self._get(conn, rid, owner, profile)
            if item['state'] != 'active':
                raise GroupError(410, 'GROUP_UNAVAILABLE', 'Resource is not active')
            expected = p.get('expected_version')
            if type(expected) is not int or expected < 1:
                raise GroupError(400, 'VERSION_REQUIRED', 'expected_version must be a positive integer')
            if expected != item['version']:
                raise GroupError(409, 'VERSION_CONFLICT', 'Group changed; reload before retrying', {'current': item})
            name, members, state = item['name'], item['members'], item['state']
            if operation == 'update':
                if 'name' not in p and 'members' not in p:
                    raise GroupError(400, 'INVALID_INPUT', 'No update fields')
                if 'name' in p:
                    name = _text(p['name'], 'name', 80)
                if 'members' in p:
                    if item['kind'] != 'group':
                        raise GroupError(400, 'INVALID_MEMBERS', 'Side chat has no group members')
                    members = _members(p['members'], identity)
            else:
                state = 'deleted'
            conn.execute('UPDATE ui26_groups SET name=?,members_json=?,state=?,version=version+1,updated_at=? WHERE resource_id=? AND version=?',
                         (name,json.dumps(members),state,stamp,rid,expected))
            receipt = self._get(conn,rid,owner,profile)
        conn.execute('INSERT INTO ui26_group_requests VALUES(?,?,?,?,?,?)',
                     (owner,profile,key,fingerprint,rid,json.dumps(receipt) if receipt else None))
        return receipt or self._get(conn,rid,owner,profile)

    def project(self, resource_id, identity, apply):
        """Reconcile native metadata against current Core revisions outside I/O locks."""
        with self.store._lock:
            if self.store.conn.in_transaction:
                raise RuntimeError('group_projection_requires_outermost_transaction')
        while True:
            item = self.call('get', {'resource_id': resource_id}, identity)
            if item['state'] != 'active':
                raise GroupError(410, 'GROUP_UNAVAILABLE', 'Resource is not active')
            apply(item)
            current = self.call('get', {'resource_id': resource_id}, identity)
            if current['state'] != 'active':
                raise GroupError(410, 'GROUP_UNAVAILABLE', 'Resource is not active')
            if current['version'] == item['version']:
                return current
            # Concurrent metadata writes are projected from their latest state.
            # Native I/O never holds a Core transaction or writer lock.

    def dispatch(self, payload, identity, admit):
        """Server-side membership gate at the actual U01 admission boundary."""
        owner, profile = _identity(identity)
        if not isinstance(payload, dict):
            raise GroupError(400, 'INVALID_INPUT', 'Expected group dispatch fields')
        with self.store._lock:
            conn = self.store.conn
            conn.execute('BEGIN IMMEDIATE')
            try:
                item = self._get(conn, _text(payload.get('group_id'), 'group_id'), owner, profile)
                if item['kind'] != 'group' or item['state'] != 'active' or payload.get('session_id') != item['session_id']:
                    raise GroupError(403, 'GROUP_SESSION_MISMATCH', 'Active group/session binding required')
                seat = _text(payload.get('seat_id'), 'seat_id', 128)
                if seat not in item['members']:
                    raise GroupError(403, 'MEMBER_REMOVED', 'Seat is no longer a group member')
                if seat not in (identity.get('allowed_seats') or []):
                    raise GroupError(403, 'SEAT_ACCESS_DENIED', 'Seat is not authorized by host')
                if type(payload.get('expected_version')) is not int or payload['expected_version'] != item['version']:
                    raise GroupError(409, 'VERSION_CONFLICT', 'Membership changed', {'current': item})
                result = admit({'group_id':item['resource_id'], 'session_id':item['session_id'],
                                'seat_id':seat, 'member_version':item['version']})
                conn.execute('COMMIT')
                return result
            except BaseException:
                conn.execute('ROLLBACK')
                raise
