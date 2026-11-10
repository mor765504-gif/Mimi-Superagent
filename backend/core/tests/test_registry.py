from core.tests.authority_fixture import trusted_tools
"""registry.call_tool: dispatch owned by Lane B (interface frozen by the controller).

Builds its own throwaway sqlite DB by applying schema_v1.sql then schema_v2.sql --
this is Lane B's own test fixture, independent of Lane A's Store (which is
concurrently gaining schema v2 support in another worktree).
"""
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core.tools import registry
from assisthub_core.usage import ledger, normalize, pricing

CORE_DIR = Path(__file__).resolve().parents[1]
SCHEMA_V1 = (CORE_DIR / "assisthub_core" / "schema_v1.sql").read_text()
SCHEMA_V2 = (CORE_DIR / "assisthub_core" / "schema_v2.sql").read_text()

NOW = datetime(2026, 9, 22, 8, 0, 0, tzinfo=timezone.utc)


def _db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_V1)
    conn.executescript(SCHEMA_V2)
    return conn


def _insert_health(conn, component_id, health, source=None, observed_at=NOW,
                   reason_code="ok", summary="fine"):
    conn.execute(
        "INSERT INTO component_health (component_id, source, health, reason_code, summary, "
        "observed_at, reported_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (component_id, source, health, reason_code, summary,
         observed_at.isoformat(), NOW.isoformat()),
    )
    conn.commit()


def _ctx(conn, env=None, now=None):
    # a fresh reader per call, matching the production contract: caller closes it
    return registry.ToolContext(reader=lambda: conn, env=(env or {}), now=(now or (lambda: NOW)), **trusted_tools())


class GetSourceHealthTest(unittest.TestCase):
    def test_no_rows_is_grey_unknown_with_coverage_gap(self):
        conn = _db()
        r = registry.call_tool("get_source_health", {}, _ctx(conn))
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unknown")
        self.assertTrue(r["coverage_gaps"])
        for entry in r["data"]["sources"].values():
            self.assertNotEqual(entry["color"], "green")
            self.assertIsNotNone(entry)  # never empty either (status != "empty")
        self.assertNotEqual(r["status"], "empty")

    def test_explicit_source_column_is_used(self):
        conn = _db()
        _insert_health(conn, "hermes-relay", "healthy", source="hermes")
        r = registry.call_tool("get_source_health", {}, _ctx(conn))
        self.assertEqual(r["data"]["sources"]["hermes"]["color"], "green")

    def test_null_source_falls_back_to_legacy_component_map(self):
        conn = _db()
        _insert_health(conn, "whatsapp-collector", "healthy", source=None)
        r = registry.call_tool("get_source_health", {}, _ctx(conn))
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "green")

    def test_infra_component_with_no_source_is_not_per_source(self):
        conn = _db()
        _insert_health(conn, "core", "healthy", source=None)
        _insert_health(conn, "drain", "degraded", source=None)
        r = registry.call_tool("get_source_health", {}, _ctx(conn))
        for source_entry in r["data"]["sources"].values():
            component_ids = [comp["component_id"] for comp in source_entry["components"]]
            self.assertNotIn("core", component_ids)
            self.assertNotIn("drain", component_ids)

    def test_stale_healthy_row_is_yellow_never_green(self):
        conn = _db()
        stale = NOW - timedelta(seconds=600)
        _insert_health(conn, "hermes-relay", "healthy", source="hermes", observed_at=stale)
        r = registry.call_tool("get_source_health", {}, _ctx(conn, now=lambda: NOW))
        self.assertEqual(r["data"]["sources"]["hermes"]["color"], "yellow")

    def test_reader_connection_is_closed(self):
        class _TrackingConn:
            def __init__(self, real):
                self._real, self.closed = real, False

            def execute(self, *a, **kw):
                return self._real.execute(*a, **kw)

            def close(self):
                self.closed = True
                self._real.close()

        tracked = _TrackingConn(_db())
        ctx = registry.ToolContext(reader=lambda: tracked, env={}, now=lambda: NOW, **trusted_tools())
        registry.call_tool("get_source_health", {}, ctx)
        self.assertTrue(tracked.closed)


