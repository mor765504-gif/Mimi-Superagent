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
    """Insert-once ledger. fail_on=n: the n-th record_usage raises before inserting
    (Core down); accept_then_fail=n: the n-th inserts, then the reply is lost."""

    def __init__(self, fail_on=None, hermes_already=False, accept_then_fail=None):
        self.rows, self.fail_on, self.calls, self.hermes_already = {}, fail_on, 0, hermes_already
        self.accept_then_fail, self.down = accept_then_fail, False

    def record_usage(self, usage):
        contracts.validate_usage(usage)
        self.calls += 1
        if self.down or self.fail_on == self.calls:
            raise cli.CoreUnavailable("socket gone")
        new = usage["attempt_id"] not in self.rows
        self.rows.setdefault(usage["attempt_id"], usage)
        if self.accept_then_fail == self.calls:
            raise cli.CoreUnavailable("reply lost")
        return new

    def tool(self, name, args=None):
        hermes = self.hermes_already or any(u["subsystem"].startswith("hermes") for u in self.rows.values())
        return {"data": {"groups": [{"key": "hermes", "call_count": 3}] if hermes else []}}

    def total(self, field):
        return sum(u[field] or 0 for u in self.rows.values())


def src(rows, source_id="default", ident=(1, 1)):
    return {"source_id": source_id, "db_identity": list(ident), "profiles": [source_id], "paths": ["/x/%s" % source_id],
            "accounting_owner": "usage_bridge", "rows": rows}


