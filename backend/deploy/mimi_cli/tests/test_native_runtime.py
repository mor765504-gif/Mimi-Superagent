import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from core.tests import test_authority_closure as base
from deploy.mimi_cli import native_mcp_authority as native

from deploy.mimi_cli.tests.native_source import required_source
from deploy.mimi_cli.native_prepare import prepare


ENTRY=r'''
import asyncio,json,os,subprocess,sys,threading,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as S
from contextlib import asynccontextmanager
from assisthub_core.tools.authority import CoreAuthorityProxy,AuthorityDenied
from deploy.mimi_cli import native_mcp_authority as gate

def main(hosts):
 from tools import mcp_tool_handlers as h,mcp_tool_discovery as discovery
 assert Path(h.__file__).resolve().is_relative_to(Path(os.environ['PATCH_ROOT']).resolve())
 rows=json.loads(Path(os.environ['PRIVATE_CONFIG']).read_text())['contexts']
 children=[];calls={'A':0,'B':0}
 class Session:
  def __init__(self,key):
   self.key=key;row=rows[key]
   env={k:os.environ[k] for k in ('PATH','PYTHONPATH') if k in os.environ}
   env.update(ASSISTHUB_CORE_SOCKET=row['socket'],ASSISTHUB_MCP_BINDING_REF=row['reference'])
   self.child=subprocess.Popen([sys.executable,'-m','assisthub_core.tools.mcp_server'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=env);children.append(self.child)
  async def call_tool(self,name,args):
   if name!='__host_binding_proof':calls[self.key]+=1
   def rpc():
    self.child.stdin.write(json.dumps(dict(jsonrpc='2.0',id=7,method='tools/call',params={'name':name,'arguments':args}))+'\n');self.child.stdin.flush()
    result=json.loads(self.child.stdout.readline())
    if 'error' in result:raise AuthorityDenied('unavailable')
    return result['result']
   try:return await asyncio.wait_for(asyncio.to_thread(rpc),10)
   except asyncio.TimeoutError:
    self.child.terminate();self.child.wait(timeout=3)
    raise
 connections={k:S(session=Session(k),_rpc_lock=asyncio.Lock()) for k in rows}
 selected=threading.local()
 h._acquire_call_server=lambda *_:(selected.connection,None)
 discovery._get_connected_server_for_call=lambda _:selected.connection
 h._trust_gate_check=lambda *_:None;h._check_circuit_breaker=lambda *_:None;h._tool_is_read_only=lambda *_:True
 @asynccontextmanager
 async def track(*a,**k):yield
 h._track_inflight_rpc=track
 async def rpc(server,sn,tn,args):return await server.session.call_tool(tn,args)
 h._call_tool_racing_stdio_death=rpc;h._render_call_tool_result=lambda result,_:result
 h._dispatch=lambda sn,s,op,call,*a,**k:asyncio.run(call())
 cached=h._make_tool_handler('core','get_tasks',10)
 try:cached({})
 except AuthorityDenied:pass
 else:raise AssertionError('native startup chose an ambient caller')
 def invoke(key,connection):
  with hosts.activate(key):
   selected.connection=connections[connection]
   return cached({})
 try:
  with ThreadPoolExecutor(2) as workers:
   results=list(workers.map(lambda k:invoke(k,k),('A','B')))
  for key,result in zip(('A','B'),results):assert json.loads(result['content'][0]['text'])['data']['undated'][0]['title']==key
  before=dict(calls)
  for caller,connection in (('A','B'),('B','A')):
   try:invoke(caller,connection)
   except AuthorityDenied:pass
   else:raise AssertionError('crossed connection admitted')
  assert calls==before
  # Actual utility factory and SDK wrapper, without private proof support.
  class SDK:
   calls=0
   async def read_resource(self,uri):
    self.calls+=1
    return S(contents=[S(text='resource-ok')])
   async def get_prompt(self,name,arguments=None):return S(messages=[S(role='user',content=S(text='prompt-ok'))])
   async def list_resources(self,**kw):return S(resources=[S(uri='fixture://r',name='r')],nextCursor=None)
   async def list_prompts(self,**kw):return S(prompts=[S(name='p')],nextCursor=None)
  async def paginate(fn,key,sn):return getattr(await fn(),key)
  h._core=S(_paginate_full_list=paginate)
  sdk=SDK();row=rows['A']
  sdk.connection_owner=(sdk,row['reference'],'verified-sdk-generation')
  selected.connection=hosts.bind_connection('A',S(session=sdk,_rpc_lock=asyncio.Lock()),lambda:sdk.connection_owner)
  owned=selected.connection.session
  with hosts.activate('A'):
   assert 'resource-ok' in h._make_read_resource_handler('core',10)({'uri':'fixture://r'})
   assert 'prompt-ok' in h._make_get_prompt_handler('core',10)({'name':'p'})
   assert 'fixture://r' in h._make_list_resources_handler('core',10)({})
   assert '"p"' in h._make_list_prompts_handler('core',10)({})
   before=sdk.calls
   sdk.connection_owner=(sdk,row['reference'],'changed-generation')
   try:h._make_read_resource_handler('core',10)({'uri':'fixture://r'})
   except AuthorityDenied:pass
   else:raise AssertionError('changed SDK generation admitted')
   assert sdk.calls==before
   sdk.connection_owner=owned.acquired
  with hosts.activate('B'):
   try:h._make_read_resource_handler('core',10)({'uri':'fixture://r'})
   except AuthorityDenied:pass
   else:raise AssertionError('unmapped utility admitted')
  assert sdk.calls==before
  print(json.dumps({'phase':'ready','native_module':h.__file__}),flush=True)
  sys.stdin.readline() # parent revokes/closes B only
  invoke('A','A')
  try:invoke('B','B')
  except Exception:pass
  else:raise AssertionError('revoked B admitted')
  gate.uninstall(hosts.handles['B'])
  invoke('A','A')
  # Shared-loop responsiveness: delayed B IPC must not block A or heartbeat.
  async def responsiveness():
   authority,reference,pairs=gate._gates[hosts.handles['A']]
   class Delayed:
    def require(self,*args):time.sleep(.2);raise OSError('synthetic unreachable Core')
    def require_tool(self,*args):time.sleep(.2);return authority.require_tool(*args)
   slow=gate.install(Delayed(),reference,pairs)
   async def slow_call():
    with gate.activate(slow):
     try:await gate.require_async('core','get_tasks')
     except OSError:return
     raise AssertionError('unreachable Core produced a result')
   task=asyncio.create_task(slow_call());await asyncio.sleep(.01)
   start=time.monotonic()
   with hosts.activate('A'):await gate.require_async('core','get_tasks')
   assert time.monotonic()-start<.15
   await task;gate.uninstall(slow)
  asyncio.run(responsiveness())
  print(json.dumps({'phase':'pass'}),flush=True)
 finally:
  for child in children:
   child.stdin.close();child.wait(timeout=5)
'''

