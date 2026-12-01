"""Candidate NativeEnterpriseIdentityBindings/Core/App; synthetic generator/native chat only."""
import os,sys,json,tempfile,threading,subprocess,importlib.util,hashlib
from pathlib import Path
from datetime import datetime,timedelta,timezone
here=Path(__file__).resolve();repo=here.parents[4];ui=repo/'frontend';backend=Path(os.environ.get('MCP_BACKEND_ROOT',repo if (repo/'core/assisthub_core/server.py').is_file() else repo/'backend')).resolve();sys.path[:0]=[str(ui/'tests/features/mcp_lifecycle'),str(ui),str(backend),str(backend/'core')]
from fixture_support import chrome_binary,output_directory,wait_devtools
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreSession,EnterpriseWatchClient
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from core.tests.test_material_authority import event,material
from deploy.mimi_cli.enterprise_service import bind_enterprise
from assisthub_core.enterprise_meetings.action_repository import encode
from server.app import App,create_server
from server.features.enterprise_access.feature import HostAccess,register as ar
from server.features.enterprise_meetings.feature import register as mr
from server.features.target_role.feature import register as tr
from server.features.target_role.hermes import HermesClient
spec=importlib.util.spec_from_file_location('meeting_native',ui/'tests/integration/ui26/isolated_host.py');nm=importlib.util.module_from_spec(spec);spec.loader.exec_module(nm)
class ProfileVerifier:
 def __init__(self,key):self.verifiers={p:TurnVerifier(key,owner='owner',chat='chat',profile=p) for p in ('profile-a','profile-b')}
 def verify(self,credential,tool,args,**kwargs):
  p=credential.get('claims',{}).get('event',{}).get('profile');return self.verifiers[p].verify(credential,tool,args,**kwargs)
out=output_directory();chrome_bin=chrome_binary()
source_files=['frontend/web/shell/enterprise.js','frontend/server/features/enterprise_access/feature.py','frontend/web/features/enterprise_meetings/actions.js','frontend/web/features/enterprise_meetings/intent_store.js','backend/deploy/mimi_cli/enterprise_service.py','backend/deploy/mimi_cli/invocation_authority.py','backend/core/assisthub_core/core_protocol.py','backend/core/assisthub_core/asr_completion.py']
source_files += ['backend/core/assisthub_core/server.py','backend/core/assisthub_core/store.py','backend/core/assisthub_core/enterprise_meetings/actions.py','backend/core/assisthub_core/enterprise_meetings/minutes.py','backend/core/assisthub_core/enterprise_meetings/transcript.py','backend/deploy/mimi_cli/enterprise_native_context.py']
def hashes():
 return {p:hashlib.sha256((backend/p.removeprefix('backend/') if p.startswith('backend/') else repo/p).read_bytes()).hexdigest() for p in source_files}
