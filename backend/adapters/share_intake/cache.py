"""Short-lived private snapshots: /var/lib/assisthub-share-intake/snapshots/<snapshot_id>/.

  conversation.md   the Markdown, exactly the bytes both the download and the analyzer use
  meta.json         ids, hashes, times, status (the full share URL only while the snapshot lives)
  proposals.json    the analyzer's validated proposal set
  applied.json      what a confirmation actually wrote, per proposal

Directories are 0700 and files 0600. A snapshot_id is random and says nothing about the
share, its title or its URL. Everything is deleted after SNAPSHOT_TTL (24 h) by gc().
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

SNAPSHOT_TTL = timedelta(hours=24)
ID_RE = re.compile(r"^si_[0-9a-f]{16}$")
MARKDOWN = "conversation.md"


class SnapshotMissing(Exception):
    pass


@dataclass(frozen=True, slots=True)
class SnapshotGCResult:
    """Fixed result fields; iteration and tuple comparison retain the legacy pair."""

    deleted: int
    failed: list[str]
    coverage_gaps: list[str]
    revocation_unwired: bool
    coverage_gap_counts: dict[str, int]

    def __iter__(self):
        yield self.deleted
        yield self.failed

    def __eq__(self, other):
        if isinstance(other, SnapshotGCResult):
            return (self.deleted, self.failed, self.coverage_gaps, self.revocation_unwired,
                    self.coverage_gap_counts) == (other.deleted, other.failed, other.coverage_gaps,
                                                 other.revocation_unwired, other.coverage_gap_counts)
        if isinstance(other, tuple):
            return (self.deleted, self.failed) == other
        return NotImplemented

    @property
    def coverage_summary(self):
        """Health gets reason counts and at most three IDs, never the full details."""
        summary = "gc ok, %d deleted; revocation coverage gaps: unknown=%d, query_error=%d" % (
            self.deleted, self.coverage_gap_counts['unknown'], self.coverage_gap_counts['query_error'])
        samples = [gap.split(':', 1)[0] for gap in self.coverage_gaps[:3]]
        if samples:
            summary += "; samples: " + ", ".join(samples)
        remaining = len(self.coverage_gaps) - len(samples)
        if remaining:
            summary += "; +%d more" % remaining
        return summary


def new_snapshot_id():
    return "si_" + secrets.token_hex(8)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def _write(path, data):
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class SnapshotStore:
    def __init__(self, root):
        self.root = Path(root) / "snapshots"

    def _dir(self, snapshot_id):
        if not isinstance(snapshot_id, str) or not ID_RE.match(snapshot_id):
            raise SnapshotMissing("bad snapshot id")  # never a path: no traversal is possible
        return self.root / snapshot_id

    def create(self, markdown_bytes, meta, now):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        snapshot_id = new_snapshot_id()
        path = self._dir(snapshot_id)
        path.mkdir(mode=0o700)
        _write(path / MARKDOWN, markdown_bytes)
        meta = dict(meta, schema_version=1, snapshot_id=snapshot_id, markdown_filename=MARKDOWN,
                    content_sha256=sha256_hex(markdown_bytes), size_bytes=len(markdown_bytes),
                    created_at=now.isoformat(), expires_at=(now + SNAPSHOT_TTL).isoformat())
        self.write_json(snapshot_id, "meta.json", meta)
        return meta

    def exists(self, snapshot_id):
        try:
            return (self._dir(snapshot_id) / "meta.json").is_file()
        except SnapshotMissing:
            return False

    def create_file(self, source, meta, now, *, expected_sha256=None, max_bytes=100*1024*1024):
        """Stream a verified Core original into the existing 24-hour download cache."""
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        snapshot_id = new_snapshot_id()
        path = self._dir(snapshot_id)
        path.mkdir(mode=0o700)
        digest, total = hashlib.sha256(), 0
        try:
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= max_bytes:
                    raise SnapshotMissing('invalid original file')
                out_fd = os.open(path / 'original', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(out_fd, 'wb') as output:
                    while chunk := stream.read(65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise SnapshotMissing('original too large')
                        digest.update(chunk); output.write(chunk)
                    output.flush(); os.fsync(output.fileno())
                after = os.fstat(stream.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    raise SnapshotMissing('original changed')
            if total != before.st_size or expected_sha256 and digest.hexdigest() != expected_sha256:
                raise SnapshotMissing('original bytes mismatch')
            meta = dict(meta, schema_version=1, snapshot_id=snapshot_id, payload_filename='original',
                        content_sha256=digest.hexdigest(), size_bytes=total,
                        created_at=now.isoformat(), expires_at=(now + SNAPSHOT_TTL).isoformat())
            self.write_json(snapshot_id, 'meta.json', meta)
            return meta
        except Exception:
            shutil.rmtree(path)
            raise

    def payload(self, snapshot_id):
        meta = self.read_json(snapshot_id, 'meta.json')
        if meta.get('payload_filename') != 'original':
            return self.markdown(snapshot_id)
        path = self._dir(snapshot_id) / 'original'
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != meta['size_bytes'] or info.st_size > 100*1024*1024:
                    raise SnapshotMissing('invalid cached original')
                data = stream.read(100*1024*1024 + 1)
            if sha256_hex(data) != meta['content_sha256']:
                raise SnapshotMissing('cached original changed')
            return data, meta
        except (OSError, KeyError, TypeError):
            raise SnapshotMissing('cached original missing') from None

    def markdown(self, snapshot_id):
        """The snapshot's bytes, checked against the hash recorded when it was written."""
        meta = self.read_json(snapshot_id, "meta.json")
        data = (self._dir(snapshot_id) / MARKDOWN).read_bytes()
        if sha256_hex(data) != meta["content_sha256"]:
            raise SnapshotMissing("snapshot content changed on disk")
        return data, meta

    def read_json(self, snapshot_id, name):
        try:
            return json.loads((self._dir(snapshot_id) / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SnapshotMissing(snapshot_id) from None

    def write_json(self, snapshot_id, name, value):
        _write(self._dir(snapshot_id) / name,
               json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"))

    def update_meta(self, snapshot_id, **fields):
        meta = self.read_json(snapshot_id, "meta.json")
        meta.update(fields)
        self.write_json(snapshot_id, "meta.json", meta)
        return meta

    def expired(self, meta, now):
        return now >= datetime.fromisoformat(meta["expires_at"])

    def gc(self, now, *, revocation_query):
        """Delete expired snapshots first; only explicit revocation deletes early.

        Unknown or unavailable revocation retains unexpired bytes with a coverage gap.
        Unreadable metadata uses directory mtime only for the expiry decision.
        """
        deleted, failed = 0, []
        revocation_unwired = revocation_query is None
        coverage_gaps = ["revocation_query_missing"] if revocation_unwired else []
        coverage_gap_counts = {'unknown': 0, 'query_error': 0}
        if not self.root.is_dir():
            return SnapshotGCResult(deleted, failed, coverage_gaps, revocation_unwired, coverage_gap_counts)
        for path in self.root.iterdir():
            try:
                meta = None
                try:
                    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
                    created = datetime.fromisoformat(meta["created_at"])
                    if created.tzinfo is None:
                        raise ValueError("created_at must include a timezone")
                except (OSError, ValueError, KeyError, TypeError, RecursionError):
                    created = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                expired = now - created >= SNAPSHOT_TTL
                if not expired:
                    if revocation_query is None:
                        continue
                    from .delivery_recovery import snapshot_material
                    try:
                        material = snapshot_material(meta) if isinstance(meta, dict) else None
                    except (KeyError, TypeError, ValueError, PermissionError):
                        material = None  # state can still revoke by snapshot ID
                    try:
                        revoked = revocation_query(path.name, material)
                    except Exception as exc:
                        coverage_gaps.append("%s: revocation_query_%s" % (path.name, type(exc).__name__))
                        coverage_gap_counts['query_error'] += 1
                        continue
                    if revoked is not True and revoked is not False:
                        coverage_gaps.append("%s: revocation_unknown" % path.name)
                        coverage_gap_counts['unknown'] += 1
                        continue
                    if revoked is not True:
                        continue
                shutil.rmtree(path) if path.is_dir() else path.unlink()
                deleted += 1
            except OSError as exc:
                failed.append("%s: %s" % (path.name, type(exc).__name__))
        return SnapshotGCResult(deleted, failed, coverage_gaps, revocation_unwired, coverage_gap_counts)
