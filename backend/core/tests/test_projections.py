"""Moodle assignments -> tasks: idempotent, follows the source, never resurrects."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import projections, store as st, tasks

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")
        self.version = {}

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def assignment(self, key="moodle:1", title="A1", days=5, status="No submissions have been made yet"):
        version = self.version.get(key, 0) + 1
        self.version[key] = version
        due = (NOW + timedelta(days=days)).isoformat() if days is not None else None
        self.store.conn.execute(
            "INSERT INTO source_events (idempotency_key, version, source, source_event_id, kind, content_hash, "
            "occurred_at, observed_at, ingested_at, payload_json) "
            "VALUES (?, ?, 'moodle', ?, 'assignment', ?, ?, ?, ?, ?)",
            (key, version, key, "%s-%d" % (key, version), due, NOW.isoformat(), NOW.isoformat(),
             json.dumps({"title": title, "submission_status": status, "url": "https://moodle.invalid"})))
        self.store.conn.commit()

    def sync(self, minutes=0):
        return self.store.command("sync_source_tasks", {}, NOW + timedelta(minutes=minutes))

    def rows(self):
        return [dict(zip(("title", "status", "due_at", "origin", "notes"), r)) for r in self.store.conn.execute(
            "SELECT title, status, due_at, origin, notes FROM tasks ORDER BY created_at")]

    def test_creates_once_and_is_idempotent(self):
        self.assignment()
        self.assertEqual(self.sync()["created"], 1)
        self.assertEqual(self.sync(1), {"applied": True, "reason": None, "created": 0, "rescheduled": 0,
                                        "completed": 0, "unchanged": 1})
        row = self.rows()[0]
        self.assertEqual((row["title"], row["status"], row["origin"]), ("A1", "open", "moodle"))

    def test_follows_the_due_date_and_the_submission(self):
        self.assignment()
        self.sync()
        self.assignment(days=9)  # Moodle moved the deadline
        result = self.sync(1)
        self.assertEqual(result["rescheduled"], 0)
        self.assertEqual(result["review"][0]["proposed_due"], (NOW + timedelta(days=9)).isoformat())
        self.assertEqual(self.rows()[0]["due_at"], (NOW + timedelta(days=5)).isoformat())
        self.assignment(status="Submitted for grading")
        self.assertEqual(self.sync(2)["completed"], 1)
        row = self.rows()[0]
        self.assertEqual(row["status"], "done")
        self.assertIn("Moodle 显示已提交", row["notes"])

    def test_never_resurrects_what_the_user_closed(self):
        self.assignment()
        self.sync()
        task_id = self.store.conn.execute("SELECT task_id FROM tasks").fetchone()[0]
        self.store.command("complete_task", {"task_id": task_id}, NOW)
        self.assignment()  # still unsubmitted in Moodle
        self.assertEqual(self.sync(1)["created"], 0)
        self.assertEqual([r["status"] for r in self.rows()], ["done"])

    def test_far_future_and_manual_tasks_are_left_alone(self):
        self.assignment(key="moodle:2", title="期末", days=200)
        self.store.command("record_task", {"title": "我自己记的"}, NOW)
        summary = self.sync()
        self.assertEqual((summary["created"], summary["unchanged"]), (0, 1))
        self.assertEqual([r["title"] for r in self.rows()], ["我自己记的"])

    def code(self, course="MGW3681", group="3", days=1, hhmm="10:00AM", status="verified", key=None):
        key = key or "S2 2026:%s:9:Tutorial:%s" % (course, group)
        day = (NOW + timedelta(days=days)).astimezone(projections._tasks.LOCAL_TZ).date().isoformat()
        version = self.version.get(key, 0) + 1
        self.version[key] = version
        self.store.conn.execute(
            "INSERT INTO source_events (idempotency_key, version, source, source_event_id, kind, content_hash, "
            "occurred_at, observed_at, ingested_at, payload_json) "
            "VALUES (?, ?, 'attendance', ?, 'attendance_code', ?, NULL, ?, ?, ?)",
            (key, version, key, "%s-%d" % (key, version), NOW.isoformat(), NOW.isoformat(),
             json.dumps({"class_date": day, "class_time": hhmm, "attendance_code": "RQLZ2", "status": status})))
        self.store.conn.commit()
        return key

    def test_verified_classes_become_commitments_once(self):
        self.code()
        summary = self.store.command("sync_source_events", {}, NOW)
        self.assertEqual(summary["created"], 1)
        row = self.store.conn.execute(
            "SELECT title, kind, status, notes, starts_at, ends_at FROM events").fetchone()
        self.assertEqual((row[0], row[1], row[2]), ("MGW3681 Tutorial", "FIXED", "confirmed"))
        self.assertIn("时长按", row[3])  # the assumed duration is stated on the event
        self.assertEqual(
            (datetime.fromisoformat(row[5]) - datetime.fromisoformat(row[4])).total_seconds() / 60,
            projections.ASSUMED_CLASS_MINUTES)
        self.code()  # the collector re-published the same code
        self.assertEqual(self.store.command("sync_source_events", {}, NOW)["created"], 0)

    def test_unverified_past_and_far_classes_are_skipped(self):
        self.code(course="AAA1111", status="candidate")
        self.code(course="BBB2222", days=-3)
        self.code(course="CCC3333", days=30)
        self.code(course="DDD4444", hhmm="morning")
        summary = self.store.command("sync_source_events", {}, NOW)
        self.assertEqual((summary["created"], summary["unchanged"]), (0, 4))

    def test_classes_block_planning_time(self):
        self.code(days=0, hhmm="09:00")  # a class this morning
        self.store.command("sync_source_events", {}, NOW)
        self.store.command("record_task", {"title": "复习"}, NOW)
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 60")
        self.store.conn.commit()
        self.store.command("plan_schedule", {}, NOW)
        # day-level planning: the class counts against the day, the work gets a date, not a clock slot
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM events WHERE kind='WORK_BLOCK'").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute("SELECT SUM(minutes) FROM day_plans").fetchone()[0], 60)

    def weekly_history(self, weekday_dates, hhmm="10:00AM", course="MGW3681", group="3", status="verified"):
        for i, day in enumerate(weekday_dates):
            key = "S2 2026:%s:%d:Tutorial:%s" % (course, i + 1, group)
            self.version[key] = 1
            self.store.conn.execute(
                "INSERT INTO source_events (idempotency_key, version, source, source_event_id, kind, "
                "content_hash, occurred_at, observed_at, ingested_at, payload_json) "
                "VALUES (?, 1, 'attendance', ?, 'attendance_code', ?, NULL, ?, ?, ?)",
                (key, key, "h-%s" % key, NOW.isoformat(), NOW.isoformat(),
                 json.dumps({"class_date": day, "class_time": hhmm, "attendance_code": "X", "status": status})))
        self.store.conn.commit()

    MINE = [{"course_code": "MGW3681", "my_class": {"activity_type": "Tutorial", "tutorial_group": "3"}}]

    def sync_timetable(self, **args):
        return self.store.command("sync_timetable", dict({"my_classes": self.MINE}, **args), NOW)

    def test_other_peoples_groups_are_not_projected(self):
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"])            # mine
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"], group="7")  # not mine
        summary = self.sync_timetable()
        self.assertEqual(summary["patterns"], 1)
        self.assertEqual(self.store.command("sync_timetable", {}, NOW)["reason"], "my_classes_unknown")

    def test_a_repeating_class_becomes_the_coming_weeks(self):
        # four Wednesdays 10:00 in a row (2026-09-23 is a Wednesday)
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"])
        summary = self.sync_timetable()
        self.assertEqual((summary["patterns"], summary["created"]), (1, 2))  # two weeks ahead
        rows = self.store.conn.execute("SELECT title, kind, starts_at, notes FROM events ORDER BY starts_at").fetchall()
        self.assertEqual([r[0] for r in rows], ["MGW3681 Tutorial"] * 2)
        self.assertEqual({r[1] for r in rows}, {"SEMI_FIXED"})  # inferred, so easy to move or drop
        self.assertIn("推断", rows[0][3])
        self.assertEqual({datetime.fromisoformat(r[2]).astimezone(projections._tasks.LOCAL_TZ).weekday()
                          for r in rows}, {2})
        self.assertEqual(self.sync_timetable()["created"], 0)  # idempotent

    def test_a_cancelled_class_stays_gone_unless_rebuilt(self):
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"])
        self.sync_timetable()
        ids = [r[0] for r in self.store.conn.execute("SELECT event_id FROM events")]
        for event_id in ids:
            self.store.command("cancel_event", {"event_id": event_id}, NOW)
        self.assertEqual(self.sync_timetable()["created"], 0)  # the user dropped them
        self.assertEqual(self.sync_timetable(rebuild=True)["created"], len(ids))
        self.assertEqual(self.store.conn.execute(
            "SELECT COUNT(*) FROM events WHERE status = 'confirmed'").fetchone()[0], len(ids))

    def prepare_tracked_timetable(self):
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"])
        self.sync_timetable()
        event = dict(self.store.conn.execute("SELECT * FROM events ORDER BY starts_at").fetchone())
        args = {"event_id": event["event_id"], "handled": True, "expected_version": event["version"],
                "expected_revision": 0, "request_key": "synthetic-tracking-request"}
        self.assertTrue(self.store.command("manage_event_tracking", args, NOW)["applied"])
        return event, args

    def table_rows(self, name):
        return [tuple(row) for row in self.store.conn.execute("SELECT * FROM " + name + " ORDER BY rowid")]

    def test_rebuild_preserves_identity_tracking_receipts_and_user_work(self):
        from assisthub_core.ui26_task_restore import read_tracking
        event, tracking_args = self.prepare_tracked_timetable()
        self.store.command("record_task", {"title": "manual work", "estimate_minutes": 60}, NOW)
        self.store.command("plan_schedule", {}, NOW)
        plan = self.store.conn.execute("SELECT task_id,plan_date FROM day_plans").fetchone()
        self.assertIsNotNone(plan)
        moved = self.store.command("move_day_plan", {
            "task_id": plan["task_id"], "from_date": plan["plan_date"], "to_date": "2026-09-28"}, NOW)
        self.assertTrue(moved["applied"])
        preserved = {table: self.table_rows(table) for table in (
            "tasks", "task_events", "day_plans", "ui26_event_tracking", "ui26_event_tracking_requests")}
        self.store.command("cancel_event", {"event_id": event["event_id"]}, NOW)
        self.assertEqual(self.sync_timetable()["created"], 0)
        self.assertEqual(self.sync_timetable(rebuild=True)["created"], 1)
        rebuilt = dict(self.store.conn.execute("SELECT * FROM events WHERE event_id=?", (event["event_id"],)).fetchone())
        self.assertEqual(rebuilt["version"], event["version"] + 2)
        self.assertEqual(rebuilt["status"], "confirmed")
        for field in ("event_id", "request_key", "created_at", "task_id", "plan_run_id"):
            self.assertEqual(rebuilt[field], event[field])
        for table, rows in preserved.items():
            self.assertEqual(self.table_rows(table), rows, table)
        marker = next(row for row in read_tracking(self.store.conn, NOW)["events"]
                      if row["event_id"] == event["event_id"])["tracking"]
        self.assertFalse(marker["handled"])
        self.assertEqual(marker["state_revision"], 1)
        replay = self.store.command("manage_event_tracking", tracking_args, NOW)
        self.assertEqual(replay["reason"], "already_recorded")
        self.assertFalse(replay["tracking"]["handled"])
        before = self.table_rows("events")
        self.assertEqual(self.sync_timetable(rebuild=True)["created"], 0)
        self.assertEqual(self.table_rows("events"), before)
        self.assertEqual(list(self.store.conn.execute("PRAGMA foreign_key_check")), [])

    def test_rebuild_refreshes_inferred_time_without_replacing_identity(self):
        from assisthub_core.contracts import make_envelope
        days = ("2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16")
        for hour in ("10:00AM", "11:00AM"):
            for index, day in enumerate(days):
                receipt = self.store.ingest(make_envelope(
                    "attendance", "S2:MGW3681:%d:Tutorial:3" % index, "attendance_code",
                    {"status": "verified", "class_date": day, "class_time": hour}, NOW.isoformat()))
                self.assertIn(receipt["status"], ("accepted", "conflict"))
            if hour == "10:00AM":
                self.sync_timetable()
                event = dict(self.store.conn.execute("SELECT * FROM events ORDER BY starts_at").fetchone())
                self.store.command("cancel_event", {"event_id": event["event_id"]}, NOW)
        self.assertEqual(self.sync_timetable(rebuild=True)["created"], 1)
        rebuilt = self.store.conn.execute("SELECT * FROM events WHERE event_id=?", (event["event_id"],)).fetchone()
        self.assertEqual(datetime.fromisoformat(rebuilt["starts_at"]),
                         datetime.fromisoformat(event["starts_at"]) + timedelta(hours=1))
        self.assertEqual(rebuilt["version"], 3)
        self.assertEqual(rebuilt["created_at"], event["created_at"])

    def test_rebuild_does_not_reactivate_manual_event_with_colliding_key(self):
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"])
        self.sync_timetable()
        self.store.conn.execute("UPDATE events SET source='manual',status='cancelled'")
        self.store.conn.commit()
        before = self.table_rows("events")
        self.assertEqual(self.sync_timetable(rebuild=True)["created"], 0)
        self.assertEqual(self.table_rows("events"), before)

    def test_rebuild_failure_rolls_back_all_reactivations(self):
        self.prepare_tracked_timetable()
        ids = [row[0] for row in self.store.conn.execute("SELECT event_id FROM events ORDER BY starts_at")]
        for eid in ids:
            self.store.command("cancel_event", {"event_id": eid}, NOW)
        tables = ("events", "ui26_event_tracking", "ui26_event_tracking_requests")
        before = {table: self.table_rows(table) for table in tables}
        self.store.conn.execute("CREATE TEMP TRIGGER synthetic_rebuild_failure BEFORE UPDATE ON events "
                                "WHEN NEW.event_id='" + ids[1] + "' BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic failure"):
            self.sync_timetable(rebuild=True)
        for table, rows in before.items():
            self.assertEqual(self.table_rows(table), rows, table)
        self.store.conn.execute("DROP TRIGGER synthetic_rebuild_failure")
        self.assertEqual(self.sync_timetable(rebuild=True)["created"], 2)
        self.assertEqual(list(self.store.conn.execute("PRAGMA foreign_key_check")), [])

    def test_a_scattered_history_is_not_turned_into_a_timetable(self):
        self.weekly_history(["2026-08-25", "2026-09-02", "2026-09-10", "2026-09-17"])  # Tue/Wed/Thu/Thu
        summary = self.sync_timetable()
        self.assertEqual((summary["patterns"], summary["created"]), (0, 0))
        self.weekly_history(["2026-08-26", "2026-09-02"], course="BBB2222")  # only twice: not enough
        self.assertEqual(self.sync_timetable()["patterns"], 0)

    def test_a_real_code_for_that_slot_wins(self):
        self.weekly_history(["2026-08-26", "2026-09-02", "2026-09-09", "2026-09-16"])
        self.code(days=7, hhmm="10:00AM")  # the real code for next week arrived
        self.store.command("sync_source_events", {}, NOW)
        before = self.store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.sync_timetable()
        kinds = dict(self.store.conn.execute("SELECT kind, COUNT(*) FROM events GROUP BY kind").fetchall())
        self.assertEqual(kinds.get("FIXED"), 1)          # the real class stayed
        self.assertEqual(kinds.get("SEMI_FIXED"), 1)     # only the other week was inferred
        self.assertEqual(before, 1)

    def test_planning_uses_projected_tasks(self):
        self.assignment(title="写报告", days=3)
        self.sync()
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 90 WHERE origin = 'moodle'")
        self.store.conn.commit()
        plan = self.store.command("plan_schedule", {"horizon_days": 3}, NOW)
        self.assertEqual(plan["blocks_made"], 0)
        title = self.store.conn.execute("SELECT t.title FROM day_plans d JOIN tasks t USING (task_id)").fetchone()[0]
        self.assertEqual(title, "写报告")
        self.assertEqual(self.store.conn.execute("SELECT SUM(minutes) FROM day_plans").fetchone()[0], 90)


if __name__ == "__main__":
    unittest.main()

class D11ReviewTest(unittest.TestCase):
    def setUp(self):
        from assisthub_core import contracts as c
        self.c=c
        self.tmp=tempfile.TemporaryDirectory()
        self.store=st.Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs')
        self.addCleanup(self.tmp.cleanup);self.addCleanup(self.store.close)

    def observe(self, source, mid, days, kind=None):
        due=(NOW+timedelta(days=days)).isoformat()
        payload={'title':'Essay','submission_status':'No submissions','due_at':due} if source=='moodle' else {
            'subject':'Essay deadline','received_at':NOW.isoformat(),'pipeline':2,'items':[{
            'kind':'deadline','title':'Registration','course':'ABC1001','for_user':'yes','confidence':.9,
            'evidence':'Essay is due on the stated day','due_at':due}]}
        env=self.c.make_envelope(source,mid,kind or ('assignment' if source=='moodle' else 'email_extract'),payload,NOW.isoformat(),occurred_at=due)
        self.store.ingest(env)
        return env

    def sync(self,source):
        return self.store.command('sync_source_tasks' if source=='moodle' else 'sync_email_items',{},NOW)

    def task(self):
        row=self.store.conn.execute('SELECT task_id FROM tasks').fetchone()
        return tasks._row(self.store.conn,row[0])

    def test_both_real_ingested_sources_review_mismatch_without_writes(self):
        for source in ('moodle','gmail'):
            with self.subTest(source=source):
                # Isolated source key/title task per iteration.
                self.observe(source,source+'-first',3)
                self.sync(source)
                row=self.store.conn.execute('SELECT task_id FROM tasks WHERE origin=?',('moodle' if source=='moodle' else 'email',)).fetchone()
                before=tasks._row(self.store.conn,row[0])
                env=self.observe(source,source+'-first' if source=='moodle' else source+'-extension',8)
                result=self.sync(source)
                self.assertEqual(result['rescheduled'],0)
                review=next(r for r in result['review'] if r['task_id']==before['task_id'])
                ref=review['observation_ref']
                actual=self.store.conn.execute('SELECT version,content_hash FROM source_events WHERE idempotency_key=? ORDER BY version DESC LIMIT 1',(env['idempotency_key'],)).fetchone()
                self.assertEqual(ref,{'source':source,'idempotency_key':env['idempotency_key'],'version':actual[0],'content_hash':actual[1]})
                self.assertEqual(review['expected_version'],before['version'])
                self.assertEqual(tasks._row(self.store.conn,before['task_id']),before)
                self.assertEqual(self.sync(source)['review'],result['review'])

    def test_manual_due_edit_is_preserved_without_invented_old_event_provenance(self):
        self.observe('moodle','one',3);self.sync('moodle')
        task=self.task()
        self.store.command('reschedule_task',{'task_id':task['task_id'],'due':'2026-10-10'},NOW)
        before=tasks._row(self.store.conn,task['task_id'])
        self.observe('moodle','one',9)
        result=self.sync('moodle')
        self.assertEqual(result['review'][0]['current_due'],before['due_at'])
        self.assertEqual(tasks._row(self.store.conn,task['task_id']),before)

    def test_no_latest_mail_arbitration_for_competing_due_claims(self):
        self.observe('gmail','initial',3);self.sync('gmail')
        original=self.task()
        self.observe('gmail','extension',7);self.observe('gmail','later-conflict',5)
        result=self.sync('gmail')
        self.assertEqual(tasks._row(self.store.conn,original['task_id']),original)
        self.assertEqual({r['proposed_due'] for r in result['review']},
                         {(NOW+timedelta(days=d)).isoformat() for d in (5,7)})

    def test_competing_initial_mail_claims_are_visible_unresolved(self):
        self.observe('gmail','a',4);self.observe('gmail','b',6)
        result=self.sync('gmail')
        self.assertEqual(result['created'],0)
        self.assertEqual(len(result['review']),2)
        self.assertTrue(all(r['reason']=='ambiguous_due' for r in result['review']))

    def test_equal_due_closed_task_and_proven_submission_are_preserved(self):
        self.observe('moodle','one',3);self.sync('moodle')
        self.assertNotIn('review',self.sync('moodle'))
        task=self.task();self.store.command('complete_task',{'task_id':task['task_id']},NOW)
        self.observe('moodle','one',9)
        self.assertNotIn('review',self.sync('moodle'))
        other=self.c.make_envelope('moodle','other','assignment',{'title':'Other','submission_status':'No submissions'},NOW.isoformat(),occurred_at=(NOW+timedelta(days=5)).isoformat())
        self.store.ingest(other);self.sync('moodle')
        other=self.c.make_envelope('moodle','other','assignment',{'title':'Other','submission_status':'Submitted for grading'},NOW.isoformat(),occurred_at=(NOW+timedelta(days=5)).isoformat())
        self.store.ingest(other)
        self.assertEqual(self.sync('moodle')['completed'],1)
