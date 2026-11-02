"""Cross-check the concrete UI26 host-file adapter; no shared Core mutation."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

class HostReaderTest(unittest.TestCase):
    def test_actual_u15_adapter_against_isolated_file(self):
        root=Path(os.environ.get('UI26_U15_ROOT',str(Path(__file__).resolve().parents[5])))
        result=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests/features/org_formal','-p','test_*.py'],cwd=root,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

if __name__=='__main__':unittest.main()
