"""Local HTTP test on ephemeral loopback port, using existing auth and isolated query DB."""
import json,os,threading,urllib.request,urllib.error
from http.server import ThreadingHTTPServer
import api_with_intelligence as wrapper
from worker import connect

original=wrapper.api.openapi_document()
server=ThreadingHTTPServer(('127.0.0.1',0),wrapper.api.Handler)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
try:
 url='http://127.0.0.1:'+str(server.server_port)+'/v1/secretary/brief?limit=3'
 try:
  urllib.request.urlopen(url)
  raise AssertionError('unauthorized request accepted')
 except urllib.error.HTTPError as e: assert e.code==401
 req=urllib.request.Request(url,headers={'Authorization':'Bearer '+os.environ['ASSISTHUB_QUERY_TOKEN']})
 with urllib.request.urlopen(req) as r:
  payload=json.load(r)
 assert {'messages','tasks','courses','assignments','intelligence'} <= payload.keys()
 assert payload['intelligence']['available'] is True
 assert payload['intelligence']['outbound_actions_enabled'] is False
 assert len(payload['assignments'])<=3
 assert wrapper.api.openapi_document()==original
 with wrapper.api.query_db() as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  assert conn.execute("SELECT has_table_privilege(current_user,'assignments','UPDATE') p").fetchone()['p'] is False
 print(json.dumps({'api_http_test':'PASS','unauthenticated':401,'authenticated':200,
   'intelligence_available':True,'openapi_unchanged':True,'query_role_read_only':True}))
finally:
 server.shutdown();server.server_close();thread.join()
