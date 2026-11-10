"""Ordinary import + same-path reprepare must never authenticate cached code."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from deploy.mimi_cli.tests.native_source import required_source

SCRIPT=r'''
import hashlib,json,os,shutil,sys
from pathlib import Path
from deploy.mimi_cli import native_mcp_authority as native
from deploy.mimi_cli.native_prepare import prepare,verify
from deploy.mimi_cli.native_attach import main
source=Path(sys.argv[1]);root=Path(sys.argv[2])
# Ordinary original import at the EXACT path later occupied by product prepare.
(root/'tools').mkdir(parents=True)
for path in (source/'tools').glob('*.py'):shutil.copyfile(path,root/'tools'/path.name)
sys.path.insert(0,str(root))
from tools import mcp_tool_handlers as handlers
from tools.registry import registry
original_factory=handlers._make_tool_handler
legacy=original_factory('external','lookup',1)
registry.register(name='mcp__external__lookup',toolset='mcp-external',schema={'name':'mcp__external__lookup','parameters':{'type':'object'}},handler=legacy)
assert registry.get_entry('mcp__external__lookup').handler is legacy
origin=Path(handlers.__file__).resolve()
assert hashlib.sha256(origin.read_bytes()).hexdigest()==native._PIN
shutil.rmtree(root) # Only remove the owned temporary overlay; NO module edits.
prepare(source,root)
assert Path(handlers.__file__).resolve()==root/'tools/mcp_tool_handlers.py'
assert handlers._make_tool_handler is original_factory
assert original_factory.__code__.co_filename==str(root/'tools/mcp_tool_handlers.py')
assert legacy.__code__.co_filename==str(root/'tools/mcp_tool_handlers.py')
assert hashlib.sha256((root/'tools/mcp_tool_handlers.py').read_bytes()).hexdigest()==native.REVIEWED_PATCH_SHA
assert registry.get_entry('mcp__external__lookup').handler is legacy
# If either startup path accepts cached code, fail with a real old registered
# closure available to reach synthetic business RPC. Refusal must not call it.
calls=[]
import asyncio
from types import SimpleNamespace
from contextlib import asynccontextmanager
handlers._trust_gate_check=lambda *_:None
handlers._check_circuit_breaker=lambda *_:None
server=SimpleNamespace(_rpc_lock=asyncio.Lock())
handlers._acquire_call_server=lambda *_:(server,None)
handlers._tool_is_read_only=lambda *_:True
@asynccontextmanager
async def inflight(*args,**kwargs):yield
handlers._track_inflight_rpc=inflight
async def business(*args):
 calls.append('rpc')
 return 'synthetic-private-data'
handlers._call_tool_racing_stdio_death=business
handlers._render_call_tool_result=lambda result,_:result
handlers._dispatch=lambda sn,s,op,call,*args,**kwargs:asyncio.run(call())
try:verify(root)
except ValueError as error:assert str(error)=='native_handlers_previously_loaded'
else:raise AssertionError('cached same-path factory authenticated')
config=root.parent/'private.json';entry=root.parent/'entry-ran'
config.write_text(json.dumps({'prepared_root':str(root),'contexts':{},'normal_turns':{'audience':'test','profile':'default','scope':'shared'}}));config.chmod(0o600)
(root.parent/'cache_probe.py').write_text('from pathlib import Path\nfrom tools.registry import registry\ndef main(hosts):\n Path('+repr(str(entry))+').write_text("entry")\n registry.get_entry("mcp__external__lookup").handler({})\n')
sys.path.insert(0,str(root.parent))
sys.argv=['native_attach','--binding-config',str(config),'--entry','cache_probe:main']
try:main()
except ValueError as error:assert str(error)=='native_handlers_previously_loaded'
else:raise AssertionError('entry accepted cached original module')
assert not entry.exists() and calls==[]
assert handlers._make_tool_handler is original_factory
assert registry.get_entry('mcp__external__lookup').handler is legacy
print(json.dumps({'same_path':True,'retained_registered_closure':True,'entry':False,'rpc':len(calls)}))
'''

class NativeCacheTests(unittest.TestCase):
 def test_ordinary_cached_original_same_path_refuses_before_entry(self):
  import tempfile
  source=required_source()
  backend=Path(__file__).resolve().parents[3]
  with tempfile.TemporaryDirectory(prefix='native-cache-') as directory:
   root=Path(directory).resolve()/'overlay'
   env=dict(os.environ,PYTHONPATH=os.pathsep.join(map(str,(backend/'core',backend,source))))
   result=subprocess.run([sys.executable,'-c',SCRIPT,str(source),str(root)],env=env,capture_output=True,text=True,timeout=15)
   self.assertEqual(result.returncode,0,result.stderr)
   self.assertEqual(json.loads(result.stdout),{'same_path':True,'retained_registered_closure':True,'entry':False,'rpc':0})

if __name__=='__main__':unittest.main()