KEY = mapping.hermes_key(hermes_row(1, 1, 1))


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

    def run_h(self, core, *sources, first_run=None, write=True):
        return cli.run_hermes(list(sources), core, self.state, write, first_run)

    def saved(self):
        return json.loads(self.state.read_text())

    def test_pg_rerun_inserts_nothing(self):
        core = FakeCore()
        self.assertEqual(cli.run_pg([PG_ROW], core, True)["inserted"], 1)
        self.assertEqual(cli.run_pg([PG_ROW], core, True)["inserted"], 0)

    def test_hermes_records_growth_only(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        self.assertEqual(self.run_h(core, src([hermes_row(2, 1000, 50)]))["inserted"], 0)
        self.run_h(core, src([hermes_row(5, 4000, 90)]))
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens")), (4000, 90))
        # default source at epoch 0 keeps the legacy attempt ids
        self.assertEqual(sorted(core.rows), ["hermes:%s:calls2" % KEY, "hermes:%s:calls5" % KEY])
        self.assertEqual(self.saved()["version"], 2)
        self.assertIsNone(self.saved()["pending"])

    def test_one_delta_covering_several_calls(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(5, 5000, 80)]))
        (u,) = core.rows.values()
        self.assertEqual((u["attempt_id"], u["raw_usage"]["delta"]["api_call_count"], u["raw_usage"]["calls_from"]),
                         ("hermes:%s:calls5" % KEY, 5, 0))

    def test_token_growth_with_unchanged_call_count_is_a_token_only_record(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        summary = self.run_h(core, src([hermes_row(2, 1300, 60)]))
        self.assertEqual((summary["inserted"], summary["sources"][0]["token_only_records"]), (1, 1))
        late = core.rows["hermes:%s:calls2:tokens1360" % KEY]
        self.assertEqual(late["raw_usage"]["delta"]["api_call_count"], 0)  # no invented call
        self.assertTrue(late["raw_usage"]["token_only"])
        self.run_h(core, src([hermes_row(2, 1400, 60)]))  # more late tokens: another distinct id
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens"), len(core.rows)), (1400, 60, 3))

    def test_core_outage_mid_run_resends_pending_never_double_counts(self):
        rows = [hermes_row(2, 1000, 50, session="a"), hermes_row(3, 700, 30, session="b")]
        core = FakeCore(fail_on=2)
        with self.assertRaises(cli.CoreUnavailable):
            self.run_h(core, src(rows))
        self.assertEqual(len(self.saved()["pending"]["records"]), 2)
        core.fail_on = None
        grown = [hermes_row(4, 1500, 60, session="a"), hermes_row(3, 700, 30, session="b")]
        summary = self.run_h(core, src(grown))
        self.assertEqual(summary["pending"]["inserted"], 1)
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens")), (2200, 90))

    def test_core_accepted_then_crash_before_checkpoint_then_new_calls(self):
        # defect (c): the old bridge recomputed calls2->calls5 from stale counters under a new id
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        core.accept_then_fail = core.calls + 1
        with self.assertRaises(cli.CoreUnavailable):
            self.run_h(core, src([hermes_row(3, 1500, 60)]))
        self.run_h(core, src([hermes_row(5, 2500, 90)]))
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens")), (2500, 90))
        self.assertEqual(sorted(u["raw_usage"]["delta"]["api_call_count"] for u in core.rows.values()), [1, 2, 2])

    def test_duplicate_pending_resend_is_idempotent(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        rows = [hermes_row(4, 2000, 70), hermes_row(1, 100, 5, session="b")]
        core.accept_then_fail = core.calls + 2  # both accepted, the second reply lost
        with self.assertRaises(cli.CoreUnavailable):
            self.run_h(core, src(rows))
        core.accept_then_fail = core.calls + 1  # the resend crashes again after a duplicate
        with self.assertRaises(cli.CoreUnavailable):
            self.run_h(core, src(rows))
        summary = self.run_h(core, src(rows))
        self.assertEqual((summary["pending"]["inserted"], summary["inserted"]), (0, 0))
        self.assertEqual((core.total("input_tokens"), len(core.rows)), (2100, 3))

    def test_pending_survives_a_core_outage_and_is_not_merged_with_later_growth(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        core.down = True
        for calls in (3, 4):
            with self.assertRaises(cli.CoreUnavailable):
                self.run_h(core, src([hermes_row(calls, 500 * calls, 20 * calls)]))
            pending = self.saved()["pending"]
            self.assertEqual(pending["to_counters"][KEY]["api_call_count"], 3)  # the first unsent interval
            self.assertEqual(self.saved()["sources"]["default"]["counters"][KEY]["api_call_count"], 2)
        core.down = False
        self.run_h(core, src([hermes_row(4, 2000, 80)]))
        self.assertEqual(sorted(core.rows), ["hermes:%s:calls%d" % (KEY, n) for n in (2, 3, 4)])
        self.assertEqual((core.total("input_tokens"), core.total("output_tokens")), (2000, 80))

    def test_missing_state_with_existing_core_usage_is_a_baseline_for_default(self):
        core = FakeCore(hermes_already=True)
        summary = self.run_h(core, src([hermes_row(9, 9000, 900)]))
        self.assertEqual(summary["sources"][0]["first_run"]["mode"], "baseline")
        self.assertEqual(core.rows, {})
        self.run_h(core, src([hermes_row(10, 9100, 910)]))
        self.assertEqual(core.total("input_tokens"), 100)

    def test_new_source_needs_explicit_first_run_even_when_core_has_default_usage(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        school = src([hermes_row(7, 7000, 70, session="t")], "school", (1, 2))
        summary = self.run_h(core, src([hermes_row(2, 1000, 50)]), school)
        self.assertIn("first-run", summary["sources"][1]["skipped"])
        self.assertNotIn("school", self.saved()["sources"])
        self.assertEqual(len(core.rows), 1)
        self.run_h(core, school, first_run={"school": "import"})
        self.assertEqual(core.total("input_tokens"), 8000)
        self.assertIn("hermes:school:e0:t:chat:deepseek-flash:", " ".join(core.rows))

    def test_first_run_baseline_for_a_new_source(self):
        core = FakeCore()
        school = [hermes_row(7, 7000, 70)]
        self.run_h(core, src(school, "school", (1, 2)), first_run={"school": "baseline"})
        self.assertEqual(core.rows, {})
        self.run_h(core, src([hermes_row(8, 7100, 75)], "school", (1, 2)))
        self.assertEqual(core.total("input_tokens"), 100)

    def test_two_dbs_with_the_same_session_key_both_count(self):
        core = FakeCore()
        same = [hermes_row(2, 1000, 50)]
        summary = self.run_h(core, src(same), src(same, "school", (1, 2)), first_run={"school": "import"})
        self.assertEqual((summary["inserted"], core.total("input_tokens")), (2, 2000))
        self.run_h(core, src([hermes_row(3, 1200, 60)]), src(same, "school", (1, 2)))
        self.assertEqual(core.total("input_tokens"), 2200)

    def test_counter_rollback_then_regrowth_starts_a_new_epoch(self):
        # defect (b): the old bridge reused calls1/calls2 ids and lost the regrowth
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 2000, 20)]))
        self.run_h(core, src([hermes_row(5, 5000, 50)]))
        summary = self.run_h(core, src([hermes_row(1, 100, 5)]))
        info = summary["sources"][0]
        self.assertEqual((info["epoch_changed"]["to"], info["reset_keys"], summary["inserted"]), (1, [KEY], 1))
        summary = self.run_h(core, src([hermes_row(2, 300, 9)]))
        self.assertEqual(summary["inserted"], 1)
        self.assertEqual(core.total("input_tokens"), 5000 + 300)
        self.assertIn("hermes:default:e1:%s:calls2" % KEY, core.rows)

    def test_db_identity_change_bumps_epoch_and_recounts_nothing_unchanged(self):
        core = FakeCore()
        self.run_h(core, src([hermes_row(2, 1000, 50)]))
        summary = self.run_h(core, src([hermes_row(3, 1100, 55)], ident=(9, 9)))
        info = summary["sources"][0]
        self.assertEqual((info["epoch_changed"]["reasons"], summary["inserted"]), (["db_identity_changed"], 1))
        self.assertIn("hermes:default:e1:%s:calls3" % KEY, core.rows)
        self.assertEqual(core.total("input_tokens"), 1100)

    def test_old_flat_counters_migrate_without_re_recording_history(self):
        core = FakeCore()
        old = hermes_row(5, 5000, 50)
        core.rows["hermes:%s:calls5" % KEY] = mapping.map_hermes_delta(old, None)
        self.state.write_text(json.dumps({"counters": {KEY: mapping.counters(old)}, "saved_at": "x"}))
        summary = self.run_h(core, src([old]))
        self.assertEqual((summary["state"], summary["inserted"], core.calls), ("legacy", 0, 0))
        self.assertEqual(self.saved()["sources"]["default"]["counters"][KEY]["api_call_count"], 5)
        self.run_h(core, src([hermes_row(7, 5400, 60)]))
        self.assertIn("hermes:%s:calls7" % KEY, core.rows)  # still the legacy id format
        self.assertEqual(core.total("input_tokens"), 5400)

    def test_dry_run_writes_nothing(self):
        core = FakeCore()
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main(["--source", "hermes"], env={}, client=core, identity=lambda p: (1, 1),
                            hermes_reader=lambda path: [hermes_row(2, 1000, 50)])
        self.assertEqual(code, 0)
        self.assertEqual(core.rows, {})
        self.assertFalse(self.state.exists())
        summary = json.loads(out.getvalue())
        self.assertEqual(summary["records"], 1)
        self.assertEqual(summary["sources"][0]["first_run"]["mode"], "import")

    def test_dry_run_reports_pending_without_sending(self):
        core = FakeCore(fail_on=1)
        with self.assertRaises(cli.CoreUnavailable):
            self.run_h(core, src([hermes_row(2, 1000, 50)]))
        summary = self.run_h(core, src([hermes_row(3, 1200, 60)]), write=False)
        self.assertEqual((summary["pending"]["records"], summary["records"], core.calls), (1, 1, 1))
        self.assertIsNotNone(self.saved()["pending"])


class CliSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "state.db").write_bytes(b"")
        (self.tmp / "alias.db").symlink_to(self.tmp / "state.db")
        (self.tmp / "school.db").write_bytes(b"")
        self.reads = []

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def main(self, *argv, core=None):
        def reader(path):
            self.reads.append(path)
            return [hermes_row(2, 1000, 50)]
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main(["--source", "hermes", "--write", "--state", str(self.tmp / "h.json")] + list(argv),
                            env={}, client=core, hermes_reader=reader)
        return code, json.loads(out.getvalue())

    def test_same_db_via_two_alias_paths_is_read_and_counted_once(self):
        core = FakeCore()
        code, summary = self.main("--hermes-db", "default=%s" % (self.tmp / "state.db"),
                                  "--hermes-db", "school=%s" % (self.tmp / "alias.db"), core=core)
        self.assertEqual(code, 0)
        self.assertEqual((len(self.reads), len(core.rows), len(summary["sources"])), (1, 1, 1))
        self.assertEqual(summary["sources"][0]["source_id"], "default")
        self.assertEqual(summary["sources"][0]["aliases_merged"], ["default", "school"])

    def test_unconfirmed_new_source_is_skipped_and_exit_is_nonzero(self):
        core = FakeCore()
        code, summary = self.main("--hermes-db", str(self.tmp / "state.db"),
                                  "--hermes-db", "school=%s" % (self.tmp / "school.db"), core=core)
        self.assertEqual(code, 1)
        self.assertEqual(len(core.rows), 1)
        self.assertIn("skipped", summary["sources"][1])
        code, summary = self.main("--hermes-db", str(self.tmp / "state.db"),
                                  "--hermes-db", "school=%s" % (self.tmp / "school.db"),
                                  "--first-run", "school=import", core=core)
        self.assertEqual((code, len(core.rows)), (0, 2))


