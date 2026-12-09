import sqlite3
import unittest
from pathlib import Path

from assisthub_core.usage import ledger, normalize, pricing, query

SCHEMA = Path(__file__).resolve().parents[1] / "assisthub_core" / "schema_v1.sql"


def _conn():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA.read_text())
    return db


def _seed(db, attempt_id, started_at, *, subsystem="attendance", provider="deepseek",
          requested_model="deepseek-flash", input_tokens=100, output_tokens=50,
          table=None, unconfirmed=None):
    rec = normalize.from_generic_usage(
        {"input_tokens": input_tokens, "output_tokens": output_tokens}, attempt_id=attempt_id,
        subsystem=subsystem, provider=provider, requested_model=requested_model, started_at=started_at,
    )
    priced = pricing.price(rec, table=table, unconfirmed=unconfirmed)
    ledger.record(db, priced)
    return priced


class GetAiCostTest(unittest.TestCase):
    def test_empty_range_has_no_coverage_gaps(self):
        db = _conn()
        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00")
        self.assertEqual(resp["status"], "empty")
        self.assertEqual(resp["coverage_gaps"], [])
        self.assertEqual(resp["data"]["call_count"], 0)

    def test_separates_known_estimated_and_unknown_without_summing_unknown_as_zero(self):
        db = _conn()
        confirmed_table = {"acme": {"gpt-known": {"input": 1.0, "cached_input": None, "output": 1.0}}}
        # known: confirmed provider/model, measured tokens
        _seed(db, "known-1", "2026-01-01T01:00:00+00:00", provider="acme", requested_model="gpt-known",
              table=confirmed_table, unconfirmed=frozenset())
        # estimated: deepseek is unconfirmed in production pricing (default table)
        _seed(db, "estimated-1", "2026-01-01T02:00:00+00:00")
        # unknown: no price table entry at all
        _seed(db, "unknown-1", "2026-01-01T03:00:00+00:00", provider="mystery", requested_model="???")

        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00")
        self.assertEqual(resp["status"], "ok")
        data = resp["data"]
        self.assertEqual(data["call_count"], 3)
        self.assertGreater(data["known_cost_usd"], 0)
        self.assertGreater(data["estimated_cost_usd"], 0)
        self.assertEqual(data["unknown_cost_calls"], 1)
        self.assertTrue(any("unknown cost" in gap for gap in resp["coverage_gaps"]))

    def test_group_by_subsystem(self):
        db = _conn()
        _seed(db, "s1", "2026-01-01T01:00:00+00:00", subsystem="attendance")
        _seed(db, "s2", "2026-01-01T02:00:00+00:00", subsystem="shadow")
        _seed(db, "s3", "2026-01-01T03:00:00+00:00", subsystem="attendance")

        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00",
                                 group_by="subsystem")
        groups = {g["key"]: g for g in resp["data"]["groups"]}
        self.assertEqual(groups["attendance"]["call_count"], 2)
        self.assertEqual(groups["shadow"]["call_count"], 1)

    def test_rejects_unsupported_group_by(self):
        db = _conn()
        with self.assertRaises(ValueError):
            query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00",
                              group_by="not_a_column")

    def test_as_of_is_aware_iso(self):
        from assisthub_core.contracts import validate_tool_response
        db = _conn()
        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00")
        validate_tool_response(resp)  # raises if as_of isn't tz-aware ISO-8601


class RealCallCountTest(unittest.TestCase):
    """call_count counts real calls: a hermes usage_bridge delta row carries how many
    calls it covers (raw_usage.delta.api_call_count, 0 for token-only); others are 1."""

    def _hermes(self, db, attempt_id, calls, subsystem="hermes"):
        rec = normalize.from_generic_usage(
            {"input_tokens": 100, "output_tokens": 5}, attempt_id=attempt_id, subsystem=subsystem,
            provider="deepseek", requested_model="deepseek-flash", started_at="2026-01-01T01:00:00+00:00")
        rec["raw_usage"] = {"source": "hermes session_model_usage", "token_only": calls == 0,
                            "delta": {"api_call_count": calls, "input_tokens": 100, "output_tokens": 5}}
        ledger.record(db, pricing.price(rec))

    def test_hermes_delta_counts_its_calls_token_only_counts_zero_others_one(self):
        db = _conn()
        self._hermes(db, "hermes:k:calls5", 5)
        self._hermes(db, "hermes:k:calls5:tokens900", 0)
        _seed(db, "deepseek:r1", "2026-01-01T02:00:00+00:00", subsystem="mail-reader")
        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00",
                                 group_by="subsystem")
        self.assertEqual(resp["data"]["call_count"], 6)
        groups = {g["key"]: g["call_count"] for g in resp["data"]["groups"]}
        self.assertEqual(groups, {"hermes": 5, "mail-reader": 1})

    def test_only_token_only_rows_is_zero_calls_but_not_empty(self):
        db = _conn()
        self._hermes(db, "hermes:k:calls2:tokens50", 0)
        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00")
        self.assertEqual((resp["data"]["call_count"], resp["status"]), (0, "ok"))
        self.assertGreater(resp["data"]["estimated_cost_usd"], 0)

    def test_a_delta_shaped_raw_usage_from_another_producer_counts_one(self):
        db = _conn()
        rec = normalize.from_generic_usage(
            {"input_tokens": 1, "output_tokens": 1}, attempt_id="x1", subsystem="intelligence",
            provider="deepseek", requested_model="deepseek-flash", started_at="2026-01-01T01:00:00+00:00")
        rec["raw_usage"] = {"delta": {"api_call_count": 9}}
        ledger.record(db, pricing.price(rec))
        resp = query.get_ai_cost(db, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00")
        self.assertEqual(resp["data"]["call_count"], 1)


if __name__ == "__main__":
    unittest.main()


class MixedOffsetRangeTest(unittest.TestCase):
    def test_offsets_normalised_before_range_compare(self):
        import sqlite3
        from pathlib import Path
        from assisthub_core.contracts import USAGE_FIELDS
        from assisthub_core.usage import ledger, query
        conn = sqlite3.connect(":memory:")
        conn.executescript((Path(__file__).resolve().parents[1] / "assisthub_core" / "schema_v1.sql").read_text())
        u = dict.fromkeys(USAGE_FIELDS)
        # 09:30+08:00 == 01:30Z: inside [01:00Z, 02:00Z) although "09:30" > "02:00" lexically
        u.update(attempt_id="mix1", subsystem="s", provider="deepseek", billing_mode="api",
                 started_at="2026-09-22T09:30:00+08:00", cost_status="unknown")
        ledger.record(conn, u)
        r = query.get_ai_cost(conn, "2026-09-22T01:00:00Z", "2026-09-22T02:00:00+00:00")
        self.assertEqual(r["data"]["unknown_cost_calls"], 1)
