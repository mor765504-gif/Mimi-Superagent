import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent))
from fixture_support import chrome_binary,fixture_roots,output_directory,wait_devtools
class PortableFixtures(unittest.TestCase):
 def test_explicit_chrome_and_missing_binary_fail(self):
  with patch.dict(os.environ,{'CHROME_BIN':sys.executable}):self.assertEqual(chrome_binary(),str(Path(sys.executable).resolve()))
  with patch.dict(os.environ,{'CHROME_BIN':'missing-mcp-chrome'}),patch('fixture_support.shutil.which',return_value=None):
   with self.assertRaisesRegex(RuntimeError,'Chrome is required'):chrome_binary()
 def test_phase_baseline_root_and_candidate_cannot_select_sibling(self):
  with patch.dict(os.environ,{},clear=True):
   with self.assertRaisesRegex(ValueError,'explicit MCP_BACKEND_ROOT'):fixture_roots(__file__,baseline=True)
  with patch.dict(os.environ,{'MCP_PHASE':'baseline'},clear=True):
   with self.assertRaisesRegex(ValueError,'requires MCP_PHASE'):fixture_roots(__file__)
  with patch.dict(os.environ,{'MCP_PHASE':'candidate','MCP_BACKEND_ROOT':'/not-candidate'},clear=True):
   with self.assertRaisesRegex(ValueError,'repository backend'):fixture_roots(__file__)
  with patch.dict(os.environ,{},clear=True):self.assertEqual(fixture_roots(__file__)[3],'candidate')
 def test_output_must_be_new_absolute_directory(self):
  with tempfile.TemporaryDirectory() as tmp:
   with patch.dict(os.environ,{'MCP_OUT':str(Path(tmp)/'new')}):
    self.assertTrue(output_directory().is_dir())
    with self.assertRaises(FileExistsError):output_directory()
   with patch.dict(os.environ,{'MCP_OUT':'relative'}):
    with self.assertRaisesRegex(ValueError,'absolute'):output_directory()

 def test_devtools_existing_valid_port_and_exited_chrome(self):
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'port';path.write_text('12345\n/devtools/browser/test\n')
   self.assertEqual(wait_devtools(SimpleNamespace(poll=lambda:None),path),'12345')
   path.unlink()
   with self.assertRaisesRegex(RuntimeError,'Chrome exited'):wait_devtools(SimpleNamespace(poll=lambda:1),path)
