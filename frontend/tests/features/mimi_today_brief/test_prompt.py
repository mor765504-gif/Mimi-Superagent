"""Run the integrated morning brief prompt contract checks."""
from pathlib import Path
import subprocess
import sys
import unittest

CRON = Path(__file__).resolve().parents[4] / 'deploy/hermes/cron'


class PromptTest(unittest.TestCase):
    def test_integrated_prompt_checker(self):
        checked = subprocess.run(
            [sys.executable, '-m', 'unittest', 'test_check_prompt'],
            cwd=CRON, capture_output=True, text=True,
        )
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertIn('Ran 7 tests', checked.stderr)
