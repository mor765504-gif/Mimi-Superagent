"""Serialized transactions on the host-owned SQLite connection.

The host passes its own connection lock. Callbacks must never await inside atomic.
The store does not own, migrate, commit unrelated transactions, or close the host DB.
"""
import json
import threading
from contextlib import contextmanager
from .contracts import ContractError, canonical
from .schema import TABLES


class _ReentrantHostLock:
    """Reenter only acquisitions made by this wrapper on the same thread.

    The underlying SessionDB mutex remains authoritative for other host users.
    Do not call this wrapper while already holding the raw non-reentrant mutex.
    """
    def __init__(self, lock):
        self.raw = lock
        self.local = threading.local()

    def __enter__(self):
        depth = getattr(self.local, 'depth', 0)
        if not depth:
            self.raw.acquire()
        self.local.depth = depth + 1
        return self

    def __exit__(self, *exc):
        self.local.depth -= 1
        if not self.local.depth:
            self.raw.release()


class Store:
    def __init__(self, connection, *, lock=None):
        self.connection = connection
        self.lock = _ReentrantHostLock(lock if lock is not None else threading.RLock())
        self.epoch  # fail closed if native migration was not installed

    @property
    def epoch(self):
        return int(self.connection.execute("SELECT value FROM mimi_orchestration_meta WHERE key='writer_epoch'").fetchone()[0])

    @property
    def version(self):
        return int(self.connection.execute("SELECT value FROM mimi_orchestration_meta WHERE key='work_version'").fetchone()[0])

    def check_writer(self, epoch):
        if epoch != self.epoch:
            raise ContractError('STALE_WRITER')

    @contextmanager
    def atomic(self, epoch=None):
        with self.lock:
            if self.connection.in_transaction:
                raise ContractError('HOST_TRANSACTION_ACTIVE')
            self.connection.execute('BEGIN IMMEDIATE')
            try:
                if epoch is not None:
                    self.check_writer(epoch)
                yield self
                self.connection.execute("UPDATE mimi_orchestration_meta SET value=CAST(value AS INTEGER)+1 WHERE key='work_version'")
                self.connection.commit()
            except BaseException:
                self.connection.rollback()
                raise

    def acquire_writer(self, owner):
        if not owner:
            raise ContractError('WRITER_OWNER_REQUIRED')
        with self.atomic():
            self.connection.execute("UPDATE mimi_orchestration_meta SET value=CAST(value AS INTEGER)+1 WHERE key='writer_epoch'")
            self.connection.execute("INSERT INTO mimi_orchestration_meta VALUES ('writer_owner',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (owner,))
            return self.epoch

    def _table(self, table):
        if table not in TABLES:
            raise ValueError(table)
        return 'mimi_orchestration_' + table

    def get(self, table, key):
        with self.lock:
            row = self.connection.execute(f'SELECT data FROM {self._table(table)} WHERE id=?', (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def all(self, table):
        with self.lock:
            return [json.loads(r[0]) for r in self.connection.execute(f'SELECT data FROM {self._table(table)} ORDER BY rowid')]

    def put(self, table, key, value, *, immutable=False):
        if not self.connection.in_transaction:
            raise RuntimeError('write outside transaction')
        old = self.get(table, key)
        if immutable and old is not None and old != value:
            raise ContractError('IDEMPOTENCY_CONFLICT')
        self.connection.execute(f'INSERT INTO {self._table(table)} VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data', (key, canonical(value)))
