"""Real I0 host + native HTTP adapter + isolated real P1; Hermes HTTP is fixture."""
from pathlib import Path
import sys
import os
import tempfile
import threading
import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[3]
# Explicit separate-worktree selection wins; the paired checkout is the default.
_i0_override = os.environ.get('UI26_I0_ROOT')
I0 = (Path(_i0_override).expanduser() if _i0_override else
      ROOT if (ROOT / 'index.html').is_file() and (ROOT / 'server/app.py').is_file()
      else ROOT.parent / 'I0').resolve()
if not (I0 / 'index.html').is_file() or not (I0 / 'server/app.py').is_file():
    raise FileNotFoundError(f'Fixture frontend root is incomplete: {I0}; set UI26_I0_ROOT explicitly')
sys.path[:0]=[str(ROOT),str(I0),str(ROOT/'.local/backend')]
from server.app import App, create_server
from server.features.target_role.feature import register
from server.features.target_role.hermes import HermesClient
from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding, Grant
from engineering.parallel_control.contracts import ResourceClaim, HostClockSample
from engineering.parallel_control.store import Store
from engineering.parallel_control.service import ControlClient,ControlService
from engineering.parallel_control.effects import P1EffectAdapter
from engineering.parallel_control.ui26_dispatch import ControlDispatch
from adapters.capability_contracts.models import EngineeringRole

class AdapterTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='u01-',dir='/tmp');self.addCleanup(self.temp.cleanup)
  root=Path(self.temp.name)
  self.identity={'authenticated':True,'principal':'web-user','profile':'test','allowed_sessions':['s1'],'allowed_seats':['seat-a','seat-b','seat-paused']}
  self.registry={'contract_version':'seats.v1','version':'v1','source':{'kind':'fixture'},'seats':[
   {'id':'seat-a','seat_id':'seat-a','name':'同名','status':'active'},
   {'id':'seat-b','seat_id':'seat-b','name':'同名','status':'active'},
   {'id':'seat-paused','seat_id':'seat-paused','name':'暂停','status':'paused'}]}
  resources=tuple(ResourceClaim(resource_id='seat:'+sid,mode='exclusive',scope='host/ui26') for sid in ['seat-a','seat-b','seat-paused'])
  auth=Authority(repos=(RepoBinding(repo_id='test',root=root,resources=resources),),principals=(
   PrincipalBinding(principal_ref='c0',role='C0',repo_id='test'),
   PrincipalBinding(principal_ref='sink',role='EXECUTOR',repo_id='test',grant_ref='sink')),
   grants=(Grant(grant_ref='sink',principal_ref='sink',repo_id='test',actions=('settle_operation','release_resources'),resource_ids=tuple(r.resource_id for r in resources)),),
   clock=lambda:HostClockSample(wall_time=1000.,monotonic_time=100.,boot_id='isolated-test'))
  auth.bootstrap('c0');self.store=Store(root/'state',auth);self.addCleanup(self.store.close)
  self.control=ControlService(self.store,self.store.root/'control.sock',auth).start();self.addCleanup(self.control.close)
  client=ControlClient(self.control.socket_path,auth.bind_channel('sink'))
  self.dispatcher=ControlDispatch(P1EffectAdapter(auth,client,'test','sink'),{'web-user':'c0'}, {sid:{'target_ref':'seat:'+sid} for sid in ['seat-a','seat-b','seat-paused']})
  self.sessions=[{'id':'s1','title':'原生协议测试'},{'id':'private'}];self.posts=[];self.run_state='completed';self.frames=None;self.messages=[{'id':31,'session_id':'s1','role':'user','content':'hello'},{'id':32,'session_id':'s1','role':'assistant','content':'全文'}];parent=self
  class HermesFixture(BaseHTTPRequestHandler):
   def do_GET(self):
    if self.path=='/api/sessions':data={'data':parent.sessions}
    elif '/messages' in self.path:data={'session_id':self.path.split('/')[3],'data':parent.messages if self.path.split('/')[3]=='s1' else []}
    elif '/v1/runs/' in self.path:data={'run_id':'run-1','session_id':'s1','status':parent.run_state,'output':'全文'}
    else:self.send_error(404);return
    raw=json.dumps(data).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_POST(self):
    body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));parent.posts.append((self.path,body))
    if self.path=='/api/sessions':
     parent.sessions.append({'id':'snew'});raw=json.dumps({'session':{'id':'snew'}}).encode();self.send_response(201);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
    parent.messages.extend([{'id':33+2*(len(parent.posts)-1),'session_id':'s1','role':'user','content':body['message']},{'id':34+2*(len(parent.posts)-1),'session_id':'s1','role':'assistant','content':'全文'}])
    admitted=getattr(parent,'on_chat_admitted',None)
    if callable(admitted):admitted(body,parent.messages[-1])
    self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
    events=parent.frames or [('run.started',{'user_message':{'content':body['message'],'role':'user'}}),('assistant.delta',{'message_id':'msg-1','delta':'增量'}),('assistant.completed',{'message_id':'msg-1','content':'全文'}),('run.completed',{'message_id':'msg-1'}),('done',{})]
    for i,(name,p) in enumerate(events):
     raw=('event: '+name+'\ndata: '+json.dumps({'session_id':'s1','run_id':'run-1','seq':i+1,**p})+'\n\n').encode()
     self.wfile.write(raw);self.wfile.flush()
   def log_message(self,*args):pass
  self.upstream=ThreadingHTTPServer(('127.0.0.1',0),HermesFixture)
  threading.Thread(target=self.upstream.serve_forever,daemon=True).start();self.addCleanup(self.upstream.server_close);self.addCleanup(self.upstream.shutdown)
  self.config={'hermes':HermesClient('http://127.0.0.1:'+str(self.upstream.server_port)),
   'registry':lambda:self.registry,'roles':lambda:[EngineeringRole('role-a','model-a','high',True,'2026-10-26T00:00:00Z'),EngineeringRole('role-b','model-b','high',True,'2026-10-26T00:00:00Z')],
   'seat_bindings':{'seat-a':{'role_id':'role-a'},'seat-b':{'role_id':'role-b'},'seat-paused':{'role_id':'role-a'}},'dispatcher':self.dispatcher,
   'grant_session':lambda auth,sid:self.identity['allowed_sessions'].append(sid)}
  app=App(root=I0,services={'target_role':self.config});app.set_auth_provider(lambda _:self.identity);register(app)
  self.host=create_server(app,0);threading.Thread(target=self.host.serve_forever,daemon=True).start();self.addCleanup(self.host.server_close);self.addCleanup(self.host.shutdown)
  self.base='http://127.0.0.1:'+str(self.host.server_port)+'/api/features/target_role'
 def request(self,path,body=None):
  r=Request(self.base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
  with urlopen(r) as response:return response.status,response.read().decode()
 def test_actual_socket_targets_and_receipt(self):
  _,raw=self.request('/targets');targets=json.loads(raw)['seats'];self.assertEqual([x['seat_id'] for x in targets[:2]],['seat-a','seat-b'])
  _,frames=self.request('/sessions/s1/chat/stream',{'message':'hello','seat_id':'seat-b','expected_version':'v1'})
  self.assertIn('dispatch.accepted',frames);self.assertIn('"seat_id": "seat-b"',frames);self.assertIn('run-1',frames)
  self.assertEqual(self.posts[0][1]['model_options']['reasoning']['effort'],'high');self.assertEqual(self.posts[0][1]['model'],'model-b');self.assertTrue(self.posts[0][1]['require_model_lock'])
  view=self.store.snapshot('test');self.assertEqual(view.operations[0].target_ref,'seat:seat-b');self.assertEqual(view.operations[0].state,'SUCCEEDED');self.assertEqual(view.claims,())
  _,history=self.request('/sessions/s1/messages');self.assertEqual(json.loads(history)['data'][-1]['target']['seat_id'],'seat-b')
  # A second physical submission is admitted only after actual readback releases P1 claims.
  self.request('/sessions/s1/chat/stream',{'message':'next','seat_id':'seat-b','expected_version':'v1'});self.assertEqual(len(self.posts),2)
 def test_denials_never_post_to_hermes(self):
  for sid,version,code in [('seat-paused','v1','SEAT_UNAVAILABLE'),('forged','v1','SEAT_FORBIDDEN'),('seat-a','old','SEAT_CHANGED')]:
   with self.subTest(code=code),self.assertRaises(HTTPError) as e:self.request('/sessions/s1/chat/stream',{'message':'hello','seat_id':sid,'expected_version':version})
   self.assertEqual(json.loads(e.exception.read())['error']['code'],code)
  self.assertEqual(self.posts,[]);self.assertEqual(len(self.store.snapshot('test').operations),0)
 def test_auth_and_native_history_list_create(self):
  _,raw=self.request('/sessions');self.assertEqual([r['id'] for r in json.loads(raw)['data']],['s1'])
  _,raw=self.request('/sessions/s1/messages');self.assertEqual(json.loads(raw)['data'][1]['id'],32)
  status,raw=self.request('/sessions',{});self.assertEqual(status,201);self.assertIn('snew',self.identity['allowed_sessions'])
  self.identity['authenticated']=False
  with self.assertRaises(HTTPError) as e:self.request('/sessions')
  self.assertEqual(e.exception.code,401)
 def test_unknown_run_retains_p1_claim_until_verified_recovery(self):
  self.run_state='running';self.frames=[('run.started',{}),('assistant.delta',{'message_id':'msg-1','delta':'partial'}),('done',{})]
  self.request('/sessions/s1/chat/stream',{'message':'hello','seat_id':'seat-a','expected_version':'v1'})
  self.assertEqual(self.store.snapshot('test').operations[0].state,'UNKNOWN');self.assertEqual(len(self.posts),1)
  self.run_state='cancelled';self.request('/sessions/s1/runs/run-1')
  self.assertEqual(self.store.snapshot('test').operations[0].state,'FAILED');self.assertEqual(self.store.snapshot('test').claims,());self.assertEqual(len(self.posts),1)
 def test_missing_profile_and_foreign_session_fail_before_upstream(self):
  self.identity['profile']=None
  with self.assertRaises(HTTPError) as e:self.request('/sessions/s1/messages')
  self.assertEqual(e.exception.code,401)
  self.identity['profile']='test'
  with self.assertRaises(HTTPError) as e:self.request('/sessions/foreign/chat/stream',{'message':'hello'})
  self.assertEqual(e.exception.code,403);self.assertEqual(self.posts,[])
 def test_browser_identity_and_attachments_are_not_silently_accepted(self):
  for body,code in [({'message':'hello','principal':'c0'},'INVALID_CHAT'),({'message':'hello','attachments':[{'name':'no material'}]},'MATERIALS_UNBOUND')]:
   with self.assertRaises(HTTPError) as e:self.request('/sessions/s1/chat/stream',body)
   self.assertEqual(json.loads(e.exception.read())['error']['code'],code)
  self.assertEqual(self.posts,[])

if __name__=='__main__':unittest.main()
