"""Actual I0 host + U11 adapter + Core authority with isolated SQLite only.

The Hermes transport below is a protocol fixture, never evidence of live Hermes.
"""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

FRONTEND = Path(__file__).resolve().parents[3]
ROOT = FRONTEND.parent
sys.path[:0] = [str(FRONTEND), str(ROOT), str(ROOT / 'core')]
from adapters.plugin_gateway.security.revocation import RevocationFence
from deploy.hermes import patch_hermes_approval as patch
from server.app import App, Request
from server.auth.host import HostSessions
from server.features.approval import feature
from server.shared.transport import ApiError

class AdapterTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.conn=sqlite3.connect(Path(self.tmp.name)/'core.db',check_same_thread=False)
  self.conn.executescript((ROOT/'core/assisthub_core/ui26_schema_approval.sql').read_text())
  self.native=[]
  self.fence=RevocationFence()
  outer=self
  class Transport:
   def request(self,service,path,method='GET',body=None):
    outer.native.append((service,path,method,body))
    return {'run_id':'run1','status':'stopping' if path.endswith('/stop') else 'accepted'}
  self.native_adapter=patch.NativeHermesApproval(Transport())
  self.service=patch.ApprovalAuthority(self.conn,approve=self.native_adapter.approve,stop=self.native_adapter.stop,clock=lambda:100,revocation_fence=self.fence)
  self.effects=[]
  self.service.bind_action('isolated-write',lambda args:self.effects.append(args) or {'receipt_id':'write1'})
  self.identity={'authenticated':True,'principal':'owner','profile':'school','allowed_sessions':['s1'],'allowed_seats':[]}
  self.app=App(services={'approval':self.service});self.app.set_auth_provider(lambda req:self.identity);feature.register(self.app)
  self.service.register_pending(self.identity,approval_id='a1',request_id='req1',session_id='s1',run_id='run1',message_id='m1',summary='isolated write',allowed_choices=['once','deny'],deadline=200,action_kind='isolated-write',action_args={'value':1},generation=7,grant_id='grant1',installation_id='inst1')
 def tearDown(self):self.conn.close();self.tmp.cleanup()
 def request(self,method='GET',suffix='',body=None,query=None):
  return self.app.handle(Request(method,'/api/features/approval/items'+suffix,query or {'session_id':['s1'],'run_id':['run1']},{},body))
 def body(self,**overrides):return {'session_id':'s1','run_id':'run1','request_id':'req1','request_key':'k1','expected_version':1,**overrides}
 def bound(self,operation,**overrides):
  body=self.body(**{'expected_generation':7,**overrides})
  fields=[operation,'a1',body['session_id'],body['run_id'],body['request_id'],
          body['request_key'],body['expected_version'],body['expected_generation'],body.get('choice')]
  body['body_hash']=hashlib.sha256(json.dumps(fields,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
  return body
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
  _,a=self.request('POST','/a1/stop',self.body());self.assertEqual(a['run_status'],'stopping');self.assertEqual(self.native[-1][1],'/v1/runs/run1/stop')
  with self.assertRaises(ApiError):self.request('POST','/a1/undo',self.body())
 def test_unavailable_has_no_sample_fallback_and_list_is_scoped(self):
  _,data=self.request();self.assertEqual(len(data['items']),1)
  self.app.services.clear()
  with self.assertRaisesRegex(ApiError,'temporarily unavailable'):self.request()
 def test_denied_or_expired_undo_is_stable(self):
  _,a=self.request('POST','/a1/decision',self.body(choice='deny'))
  _,result=self.request('POST','/a1/undo',self.body(request_key='u1',expected_version=a['version']))
  self.assertEqual(result['status'],'denied');self.assertEqual(self.effects,[])

 def test_exact_bound_retry_and_generation_fence(self):
  body=self.bound('decision',choice='once')
  self.assertEqual(self.request('POST','/a1/decision',body)[1]['status'],'authorized')
  self.assertEqual(self.request('POST','/a1/decision',body)[1]['status'],'authorized')
  self.assertEqual(len(self.native),1)
  self.fence.fence_generation('inst1',7)
  replay=self.request('POST','/a1/decision',body)[1]
  self.assertEqual(replay['status'],'cancelled')
  self.assertEqual(self.service.execute('a1')['status'],'cancelled')
  self.assertEqual(self.effects,[])

 def test_legacy_client_is_bound_and_preexisting_exact_retry_is_preserved(self):
  prior=self.body(choice='once',request_key='stored-before-upgrade')
  self.service.call('decision',{'approval_id':'a1',**prior},self.identity)
  self.assertEqual(self.request('POST','/a1/decision',prior)[1]['status'],'authorized')
  self.assertEqual(len(self.native),1)
  with self.assertRaises(ApiError) as conflict:
   self.request('POST','/a1/decision',{**prior,'choice':'deny'})
  self.assertEqual(conflict.exception.code,'REQUEST_KEY_CONFLICT')

  version=self.service.read('a1',self.identity)['version']
  revoke=self.body(request_key='legacy-revoke',expected_version=version)
  self.assertEqual(self.request('POST','/a1/undo',revoke)[1]['status'],'cancelled')
  stored=self.conn.execute('SELECT fingerprint FROM ui26_approval_requests WHERE request_key=?',
                           ('legacy-revoke',)).fetchone()[0]
  bound={'approval_id':'a1',**self.bound('undo',request_key='legacy-revoke',expected_version=version)}
  expected=hashlib.sha256(json.dumps(['undo',bound],sort_keys=True,separators=(',',':')).encode()).hexdigest()
  self.assertEqual(stored,expected)

 def test_changed_body_stale_generation_and_partial_binding_fail_closed(self):
  bound=self.bound('decision',choice='once')
  wrong_generation=self.bound('decision',choice='once',expected_generation=6)
  cases=[
   ({**bound,'choice':'deny'},'BODY_HASH_MISMATCH'),
   ({**bound,'request_key':'different'},'BODY_HASH_MISMATCH'),
   ({**bound,'run_id':'different'},'BODY_HASH_MISMATCH'),
   (self.bound('decision',choice='once',expected_version=2),'VERSION_CONFLICT'),
   (wrong_generation,'GENERATION_CONFLICT'),
   ({key:value for key,value in bound.items() if key!='body_hash'},'INVALID_BINDING'),
  ]
  for body,code in cases:
   with self.subTest(code=code), self.assertRaises(ApiError) as raised:
    self.request('POST','/a1/decision',body)
   self.assertEqual(raised.exception.code,code)
  self.assertEqual(self.native,[])
  self.assertEqual(self.effects,[])

 def test_host_model_actor_is_rejected_even_after_auth_normalization(self):
  self.identity['actor']='model'
  for provider in (lambda req:self.identity, HostSessions(lambda req:'verified',lambda _:self.identity)):
   self.app.auth_provider=provider
   for operation,extra in [('decision',{'choice':'once'}),('undo',{}),('stop',{})]:
    with self.subTest(operation=operation), self.assertRaises(ApiError) as raised:
     self.request('POST','/a1/'+operation,self.bound(operation,**extra))
    self.assertEqual(raised.exception.status,403)
  self.assertEqual(self.native,[])
  self.identity['actor']='user'
  with self.assertRaises(ApiError) as raised:
   self.request('POST','/a1/decision',{**self.bound('decision',choice='once'),'actor':'user'})
  self.assertEqual(raised.exception.code,'INVALID_FIELDS')

 def assert_closed(self, operation, expected_status, **payload):
  body=self.bound(operation, request_key='close', **payload)
  result=self.request('POST','/a1/'+operation,body)[1]
  self.assertEqual(result['status'],expected_status)
  native_count=len(self.native)
  self.assertEqual(self.request('POST','/a1/'+operation,body)[1],result)
  self.assertEqual(len(self.native),native_count)
  self.assertEqual(self.service.execute('a1')['status'],expected_status)
  self.assertEqual(self.effects,[])
  self.assertFalse(self.fence.is_grant_revoked('grant1'))

 def test_deny_closes_approval_without_revoking_shared_grant(self):
  self.assert_closed('decision','denied',choice='deny')

 def test_revoke_closes_approved_action_without_revoking_shared_grant(self):
  approved=self.request('POST','/a1/decision',self.bound('decision',choice='once'))[1]
  self.assert_closed('undo','cancelled',expected_version=approved['version'])

 def test_stop_closes_approved_action_before_native_dispatch(self):
  def stop(run_id):
   self.assertEqual(self.service.execute('a1')['status'],'cancelled')
   return self.native_adapter.stop(run_id)
  self.service.stop=stop
  approved=self.request('POST','/a1/decision',self.bound('decision',choice='once'))[1]
  self.assert_closed('stop','cancelled',expected_version=approved['version'])
  self.assertEqual(self.native[-1][1],'/v1/runs/run1/stop')

 def test_stop_unknown_stays_closed_and_exact_retry_does_not_resend(self):
  def stop(run_id):
   self.native_adapter.stop(run_id)
   raise OSError('native transport failed after dispatch')
  self.service.stop=stop
  body=self.bound('stop')
  with self.assertRaises(ApiError) as raised:
   self.request('POST','/a1/stop',body)
  self.assertEqual(raised.exception.code,'NATIVE_OUTCOME_UNKNOWN')
  result=self.request('POST','/a1/stop',body)[1]
  self.assertEqual((result['status'],result['run_status']),('cancelled','stop_unknown'))
  self.assertEqual(sum(call[1].endswith('/stop') for call in self.native),1)
  self.assertEqual(self.service.execute('a1')['status'],'cancelled')

 def test_transport_error_copy_omits_internal_message(self):
  def fail(*args):
   raise ApiError(403,'INTERNAL_PRIVATE_CODE','PRIVATE_ENGINEERING_MESSAGE')
  self.service.call=fail
  with self.assertRaises(ApiError) as error:
   self.request()
  self.assertNotIn('PRIVATE',str(error.exception))
  self.assertIn('permission',str(error.exception))

if __name__=='__main__':unittest.main()
