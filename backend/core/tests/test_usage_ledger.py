import sqlite3
import tempfile
import unittest
from pathlib import Path

from assisthub_core.usage import ledger, normalize

NOW = "2026-09-22T08:00:00+00:00"
SCHEMA = Path(__file__).resolve().parents[1] / "assisthub_core" / "schema_v1.sql"


def _conn():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA.read_text())
    return db


def _usage(attempt_id="a1", **overrides):
    rec = normalize.from_deepseek_usage(
        {"prompt_tokens": 10, "completion_tokens": 5}, attempt_id=attempt_id, subsystem="attendance",
        requested_model="deepseek-flash", started_at=NOW,
    )
    rec.update(overrides)
    return rec


class SqliteRecordTest(unittest.TestCase):
    def test_record_inserts_and_is_readable(self):
        db = _conn()
        wrote = ledger.record(db, _usage())
        self.assertTrue(wrote)
        row = db.execute("SELECT attempt_id, subsystem, input_tokens, cost_status FROM usage_ledger").fetchone()
        self.assertEqual(row, ("a1", "attendance", 10, "unknown"))

    def test_double_record_is_idempotent_by_attempt_id(self):
        db = _conn()
        first = ledger.record(db, _usage())
        second = ledger.record(db, _usage())  # same attempt_id
        self.assertTrue(first)
        self.assertFalse(second)
        count = db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
        self.assertEqual(count, 1)

    def test_invalid_usage_raises_before_touching_db(self):
        db = _conn()
        bad = _usage(cost_status="unknown", cost_usd=0)  # contract forbids 0 for unknown
        with self.assertRaises(Exception):
            ledger.record(db, bad)
        count = db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
        self.assertEqual(count, 0)


class JsonlFallbackTest(unittest.TestCase):
    def test_append_and_replay_is_idempotent(self):
        db = _conn()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage.jsonl"
            ledger.record(str(path), _usage(attempt_id="j1"))
            ledger.record(str(path), _usage(attempt_id="j2"))
            self.assertEqual(len(path.read_text().strip().splitlines()), 2)

            written, skipped = ledger.replay_jsonl(db, str(path))
            self.assertEqual((written, skipped), (2, 0))
            count = db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
            self.assertEqual(count, 2)

            # replaying again must not duplicate rows
            written2, skipped2 = ledger.replay_jsonl(db, str(path))
            self.assertEqual((written2, skipped2), (0, 2))
            count2 = db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
            self.assertEqual(count2, 2)

    def test_record_accepts_file_like_writer(self):
        import io
        buf = io.StringIO()
        ledger.record(buf, _usage(attempt_id="w1"))
        self.assertIn('"attempt_id":"w1"', buf.getvalue().replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
