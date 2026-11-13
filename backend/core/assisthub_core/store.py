"""Single-writer SQLite Core store: open/migrate, exclusive writer lock,
ingest, and content-addressed blobs.

stdlib only, Python >= 3.9.
"""
import codecs
import fcntl
import hashlib
import json
import math
import os
import sqlite3
import stat
import struct
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from pathlib import Path

from . import contracts as c
from . import actions as _actions
from . import events as _events
from . import projections as _projections
from . import tasks as _tasks
from . import waiting as _waiting
from . import context as _context
from . import cases as _cases
from . import interpretation as _interpretation
from . import reconcile as _reconcile
from .usage import ledger as _ledger
from .subscriptions import service as _subscriptions

SCHEMA_DIR = Path(__file__).resolve().parent
# Original JSON is parsed only within a smaller budget than binary originals.
# Two MiB matches the Reddit Listing intake ceiling; nesting is checked before
# creating Python containers so hostile documents cannot exhaust the call stack.
ORIGINAL_JSON_MAX_BYTES = 2 * 1024 * 1024
ORIGINAL_JSON_MAX_DEPTH = 64

EVENT_MUTATING_COMMANDS = frozenset(('record_event','confirm_event','cancel_event','plan_schedule',
    'execute_approved_action','sync_source_events','sync_timetable','sync_email_items',
    'apply_interpretation','apply_mail_interpretation'))


def _confirmation(payload, observed_at):
    """Opt-in content observation; legacy envelopes retain arrival ordering."""
    if not isinstance(payload, dict):
        return None, None, None
    snapshot = payload.get('snapshot_hash')
    observed = None
    if snapshot is not None or 'observed_at' in payload:
        observed = _ledger.utc_iso(payload.get('observed_at', observed_at))
    return snapshot, observed, payload.get('attempt_id') if observed is not None else None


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
    (17, SCHEMA_DIR / "schema_v17.sql"),
    (18, SCHEMA_DIR / "schema_v18.sql"),
    (19, SCHEMA_DIR / "schema_v19.sql"),
    (20, SCHEMA_DIR / "schema_v20.sql"),
    (21, SCHEMA_DIR / "schema_v21.sql"),
    (22, SCHEMA_DIR / "schema_v22.sql"),
    (23, SCHEMA_DIR / "schema_v23.sql"),
    (24, SCHEMA_DIR / "schema_v24.sql"),
    (25, SCHEMA_DIR / "schema_v25.sql"),
    (26, SCHEMA_DIR / "schema_v26.sql"),
    (27, SCHEMA_DIR / "schema_v27.sql"),
    (28, SCHEMA_DIR / "schema_v28.sql"),
    (29, SCHEMA_DIR / "schema_v29.sql"),
    (30, SCHEMA_DIR / "schema_v30.sql"),
    (31, SCHEMA_DIR / "schema_v31.sql"),
    (32, SCHEMA_DIR / "schema_v32.sql"),
    (33, SCHEMA_DIR / "schema_v33.sql"),
    (34, SCHEMA_DIR / "schema_v34.sql"),
    (35, SCHEMA_DIR / "schema_v35.sql"),
    (36, SCHEMA_DIR / "schema_v36.sql"),
    (37, SCHEMA_DIR / "schema_v37.sql"),
    (38, SCHEMA_DIR / "schema_v38.sql"),
    (39, SCHEMA_DIR / "schema_v39.sql"),
    (40, SCHEMA_DIR / "schema_v40.sql"),
    (41, SCHEMA_DIR / "schema_v41.sql"),
    (42, SCHEMA_DIR / "schema_v42.sql"),
]


class MaterialAdoptError(ValueError):
    """Stable host refusal code; staging is retained on failures."""


