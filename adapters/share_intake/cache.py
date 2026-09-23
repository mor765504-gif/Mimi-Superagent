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
from datetime import datetime, timedelta, timezone
from pathlib import Path

SNAPSHOT_TTL = timedelta(hours=24)
ID_RE = re.compile(r"^si_[0-9a-f]{16}$")
MARKDOWN = "conversation.md"


class SnapshotMissing(Exception):
    pass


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

    def gc(self, now):
        """Delete snapshots older than SNAPSHOT_TTL. -> (deleted, failed). A snapshot whose
        meta cannot be read is judged by its directory's mtime instead of being kept forever."""
        deleted, failed = 0, []
        if not self.root.is_dir():
            return deleted, failed
        for path in self.root.iterdir():
            try:
                try:
                    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
                    created = datetime.fromisoformat(meta["created_at"])
                except (OSError, ValueError, KeyError):
                    created = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                if now - created >= SNAPSHOT_TTL:
                    shutil.rmtree(path) if path.is_dir() else path.unlink()
                    deleted += 1
            except OSError as exc:
                failed.append("%s: %s" % (path.name, type(exc).__name__))
        return deleted, failed
