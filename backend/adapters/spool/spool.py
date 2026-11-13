"""Durable, resumable, per-source file spool.

One file per envelope under ``ASSISTHUB_SPOOL_DIR/<source>/``. Writes are
crash-safe: temp file + fsync + atomic rename + directory fsync, so a crash
between "write" and "rename" leaves either nothing (no tmp file survives an
fsync-less power loss, but even if it does, see below) or a stray ``.tmp``
file that ``append``/``drain``/``status`` all ignore -- only ``*.json`` files
are ever treated as spooled envelopes.

Filenames are ``"%020d-%06d.json" % (time.time_ns(), counter)``: fixed-width
zero-padded nanosecond timestamp plus a per-process tie-breaker counter, so
lexicographic directory order is creation order ("named so order is
stable"). This is the same on-disk convention the Node spool
(``adapters/spool-node/spool.mjs``) writes, so a single directory can be fed
by both the WhatsApp collector (Node) and other adapters (Python) and still
drain oldest-first.

This module only knows the frozen ingest envelope/receipt contract
(``assisthub_core.contracts``); it is deliberately ignorant of what "Core"
actually is. Callers inject a ``submit(envelope) -> receipt`` callable --
Lane A's real ``ingest`` in production, a fake in tests.
"""
import itertools
import json
import os
import re
import time
from pathlib import Path

from assisthub_core import contracts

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

DEAD_LETTER_DIRNAME = "dead-letter"
_TMP_SUFFIX = ".tmp"
_ENVELOPE_SUFFIX = ".json"

_counter = itertools.count()


class SpoolFull(Exception):
    """Raised by append() when a capacity limit (files or bytes) is hit.

    Nothing is written when this is raised -- the caller (a collector) must
    see and handle this, never silently drop the envelope.
    """

    def __init__(self, source, reason, current, limit):
        self.source = source
        self.reason = reason  # "max_files" or "max_bytes"
        self.current = current
        self.limit = limit
        super().__init__(
            "spool full for source %r: %s (%s >= %s)" % (source, reason, current, limit)
        )


def _fsync_path(path, manager):
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY") and os.path.isdir(path):
        flags |= os.O_DIRECTORY
    fd = os.open(str(path), flags)
    try:
        os.fsync(fd)
    finally:
        manager.close_fd(fd)


