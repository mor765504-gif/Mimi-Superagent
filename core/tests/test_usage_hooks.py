import sqlite3
import unittest
from pathlib import Path

from assisthub_core.usage import hooks

SCHEMA = Path(__file__).resolve().parents[1] / "assisthub_core" / "schema_v1.sql"


def _conn():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA.read_text())
    return db


class FailingSink:
    """Not a sqlite3.Connection -> ledger.record() takes the JSONL branch,
    which will blow up trying to open() this as a path."""


class ObserveTest(unittest.TestCase):
    def test_records_usage_from_result_meta_tuple(self):
        db = _conn()

        def call_fn():
            return {"text": "ok"}, {
                "response_id": "deepseek:abc123",
                "provider_model": "deepseek-flash",
                "usage": {"input_tokens": 120, "output_tokens": 40,
                          "input_tokens_details": {"cached_tokens": 20}},
            }

        result = hooks.observe(call_fn, subsystem="attendance", provider="deepseek",
                               requested_model="gpt-5.6-terra", sink=db)
        self.assertEqual(result[0], {"text": "ok"})
        row = db.execute(
            "SELECT attempt_id, subsystem, provider, requested_model, response_model, "
            "input_tokens, output_tokens, cached_input_tokens FROM usage_ledger"
        ).fetchone()
        self.assertEqual(row, ("deepseek:abc123", "attendance", "deepseek", "gpt-5.6-terra",
                               "deepseek-flash", 120, 40, 20))

    def test_returns_call_result_unchanged_when_meta_is_absent(self):
        db = _conn()

        def call_fn():
            return "plain result"

        result = hooks.observe(call_fn, subsystem="s", provider="deepseek",
                               requested_model="m", sink=db)
        self.assertEqual(result, "plain result")
        count = db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
        self.assertEqual(count, 1)  # still records an unknown-cost/unknown-token row

    def test_survives_a_failing_sink_and_still_returns_call_result(self):
        def call_fn():
            return {"text": "ok"}, {"usage": {"input_tokens": 1, "output_tokens": 1}}

        result = hooks.observe(call_fn, subsystem="s", provider="deepseek",
                               requested_model="m", sink=FailingSink())
        self.assertEqual(result[0], {"text": "ok"})  # no exception raised

    def test_call_fn_exception_propagates_normally(self):
        def call_fn():
            raise RuntimeError("model call failed for real")

        db = _conn()
        with self.assertRaises(RuntimeError):
            hooks.observe(call_fn, subsystem="s", provider="deepseek", requested_model="m", sink=db)


if __name__ == "__main__":
    unittest.main()
