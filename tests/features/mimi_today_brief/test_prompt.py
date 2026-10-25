"""Test the actual U03 prompt with PR374's exact checker delta in an isolated copy.

The shared checker/test files are outside U03's write set; I0/C0 applies the
attached upstream patch. This does not assert that PR374 is merged/deployed.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[3]

class PromptTest(unittest.TestCase):
    def test_exact_pr374_checker_candidate(self):
        runtime=shutil.which('python3.11')
        self.assertIsNotNone(runtime,'Existing Python 3.11 runtime is required by upstream annotations')
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'deploy/hermes/cron';target.mkdir(parents=True)
            for name in ('check_prompt.py','test_check_prompt.py','morning-brief.md'):
                shutil.copyfile(ROOT/'.local/backend/deploy/hermes/cron'/name,target/name)
            patch=Path(__file__).with_name('upstream-374-checker.patch').read_bytes()
            applied=subprocess.run(['patch','-p1','-d',directory],input=patch,capture_output=True)
            self.assertEqual(applied.returncode,0,applied.stdout+applied.stderr)
            checked=subprocess.run([runtime,'-m','unittest','test_check_prompt'],cwd=target,capture_output=True,text=True)
            self.assertEqual(checked.returncode,0,checked.stdout+checked.stderr)
            self.assertIn('Ran 7 tests',checked.stderr)
