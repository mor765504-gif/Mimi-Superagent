import asyncio
import json
import os
from pathlib import Path
import sys
import unittest
from core.tests import test_authority_closure as base

SERVER=r'''
import json,os,sys
for line in sys.stdin:
 r=json.loads(line)
 if 'method' not in r or 'id' not in r:continue
 m=r['method'];p=r.get('params',{});cursor=p.get('cursor')
 if m=='initialize':result={'capabilities':{'resources':{},'prompts':{},'tools':{}}}
 elif m=='tools/list':result={'tools':[{'name':'lookup' if cursor else 'unmapped','inputSchema':{'type':'object'}}],**({} if cursor else {'nextCursor':'second'})}
 elif m=='resources/list':result={'resources':[{'uri':'fixture://second' if cursor else 'fixture://first'}],**({} if cursor else {'nextCursor':'next'})}
 elif m=='prompts/list':result={'prompts':[{'name':'second' if cursor else 'first'}],**({} if cursor else {'nextCursor':'next'})}
 elif m=='resources/read':result={'contents':[{'uri':p['uri'],'text':'resource-result'}]}
 elif m=='prompts/get':result={'messages':[{'role':'user','content':{'type':'text','text':'prompt-result'}}]}
 else:result={'content':[{'type':'text','text':json.dumps(dict(env=dict(os.environ),called=p['name']))}]}
 # Exercise notification, server request, unrelated response and actual ID.
 for response in ({'jsonrpc':'2.0','method':'notifications/message','params':{'level':'info','data':'notification'}},
   {'jsonrpc':'2.0','id':'server-ping','method':'ping'},
   {'jsonrpc':'2.0','id':'unrelated-id','result':{'wrong':True}},
   {'jsonrpc':'2.0','id':r['id'],'result':result}):print(json.dumps(response),flush=True)
'''
class ProtocolTests(unittest.TestCase):
 def test_notifications_pagination_utilities_and_exact_upstream_environment(self):
  fixture=base.ClosureTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
  host=fixture.host('Protocol')
  catalog={'lookup':('external-domain','lookup'),**{m:('utility',m) for m in ('resources/read','resources/list','prompts/get','prompts/list')}}
  host.pairs.update({('external',m):c for m,c in catalog.items()})
  with host.core.tool_authority._lock:
   row=host.core.tool_authority._bindings[host.reference]
   host.core.tool_authority._bindings[host.reference]=(*row[:4],row[4]|frozenset(catalog.values()))
  script=fixture.root/'upstream.py';script.write_text(SERVER)
  upstream_env={'SYNTHETIC_ENV':'yes','LANG':'C.UTF-8','LC_ALL':'C.UTF-8'}
  child=host.spawn_external_mcp(command=[sys.executable,str(script)],catalog=catalog,
      connection_identity=host.current,upstream_env=upstream_env)
  def rpc(method,params=None):
   child.stdin.write(json.dumps(dict(jsonrpc='2.0',id='client-id',method=method,params=params or {}))+'\n');child.stdin.flush()
   response=json.loads(child.stdout.readline());self.assertEqual(response['id'],'client-id')
   self.assertNotIn('error',response,response);return response['result']
  self.assertEqual([t['name'] for t in rpc('tools/list')['tools']],['lookup'])
  result=rpc('tools/call',{'name':'lookup','arguments':{}})
  payload=json.loads(result['content'][0]['text'])
  expected={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TMPDIR','SYSTEMROOT') if k in os.environ};expected.update(upstream_env)
  if sys.platform=='darwin':expected['__CF_USER_TEXT_ENCODING']=os.environ.get('__CF_USER_TEXT_ENCODING',f'0x{os.getuid():X}:0x0:0x0')
  self.assertEqual(payload['env'],expected)
  self.assertEqual([r['uri'] for r in rpc('resources/list')['resources']],['fixture://first','fixture://second'])
  self.assertEqual(len(rpc('prompts/list')['prompts']),2)
  self.assertIn('resource-result',str(rpc('resources/read',{'uri':'fixture://first'})))
  self.assertIn('prompt-result',str(rpc('prompts/get',{'name':'first'})))
  host.core.tool_authority.revoke(host.reference)
  child.stdin.write(json.dumps(dict(jsonrpc='2.0',id=3,method='resources/read',params={'uri':'fixture://first'}))+'\n');child.stdin.flush()
  self.assertIn('error',json.loads(child.stdout.readline()))
if __name__=='__main__':unittest.main()
