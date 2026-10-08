"""Staged mail reading: checkpoint recovery and explicit, bounded reanalysis.

Offline only: fake Gmail, a fake model that counts calls and a fake (or real, local)
Core. No network, credentials or private mail."""
import json
import os
import stat
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from adapters.google_sources import gmail, mail_processing, reanalyze, uni_mail, watch
from adapters.google_sources.llm import ModelError
from adapters.google_sources.tests.test_mail_safety import NOW, Api, Core, Model, item, keep, message
from adapters.gcal_projection.google import GoogleNotFound
from assisthub_core.core_protocol import CoreUnavailable
from assisthub_core.store import Store

TEXT = "Time: 3.15 pm - 5 pm"


class FlakyCore(Core):
    """Core that is down for ingest and/or usage until switched back on."""

    def __init__(self, store=None, ingest_down=False, usage_down=False):
        super().__init__(store)
        self.ingest_down, self.usage_down, self.ingest_calls = ingest_down, usage_down, 0

    def ingest(self, envelope):
        self.ingest_calls += 1
        if self.ingest_down:
            raise CoreUnavailable("offline fixture")
        return super().ingest(envelope)

    def record_usage(self, usage):
        if self.usage_down:
            raise CoreUnavailable("offline fixture")
        super().record_usage(usage)


class StagedBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def watcher(self, api, model, core=None, account="student@example.edu"):
        return watch.Watcher(api, core or Core(), watch.State(self.path / "state.json"), model,
                             now=lambda: NOW, account=account)

    def extract_calls(self, model):
        return sum(1 for _, _, subsystem in model.calls if subsystem == watch.SUBSYSTEM)

    def check_calls(self, model):
        return sum(1 for _, _, subsystem in model.calls if subsystem.endswith(":check"))

    def stage_files(self):
        root = self.path / mail_processing.DIR_NAME
        return sorted(p.name.split(".")[1] for p in root.glob("*.json")) if root.is_dir() else []


