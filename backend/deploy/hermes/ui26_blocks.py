"""U13 native rendering bridge + Core-owned UI block history.

No HTTP listener or separate DB. The existing Core Store owns connection, lock,
transaction and migration. U01 calls observe on its trusted native event path;
browsers can read records and mutate revision-bound controls, never mark runs successful.
The native JS module validates with the sole U13 catalog and parser.
"""
from contextlib import contextmanager
import json
import re
import hashlib
import time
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
    def __init__(self, store, renderer, message_authorizer=None, authority_fence=None, *, message_source=None, pending_limit=256, pending_ttl=900):
        self.store, self.renderer = store, renderer
        # Host supplies the existing canonical native-history verifier (e.g. U25's
        # HermesMessageAuthorizer). Browser metadata never grants membership.
        self.message_authorizer = message_authorizer
        self.authority_fence = authority_fence
        self._pending = {}  # transient previews, never Core rows keyed by wire IDs
        # Only short capture/publish sections acquire this lock, before Store's
        # lock. Native authority and node/network I/O hold neither lock.
        self._lifecycle = threading.RLock()
        self._pending_versions = {}
        self.message_source = message_source
        self.pending_limit, self.pending_ttl = pending_limit, pending_ttl
        self._touched = {}
        self._computing = {}
        self._generation = 0
        self._closed = False
        self._authorities = {}
        self._scope_epochs = {}
        self.commerce_verifier = None

    def _commerce_render_args(self, identity):
        if not callable(self.commerce_verifier):
            return {}
        extra = self.commerce_verifier(identity) or {}
        out = {}
        if isinstance(extra.get('secret_key'), str) and extra['secret_key']:
            out['secret_key'] = extra['secret_key']
        if isinstance(extra.get('host_orders'), dict):
            out['host_orders'] = extra['host_orders']
        if extra.get('trusted_handoff') is True:
            out['trusted_handoff'] = True
        return out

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
        self._check_lifecycle(scope)
        row = self.store.conn.execute(
            'SELECT record_json FROM ui26_gu_messages WHERE owner_ref=? AND profile=? AND session_id=? AND message_id=?',
            (*scope, message_id)).fetchone()
        record = json.loads(row['record_json']) if row else None
        if record:
            if not record.get('projection'):
                for block in record['blocks']:
                    block['actions_enabled'] = False
            # Action admission also uses _read under Core's lock. Revoke immediately,
            # without waiting for Node or writing a derived row on the SSE path.
            facts = self._pending.get((*scope, record.get('run_id')))
            if facts and ((facts.get('failure') and facts.get('failure') != record.get('failure'))
                          or (facts.get('final_received') and facts.get('content') != record.get('content'))):
                record['projection'] = {**record.get('projection', {}), 'status': 'pending'}
                for block in record['blocks']:
                    block['actions_enabled'] = False
                if facts.get('failure'):
                    record['failure'] = facts['failure']
                    record['terminal'] = facts['terminal']
        return record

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

    def _check_lifecycle(self, scope, epoch=None):
        if self._closed:
            raise BlockError('PROJECTION_CLOSED', 'UI projection host is closed', 503)
        allowed = self._authorities.get(scope[:2], ...)
        if allowed is not ... and (allowed is None or scope[2] not in allowed):
            raise BlockError('AUTH_RETIRED', 'UI projection identity was retired', 403)
        if epoch is not None and epoch != self._scope_epochs.get(scope[:2], 0):
            raise BlockError('AUTH_RETIRED', 'UI projection authority changed', 403)

    def retain_identity(self, principal, profile, facts):
        """Host-only current identity hook. No native task/result mutations."""
        scope = (json.dumps(principal, sort_keys=True, ensure_ascii=False),
                 json.dumps(profile, sort_keys=True, ensure_ascii=False))
        allowed = (frozenset(facts.get('allowed_sessions') or []) if facts
                   and facts.get('authenticated') is True
                   and (facts.get('principal'), facts.get('profile')) == (principal, profile) else None)
        with self._lifecycle:
            if self._closed:
                return
            previous = self._authorities.get(scope, ...)
            self._authorities[scope] = allowed
            if previous != allowed:
                self._scope_epochs[scope] = self._scope_epochs.get(scope, 0) + 1
            for key in list(self._pending):
                if key[:2] == scope and (allowed is None or key[2] not in allowed):
                    self._drop(key)
            for key in list(self._computing):
                if key[:2] == scope and (allowed is None or key[2] not in allowed):
                    self._computing.pop(key).set()

    def close(self):
        """Fence UI projections and wake joined readers, retaining native lifetime."""
        with self._lifecycle:
            self._closed = True
            self._pending.clear()
            self._pending_versions.clear()
            self._touched.clear()
            for waiter in self._computing.values():
                waiter.set()
            self._computing.clear()
            self._authorities.clear()
            self._scope_epochs.clear()

    def _capture_authority(self, identity, session_id):
        # Optional only for generic legacy composition. A configured provider
        # must return a real fence; it may never silently downgrade to legacy.
        from assisthub_core.ui26_profiles import ProfileError
        with self._lifecycle:
            self._check_lifecycle(self._identity(identity, session_id))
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

    def _prune(self):
        now = time.monotonic()
        expired = [key for key, at in self._touched.items() if now - at > self.pending_ttl]
        for key in expired:
            self._drop(key)
        while len(self._pending) > self.pending_limit:
            self._drop(min(self._touched, key=self._touched.get))

    def _drop(self, key):
        self._pending.pop(key, None)
        self._pending_versions.pop(key, None)
        self._touched.pop(key, None)
        for computing in list(self._computing):
            if computing[:4] == key:
                self._computing.pop(computing).set()

    def release(self, identity, session_id, run_id=None):
        scope = self._identity(identity, session_id)
        with self._lifecycle:
            for key in list(self._pending):
                if key[:3] == scope and (run_id is None or key[3] == run_id):
                    self._drop(key)

    def _projection(self, facts):
        script = getattr(self.renderer, 'script', None)
        # Include the actual paired JS implementation, not a browser version claim.
        files = sorted(script.parent.glob('*.js')) + [script] if script else []
        if script:
            files.extend([script.parent.parent / 'genui-state.js',
                          script.parent.parent.parent / 'features/gu_actions/actions.js'])
        version = hashlib.sha256()
        for path in files:
            if path.is_file():
                version.update(path.name.encode())
                version.update(path.read_bytes())
        catalog_text = (script.parent / 'catalog.js').read_text() if script and (script.parent / 'catalog.js').is_file() else ''
        catalog = re.search(r'CATALOG_VERSION\s*=\s*[\"\']([^\"\']+)', catalog_text)
        return {'status': 'pending',
                'content_digest': hashlib.sha256(facts['content'].encode('utf-8')).hexdigest(),
                'catalog_version': catalog.group(1) if catalog else 'UNKNOWN', 'validator_version': version.hexdigest()}

    def get(self, session_id, message_id, identity):
        scope = self._identity(identity, session_id)
        fence = self._capture_authority(identity, session_id)
        message_id = str(message_id)
        with self._lifecycle, self.store._lock:
            self._check_lifecycle(scope)
            epoch = self._scope_epochs.get(scope[:2], 0)
            self._prune()
            record = self._read(scope, message_id)
            record_before = self._snapshot(record)
            pending_key = next((key for key, value in self._pending.items()
                                if key[:3] == scope and value.get('message_id') == message_id), None)
            facts = json.loads(self._snapshot(self._pending.get(pending_key)))
            source_versions = {key: version for key, version in self._pending_versions.items() if key[:3] == scope}
        if record is not None:
            self._verify(record, identity)
        if facts is None and callable(self.message_source):
            facts = self.message_source(identity, session_id, message_id)
            if facts is not None:
                if (facts.get('session_id') != session_id or str(facts.get('message_id')) != message_id
                        or facts.get('native_identity') != 'verified' or not facts.get('run_id')
                        or not isinstance(facts.get('content'), str)):
                    raise BlockError('NATIVE_IDENTITY_CONFLICT', 'Native saved message identity mismatch', 409)
                self._verify(facts, identity)
                facts = {**facts, 'blocks': [], 'text': '', 'presentation_key': facts.get('presentation_key')}
                with self._lifecycle:
                    self._check_lifecycle(scope, epoch)
                    pending_key = (*scope, facts['run_id'])
                    self._unchanged(source_versions.get(pending_key), self._pending_versions.get(pending_key))
                    prior = self._pending.get(pending_key)
                    if prior is not None:
                        if (prior.get('message_id') not in (None, message_id)
                                or prior.get('origin_session_id') != facts.get('origin_session_id')
                                or prior.get('stream_message_id') != facts.get('stream_message_id')
                                or prior.get('session_id') != facts.get('session_id')):
                            raise BlockError('NATIVE_IDENTITY_CONFLICT', 'Saved native identity conflicts with observed run', 409)
                        # The saved row/run is the final body/identity authority.
                        # Keep the observed presentation identity and sticky failure.
                        facts['presentation_key'] = prior.get('presentation_key')
                        if 'last_seq' in prior:
                            facts['last_seq'] = prior['last_seq']
                        if prior.get('failure'):
                            facts.update(failure=prior['failure'], terminal=prior['terminal'])
                    self._prune()
                    self._generation += 1
                    self._pending[pending_key] = facts
                    self._pending_versions[pending_key] = self._generation
                    self._touched[pending_key] = time.monotonic()
        if facts is None:
            # Legacy rows without trustworthy native final/run evidence are inert.
            if record and (not record.get('projection') or callable(self.message_source)):
                record['projection'] = {'status': 'unavailable'}
                for block in record['blocks']:
                    block['actions_enabled'] = False
            with self._lifecycle, self._hold_authority(fence, identity, session_id):
                self._check_lifecycle(scope, epoch)
                self._unchanged(record_before, self._snapshot(self._read(scope, message_id)))
                return record
        if facts.get('session_id') != session_id or facts.get('message_id') != message_id:
            raise BlockError('NATIVE_IDENTITY_CONFLICT', 'Saved run belongs to another message', 409)
        self._verify(facts, identity)
        if not facts.get('final_received') or not facts.get('terminal'):
            return None
        projection = self._projection(facts)
        token = tuple(projection[k] for k in ('content_digest', 'catalog_version', 'validator_version'))
        same_projection = record and all(record.get('projection', {}).get(k) == projection[k]
            for k in ('content_digest', 'catalog_version', 'validator_version'))
        if (same_projection and record['projection'].get('status') in ('ready', 'invalid')
                and record.get('failure') == facts.get('failure')
                and record.get('terminal') == facts.get('terminal')):
            with self._lifecycle, self._hold_authority(fence, identity, session_id):
                self._check_lifecycle(scope, epoch)
                self._unchanged(record_before, self._snapshot(self._read(scope, message_id)))
                self._unchanged(self._snapshot(facts), self._snapshot(self._pending.get(pending_key)))
                return record
        with self._lifecycle:
            self._check_lifecycle(scope, epoch)
            self._unchanged(self._snapshot(facts), self._snapshot(self._pending.get(pending_key)))
            version = self._pending_versions.get(pending_key)
            compute_key = (*pending_key, message_id, *token, version)
            waiter = self._computing.get(compute_key)
            if waiter is None:
                if len(self._computing) >= min(self.pending_limit, 16):
                    raise BlockError('PROJECTION_BUSY', 'UI projection capacity is full', 503)
                waiter = threading.Event()
                self._computing[compute_key] = waiter
                owner = True
            else:
                owner = False
        if not owner:
            if not waiter.wait(20):
                raise BlockError('PROJECTION_BUSY', 'UI projection is still computing', 503)
            with self._lifecycle:
                self._check_lifecycle(scope, epoch)
            return self.get(session_id, message_id, identity)
        try:
            with self.store._lock:
                before = self._snapshot(self._read(scope, message_id))
            seed = {**facts, 'blocks': record.get('blocks', []) if record and record.get('content') == facts['content'] else []}
            try:
                rendered = self.renderer.call({'operation': 'event', 'record': seed,
                    'event': {'name': 'projection.materialize', 'payload': {}},
                    **self._commerce_render_args(identity)})
                if not isinstance(rendered, dict):
                    raise BlockError('INVALID_RENDERER_RESPONSE', 'Projection returned no record', 502)
                projection['status'] = 'invalid' if any(not b.get('valid') for b in rendered['blocks']) else 'ready'
                rendered['projection'] = projection
            except BlockError as error:
                if error.status in (401, 403):
                    raise
                rendered = {**facts, 'blocks': [], 'projection': {**projection, 'status': 'unavailable'}}
            self._verify(rendered, identity)
            with self._lifecycle, self._hold_authority(fence, identity, session_id):
                self._check_lifecycle(scope, epoch)
                self._unchanged(version, self._pending_versions.get(pending_key))
                with self._transaction():
                    self._unchanged(before, self._snapshot(self._read(scope, message_id)))
                    existing = self._read(scope, message_id)
                    if existing and existing.get('run_id') != facts['run_id']:
                        raise BlockError('RUN_ID_CONFLICT', 'Canonical message belongs to another run', 409)
                    try:
                        self._write(scope, rendered)
                    except Exception as error:
                        raise BlockError('PROJECTION_UNAVAILABLE', 'UI projection could not be saved', 503) from error
            return rendered
        finally:
            with self._lifecycle:
                if self._computing.get(compute_key) is waiter:
                    self._computing.pop(compute_key)
                waiter.set()

    def history(self, session_id, identity):
        scope = self._identity(identity, session_id)
        fence = self._capture_authority(identity, session_id)
        with self._lifecycle, self.store._lock:
            self._check_lifecycle(scope)
            epoch = self._scope_epochs.get(scope[:2], 0)
            ids = [row[0] for row in self._rows(scope)]
            ids.extend(value['message_id'] for key, value in self._pending.items()
                       if key[:3] == scope and value.get('message_id'))
        if callable(self.message_source):
            # None is the host-only history enumeration port. No model calls.
            saved = self.message_source(identity, session_id, None) or []
            ids.extend(item['message_id'] for item in saved)
        records = [record for mid in dict.fromkeys(ids)
                   if (record := self.get(session_id, mid, identity)) is not None]
        with self._lifecycle, self._hold_authority(fence, identity, session_id):
            self._check_lifecycle(scope, epoch)
            return records

    def observe(self, event, identity):
        """Reduce trusted native facts only. Never parse markup or invoke Node."""
        if not isinstance(event, dict) or not isinstance(event.get('payload'), dict):
            raise BlockError('INVALID_EVENT', 'Expected native {name,payload}')
        p, name = event['payload'], event.get('name')
        scope = self._identity(identity, p.get('session_id'))
        fence = self._capture_authority(identity, p.get('session_id'))
        run_id = p.get('run_id')
        if not isinstance(run_id, str) or not run_id:
            raise BlockError('INVALID_EVENT', 'Native run_id required')
        if name not in ('chat:identity', 'message.started', 'assistant.delta', 'assistant.completed',
                        'run.completed', 'run.failed', 'run.cancelled', 'error', 'done'):
            return None
        with self._lifecycle:
            self._check_lifecycle(scope)
            epoch = self._scope_epochs.get(scope[:2], 0)
        canonical = p.get('message_id') if name == 'chat:identity' else p.get('native_message_id')
        if p.get('native_identity') == 'verified' and canonical is not None:
            canonical = str(canonical)
            self._verify({'session_id': p['session_id'], 'message_id': canonical, 'native_identity': 'verified'}, identity)
        else:
            canonical = None
        key = (*scope, run_id)
        with self._lifecycle, self._hold_authority(fence, identity, p['session_id']):
            self._check_lifecycle(scope, epoch)
            self._prune()
            prior = self._pending.get(key)
            wire = p.get('stream_message_id')
            if wire is None and name != 'chat:identity':
                wire = p.get('message_id')
                if wire is None and isinstance(p.get('message'), dict):
                    wire = p['message'].get('id')
            origin = p.get('origin_session_id') or event.get('origin_session_id') or p['session_id']
            if prior and (prior['origin_session_id'] != origin or (wire is not None and prior['stream_message_id'] != wire)):
                raise BlockError('NATIVE_IDENTITY_CONFLICT', 'Native run identity changed', 409)
            if prior and canonical and prior.get('message_id') not in (None, canonical):
                raise BlockError('NATIVE_IDENTITY_CONFLICT', 'Native canonical identity changed', 409)
            if canonical:
                existing = self._read(scope, canonical)
                if (existing and existing.get('run_id') != run_id) or any(
                        other != key and value.get('message_id') == canonical and other[:3] == scope
                        for other, value in self._pending.items()):
                    raise BlockError('RUN_ID_CONFLICT', 'Canonical message belongs to another run', 409)
            facts = dict(prior) if prior else dict(origin_session_id=origin, session_id=p['session_id'],
                run_id=run_id, stream_message_id=wire, message_id=None, native_identity='pending',
                content='', blocks=[], text='', final_received=False, terminal=None, failure=None,
                presentation_key=json.dumps([origin, [run_id, wire]], separators=(',', ':')))
            if canonical:
                facts.update(message_id=canonical, native_identity='verified')
            seq = p.get('seq')
            stale = type(seq) is int and type(facts.get('last_seq')) is int and seq <= facts['last_seq']
            # Failure/revocation stays sticky even when delivered late or repeated.
            failure = name in ('run.failed', 'run.cancelled', 'error') or any(p.get(k) for k in ('failed','cancelled','interrupted','unfinished','error'))
            if failure:
                facts['failure'] = 'cancelled' if name == 'run.cancelled' or p.get('cancelled') else 'failed'
                facts['terminal'] = facts['failure']
            if not stale:
                if type(seq) is int:
                    facts['last_seq'] = seq
                if name == 'assistant.completed' and isinstance(p.get('content'), str):
                    facts.update(content=p['content'], final_received=True)
                if name == 'run.completed' and not facts['failure']:
                    facts['terminal'] = 'completed'
                if name == 'done' and not facts['terminal']:
                    facts.update(terminal='interrupted', failure='interrupted')
            if facts != prior:
                self._generation += 1
                self._pending_versions[key] = self._generation
            self._pending[key] = facts
            self._touched[key] = time.monotonic()
            self._prune()
            return {**facts, 'projection': {'status': 'pending'}}

    def control(self, payload, identity):
        scope = self._identity(identity, payload.get('session_id'))
        fence = self._capture_authority(identity, payload.get('session_id'))
        with self._lifecycle:
            self._check_lifecycle(scope)
            epoch = self._scope_epochs.get(scope[:2], 0)
        confirmed = self.get(payload['session_id'], payload.get('message_id'), identity)
        if confirmed is not None and confirmed.get('projection', {}).get('status') not in ('ready', 'invalid'):
            raise BlockError('PROJECTION_UNAVAILABLE', 'UI projection is not confirmed', 409)
        with self.store._lock:
            record = self._read(scope, payload.get('message_id'))
            before = self._snapshot(record)
        if record is None:
            raise BlockError('BLOCK_NOT_FOUND', 'UI history not found', 404)
        self._verify(record, identity)
        if record.get('projection', {}).get('status') not in ('ready', 'invalid'):
            raise BlockError('PROJECTION_UNAVAILABLE', 'UI projection is not confirmed', 409)
        block = next((b for b in record['blocks'] if b['block_id'] == payload.get('block_id')), None)
        if not block:
            raise BlockError('BLOCK_NOT_FOUND', 'UI block not found', 404)
        if type(payload.get('expected_version')) is not int or payload['expected_version'] != block['state_revision']:
            raise BlockError('VERSION_CONFLICT', 'UI state revision conflict', 409)
        updated = self.renderer.call({'operation': 'control', 'record': record, 'control': payload,
                                        **self._commerce_render_args(identity)})
        self._verify(updated, identity)
        with self._lifecycle, self._hold_authority(fence, identity, payload['session_id']), self._transaction():
            self._check_lifecycle(scope, epoch)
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
