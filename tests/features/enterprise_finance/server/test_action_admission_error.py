"""Finite code fixture at actual authenticated App boundary; no native backend."""
import unittest
from server.app import App,Request
from server.features.enterprise_finance.feature import HostFinance,register
from server.shared.transport import ApiError
BASE='/api/features/enterprise_finance/import/'
SECRET='private-selector token signer authenticated_action'
class FakeCoreError(Exception):
 def __init__(self,code):super().__init__(SECRET);self.code=code
class FakeAdmission:
 def __init__(self,error):self.error=error;self.calls=[]
 def admit(self,**kwargs):self.calls.append(kwargs);raise self.error
class AdmissionErrors(unittest.TestCase):
 def build(self,error,auth=None):
  self.core=[];self.admitter=FakeAdmission(error);self.app=App(services={'enterprise_finance':HostFinance(lambda *x:self.core.append(x),lambda _: 'private-selector',approval_actions=self.admitter)});self.app.set_auth_provider(lambda _:auth if auth is not None else {'authenticated':True,'principal':'p','profile':'q'});register(self.app)
 def req(self,op,body):return self.app.handle(Request('POST',BASE+op,{}, {},body))
 def test_finite_codes_on_both_approval_operations(self):
  for op in ('approve_read','approve_processing'):
   for code,status in [('SERVICE_REJECTED',403),('BAD_REQUEST',400),('SERVICE_UNAVAILABLE',503),('UNKNOWN_OP',503),('INTERNAL',503),('UNRECOGNIZED',503)]:
    with self.subTest(op=op,code=code):
     self.build(FakeCoreError(code))
     with self.assertRaises(ApiError) as e:self.req(op,{'request_id':'r'})
     self.assertEqual(e.exception.status,status);self.assertEqual(self.core,[]);self.assertEqual(len(self.admitter.calls),1)
     for part in ('private-selector','token','signer','authenticated_action'):self.assertNotIn(part,str(e.exception.payload()))
 def test_uncoded_runtime_and_permission(self):
  for error,status in [(RuntimeError(SECRET),503),(PermissionError(SECRET),403)]:
   self.build(error)
   with self.assertRaises(ApiError) as e:self.req('approve_read',{'request_id':'r'})
   self.assertEqual(e.exception.status,status);self.assertEqual(self.core,[]);self.assertNotIn('private-selector',str(e.exception.payload()))
 def test_forged_request_never_calls_admission(self):
  self.build(FakeCoreError('SERVICE_REJECTED'))
  with self.assertRaises(ApiError) as e:self.req('approve_processing',{'request_id':'r','selector':'bad'})
  self.assertEqual(e.exception.status,400);self.assertEqual(self.admitter.calls,[]);self.assertEqual(self.core,[])
if __name__=='__main__':unittest.main()