class CoreSocketSmokeTest(unittest.TestCase):
    def test_cli_private_binding_reads_real_socket_and_denies_missing_or_revoked(self):
        from assisthub_core.server import CoreServer
        from core.tests.authority_fixture import client_for
        with tempfile.TemporaryDirectory(dir='/tmp') as scratch:
            root = Path(scratch)
            server = CoreServer(root/'core.db', root/'blobs', root/'core.sock')
            server.start()
            try:
                trusted = client_for(server)
                env = {'ASSISTHUB_CORE_SOCKET': str(root/'core.sock')}
                def invoke(reference, filename):
                    with redirect_stdout(io.StringIO()) as out:
                        code = cli.main(['--source', 'hermes', '--write', '--state', str(root/filename)],
                            env=env, binding_ref=reference, identity=lambda p: (1, 1),
                            hermes_reader=lambda path: [hermes_row(2, 1000, 50)])
                    return code, out.getvalue()
                code, output = invoke(trusted.binding_ref, 'accepted.json')
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(output)['inserted'], 1)
                server.tool_authority.revoke(trusted.binding_ref)
                for reference in (None, trusted.binding_ref):
                    with self.subTest(reference='missing' if reference is None else 'revoked'):
                        self.assertEqual(invoke(reference, 'denied.json')[0], 2)
                        self.assertFalse((root/'denied.json').exists())
            finally:
                server.stop()

    def test_bridge_into_core_is_visible_to_get_ai_cost(self):
        from assisthub_core import server as srv
        from core.tests.authority_fixture import client_for

        tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        server = srv.CoreServer(tmp / "core.db", tmp / "blobs", tmp / "core.sock")
        server.start()
        try:
            client = client_for(server)
            cli.run_pg([PG_ROW], client, True)
            cli.run_hermes([src([hermes_row(2, 1000, 50)])], client, tmp / "h.json", True)
            r = client.tool("get_ai_cost", {"since": "2026-01-01T00:00:00+00:00", "until": "2027-01-01T00:00:00+00:00",
                                            "group_by": "subsystem"})
            self.assertEqual(r["data"]["call_count"], 1 + 2)  # pg row + a hermes delta covering 2 calls
            self.assertGreater(r["data"]["estimated_cost_usd"], 0)
            self.assertEqual(sorted(g["key"] for g in r["data"]["groups"]), ["hermes", "legacy:canonical_extraction"])
        finally:
            server.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
