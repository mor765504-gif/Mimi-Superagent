"""Minimal stdlib append-only Lean Core spool writer (Python >= 3.9).

COPIED / TRIMMED from assisthub-lean-integration; do not diverge:
  - canonical_json, content_hash, make_envelope, validate_envelope
      <- core/assisthub_core/contracts.py   (CONTRACT_VERSION "1.0")
  - append_envelope (on-disk format)
      <- adapters/spool/spool.py FileSpool.append (no capacity limits, no drain)
  - map_attendance_code
      <- adapters/mapping/attendance.py

On-disk format: one canonical-JSON envelope per file,
``<spool_dir>/<source>/%020d-%06d.json`` (temp + fsync + atomic rename + dir
fsync), plus an empty ``dead-letter/`` subdirectory. Only the drainer ever
deletes or moves spool files. Hash drift is caught by
extractor/tests/test_lean_spool.py against moodle/fixtures/hash_fixture.json.
"""
import hashlib
import itertools
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

# BEGIN SHARED STDLIB SPOOL FENCE (also embedded in standalone extractor)
# One kernel protocol: resolved-root/.spool.lock, SH writers / EX recovery.
# The host must stop every process/isolate, join, and release outer leases.
# No fork during manager operations or leases; no implicit signal/fork hooks.
import fcntl
import stat
import threading
from contextlib import contextmanager


class SpoolBusy(RuntimeError):
    pass


class SpoolStopped(RuntimeError):
    pass


class InvalidLockToken(RuntimeError):
    pass


class LockCleanupError(RuntimeError):
    pass


class _Token:
    __slots__ = ()


_managers = {}
_registry_pid = os.getpid()
_registry_guard = threading.RLock()
_registry_activity = 0


def _process_registry():
    global _registry_pid, _registry_guard, _managers, _registry_activity
    pid = os.getpid()
    if pid != _registry_pid:
        # Inspect before touching ANY potentially inherited Python guard.
        if _registry_activity or any(m._activity or m._inflight or m._leases for m in _managers.values()):
            raise InvalidLockToken("spool_fork_with_active_writer")
        _managers = {}
        _registry_guard = threading.RLock()
        _registry_pid = pid
        _registry_activity = 0


def spool_manager(root):
    """Return this module's process-local root lifecycle. Stop is irreversible.

    Standalone extractor and other processes have their own lifecycles but use
    the identical kernel fence. A fresh process is the supported restart path.
    """
    global _registry_activity
    _process_registry()
    _registry_activity += 1
    try:
        key = str(Path(root).resolve())
        with _registry_guard:
            if key not in _managers:
                _managers[key] = _SpoolManager(Path(key))
            return _managers[key]
    finally:
        _registry_activity -= 1


