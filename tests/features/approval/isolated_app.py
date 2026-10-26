"""Loopback browser smoke: actual fixed shell, U11 routes and real temporary Core.
Hermes approval/stop is a protocol fixture. No credentials or external requests.
"""
import importlib.util
import json
import mimetypes
from pathlib import Path
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs

LINE=Path(__file__).resolve().parents[3];I0=LINE.parent/'I0';BACKEND=LINE/'.local/backend'
sys.path[:0]=[str(I0),str(BACKEND/'core')]
from server.app import App,Request
from server.shared.transport import ApiError
from assisthub_core.store import Store

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
patch=load('approval_runtime',BACKEND/'deploy/hermes/patch_hermes_approval.py')
feature=load('approval_feature',LINE/'server/features/approval/feature.py')


def main():
 with tempfile.TemporaryDirectory(prefix='ui26-u11-') as temporary:
  root=Path(temporary)
  with Store(root/'core.db',root/'blobs') as store:
   store.conn.executescript((BACKEND/'core/assisthub_core/ui26_schema_approval.sql').read_text())
   calls=[]
   identity={'authenticated':True,'principal':'isolated-owner','profile':'isolated-school','allowed_sessions':['s1'],'allowed_seats':[]}
   class NativeFixture:
    def request(self,service,path,method='GET',body=None):
     calls.append({'path':path,'method':method,'body':body})
     return {'run_id':'r1','status':'stopping' if path.endswith('/stop') else 'accepted'}
   native=patch.NativeHermesApproval(NativeFixture())
   service=patch.ApprovalAuthority(store,approve=native.approve,stop=native.stop)
   def write(args):
    target=root/args['file'];target.write_text('approved effect');return {'receipt_id':target.name,'detail':'isolated file written'}
   def undo(args,receipt):
    target=root/args['file'];target.unlink();return {'status':'compensated','receipt_id':'undo-'+receipt['receipt_id'],'detail':'isolated file removed'}
   service.bind_action('write',write,undo)
   for index in range(1,4):
    service.register_pending(identity,approval_id='a'+str(index),request_id='q'+str(index),session_id='s1',run_id='r1',message_id='m'+str(index),summary='隔离文件动作 '+str(index),allowed_choices=['once','deny'],deadline=time.time()+(300 if index<3 else -1),action_kind='write',action_args={'file':'effect'+str(index)})
   app=App(services={'approval':service});app.set_auth_provider(lambda request:identity);feature.register(app)
   class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,status,data,mime='application/json'):
     self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data)
    def do_GET(self):self.handle_request()
    def do_POST(self):self.handle_request()
    def handle_request(self):
     url=urlsplit(self.path)
     if url.path.startswith('/api/'):
      try:
       body=json.loads(self.rfile.read(int(self.headers.get('Content-Length','0')))) if self.command=='POST' else None
       if url.path=='/api/test/execute':status,data=200,service.execute(body['approval_id'])
       elif url.path=='/api/test/evidence':status,data=200,{'calls':calls,'effects':[p.name for p in root.glob('effect*')],'effect_details':[{'name':p.name,'content':p.read_text()} for p in root.glob('effect*')]}
       else:status,data=app.handle(Request(self.command,url.path,parse_qs(url.query),dict(self.headers),body))
      except ApiError as error:status,data=error.status,error.payload()
      except patch.ApprovalError as error:status,data=error.status,{'error':{'code':error.code,'message':str(error)}}
      self.send(status,json.dumps(data).encode());return
     if url.path=='/':
      text=(I0/'index.html').read_text().replace('/web/shell/main.js','/tests/features/approval/browser-smoke.js')
      self.send(200,text.encode(),'text/html; charset=utf-8');return
     relative=url.path.lstrip('/');path=(LINE/relative) if relative.startswith(('web/features/approval/','tests/features/approval/')) else (I0/relative)
     allowed=path.resolve().is_relative_to(LINE/'web/features/approval') or path.resolve().is_relative_to(LINE/'tests/features/approval') or path.resolve().is_relative_to(I0/'web')
     if not allowed or not path.is_file():self.send(404,b'not found','text/plain');return
     self.send(200,path.read_bytes(),mimetypes.guess_type(path)[0] or 'application/octet-stream')
   server=ThreadingHTTPServer(('127.0.0.1',18410),Handler)
   print('U11 isolated Core browser smoke on http://127.0.0.1:18410; Hermes protocol fixture',flush=True)
   try:server.serve_forever()
   finally:server.server_close()

if __name__=='__main__':main()