before=hashes();(out/'runtime-identity.json').write_text(json.dumps({'pid':os.getpid(),'core_source':str(backend/'core/assisthub_core/server.py'),'app_source':str(ui/'server/app.py'),'python':sys.executable,'chrome':chrome_bin},indent=2));(out/'sources-before.json').write_text(json.dumps(before,indent=2))
with tempfile.TemporaryDirectory(prefix='mtg-',dir='/tmp') as temp:
 root=Path(temp);key=b'x'*32;core=CoreServer(root/'db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=ProfileVerifier(key));bindings=core.install_native_enterprise_bindings();deadline=datetime.now(timezone.utc)+timedelta(hours=1)
 ops=['load_transcript','save_transcript','get_minutes','confirm_action','receipt','receipt_by_key','asr_archive_commit'];grants=[Grant('customer','owner','owner','enterprise','context','read',deadline,False)]
 grants += [Grant('customer','owner','owner','enterprise_meetings',op,'execute',deadline,False) for op in ops]
 grants += [Grant('customer','owner','owner','transcript','t',action,deadline,False) for action in ('read','write')]
 proposal=hashlib.sha256(encode(['t',2,{'text':'Follow up','segmentIndexes':[0]}]).encode()).hexdigest()
 grants += [Grant('customer','owner','owner','meeting_action',proposal,action,deadline,False) for action in ('read','write')]
 authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,tuple(grants)),core.notification_fence);generations=[]
 service=bind_enterprise(core.services,bindings.session_context,minutes_generator=lambda t:generations.append(t) or dict(decisions=[],disagreements=[],unresolved=[],actions=[dict(text='Follow up',segment_indices=[0])]))
 core.start();client=CoreClient(root/'host.sock');sources=[];selectors={};subject=['profile-a'];native=nm.NativeProtocol();http=None;chrome=None;access=None
 try:
  for profile in ('profile-a','profile-b'):
   source=CoreSession(root/'host.sock').connect();sources.append(source);e=event(profile);e['profile']=profile;payload=dict(challenge=source.material_authority('challenge',{}),materials=[material(profile)],actions=['read']);signed=TurnSigner(key,owner='owner',chat='chat',profile=profile).issue(e,'material_issue',payload);binding=source.material_authority('issue',dict(payload=payload,credential=signed));bindings.register(binding,customer='customer',principal='owner',session='session-a',generation=1,role='owner',authority=authority);selectors[('owner',profile)]=binding['selector']
  client.enterprise_meetings(selectors[('owner','profile-a')],'save_transcript',dict(transcript_id='t',expected_revision=0,segments=[dict(text='original',start_ms=0,end_ms=1000)]))
  def selector(auth):return selectors.get((auth.get('principal'),auth.get('profile')))
  access=HostAccess(client.call,selector,watch_factory=lambda s:EnterpriseWatchClient(root/'host.sock',s,timeout=310),poll_wait=.5)
  app=App(root=ui,services={'enterprise_access':access,'enterprise_meetings':{'client':client,'selectors':selectors},'target_role':{'hermes':HermesClient(native.url),'roles':lambda:[],'registry':lambda:{'version':'fixture','seats':[]}}});app.set_auth_provider(lambda _:dict(authenticated=True,principal='owner',profile=subject[0],allowed_sessions=['session-a'],allowed_seats=[]));ar(app);mr(app);tr(app)
  counts={};requests=[]
  def snapshot():
   with core.store._lock:
    return dict(tasks=core.store.conn.execute('select count(*) from tasks').fetchone()[0],intents=core.store.conn.execute('select count(*) from meeting_action_intents').fetchone()[0],minutes=core.store.conn.execute('select count(*) from enterprise_minutes').fetchone()[0],transcripts=core.store.conn.execute('select count(*) from enterprise_transcript_revisions').fetchone()[0],receipts=[json.loads(r[0]) for r in core.store.conn.execute('select receipt from meeting_action_intents where receipt is not null')],generations=len(generations),watches=len(access._watches),counts=dict(counts),requests=list(requests))
  def replace(removed):authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in grants if not(g.object_kind=='enterprise_meetings' and g.object_id in removed) and not(removed and 'load_transcript' in removed and g.object_kind=='transcript'))))
  http=create_server(app,0);http.socket.listen(128);base=http.RequestHandlerClass
  class Handler(base):
   def do_GET(self):
    counts[self.path]=counts.get(self.path,0)+1
    if self.path=='/fixture-state':self.send_bytes(200,json.dumps(snapshot()).encode(),'application/json')
    elif self.path=='/fixture-deny':replace({'confirm_action'});self.send_bytes(200,b'{}','application/json')
    elif self.path=='/fixture-allow':replace(set());self.send_bytes(200,b'{}','application/json')
    elif self.path=='/fixture-receipt-only':replace({'load_transcript','save_transcript','get_minutes','confirm_action'});self.send_bytes(200,b'{}','application/json')
    elif self.path=='/fixture-profile-b':subject[0]='profile-b';self.send_bytes(200,b'{}','application/json')
    else:super().do_GET()
   def do_POST(self):
    counts[self.path]=counts.get(self.path,0)+1
    if self.path.startswith('/api/features/enterprise_meetings/'):
     raw=self.rfile.read(int(self.headers.get('Content-Length','0')));import io;self.rfile=io.BytesIO(raw);requests.append(dict(path=self.path,body=json.loads(raw)))
    super().do_POST()
  http.RequestHandlerClass=Handler;threading.Thread(target=http.serve_forever,daemon=True).start()
  chrome=subprocess.Popen([chrome_bin,'--headless=new','--no-first-run','--disable-background-networking','--no-proxy-server','--password-store=basic','--use-mock-keychain','--remote-debugging-port=0','--user-data-dir='+str(root/'chrome'),'about:blank'],stdout=(out/'chrome.log').open('w'),stderr=subprocess.STDOUT)
  port=wait_devtools(chrome,root/'chrome/DevToolsActivePort');result=subprocess.run(['node',str(here.with_name('join-browser.mjs')),port,str(out),str(http.server_port)],capture_output=True,text=True,timeout=110);(out/'browser.log').write_text(result.stdout+result.stderr);print(result.stdout,end='');print(result.stderr,end='',file=sys.stderr);result.check_returncode();(out/'core-readback.json').write_text(json.dumps(snapshot(),indent=2))
 finally:
  if chrome and chrome.poll() is None:chrome.terminate();chrome.wait(timeout=10)
  if http:http.shutdown();http.server_close()
  if access:access.close()
  for s in sources:s.close()
  core.stop();native.close();after=hashes();(out/'sources-after.json').write_text(json.dumps(after,indent=2));(out/'source-state.json').write_text(json.dumps({'unchanged_during_run':before==after}))
