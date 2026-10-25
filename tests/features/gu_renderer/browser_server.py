"""Isolated actual I0 shell + U13 adapter/Core with explicitly injected U01/U14 fixture ports.
Actual U14 consumer; no external calls, no production stores, port belongs only to U13.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit, parse_qs, unquote
LAB=Path(__file__).resolve().parents[3];I0=Path(os.environ.get('UI26_HOST_ROOT',str(LAB if (LAB/'server/app.py').is_file() else LAB.parent/'I0')))
sys.path.insert(0,str(I0));sys.path.insert(0,str(LAB/'.local/backend/core'))
from server.app import App,Request
from server.shared.transport import ApiError
from assisthub_core.store import Store

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
backend=load('gu_backend',LAB/'.local/backend/deploy/hermes/ui26_blocks.py')
feature=load('gu_feature',LAB/'server/features/gu_renderer/feature.py')
tmp=tempfile.TemporaryDirectory(prefix='u13-browser-')
store=Store(Path(tmp.name)/'core.db',Path(tmp.name)/'blobs')
store.conn.executescript((LAB/'.local/backend/core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
identity={'authenticated':True,'principal':'isolated-u13-fixture','profile':'private','allowed_sessions':['s13','s-other']}
repo=backend.CoreBlockRepository(store,backend.NativeRenderer(LAB/'web/shared/genui/validate.mjs'))
app=App(root=LAB,services={'gu_renderer':repo});app.set_auth_provider(lambda _:identity);feature.register(app)
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):self.handle_request()
 def do_POST(self):self.handle_request()
 def do_PUT(self):self.handle_request()
 def handle_request(self):
  url=urlsplit(self.path);data=None
  if self.command in ('POST','PUT'):data=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))))
  try:
   if url.path=='/__test__/event':
    result=repo.observe(data,identity);return self.send_json(200,{'record':result})
   if url.path.startswith('/api/'):
    status,result=app.handle(Request(self.command,url.path,parse_qs(url.query),{},data));return self.send_json(status,result)
   if url.path=='/':
    html=(I0/'index.html').read_text().replace('/web/shell/main.js','/tests/features/gu_renderer/browser.mjs')
    return self.send_bytes(200,'text/html',html.encode())
   relative=unquote(url.path).lstrip('/');path=(LAB/relative).resolve()
   if not path.is_relative_to(LAB):return self.send_error(403)
   if not path.is_file() and relative.startswith(('web/shell/','web/shared/ui/','web/styles/')):path=I0/relative
   if not path.is_file() and relative.startswith('web/features/gu_actions/'):
    path=LAB.parent/'U14'/relative
   if not path.is_file():return self.send_error(404)
   mime='text/javascript' if path.suffix in ('.mjs','.js') else 'text/css' if path.suffix=='.css' else 'text/plain'
   return self.send_bytes(200,mime,path.read_bytes())
  except ApiError as error:self.send_json(error.status,error.payload())
 def send_json(self,status,value):self.send_bytes(status,'application/json',json.dumps(value).encode())
 def send_bytes(self,status,mime,data):
  self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
if __name__=='__main__':
 try:ThreadingHTTPServer(('127.0.0.1',18430),Handler).serve_forever()
 finally:store.close();tmp.cleanup()