class GetSystemOverviewTest(unittest.TestCase):
    def test_infra_components_appear_as_engineering_mode(self):
        conn = _db()
        _insert_health(conn, "core", "healthy", source=None)
        _insert_health(conn, "drain", "degraded", source=None, reason_code="backlog")
        r = registry.call_tool("get_system_overview", {}, _ctx(conn))
        c.validate_tool_response(r)
        self.assertIn("core", r["data"]["engineering"])
        self.assertIn("drain", r["data"]["engineering"])
        self.assertEqual(r["data"]["engineering"]["core"]["color"], "green")
        self.assertEqual(r["data"]["engineering"]["drain"]["color"], "yellow")

    def test_overview_reports_latest_ingest_per_source(self):
        conn = _db()
        for i, (source, ingested) in enumerate([("moodle", "2026-09-21T01:00:00+00:00"),
                                                ("moodle", "2026-09-22T02:00:00+00:00"),
                                                ("attendance", "2026-09-20T03:00:00+00:00")]):
            conn.execute(
                "INSERT INTO source_events (idempotency_key, version, source, source_event_id, kind, "
                "content_hash, observed_at, ingested_at, payload_json) VALUES (?, 1, ?, ?, 'x', ?, ?, ?, '{}')",
                ("%s:%d" % (source, i), source, str(i), "h%d" % i, ingested, ingested))
        conn.commit()
        r = registry.call_tool("get_system_overview", {}, _ctx(conn))
        sources = r["data"]["sources"]
        self.assertEqual(sources["moodle"]["data_updated_at"], "2026-09-22T02:00:00+00:00")
        self.assertEqual(sources["attendance"]["data_updated_at"], "2026-09-20T03:00:00+00:00")
        self.assertIsNone(sources["whatsapp"]["data_updated_at"])

    def test_tools_reflect_registry_implementations(self):
        conn = _db()
        r = registry.call_tool("get_system_overview", {}, _ctx(conn))
        self.assertTrue(r["data"]["tools"]["get_attendance"])
        self.assertTrue(r["data"]["tools"]["get_source_health"])
        self.assertTrue(r["data"]["tools"]["get_ai_cost"])
        self.assertFalse(r["data"]["tools"].get("get_evidence", False))


class GetAiCostTest(unittest.TestCase):
    def _seed(self, conn, attempt_id, started_at, cost_status=None, **kw):
        rec = normalize.from_generic_usage(
            {"input_tokens": 100, "output_tokens": 50}, attempt_id=attempt_id,
            subsystem="attendance", provider="acme", requested_model="unlisted-model",
            started_at=started_at,
        )
        priced = pricing.price(rec)
        ledger.record(conn, priced)

    def test_defaults_to_today_utc_through_now(self):
        conn = _db()
        self._seed(conn, "a1", "2026-09-22T01:00:00+00:00")
        self._seed(conn, "a0", "2026-09-21T01:00:00+00:00")  # yesterday: excluded by default
        r = registry.call_tool("get_ai_cost", {}, _ctx(conn))
        c.validate_tool_response(r)
        self.assertEqual(r["data"]["call_count"], 1)

    def test_unknown_cost_reported_separately_not_summed_as_zero(self):
        conn = _db()
        self._seed(conn, "a1", "2026-09-22T01:00:00+00:00")
        r = registry.call_tool("get_ai_cost", {}, _ctx(conn))
        self.assertEqual(r["data"]["unknown_cost_calls"], 1)
        self.assertEqual(r["data"]["known_cost_usd"], 0.0)
        self.assertTrue(r["coverage_gaps"])

    def test_explicit_since_until_and_group_by(self):
        conn = _db()
        self._seed(conn, "a1", "2026-01-01T01:00:00+00:00")
        r = registry.call_tool(
            "get_ai_cost",
            {"since": "2026-01-01T00:00:00+00:00", "until": "2026-01-02T00:00:00+00:00", "group_by": "provider"},
            _ctx(conn),
        )
        self.assertEqual(r["data"]["call_count"], 1)
        self.assertEqual(r["data"]["groups"][0]["key"], "acme")


class GetAttendanceTest(unittest.TestCase):
    def test_uses_ctx_env_not_os_environ(self):
        import os
        from unittest import mock

        conn = _db()
        self.assertNotIn("ASSISTHUB_LEGACY_API_BASE", os.environ)
        env = {"ASSISTHUB_LEGACY_API_BASE": "http://example.invalid", "ASSISTHUB_LEGACY_API_TOKEN": "tok"}
        calls = []

        def fake_http_get(url, headers, timeout_s):
            calls.append((url, headers, timeout_s))
            return 200, b'{"week": 4, "generated_at": "2026-09-22T07:59:00+00:00", "courses": []}'

        with mock.patch.object(registry, "_urllib_http_get", fake_http_get):
            r = registry.call_tool("get_attendance", {}, _ctx(conn, env=env))
        c.validate_tool_response(r)
        # the fake transport was actually invoked with the base URL/token from ctx.env,
        # proving the provider was configured from ctx.env (not the stub, not os.environ).
        self.assertEqual(len(calls), 1)
        self.assertIn("example.invalid", calls[0][0])
        self.assertEqual(calls[0][1]["Authorization"], "Bearer tok")

    def test_no_env_configured_falls_back_to_core_attendance_stub(self):
        conn = _db()
        r = registry.call_tool("get_attendance", {}, _ctx(conn, env={}))
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unknown")
        self.assertIn("core attendance not migrated", r["coverage_gaps"])


class UnimplementedToolsTest(unittest.TestCase):
    def test_every_other_named_tool_is_not_implemented(self):
        conn = _db()
        implemented = set(registry.IMPLEMENTED_TOOLS)
        for name in c.NAMED_TOOLS:
            if name in implemented:
                continue
            r = registry.call_tool(name, {}, _ctx(conn))
            c.validate_tool_response(r)
            self.assertEqual(r["status"], "unavailable")
            self.assertEqual(r["error"], "unmapped_tool")


if __name__ == "__main__":
    unittest.main()
