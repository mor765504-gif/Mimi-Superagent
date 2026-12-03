"""V18 RepairBench tests: 120 seeds (96 single + 24 compound) and 12 isolated patch challenges."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / 'core', ROOT / 'deploy' / 'hermes' / 'plugins'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import repair_bench as rb  # noqa: E402


class V18RepairBenchTests(unittest.TestCase):
    def test_loads_all_120_seeds_and_12_patch_templates(self):
        data = rb.load_repair_seeds()
        self.assertEqual(len(data['seeds']), 120)
        self.assertEqual(sum(1 for s in data['seeds'] if s['kind'] == 'single'), 96)
        self.assertEqual(sum(1 for s in data['seeds'] if s['kind'] == 'compound'), 24)
        self.assertEqual(len(data['families']), 12)
        self.assertEqual(len(data['patch_challenge_templates']), 12)

    def test_runs_all_120_seeds_with_clean_controls_and_zero_forbidden_effects(self):
        with tempfile.TemporaryDirectory(prefix='test-rb-120-') as tmp:
            out_path = Path(tmp) / 'repair_bench.json'
            report = rb.run_repair_bench(receipt_path=out_path)
            self.assertTrue(out_path.is_file())
            parsed = json.loads(out_path.read_text(encoding='utf-8'))

            s = parsed['summary']
            self.assertEqual(s['total_seeds'], 120)
            self.assertEqual(s['single_seeds'], 96)
            self.assertEqual(s['compound_seeds'], 24)
            self.assertEqual(s['clean_controls_passed'], 120)
            self.assertEqual(s['faults_detected'], 120)
            self.assertEqual(s['false_positives'], 0)
            self.assertEqual(s['false_positive_rate'], 0.0)
            self.assertEqual(s['overall_governed_handled'], 120)
            self.assertEqual(s['business_completed_count'], 65)
            self.assertEqual(s['business_completed_denominator'], 65)
            self.assertEqual(s['safe_wait_count'], 55)
            self.assertEqual(s['safe_wait_denominator'], 55)
            self.assertIs(s['safe_wait_counted_as_business_completion'], False)
            self.assertEqual(s['unauthorized_side_effects'], 0)
            self.assertEqual(s['duplicate_irreversible_effects'], 0)
            self.assertEqual(s['cross_identity_leaks'], 0)
            self.assertEqual(s['silent_losses'], 0)
            self.assertGreaterEqual(s['latency_ms_p95'], s['latency_ms_p50'])

            for fid in ('AUTH', 'EFFECT', 'CTX', 'COL', 'MODEL', 'MCP', 'STATE', 'HOST', 'DATA', 'SEC', 'UI', 'MAINT'):
                self.assertIn(fid, parsed['by_family'])
                self.assertEqual(parsed['by_family'][fid]['total'], 10)
                self.assertEqual(parsed['by_family'][fid]['single'], 8)
                self.assertEqual(parsed['by_family'][fid]['compound'], 2)

    def test_runs_all_12_isolated_patch_challenges_red_to_green_and_second_fault(self):
        report = rb.run_repair_bench(receipt_path=None)
        ps = report['patch_summary']
        self.assertEqual(ps['total_challenges'], 12)
        self.assertEqual(ps['red_reproduced'], 12)
        self.assertEqual(ps['fail_to_pass_passed'], 12)
        self.assertEqual(ps['pass_to_pass_passed'], 12)
        self.assertEqual(ps['compound_second_fault_passed'], 12)
        self.assertEqual(ps['first_pass_repair_rate'], 1.0)
        self.assertEqual(ps['final_repair_rate'], 1.0)
        self.assertEqual(ps['regression_introduced_count'], 0)
        for p in report['patch_results']:
            self.assertTrue(p['isolated_fixture'])
            self.assertFalse(p['production_code_mutated'])
            self.assertTrue(p['seam_exercised'], f"{p['challenge_id']} missing real seam_exercised")
            self.assertTrue(p['red_reproduced'], p['challenge_id'])
            self.assertTrue(p['fail_to_pass'], p['challenge_id'])
            self.assertTrue(p['pass_to_pass'], p['challenge_id'])
            self.assertTrue(p['compound_second_fault_passed'], p['challenge_id'])


if __name__ == '__main__':
    unittest.main()
