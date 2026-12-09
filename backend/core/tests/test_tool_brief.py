from core.tests.authority_fixture import trusted_tools
import json
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core.tools import registry
from assisthub_core.tools.brief import deadlines_section, get_brief, is_submitted

CORE_DIR = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)  # 08:00 in UTC+8, a Wednesday


def assignment(title, due_in_hours, status="No submissions have been made yet"):
    due = (NOW + timedelta(hours=due_in_hours)).isoformat() if due_in_hours is not None else None
    return ({"title": title, "course_external_id": "44347", "submission_status": status, "url": "u"}, due)


def overview(moodle="green", drain="green"):
    return c.make_tool_response("get_system_overview", "ok", NOW.isoformat(), data={
        "parent_color": "green", "sources": {"moodle": {"color": moodle, "reason_code": "ok"}},
        "engineering": {"drain": {"color": drain, "reason_code": "backlog", "summary": "37 queued"}},
        "tools": {}, "pending_counts": {}})


class DeadlinesTest(unittest.TestCase):
    def test_buckets(self):
        rows = [assignment("overdue", -30), assignment("too old", -24 * 9), assignment("soon", 30),
                assignment("later", 24 * 20), assignment("undated", None),
                assignment("done", 10, status="Submitted for grading"),
                assignment("draft", 20, status="Draft (not submitted)")]
        s = deadlines_section(rows, NOW)
        self.assertEqual([e["title"] for e in s["overdue"]], ["overdue"])
        self.assertEqual([e["title"] for e in s["due_soon"]], ["draft", "soon"])
        self.assertEqual((s["later_count"], s["undated_count"], s["status"]), (1, 1, "ok"))

    def test_submitted_wording(self):
        self.assertTrue(is_submitted("Submitted for grading"))
        for text in ("Draft (not submitted)", "No submissions have been made yet", None, ""):
            self.assertFalse(is_submitted(text))

    def test_stale_moodle_makes_section_unknown_not_empty(self):
        s = deadlines_section([assignment("later", 24 * 20)], NOW, moodle_color="red")
        self.assertEqual(s["status"], "unknown")
        self.assertEqual(deadlines_section([], NOW)["status"], "unknown")
        self.assertEqual(deadlines_section([assignment("later", 24 * 20)], NOW, "green")["status"], "empty")


class GetBriefTest(unittest.TestCase):
    def attendance(self):
        return c.make_tool_response("get_attendance", "ok", NOW.isoformat(), data={"week": 9, "courses": [
            {"course_code": "MKW1120", "state": "not_published", "attendance_code": None, "my_class": None,
             "needs_group_mapping": False, "class_date": None, "class_time": None},
            {"course_code": "MGW3681", "state": "code_verified", "attendance_code": "RQLZ2", "my_class": None,
             "needs_group_mapping": False, "class_date": "2026-09-23", "class_time": "10:00AM"}]})

    def test_sections_and_local_date(self):
        cost = c.make_tool_response("get_ai_cost", "ok", NOW.isoformat(), data={
            "since": "a", "until": "b", "group_by": None, "call_count": 3, "known_cost_usd": 0.01,
            "estimated_cost_usd": 0.002, "unknown_cost_calls": 1, "groups": None}, coverage_gaps=["1 of 3 unknown"])
        r = get_brief(NOW, [assignment("soon", 30)], self.attendance(), overview(drain="yellow"), cost)
        c.validate_tool_response(r)
        d = r["data"]
        self.assertEqual((d["date"], d["weekday"]), ("2026-09-23", "周三"))
        self.assertEqual(d["attendance"]["items"][0]["course_code"], "MGW3681")  # today's class first
        self.assertTrue(d["attendance"]["items"][0]["is_today"])
        self.assertEqual(d["schedule"]["status"], "unavailable")
        self.assertEqual(d["system"]["problems"][0]["name"], "drain")
        self.assertEqual((d["ai_cost"]["cost_usd"], d["ai_cost"]["unknown_cost_calls"]), (0.012, 1))
        self.assertEqual(r["status"], "unknown")  # calendar gap is always stated
        self.assertEqual(r["pending_count"], 1)

    def test_a_failed_input_only_marks_its_section(self):
        r = get_brief(NOW, None, None, None, None)
        c.validate_tool_response(r)
        for name in ("attendance", "deadlines", "system", "ai_cost"):
            self.assertEqual(r["data"][name]["status"], "unavailable")


