import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from core.tests import test_authority_closure as fixture
from deploy.mimi_cli import native_mcp_authority as native
from deploy.mimi_cli.tests.test_native_runtime import ENTRY
from deploy.mimi_cli.tests.native_source import required_source
from deploy.mimi_cli.native_prepare import prepare

# Retain the complete original module and registered handler transport harness.
# The entry NEVER calls activate: private startup installs normal turn wrappers.
PREFIX=ENTRY[:ENTRY.index(' try:\n  with ThreadPoolExecutor')]
BODY=r'''
 from contextlib import nullcontext
 from aiohttp import web
 from gateway.platforms import api_server as api
 from gateway.run_turn import GatewayTurnMixin
 from deploy.mimi_cli.native_turn_entry import AuthenticatedSources
 import gateway.run as gr
 import hermes_cli.tools_config as tc
 # Synthetic external model/provider; real _create_agent factory stays intact.
 from tools.registry import registry as native_registry
 native_registry.register(name='mcp__core__get_tasks',toolset='mcp-core',schema={'name':'mcp__core__get_tasks','parameters':{'type':'object'}},handler=cached)
 constructors=[]
 class Agent:
  def __init__(self,**kwargs):
   constructors.append(gate._current.get());self.model='synthetic';self.session_id='s'
  def run_conversation(self,**kwargs):
   if kwargs['user_message']=='explode':raise RuntimeError('synthetic provider error')
   try:result=native_registry.get_entry('mcp__core__get_tasks').handler({});text=json.loads(result['content'][0]['text'])['data']['undated'][0]['title']
   except AuthorityDenied:text='ordinary unbound chat'
   return {'final_response':text,'messages':[],'api_calls':0,'tools':[]}
 sys.modules['run_agent']=S(AIAgent=Agent)
 gr._resolve_runtime_agent_kwargs=lambda:{};gr._resolve_gateway_model=lambda:'synthetic'
 gr._load_gateway_config=lambda:{};gr._current_max_iterations=lambda:2;gr._checkpoint_agent_kwargs=lambda _:{}
 gr.GatewayRunner._load_reasoning_config=staticmethod(lambda _:None);gr.GatewayRunner._load_fallback_model=staticmethod(lambda:None)
 tc._get_platform_tools=lambda *_:[]
 adapter=api.APIServerAdapter.__new__(api.APIServerAdapter)
 adapter.gateway_runner=S(_primary_profile_name='default')
 adapter._pending_agent_requests=0;adapter._inflight_agent_runs=0
 adapter._active_run_agents={};adapter._shutdown_interruptible_agents={}
 adapter._check_auth=lambda request:None if request.headers.get('Authorization')=='native-token' else web.json_response({'error':'auth'},status=401)
 adapter._draining_response=lambda:None;adapter._concurrency_limited_response=lambda:None
 adapter._profile_scope=lambda _:nullcontext();adapter._bind_api_server_session=lambda **_:[]
 adapter._activate_admitted_request=lambda:None
 adapter._select_agent_runtime=lambda kwargs,model,**_: (model,False,False,False)
 adapter._ensure_session_db=lambda:None
 adapter._finish_turn_result=lambda agent,result,*args,**kwargs:(result,{})
 adapter._session_headers=lambda *_:{};adapter._effective_turn_runtime=lambda *_:{}
 async def prepare(request):
  # Controlled session storage/parser seam; original decorated handler,
  # original _run_agent and original _create_agent execute unchanged.
  return {'gateway_session_key':'s','session_id':'s','runtime_request':{},
          'run_kwargs':{'user_message':request.body.get('message','hello'),'session_id':'s'}},None
 async def no_handoff(_):return None
 async def history(_):return []
 adapter._prepare_session_chat=prepare;adapter._answer_through_live_bot_chat=no_handoff;adapter._conversation_history_for_session=history
 def request(key=None,**body):
  headers={'Authorization':'native-token'}
  if key:headers.update({'X-AssistHub-Invocation':rows[key]['reference'],'X-AssistHub-Audience':'ui26-native'})
  return S(headers=headers,body=body,path='/api/sessions/s/chat',match_info={'session_id':'s'})
 async def exercise():
  async def turn(key):
   # Connection selection is a ContextVar, as the native connection owner does.
   token=connection_key.set(key)
   try:return await adapter._handle_session_chat(request(key,message='hello',role='owner',author={'id':'fake'}))
   finally:connection_key.reset(token)
  responses=await asyncio.gather(turn('A'),turn('B'))
  assert [json.loads(r.text)['message']['content'] for r in responses]==['A','B']
  assert all(constructors) # setup inherited the real private turn context
  assert gate._current.get() is None
  token=connection_key.set('A')
  try:
   # Even a nested unbound request cannot inherit a parent's authority.
   with hosts.activate('A'):
    response=await adapter._handle_session_chat(request(message='hello',role='owner',author={'id':'A'}))
    assert json.loads(response.text)['message']['content']=='ordinary unbound chat'
   forged=request();forged.headers['X-AssistHub-Invocation']='forged';forged.headers['X-AssistHub-Audience']='ui26-native'
   assert (await adapter._handle_session_chat(forged)).status==403
   assert (await adapter._handle_session_chat(request('Wrong'))).status==403
   wrong=request('A');wrong.headers['X-AssistHub-Audience']='wrong'
   assert (await adapter._handle_session_chat(wrong)).status==403
   denied=request('A');denied.headers['Authorization']='bad'
   before=len(constructors);assert (await adapter._handle_session_chat(denied)).status==401;assert len(constructors)==before
   try:await adapter._handle_session_chat(request('A',message='explode'))
   except RuntimeError:pass
   else:raise AssertionError('provider exception swallowed')
   assert gate._current.get() is None
   # Real Gateway profile-scoping entry, with a host-owned authenticated object ledger.
   from gateway.session_identity import RoutingIdentity
   import gateway.session_identity as si
   sources=AuthenticatedSources();source=S(platform='fixture',user_id='A')
   setattr(source,si._IDENTITY_ATTR,RoutingIdentity(runtime_profile='default',runtime_home=Path(os.environ['HERMES_HOME']),authorization_home=Path(os.environ['HERMES_HOME']),transport_profile='default',multiplexed=False))
   sources.bind(source,'A')
   hosts.normal_turns.gateway_resolver=sources.resolve
   class Runner(GatewayTurnMixin):
    def _profile_scope_for_source(self,source):return nullcontext()
    async def _run_agent_inner(self,*args,**kwargs):
     return await asyncio.to_thread(lambda:cached({}))
   runner=Runner();result=await runner._run_agent('hello','',[],source,'s')
   assert 'A' in str(result)
   forged_source=S(platform='fixture',user_id='A')
   try:await runner._run_agent('hello','',[],forged_source,'s')
   except AuthorityDenied:pass
   else:raise AssertionError('copied source inherited grant')
   assert gate._current.get() is None
  finally:connection_key.reset(token)
 # Async tasks and executor workers select their own connection without thread-local mutation.
 import contextvars
 connection_key=contextvars.ContextVar('verified_connection')
 h._acquire_call_server=lambda *_:(connections[connection_key.get()],None)
 try:
  asyncio.run(exercise());print(json.dumps({'normal_turn':'pass'}),flush=True)
 finally:
  for child in children:child.stdin.close();child.wait(timeout=5)
'''

