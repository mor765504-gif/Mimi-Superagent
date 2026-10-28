"""Fixture confirmation port; host must provide trusted authorization and durability.

Port: lookup(key, binding) -> None (definitively absent) or receipt dict;
create(key, binding) -> receipt dict. A receipt contains a nonempty task_id.
lookup must verify the full binding, and None must mean authoritative absence.
The caller must durably commit the pending claim before invoking create. This
module deliberately does not commit, because it uses the caller's Core connection.
"""
from copy import deepcopy


def _text(x):
    return isinstance(x, str) and bool(x.strip()) and x == x.strip()


def prepare(repo, key, binding, authority):
    if not _text(key) or not isinstance(binding, dict) or set(binding) != {'tenant', 'proposal', 'revision', 'assignee', 'task'}:
        raise ValueError('invalid intent')
    if not all(_text(binding[k]) for k in ('tenant', 'proposal', 'assignee')) or type(binding['revision']) is not int or binding['revision'] < 1 or not isinstance(binding['task'], dict):
        raise ValueError('invalid binding')
    binding = deepcopy(binding)
    if authority(deepcopy(binding)) is not True:
        raise PermissionError('confirmation not authorized')
    return repo.claim(key, binding)


def execute(repo, key, binding, authority, port, *, recover=False):
    """Run after committed prepare; on uncertainty persist unknown before retry.

    Host must serialize invocations for a key, commit after this call, and fence
    authorization at the effect boundary. These fixture assumptions are not a
    production concurrency or authorization guarantee.
    """
    if authority(deepcopy(binding)) is not True:
        raise PermissionError('confirmation not authorized')
    row = repo.get(key)
    if row is None or row['binding'] != binding:
        raise ValueError('missing or conflicting intent')
    if row['state'] == 'complete':
        return row
    try:
        receipt = port.lookup(key, deepcopy(binding))
    except Exception:
        repo.unknown(key)
        return repo.get(key)
    if receipt is None and (recover or row['state'] == 'unknown'):
        repo.unknown(key)
        return repo.get(key)
    if receipt is None:
        try:
            receipt = port.create(key, deepcopy(binding))
        except Exception:
            repo.unknown(key)
            return repo.get(key)
    if not isinstance(receipt, dict) or not _text(receipt.get('task_id')):
        repo.unknown(key)
        return repo.get(key)
    return repo.complete(key, receipt['task_id'], receipt)


def execute_core(repo, key, binding, authority, now):
    """Associate a real Core task inside the caller's single-writer transaction.

    The caller owns begin, commit and rollback. The intent, task event and
    association are written on the same connection. A previously committed
    task is adopted only when its creation event proves the entire binding.
    """
    from .. import tasks
    import json

    conn = repo.conn
    if not conn.in_transaction:
        raise RuntimeError('caller transaction required')
    if not isinstance(binding, dict) or not isinstance(binding.get('task'), dict):
        raise ValueError('invalid binding')
    if set(binding['task']) - {'title', 'notes', 'due', 'origin'}:
        raise ValueError('unsupported task fields')
    row = prepare(repo, key, binding, authority)
    if row['state'] == 'complete':
        return row
    args = dict(binding['task'], request_key=key, _meeting_action_binding=deepcopy(binding))
    existing = conn.execute('SELECT task_id FROM tasks WHERE request_key=?', (key,)).fetchone()
    if existing:
        events = conn.execute("SELECT args_json FROM task_events WHERE task_id=? AND command='record_task' ORDER BY id", (existing[0],)).fetchall()
        if len(events) != 1 or json.loads(events[0][0]) != args:
            raise ValueError('task key is not bound to this intent')
        task = tasks._row(conn, existing[0])
        receipt = {'applied': False, 'reason': 'already_recorded', 'task': task}
    elif row['state'] == 'unknown':
        return row
    else:
        receipt = tasks.record_task(conn, args, now)
        if not receipt['applied'] or not receipt['task']:
            raise RuntimeError('unexpected task result')
    return repo.complete(key, receipt['task']['task_id'], receipt)


