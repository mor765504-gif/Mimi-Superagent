"""Actual I0 host + U11 adapter + Core authority with isolated SQLite only.

The Hermes transport below is a protocol fixture, never evidence of live Hermes.
"""
import importlib.util
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

LINE=Path(__file__).resolve().parents[3]
I0=LINE.parent/'I0'
sys.path.insert(0,str(I0))
from server.app import App, Request
from server.shared.transport import ApiError

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
patch=load('u11_backend',LINE/'.local/backend/deploy/hermes/patch_hermes_approval.py')
feature=load('u11_feature',LINE/'server/features/approval/feature.py')

class AdapterTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.conn=sqlite3.connect(Path(self.tmp.name)/'core.db',check_same_thread=False)
  self.conn.executescript((LINE/'.local/backend/core/assisthub_core/ui26_schema_approval.sql').read_text())
  self.native=[]
  outer=self
  class Transport:
   def request(self,service,path,method='GET',body=None):
    outer.native.append((service,path,method,body))
    return {'run_id':'run1','status':'stopping' if path.endswith('/stop') else 'accepted'}
  self.native_adapter=patch.NativeHermesApproval(Transport())
  self.service=patch.ApprovalAuthority(self.conn,approve=self.native_adapter.approve,stop=self.native_adapter.stop,clock=lambda:100)
  self.effects=[]
  self.service.bind_action('isolated-write',lambda args:self.effects.append(args) or {'receipt_id':'write1'})
  self.identity={'authenticated':True,'principal':'owner','profile':'school','allowed_sessions':['s1'],'allowed_seats':[]}
  self.app=App(services={'approval':self.service});self.app.set_auth_provider(lambda req:self.identity);feature.register(self.app)
  self.service.register_pending(self.identity,approval_id='a1',request_id='req1',session_id='s1',run_id='run1',message_id='m1',summary='isolated write',allowed_choices=['once','deny'],deadline=200,action_kind='isolated-write',action_args={'value':1})
 def tearDown(self):self.conn.close();self.tmp.cleanup()
 def request(self,method='GET',suffix='',body=None,query=None):
  return self.app.handle(Request(method,'/api/features/approval/items'+suffix,query or {'session_id':['s1'],'run_id':['run1']},{},body))
 def body(self,**overrides):return {'session_id':'s1','run_id':'run1','request_id':'req1','request_key':'k1','expected_version':1,**overrides}
 def test_native_approval_id_mapping_and_receipt_separation(self):
  code,a=self.request('POST','/a1/decision',self.body(choice='once'));self.assertEqual(code,200);self.assertEqual(a['status'],'authorized');self.assertIsNone(a['receipt'])
  self.assertEqual(self.native,[('hermes','/v1/runs/run1/approval','POST',{'choice':'once','request_id':'req1'})])
  self.request('POST','/a1/decision',self.body(choice='once'));self.assertEqual(len(self.native),1)
  self.service.execute('a1');_,a=self.request(suffix='/a1');self.assertEqual(a['receipt']['receipt_id'],'write1')
 def test_trusted_identity_not_body_and_foreign_run_rejected(self):
  for bad in [self.body(principal='other'),self.body(run_id='other'),self.body(session_id='other')]:
   with self.assertRaises(ApiError):self.request('POST','/a1/decision',{**bad,'choice':'once'})
  self.identity={**self.identity,'principal':'other'}
  with self.assertRaises(ApiError):self.request(suffix='/a1')
  self.assertEqual(self.native,[])
 def test_stop_native_run_and_request_key_conflict(self):
  _,a=self.request('POST','/a1/stop',self.body());self.assertEqual(a['run_status'],'stopping');self.assertEqual(self.native[0][1],'/v1/runs/run1/stop')
  with self.assertRaises(ApiError):self.request('POST','/a1/undo',self.body())
 def test_unavailable_has_no_sample_fallback_and_list_is_scoped(self):
  _,data=self.request();self.assertEqual(len(data['items']),1)
  self.app.services.clear()
  with self.assertRaisesRegex(ApiError,'not connected'):self.request()
 def test_denied_or_expired_undo_is_stable(self):
  _,a=self.request('POST','/a1/decision',self.body(choice='deny'))
  _,result=self.request('POST','/a1/undo',self.body(request_key='u1',expected_version=a['version']))
  self.assertEqual(result['status'],'denied');self.assertEqual(self.effects,[])

if __name__=='__main__':unittest.main()