class StageRecoveryTest(StagedBase):
    def test_verification_failure_retries_only_verification(self):
        api, core = Api(message("m", TEXT)), Core()
        first = Model({"items": [item()]}, ModelError("offline failure"))
        self.assertEqual(self.watcher(api, first, core).read_university(["m"])["read_failed"], 1)
        self.assertEqual(self.stage_files(), ["extracted", "failed"])
        second = Model(keep([item()]))
        self.assertEqual(self.watcher(api, second, core).read_university(["m"])["read"], 1)
        self.assertEqual((self.extract_calls(second), self.check_calls(second)), (0, 1))
        self.assertEqual([u["subsystem"] for u in core.usage], ["mail-reader", "mail-reader:check"])
        self.assertEqual(self.stage_files(), ["core_written"])  # temporary stages and failure cleared

    def test_core_down_resends_only_the_write(self):
        api, model = Api(message("m", TEXT)), Model({"items": [item()]}, keep([item()]))
        core = FlakyCore(ingest_down=True)
        w = self.watcher(api, model, core)
        w.state.history_id = "1"
        self.assertEqual(w.read_university(["m"])["read"], 0)
        self.assertNotIn("m", w.state.read_ids)
        self.assertIn("m", watch.State(self.path / "state.json").pending_ids)
        self.assertEqual(len(model.calls), 2)
        core.ingest_down = False
        idle = Model()  # any model call would fail: no answers queued
        self.assertEqual(self.watcher(api, idle, core).read_university(["m"])["read"], 1)
        self.assertEqual(idle.calls, [])
        self.assertEqual(core.ingest_calls, 2)
        self.assertEqual(len(core.usage), 2)  # usage stays recorded once
        self.assertIn("m", watch.State(self.path / "state.json").read_ids)

    def test_usage_ledger_down_keeps_extraction_and_resends_usage(self):
        api, core = Api(message("m", TEXT)), FlakyCore(usage_down=True)
        first = Model({"items": [item()]})
        self.assertEqual(self.watcher(api, first, core).read_university(["m"])["read"], 0)
        self.assertEqual(self.extract_calls(first), 1)
        core.usage_down = False
        second = Model(keep([item()]))
        self.assertEqual(self.watcher(api, second, core).read_university(["m"])["read"], 1)
        self.assertEqual(self.extract_calls(second), 0)
        self.assertEqual([u["attempt_id"] for u in core.usage], ["fake-1", "fake-1"])  # extraction, then check

    def test_same_message_id_under_two_accounts_is_not_shared(self):
        api, core = Api(message("m", TEXT)), Core()
        a = Model({"items": [item()]}, ModelError("offline failure"))
        self.watcher(api, a, core, account="a@example.edu").read_university(["m"])
        b = Model({"items": [item()]}, keep([item()]))
        self.assertEqual(self.watcher(api, b, core, account="b@example.edu").read_university(["m"])["read"], 1)
        self.assertEqual(self.extract_calls(b), 1)  # a's saved extraction is not reused
        self.assertEqual(mail_processing.slot_of("A@example.edu", "t-m", "m"),
                         mail_processing.slot_of("a@example.edu", "t-m", "m"))
        self.assertNotEqual(mail_processing.slot_of("a@example.edu", "t-m", "m"),
                            mail_processing.slot_of("b@example.edu", "t-m", "m"))

    def test_restart_after_write_before_receipt_does_not_duplicate_core_event(self):
        store = Store(self.path / "core.db", self.path / "blobs")
        self.addCleanup(store.close)
        api, core = Api(message("m", TEXT)), Core(store)
        real_save = mail_processing.Checkpoints.save_stage

        def crash_on_receipt(self, key, stage, payload):
            if stage == "core_written":
                raise KeyboardInterrupt("simulated crash")
            return real_save(self, key, stage, payload)

        with patch.object(mail_processing.Checkpoints, "save_stage", crash_on_receipt):
            with self.assertRaises(KeyboardInterrupt):
                self.watcher(api, Model({"items": [item()]}, keep([item()])), core).read_university(["m"])
        idle = Model()
        self.assertEqual(self.watcher(api, idle, core).read_university(["m"])["read"], 1)
        self.assertEqual(idle.calls, [])
        rows = store.conn.execute("SELECT count(*) FROM source_events WHERE kind='email_extract'").fetchone()[0]
        self.assertEqual(rows, 1)
        statuses = [r[0] for r in store.conn.execute("SELECT status FROM receipts ORDER BY rowid")]
        self.assertEqual(statuses, ["accepted", "duplicate"])

    def test_receipt_without_read_mark_is_marked_without_model(self):
        api, core = Api(message("m", TEXT)), Core()
        self.watcher(api, Model({"items": [item()]}, keep([item()])), core).read_university(["m"])
        state = json.loads((self.path / "state.json").read_text())
        state["read_ids"], state["read_threads"] = [], {}
        (self.path / "state.json").write_text(json.dumps(state))
        idle = Model()
        self.assertEqual(self.watcher(api, idle, core).read_university(["m"])["read"], 1)
        self.assertEqual(idle.calls, [])
        self.assertEqual(len([e for e in core.envelopes if e["kind"] == "email_extract"]), 1)

    def test_context_change_does_not_reread_but_stale_extraction_is_redone(self):
        api, core = Api(message("done", TEXT), message("m", TEXT)), Core()
        w = self.watcher(api, Model({"items": [item()]}, keep([item()])), core)
        w.read_university(["done"])
        first = Model({"items": [item()]}, ModelError("offline failure"))
        self.watcher(api, first, core).read_university(["m"])
        changed = core.tool

        def new_context(name, args=None):
            if name == "get_context":
                return {"data": {"items": [{"summary": "Different situation now"}]}}
            return changed(name, args)

        core.tool = new_context
        second = Model({"items": [item()]}, keep([item()]))
        result = self.watcher(api, second, core).read_university(["done", "m"])
        self.assertEqual((result["read"], result["stale"]), (1, 1))
        self.assertEqual(self.extract_calls(second), 1)  # only m; "done" is not re-read
        self.assertIn("Different situation now", second.calls[0][1])
        self.assertIn("Different situation now", second.calls[1][1])

    def test_core_down_with_saved_stage_defers_instead_of_reextracting(self):
        api, core = Api(message("m", TEXT)), FlakyCore(ingest_down=True)
        self.watcher(api, Model({"items": [item()]}, keep([item()])), core).read_university(["m"])
        tool = core.tool

        def down(name, args=None):
            if name in ("get_context", "get_attendance"):
                raise CoreUnavailable("offline fixture")
            return tool(name, args)

        core.tool = down
        idle = Model()
        self.assertEqual(self.watcher(api, idle, core).read_university(["m"])["deferred"], 1)
        self.assertEqual(idle.calls, [])
        self.assertIn("verified", self.stage_files())

    def test_withdrawn_source_refuses_write(self):
        api, core = Api(message("m", TEXT)), Core()
        model = Model({"items": [item()]}, keep([item()]))
        original = api.fetch

        def deleted_after_model(url, query=None):
            if "/messages/m" in url and len(model.calls) == 2:
                raise GoogleNotFound(404, "not found")
            return original(url, query)

        api.fetch = deleted_after_model
        w = self.watcher(api, model, core)
        result = w.read_university(["m"])
        self.assertEqual((result["read"], result["withdrawn"]), (0, 1))
        self.assertFalse([e for e in core.envelopes if e["kind"] == "email_extract"])
        self.assertNotIn("m", w.state.pending_ids)
        self.assertNotIn("m", w.state.read_ids)
        self.assertEqual([f["reason"] for f in w.checkpoints.failed()], ["withdrawn"])
        self.assertEqual(self.stage_files(), ["failed"])

    def test_spam_or_trash_labelled_university_mail_is_still_read(self):
        for label in ("SPAM", "TRASH"):
            with self.subTest(label=label):
                mid = "m-" + label
                api, core = Api(dict(message(mid, TEXT), labelIds=[label])), Core()
                model = Model({"items": [item()]}, keep([item()]))
                self.assertEqual(self.watcher(api, model, core).read_university([mid])["read"], 1)
                self.assertEqual(len([e for e in core.envelopes if e["kind"] == "email_extract"]), 1)

    def _unusable_check_while_core_down(self, api, core):
        class DownOnCheck(Model):
            def json_chat(inner, system, user, subsystem):
                if subsystem.endswith(":check"):
                    core.usage_down = True
                return Model.json_chat(inner, system, user, subsystem)

        first = DownOnCheck({"items": [item()]}, {"checks": []})
        self.assertEqual(self.watcher(api, first, core).read_university(["m"])["core_failed"], 1)
        self.assertEqual([u["attempt_id"] for u in core.usage], ["fake-1"])
        core.usage_down = False

    def test_unusable_check_usage_is_kept_while_core_down_and_resent(self):
        api, core = Api(message("m", TEXT)), FlakyCore()
        self._unusable_check_while_core_down(api, core)
        second = Model(keep([item()]))
        self.assertEqual(self.watcher(api, second, core).read_university(["m"])["read"], 1)
        self.assertEqual(self.extract_calls(second), 0)
        self.assertEqual([(u["attempt_id"], u["subsystem"]) for u in core.usage],
                         [("fake-1", "mail-reader"), ("fake-2", "mail-reader:check"),
                          ("fake-1", "mail-reader:check")])

    def test_pending_usage_is_resent_before_a_stale_stage_is_discarded(self):
        api, core = Api(message("m", TEXT)), FlakyCore()
        self._unusable_check_while_core_down(api, core)
        tool = core.tool

        def new_context(name, args=None):
            if name == "get_context":
                return {"data": {"items": [{"summary": "Different situation now"}]}}
            return tool(name, args)

        core.tool = new_context
        second = Model({"items": [item()]}, keep([item()]))
        self.assertEqual(self.watcher(api, second, core).read_university(["m"])["stale"], 1)
        # old extraction, its unusable check (kept while Core was down), new extraction, new check
        self.assertEqual([u["subsystem"] for u in core.usage],
                         ["mail-reader", "mail-reader:check", "mail-reader", "mail-reader:check"])

    def test_cancelled_run_refuses_write(self):
        api, core = Api(message("m", TEXT)), Core()
        w = self.watcher(api, None, core)

        class CancelAfterCheck(Model):
            def json_chat(inner, system, user, subsystem):
                answer = Model.json_chat(inner, system, user, subsystem)
                if subsystem.endswith(":check"):
                    w.cancelled.set()
                return answer

        w.model = CancelAfterCheck({"items": [item()]}, keep([item()]))
        result = w.read_university(["m"])
        self.assertEqual((result["read"], result["cancelled"]), (0, 1))
        self.assertFalse([e for e in core.envelopes if e["kind"] == "email_extract"])
        self.assertIn("m", w.state.pending_ids)  # an interrupted pass is resumed, not dropped
        resumed = Model()
        self.assertEqual(self.watcher(api, resumed, core).read_university(["m"])["read"], 1)
        self.assertEqual(resumed.calls, [])

    def test_repeated_model_failure_is_parked_and_listed(self):
        api = Api(message("m", TEXT))
        w = self.watcher(api, Model(*[ModelError("offline failure")] * watch.MAX_ATTEMPTS))
        for attempt in range(watch.MAX_ATTEMPTS):
            result = w.read_university(["m"])
        self.assertEqual(result["parked"], 1)
        self.assertNotIn("m", w.state.pending_ids)
        self.assertNotIn("m", w.state.read_ids)
        failed = w.checkpoints.failed()
        self.assertEqual([(f["message_id"], f["attempts"], f["parked"]) for f in failed],
                         [("m", watch.MAX_ATTEMPTS, True)])
        self.assertEqual(w.read_university(["m"])["read_failed"], 0)  # not retried forever via pending

    def test_stage_files_are_private_and_atomic_api(self):
        root = self.path / "private"
        cp = mail_processing.Checkpoints(root)
        key = mail_processing.stage_key(mail_processing.slot_of("a", "t", "m"), "extracted", rule_version="x")
        self.assertIsNone(cp.load_stage(key))
        cp.save_stage(key, "extracted", {"items": []})
        self.assertEqual(cp.load_stage(key)["payload"], {"items": []})
        self.assertEqual(stat.S_IMODE(os.stat(root).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(root / (key + ".json")).st_mode), 0o600)
        self.assertEqual([p.name for p in root.iterdir() if p.name.endswith(".tmp")], [])
        for bad in ("../x", "a.extracted.b", key.replace("extracted", "verified") + "/"):
            with self.assertRaises(ValueError):
                cp.load_stage(bad)
        with self.assertRaises(ValueError):
            cp.save_stage(key, "verified", {})
        with patch.dict(os.environ, {"ASSISTHUB_MAIL_STATE": str(self.path / "env" / "state.json")}):
            mail_processing.save_stage(key, "extracted", {"n": 1})
            self.assertEqual(mail_processing.load_stage(key)["payload"], {"n": 1})
            self.assertTrue((self.path / "env" / "mail-stages" / (key + ".json")).exists())

    def test_saved_stages_hold_no_mail_body_or_headers(self):
        body = "SECRET-BODY-LINE\n" + TEXT
        api = Api(message("m", body, subject="SECRET-SUBJECT", sender="Secret Sender <s@monash.edu>"))
        evidence = item()
        self.watcher(api, Model({"items": [evidence]}, ModelError("offline failure"))).read_university(["m"])
        saved = "".join(p.read_text() for p in (self.path / mail_processing.DIR_NAME).glob("*.json"))
        for secret in ("SECRET-BODY-LINE", "SECRET-SUBJECT", "Secret Sender", "student@example.edu"):
            self.assertNotIn(secret, saved)

    def test_backfill_still_skips_read_mail(self):
        api, model = Api(message("m", TEXT)), Model({"items": [item()]}, keep([item()]))
        w = self.watcher(api, model)
        self.assertEqual(w.backfill(since="2026-09-23")["read"], 1)
        self.assertEqual(w.backfill(since="2026-09-23")["read"], 0)
        self.assertEqual(len(model.calls), 2)


