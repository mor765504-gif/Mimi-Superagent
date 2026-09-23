"""Planner rules, event commands, replanning as replacement, and the v4 -> v5 migration."""
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import events, scheduling
from assisthub_core import store as st
from assisthub_core.tasks import LOCAL_TZ, TaskInputError

# Wednesday 2026-09-23, 09:00 local (+08) = 01:00 UTC
NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)
SCHEMA_DIR = Path(st.__file__).resolve().parent


def local(day, hhmm, day_offset=0):
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime(2026, 9, day, hour, minute, tzinfo=LOCAL_TZ) + timedelta(days=day_offset)


def task(title, minutes=None, due=None, due_kind=None, kind="MOVABLE", task_id=None):
    return {"task_id": task_id or title, "title": title, "estimate_minutes": minutes, "due_at": due,
            "due_kind": due_kind, "kind": kind, "earliest_start": None}


class PlannerTest(unittest.TestCase):
    def test_places_work_inside_windows_and_splits_long_work(self):
        r = scheduling.plan(NOW, [task("论文", 200)], busy=[])
        self.assertEqual([b["minutes"] for b in r["blocks"]], [120, 80])
        first, second = (datetime.fromisoformat(b["starts_at"]).astimezone(LOCAL_TZ) for b in r["blocks"])
        self.assertEqual(first.strftime("%H:%M"), "09:00")
        self.assertEqual(second.strftime("%H:%M"), "11:10")  # after a 10-minute buffer
        self.assertEqual(r["unplaced"], [])

    def test_committed_time_is_not_available(self):
        busy = [(local(23, "09:00"), local(23, "12:30"))]
        r = scheduling.plan(NOW, [task("复习", 60)], busy=busy)
        start = datetime.fromisoformat(r["blocks"][0]["starts_at"]).astimezone(LOCAL_TZ)
        self.assertEqual(start.strftime("%H:%M"), "14:00")

    def test_blank_time_outside_windows_is_never_used(self):
        policy = {"windows": {str(d): [] for d in range(7)}}
        r = scheduling.plan(NOW, [task("随便", 60)], busy=[], policy=policy)
        self.assertEqual(r["blocks"], [])
        self.assertEqual(r["unplaced"][0]["reason"], "no_capacity_in_horizon")

    def test_daily_cap_pushes_work_to_later_days(self):
        r = scheduling.plan(NOW, [task("大项目", 400)], busy=[])
        days = {datetime.fromisoformat(b["starts_at"]).astimezone(LOCAL_TZ).date() for b in r["blocks"]}
        self.assertEqual(len(days), 2)
        self.assertLessEqual(sum(b["minutes"] for b in r["blocks"]
                                 if datetime.fromisoformat(b["starts_at"]).astimezone(LOCAL_TZ).date()
                                 == NOW.astimezone(LOCAL_TZ).date()), 300)

    def test_overload_before_a_deadline_is_reported_not_compressed(self):
        due = local(23, "18:00").astimezone(timezone.utc).isoformat()
        r = scheduling.plan(NOW, [task("赶死线", 600, due=due, due_kind="datetime")], busy=[])
        self.assertTrue(all(datetime.fromisoformat(b["ends_at"]) <= datetime.fromisoformat(due)
                            for b in r["blocks"]))
        self.assertEqual(r["unplaced"][0]["reason"], "no_capacity_before_due")
        self.assertGreater(r["unplaced"][0]["missing_minutes"], 0)

    def test_earlier_deadline_goes_first_and_missing_estimates_are_flagged(self):
        soon = local(24, "12:00").astimezone(timezone.utc).isoformat()
        later = local(27, "12:00").astimezone(timezone.utc).isoformat()
        r = scheduling.plan(NOW, [task("晚的", 60, due=later, due_kind="datetime"),
                                  task("早的", None, due=soon, due_kind="datetime")], busy=[])
        self.assertEqual(r["blocks"][0]["title"], "早的")
        self.assertTrue(r["blocks"][0]["estimate_assumed"])
        self.assertEqual(r["blocks"][0]["minutes"], scheduling.DEFAULT_POLICY["default_estimate_minutes"])


    def test_work_due_far_out_waits_until_its_lead_time(self):
        far = local(23, "12:00", day_offset=25).astimezone(timezone.utc).isoformat()
        soon = local(24, "12:00").astimezone(timezone.utc).isoformat()
        r = scheduling.plan(NOW, [task("远期大作业", 120, due=far, due_kind="datetime"),
                                  task("明天要交", 60, due=soon, due_kind="datetime")], busy=[])
        self.assertEqual([b["title"] for b in r["blocks"]], ["明天要交"])
        self.assertEqual(r["unplaced"], [])  # not unplaced: simply not due to start yet

    def test_work_is_pulled_forward_only_when_the_deadline_needs_it(self):
        # due in 12 days, so the lead window opens in 2 days; more work than that window holds
        due = local(23, "18:00", day_offset=12).astimezone(timezone.utc).isoformat()
        window_open = datetime.fromisoformat(due) - timedelta(days=10)
        r = scheduling.plan(NOW, [task("很大的活", 5000, due=due, due_kind="datetime")], busy=[],
                            horizon_days=14)
        pulled = [b for b in r["blocks"] if b["pulled_forward"]]
        self.assertTrue(pulled)
        self.assertTrue(all(datetime.fromisoformat(b["starts_at"]) < window_open for b in pulled))
        self.assertTrue(all(not b["pulled_forward"] for b in r["blocks"]
                            if datetime.fromisoformat(b["starts_at"]) >= window_open))


    def test_start_times_are_on_five_minute_marks(self):
        odd_now = NOW + timedelta(minutes=3, seconds=17)
        r = scheduling.plan(odd_now, [task("整理", 60)], busy=[])
        start = datetime.fromisoformat(r["blocks"][0]["starts_at"]).astimezone(LOCAL_TZ)
        self.assertEqual(start.strftime("%H:%M:%S"), "09:05:00")


class EventCommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def cmd(self, name, minutes=0, **args):
        return self.store.command(name, args, NOW + timedelta(minutes=minutes))

    def test_record_event_reports_overlap_and_validates_times(self):
        first = self.cmd("record_event", title="课", starts_at=local(23, "14:00").isoformat(),
                         ends_at=local(23, "16:00").isoformat())
        self.assertTrue(first["applied"])
        self.assertNotIn("conflicts", first)
        clash = self.cmd("record_event", title="开会", starts_at=local(23, "15:00").isoformat(),
                         ends_at=local(23, "17:00").isoformat())
        self.assertTrue(clash["applied"])  # a commitment is a fact; the overlap is surfaced
        self.assertEqual([c["title"] for c in clash["conflicts"]], ["课"])
        with self.assertRaises(TaskInputError):
            self.cmd("record_event", title="x", starts_at="2026-09-23T14:00:00", ends_at=local(23, "15:00").isoformat())
        with self.assertRaises(TaskInputError):
            self.cmd("record_event", title="x", starts_at=local(23, "16:00").isoformat(),
                     ends_at=local(23, "15:00").isoformat())

    def test_planning_replaces_unconfirmed_blocks_and_keeps_confirmed_ones(self):
        self.cmd("record_task", title="写论文", estimate=None)  # kind/estimate default
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 120")
        self.store.conn.commit()
        first = self.cmd("plan_schedule")
        self.assertEqual(first["blocks_made"], 1)
        block = self.store.conn.execute("SELECT event_id FROM events WHERE kind='WORK_BLOCK'").fetchone()[0]
        self.assertTrue(self.cmd("confirm_event", event_id=block)["applied"])

        self.cmd("record_task", 1, title="准备汇报")
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 60 WHERE title = '准备汇报'")
        self.store.conn.commit()
        second = self.cmd("plan_schedule", 1)
        rows = self.store.conn.execute(
            "SELECT status, COUNT(*) FROM events WHERE kind='WORK_BLOCK' GROUP BY status").fetchall()
        self.assertEqual(dict(rows), {"confirmed": 1, "planned": 1})  # confirmed kept, planned replaced
        self.assertEqual(second["superseded_blocks"], 0)  # the only planned block was confirmed
        third = self.cmd("plan_schedule", 2)
        self.assertEqual(third["superseded_blocks"], 1)
        self.assertEqual(self.store.conn.execute(
            "SELECT COUNT(DISTINCT plan_run_id) FROM events WHERE kind='WORK_BLOCK' AND status='planned'"
        ).fetchone()[0], 1)

    def test_replanning_during_an_unconfirmed_block_does_not_duplicate_it(self):
        self.cmd("record_task", title="同行评审")
        self.cmd("plan_schedule")  # a 09:00-10:00 block
        # five minutes into that block, the next tick re-plans
        self.cmd("plan_schedule", 5)
        blocks = self.store.conn.execute(
            "SELECT starts_at FROM events WHERE kind='WORK_BLOCK' AND status='planned'").fetchall()
        self.assertEqual(len(blocks), 1)
        start = datetime.fromisoformat(blocks[0][0]).astimezone(LOCAL_TZ)
        self.assertEqual((start.second, start.minute % 5), (0, 0))

    def test_confirmed_time_is_busy_for_the_next_run(self):
        self.cmd("record_event", title="课", starts_at=local(23, "09:00").isoformat(),
                 ends_at=local(23, "12:30").isoformat())
        self.cmd("record_task", title="复习")
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 60")
        self.store.conn.commit()
        self.cmd("plan_schedule")
        start = self.store.conn.execute(
            "SELECT starts_at FROM events WHERE kind='WORK_BLOCK'").fetchone()[0]
        self.assertEqual(datetime.fromisoformat(start).astimezone(LOCAL_TZ).strftime("%H:%M"), "14:00")

    def test_get_schedule_reports_unplaced_from_the_last_run(self):
        self.cmd("record_task", title="太多了", due="2026-09-23")
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 900")
        self.store.conn.commit()
        self.cmd("plan_schedule")
        schedule = events.get_schedule(self.store.conn, NOW, days=1)
        self.assertTrue(schedule["work_blocks"])
        self.assertEqual(schedule["unplaced"][0]["title"], "太多了")
        self.assertIsNotNone(schedule["last_plan_run"])

    def test_cancel_and_confirm_refusals(self):
        e = self.cmd("record_event", title="课", starts_at=local(24, "09:00").isoformat(),
                     ends_at=local(24, "10:00").isoformat())["event"]
        self.assertEqual(self.cmd("confirm_event", event_id=e["event_id"])["reason"], "already_confirmed")
        self.assertTrue(self.cmd("cancel_event", event_id=e["event_id"])["applied"])
        self.assertEqual(self.cmd("cancel_event", event_id=e["event_id"])["reason"], "already_cancelled")
        self.assertEqual(self.cmd("confirm_event", event_id="nope")["reason"], "not_found")


class MigrationTest(unittest.TestCase):
    def test_v4_database_with_tasks_migrates_to_v5(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            db = tmp / "core.db"
            conn = sqlite3.connect(db)
            for version in (1, 2, 3, 4):
                conn.executescript((SCHEMA_DIR / ("schema_v%d.sql" % version)).read_text())
            conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '4')")
            conn.execute("INSERT INTO tasks (task_id, title, status, origin, version, created_at, updated_at) "
                         "VALUES ('t1', 'kept', 'open', 'manual', 1, ?, ?)", (NOW.isoformat(), NOW.isoformat()))
            conn.commit()
            conn.close()
            s = st.Store(db, tmp / "blobs")
            try:
                self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'")
                                 .fetchone()[0], str(c.SCHEMA_VERSION))
                row = s.conn.execute("SELECT title, kind, estimate_minutes FROM tasks").fetchone()
                self.assertEqual(tuple(row), ("kept", "MOVABLE", None))  # existing task keeps its data
                self.assertTrue(s.command("plan_schedule", {}, NOW)["applied"])
            finally:
                s.close()
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
