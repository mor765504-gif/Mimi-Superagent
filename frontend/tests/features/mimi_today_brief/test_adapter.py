import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.extend([str(ROOT), str(ROOT.parent), str(ROOT.parent / 'core')])
from core.tests.authority_fixture import trusted_tools
from server.features.mimi_today_brief.adapter import BriefAdapter, BoundCoreTools
from assisthub_core import store
from assisthub_core.tools.registry import ToolContext
from datetime import datetime, timezone
import tempfile

NOW = datetime(2026, 10, 25, 23, 30, tzinfo=timezone.utc)
IDENTITY = dict(authenticated=True, principal='test-owner', profile='test-profile')

class CoreCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = store.Store(Path(self.temp.name)/'core.db', Path(self.temp.name)/'blobs')
        self.core = BoundCoreTools({('test-owner', 'test-profile'): ToolContext(
            lambda: store.open_reader(self.store.db_path), {}, now=lambda:NOW,
            command=self.store.command, owner_ref='test-owner', scope='test-profile',
            **trusted_tools(principal='test-owner', scope='test-profile'))})
        self.adapter = BriefAdapter(self.core, clock=lambda:NOW)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

class AdapterTest(CoreCase):
    def test_real_core_summary_date_unknown_and_receipt_refresh(self):
        task = self.store.command('record_task', {'title':'due today', 'due':'2026-10-26'}, NOW)['task']
        before = self.adapter.today(IDENTITY)
        self.assertEqual(before['date'], '2026-10-26')
        self.assertEqual(before['tasks']['today'][0]['task_id'], task['task_id'])
        self.assertEqual(before['feed']['status'], 'unavailable')
        self.assertIsNone(before['feed'].get('unread_count'))
        self.store.command('complete_task', {'task_id':task['task_id'], 'expected_version':task['version']}, NOW)
        self.assertEqual(self.adapter.today(IDENTITY)['tasks']['today'], [])


class PermissionsAndScheduleTest(CoreCase):
    def test_identity_and_scope_cannot_come_from_payload(self):
        from server.shared.transport import ApiError
        for identity in ({}, {**IDENTITY, 'principal':'other'}):
            with self.assertRaises(ApiError):
                self.adapter.schedule(identity)
        with self.assertRaises(ApiError):
            self.adapter.command('record_event', {'title':'forged','principal':'other'}, IDENTITY)

    def test_real_events_idempotency_version_and_overlap_receipts(self):
        args = {'title':'meeting','starts_at':'2026-10-26T09:00:00+08:00',
                'ends_at':'2026-10-26T10:00:00+08:00','request_key':'request-one'}
        first = self.adapter.command('record_event', args, IDENTITY)['data']
        replay = self.adapter.command('record_event', args, IDENTITY)['data']
        self.assertTrue(first['applied'])
        self.assertEqual(replay['reason'], 'already_recorded')
        event_id = first['event']['event_id']
        overlap = self.adapter.command('record_event', {**args, 'title': 'overlap', 'request_key': 'two'}, IDENTITY)['data']
        self.assertEqual(overlap['conflicts'][0]['event_id'], event_id)
        from server.shared.transport import ApiError
        with self.assertRaises(ApiError) as invalid:
            self.adapter.command('confirm_event', {'event_id':event_id,'expected_version':0}, IDENTITY)
        self.assertEqual((invalid.exception.status, invalid.exception.code), (400, 'INVALID_BODY'))
        cancelled = self.adapter.command('cancel_event', {'event_id': event_id, 'expected_version': 1}, IDENTITY)['data']
        self.assertTrue(cancelled['applied'])
        conflict = self.adapter.command('confirm_event', {'event_id': event_id, 'expected_version': 1}, IDENTITY)['data']
        self.assertEqual(conflict['reason'],'version_conflict')
        rows = self.adapter.schedule(IDENTITY)['data']['commitments']
        self.assertNotIn(event_id,[row['event_id'] for row in rows])
        self.assertEqual([row['title'] for row in rows], ['overlap'])

    def test_real_day_plan_minutes_move_and_last_run(self):
        task = self.store.command('record_task', {'title':'ninety minutes','due':'2026-10-27',
                                  'estimate_minutes':90}, NOW)['task']
        self.store.command('update_task', {'task_id':task['task_id'], 'estimate_minutes':90, 'expected_version':task['version']}, NOW)
        result = self.adapter.command('plan_schedule', {'horizon_days':7}, IDENTITY)
        self.assertEqual(result['status'],'ok')
        projection = self.adapter.schedule(IDENTITY)['data']
        self.assertIsNotNone(projection['last_plan_run'])
        self.assertEqual(self.adapter.today(IDENTITY)['schedule']['last_plan_run'],projection['last_plan_run'])
        pieces = [p for rows in projection['day_plans'].values() for p in rows if p['task_id']==task['task_id']]
        self.assertEqual(sum(p['minutes'] for p in pieces),90)
        source = pieces[0]['plan_date']
        target = '2026-10-29'
        moved = self.adapter.command('move_day_plan', {'task_id':task['task_id'], 'from_date':source,'to_date':target}, IDENTITY)['data']
        self.assertTrue(moved['applied'])
        after = self.adapter.schedule(IDENTITY)['data']['day_plans']
        self.assertTrue(any(p['task_id']==task['task_id'] for p in after[target]))

    def test_waiting_received_retains_native_status_and_date(self):
        w = self.store.command('record_waiting', {'subject':'reply','counterparty':'person','expect_by':'2026-10-26'}, NOW)['waiting']
        self.store.command('update_waiting', {'waiting_id':w['waiting_id'],'status':'received','expected_version':w['version']},NOW)
        row = self.adapter.today(IDENTITY)['waiting']['received'][0]
        self.assertEqual(row['status'],'received')
        self.assertEqual(row['expect_by'],'2026-10-26')