class ReanalyzeTest(StagedBase):
    def setUp(self):
        super().setUp()
        self.api = Api(message("a", TEXT, received="2026-09-25T08:00:00+08:00"),
                       message("b", TEXT, received="2026-09-26T08:00:00+08:00"),
                       message("shop", TEXT, sender="Shop <deals@shop.example>"))
        self.core = Core()
        fetch = self.api.fetch

        def fetch_or_404(url, query=None):
            if "/messages/" in url and url.rsplit("/", 1)[1] not in self.api.messages:
                raise GoogleNotFound(404, "not found")
            return fetch(url, query)

        self.api.fetch = fetch_or_404
        w = self.watcher(self.api, Model({"items": [item()]}, keep([item()]), {"items": [item()]}, keep([item()])),
                         self.core)
        self.assertEqual(w.read_university(["a", "b", "shop"])["read"], 2)

    def run_cli(self, *argv, model=None):
        args = reanalyze.parse_args(list(argv))
        return reanalyze.run(args, self.api, self.core, model, self.path / "state.json",
                             account="student@example.edu", now=lambda: NOW)

    def snapshot(self):
        root = self.path / mail_processing.DIR_NAME
        return ((self.path / "state.json").read_bytes(),
                sorted((p.name, p.read_bytes()) for p in root.iterdir()))

    def test_preview_makes_no_model_call_and_no_write(self):
        before, envelopes = self.snapshot(), len(self.core.envelopes)
        with patch.object(uni_mail, "RULE_VERSION", "pipeline-next"):
            out = self.run_cli("--since", "2026-09-23", "--rule-version", "pipeline-next",
                               "--reason", "rule change", "--limit", "5")
        self.assertEqual((out["mode"], out["candidates"], out["selected"]), ("preview", 2, ["a", "b"]))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.core.envelopes), envelopes)
        self.assertNotIn("result", out)

    def test_current_rule_version_has_nothing_to_redo(self):
        out = self.run_cli("--since", "2026-09-23", "--rule-version", uni_mail.RULE_VERSION,
                           "--reason", "check", "--limit", "5")
        self.assertEqual((out["candidates"], out["already_current"]), (0, 2))

    def test_apply_reanalyses_exactly_the_selected_ids_under_the_new_rule(self):
        state_before = (self.path / "state.json").read_bytes()
        model = Model({"items": [item("Corrected")]}, keep([item("Corrected")]))
        with patch.object(uni_mail, "RULE_VERSION", "pipeline-next"):
            out = self.run_cli("--message-id", "b", "--rule-version", "pipeline-next",
                               "--reason", "audience rule fix", "--limit", "1", "--apply", model=model)
            self.assertEqual(out["selected"], ["b"])
            self.assertEqual(out["result"]["read"], 1)
            again = self.run_cli("--since", "2026-09-23", "--rule-version", "pipeline-next",
                                 "--reason", "audience rule fix", "--limit", "5")
        self.assertEqual(len(model.calls), 2)
        latest = [e for e in self.core.envelopes if e["kind"] == "email_extract"][-1]
        self.assertEqual((latest["source_event_id"], latest["payload"]["items"][0]["title"]),
                         (gmail.source_identity("b", "email_extract", account_ref="student@example.edu"), "Corrected"))
        self.assertEqual((again["selected"], again["already_current"]), (["a"], 1))  # "a" untouched
        self.assertEqual((self.path / "state.json").read_bytes(), state_before)  # read state never rewritten
        self.assertEqual(self.core.tools[-2:], ["sync_email_items", "plan_schedule"])

    def test_limit_bounds_the_apply_set(self):
        model = Model({"items": []})
        with patch.object(uni_mail, "RULE_VERSION", "pipeline-next"):
            out = self.run_cli("--since", "2026-09-23", "--rule-version", "pipeline-next",
                               "--reason", "rule change", "--limit", "1", "--apply", model=model)
        self.assertEqual((out["candidates"], out["selected"], out["result"]["read"]), (2, ["a"], 1))
        self.assertEqual(len(model.calls), 1)

    def test_non_university_or_unknown_ids_are_not_selected(self):
        with patch.object(uni_mail, "RULE_VERSION", "pipeline-next"):
            out = self.run_cli("--message-id", "shop", "--message-id", "missing", "--rule-version",
                               "pipeline-next", "--reason", "x", "--limit", "5")
        self.assertEqual((out["selected"], out["excluded"], out["not_found"]), ([], 1, ["missing"]))

    def test_apply_refuses_a_rule_version_this_code_does_not_implement(self):
        model = Model()
        out = self.run_cli("--message-id", "a", "--rule-version", "pipeline-future", "--reason", "x",
                           "--limit", "1", "--apply", model=model)
        self.assertEqual(out["error"], "rule_version_not_current")
        self.assertEqual(model.calls, [])

    def test_arguments_are_required_and_bounded(self):
        base = ["--rule-version", "v", "--reason", "r"]
        for argv in (base + ["--limit", "1"],  # no scope
                     ["--since", "2026-09-23", "--reason", "r", "--limit", "1"],
                     ["--since", "2026-09-23", "--rule-version", "v", "--limit", "1"],
                     ["--since", "2026-09-23"] + base,
                     ["--since", "2026-09-23", "--limit", "0"] + base,
                     ["--since", "2026-9-23", "--limit", "1"] + base,
                     ["--since", "2026-09-23", "--rule-version", "v", "--reason", " ", "--limit", "1"]):
            with self.subTest(argv=argv), patch("sys.stderr"), self.assertRaises(SystemExit):
                reanalyze.parse_args(argv)

    def test_backfill_after_reanalysis_still_skips(self):
        model = Model()
        self.assertEqual(self.watcher(self.api, model, self.core).backfill(since="2026-09-23")["read"], 0)
        self.assertEqual(model.calls, [])


