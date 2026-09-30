"""Single-writer SQLite Core store: open/migrate, exclusive writer lock,
ingest, and content-addressed blobs.

stdlib only, Python >= 3.9.
"""
import fcntl
import hashlib
import os
import sqlite3
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import contracts as c
from . import actions as _actions
from . import events as _events
from . import projections as _projections
from . import tasks as _tasks
from . import waiting as _waiting
from . import context as _context
from . import reconcile as _reconcile
from .usage import ledger as _ledger
from .subscriptions import service as _subscriptions

SCHEMA_DIR = Path(__file__).resolve().parent
# Ordered migrations applied to reach contracts.SCHEMA_VERSION. Each entry is
# (version, path-to-sql-file); files are applied in order, lowest first.
MIGRATIONS = [
    (1, SCHEMA_DIR / "schema_v1.sql"),
    (2, SCHEMA_DIR / "schema_v2.sql"),
    (3, SCHEMA_DIR / "schema_v3.sql"),
    (4, SCHEMA_DIR / "schema_v4.sql"),
    (5, SCHEMA_DIR / "schema_v5.sql"),
    (6, SCHEMA_DIR / "schema_v6.sql"),
    (7, SCHEMA_DIR / "schema_v7.sql"),
    (8, SCHEMA_DIR / "schema_v8.sql"),
    (9, SCHEMA_DIR / "schema_v9.sql"),
    (10, SCHEMA_DIR / "schema_v10.sql"),
    (11, SCHEMA_DIR / "schema_v11.sql"),
    (12, SCHEMA_DIR / "schema_v12.sql"),
    (13, SCHEMA_DIR / "schema_v13.sql"),
    (14, SCHEMA_DIR / "schema_v14.sql"),
    (15, SCHEMA_DIR / "schema_v15.sql"),
    (16, SCHEMA_DIR / "schema_v16.sql"),
]


class SchemaError(Exception):
    pass


class WriterLockError(Exception):
    pass


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def wal_is_safe(version=None):
    """SQLite's WAL-reset bug (https://sqlite.org/wal.html#walresetbug) can
    corrupt a WAL database; it is fixed in 3.51.3 and backported to 3.50.7 and
    3.44.6. On any other version Core uses journal_mode=DELETE instead."""
    v = tuple(int(x) for x in (version or sqlite3.sqlite_version).split("."))
    return v >= (3, 51, 3) or (3, 50, 7) <= v < (3, 51, 0) or (3, 44, 6) <= v < (3, 45, 0)


def journal_mode_for(version=None):
    return "WAL" if wal_is_safe(version) else "DELETE"


def _connect(path, readonly=False):
    if readonly:
        uri = "file:%s?mode=ro" % str(path)
        conn = sqlite3.connect(uri, uri=True, timeout=5, check_same_thread=False)
    else:
        conn = sqlite3.connect(str(path), timeout=5, check_same_thread=False)
    conn.isolation_level = None  # autocommit; we manage transactions explicitly
    conn.execute("PRAGMA busy_timeout=5000")
    if not readonly:
        conn.execute("PRAGMA journal_mode=%s" % journal_mode_for())
        conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _split_sql_statements(sql_text):
    """Split a .sql file into individual statements, so each can be run with
    conn.execute() inside an explicit transaction (conn.executescript()
    implicitly commits any pending transaction first, so it cannot be used
    between BEGIN and COMMIT/ROLLBACK). Statement boundaries come from
    SQLite's own tokenizer (sqlite3.complete_statement), so comments, quoted
    strings and trigger bodies (BEGIN ... END) are handled correctly."""
    statements = []
    buf = ""
    for line in sql_text.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            stmt = buf.strip()
            if stmt and not all(l.strip().startswith("--") or not l.strip() for l in stmt.splitlines()):
                statements.append(stmt)
            buf = ""
    if buf.strip() and not all(l.strip().startswith("--") or not l.strip() for l in buf.splitlines()):
        raise ValueError("incomplete SQL statement at end of schema file")
    return statements