class BriefThroughRegistryTest(unittest.TestCase):
    def test_brief_from_core_db(self):
        import tempfile
        from assisthub_core import store as st
        tmp = tempfile.TemporaryDirectory(prefix="d15-brief-")
        self.addCleanup(tmp.cleanup)
        writer = st.Store(Path(tmp.name) / "core.db", Path(tmp.name) / "blobs")
        self.addCleanup(writer.close)
        conn = writer.conn
        rows = [("moodle:1", 1, "old title", (NOW + timedelta(days=2)).isoformat(), "No submissions have been made yet"),
                ("moodle:1", 2, "A1", (NOW + timedelta(days=2)).isoformat(), "Submitted for grading"),
                ("moodle:2", 1, "A2", (NOW + timedelta(days=3)).isoformat(), "No submissions have been made yet")]
        for key, version, title, due, status in rows:
            payload = json.dumps({"title": title, "submission_status": status})
            conn.execute("INSERT INTO source_events (idempotency_key, version, source, source_event_id, kind, "
                         "content_hash, occurred_at, observed_at, ingested_at, payload_json) "
                         "VALUES (?, ?, 'moodle', ?, 'assignment', ?, ?, ?, ?, ?)",
                         (key, version, key[7:], "%s-%d" % (key, version), due, NOW.isoformat(), NOW.isoformat(), payload))
        conn.execute("INSERT INTO component_health VALUES ('moodle-full-sync','moodle','healthy','ok',NULL,?,?)",
                     (NOW.isoformat(), NOW.isoformat()))
        conn.commit()

        r = registry.call_tool("get_brief", {}, registry.ToolContext(
            reader=lambda: st.open_reader(writer.db_path), env={}, now=lambda: NOW, **trusted_tools()))
        c.validate_tool_response(r)
        # Latest observations are interpretation gaps, never raw-Moodle guesses.
        self.assertEqual(r["data"]["deadlines"]["due_soon"], [])
        pending = r["data"]["interpretation"]["pending"]
        self.assertEqual({(p["idempotency_key"], p["version"]) for p in pending},
                         {("moodle:1", 2), ("moodle:2", 1)})
        # no legacy API configured: attendance is 'unknown' (not migrated), never an empty week
        self.assertEqual(r["data"]["attendance"]["status"], "unknown")
        # an empty day on a ledger that has never recorded anything says nothing about spend
        self.assertEqual(r["data"]["ai_cost"]["status"], "unknown")
        self.assertIn("never recorded", " ".join(r["coverage_gaps"]))




