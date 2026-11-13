"""Temporary actual App/Core host. Native/provider data are synthetic; no production."""
import os,sys,importlib.util,tempfile,threading,subprocess,time,json
from pathlib import Path
from fixture_support import chrome_binary, fixture_roots, output_directory, wait_devtools
here=Path(__file__).resolve();repo,ui,backend,phase=fixture_roots(__file__,baseline=True)
chrome_executable=chrome_binary()
sys.path[:0]=[str(ui),str(backend),str(backend/'core')]
spec=importlib.util.spec_from_file_location('fixture',repo/'frontend/tests/integration/fixtures/d03_native_watch_process_fixture.py');f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
from server.app import App,create_server
from assisthub_core.core_protocol import CoreClient,EnterpriseWatchClient
from server.features.enterprise_access.feature import HostAccess,register as ar
from server.features.enterprise_finance.feature import HostFinance,register as fr
from server.features.target_role.feature import register as tr
from server.features.target_role.hermes import HermesClient
ns=importlib.util.spec_from_file_location('native_fixture',repo/'frontend/tests/integration/ui26/isolated_host.py');nm=importlib.util.module_from_spec(ns);ns.loader.exec_module(nm)
out=output_directory()
with tempfile.TemporaryDirectory(prefix='mcp-life-',dir='/tmp') as tmp:
 root=Path(tmp);log=(out/'core.log').open('w');control=f.launch_child(root,log);chrome=None;server=None
 try:
  info=control.call('info');current=dict(info['initial']);auth_failure=[False];client=CoreClient(root/'host.sock');counts={}
  def selector(auth):return current['selector'] if auth.get('principal')=='owner' else None
  access=HostAccess(client.call,selector,watch_factory=lambda s:EnterpriseWatchClient(root/'host.sock',s,timeout=310),poll_wait=1)
  native=nm.NativeProtocol()
  app=App(root=ui,services={'enterprise_access':access,'enterprise_finance':HostFinance(client.call,selector),'target_role':{'hermes':HermesClient(native.url),'registry':lambda:{'version':'synthetic-v1','seats':[]},'roles':lambda:[]}})
  app.set_auth_provider(lambda _:dict(authenticated=False) if auth_failure[0] else dict(authenticated=True,principal='owner',profile='secretary-school',allowed_sessions=['session-a','session-b'],allowed_seats=[]));ar(app);fr(app);tr(app)
  server=create_server(app,0);server.socket.listen(128);base=server.RequestHandlerClass
  class Handler(base):
   def do_GET(self):
    counts[self.path]=counts.get(self.path,0)+1
    if self.path=='/fixture-auth-failure':auth_failure[0]=not auth_failure[0];self.send_bytes(200,b'{}','application/json')
    elif self.path.startswith('/fixture-receipt?export_id='):self.send_bytes(200,json.dumps({k:v for k,v in control.call('receipt',{'export_id':self.path.split('=',1)[1]}).items() if k!='payload'}).encode(),'application/json')
    elif self.path=='/fixture-counts':self.send_bytes(200,json.dumps(counts).encode(),'application/json')
    elif self.path=='/fixture-host-replace':current.update(control.call('transition'));self.send_bytes(200,b'{}','application/json')
    else:super().do_GET()
   def do_POST(self):counts[self.path]=counts.get(self.path,0)+1;super().do_POST()
  server.RequestHandlerClass=Handler;threading.Thread(target=server.serve_forever,daemon=True).start()
  chrome=subprocess.Popen([chrome_executable,'--headless=new','--no-first-run','--disable-background-networking','--no-proxy-server','--remote-debugging-port=0','--user-data-dir='+str(root/'chrome'),'about:blank'],stdout=(out/'chrome.log').open('w'),stderr=subprocess.STDOUT)
  port=root/'chrome/DevToolsActivePort'
  debugging_port=wait_devtools(chrome,port)
  subprocess.run(['node',str(here.with_name('browser.mjs')),debugging_port,str(out),str(server.server_port),phase],check=True,timeout=150)
  (out/'counts.json').write_text(json.dumps(counts,indent=2));(out/'identity.json').write_text(json.dumps(info,indent=2))
 finally:
  if chrome:chrome.terminate();chrome.wait(timeout=10)
  if server:server.shutdown();server.server_close()
  if 'access' in locals():access.close()
  if 'native' in locals():native.close()
  f.stop_child(control);log.close()