def _apply_schema(conn):
    """From-zero: apply every migration up to contracts.SCHEMA_VERSION in one
    atomic transaction and record schema_version=SCHEMA_VERSION."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        for _version, path in MIGRATIONS:
            for stmt in _split_sql_statements(path.read_text()):
                conn.execute(stmt)
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?)",
            (str(c.SCHEMA_VERSION),),
        )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('sqlite_version', ?)",
            (sqlite3.sqlite_version,),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _apply_migrations(conn, pending):
    """Apply pending (version, path) migrations (already known to be a
    non-empty, ordered suffix of MIGRATIONS) to an existing database in one
    atomic transaction; a failure leaves the database at its prior
    schema_version."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        for _version, path in pending:
            for stmt in _split_sql_statements(path.read_text()):
                conn.execute(stmt)
        conn.execute(
            "UPDATE schema_meta SET value=? WHERE key='schema_version'",
            (str(pending[-1][0]),),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _check_schema_version(conn, readonly):
    if not _table_exists(conn, "schema_meta"):
        if readonly:
            raise SchemaError("database not initialized")
        _apply_schema(conn)
        return
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key='schema_version'"
    ).fetchone()
    if row is None:
        raise SchemaError("schema_meta missing schema_version")
    version = int(row[0])
    if version > c.SCHEMA_VERSION:
        raise SchemaError(
            "database schema_version %d is newer than supported %d"
            % (version, c.SCHEMA_VERSION)
        )
    if version < c.SCHEMA_VERSION and not readonly:
        pending = [(v, path) for v, path in MIGRATIONS if v > version]
        _apply_migrations(conn, pending)


def open_reader(path):
    """Open a read-only connection. Does not take the writer lock."""
    conn = _connect(path, readonly=True)
    _check_schema_version(conn, readonly=True)
    return conn


