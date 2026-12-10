"""Hash-only disk SpanCache (stores ONLY SHA-256 digests and integer span offsets).

Raw text and raw secrets are NEVER persisted to disk. Entries are isolated by
model_sha so upgrading or switching a local detector never reuses stale offsets.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Optional, Sequence

from .detectors import DetectedSpan


def hash_text_for_cache(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class HashSpanCache:
    """SQLite-backed hash-only span cache; zero plaintext persistence."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        if self._db_path != ":memory:":
            p = Path(self._db_path)
            p.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self._db_path != ":memory:":
            try:
                os.chmod(self._db_path, 0o600)
            except OSError:
                pass
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS span_cache (
                model_sha TEXT NOT NULL,
                text_sha TEXT NOT NULL,
                spans_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (model_sha, text_sha)
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if getattr(self, "_conn", None) is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None  # type: ignore[assignment]

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def get(self, model_sha: str, text: str) -> Optional[list[DetectedSpan]]:
        text_sha = hash_text_for_cache(text)
        with self._lock:
            row = self._conn.execute(
                "SELECT spans_json FROM span_cache WHERE model_sha = ? AND text_sha = ?",
                (model_sha, text_sha),
            ).fetchone()
            if row is None:
                return None
            raw = json.loads(row["spans_json"])
            return [
                DetectedSpan(
                    start=int(item[0]),
                    end=int(item[1]),
                    label=str(item[2]),
                    score=float(item[3]),
                    detector=str(item[4]),
                )
                for item in raw
            ]

    def put(self, model_sha: str, text: str, spans: Sequence[DetectedSpan]) -> None:
        text_sha = hash_text_for_cache(text)
        # Persist ONLY integer coordinates, label names, score, and detector name.
        encoded = json.dumps(
            [[int(s.start), int(s.end), str(s.label), round(float(s.score), 4), str(s.detector)] for s in spans],
            separators=(",", ":"),
            ensure_ascii=True,
        )
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO span_cache (model_sha, text_sha, spans_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(model_sha, text_sha) DO UPDATE SET
                    spans_json=excluded.spans_json,
                    updated_at=excluded.updated_at
                """,
                (model_sha, text_sha, encoded, now),
            )
            self._conn.commit()

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM span_cache").fetchone()
            return int(row["n"]) if row else 0
