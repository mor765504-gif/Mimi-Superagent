"""Actual Core persistence, versions, retry and reversible tracking semantics."""
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from assisthub_core import day_plans, tasks
from assisthub_core.store import MIGRATIONS, Store
from assisthub_core.ui26_task_restore import TrackingCore

NOW = datetime(2026, 10, 26, tzinfo=timezone.utc)
IDENTITY = {'authenticated': True, 'principal': 'owner-a', 'profile': 'personal'}

class TaskRestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'core.db'
        self.store = Store(self.db, Path(self.tmp.name) / 'blobs')
        schema = Path(tasks.__file__).with_name('ui26_schema_mimi_tasks.sql').read_text()
        # I0 registers this fragment as schema_vN.sql. Match the actual SQL,
        # not a fixed version or table name, and let Store own registered DDL.
        registered = [version for version, path in MIGRATIONS
                      if path.read_text().strip() == schema.strip()]
        if registered:
            applied = int(self.store.conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()[0])
            self.assertGreaterEqual(applied, max(registered))
        else:
            # Feature-only baseline: apply the unregistered pending fragment
            # without changing Store's real schema version or masking errors.
            self.store.conn.executescript(schema)
        self.core = TrackingCore({('owner-a', 'personal'): self.store}, clock=lambda: NOW)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def cmd(self, command, **args):
        return self.core.call(command, args, IDENTITY)

    def read(self):
        return self.core.call('get_task_tracking', {}, IDENTITY)

    def task(self):
        return self.cmd('record_task', title='references')['task']

    def test_complete_reopen_and_late_retry_are_persistent(self):
        task = self.task()
        args = {'task_id': task['task_id'], 'expected_version': 1, 'request_key': 'complete-1'}
        done = self.cmd('complete_task', **args)['task']
        self.assertFalse(self.cmd('complete_task', **args)['applied'])
        self.assertEqual(self.read()['tasks'][0]['status'], 'done')
        reopened = self.cmd('reopen_task', task_id=task['task_id'], expected_version=done['version'], request_key='reopen-1')
        self.assertTrue(reopened['applied'])
        self.assertIsNone(reopened['task']['completed_at'])
        replay = self.cmd('complete_task', **args)
        self.assertEqual((replay['applied'], replay['reason'], replay['task']['status']), (False,'already_recorded','open'))
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM task_events').fetchone()[0], 3)
        self.store.close()
        self.store = Store(self.db, Path(self.tmp.name) / 'blobs')
        self.core.stores[('owner-a','personal')] = self.store
        self.assertEqual(self.read()['tasks'][0]['status'],'open')
        self.assertEqual(self.cmd('reopen_task',task_id=task['task_id'],expected_version=2,request_key='reopen-1')['reason'],'already_recorded')

    def test_stale_version_and_reused_key_cannot_overwrite(self):
        task = self.task()
        self.cmd('complete_task', task_id=task['task_id'], expected_version=1, request_key='complete')
        self.assertEqual(self.cmd('reopen_task', task_id=task['task_id'], expected_version=1, request_key='stale')['reason'],'version_conflict')
        self.assertEqual(self.cmd('reopen_task', task_id=task['task_id'], expected_version=2, request_key='complete')['reason'],'request_conflict')
        self.assertEqual(self.read()['tasks'][0]['status'], 'done')

    def test_snooze_reschedule_retries_and_readback(self):
        task = self.task()
        args = dict(task_id=task['task_id'],until='2026-10-28',expected_version=1,request_key='snooze')
        self.assertTrue(self.cmd('snooze',**args)['applied'])
        self.assertEqual(self.cmd('snooze',**args)['reason'],'already_recorded')
        moved = self.cmd('reschedule_task',task_id=task['task_id'],due='2026-11-02',expected_version=2,request_key='move')['task']
        self.assertEqual((moved['version'],moved['due_kind']),(3,'date'))
        self.assertEqual(self.read()['task_groups']['snoozed'][0]['task_id'],task['task_id'])

    def test_reopen_restores_only_untouched_day_plans(self):
        task = self.task()
        first = day_plans.insert(self.store.conn,task['task_id'],'2026-10-27',30,'locked','test-run',NOW)
        second = day_plans.insert(self.store.conn,task['task_id'],'2026-10-28',30,'planned','test-run',NOW)
        self.cmd('complete_task',task_id=task['task_id'],expected_version=1,request_key='done')
        self.store.conn.execute('UPDATE day_plans SET updated_at=? WHERE plan_id=?', ((NOW+timedelta(minutes=1)).isoformat(),second))
        result=self.cmd('reopen_task',task_id=task['task_id'],expected_version=2,request_key='undo')
        self.assertEqual(result['restored_plan_ids'],[first])
        self.assertEqual(dict(self.store.conn.execute('SELECT plan_id,status FROM day_plans')), {first:'locked',second:'done'})

    def test_waiting_five_groups_and_restore(self):
        items=[]
        for title,status in [('quiet','waiting'),('received','received'),('needs','needs_more'),('waiting','waiting'),('overdue','waiting')]:
            item=self.cmd('record_waiting',subject=title,counterparty='Tutor',channel='email',
                          expect_by='2026-10-20' if title=='overdue' else None,request_key='record-'+title)['waiting']
            if status!='waiting':
                item=self.cmd('update_waiting',waiting_id=item['waiting_id'],status=status,expected_version=item['version'],request_key='status-'+title)['waiting']
            if title=='quiet':
                self.store.conn.execute('UPDATE waiting SET last_event_at=? WHERE waiting_id=?',((NOW-timedelta(days=6)).isoformat(),item['waiting_id']))
            items.append(item)
        groups=self.read()['waiting_groups']
        self.assertTrue(all(len(groups[name])==1 for name in ('overdue','quiet','waiting','needs_more','received')))
        waiting=items[1]
        closed=self.cmd('update_waiting',waiting_id=waiting['waiting_id'],status='done',expected_version=waiting['version'],request_key='w-close')['waiting']
        self.assertEqual(len(self.read()['waiting']),5)
        self.assertEqual(next(w for w in self.read()['waiting'] if w['waiting_id']==waiting['waiting_id'])['restore_status'],'received')
        restored=self.cmd('update_waiting',waiting_id=waiting['waiting_id'],status='waiting',expected_version=closed['version'],request_key='w-open')['waiting']
        self.assertIsNone(restored['closed_at'])
        self.assertEqual(restored['status'],'waiting')

    def test_reminder_pause_resume_keeps_asset_facts(self):
        asset=self.cmd('record_subscription',service_name='VPN',status='active',renewal_at='2026-11-02T00:00:00+08:00',
                       recurring_amount_minor=900,billing_currency='USD',source_ref='manual:test',request_key='asset')['asset']
        before=self.read()['subscriptions']['assets'][0]
        reminder=self.cmd('manage_subscription_reminder',action='create',asset_id=asset['asset_id'],lead_days=3,request_key='r-create')['reminder']
        args=dict(action='pause',reminder_id=reminder['reminder_id'],expected_version=1,request_key='pause')
        self.assertTrue(self.cmd('manage_subscription_reminder',**args)['applied'])
        self.assertEqual(self.cmd('manage_subscription_reminder',**args)['reason'],'already_recorded')
        self.assertEqual(self.read()['reminders'][0]['status'],'paused')
        restored=self.cmd('manage_subscription_reminder',action='resume',reminder_id=reminder['reminder_id'],expected_version=2,request_key='resume')['reminder']
        self.assertEqual(restored['status'],'active')
        self.assertEqual(self.read()['subscriptions']['assets'][0],before)

    def test_event_tracking_reversible_not_calendar_cancel(self):
        event=self.cmd('record_task',title='placeholder')['task']  # store unrelated task remains untouched
        native=self.store.command('record_event',dict(title='Tutor meeting',starts_at='2026-10-28T10:00:00+08:00',ends_at='2026-10-28T11:00:00+08:00'),NOW)['event']
        args=dict(event_id=native['event_id'],handled=True,expected_version=1,expected_revision=0,request_key='handled')
        self.assertTrue(self.cmd('manage_event_tracking',**args)['applied'])
        self.assertEqual(self.cmd('manage_event_tracking',**args)['reason'],'already_recorded')
        self.assertTrue(self.read()['events'][0]['tracking']['handled'])
        stale=self.cmd('manage_event_tracking',**dict(args,handled=False,request_key='stale'))
        self.assertEqual(stale['reason'],'version_conflict')
        self.cmd('manage_event_tracking',**dict(args,handled=False,expected_revision=1,request_key='undo-event'))
        replay=self.cmd('manage_event_tracking',**args)
        self.assertFalse(replay['tracking']['handled'])
        self.assertEqual(replay['event'],native)
        self.assertEqual(self.read()['tasks'][0]['task_id'],event['task_id'])

    def test_scope_denies_other_identity_and_profile(self):
        self.task()
        for who in ({'authenticated':False},dict(IDENTITY,principal='owner-b'),dict(IDENTITY,profile='work')):
            with self.assertRaises(PermissionError):
                self.core.call('get_task_tracking',{},who)

if __name__=='__main__': unittest.main()