class _SpoolManager:
    def __init__(self, root):
        self.root = root
        self._pid = os.getpid()
        self._condition = threading.Condition(threading.RLock())
        self._local = threading.local()
        self._leases = {}
        self._activity = self._transitions = self._inflight = 0
        self._threads = {}
        self._stopped = False
        self._failure = None
        self._uncertain = set()

    def _pid_check(self):
        _process_registry()
        if self._pid != os.getpid():
            raise InvalidLockToken("spool_fresh_child_manager_required")

    @contextmanager
    def _transition(self):
        self._pid_check()
        self._activity += 1
        self._transitions += 1
        try:
            with self._condition:
                yield
        finally:
            with self._condition:
                self._transitions -= 1
                self._condition.notify_all()
            self._activity -= 1

    def _healthy(self):
        if self._failure is not None:
            raise LockCleanupError("spool_cleanup_uncertain; terminate process") from self._failure

    def close_fd(self, fd):
        """Exactly one close attempt. Unknown outcome poisons this lifecycle."""
        self._pid_check()
        if fd in self._uncertain:
            self._healthy()
        try:
            os.close(fd)
        except BaseException as exc:
            self._uncertain.add(fd)
            self._failure = exc
            with self._condition:
                self._condition.notify_all()
            raise LockCleanupError("spool_close_uncertain; terminate process") from exc

    def _validate(self, token, mode):
        if type(token) is not _Token:
            raise InvalidLockToken("invalid_spool_token")
        record = self._leases.get(token)
        if (record is None or record[1] != threading.get_ident()
                or record[2] != mode or record[4]):
            raise InvalidLockToken("invalid_spool_token")
        info = (self.root / ".spool.lock").lstat()
        if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != record[3]:
            raise InvalidLockToken("spool_lock_inode_changed")
        return record

    @contextmanager
    def _lease(self, mode, token=None, admitted=False):
        owned = False
        with self._transition():
            self._healthy()
            stack = getattr(self._local, "stack", [])
            if token is None and stack:
                token = stack[-1]
            if token is not None:
                self._validate(token, mode)
            else:
                if mode == "writer" and self._stopped and not admitted:
                    raise SpoolStopped("spool_stopped")
                # Only lock initialization precedes acquisition. Never chmod an
                # existing spool root: it may be a host-owned setgid directory.
                # New directories use the process umask, without special bits.
                self.root.mkdir(parents=True, exist_ok=True)
                lock = self.root / ".spool.lock"
                flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                created = False
                try:
                    fd = os.open(str(lock), flags | os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o660)
                    created = True
                except FileExistsError:
                    fd = os.open(str(lock), flags | os.O_RDONLY)
                token = _Token()
                record = [fd, threading.get_ident(), mode, None, False]
                self._leases[token] = record
                try:
                    if created:
                        os.fchmod(fd, 0o660)
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode):
                        raise InvalidLockToken("spool_lock_not_regular")
                    record[3] = (info.st_dev, info.st_ino)
                    flag = fcntl.LOCK_SH if mode == "writer" else fcntl.LOCK_EX
                    try:
                        fcntl.flock(fd, flag | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise SpoolBusy("spool_recovery_or_writer_active") from exc
                    self._validate(token, mode)
                except BaseException:
                    record[4] = True
                    self.close_fd(fd)
                    del self._leases[token]
                    raise
                owned = True
            self._local.stack = stack + [token]
        try:
            yield token
        finally:
            # Never unlock/close inherited parent references in a fork child.
            if os.getpid() == self._pid:
                with self._transition():
                    self._local.stack.pop()
                    if owned and self._failure is None:
                        record = self._leases[token]
                        record[4] = True
                        # Closing the sole owned description releases flock.
                        # Do not unlock first, or retry an uncertain close.
                        self.close_fd(record[0])
                        del self._leases[token]

    def writer(self, *, token=None):
        return self._lease("writer", token)

    def recovery(self, *, token=None):
        return self._lease("recovery", token)

    @contextmanager
    def operation(self, *, token=None, _admitted=False):
        thread = threading.get_ident()
        with self._transition():
            self._healthy()
            ambient = getattr(self._local, "stack", [])
            selected = token if token is not None else (ambient[-1] if ambient else None)
            if selected is not None:
                self._validate(selected, "writer")
            elif self._stopped and not _admitted:
                raise SpoolStopped("spool_stopped")
            self._inflight += 1
            self._threads[thread] = self._threads.get(thread, 0) + 1
        try:
            with self._lease("writer", selected, admitted=True) as live:
                yield live
        finally:
            if os.getpid() == self._pid:
                with self._transition():
                    self._inflight -= 1
                    self._threads[thread] -= 1

    @contextmanager
    def publication(self, source):
        """Serialize capacity observation through durable publication.

        Nested inside operation(), so recovery and stop/join still fence the
        entire write. Every writer uses this stable per-source kernel lock.
        """
        lock = self.root / (".spool-append-%s.lock" % source)
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        created = False
        try:
            fd = os.open(str(lock), flags | os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o660)
            created = True
        except FileExistsError:
            fd = os.open(str(lock), flags | os.O_RDONLY)
        try:
            if created:
                os.fchmod(fd, 0o660)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise InvalidLockToken("spool_publication_lock_not_regular")
            fcntl.flock(fd, fcntl.LOCK_EX)
            current = lock.lstat()
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise InvalidLockToken("spool_publication_lock_inode_changed")
            yield
        finally:
            self.close_fd(fd)

    @property
    def stopped(self):
        self._pid_check()
        return self._stopped

    def stop(self):
        with self._transition():
            self._stopped = True

    def join(self, timeout=None):
        """Wait outside an operation; external writer/recovery scopes stay owned.

        True never attests other processes, extractor modules or drain daemon
        status/health. The host must exit all outer scopes before recovery.
        """
        self._pid_check()
        self._activity += 1
        try:
            deadline = None if timeout is None else time.monotonic() + timeout
            with self._condition:
                if self._threads.get(threading.get_ident(), 0):
                    raise RuntimeError("spool_join_inside_operation")
                while True:
                    self._healthy()
                    if not self._inflight and not self._transitions:
                        return True
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if remaining is not None and remaining <= 0:
                        return False
                    self._condition.wait(remaining)
        finally:
            self._activity -= 1
# END SHARED STDLIB SPOOL FENCE

CONTRACT_VERSION = "1.0"
SOURCES = ("whatsapp", "moodle", "attendance", "gmail", "drive", "zotero",
           "calendar", "manual", "ops", "hermes")
ENVELOPE_FIELDS = ("contract_version", "source", "source_event_id", "idempotency_key",
                   "kind", "content_hash", "occurred_at", "observed_at", "payload",
                   "blob_refs")
DEAD_LETTER_DIRNAME = "dead-letter"

_counter = itertools.count()


class ContractError(ValueError):
    pass


def _require(cond, msg):
    if not cond:
        raise ContractError(msg)


def _is_aware_iso(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except ValueError:
        return False


# ---- contracts.py ----------------------------------------------------------
def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(payload):
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def idempotency_key(source, source_event_id):
    return "%s:%s" % (source, source_event_id)


def make_envelope(source, source_event_id, kind, payload, observed_at,
                  occurred_at=None, blob_refs=()):
    env = {
        "contract_version": CONTRACT_VERSION,
        "source": source,
        "source_event_id": str(source_event_id),
        "idempotency_key": idempotency_key(source, source_event_id),
        "kind": kind,
        "content_hash": content_hash(payload),
        "occurred_at": occurred_at,  # null when unknown; never substitute observed_at
        "observed_at": observed_at,
        "payload": payload,
        "blob_refs": list(blob_refs),
    }
    validate_envelope(env)
    return env


def validate_envelope(env):
    _require(isinstance(env, dict), "envelope must be an object")
    _require(set(env) == set(ENVELOPE_FIELDS),
             "envelope fields mismatch: %s" % sorted(set(env) ^ set(ENVELOPE_FIELDS)))
    _require(env["contract_version"] == CONTRACT_VERSION, "unsupported contract_version")
    _require(env["source"] in SOURCES, "unknown source %r" % env["source"])
    _require(isinstance(env["source_event_id"], str) and env["source_event_id"], "source_event_id required")
    _require(env["idempotency_key"] == idempotency_key(env["source"], env["source_event_id"]),
             "idempotency_key must be source:source_event_id")
    _require(isinstance(env["kind"], str) and env["kind"], "kind required")
    _require(isinstance(env["payload"], dict), "payload must be an object")
    _require(env["content_hash"] == content_hash(env["payload"]), "content_hash mismatch")
    payload = env["payload"]
    if isinstance(payload, dict):
        if "snapshot_hash" in payload:
            _require(isinstance(payload["snapshot_hash"], str) and
                     re.fullmatch(r"sha256:[0-9a-f]{64}", payload["snapshot_hash"]),
                     "snapshot_hash must be a content sha256")
        if "observed_at" in payload:
            _require(_is_aware_iso(payload["observed_at"]), "payload observed_at must be tz-aware ISO-8601")
        if "snapshot_hash" in payload or "observed_at" in payload:
            _require(payload.get('attempt_id') is None or isinstance(payload['attempt_id'], str),
                     'attempt_id must be a string or null')
    _require(_is_aware_iso(env["observed_at"]), "observed_at must be tz-aware ISO-8601")
    _require(env["occurred_at"] is None or _is_aware_iso(env["occurred_at"]),
             "occurred_at must be null or tz-aware ISO-8601")
    for ref in env["blob_refs"]:
        _require(isinstance(ref, dict) and set(ref) == {"sha256", "media_type", "bytes"},
                 "blob_ref must be {sha256, media_type, bytes}")
    return env


# ---- spool.py FileSpool.append ----------------------------------------------
def _fsync_path(path, manager):
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY") and os.path.isdir(path):
        flags |= os.O_DIRECTORY
    fd = os.open(str(path), flags)
    try:
        os.fsync(fd)
    finally:
        manager.close_fd(fd)


def append_envelope(spool_dir, source, envelope, *, token=None):
    _require(isinstance(source, str) and re.fullmatch(r"[A-Za-z0-9_-]+", source),
             "source must be a safe directory name")
    validate_envelope(envelope)
    _require(source == envelope["source"], "source must match envelope source")
    manager = spool_manager(spool_dir)
    with manager.operation(token=token):
        with manager.publication(source):
            return _append_envelope(manager, source, envelope)


def _append_envelope(manager, source, envelope):
    """Durably append one envelope; returns the final file path."""
    validate_envelope(envelope)
    directory = manager.root / source
    directory.mkdir(parents=True, exist_ok=True)
    (directory / DEAD_LETTER_DIRNAME).mkdir(parents=True, exist_ok=True)
    data = canonical_json(envelope).encode("utf-8")
    name = "%020d-%06d" % (time.time_ns(), next(_counter) % 1_000_000)
    tmp_path = directory / (name + ".tmp")
    final_path = directory / (name + ".json")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)  # group-readable: the drain runs as another user in the spool group
    try:
        try:
            remaining = memoryview(data)
            while remaining:
                written = os.write(fd, remaining)
                if not written:
                    raise OSError("short spool write")
                remaining = remaining[written:]
            os.fsync(fd)
        finally:
            manager.close_fd(fd)
    except BaseException:
        if manager._failure is None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise
    os.rename(tmp_path, final_path)  # atomic on the same filesystem
    _fsync_path(directory, manager)
    return final_path


# ---- mapping/attendance.py ---------------------------------------------------
def map_attendance_code(row, observed_at, occurred_at=None):
    """row: {teaching_period, course_code, week, activity_type,
    tutorial_group, tutorial_group_raw, class_date, class_time,
    attendance_code, confidence, status, source_kind, source_post_url,
    source_asset_url, source_asset_sha256, source_modified_at}. Extra keys
    are ignored."""
    source_event_id = ":".join(str(row[k]) for k in (
        "teaching_period", "course_code", "week", "activity_type", "tutorial_group",
    ))
    payload = {
        "tutorial_group_raw": row.get("tutorial_group_raw"),
        "class_date": row.get("class_date"),
        "class_time": row.get("class_time"),
        "attendance_code": row.get("attendance_code"),
        "confidence": row.get("confidence"),
        "status": row.get("status"),
        "source_kind": row.get("source_kind"),
        "source_post_url": row.get("source_post_url"),
        "source_asset_url": row.get("source_asset_url"),
        "source_asset_sha256": row.get("source_asset_sha256"),
    }
    if occurred_at is None:
        occurred_at = row.get("source_modified_at")  # null when unknown; never substitute observed_at
    return make_envelope(
        "attendance", source_event_id, "attendance_code", payload, observed_at,
        occurred_at=occurred_at,
    )
