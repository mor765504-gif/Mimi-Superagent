from test_adapter import CoreCase, ROOT, NOW, IDENTITY
import sys
from server.features.mimi_today_brief.adapter import CalendarProjection
sys.path.append(str(ROOT / '.local/backend'))
from adapters.gcal_projection.projection import new_state
from adapters.gcal_projection.google import GooglePreconditionFailed

BINDING = {'host_ref':'isolated-host','account_ref':'isolated-account','calendar_id':'isolated-calendar'}

class CalendarTest(CoreCase):
    def setUp(self):
        super().setUp()
        self.state = new_state(BINDING)
        self.persisted=[]
        class Client:
            calendar_id='isolated-calendar'
            writes=0
            def insert(client,body):
                client.writes+=1
                client.current={**body,'etag':'"one"'}
                return dict(client.current)
            def get(client,gid):
                return dict(client.current)
            def update(client,gid,body,etag):
                client.sent_etag=etag
                raise GooglePreconditionFailed(412, 'etag changed')
            def delete(client,gid,etag):
                raise AssertionError('unexpected delete')
        self.client=Client()
        self.calendar=CalendarProjection({('test-owner','test-profile'):{'load':lambda:self.state,
            'client':self.client,'identity_provider':lambda client:BINDING,
            'persist':lambda state:self.persisted.append(__import__('copy').deepcopy(state))}},clock=lambda:NOW)
        self.adapter.calendar=self.calendar

    def test_real_projection_keeps_binding_etag_and_412_drift(self):
        event=self.adapter.command('record_event',{'title':'calendar meeting',
            'starts_at':'2026-10-26T09:00:00+08:00','ends_at':'2026-10-26T10:00:00+08:00'},IDENTITY)['data']['event']
        first=self.adapter.projection('reconcile',IDENTITY)
        self.assertEqual(first['created'],1)
        self.assertEqual(first['binding'],BINDING)
        self.assertEqual(first['events']['event:'+event['event_id']]['etag'],'"one"')
        # Change desired title using an isolated existing Core row, not duplicate projection logic.
        self.store.conn.execute('UPDATE events SET title=? WHERE event_id=?',('edited Core title',event['event_id']))
        self.store.conn.commit()
        second=self.adapter.projection('reconcile',IDENTITY)
        self.assertEqual(second['updated'],0)
        self.assertEqual(second['drift'][0]['kind'],'etag_changed_during_write')
        self.assertEqual(self.client.sent_etag,'"one"')
        readback=self.adapter.projection('read',IDENTITY)
        self.assertIn('event:'+event['event_id'],readback['drift'])
        self.assertTrue(self.persisted)

    def test_wrong_calendar_identity_prevents_provider_write(self):
        from adapters.gcal_projection.projection import BindingError
        self.state['binding']={**BINDING,'account_ref':'other-account'}
        with self.assertRaises(BindingError):
            self.adapter.projection('reconcile',IDENTITY)
        self.assertEqual(self.client.writes,0)