class ConfirmationService:
    """Host-injected service over the existing Store writer and trusted identity.

    tenant_for(identity) returns the host-authenticated tenant. resolve(conn,
    identity, minute, assignee, deadline) returns the immutable binding from the
    authoritative proposal/revision, rejecting mismatches and stale revisions.
    authorize(identity, binding, operation) must return True and remain fenced
    by the host across the whole call, including the commit. The resolver and
    policy are not supplied by HTTP request data.

    confirm(identity, args) accepts exactly the M03-A draft; receipt_by_key and
    receipt are read-only and return None for absence, never creating a task.
    A non-complete row is returned as status 'unknown', not as a created receipt.
    """
    def __init__(self, store, tenant_for, resolve, authorize, clock):
        if not all(callable(f) for f in (tenant_for, resolve, authorize, clock)):
            raise ValueError('trusted host callbacks required')
        self.store, self.tenant_for, self.resolve = store, tenant_for, resolve
        self.authorize, self.clock = authorize, clock

    @staticmethod
    def _id(tenant, key):
        import base64
        import json
        if not _text(tenant) or not _text(key):
            raise ValueError('invalid tenant or intent')
        raw = json.dumps([tenant, key], ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')

    def _identity_key(self, identity, receipt_id):
        import base64
        import json
        if not _text(receipt_id):
            raise ValueError('invalid receipt id')
        try:
            tenant, key = json.loads(base64.b64decode(receipt_id + '=' * (-len(receipt_id) % 4), altchars=b'-_', validate=True))
            if self._id(tenant, key) != receipt_id or tenant != self.tenant_for(identity):
                raise ValueError('invalid receipt id')
            return key
        except (ValueError, TypeError, UnicodeError) as exc:
            raise ValueError('invalid receipt id') from exc

    def _transaction(self, fn):
        with self.store._lock:
            conn = self.store.conn
            if conn.in_transaction:
                raise RuntimeError('outermost Core transaction required')
            conn.execute('BEGIN IMMEDIATE')
            try:
                result = fn(conn)
                conn.execute('COMMIT')
                return result
            except BaseException:
                conn.execute('ROLLBACK')
                raise

    def _view(self, identity, key, row):
        if row is None:
            return None
        binding = row['binding']
        if binding['tenant'] != self.tenant_for(identity) or self.authorize(identity, deepcopy(binding), 'receipt') is not True:
            raise PermissionError('receipt not authorized')
        return {'receipt_id': self._id(binding['tenant'], key), 'idempotency_key': key,
                'status': 'created' if row['state'] == 'complete' else 'unknown',
                'task_id': row['task_id']}

    def confirm(self, identity, args):
        if not isinstance(args, dict) or set(args) != {'idempotency_key', 'minute', 'assignee', 'deadline'}:
            raise ValueError('invalid confirmation request')
        key, tenant = args['idempotency_key'], self.tenant_for(identity)
        internal_key = self._id(tenant, key)
        def run(conn):
            from .action_repository import ActionRepository
            binding = self.resolve(conn, identity, deepcopy(args['minute']), args['assignee'], args['deadline'])
            if not isinstance(binding, dict) or binding.get('tenant') != tenant or binding.get('assignee') != args['assignee']:
                raise ValueError('resolved binding mismatch')
            def allowed(b):
                return self.authorize(identity, b, 'confirm') is True
            row = execute_core(ActionRepository(conn), internal_key, binding, allowed, self.clock())
            if not allowed(deepcopy(binding)):
                raise PermissionError('confirmation not authorized')
            return self._view(identity, key, row)
        return self._transaction(run)

    def receipt_by_key(self, identity, key):
        internal_key = self._id(self.tenant_for(identity), key)
        def run(conn):
            from .action_repository import ActionRepository
            return self._view(identity, key, ActionRepository(conn).get(internal_key))
        return self._transaction(run)

    def receipt(self, identity, receipt_id):
        return self.receipt_by_key(identity, self._identity_key(identity, receipt_id))


def minutes_resolver(make_minutes_service, tenant_for):
    """Adapt M02-N MinutesService.load to the M03-A reviewed action shape.

    make_minutes_service(conn, identity) must bind both repositories to conn and
    the trusted tenant, and enforce current transcript/minutes read authority.
    Only a unique persisted actions item at the current revision is accepted.
    """
    def resolve(conn, identity, minute, assignee, deadline):
        import hashlib
        from datetime import date
        from .action_repository import encode
        if not _text(assignee) or not _text(deadline):
            raise ValueError('invalid assignee or deadline')
        try:
            if date.fromisoformat(deadline).isoformat() != deadline:
                raise ValueError('invalid deadline')
        except ValueError:
            raise ValueError('invalid deadline') from None
        if not isinstance(minute, dict) or set(minute) != {'text', 'sources'} or not isinstance(minute['sources'], list) or not minute['sources']:
            raise ValueError('invalid minute')
        source = minute['sources'][0]
        if not isinstance(source, dict):
            raise ValueError('invalid source')
        request = {'transcript_id': source.get('transcript_id'), 'revision': source.get('revision')}
        view = make_minutes_service(conn, identity).load(request)
        if not isinstance(view, dict):
            raise ValueError('minutes not found')
        transcript = view['transcript']
        matches = []
        for item in view['sections']['actions']:
            reconstructed = {'text': item['text'].strip(), 'sources': [
                dict(transcript_id=transcript['transcript_id'], revision=transcript['revision'],
                     **transcript['segments'][index]) for index in item['segmentIndexes']]}
            if reconstructed == minute:
                matches.append(item)
        if len(matches) != 1:
            raise ValueError('proposal not uniquely found')
        proposal = hashlib.sha256(encode([transcript['transcript_id'], transcript['revision'], matches[0]]).encode('utf-8')).hexdigest()
        return {'tenant': tenant_for(identity), 'proposal': proposal, 'revision': transcript['revision'],
                'assignee': assignee, 'task': {'title': minute['text'], 'due': deadline}}
    return resolve
