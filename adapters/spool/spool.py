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
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path

from assisthub_core import contracts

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


def _fsync_path(path):
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY") and os.path.isdir(path):
        flags |= os.O_DIRECTORY
    fd = os.open(str(path), flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class FileSpool:
    """One durable spool for a single source directory."""

    def __init__(self, root, source, max_files=None, max_bytes=None):
        self.root = Path(root)
        self.source = source
        self.dir = self.root / source
        self.dead_letter_dir = self.dir / DEAD_LETTER_DIRNAME
        self.max_files = max_files
        self.max_bytes = max_bytes
        self._last_error = None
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
    def append(self, envelope):
        """Durably append one envelope. Raises SpoolFull if over capacity;
        nothing is written in that case."""
        contracts.validate_envelope(envelope)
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
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        os.rename(tmp_path, final_path)  # atomic on the same filesystem
        _fsync_path(self.dir)
        return final_path

    def drain(self, submit, timeout=None, limit=None):
        """Submit spooled envelopes oldest-first.

        Stops (keeping the current and all later files untouched) on the
        first exception or timeout from ``submit`` -- one retry owner, no
        reordering, no silent loss. Returns the number of files released.
        """
        released = 0
        for path in self._envelope_files():
            if limit is not None and released >= limit:
                break
            try:
                envelope = json.loads(path.read_text("utf-8"))
            except (OSError, ValueError) as exc:
                self._last_error = "unreadable spool file %s: %s" % (path.name, exc)
                break
            try:
                if timeout is not None:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        receipt = pool.submit(submit, envelope).result(timeout=timeout)
                else:
                    receipt = submit(envelope)
            except FutureTimeoutError:
                self._last_error = "submit timed out after %ss for %s" % (timeout, path.name)
                break
            except Exception as exc:  # noqa: BLE001 - deliberately broad: any Core failure stops the drain
                self._last_error = str(exc)
                break

            status = receipt.get("status")
            if status == "rejected":
                os.rename(str(path), str(self.dead_letter_dir / path.name))
            elif status in contracts.SPOOL_RELEASABLE:
                os.unlink(str(path))
            else:
                self._last_error = "unexpected receipt status %r for %s" % (status, path.name)
                break
            released += 1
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
        }
