"""Actual candidate Core GroupsService/App/U01/P1; synthetic native Hermes only."""
import os,sys,json,tempfile,threading,subprocess,time,importlib.util
from pathlib import Path
from fixture_support import chrome_binary, fixture_roots, output_directory, wait_devtools
here=Path(__file__).resolve();repo,ui,backend,phase=fixture_roots(__file__);chrome_executable=chrome_binary();sys.path[:0]=[str(ui),str(backend),str(backend/'core')]
def module(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
native_module=module('conversation_native',ui/'tests/integration/ui26/isolated_host.py')
adapter=module('conversation_p1',ui/'tests/features/target_role/test_adapter.py')
from server.app import App,create_server
from server.features.target_role.feature import register as tr
from server.features.target_role.hermes import HermesClient
from server.features.groups.feature import register as gr,adapter_for,authorize_session
from assisthub_core.server import CoreServer
from assisthub_core.groups import GroupsService
out=output_directory()
with tempfile.TemporaryDirectory(prefix='conversation-',dir='/tmp') as tmp:
 root=Path(tmp);case=adapter.AdapterTests();case.setUp();native=native_module.NativeProtocol();core=CoreServer(root/'db',root/'blobs',root/'core.sock',service_scopes={});core.start();http=None;chrome=None
 try:
  auth=dict(authenticated=True,principal='web-user',profile='test',allowed_sessions=['session-a'],allowed_seats=['seat-a','seat-b'])
  client=HermesClient(native.url);config={**case.config,'hermes':client,'authorize_session':lambda a,sid:authorize_session(app,a,sid)}
  app=App(root=ui,services={'target_role':config,'groups':{'core':GroupsService(core.store),'seats':lambda a:case.registry}});app.set_auth_provider(lambda _:auth);tr(app);gr(app)
  group=adapter_for(app,auth).create(dict(name='REAL preboot group',members=['seat-a'],request_key='preboot-group'),auth,'group')['item']
  side=adapter_for(app,auth).create(dict(name='REAL preboot side',request_key='preboot-side'),auth,'side')['item']
  auth['allowed_sessions'] += [group['session_id'],side['session_id']]
  fail=[False];counts={};posts=[];server=create_server(app,0);http=server;server.socket.listen(128);base=server.RequestHandlerClass
  class Handler(base):
   def do_GET(self):
    counts[self.path]=counts.get(self.path,0)+1
    if self.path=='/fixture-data':self.send_bytes(200,json.dumps(dict(group=group,side=side,posts=posts,native_calls=native.calls,counts=counts)).encode(),'application/json')
    elif self.path=='/fixture-fail':fail[0]=not fail[0];self.send_bytes(200,b'{}','application/json')
    elif self.path=='/api/features/groups/items' and fail[0]:self.send_bytes(503,b'{"error":{"code":"TEMP_GROUP_READ","message":"temporary group read failure"}}','application/json')
    else:super().do_GET()
   def do_POST(self):
    if self.path.endswith('/chat/stream'):
     length=int(self.headers.get('Content-Length','0'));raw=self.rfile.read(length);posts.append(dict(path=self.path,body=json.loads(raw)));import io;self.rfile=io.BytesIO(raw)
    super().do_POST()
  server.RequestHandlerClass=Handler;threading.Thread(target=server.serve_forever,daemon=True).start()
  chrome=subprocess.Popen([chrome_executable,'--headless=new','--no-first-run','--disable-background-networking','--no-proxy-server','--password-store=basic','--use-mock-keychain','--remote-debugging-port=0','--user-data-dir='+str(root/'chrome'),'about:blank'],stdout=(out/'chrome.log').open('w'),stderr=subprocess.STDOUT)
  port=root/'chrome/DevToolsActivePort'
  debugging_port=wait_devtools(chrome,port)
  subprocess.run(['node',str(here.with_name('conversation-browser.mjs')),debugging_port,str(out),str(server.server_port)],check=True,timeout=120)
  ops=case.store.snapshot('test').operations
  assert len(ops)==3 and all(op.state=='SUCCEEDED' for op in ops),[(op.state,op.target_ref) for op in ops]
  assert not case.store.snapshot('test').claims
  (out/'business-readback.json').write_text(json.dumps(dict(group=group,side=side,posts=posts,native_calls=native.calls,dispatch_receipts=[__import__('dataclasses').asdict(op) for op in case.store.snapshot('test').operations],core_source=__import__('assisthub_core.groups',fromlist=['GroupsService']).__file__),indent=2))
 finally:
  if chrome:chrome.terminate();chrome.wait(timeout=10)
  if http:http.shutdown();http.server_close()
  core.stop();native.close();case.doCleanups()