class NormalTurnTests(unittest.TestCase):
 def test_original_api_gateway_normal_entry_separate_native_process(self):
  source=required_source()
  f=fixture.ClosureTests();f.setUp();self.addCleanup(f.doCleanups)
  a=f.host('A');b=f.host('B')
  root=prepare(source,f.root/'hermes')
  from assisthub_core.tools.authority import HostIdentity
  identity=HostIdentity('A','default','A','wrong-scope',2)
  wrong=a.native_attachment();wrong['reference']=a.core.tool_authority.register(current=lambda:identity,permits=lambda *_:True)
  config=f.root/'private.json';config.write_text(json.dumps({'prepared_root':str(root),'contexts':{'A':a.native_attachment(),'B':b.native_attachment(),'Wrong':wrong},'normal_turns':{'audience':'ui26-native','profile':'default','scope':'shared'}}));config.chmod(0o600)
  (f.root/'normal_fixture.py').write_text(PREFIX+BODY)
  backend=Path(__file__).resolve().parents[3]
  empty=f.root/'empty-home';empty.mkdir()
  env=dict(os.environ,PYTHONPATH=os.pathsep.join(map(str,(root,backend/'core',backend,source,f.root))),PRIVATE_CONFIG=str(config),PATCH_ROOT=str(root),HERMES_HOME=str(empty),HOME=str(empty))
  result=subprocess.run([sys.executable,'-m','deploy.mimi_cli.native_attach','--binding-config',str(config),'--entry','normal_fixture:main'],env=env,capture_output=True,text=True,timeout=20)
  self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads(result.stdout)['normal_turn'],'pass')
if __name__=='__main__':unittest.main()
