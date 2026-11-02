"""Portable UI adapter tests; fake host is not backend authority or durability."""
import unittest
from server.app import App, Request
from server.features.enterprise_finance import feature
from server.shared.transport import ApiError
BASE='/api/features/enterprise_finance/import/'
class FakeHost:
 def __init__(self):self.calls=[];self.effects=0
 def call(self,operation,body,auth):
  self.calls.append((operation,body,auth['profile']))
  if auth['profile']!='owner':raise PermissionError('private host data')
  if operation=='import_commit':self.effects+=1
  payload={'request_id':'r','state':'COMPLETE','document_id':'d','revision':'v','attempt':1,'digest':'a'*64}
  return {'version':'c-f/1.0','outcome':'success','reason':None,'payload':payload}
class ImportBridge(unittest.TestCase):
 def setUp(self):
  self.host=FakeHost();self.profile='owner';self.app=App(services={'enterprise_finance':self.host});self.app.auth_provider=lambda _:{'authenticated':True,'principal':'p','profile':self.profile};feature.register(self.app)
 def request(self,action,body):return self.app.handle(Request('POST',BASE+action,{}, {},body))[1]
 def test_readonly_receipt_replay_never_commits(self):
  intent={'upload_key':'u','request_key':'k','pages':[44]};a=self.request('status',intent);b=self.request('status',intent);self.assertEqual(a,b);self.assertEqual(a['payload']['state'],'COMPLETE');self.assertEqual(self.host.effects,0);self.assertEqual([c[0] for c in self.host.calls],['import_status','import_status'])
 def test_malformed_request_never_reaches_host(self):
  for bad in [{'upload_key':'u','request_key':'k','pages':[True]},{'request_id':'r','selector':'foreign'},{'upload_key':'u','request_key':'k','pages':[44,44]}]:
   with self.subTest(bad=bad),self.assertRaises(ApiError) as error:self.request('status',bad)
   self.assertEqual(error.exception.status,400)
  self.assertEqual(self.host.calls,[])
 def test_foreign_profile_denial_is_opaque_and_has_no_effect(self):
  self.profile='foreign'
  with self.assertRaises(ApiError) as error:self.request('status',{'request_id':'r'})
  self.assertEqual(error.exception.status,403);self.assertNotIn('private',str(error.exception));self.assertEqual(self.host.effects,0)
if __name__=='__main__':unittest.main()
