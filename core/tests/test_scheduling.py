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
    def test_assigns_days_and_rounds_splits_to_thirty_minutes(self):
        r = scheduling.plan(NOW, [task('Synthetic long', 400)], [])
        self.assertEqual([(p['plan_date'],p['minutes']) for p in r['day_plans']],
                         [('2026-09-23',360),('2026-09-24',60)])
        self.assertFalse(any('starts_at' in p or 'ends_at' in p for p in r['day_plans']))

    def test_caps_class_detection_and_window_intersection(self):
        # weekday windows hold 600 minutes; the day cap limits work, commitments only use window time
        event = {'title': 'Synthetic Tutorial', 'kind': 'FIXED', 'starts_at': local(23,'08:00').isoformat(),
                 'ends_at': local(23,'10:00').isoformat(), 'source': 'hermes'}
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),[event]),240)  # min(240, 600-60)
        event['title'] = 'Synthetic Lecture'
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),[event]),240)
        event['title'] = 'Synthetic other'
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),[event]),360)  # no class: min(360, 540)
        event['source'] = 'timetable'
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),[event]),240)
        event['kind'] = 'WORK_BLOCK'
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),[event]),360)
        self.assertEqual(scheduling.day_capacity(local(26,'00:00').date(),[]),240)
        self.assertEqual(scheduling.day_capacity(local(27,'00:00').date(),[]),240)

    def test_busy_day_is_bounded_by_window_time_left(self):
        # four hours of class inside the windows still leave room under the 4 h cap
        busy = [{'title': 'A Tutorial', 'kind': 'SEMI_FIXED', 'starts_at': local(23,'10:00').isoformat(),
                 'ends_at': local(23,'12:00').isoformat()},
                {'title': 'B Tutorial', 'kind': 'SEMI_FIXED', 'starts_at': local(23,'14:00').isoformat(),
                 'ends_at': local(23,'16:00').isoformat()}]
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),busy),240)
        # today, time already gone is not capacity: from 16:30 only 16:30-18:00 and 19:30-22:00 remain
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),busy,now=local(23,'16:30')),240)
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),busy,now=local(23,'20:00')),120)

    def test_overlapping_and_multiday_commitments_count_once(self):
        busy = [(local(23,'11:00'),local(24,'15:00')),(local(23,'14:00'),local(23,'18:00'))]
        self.assertEqual(scheduling.day_capacity(local(23,'00:00').date(),busy),120)  # 600-480
        self.assertEqual(scheduling.day_capacity(local(24,'00:00').date(),busy),330)  # 600-270

    def test_outside_windows_does_not_consume_capacity_and_empty_windows_have_none(self):
        r = scheduling.plan(NOW,[task('Synthetic',60)],[(local(23,'00:00'),local(23,'08:00'))])
        self.assertEqual(r['day_plans'][0]['plan_date'],'2026-09-23')
        r = scheduling.plan(NOW,[task('Synthetic',60)],[], {'windows': {str(d): [] for d in range(7)}})
        self.assertEqual(r['day_plans'],[])
        self.assertEqual(r['unplaced'][0]['missing_minutes'],60)

    def test_due_priority_assumed_estimate_and_spares_day_before_due(self):
        r = scheduling.plan(NOW,[task('Synthetic later',600,'2026-09-27','date'),
                                  task('Synthetic soon',None,'2026-09-24','date')],[])
        soon = [p for p in r['day_plans'] if p['task_id']=='Synthetic soon']
        self.assertEqual(soon[0]['minutes'],60)
        self.assertTrue(soon[0]['estimate_assumed'])
        self.assertNotIn('2026-09-26',[p['plan_date'] for p in r['day_plans']])

    def test_due_before_working_time_is_unplaced(self):
        r = scheduling.plan(NOW,[task('Synthetic due',60,local(23,'08:00').isoformat(),'datetime')],[])
        self.assertEqual(r['day_plans'],[])
        self.assertEqual(r['unplaced'][0]['reason'],'no_capacity_before_due')

    def test_t16_morning_deadline_cannot_use_afternoon_capacity(self):
        busy = [(local(23, '09:30'), local(23, '12:30'))]
        r = scheduling.plan(NOW, [task('T16', 120, local(23, '10:00').isoformat(), 'datetime')], busy)
        self.assertEqual([(p['plan_date'], p['minutes']) for p in r['day_plans']],
                         [('2026-09-23', 30)])
        self.assertEqual((r['unplaced'][0]['placed_minutes'], r['unplaced'][0]['missing_minutes']), (30, 90))
        self.assertEqual(r['unplaced'][0]['reason'], 'no_capacity_before_due')
        self.assertEqual(r['deferred'], [])

    def test_deadline_inside_window_clips_commitment_intersections(self):
        busy = [(local(23, '10:00'), local(23, '10:30')),
                (local(23, '10:15'), local(23, '10:30')),
                (local(23, '11:30'), local(23, '12:30'))]
        r = scheduling.plan(NOW, [task('Clipped', 120, local(23, '11:00').isoformat(), 'datetime')], busy)
        self.assertEqual([p['minutes'] for p in r['day_plans']], [90])
        self.assertEqual(r['unplaced'][0]['missing_minutes'], 30)

    def test_deadline_boundaries_preserve_thirty_minute_granularity(self):
        for due, expected in [('09:00', 0), ('09:29', 0), ('09:30', 30), ('12:00', 180),
                              ('12:30', 210), ('14:00', 210), ('14:30', 240)]:
            with self.subTest(due=due):
                r = scheduling.plan(NOW, [task('Boundary', 360, local(23, due).isoformat(), 'datetime')], [])
                self.assertEqual(sum(p['minutes'] for p in r['day_plans']), expected)
                self.assertEqual(r['unplaced'][0]['missing_minutes'], 360 - expected)

    def test_deadline_uses_instant_across_timezone_offsets(self):
        for due in ('2026-09-23T12:00:00+08:00', '2026-09-23T04:00:00+00:00',
                    '2026-09-23T00:00:00-04:00'):
            with self.subTest(due=due):
                r = scheduling.plan(NOW, [task('Timezone', 240, due, 'datetime')], [])
                self.assertEqual([p['minutes'] for p in r['day_plans']], [180])
                self.assertEqual(r['unplaced'][0]['missing_minutes'], 60)

    def test_fully_busy_before_due_leaves_task_unplaced(self):
        r = scheduling.plan(NOW, [task('Busy', 60, local(23, '10:00').isoformat(), 'datetime')],
                            [(local(23, '09:00'), local(23, '10:00'))])
        self.assertEqual(r['day_plans'], [])
        self.assertEqual(r['unplaced'][0]['missing_minutes'], 60)

    def test_undated_and_end_of_day_deadlines_keep_full_capacity(self):
        for due, kind in [(None, None), ('2026-09-23', 'date'),
                          (local(23, '23:59').isoformat(), 'datetime')]:
            with self.subTest(due=due):
                r = scheduling.plan(NOW, [task('Full day', 360, due, kind)], [])
                self.assertEqual([(p['plan_date'], p['minutes']) for p in r['day_plans']],
                                 [('2026-09-23', 360)])
                self.assertEqual(r['unplaced'], [])
                self.assertEqual(r['deferred'], [])

    def test_multiday_deadline_keeps_earlier_days_and_clips_last_day(self):
        r = scheduling.plan(NOW, [task('Multiday', 600, local(24, '10:00').isoformat(), 'datetime')], [])
        self.assertEqual([(p['plan_date'], p['minutes']) for p in r['day_plans']],
                         [('2026-09-23', 360), ('2026-09-24', 60)])
        self.assertEqual(r['unplaced'][0]['missing_minutes'], 180)

    def test_deadline_capacity_is_shared_between_tasks(self):
        r = scheduling.plan(NOW, [task('First', 60, local(23, '10:00').isoformat(), 'datetime'),
                                  task('Second', 90, local(23, '11:00').isoformat(), 'datetime')], [])
        self.assertEqual({p['task_id']: p['minutes'] for p in r['day_plans']}, {'First': 60, 'Second': 60})
        self.assertEqual([(p['task_id'], p['missing_minutes']) for p in r['unplaced']], [('Second', 30)])

    def test_retained_day_plans_consume_deadline_capacity(self):
        r = scheduling.plan(NOW, [task('Retained', 90, local(23, '10:30').isoformat(), 'datetime')], [],
                            used_per_day={'2026-09-23': 60})
        self.assertEqual([p['minutes'] for p in r['day_plans']], [30])
        self.assertEqual(r['unplaced'][0]['missing_minutes'], 60)

    def test_pull_forward_pass_cannot_reuse_capacity_after_due(self):
        r = scheduling.plan(NOW, [task('Pull forward', 120, local(23, '10:00').isoformat(), 'datetime')],
                            [(local(23, '09:30'), local(23, '12:30'))], {'lead_time_days': 0})
        self.assertEqual([p['minutes'] for p in r['day_plans']], [30])
        self.assertTrue(r['day_plans'][0]['pulled_forward'])
        self.assertEqual(r['unplaced'][0]['missing_minutes'], 90)

    def test_far_work_waits_for_lead_time(self):
        r = scheduling.plan(NOW,[task('Synthetic far',120,local(23,'12:00',25).isoformat(),'datetime')],[])
        self.assertEqual(r['day_plans'],[])
        self.assertEqual(r['unplaced'],[])
        self.assertEqual(r['deferred'][0]['reason'],'before_lead_time')

    def test_pull_forward_preserves_explicit_earliest_start(self):
        due = local(23,'18:00',12)
        t = task('Synthetic big',5000,due.isoformat(),'datetime')
        t['earliest_start'] = local(24,'00:00').isoformat()
        r = scheduling.plan(NOW,[t],[],horizon_days=14)
        pulled = [p for p in r['day_plans'] if p['pulled_forward']]
        self.assertTrue(pulled)
        self.assertTrue(all('2026-09-24'<=p['plan_date']<'2026-09-25' for p in pulled))
        self.assertGreater(r['unplaced'][0]['missing_minutes'],0)


class EventCommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")
        from .test_day_plans import apply_pending
        apply_pending(self.store.conn)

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

    def test_replanning_keeps_locked_days_and_never_creates_blocks(self):
        self.cmd('record_task', title='Synthetic task')
        first = self.cmd('plan_schedule')
        self.assertEqual(first['blocks_made'],0)
        self.assertEqual(first['day_plans_made'],1)
        before = self.store.conn.execute('SELECT * FROM day_plans').fetchall()
        self.cmd('plan_schedule',5)
        self.assertEqual(before,self.store.conn.execute('SELECT * FROM day_plans').fetchall())
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM events').fetchone()[0],0)

    def test_get_schedule_reports_unplaced_from_the_last_run(self):
        self.cmd("record_task", title="太多了", due="2026-09-23")
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 900")
        self.store.conn.commit()
        self.cmd("plan_schedule")
        schedule = events.get_schedule(self.store.conn, NOW, days=1)
        self.assertTrue(schedule["day_plans"])
        self.assertEqual(schedule["unplaced"][0]["title"], "太多了")
        self.assertIsNotNone(schedule["last_plan_run"])

    def test_cancel_and_confirm_refusals(self):
        e = self.cmd("record_event", title="课", starts_at=local(24, "09:00").isoformat(),
                     ends_at=local(24, "10:00").isoformat())["event"]
        self.assertEqual(self.cmd("confirm_event", event_id=e["event_id"])["reason"], "already_confirmed")
        self.assertTrue(self.cmd("cancel_event", event_id=e["event_id"])["applied"])
        self.assertEqual(self.cmd("cancel_event", event_id=e["event_id"])["reason"], "already_cancelled")
        self.assertEqual(self.cmd("confirm_event", event_id="nope")["reason"], "not_found")

    def test_deadline_bounded_plan_persists_and_replanning_does_not_duplicate(self):
        from unittest.mock import patch
        # This legacy semantic test already fixes historical NOW. Its elapsed
        # host clock is fixed here; separate D13 tests cover actual elapsed time.
        clock = patch('assisthub_core.store.time.monotonic', return_value=100.0)
        clock.start()
        self.addCleanup(clock.stop)
        receipt = self.cmd('record_task', title='T16 persisted', due=local(23, '10:00').isoformat())
        task_id = receipt['task']['task_id']
        self.store.conn.execute('UPDATE tasks SET estimate_minutes=120 WHERE task_id=?', (task_id,))
        self.store.conn.commit()
        self.cmd('record_event', title='Synthetic morning commitment', kind='FIXED',
                 starts_at=local(23, '09:30').isoformat(), ends_at=local(23, '12:30').isoformat())
        first = self.cmd('plan_schedule')
        self.assertEqual(len(first['unplaced']), 1)
        self.assertEqual(first['unplaced'][0]['missing_minutes'], 90)
        self.assertEqual(first['day_plans_made'], 1)
        rows = self.store.conn.execute('SELECT * FROM day_plans WHERE task_id=?', (task_id,)).fetchall()
        self.assertEqual((rows[0]['plan_date'], rows[0]['minutes'], rows[0]['status']),
                         ('2026-09-23', 30, 'locked'))
        self.store.close()
        self.store = st.Store(self.tmp / 'core.db', self.tmp / 'blobs')
        schedule = events.get_schedule(self.store.conn, NOW, days=1)
        self.assertEqual(schedule['unplaced'][0]['missing_minutes'], 90)
        again = self.cmd('plan_schedule', 5)
        self.assertEqual(again['day_plans_made'], 0)
        self.assertEqual(again['unplaced'][0]['missing_minutes'], 90)
        self.assertEqual(rows, self.store.conn.execute('SELECT * FROM day_plans WHERE task_id=?', (task_id,)).fetchall())
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM events WHERE kind='WORK_BLOCK'").fetchone()[0], 0)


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
                from .test_day_plans import apply_pending
                apply_pending(s.conn)
                self.assertTrue(s.command("plan_schedule", {}, NOW)["applied"])
            finally:
                s.close()
        finally:
            shutil.rmtree(tmp)




