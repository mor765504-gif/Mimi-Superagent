"""Semantic planning inputs and time validity against real Store state."""
import unittest
from datetime import datetime, timedelta, timezone
from assisthub_core import planner_state as ps
from . import test_day_plans as fixture
NOW = fixture.NOW


class SnapshotTest(unittest.TestCase):
    setUp = fixture.DayPlanAcceptanceTest.setUp
    tearDown = fixture.DayPlanAcceptanceTest.tearDown
    _seed_task = fixture.DayPlanAcceptanceTest._seed_task

    def snapshot(self, now=NOW, policy=None):
        return ps.build_snapshot(self.store.conn, now, policy or {}, 7)

    def test_digest_is_semantic_and_excludes_evaluation_clock(self):
        task = self._seed_task('Relevant', 60, '2026-10-05T20:55:00+08:00')
        first = self.snapshot()
        self.store.conn.execute('UPDATE tasks SET version=version+1,updated_at=?', ('later',))
        self.store.conn.commit()
        second = self.snapshot(NOW + timedelta(seconds=1))
        self.assertEqual(ps.snapshot_fingerprint(first), ps.snapshot_fingerprint(second))
        self.store.command('upsert_context', {'subject_key':'unrelated','summary':'irrelevant'}, NOW)
        self.assertEqual(ps.snapshot_fingerprint(first), ps.snapshot_fingerprint(self.snapshot()))
        from assisthub_core.usage import ledger, normalize
        usage=normalize.from_deepseek_usage({'prompt_tokens':10,'completion_tokens':5},
            attempt_id='P-unrelated-usage',subsystem='attendance',requested_model='deepseek-flash',
            started_at=NOW.isoformat())
        ledger.record(self.store.conn,usage)
        self.assertEqual(ps.snapshot_fingerprint(first), ps.snapshot_fingerprint(self.snapshot()))
        self.store.conn.execute('UPDATE tasks SET estimate_minutes=90 WHERE task_id=?', (task,))
        self.store.conn.commit()
        self.assertNotEqual(ps.snapshot_fingerprint(first), ps.snapshot_fingerprint(self.snapshot()))
        self.assertNotEqual(ps.snapshot_fingerprint(second), ps.snapshot_fingerprint(self.snapshot(policy={'revision':2})))

    def test_manual_lock_and_move_change_digest_without_row_versions(self):
        task = self._seed_task('Manual', 60, '2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule', {}, NOW)
        before = self.snapshot()
        self.store.command('move_day_plan', {'task_id':task, 'from_date':'2026-09-30','to_date':'2026-10-03'}, NOW)
        self.assertNotEqual(ps.snapshot_fingerprint(before), ps.snapshot_fingerprint(self.snapshot()))

    def test_validity_catches_midnight_earliest_snooze_and_capacity_boundary(self):
        task = self._seed_task('Boundary', 60, '2026-10-05T20:55:00+08:00')
        for field in ('earliest_start','snoozed_until'):
            with self.subTest(field=field):
                instant = NOW + timedelta(seconds=20)
                self.store.conn.execute('UPDATE tasks SET '+field+'=? WHERE task_id=?',(instant.isoformat(),task))
                self.store.conn.commit()
                snap = self.snapshot()
                self.assertEqual(snap['next_time_trigger'], instant.astimezone(timezone.utc).isoformat())
                self.assertFalse(ps.snapshot_valid(snap, instant))
                self.store.conn.execute('UPDATE tasks SET '+field+'=NULL')
                self.store.conn.commit()
        late = NOW.replace(hour=21,minute=0)
        snap = self.snapshot(late)
        self.assertLessEqual(datetime.fromisoformat(snap['valid_until']), late+timedelta(minutes=30))


    def test_midnight_due_and_lead_time_boundaries_are_explicit(self):
        self._seed_task('Clock boundaries',60,'2026-10-05T20:55:00+08:00')
        midnight=NOW.replace(hour=23,minute=59,second=55)
        snap=self.snapshot(midnight)
        self.assertEqual(datetime.fromisoformat(snap['valid_until']),midnight+timedelta(seconds=5))
        due=NOW+timedelta(seconds=10)
        self.store.conn.execute("UPDATE tasks SET due_at=?,due_kind='datetime'",(due.isoformat(),))
        self.store.conn.commit()
        self.assertEqual(datetime.fromisoformat(self.snapshot()['next_time_trigger']),due)
        self.store.conn.execute('UPDATE tasks SET due_at=?',((NOW+timedelta(days=10,seconds=10)).isoformat(),))
        self.store.conn.commit()
        self.assertEqual(datetime.fromisoformat(self.snapshot()['next_time_trigger']),due)

    def test_digest_ignores_row_read_order_and_canonical_policy_key_order(self):
        self._seed_task('Deterministic',60,'2026-10-05T20:55:00+08:00')
        a=self.snapshot(policy={'weekday_cap_minutes':300,'revision':1})
        b=self.snapshot(policy={'revision':1,'weekday_cap_minutes':300})
        self.assertEqual(ps.snapshot_fingerprint(a),ps.snapshot_fingerprint(b))
