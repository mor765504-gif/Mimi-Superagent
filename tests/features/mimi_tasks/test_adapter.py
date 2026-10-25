"""Mount routes -> thin adapter -> actual isolated Core store, trusted identity."""
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'
sys.path[:0]=[str(ROOT),str(I0),str(ROOT/'.local/backend/core'),str(ROOT/'.local/backend')]
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.mimi_tasks.feature import register
from assisthub_core.store import Store
from assisthub_core.ui26_task_restore import TrackingCore

AUTH={'authenticated':True,'principal':'alice','profile':'personal','allowed_sessions':[],'allowed_seats':[]}
NOW=datetime(2026,10,26,tzinfo=timezone.utc)

class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs')
        self.store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_mimi_tasks.sql').read_text())
        core=TrackingCore({('alice','personal'):self.store},clock=lambda:NOW)
        self.app=App(ROOT,services={'ui26.task_core':core})
        self.app.set_auth_provider(lambda request:AUTH)
        register(self.app)

    def tearDown(self):
        self.store.close();self.tmp.cleanup()

    def request(self,method,path,body=None):
        return self.app.handle(Request(method,'/api/features/mimi_tasks/'+path,{}, {},body))[1]

    def command(self,name,**args):
        return self.request('POST','commands/'+name,args)

    def test_full_mount_read_complete_restore_reload(self):
        task=self.command('record_task',title='references',request_key='task')['task']
        rows=self.request('GET','items')['items']
        self.assertEqual(rows[0]['id'],'task:'+task['task_id'])
        self.assertFalse(rows[0]['done'])
        args=dict(task_id=task['task_id'],expected_version=1,request_key='done')
        self.command('complete_task',**args)
        self.assertTrue(self.request('GET','items')['items'][0]['done'])
        self.assertEqual(self.command('complete_task',**args)['reason'],'already_recorded')
        self.command('reopen_task',task_id=task['task_id'],expected_version=2,request_key='open')
        self.assertFalse(self.request('GET','items')['items'][0]['done'])
        self.assertEqual(self.command('complete_task',**args)['task']['status'],'open')

    def test_mutating_fields_identity_version_and_auth_boundaries(self):
        for payload,code in [({'task_id':'a','request_key':'r','expected_version':1,'principal':'bob'},'INVALID_COMMAND'),
                             ({'task_id':'a','request_key':'r'},'VERSION_REQUIRED'),
                             ({'task_id':'a','expected_version':1},'REQUEST_KEY_REQUIRED')]:
            with self.assertRaises(ApiError) as error:self.request('POST','commands/complete_task',payload)
            self.assertEqual(error.exception.code,code)
        self.app.auth_provider=lambda request:dict(AUTH,principal='bob')
        with self.assertRaises(ApiError) as error:self.request('GET','items')
        self.assertEqual(error.exception.status,403)
        self.app.auth_provider=lambda request:None
        with self.assertRaises(ApiError) as error:self.request('GET','items')
        self.assertEqual(error.exception.status,401)

    def test_all_four_types_and_original_id_mapping(self):
        self.command('record_task',title='task',request_key='t')
        waiting=self.command('record_waiting',subject='reply',counterparty='Tutor',channel='email',request_key='w')['waiting']
        event=self.store.command('record_event',dict(title='Meeting',starts_at='2026-10-28T10:00:00+08:00',ends_at='2026-10-28T11:00:00+08:00'),NOW)['event']
        asset=self.store.command('record_subscription',dict(service_name='VPN',status='active',renewal_at='2026-11-02T00:00:00+08:00',source_ref='manual:test',request_key='asset'),NOW)['asset']
        reminder=self.command('manage_subscription_reminder',action='create',asset_id=asset['asset_id'],lead_days=3,request_key='reminder')['reminder']
        items={row['domain']:row for row in self.request('GET','items')['items']}
        self.assertEqual(set(items),{'task','waiting','event','subscription'})
        self.assertEqual(items['waiting']['original_id'],waiting['waiting_id'])
        self.assertEqual(items['event']['original_id'],event['event_id'])
        self.assertEqual(items['subscription']['original_id'],reminder['reminder_id'])
        order=[row['id'] for row in self.request('GET','items')['items']]
        self.command('manage_event_tracking',event_id=event['event_id'],handled=True,expected_version=1,expected_revision=0,request_key='event-done')
        self.command('manage_subscription_reminder',action='pause',reminder_id=reminder['reminder_id'],expected_version=1,request_key='pause')
        items={row['domain']:row for row in self.request('GET','items')['items']}
        self.assertTrue(items['event']['done']);self.assertTrue(items['subscription']['done'])
        self.assertEqual([row['id'] for row in self.request('GET','items')['items']],order)
        self.assertEqual(items['event']['record']['status'],'confirmed')
        self.assertEqual(items['subscription']['renewal_at'],asset['renewal_at'])

    def test_missing_backend_is_truthful(self):
        app=App(ROOT);app.set_auth_provider(lambda request:AUTH);register(app)
        with self.assertRaises(ApiError) as error:app.handle(Request('GET','/api/features/mimi_tasks/items',{},{}))
        self.assertEqual(error.exception.code,'CORE_UNAVAILABLE')

if __name__=='__main__': unittest.main()
