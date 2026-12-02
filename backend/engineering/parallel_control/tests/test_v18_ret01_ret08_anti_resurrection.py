"""RET01 Canonical Owners, RET08 Anti-Resurrection CI Guard & 40-Gate Receipt Tests."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / 'core'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import closure_gates as cg  # noqa: E402
from engineering.parallel_control import retirement_guard as rg  # noqa: E402


def _populate_clean_repo(repo: Path, *, include_retired_dirs: bool = False) -> None:
    """Create a minimal clean repository matching RET01/RET08 invariants."""
    for spec in rg.CANONICAL_AUTHORITIES.values():
        mod_path = repo / spec['module']
        mod_path.parent.mkdir(parents=True, exist_ok=True)
        mod_path.write_text('# canonical module\n', encoding='utf-8')
        if spec.get('delegate_module'):
            del_path = repo / spec['delegate_module']
            del_path.parent.mkdir(parents=True, exist_ok=True)
            del_path.write_text('# delegate module\n', encoding='utf-8')

    (repo / 'requirements-convergence.txt').write_text(
        'httpx==0.28.1\nPyYAML==6.0.3\n',
        encoding='utf-8',
    )
    (repo / 'requirements-dev-browser-tests.txt').write_text(
        '# isolated dev-only browser testing dependency\nplaywright==1.64.1\n',
        encoding='utf-8',
    )

    wf = repo / '.github' / 'workflows' / 'vps-run.yml'
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text(
        'name: vps-run\nsteps:\n  - run: python3 tools/public_release/build_vps_deploy_bundle.py --output "$RUNNER_TEMP/src.tgz"\n',
        encoding='utf-8',
    )

    engine = repo / 'adapters' / 'browser_runtime' / 'engine.py'
    engine.write_text(
        'from .wpe_driver import WPEBrowserTransport, WPENativeDriver\n'
        'def _is_production_runtime(): return True\n'
        'class BrowserEngine:\n'
        '    @classmethod\n'
        '    async def launch(cls, engine_family=None, allow_isolated_test_compat=False):\n'
        '        if engine_family == "wpe-webkit":\n'
        '            return WPENativeDriver()\n'
        '        if not allow_isolated_test_compat or _is_production_runtime():\n'
        '            raise RuntimeError("LEGACY_BROWSER_ENGINE_RETIRED")\n',
        encoding='utf-8',
    )

    vm_rt = repo / 'deploy' / 'mimi_cli' / 'mimi_vm_runtime.py'
    vm_rt.parent.mkdir(parents=True, exist_ok=True)
    vm_rt.write_text(
        '_WPE_GUEST_PROBE_SCRIPT = "command -v cog"\n'
        'def _interpret_linux_guest_browser_probe(res):\n'
        '    return {"supported": False, "wpe_ready": False}\n',
        encoding='utf-8',
    )

    daemon = repo / 'deploy' / 'mimi_cli' / 'mimi_maintenance_daemon.py'
    daemon.write_text(
        'DEFAULT_EXCLUDED_CONTEXT_PREFIXES = ("incoming/", "projects/", "materials/", "research/", "docs/history/")\n'
        'def is_excluded(path):\n'
        '    return any(path.startswith(p) for p in DEFAULT_EXCLUDED_CONTEXT_PREFIXES)\n',
        encoding='utf-8',
    )

    # Bounded legitimate exceptions
    (repo / 'docs' / 'history' / 'guidance-20261111').mkdir(parents=True, exist_ok=True)
    (repo / 'docs' / 'history' / 'guidance-20261111' / 'README.md').write_text(
        'historical guidance mentioning playwright and incoming/\n',
        encoding='utf-8',
    )
    (repo / 'docs' / 'history' / 'retirement-20261129').mkdir(parents=True, exist_ok=True)
    (repo / 'docs' / 'history' / 'retirement-20261129' / 'MANIFEST.json').write_text('{}\n', encoding='utf-8')
    (repo / 'evals' / 'jeon_eval').mkdir(parents=True, exist_ok=True)
    (repo / 'evals' / 'jeon_eval' / 'README.md').write_text('eval fixture\n', encoding='utf-8')
    (repo / 'NOTICE').write_text('Third-party notices including Playwright / Chromium license text.\n', encoding='utf-8')

    if include_retired_dirs:
        (repo / 'incoming' / 'mimi-product').mkdir(parents=True, exist_ok=True)
        (repo / 'incoming' / 'mimi-product' / 'old.py').write_text('x = 1\n', encoding='utf-8')


def _make_18_field_receipt(
    gate_id: str,
    *,
    candidate_sha: str,
    status: str = 'PASS',
    evidence_level: str = 'CONTROLLED_PASS',
    overrides: dict | None = None,
) -> dict:
    rec = {
        'requirement_ref': f'FULL_CLOSURE:{gate_id}',
        'requirement_revision': '2026-11-29/v18-full-closure-static-gate-extension/1',
        'gate_id': gate_id,
        'case_id': f'V18-{gate_id}-TEST',
        'candidate_sha': candidate_sha,
        'artifact_identity': f'assisthub-vnext18:{gate_id}:{candidate_sha[:8]}',
        'environment': 'host:darwin-arm64',
        'attempt_id': f'attempt-{gate_id}-1',
        'expected': {'exit_code': 0},
        'actual': {'exit_code': 0 if status == 'PASS' else 1, 'status': status},
        'oracle_identity': 'verifier:independent-closure-runner:t01-t04',
        'oracle_version': 'v18-closure-runner/1',
        'evidence_level': evidence_level,
        'evidence_refs': [f'evidence://{gate_id}/1'],
        'execution_observation': {
            'executed': True,
            'executed_assertions': 3,
            'passed': 3 if status == 'PASS' else 0,
            'failed': 0 if status == 'PASS' else 1,
            'errors': 0,
            'skipped_count': 0,
            'exit_code': 0 if status == 'PASS' else 1,
            'implementer': 'worker:v18-implementation',
            'verifier': 'verifier:independent-closure-runner:t01-t04',
            'oracle_owner': 'verifier:independent-closure-runner:t01-t04',
            'verifier_isolated': True,
            'product_entry_connected': True,
            'surviving_mutants': [],
        },
        'status': status,
        'reproducibility': {'deterministic': True},
        'downstream_impact': {'blocks_promotion': status != 'PASS'},
    }
    if overrides:
        rec.update(overrides)
    return rec


class RetirementGuardRet01Ret08Tests(unittest.TestCase):
    def test_live_repo_passes_when_retired_dirs_allowed(self):
        verdict = rg.audit_retirement_invariants(ROOT, require_retired_dirs_removed=False)
        self.assertTrue(verdict['ok'], f'unexpected violations on live repo: {verdict["violations"]}')
        self.assertEqual(verdict['checks']['canonical_authorities']['count'], 10)
        self.assertTrue(verdict['bounded_exceptions_respected'])

    def test_clean_repo_passes_pre_and_post_deletion_and_cli_strict(self):
        with tempfile.TemporaryDirectory(prefix='ret08-clean-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=True)
            # Passes before incoming/ finishes deleting when require_retired_dirs_removed=False
            pre_verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=False)
            self.assertTrue(pre_verdict['ok'], pre_verdict['violations'])

        with tempfile.TemporaryDirectory(prefix='ret08-strict-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            strict_verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertTrue(strict_verdict['ok'], strict_verdict['violations'])
            rc = rg.main(['--repo-root', str(repo), '--strict'])
            self.assertEqual(rc, 0)

    def test_counterexample_a_resurrected_incoming_file_fails(self):
        with tempfile.TemporaryDirectory(prefix='ret08-a-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            (repo / 'incoming' / 'mimi-product').mkdir(parents=True, exist_ok=True)
            (repo / 'incoming' / 'mimi-product' / 'resurrected.py').write_text('x = 1\n', encoding='utf-8')
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(verdict['ok'])
            self.assertIn('RETIRED_TREE_ACTIVE:incoming', verdict['violations'])
            self.assertEqual(rg.main(['--repo-root', str(repo), '--strict']), 1)

    def test_counterexample_b_playwright_reintroduced_in_prod_requirements_fails(self):
        with tempfile.TemporaryDirectory(prefix='ret08-b-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            (repo / 'requirements-convergence.txt').write_text(
                'httpx==0.28.1\nplaywright==1.64.1\n',
                encoding='utf-8',
            )
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(verdict['ok'])
            self.assertIn('PLAYWRIGHT_IN_PRODUCTION_REQUIREMENTS:requirements-convergence.txt', verdict['violations'])

    def test_counterexample_c_git_archive_head_reintroduced_in_vps_run_fails(self):
        with tempfile.TemporaryDirectory(prefix='ret08-c-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            (repo / '.github' / 'workflows' / 'vps-run.yml').write_text(
                'name: vps-run\nsteps:\n  - run: git archive --format=tar.gz -o "$RUNNER_TEMP/src.tgz" HEAD\n',
                encoding='utf-8',
            )
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(verdict['ok'])
            self.assertIn('LEGACY_GIT_ARCHIVE_HEAD_IN_VPS_WORKFLOW:.github/workflows/vps-run.yml', verdict['violations'])
            self.assertIn('MISSING_VPS_DEPLOY_BUNDLE_CALL:.github/workflows/vps-run.yml', verdict['violations'])

    def test_counterexample_d_legacy_egolite_chromium_fallback_reintroduced_fails(self):
        with tempfile.TemporaryDirectory(prefix='ret08-d1-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            (repo / 'adapters' / 'browser_runtime' / 'engine.py').write_text(
                'from .wpe_driver import WPENativeDriver\n'
                'from playwright.async_api import async_playwright\n'
                'class BrowserEngine:\n'
                '    @classmethod\n'
                '    async def launch(cls):\n'
                '        p = await async_playwright().start()\n'
                '        return await p.chromium.launch()\n',
                encoding='utf-8',
            )
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(verdict['ok'])
            self.assertTrue(any('LEGACY_BROWSER_FALLBACK_IN_ENGINE' in v for v in verdict['violations']))

        with tempfile.TemporaryDirectory(prefix='ret08-d2-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            (repo / 'deploy' / 'mimi_cli' / 'mimi_vm_runtime.py').write_text(
                'def probe(exec_fn):\n'
                '    exec_fn("command -v google-chrome || command -v firefox")\n'
                '    return {"engine_family": "wpe-webkit" if is_wpe else ("chromium" if ok else None)}\n',
                encoding='utf-8',
            )
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(verdict['ok'])
            self.assertTrue(any('LEGACY_BROWSER_READY_PROBE_IN_VM_RUNTIME' in v for v in verdict['violations']))

    def test_counterexample_e_missing_canonical_owner_fails(self):
        with tempfile.TemporaryDirectory(prefix='ret08-e-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            (repo / 'tools' / 'public_release' / 'build_vps_deploy_bundle.py').unlink()
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(verdict['ok'])
            self.assertIn(
                'MISSING_CANONICAL_OWNER:vps_deploy_bundle:tools/public_release/build_vps_deploy_bundle.py',
                verdict['violations'],
            )

    def test_counterexample_f_bounded_legitimate_exceptions_pass(self):
        with tempfile.TemporaryDirectory(prefix='ret08-f-') as tmp:
            repo = Path(tmp)
            _populate_clean_repo(repo, include_retired_dirs=False)
            # Even with playwright / legacy references inside bounded exceptions, guard must PASS
            (repo / 'requirements-dev-browser-tests.txt').write_text('playwright==1.64.1\n', encoding='utf-8')
            (repo / 'NOTICE').write_text('Chromium and Playwright third-party notice\n', encoding='utf-8')
            (repo / 'docs' / 'history' / 'guidance-20261111' / 'note.md').write_text(
                'git archive HEAD\nincoming/mimi-product\n',
                encoding='utf-8',
            )
            verdict = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertTrue(verdict['ok'], verdict['violations'])
            self.assertIn('requirements-dev-browser-tests.txt', verdict['bounded_exceptions'])
            self.assertIn('NOTICE', verdict['bounded_exceptions'])
            self.assertIn('docs/history/guidance-20261111/', verdict['bounded_exceptions'])


class SixtyNineGateDiskReceiptsTests(unittest.TestCase):
    def test_closure_gates_scans_all_69_gates_and_never_inflates_wait_or_missing_archive(self):
        inventory = cg.load_gate_inventory()
        gate_ids = [g['id'] for g in inventory['gates']]
        self.assertEqual(len(gate_ids), 69)

        sha = 'a' * 40
        with tempfile.TemporaryDirectory(prefix='cg-69gates-') as tmp:
            rdir = Path(tmp) / 'receipts'
            gdir = rdir / 'gates'
            gdir.mkdir(parents=True, exist_ok=True)

            # Legacy top-level summaries that must NOT override gates/*.json and never inflate
            (rdir / 'v18_next_stage_reliability_bench.json').write_text(json.dumps({
                'repo_head': sha,
                'historical_recovery_audit': {'external_bundles': [{'bundle_id': 'historical_1600_non_blind', 'status': 'MISSING_ARCHIVE'}]},
            }), encoding='utf-8')
            (rdir / 'v18_next_stage_cdp_ui.json').write_text(json.dumps({'status': 'PASS', 'repo_head': sha}), encoding='utf-8')

            wait_host_gates = {'RC08', 'UX08', 'A04'}
            unverified_gates = {'RC06'}
            wait_provider_gates = {'A03'}
            wait_commercial_gates = {'BZ11', 'BZ15'}
            wait_referral_gates = {'BZ05'}
            partial_gates = {'L04'}
            missing_gates = {'REL03'}
            fail_gates = {'REL02'}

            for gid in gate_ids:
                if gid in wait_host_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='WAIT_HOST', evidence_level='HOST_PROBE')
                elif gid in unverified_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='UNVERIFIED', evidence_level='HOST_PROBE')
                elif gid in wait_provider_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='WAIT_PROVIDER', evidence_level='PROVIDER_PROBE')
                elif gid in wait_commercial_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='WAIT_COMMERCIAL', evidence_level='COMMERCIAL_PROBE')
                elif gid in wait_referral_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='WAIT_REFERRAL', evidence_level='REFERRAL_PROBE')
                elif gid in partial_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='PARTIAL_OBSERVED', evidence_level='PARTIAL_SOAK_PROBE')
                elif gid in missing_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='MISSING_ARCHIVE', evidence_level='ARCHIVE_AUDIT')
                elif gid in fail_gates:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='FAIL', evidence_level='HARNESS_AUDIT')
                else:
                    rec = _make_18_field_receipt(gid, candidate_sha=sha, status='PASS', evidence_level='CONTROLLED_PASS')
                (gdir / f'{gid}.json').write_text(json.dumps(rec), encoding='utf-8')

            report = cg._evaluate_legacy_disk_receipts(receipt_dir=rdir, candidate_sha=sha, inventory=inventory)
            self.assertEqual(report['total_gates'], 69)
            self.assertFalse(report['promotion_ok'])
            for gid in wait_host_gates:
                self.assertEqual(report['per_gate'][gid]['status'], 'WAIT_HOST')
            self.assertEqual(report['per_gate']['RC06']['status'], 'UNVERIFIED')
            self.assertEqual(report['per_gate']['A03']['status'], 'WAIT_PROVIDER')
            self.assertEqual(report['per_gate']['BZ11']['status'], 'WAIT_COMMERCIAL')
            self.assertEqual(report['per_gate']['BZ15']['status'], 'WAIT_COMMERCIAL')
            self.assertEqual(report['per_gate']['BZ05']['status'], 'WAIT_REFERRAL')
            self.assertEqual(report['per_gate']['L04']['status'], 'PARTIAL_OBSERVED')
            self.assertEqual(report['per_gate']['REL03']['status'], 'MISSING_ARCHIVE')
            self.assertEqual(report['per_gate']['REL02']['status'], 'FAIL')
            # UX06 18-field receipt in gates/UX06.json must be preferred over legacy summary
            self.assertEqual(report['per_gate']['UX06']['status'], 'PASS')
            self.assertEqual(report['per_gate']['UX06']['source_receipt'], 'gates/UX06.json')

            # Corrupt/incomplete 18-field PASS receipt must fail closed
            bad_ac01 = _make_18_field_receipt('AC01', candidate_sha=sha, status='PASS')
            del bad_ac01['oracle_identity']
            (gdir / 'AC01.json').write_text(json.dumps(bad_ac01), encoding='utf-8')
            report2 = cg._evaluate_legacy_disk_receipts(receipt_dir=rdir, candidate_sha=sha, inventory=inventory)
            self.assertEqual(report2['per_gate']['AC01']['status'], 'FAIL')
            self.assertNotEqual(report2['per_gate']['AC01']['status'], 'PASS')

            # When all 69 gates have valid 18-field PASS receipts, promotion_ok becomes True
            for gid in gate_ids:
                (gdir / f'{gid}.json').write_text(
                    json.dumps(_make_18_field_receipt(gid, candidate_sha=sha, status='PASS')),
                    encoding='utf-8',
                )
            report_all_pass = cg._evaluate_legacy_disk_receipts(receipt_dir=rdir, candidate_sha=sha, inventory=inventory)
            self.assertTrue(report_all_pass['promotion_ok'])
            self.assertEqual(report_all_pass['status_counts'], {'PASS': 69})


class C01FrontendEvidenceGuardTests(unittest.TestCase):
    def test_retired_frontend_evidence_resurrection_and_budget_are_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _populate_clean_repo(repo)
            clean = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertTrue(clean['checks']['frontend_evidence_hygiene']['ok'])

            # Resurrecting a retired evidence directory must fail strictly
            resurrected = repo / 'frontend' / 'tests' / 'features' / 'gu_renderer' / 'evidence' / 'shot.png'
            resurrected.parent.mkdir(parents=True, exist_ok=True)
            resurrected.write_bytes(b'png-bytes')
            bad = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(bad['ok'])
            self.assertIn(
                'RETIRED_EVIDENCE_DIR_RESURRECTED:frontend/tests/features/gu_renderer/evidence',
                bad['violations'],
            )
            resurrected.unlink()

            # Undeclared new evidence directory must also be caught
            extra = repo / 'frontend' / 'tests' / 'features' / 'new_feature' / 'evidence' / 'dump.png'
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_bytes(b'dump')
            bad_new = rg.audit_retirement_invariants(repo, require_retired_dirs_removed=True)
            self.assertFalse(bad_new['ok'])
            self.assertIn(
                'UNDECLARED_FRONTEND_EVIDENCE_DIR:frontend/tests/features/new_feature/evidence',
                bad_new['violations'],
            )


FortyGateDiskReceiptsTests = SixtyNineGateDiskReceiptsTests


if __name__ == '__main__':
    unittest.main()
