import importlib.util, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
H=ROOT/'deploy/hermes'
PIN=ROOT/'adapters/multimodal/tests/support/native_pin'
def load(path,name):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
class AuditedComposition(unittest.TestCase):
 def test_current_previous_upgrade_and_drift(self):
  student=load(H/'patch_hermes_student_identity.py','student308');material=load(H/'patch_hermes_material_authority.py','material308')
  student.audit_school_plugin(H)
  with tempfile.TemporaryDirectory(prefix='audit308-') as d:
   root=Path(d)
   for name in ('plugins/platforms/feishu/adapter.py','gateway/run_inbound.py','gateway/run_busy.py','gateway/run_turn.py'):
    out=root/name;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(PIN/name,out)
   raw=(root/'gateway/run_inbound.py').read_text()
   with patch.object(student,'SCHOOL_PLUGIN_SHA256',student.PREVIOUS_308_SCHOOL_PLUGIN_SHA256):
    previous=student.patched_source('gateway/run_inbound.py',raw)
   self.assertEqual(student.patched_source('gateway/run_inbound.py',previous),student.patched_source('gateway/run_inbound.py',raw))
   student.install(root);material.install(root);material.install(root,check=True)
   combined=(root/'gateway/run_inbound.py').read_text()
   self.assertEqual(material.patched_source(combined),combined)
   self.assertEqual(student.patched_source('gateway/run_inbound.py',combined),combined)
   with self.assertRaises(ValueError):student.patched_source('gateway/run_inbound.py',previous+'\n# drift')
   with self.assertRaises(ValueError):material.patched_source(combined+'\n# drift')
if __name__=='__main__':unittest.main(defaultTest='AuditedComposition',verbosity=2)
