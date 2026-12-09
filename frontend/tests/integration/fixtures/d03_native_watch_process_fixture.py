"""Separate actual Core child and normal UI/App parent; synthetic data only."""
import base64,hashlib,json,os,socket,subprocess,sys,tempfile,threading,time,shutil
from datetime import datetime,timezone
from pathlib import Path
UI_PROCESS_ENTRY = datetime.now(timezone.utc).isoformat()

def _unique(pairs):
 result={}
 for key,value in pairs:
  if key in result: raise ValueError('duplicate control response key')
  result[key]=value
 return result
def _invalid_constant(value): raise ValueError('invalid control JSON constant')

class Control:
 def __init__(self,sock,process):self.sock=sock;self.process=process;self.lock=threading.Lock();self.seq=0;self.buf=b'';sock.settimeout(10)
 def call(self,op,args=None):
  with self.lock:
   self.seq+=1;ident=self.seq;payload=json.dumps({'id':ident,'op':op,'args':{} if args is None else args},separators=(',',':')).encode()+b'\n'
   if len(payload)>65536:raise ValueError('control request too large')
   self.sock.sendall(payload)
   while b'\n' not in self.buf:
    part=self.sock.recv(65536)
    if not part:raise EOFError('Core child control EOF')
    self.buf+=part
    if len(self.buf)>65536:raise ValueError('control response too large')
   line,self.buf=self.buf.split(b'\n',1);r=json.loads(line,object_pairs_hook=_unique,parse_constant=_invalid_constant)
   if type(r) is not dict or type(r.get('id')) is not int or r.get('id')!=ident or type(r.get('ok')) is not bool or set(r) != ({'id','ok','result'} if r.get('ok') else {'id','ok','error'}):raise ValueError('invalid control response')
   if not r['ok']:raise RuntimeError(r['error'])
   return r['result']
 def close(self):self.sock.close()

def launch_child(root,log):
 parent,child=socket.socketpair()
 try:
  proc=subprocess.Popen([sys.executable,'-B',str(Path(__file__).with_name('d03_native_watch_core_child.py')),str(root),str(child.fileno())],pass_fds=(child.fileno(),),stdin=subprocess.DEVNULL,stdout=log,stderr=log)
 finally:child.close()
 return Control(parent,proc)

def stop_child(control):
 proc=control.process
 try:
  if proc.poll() is None:
   try:control.call('shutdown')
   except (EOFError,OSError,RuntimeError,ValueError):pass
 finally:
  control.close()
  try:proc.wait(timeout=8)
  except subprocess.TimeoutExpired:
   proc.terminate()
   try:proc.wait(timeout=5)
   except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
 return proc.returncode

