"""Real Store/App/cookie + loopback native protocol fixture, no providers."""
from pathlib import Path
import sys, tempfile, threading, json, unittest
from fixture_source import runtime_source
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parents[3]
REPO,SOURCE_MODE=runtime_source(ROOT)
if not (REPO/'frontend/server/shared/profiles_host.py').is_file():
 raise RuntimeError(f'Profile runtime missing at {REPO}; use an assembled paired repository or set UI26_PROFILE_RUNTIME_ROOT explicitly')
sys.path[:0]=[str(REPO/'frontend'),str(REPO/'backend'),str(REPO/'backend/core')]
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost
from server.shared.ui26_host import create_application
from server.features.target_role.hermes import HermesClient
from server.app import create_server
from server.shared.transport import ApiError

class HostTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.store=Store(Path(self.tmp.name)/'db',Path(self.tmp.name)/'blobs');self.addCleanup(self.store.close)
  self.core=CoreServiceHost(self.store,scopes={});self.addCleanup(self.core.material_authority.close)
  self.identity={'authenticated':True,'principal':'fixture-owner','profile':'scope','allowed_sessions':['forged-old'],'allowed_seats':[]}
  self.rows={'default':{},'maint':{}};self.posts=[];self.lost=False;self.unseen=False;self.record=[];self.runs={'default':{},'maint':{}};self.messages={};self.history_fail=set();self.read_payload={};self.gets=[]
  parent=self
  class Native(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def answer(self,status,data):
    raw=json.dumps(data).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    from urllib.parse import urlsplit,parse_qs
    parent.gets.append(self.path);parsed=urlsplit(self.path)
    profile,_,rest=parsed.path[1:].partition('/');sid=rest.split('/')[2] if len(rest.split('/'))>2 else ''
    if rest.endswith('/messages') and profile in parent.history_fail:self.answer(503,{});return
    if not rest.endswith('/messages') and profile in parent.read_payload:self.answer(200,parent.read_payload[profile]);return
    if rest.startswith('v1/runs/'):
     run=parent.runs[profile].get(rest.split('/')[-1]);self.answer(200 if run else 404,run or {});return
    if sid not in parent.rows[profile] or parent.unseen:self.answer(404,{});return
    if rest.endswith('/messages'):
     q=parse_qs(parsed.query);offset=int(q.get('offset',['0'])[0]);limit=int(q.get('limit',['500'])[0])
     self.answer(200,{'session_id':sid,'data':parent.messages.get(sid,[])[offset:offset+limit]})
    else:self.answer(200,{'session':parent.rows[profile][sid]})
   def do_POST(self):
    raw=self.rfile.read(int(self.headers['Content-Length']));profile=self.path.split('/')[1];body=json.loads(raw);parent.posts.append((profile,self.path,raw))
    if self.path.endswith('/api/sessions'):
     sid=body['id']
     if sid in parent.rows[profile]:self.answer(409,{});return
     parent.rows[profile][sid]={'id':sid,'title':body.get('title','')}
     if parent.lost:self.connection.shutdown(2);self.connection.close();return
     self.answer(201,{'session':parent.rows[profile][sid]})
    else:self.answer(500,{}) # No raw chat is allowed in this fixture.
  self.native=ThreadingHTTPServer(('127.0.0.1',0),Native);threading.Thread(target=self.native.serve_forever,daemon=True).start();self.addCleanup(self.native.server_close);self.addCleanup(self.native.shutdown)
  self.port=object()
  clients={p:HermesClient(f'http://127.0.0.1:{self.native.server_port}/{p}') for p in self.rows}
  fixture_root=Path(self.tmp.name)/'frontend';fixture_root.mkdir()
  import shutil
  shutil.copytree(ROOT/'web',fixture_root/'web')
  shutil.copytree(ROOT/'docs',fixture_root/'docs')
  shutil.copytree(ROOT/'prompts',fixture_root/'prompts')
  shutil.copytree(ROOT/'contracts',fixture_root/'contracts')
  shutil.copy2(ROOT/'index.html',fixture_root/'index.html')
  (fixture_root/'server').symlink_to(REPO/'frontend/server',target_is_directory=True)
  self.app=create_application(self.core,root=fixture_root,identity_for=lambda selector:self.identity if selector=='selected' else None,
    verify_session=lambda r:'selected' if r.headers.get('Cookie')=='synthetic=yes' else None,
    native_for=lambda _:None,selectors={('fixture-owner','scope'):'selected'},
    profile_config={'scopes':{('fixture-owner','scope'):dict(bindings={'mimi':'default','a3':'maint'},config_revision='fixture-v1',native_port=self.port,clients=clients,issuer_id='fixture',issuer_key=b'f'*32)},'admission_transport':self.admit},
    target_role={'material_message':lambda m,a,i:m+' MATERIAL-REWRITE'})
  self.host=self.app.services['mimi_profiles'];self.assertIs(self.host.services[('fixture-owner','scope')].store,self.store)
  from unittest.mock import patch
  # Eight simultaneous HTTP admissions need more than stdlib's five-slot
  # listener backlog on macOS. This changes fixture listener capacity only.
  with patch.object(ThreadingHTTPServer,'request_queue_size',32):
   self.http=create_server(self.app,0)
  threading.Thread(target=self.http.serve_forever,daemon=True).start();self.addCleanup(self.http.server_close);self.addCleanup(self.http.shutdown)
 def admit(self,**kw):
  self.record.append(kw)
  descriptor=self.host.call(self.identity,'admit_turn',self.port,kw['envelope'],kw['envelope']['claims']['native_sid'],kw['profile'],kw['method'],kw['path'],kw['body'])
  self.assertEqual(descriptor['hermes_profile'],kw['profile'])
  # This is an external admission fixture, not an executor implementation.
  if kw['stream']:
   import io
   return io.BytesIO(b'event: done\ndata: {}\n\n')
  return {'session_id':descriptor['native_sid'],'message':{'content':'fixture'},'fixture_only':True}
 def stream_admit(self,**kw):
  import io
  self.admit(**kw) # real C1 admission; no native executor/provider
  sid=kw['envelope']['claims']['native_sid'];rid='fixture_run_'+str(len(self.record))
  profile=kw['profile'];body=json.loads(kw['body'])
  rows=[]
  for mid,role,content in [('user_'+rid,'user',body['message']),('assistant_'+rid,'assistant','Synthetic protocol fixture reply')]:
   link=dict(native_identity='verified',role=role,origin_session_id=sid,session_id=sid,run_id=rid,stream_message_id='wire_'+mid,message_id=mid,run_status='completed')
   rows.append(dict(id=mid,session_id=sid,role=role,content=content,native_message_identity=link))
  self.messages[sid]=rows
  self.runs[profile][rid]=dict(run_id=rid,session_id=sid,status='completed')
  frames=[('run.started',dict(user_message={'role':'user','content':body['message']})),('assistant.completed',dict(message_id='wire_assistant_'+rid,content=rows[1]['content'])),('run.completed',{}),('done',{})]
  return io.BytesIO(''.join('event: '+name+'\ndata: '+json.dumps(dict(session_id=sid,run_id=rid,**payload))+'\n\n' for name,payload in frames).encode())
 def request(self,path,body=None,cookie=True):
  req=Request(f'http://127.0.0.1:{self.http.server_port}/api/features/'+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json',**({'Cookie':'synthetic=yes'} if cookie else {})})
  try:
   with urlopen(req) as r:return r.status,json.load(r)
  except HTTPError as e:return e.code,json.load(e)
 def bootstrap(self):return self.request('mimi_profiles/bootstrap',{'request_key':'bootstrap'})[1]
 def test_readonly_auth_bootstrap_and_scope(self):
  self.assertEqual(self.request('mimi_profiles/bindings',cookie=False)[0],401)
  self.assertEqual(self.request('mimi_profiles/bindings')[1]['routes'],[]);self.assertEqual(self.posts,[])
  rows=self.bootstrap()['routes'];self.assertEqual({r['hermes_profile'] for r in rows},{'default','maint'})
  self.assertEqual(len(self.posts),2);self.bootstrap();self.assertEqual(len(self.posts),2)
  context=urlopen(Request(f'http://127.0.0.1:{self.http.server_port}/api/context',headers={'Cookie':'synthetic=yes'}));facts=json.load(context)['auth'];context.close()
  self.assertNotIn('forged-old',facts['allowed_sessions'])
  listing=self.request('target_role/sessions')[1]['data'];self.assertEqual(len(listing),2)
  for r in rows:self.assertEqual(self.request('target_role/sessions/'+r['native_sid']+'/messages')[0],200)
  r=rows[0];self.host.call(self.identity,'revoke',self.port,r['route_id'],r['revision'])
  self.assertEqual(self.request('target_role/sessions/'+r['native_sid']+'/messages')[0],403)
 def test_concurrent_changed_body(self):
  body={'request_key':'same','bot_id':'a3','title':'repair'}
  with ThreadPoolExecutor(8) as pool:results=list(pool.map(lambda _:self.request('target_role/sessions',body),range(8)))
  self.assertTrue(all(r[0]==200 for r in results),results);self.assertEqual(len(self.posts),1)
  self.assertEqual(len({r[1]['session']['id'] for r in results}),1)
  self.assertEqual(self.request('target_role/sessions',{**body,'title':'changed'})[0],409)
 def test_unknown_lost_ack_no_second_create(self):
  self.lost=True;body={'request_key':'lost','bot_id':'mimi'}
  first=self.request('target_role/sessions',body);self.assertEqual(first[0],202);self.assertIsNone(first[1]['session'])
  from unittest.mock import patch
  client=self.host.clients[('fixture-owner','scope')]['default']
  with patch.object(client,'open',side_effect=ApiError(503,'FIXTURE_DOWN','down')):
   self.assertEqual(self.request('target_role/sessions',body)[0],202)
  self.assertEqual(len(self.posts),1) # no precise404, no POST
  self.unseen=True;self.assertEqual(self.request('target_role/sessions',body)[0],202)
  self.unseen=False;self.assertEqual(self.request('target_role/sessions',body)[0],200);self.assertEqual(len(self.posts),2)
  self.assertEqual(len(self.rows['default']),1);self.assertEqual(len({json.loads(p[2])['id'] for p in self.posts}),1)
 def test_admission_final_bytes_and_no_fallback(self):
  row=self.bootstrap()['routes'][0];sid=row['native_sid'];client=self.host.native_for(self.identity)
  wire={'message':'final 中文','instructions':'U26-final'}
  result=client.open('POST',f'/api/sessions/{sid}/chat',wire)
  self.assertTrue(result['fixture_only']);self.assertEqual(self.record[-1]['body'],json.dumps(wire,ensure_ascii=False).encode());self.assertEqual(self.record[-1]['path'],f'/api/sessions/{sid}/chat')
  stream=client.open('POST',f'/api/sessions/{sid}/chat/stream',wire,stream=True)
  self.assertEqual(stream.readline(),b'event: done\n');stream.close()
  self.host.transport=None
  with self.assertRaises(ApiError) as e:client.open('POST',f'/api/sessions/{sid}/chat',wire)
  self.assertEqual(e.exception.status,503);self.assertEqual(len(self.posts),2)
  for path in ['/v1/runs/arbitrary','/api/sessions/unknown/messages','/api/sessions/%2Fbad/messages','/p/maint/api/sessions/'+sid]:
   with self.assertRaises(ApiError):client.open('GET',path)
 def test_failed_activation_recovery_and_collision(self):
  from unittest.mock import patch
  service=self.host.services[('fixture-owner','scope')];real=service.complete_native
  with patch.object(service,'complete_native',side_effect=RuntimeError('activation fixture failure')):
   with self.assertRaises(RuntimeError):self.host.provision(self.identity,'mimi','activation')
  self.assertEqual(self.host.provision(self.identity,'mimi','activation')['state'],'active');self.assertEqual(len(self.posts),1)
  r=service.reserve('a3','collision');reserved=service.reservation(self.port,r['route_id']);self.rows['maint'][reserved['native_sid']]={'id':reserved['native_sid']}
  self.assertEqual(self.host.provision(self.identity,'a3','collision')['state'],'conflict');self.assertEqual(len(self.posts),1)

 def test_actual_u01_rewrites_and_observer_composition(self):
  from server.app import Request as AppRequest
  from unittest.mock import patch
  row=self.bootstrap()['routes'][0];sid=row['native_sid']
  request=AppRequest('POST','/',{}, {'Cookie':'synthetic=yes'}, {'message':'hello','attachments':[{'fixture':True}],'quote':'quoted'})
  request.auth=self.app.auth_provider(request);request.u01_stream=False
  with patch.object(self.app.services['gu_renderer'],'observe') as observed:
   # Observer is composed dynamically and retained even with no lineage verifier.
   self.app.services['target_role']['observe_session_event']({'origin_session_id':sid,'payload':{'session_id':sid},'name':'fixture'},identity=request.auth)
   observed.assert_called_once()
  result=self.app.services['target_role_adapter'].chat(request,sid)
  self.assertTrue(result['fixture_only'])
  body=json.loads(self.record[-1]['body']);self.assertEqual(body['message'],'quoted\n\nhello MATERIAL-REWRITE')
  self.assertIn('[mimi-ui capabilities]',body['instructions'])
  self.assertEqual(self.record[-1]['body'],json.dumps(body,ensure_ascii=False).encode())
 def test_partial_bootstrap_and_no_alias_without_verifier(self):
  from unittest.mock import patch
  from server.shared.transport import ApiError
  client=self.host.clients[('fixture-owner','scope')]['maint']
  with patch.object(client,'open',side_effect=ApiError(503,'FIXTURE_DOWN','down')):
   result=self.bootstrap()['routes']
  self.assertEqual({r['bot_id']:r['state'] for r in result},{'mimi':'active','a3':'pending_native'})
  self.assertEqual(len(self.posts),1)
  self.assertEqual(len(self.bootstrap()['routes']),2);self.assertEqual(len(self.posts),2)
  sid=result[0]['native_sid']
  self.host.observe({'origin_session_id':sid,'payload':{'session_id':'unverified_child'}},identity=self.identity)
  with self.assertRaises(ApiError):self.host.call(self.identity,'resolve','unverified_child')

 def test_current_identity_and_trusted_lineage(self):
  row=self.bootstrap()['routes'][0];sid=row['native_sid'];profile=row['hermes_profile']
  child='verified_child';self.rows[profile][child]={'id':child,'parent':sid}
  self.host.verifier=lambda snapshot,old,new:self.rows[snapshot['hermes_profile']].get(new,{}).get('parent')==old
  self.host.observe({'origin_session_id':sid,'payload':{'session_id':child}},identity=self.identity)
  self.assertEqual(self.host.call(self.identity,'resolve',sid)['native_sid'],child)
  self.identity={**self.identity,'authenticated':False}
  self.assertEqual(self.request('mimi_profiles/bindings')[0],401)

 def test_session_bound_run_readback(self):
  rows=self.bootstrap()['routes'];a,b=rows
  sid=a['native_sid'];profile=a['hermes_profile'];client=self.host.native_for(self.identity).for_session(sid)
  run={'run_id':'run_good','session_id':sid,'status':'completed'};self.runs[profile]['run_good']=run
  path='target_role/sessions/'+sid+'/runs/run_good'
  self.assertEqual(self.request(path),(200,run))
  self.assertEqual(client.open('GET','/v1/runs/run_good'),run)
  from server.features.target_role.feature import SessionProxy
  from unittest.mock import Mock
  import io
  dispatcher=Mock();receipt={'before_ids':set(),'target':{'seat_id':'fixture'}}
  proxy=SessionProxy(io.BytesIO(),client,sid,receipt,dispatcher,lambda:None)
  proxy.run_id='run_good';proxy.close()
  dispatcher.complete.assert_called_once_with(receipt,run)
  self.runs[profile]['foreign']={'run_id':'foreign','session_id':b['native_sid'],'status':'completed'}
  other=self.host.provision(self.identity,a['bot_id'],'same-profile-other')['native_sid']
  self.runs[profile]['other']={'run_id':'other','session_id':other,'status':'completed'}
  self.runs[profile]['unknown']={'run_id':'unknown','session_id':'unknown_sid'}
  self.runs[profile]['wrong']={'run_id':'different','session_id':sid}
  for rid in ['foreign','other','unknown','wrong']:
   with self.assertRaises(ApiError):client.open('GET','/v1/runs/'+rid)
  for path in ['/v1/runs/%2Fbad','/v1/runs/run_good?profile=maint','/v1/runs/run_good/events']:
   with self.assertRaises(ApiError):client.open('GET',path)
  with self.assertRaises(ApiError):client.open('POST','/v1/runs/run_good')
  self.assertEqual(self.request('target_role/sessions/'+sid+'/runs/missing')[0],404)
  self.host.call(self.identity,'revoke',self.port,a['route_id'],a['revision'])
  with self.assertRaises(ApiError):client.open('GET','/v1/runs/run_good')
  self.assertEqual(self.request('target_role/sessions/'+sid+'/runs/run_good')[0],403)
 def test_chat_entry_projection(self):
  self.assertEqual(self.request('mimi_profiles/bindings')[1]['chat_entry'],{'configured':True,'reason':None})
  self.host.transport=None
  self.assertEqual(self.request('mimi_profiles/bindings')[1]['chat_entry'],{'configured':False,'reason':'admission_unconfigured'})
  self.host.transport=self.admit;self.host.services[('fixture-owner','scope')]._key=None
  self.assertEqual(self.request('mimi_profiles/bindings')[1]['chat_entry'],{'configured':False,'reason':'issuer_unconfigured'})

 def test_u01_stream_run_history(self):
  row=self.bootstrap()['routes'][0];sid=row['native_sid'];self.host.transport=self.stream_admit
  req=Request(f'http://127.0.0.1:{self.http.server_port}/api/features/target_role/sessions/{sid}/chat/stream',data=json.dumps({'message':'Synthetic fixture turn'}).encode(),headers={'Cookie':'synthetic=yes','Content-Type':'application/json'})
  with urlopen(req,timeout=10) as response:wire=response.read().decode()
  self.assertIn('run.completed',wire)
  rid=list(self.runs[row['hermes_profile']])[-1]
  self.assertEqual(self.request('target_role/sessions/'+sid+'/runs/'+rid)[1]['status'],'completed')
  history=self.request('target_role/sessions/'+sid+'/messages')[1]
  self.assertEqual(history['data'][-1]['native_message_identity']['native_identity'],'verified')

 def test_repeated_origin_lineage_and_negatives(self):
  row=self.bootstrap()['routes'][0];a=row['native_sid'];profile=row['hermes_profile'];edges={(a,'child_b'),('child_b','child_c')};seen=[]
  def verifier(snapshot,old,new):
   self.assertFalse(self.store._lock.locked());self.assertEqual(snapshot['effective_native_sid'],old);seen.append((old,new));return (old,new) in edges
  self.host.verifier=verifier
  def observe(child):self.host.observe({'origin_session_id':a,'payload':{'session_id':child}},identity=self.identity)
  observe('child_b');observe('child_c');self.assertEqual(seen,[(a,'child_b'),('child_b','child_c')])
  observe('child_c');self.assertEqual(len(seen),2)
  edges.update({('child_c','child_b'),('child_c',a)}) # even a verifier cannot move to an owned ancestor
  for child in ['child_b',a,'sibling','foreign','unproven']:
   with self.assertRaises(ApiError):observe(child)
  self.assertEqual(self.host.call(self.identity,'resolve',a)['native_sid'],'child_c')
  with self.assertRaises(ApiError):self.host.observe({'origin_session_id':'foreign_origin','payload':{'session_id':'child_d'}},identity=self.identity)
 def test_mark_before_post_restart_recovers_initial_slot(self):
  from server.shared.profiles_host import ProfilesHost
  root=Path(self.tmp.name)/'restart';scope=('fixture-owner','scope')
  options=dict(selectors=self.host.selectors,identity_for=self.host.identity_for,scopes={scope:dict(bindings={'mimi':'default'},config_revision='restart',native_port=self.port,clients=self.host.clients[scope])})
  with Store(root/'db',root/'blobs') as store:
   core=CoreServiceHost(store,scopes={});host=ProfilesHost(core,**options)
   row=host.call(self.identity,'bootstrap','mimi','original')
   reserved=host.call(self.identity,'reservation',self.port,row['route_id'])
   attempt=host.call(self.identity,'mark_native_attempt',self.port,row['route_id'],reserved['revision']);core.material_authority.close()
  self.assertEqual(self.posts,[])
  with Store(root/'db',root/'blobs') as store:
   core=CoreServiceHost(store,scopes={});host=ProfilesHost(core,**options)
   result=host.provision(self.identity,'mimi','original',bootstrap=True)
   self.assertEqual(result['state'],'active');self.assertEqual(result['native_sid'],reserved['native_sid'])
   self.assertEqual(host.call(self.identity,'reservation',self.port,row['route_id'])['attempt_id'],attempt['attempt_id'])
   core.material_authority.close()
  self.assertEqual(len(self.rows['default']),1);self.assertEqual(len(self.posts),1)
 def test_protocol_readback_mismatch_never_attempts(self):
  for index,payload in enumerate([{'session':{'id':'wrong'}},[],{'session':'malformed'}]):
   self.read_payload['default']=payload
   with self.assertRaises(ApiError) as error:self.host.provision(self.identity,'mimi','bad-'+str(index))
   self.assertEqual(error.exception.code,'NATIVE_READBACK_MISMATCH')
   self.assertEqual(error.exception.status,502)
  from unittest.mock import patch
  with patch.object(self.host.clients[('fixture-owner','scope')]['default'],'open',side_effect=ApiError(502,'HERMES_PROTOCOL','Invalid JSON fixture')):
   with self.assertRaises(ApiError) as invalid_json:self.host.provision(self.identity,'mimi','invalid-json')
  self.assertEqual(invalid_json.exception.code,'HERMES_PROTOCOL')
  response=self.request('mimi_profiles/bootstrap',{'request_key':'protocol-bootstrap'})[1]
  self.assertEqual(next(r for r in response['routes'] if r['bot_id']=='mimi')['error'],'NATIVE_READBACK_MISMATCH')
  self.assertFalse(any(post[0]=='default' for post in self.posts))
  for row in [r for r in self.host.bindings(self.identity)['routes'] if r['bot_id']=='mimi']:
   reservation=self.host.call(self.identity,'reservation',self.port,row['route_id']);self.assertIsNone(reservation['attempt_id']);self.assertEqual(reservation['state'],'pending_native')
 def test_real_message_authorizer_pagination(self):
  from assisthub_core.chat_feedback import HermesMessageAuthorizer,FeedbackError
  from deploy.mimi_cli.ui26_host import NativeTransport
  row=self.bootstrap()['routes'][0];sid=row['native_sid'];profile=row['hermes_profile']
  identity={**self.identity,'allowed_sessions':[sid]};client=self.host.native_for(identity)
  authorizer=HermesMessageAuthorizer(NativeTransport(client))
  self.messages[sid]=[dict(id=str(i),session_id=sid,role='assistant',content='fixture') for i in range(501)]
  self.assertTrue(authorizer(identity,sid,['500']))
  self.assertIn('/'+profile+'/api/sessions/'+sid+'/messages?limit=500&offset=500&order=oldest',self.gets)
  for patch in [dict(role='user'),dict(display_kind='hidden'),dict(session_id='foreign')]:
   self.messages[sid][-1]={**dict(id='500',session_id=sid,role='assistant'),**patch}
   with self.assertRaises(FeedbackError):authorizer(identity,sid,['500'])
  maint=self.host.bindings(self.identity)['routes'][1]['native_sid']
  bound_authorizer=HermesMessageAuthorizer(NativeTransport(client.for_session(sid)))
  with self.assertRaises(ApiError):bound_authorizer({**identity,'allowed_sessions':[sid,maint]},maint,['500'])
  for query in ['limit=-1','limit=501','offset=-1','limit=1&limit=2','limit=x','order=newest','extra=1','offset=1#fragment','%6cimit=1','limit=1+0','offset=99999999999','limit=1\n','limit=1\t','']:
   with self.assertRaises(ApiError):client.open('GET','/api/sessions/'+sid+'/messages?'+query)
  for path in ['/api/sessions/%75'+sid[1:]+'/messages?limit=1','/api/sessions/'+sid+'/chat?limit=1']:
   with self.assertRaises(ApiError):client.open('POST' if '/chat?' in path else 'GET',path)

if __name__=='__main__':unittest.main()
