"""U13 native rendering bridge + Core-owned UI block history.

No HTTP listener or separate DB. The existing Core Store owns connection, lock,
transaction and migration. U01 calls observe on its trusted native event path;
browsers can read records and mutate revision-bound controls, never mark runs successful.
The native JS module validates with the sole U13 catalog and parser.
"""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import threading


class BlockError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


class NativeRenderer:
    def __init__(self, script, node=None):
        self.script = Path(script).resolve()
        self.node = node or shutil.which('node')

    def call(self, payload):
        if not self.node or not self.script.is_file():
            raise BlockError('CATALOG_UNAVAILABLE', 'Canonical U13 renderer is not installed', 503)
        try:
            result = subprocess.run([self.node, str(self.script)], input=json.dumps(payload),
                                    capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BlockError('RENDERER_UNAVAILABLE', 'Native renderer could not run', 503) from exc
        if result.returncode:
            # Native errors contain markup/state diagnostic, never credentials.
            raise BlockError('INVALID_UI_STATE', result.stderr.strip()[-2000:] or 'Native validation failed', 409)
        try:
            return json.loads(result.stdout)
        except ValueError as exc:
            raise BlockError('INVALID_RENDERER_RESPONSE', 'Native renderer returned invalid JSON', 502) from exc


class CoreBlockRepository:
    """Concrete adapter over an existing assisthub_core.store.Store instance.

    register this object as app.services['gu_renderer']; do not open an extra
    writer from lab. The pending SQL must have been applied by Core/I0 first.
    """
    def __init__(self, store, renderer, message_authorizer=None, authority_fence=None):
        self.store, self.renderer = store, renderer
        # Host supplies the existing canonical native-history verifier (e.g. U25's
        # HermesMessageAuthorizer). Browser metadata never grants membership.
        self.message_authorizer = message_authorizer
        self.authority_fence = authority_fence
        self._pending = {}  # transient previews, never Core rows keyed by wire IDs
        # Only short capture/publish sections acquire this lock, before Store's
        # lock. Native authority and node/network I/O hold neither lock.
        self._lifecycle = threading.Lock()
        self._pending_versions = {}

    def _verify(self, record, identity):
        if record.get('native_identity') != 'verified' or record.get('message_id') is None:
            raise BlockError('NATIVE_IDENTITY_PENDING', 'Canonical native identity is not verified', 409)
        if not callable(self.message_authorizer):
            raise BlockError('NATIVE_VERIFIER_UNAVAILABLE', 'Trusted native history verifier is not configured', 503)
        try:
            accepted = self.message_authorizer(identity, record['session_id'], [str(record['message_id'])])
        except ValueError as error:
            raise BlockError('NATIVE_MESSAGE_FORBIDDEN', 'Canonical assistant message is not in authorized native history', getattr(error, 'status', 403)) from error
        if accepted is not True:
            raise BlockError('NATIVE_MESSAGE_FORBIDDEN', 'Canonical assistant message is not in authorized native history', 403)

    @staticmethod
    def _identity(identity, session_id):
        identity = identity or {}
        if identity.get('authenticated') is not True or not identity.get('principal'):
            raise BlockError('AUTH_REQUIRED', 'Trusted host identity required', 401)
        if not isinstance(session_id, str) or session_id not in (identity.get('allowed_sessions') or []):
            raise BlockError('SESSION_FORBIDDEN', 'Session is not allowed for this host identity', 403)
        return (json.dumps(identity['principal'], sort_keys=True, ensure_ascii=False),
                json.dumps(identity.get('profile'), sort_keys=True, ensure_ascii=False), session_id)

    def _read(self, scope, message_id):
        row = self.store.conn.execute(
            'SELECT record_json FROM ui26_gu_messages WHERE owner_ref=? AND profile=? AND session_id=? AND message_id=?',
            (*scope, message_id)).fetchone()
        return json.loads(row['record_json']) if row else None

    def _write(self, scope, record):
        conn = self.store.conn
        conn.execute('INSERT INTO ui26_gu_messages VALUES(?,?,?,?,?,?) '
                     'ON CONFLICT(owner_ref,profile,session_id,message_id) DO UPDATE SET run_id=excluded.run_id,record_json=excluded.record_json',
                     (*scope, record['message_id'], record.get('run_id'), json.dumps(record, ensure_ascii=False)))
        conn.execute('DELETE FROM ui26_gu_blocks WHERE owner_ref=? AND profile=? AND session_id=? AND message_id=?',
                     (*scope, record['message_id']))
        for block in record['blocks']:
            conn.execute('INSERT INTO ui26_gu_blocks VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                         (*scope, record['message_id'], block['block_id'], record.get('run_id'),
                          block['raw_markup'], block['catalog_version'], block['status'],
                          block['state_revision'], json.dumps(block['state'], ensure_ascii=False)))

    def _capture_authority(self, identity, session_id):
        # Optional only for generic legacy composition. A configured provider
        # must return a real fence; it may never silently downgrade to legacy.
        from assisthub_core.ui26_profiles import ProfileError
        if self.authority_fence is None:
            return None
        if not callable(self.authority_fence):
            raise BlockError('AUTHORITY_FENCE_UNAVAILABLE', 'Route fence provider is invalid', 503)
        try:
            fence = self.authority_fence(identity, session_id)
        except ProfileError as error:
            raise BlockError(error.code, 'Current native route authority is unavailable', error.status) from error
        if not callable(getattr(fence, 'hold', None)):
            raise BlockError('AUTHORITY_FENCE_UNAVAILABLE', 'Route fence provider returned no fence', 503)
        return fence

    @contextmanager
    def _hold_authority(self, fence, identity, session_id):
        from assisthub_core.ui26_profiles import ProfileError
        try:
            with (self.store._lock if fence is None else fence.hold(self.store, identity, session_id)):
                yield
        except ProfileError as error:
            raise BlockError(error.code, 'Current native route authority changed', error.status) from error

    @staticmethod
    def _snapshot(record):
        # Separate immutable comparison token from objects passed to renderers.
        return json.dumps(record, sort_keys=True, ensure_ascii=False)

    @staticmethod
    def _unchanged(before, after):
        if before != after:
            raise BlockError('VERSION_CONFLICT', 'UI history changed during native verification/rendering', 409)

    def _rows(self, scope):
        return [tuple(row) for row in self.store.conn.execute(
            'SELECT message_id,run_id,record_json FROM ui26_gu_messages '
            'WHERE owner_ref=? AND profile=? AND session_id=? ORDER BY rowid', scope)]

    @contextmanager
    def _transaction(self):
        # Store uses autocommit: `with conn` alone does not begin a transaction.
        # Caller owns Store lock; compare and all block/message writes are atomic.
        conn = self.store.conn
        if conn.in_transaction:
            raise BlockError('TRANSACTION_CONFLICT', 'UI operation requires its own transaction', 409)
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise

    def get(self, session_id, message_id, identity):
        scope = self._identity(identity, session_id)
        fence = self._capture_authority(identity, session_id)
        with self.store._lock:
            record = self._read(scope, message_id)
            before = self._snapshot(record)
        if record is not None:
            self._verify(record, identity)
        with self._hold_authority(fence, identity, session_id):
            self._unchanged(before, self._snapshot(self._read(scope, message_id)))
            return record

    def history(self, session_id, identity):
        scope = self._identity(identity, session_id)
        fence = self._capture_authority(identity, session_id)
        with self.store._lock:
            before = self._rows(scope)
        records = [json.loads(row[2]) for row in before]
        for record in records:
            self._verify(record, identity)
        with self._hold_authority(fence, identity, session_id):
            self._unchanged(before, self._rows(scope))
            return records

    def observe(self, event, identity):
        """Called ONLY from the trusted U01 upstream event adapter (not a browser route)."""
        if not isinstance(event, dict) or not isinstance(event.get('payload'), dict):
            raise BlockError('INVALID_EVENT', 'Expected native {name,payload}')
        p = event['payload']
        scope = self._identity(identity, p.get('session_id'))
        fence = self._capture_authority(identity, p.get('session_id'))
        run_id = p.get('run_id')
        if not isinstance(run_id, str) or not run_id:
            raise BlockError('INVALID_EVENT', 'Native run_id required')
        pending_key = (*scope, run_id)
        with self._lifecycle, self.store._lock:
            # Session snapshot includes both run lookup and canonical-ID collision
            # candidates. It also fences other repository instances sharing Store.
            before = self._rows(scope)
            pending_version = self._pending_versions.get(pending_key, 0)
            pending = self._snapshot(self._pending.get(pending_key))
            row = next((row for row in before if row[1] == run_id), None)
            record = json.loads(row[2] if row else pending)
        if record and record.get('native_identity') == 'verified':
            self._verify(record, identity)
        # Only the trusted U01 producer can publish these native proof fields.
        canonical = p.get('native_message_id')
        if event.get('name') == 'chat:identity':
            canonical = p.get('message_id')
        if p.get('native_identity') == 'verified' and canonical is not None:
            self._verify({'session_id': p['session_id'], 'message_id': canonical, 'native_identity': 'verified'}, identity)
        rendered = self.renderer.call({'operation': 'event', 'record': record, 'event': event})
        result = rendered if rendered is not None else record
        if result and result.get('native_identity') == 'verified':
            # Current proof again AFTER external work: a revocation while node
            # was blocked must prevent persistence and release of that result.
            self._verify(result, identity)
        with self._lifecycle, self._hold_authority(fence, identity, p['session_id']):
            with self._transaction():
                self._unchanged(before, self._rows(scope))
                self._unchanged((pending_version, pending),
                                (self._pending_versions.get(pending_key, 0), self._snapshot(self._pending.get(pending_key))))
                if rendered is None:
                    return record
                if rendered.get('native_identity') == 'verified':
                    existing = self._read(scope, rendered['message_id'])
                    if existing and existing.get('run_id') != run_id:
                        raise BlockError('RUN_ID_CONFLICT', 'Canonical message belongs to another native run', 409)
                    if record and record.get('native_identity') == 'verified' and record['message_id'] != rendered['message_id']:
                        raise BlockError('NATIVE_IDENTITY_CONFLICT', 'Native canonical identity changed', 409)
                    self._write(scope, rendered)
            # Publish transient lifecycle changes only after successful commit.
            if rendered.get('native_identity') != 'verified':
                self._pending[pending_key] = json.loads(self._snapshot(rendered))
                self._pending_versions[pending_key] = pending_version + 1
            else:
                self._pending.pop(pending_key, None)
                # The committed durable/session snapshot now fences in-flight
                # pending renders, including ones captured before any preview.
                self._pending_versions.pop(pending_key, None)
            return rendered

    def control(self, payload, identity):
        scope = self._identity(identity, payload.get('session_id'))
        fence = self._capture_authority(identity, payload.get('session_id'))
        with self.store._lock:
            record = self._read(scope, payload.get('message_id'))
            before = self._snapshot(record)
        if record is None:
            raise BlockError('BLOCK_NOT_FOUND', 'UI history not found', 404)
        self._verify(record, identity)
        block = next((b for b in record['blocks'] if b['block_id'] == payload.get('block_id')), None)
        if not block:
            raise BlockError('BLOCK_NOT_FOUND', 'UI block not found', 404)
        if type(payload.get('expected_version')) is not int or payload['expected_version'] != block['state_revision']:
            raise BlockError('VERSION_CONFLICT', 'UI state revision conflict', 409)
        updated = self.renderer.call({'operation': 'control', 'record': record, 'control': payload})
        self._verify(updated, identity)
        with self._hold_authority(fence, identity, payload['session_id']), self._transaction():
            self._unchanged(before, self._snapshot(self._read(scope, payload.get('message_id'))))
            self._write(scope, updated)
            return updated


