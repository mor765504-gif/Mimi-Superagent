"""Order ledger (SQLite) and append-only audit log.

One row per spot_order call. The partial unique index is the duplicate-order
guard: at most one APPROVED / SUBMITTED / FILLED / PARTIALLY_FILLED / UNKNOWN row
per idempotency key, enforced by the database, not by a read-then-write race.
UNKNOWN is never read as failure; only a confirmed absence releases the key.
"""
import json
import os
import sqlite3
import threading
import time

STATUSES = ('PREVIEW', 'APPROVED', 'SUBMITTED', 'FILLED', 'PARTIALLY_FILLED', 'CANCELLED', 'REJECTED', 'UNKNOWN')
ACTIVE = ('APPROVED', 'SUBMITTED', 'FILLED', 'PARTIALLY_FILLED', 'UNKNOWN')
_ACTIVE_SQL = "('" + "','".join(ACTIVE) + "')"

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  request_id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL,
  client_order_id TEXT UNIQUE,
  binance_order_id TEXT,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL,
  amount TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  source TEXT,
  reason TEXT,
  detail TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS orders_one_active_per_key ON orders(idempotency_key)
  WHERE status IN %s;
""" % _ACTIVE_SQL


class Duplicate(Exception):
    pass


class Ledger:
    def __init__(self, path, clock=time.time):
        self._clock = clock
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._lock = threading.Lock()  # the daemon serves each connection on its own thread
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript(SCHEMA)

    def _q(self, sql, args=()):
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def _ms(self):
        return int(self._clock() * 1000)

    def insert(self, request_id, key, symbol, side, amount, status, source, reason, client_order_id=None, detail=None):
        """Insert a row; an ACTIVE status raises Duplicate if the key already has an active row."""
        assert status in STATUSES
        now = self._ms()
        try:
            self._q(
                'INSERT INTO orders (request_id, idempotency_key, client_order_id, symbol, side, amount, status, '
                'created_at, updated_at, source, reason, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                (request_id, key, client_order_id, symbol, side, str(amount), status, now, now, source, reason,
                 json.dumps(detail or {}, ensure_ascii=False, default=str)))
        except sqlite3.IntegrityError as exc:
            raise Duplicate(str(exc))

    def update(self, request_id, status, binance_order_id=None, detail=None):
        assert status in STATUSES
        row = self.get(request_id)
        merged = dict(json.loads(row['detail'] or '{}'), **(detail or {}))
        self._q('UPDATE orders SET status=?, binance_order_id=COALESCE(?, binance_order_id), updated_at=?, '
                        'detail=? WHERE request_id=?',
                        (status, None if binance_order_id is None else str(binance_order_id), self._ms(),
                         json.dumps(merged, ensure_ascii=False, default=str), request_id))

    def get(self, request_id):
        rows = self._q('SELECT * FROM orders WHERE request_id=?', (request_id,))
        return rows[0] if rows else None

    def active_for_key(self, key):
        return bool(self._q('SELECT 1 FROM orders WHERE idempotency_key=? AND status IN %s' % _ACTIVE_SQL, (key,)))

    def unknown(self):
        return self._q("SELECT * FROM orders WHERE status='UNKNOWN' ORDER BY created_at")

    def pending_reconciliation(self):
        """Include durable pre-response states left behind by a crashed sender."""
        return self._q("SELECT * FROM orders WHERE status IN ('APPROVED', 'SUBMITTED', 'UNKNOWN') "
                       "ORDER BY created_at")

    def used_since(self, since_ms):
        return self._q('SELECT amount FROM orders WHERE created_at>=? AND status IN %s' % _ACTIVE_SQL, (since_ms,))

    def since(self, since_ms, statuses=None):
        sql, args = 'SELECT * FROM orders WHERE created_at>=?', [since_ms]
        if statuses:
            sql += ' AND status IN (%s)' % ','.join('?' * len(statuses))
            args += list(statuses)
        return self._q(sql + ' ORDER BY created_at DESC', args)


def audit(path, record):
    """Append one JSON line and fsync. Callers pass already-scrubbed data."""
    line = json.dumps(record, ensure_ascii=False, default=str) + '\n'
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
