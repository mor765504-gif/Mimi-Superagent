"""Composition seam checks; these do not claim full product acceptance."""
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from assisthub_core.server import CoreServer
from server.app import create_server
from server.live_factory import build


class ProductFactoryComposition(unittest.TestCase):
    def test_explicit_configuration_uses_existing_core_and_http_auth(self):
        with tempfile.TemporaryDirectory(prefix='mj-', dir='/tmp') as directory:
            state = Path(directory).resolve()
            state.chmod(0o700)
            for name in ('password', 'key', 'bearer'):
                path = state / name
                path.write_text('x' * 40)
                path.chmod(0o600)
            lineage = socket.socket(socket.AF_UNIX)
            lineage.bind(str(state / 'lineage'))
            os.chmod(state / 'lineage', 0o600)
            lineage.listen()
            self.addCleanup(lineage.close)
            config = dict(principal='owner', core_profile='default',
                browser_token_file=str(state/'password'), issuer_id='local',
                issuer_key_file=str(state/'key'), config_revision='1',
                bindings={'mimi':'default'},
                profiles={name:dict(origin='http://127.0.0.1:1', bearer_file=str(state/'bearer'))
                          for name in ('default','ai-daily')},
                core_turn_socket=str(state/'turn'), native_lineage_socket=str(state/'lineage'),
                native_uid=os.getuid())
            frontend = Path(__file__).resolve().parents[4] / 'frontend'
            with CoreServer(state/'db', state/'blobs', state/'core', host_socket_path=state/'host') as core:
                app, cleanup = build(core.services, frontend, state, config=config,
                    application_options={'preference_profiles': {'live-owner': {
                        'principal': 'owner', 'profile': {'timezone': 'Asia/Shanghai'}}}})
                try:
                    self.assertIs(app.services['core_host'].store, core.store)
                    server = create_server(app, port=0)
                    thread = threading.Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        url = 'http://127.0.0.1:' + str(server.server_port)
                        with self.assertRaises(HTTPError) as denied:
                            urlopen(url + '/api/features/mimi_profiles/bindings')
                        self.assertEqual(denied.exception.code, 401)
                        for password, origin, status in (('wrong', url, 401), ('x'*40, 'https://invalid.example', 403)):
                            bad = Request(url + '/api/local-login',
                                data=json.dumps({'password':password}).encode(),
                                headers={'Content-Type':'application/json', 'Origin':origin})
                            with self.assertRaises(HTTPError) as denied:
                                urlopen(bad)
                            self.assertEqual(denied.exception.code, status)
                        request = Request(url + '/api/local-login',
                            data=json.dumps({'password':'x'*40}).encode(),
                            headers={'Content-Type':'application/json', 'Origin':url})
                        with urlopen(request) as response:
                            cookie = response.headers['Set-Cookie'].split(';')[0]
                        with urlopen(Request(url+'/api/features/mimi_profiles/bindings',
                                             headers={'Cookie':cookie})) as response:
                            self.assertEqual(response.status, 200)
                    finally:
                        server.shutdown(); server.server_close(); thread.join()
                finally:
                    cleanup()


