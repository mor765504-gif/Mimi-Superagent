import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from core.tests import test_authority_closure as fixture
from deploy.mimi_cli.native_prepare import prepare
from deploy.mimi_cli.tests.native_source import required_source
from deploy.mimi_cli.tests.test_normal_turn import PREFIX,BODY

HTTP=r'''
 from aiohttp.test_utils import TestClient,TestServer
 from hermes_cli import profiles
 # Explicit synthetic profile inventory and keys only. Middleware, profile scope,
 # expected-key selection and original native auth/decorated handler are real.
 profile_home=profiles.get_profile_dir('maint');profile_home.mkdir(parents=True,exist_ok=True)
 (profile_home/'.env').write_text('API_SERVER_KEY=maint-synthetic-key-12345\n')
 profiles.profiles_to_serve=lambda **_: [('default',Path(os.environ['HERMES_HOME'])),('maint',profile_home)]
 del adapter._profile_scope;del adapter._check_auth
 adapter._api_key='default-synthetic-key-12345'
 adapter.gateway_runner=S(_primary_profile_name='default',config=S(multiplex_profiles=True))
 async def http_prepare(request):
  body=await request.json()
  return {'gateway_session_key':'s','session_id':'s','runtime_request':{},
          'run_kwargs':{'user_message':body.get('message','hello'),'session_id':'s'}},None
 adapter._prepare_session_chat=http_prepare
 h._acquire_call_server=lambda *_:(connections[next(key for key,handle in hosts.handles.items() if handle==gate._current.get())],None)
 async def http_tests():
  app=web.Application(middlewares=[adapter._make_profile_prefix_middleware()])
  app.router.add_post('/p/{profile}/api/sessions/{session_id}/chat',adapter._handle_session_chat)
  app.router.add_post('/api/sessions/{session_id}/chat',adapter._handle_session_chat)
  app.router.add_post('/p/{profile}/api/sessions/{session_id}/chat/stream',adapter._handle_session_chat_stream)
  async with TestClient(TestServer(app)) as client:
   token=connection_key.set('A')
   try:
    headers={'Authorization':'Bearer default-synthetic-key-12345','X-AssistHub-Invocation':rows['A']['reference'],'X-AssistHub-Audience':'ui26-native'}
    response=await client.post('/p/default/api/sessions/s/chat',json={'message':'hello'},headers=headers)
    assert response.status==200,await response.text()
    assert (await response.json())['message']['content']=='A'
    before=len(constructors);before_rpc=dict(calls)
    headers['Authorization']='Bearer maint-synthetic-key-12345'
    response=await client.post('/p/maint/api/sessions/s/chat',json={'message':'hello','profile':'default','role':'owner'},headers=headers)
    assert response.status==403,await response.text()
    assert len(constructors)==before and calls==before_rpc
    response=await client.post('/p/maint/api/sessions/s/chat/stream',json={'message':'hello'},headers=headers)
    assert response.status==403 and len(constructors)==before and calls==before_rpc
    # Prove the maint key was actually valid native auth in the same real prelude.
    response=await client.post('/p/maint/api/sessions/s/chat',json={'message':'hello'},headers={'Authorization':headers['Authorization']})
    assert response.status==200,await response.text()
    assert (await response.json())['message']['content']=='ordinary unbound chat'
    headers['Authorization']='Bearer default-synthetic-key-12345'
    response=await client.post('/api/sessions/s/chat',json={'message':'hello'},headers=headers)
    assert response.status==200
    adapter.gateway_runner._primary_profile_name=None
    before=len(constructors)
    response=await client.post('/api/sessions/s/chat',json={'message':'hello','profile':'default'},headers=headers)
    assert response.status==403 and len(constructors)==before
    adapter.gateway_runner._primary_profile_name='maint'
    response=await client.post('/api/sessions/s/chat',json={'message':'hello'},headers=headers)
    assert response.status==403
    adapter.gateway_runner._primary_profile_name='default'
    headers['X-AssistHub-Audience']='wrong'
    response=await client.post('/p/default/api/sessions/s/chat',json={'message':'hello'},headers=headers)
    assert response.status==403
    assert gate._current.get() is None
   finally:connection_key.reset(token)
 try:
  asyncio.run(http_tests());print(json.dumps({'http_profile':'pass'}),flush=True)
 finally:
  for child in children:child.stdin.close();child.wait(timeout=5)
'''
# Real factory/provider fixture setup retained; remove only its execution driver.
SETUP=BODY[:BODY.index(' async def exercise():')]
TAIL="\n import contextvars\n connection_key=contextvars.ContextVar('verified_connection')\n h._acquire_call_server=lambda *_:(connections[connection_key.get()],None)\n"
class ProfileHTTPTests(unittest.TestCase):
 def test_actual_profile_middleware_native_auth_and_original_chat(self):
  source=required_source();f=fixture.ClosureTests();f.setUp();self.addCleanup(f.doCleanups)
  a=f.host('A');b=f.host('B');root=prepare(source,f.root/'prepared')
  config=f.root/'bindings.json';config.write_text(json.dumps({'prepared_root':str(root),'contexts':{'A':a.native_attachment(),'B':b.native_attachment()},'normal_turns':{'audience':'ui26-native','profile':'default','scope':'shared'}}));config.chmod(0o600)
  (f.root/'profile_fixture.py').write_text(PREFIX+SETUP+TAIL+HTTP)
  home=f.root/'home';home.mkdir()
  backend=Path(__file__).resolve().parents[3]
  env=dict(os.environ,PYTHONPATH=os.pathsep.join(map(str,(root,backend/'core',backend,source,f.root))),PRIVATE_CONFIG=str(config),PATCH_ROOT=str(root),HOME=str(home),HERMES_HOME=str(home))
  result=subprocess.run([sys.executable,'-m','deploy.mimi_cli.native_attach','--binding-config',str(config),'--entry','profile_fixture:main'],env=env,capture_output=True,text=True,timeout=25)
  self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads(result.stdout)['http_profile'],'pass')
if __name__=='__main__':unittest.main()
