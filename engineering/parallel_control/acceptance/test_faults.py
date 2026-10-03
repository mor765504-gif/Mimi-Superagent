import json
from pathlib import Path
import platform
import subprocess
import unittest

from engineering.parallel_control.acceptance.fixtures import run_fault_suite


class FaultAcceptanceTests(unittest.TestCase):
    def test_fault_suite_all_18(self):
        repo = Path(__file__).resolve().parents[3]
        rc = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'],
                            stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, check=True).stdout.strip()
        results = run_fault_suite(rc)
        self.assertEqual(len(results), 18, 'all F01-F18 must really execute')
        self.assertEqual([r.fault_id for r in results], [f'F{i:02}' for i in range(1, 19)])
        for result in results:
            print(json.dumps(result.as_dict(), sort_keys=True), flush=True)
            with self.subTest(fault=result.fault_id):
                self.assertEqual(result.rc_sha, rc)
                self.assertEqual(result.platform, platform.platform())
                self.assertTrue(result.command_ref)
                self.assertTrue(result.output)
                self.assertTrue(result.fixture_digest)
                self.assertTrue(result.assertion_digest)
                self.assertTrue(result.executed)
                self.assertEqual(result.fault_completed, result.status == 'PASS')
                self.assertIn(result.status, ('PASS', 'BLOCKED'), result.output)
                if result.status == 'BLOCKED':
                    self.assertTrue(result.reason)
        print('FAULT TOTAL: ' + json.dumps({s: sum(r.status == s for r in results)
              for s in ('PASS', 'FAIL', 'BLOCKED')}, sort_keys=True), flush=True)


if __name__ == '__main__':
    unittest.main()
