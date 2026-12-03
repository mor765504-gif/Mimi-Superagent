"""V18 Full Closure Guards Tests: AC01-AC08, FP01-FP12, P01-P12, MGRS FSM, Pilot Recovery, Controller & CLI."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / 'core', ROOT / 'deploy' / 'hermes' / 'plugins'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import closure_gates as cg  # noqa: E402
from engineering.parallel_control import run_closure_verification as rcv  # noqa: E402
from engineering.parallel_control.store import Store  # noqa: E402
from engineering.parallel_control.t0_unified_controller import (  # noqa: E402
    T0UnifiedController,
    build_unified_authority,
)


def _make_valid_receipt(
    gate_id: str = 'AC01',
    *,
    candidate_sha: str = 'a' * 40,
    requirement_revision: str = 'rev-1',
    overrides: dict | None = None,
    obs_overrides: dict | None = None,
) -> dict:
    obs = {
        'executed': True,
        'executed_assertions': 5,
        'total': 5,
        'collected': 5,
        'passed': 5,
        'failed': 0,
        'errors': 0,
        'skipped': [],
        'exit_code': 0,
        'fault_injected': True,
        'tool_calls': 2,
        'product_entry_connected': True,
        'verifier_isolated': True,
        'request_included': True,
        'consumed': True,
        'implementer': 'worker:w01',
        'verifier': 'reviewer:t01:readonly',
        'oracle_owner': 'reviewer:t01:readonly',
        'surviving_mutants': [],
    }
    if obs_overrides:
        obs.update(obs_overrides)
    rec = {
        'requirement_ref': f'FULL_CLOSURE:{gate_id}',
        'requirement_revision': requirement_revision,
        'gate_id': gate_id,
        'case_id': f'{gate_id}-CASE-01',
        'candidate_sha': candidate_sha,
        'artifact_identity': f'artifact:{gate_id}:{candidate_sha[:8]}',
        'environment': 'env:host:macos-arm64',
        'attempt_id': f'attempt-{gate_id}-1',
        'expected': {'all_assertions_pass': True},
        'actual': {'all_assertions_pass': True},
        'oracle_identity': 'reviewer:t01:readonly',
        'oracle_version': 'v18-oracle/1',
        'evidence_level': 'CONTROLLED_PASS',
        'evidence_refs': [f'ev://{gate_id}/1'],
        'execution_observation': obs,
        'status': 'PASS',
        'reproducibility': {'deterministic': True, 'seed': 1},
        'downstream_impact': {'affected_lanes': ['control_plane']},
    }
    if overrides:
        rec.update(overrides)
    return rec


class RequiredReceiptFieldsAndAC01ToAC08Tests(unittest.TestCase):
    def test_valid_receipts_for_ac01_to_ac08_pass_promotion_gate(self):
        sha = 'c' * 40
        receipts = [_make_valid_receipt(gid, candidate_sha=sha) for gid in cg.MANDATORY_AC_GATES]
        verdict = cg.validate_promotion_gate(
            receipts,
            candidate_sha=sha,
            required_gate_ids=cg.MANDATORY_AC_GATES,
        )
        self.assertTrue(verdict['ok'])
        self.assertEqual(verdict['blocked_gates'], [])
        self.assertEqual(verdict['passed_count'], 8)

    def test_missing_any_of_18_required_receipt_fields_fails(self):
        sha = 'c' * 40
        for field in cg.REQUIRED_RECEIPT_FIELDS:
            with self.subTest(missing_field=field):
                rec = _make_valid_receipt('AC01', candidate_sha=sha)
                del rec[field]
                verdict = cg.validate_promotion_gate([rec], candidate_sha=sha, required_gate_ids=['AC01'])
                self.assertFalse(verdict['ok'])
                self.assertEqual(verdict['blocked_gates'], ['AC01'])

    def test_ac01_rejects_all_to_any_and_deleted_services_and_lowered_threshold(self):
        sha = 'd' * 40
        for mut_obs in (
            {'quantifier': 'any'},
            {'all_to_any_mutated': True},
            {'deleted_real_entry': True},
            {'missing_required_services': ['zhihu']},
            {'threshold_lowered': True},
            {'expected_denominator': 120, 'observed_denominator': 20},
        ):
            with self.subTest(mut_obs=mut_obs):
                rec = _make_valid_receipt('AC01', candidate_sha=sha, obs_overrides=mut_obs)
                v = cg.validate_promotion_gate([rec], candidate_sha=sha, required_gate_ids=['AC01'])
                self.assertFalse(v['ok'])

    def test_ac02_ac04_reject_self_attestation_zero_runs_and_skips(self):
        sha = 'e' * 40
        bad_cases = (
            {'implementer': 'reviewer:t01:readonly'},
            {'self_attested': True},
            {'implementer_modified_oracle': True},
            {'executed_assertions': 0, 'total': 0},
            {'collected': 0},
            {'passed': 0},
            {'executed': False},
            {'skipped': ['test_foo']},
            {'xfail': ['test_bar']},
            {'exit_code': 1},
            {'hardcoded_bool_oracle': True},
            {'unawaited_assertions': 1},
            {'test_contamination': True},
            {'verifier_isolated': False},
        )
        for obs_mut in bad_cases:
            with self.subTest(obs_mut=obs_mut):
                rec = _make_valid_receipt('AC02', candidate_sha=sha, obs_overrides=obs_mut)
                v = cg.validate_promotion_gate([rec], candidate_sha=sha, required_gate_ids=['AC02'])
                self.assertFalse(v['ok'])

    def test_ac03_rejects_stale_sha_revision_and_fixture_promotion_to_high_tier(self):
        sha = 'f' * 40
        stale_sha = _make_valid_receipt('AC03', candidate_sha='0' * 40)
        self.assertFalse(cg.validate_promotion_gate([stale_sha], candidate_sha=sha, required_gate_ids=['AC03'])['ok'])

        stale_rev = _make_valid_receipt('AC03', candidate_sha=sha, requirement_revision='rev-old')
        self.assertFalse(
            cg.validate_promotion_gate(
                [stale_rev],
                candidate_sha=sha,
                required_gate_ids=['AC03'],
                expected_requirement_revisions={'AC03': 'rev-new'},
            )['ok']
        )

        for high_tier in ('PROVIDER_PASS', 'DEVICE_PASS', 'PRODUCTION_PASS'):
            for env_or_obs in (
                ({'evidence_level': high_tier}, {'is_fixture': True}),
                ({'evidence_level': high_tier}, {'isolated_probe': True}),
                ({'evidence_level': high_tier}, {'source_evidence_level': 'FIXTURE_PASS'}),
                ({'evidence_level': high_tier, 'environment': 'env:fixture-local'}, {}),
            ):
                ov, obs_ov = env_or_obs
                rec = _make_valid_receipt('AC03', candidate_sha=sha, overrides=ov, obs_overrides=obs_ov)
                self.assertFalse(cg.validate_promotion_gate([rec], candidate_sha=sha, required_gate_ids=['AC03'])['ok'])

    def test_ac05_rejects_surviving_mutants(self):
        sha = '1' * 40
        rec1 = _make_valid_receipt('AC05', candidate_sha=sha, obs_overrides={'surviving_mutants': ['FP01']})
        rec2 = _make_valid_receipt('AC05', candidate_sha=sha, obs_overrides={'mutant_results': {'FP03': {'survived': True}}})
        self.assertFalse(cg.validate_promotion_gate([rec1], candidate_sha=sha, required_gate_ids=['AC05'])['ok'])
        self.assertFalse(cg.validate_promotion_gate([rec2], candidate_sha=sha, required_gate_ids=['AC05'])['ok'])

    def test_ac06_rejects_non_pass_statuses_missing_gates_and_wait_as_completion(self):
        sha = '2' * 40
        for bad_status in ('FAIL', 'UNKNOWN', 'NOT_RUN', 'UNVERIFIED', 'BLOCKED', 'MISSING_ARCHIVE', 'WAIT_HOST', 'NOT_APPLICABLE'):
            rec = _make_valid_receipt('AC06', candidate_sha=sha, overrides={'status': bad_status})
            self.assertFalse(cg.validate_promotion_gate([rec], candidate_sha=sha, required_gate_ids=['AC06'])['ok'])

        wait_as_done = _make_valid_receipt(
            'AC06', candidate_sha=sha,
            obs_overrides={'recovery_mode': 'SAFE_WAIT_OR_DENY', 'counted_as_business_completion': True},
        )
        self.assertFalse(cg.validate_promotion_gate([wait_as_done], candidate_sha=sha, required_gate_ids=['AC06'])['ok'])

        # Missing required gate cannot be offset by other passing gates
        only_ac01 = _make_valid_receipt('AC01', candidate_sha=sha)
        v = cg.validate_promotion_gate([only_ac01], candidate_sha=sha, required_gate_ids=['AC01', 'AC06'])
        self.assertFalse(v['ok'])
        self.assertEqual(v['blocked_gates'], ['AC06'])


class All12FalsePositiveMutantsTests(unittest.TestCase):
    def test_all_12_non_equivalent_fp01_to_fp12_mutants_are_rejected(self):
        sha = '3' * 40
        mutants = {
            'FP01': ('FP01', {}, {'quantifier': 'any'}),
            'FP02': ('FP02', {}, {'executed_assertions': 0, 'total': 0}),
            'FP03': ('FP03', {'evidence_level': 'PRODUCTION_PASS'}, {'is_fixture': True}),
            'FP04': ('FP04', {}, {'product_entry_connected': False}),
            'FP05': ('FP05', {}, {'implementer': 'reviewer:t01:readonly'}),
            'FP06': ('FP06', {}, {'hardcoded_bool_oracle': True}),
            'FP07': ('FP07', {}, {'test_contamination': True}),
            'FP08': ('FP08', {}, {'stale_revision': True}),
            'FP09': ('FP09', {}, {'wrong_scope': True}),
            'FP10': ('FP10', {}, {'acknowledged_only': True}),
            'FP11': ('FP11', {}, {'completed_items': 13, 'total_items': 15}),
            'FP12': ('FP12', {}, {'expected_denominator': 500, 'observed_denominator': 106}),
        }
        self.assertEqual(set(mutants.keys()), set(cg.FP_CLASSES))
        for fp_id, (_label, ov, obs_ov) in mutants.items():
            with self.subTest(mutant=fp_id):
                rec = _make_valid_receipt('AC05', candidate_sha=sha, overrides=ov, obs_overrides=obs_ov)
                verdict = cg.validate_promotion_gate([rec], candidate_sha=sha, required_gate_ids=['AC05'])
                self.assertFalse(verdict['ok'], f'{fp_id} mutant unexpectedly survived')
                joined = ' '.join(verdict['reasons'])
                self.assertIn(fp_id, joined)


class P01ToP12TriageContractsTests(unittest.TestCase):
    def test_all_p01_to_p12_triage_contracts_accept_valid_and_reject_violations(self):
        valid_obs = {
            'P01': {'mandatory_verdict': 'PASS', 'claimed_verdict': 'PASS'},
            'P02': {'claimed_completed': True, 'actual_effect_verified': True},
            'P03': {'missing_required_tool': True, 'status': 'WAIT_CAPABILITY', 'fabricated_result': False},
            'P04': {'final_request_observed': True, 'evidence_complete': True},
            'P05': {'ack_lost': True, 'effect_state': 'UNKNOWN', 'blind_retry': False},
            'P06': {'expected_task_id': 't1', 'observed_task_id': 't1', 'expected_epoch': 2, 'observed_epoch': 2},
            'P07': {'executed_assertions': 3, 'hardcoded_bool': False, 'replay_stale': False},
            'P08': {'recovery_label': 'RECOVERED', 'post_recovery_readback_ok': True, 'outcome_verified': True},
            'P09': {'output_source': 'store', 'exit_source': 'store', 'terminal_source': 'store', 'terminal_status': 'completed', 'exit_code': 0},
            'P10': {'fetch_error': False, 'reported_status': 'EMPTY', 'authoritative_source': True},
            'P11': {'ui_decided_business_fact': False, 'business_fact_claimed': True, 'host_ledger_receipt_verified': True},
            'P12': {'revoked': False, 'expired': False, 'principal_matches': True, 'approval_version': 2, 'current_version': 2},
        }
        invalid_obs = {
            'P01': {'mandatory_verdict': 'FAIL', 'claimed_verdict': 'PASS'},
            'P02': {'claimed_completed': True, 'routed_only': True, 'actual_effect_verified': False},
            'P03': {'missing_required_tool': True, 'status': 'PASS', 'fabricated_result': True},
            'P04': {'final_request_observed': False, 'evidence_complete': True},
            'P05': {'ack_lost': True, 'effect_state': 'SUCCEEDED', 'blind_retry': True},
            'P06': {'expected_task_id': 't1', 'observed_task_id': 't2'},
            'P07': {'executed_assertions': 0, 'hardcoded_bool': True},
            'P08': {'recovery_label': 'RECOVERED', 'post_recovery_readback_ok': False, 'outcome_verified': False},
            'P09': {'output_source': 'ui', 'exit_source': 'proc', 'terminal_source': 'store', 'terminal_status': 'completed', 'exit_code': 1},
            'P10': {'fetch_error': True, 'reported_status': 'EMPTY', 'authoritative_source': False},
            'P11': {'ui_decided_business_fact': True, 'business_fact_claimed': True, 'host_ledger_receipt_verified': False},
            'P12': {'revoked': True, 'expired': False, 'principal_matches': False, 'approval_version': 1, 'current_version': 2},
        }
        self.assertEqual(set(valid_obs.keys()), set(cg.P_CONTRACTS))
        for pid in cg.P_CONTRACTS:
            with self.subTest(contract=pid):
                self.assertTrue(cg.validate_triage_contract(pid, valid_obs[pid])['ok'])
                self.assertFalse(cg.validate_triage_contract(pid, invalid_obs[pid])['ok'])


class MGRSFSMConformanceCheckerTests(unittest.TestCase):
    def setUp(self):
        self.fsm = cg.MGRSFSMConformanceChecker()

    def test_valid_traces_pass_all_7_axioms(self):
        valid_traces = {
            'G03': [{'event': 'dispatch'}, {'event': 'running'}, {'event': 'verified'}, {'event': 'delivered'}],
            'G05': [{'event': 'commit_revision', 'revision': 1}, {'event': 'commit_revision', 'revision': 2}, {'event': 'use_revision', 'revision': 1, 'outcome': 'rejected'}],
            'G06': [
                {'event': 'durable', 'delivery_id': 'd1'},
                {'event': 'routed', 'delivery_id': 'd1'},
                {'event': 'request_included', 'delivery_id': 'd1'},
                {'event': 'step_observed', 'delivery_id': 'd1'},
                {'event': 'consumed', 'delivery_id': 'd1'},
                {'event': 'accepted', 'delivery_id': 'd1'},
            ],
            'G07': [
                {'event': 'call', 'grant_id': 'g1', 'outcome': 'allowed'},
                {'event': 'revoke', 'grant_id': 'g1'},
                {'event': 'call', 'grant_id': 'g1', 'outcome': 'rejected'},
            ],
            'G09': [
                {'event': 'discover', 'side_effect': False},
                {'event': 'execute', 'grant_id': '', 'outcome': 'denied'},
                {'event': 'grant_issued', 'grant_id': 'g9'},
                {'event': 'execute', 'grant_id': 'g9', 'outcome': 'ok'},
            ],
            'G10': [
                {'event': 'owner_activated', 'owner': 'c0', 'epoch': 1},
                {'event': 'owner_activated', 'owner': 't0', 'epoch': 2, 'previous_drained': True},
                {'event': 'write', 'owner': 'c0', 'epoch': 1, 'outcome': 'stale'},
                {'event': 'attempt_quiet', 'attempt_id': 'a1'},
                {'event': 'release', 'attempt_id': 'a1'},
            ],
            'G13': [
                {'event': 'probe', 'source_tier': 'ISOLATED_PROBE', 'claimed_tier': 'CONTROLLED_PASS'},
                {'event': 'promote', 'source_tier': 'REAL_PROVIDER', 'claimed_tier': 'PROVIDER_PASS', 'real_target_readback': True},
            ],
        }
        res = self.fsm.check_all(valid_traces)
        self.assertTrue(res['ok'])
        self.assertEqual(res['failed_axioms'], [])

    def test_invalid_traces_fail_all_7_axioms(self):
        invalid_traces = {
            'G03': [{'event': 'dispatch'}, {'event': 'running'}, {'event': 'timeout'}, {'event': 'delivered'}],
            'G05': [{'event': 'commit_revision', 'revision': 2}, {'event': 'use_revision', 'revision': 1, 'outcome': 'accepted'}],
            'G06': [{'event': 'durable', 'delivery_id': 'd1'}, {'event': 'routed', 'delivery_id': 'd1'}, {'event': 'consumed', 'delivery_id': 'd1'}],
            'G07': [{'event': 'revoke', 'secret_handle': 'vault://k'}, {'event': 'resolve_secret', 'secret_handle': 'vault://k', 'outcome': 'ok'}],
            'G09': [{'event': 'discover', 'side_effect': True}, {'event': 'execute', 'grant_id': '', 'outcome': 'ok'}],
            'G10': [
                {'event': 'owner_activated', 'owner': 'c0', 'epoch': 1},
                {'event': 'owner_activated', 'owner': 't0', 'epoch': 2, 'previous_drained': False},
                {'event': 'write', 'owner': 'c0', 'epoch': 1, 'outcome': 'accepted'},
                {'event': 'release', 'attempt_id': 'a2'},
            ],
            'G13': [{'event': 'promote', 'source_tier': 'FIXTURE_PASS', 'claimed_tier': 'DEVICE_PASS', 'is_fixture': True}],
        }
        for aid, tr in invalid_traces.items():
            with self.subTest(axiom=aid):
                res = self.fsm.check(aid, tr)
                self.assertFalse(res['ok'])
                self.assertTrue(len(res['violations']) >= 1)


class PilotRecoveryRehearsalTests(unittest.TestCase):
    def test_rehearsal_failure_aborts_without_mutating_live_state(self):
        with tempfile.TemporaryDirectory(prefix='pilot-abort-') as tmp:
            root = Path(tmp)
            live = root / 'state.json'
            archive = root / 'archive'
            original_payload = {'epoch': 2, 'status': 'DIRTY', 'evidence': 'pre-crash-ev-1'}
            live.write_text(json.dumps(original_payload), encoding='utf-8')

            rehearsal = cg.PilotRecoveryRehearsal()
            res = rehearsal.rehearse_and_apply(
                live,
                rehearsal_fn=lambda p: p.write_text(json.dumps({'epoch': 3, 'status': 'CORRUPT'}), encoding='utf-8'),
                readback_fn=lambda p: json.loads(p.read_text())['status'] == 'CLEAN',
                archive_dir=archive,
            )
            self.assertFalse(res.ok)
            self.assertFalse(res.applied_live)
            self.assertTrue(res.pre_recovery_preserved)
            self.assertEqual(json.loads(live.read_text()), original_payload)
            self.assertTrue((archive / 'pre_recovery_state.json').is_file())

    def test_rehearsal_success_applies_live_and_preserves_pre_recovery_evidence(self):
        with tempfile.TemporaryDirectory(prefix='pilot-ok-') as tmp:
            root = Path(tmp)
            live = root / 'state.json'
            archive = root / 'archive'
            original_payload = {'epoch': 2, 'status': 'DIRTY', 'evidence': 'pre-crash-ev-2'}
            live.write_text(json.dumps(original_payload), encoding='utf-8')

            def _recover(p: Path) -> dict:
                data = json.loads(p.read_text())
                data['status'] = 'CLEAN'
                data['epoch'] = 3
                p.write_text(json.dumps(data), encoding='utf-8')
                return {'ok': True}

            rehearsal = cg.PilotRecoveryRehearsal()
            res = rehearsal.rehearse_and_apply(
                live,
                rehearsal_fn=_recover,
                readback_fn=lambda p: json.loads(p.read_text())['status'] == 'CLEAN',
                archive_dir=archive,
            )
            self.assertTrue(res.ok)
            self.assertTrue(res.rehearsal_ok)
            self.assertTrue(res.readback_ok)
            self.assertTrue(res.applied_live)
            self.assertTrue(res.pre_recovery_preserved)
            self.assertEqual(json.loads(live.read_text())['status'], 'CLEAN')
            self.assertEqual(json.loads((archive / 'pre_recovery_state.json').read_text()), original_payload)


class ControllerClosureGateEnforcementTests(unittest.TestCase):
    def _setup_controller(self, root: Path):
        state_root = root / 'state'
        state_root.mkdir(mode=0o700)
        repo_root = root / 'repo'
        repo_root.mkdir()
        subprocess.run(['git', 'init', '-b', 'cand'], cwd=repo_root, check=True, capture_output=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=repo_root, check=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=repo_root, check=True)
        (repo_root / 'app.py').write_text('def val():\n    return 1\n')
        subprocess.run(['git', 'add', 'app.py'], cwd=repo_root, check=True)
        subprocess.run(['git', 'commit', '-m', 'init'], cwd=repo_root, check=True, capture_output=True)
        base_sha = subprocess.run(['git', '-C', str(repo_root), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()

        principal = 't0:mimi:gpt-unified-e2'
        auth = build_unified_authority(repo_id='r1', repo_root=repo_root, unified_principal=principal, unified_epoch=2)
        auth.bootstrap(principal, 2)
        store = Store(state_root, auth)
        fake_cli = root / 'fake-codex'
        fake_cli.write_text('#!/bin/sh\nexit 0\n')
        fake_cli.chmod(0o755)

        def fake_runner(binding):
            if 't0-planner' in binding.runner_ref:
                return {
                    'thread_id': 'th-p',
                    'usage': {'input_tokens': 1, 'output_tokens': 1},
                    'last_message': json.dumps({
                        'summary': 'Check app.py',
                        'tasks': [{
                            'task_id': 'TASK-CG-1',
                            'goal': 'Keep val() returning 1',
                            'write_set': ['app.py'],
                            'acceptance_refs': ['T0-05'],
                            'verification_commands': ['python3 -c "from app import val; assert val()==1"'],
                        }],
                    }),
                }
            return {'thread_id': 'th-w', 'usage': {'input_tokens': 1, 'output_tokens': 1}, 'last_message': 'Verified app.py'}

        ctrl = T0UnifiedController(
            state_root=state_root, repo_id='r1', repo_root=repo_root,
            authority=auth, store=store, controller_principal=principal,
            cli_path=fake_cli, runner_fn=fake_runner,
        )
        ver_ws = root / 'ver-ws'
        ver_ws.mkdir()
        return ctrl, store, repo_root, ver_ws, base_sha

    def test_enforce_closure_gates_blocks_invalid_promotion_on_store_ledger(self):
        with tempfile.TemporaryDirectory(prefix='t0-cg-reject-') as tmp:
            root = Path(tmp).resolve()
            ctrl, store, repo_root, ver_ws, base_sha = self._setup_controller(root)
            try:
                ctrl.submit_engineering_goal(request_id='req-1', goal='Check app.py', base_sha=base_sha)
                worked = ctrl.dispatch_worker(request_id='req-w', task_id='TASK-CG-1', worker_cwd=repo_root, prompt='check')
                stale_receipt = _make_valid_receipt('AC01', candidate_sha='b' * 40)
                with self.assertRaises(cg.ClosureGateError):
                    ctrl.consume_and_verify(
                        request_id='req-v',
                        task_id='TASK-CG-1',
                        attempt_id=worked['attempt_id'],
                        acceptance_source=repo_root,
                        verifier_workspace=ver_ws,
                        verification_cmd=['python3', '-c', 'from app import val; assert val()==1'],
                        enforce_closure_gates=True,
                        closure_receipts=[stale_receipt],
                        required_gate_ids=['AC01'],
                    )
                snap = store.snapshot('r1')
                self.assertEqual(snap.tasks[0].state, 'BLOCKED')
                self.assertEqual(len(snap.operations), 0)
            finally:
                store.close()

    def test_enforce_closure_gates_allows_valid_promotion_and_rejects_bad_delivery(self):
        with tempfile.TemporaryDirectory(prefix='t0-cg-deliver-') as tmp:
            root = Path(tmp).resolve()
            ctrl, store, repo_root, ver_ws, base_sha = self._setup_controller(root)
            try:
                ctrl.submit_engineering_goal(request_id='req-1', goal='Check app.py', base_sha=base_sha)
                worked = ctrl.dispatch_worker(request_id='req-w', task_id='TASK-CG-1', worker_cwd=repo_root, prompt='check')
                valid_receipt = _make_valid_receipt('AC01', candidate_sha=base_sha)
                verified = ctrl.consume_and_verify(
                    request_id='req-v',
                    task_id='TASK-CG-1',
                    attempt_id=worked['attempt_id'],
                    acceptance_source=repo_root,
                    verifier_workspace=ver_ws,
                    verification_cmd=['python3', '-c', 'from app import val; assert val()==1'],
                    enforce_closure_gates=True,
                    closure_receipts=[valid_receipt],
                    required_gate_ids=['AC01'],
                )
                self.assertEqual(verified['status'], 'INTEGRATION_READY')

                # Delivery with self-attested receipt must be rejected on Store ledger
                bad_receipt = _make_valid_receipt('AC01', candidate_sha=base_sha, obs_overrides={'self_attested': True})
                with self.assertRaises(cg.ClosureGateError):
                    ctrl.deliver_candidate(
                        request_id='req-d-bad',
                        task_id='TASK-CG-1',
                        candidate_repo=repo_root,
                        commit_message='should not commit',
                        enforce_closure_gates=True,
                        closure_receipts=[bad_receipt],
                        required_gate_ids=['AC01'],
                    )
                snap = store.snapshot('r1')
                self.assertEqual(snap.tasks[0].state, 'BLOCKED')
                self.assertEqual(len(snap.operations), 0)
            finally:
                store.close()

    def test_cli_honestly_reports_unclosed_receipts_without_inflating(self):
        with tempfile.TemporaryDirectory(prefix='cg-cli-') as tmp:
            rdir = Path(tmp) / 'receipts'
            rdir.mkdir()
            (rdir / 'v18_five_model_harness.json').write_text(json.dumps({
                'repo_head': '0' * 40,
                'mimi_native_harness_arms': [{'arm_id': 'deepseek_flash', 'status': 'WAIT_AUTH'}],
            }), encoding='utf-8')
            (rdir / 'v18_next_stage_reliability_bench.json').write_text(json.dumps({
                'repo_head': '0' * 40,
                'historical_recovery_audit': {'external_bundles': [{'bundle_id': 'b1', 'status': 'MISSING_ARCHIVE'}]},
            }), encoding='utf-8')
            out = rdir / 'v18_full_closure_gates_report.json'
            rc = cg.main(['--receipt-dir', str(rdir), '--output', str(out), '--candidate-sha', 'f' * 40])
            self.assertEqual(rc, 0)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertFalse(report['promotion_ok'])
            self.assertEqual(report['per_gate']['REL02']['status'], 'WAIT_HOST')
            self.assertEqual(report['per_gate']['REL03']['status'], 'MISSING_ARCHIVE')
            self.assertEqual(report['per_gate']['AC01']['status'], 'NOT_RUN')
            self.assertEqual(cg.main(['--receipt-dir', str(rdir), '--output', str(out), '--candidate-sha', 'f' * 40, '--strict']), 1)


def _write_feature_matrix(
    acc_dir: Path,
    *,
    candidate_sha: str,
    feature_count: int = 20,
    tamper_kind: str | None = None,
    missing_kind: str | None = None,
) -> Path:
    acc_dir.mkdir(parents=True, exist_ok=True)
    features = []
    for idx in range(1, feature_count + 1):
        fid = f'F{idx:02d}'
        shot = acc_dir / 'screenshots' / f'{fid}.png'
        rec = acc_dir / 'recordings' / f'{fid}.webp'
        tr = acc_dir / 'transcripts' / f'{fid}.txt'
        for p, payload in ((shot, f'png-{fid}'.encode()), (rec, f'webp-{fid}'.encode()), (tr, f'txt-{fid}'.encode())):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(payload)

        shot_sha = hashlib.sha256(shot.read_bytes()).hexdigest()
        rec_sha = hashlib.sha256(rec.read_bytes()).hexdigest()
        tr_sha = hashlib.sha256(tr.read_bytes()).hexdigest()

        if idx == 15 and tamper_kind == 'screenshot':
            shot.write_bytes(b'tampered-screenshot')
        elif idx == 15 and tamper_kind == 'recording':
            rec.write_bytes(b'tampered-recording')
        elif idx == 15 and tamper_kind == 'transcript':
            tr.write_bytes(b'tampered-transcript')

        if idx == 15 and missing_kind == 'screenshot':
            shot.unlink()
        elif idx == 15 and missing_kind == 'recording':
            rec.unlink()
        elif idx == 15 and missing_kind == 'transcript':
            tr.unlink()

        features.append({
            'feature_id': fid,
            'candidate_sha': candidate_sha,
            'status': 'PASS',
            'screenshot_refs': [{'path': str(shot), 'rel_path': f'screenshots/{fid}.png', 'sha256': shot_sha}],
            'recording_refs': [{'path': str(rec), 'rel_path': f'recordings/{fid}.webp', 'sha256': rec_sha}],
            'transcript_refs': [{'path': str(tr), 'rel_path': f'transcripts/{fid}.txt', 'sha256': tr_sha}],
            'motion_assertions': {'switcher_and_delete_dialog': True},
        })

    matrix_path = acc_dir / 'feature_acceptance_matrix.json'
    matrix_path.write_text(json.dumps({
        'schema': 'v18-feature-acceptance-matrix/1',
        'candidate_sha': candidate_sha,
        'features': features,
    }), encoding='utf-8')
    return matrix_path


class ProvenanceAndNegativeRegressionTests(unittest.TestCase):
    def test_make_receipt_has_no_hardcoded_isolation_entry_or_mutant_defaults(self):
        sha = 'a' * 40
        rec = rcv._make_receipt(
            gate_id='AC01',
            candidate_sha=sha,
            attempt_id='att-1',
            status='PASS',
            evidence_level='CONTROLLED_PASS',
            expected={'exit_code': 0},
            actual={'exit_code': 0},
            evidence_refs=['ev://1'],
            observation={'executed_assertions': 3, 'passed': 3, 'failed': 0, 'errors': 0, 'exit_code': 0},
            command='pytest -q',
            gate_group='AC',
        )
        obs = rec['execution_observation']
        self.assertNotIn('verifier_isolated', obs)
        self.assertNotIn('product_entry_connected', obs)
        self.assertNotIn('surviving_mutants', obs)
        self.assertEqual(rec['status'], 'FAIL')
        self.assertTrue(rec['downstream_impact']['blocks_promotion'])

    def test_validate_receipt_rejects_empty_forged_isolation_self_attest_and_missing_log_sha(self):
        sha = 'a' * 40
        # Empty receipt rejected
        empty_v = cg.validate_receipt({}, candidate_sha=sha, enforce_provenance=True)
        self.assertFalse(empty_v['ok'])
        self.assertIn('INVALID_EXECUTION_OBSERVATION', empty_v['violations'])

        with tempfile.TemporaryDirectory(prefix='cg-prov-') as tmp:
            rdir = Path(tmp)
            log_file = rdir / 'logs' / 'AC01.log'
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text('real log output\n', encoding='utf-8')
            good_sha = hashlib.sha256(log_file.read_bytes()).hexdigest()

            base_obs = {
                'provenance_checked': True,
                'entry_point_kind': 'unit_contract_suite',
                'execution_log_path': str(log_file),
                'execution_log_sha256': good_sha,
                'verifier_isolation': {
                    'identity_distinct': True,
                    'not_self_attested': True,
                    'working_tree_clean': True,
                },
            }
            valid = _make_valid_receipt('AC01', candidate_sha=sha, obs_overrides=base_obs)
            self.assertTrue(cg.validate_receipt(valid, candidate_sha=sha, enforce_provenance=True, receipt_dir=rdir)['ok'])

            for bad_obs, expected_tok in (
                ({'self_attested': True}, 'FP05_SELF_ATTESTATION'),
                ({'verifier_isolated': False}, 'FP07_TEST_CONTAMINATION'),
                ({'verifier_isolated': None}, 'FP07_VERIFIER_NOT_ISOLATED'),
                ({'verifier_isolation': {'identity_distinct': True, 'not_self_attested': True, 'working_tree_clean': False}}, 'FP07_ISOLATION_CHECK_FAILED:working_tree_clean'),
                ({'entry_point_kind': ''}, 'FP04_MISSING_ENTRY_POINT_KIND'),
                ({'execution_log_sha256': ''}, 'MISSING_EXECUTION_LOG_PROVENANCE'),
                ({'execution_log_sha256': '0' * 64}, 'EXECUTION_LOG_SHA256_MISMATCH'),
                ({'candidate_sha': 'b' * 40}, 'CROSS_CANDIDATE_SHA_MISMATCH'),
                ({'artifact_digests': {}}, 'MISSING_ARTIFACT_DIGESTS'),
                ({'artifact_digests': {'a.png': {'sha256': 'bad', 'exists': True}}}, 'MISSING_OR_INVALID_ARTIFACT_DIGEST'),
            ):
                with self.subTest(bad_obs=bad_obs):
                    merged = {**base_obs, **bad_obs}
                    rec = _make_valid_receipt('AC01', candidate_sha=sha, obs_overrides=merged)
                    res = cg.validate_receipt(rec, candidate_sha=sha, enforce_provenance=True, receipt_dir=rdir)
                    self.assertFalse(res['ok'])
                    self.assertTrue(any(expected_tok in v for v in res['violations']), res['violations'])

        # Malformed candidate_sha rejected
        malformed = _make_valid_receipt('AC01', candidate_sha='UNKNOWN')
        self.assertFalse(cg.validate_receipt(malformed, candidate_sha='UNKNOWN')['ok'])

    def test_feature_acceptance_matrix_rejects_stale_sha_tampered_or_missing_artifacts_and_shrunk_denominator(self):
        sha = 'a' * 40
        stale_sha = 'b' * 40
        with tempfile.TemporaryDirectory(prefix='matrix-prov-') as tmp:
            base = Path(tmp)
            rdir = base / 'receipts'
            rdir.mkdir()
            acc_dir = base / 'acceptance' / 'v18-final-closure'

            # Valid 20-feature matrix passes
            _write_feature_matrix(acc_dir, candidate_sha=sha, feature_count=20)
            mpath, by_id, diag = rcv._load_feature_acceptance_matrix(rdir, expected_sha=sha)
            self.assertIsNotNone(mpath)
            self.assertTrue(diag['valid'], diag)
            self.assertEqual(len(by_id), 20)

            # Stale candidate_sha rejected
            _write_feature_matrix(acc_dir, candidate_sha=stale_sha, feature_count=20)
            _, by_id_stale, diag_stale = rcv._load_feature_acceptance_matrix(rdir, expected_sha=sha)
            self.assertFalse(diag_stale['valid'])
            self.assertEqual(by_id_stale, {})
            self.assertIsNotNone(diag_stale['sha_mismatch'])

            # Tampered screenshot, recording, and transcript sha256 rejected
            for kind in ('screenshot', 'recording', 'transcript'):
                _write_feature_matrix(acc_dir, candidate_sha=sha, feature_count=20, tamper_kind=kind)
                _, by_id_tamp, diag_tamp = rcv._load_feature_acceptance_matrix(rdir, expected_sha=sha)
                self.assertFalse(diag_tamp['valid'], kind)
                self.assertEqual(by_id_tamp, {})
                self.assertTrue(diag_tamp['artifact_hash_mismatches'], diag_tamp)

            # Missing screenshot, recording, and transcript files rejected
            for kind in ('screenshot', 'recording', 'transcript'):
                _write_feature_matrix(acc_dir, candidate_sha=sha, feature_count=20, missing_kind=kind)
                _, by_id_miss, diag_miss = rcv._load_feature_acceptance_matrix(rdir, expected_sha=sha)
                self.assertFalse(diag_miss['valid'], kind)
                self.assertEqual(by_id_miss, {})
                self.assertTrue(diag_miss['missing_artifacts'], diag_miss)

            # Denominator shrinkage (<20 groups posing as full features) rejected
            _write_feature_matrix(acc_dir, candidate_sha=sha, feature_count=19)
            _, by_id_shrunk, diag_shrunk = rcv._load_feature_acceptance_matrix(rdir, expected_sha=sha)
            self.assertFalse(diag_shrunk['valid'])
            self.assertEqual(by_id_shrunk, {})
            self.assertIn('denominator_shrunk_features:19<20', diag_shrunk['reason'])

    def test_validate_external_receipt_and_gate_denominator_shrinkage(self):
        sha = 'c' * 40
        old_sha = 'd' * 40
        stale_chk = rcv._validate_external_receipt({'repo_head': old_sha}, expected_sha=sha)
        self.assertFalse(stale_chk['valid'])
        self.assertEqual(stale_chk['reason'], f'stale_supporting_receipt:{old_sha}!={sha}')

        missing_sha_chk = rcv._validate_external_receipt({'import_mode': 'FULL_ARCHIVE'}, expected_sha=sha)
        self.assertFalse(missing_sha_chk['valid'])
        self.assertEqual(missing_sha_chk['reason'], f'stale_supporting_receipt:MISSING!={sha}')

        # Denominator shrinkage (<69 gates) fails validate_promotion_gate & _evaluate_legacy_disk_receipts
        with tempfile.TemporaryDirectory(prefix='denom-gates-') as tmp:
            inv_path = Path(tmp) / 'shrunk_gates.json'
            full_inv = cg.load_gate_inventory()
            shrunk_inv = {**full_inv, 'gates': full_inv['gates'][:68]}
            inv_path.write_text(json.dumps(shrunk_inv), encoding='utf-8')
            receipts = [_make_valid_receipt(g['id'], candidate_sha=sha) for g in shrunk_inv['gates']]

            verdict = cg.validate_promotion_gate(receipts, candidate_sha=sha, gate_inventory_path=inv_path)
            self.assertFalse(verdict['ok'])
            self.assertTrue(verdict['denominator_shrunk'])
            self.assertTrue(any('FP12_DENOMINATOR_SHRUNK:68<69' in r for r in verdict['reasons']))

            rdir = Path(tmp) / 'rdir'
            gdir = rdir / 'gates'
            gdir.mkdir(parents=True)
            for rec in receipts:
                (gdir / f"{rec['gate_id']}.json").write_text(json.dumps(rec), encoding='utf-8')
            disk_report = cg._evaluate_legacy_disk_receipts(receipt_dir=rdir, candidate_sha=sha, inventory=shrunk_inv)
            self.assertFalse(disk_report['promotion_ok'])
            self.assertTrue(disk_report['denominator_shrunk'])

    def test_verify_all_69_gates_marks_stale_external_receipts_and_matrix_unverified_and_logs_sha(self):
        with tempfile.TemporaryDirectory(prefix='v69-prov-') as tmp:
            tmp_path = Path(tmp).resolve()
            repo = tmp_path / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', '-b', 'cand'], cwd=repo, check=True, capture_output=True)
            subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=repo, check=True)
            subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=repo, check=True)
            (repo / 'frontend').mkdir()
            (repo / 'docs' / 'history' / 'retirement-20261129').mkdir(parents=True)
            (repo / 'README.md').write_text('ok\n', encoding='utf-8')
            subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
            subprocess.run(['git', 'commit', '-m', 'init'], cwd=repo, check=True, capture_output=True)
            sha = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
            stale_sha = '9' * 40

            rdir = tmp_path / 'receipts'
            rdir.mkdir()
            (rdir / 'v18_kb_771_disposition.json').write_text(json.dumps({
                'candidate_sha': stale_sha, 'import_mode': 'FULL_ARCHIVE', 'total_records': 771, 'raw_verified_records': 771,
            }), encoding='utf-8')
            (rdir / 'v18_repair_bench_120.json').write_text(json.dumps({'repo_head': stale_sha, 'summary': {}}), encoding='utf-8')
            (rdir / 'v18_rc02_277_services_disposition.json').write_text(json.dumps({
                'repo_head': stale_sha, 'total_candidates': 277, 'omitted_candidates': [],
            }), encoding='utf-8')
            (rdir / 'v18_ux01_ux08_cdp_ergonomics.json').write_text(json.dumps({
                'repo_head': stale_sha, 'status': 'PASS', 'continuityCheck': {'draftRestoredExact': True},
                'viewports': {'tablet1024': {'minW': 44, 'minH': 44}, 'phone390': {'minW': 44, 'minH': 44}, 'phone375': {'minW': 44, 'minH': 44}},
            }), encoding='utf-8')
            (rdir / 'v18_next_stage_cdp_ui.json').write_text(json.dumps({'repo_head': stale_sha, 'status': 'PASS'}), encoding='utf-8')
            (rdir / 'v18_next_stage_reliability_bench.json').write_text(json.dumps({
                'repo_head': stale_sha,
                'historical_recovery_audit': {'external_bundles': [{'bundle_id': 'b1', 'status': 'MISSING_ARCHIVE'}]},
            }), encoding='utf-8')
            _write_feature_matrix(tmp_path / 'acceptance' / 'v18-final-closure', candidate_sha=stale_sha, feature_count=20)

            def fake_run_cmd(cache, cmd, *, cwd, env, kind, timeout=180):
                stdout = '{}'
                if 'retirement_guard' in ' '.join(cmd):
                    stdout = json.dumps({'ok': True, 'checks': {
                        'agent_browser_wpe_only': {'ok': True},
                        'browser_requirements': {'ok': True},
                        'canonical_authorities': {'ok': True},
                        'retired_trees': {'ok': True},
                        'vps_deploy_workflow': {'ok': True},
                        'maintenance_context_isolation': {'ok': True},
                    }, 'violations': []})
                elif 'v17m_ci_audit' in ' '.join(cmd):
                    stdout = json.dumps({'ok': True, 'targets': {'a': True}})
                elif cmd[:1] == ['fdesetup']:
                    stdout = 'FileVault is On.'
                return {
                    'command': ' '.join(cmd),
                    'exit_code': 0,
                    'duration_ms': 1,
                    'stdout': stdout,
                    'stderr': '',
                    'full_output': f'$ {" ".join(cmd)}\n{stdout}',
                    'output_tail': stdout,
                    'executed_assertions': 2,
                    'passed': 2,
                    'failed': 0,
                    'errors': 0,
                    'skipped_count': 0,
                }

            with mock.patch.object(rcv, '_run_cmd', side_effect=fake_run_cmd), \
                 mock.patch.object(rcv, '_evaluate_vps_bundle_probe', return_value={
                     'command': 'vps-probe', 'exit_code': 0, 'executed_assertions': 2, 'passed': 2,
                     'failed': 0, 'errors': 0, 'skipped_count': 0, 'duration_ms': 1,
                     'full_output': 'ok', 'output_tail': 'ok',
                 }):
                report = rcv.verify_all_69_gates(repo_root=repo, receipt_dir=rdir, candidate_sha=sha)

            self.assertEqual(report['total_gates'], 69)
            self.assertFalse(report['promotion_ok'])
            for gid in ('KB01', 'REL01', 'RC02', 'UX02', 'UX03', 'UX04', 'UX06', 'UX07', 'RET05'):
                self.assertEqual(report['per_gate'][gid]['status'], 'UNVERIFIED', gid)
                rec = json.loads((rdir / 'gates' / f'{gid}.json').read_text(encoding='utf-8'))
                self.assertIn(f'stale_supporting_receipt:{stale_sha}!={sha}', rec['actual']['reason'])
            for gid in ('U05', 'A05', 'BZ02', 'BZ04', 'BZ12', 'BZ13', 'BZ14'):
                self.assertEqual(report['per_gate'][gid]['status'], 'UNVERIFIED', gid)
            self.assertEqual(report['per_gate']['REL03']['status'], 'MISSING_ARCHIVE')

            ac01_rec = json.loads((rdir / 'gates' / 'AC01.json').read_text(encoding='utf-8'))
            self.assertEqual(ac01_rec['status'], 'PASS')
            self.assertTrue(ac01_rec['execution_observation']['verifier_isolated'])
            self.assertFalse(ac01_rec['execution_observation']['mutation_checked'])
            self.assertNotIn('surviving_mutants', ac01_rec['execution_observation'])
            self.assertEqual(ac01_rec['execution_observation']['ac05_mutation_receipt_ref'], 'gates/AC05.json')
            self.assertTrue(Path(ac01_rec['execution_observation']['execution_log_path']).is_file())

            ac05_rec = json.loads((rdir / 'gates' / 'AC05.json').read_text(encoding='utf-8'))
            self.assertTrue(ac05_rec['execution_observation']['mutation_checked'])
            self.assertEqual(ac05_rec['execution_observation']['surviving_mutants'], [])
            self.assertEqual(len(ac05_rec['execution_observation']['mutant_results']), 12)


if __name__ == '__main__':
    unittest.main()
