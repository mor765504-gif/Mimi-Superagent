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
import time
from datetime import datetime
from pathlib import Path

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
    _require(_is_aware_iso(env["observed_at"]), "observed_at must be tz-aware ISO-8601")
    _require(env["occurred_at"] is None or _is_aware_iso(env["occurred_at"]),
             "occurred_at must be null or tz-aware ISO-8601")
    for ref in env["blob_refs"]:
        _require(isinstance(ref, dict) and set(ref) == {"sha256", "media_type", "bytes"},
                 "blob_ref must be {sha256, media_type, bytes}")
    return env


# ---- spool.py FileSpool.append ----------------------------------------------
def _fsync_path(path):
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY") and os.path.isdir(path):
        flags |= os.O_DIRECTORY
    fd = os.open(str(path), flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append_envelope(spool_dir, source, envelope):
    """Durably append one envelope; returns the final file path."""
    validate_envelope(envelope)
    directory = Path(spool_dir) / source
    directory.mkdir(parents=True, exist_ok=True)
    (directory / DEAD_LETTER_DIRNAME).mkdir(parents=True, exist_ok=True)
    data = canonical_json(envelope).encode("utf-8")
    name = "%020d-%06d" % (time.time_ns(), next(_counter) % 1_000_000)
    tmp_path = directory / (name + ".tmp")
    final_path = directory / (name + ".json")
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
    _fsync_path(directory)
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