class FileSpool:
    """One durable spool for a single source directory."""

    def __init__(self, root, source, max_files=None, max_bytes=None):
        contracts._require(isinstance(source, str) and re.fullmatch(r"[A-Za-z0-9_-]+", source),
                           "source must be a safe directory name")
        self.root = Path(root)
        self.source = source
        self.dir = self.root / source
        self.dead_letter_dir = self.dir / DEAD_LETTER_DIRNAME
        self.max_files = max_files
        self.max_bytes = max_bytes
        self._last_error = None
        self._submission_outcome = None
        self.manager = spool_manager(root)
        self.root = self.manager.root
        self.dir = self.root / source
        self.dead_letter_dir = self.dir / DEAD_LETTER_DIRNAME
        with self.manager.operation():
            self.dir.mkdir(parents=True, exist_ok=True)
            self.dead_letter_dir.mkdir(parents=True, exist_ok=True)

    # -- internal helpers -----------------------------------------------
    def _envelope_files(self):
        return sorted(
            p for p in self.dir.iterdir()
            if p.is_file() and p.suffix == _ENVELOPE_SUFFIX
        )

    def _total_bytes(self):
        return sum(p.stat().st_size for p in self._envelope_files())

    def _next_name(self):
        return "%020d-%06d" % (time.time_ns(), next(_counter) % 1_000_000)

    # -- public API -------------------------------------------------------
    def append(self, envelope, *, token=None):
        with self.manager.operation(token=token):
            with self.manager.publication(self.source):
                return self._append(envelope)

    def _append(self, envelope):
        """Durably append one envelope. Raises SpoolFull if over capacity;
        nothing is written in that case."""
        contracts.validate_envelope(envelope)
        contracts._require(self.source == envelope["source"], "source must match envelope source")
        data = contracts.canonical_json(envelope).encode("utf-8")

        current_files = self._envelope_files()
        if self.max_files is not None and len(current_files) >= self.max_files:
            raise SpoolFull(self.source, "max_files", len(current_files), self.max_files)
        if self.max_bytes is not None:
            prospective = self._total_bytes() + len(data)
            if prospective > self.max_bytes:
                raise SpoolFull(self.source, "max_bytes", prospective, self.max_bytes)

        name = self._next_name()
        tmp_path = self.dir / (name + _TMP_SUFFIX)
        final_path = self.dir / (name + _ENVELOPE_SUFFIX)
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
                self.manager.close_fd(fd)
        except BaseException:
            if self.manager._failure is None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise
        os.rename(tmp_path, final_path)  # atomic on the same filesystem
        _fsync_path(self.dir, self.manager)
        return final_path

    def drain(self, submit, timeout=None, limit=None, *, token=None):
        """Drain with a per-callback wait budget when timeout is supplied.

        Timed callbacks retain source/lifecycle leases until they actually
        finish. A late durable ACK may release its original file after this
        call returns. Active retries raise SpoolBusy through the same flock.
        """
        with self.manager.operation(token=token):
            # The root SH fence permits collectors to append concurrently.
            # Serialize consumers per source, including direct library callers
            # that do not own the daemon's independent root .drain.lock.
            lock = self.dir / ".spool-drain.lock"
            fd = os.open(str(lock), os.O_CREAT | os.O_RDWR
                         | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), 0o660)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise InvalidLockToken("spool_drain_lock_not_regular")
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise SpoolBusy("spool_drainer_active") from exc
                current = lock.lstat()
                if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                    raise InvalidLockToken("spool_drain_lock_inode_changed")
                if timeout is not None:
                    from .deadline import timed_drain
                    # The timed worker owns this descriptor after successful
                    # start, through callback completion and receipt handling.
                    owned_fd, fd = fd, None
                    return timed_drain(self, owned_fd, submit, timeout, limit)
                return self._drain(submit, limit)
            finally:
                if fd is not None:
                    self.manager.close_fd(fd)

    def _drain(self, submit, limit, *, cancelled=None, on_release=None):
        """Submit spooled envelopes oldest-first.

        Stops (keeping the current and all later files untouched) on the
        first exception or timeout from ``submit`` -- one retry owner, no
        reordering, no silent loss. Returns the number of files released.
        """
        released = 0
        for path in self._envelope_files():
            if self.manager.stopped or (cancelled is not None and cancelled.is_set()):
                break
            if limit is not None and released >= limit:
                break
            try:
                fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
                             | getattr(os, "O_NOFOLLOW", 0))
                try:
                    chunks = []
                    while True:
                        chunk = os.read(fd, 65536)
                        if not chunk:
                            break
                        chunks.append(chunk)
                    original_bytes = b"".join(chunks)
                    original_info = os.fstat(fd)
                    envelope = json.loads(original_bytes.decode("utf-8"))
                    contracts.validate_envelope(envelope)
                finally:
                    self.manager.close_fd(fd)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                self._last_error = "unreadable spool file %s: %s" % (path.name, exc)
                break
            original_key = envelope["idempotency_key"]
            original_hash = envelope["content_hash"]
            try:
                receipt = submit(envelope)
            except Exception as exc:  # noqa: BLE001 - deliberately broad: any Core failure stops the drain
                self.manager._healthy()
                self._last_error = str(exc)
                break

            try:
                contracts.validate_receipt(receipt)
                if (receipt["idempotency_key"] != original_key
                        or receipt["content_hash"] != original_hash):
                    raise ValueError("receipt identity/hash mismatch")
            except (ValueError, TypeError, KeyError) as exc:
                self._last_error = "invalid receipt for %s: %s" % (path.name, exc)
                break
            current = path.lstat()
            if ((current.st_dev, current.st_ino) != (original_info.st_dev, original_info.st_ino)
                    or path.read_bytes() != original_bytes):
                self._last_error = "spool file changed during submission: %s" % path.name
                break
            status = receipt["status"]
            if status == "rejected":
                os.rename(str(path), str(self.dead_letter_dir / path.name))
                _fsync_path(self.dead_letter_dir, self.manager)
            elif status in contracts.SPOOL_RELEASABLE:
                os.unlink(str(path))
            else:
                self._last_error = "unexpected receipt status %r for %s" % (status, path.name)
                break
            _fsync_path(self.dir, self.manager)
            released += 1
            self._last_error = None
            if on_release is not None:
                on_release()
        return released

    def status(self):
        entries = self._envelope_files()
        dead = [p for p in self.dead_letter_dir.iterdir() if p.is_file()] \
            if self.dead_letter_dir.exists() else []
        oldest_age_s = None
        if entries:
            oldest_age_s = max(0.0, time.time() - entries[0].stat().st_mtime)
        return {
            "source": self.source,
            "queued": len(entries),
            "dead_letter": len(dead),
            "oldest_age_s": oldest_age_s,
            "last_error": self._last_error,
            "submission_outcome": self._submission_outcome,
        }