def main():
 ui=Path(os.environ['D03_UI_ROOT']).resolve();backend=Path(os.environ['D03_BACKEND_ROOT']).resolve();explicit=os.environ.get('D03_NATIVE_WATCH_OUT')
 if explicit is not None:
  if not explicit or not Path(explicit).is_absolute():raise SystemExit('D03_NATIVE_WATCH_OUT must be an absolute new directory')
  dest=Path(explicit)
  try:dest.mkdir(mode=0o700)
  except FileExistsError:raise SystemExit('D03_NATIVE_WATCH_OUT already exists; refusing to overwrite') from None
 else:
  base=ui/'work/d03/I-U/epoch7/process103';base.mkdir(mode=0o700,parents=True,exist_ok=True);dest=Path(tempfile.mkdtemp(prefix='run-',dir=base))
 print('ACTUAL_EVIDENCE_DIR',dest,flush=True);sys.path[:0]=[str(ui),str(backend),str(backend/'core')]
 from assisthub_core.core_protocol import CoreClient,EnterpriseWatchClient
 from server.app import App,create_server
 from server.features.enterprise_access.feature import HostAccess,register as access_register
 from server.features.enterprise_finance.feature import HostFinance,register as finance_register
 from server.features.enterprise_meetings.feature import register as meeting_register
 import assisthub_core.core_protocol as protocol
 with tempfile.TemporaryDirectory(prefix='d03-p103-',dir='/tmp') as temp:
  root=Path(temp);control=None;http=None;chrome=None;cleanup=None;thread=None;chrome_log=None
  child_log=(dest/'core-child.log').open('x');os.chmod(dest/'core-child.log',0o600)
  try:
   control=launch_child(root,child_log);info=control.call('info');assert info['pid']==control.process.pid and info['pid']!=os.getpid() and int(info['schema'])==38
   identities={'core':info['pid'],'ui':os.getpid(),'core_entry_observed':info['start_time'],'ui_entry':UI_PROCESS_ENTRY,'ui_observed':datetime.now(timezone.utc).isoformat(),'origins':info['origins'],'ui_protocol':protocol.__file__,'schema':info['schema']}
   hashes={p:hashlib.sha256((backend/p).read_bytes()).hexdigest() for p in ('core/assisthub_core/store.py','core/assisthub_core/server.py','core/assisthub_core/core_protocol.py')}
   print('ACTUAL_PIDS',json.dumps(identities,sort_keys=True),flush=True);print('BACKEND_HASHES',json.dumps(hashes,sort_keys=True),flush=True)
   with (dest/'process-identity.json').open('x') as f:json.dump({'processes':identities,'source_sha256':hashes},f,indent=2)
   (dest/'process-identity.json').chmod(0o600)
   client=CoreClient(root/'host.sock');current=info['initial'];terminal_events=[];guard=threading.Lock()
   def getselector(auth):
    with guard:return current['selector'] if auth.get('principal')=='owner' and auth.get('profile')=='secretary-school' else None
   class AuditedHostAccess(HostAccess):
    def open_watch(self,*args):
     frame=super().open_watch(*args);print('ACTUAL_WATCH_SNAPSHOT',frame['sequence'],frame['context']['generation'],flush=True);return frame
    def poll_watch(self,*args):
     frame=super().poll_watch(*args)
     if frame.get('type')=='invalidate':terminal_events.append({'reason':frame['reason'],'sequence':frame['sequence']});print('ACTUAL_WATCH_TERMINAL',frame['reason'],frame['sequence'],flush=True)
     return frame
   access=AuditedHostAccess(client.call,getselector,watch_factory=lambda selector:EnterpriseWatchClient(root/'host.sock',selector,timeout=310),poll_wait=1)
   def build(core_host,ui_root,state_root):
    result=App(root=ui_root,services={'enterprise_access':access,'enterprise_finance':HostFinance(client.call,getselector),'enterprise_meetings':{'client':client,'selectors':{('owner','secretary-school'):current['selector']}}});result.set_auth_provider(lambda _:dict(authenticated=True,principal='owner',profile='secretary-school'));access_register(result);finance_register(result);meeting_register(result);return result,access.close
   app,cleanup=build(client,ui,root);http=create_server(app,0);base=http.RequestHandlerClass
   page=(ui/'index.html').read_text().replace('</body>','<p>SYNTHETIC NATIVE WATCH TEST</p></body>')
   class Handler(base):
    def do_GET(self):
     if self.path=='/':self.send_bytes(200,page.encode(),'text/html; charset=utf-8')
     elif self.path=='/fixture-status':self.send_bytes(200,json.dumps({'terminal':terminal_events,**control.call('status')}).encode(),'application/json')
     elif self.path=='/fixture-host-replace':
      with guard:
       changed=control.call('transition');current.update(changed);app.services['enterprise_meetings']['selectors'][('owner','secretary-school')]=current['selector']
      self.send_bytes(200,json.dumps({k:changed[k] for k in ('generation','customer','session')}).encode(),'application/json')
     else:super().do_GET()
   http.RequestHandlerClass=Handler;thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
   chrome_log=(dest/'chrome.log').open('x');os.chmod(dest/'chrome.log',0o600)
   chrome=subprocess.Popen(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+str(root/'profile'),f'http://127.0.0.1:{http.server_port}/'],stdout=chrome_log,stderr=chrome_log)
   portfile=root/'profile/DevToolsActivePort'
   for _ in range(200):
    if portfile.is_file():break
    if chrome.poll() is not None:raise RuntimeError('Chrome exited')
    time.sleep(.05)
   if not portfile.is_file():raise RuntimeError('Chrome timeout')
   result=subprocess.run(['node',str(ui/'tests/integration/fixtures/d03_native_watch_browser.mjs'),portfile.read_text().splitlines()[0],str(root),str(http.server_port)],capture_output=True,text=True,timeout=100)
   print(result.stdout,end='',flush=True);print(result.stderr,end='',file=sys.stderr,flush=True)
   if result.returncode:raise RuntimeError('native browser failed')
   browser=json.loads((root/'native-result.json').read_text());receipt=control.call('receipt',{'export_id':browser['export_id']});download=(root/'downloads/finance-export.json').read_bytes();actual=base64.b64decode(receipt['payload'],validate=True)
   assert receipt['customer']=='customer-a' and receipt['generation']==4 and receipt['revision']=='r1' and actual==download and len(download)==receipt['length'] and hashlib.sha256(download).hexdigest()==receipt['digest']
   print('ACTUAL_DOWNLOAD',len(download),receipt['export_id'],receipt['digest'],flush=True)
   with (dest/'receipt-evidence.json').open('x') as f:json.dump({k:v for k,v in receipt.items() if k!='payload'},f,indent=2)
   (dest/'receipt-evidence.json').chmod(0o600)
   with (dest/'native-synthetic-export.json').open('xb') as f:f.write(download)
   (dest/'native-synthetic-export.json').chmod(0o600)
  finally:
   if chrome is not None:
    try:chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:
     chrome.terminate()
     try:chrome.wait(timeout=5)
     except subprocess.TimeoutExpired:chrome.kill();chrome.wait(timeout=5)
   if chrome_log:chrome_log.close()
   if cleanup:cleanup()
   if http:http.shutdown();http.server_close();thread.join()
   if control:
    status=stop_child(control);print('OWNED_CORE_CHILD_EXIT',status,flush=True)
   child_log.close()
   for name in ('native-before.png','native-after-answer.png','native-after-export.png','native-download.png','native-meeting-confirmed.png','native-result.json','native-failure.png','native-dom.txt'):
    if (root/name).is_file():
     with (root/name).open('rb') as source,(dest/name).open('xb') as output:shutil.copyfileobj(source,output)
     (dest/name).chmod(0o600)
if __name__=='__main__':main()
