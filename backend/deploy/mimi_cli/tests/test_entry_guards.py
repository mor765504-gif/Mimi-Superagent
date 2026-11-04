import asyncio
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as S
from deploy.mimi_cli.bound_mcp import StdioClient
from deploy.mimi_cli import native_mcp_authority as native
from deploy.mimi_cli.tests import test_native_mcp_authority as fixture

class GuardTests(unittest.TestCase):
 def test_absolute_deadline_includes_nonreading_upstream_write(self):
  client=StdioClient([sys.executable,'-c','import time;time.sleep(20)'],{'PATH':os.environ['PATH']},timeout=.15)
  start=time.monotonic()
  with self.assertRaises(TimeoutError):client.rpc('tools/call',{'large':'a'*(1024*1024)})
  self.assertLess(time.monotonic()-start,1.5);self.assertIsNotNone(client.child.poll())
  client.close()
 def test_owner_and_generation_barriers_at_last_admission_and_release(self):
  for phase in ('preadmission','business','owner','release'):
   with self.subTest(phase=phase):
    f=fixture.NativeHandlerTests();f.setUp()
    try:
     handle=native.install(f.authority,lambda:f.ref,{('s','t'):('assistant','get_tasks')})
     ns=f.factory.__globals__;sdk=S();owner=[(sdk,f.ref,'generation-1')]
     wrapped=native.BoundSession(sdk,f.authority,lambda:owner[0])
     connection=S(session=wrapped,_rpc_lock=asyncio.Lock());count=[]
     ns['_acquire_call_server']=lambda *_:(connection,None)
     async def rpc(*args):
      count.append('rpc')
      if phase=='business':owner[0]=(sdk,f.ref,'generation-2')
      if phase=='owner':owner[0]=(sdk,'different-owner-reference','generation-1')
      return 'secret'
     ns['_call_tool_racing_stdio_death']=rpc
     original=native.require_async;calls=[]
     async def gate(*args,**kwargs):
      calls.append(1);result=await original(*args,**kwargs)
      if phase=='preadmission' and len(calls)==2:owner[0]=(sdk,f.ref,'generation-2')
      if phase=='release' and len(calls)==3:connection.session=S()
      return result
     native.require_async=gate
     try:
      with self.assertRaises(PermissionError):f.factory('s','t',10)({})
     finally:native.require_async=original
     self.assertEqual(len(count),0 if phase=='preadmission' else 1)
     native.uninstall(handle)
    finally:f.doCleanups()
if __name__=='__main__':unittest.main()
