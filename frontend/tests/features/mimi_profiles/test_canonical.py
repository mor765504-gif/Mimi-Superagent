"""Actual App/C1/C4/U01/Node with synthetic native protocol/admission only."""
import test_host as fixtures
import unittest, json, io, threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from server.shared.transport import ApiError

CONTENT='Fixture card\n```mimi-ui\n<Card><Text>Canonical fixture</Text><Slider name="hours" value="2" min="1" max="8"/><Actions><Button turn="Read {hours} hours">Continue</Button></Actions></Card>\n```'

class CanonicalTests(unittest.TestCase):
 setUp=fixtures.HostTests.setUp
 admit=fixtures.HostTests.admit
 bootstrap=fixtures.HostTests.bootstrap
 def request(self,path,body=None,cookie=True,method=None):
  req=Request(f'http://127.0.0.1:{self.http.server_port}/api/features/'+path,data=None if body is None else json.dumps(body).encode(),method=method,headers={'Content-Type':'application/json',**({'Cookie':'synthetic=yes'} if cookie else {})})
  try:
   with urlopen(req,timeout=7) as r:return r.status,json.load(r)
  except HTTPError as e:return e.code,json.load(e)
 def canonical_admit(self,**kw):
  self.admit(**kw)
  sid=kw['envelope']['claims']['native_sid'];rid='canonical_'+str(len(self.record));mid='saved_'+rid;wire='msg_'+rid
  link=dict(native_identity='verified',role='assistant',origin_session_id=sid,session_id=sid,run_id=rid,stream_message_id=wire,message_id=mid,run_status='completed')
  userlink={**link,'role':'user','message_id':'user_'+rid,'stream_message_id':'user_wire_'+rid}
  self.messages[sid]=[dict(id='user_'+rid,session_id=sid,role='user',content=json.loads(kw['body'])['message'],native_message_identity=userlink),dict(id=mid,session_id=sid,role='assistant',content=CONTENT,native_message_identity=link)]
  self.runs[kw['profile']][rid]=dict(run_id=rid,session_id=sid,status='completed',native_message_identity=link)
  frames=[('run.started',{'user_message':{'role':'user','content':json.loads(kw['body'])['message']},'native_user_message_identity':userlink}),('message.started',{'message_id':wire,'message':{'id':wire,'role':'assistant'}}),('assistant.delta',{'message_id':wire,'delta':CONTENT}),('assistant.completed',{'message_id':wire,'content':CONTENT,'native_message_identity':link}),('run.completed',{'message_id':wire,'native_message_identity':link}),('done',{})]
  return io.BytesIO(''.join('event: '+name+'\ndata: '+json.dumps(dict(session_id=sid,run_id=rid,**payload))+'\n\n' for name,payload in frames).encode())
 def send(self,sid):
  self.host.transport=self.canonical_admit
  req=Request(f'http://127.0.0.1:{self.http.server_port}/api/features/target_role/sessions/{sid}/chat/stream',data=json.dumps({'message':'Canonical protocol fixture'}).encode(),headers={'Cookie':'synthetic=yes','Content-Type':'application/json'})
  with urlopen(req,timeout=10) as r:wire=r.read().decode()
  self.assertIn('run.completed',wire)
  return self.request('gu_renderer/blocks?session_id='+sid)[1]['records'][0]
 def test_actual_repository_canonical_control_and_isolation(self):
  rows=self.bootstrap()['routes'];repo=self.app.services['gu_renderer']
  self.assertIs(repo.store,self.store);self.assertIs(repo.authority_fence.__self__,self.host)
  observed=[];original=self.app.services['target_role']['observe_session_event']
  def observe(event,**kw):
   original(event,**kw)
   if event['name']=='assistant.completed':
    with self.store._lock:
     row=self.store.conn.execute('SELECT record_json FROM ui26_gu_messages WHERE session_id=?',(event['payload']['session_id'],)).fetchone()
     self.assertIsNotNone(row);self.assertFalse(json.loads(row[0])['blocks'][0]['actions_enabled'])
   with self.store._lock:observed.append((event['name'],len(repo._pending),self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0]))
  self.app.services['target_role']['observe_session_event']=observe
  for row in rows:
   sid=row['native_sid'];record=self.send(sid);self.assertEqual(record['native_identity'],'verified')
   block=record['blocks'][0];self.assertTrue(block['actions_enabled'])
   body=dict(session_id=sid,message_id=record['message_id'],block_id=block['block_id'],name='hours',value=5,expected_version=block['state_revision'])
   status,saved=self.request('gu_renderer/state',body,method='PUT');self.assertEqual(status,200,saved)
   self.assertEqual(saved['record']['blocks'][0]['state']['hours'],5)
   self.assertEqual(self.request('gu_renderer/state',body,method='PUT')[0],409)
   other=next(r['native_sid'] for r in rows if r!=row)
   before=self.request('gu_renderer/blocks?session_id='+other)[1]
   status,error=self.request('gu_renderer/state',{**body,'session_id':other},method='PUT')
   self.assertEqual(status,404,error);self.assertEqual(error['error']['code'],'BLOCK_NOT_FOUND')
   self.assertEqual(self.request('gu_renderer/blocks?session_id='+other)[1],before)
   reread=self.request('gu_renderer/blocks?session_id='+sid)[1]['records'];self.assertEqual(len(reread),1);self.assertEqual(reread[0]['message_id'],record['message_id']);self.assertEqual(reread[0]['blocks'][0]['state']['hours'],5)
  self.assertTrue(any(name=='assistant.delta' and pending>0 and count==0 for name,pending,count in observed))
  with self.store._lock:self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0],2)
 def test_native_source_rejection_and_no_run_adoption(self):
  row=self.bootstrap()['routes'][0];sid=row['native_sid'];record=self.send(sid);mid=record['message_id']
  for change in [{'role':'user'},{'display_kind':'hidden'}]:
   original=dict(self.messages[sid][-1]);self.messages[sid][-1].update(change)
   self.assertEqual(self.request('gu_renderer/blocks?session_id='+sid)[0],403)
   from server.features.target_role.feature import TrustedObservation
   with self.assertRaises(ValueError):
    TrustedObservation(self.app.services['target_role']['observe_session_event'],{**self.identity,'allowed_sessions':[sid]},sid).publish('assistant.completed',dict(session_id=sid,run_id=record['run_id'],message_id=original['native_message_identity']['stream_message_id'],content=CONTENT,native_message_identity=original['native_message_identity']))
   self.messages[sid][-1]=original
  saved=self.messages[sid];self.messages[sid]=[];self.assertEqual(self.request('gu_renderer/blocks?session_id='+sid)[0],403);self.messages[sid]=saved
  from server.features.target_role.feature import TrustedObservation
  auth={**self.identity,'allowed_sessions':[sid]}
  link={**saved[-1]['native_message_identity'],'run_id':'foreign_run'}
  with self.assertRaises(ValueError):
   TrustedObservation(self.app.services['target_role']['observe_session_event'],auth,sid).publish('assistant.completed',dict(session_id=sid,run_id='foreign_run',message_id=link['stream_message_id'],content=CONTENT,native_message_identity=link))
  self.assertEqual(self.request('gu_renderer/blocks?session_id='+sid)[1]['records'][0]['run_id'],record['run_id'])
 def test_revoke_after_proof_final_hold_denies_http_and_observer(self):
  for operation in ['get','history','control','observe']:
   with self.subTest(operation=operation):
    row=self.host.provision(self.identity,'mimi','revoke-'+operation);sid=row['native_sid'];record=self.send(sid);block=record['blocks'][0]
    repo=self.app.services['gu_renderer'];real=repo.authority_fence;entered=threading.Event();release=threading.Event()
    class Barrier:
     def __init__(self,fence):self.fence=fence
     @contextmanager
     def hold(self,*args):
      entered.set()
      if not release.wait(4):raise TimeoutError('test barrier deadline')
      with self.fence.hold(*args):yield
    repo.authority_fence=lambda identity,sid:Barrier(real(identity,sid))
    before=self.store.conn.execute('SELECT record_json FROM ui26_gu_messages WHERE session_id=?',(sid,)).fetchone()[0]
    proofs=len(self.gets)
    def work():
     if operation in ('get','history'):return self.request('gu_renderer/blocks?session_id='+sid+('&message_id='+record['message_id'] if operation=='get' else ''))
     if operation=='control':return self.request('gu_renderer/state',dict(session_id=sid,message_id=record['message_id'],block_id=block['block_id'],name='hours',value=6,expected_version=block['state_revision']),method='PUT')
     from server.features.target_role.feature import TrustedObservation
     auth={**self.identity,'allowed_sessions':[sid]};link=self.messages[sid][-1]['native_message_identity']
     try:
      TrustedObservation(self.app.services['target_role']['observe_session_event'],auth,sid).publish('assistant.completed',dict(session_id=sid,run_id=record['run_id'],message_id=link['stream_message_id'],content=CONTENT,native_message_identity=link))
     except ValueError as e:return (e.status,{})
     return (200,{})
    with ThreadPoolExecutor(1) as pool:
     future=pool.submit(work)
     try:
      self.assertTrue(entered.wait(5));self.assertGreater(len(self.gets),proofs);self.host.call(self.identity,'revoke',self.port,row['route_id'],row['revision'])
     finally:release.set()
     self.assertEqual(future.result(timeout=7)[0],403)
    repo.authority_fence=real
    with self.store._lock:self.assertEqual(self.store.conn.execute('SELECT record_json FROM ui26_gu_messages WHERE session_id=?',(sid,)).fetchone()[0],before)
 def test_core_progress_while_native_and_renderer_wait(self):
  row=self.bootstrap()['routes'][0];sid=row['native_sid'];record=self.send(sid);repo=self.app.services['gu_renderer']
  for component in ['native','renderer']:
   entered=threading.Event();release=threading.Event()
   from unittest.mock import patch
   target=self.host.clients[('fixture-owner','scope')][row['hermes_profile']] if component=='native' else repo.renderer
   name='open_wire' if component=='native' else 'call';original=getattr(target,name)
   def blocked(*a,**kw):
    entered.set()
    if not release.wait(4):raise TimeoutError('external test deadline')
    return original(*a,**kw)
   def work():
    if component=='native':return self.request('gu_renderer/blocks?session_id='+sid)
    b=record['blocks'][0]
    return self.request('gu_renderer/state',dict(session_id=sid,message_id=record['message_id'],block_id=b['block_id'],name='hours',value=4,expected_version=b['state_revision']),method='PUT')
   with patch.object(target,name,blocked),ThreadPoolExecutor(1) as pool:
    future=pool.submit(work)
    try:
     self.assertTrue(entered.wait(5));status,result=self.request('mimi_goals/command',{'operation':'create_goal','args':{'title':'Unrelated Core progress '+component,'request_key':'progress-'+component}});self.assertEqual(status,200,result);self.assertTrue(result)
    finally:release.set()
    self.assertEqual(future.result(timeout=7)[0],200)
 def test_required_fence_interface_fails_explicitly(self):
  from unittest.mock import patch
  from server.shared.ui26_host import create_application
  service=next(iter(self.host.services.values()))
  with patch.object(type(service),'capture_route_fence',None):
   # Same actual constructor must reject a paired backend without C4 support.
   with self.assertRaisesRegex(ValueError,'profile_gu_authority_fence_required'):
    create_application(self.core,root=fixtures.ROOT,identity_for=lambda _:self.identity,verify_session=lambda _:'selected',native_for=lambda _:None,selectors=self.host.selectors,profile_config=dict(scopes={('fixture-owner','scope'):dict(bindings={'mimi':'default'},config_revision='v',native_port=self.port,clients=self.host.clients[('fixture-owner','scope')])}))
