"""Host-only Memory currentness and recovery controls (D02-RECOVERY-IFACE/1).

The host must bind a live single Core writer and provision control files OUTSIDE
Core snapshot/restore targets. A restored manifest never establishes continuity.
Install the port before exposing the writer; use handoff for exclusive transfer.
B03 is delivered only together with B04 host wiring.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import weakref
import tempfile
import threading
import time
import uuid
from . import context
from .contracts import ContractError
from .store import open_reader
from .tasks import parse_due


READ_OPERATIONS = frozenset(('get_context', 'get_memory_snapshot', 'replay_status'))
WRITE_OPERATIONS = frozenset(context.COMMANDS)
OPERATIONS = READ_OPERATIONS | WRITE_OPERATIONS


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def validate_memory_bindings(bindings):
    """Validate the entire trusted configuration before opening any data store."""
    if bindings is None:
        return {}
    if not isinstance(bindings, dict):
        raise ValueError('memory_bindings_invalid')
    result = {}
    for selector, grant in bindings.items():
        if (not _text(selector) or len(selector) > 256 or not isinstance(grant, dict)
                or set(grant) != {'owner_ref', 'scope', 'read', 'write'}
                or not _text(grant['owner_ref']) or not _text(grant['scope'])
                or type(grant['read']) is not bool or type(grant['write']) is not bool
                or not (grant['read'] or grant['write'])):
            raise ValueError('memory_grant_invalid')
        result[selector] = dict(grant)
    return result


def _validate_arguments(operation, args):
    fields = {
        'get_context': {'include_historical'}, 'get_memory_snapshot': set(),
        'replay_status': {'idempotency_key', 'payload_digest'},
        'upsert_context': {'subject_key', 'summary', 'domain', 'lifecycle', 'importance',
                           'valid_until', 'request_key', 'expected_version', 'source', 'source_ref', 'expected_scope_revision'},
        'close_context': {'subject_key', 'request_key', 'expected_version', 'expected_scope_revision'},
        'withdraw_context': {'subject_key', 'request_key', 'expected_version', 'expected_scope_revision'},
    }
    if not isinstance(args, dict) or set(args) - fields[operation]:
        raise ContractError('invalid_memory_arguments')
    if operation == 'get_context':
        if 'include_historical' in args and type(args['include_historical']) is not bool:
            raise ContractError('invalid_memory_arguments')
        return
    if operation == 'replay_status':
        digest = args.get('payload_digest')
        if (not _text(args.get('idempotency_key')) or not isinstance(digest, str)
                or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest)):
            raise ContractError('invalid_memory_arguments')
        return
    if operation == 'get_memory_snapshot':
        return
    revision = args.get('expected_scope_revision')
    if revision is not None and not _revision(revision):
        raise ContractError('invalid_memory_scope_revision')
    if not isinstance(args.get('subject_key'), str) or not args['subject_key'].strip():
        raise ContractError('memory_subject_required')
    for field in ('domain', 'request_key', 'source', 'source_ref', 'valid_until'):
        value = args.get(field)
        if value is not None and not _text(value):
            raise ContractError('invalid_memory_arguments')
    expected = args.get('expected_version')
    if operation == 'withdraw_context' and expected is None:
        raise ContractError('expected_version_required')
    minimum = 0 if operation == 'upsert_context' else 1
    if expected is not None and (type(expected) is not int or expected < minimum):
        raise ContractError('invalid_memory_version')
    if operation == 'upsert_context':
        summary = args.get('summary')
        if not isinstance(summary, str) or not 0 < len(' '.join(summary.split())) <= context.MAX_SUMMARY:
            raise ContractError('invalid_memory_summary')
        if args.get('lifecycle', 'active') not in ('active', 'stable', 'temporary', 'historical'):
            raise ContractError('invalid_memory_lifecycle')
        if args.get('importance', 'medium') not in context.IMPORTANCE:
            raise ContractError('invalid_memory_importance')
        try:
            parse_due(args.get('valid_until'))
        except ValueError as exc:
            raise ContractError('invalid_memory_expiry') from exc


def _revision(value):
    return isinstance(value, str) and bool(value) and all('0' <= c <= '9' for c in value)


def _unavailable(reason):
    from .service_host import ServiceUnavailable
    raise ServiceUnavailable(reason) from None


def _binding_mismatch():
    from .service_host import ServiceRejected
    raise ServiceRejected('memory_authority_binding_mismatch') from None


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=True).encode()).hexdigest()


def _store_id(store):
    return str(Path(store.db_path).resolve())


def _safe_control_path(path):
    """Host-owned sibling leaves; reject aliases, special files and writable peers."""
    path = Path(path)
    parent = path.parent.resolve()
    while not parent.exists():
        parent = parent.parent
    while True:
        info = parent.stat()
        if (info.st_uid not in (0, os.geteuid()) or
                (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise ValueError('memory_control_unsafe_parent')
        if parent == parent.parent:
            break
        parent = parent.parent
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022 or info.st_nlink != 1):
        raise ValueError('memory_control_unsafe_file')


def _read_control(path):
    try:
        _safe_control_path(path)
        before = path.lstat()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'r', encoding='utf-8') as stream:
            after = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino, before.st_mode, before.st_uid, before.st_nlink) != (
                    after.st_dev, after.st_ino, after.st_mode, after.st_uid, after.st_nlink):
                return None
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError('duplicate_control_key')
                    result[key] = value
                return result
            result = json.load(stream, object_pairs_hook=unique)
        return result if isinstance(result, dict) else None
    except (OSError, ValueError):
        return None


def _write_control(path, record):
    """Atomic host record; no texts, tickets or snapshot-supplied permissions."""
    _safe_control_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix='.memory-control-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(record, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(staged):
            os.unlink(staged)


class _WriterFence:
    """Reenter the ORIGINAL Store mutex, not a second uncoordinated local lock.

    All existing Store.command/student_admin writers continue acquiring it.
    Existing references to the underlying mutex also retain exclusion. Install
    only during trusted host setup; raw SQL/restore must use this same boundary.
    """
    def __init__(self, mutex):
        self.mutex = mutex
        self.local = threading.local()

    def acquire(self, blocking=True, timeout=-1):
        depth = getattr(self.local, 'depth', 0)
        if not depth and not self.mutex.acquire(blocking, timeout):
            return False
        self.local.depth = depth + 1
        return True

    def release(self):
        self.local.depth -= 1
        if not self.local.depth:
            self.mutex.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


def _writer_fence(store):
    if not isinstance(store._lock, _WriterFence):
        store._lock = _WriterFence(store._lock)
    return store._lock


class _WriterLifetime:
    """Per-instance revocation, installed before the host exposes the writer.

    Wrap that instance's close under its original writer mutex and revoke
    BEFORE releasing the fd, including when a captured Store.close was used.
    Repeated close must not unlock a replacement writer's reused descriptor.
    """
    def __init__(self, store):
        # Revocation and resource retirement are different facts. A closed
        # SQLite connection still leaves the Store's writer lock held.
        self.closed = False
        self.resources_released = False
        self.connection = store.conn
        self.lock_fd = store._lock_fd
        # Pin the open file description, not its recyclable descriptor number.
        self._owned_fd = os.dup(self.lock_fd)
        mutex = self._mutex = _writer_fence(store)

        def retire():
            with mutex:
                self.closed = True
                if self.resources_released:
                    return
                same_fd = self._same_lock_fd(store)
                try:
                    self.connection.close()
                finally:
                    try:
                        fcntl.flock(self._owned_fd, fcntl.LOCK_UN)
                    finally:
                        try:
                            if same_fd:
                                os.close(self.lock_fd)
                        finally:
                            os.close(self._owned_fd)
                            self.resources_released = True
                            if store._lock_fd == self.lock_fd:
                                store._lock_fd = -1

        store.close = retire

    def _same_lock_fd(self, store):
        """Compare open file descriptions under the original writer mutex.

        The regular Store lock file has no data I/O. dup shares its seek
        position; an independently reopened (even same-inode) fd does not.
        Restore the pinned offset after this deterministic alias check.
        """
        # Pin the original fence: neither caller discipline nor a replacement
        # store._lock may allow concurrent changes to the dup-shared offset.
        with self._mutex:
            if self.resources_released or store._lock_fd != self.lock_fd:
                return False
            position = os.lseek(self._owned_fd, 0, os.SEEK_CUR)
            try:
                other = os.lseek(self.lock_fd, 0, os.SEEK_CUR)
                probe = other ^ 1
                os.lseek(self._owned_fd, probe, os.SEEK_SET)
                return os.lseek(self.lock_fd, 0, os.SEEK_CUR) == probe
            except OSError:
                return False
            finally:
                os.lseek(self._owned_fd, position, os.SEEK_SET)

    def assert_open(self, store):
        if self.closed or store.conn is not self.connection:
            _unavailable('memory_current_authority_unavailable')
        try:
            self.connection.execute('SELECT 1')
            if not self._same_lock_fd(store):
                self.closed = True
                _unavailable('memory_current_authority_unavailable')
        except sqlite3.ProgrammingError:
            self.closed = True
            _unavailable('memory_current_authority_unavailable')
        except (OSError, ValueError, sqlite3.Error):
            _unavailable('memory_current_authority_unavailable')


def _writer_lifetime(store):
    if not hasattr(store, '_memory_writer_lifetime'):
        store._memory_writer_lifetime = _WriterLifetime(store)
    return store._memory_writer_lifetime


def _scope_state(store, owner_ref, scope):
    """Complete persisted state, including historical/expired subjects/events."""
    reader = open_reader(store.db_path)
    try:
        reader.execute('BEGIN')
        items = [dict(zip(context.FIELDS, row)) for row in reader.execute(
            'SELECT %s FROM context_items WHERE owner_ref=? AND scope=? ORDER BY subject_key' %
            ','.join(context.FIELDS), (owner_ref, scope))]
        events = [dict(row) for row in reader.execute(
            'SELECT * FROM context_events WHERE owner_ref=? AND scope=? ORDER BY id', (owner_ref, scope))]
        ids = {item['context_id'] for item in items}
        complete = all(event['context_id'] in ids for event in events)
        subjects = {}
        for item in items:
            history = [event for event in events if event['context_id'] == item['context_id']]
            complete = complete and bool(history) and max(event['version'] for event in history) == item['version']
            subjects[item['subject_key']] = {
                'version': item['version'], 'withdrawn': item['lifecycle'] == 'withdrawn',
                'record_commitment': _digest({'record': item, 'events': history}),
            }
        return {'owner_ref': owner_ref, 'scope': scope,
                'scope_revision': str(max((event['id'] for event in events), default=0)),
                'complete': bool(complete), 'subjects': subjects}
    finally:
        reader.close()


def _all_scopes(store):
    reader = open_reader(store.db_path)
    try:
        return set(map(tuple, reader.execute('SELECT owner_ref,scope FROM context_items '
                                             'UNION SELECT owner_ref,scope FROM context_events')))
    finally:
        reader.close()


class MemoryAuthorityPort:
    """Concrete current Core reader, explicitly bound by the trusted host.

    control_path is NOT in the Core package. establish_current is provisioning,
    not a wire operation. The host must preserve this control across target
    rollback and must never restore the currently bound source in place.
    """
    def __init__(self, store, *, control_path):
        self.store = store
        self.control_path = Path(control_path)
        self._mutex = threading.RLock()
        self._writer_store = store
        self._writer_lifetime = _writer_lifetime(store)

    def establish_current(self, *, authority_id, authority_epoch):
        if not _text(authority_id) or not _text(authority_epoch):
            raise ValueError('memory_authority_binding_required')
        with self.fence():
            self._assert_writer()
            _write_control(self.control_path, {'store_id': _store_id(self.store),
                'authority_id': authority_id, 'authority_epoch': authority_epoch})

    @contextmanager
    def fence(self):
        with self._mutex:
            # Reject an unapproved replacement before acquiring its mutex: it
            # may not even have the reentrant writer fence installed.
            if self.store is not self._writer_store:
                _unavailable('memory_current_authority_unavailable')
            with self.store._lock:
                yield

    def identity(self):
        with self.fence():
            self._assert_writer()
            record = _read_control(self.control_path)
            if (not record or set(record) not in ({'store_id','authority_id','authority_epoch'},
                    {'store_id','authority_id','authority_epoch','handoff_epoch'}) or
                    not _text(record.get('authority_id')) or
                    not _text(record.get('authority_epoch'))):
                _unavailable('memory_current_authority_unavailable')
            if record.get('store_id') != _store_id(self.store):
                _binding_mismatch()
            return record

    def _assert_writer(self):
        if (self.store is not self._writer_store or self._writer_lifetime.closed
                or self.store._memory_writer_lifetime is not self._writer_lifetime):
            _unavailable('memory_current_authority_unavailable')
        # Also reject a closed connection if trusted code bypassed the instance
        # wrapper with Store.close(store) or a previously captured close method.
        self._writer_lifetime.assert_open(self.store)

    def head(self, *, owner_ref, scope):
        with self.fence():
            identity = self.identity()
            return dict(_scope_state(self.store, owner_ref, scope),
                        authority_id=identity['authority_id'], authority_epoch=identity['authority_epoch'])

    def handoff(self, target_store, *, store_epoch):
        """Host-only exclusive transfer after exact, full Core Memory equality.

        Retire the old Store before promoting target; never two live authority
        writers. Caller owns all other Core domain gates for this transfer.
        """
        if not _text(store_epoch):
            raise ValueError('memory_handoff_epoch_required')
        if target_store is self.store:
            self.identity()
            return
        _writer_fence(target_store)
        lifetime = _writer_lifetime(target_store)
        with self.fence(), target_store._lock:
            identity = self.identity()
            lifetime.assert_open(target_store)
            for owner, scope in _all_scopes(self.store) | _all_scopes(target_store):
                if _scope_state(self.store, owner, scope) != _scope_state(target_store, owner, scope):
                    _unavailable('memory_reconciliation_required')
            self.store.close()
            self.store = target_store
            self._writer_store, self._writer_lifetime = target_store, lifetime
            _write_control(self.control_path, dict(identity, store_id=_store_id(target_store),
                                                   handoff_epoch=store_epoch))


@dataclass(frozen=True)
class MemoryDecision:
    state: str
    reason: str | None
    owner_ref: str
    scope: str
    store_epoch: str
    authority_epoch: str
    scope_revision: str | None


@dataclass(frozen=True)
class FenceTicket:
    store_id: str
    store_epoch: str
    recovery_id: str


@dataclass(frozen=True)
class RestoreTicket:
    store_id: str
    store_epoch: str
    recovery_id: str


@dataclass(frozen=True)
class ReadyReceipt:
    store_id: str
    store_epoch: str
    recovery_id: str
    authority_epoch: str


class MemoryRecoveryGuard:
    """Opaque host tickets and fail-closed control outside recovered data.

    Missing control never means READY. Reads can serve an exactly reconciled
    target. Writes additionally require exclusive authority handoff to target.
    """
    def __init__(self, store, *, authority, control_path):
        self.store, self.authority = store, authority
        self.control_path = Path(control_path)
        if self.control_path.resolve() == self.authority.control_path.resolve():
            raise ValueError('memory_controls_must_be_separate')
        _writer_fence(store)
        self._target_store = store
        self._target_mutex = store._lock
        self._target_lifetime = _writer_lifetime(store)
        self._decisions = {}
        self._restore = self._receipt = self._snapshot = None
        self._proof = None
        self._quiescing = None

    @contextmanager
    def _boundary(self):
        try:
            if self.store is not self._target_store:
                _unavailable('memory_current_authority_unavailable')
            with self.authority.fence(), self._target_mutex:
                self._assert_target()
                yield
                self._assert_target()
        except (OSError, ValueError, sqlite3.Error):
            _unavailable('memory_current_authority_unavailable')

    def _assert_target(self):
        if (self.store is not self._target_store or self.store._lock is not self._target_mutex
                or self.store._memory_writer_lifetime is not self._target_lifetime):
            _unavailable('memory_current_authority_unavailable')
        self._target_lifetime.assert_open(self.store)

    def _control(self):
        record = _read_control(self.control_path)
        if (not record or set(record) not in (
                {'store_id','store_epoch','state','recovery_id'},
                {'store_id','store_epoch','state','recovery_id','authority_id','authority_epoch'})):
            _unavailable('memory_recovery_quarantined')
        if record.get('store_id') != _store_id(self.store):
            _binding_mismatch()
        if not _text(record.get('store_epoch')):
            _unavailable('memory_recovery_quarantined')
        return record

    def _save(self, record, **changes):
        record = dict(record, **changes)
        _write_control(self.control_path, record)
        return record

    def _head(self, owner_ref, scope):
        try:
            identity = self.authority.identity()
            head = self.authority.head(owner_ref=owner_ref, scope=scope)
        except (OSError, ValueError, sqlite3.Error):
            _unavailable('memory_current_authority_unavailable')
        if (not isinstance(head, dict) or head.get('owner_ref') != owner_ref or head.get('scope') != scope
                or head.get('authority_id') != identity['authority_id']
                or head.get('authority_epoch') != identity['authority_epoch']):
            _binding_mismatch()
        if head.get('complete') is not True:
            _unavailable('memory_authority_incomplete')
        if not _revision(head.get('scope_revision')) or not isinstance(head.get('subjects'), dict):
            _unavailable('memory_authority_incomplete')
        for subject, entry in head['subjects'].items():
            if (not _text(subject) or not isinstance(entry, dict) or type(entry.get('version')) is not int
                    or entry['version'] < 1 or type(entry.get('withdrawn')) is not bool
                    or not _text(entry.get('record_commitment'))):
                _unavailable('memory_authority_incomplete')
        return head

    def _compare(self, owner_ref, scope):
        head = self._head(owner_ref, scope)
        target = _scope_state(self.store, owner_ref, scope)
        if target != {key: head[key] for key in target}:
            self._save(self._control(), state='QUARANTINED')
            _unavailable('memory_reconciliation_required')
        return head

    def _full_proof(self):
        identity = self.authority.identity()
        record = self._control()
        if (record.get('state') in ('QUARANTINED', 'RECONCILING', 'READY_TO_ACTIVATE')
                and self.store is self.authority.store
                and identity.get('handoff_epoch') != record['store_epoch']):
            # A restore target can never certify itself as a current source.
            _unavailable('memory_current_authority_unavailable')
        states = []
        for owner, scope in sorted(_all_scopes(self.store) | _all_scopes(self.authority.store)):
            states.append(self._compare(owner, scope))
        # Empty Memory still requires a current, complete bound authority.
        self._compare('legacy', 'shared')
        return _digest({'identity': {key: identity[key] for key in ('authority_id','authority_epoch')},
                        'states': states})

    def initialize_live(self):
        """Explicit host provisioning only for the bound live authority itself."""
        with self._boundary():
            if self.store is not self.authority.store:
                _binding_mismatch()
            if self.control_path.exists():
                record = self._control()
                if record.get('state') == 'QUIESCING' and self._quiescing:
                    self._resume_live_snapshot()
                    record = self._control()
                if record.get('state') != 'READY':
                    _unavailable('memory_recovery_quarantined')
                return
            identity = self.authority.identity()
            _write_control(self.control_path, {'store_id': _store_id(self.store),
                'store_epoch': uuid.uuid4().hex, 'state': 'READY', 'recovery_id': None,
                'authority_id': identity['authority_id'], 'authority_epoch': identity['authority_epoch']})

    @contextmanager
    def scope_fence(self, *, store, owner_ref, scope):
        with self._boundary():
            if store is not self.store:
                _binding_mismatch()
            record = self._control()
            if record.get('state') != 'READY':
                _unavailable('memory_recovery_quarantined')
            head = self._compare(owner_ref, scope)
            if (record.get('authority_id'), record.get('authority_epoch')) != (head['authority_id'], head['authority_epoch']):
                self._save(record, state='QUARANTINED')
                _unavailable('memory_recovery_fence_changed')
            decision = MemoryDecision('ready', None, owner_ref, scope, record['store_epoch'],
                                      head['authority_epoch'], head['scope_revision'])
            self._decisions[id(decision)] = (decision, head['authority_id'], threading.get_ident())
            try:
                yield decision
            finally:
                self._decisions.pop(id(decision), None)

    def assert_current(self, decision):
        issued = self._decisions.get(id(decision))
        if not issued or issued[0] is not decision or issued[2] != threading.get_ident():
            _unavailable('memory_recovery_fence_changed')
        # Only the issuing thread inside scope_fence owns this decision and
        # already holds the original writer mutex for the target check.
        self._assert_target()
        record = self._control()
        identity = self.authority.identity()
        if (record.get('state') != 'READY' or record['store_epoch'] != decision.store_epoch
                or identity['authority_epoch'] != decision.authority_epoch or identity['authority_id'] != issued[1]):
            _unavailable('memory_recovery_fence_changed')
        head = self._compare(decision.owner_ref, decision.scope)
        if head['scope_revision'] != decision.scope_revision:
            _unavailable('memory_recovery_fence_changed')

    def verify_records(self, decision, records, tombstones=()):
        head = self._head(decision.owner_ref, decision.scope)
        reader = open_reader(self.store.db_path)
        try:
            for item in records:
                subject = head['subjects'].get(item.get('subject_key')) if isinstance(item, dict) else None
                if isinstance(item, dict) and (item.get('owner_ref'), item.get('scope')) != (decision.owner_ref, decision.scope):
                    _binding_mismatch()
                if (not subject or subject['withdrawn'] or item.get('version') != subject['version']
                        or item != context._by_subject(reader, item['subject_key'], decision.owner_ref, decision.scope)):
                    _unavailable('memory_reconciliation_required')
            for tombstone in tombstones:
                subject = head['subjects'].get(tombstone.get('subject_key')) if isinstance(tombstone, dict) else None
                if not subject or not subject['withdrawn'] or tombstone.get('version') != subject['version']:
                    _unavailable('memory_reconciliation_required')
                item = context._by_subject(reader, tombstone['subject_key'], decision.owner_ref, decision.scope)
                if tombstone != {key: item[key] for key in ('subject_key','version','updated_at')}:
                    _unavailable('memory_reconciliation_required')
        finally:
            reader.close()

    def retire(self):
        """Host shutdown revokes every issued/live reference before socket drain."""
        with self._target_mutex:
            self._target_lifetime.closed = True

    def status(self):
        record, state, blockers = {}, 'QUARANTINED', []
        authority_state = 'current'
        try:
            with self._boundary():
                record = self._control()
                state = record.get('state', 'QUARANTINED')
                if state not in ('READY','QUIESCING','QUARANTINED','RECONCILING','READY_TO_ACTIVATE'):
                    _unavailable('memory_recovery_quarantined')
                identity = self.authority.identity()
                if (state in ('READY', 'QUIESCING', 'READY_TO_ACTIVATE')
                        and (record.get('authority_id'), record.get('authority_epoch')) !=
                        (identity['authority_id'], identity['authority_epoch'])):
                    _unavailable('memory_recovery_fence_changed')
                for owner, scope in sorted(_all_scopes(self.store) | _all_scopes(self.authority.store)):
                    head = self._head(owner, scope)
                    target = _scope_state(self.store, owner, scope)
                    if target != {key: head[key] for key in target}:
                        _unavailable('memory_reconciliation_required')
                self._head('legacy', 'shared')
                if self._control() != record or self.authority.identity() != identity:
                    _unavailable('memory_recovery_fence_changed')
        except Exception as exc:
            authority_state = 'incomplete' if str(exc) == 'memory_authority_incomplete' else 'unavailable'
            blockers.append(str(exc) if str(exc).startswith('memory_') else 'memory_current_authority_unavailable')
            state = 'QUARANTINED'
        if state != 'READY':
            if 'memory_recovery_quarantined' not in blockers:
                blockers.append('memory_recovery_quarantined')
        return dict(domain='memory', store_id=_store_id(self.store), store_epoch=record.get('store_epoch'),
                    state=state, recovery_id=record.get('recovery_id'), authority_state=authority_state,
                    active_provider_calls=None, active_publications=None,
                    counts_applicable=False, blockers=blockers)

    @contextmanager
    def snapshot_fence(self, *, recovery_id, expected_epoch, mode, deadline):
        if mode not in ('reject', 'drain') or not _text(recovery_id):
            raise ValueError('invalid_memory_snapshot_fence')
        # Wait for existing Core writers outside any SQLite transaction.
        remaining = max(0, deadline - time.monotonic())
        if remaining == 0:
            _unavailable('memory_recovery_quarantined')
        mutex = self.authority._mutex
        ok = mutex.acquire(False) if mode == 'reject' else mutex.acquire(timeout=remaining)
        if not ok:
            _unavailable('memory_recovery_quarantined')
        try:
            with self.authority._mutex:
                locks = list(dict.fromkeys((self.authority.store._lock, self.store._lock)))
                acquired = []
                try:
                    for lock in locks:
                        remaining = max(0, deadline - time.monotonic())
                        ok = lock.acquire(False) if mode == 'reject' else lock.acquire(timeout=remaining)
                        if not ok:
                            _unavailable('memory_recovery_quarantined')
                        acquired.append(lock)
                    self._assert_target()
                    # Snapshots only certify the current live writer. A
                    # reconciled read target must retain its READY admission.
                    if self.store is not self.authority.store:
                        _unavailable('memory_current_authority_unavailable')
                    record = self._control()
                    if record['store_epoch'] != expected_epoch:
                        _unavailable('memory_recovery_fence_changed')
                    if record.get('state') != 'READY':
                        _unavailable('memory_recovery_quarantined')
                    identity = self.authority.identity()
                    if (record.get('authority_id'), record.get('authority_epoch')) != (
                            identity['authority_id'], identity['authority_epoch']):
                        _unavailable('memory_recovery_fence_changed')
                    quiescing = dict(record, state='QUIESCING', recovery_id=recovery_id)
                    pending = (quiescing, self.store, self.authority, identity)
                    self._quiescing = pending
                    try:
                        # replace can publish successfully before directory
                        # fsync fails. Keep the host token across that failure.
                        self._save(record, state='QUIESCING', recovery_id=recovery_id)
                        proof = self._full_proof()
                        if self._control() != quiescing or self.authority.identity() != identity:
                            _unavailable('memory_recovery_fence_changed')
                        if time.monotonic() >= deadline:
                            _unavailable('memory_recovery_quarantined')
                    except Exception:
                        # Retain a host-only retry token if the source is still
                        # unreadable; never mask the original proof failure.
                        try:
                            if self._quiescing is pending:
                                if self._control() == quiescing:
                                    self._resume_live_snapshot()
                                else:
                                    self._quiescing = None
                        except Exception:
                            pass
                        raise
                    ticket = FenceTicket(record['store_id'], record['store_epoch'], recovery_id)
                    self._snapshot = (ticket, proof, threading.get_ident(), deadline)
                    try:
                        yield ticket
                        if self._snapshot is not None:
                            self.snapshot_manifest(ticket)
                    finally:
                        self._snapshot = None
                        self._finish_live_snapshot(proof)
                finally:
                    for lock in reversed(acquired):
                        lock.release()

        finally:
            mutex.release()

    def _finish_live_snapshot(self, proof):
        """Normal ticketed exit must preserve the issued snapshot proof."""
        self._restore_live_admission(expected_proof=proof)

    def _resume_live_snapshot(self):
        """Caller holds both writer fences. Retry via initialize_live only.

        The in-memory token cannot survive restore/restart or certify a target.
        A fresh full proof is required even when no ticket was ever issued.
        """
        self._restore_live_admission()

    def _restore_live_admission(self, *, expected_proof=None):
        self._assert_target()
        pending = self._quiescing
        if not pending:
            return
        record, live, authority, identity = pending
        def unchanged():
            return (self._quiescing is pending and self.store is live is self.authority.store
                    and self.authority is authority
                    and not self._restore and not self._receipt and not self._snapshot and not self._decisions
                    and self._control() == record and self.authority.identity() == identity)
        if not unchanged():
            _unavailable('memory_recovery_fence_changed')
        current_proof = self._full_proof()
        self._assert_target()
        if not unchanged() or (expected_proof is not None and current_proof != expected_proof):
            _unavailable('memory_recovery_fence_changed')
        self._save(record, state='READY', recovery_id=None)
        self._quiescing = None

    def snapshot_manifest(self, ticket):
        if (not self._snapshot or self._snapshot[0] is not ticket
                or self._snapshot[2] != threading.get_ident()
                or time.monotonic() >= self._snapshot[3]):
            _unavailable('memory_recovery_fence_changed')
        record = self._control()
        identity = self.authority.identity()
        if (record.get('authority_id'), record.get('authority_epoch')) != (
                identity['authority_id'], identity['authority_epoch']):
            _unavailable('memory_recovery_fence_changed')
        if record['store_epoch'] != ticket.store_epoch or self._full_proof() != self._snapshot[1]:
            _unavailable('memory_recovery_fence_changed')
        if (self._control() != record or self.authority.identity() != identity
                or time.monotonic() >= self._snapshot[3]):
            _unavailable('memory_recovery_fence_changed')
        return dict(domain='memory', store_id=ticket.store_id, store_epoch=ticket.store_epoch,
                    recovery_id=ticket.recovery_id, memory_commitment=self._snapshot[1],
                    authority_epoch=identity['authority_epoch'])

    def begin_restore(self, *, recovery_id, snapshot_manifest):
        if not _text(recovery_id) or not isinstance(snapshot_manifest, dict):
            raise ValueError('invalid_memory_restore')
        with self._boundary():
            epoch = uuid.uuid4().hex
            record = {'store_id': _store_id(self.store), 'store_epoch': epoch,
                      'recovery_id': recovery_id, 'state': 'QUARANTINED'}
            _write_control(self.control_path, record)
            self._restore = RestoreTicket(record['store_id'], epoch, recovery_id)
            self._receipt = self._proof = None
            self._quiescing = None
            return self._restore

    def _valid_restore(self, ticket):
        record = self._control()
        if (ticket is None or ticket is not self._restore or record['store_epoch'] != ticket.store_epoch
                or record.get('recovery_id') != ticket.recovery_id):
            _unavailable('memory_recovery_fence_changed')
        return record

    def _restore_record(self, ticket, expected, *, receipt=None, failed=False):
        record = self._valid_restore(ticket)
        # _compare may already quarantine this SAME epoch when equality fails.
        # Accept that failure state only; never allow a changed ticket/binding.
        same = record == expected or (failed and record == dict(expected, state='QUARANTINED'))
        if not same or (receipt is not None and receipt is not self._receipt):
            _unavailable('memory_recovery_fence_changed')
        return record

    def reconcile(self, ticket):
        with self._boundary():
            record = self._valid_restore(ticket)
            record = self._save(record, state='RECONCILING')
            try:
                proof = self._full_proof()
                identity = self.authority.identity()
            except Exception:
                current = self._restore_record(ticket, record, failed=True)
                self._save(current, state='QUARANTINED')
                raise
            current = self._restore_record(ticket, record)
            self._save(current, state='READY_TO_ACTIVATE', authority_id=identity['authority_id'],
                       authority_epoch=identity['authority_epoch'])
            self._receipt = ReadyReceipt(record['store_id'], record['store_epoch'], record['recovery_id'], identity['authority_epoch'])
            self._proof = proof
            return self._receipt

    def activate(self, receipt):
        with self._boundary():
            if receipt is not self._receipt or receipt is None:
                _unavailable('memory_recovery_fence_changed')
            ticket, expected_proof = self._restore, self._proof
            record = self._valid_restore(ticket)
            try:
                valid = (record.get('state') == 'READY_TO_ACTIVATE'
                         and receipt.authority_epoch == self.authority.identity()['authority_epoch']
                         and self._full_proof() == expected_proof)
            except Exception:
                current = self._restore_record(ticket, record, receipt=receipt, failed=True)
                self._save(current, state='QUARANTINED')
                raise
            current = self._restore_record(ticket, record, receipt=receipt)
            if not valid:
                self._save(current, state='QUARANTINED')
                _unavailable('memory_recovery_fence_changed')
            self._save(current, state='READY', recovery_id=None)
            self._receipt = self._restore = self._proof = None
            return self.status()

    def abort(self, ticket):
        with self._boundary():
            if self._snapshot and self._snapshot[0] is ticket:
                self._snapshot = None
                return self.status()  # Context exit alone may restore unchanged live admission.
            record = self._valid_restore(ticket)
            self._save(record, state='QUARANTINED')
            self._restore = self._receipt = self._proof = None
            return self.status()


# No connection discovery or alternate authority: only the actual host registers.
_LIVE_GUARDS = weakref.WeakValueDictionary()


def host_memory_paths(db_path):
    db = Path(db_path)
    return Path(str(db) + '.memory-authority.json'), Path(str(db) + '.memory-control.json')


def preflight_host_memory(db_path, blob_dir, *, adopt=False, authority_path=None):
    """Run before Store construction; refusals preserve database/control bytes."""
    db = Path(db_path)
    default_authority, control_path = host_memory_paths(db)
    if authority_path is not None and not Path(authority_path).is_absolute():
        raise ValueError('memory_authority_path_must_be_absolute')
    authority_path = default_authority if authority_path is None else Path(authority_path)
    reserved = {Path(str(db) + suffix).resolve() for suffix in ('', '.lock', '-wal', '-shm')}
    if authority_path.resolve() == control_path.resolve():
        raise ValueError('memory_controls_must_be_separate')
    for path in (authority_path, control_path):
        _safe_control_path(path)
        if path.resolve() in reserved or Path(blob_dir).resolve() in (path.resolve(), *path.resolve().parents):
            raise ValueError('memory_control_inside_snapshot_target')
    if db.is_symlink():
        raise ValueError('memory_database_alias_refused')
    present = [path.exists() for path in (authority_path, control_path)]
    if not any(present):
        if db.exists() and not adopt:
            raise ValueError('memory_trusted_adoption_required')
        return True
    if not all(present) or not db.is_file():
        raise ValueError('memory_continuity_missing')
    authority, control = _read_control(authority_path), _read_control(control_path)
    if (not authority or set(authority) not in ({'store_id','authority_id','authority_epoch'},
            {'store_id','authority_id','authority_epoch','handoff_epoch'}) or not control
            or set(control) != {'store_id','store_epoch','state','recovery_id','authority_id','authority_epoch'}
            or control.get('state') != 'READY' or not _text(control.get('store_epoch'))
            or control.get('recovery_id') is not None
            or authority.get('store_id') != str(db.resolve())
            or control.get('store_id') != str(db.resolve())
            or any(not _text(authority.get(k)) or authority.get(k) != control.get(k)
                   for k in ('authority_id','authority_epoch'))):
        raise ValueError('memory_continuity_refused')
    return False


def bind_host_memory(store, *, provision=False, authority_path=None):
    default_authority, control_path = host_memory_paths(store.db_path)
    authority_path = default_authority if authority_path is None else Path(authority_path)
    authority = MemoryAuthorityPort(store, control_path=authority_path)
    guard = MemoryRecoveryGuard(store, authority=authority, control_path=control_path)
    if provision:
        if authority_path.exists() or control_path.exists():
            raise ValueError('memory_continuity_exists')
        authority.establish_current(authority_id=uuid.uuid4().hex, authority_epoch=uuid.uuid4().hex)
        guard.initialize_live()
    if guard.status()['state'] != 'READY':
        raise ValueError('memory_continuity_refused')
    store._memory_recovery_guard = guard
    _LIVE_GUARDS[_store_id(store)] = guard
    return guard


def bound_snapshot_guard(db_path):
    guard = _LIVE_GUARDS.get(str(Path(db_path).resolve()))
    if guard is not None:
        return guard
    # A hard-link read view must not silently downgrade an in-process live
    # host to the offline API. Returning its guard makes binding checks refuse
    # the alias; no new Store/connection or alternate mutex is constructed.
    try:
        source = Path(db_path).stat()
    except OSError:
        return None
    for candidate in list(_LIVE_GUARDS.values()):
        try:
            bound = Path(candidate.store.db_path).stat()
        except OSError:
            continue
        if (source.st_dev, source.st_ino) == (bound.st_dev, bound.st_ino):
            return candidate
    return None


class MemoryService:
    def __init__(self, store, bindings, clock, *, recovery_guard=None):
        self.store = store
        self.bindings = validate_memory_bindings(bindings)
        self.clock = clock
        self.recovery_guard = recovery_guard

    def call(self, operation, args, selector):
        from .service_host import ServiceRejected, ServiceUnavailable
        if operation not in OPERATIONS:
            raise ContractError('unknown_memory_operation')
        if not isinstance(selector, str) or selector not in self.bindings:
            raise ServiceUnavailable('memory_selector_unconfigured')
        grant = self.bindings[selector]
        if not grant['read' if operation in READ_OPERATIONS else 'write']:
            raise ServiceRejected('memory_grant_denied')
        _validate_arguments(operation, args)
        return self.call_bound(operation, args, owner_ref=grant['owner_ref'], scope=grant['scope'])

    def bound_port(self, *, owner_ref, scope, invocation_authority=None, binding_ref=None):
        """Host-only closure: operation JSON can never select owner or scope."""
        if not _text(owner_ref) or not _text(scope):
            raise ValueError('memory_host_binding_required')
        def permission(operation):
            if invocation_authority is not None:
                invocation_authority.require_tool(binding_ref, operation)
        def port(operation, args):
            return self.call_bound(operation, args, owner_ref=owner_ref, scope=scope,
                                   invocation_permission=permission)
        port._memory_service = self
        port.invocation_authority = invocation_authority
        port.binding_ref = binding_ref
        return port

    def call_bound(self, operation, args, *, owner_ref, scope, invocation_permission=None):
        from .service_host import ServiceRejected, ServiceUnavailable
        if operation not in OPERATIONS:
            raise ContractError('unknown_memory_operation')
        _validate_arguments(operation, args)
        binding = {'owner_ref': owner_ref, 'scope': scope}
        guard = self.recovery_guard
        if guard is None:
            raise ServiceUnavailable('memory_current_authority_unavailable')
        receipt = None
        try:
            with guard.scope_fence(store=self.store, **binding) as decision:
                if invocation_permission is not None: invocation_permission(operation)
                now = self.clock()
                if operation in WRITE_OPERATIONS:
                    if guard.authority.store is not self.store:
                        raise ServiceUnavailable('memory_current_authority_unavailable')
                    command_args = dict(args)
                    replay = context.replay_context(self.store.conn, operation, command_args, **binding)
                    expected = command_args.get('expected_scope_revision')
                    if replay is None and expected is not None and expected != decision.scope_revision:
                        guard.assert_current(decision)
                        return {'applied': False, 'reason': 'version_conflict', 'context': None}
                    guard.assert_current(decision)
                    receipt = replay if replay is not None else self.store.command(operation, command_args, now, **binding)
                    try:
                        # Re-issue a decision for our committed scope revision while
                        # STILL holding the original authority/Store boundary.
                        with guard.scope_fence(store=self.store, **binding) as current:
                            if (current.store_epoch, current.authority_epoch) != (decision.store_epoch, decision.authority_epoch):
                                raise ServiceUnavailable('memory_recovery_fence_changed')
                            item = receipt.get('context')
                            if receipt.get('reason') == 'version_conflict' or (item and item.get('lifecycle') == 'withdrawn'):
                                receipt = dict(receipt, context=None)
                            elif item:
                                guard.verify_records(current, [item])
                            guard.assert_current(current)
                    except (ServiceUnavailable, ServiceRejected, OSError, ValueError, sqlite3.Error):
                        # Commit already happened. Never misreport it as unapplied.
                        receipt = dict(receipt, context=None, revision=None)
                    return receipt
                reader = open_reader(self.store.db_path)
                try:
                    if operation == 'replay_status':
                        result = context.replay_status(reader, **args, **binding)
                    elif operation == 'get_memory_snapshot':
                        result = context.get_memory_snapshot(reader, now=now, **binding)
                        if (result['owner_ref'], result['scope']) != (decision.owner_ref, decision.scope):
                            _binding_mismatch()
                        guard.verify_records(decision, result['facts'], result['tombstones'])
                        if result['scope_revision'] != decision.scope_revision:
                            raise ServiceUnavailable('memory_recovery_fence_changed')
                        result['recovery_guard'] = {'contract': 'memory-read-guard/1', 'state': 'ready',
                            'store_epoch': decision.store_epoch, 'authority_epoch': decision.authority_epoch,
                            'scope_revision': decision.scope_revision}
                    else:
                        result = context.get_context(reader, args.get('include_historical', False), **binding)
                        guard.verify_records(decision, result)
                    guard.assert_current(decision)
                    return result
                finally:
                    reader.close()
        except Exception:
            if operation in WRITE_OPERATIONS and receipt is not None:
                return dict(receipt, context=None, revision=None)
            raise
