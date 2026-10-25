"""Run the real companion tests from the isolated backend, without Git."""
import sys
from pathlib import Path
import unittest

BACKEND = Path(__file__).resolve().parents[3] / '.local/backend'
sys.path.insert(0, str(BACKEND))
from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations, DomainError

class MinimumBehavior(unittest.TestCase):
    def test_real_service_exports(self):
        self.assertTrue(callable(OrgActual))
        self.assertTrue(callable(FileObservations))

if __name__ == '__main__':
    unittest.main()
