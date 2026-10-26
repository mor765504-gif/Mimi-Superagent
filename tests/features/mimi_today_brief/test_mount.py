from test_adapter import CoreCase, ROOT, NOW, IDENTITY
import sys
from server.app import App, Request
from server.features.mimi_today_brief.feature import register, BASE
from server.shared.transport import ApiError

class MountTest(CoreCase):
    def setUp(self):
        super().setUp()
        self.app = App(root=ROOT,services={'mimi_today_brief':self.adapter})
        self.app.set_auth_provider(lambda request:IDENTITY)
        register(self.app)

    def request(self,path,method='GET',body=None):
        return self.app.handle(Request(method,BASE+path,{}, {},body))

    def test_registered_browser_routes_use_real_core_writer_and_readback(self):
        status,result=self.request('/schedule/record_event','POST',{'title':'route meeting',
            'starts_at':'2026-10-26T09:00:00+08:00','ends_at':'2026-10-26T10:00:00+08:00'})
        self.assertEqual(status,200)
        self.assertTrue(result['data']['applied'])
        event_id=result['data']['event']['event_id']
        self.assertEqual(self.request('/today')[1]['schedule']['today_commitments'][0]['event_id'],event_id)
        self.assertEqual(self.request('/schedule')[1]['data']['commitments'][0]['event_id'],event_id)
        self.request('/schedule/cancel_event','POST',{'event_id':event_id})
        self.assertEqual(self.request('/schedule')[1]['data']['commitments'],[])

    def test_no_browser_identity_or_calendar_target_override(self):
        with self.assertRaises(ApiError) as raised:
            self.request('/schedule/record_event','POST',{'principal':'other'})
        self.assertEqual(raised.exception.code,'HOST_IDENTITY_ONLY')
        with self.assertRaises(ApiError) as raised:
            self.request('/calendar/reconcile','POST',{'calendar_id':'primary'})
        self.assertEqual(raised.exception.code,'HOST_CALENDAR_ONLY')
        self.app.auth_provider=lambda request:None
        with self.assertRaises(ApiError) as raised:
            self.request('/today')
        self.assertEqual(raised.exception.status,401)

    def test_invalid_body_and_missing_calendar_are_truthful(self):
        with self.assertRaises(ApiError) as raised:
            self.request('/schedule/record_event','POST',[])
        self.assertEqual(raised.exception.status,400)
        with self.assertRaises(ApiError) as raised:
            self.request('/calendar')
        self.assertEqual(raised.exception.status,503)
