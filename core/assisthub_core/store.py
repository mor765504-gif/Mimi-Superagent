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
from .usage import ledger as _ledger

SCHEMA_PATH = Path(__file__).resolve().parent / "schema_v1.sql"


class SchemaError(Exception):
    pass


class WriterLockError(Exception):
    pass


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _connect(path, readonly=False):
    if readonly:
        uri = "file:%s?mode=ro" % str(path)
        conn = sqlite3.connect(uri, uri=True, timeout=5, check_same_thread=False)
    else:
        conn = sqlite3.connect(str(path), timeout=5, check_same_thread=False)
    conn.isolation_level = None  # autocommit; we manage transactions explicitly
    conn.execute("PRAGMA busy_timeout=5000")
    if not readonly:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _apply_schema(conn):
    conn.executescript(SCHEMA_PATH.read_text())
    conn.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?)",
        (str(c.SCHEMA_VERSION),),
    )
    conn.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('sqlite_version', ?)",
        (sqlite3.sqlite_version,),
    )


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
