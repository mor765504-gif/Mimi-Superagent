"""Actual new U01 consumer -> actual U02 membership gate on a Core temp Store.
The native HTTP opener is an explicit fixture. No real dispatch/model is bound.
"""
import io
import json
import sys
import unittest
from urllib.parse import urlsplit
import test_adapter as support
from test_adapter import ROOT, AUTH, App, Request, ApiError
import server.features
server.features.__path__.append(str(ROOT.parent/'U01/server/features'))
sys.path.insert(0,str(ROOT.parent/'U01/.local/backend'))
from server.features.target_role.feature import register as register_chat
from server.features.target_role.hermes import HermesClient
from server.features.groups.feature import authorize_session


class FixtureOpener:
    def __init__(self,native):self.native=native;self.calls=[]
    def open(self,request,timeout=None):
        self.calls.append(request.full_url)
        body=json.loads(request.data) if request.data else None
        result=self.native.request('hermes',urlsplit(request.full_url).path,request.method,body)
        return io.BytesIO(json.dumps(result).encode())


class ConsumerTests(unittest.TestCase):
    setUp=support.AdapterTests.setUp
    tearDown=support.AdapterTests.tearDown
    api=support.AdapterTests.api
    group=support.AdapterTests.group

    def bind_chat(self):
        client=HermesClient('http://127.0.0.1:18329')
        client.opener=FixtureOpener(self.hermes)
        self.app.services['target_role']={'hermes':client,'authorize_session':lambda auth,sid:authorize_session(self.app,auth,sid)}
        register_chat(self.app)
        return client

    def send(self,item,seat):
        return self.app.handle(Request('POST','/api/features/target_role/sessions/'+item['session_id']+'/chat/stream',{}, {},
            dict(message='Directed turn',seat_id=seat,expected_version='registry-fixture-v1',group_id=item['group_id'],group_expected_version=item['version'])))

    def test_actual_u01_endpoint_rejects_removed_member_before_native_admission(self):
        group=self.group()
        changed=self.api('PATCH','items/'+group['group_id'],dict(members=['seat.b'],expected_version=1,request_key='remove'))[1]['item']
        client=self.bind_chat()
        with self.assertRaises(ApiError) as denied:self.send(changed,'seat.a')
        self.assertEqual(denied.exception.code,'MEMBER_REMOVED')
        self.assertEqual(denied.exception.status,403)
        self.assertEqual(client.opener.calls,[],'rejection precedes any native chat/history request')

    def test_actual_u01_recursive_authorization_does_not_reenter_core_writer_lock(self):
        group=self.group();client=self.bind_chat()
        with self.assertRaises(ApiError) as unbound:self.send(group,'seat.a')
        # The real U01 consumer got through both identity checks and the U02
        # membership lock; it truthfully refused the absent real dispatcher.
        self.assertEqual(unbound.exception.code,'DISPATCH_UNBOUND')
        self.assertEqual(len(client.opener.calls),1,'only actual native history preflight, no chat send')
        self.assertEqual(len(self.core.call('list',{},AUTH)),1,'Core lock released after admission failure')
        self.assertFalse(authorize_session(self.app,{**AUTH,'principal':'mallory'},group['session_id']))

    def test_side_adapter_reuses_actual_u01_profile_bound_native_client(self):
        client=self.bind_chat()
        side=self.api('POST','sides',dict(name='Bound client side',request_key='side'))[1]['item']
        self.assertTrue(any(url.endswith('/api/sessions') for url in client.opener.calls))
        self.assertEqual(self.hermes.sessions[side['session_id']]['title'],'Bound client side')
        self.assertTrue(authorize_session(self.app,AUTH,side['session_id']))

if __name__=='__main__':unittest.main()
