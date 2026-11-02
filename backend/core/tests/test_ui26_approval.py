"""Approval authority on the existing real Core Store; no private stores."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'core'))
from assisthub_core.store import Store
spec=importlib.util.spec_from_file_location('u11_patch',ROOT/'deploy/hermes/patch_hermes_approval.py')
patch=importlib.util.module_from_spec(spec);spec.loader.exec_module(patch)

class CoreApprovalTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs')
  with self.store._lock:self.store.conn.executescript((ROOT/'core/assisthub_core/ui26_schema_approval.sql').read_text())
  self.effects=[];self.native=[]
  self.identity={'authenticated':True,'principal':'owner','profile':'school','allowed_sessions':['s1']}
  self.service=patch.ApprovalAuthority(self.store,approve=lambda *a:self.native.append(a) or {'status':'accepted'},stop=lambda run:{'status':'stopping'})
  self.service.bind_action('write',lambda args:self.effects.append(args) or {'receipt_id':'result1'})
  self.service.register_pending(self.identity,approval_id='a',request_id='q',session_id='s1',run_id='r',message_id='m',summary='test',allowed_choices=['once','deny'],deadline=2000000000,action_kind='write',action_args={'value':1})
 def tearDown(self):self.store.close();self.tmp.cleanup()
 def decision(self):return self.service.call('decision',{'approval_id':'a','session_id':'s1','run_id':'r','request_id':'q','request_key':'k','expected_version':1,'choice':'once'},self.identity)
 def test_existing_store_replay_and_persistent_read_after_restart(self):
  self.decision();self.decision();self.assertEqual(len(self.native),1)
  self.service.execute('a');self.assertEqual(len(self.effects),1)
  fresh=patch.ApprovalAuthority(self.store,approve=lambda *a:None,stop=lambda *a:None)
  self.assertEqual(fresh.read('a',self.identity)['receipt']['receipt_id'],'result1')
 def test_concurrent_execution_claim_and_undo_during_effect(self):
  started=threading.Event();release=threading.Event();errors=[]
  def write(args):
   started.set()
   if not release.wait(3):raise RuntimeError('test release timeout')
   self.effects.append(args);return {'receipt_id':'result1'}
  self.service.bind_action('write',write)
  self.decision()
  def run():
   try:self.service.execute('a')
   except Exception as e:errors.append(e)
  thread=threading.Thread(target=run);thread.start();self.assertTrue(started.wait(3))
  self.service.execute('a');a=self.service.read('a',self.identity)
  a=self.service.call('undo',{'approval_id':'a','session_id':'s1','run_id':'r','request_id':'q','request_key':'u','expected_version':a['version']},self.identity)
  self.assertEqual(a['undo']['status'],'in_progress');release.set();thread.join(3)
  self.assertFalse(thread.is_alive());self.assertEqual(errors,[]);self.assertEqual(len(self.effects),1)

if __name__=='__main__':unittest.main()
