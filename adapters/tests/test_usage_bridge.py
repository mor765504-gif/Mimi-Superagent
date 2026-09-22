"""usage_bridge: mapping, idempotent re-runs, crash-safe Hermes deltas, and one smoke
through a real Core socket into get_ai_cost."""
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from adapters.usage_bridge import cli, mapping
from assisthub_core import contracts

PG_ROW = {"id": "7b0e", "route": "canonical_extraction", "model": "gpt-5.6-sol", "provider_model": "gpt-5.6-sol",
          "provider_response_id": "deepseek:abc", "status": "succeeded",
          "created_at": datetime(2026, 9, 17, 15, 9, tzinfo=timezone.utc),
          "usage": {"input_tokens": 5419, "output_tokens": 657, "input_tokens_details": {"cached_tokens": 0}}}


def hermes_row(calls, inp, out, cache_read=0, task="", session="s1"):
    return {"session_id": session, "model": "deepseek-flash", "billing_provider": "deepseek",
            "billing_base_url": "https://api.deepseek.com/v1", "task": task, "api_call_count": calls,
            "input_tokens": inp, "output_tokens": out, "cache_read_tokens": cache_read, "cache_write_tokens": 0,
            "reasoning_tokens": 0, "estimated_cost_usd": 0.001, "last_seen": 1790078173.8}


class FakeCore:
    def __init__(self, fail_on=None, hermes_already=False):
        self.rows, self.fail_on, self.calls, self.hermes_already = {}, fail_on, 0, hermes_already

    def record_usage(self, usage):
        contracts.validate_usage(usage)
        self.calls += 1
        if self.fail_on == self.calls:
            raise cli.CoreUnavailable("socket gone")
        if usage["attempt_id"] in self.rows:
            return False
        self.rows[usage["attempt_id"]] = usage
        return True

    def tool(self, name, args=None):
        groups = [{"key": "hermes", "call_count": 3}] if self.hermes_already else []
        return {"data": {"groups": groups}}

    def total(self, field):
        return sum(u[field] or 0 for u in self.rows.values())


class MappingTest(unittest.TestCase):
    def test_pg_row_is_deepseek_and_estimated(self):
        u = mapping.map_pg_model_usage(PG_ROW)
        contracts.validate_usage(u)
        self.assertEqual((u["attempt_id"], u["provider"], u["response_model"], u["subsystem"]),
                         ("pg-ai-model-usage:7b0e", "deepseek", "deepseek-flash", "legacy:canonical_extraction"))
        self.assertEqual((u["input_tokens"], u["output_tokens"], u["cost_status"]), (5419, 657, "estimated"))
        self.assertGreater(u["cost_usd"], 0)

    def test_hermes_token_semantics(self):
        u = mapping.map_hermes_delta(hermes_row(2, inp=1000, out=50, cache_read=600), None)
        # Hermes input excludes cache reads; Core input includes them and prices the cached part
        self.assertEqual((u["input_tokens"], u["cached_input_tokens"], u["output_tokens"]), (1600, 600, 50))
        self.assertEqual(u["subsystem"], "hermes")
        self.assertEqual(mapping.map_hermes_delta(hermes_row(1, 10, 1, task="title_generation"), None)["subsystem"],
                         "hermes:title_generation")

    def test_no_growth_no_record_and_backwards_is_an_error(self):
        row = hermes_row(2, 1000, 50)
        self.assertIsNone(mapping.map_hermes_delta(row, mapping.counters(row)))
        with self.assertRaises(ValueError):
            mapping.map_hermes_delta(hermes_row(1, 10, 1), mapping.counters(row))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = self.tmp / "hermes.json"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_pg_rerun_inserts_nothing(self):
        core = FakeCore()
        self.assertEqual(cli.run_pg([PG_ROW], core, True)["inserted"], 1)
        self.assertEqual(cli.run_pg([PG_ROW], core, True)["inserted"], 0)

    def test_hermes_records_growth_only(self):
        core = FakeCore()
        cli.run_hermes([hermes_row(2, 1000, 50)], core, self.state, True)
        self.assertEqual(cli.run_hermes([hermes_row(2, 1000, 50)], core, self.state, True)["inserted"], 0)
        cli.run_hermes([hermes_row(5, 4000, 90)], core, self.state, True)
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens")), (4000, 90))

    def test_crash_mid_run_never_double_counts(self):
        rows = [hermes_row(2, 1000, 50, session="a"), hermes_row(3, 700, 30, session="b")]
        core = FakeCore(fail_on=2)
        with self.assertRaises(cli.CoreUnavailable):
            cli.run_hermes(rows, core, self.state, True)
        core.fail_on = None
        grown = [hermes_row(4, 1500, 60, session="a"), hermes_row(3, 700, 30, session="b")]
        cli.run_hermes(grown, core, self.state, True)
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens")), (2200, 90))

    def test_missing_state_with_existing_core_usage_is_a_baseline(self):
        core = FakeCore(hermes_already=True)
        summary = cli.run_hermes([hermes_row(9, 9000, 900)], core, self.state, True)
        self.assertTrue(summary["baseline"])
        self.assertEqual(core.rows, {})
        cli.run_hermes([hermes_row(10, 9100, 910)], core, self.state, True)
        self.assertEqual(core.total("input_tokens"), 100)

    def test_shrunk_counters_skip_that_row_and_restart_from_current(self):
        core = FakeCore()
        cli.run_hermes([hermes_row(5, 5000, 50)], core, self.state, True)
        summary = cli.run_hermes([hermes_row(1, 100, 5)], core, self.state, True)
        self.assertEqual((summary["inserted"], len(summary["reset_keys"])), (0, 1))
        cli.run_hermes([hermes_row(2, 300, 9)], core, self.state, True)
        self.assertEqual(core.total("input_tokens"), 5000 + 200)

    def test_dry_run_writes_nothing(self):
        core = FakeCore()
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main(["--source", "hermes"], env={}, client=core,
                            hermes_reader=lambda path: [hermes_row(2, 1000, 50)])
        self.assertEqual(code, 0)
        self.assertEqual(core.rows, {})
        self.assertFalse(self.state.exists())
        self.assertEqual(json.loads(out.getvalue())["records"], 1)


class CoreSocketSmokeTest(unittest.TestCase):
    def test_bridge_into_core_is_visible_to_get_ai_cost(self):
        from assisthub_core import server as srv
        from assisthub_core.core_protocol import CoreClient

        tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        server = srv.CoreServer(tmp / "core.db", tmp / "blobs", tmp / "core.sock")
        server.start()
        try:
            client = CoreClient(tmp / "core.sock")
            cli.run_pg([PG_ROW], client, True)
            cli.run_hermes([hermes_row(2, 1000, 50)], client, tmp / "h.json", True)
            r = client.tool("get_ai_cost", {"since": "2026-01-01T00:00:00+00:00", "until": "2027-01-01T00:00:00+00:00",
                                            "group_by": "subsystem"})
            self.assertEqual(r["data"]["call_count"], 2)
            self.assertGreater(r["data"]["estimated_cost_usd"], 0)
            self.assertEqual(sorted(g["key"] for g in r["data"]["groups"]), ["hermes", "legacy:canonical_extraction"])
        finally:
            server.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