class NativeRuntimeTests(unittest.TestCase):
 def test_separate_native_startup_full_module_concurrent_contexts_utilities(self):
  source=required_source()
  fixture=base.ClosureTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
  a=fixture.host('A');b=fixture.host('B')
  utilities={('core',method):('utility',method) for method in ('resources/list','resources/read','prompts/list','prompts/get')}
  # Explicit trusted catalog extension before issuing the native attachment.
  a.pairs.update(utilities)
  with a.core.tool_authority._lock:
   row=a.core.tool_authority._bindings[a.reference]
   a.core.tool_authority._bindings[a.reference]=(*row[:4],row[4]|frozenset(utilities.values()))
  root=prepare(source,fixture.root/'hermes')
  config=fixture.root/'bindings.json';config.write_text(json.dumps({'prepared_root':str(root),'contexts':{'A':a.native_attachment(),'B':b.native_attachment()}}));config.chmod(0o600)
  (fixture.root/'native_fixture.py').write_text(ENTRY)
  backend=Path(__file__).resolve().parents[3]
  env=dict(os.environ,PYTHONPATH=os.pathsep.join(map(str,(root,backend/'core',backend,source,fixture.root))),PRIVATE_CONFIG=str(config),PATCH_ROOT=str(root))
  child=subprocess.Popen([sys.executable,'-m','deploy.mimi_cli.native_attach','--binding-config',str(config),'--entry','native_fixture:main'],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
  import concurrent.futures
  reader=concurrent.futures.ThreadPoolExecutor(1)
  pending=reader.submit(child.stdout.readline)
  try:line=pending.result(timeout=15)
  except concurrent.futures.TimeoutError:
   child.kill();child.communicate(timeout=5);raise AssertionError('native startup response timeout')
  finally:reader.shutdown(wait=False)
  if not line:
   out,err=child.communicate(timeout=10);self.fail(err+out)
  self.assertEqual(json.loads(line)['phase'],'ready')
  b.close();child.stdin.write('continue\n');child.stdin.flush()
  out,err=child.communicate(timeout=15)
  self.assertEqual(child.returncode,0,err);self.assertEqual(json.loads(out)['phase'],'pass')

if __name__=='__main__':unittest.main()