_FIRST_PROBE = r'''
import json, os, pathlib, threading, urllib.request, urllib.error
from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
from server.app import create_server
root=pathlib.Path(os.environ['MIMI_PROBE_ROOT'])
key=root/'test-provider-key'; key.write_text('test-only-provider-key'); key.chmod(0o600)
config=root/'test-product-config.json';config.write_text(json.dumps(dict(version=1,model='test-model',provider='openai',provider_key_file=str(key),workspace=str(root),kernel_commit='c07501ec411b5364e5b12b7258c25a6a4c758545',ai_daily_feed='network')));config.chmod(0o600)
r=ProductRuntime(root,pathlib.Path(os.getcwd())/'frontend',config)
try:
 app=r.start();print('STARTED',flush=True)
 server=create_server(app,port=0);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
 try:
  url='http://127.0.0.1:'+str(server.server_port)
  try:urllib.request.urlopen(url+'/api/features/mimi_profiles/bindings')
  except urllib.error.HTTPError as e:assert e.code==401
  password=(root/'authority/local-password').read_text().strip()
  req=urllib.request.Request(url+'/api/local-login',data=json.dumps({'password':password}).encode(),headers={'Content-Type':'application/json','Origin':url})
  with urllib.request.urlopen(req) as res: cookie=res.headers['Set-Cookie'].split(';')[0]
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/mimi_profiles/bindings',headers={'Cookie':cookie})) as res: print('HTTP BINDINGS',res.status, res.read().decode()[:300],flush=True)
  req=urllib.request.Request(url+'/api/features/mimi_profiles/mimi/sessions',data=json.dumps({'request_key':'product-test-1','title':'Local test'}).encode(),headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url})
  with urllib.request.urlopen(req) as res: created=json.load(res); print('CREATE SESSION',res.status,created,flush=True)
  sid=created['session']['id']
  native_url='http://127.0.0.1:'+str(r.kernel.port)+'/api/sessions/'+sid+'/chat'
  for headers in ({'Authorization':'Bearer wrong'},
                  {'Authorization':'Bearer '+(root/'authority/native-bearer').read_text().strip(),
                   'X-AssistHub-Invocation':'forged','X-AssistHub-Audience':'mimi-ui'}):
   bad=urllib.request.Request(native_url,data=b'{"message":"forged"}',headers={**headers,'Content-Type':'application/json'})
   try: urllib.request.urlopen(bad)
   except urllib.error.HTTPError as error: assert error.code in (401,403),error.code
   else: raise AssertionError('forged native identity admitted')
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/target_role/sessions/'+sid+'/messages',headers={'Cookie':cookie})) as res: print('HISTORY',res.status,flush=True)
  from run_agent import AIAgent
  from gateway import run as native_run
  from openai.types.responses import Response
  from mimi_orchestration.gateway import dispatch_tool
  import httpx
  native_run._resolve_runtime_agent_kwargs=lambda:dict(model='test-model',provider='openai-codex',api_mode='codex_responses',api_key='test-only',base_url='https://fixture.invalid')
  def fake(agent,kwargs,**extra):
   from mimi_orchestration.gateway import _TURN
   if _TURN.get() is None:
    return Response(id='child-response',created_at=1,model='test-model',object='response',output=[{'id':'msg_child','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'child fixture result','annotations':[]}]}],status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
   from tools.registry import registry
   names=[name for name in registry.get_all_tool_names() if name.startswith('mcp__') and name.endswith('get_tasks')]
   assert len(names)==1, names
   result=registry.get_entry(names[0]).handler({})
   envelope=json.loads(result) if isinstance(result,str) else result
   payload=json.loads(envelope['result']) if isinstance(envelope.get('result'),str) else envelope['result']
   assert payload['tool']=='get_tasks' and payload['status'] in ('ok','empty') and payload['error'] is None, payload
   print('BOUND MCP GET_TASKS',flush=True)
   import mimi_search_strategy as search
   expected=json.dumps(search.build_context('plan fixture'),ensure_ascii=False)[1:-1]
   assert expected in json.dumps(kwargs,ensure_ascii=False,default=str), 'native search hook not observed'
   args=dict(request_id='product-submit-1',decision_revision=1,nodes=[dict(node_key='a',goal='fixture',context_refs=[],result_rule={'kind':'native_check','name':'fixture'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})],edges=[])
   result=json.loads(dispatch_tool('submit_plan',args)); assert result['outcome']=='ACCEPTED', result; print('SUBMIT ACCEPTED',flush=True)
   return Response(id='fixture-response',created_at=1,model='test-model',object='response',output=[{'id':'msg_fixture','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'fixture result','annotations':[]}]}],status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
  AIAgent._interruptible_api_call=fake;AIAgent._interruptible_streaming_api_call=fake
  httpx.Client.send=lambda *a,**k:(_ for _ in ()).throw(AssertionError('external provider forbidden'))
  req=urllib.request.Request(url+'/api/features/target_role/sessions/'+sid+'/chat/stream',data=json.dumps({'message':'plan fixture'}).encode(),headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url})
  with urllib.request.urlopen(req,timeout=60) as res: assert b'run.completed' in res.read()
  import sqlite3,time
  for _ in range(100):
   db=sqlite3.connect(root/'hermes-home/state.db'); events=db.execute('select data from mimi_orchestration_events').fetchall(); results=db.execute('select data from mimi_orchestration_results').fetchall();db.close()
   if results: break
   time.sleep(.1)
  assert results and any(json.loads(row[0])['kind']=='execution_finished' for row in events), (events,results)
  print('DURABLE RESULT',len(results),flush=True)
 finally:server.shutdown();server.server_close();t.join()
finally:r.close()

'''
_REENTRY_PROBE = r'''
import json, os, pathlib, threading, urllib.request, urllib.error
from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
from server.app import create_server
root=pathlib.Path(os.environ['MIMI_PROBE_ROOT'])
key=root/'test-provider-key'; key.write_text('test-only-provider-key'); key.chmod(0o600)
config=root/'test-product-config.json';config.write_text(json.dumps(dict(version=1,model='test-model',provider='openai',provider_key_file=str(key),workspace=str(root),kernel_commit='c07501ec411b5364e5b12b7258c25a6a4c758545',ai_daily_feed='network')));config.chmod(0o600)
r=ProductRuntime(root,pathlib.Path(os.getcwd())/'frontend',config)
try:
 app=r.start();print('STARTED',flush=True)
 pathlib.Path('.local/kernel-join-startup-checkpoint.md').write_text('ProductRuntime.start returned App with native kernel, Core and bridge running; HTTP verification follows.\n')
 server=create_server(app,port=0);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
 try:
  url='http://127.0.0.1:'+str(server.server_port)
  try:urllib.request.urlopen(url+'/api/features/mimi_profiles/bindings')
  except urllib.error.HTTPError as e:assert e.code==401
  password=(root/'authority/local-password').read_text().strip()
  req=urllib.request.Request(url+'/api/local-login',data=json.dumps({'password':password}).encode(),headers={'Content-Type':'application/json','Origin':url})
  with urllib.request.urlopen(req) as res: cookie=res.headers['Set-Cookie'].split(';')[0]
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/mimi_profiles/bindings',headers={'Cookie':cookie})) as res: print('HTTP BINDINGS',res.status, res.read().decode()[:300],flush=True)
  req=urllib.request.Request(url+'/api/features/mimi_profiles/mimi/sessions',data=json.dumps({'request_key':'product-test-1','title':'Local test'}).encode(),headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url})
  with urllib.request.urlopen(req) as res: created=json.load(res); print('CREATE SESSION',res.status,created,flush=True)
  sid=created['session']['id']
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/target_role/sessions/'+sid+'/messages',headers={'Cookie':cookie})) as res: print('HISTORY',res.status,flush=True)
  import sqlite3
  db=sqlite3.connect(root/'hermes-home/state.db')
  rows=db.execute('select id,data from mimi_orchestration_tasks').fetchall(); results=db.execute('select data from mimi_orchestration_results').fetchall(); db.close()
  assert len(rows)==1 and len(results)==1 and json.loads(rows[0][1])['ui26_turn_ref']['operation_id']
  print('RESTART TASK READBACK',len(rows),json.loads(rows[0][1])['waiting_reason'],flush=True)
 finally:server.shutdown();server.server_close();t.join()
finally:r.close()

'''

