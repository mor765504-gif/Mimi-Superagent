"""Explicit integration test against the supplied existing D03 backend."""
import os
from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
backend_input = os.environ.get('D03_BACKEND_ROOT')
if not backend_input:
    raise SystemExit('D03_BACKEND_ROOT must explicitly specify the existing D03 backend root')
backend_path = Path(backend_input).resolve()
if not (backend_path / 'core/assisthub_core/server.py').is_file() or not (backend_path / 'deploy/mimi_cli/enterprise_native_context.py').is_file():
    raise SystemExit('D03_BACKEND_ROOT must point to an existing D03 backend source tree')

from server.app import App, Request, Response
from server.shared.transport import ApiError

class Epoch7NativeWire(unittest.TestCase):
 def test_actual_native_generation_changes_and_source_eof_denies(self):
  import os,sys,tempfile,threading,urllib.request,urllib.error,json,time
  from pathlib import Path
  from datetime import datetime,timedelta,timezone
  backend=Path(os.environ['D03_BACKEND_ROOT']).resolve()
  sys.path[:0]=[str(backend),str(backend/'core')]
  from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
  from assisthub_core.core_protocol import CoreClient,CoreSession,EnterpriseWatchClient,CoreError
  from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
  from assisthub_core.server import CoreServer
  from core.tests.test_material_authority import event,material
  from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
  from deploy.mimi_cli.enterprise_service import bind_enterprise
  from server.features.enterprise_access.feature import HostAccess,register as register_access
  with tempfile.TemporaryDirectory(prefix='d03-e7-',dir='/tmp') as tmp:
   root=Path(tmp); key=b'x'*32
   server=CoreServer(root/'db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
   bindings=NativeEnterpriseIdentityBindings(server.services.material_authority,fence=server.notification_fence,store=server.store)
   server.services.install_native_enterprise_bindings(bindings)
   grant=Grant('customer','owner','owner','enterprise','context','read',datetime.now(timezone.utc)+timedelta(hours=1),False)
   authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,(grant,)),server.notification_fence)
   bind_enterprise(server.services,bindings.session_context);server.start()
   try:
    with CoreSession(root/'host.sock') as first,CoreSession(root/'host.sock') as second:
     def issue(session,name):
      challenge=session.material_authority('challenge',{});payload={'challenge':challenge,'materials':[material(name)],'actions':['read']}
      credential=TurnSigner(key,owner='owner',chat='chat').issue(event(name),'material_issue',payload)
      return session.material_authority('issue',{'payload':payload,'credential':credential})
     one=issue(first,'native-1');bindings.register(one,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=authority)
     current={'selector':one['selector']};client=CoreClient(root/'host.sock')
     with self.assertRaises(CoreError) as public:CoreClient(root/'public.sock').call('enterprise_watch',{'selector':one['selector'],'operation':'subscribe','args':{}})
     self.assertEqual(public.exception.code,'SERVICE_REJECTED')
     bridge=HostAccess(client.call,lambda auth:current['selector'],watch_factory=lambda selector:EnterpriseWatchClient(root/'host.sock',selector,timeout=310),poll_wait=.1)
     actor={'principal':'owner','authenticated':True};app=App(services={'enterprise_access':bridge});app.set_auth_provider(lambda _:dict(authenticated=actor['authenticated'],principal=actor['principal'],profile='secretary-school'));register_access(app)
     from server.app import create_server
     http=create_server(app,0);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
     def req():
      with urllib.request.urlopen('http://127.0.0.1:%s/api/features/enterprise_access/context'%http.server_port,timeout=3) as response:return json.load(response)
     def post(path,body):
      request=urllib.request.Request('http://127.0.0.1:%s/api/features/enterprise_access/watch/'%http.server_port+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
      with urllib.request.urlopen(request,timeout=3) as response:return json.load(response)
     def opened():
      x=post('open',{});self.assertEqual((x['type'],x['sequence']),('snapshot',0));return {'watch_id':x['watch_id'],'stream_epoch':x['stream_epoch'],'sequence':0}
     def terminal(args,reason):
      for _ in range(60):
       frame=post('poll',args)
       if frame['type']=='invalidate':break
      else:self.fail('actual native invalidation absent')
      self.assertEqual((frame['sequence'],frame['reason']),(1,reason));self.assertEqual(set(frame),{'version','type','stream_epoch','sequence','reason'})
     try:
      before=req();self.assertEqual(before['generation'],1)
      wrong=opened();actor['principal']='other'
      with self.assertRaises(urllib.error.HTTPError) as denied:post('poll',wrong)
      self.assertEqual(denied.exception.code,403);actor['principal']='owner'
      actor['authenticated']=False
      with self.assertRaises(urllib.error.HTTPError) as anon:post('open',{})
      self.assertEqual(anon.exception.code,401);actor['authenticated']=True
      def core_empty():
       until=time.monotonic()+3
       while bindings._watches and time.monotonic()<until:time.sleep(.02)
       self.assertFalse(bindings._watches)
      closed=opened();self.assertEqual(post('close',closed),{'closed':True});core_empty()
      idle=opened();started=time.monotonic()
      while time.monotonic()-started<33:
       with bridge._watch_lock: present=idle['watch_id'] in bridge._watches
       if not present:break
       time.sleep(.2)
      self.assertFalse(present);elapsed=time.monotonic()-started;self.assertGreaterEqual(elapsed,29);self.assertLess(elapsed,33);print('REAL_WATCH_IDLE_CLEANUP_SECONDS',round(elapsed,2),flush=True);core_empty();print('REAL_CORE_WATCHES_AFTER_CLOSE_AND_IDLE',len(bindings._watches),flush=True)
      watch=opened()
      two=issue(second,'native-2');bindings.register(two,customer='customer',principal='owner',session='session',generation=2,role='owner',authority=authority)
      terminal(watch,'binding_changed')
      with self.assertRaises(urllib.error.HTTPError) as rejected:req()
      self.assertEqual(rejected.exception.code,403)
      current['selector']=two['selector'];after=req();self.assertEqual(after['generation'],2)
      self.assertEqual({k:v for k,v in before.items() if k!='generation'},{k:v for k,v in after.items() if k!='generation'})
      watch=opened();second.close();terminal(watch,'source_eof')
      with self.assertRaises(urllib.error.HTTPError) as eof:req()
      self.assertEqual(eof.exception.code,403)
      third=CoreSession(root/'host.sock').connect()
      try:
       three=issue(third,'native-3');bindings.register(three,customer='customer',principal='owner',session='session',generation=3,role='owner',authority=authority);current['selector']=three['selector']
       watch=opened();bindings.revoke(three['selector']);terminal(watch,'revoked')
      finally:third.close()
      fourth=CoreSession(root/'host.sock').connect()
      try:
       four=issue(fourth,'native-4');bindings.register(four,customer='customer',principal='owner',session='session',generation=4,role='owner',authority=authority);current['selector']=four['selector']
       watch=opened();stop_event=event('stop-4','/stop');payload={'binding':four};credential=TurnSigner(key,owner='owner',chat='chat').issue(stop_event,'material_revoke',payload)
       fourth.material_authority('revoke',{'payload':payload,'credential':credential});terminal(watch,'stopped')
      finally:fourth.close()
     finally:
      bridge.close();http.shutdown();http.server_close();thread.join()
   finally:server.stop()


class StrictWatchWire(unittest.TestCase):
 def test_malformed_gap_eof_timeout_fail_closed(self):
  import json,socket,tempfile,threading,time
  sys.path[:0]=[str(backend_path),str(backend_path/'core')]
  from assisthub_core.core_protocol import EnterpriseWatchClient,CoreUnavailable
  states=('available','unconfigured')
  operations={k:'available' for k in ('list_materials','get_revision','revise','revise_cell','answer','export','load_transcript','save_transcript','get_minutes','confirm_action','receipt','receipt_by_key')}
  context=dict(version='enterprise-context/1',session_id='s',customer_id='c',principal_id='p',generation=1,capabilities=dict(finance=states[0],meetings=states[0],browser=states[1]),operations=operations)
  with tempfile.TemporaryDirectory(prefix='n93-wire-',dir='/tmp') as tmp:
   for mode in ('malformed','gap','eof','timeout'):
    with self.subTest(mode=mode):
     path=Path(tmp)/(mode+'.sock');listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);listener.bind(str(path));listener.listen(1)
     def serve():
      conn,_=listener.accept()
      with conn:
       buf=b''
       while b'\n' not in buf:buf+=conn.recv(4096)
       request=json.loads(buf);response=lambda frame:(json.dumps(dict(v='1',id=request['id'],ok=True,result=frame,error=None))+'\n').encode()
       snapshot=dict(version='enterprise-watch/1',type='snapshot',stream_epoch='e',sequence=0,context=context)
       if mode=='malformed':snapshot['unexpected']='bad'
       conn.sendall(response(snapshot))
       if mode=='gap':conn.sendall(response(dict(version='enterprise-watch/1',type='invalidate',stream_epoch='e',sequence=2,reason='revoked')))
       if mode=='timeout':time.sleep(.3)
      listener.close()
     thread=threading.Thread(target=serve);thread.start();client=EnterpriseWatchClient(path,'synthetic-selector',timeout=.1)
     try:
      if mode!='malformed':self.assertEqual(client.next_frame()['sequence'],0)
      with self.assertRaises(CoreUnavailable):client.next_frame()
     finally:client.close();thread.join(timeout=3)
     self.assertFalse(thread.is_alive())

if __name__=='__main__':unittest.main()