class ProviderTest(unittest.TestCase):
    def test_actual_u23_summary_contract_and_changed_steps(self):
        from server.features.mimi_today_brief.adapter import GoalsSummary
        class Goals:
            done = 1
            def call(self,op,payload,identity):
                self.args = op,payload,identity
                return {'goals':[{'goal_id':'stable-goal','title':'Goal','progress':{'total':3,'completed':self.done},'steps':[]}], 'goal_count':1}
        source=Goals(); adapter=BriefAdapter(goals=GoalsSummary(source,clock=lambda:NOW))
        self.assertEqual(adapter.today(IDENTITY)['goals']['items'][0]['remaining_steps'],2)
        source.done=2
        self.assertEqual(adapter.today(IDENTITY)['goals']['items'][0]['remaining_steps'],1)
        self.assertEqual(source.args,('summary',{},IDENTITY))

    def test_hermes_real_path_job_binding_and_native_schedule(self):
        from server.features.mimi_today_brief.adapter import HermesMorningJob
        class Transport:
            def request(self,service,path,**kwargs):
                self.args=service,path,kwargs
                return {'job':{'id':'native-id','schedule':'45 7 * * 1-5','enabled':False}}
        source=Transport()
        job=HermesMorningJob(source,{('test-owner','test-profile'):{'service':'hermes','job_id':'native-id'}},clock=lambda:NOW)
        result=job.read(IDENTITY)
        self.assertEqual(source.args,('hermes','/api/jobs/native-id',{'headers':None}))
        self.assertEqual(result['job']['schedule'],'45 7 * * 1-5')
        self.assertFalse(result['job']['enabled'])

    def test_source_failure_is_not_empty_or_cached_success(self):
        class Feed:
            fail=False
            def read(self,identity):
                if self.fail: raise OSError('source stopped')
                return {'status':'ok','as_of':NOW.isoformat(),'unread_count':4,'items':[],'version':2}
        source=Feed(); adapter=BriefAdapter(feed=source)
        self.assertEqual(adapter.today(IDENTITY)['feed']['unread_count'],4)
        source.fail=True
        result=adapter.today(IDENTITY)['feed']
        self.assertEqual(result['status'],'unavailable')
        self.assertNotIn('unread_count',result)