if __name__ == "__main__":
    unittest.main()

class AdminStageRecoveryTest(StagedBase):
    """Real authorized Case/source rows; TEST-ONLY absent shared read/host routing.

    Admin effect transport is a recorder, NOT an integrated admin evaluator.
    """
    def setUp(self):
        super().setUp()
        from assisthub_core import cases,context
        from datetime import datetime,timezone
        self.now=datetime(2026,10,8,tzinfo=timezone.utc)
        self.store=Store(self.path/'core.db',self.path/'blobs');self.addCleanup(self.store.close)
        with patch.dict(context.COMMANDS,cases.COMMANDS):
            self.case=self.store.command('record_case',{'kind':'admin','subject':'Visa application','lifecycle':'open','outcome':None,
                'request_key':'case'},self.now)['case']
        self.pack={'checkpoint_dir':str(self.path/'student-stages'),'school_grants':{},'deadline_bindings':[],
          'admin_grants':{'admin':{'owner_ref':'legacy','scope':'shared','operations':['read_admin_case','decide_admin_case',
                       'set_admin_phase','request_admin_supplement','close_admin_case'],'mail_account_ref':'student@example.edu'}}}
        self.text='Visa application has been granted.'

    def admin_model(self,**changes):
        from adapters.google_sources.tests.test_semantic_mail import admin_response
        raw=admin_response({'case_id':self.case['case_id'],'phase':'decided','outcome':'granted'},
             {'phase':self.text,'outcome':self.text},event='decision',**changes)
        return Model(raw)

    def admin_core(self):
        from assisthub_core import cases,case_persistence,context
        outer=self
        class HostRecorder(Core):
            # Explicit component bridge. Production registry/student_admin absent.
            down=False;ambiguous=False;read_calls=0
            def tool(inner,name,args=None):
                if name=='get_cases':return {'status':'ok','data':{'items':cases.get_cases(outer.store.conn,owner_ref='legacy',scope='shared')}}
                return super().tool(name,args)
            def service(inner,domain,operation,args,*,scope):
                outer.assertEqual((domain,scope),('student_admin','admin'))
                if operation=='read_admin_case':
                    inner.read_calls+=1
                    case=case_persistence.load_case(outer.store.conn,args['case_id'],owner_ref='legacy',scope='shared')
                    phase=next((row for row in context.get_context(outer.store.conn,owner_ref='legacy',scope='shared')
                                if row['subject_key']=='case:'+args['case_id']+':admin_phase'),None)
                    return {'case':case,'phase_context':phase,'steps':[]}
                inner.applies.append((operation,args.copy()))
                if inner.down:raise CoreUnavailable('transport offline')
                if inner.ambiguous:
                    inner.ambiguous=False
                    # An ambiguous-response recorder proves retry identity only.
                    raise CoreUnavailable('effect may have happened; response lost')
                return {'applied':False,'reason':'admin_runtime_unwired'}
        core=HostRecorder(self.store);core.applies=[];return core

    def admin_watcher(self,core,model,**changes):
        api=Api(message('m',self.text,subject='Visa application',received=self.now.isoformat()))
        return watch.Watcher(api,core,watch.State(self.path/'state.json'),model,now=lambda:self.now,
          account='student@example.edu',semantic_core=core,student_pack=self.pack,admin_selector='admin',**changes)

    def test_single_final_envelope_real_case_fact_and_unwired_effect_is_visible(self):
        core=self.admin_core();model=self.admin_model()
        result=self.admin_watcher(core,model).read_university(['m'])
        envs=[env for env in core.envelopes if env['kind']=='email_semantic']
        self.assertEqual(len(envs),1)
        self.assertEqual(envs[0]['payload']['admin_observation'],{'case_id':self.case['case_id'],'phase':'decided','outcome':'granted'})
        self.assertTrue(result['review']);self.assertEqual(result['review'][0]['reason'],'admin_runtime_unwired')
        self.assertEqual(core.applies[0][0],'decide_admin_case')
        self.assertEqual(set(core.applies[0][1]),{'case_id','expected_case_version','expected_phase_version','receipt_id','outcome'})
        self.assertIsNone(self.store.conn.execute('SELECT outcome FROM cases WHERE case_id=?',(self.case['case_id'],)).fetchone()[0])
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM source_events WHERE kind='email_semantic'").fetchone()[0],1)
        self.assertEqual(len(model.calls),1)

    def test_core_ingest_outage_retains_model_fact_and_original_envelope(self):
        core=self.admin_core();normal=core.ingest
        core.ingest=lambda env:(_ for _ in ()).throw(CoreUnavailable('offline'))
        self.assertEqual(self.admin_watcher(core,self.admin_model()).read_university(['m'])['core_failed'],1)
        core.ingest=normal;idle=Model()
        result=self.admin_watcher(core,idle).read_university(['m'])
        self.assertEqual(idle.calls,[]);self.assertTrue(result['review']);self.assertEqual(len(core.usage),1)
        self.assertEqual(len(core.envelopes),1)

    def test_ambiguous_effect_retry_never_refreshes_key_CAS_or_original_proposal(self):
        from assisthub_core import cases,context
        core=self.admin_core();core.ambiguous=True
        first=self.admin_watcher(core,self.admin_model()).read_university(['m'])
        self.assertEqual(first['core_failed'],1)
        saved_args=core.applies[0][1].copy()
        before=list(Path(self.pack['checkpoint_dir']).glob('*.verified.*.json'))
        checkpoint=json.loads(before[0].read_text())['payload'];original_key=checkpoint['request_key']
        with patch.dict(context.COMMANDS,cases.COMMANDS):
            self.store.command('update_case',{'case_id':self.case['case_id'],'expected_version':1,'request_key':'user',
                'outcome':'rejected'},self.now)
        idle=Model();self.admin_watcher(core,idle).read_university(['m'])
        self.assertEqual(idle.calls,[]);self.assertEqual(core.applies[1][1],saved_args);self.assertEqual(core.read_calls,1)
        after=json.loads(before[0].read_text())['payload'];self.assertEqual(after['request_key'],original_key)
        self.assertEqual(len(core.envelopes),1)

    def test_partial_body_review_does_not_submit_admin_effect(self):
        core=self.admin_core();self.text='Visa application result is attached.'
        result=self.admin_watcher(core,self.admin_model()).read_university(['m'])
        self.assertTrue(result['review']);self.assertEqual(core.applies,[])
        self.assertNotIn('admin_observation',core.envelopes[0]['payload'])

    def test_missing_real_case_surface_is_not_silent_fake_success(self):
        from assisthub_core.core_protocol import CoreError
        core=self.admin_core();previous=core.tool
        def absent(name,args=None):
            if name=='get_cases':raise CoreError('UNKNOWN_OP','get_cases not wired')
            return previous(name,args)
        core.tool=absent;model=Model()
        result=self.admin_watcher(core,model).read_university(['m'])
        self.assertEqual(result['core_failed'],1);self.assertEqual(model.calls,[]);self.assertEqual(core.envelopes,[])

    def test_original_admin_proposal_uses_explicit_student_checkpoint_directory(self):
        core=self.admin_core();core.down=True
        self.admin_watcher(core,self.admin_model()).read_university(['m'])
        self.assertEqual(len(list(Path(self.pack['checkpoint_dir']).glob('*.verified.*.json'))),1)
        self.assertEqual(list((self.path/mail_processing.DIR_NAME).glob('*.verified.*.json')),[])

    def test_admin_checkpoint_directory_must_be_distinct_from_mail(self):
        from assisthub_core.contracts import ContractError
        self.pack['checkpoint_dir']=str(self.path/mail_processing.DIR_NAME)
        with self.assertRaises(ContractError):self.admin_watcher(self.admin_core(),Model())


