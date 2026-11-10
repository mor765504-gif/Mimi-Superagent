import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from core.tests import test_authority_closure as fixture
from deploy.mimi_cli.tests.native_source import required_source

class PreparationTests(unittest.TestCase):
 def test_bad_explicit_source_is_not_optional(self):
  with patch.dict(os.environ,HERMES_SOURCE_ROOT='/nonexistent-explicit-hermes-source'):
   with self.assertRaises(FileNotFoundError):required_source()
 def test_product_prepare_and_startup_refuse_unpatched_and_drift(self):
  source=required_source();f=fixture.ClosureTests();f.setUp();self.addCleanup(f.doCleanups)
  host=f.host('Prepare');backend=Path(__file__).resolve().parents[3];root=f.root/'prepared'
  env=dict(os.environ,PYTHONPATH=os.pathsep.join(map(str,(backend/'core',backend))))
  prepared=subprocess.run([sys.executable,'-m','deploy.mimi_cli.native_prepare','--source',str(source),'--destination',str(root)],env=env,capture_output=True,text=True,timeout=15)
  self.assertEqual(prepared.returncode,0,prepared.stderr)
  marker=f.root/'entry-ran';rpc_marker=f.root/'business-rpc'
  with host.core.tool_authority._lock:
   row=host.core.tool_authority._bindings[host.reference]
   host.core.tool_authority._bindings[host.reference]=(row[0],row[1],lambda i,d,o:d!='external-domain',*row[3:])
  probe="""from pathlib import Path
from tools import mcp_tool_handlers as h
from assisthub_core.tools.authority import AuthorityDenied
from assisthub_core.core_protocol import CoreError
def main(hosts):
 Path(ENTRY).write_text('entry')
 h._trust_gate_check=lambda *_:None
 h._check_circuit_breaker=lambda *_:None
 def acquired(*_):
  Path(RPC).write_text('business-rpc')
  raise AssertionError('denied call reached acquisition')
 h._acquire_call_server=acquired
 with hosts.activate('A'):
  try:h._make_tool_handler('external','lookup',1)({})
  except AuthorityDenied:pass
  except CoreError as error:assert error.code=='SERVICE_REJECTED'
  else:raise AssertionError('current policy denial bypassed')
""".replace('ENTRY',repr(str(marker))).replace('RPC',repr(str(rpc_marker)))
  (f.root/'startup_probe.py').write_text(probe)
  config=f.root/'private.json'
  def startup(prepared_root,import_root):
   config.write_text(json.dumps({'prepared_root':str(prepared_root),'contexts':{'A':host.native_attachment()},'normal_turns':{'audience':'test','profile':'default','scope':'shared'}}));config.chmod(0o600)
   launch=dict(env,PYTHONPATH=os.pathsep.join(map(str,(import_root,backend/'core',backend,source,f.root))))
   return subprocess.run([sys.executable,'-m','deploy.mimi_cli.native_attach','--binding-config',str(config),'--entry','startup_probe:main'],env=launch,capture_output=True,text=True,timeout=15)
  # Actual unpatched original module, even with a valid prepared manifest, cannot start.
  result=startup(root,source);self.assertNotEqual(result.returncode,0);self.assertFalse(marker.exists());self.assertFalse(rpc_marker.exists())
  result=startup(source,source);self.assertNotEqual(result.returncode,0);self.assertFalse(marker.exists());self.assertFalse(rpc_marker.exists())
  handler=root/'tools/mcp_tool_handlers.py';original=handler.read_bytes();handler.write_bytes(original+b'\n# drift\n')
  result=startup(root,root);self.assertNotEqual(result.returncode,0);self.assertFalse(marker.exists());self.assertFalse(rpc_marker.exists())
  handler.write_bytes(original)
  result=startup(root,root);self.assertEqual(result.returncode,0,result.stderr);self.assertTrue(marker.exists());self.assertFalse(rpc_marker.exists())
if __name__=='__main__':unittest.main()
