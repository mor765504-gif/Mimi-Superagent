import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'core'))
spec=importlib.util.spec_from_file_location('ui26_blocks',ROOT/'deploy/hermes/ui26_blocks.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
from assisthub_core.store import Store

class BlocksTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)
  self.store=Store(p/'core.sqlite',p/'blobs')
  self.store.conn.executescript((ROOT/'core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
  lab=Path(os.environ.get('UI26_LAB_ROOT',ROOT.parents[1]))
  self.service=mod.CoreBlockRepository(self.store,mod.NativeRenderer(lab/'web/shared/genui/validate.mjs'))
  self.identity={'authenticated':True,'principal':'owner','profile':'private','allowed_sessions':['s1']}
  self.content='前文\n```mimi-ui\n<Card title="real"><Slider name="h" value="2"/><Button turn="{h}">ok</Button></Card>\n```'
 def tearDown(self):
  self.store.close();self.tmp.cleanup()
 def event(self,name,payload,seq):
  return self.service.observe({'name':name,'payload':{'session_id':'s1','message_id':'m1','run_id':'r1','seq':seq,**payload}},self.identity)
 def test_native_observer_core_state_history_and_conflict(self):
  self.event('assistant.delta',{'delta':self.content},1)
  before=self.service.get('s1','m1',self.identity);self.assertFalse(before['blocks'][0]['actions_enabled'])
  self.event('assistant.completed',{'content':self.content},2)
  self.event('run.completed',{},3)
  record=self.service.get('s1','m1',self.identity);self.assertTrue(record['blocks'][0]['actions_enabled'])
  updated=self.service.control({'session_id':'s1','message_id':'m1','block_id':'ui_0','name':'h','value':3,'expected_version':0},self.identity)
  self.assertEqual(updated['blocks'][0]['state_revision'],1)
  self.assertEqual(updated['blocks'][0]['state']['h'],3)
  self.assertRaises(mod.BlockError,self.service.control,{'session_id':'s1','message_id':'m1','block_id':'ui_0','name':'h','value':4,'expected_version':0},self.identity)
  reopened=mod.CoreBlockRepository(self.store,self.service.renderer)
  self.assertEqual(reopened.get('s1','m1',self.identity),updated)
  self.assertEqual(self.event('assistant.delta',{'delta':'duplicate'},1),updated)
 def test_failure_cannot_be_reported_as_complete(self):
  self.event('assistant.completed',{'content':self.content},1);self.event('run.failed',{},2)
  record=self.service.get('s1','m1',self.identity)
  self.assertEqual(record['blocks'][0]['status'],'failed')
  self.assertFalse(record['blocks'][0]['actions_enabled'])
  self.assertRaises(mod.BlockError,self.service.control,{'session_id':'s1','message_id':'m1','block_id':'ui_0','name':'h','value':3,'expected_version':0},self.identity)
 def test_owner_profile_and_session_are_trusted_host_bound(self):
  self.event('assistant.completed',{'content':self.content},1)
  other={**self.identity,'principal':'other'}
  self.assertIsNone(self.service.get('s1','m1',other))
  self.assertIsNone(self.service.get('s1','m1',{**self.identity,'profile':'group'}))
  for auth in [None,{**self.identity,'authenticated':False},{**self.identity,'allowed_sessions':[]}]:
   self.assertRaises(mod.BlockError,self.service.get,'s1','m1',auth)
 def test_existing_core_client_adapter_over_isolated_unix_ipc(self):
  import socketserver
  import threading
  from assisthub_core.core_protocol import CoreClient, make_response
  host=mod.CoreBlocksHost(self.service,lambda selector:self.identity if selector=='trusted-test' else None)
  class Handler(socketserver.StreamRequestHandler):
   # Explicit fixture registration only; business handling is the actual CoreBlocksHost/repository.
   def handle(inner):
    req=json.loads(inner.rfile.readline())
    try:
     self.assertEqual(req['op'],'gu_renderer')
     response=make_response(req['id'],result=host.call(req['args']))
    except mod.BlockError as error:
     response=make_response(req['id'],error_code='SERVICE_REJECTED',message='UI26_BLOCK_ERROR:'+json.dumps({'code':error.code,'message':str(error),'status':error.status}))
    inner.wfile.write((json.dumps(response)+'\n').encode())
  sock=Path(self.tmp.name)/'host.sock'
  server=socketserver.UnixStreamServer(str(sock),Handler)
  thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
  try:
   client=mod.CoreBlocksClient(CoreClient(sock),lambda identity:'trusted-test' if identity['principal']=='owner' else None)
   self.assertIsNone(client.get('s1','m1',self.identity))
   self.event('assistant.completed',{'content':self.content},1);self.event('run.completed',{},2)
   payload={'session_id':'s1','message_id':'m1','block_id':'ui_0','name':'h','value':3,'expected_version':0}
   record=client.control(payload,self.identity);self.assertEqual(record['blocks'][0]['state_revision'],1)
   self.assertEqual(client.get('s1','m1',self.identity),record)
   with self.assertRaises(mod.BlockError) as raised:client.control(payload,self.identity)
   self.assertEqual(raised.exception.status,409)
   self.assertRaises(mod.BlockError,client.get,'s1','m1',{**self.identity,'principal':'other'})
  finally:
   server.shutdown();thread.join();server.server_close()
  absent=mod.CoreBlocksClient(CoreClient(Path(self.tmp.name)/'absent.sock'),lambda _: 'trusted-test')
  with self.assertRaises(mod.BlockError) as raised:absent.get('s1','m1',self.identity)
  self.assertEqual(raised.exception.status,503)
 def test_missing_catalog_validator_never_claims_success(self):
  broken=mod.NativeRenderer(Path(self.tmp.name)/'absent.mjs')
  self.assertRaises(mod.BlockError,broken.call,{'operation':'catalog'})

if __name__=='__main__':unittest.main()
