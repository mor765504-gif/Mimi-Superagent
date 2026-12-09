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
from assisthub_core.chat_feedback import HermesMessageAuthorizer


class NativeHistoryFixture:
 """Declared native Session messages port; independent rows, never request echoes.

 Shape: HermesMessageAuthorizer's Session history contract. Identity event shape:
 U01 web/shared/chat/{session,send}.js (chat:identity). No native SDK/live proof.
 """
 def __init__(self):
  self.rows=[{'id':'native-42','session_id':'s1','role':'assistant'}]
  self.calls=[]
 def request(self,service,path):
  if (service,path)!=('hermes','/api/sessions/s1/messages?limit=500&offset=0&order=oldest'):
   raise AssertionError('Unexpected native history request: '+repr((service,path)))
  self.calls.append((service,path))
  return {'session_id':'s1','data':[dict(row) for row in self.rows]}


class BlocksTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)
  self.store=Store(p/'core.sqlite',p/'blobs')
  # Store applies the registered versioned migrations in source and installed payloads.
  self.store.conn.execute('SELECT record_json FROM ui26_gu_messages LIMIT 0')
  self.store.conn.execute('SELECT state_revision FROM ui26_gu_blocks LIMIT 0')
  # CI must provide the actual paired UI checkout; no personal-path fallback.
  lab=Path(os.environ['UI26_LAB_ROOT']).resolve()
  self.native=NativeHistoryFixture()
  self.authorizer=HermesMessageAuthorizer(self.native)
  self.service=mod.CoreBlockRepository(self.store,mod.NativeRenderer(lab/'web/shared/genui/validate.mjs'),self.authorizer)
  self.identity={'authenticated':True,'principal':'owner','profile':'private','allowed_sessions':['s1']}
  self.content='前文\n```mimi-ui\n<Card title="real"><Slider name="h" value="2"/><Button turn="{h}">ok</Button></Card>\n```'
 def tearDown(self):
  self.store.close();self.tmp.cleanup()
 def event(self,name,payload,seq):
  return self.service.observe({'name':name,'payload':{'session_id':'s1','message_id':'m1','run_id':'r1','seq':seq,**payload}},self.identity)
 def bind(self,**payload):
  # Trusted producer event, not a browser claim. Actual authorizer independently
  # checks this canonical ID against native-shaped history on every operation.
  return self.service.observe({'name':'chat:identity','payload':{
   'session_id':'s1','origin_session_id':'s1','run_id':'r1',
   'stream_message_id':'m1','message_id':'native-42','role':'assistant',
   'native_identity':'verified',**payload}},self.identity)
 def test_native_observer_core_state_history_and_conflict(self):
  self.event('assistant.delta',{'delta':self.content},1)
  self.bind()
  before=self.service.get('s1','native-42',self.identity);self.assertIsNone(before)
  self.event('assistant.completed',{'content':self.content},2)
  self.event('run.completed',{},3)
  record=self.service.get('s1','native-42',self.identity);self.assertTrue(record['blocks'][0]['actions_enabled'])
  updated=self.service.control({'session_id':'s1','message_id':'native-42','block_id':'ui_0','name':'h','value':3,'expected_version':0},self.identity)
  self.assertEqual(updated['blocks'][0]['state_revision'],1)
  self.assertEqual(updated['blocks'][0]['state']['h'],3)
  self.assertRaises(mod.BlockError,self.service.control,{'session_id':'s1','message_id':'native-42','block_id':'ui_0','name':'h','value':4,'expected_version':0},self.identity)
  reopened=mod.CoreBlockRepository(self.store,self.service.renderer,self.authorizer)
  self.assertEqual(reopened.get('s1','native-42',self.identity),updated)
  self.event('assistant.delta',{'delta':'duplicate'},1)
  self.assertEqual(self.service.get('s1','native-42',self.identity),updated)
 def test_failure_cannot_be_reported_as_complete(self):
  self.event('assistant.completed',{'content':self.content},1);self.event('run.failed',{},2)
  self.bind()
  record=self.service.get('s1','native-42',self.identity)
  self.assertEqual(record['blocks'][0]['status'],'failed')
  self.assertFalse(record['blocks'][0]['actions_enabled'])
  self.assertRaises(mod.BlockError,self.service.control,{'session_id':'s1','message_id':'native-42','block_id':'ui_0','name':'h','value':3,'expected_version':0},self.identity)
 def test_owner_profile_and_session_are_trusted_host_bound(self):
  self.event('assistant.completed',{'content':self.content},1)
  self.bind()
  self.event('run.completed',{},2)
  self.assertIsNotNone(self.service.get('s1','native-42',self.identity))
  other={**self.identity,'principal':'other'}
  self.assertIsNone(self.service.get('s1','native-42',other))
  self.assertIsNone(self.service.get('s1','native-42',{**self.identity,'profile':'group'}))
  for auth in [None,{**self.identity,'authenticated':False},{**self.identity,'allowed_sessions':[]}]:
   self.assertRaises(mod.BlockError,self.service.get,'s1','native-42',auth)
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
   self.assertIsNone(client.get('s1','native-42',self.identity))
   self.event('assistant.completed',{'content':self.content},1);self.event('run.completed',{},2)
   self.bind()
   payload={'session_id':'s1','message_id':'native-42','block_id':'ui_0','name':'h','value':3,'expected_version':0}
   record=client.control(payload,self.identity);self.assertEqual(record['blocks'][0]['state_revision'],1)
   self.assertEqual(client.get('s1','native-42',self.identity),record)
   with self.assertRaises(mod.BlockError) as raised:client.control(payload,self.identity)
   self.assertEqual(raised.exception.status,409)
   self.assertRaises(mod.BlockError,client.get,'s1','native-42',{**self.identity,'principal':'other'})
  finally:
   server.shutdown();thread.join();server.server_close()
  absent=mod.CoreBlocksClient(CoreClient(Path(self.tmp.name)/'absent.sock'),lambda _: 'trusted-test')
  with self.assertRaises(mod.BlockError) as raised:absent.get('s1','native-42',self.identity)
  self.assertEqual(raised.exception.status,503)
 def test_raw_pending_identity_never_persists_or_enables_controls(self):
  self.event('assistant.completed',{'content':self.content},1)
  pending=self.event('run.completed',{},2)
  self.assertIsNone(pending['message_id'])
  self.assertEqual(pending['blocks'],[])
  self.assertIsNone(self.service.get('s1','m1',self.identity))
  self.assertEqual(self.service.history('s1',self.identity),[])
  for table in ('ui26_gu_messages','ui26_gu_blocks','ui26_gu_events'):
   self.assertEqual(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
  with self.assertRaises(mod.BlockError):
   self.service.control({'session_id':'s1','message_id':'m1','block_id':'ui_0','name':'h','value':3,'expected_version':0},self.identity)
  self.assertEqual(self.native.calls,[])
  bound=self.bind()
  self.assertEqual(bound['message_id'],'native-42')
  self.assertEqual(bound['presentation_key'],pending['presentation_key'])
  self.assertEqual(bound['blocks'],[])
  confirmed=self.service.get('s1','native-42',self.identity)
  self.assertTrue(confirmed['blocks'][0]['actions_enabled'])
  self.assertIsNone(self.service.get('s1','m1',self.identity))
  self.assertGreater(len(self.native.calls),0)
 def test_spoofed_native_identity_requires_actual_assistant_membership(self):
  self.event('assistant.completed',{'content':self.content},1)
  self.event('run.completed',{},2)
  for rows in ([],[{'id':'native-42','session_id':'s1','role':'user'}],
               [{'id':'native-42','session_id':'other','role':'assistant'}],
               [{'id':'native-42','session_id':'s1','role':'assistant','display_kind':'hidden'}]):
   with self.subTest(rows=rows):
    self.native.rows=rows
    with self.assertRaises(mod.BlockError) as caught:self.bind()
    self.assertEqual(caught.exception.code,'NATIVE_MESSAGE_FORBIDDEN')
    self.assertEqual(self.service.history('s1',self.identity),[])
  self.native.rows=[{'id':'native-42','session_id':'s1','role':'assistant'}]
  with self.assertRaises(mod.BlockError):self.bind(message_id='unlisted-native-id')
  self.service.message_authorizer=None
  with self.assertRaises(mod.BlockError) as caught:self.bind()
  self.assertEqual(caught.exception.code,'NATIVE_VERIFIER_UNAVAILABLE')
 def test_current_membership_grants_and_reopened_store_are_rechecked(self):
  self.event('assistant.completed',{'content':self.content},1)
  self.event('run.completed',{},2)
  self.bind()
  payload={'session_id':'s1','message_id':'native-42','block_id':'ui_0','name':'h','value':3,'expected_version':0}
  saved=self.service.control(payload,self.identity)
  self.assertEqual(saved['blocks'][0]['state_revision'],1)
  self.store.close()
  p=Path(self.tmp.name)
  self.store=Store(p/'core.sqlite',p/'blobs')
  self.service=mod.CoreBlockRepository(self.store,self.service.renderer,self.authorizer)
  self.assertEqual(self.service.get('s1','native-42',self.identity),saved)
  self.assertEqual(self.service.history('s1',self.identity),[saved])
  with self.assertRaises(mod.BlockError) as caught:self.service.control(payload,self.identity)
  self.assertEqual(caught.exception.code,'VERSION_CONFLICT')
  self.native.rows=[]
  for operation in (lambda:self.service.get('s1','native-42',self.identity),
                    lambda:self.service.history('s1',self.identity),
                    lambda:self.service.control({**payload,'expected_version':1},self.identity)):
   with self.assertRaises(mod.BlockError) as caught:operation()
   self.assertEqual(caught.exception.code,'NATIVE_MESSAGE_FORBIDDEN')
  self.native.rows=[{'id':'native-42','session_id':'s1','role':'assistant'}]
  revoked={**self.identity,'allowed_sessions':[]}
  for operation in (lambda:self.service.get('s1','native-42',revoked),
                    lambda:self.service.history('s1',revoked),
                    lambda:self.service.control({**payload,'expected_version':1},revoked)):
   with self.assertRaises(mod.BlockError) as caught:operation()
   self.assertEqual(caught.exception.code,'SESSION_FORBIDDEN')
  self.assertEqual(self.service.get('s1','native-42',self.identity),saved)
 def test_direct_native_producer_payload_still_requires_independent_authorizer(self):
  record=self.event('assistant.completed',{'content':self.content,'native_message_id':'native-42','native_identity':'verified','stream_message_id':'m1'},1)
  self.assertEqual(record['message_id'],'native-42')
  self.assertEqual(record['blocks'],[])
  self.event('run.completed',{},2)
  complete=self.service.get('s1','native-42',self.identity)
  self.assertTrue(complete['blocks'][0]['actions_enabled'])
  with self.assertRaises(mod.BlockError) as caught:
   self.service.observe({'name':'assistant.completed','payload':{
    'session_id':'s1','run_id':'other-run','message_id':'other-wire','content':self.content,
    'native_message_id':'native-42','native_identity':'verified'}},self.identity)
  self.assertEqual(caught.exception.code,'RUN_ID_CONFLICT')
  self.assertEqual(self.service.get('s1','native-42',self.identity)['run_id'],'r1')
 def test_missing_catalog_validator_never_claims_success(self):
  broken=mod.NativeRenderer(Path(self.tmp.name)/'absent.mjs')
  self.assertRaises(mod.BlockError,broken.call,{'operation':'catalog'})

if __name__=='__main__':unittest.main()