@unittest.skipUnless(os.environ.get('MIMI_KERNEL_FIXTURE'), 'prepared kernel fixture not configured')
class RealProductRuntime(unittest.TestCase):
    def test_http_native_turn_and_restart_readback(self):
        import subprocess
        import sys
        fixture = Path(os.environ['MIMI_KERNEL_FIXTURE']).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='mjp-', dir='/tmp') as directory:
            root = Path(directory).resolve(); root.chmod(0o700)
            (root/'kernel').symlink_to(fixture/'kernel', target_is_directory=True)
            (root/'native-tools').symlink_to(fixture/'native-tools', target_is_directory=True)
            authority=root/'authority'; authority.mkdir(mode=0o700)
            for name in ('issuer.key','local-password','native-bearer'):
                path=authority/name; path.write_text('test-only-'+name+'-'+'x'*40); path.chmod(0o600)
            env=dict(os.environ, MIMI_PROBE_ROOT=str(root), PYTHONDONTWRITEBYTECODE='1')
            for script, required in ((_FIRST_PROBE, 'DURABLE RESULT 1'), (_REENTRY_PROBE, 'RESTART TASK READBACK 1')):
                result=subprocess.run([sys.executable, '-c', script], env=env, text=True,
                                      capture_output=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout+'\n'+result.stderr)
                self.assertIn(required, result.stdout)
                if script is _FIRST_PROBE: self.assertIn('BOUND MCP GET_TASKS', result.stdout)
                self.assertNotIn('Task was destroyed but it is pending',result.stderr)

if __name__ == '__main__':
    unittest.main()
