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

BACKEND_ROOT = Path(__file__).resolve().parents[3]
PRODUCT_ROOT = BACKEND_ROOT.parent if BACKEND_ROOT.name == 'backend' else BACKEND_ROOT
FRONTEND = Path(os.environ.get('MIMI_TEST_FRONTEND_ROOT', str(PRODUCT_ROOT/'frontend')))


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
            frontend = FRONTEND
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
r=ProductRuntime(root,pathlib.Path(os.environ.get('MIMI_TEST_FRONTEND_ROOT', str(pathlib.Path(os.getcwd())/'frontend'))),config)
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
  if os.environ.get('MIMI_ASSERT_NO_GIT'):
   assert app.services['workshop_setup']=={'configured':False,'reason':'WORKSHOP_WORKSPACE_UNCONFIGURED'}
   try:urllib.request.urlopen(urllib.request.Request(url+'/api/features/workshop_hold_stop/snapshot?repo_id=mimi-workspace',headers={'Cookie':cookie}))
   except urllib.error.HTTPError as error:assert error.code==503 and json.load(error)['error']['code']=='WORKSHOP_WORKSPACE_UNCONFIGURED'
   else:raise AssertionError('non-Git workspace was presented as configured')
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/mimi_profiles/bindings',headers={'Cookie':cookie})) as res: print('HTTP BINDINGS',res.status, res.read().decode()[:300],flush=True)
  req=urllib.request.Request(url+'/api/features/mimi_profiles/mimi/sessions',data=json.dumps({'request_key':'product-test-1','title':'Local test'}).encode(),headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url})
  with urllib.request.urlopen(req) as res: created=json.load(res); print('CREATE SESSION',res.status,created,flush=True)
  sid=created['session']['id']
  if os.environ.get('MIMI_ASSERT_NO_GIT'):
   assert app.services.get('asr') is None
   try:urllib.request.urlopen(urllib.request.Request(url+'/api/features/asr/jobs?session_id='+sid,headers={'Cookie':cookie}))
   except urllib.error.HTTPError as error:assert error.code==503 and json.load(error)['error']['code']=='asr_host_unconfigured'
   else:raise AssertionError('missing local ASR model was presented as configured')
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
  import httpx
  native_run._resolve_runtime_agent_kwargs=lambda:dict(model='test-model',provider='openai-codex',api_mode='codex_responses',api_key='test-only',base_url='https://fixture.invalid')
  parent_calls = []
  def fake(agent,kwargs,**extra):
   from mimi_orchestration.gateway import _TURN
   if _TURN.get() is None:
    output=[{'id':'msg_child','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'child fixture result','annotations':[]}]}]
   else:
    names=[tool.get('name') or tool.get('function',{}).get('name') for tool in kwargs.get('tools',[])]
    input_text=json.dumps(kwargs.get('input',kwargs.get('messages')),ensure_ascii=False,default=str)
    index=len(parent_calls);parent_calls.append(names)
    if index == 0:
     import mimi_search_strategy as search
     assert json.dumps(search.build_context('plan fixture'),ensure_ascii=False)[1:-1] in json.dumps(kwargs,ensure_ascii=False,default=str)
     from tools.registry import registry
     candidates=[name for name in registry.get_all_tool_names() if name.startswith('mcp__') and name.endswith('get_tasks')]
     assert len(candidates)==1, ('MCP_NOT_ADVERTISED', names)
     name=candidates[0]; args={}
    elif index == 1:
     assert 'get_tasks' in input_text, ('MCP_RESULT_MISSING',input_text)
     assert 'mimi_submit_plan' in names or 'tool_call' in names, ('PLAN_NOT_ADVERTISED',names)
     name='mimi_submit_plan'
     args=dict(request_id='product-submit-1',decision_revision=1,nodes=[dict(node_key='a',goal='Return exactly child fixture result',context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':'child fixture result'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})],edges=[])
    else:
     assert index == 2 and 'ACCEPTED' in input_text, ('PLAN_RESULT_MISSING',input_text)
     print('ORIGINAL TOOL LOOP ACCEPTED',flush=True)
     name=None
    if name and name not in names:
     assert 'tool_call' in names, ('DEFERRED_TOOL_BRIDGE_MISSING',name,names)
     name,args='tool_call',{'calls':[{'name':name,'arguments':args}]}
    if name:
     output=[{'id':'fc_'+str(index),'type':'function_call','call_id':'call_'+str(index),'name':name,'arguments':json.dumps(args),'status':'completed'}]
    else:
     output=[{'id':'msg_fixture','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'fixture result','annotations':[]}]}]
   return Response(id='fixture-response',created_at=1,model='test-model',object='response',output=output,status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
  AIAgent._interruptible_api_call=fake;AIAgent._interruptible_streaming_api_call=fake
  httpx.Client.send=lambda *a,**k:(_ for _ in ()).throw(AssertionError('external provider forbidden'))
  req=urllib.request.Request(url+'/api/features/target_role/sessions/'+sid+'/chat/stream',data=json.dumps({'message':'plan fixture'}).encode(),headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url})
  with urllib.request.urlopen(req,timeout=60) as res: assert b'run.completed' in res.read()
  import sqlite3,time
  for _ in range(100):
   db=sqlite3.connect(root/'hermes-home/state.db'); events=db.execute('select data from mimi_orchestration_events').fetchall(); results=db.execute('select data from mimi_orchestration_results').fetchall();db.close()
   if results and json.loads(results[0][0]).get('verified') and json.loads(results[0][0]).get('valid'): break
   time.sleep(.1)
  assert len(results)==1 and json.loads(results[0][0])['verified'] is True and json.loads(results[0][0])['valid'] is True, (events,results)
  db=sqlite3.connect(root/'hermes-home/state.db'); tasks=db.execute('select data from mimi_orchestration_tasks').fetchall();db.close()
  assert len(tasks)==1 and json.loads(tasks[0][0])['disposition']=='SATISFIED', tasks
  finished=[json.loads(row[0]) for row in events if json.loads(row[0])['kind']=='execution_finished']
  assert len(finished)==1 and finished[0]['basis'] is not None, finished
  assert finished[0]['receipt']['results'][0]['summary']=='child fixture result', finished
  assert json.loads(results[0][0])['result_ref']==finished[0]['result_ref']
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/mimi_progress/sessions/'+sid,headers={'Cookie':cookie})) as res:
   progress=json.load(res)
  assert len(progress['tasks']) == 1, progress
  assert progress['tasks'][0]['results'][0]['summaries'] == ['child fixture result'], progress
  assert progress['tasks'][0]['results'][0]['verification'] == 'verified', progress
  print('HTTP PROGRESS VERIFIED SUMMARY',flush=True)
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
r=ProductRuntime(root,pathlib.Path(os.environ.get('MIMI_TEST_FRONTEND_ROOT', str(pathlib.Path(os.getcwd())/'frontend'))),config)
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
  with urllib.request.urlopen(urllib.request.Request(url+'/api/features/target_role/sessions/'+sid+'/messages',headers={'Cookie':cookie})) as res: print('HISTORY',res.status,flush=True)
  import sqlite3
  db=sqlite3.connect(root/'hermes-home/state.db')
  rows=db.execute('select id,data from mimi_orchestration_tasks').fetchall(); results=db.execute('select data from mimi_orchestration_results').fetchall(); db.close()
  assert len(rows)==1 and len(results)==1 and json.loads(rows[0][1])['ui26_turn_ref']['operation_id']
  assert json.loads(rows[0][1])['disposition']=='SATISFIED'
  assert json.loads(results[0][0])['valid'] is True and json.loads(results[0][0])['verified'] is True
  print('RESTART TASK READBACK',len(rows),json.loads(rows[0][1])['waiting_reason'],flush=True)
 finally:server.shutdown();server.server_close();t.join()
finally:r.close()

'''

@unittest.skipUnless(os.environ.get('MIMI_KERNEL_FIXTURE'), 'prepared kernel fixture not configured')
class RealProductRuntime(unittest.TestCase):
    def test_input_patch_reapply_and_drift_refusal(self):
        import shutil
        from deploy.mimi_cli.ui26_host import prepare_native_sources
        fixture = Path(os.environ['MIMI_KERNEL_FIXTURE']).resolve(strict=True) / 'kernel'
        with tempfile.TemporaryDirectory(prefix='mip-', dir='/tmp') as directory:
            root = Path(directory)
            paths = prepare_native_sources(fixture)
            for name in paths:
                target = root/name; target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(fixture/name, target)
            (root/'.ui26-isolated-native').write_text('test')
            before = {name:(root/name).read_bytes() for name in paths}
            prepare_native_sources(root)
            self.assertEqual(before, {name:(root/name).read_bytes() for name in paths})
            path = root/'agent/turn_api_call.py'
            source = path.read_text().replace('    # mimi-input-v1: observe only the payload actually passed through middleware.', '    # altered input seam', 1)
            path.write_text(source)
            before = {name:(root/name).read_bytes() for name in paths}
            with self.assertRaises(ValueError): prepare_native_sources(root)
            self.assertEqual(before, {name:(root/name).read_bytes() for name in paths})

    def test_installed_cli_setup_and_start(self):
        import subprocess, sys, time
        from deploy.mimi_cli.payload import payload
        with tempfile.TemporaryDirectory(prefix='mcs-', dir='/tmp') as directory:
            base = Path(directory).resolve(); app = base/'installed'/'app'
            for path, data in payload(base/'installed', 'synthetic').items():
                path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
            frontend = FRONTEND
            state = base/'state'; config = base/'config.json'
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join((str(frontend), str(app), str(app/'core'))))
            args = ['--state-root', str(state), '--frontend-root', str(frontend), '--config', str(config)]
            cli = [sys.executable, '-m', 'deploy.mimi_cli.mimi_harness']
            setup_cli = cli
            if env.get('MIMI_KERNEL_ARCHIVE'):
                setup_cli = [sys.executable, '-c', 'import os,sys; from pathlib import Path; from deploy.mimi_cli import mimi_harness as h; h.ARCHIVE_URL=Path(os.environ["MIMI_KERNEL_ARCHIVE"]).resolve(strict=True).as_uri(); sys.exit(h.main())']
            setup = subprocess.run(setup_cli+['setup']+args, env=env, text=True, capture_output=True, timeout=180, cwd=base)
            self.assertEqual(setup.returncode, 0, setup.stderr)
            self.assertEqual(json.loads(setup.stdout)['setup'], 'complete')
            saved = json.loads(config.read_text())
            self.assertEqual((saved['provider'], saved['model']), ('deepseek', 'deepseek-flash'))
            self.assertEqual(saved['provider_key_file'], '')
            self.assertEqual(saved['provider_route']['kind'], 'official')
            self.assertEqual(saved['genui_flags'], dict(incremental_rendering=True,
                local_streaming_interaction=True, motion=True))
            proc = subprocess.Popen(cli+['start']+args+['--port','0'], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=base)
            try:
                line = proc.stdout.readline().strip()
                self.assertTrue(line.startswith('Mimi setup: http://127.0.0.1:'), line)
                with urlopen(line.removeprefix('Mimi setup: '), timeout=10) as response:
                    page = response.read()
                    self.assertIn(b'First-time setup', page)
                    self.assertIn(b'name="provider" value="deepseek"', page)
                    self.assertIn(b'name="model" value="deepseek-flash"', page)
            finally:
                proc.terminate(); proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0)

    def test_installed_product_runtime_tool_loop(self):
        import subprocess, sys
        from deploy.mimi_cli.payload import payload
        fixture = Path(os.environ['MIMI_KERNEL_FIXTURE']).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='mji-', dir='/tmp') as directory:
            base=Path(directory).resolve(); root=base/'state'; root.mkdir(mode=0o700)
            app=base/'installed'/'app'
            for path,data in payload(base/'installed','synthetic').items():
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            for name in ('kernel','native-tools'):
                (root/name).symlink_to(fixture/name,target_is_directory=True)
            setup=root/'mimi-setup.json'; setup.write_text((fixture/'mimi-setup.json').read_text()); setup.chmod(0o600)
            authority=root/'authority';authority.mkdir(mode=0o700)
            for name in ('issuer.key','local-password','native-bearer'):
                path=authority/name;path.write_text('test-only-'+name+'-'+'x'*40);path.chmod(0o600)
            frontend=FRONTEND
            env=dict(os.environ, MIMI_PROBE_ROOT=str(root), PYTHONDONTWRITEBYTECODE='1',
                     TIRITH_ENABLED='false', PYTHONPATH=os.pathsep.join((str(frontend),str(app),str(app/'core'))),
                     INSTALLED_PRODUCT_ROOT=str(app), MIMI_ASSERT_NO_GIT='1', MIMI_TEST_FRONTEND_ROOT=str(frontend))
            check="import os,pathlib,deploy.mimi_cli.mimi_product_runtime as m; assert pathlib.Path(m.__file__).resolve().is_relative_to(pathlib.Path(os.environ['INSTALLED_PRODUCT_ROOT']).resolve())\n"
            for script,required in ((_FIRST_PROBE,'DURABLE RESULT 1'),(_REENTRY_PROBE,'RESTART TASK READBACK 1')):
                result=subprocess.run([sys.executable,'-c',check+script],env=env,text=True,capture_output=True,timeout=120,cwd=base)
                self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
                self.assertIn(required,result.stdout)
                if script is _FIRST_PROBE:
                    self.assertIn('ORIGINAL TOOL LOOP ACCEPTED',result.stdout)
                    self.assertIn('HTTP PROGRESS VERIFIED SUMMARY',result.stdout)

    def test_http_native_turn_and_restart_readback(self):
        import subprocess
        import sys
        fixture = Path(os.environ['MIMI_KERNEL_FIXTURE']).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='mjp-', dir='/tmp') as directory:
            root = Path(directory).resolve(); root.chmod(0o700)
            (root/'kernel').symlink_to(fixture/'kernel', target_is_directory=True)
            (root/'native-tools').symlink_to(fixture/'native-tools', target_is_directory=True)
            setup=root/'mimi-setup.json'; setup.write_text((fixture/'mimi-setup.json').read_text()); setup.chmod(0o600)
            authority=root/'authority'; authority.mkdir(mode=0o700)
            for name in ('issuer.key','local-password','native-bearer'):
                path=authority/name; path.write_text('test-only-'+name+'-'+'x'*40); path.chmod(0o600)
            env=dict(os.environ, MIMI_PROBE_ROOT=str(root), PYTHONDONTWRITEBYTECODE='1', TIRITH_ENABLED='false')
            for script, required in ((_FIRST_PROBE, 'DURABLE RESULT 1'), (_REENTRY_PROBE, 'RESTART TASK READBACK 1')):
                result=subprocess.run([sys.executable, '-c', script], env=env, text=True,
                                      capture_output=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout+'\n'+result.stderr)
                self.assertIn(required, result.stdout)
                if script is _FIRST_PROBE: self.assertIn('ORIGINAL TOOL LOOP ACCEPTED', result.stdout)
                self.assertNotIn('Task was destroyed but it is pending',result.stderr)

if __name__ == '__main__':
    unittest.main()
