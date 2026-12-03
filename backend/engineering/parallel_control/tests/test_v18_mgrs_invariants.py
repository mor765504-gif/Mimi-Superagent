"""V18 MGRS 14-Axiom (G01-G14), 6-Plane, 16-Spec, E0-E3 & Historical Audit tests."""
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

from engineering.parallel_control import mgrs_coverage_matrix as mgrs  # noqa: E402


class V18MgrsInvariantsTests(unittest.TestCase):
    def test_all_14_axioms_6_planes_16_spec_sections_and_e0_e3_pass(self):
        report = mgrs.run_mgrs_coverage_matrix(include_historical_audit=False)
        s = report['summary']
        self.assertEqual(s['axioms_total'], 14)
        self.assertEqual(s['axioms_passed'], 14)
        self.assertEqual(s['subchecks_total'], 56)
        self.assertEqual(s['subchecks_passed'], 56)
        self.assertEqual(s['planes_covered'], 6)
        self.assertEqual(s['spec_sections_mapped'], 16)
        self.assertEqual(s['spec_sections_passed'], 16)
        self.assertEqual(s['e0_e3_total'], 4)
        self.assertEqual(s['e0_e3_passed'], 4)

        for idx in range(1, 15):
            gid = f'G{idx:02d}'
            self.assertIn(gid, report['axioms'])
            checks = report['axioms'][gid]['checks']
            for kind in ('positive', 'negative', 'fault_recovery', 'cross_session'):
                self.assertTrue(checks[kind], f'{gid} failed {kind}')

    def test_historical_recovery_audit_honestly_flags_missing_external_bundles(self):
        audit = mgrs.audit_historical_archives()
        self.assertTrue(audit['present_archives']['research_jeon_eval']['present'])
        self.assertTrue(audit['present_archives']['evals']['present'])
        self.assertTrue(audit['present_archives']['vps_intelligence_eval']['present'])
        bundle_ids = {b['bundle_id']: b['status'] for b in audit['external_bundles']}
        db_audit = audit.get('maintenance_db') or {}
        expected_v17r = (
            'FULL_ARCHIVE_RECOVERED'
            if (
                bool(db_audit.get('present'))
                and str((db_audit.get('metadata') or {}).get('import_mode') or '').upper() == 'FULL_ARCHIVE'
                and int((db_audit.get('counts') or {}).get('evidence_record') or 0) == 771
            )
            else 'MISSING_ARCHIVE'
        )
        self.assertEqual(bundle_ids['V17R-evidence-handoff-20261127.zip'], expected_v17r)
        self.assertEqual(bundle_ids['historical_1600_non_blind'], 'MISSING_ARCHIVE')
        self.assertEqual(bundle_ids['historical_400_blind_and_27_fail_5_unverified'], 'MISSING_ARCHIVE')
        self.assertEqual(bundle_ids['historical_500_mcp_layer_a'], 'MISSING_ARCHIVE')

    def test_generates_combined_next_stage_reliability_receipt(self):
        with tempfile.TemporaryDirectory(prefix='test-mgrs-rec-') as tmp:
            out = Path(tmp) / 'next_stage.json'
            payload = mgrs.generate_next_stage_reliability_receipt(receipt_path=out)
            self.assertTrue(out.is_file())
            parsed = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(parsed['schema'], 'v18-next-stage-reliability-bench/1')
            self.assertEqual(parsed['mgrs_coverage']['summary']['axioms_passed'], 14)
            self.assertEqual(len(parsed['historical_recovery_audit']['external_bundles']), 4)


if __name__ == '__main__':
    unittest.main()