class StudentRuntimeEntrypointTest(unittest.TestCase):
    """S4 CLI/constructor evidence only; all provider/model/IPC calls are synthetic."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # macOS /var and /tmp aliases are symlinks; the frozen loader rejects traversal.
        self.root = Path(self.tmp.name).resolve()
        self.config = self.root / 'runtime.json'
        self.pack = {'checkpoint_dir': str(self.root / 'student-stages'),
                     'admin_grants': {'admin': {'owner_ref': 'legacy', 'scope': 'shared',
                         'operations': ['read_admin_case', 'decide_admin_case'],
                         'mail_account_ref': ' Student@Example.edu '}}}
        self.env = {'ASSISTHUB_CORE_SOCKET': str(self.root / 'core.sock'),
                    'ASSISTHUB_CORE_HOST_SOCKET': str(self.root / 'host.sock'),
                    'ASSISTHUB_MAIL_STATE': str(self.root / 'state.json')}
        self.write_config()

    def write_config(self, document=None):
        document = {'student_pack': self.pack} if document is None else document
        self.config.write_text(json.dumps(document), encoding='utf-8')
        self.config.chmod(0o600)

    def args(self):
        return ['--once', '--semantic-mail', '--student-runtime-config', str(self.config),
                '--admin-selector', 'admin', '--backfill-days', '1']

    def invoke(self, args=None, profile=None, profile_error=None, env=None):
        from unittest.mock import Mock
        self.events, self.constructed = [], []
        outer, original = self, watch.Watcher

        class SyntheticWatcher(original):
            def __init__(inner, *values, **kwargs):
                outer.events.append('constructor')
                super().__init__(*values, **kwargs)
                outer.constructed.append(inner)

            def backfill(inner, *values, **kwargs):
                outer.events.append('backfill')
                return {'synthetic': True}

            def tick(inner):
                outer.events.append('tick')
                return {'synthetic': True}

        def fetch(url):
            self.events.append('profile')
            self.assertEqual(url, gmail.API + '/profile')
            if profile_error:
                raise profile_error
            return {'emailAddress': ' STUDENT@example.edu '} if profile is None else profile

        api = Mock()
        api.fetch.side_effect = fetch
        ordinary, host, model = Mock(), Mock(), Mock()
        self.boundaries = {'credentials': Mock(return_value=object()),
                           'api': Mock(return_value=api),
                           'core': Mock(side_effect=[ordinary, host]),
                           'model': Mock(side_effect=lambda: self.events.append('model') or model),
                           'state': Mock(wraps=watch.State),
                           'watcher': Mock(wraps=SyntheticWatcher)}
        self.api, self.ordinary, self.host, self.model = api, ordinary, host, model
        self.output = StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, self.env if env is None else env, clear=True))
            for attribute, boundary in [('_credentials', 'credentials'), ('GoogleApi', 'api'),
                    ('CoreClient', 'core'), ('DeepSeek', 'model'), ('State', 'state'), ('Watcher', 'watcher')]:
                stack.enter_context(patch.object(watch, attribute, self.boundaries[boundary]))
            stack.enter_context(redirect_stdout(self.output))
            stack.enter_context(redirect_stderr(self.output))
            return watch.main(self.args() if args is None else args)

    def assert_no_processing(self, before_credentials=False):
        for key in ('core', 'model', 'state', 'watcher'):
            self.boundaries[key].assert_not_called()
        if before_credentials:
            self.boundaries['credentials'].assert_not_called()
            self.boundaries['api'].assert_not_called()
        self.ordinary.assert_not_called()
        self.host.assert_not_called()
        self.assertEqual(self.ordinary.method_calls, [])
        self.assertEqual(self.host.method_calls, [])
        self.assertFalse((self.root / 'state.json').exists())
        self.assertFalse((self.root / 'student-stages').exists())

    def test_loader_extracts_only_student_pack_without_dereferencing_other_fields(self):
        self.write_config({'student_pack': self.pack, 'provider_env_file': '/not-opened/provider',
                           'core_turn_key_file': '/not-opened/key', 'credentials': 'PRIVATE_SENTINEL'})
        loaded = watch.load_student_runtime(str(self.config), 'admin')
        self.assertEqual(set(loaded), {'checkpoint_dir', 'school_grants', 'admin_grants', 'deadline_bindings'})
        self.assertEqual(loaded['admin_grants']['admin']['mail_account_ref'], 'student@example.edu')
        self.assertEqual(loaded['school_grants'], {})
        self.assertEqual(self.invoke(), 0)
        self.assertNotIn('PRIVATE_SENTINEL', self.output.getvalue())
        self.assertNotIn('/not-opened/', self.output.getvalue())
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)

    def test_actual_cli_loader_constructor_positive_and_profile_precedes_model(self):
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.events, ['profile', 'model', 'constructor', 'backfill', 'tick'])
        constructed, = self.constructed
        self.assertEqual(constructed.account, 'student@example.edu')
        self.assertEqual(constructed.admin_selector, 'admin')
        self.assertEqual(constructed.student_pack, watch.load_student_runtime(str(self.config), 'admin'))
        self.assertIs(constructed.core, self.ordinary)
        self.assertIs(constructed.semantic_core, self.host)
        self.assertIs(constructed.model, self.model)
        self.assertEqual([call.args[0] for call in self.boundaries['core'].call_args_list],
                         [self.env['ASSISTHUB_CORE_SOCKET'], self.env['ASSISTHUB_CORE_HOST_SOCKET']])
        self.assertEqual(self.api.fetch.call_count, 1)
        self.assertEqual(self.ordinary.method_calls, [])
        self.assertEqual(self.host.method_calls, [])
        self.assertFalse((self.root / 'state.json').exists())

    def test_no_new_options_preserves_lazy_ordinary_entrypoint(self):
        for semantic in (False, True):
            with self.subTest(semantic=semantic):
                self.assertEqual(self.invoke(['--once'] + (['--semantic-mail'] if semantic else [])), 0)
                self.assertEqual(self.events, ['model', 'constructor', 'tick'])
                constructed, = self.constructed
                self.assertTrue(callable(constructed.account))
                self.assertIsNone(constructed.admin_selector)
                self.assertIs(constructed.semantic_core, self.host if semantic else None)
                self.api.fetch.assert_not_called()
                self.assertEqual(self.boundaries['core'].call_count, 2 if semantic else 1)

    def test_static_refusals_precede_all_credentials_and_effects(self):
        configurations = [
            (['--once', '--student-runtime-config', str(self.config)], self.env),
            (['--once', '--admin-selector', 'admin'], self.env),
            (['--once', '--student-runtime-config', str(self.config), '--admin-selector', 'admin'], self.env),
            (self.args()[:-3] + ['', '--backfill-days', '1'], self.env),
            (self.args(), {**self.env, 'ASSISTHUB_CORE_HOST_SOCKET': ''}),
            (self.args(), {**self.env, 'ASSISTHUB_CORE_HOST_SOCKET': '   '}),
            (self.args(), {**self.env, 'ASSISTHUB_CORE_HOST_SOCKET': self.env['ASSISTHUB_CORE_SOCKET']}),
            (self.args(), {**self.env, 'ASSISTHUB_CORE_HOST_SOCKET': str(self.root) + '/./core.sock'}),
            (self.args() + ['--semantic-selector', ' '], self.env),
        ]
        for args, env in configurations:
            with self.subTest(args=args, env=env):
                self.assertEqual(self.invoke(args, env=env), 2)
                self.assert_no_processing(before_credentials=True)

    def test_missing_invalid_grants_and_operations_fail_before_credentials(self):
        documents = [[], {}, {'student_pack': None}, {'student_pack': {}},
                     {'student_pack': {'checkpoint_dir': self.pack['checkpoint_dir']}},
                     {'student_pack': {**self.pack, 'unexpected': 'PRIVATE_SENTINEL'}}]
        for ops in ([], ['decide_admin_case'], ['read_admin_case', 'unknown'], ['read_admin_case'] * 2):
            documents.append({'student_pack': {**self.pack, 'admin_grants': {'admin':
                {**self.pack['admin_grants']['admin'], 'operations': ops}}}})
        documents.append({'student_pack': {**self.pack, 'checkpoint_dir': str(self.root / mail_processing.DIR_NAME)}})
        for document in documents:
            with self.subTest(document=document):
                self.write_config(document)
                self.assertEqual(self.invoke(), 2)
                self.assert_no_processing(before_credentials=True)
                self.assertNotIn('PRIVATE_SENTINEL', self.output.getvalue())
        self.write_config()
        args = self.args()
        args[args.index('admin')] = 'missing'
        self.assertEqual(self.invoke(args), 2)
        self.assert_no_processing(before_credentials=True)

    def test_mailbox_mismatch_absent_and_profile_errors_precede_model_and_effects(self):
        from adapters.gcal_projection.google import GoogleUnknown
        profiles = [{'emailAddress': 'other@example.edu'}, {}, {'emailAddress': ' '},
                    {'emailAddress': ['student@example.edu']}, []]
        for profile in profiles:
            with self.subTest(profile=profile):
                self.assertEqual(self.invoke(profile=profile), 2)
                self.assertEqual(self.events, ['profile'])
                self.assert_no_processing()
                self.assertNotIn('other@example.edu', self.output.getvalue())
        for error in (GoogleUnknown('PRIVATE_SENTINEL'), OSError('PRIVATE_SENTINEL')):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(self.invoke(profile_error=error), 2)
                self.assert_no_processing()
                self.assertNotIn('PRIVATE_SENTINEL', self.output.getvalue())

    def test_loader_rejects_unsafe_files_before_read(self):
        from assisthub_core.contracts import ContractError
        parent_link = self.root / 'parent-link'
        parent_link.symlink_to(self.root, target_is_directory=True)
        link = self.root / 'link.json'
        link.symlink_to(self.config)
        fifo = self.root / 'fifo'
        os.mkfifo(fifo, 0o600)
        paths = [str(self.root / 'missing'), str(self.root), str(link),
                 str(parent_link / self.config.name), str(fifo), 'relative.json']
        for path in paths:
            with self.subTest(path=path), patch.object(watch.os, 'read') as read:
                with self.assertRaises(ContractError):
                    watch.load_student_runtime(path, 'admin')
                read.assert_not_called()
        self.config.chmod(0o640)
        with patch.object(watch.os, 'read') as read:
            with self.assertRaises(ContractError):
                watch.load_student_runtime(str(self.config), 'admin')
            read.assert_not_called()

    def test_missing_unreadable_unsafe_cli_config_is_bounded_unconfigured(self):
        real_open = os.open
        def denied(path, flags, *args, **kwargs):
            if str(path) == self.config.name:
                raise PermissionError('PRIVATE_SENTINEL')
            return real_open(path, flags, *args, **kwargs)
        with patch.object(watch.os, 'open', side_effect=denied):
            self.assertEqual(self.invoke(), 2)
        self.assert_no_processing(before_credentials=True)
        self.assertNotIn('PRIVATE_SENTINEL', self.output.getvalue())
        self.config.unlink()
        self.assertEqual(self.invoke(), 2)
        self.assert_no_processing(before_credentials=True)
        self.write_config()
        self.config.chmod(0o644)
        self.assertEqual(self.invoke(), 2)
        self.assert_no_processing(before_credentials=True)

    def test_loader_size_bound_including_growth_after_stat_and_invalid_json(self):
        from assisthub_core.contracts import ContractError
        self.config.write_bytes(b'x' * (65536 + 1))
        with patch.object(watch.os, 'read') as read:
            with self.assertRaises(ContractError):
                watch.load_student_runtime(str(self.config), 'admin')
            read.assert_not_called()
        self.write_config()
        with patch.object(watch.os, 'read', return_value=b'x' * 65537):
            with self.assertRaises(ContractError):
                watch.load_student_runtime(str(self.config), 'admin')
        self.config.write_bytes(b'{invalid PRIVATE_SENTINEL')
        self.assertEqual(self.invoke(), 2)
        self.assert_no_processing(before_credentials=True)
        self.assertNotIn('PRIVATE_SENTINEL', self.output.getvalue())

    def test_descriptor_owner_check_before_read_and_root_owned_file_is_accepted(self):
        from assisthub_core.contracts import ContractError
        real_fstat, real_close = os.fstat, os.close
        opened = []
        def descriptor_with_owner(owner):
            def inspect(fd):
                opened.append(fd)
                fields = list(real_fstat(fd))
                fields[4] = owner
                return os.stat_result(fields)
            return inspect
        with patch.object(watch.os, 'fstat', side_effect=descriptor_with_owner(os.geteuid() + 1)), \
                patch.object(watch.os, 'read') as read, \
                patch.object(watch.os, 'close', wraps=real_close) as close:
            with self.assertRaises(ContractError):
                watch.load_student_runtime(str(self.config), 'admin')
            read.assert_not_called()
            self.assertIn(opened[-1], [call.args[0] for call in close.call_args_list])
        with patch.object(watch.os, 'fstat', side_effect=descriptor_with_owner(0)):
            loaded = watch.load_student_runtime(str(self.config), 'admin')
        self.assertEqual(loaded['admin_grants']['admin']['mail_account_ref'], 'student@example.edu')

    def test_exact_size_limit_and_short_reads_preserve_valid_config(self):
        content = self.config.read_bytes()
        self.config.write_bytes(content + b' ' * (65536 - len(content)))
        loaded = watch.load_student_runtime(str(self.config), 'admin')
        self.assertEqual(loaded['admin_grants']['admin']['mail_account_ref'], 'student@example.edu')
        self.write_config()
        real_read = os.read
        with patch.object(watch.os, 'read', side_effect=lambda fd, size: real_read(fd, min(size, 7))):
            self.assertEqual(watch.load_student_runtime(str(self.config), 'admin'), loaded)
