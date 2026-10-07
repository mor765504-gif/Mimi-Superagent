"""Pure compute, stable identities, CAS and zero-write no-ops."""
import unittest
from datetime import datetime, timedelta
from assisthub_core import events, planner_state, plan_patch
from . import test_day_plans as fixture
NOW = fixture.NOW


class PatchTest(unittest.TestCase):
    setUp = fixture.DayPlanAcceptanceTest.setUp
    tearDown = fixture.DayPlanAcceptanceTest.tearDown
    _seed_task = fixture.DayPlanAcceptanceTest._seed_task

    def prepare(self, now=NOW, args=None):
        return events.prepare_plan_schedule(self.store.conn, args or {}, now)

    def apply(self, patch, now=NOW):
        self.store.conn.execute('BEGIN IMMEDIATE')
        try:
            receipt = plan_patch.apply_plan_patch(self.store.conn, patch, now)
            self.store.conn.commit()
            return receipt
        except BaseException:
            self.store.conn.rollback()
            raise

    def test_repeated_semantic_plan_is_noop_without_any_writes(self):
        self._seed_task('Large', 1200, '2026-10-07T23:59:00+08:00')
        first = self.store.command('plan_schedule', {}, NOW)
        before = list(self.store.conn.iterdump())
        changes = self.store.conn.total_changes
        again = self.store.command('plan_schedule', {}, NOW+timedelta(seconds=1))
        self.assertFalse(again['applied'])
        self.assertEqual(again['reason'], 'no_change')
        self.assertEqual(again['plan_run_id'],first['plan_run_id'])
        self.assertEqual(changes,self.store.conn.total_changes)
        self.assertEqual(before,list(self.store.conn.iterdump()))

    def test_snapshot_and_compute_are_read_only_then_cas_applies(self):
        self._seed_task('Outside transaction', 600, '2026-10-07T23:59:00+08:00')
        changes = self.store.conn.total_changes
        patch = self.prepare()
        self.assertFalse(self.store.conn.in_transaction)
        self.assertEqual(changes,self.store.conn.total_changes)
        self.assertTrue(self.apply(patch)['applied'])
        with self.assertRaisesRegex(ValueError, 'transaction'):
            plan_patch.apply_plan_patch(self.store.conn, patch, NOW)

    def test_stale_basis_and_time_refuse_before_any_writes(self):
        task=self._seed_task('Concurrent',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        patch=self.prepare()
        self.store.command('move_day_plan',{'task_id':task,'from_date':'2026-09-30','to_date':'2026-10-03'},NOW)
        changes=self.store.conn.total_changes
        self.assertEqual(self.apply(patch)['reason'],'stale_basis')
        self.assertEqual(changes,self.store.conn.total_changes)
        patch=self.prepare()
        boundary=datetime.fromisoformat(patch['valid_until'])
        self.assertEqual(self.apply(patch,boundary)['reason'],'stale_time')
        self.assertEqual(changes,self.store.conn.total_changes)

    def test_future_feasible_rows_and_manual_move_keep_identity(self):
        task=self._seed_task('Long',1200,'2026-10-07T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        self.store.command('move_day_plan',{'task_id':task,'from_date':'2026-10-02','to_date':'2026-10-06'},NOW)
        before=[tuple(r) for r in self.store.conn.execute("SELECT * FROM day_plans WHERE status!='moved'")]
        self._seed_task('Unrelated future',60,'2026-12-01T23:59:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        self.assertEqual(before,[tuple(r) for r in self.store.conn.execute("SELECT * FROM day_plans WHERE status!='moved'")])

    def test_diff_updates_minutes_in_place_and_retains_unchanged_id(self):
        old=[{'plan_id':'p1','task_id':'t','plan_date':'2026-10-03','minutes':60,'status':'planned'},
             {'plan_id':'p2','task_id':'u','plan_date':'2026-10-04','minutes':60,'status':'planned'}]
        new=[dict(old[0],minutes=90),old[1]]
        diff=plan_patch.diff_plan(old,new,'basis')
        self.assertEqual(diff['inserts'],[])
        self.assertEqual(diff['retirements'],[])
        self.assertEqual([(r['plan_id'],r['minutes']) for r in diff['updates']],[('p1',90)])

    def test_stale_task_or_policy_rejects_and_midnight_refuses(self):
        task=self._seed_task('CAS relevant',60,'2026-10-05T20:55:00+08:00')
        for args in ({},{'policy':{'weekday_cap_minutes':300}}):
            patch=self.prepare(args=args)
            self.store.conn.execute('UPDATE tasks SET estimate_minutes=estimate_minutes+30 WHERE task_id=?',(task,))
            self.store.conn.commit()
            before=self.store.conn.total_changes
            self.assertEqual(self.apply(patch)['reason'],'stale_basis')
            self.assertEqual(before,self.store.conn.total_changes)
        patch=self.prepare()
        next_day=NOW.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
        self.assertEqual(self.apply(patch,next_day)['reason'],'stale_time')

    def test_noop_after_time_recompute_does_not_create_run(self):
        self._seed_task('Time stable',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        before=list(self.store.conn.iterdump())
        result=self.store.command('plan_schedule',{},NOW+timedelta(hours=1))
        self.assertFalse(result['applied'])
        self.assertEqual(before,list(self.store.conn.iterdump()))

    def test_due_change_moves_only_necessary_future_piece_with_same_id(self):
        task=self._seed_task('Future deadline',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        # A synthetic pre-existing automatic future assignment, unlike a user move.
        self.store.conn.execute("UPDATE day_plans SET plan_date='2026-10-04',status='planned' WHERE task_id=?",(task,))
        self.store.conn.commit()
        original=self.store.conn.execute('SELECT plan_id FROM day_plans WHERE task_id=?',(task,)).fetchone()[0]
        self.store.command('reschedule_task',{'task_id':task,'due':'2026-10-02'},NOW)
        self.store.command('plan_schedule',{},NOW)
        row=self.store.conn.execute("SELECT plan_id,plan_date FROM day_plans WHERE task_id=? AND status!='moved'",(task,)).fetchone()
        self.assertEqual(row[0],original)
        self.assertLessEqual(row[1],'2026-10-02')

    def test_apply_does_not_recompute_capacity_under_transaction(self):
        from unittest.mock import patch as mock_patch
        self._seed_task('Short CAS',60,'2026-10-05T20:55:00+08:00')
        prepared=self.prepare()
        with mock_patch('assisthub_core.scheduling.day_capacity',side_effect=AssertionError('compute under write txn')):
            self.assertTrue(self.apply(prepared)['applied'])

    def test_manual_move_survives_new_commitment_and_conflict_is_visible(self):
        from unittest.mock import patch
        # This legacy semantic test already fixes historical NOW. Its elapsed
        # host clock is fixed here; separate D13 tests cover actual elapsed time.
        clock = patch('assisthub_core.store.time.monotonic', return_value=100.0)
        clock.start()
        self.addCleanup(clock.stop)
        task=self._seed_task('Manual hard conflict',60,'2026-10-05T20:55:00+08:00')
        self.store.command('plan_schedule',{},NOW)
        self.store.command('move_day_plan',{'task_id':task,'from_date':'2026-09-30','to_date':'2026-10-03'},NOW)
        before=[tuple(r) for r in self.store.conn.execute("SELECT * FROM day_plans WHERE status='locked'")]
        self.store.command('record_event',{'title':'Synthetic occupied','starts_at':'2026-10-03T00:00:00+08:00',
                                         'ends_at':'2026-10-04T00:00:00+08:00'},NOW)
        result=self.store.command('plan_schedule',{},NOW)
        self.assertEqual(before,[tuple(r) for r in self.store.conn.execute("SELECT * FROM day_plans WHERE status='locked'")])
        self.assertEqual(result['changed_locked_days'],[])
        self.assertEqual(result['lock_conflicts'][0]['task_id'],task)
        self.assertEqual(result['lock_conflicts'][0]['reason'],'locked_assignment_infeasible')
        schedule=events.get_schedule(self.store.conn,NOW,7)
        self.assertEqual(schedule['lock_conflicts'],result['lock_conflicts'])

    def test_diff_reserves_retained_history_identity_before_new_work_same_day(self):
        old=[{'plan_id':'history','task_id':'t','plan_date':'2026-10-03','minutes':30,'status':'done'}]
        candidate=[dict(old[0]),{'task_id':'t','plan_date':'2026-10-03','minutes':60,'status':'planned'}]
        result=plan_patch.diff_plan(old,candidate,'basis')
        self.assertEqual(result['updates'],[])
        self.assertEqual(result['retirements'],[])
        self.assertEqual(len(result['inserts']),1)
        self.assertEqual(result['inserts'][0]['minutes'],60)