def material_staging_stat(staging_dir):
    try:
        fd = os.open(staging_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise MaterialAdoptError("material_staging_invalid") from exc
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise MaterialAdoptError("material_staging_not_private")
        return info
    finally:
        os.close(fd)


def _original_media_type(path, head, declared_mime):
    """Signature check, never an extension or a provider's claimed Content-Type.

    Office ZIP central directory is bounded before ZipFile parses it. No member
    is decompressed here: parsers own structural validation and zip-bomb policy.
    """
    if head.startswith(b'%PDF-'):
        return 'application/pdf'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if head.startswith(b'RIFF') and head[8:12] in (b'WEBP', b'WAVE'):
        return 'image/webp' if head[8:12] == b'WEBP' else 'audio/wav'
    if head.startswith(b'ID3') or (len(head) >= 4 and head[0] == 0xff
            and head[1] & 0xe0 == 0xe0 and (head[1] >> 3) & 3 != 1
            and (head[1] >> 1) & 3 != 0 and 0 < head[2] >> 4 < 15
            and (head[2] >> 2) & 3 != 3):
        return 'audio/mpeg'
    if head[4:8] == b'ftyp':
        brand = head[8:12]
        if brand in (b'M4A ', b'M4B '):
            return 'audio/mp4'
        if brand in (b'isom', b'iso2', b'iso5', b'iso6', b'mp41', b'mp42', b'avc1', b'M4V ', b'dash'):
            return 'video/mp4'
    if declared_mime == 'audio/webm' and head.startswith(b'\x1aE\xdf\xa3'):
        # EBML is shared by many containers. Inspect the complete local file
        # rather than granting an audio type from its magic bytes alone.
        try:
            # Parse the bounded EBML header and require its DocType to be webm.
            with open(path, 'rb') as source:
                ebml = source.read(4096)
            def vint(data, offset, *, ident=False):
                first = data[offset]
                mask = 0x80
                width = 1
                while width <= 8 and not first & mask:
                    width += 1; mask >>= 1
                if width > 8 or offset + width > len(data):
                    raise ValueError('invalid_ebml_header')
                value = first if ident else first & (mask - 1)
                for byte in data[offset+1:offset+width]: value = (value << 8) | byte
                return value, offset + width
            header_size, start = vint(ebml, 4)
            end = start + header_size
            if end > len(ebml): raise ValueError('invalid_ebml_header')
            found = []
            while start < end:
                field, start = vint(ebml, start, ident=True)
                size, start = vint(ebml, start)
                if start + size > end: raise ValueError('invalid_ebml_header')
                if field == 0x4282: found.append(ebml[start:start+size])
                start += size
            if found != [b'webm']: raise ValueError('webm_doctype_required')
            import av
            with av.open(str(path), mode='r') as container:
                streams = list(container.streams)
                if (not {'webm', 'matroska'}.intersection(container.format.name.split(','))
                        or len(streams) != 1 or streams[0].type != 'audio'
                        or streams[0].codec_context.name != 'opus'
                        or next(container.decode(streams[0]), None) is None):
                    raise ValueError('webm_opus_required')
            return 'audio/webm'
        except Exception as exc:
            raise MaterialAdoptError('material_signature_unsupported') from exc
    if head.startswith(b'PK\x03\x04'):
        try:
            with open(path, 'rb') as stream:
                stream.seek(0, os.SEEK_END)
                size = stream.tell()
                stream.seek(max(0, size - 65557))
                tail = stream.read(65557)
                eocd = tail.rfind(b'PK\x05\x06')
                if eocd < 0 or eocd + 22 > len(tail):
                    raise MaterialAdoptError('material_signature_unsupported')
                # ZIP64 can override EOCD sizes; ordinary <=100 MiB Office
                # originals need no ZIP64 and we refuse it rather than read
                # an unbounded ZIP64 central directory into memory.
                if tail[max(0, eocd - 20):eocd].startswith(b'PK\x06\x07'):
                    raise MaterialAdoptError('material_signature_unsupported')
                directory_bytes = struct.unpack_from('<I', tail, eocd + 12)[0]
                if directory_bytes > 1024*1024:
                    raise MaterialAdoptError('material_signature_unsupported')
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                if '[Content_Types].xml' not in names:
                    raise MaterialAdoptError('material_signature_unsupported')
                signatures = {
                    'word/document.xml': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    'xl/workbook.xml': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    'ppt/presentation.xml': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
                }
                matches = [mime for name, mime in signatures.items() if name in names]
                if len(matches) == 1:
                    return matches[0]
        except (zipfile.BadZipFile, ValueError, struct.error):
            pass
        raise MaterialAdoptError('material_signature_unsupported')
    # Full incremental UTF-8/binary validation follows during streaming.
    prefix = head.lstrip(b'\xef\xbb\xbf \t\r\n').lower()
    if prefix.startswith((b'<!doctype html', b'<html', b'<head', b'<body')):
        return 'text/html'
    if declared_mime == 'application/json':
        _validate_original_json(path)
        return 'application/json'
    if declared_mime in ('text/plain', 'text/markdown', 'text/csv', 'text/html'):
        return declared_mime
    raise MaterialAdoptError('material_signature_unsupported')


def _validate_original_json(path):
    """Strict bounded UTF-8 JSON; bytes are stored unchanged and never executed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > ORIGINAL_JSON_MAX_BYTES:
                raise ValueError('JSON size budget')
            data = stream.read(ORIGINAL_JSON_MAX_BYTES + 1)
        if len(data) > ORIGINAL_JSON_MAX_BYTES:
            raise ValueError('JSON size budget')
        text = data.decode('utf-8-sig', 'strict')
        depth = 0
        in_string = escaped = False
        for char in text:
            if in_string:
                if escaped:
                    escaped = False
                elif char == '\\':
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char in '[{':
                depth += 1
                if depth > ORIGINAL_JSON_MAX_DEPTH:
                    raise ValueError('JSON nesting budget')
            elif char in ']}':
                depth -= 1
        def finite_float(value):
            result = float(value)
            if not math.isfinite(result):
                raise ValueError('non-finite JSON number')
            return result
        def reject_constant(value):
            raise ValueError('non-JSON numeric constant')
        def bounded_int(value):
            # Python 3.9 has no built-in decimal digit limit. Avoid quadratic
            # conversion of a multi-megabyte numeric token on that runtime.
            if len(value.lstrip('-')) > 4096:
                raise ValueError('JSON integer budget')
            return int(value)
        json.loads(text, parse_int=bounded_int, parse_float=finite_float,
                   parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise MaterialAdoptError('material_signature_unsupported') from None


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
            if _version == 18:
                # Preserve immutable envelopes; normalize old confirmation times
                # in Python to retain microseconds and correctly compare offsets.
                for row in conn.execute('SELECT id,payload_json,observed_at FROM source_events').fetchall():
                    payload = json.loads(row[1])
                    snapshot, observed, attempt = _confirmation(payload, row[2])
                    conn.execute('UPDATE source_events SET snapshot_hash=?, last_confirmed_at=?, '
                                 'last_confirmed_attempt_id=? WHERE id=?', (snapshot, observed, attempt, row[0]))
        conn.execute(
            "UPDATE schema_meta SET value=? WHERE key='schema_version'",
            (str(pending[-1][0]),),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _check_migration_registry():
    if not MIGRATIONS or [v for v, _ in MIGRATIONS] != list(range(1, c.SCHEMA_VERSION + 1)):
        raise SchemaError("migration registry does not match supported schema version %d" % c.SCHEMA_VERSION)


def _check_schema_version(conn, readonly):
    _check_migration_registry()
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
    _check_migration_registry()
    conn = _connect(path, readonly=True)
    try:
        _check_schema_version(conn, readonly=True)
    except BaseException:
        conn.close()
        raise
    return conn


@dataclass(frozen=True)
class PreparedOriginal:
    """Private, single-use validated staging copy belonging to one Store."""
    store: object
    path: str
    sha256: str
    media_type: str
    size: int
    staging_dir: str
    staged_name: str
    fingerprint: tuple
    used: bool = False

    def close(self):
        if self.path:
            Path(self.path).unlink(missing_ok=True)
            object.__setattr__(self, 'path', None)


class Store:
    """The single writer for one Core SQLite database.

    Locks the canonical database path before SQLite opens.
    Symlink paths are supported; multiply hard-linked databases are refused
    because SQLite journals and host controls are named by path.
    """

    def __init__(self, db_path, blob_dir):
        _check_migration_registry()
        self.db_path = str(db_path)
        self.blob_dir = str(blob_dir)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.blob_dir).mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._inbox_task_listeners = set()
        self._inbox_task_listener_lock = threading.RLock()  # lifecycle only; not authorization
        self.database_path = os.path.realpath(self.db_path)
        self._lock_path = self.database_path + ".lock"
        self._lock_fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._lock_fd)
            raise WriterLockError(
                "another writer already holds %s" % self._lock_path
            )

        try:
            from .notification_delivery import NotificationFence
            self.notification_fence = NotificationFence(self.database_path + '.notification-fence')
            with self.notification_fence.hold():
                # Retain the pinned descriptor across the SQLite connection lifetime.
                self._database_fd = os.open(self.database_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
                try:
                    before = os.fstat(self._database_fd)
                    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                        raise WriterLockError('core_database_hardlink_or_nonregular_refused')
                    self.conn = _connect(self.database_path, readonly=False)
                    try:
                        after = os.stat(self.database_path, follow_symlinks=False)
                        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                            raise RuntimeError('core_database_identity_changed_during_open')
                        if after.st_nlink != 1:
                            raise WriterLockError('core_database_hardlink_or_nonregular_refused')
                        self.database_identity = (before.st_dev, before.st_ino)
                        _check_schema_version(self.conn, readonly=False)
                    except BaseException:
                        self.conn.close()
                        raise
                except BaseException:
                    os.close(self._database_fd)
                    self._database_fd = -1
                    raise
        except BaseException:
            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            os.close(self._lock_fd)
            self._lock_fd = -1
            raise

    def close(self):
        with self._lock:
            if self._lock_fd < 0:
                return
            # Forget ownership before releasing a descriptor that may be reused
            # by a successor host. Captured/repeated close must not unlock it.
            lock_fd, self._lock_fd = self._lock_fd, -1
            self._close_resources(self.conn, lock_fd)

    def _close_resources(self, connection, lock_fd):
        """Retire owned resources under the writer mutex, including wrappers."""
        database_fd, self._database_fd = self._database_fd, -1
        try:
            connection.close()
        finally:
            try:
                if database_fd >= 0:
                    os.close(database_fd)
            finally:
                if lock_fd >= 0:
                    try:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    finally:
                        os.close(lock_fd)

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

    def prepare_original(self, staging_dir, *, staged_name, declared_mime, original_name,
                       source_ref, max_bytes=100*1024*1024):
        """Host-owned private staging, streamed immutable bytes, short DB write.

        blob_ref is the existing content-addressed SHA256 key, never a file path.
        This receipt is consumed by MaterialRef; it is not another public type.
        """
        from adapters.capability_contracts import MaterialRef
        from adapters.capability_contracts import ContractError as CapabilityContractError

        if (not isinstance(staged_name, str) or not staged_name or '..' in staged_name
                or any(c in staged_name for c in ('/', '\\', '\x00')) or staged_name == '.'):
            raise MaterialAdoptError('invalid_staged_name')
        if type(max_bytes) is not int or max_bytes <= 0:
            raise MaterialAdoptError('material_size_limit_config')
        configured = material_staging_stat(staging_dir)
        root_fd = file_fd = None
        tmp_path = None
        published = False
        dest = None
        try:
            root_fd = os.open(staging_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            root_info = os.fstat(root_fd)
            if root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) & 0o077:
                raise MaterialAdoptError('material_staging_not_private')
            if (root_info.st_dev, root_info.st_ino) != (configured.st_dev, configured.st_ino):
                raise MaterialAdoptError('material_staging_changed')
            try:
                file_fd = os.open(staged_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            except FileNotFoundError as exc:
                raise MaterialAdoptError('staged_file_missing') from exc
            except OSError as exc:
                raise MaterialAdoptError('staged_file_not_regular') from exc
            before = os.fstat(file_fd)
            if not stat.S_ISREG(before.st_mode):
                raise MaterialAdoptError('staged_file_not_regular')
            if before.st_size > max_bytes:
                raise MaterialAdoptError('material_size_limit')
            if before.st_size == 0:
                raise MaterialAdoptError('material_empty')
            tmp_fd, tmp_path = tempfile.mkstemp(dir=self.blob_dir)
            digest = hashlib.sha256()
            total = 0
            head = b''
            # Validate every text byte (including UTF-8 split across chunks).
            decoder = codecs.getincrementaldecoder('utf-8-sig')('strict')
            text_valid = True
            with os.fdopen(tmp_fd, 'wb') as output:
                while True:
                    chunk = os.read(file_fd, min(1024*1024, max_bytes - total + 1))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise MaterialAdoptError('material_size_limit')
                    if len(head) < 65536:
                        head += chunk[:65536 - len(head)]
                    if text_valid:
                        try:
                            decoded = decoder.decode(chunk)
                            if any(ord(c) < 32 and c not in '\t\r\n\f' for c in decoded):
                                text_valid = False
                        except UnicodeDecodeError:
                            text_valid = False
                    digest.update(chunk)
                    output.write(chunk)
                if text_valid:
                    try:
                        decoder.decode(b'', final=True)
                    except UnicodeDecodeError:
                        text_valid = False
                # ZIP sniffing needs flushed output, but no SQL transaction.
                output.flush()
                media_type = _original_media_type(tmp_path, head, declared_mime)
                if media_type.startswith('text/') and not text_valid:
                    raise MaterialAdoptError('material_signature_unsupported')
                if media_type != declared_mime:
                    raise MaterialAdoptError('material_mime_mismatch')
                after = os.fstat(file_fd)
                current = os.stat(staged_name, dir_fd=root_fd, follow_symlinks=False)
                fingerprint = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                if fingerprint(before) != fingerprint(after) or fingerprint(after) != fingerprint(current):
                    raise MaterialAdoptError('staged_file_changed')
                os.fsync(output.fileno())
            sha256 = digest.hexdigest()
            try:
                MaterialRef(source_ref=source_ref, revision=None, sha256=sha256,
                            mime=media_type, original_name=original_name, blob_ref=sha256,
                            fetched_at=_now_iso(), locators=(), kind='original')
            except CapabilityContractError as exc:
                raise MaterialAdoptError('invalid_material_metadata') from exc
            result = PreparedOriginal(self, tmp_path, sha256, media_type, total, staging_dir, staged_name, fingerprint(after))
            tmp_path = None
            return result
        except (sqlite3.Error, OSError) as exc:
            code = 'material_persistence_error' if isinstance(exc, sqlite3.Error) else 'material_io_error'
            raise MaterialAdoptError(code) from exc
        finally:
            if tmp_path is not None:
                os.unlink(tmp_path)
            if file_fd is not None:
                os.close(file_fd)
            if root_fd is not None:
                os.close(root_fd)

    def _publish_prepared_locked(self, prepared):
        if type(prepared) is not PreparedOriginal or prepared.store is not self or prepared.used or not prepared.path:
            raise MaterialAdoptError('invalid_prepared_original')
        object.__setattr__(prepared, 'used', True)
        dest = Path(self.blob_dir) / prepared.sha256
        published = False
        verified_copy = None
        source_fd = None
        try:
            # The prepared descriptor and metadata are host capabilities, but
            # the staged pathname may be replaced after validation. Copy and
            # hash from an open no-symlink descriptor before publication.
            if Path(prepared.path).parent != Path(self.blob_dir).absolute():
                raise MaterialAdoptError('prepared_original_changed')
            source_fd = os.open(prepared.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            before = os.fstat(source_fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size != prepared.size:
                raise MaterialAdoptError('prepared_original_changed')
            fd, verified_copy = tempfile.mkstemp(dir=self.blob_dir, prefix='.verified-')
            digest = hashlib.sha256()
            count = 0
            with os.fdopen(fd, 'wb') as out:
                while True:
                    chunk = os.read(source_fd, 1024*1024)
                    if not chunk: break
                    count += len(chunk)
                    if count > prepared.size:
                        raise MaterialAdoptError('prepared_original_changed')
                    digest.update(chunk); out.write(chunk)
                out.flush(); os.fsync(out.fileno())
            after = os.fstat(source_fd)
            identity = lambda item: (item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)
            if (identity(before) != identity(after) or count != prepared.size or
                    digest.hexdigest() != prepared.sha256):
                raise MaterialAdoptError('prepared_original_changed')
            if not dest.exists():
                os.rename(verified_copy, dest)
                verified_copy = None
                published = True
                fd = os.open(self.blob_dir, os.O_RDONLY | os.O_DIRECTORY)
                try: os.fsync(fd)
                finally: os.close(fd)
            self.conn.execute('INSERT OR IGNORE INTO blobs (sha256, media_type, bytes, created_at) VALUES (?, ?, ?, ?)',
                (prepared.sha256, prepared.media_type, prepared.size, _now_iso()))
        except BaseException:
            if published: dest.unlink(missing_ok=True)
            raise
        finally:
            if source_fd is not None: os.close(source_fd)
            if verified_copy is not None: os.unlink(verified_copy)
        return dest, published

    def adopt_original(self, staging_dir, *, staged_name, declared_mime, original_name,
                       source_ref, max_bytes=100*1024*1024):
        prepared = self.prepare_original(staging_dir, staged_name=staged_name, declared_mime=declared_mime,
            original_name=original_name, source_ref=source_ref, max_bytes=max_bytes)
        dest = None
        published = False
        try:
            with self._lock:
                self.conn.execute('BEGIN IMMEDIATE')
                try:
                    dest, published = self._publish_prepared_locked(prepared)
                    self.conn.execute('COMMIT')
                except BaseException:
                    self.conn.execute('ROLLBACK')
                    if published:
                        dest.unlink(missing_ok=True)
                    raise
            root_fd = os.open(staging_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                current = os.stat(staged_name, dir_fd=root_fd, follow_symlinks=False)
                fingerprint = (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns)
                if fingerprint != prepared.fingerprint:
                    raise MaterialAdoptError('staged_file_changed')
                os.unlink(staged_name, dir_fd=root_fd)
            finally:
                os.close(root_fd)
            return dict(sha256=prepared.sha256, media_type=prepared.media_type,
                        bytes=prepared.size, blob_ref=prepared.sha256)
        except (sqlite3.Error, OSError) as exc:
            raise MaterialAdoptError('material_persistence_error' if isinstance(exc, sqlite3.Error) else 'material_io_error') from exc
        finally:
            prepared.close()

    # ---- usage ledger -----------------------------------------------------
    def record_usage(self, usage):
        """Durable, idempotent (by attempt_id) usage-ledger write, serialized
        through the same writer lock as ingest()/put_blob() so a server never
        needs a second connection to record usage. Returns True for a new
        row, False for a repeat attempt_id (see usage.ledger.record)."""
        with self._lock:
            return _ledger.record(self.conn, usage)

    def subscribe_inbox_task(self, callback):
        if not callable(callback): raise ValueError('task_callback_required')
        with self._inbox_task_listener_lock: self._inbox_task_listeners.add(callback)
        def unsubscribe():
            with self._inbox_task_listener_lock: self._inbox_task_listeners.discard(callback)
        return unsubscribe

    def _publish_inbox_task(self, event_id):
        with self._inbox_task_listener_lock:
            for callback in tuple(self._inbox_task_listeners): callback(str(event_id))

    # ---- task and waiting commands ---------------------------------------
    def command(self, name, args, now=None, *, owner_ref="legacy", scope="shared",
                school_selector=None, student_pack=None, moodle_identity=None):
        """Run one named state command (tasks/waiting/events/actions/context COMMANDS) in a
        single writer transaction and return its receipt. Input/unexpected errors
        propagate after rollback. CommandAbort carries a typed business refusal:
        all earlier effects roll back before its applied=False receipt returns.
        Ordinary returned receipts preserve existing single-command semantics;
        multi-effect callers must raise CommandAbort on a later refusal."""
        if name != 'apply_student_deadline' and any(
                value is not None for value in (school_selector, student_pack, moodle_identity)):
            raise c.ContractError('student_deadline_parameters_only')
        command = {**_tasks.COMMANDS, **_waiting.COMMANDS, **_events.COMMANDS, **_actions.COMMANDS,
                   **_projections.COMMANDS, **_context.COMMANDS, **_subscriptions.COMMANDS,
                   **_reconcile.COMMANDS, **_cases.COMMANDS, **_interpretation.COMMANDS}[name]
        args = dict(args or {})
        if name == "plan_schedule" and set(args) - {"policy", "horizon_days"}:
            raise c.ContractError("plan_schedule fields mismatch")
        started = time.monotonic() if name == "plan_schedule" else None
        now = now or datetime.now(timezone.utc)
        if name == "plan_schedule":
            from .plan_patch import apply_plan_patch
            # Capture a consistent basis briefly, then release BOTH the read
            # transaction and Store lock before pure scheduling computation.
            with self._lock:
                self.conn.execute("BEGIN")
                try:
                    snapshot = _events.snapshot_plan_schedule(self.conn, args, now)
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
            prepared = _events.compute_plan_schedule(snapshot)
        inbox_event = None
        with (self.notification_fence.mutation() if name in EVENT_MUTATING_COMMANDS else nullcontext()), self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                if name == "plan_schedule":
                    apply_now = now + timedelta(seconds=time.monotonic() - started)
                    receipt = apply_plan_patch(self.conn, prepared, apply_now)
                elif name == 'apply_student_deadline':
                    receipt = command(self.conn, args, now, owner_ref=owner_ref, scope=scope,
                        school_selector=school_selector, student_pack=student_pack, moodle_identity=moodle_identity)
                elif name in _context.COMMANDS or name in _cases.COMMANDS or name in _interpretation.COMMANDS:
                    receipt = command(self.conn, args, now, owner_ref=owner_ref, scope=scope)
                else:
                    receipt = command(self.conn, args, now)
                if name in ('complete_task','reopen_task','snooze','reschedule_task','update_task') and receipt.get('applied') and self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_inbox_task_pending'").fetchone():
                    task = receipt['task']
                    found = self.conn.execute('SELECT e.id FROM task_events e JOIN mimi_inbox_task_pending p ON p.event_id=e.id WHERE e.task_id=? AND e.version=? ORDER BY e.id DESC LIMIT 1',(task['task_id'],task['version'])).fetchone()
                    inbox_event = found[0] if found else None
                self.conn.execute("COMMIT")
            except c.CommandAbort as exc:
                self.conn.execute("ROLLBACK")
                receipt = exc.refusal.to_receipt()
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        if inbox_event is not None: self._publish_inbox_task(inbox_event)
        return receipt

    def student_admin(self, operation, args, now=None, *, admin_selector, student_pack, verified_event=None):
        """Finite host admin boundary; no generic transaction or tool registry."""
        from .admin_cases import execute_admin_operation
        now = now or datetime.now(timezone.utc)
        with self._lock:
            self.conn.execute("BEGIN" if operation == 'read_admin_case' else "BEGIN IMMEDIATE")
            try:
                receipt = execute_admin_operation(self.conn, operation, args, now,
                    admin_selector=admin_selector, student_pack=student_pack, verified_event=verified_event)
                self.conn.execute("COMMIT")
            except c.CommandAbort as exc:
                self.conn.execute("ROLLBACK")
                receipt = exc.refusal.to_receipt()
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
        snapshot, observed, attempt = _confirmation(envelope["payload"], envelope["observed_at"])

        latest = self.conn.execute(
            'SELECT last_confirmed_at FROM source_event_latest WHERE idempotency_key=?', (key,)).fetchone()
        stale = bool(observed is not None and latest is not None and
                     latest['last_confirmed_at'] is not None and observed < latest['last_confirmed_at'])

        if snapshot is not None:
            existing = self.conn.execute(
                'SELECT id,last_confirmed_at FROM source_events WHERE idempotency_key=? AND snapshot_hash=? '
                'ORDER BY version DESC LIMIT 1', (key, snapshot)).fetchone()
        else:
            existing = self.conn.execute(
                'SELECT id,last_confirmed_at FROM source_events WHERE idempotency_key=? AND content_hash=?',
                (key, content_hash)).fetchone()

        now = _now_iso()
        receipt_id = str(uuid.uuid4())

        if existing is not None:
            event_id = existing["id"]
            status = "duplicate"
            if observed is not None and (existing['last_confirmed_at'] is None or observed >= existing['last_confirmed_at']):
                self.conn.execute('UPDATE source_events SET last_confirmed_at=?, last_confirmed_attempt_id=? WHERE id=?',
                                  (observed, attempt, event_id))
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
            self.conn.execute('UPDATE source_events SET snapshot_hash=?, last_confirmed_at=?, '
                              'last_confirmed_attempt_id=? WHERE id=?', (snapshot, observed, attempt, event_id))

        self.conn.execute(
            "INSERT INTO receipts (receipt_id, idempotency_key, status, content_hash, "
            "event_id, recorded_at) VALUES (?,?,?,?,?,?)",
            (receipt_id, key, status, content_hash, event_id, now),
        )
        if observed is not None:
            self.conn.execute('INSERT INTO source_observations (receipt_id,event_id,observed_at,attempt_id) VALUES (?,?,?,?)',
                              (receipt_id, event_id, observed, attempt))

        return c.validate_receipt(
            {
                "receipt_id": receipt_id,
                "idempotency_key": key,
                "status": status,
                "content_hash": content_hash,
                "recorded_at": now,
                "detail": "stale_attempt" if stale else None,
            }
        )
