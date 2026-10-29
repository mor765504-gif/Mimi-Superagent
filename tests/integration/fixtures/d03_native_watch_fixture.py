"""Actual Core/native watch and normal App; signed identities and content synthetic."""
import os,sys,tempfile,threading,time,subprocess,json,hashlib,shutil
from pathlib import Path
from datetime import datetime,timedelta,timezone
from urllib.parse import urlsplit
ui=Path(os.environ['D03_UI_ROOT']).resolve();backend=Path(os.environ['D03_BACKEND_ROOT']).resolve()
requested_out = os.environ.get('D03_NATIVE_WATCH_OUT')
if requested_out is not None:
 if not requested_out or not Path(requested_out).is_absolute():
  raise SystemExit('D03_NATIVE_WATCH_OUT must be an absolute new directory')
 dest=Path(requested_out)
 try: dest.mkdir(mode=0o700)
 except FileExistsError: raise SystemExit('D03_NATIVE_WATCH_OUT already exists; refusing to overwrite') from None
else:
 base=ui/'work/d03/I-U/epoch7/native-runs'
 base.mkdir(mode=0o700,parents=True,exist_ok=True)
 dest=Path(tempfile.mkdtemp(prefix='native-watch-',dir=base))
print('ACTUAL_EVIDENCE_DIR',str(dest),flush=True)
sys.path[:0]=[str(ui),str(backend),str(backend/'core')]
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from assisthub_core.core_protocol import CoreClient,CoreSession,EnterpriseWatchClient
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_meetings.action_repository import encode
from assisthub_core.enterprise_finance.jobs import save_revision,begin_processing,complete_sourced_processing
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event,material
from deploy.mimi_cli.enterprise_service import bind_enterprise
from server.app import App,create_server
from server.features.enterprise_access.feature import HostAccess,register as access_register
from server.features.enterprise_finance.feature import HostFinance,register as finance_register
from server.features.enterprise_meetings.feature import register as meeting_register

