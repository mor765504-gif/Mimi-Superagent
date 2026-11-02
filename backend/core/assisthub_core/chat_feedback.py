"""Owner-scoped message ratings on the existing Core Store/single writer.

No schema installation, second connection, model training or external mutation.
Identity and session grants must come from the trusted host on EVERY call.
"""
from datetime import datetime, timezone
import hashlib
import json
from urllib.parse import quote


class FeedbackError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise FeedbackError('invalid_' + name)
    return value


def _scope(identity, session_id):
    session_id = _text(session_id, 'session_id')
    if not isinstance(identity, dict) or identity.get('authenticated') is not True:
        raise FeedbackError('authentication_required', 401)
    owner = _text(identity.get('principal'), 'principal')
    profile = _text(identity.get('profile'), 'profile')
    sessions = identity.get('allowed_sessions')
    if not isinstance(sessions, (list, tuple)) or session_id not in sessions:
        raise FeedbackError('session_forbidden', 403)
    return owner, profile


class HermesMessageAuthorizer:
    """Concrete read adapter for Hermes' existing native Session messages API.

    Transport is host-configured and carries any upstream authentication. Native
    history IDs alone are accepted: an SSE msg_* ID is not guessed/matched by text.
    Host allowed_sessions is the ownership authority; API keys alone are not it.
    """
    def __init__(self, transport):
        self.transport = transport

    def __call__(self, identity, session_id, message_ids):
        _scope(identity, session_id)
        wanted, found, offset = set(message_ids), set(), 0
        while wanted - found:
            path = '/api/sessions/' + quote(session_id, safe='') + '/messages?limit=500&offset=' + str(offset) + '&order=oldest'
            response = self.transport.request('hermes', path)
            if not isinstance(response, dict) or response.get('session_id') != session_id or not isinstance(response.get('data'), list):
                raise FeedbackError('history_identity_unverified', 503)
            rows = response['data']
            if len(rows) > 500:
                raise FeedbackError('invalid_history_response', 503)
            for row in rows:
                if not isinstance(row, dict):
                    raise FeedbackError('invalid_history_response', 503)
                native_id = row.get('id')
                if type(native_id) not in (str, int):
                    continue
                message_id = str(native_id)
                if message_id in wanted and row.get('session_id') == session_id and row.get('role') == 'assistant' and row.get('display_kind') != 'hidden':
                    found.add(message_id)
            if len(rows) < 500:
                break
            offset += len(rows)
        if found != wanted:
            raise FeedbackError('assistant_message_not_found', 403)
        return True


