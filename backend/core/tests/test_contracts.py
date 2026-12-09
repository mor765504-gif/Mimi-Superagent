import sqlite3
import unittest
from pathlib import Path

from assisthub_core import contracts as c

NOW = "2026-09-22T08:00:00+00:00"
SCHEMA = Path(__file__).resolve().parents[1] / "assisthub_core" / "schema_v1.sql"


class EnvelopeTest(unittest.TestCase):
    def test_roundtrip_and_key(self):
        env = c.make_envelope("moodle", 42, "assignment", {"t": "x"}, NOW)
        self.assertEqual(env["idempotency_key"], "moodle:42")
        self.assertIsNone(env["occurred_at"])

    def test_hash_independent_of_key_order(self):
        self.assertEqual(c.content_hash({"a": 1, "b": 2}), c.content_hash({"b": 2, "a": 1}))

    def test_rejects_tampered_payload_naive_time_unknown_source(self):
        env = c.make_envelope("whatsapp", "m1", "message", {"t": "x"}, NOW)
        env["payload"] = {"t": "y"}
        self.assertRaises(c.ContractError, c.validate_envelope, env)
        self.assertRaises(c.ContractError, c.make_envelope, "whatsapp", "m1", "message", {}, "2026-09-22T08:00:00")
        self.assertRaises(c.ContractError, c.make_envelope, "chatgpt", "m1", "message", {}, NOW)


class ToolResponseTest(unittest.TestCase):
    def test_unavailable_needs_error_not_data(self):
        self.assertRaises(c.ContractError, c.make_tool_response, "get_attendance", "unavailable", NOW, data=[])
        r = c.make_tool_response("get_attendance", "unavailable", NOW, error="core_down")
        self.assertIsNone(r["data"])

    def test_empty_with_gap_must_be_unknown(self):
        self.assertRaises(c.ContractError, c.make_tool_response, "get_tasks", "empty", NOW,
                          coverage_gaps=["moodle stale"])

    def test_unregistered_tool(self):
        self.assertRaises(c.ContractError, c.make_tool_response, "run_sql", "ok", NOW)


class PermissionTest(unittest.TestCase):
    def test_levels(self):
        self.assertTrue(c.approval_satisfies("P1", None))
        self.assertFalse(c.approval_satisfies("P2", None))
        self.assertTrue(c.approval_satisfies("P2", {"kind": "standing"}))
        self.assertFalse(c.approval_satisfies("P3", {"kind": "standing"}))
        self.assertTrue(c.approval_satisfies("P3", {"kind": "explicit"}))


class UsageTest(unittest.TestCase):
    def base(self, **kw):
        u = dict.fromkeys(c.USAGE_FIELDS)
        u.update(attempt_id="a1", subsystem="attendance", provider="deepseek",
                 billing_mode="api", started_at=NOW, cost_status="unknown")
        u.update(kw)
        return u

    def test_unknown_cost_is_null_not_zero(self):
        c.validate_usage(self.base())
        self.assertRaises(c.ContractError, c.validate_usage, self.base(cost_usd=0))

    def test_known_cost_needs_pricing_version(self):
        self.assertRaises(c.ContractError, c.validate_usage, self.base(cost_status="known", cost_usd=0.01))
        c.validate_usage(self.base(cost_status="known", cost_usd=0.01, pricing_version="ds-2026-09"))


class SchemaTest(unittest.TestCase):
    def test_schema_applies_from_zero_and_enforces_unknown_cost(self):
        db = sqlite3.connect(":memory:")
        db.executescript(SCHEMA.read_text())
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO usage_ledger (attempt_id, subsystem, provider, billing_mode, "
                       "started_at, cost_usd, cost_status) VALUES ('a','s','p','api',?,0,'unknown')", (NOW,))



class HealthAndSchemaV2Test(unittest.TestCase):
    def test_health_observation(self):
        o = dict(component_id="spool:moodle", source="moodle", health="healthy",
                 reason_code=None, summary=None, observed_at=NOW)
        c.validate_health_observation(o)
        self.assertRaises(c.ContractError, c.validate_health_observation, dict(o, health="green"))
        self.assertRaises(c.ContractError, c.validate_health_observation, dict(o, source="chatgpt"))

    def test_v2_applies_on_v1(self):
        db = sqlite3.connect(":memory:")
        db.executescript(SCHEMA.read_text())
        db.executescript((SCHEMA.parent / "schema_v2.sql").read_text())
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO component_health VALUES ('x',NULL,'green',NULL,NULL,?,?)", (NOW, NOW))

    def test_registry_stub_is_unavailable_not_empty(self):
        from assisthub_core.tools.registry import ToolContext, call_tool
        r = call_tool("get_evidence", {}, ToolContext(reader=None, env={}))
        self.assertEqual((r["status"], r["error"]), ("unavailable", "current_host_authority_required"))


if __name__ == "__main__":
    unittest.main()