class CanonicalBriefTest(unittest.TestCase):
    def setUp(self):
        from . import test_day_plans as fixture
        fixture.DayPlanAcceptanceTest.setUp(self)

    def tearDown(self):
        from . import test_day_plans as fixture
        fixture.DayPlanAcceptanceTest.tearDown(self)

    def seed_source(self):
        ref={'source':'gmail','idempotency_key':'gmail:synthetic','version':1,'content_hash':'sha256:'+'a'*64}
        self.store.conn.execute("INSERT INTO source_events (idempotency_key,version,source,source_event_id,kind,"
            "content_hash,observed_at,ingested_at,payload_json,last_confirmed_at) VALUES (?,?,?,'synthetic','email',?,?,?,?,?)",
            (ref['idempotency_key'],1,'gmail',ref['content_hash'],NOW.isoformat(),NOW.isoformat(),'{}',NOW.isoformat()))
        self.store.conn.execute("INSERT INTO component_health VALUES ('gmail-sync','gmail','healthy','ok',NULL,?,?)",(NOW.isoformat(),NOW.isoformat()))
        self.store.conn.commit()
        return ref

    def inputs(self, now=NOW, **binding):
        from assisthub_core.brief_revision import build_brief_inputs
        return build_brief_inputs(self.store.conn,now,**binding)

    def brief(self, inputs, now=NOW, last=None):
        return get_brief(now,[],None,overview(),None,task_groups={},waiting_groups={},
                         schedule={'from':now.isoformat()},canonical_inputs=inputs,last_notified_revision=last,
                         google_rows={'email':[], 'sent_thread':[], 'email_extract':[], 'file':[]})

    def test_revision_repeat_and_pending_gap_are_read_only(self):
        self.seed_source()
        from unittest.mock import patch
        before=list(self.store.conn.iterdump())
        changes=self.store.conn.total_changes
        with patch('assisthub_core.tools.brief.mail_section',side_effect=AssertionError('duplicate mail semantics')):
            first=self.brief(self.inputs())
            repeat=self.brief(self.inputs(NOW+timedelta(seconds=1)),NOW+timedelta(seconds=1),first['data']['revision'])
        self.assertEqual(first['data']['revision'],repeat['data']['revision'])
        self.assertFalse(repeat['data']['notification']['material_change'])
        self.assertTrue(first['data']['notification']['material_change'])
        self.assertEqual(first['data']['interpretation']['pending_count'],1)
        self.assertIn('pending interpretation',' '.join(first['coverage_gaps']))
        c.validate_tool_response(first)
        self.assertEqual(changes,self.store.conn.total_changes)
        self.assertEqual(before,list(self.store.conn.iterdump()))

    def test_receipt_exact_source_version_hash_and_scope_then_new_source_is_pending(self):
        ref=self.seed_source()
        def receipt(key,ref,scope='shared'):
            self.store.conn.execute("INSERT INTO interpretation_receipts VALUES (?,?,?,?,?,'legacy',?,?)",
                (key,'b'*64,json.dumps([ref]),'[{}]',NOW.isoformat(),scope,'{"applied":true}'))
            self.store.conn.commit()
        receipt('wrong-scope',ref,'private')
        self.assertEqual(len(self.inputs()['pending_interpretations']),1)
        receipt('wrong-hash',dict(ref,content_hash='sha256:'+'c'*64))
        self.assertEqual(len(self.inputs()['pending_interpretations']),1)
        receipt('correct',ref)
        self.assertEqual(self.inputs()['pending_interpretations'],[])
        self.store.conn.execute('UPDATE source_events SET version=2,content_hash=?',('sha256:'+'d'*64,))
        self.store.conn.commit()
        self.assertEqual(len(self.inputs()['pending_interpretations']),1)

    def test_stale_source_changes_revision_and_business_write_changes_revision(self):
        self.seed_source()
        first=self.brief(self.inputs())
        later=NOW+timedelta(minutes=4)
        stale=self.brief(self.inputs(later),later,first['data']['revision'])
        self.assertTrue(stale['data']['notification']['material_change'])
        self.assertIn('source gmail',' '.join(stale['coverage_gaps']))
        self.store.command('record_task',{'title':'Canonical changed'},NOW)
        changed=self.brief(self.inputs(),last=first['data']['revision'])
        self.assertTrue(changed['data']['notification']['material_change'])

    def test_actual_registry_brief_reads_do_not_write(self):
        from assisthub_core import store as st
        self.seed_source()
        before=list(self.store.conn.iterdump())
        ctx=registry.ToolContext(lambda:st.open_reader(self.store.db_path),{},now=lambda:NOW,command=self.store.command, **trusted_tools())
        first=registry.call_tool('get_brief',{},ctx)
        second=registry.call_tool('get_brief',{},ctx)
        self.assertEqual(first['data']['revision'],second['data']['revision'])
        self.assertEqual(before,list(self.store.conn.iterdump()))


if __name__ == "__main__":
    unittest.main()