class ChatFeedbackService:
    def __init__(self, store, message_authorizer, clock=None):
        if not callable(message_authorizer):
            raise ValueError('A trusted message authorizer is required')
        self.store, self.authorize = store, message_authorizer
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _check(self, identity, session_id, message_ids):
        scope = _scope(identity, session_id)
        for message_id in message_ids:
            _text(message_id, 'message_id')
        # Verifier checks actual source, before reading/replaying any owner state.
        if self.authorize(identity, session_id, message_ids) is not True:
            raise FeedbackError('message_forbidden', 403)
        return scope

    def _feedback(self, scope, session_id, message_id):
        row = self.store.conn.execute(
            'SELECT rating,version,updated_at FROM chat_feedback WHERE owner_ref=? AND profile=? AND session_id=? AND message_id=?',
            (*scope, session_id, message_id)).fetchone()
        return dict(session_id=session_id, message_id=message_id, rating=row['rating'] if row else None,
                    version=row['version'] if row else 0, updated_at=row['updated_at'] if row else None)

    def get_chat_feedback(self, identity, session_id, message_ids):
        if not isinstance(message_ids, list) or not 1 <= len(message_ids) <= 200 or len(set(map(str, message_ids))) != len(message_ids):
            raise FeedbackError('invalid_message_ids')
        scope = self._check(identity, session_id, message_ids)
        with self.store._lock:
            return {'feedback': [self._feedback(scope, session_id, mid) for mid in message_ids]}

    def set_chat_feedback(self, identity, session_id, message_id, rating, request_key, expected_version):
        if rating is not None and rating not in ('up', 'down'):
            raise FeedbackError('invalid_rating')
        if type(expected_version) is not int or expected_version < 0:
            raise FeedbackError('invalid_expected_version')
        _text(request_key, 'request_key')
        scope = self._check(identity, session_id, [message_id])
        fingerprint = hashlib.sha256(json.dumps([session_id, message_id, rating, expected_version],
                                                separators=(',', ':')).encode()).hexdigest()
        with self.store._lock:
            conn = self.store.conn
            conn.execute('BEGIN IMMEDIATE')
            try:
                current = self._feedback(scope, session_id, message_id)
                previous = conn.execute('SELECT fingerprint,receipt FROM chat_feedback_requests WHERE owner_ref=? AND profile=? AND request_key=?',
                                        (*scope, request_key)).fetchone()
                if previous:
                    if previous['fingerprint'] != fingerprint:
                        result = dict(applied=False, reason='request_key_conflict', feedback=current, request_key=request_key)
                    else:
                        result = json.loads(previous['receipt'])
                        result.update(replayed=True, current_feedback=current)
                else:
                    if current['version'] != expected_version:
                        result = dict(applied=False, reason='version_conflict', feedback=current, request_key=request_key)
                    else:
                        changed = current['rating'] != rating
                        if changed:
                            now = self.clock().astimezone(timezone.utc).isoformat()
                            conn.execute('''INSERT INTO chat_feedback VALUES (?,?,?,?,?,?,?)
                                ON CONFLICT(owner_ref,profile,session_id,message_id) DO UPDATE SET
                                rating=excluded.rating,version=excluded.version,updated_at=excluded.updated_at''',
                                (*scope, session_id, message_id, rating, expected_version + 1, now))
                        result = dict(applied=True, reason='saved' if changed else 'unchanged',
                                      feedback=self._feedback(scope, session_id, message_id), request_key=request_key)
                    conn.execute('INSERT INTO chat_feedback_requests VALUES (?,?,?,?,?,?,?)',
                                 (*scope, request_key, session_id, message_id, fingerprint, json.dumps(result)))
                conn.execute('COMMIT')
                return result
            except BaseException:
                conn.execute('ROLLBACK')
                raise

    def get_chat_feedback_request(self, identity, session_id, message_id, request_key):
        _text(request_key, 'request_key')
        scope = self._check(identity, session_id, [message_id])
        with self.store._lock:
            row = self.store.conn.execute('SELECT session_id,message_id,receipt FROM chat_feedback_requests WHERE owner_ref=? AND profile=? AND request_key=?',
                                          (*scope, request_key)).fetchone()
            if row and (row['session_id'], row['message_id']) != (session_id, message_id):
                raise FeedbackError('request_key_conflict', 409)
            return dict(known=row is not None, request_key=request_key,
                        receipt=json.loads(row['receipt']) if row else None,
                        feedback=self._feedback(scope, session_id, message_id))


class ChatFeedbackHost:
    """Owner-only IPC dispatcher with server-resolved identity/grants.

    identity_resolver(selector) runs on every call, including receipt queries and
    retries. No owner, profile or allowed_sessions is accepted from wire args.
    I0 registers this with CoreServiceHost's privileged socket dispatch.
    """
    FIELDS = {
        'get_chat_feedback': {'session_id', 'message_ids'},
        'set_chat_feedback': {'session_id', 'message_id', 'rating', 'request_key', 'expected_version'},
        'get_chat_feedback_request': {'session_id', 'message_id', 'request_key'},
    }

    def __init__(self, service, identity_resolver):
        self.service, self.identity_resolver = service, identity_resolver
        self.store = service.store

    def call(self, request):
        try:
            if not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}:
                raise FeedbackError('invalid_feedback_request')
            operation, args = request['operation'], request['args']
            if not isinstance(operation, str) or operation not in self.FIELDS or not isinstance(args, dict) or set(args) != self.FIELDS[operation]:
                raise FeedbackError('invalid_feedback_arguments')
            selector = _text(request['selector'], 'selector')
            identity = self.identity_resolver(selector)
            if identity is None:
                raise FeedbackError('identity_scope_unavailable', 403)
            return getattr(self.service, operation)(identity, **args)
        except FeedbackError as error:
            return {'feedback_error': {'code': error.code, 'status': error.status}}
