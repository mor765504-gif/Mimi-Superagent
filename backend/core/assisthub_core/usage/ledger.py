"""Durable usage_ledger writes: idempotent by attempt_id, plus an append-only
JSONL fallback sink for processes that cannot reach Core (no sqlite connection)
yet.
"""
import json
from datetime import datetime, timezone
import os
import sqlite3

from assisthub_core.contracts import USAGE_FIELDS, validate_usage

_COLUMNS = [f for f in USAGE_FIELDS if f != "raw_usage"] + ["raw_usage_json"]

__all__ = ["record", "append_jsonl", "replay_jsonl"]


def _row_from(usage):
    row = {k: usage.get(k) for k in USAGE_FIELDS if k != "raw_usage"}
    raw = usage.get("raw_usage")
    row["raw_usage_json"] = (
        json.dumps(raw, sort_keys=True, ensure_ascii=False) if raw is not None else None
    )
    return row


def utc_iso(value):
    """Normalise a tz-aware ISO-8601 string to fixed-width UTC so TEXT range
    comparisons in usage_ledger are correct regardless of the input offset."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _record_sqlite(conn, usage):
    row = _row_from(usage)
    row["started_at"] = utc_iso(row["started_at"])
    sql = "INSERT OR IGNORE INTO usage_ledger (%s) VALUES (%s)" % (
        ", ".join(_COLUMNS), ", ".join("?" for _ in _COLUMNS))
    cur = conn.execute(sql, [row[c] for c in _COLUMNS])
    conn.commit()
    return cur.rowcount > 0


def _record_jsonl(destination, usage):
    line = json.dumps(usage, sort_keys=True, ensure_ascii=False) + "\n"
    if hasattr(destination, "write"):
        destination.write(line)
        return True
    with open(os.fspath(destination), "a", encoding="utf-8") as f:
        f.write(line)
    return True


def record(conn_or_writer, usage):
    """Validate `usage` (a contracts-shaped dict, see normalize.py/pricing.py)
    then durably record it.

    - `conn_or_writer` is a sqlite3.Connection -> INSERT OR IGNORE into
      usage_ledger, keyed by attempt_id. Idempotent: returns False (not an
      error) on a repeat attempt_id, True on a genuinely new row.
    - anything else (a path string/os.PathLike, or a file-like object with a
      `.write` method) -> append-only JSONL fallback sink for processes that
      cannot reach Core yet. NOT deduplicated at write time (a crash-and-retry
      may append the same attempt_id twice); replay_jsonl() dedupes when the
      lines are landed in sqlite. Always returns True.
    """
    validate_usage(usage)
    if isinstance(conn_or_writer, sqlite3.Connection):
        return _record_sqlite(conn_or_writer, usage)
    return _record_jsonl(conn_or_writer, usage)


# Explicit name matching the brief's "append-only JSONL fallback sink (path argument)".
append_jsonl = _record_jsonl


def replay_jsonl(conn, path):
    """Replay a JSONL fallback file (one usage record per line) into
    usage_ledger. Idempotent via record()'s INSERT OR IGNORE. Returns
    (written, skipped_duplicate) counts.
    """
    written = 0
    skipped = 0
    with open(os.fspath(path), "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            usage = json.loads(line)
            if record(conn, usage):
                written += 1
            else:
                skipped += 1
    return written, skipped