class CoreBlocksHost:
    """Owner-socket service entry; opaque selectors resolve host-owned identities."""
    def __init__(self, repository, identity_for_selector):
        self.repository = repository
        self.identity_for_selector = identity_for_selector

    def call(self, request):
        if not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}:
            raise BlockError('INVALID_REQUEST', 'Expected selector, operation and args')
        operation, args = request['operation'], request['args']
        fields = {'get': {'session_id', 'message_id'}, 'history': {'session_id'},
                  'control': {'payload'}, 'observe': {'event'}}
        if not isinstance(request['selector'], str) or not isinstance(operation, str) or operation not in fields or not isinstance(args, dict) or set(args) != fields[operation]:
            raise BlockError('INVALID_REQUEST', 'Unknown operation or arguments')
        identity = self.identity_for_selector(request['selector'])
        if not identity:
            raise BlockError('AUTH_REQUIRED', 'Trusted host selector is not bound', 403)
        return getattr(self.repository, operation)(**args, identity=identity)


class CoreBlocksClient:
    """Concrete existing CoreClient adapter. I0 must register gu_renderer on host IPC.

    selector_for_identity is installed by the trusted host; principal/profile are
    never copied into the browser request or treated as wire authorization.
    """
    def __init__(self, client, selector_for_identity):
        self.client, self.selector_for_identity = client, selector_for_identity

    def _call(self, operation, args, identity):
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        if not identity or identity.get('authenticated') is not True:
            raise BlockError('AUTH_REQUIRED', 'Trusted host identity required', 401)
        selector = self.selector_for_identity(identity)
        if not selector:
            raise BlockError('AUTH_REQUIRED', 'Trusted host selector is not bound', 403)
        try:
            return self.client.call('gu_renderer', {'selector': selector, 'operation': operation, 'args': args})
        except CoreUnavailable as error:
            raise BlockError('BACKEND_UNAVAILABLE', 'Core block service is unavailable', 503) from error
        except CoreError as error:
            marker = 'UI26_BLOCK_ERROR:'
            if marker in str(error):
                try:
                    failure = json.loads(str(error).split(marker, 1)[1])
                    code, message, status = failure['code'], failure['message'], failure['status']
                except (ValueError, KeyError, TypeError):
                    pass
                else:
                    raise BlockError(code, message, status) from error
            raise BlockError(error.code, 'Core rejected or has not registered the U13 service',
                             403 if error.code == 'SERVICE_REJECTED' else 503) from error

    def get(self, session_id, message_id, identity):
        return self._call('get', {'session_id': session_id, 'message_id': message_id}, identity)

    def history(self, session_id, identity):
        return self._call('history', {'session_id': session_id}, identity)

    def control(self, payload, identity):
        return self._call('control', {'payload': payload}, identity)

    def observe(self, event, identity):
        return self._call('observe', {'event': event}, identity)
