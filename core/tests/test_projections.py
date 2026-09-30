"""Moodle assignments -> tasks: idempotent, follows the source, never resurrects."""
import json
import shutil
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
        self.assertEqual(self.sync(1)["rescheduled"], 1)
        self.assertEqual(self.rows()[0]["due_at"], (NOW + timedelta(days=9)).astimezone(timezone.utc).isoformat())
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
