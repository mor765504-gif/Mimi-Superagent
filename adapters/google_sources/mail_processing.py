"""Private, atomic checkpoints for the staged reading of university mail.

One small JSON file per (message slot, stage) in ``mail-stages/`` next to
ASSISTHUB_MAIL_STATE (mode 0700 directory, 0600 files). It is a recovery aid for the
watcher, not a second business database: Core stays the only place results live.

Stages:
  extracted     first model pass: fixed input digest, model name, cleaned items, usage
  verified      second model pass: fixed input digest, model name, checked items, usage
  core_written  Core's durable receipt (ids, status, content hash; no mail content)
  failed        a message that could not be processed, listed instead of dropped

A slot is (account scope, thread id, latest message id): the same Gmail id under two
accounts is two slots. A key is "<slot>.<stage>.<digest>", the digest covering the stage,
the rule/schema version and the inputs that affect that step. ``extracted``/``verified``
are rebuildable and removed once the receipt is saved; receipts and failures are kept.
Items hold only what Core's email_extract payload already holds (titles, times, quoted
evidence of at most 200 characters); the mail body, subject and sender are not stored.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

STAGES = ("extracted", "verified", "core_written", "failed")
TEMPORARY = ("extracted", "verified")
_KEY = re.compile(r"^[0-9a-f]{32}\.(%s)\.[0-9a-f]{32}$" % "|".join(STAGES))
DIR_NAME = "mail-stages"


def digest(value):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def slot_of(account, thread_id, message_id):
    return digest({"account": str(account).strip().lower(), "thread": thread_id or "", "message": message_id})


def stage_key(slot, stage, **inputs):
    if stage not in STAGES:
        raise ValueError("unknown stage")
    return "%s.%s.%s" % (slot, stage, digest(dict(inputs, stage=stage)))


def default_root():
    return Path(os.environ.get("ASSISTHUB_MAIL_STATE", "/var/lib/assisthub-mail/state.json")).parent / DIR_NAME


def _fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Checkpoints:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else default_root()

    def _path(self, key):
        if not isinstance(key, str) or not _KEY.match(key):
            raise ValueError("invalid checkpoint key")
        return self.root / (key + ".json")

    def load_stage(self, key: str) -> dict | None:
        path = self._path(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except ValueError:
            return None  # a torn or foreign file is treated as absent; the step is redone
        return data if isinstance(data, dict) and isinstance(data.get("payload"), dict) else None

    def save_stage(self, key: str, stage: str, payload: dict) -> None:
        path = self._path(key)
        if key.split(".")[1] != stage or not isinstance(payload, dict):
            raise ValueError("stage does not match key")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = {"stage": stage, "saved_at": datetime.now(timezone.utc).isoformat(), "payload": payload}
        tmp = self.root / (".%s.%s.tmp" % (key, uuid.uuid4().hex))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(record, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise
        _fsync_dir(self.root)

    def keys(self, slot, stages=STAGES):
        if not self.root.is_dir():
            return []
        return sorted(p.name[:-5] for p in self.root.glob(slot + ".*.json") if p.name.split(".")[1] in stages)

    def discard(self, slot, stages=TEMPORARY, keep=()):
        """Remove this slot's files of the given stages (except ``keep``) -> count removed."""
        removed = 0
        for key in self.keys(slot, stages):
            if key in keep:
                continue
            try:
                os.unlink(self._path(key))
                removed += 1
            except FileNotFoundError:
                pass
        if removed:
            _fsync_dir(self.root)
        return removed

    def failed(self):
        """The explicit failure list: one entry per message that could not be processed."""
        if not self.root.is_dir():
            return []
        rows = [self.load_stage(p.name[:-5]) for p in sorted(self.root.glob("*.failed.*.json"))]
        return [row["payload"] for row in rows if row]

    @contextmanager
    def exclusive(self):
        """One processing pass at a time across the watcher and the reanalysis CLI.
        Yields False (without waiting) when another process holds it."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            yield True
        finally:
            os.close(fd)


def load_stage(key: str) -> dict | None:
    return Checkpoints().load_stage(key)


def save_stage(key: str, stage: str, payload: dict) -> None:
    Checkpoints().save_stage(key, stage, payload)
