"""Day-level planning acceptance against a synthetic copy of the 2026-09-30 snapshot."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from assisthub_core import scheduling
from assisthub_core import store as st

NOW = datetime.fromisoformat("2026-09-30T13:00:00+08:00")
SNAPSHOT = json.loads(r'''{
  "as_of": "2026-09-30T13:00:00+08:00",
  "tasks": [
    {
      "task_id": "task-00",
      "title": "Synthetic task 00",
      "due_at": null,
      "due_kind": null,
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": "2026-10-19T16:00:00+00:00",
      "origin": "hermes"
    },
    {
      "task_id": "task-01",
      "title": "Synthetic task 01",
      "due_at": null,
      "due_kind": null,
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "hermes"
    },
    {
      "task_id": "task-02",
      "title": "Synthetic task 02",
      "due_at": null,
      "due_kind": null,
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "hermes"
    },
    {
      "task_id": "task-03",
      "title": "Synthetic task 03",
      "due_at": "2026-10-02T15:59:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": "2026-09-27T16:00:00+00:00",
      "origin": "email"
    },
    {
      "task_id": "task-04",
      "title": "Synthetic task 04",
      "due_at": "2026-10-05T12:55:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": 240,
      "earliest_start": "2026-09-27T16:00:00+00:00",
      "origin": "moodle"
    },
    {
      "task_id": "task-05",
      "title": "Synthetic task 05",
      "due_at": "2026-10-13T15:55:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "hermes"
    },
    {
      "task_id": "task-06",
      "title": "Synthetic task 06",
      "due_at": "2026-10-20T05:00:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": 90,
      "earliest_start": null,
      "origin": "hermes"
    },
    {
      "task_id": "task-07",
      "title": "Synthetic task 07",
      "due_at": "2026-10-21",
      "due_kind": "date",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "hermes"
    },
    {
      "task_id": "task-08",
      "title": "Synthetic task 08",
      "due_at": "2026-10-22",
      "due_kind": "date",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "hermes"
    },
    {
      "task_id": "task-09",
      "title": "Synthetic task 09",
      "due_at": "2026-10-23T12:55:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": 480,
      "earliest_start": null,
      "origin": "moodle"
    },
    {
      "task_id": "task-10",
      "title": "Synthetic task 10",
      "due_at": "2026-10-23T12:55:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": 300,
      "earliest_start": null,
      "origin": "moodle"
    },
    {
      "task_id": "task-11",
      "title": "Synthetic task 11",
      "due_at": "2026-10-23T12:55:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": 240,
      "earliest_start": null,
      "origin": "moodle"
    },
    {
      "task_id": "task-12",
      "title": "Synthetic task 12",
      "due_at": "2026-10-31T12:55:00+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "moodle"
    },
    {
      "task_id": "task-13",
      "title": "Synthetic task 13",
      "due_at": "2026-11-05T04:59:59+00:00",
      "due_kind": "datetime",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "email"
    },
    {
      "task_id": "task-14",
      "title": "Synthetic task 14",
      "due_at": "2026-12-15",
      "due_kind": "date",
      "status": "open",
      "kind": "MOVABLE",
      "estimate_minutes": null,
      "earliest_start": null,
      "origin": "hermes"
    }
  ],
  "events": [
    {
      "event_id": "event-00",
      "title": "Synthetic commitment 00",
      "starts_at": "2026-09-30T06:00:00+00:00",
      "ends_at": "2026-09-30T08:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "timetable"
    },
    {
      "event_id": "event-01",
      "title": "Synthetic commitment 01",
      "starts_at": "2026-10-01T06:00:00+00:00",
      "ends_at": "2026-10-01T08:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "timetable"
    },
    {
      "event_id": "event-02",
      "title": "Synthetic commitment 02",
      "starts_at": "2026-09-30T02:00:00+00:00",
      "ends_at": "2026-09-30T04:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "timetable"
    },
    {
      "event_id": "event-03",
      "title": "Synthetic commitment 03",
      "starts_at": "2026-10-01T08:00:00+00:00",
      "ends_at": "2026-10-01T10:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "timetable"
    },
    {
      "event_id": "event-04",
      "title": "Synthetic commitment 04",
      "starts_at": "2026-10-07T06:00:00+00:00",
      "ends_at": "2026-10-07T08:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "timetable"
    },
    {
      "event_id": "event-05",
      "title": "Synthetic commitment 05",
      "starts_at": "2026-10-07T02:00:00+00:00",
      "ends_at": "2026-10-07T04:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "timetable"
    },
    {
      "event_id": "event-06",
      "title": "Synthetic commitment 06",
      "starts_at": "2026-10-01T04:00:00+00:00",
      "ends_at": "2026-10-01T05:00:00+00:00",
      "kind": "FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "hermes"
    },
    {
      "event_id": "event-07",
      "title": "Synthetic commitment 07",
      "starts_at": "2026-10-12T13:00:00+00:00",
      "ends_at": "2026-10-13T15:55:00+00:00",
      "kind": "FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "hermes"
    },
    {
      "event_id": "event-08",
      "title": "Synthetic commitment 08",
      "starts_at": "2026-10-08T07:15:00+00:00",
      "ends_at": "2026-10-08T09:00:00+00:00",
      "kind": "SEMI_FIXED",
      "status": "confirmed",
      "task_id": null,
      "source": "hermes"
    },
    {
      "event_id": "event-09",
      "title": "Synthetic commitment 09",
      "starts_at": "2026-09-30T08:00:00+00:00",
      "ends_at": "2026-09-30T09:00:00+00:00",
      "kind": "WORK_BLOCK",
      "status": "planned",
      "task_id": "task-03",
      "source": "planner"
    },
    {
      "event_id": "event-10",
      "title": "Synthetic commitment 10",
      "starts_at": "2026-09-30T09:10:00+00:00",
      "ends_at": "2026-09-30T10:00:00+00:00",
      "kind": "WORK_BLOCK",
      "status": "planned",
      "task_id": "task-04",
      "source": "planner"
    },
    {
      "event_id": "event-11",
      "title": "Synthetic commitment 11",
      "starts_at": "2026-09-30T11:30:00+00:00",
      "ends_at": "2026-09-30T13:30:00+00:00",
      "kind": "WORK_BLOCK",
      "status": "planned",
      "task_id": "task-04",
      "source": "planner"
    },
    {
      "event_id": "event-12",
      "title": "Synthetic commitment 12",
      "starts_at": "2026-10-01T01:00:00+00:00",
      "ends_at": "2026-10-01T02:10:00+00:00",
      "kind": "WORK_BLOCK",
      "status": "planned",
      "task_id": "task-04",
      "source": "planner"
    },
    {
      "event_id": "event-13",
      "title": "Synthetic commitment 13",
      "starts_at": "2026-10-01T02:20:00+00:00",
      "ends_at": "2026-10-01T03:20:00+00:00",
      "kind": "WORK_BLOCK",
      "status": "planned",
      "task_id": "task-02",
      "source": "planner"
    },
    {
      "event_id": "event-14",
      "title": "Synthetic commitment 14",
      "starts_at": "2026-10-04T02:00:00+00:00",
      "ends_at": "2026-10-04T03:00:00+00:00",
      "kind": "WORK_BLOCK",
      "status": "planned",
      "task_id": "task-05",
      "source": "planner"
    }
  ]
}''')
def apply_pending(conn):
    """day_plans ships as schema v15; Store already created it."""


def snapshot_plan():
    tasks = [dict(row) for row in SNAPSHOT["tasks"] if row["status"] == "open"]
    commitments = [row for row in SNAPSHOT["events"]
                   if row["kind"] in ("FIXED", "SEMI_FIXED") and row["status"] == "confirmed"]
    return scheduling.plan(NOW, tasks, commitments, horizon_days=14)


class DayPlanAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")
        apply_pending(self.store.conn)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def test_synthetic_snapshot_assignment_uses_days_and_preserves_assumed_estimate(self):
        result = snapshot_plan()
        plans = result["day_plans"]
        group = [p for p in plans if p["task_id"] == "task-03"]
        a2 = [p for p in plans if p["task_id"] == "task-04"]
        self.assertTrue(group)
        self.assertTrue(all(p["plan_date"] in ("2026-09-30", "2026-10-01") for p in group))
        self.assertTrue(all(p["estimate_assumed"] for p in group))
        self.assertEqual(sum(p["minutes"] for p in group), 60)
        self.assertGreaterEqual(len({p["plan_date"] for p in a2}), 2)
        self.assertTrue(all(p["plan_date"] < "2026-10-05" for p in a2))
        self.assertNotIn("2026-10-04", {p["plan_date"] for p in a2})
        self.assertTrue(all(p["minutes"] >= 30 and p["minutes"] % 30 == 0 for p in plans))

    def _seed_task(self, title, estimate, due):
        receipt = self.store.command("record_task", {"title": title}, NOW)
        task_id = receipt["task"]["task_id"]
        self.store.conn.execute("UPDATE tasks SET estimate_minutes=?, due_at=?, due_kind='datetime' WHERE task_id=?",
                                (estimate, due, task_id))
        self.store.conn.commit()
        return task_id

    def test_plan_schedule_persists_day_plans_and_removes_old_planner_blocks(self):
        task_id = self._seed_task("Synthetic task", 60, "2026-10-05T20:55:00+08:00")
        self.store.conn.execute(
            "INSERT INTO events (event_id,title,starts_at,ends_at,kind,status,task_id,plan_run_id,source,version,created_at,updated_at) "
            "VALUES ('old-block','Synthetic old block','2026-09-30T08:00:00+00:00','2026-09-30T09:00:00+00:00',"
            "'WORK_BLOCK','planned',?,'old-run','planner',1,?,?)", (task_id, NOW.isoformat(), NOW.isoformat()))
        self.store.conn.commit()
        result = self.store.command("plan_schedule", {}, NOW)
        rows = self.store.conn.execute("SELECT plan_date,minutes,status FROM day_plans WHERE task_id=?", (task_id,)).fetchall()
        self.assertTrue(rows)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM events WHERE kind='WORK_BLOCK'").fetchone()[0], 0)
        self.assertTrue(all(row[2] in ("locked", "planned") for row in rows))
        self.assertEqual(result["day_plans_made"], len(rows))

    def test_today_and_tomorrow_stay_locked_until_commitment_exceeds_capacity(self):
        task_id = self._seed_task("Synthetic long task", 600, "2026-10-07T23:59:00+08:00")
        self.store.command("plan_schedule", {}, NOW)
        before = self.store.conn.execute(
            "SELECT plan_date,minutes,status,plan_run_id,created_at,updated_at FROM day_plans "
            "WHERE plan_date IN ('2026-09-30','2026-10-01') ORDER BY plan_date").fetchall()
        self.assertEqual([row[2] for row in before], ["locked", "locked"])
        self.store.command("plan_schedule", {}, NOW + timedelta(minutes=30))
        stable = self.store.conn.execute(
            "SELECT plan_date,minutes,status,plan_run_id,created_at,updated_at FROM day_plans "
            "WHERE plan_date IN ('2026-09-30','2026-10-01') ORDER BY plan_date").fetchall()
        self.assertEqual(stable, before)
        self.store.command("record_event", {"title": "Synthetic all-day impact", "kind": "FIXED",
                           "starts_at": "2026-10-01T09:00:00+08:00", "ends_at": "2026-10-01T18:00:00+08:00"},
                           NOW + timedelta(minutes=31))
        result = self.store.command("plan_schedule", {}, NOW + timedelta(minutes=31))
        self.assertIn("2026-10-01", result["changed_locked_days"])
        # 10/1 shrinks to what the day can still hold: 600 window minutes - 450 busy = 150
        self.assertEqual(self.store.conn.execute(
            "SELECT SUM(minutes) FROM day_plans WHERE plan_date='2026-10-01' AND task_id=? AND status='locked'",
            (task_id,)).fetchone()[0], 150)

    def test_task_completion_marks_remaining_day_plans_done(self):
        task_id = self._seed_task("Synthetic finish", 60, "2026-10-05T20:55:00+08:00")
        self.store.command("plan_schedule", {}, NOW)
        self.store.command("complete_task", {"task_id": task_id}, NOW)
        statuses = {row[0] for row in self.store.conn.execute(
            "SELECT status FROM day_plans WHERE task_id=?", (task_id,))}
        self.assertEqual(statuses, {"done"})

    def test_move_day_plan_marks_old_rows_moved_and_creates_locked_target(self):
        task_id = self._seed_task("Synthetic moved", 60, "2026-10-05T20:55:00+08:00")
        self.store.command("plan_schedule", {}, NOW)
        source = self.store.conn.execute(
            "SELECT plan_date FROM day_plans WHERE task_id=? ORDER BY plan_date LIMIT 1", (task_id,)).fetchone()[0]
        target = "2026-10-06" if source != "2026-10-06" else "2026-10-07"
        receipt = self.store.command("move_day_plan", {"task_id": task_id, "from_date": source, "to_date": target}, NOW)
        self.assertTrue(receipt["applied"])
        self.assertEqual(self.store.conn.execute(
            "SELECT DISTINCT status FROM day_plans WHERE task_id=? AND plan_date=?", (task_id, source)).fetchone()[0], "moved")
        moved = self.store.conn.execute(
            "SELECT minutes,status FROM day_plans WHERE task_id=? AND plan_date=?", (task_id, target)).fetchone()
        self.assertEqual(tuple(moved), (60, "locked"))

class DayPlanBoundaryTest(unittest.TestCase):
    setUp = DayPlanAcceptanceTest.setUp
    tearDown = DayPlanAcceptanceTest.tearDown
    _seed_task = DayPlanAcceptanceTest._seed_task
    # Reuse the private-free setup only, not the acceptance tests.
    def test_past_plans_are_retained_without_automatic_rollover(self):
        task_id = self._seed_task('Synthetic past', 120, '2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        self.store.command('plan_schedule', {}, NOW + timedelta(days=2))
        rows = self.store.conn.execute("SELECT plan_date,minutes,status FROM day_plans WHERE task_id=?", (task_id,)).fetchall()
        self.assertEqual([tuple(r) for r in rows], [('2026-09-30', 120, 'locked')])
        from assisthub_core.events import get_schedule
        result = get_schedule(self.store.conn, NOW + timedelta(days=2))
        self.assertEqual(result['unfinished_yesterday'][0]['task_id'], task_id)
        self.assertEqual(result['unfinished_yesterday'][0]['plan_date'], '2026-09-30')

    def test_move_is_idempotent_and_validates_dates(self):
        from assisthub_core.tasks import TaskInputError
        task_id = self._seed_task('Synthetic move retry', 60, '2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        args = {'task_id': task_id, 'from_date': '2026-09-30', 'to_date': '2026-10-02'}
        self.assertTrue(self.store.command('move_day_plan', args, NOW)['applied'])
        self.assertFalse(self.store.command('move_day_plan', args, NOW)['applied'])
        for bad in ('2026-02-30', '2026-10-02T00:00:00+08:00', '26-10-02'):
            with self.assertRaises(TaskInputError):
                self.store.command('move_day_plan', dict(args, to_date=bad), NOW)
        self.store.command('plan_schedule', {}, NOW + timedelta(minutes=30))
        self.assertEqual(self.store.conn.execute("SELECT SUM(minutes) FROM day_plans WHERE status IN ('locked','planned') AND task_id=?", (task_id,)).fetchone()[0], 60)

    def test_planned_rows_lock_as_tomorrow_arrives(self):
        self._seed_task('Synthetic big', 900, '2026-10-10T23:59:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        before = self.store.conn.execute("SELECT plan_id,minutes FROM day_plans WHERE plan_date='2026-10-02'").fetchall()
        self.assertTrue(before)
        self.store.command('plan_schedule', {}, NOW + timedelta(days=1))
        after = self.store.conn.execute("SELECT plan_id,minutes FROM day_plans WHERE plan_date='2026-10-02' AND status='locked'").fetchall()
        self.assertEqual(before, after)

    def test_non_planner_and_confirmed_work_blocks_survive(self):
        task_id = self._seed_task('Synthetic booked', None, '2026-10-05T20:55:00+08:00')
        for event_id, source, status in [('manual','hermes','planned'), ('confirmed','planner','confirmed')]:
            self.store.conn.execute("INSERT INTO events (event_id,title,starts_at,ends_at,kind,status,task_id,source,version,created_at,updated_at) VALUES (?,?,'2026-10-01T01:00:00+00:00','2026-10-01T02:00:00+00:00','WORK_BLOCK',?,?,?,1,?,?)", (event_id,event_id,status,task_id,source,NOW.isoformat(),NOW.isoformat()))
        self.store.conn.commit()
        self.store.command('plan_schedule', {}, NOW)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM events').fetchone()[0],2)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM day_plans').fetchone()[0],0)

    def test_missing_minutes_preserve_assumed_estimate_after_partial_booking(self):
        task_id = self._seed_task('Synthetic assumed', None, '2026-09-30T23:59:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        self.store.conn.execute("UPDATE day_plans SET minutes=30 WHERE task_id=?", (task_id,))
        self.store.conn.commit()
        result = self.store.command('plan_schedule', {'policy': {'windows': {str(d): [] for d in range(7)}}}, NOW)
        self.assertTrue(result['unplaced'][0]['estimate_assumed'])
        self.assertEqual(result['unplaced'][0]['missing_minutes'], 30)

class LockedExceptionTest(unittest.TestCase):
    setUp = DayPlanAcceptanceTest.setUp
    tearDown = DayPlanAcceptanceTest.tearDown
    _seed_task = DayPlanAcceptanceTest._seed_task

    def test_manual_overload_is_not_changed_without_new_commitment(self):
        task_id = self._seed_task('Synthetic manual overload',600,'2026-10-07T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        self.store.command('move_day_plan', {'task_id': task_id, 'from_date':'2026-10-01', 'to_date':'2026-09-30'},NOW)
        before = self.store.conn.execute("SELECT * FROM day_plans WHERE status='locked'").fetchall()
        result = self.store.command('plan_schedule',{},NOW+timedelta(minutes=30))
        self.assertEqual(result['changed_locked_days'],[])
        self.assertEqual(before,self.store.conn.execute("SELECT * FROM day_plans WHERE status='locked'").fetchall())

    def test_exact_thirty_minute_overload_does_not_unlock_but_sixty_does(self):
        self._seed_task('Synthetic threshold',360,'2026-10-03T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        # 9/30 from 13:00 leaves 390 window minutes; 360 are locked (weekday cap)
        self.store.command('record_event',{'title':'Synthetic short','starts_at':'2026-09-30T14:00:00+08:00',
                                         'ends_at':'2026-09-30T15:00:00+08:00'},NOW)  # capacity 330: over by 30
        first = self.store.command('plan_schedule',{},NOW+timedelta(minutes=30))
        self.assertEqual(first['changed_locked_days'],[])
        self.store.command('record_event',{'title':'Synthetic longer','starts_at':'2026-09-30T15:00:00+08:00',
                                         'ends_at':'2026-09-30T15:30:00+08:00'},NOW)  # capacity 300: over by 60
        second = self.store.command('plan_schedule',{},NOW+timedelta(minutes=60))
        self.assertEqual(second['changed_locked_days'],['2026-09-30'])
        self.assertEqual(self.store.conn.execute("SELECT SUM(minutes) FROM day_plans WHERE plan_date='2026-09-30' AND status='locked'").fetchone()[0],300)

    def test_completion_and_move_refusals_do_not_change_other_rows(self):
        task_id = self._seed_task('Synthetic completed move',60,'2026-10-05T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        self.store.command('complete_task',{'task_id':task_id},NOW)
        result = self.store.command('move_day_plan',{'task_id':task_id,'from_date':'2026-09-30','to_date':'2026-10-01'},NOW)
        self.assertEqual(result['reason'],'not_open')
        self.assertEqual(self.store.conn.execute("SELECT status FROM day_plans").fetchone()[0],'done')

    def test_plan_run_surfaces_locked_changes_to_schedule(self):
        from assisthub_core.events import get_schedule
        self._seed_task('Synthetic notification',600,'2026-10-07T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        self.store.command('record_event',{'title':'Synthetic long','starts_at':'2026-10-01T09:00:00+08:00',
                                         'ends_at':'2026-10-01T18:00:00+08:00'},NOW)
        self.store.command('plan_schedule',{},NOW+timedelta(minutes=30))
        self.assertEqual(get_schedule(self.store.conn,NOW)['changed_locked_days'],['2026-10-01'])
        again = self.store.command('plan_schedule',{},NOW+timedelta(minutes=60))
        self.assertEqual(again['changed_locked_days'],[])
        self.assertEqual(get_schedule(self.store.conn,NOW)['changed_locked_days'],['2026-10-01'])

class SnapshotStorageTest(unittest.TestCase):
    setUp = DayPlanAcceptanceTest.setUp
    tearDown = DayPlanAcceptanceTest.tearDown

    def seed_snapshot(self):
        for task in SNAPSHOT['tasks']:
            self.store.conn.execute("INSERT INTO tasks (task_id,title,due_at,due_kind,status,kind,estimate_minutes,earliest_start,origin,version,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,1,?,?)",
                                    tuple(task.get(k) for k in ('task_id','title','due_at','due_kind','status','kind','estimate_minutes','earliest_start','origin')) + (NOW.isoformat(),NOW.isoformat()))
        for event in SNAPSHOT['events']:
            self.store.conn.execute("INSERT INTO events (event_id,title,starts_at,ends_at,kind,status,task_id,source,version,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,1,?,?)",
                                    tuple(event.get(k) for k in ('event_id','title','starts_at','ends_at','kind','status','task_id','source')) + (NOW.isoformat(),NOW.isoformat()))
        self.store.conn.commit()

    def test_snapshot_replanning_keeps_near_dates_and_creates_no_work_blocks(self):
        self.seed_snapshot()
        self.store.command('plan_schedule',{'horizon_days':14},NOW)
        before = self.store.conn.execute("SELECT * FROM day_plans WHERE plan_date IN ('2026-09-30','2026-10-01') ORDER BY plan_id").fetchall()
        self.store.command('plan_schedule',{'horizon_days':14},NOW+timedelta(minutes=30))
        after = self.store.conn.execute("SELECT * FROM day_plans WHERE plan_date IN ('2026-09-30','2026-10-01') ORDER BY plan_id").fetchall()
        self.assertEqual(before,after)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM events WHERE kind='WORK_BLOCK'").fetchone()[0],0)

    def test_snapshot_new_fixed_commitment_reports_changed_tomorrow(self):
        self.seed_snapshot()
        self.store.command('plan_schedule',{'horizon_days':14},NOW)
        # a commitment filling the whole working day leaves 10/1 no capacity
        self.store.command('record_event',{'title':'Synthetic impact','starts_at':'2026-10-01T09:00:00+08:00',
                                         'ends_at':'2026-10-01T22:00:00+08:00'},NOW+timedelta(minutes=30))
        result = self.store.command('plan_schedule',{'horizon_days':14},NOW+timedelta(minutes=30))
        self.assertIn('2026-10-01', result['changed_locked_days'])


if __name__ == "__main__":
    unittest.main()