class Store:
    """The single writer for one Core SQLite database.

    Acquires an exclusive lock file next to the DB on construction; a second
    writer against the same DB fails fast with WriterLockError.
    """

    def __init__(self, db_path, blob_dir):
        self.db_path = str(db_path)
        self.blob_dir = str(blob_dir)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.blob_dir).mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._lock_path = self.db_path + ".lock"
        self._lock_fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._lock_fd)
            raise WriterLockError(
                "another writer already holds %s" % self._lock_path
            )

        self.conn = _connect(self.db_path, readonly=False)
        _check_schema_version(self.conn, readonly=False)

    def close(self):
        try:
            self.conn.close()
        finally:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self._lock_fd)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    # ---- blobs ----------------------------------------------------------
    def put_blob(self, data, media_type):
        sha256 = hashlib.sha256(data).hexdigest()
        dest = Path(self.blob_dir) / sha256
        if not dest.exists():
            fd, tmp_path = tempfile.mkstemp(dir=self.blob_dir)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.rename(tmp_path, str(dest))
            except BaseException:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise
        ref = {"sha256": sha256, "media_type": media_type, "bytes": len(data)}
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "INSERT OR IGNORE INTO blobs (sha256, media_type, bytes, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (sha256, media_type, len(data), _now_iso()),
                )
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        return ref

    # ---- usage ledger -----------------------------------------------------
    def record_usage(self, usage):
        """Durable, idempotent (by attempt_id) usage-ledger write, serialized
        through the same writer lock as ingest()/put_blob() so a server never
        needs a second connection to record usage. Returns True for a new
        row, False for a repeat attempt_id (see usage.ledger.record)."""
        with self._lock:
            return _ledger.record(self.conn, usage)

    # ---- task and waiting commands ---------------------------------------
    def command(self, name, args, now=None):
        """Run one named state command (tasks/waiting/events/actions/context COMMANDS) in a
        single writer transaction and return its receipt. TaskInputError
        propagates after rollback; a business refusal (not found, conflict)
        commits nothing but is a normal receipt with applied=False."""
        command = {**_tasks.COMMANDS, **_waiting.COMMANDS, **_events.COMMANDS, **_actions.COMMANDS,
                   **_projections.COMMANDS, **_context.COMMANDS, **_subscriptions.COMMANDS,
                   **_reconcile.COMMANDS}[name]
        now = now or datetime.now(timezone.utc)
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                receipt = command(self.conn, dict(args or {}), now)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        return receipt

    # ---- component health ---------------------------------------------
    def report_health(self, observations):
        """Validate every observation first (contracts.ContractError on any
        bad one -> nothing written for the whole batch), then upsert each by
        component_id, keeping the newest observed_at (ties update). Returns
        the number of rows actually inserted/updated."""
        normalised = []
        for obs in observations:
            c.validate_health_observation(obs)
            row = dict(obs)
            row["observed_at"] = _ledger.utc_iso(obs["observed_at"])
            normalised.append(row)

        reported_at = _now_iso()
        updated = 0
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for obs in normalised:
                    existing = self.conn.execute(
                        "SELECT observed_at FROM component_health WHERE component_id=?",
                        (obs["component_id"],),
                    ).fetchone()
                    if existing is not None and obs["observed_at"] < existing["observed_at"]:
                        continue
                    self.conn.execute(
                        "INSERT INTO component_health (component_id, source, health, "
                        "reason_code, summary, observed_at, reported_at) VALUES (?,?,?,?,?,?,?) "
                        "ON CONFLICT(component_id) DO UPDATE SET "
                        "source=excluded.source, health=excluded.health, "
                        "reason_code=excluded.reason_code, summary=excluded.summary, "
                        "observed_at=excluded.observed_at, reported_at=excluded.reported_at",
                        (
                            obs["component_id"], obs["source"], obs["health"],
                            obs["reason_code"], obs["summary"], obs["observed_at"],
                            reported_at,
                        ),
                    )
                    updated += 1
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        return updated

    def _blob_missing(self, blob_refs):
        for ref in blob_refs:
            row = self.conn.execute(
                "SELECT 1 FROM blobs WHERE sha256=?", (ref["sha256"],)
            ).fetchone()
            if row is None:
                return ref["sha256"]
        return None

    # ---- ingest -----------------------------------------------------------
    def ingest(self, envelope):
        try:
            c.validate_envelope(envelope)
        except c.ContractError as exc:
            return c.validate_receipt(
                {
                    "receipt_id": None,
                    "idempotency_key": envelope.get("idempotency_key"),
                    "status": "rejected",
                    "content_hash": envelope.get("content_hash"),
                    "recorded_at": _now_iso(),
                    "detail": str(exc),
                }
            )

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                receipt = self._ingest_locked(envelope)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        return receipt

    def _ingest_locked(self, envelope):
        missing = self._blob_missing(envelope["blob_refs"])
        if missing is not None:
            return c.validate_receipt(
                {
                    "receipt_id": None,
                    "idempotency_key": envelope["idempotency_key"],
                    "status": "rejected",
                    "content_hash": envelope["content_hash"],
                    "recorded_at": _now_iso(),
                    "detail": "missing blob_ref %s" % missing,
                }
            )

        key = envelope["idempotency_key"]
        content_hash = envelope["content_hash"]

        existing = self.conn.execute(
            "SELECT id FROM source_events WHERE idempotency_key=? AND content_hash=?",
            (key, content_hash),
        ).fetchone()

        now = _now_iso()
        receipt_id = str(uuid.uuid4())

        if existing is not None:
            event_id = existing["id"]
            status = "duplicate"
        else:
            max_version_row = self.conn.execute(
                "SELECT MAX(version) AS v FROM source_events WHERE idempotency_key=?",
                (key,),
            ).fetchone()
            prior_version = max_version_row["v"]
            if prior_version is None:
                version = 1
                status = "accepted"
            else:
                version = prior_version + 1
                status = "conflict"

            cur = self.conn.execute(
                "INSERT INTO source_events (idempotency_key, version, source, "
                "source_event_id, kind, content_hash, occurred_at, observed_at, "
                "ingested_at, payload_json, blob_refs_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    version,
                    envelope["source"],
                    envelope["source_event_id"],
                    envelope["kind"],
                    content_hash,
                    envelope["occurred_at"],
                    envelope["observed_at"],
                    now,
                    c.canonical_json(envelope["payload"]),
                    c.canonical_json(envelope["blob_refs"]),
                ),
            )
            event_id = cur.lastrowid

        self.conn.execute(
            "INSERT INTO receipts (receipt_id, idempotency_key, status, content_hash, "
            "event_id, recorded_at) VALUES (?,?,?,?,?,?)",
            (receipt_id, key, status, content_hash, event_id, now),
        )

        return c.validate_receipt(
            {
                "receipt_id": receipt_id,
                "idempotency_key": key,
                "status": status,
                "content_hash": content_hash,
                "recorded_at": now,
                "detail": None,
            }
        )
