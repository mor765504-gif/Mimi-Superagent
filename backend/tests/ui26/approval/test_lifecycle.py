import importlib.util
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('approval_patch',ROOT/'deploy/hermes/patch_hermes_approval.py')
patch=importlib.util.module_from_spec(spec);spec.loader.exec_module(patch)

class LifecycleTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.conn=sqlite3.connect(Path(self.tmp.name)/'core.db',check_same_thread=False)
  self.conn.executescript((ROOT/'core/assisthub_core/ui26_schema_approval.sql').read_text())
  self.now=100.;self.native=[];self.effects=[]
  self.identity={'authenticated':True,'principal':'owner','profile':'school','allowed_sessions':['s1','s2']}
  def native(run,choice,request):self.native.append((run,choice,request));return {'status':'accepted'}
  self.service=patch.ApprovalAuthority(self.conn,approve=native,stop=lambda run:{'status':'stopping','run_id':run},clock=lambda:self.now)
  self.service.bind_action('test-write',lambda args:self.effects.append(args) or {'receipt_id':'effect1','detail':'persisted'},lambda args,receipt:{'status':'compensated','receipt_id':'undo1','detail':'restored'})
  self.a=self.service.register_pending(self.identity,approval_id='a1',request_id='q1',session_id='s1',run_id='r1',message_id='m1',summary='write',allowed_choices=['once','deny'],deadline=120,action_kind='test-write',action_args={'value':1})
 def tearDown(self):self.conn.close();self.tmp.cleanup()
 def call(self,op='decision',key='k1',version=1,**extra):
  return self.service.call(op,{'approval_id':'a1','session_id':'s1','run_id':'r1','request_id':'q1','request_key':key,'expected_version':version,**extra},self.identity)
 def test_authorization_execution_receipt_and_duplicate(self):
  a=self.call(choice='once');self.assertEqual(a['status'],'authorized');self.assertIsNone(a['receipt'])
  self.call(choice='once');self.assertEqual(len(self.native),1)
  a=self.service.execute('a1');self.assertEqual(a['receipt']['receipt_id'],'effect1')
  self.service.execute('a1');self.assertEqual(len(self.effects),1)
  self.assertEqual(self.service.read('a1',self.identity)['status'],'succeeded')
 def test_pending_and_authorized_undo_prevent_effect(self):
  a=self.call('undo');self.assertEqual(a['status'],'cancelled');self.service.execute('a1');self.assertEqual(self.effects,[])
  self.assertEqual(self.native,[('r1','deny','q1')])
 def test_authorized_undo_race_and_compensation(self):
  a=self.call(choice='once');a=self.call('undo','undo',a['version']);self.service.execute('a1');self.assertEqual(self.effects,[])
 def test_compensation_preserves_original_and_deduplicates(self):
  self.call(choice='once');a=self.service.execute('a1');receipt=a['receipt']
  result=self.call('undo','undo',a['version']);self.assertEqual(result['status'],'succeeded');self.assertEqual(result['receipt'],receipt)
  self.assertEqual(result['undo']['status'],'compensated');self.assertEqual(self.call('undo','undo',a['version'])['undo'],result['undo'])
 def test_expiry_version_identity_room_and_key_conflicts(self):
  self.now=121;a=self.call(choice='once');self.assertEqual(a['status'],'expired');self.assertEqual(self.native,[])
  with self.assertRaises(patch.ApprovalError):self.call(choice='always',key='other')
  bad={**self.identity,'principal':'other'}
  with self.assertRaises(patch.ApprovalError):self.service.read('a1',bad)
 def test_stop_targets_original_run(self):
  a=self.call('stop');self.assertEqual(a['run_status'],'stopping');self.assertEqual(a['status'],'pending')
 def test_failure_is_not_success_and_irreversible_is_truthful(self):
  self.service.bind_action('test-write',lambda args:{'receipt_id':'fail1','status':'failed'})
  self.call(choice='once');a=self.service.execute('a1');self.assertEqual(a['status'],'failed');self.assertEqual(a['receipt']['status'],'failed')
  a=self.call('undo','undo',a['version']);self.assertEqual(a['undo']['status'],'irreversible');self.assertEqual(a['status'],'failed')
 def test_restart_never_replays_uncertain_execution(self):
  self.call(choice='once')
  self.conn.execute("UPDATE ui26_approvals SET status='executing' WHERE approval_id='a1'");self.conn.commit()
  fresh=patch.ApprovalAuthority(self.conn,approve=lambda *a:None,stop=lambda *a:None,clock=lambda:self.now)
  a=fresh.execute('a1');self.assertEqual(a['status'],'executing');self.assertEqual(self.effects,[])

if __name__=='__main__':unittest.main()

class FailureBoundaryTest(unittest.TestCase):
 setUp=LifecycleTest.setUp
 tearDown=LifecycleTest.tearDown
 call=LifecycleTest.call
 def test_native_failure_is_unknown_and_cannot_be_replayed(self):
  def fail(*args):self.native.append(args);raise TimeoutError('lost ack')
  self.service.approve=fail
  with self.assertRaises(patch.ApprovalError):self.call(choice='once')
  a=self.service.read('a1',self.identity);self.assertEqual(a['status'],'unknown')
  self.call(choice='once');self.assertEqual(len(self.native),1)
  a=self.call('undo','u1',a['version']);self.assertEqual(a['undo']['status'],'unknown')
  self.service.execute('a1');self.assertEqual(self.effects,[])
 def test_native_success_cannot_override_failed_action_receipt(self):
  self.service.bind_action('test-write',lambda args:{'receipt_id':'failed1','status':'failed'})
  self.call(choice='once');a=self.service.execute('a1');self.assertEqual(a['status'],'failed')
 def test_action_exception_is_unknown_and_blocks_premature_undo(self):
  def boom(args):raise RuntimeError('test failure')
  self.service.bind_action('test-write',boom)
  self.call(choice='once');a=self.service.execute('a1')
  self.assertEqual(a['status'],'unknown');self.assertEqual(a['receipt']['status'],'unknown');self.assertIsNone(a['receipt']['receipt_id'])
  a=self.call('undo','u-unknown',a['version']);self.assertEqual(a['undo']['status'],'unknown');self.assertEqual(a['status'],'unknown')
 def test_room_and_payload_immutability(self):
  with self.assertRaises(patch.ApprovalError):
   self.service.register_pending(self.identity,approval_id='room',request_id='qr',session_id='s1',run_id='rr',message_id='mr',summary='room',allowed_choices=['once','always','deny'],deadline=120,action_kind='test-write',action_args={},room=True)
  with self.assertRaises(patch.ApprovalError):
   self.service.register_pending(self.identity,approval_id='a1',request_id='q1',session_id='s1',run_id='r1',message_id='m1',summary='changed',allowed_choices=['once','deny'],deadline=120,action_kind='test-write',action_args={'value':2})