class StableSchedulingTest(unittest.TestCase):
    def test_equally_feasible_old_plan_beats_earliest_day_reshuffle(self):
        old=[{'task_id':'old','plan_date':'2026-09-25','minutes':60}]
        result=scheduling.plan(NOW,[task('old',60)],[],existing_plans=old)
        self.assertEqual([(p['plan_date'],p['minutes']) for p in result['day_plans']],[('2026-09-25',60)])

    def test_deadline_improvement_releases_old_slot_for_urgent_work(self):
        old=[{'task_id':'later','plan_date':'2026-09-23','minutes':360}]
        result=scheduling.plan(NOW,[task('later',360),task('urgent',360,'2026-09-23','date')],[],existing_plans=old)
        self.assertEqual([(p['task_id'],p['plan_date'],p['minutes']) for p in result['day_plans']],
                         [('urgent','2026-09-23',360),('later','2026-09-24',360)])

    def test_explicit_earliest_start_clips_available_minutes(self):
        item=task('late start',360)
        item['earliest_start']=local(23,'21:00').isoformat()
        result=scheduling.plan(NOW,[item],[])
        self.assertEqual(result['day_plans'][0]['minutes'],60)

    def test_feasible_fragmented_old_assignment_is_retained_exactly(self):
        old=[{'task_id':'old','plan_date':'2026-09-25','minutes':30},
             {'task_id':'old','plan_date':'2026-09-26','minutes':30}]
        result=scheduling.plan(NOW,[task('old',60)],[],existing_plans=old)
        self.assertEqual([(p['plan_date'],p['minutes']) for p in result['day_plans']],
                         [('2026-09-25',30),('2026-09-26',30)])


if __name__ == "__main__":
    unittest.main()
