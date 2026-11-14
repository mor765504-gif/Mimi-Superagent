import importlib, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from deploy.mimi_cli.payload import payload, STUDENT_FILES, DISTRIBUTION_FILES

class InstalledFinite(unittest.TestCase):
 def test_native_factory_proposed_schema_and_bridge_exact(self):
  self.assertEqual(len(STUDENT_FILES),178)
  repo=Path(importlib.import_module('deploy.mimi_cli.payload').__file__).resolve().parents[2]
  with tempfile.TemporaryDirectory(prefix='i257-') as d:
   root=Path(d).resolve();plan=payload(root/'install','synthetic')
   for dest,data in plan.items():dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
   app=root/'install/app'
   for name in ('core/assisthub_core/schema_v39.sql','adapters/multimodal/asr_coverage.py','core/assisthub_core/enterprise_meetings/asr_bridge.py','core/assisthub_core/asr_completion.py','adapters/multimodal/asr_filetrans_coverage.py','adapters/multimodal/guard_port.py','adapters/multimodal/delegated_sender.py','adapters/secretary_school/delegated_completion.py'):
    self.assertIn(name,DISTRIBUTION_FILES);self.assertEqual((app/name).read_bytes(),(repo/name).read_bytes())
   code='''import importlib,json,sys\nfrom pathlib import Path\nroot=Path(sys.argv[1]);sys.path[:0]=[str(root/'core'),str(root)]\nmods=['adapters.multimodal.mcp_server','adapters.multimodal.asr_coverage','assisthub_core.enterprise_meetings.asr_bridge','assisthub_core.asr_completion','adapters.multimodal.guard_port','adapters.multimodal.delegated_sender','adapters.secretary_school.delegated_completion','adapters.multimodal.asr_filetrans_coverage','assisthub_core.store']\nprint(json.dumps({n:importlib.import_module(n).__file__ for n in mods}))\n'''
   child=subprocess.run([sys.executable,'-I','-B','-c',code,str(app)],cwd=root,env={'PATH':'/usr/bin:/bin','HOME':str(root),'TMPDIR':str(root)},capture_output=True,text=True,timeout=30)
   self.assertEqual(child.returncode,0,child.stdout+child.stderr)
   for path in json.loads(child.stdout).values():self.assertTrue(Path(path).resolve().is_relative_to(app.resolve()),path)
   print('INSTALLED_NATIVE_MODULE_ORIGINS',child.stdout.strip(),flush=True)
if __name__=='__main__':unittest.main(defaultTest='InstalledFinite',verbosity=2)