with tempfile.TemporaryDirectory(prefix='d03-n93-',dir='/tmp') as temp:
 root=Path(temp); key=b'x'*32; sources=[];chrome=None;log=None;http=None;access=None
 server=CoreServer(root/'db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
 bindings=server.install_native_enterprise_bindings()
 deadline=datetime.now(timezone.utc)+timedelta(hours=1)
 grants=tuple(Grant(c,'owner','owner',kind,obj,action,deadline,False) for c in ('customer-a','customer-b') for kind,obj,actions in [('enterprise','context',('read',)),('financial_document','d',('read','write','export')),('transcript','t',('read','write'))] for action in actions)
 proposal=hashlib.sha256(encode(['t',1,{'text':'synthetic proposed action','segmentIndexes':[0]}]).encode()).hexdigest()
 grants += tuple(Grant(c,'owner','owner','meeting_action',proposal,action,deadline,False) for c in ('customer-a','customer-b') for action in ('read','write'))
 authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),server.notification_fence)
 repo=SQLiteRepository(server.store)
 # Deliberately synthetic text records, stored only through actual Core producer APIs; not a user PDF.
 for customer,value in [('customer-a','12.50'),('customer-b','88.00')]:
  doc=customer+':d';cell=dict(document_id=doc,revision='r1',page=1,table=1,row=1,column=1,text=value,verification_status='unverified')
  save_revision(repo,doc,None,'r1',[cell]);job=begin_processing(repo,customer+'-job',doc,'r1')
  complete_sourced_processing(repo,customer+'-job',job['attempt'],doc,'r1',[dict(id='f',payload=dict(value=value,currency='USD',unit='million',period='2025'),sources=[cell])])
 def listing(customer):
  with server.store._lock: row=server.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(customer+':d',)).fetchone()
  return [dict(document_id='d',revision=row[0],title='Synthetic native statement')] if row else []
 def selector(c,p,q,r):
  if p!='owner' or q!='Revenue?' or r!='r1':raise ValueError('synthetic selector mismatch')
  return dict(document_id='d',fact_ids=['f'])
 def answerer(q,e):return 'SYNTHETIC VALUE '+e['facts'][0]['payload']['value']
 bind_enterprise(server.services,bindings.session_context,material_listing=listing,finance_key=lambda c,d:c+':'+d,finance_selector=selector,finance_answerer=answerer,minutes_generator=lambda snapshot: {'decisions':[],'disagreements':[],'unresolved':[],'actions':[{'text':'synthetic proposed action','segment_indices':[0]}]})
 server.start(); print('ACTUAL_CORE_PID',os.getpid(),'CORE_MODE','same-process-threads','SCHEMA_VERSION',server.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'BACKEND_CORE_PROTOCOL_SHA256',hashlib.sha256((backend/'core/assisthub_core/core_protocol.py').read_bytes()).hexdigest(),'BACKEND_SERVER_SHA256',hashlib.sha256((backend/'core/assisthub_core/server.py').read_bytes()).hexdigest(),flush=True)
 def issue(number):
  source=CoreSession(root/'host.sock').connect();sources.append(source)
  challenge=source.material_authority('challenge',{});payload=dict(challenge=challenge,materials=[material('source-'+str(number))],actions=['read'])
  signed=TurnSigner(key,owner='owner',chat='chat').issue(event('source-'+str(number)),'material_issue',payload)
  return source.material_authority('issue',dict(payload=payload,credential=signed))
 current={'selector':None,'generation':0}; mutation_lock=threading.Lock()
 def change():
  with mutation_lock:
   gen=current['generation']+1;native=issue(gen);customer='customer-a' if gen<3 or gen>=4 else 'customer-b';session='session-a' if gen<3 or gen>=4 else 'session-b'
   with server.notification_fence.hold():
    bindings.register(native,customer=customer,principal='owner',session=session,generation=gen,role='owner',authority=authority)
    current.update(selector=native['selector'],generation=gen)
   return {'generation':gen,'customer':customer,'session':session}
 change();client=CoreClient(root/'host.sock')
 seed=client.call('enterprise_meetings',dict(selector=current['selector'],operation='save_transcript',args=dict(transcript_id='t',expected_revision=0,segments=[dict(text='SYNTHETIC MEETING SEGMENT',start_ms=0,end_ms=1000)])))
 assert seed['payload']['revision']==1
 def getselector(auth):return current['selector'] if auth.get('principal')=='owner' and auth.get('profile')=='secretary-school' else None
 terminal_events=[]
 class AuditedHostAccess(HostAccess):
  def open_watch(self,*args):
   frame=super().open_watch(*args);print('ACTUAL_WATCH_SNAPSHOT',frame['sequence'],frame['context']['generation'],flush=True);return frame
  def poll_watch(self,*args):
   frame=super().poll_watch(*args)
   if frame.get('type')=='invalidate':
    terminal_events.append({'reason':frame['reason'],'sequence':frame['sequence']});print('ACTUAL_WATCH_TERMINAL',frame['reason'],frame['sequence'],flush=True)
   return frame
 access=AuditedHostAccess(client.call,getselector,watch_factory=lambda sel:EnterpriseWatchClient(root/'host.sock',sel,timeout=310),poll_wait=1)
 def build(core_host, ui_root, state_root):
  # Test-host factory follows build(host, root, state_root) -> (app, cleanup).
  if core_host is not server.services:raise RuntimeError('wrong Core host')
  result=App(root=ui_root,services={'enterprise_access':access,'enterprise_finance':HostFinance(client.call,getselector),'enterprise_meetings':{'client':client,'selectors':{('owner','secretary-school'):current['selector']}}})
  result.set_auth_provider(lambda _:dict(authenticated=True,principal='owner',profile='secretary-school'))
  access_register(result);finance_register(result);meeting_register(result)
  return result,access.close
 app,cleanup=build(server.services,ui,root)
 http=create_server(app,0);base=http.RequestHandlerClass
 page=(ui/'index.html').read_text().replace('</body>','<p>SYNTHETIC NATIVE WATCH TEST</p></body>')
 class Handler(base):
  def do_GET(self):
   if self.path=='/':self.send_bytes(200,page.encode(),'text/html; charset=utf-8')
   elif self.path=='/fixture-status':
    with server.store._lock:count=server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]
    self.send_bytes(200,json.dumps({'terminal':terminal_events,'tasks':count}).encode(),'application/json')
   elif self.path=='/fixture-host-replace':
    result=change();app.services['enterprise_meetings']['selectors'][('owner','secretary-school')]=current['selector'];self.send_bytes(200,json.dumps(result).encode(),'application/json')
   else:super().do_GET()
 http.RequestHandlerClass=Handler;thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
 try:
  log=(root/'chrome.log').open('w');chrome=subprocess.Popen(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+str(root/'profile'),f'http://127.0.0.1:{http.server_port}/'],stdout=log,stderr=log)
  portfile=root/'profile/DevToolsActivePort'
  for _ in range(200):
   if portfile.is_file():break
   if chrome.poll() is not None:raise RuntimeError('Chrome exited')
   time.sleep(.05)
  if not portfile.is_file():raise RuntimeError('Chrome timeout')
  proc=subprocess.run(['node',str(ui/'tests/integration/fixtures/d03_native_watch_browser.mjs'),portfile.read_text().splitlines()[0],str(root),str(http.server_port)],capture_output=True,text=True,timeout=100)
  print(proc.stdout,end='',flush=True);print(proc.stderr,end='',file=sys.stderr,flush=True)
  if proc.returncode:raise RuntimeError('native browser failed')
  with server.store._lock:
   rows=server.store.conn.execute('SELECT customer,session,generation,export_id,revision,payload,digest FROM finance_export_receipts').fetchall()
  result=json.loads((root/'native-result.json').read_text());matched=[r for r in rows if r[3]==result['export_id']]
  assert len(matched)==1; row=matched[0];download=(root/'downloads/finance-export.json').read_bytes()
  assert row[0]=='customer-a' and row[2]==4 and row[4]=='r1' and bytes(row[5])==download and hashlib.sha256(download).hexdigest()==row[6]
  print('ACTUAL_DOWNLOAD',len(download),row[3],row[6],flush=True)
  with (dest/'native-synthetic-export.json').open('xb') as artifact: artifact.write(download)
  (dest/'native-synthetic-export.json').chmod(0o600)
 finally:
  if chrome is not None:
   try:chrome.wait(timeout=5)
   except subprocess.TimeoutExpired:
    chrome.terminate()
    try:chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:chrome.kill();chrome.wait(timeout=5)
  if log is not None:log.close()
  cleanup()
  if http is not None:http.shutdown();http.server_close();thread.join()
  for source in sources:source.close()
  server.stop()
  for name in ('native-before.png','native-after-answer.png','native-after-export.png','native-download.png','native-meeting-confirmed.png','native-result.json','native-failure.png','native-dom.txt'):
   if (root/name).is_file():
    with (root/name).open('rb') as source, (dest/name).open('xb') as artifact: shutil.copyfileobj(source,artifact)
    (dest/name).chmod(0o600)
