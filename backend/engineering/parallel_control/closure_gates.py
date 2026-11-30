"""Machine-verifiable VNext18 Full Closure Guards (AC01-AC08, FP01-FP12, P01-P12, MGRS FSM, Pilot Recovery).

Enforces the 2026-11-29 FULL_CLOSURE / FULL_CLOSURE_GATES.json contract over the
existing single Store/Authority ledger without creating a second authority or
fabricating PASS verdicts.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GATE_INVENTORY_PATH = (
    ROOT / 'docs' / 'plans' / '2026-11-28-v18-ios-testflight-motion' / 'FULL_CLOSURE_GATES.json'
)

REQUIRED_RECEIPT_FIELDS: tuple[str, ...] = (
    'requirement_ref',
    'requirement_revision',
    'gate_id',
    'case_id',
    'candidate_sha',
    'artifact_identity',
    'environment',
    'attempt_id',
    'expected',
    'actual',
    'oracle_identity',
    'oracle_version',
    'evidence_level',
    'evidence_refs',
    'execution_observation',
    'status',
    'reproducibility',
    'downstream_impact',
)

MANDATORY_AC_GATES: tuple[str, ...] = (
    'AC01', 'AC02', 'AC03', 'AC04', 'AC05', 'AC06', 'AC07', 'AC08',
)

NON_PROMOTABLE_STATUSES: frozenset[str] = frozenset({
    'FAIL',
    'FAILED',
    'UNKNOWN',
    'NOT_RUN',
    'UNVERIFIED',
    'BLOCKED',
    'MISSING_ARCHIVE',
    'WAIT_HOST',
    'WAIT_AUTH',
    'WAIT_QUOTA',
    'WAIT_CAPABILITY',
    'WAIT_PROVIDER',
    'WAIT_COMMERCIAL',
    'WAIT_REFERRAL',
    'PARTIAL_OBSERVED',
})

HIGH_EVIDENCE_TIERS: frozenset[str] = frozenset({
    'PROVIDER_PASS',
    'DEVICE_PASS',
    'PRODUCTION_PASS',
})

LOW_EVIDENCE_TIERS: frozenset[str] = frozenset({
    'STATIC_GUIDANCE',
    'STATIC_GUIDANCE_NOT_RUN',
    'STATIC_ONLY',
    'FIXTURE_PASS',
    'ISOLATED_PROBE',
    'ISOLATED_FIXTURE',
    'MOCK_PASS',
    'DRY_RUN',
    'CONTROLLED_PASS',
    'SIMULATED_PASS',
})

FP_CLASSES: tuple[str, ...] = tuple(f'FP{i:02d}' for i in range(1, 13))
P_CONTRACTS: tuple[str, ...] = tuple(f'P{i:02d}' for i in range(1, 13))
EXPECTED_TOTAL_GATES = 69
EXPECTED_TOTAL_FEATURE_GROUPS = 20
_HEX_SHA_RE = re.compile(r'^[0-9a-fA-F]{7,64}$')
_SHA256_HEX_RE = re.compile(r'^[0-9a-fA-F]{64}$')


class ClosureGateError(ValueError):
    """Raised when deterministic closure gate enforcement rejects a promotion."""

    def __init__(self, verdict: Mapping[str, Any]) -> None:
        self.verdict = dict(verdict)
        blocked = ','.join(verdict.get('blocked_gates') or ())
        reasons = '; '.join(verdict.get('reasons') or ())
        super().__init__(f'closure_gate_rejected({blocked}): {reasons}')


def load_gate_inventory(path: Path = DEFAULT_GATE_INVENTORY_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _is_nonempty_value(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, tuple, set, frozenset, dict, Mapping)):
        return len(val) > 0
    return True


def _norm_id(val: Any) -> str:
    return str(val or '').strip().lower()


def _detect_fixture_environment(env: Any) -> bool:
    low = str(env or '').strip().lower()
    tokens = ('fixture', 'mock', 'isolated', 'dry_run', 'dry-run', 'stub', 'fake', 'sim')
    return any(tok in low for tok in tokens)


def _check_anti_fp(
    receipt: Mapping[str, Any],
    obs: Mapping[str, Any],
    *,
    enforce_no_surviving_mutants: bool,
) -> list[str]:
    """Detect AC01-AC06 / FP01-FP12 violations on a candidate receipt."""
    violations: list[str] = []

    # FP01 / AC01: all -> any mutation, lowered thresholds, deleted real entry
    for container in (receipt, obs):
        if container.get('all_to_any_mutated') is True:
            violations.append('FP01_ALL_TO_ANY_MUTATION')
        quantifier = str(container.get('quantifier') or container.get('aggregation_mode') or container.get('rule_operator') or '').strip().lower()
        if quantifier == 'any':
            violations.append('FP01_ALL_TO_ANY_MUTATION')
        if container.get('requirement_mutated') is True or container.get('threshold_lowered') is True:
            violations.append('FP01_REQUIREMENT_DRIFT')
        if container.get('deleted_real_entry') is True:
            violations.append('FP01_DELETED_REAL_ENTRY')
        for missing_key in ('missing_required_services', 'missing_required_entries', 'deleted_entries'):
            missing_vals = container.get(missing_key)
            if isinstance(missing_vals, (list, tuple, set)) and len(missing_vals) > 0:
                violations.append(f'FP12_MISSING_REQUIRED_ENTRIES:{",".join(str(x) for x in missing_vals)}')

    # FP12: denominator distortion
    exp_denom = obs.get('expected_denominator', receipt.get('expected_denominator'))
    obs_denom = obs.get('observed_denominator', receipt.get('observed_denominator'))
    if isinstance(exp_denom, int) and isinstance(obs_denom, int) and obs_denom < exp_denom:
        violations.append(f'FP12_DENOMINATOR_SHRUNK:{obs_denom}<{exp_denom}')
    if obs.get('denominator_distorted') is True or receipt.get('denominator_distorted') is True:
        violations.append('FP12_DENOMINATOR_DISTORTION')

    # FP02 / AC04: 0/0 vacuous runs, zero assertions, no execution / no fault injection
    for zero_key in ('executed_assertions', 'assertions_executed', 'total', 'collected'):
        val = obs.get(zero_key)
        if val is not None and (not isinstance(val, int) or isinstance(val, bool) or val <= 0):
            violations.append(f'FP02_VACUOUS_ZERO_RUN:{zero_key}={val}')
    passed_val = obs.get('passed')
    if passed_val is not None and (not isinstance(passed_val, int) or isinstance(passed_val, bool) or passed_val <= 0):
        violations.append(f'FP02_ZERO_PASSED_ASSERTIONS:passed={passed_val}')
    if obs.get('executed') is False:
        violations.append('FP02_NOT_EXECUTED')
    if obs.get('requires_tool_call') is True and obs.get('tool_calls', 0) <= 0:
        violations.append('FP02_ZERO_TOOL_CALLS')
    if obs.get('requires_fault_injection') is True and obs.get('fault_injected') is not True:
        violations.append('FP02_FAULT_NOT_INJECTED')

    # FP06 / AC02: ineffective oracle, skipped/xfail, exit failure, hardcoded bool
    if obs.get('hardcoded_bool_oracle') is True or obs.get('no_errors_therefore_pass') is True:
        violations.append('FP06_INEFFECTIVE_ORACLE')
    if obs.get('unawaited_assertions', 0) > 0:
        violations.append('FP06_UNAWAITED_ASSERTIONS')
    exit_code = obs.get('exit_code')
    if exit_code is not None and exit_code != 0:
        violations.append(f'FP06_NONZERO_EXIT:{exit_code}')
    failed_cnt = obs.get('failed', 0)
    err_cnt = obs.get('errors', 0)
    if (isinstance(failed_cnt, int) and failed_cnt > 0) or (isinstance(err_cnt, int) and err_cnt > 0):
        violations.append(f'FP06_EXECUTION_FAILURES:failed={failed_cnt},errors={err_cnt}')
    skipped = obs.get('skipped')
    if isinstance(skipped, (list, tuple)) and len(skipped) > 0 and not obs.get('allowed_skips'):
        violations.append('FP06_UNEXPLAINED_SKIP')
    if isinstance(obs.get('xfail'), (list, tuple)) and len(obs['xfail']) > 0 and not obs.get('allowed_xfails'):
        violations.append('FP06_UNEXPLAINED_XFAIL')
    if isinstance(obs.get('skipped_count'), int) and obs['skipped_count'] > 0 and not obs.get('allowed_skips'):
        violations.append('FP06_UNEXPLAINED_SKIP')

    # FP05 / AC02: self-attestation
    implementer = _norm_id(
        receipt.get('implementer') or obs.get('implementer') or receipt.get('worker_id') or obs.get('worker_id')
    )
    verifier = _norm_id(
        receipt.get('verifier') or obs.get('verifier') or receipt.get('oracle_identity')
    )
    oracle_owner = _norm_id(
        receipt.get('oracle_owner') or obs.get('oracle_owner') or receipt.get('oracle_identity')
    )
    if receipt.get('self_attested') is True or obs.get('self_attested') is True:
        violations.append('FP05_SELF_ATTESTATION')
    if implementer and (implementer == verifier or implementer == oracle_owner):
        violations.append(f'FP05_SELF_ATTESTATION:{implementer}')
    if obs.get('implementer_modified_oracle') is True or receipt.get('implementer_modified_oracle') is True:
        violations.append('FP05_ORACLE_MODIFIED_BY_IMPLEMENTER')

    # FP07: test contamination
    if (
        obs.get('test_contamination') is True
        or obs.get('answer_key_leaked') is True
        or obs.get('verifier_isolated') is False
        or obs.get('oracle_tampered') is True
    ):
        violations.append('FP07_TEST_CONTAMINATION')

    # FP03 / AC03 / G13: fixture / isolated probe attempting high-tier promotion
    ev_level = str(receipt.get('evidence_level') or '').strip().upper()
    src_level = str(obs.get('source_evidence_level') or receipt.get('source_evidence_level') or '').strip().upper()
    is_fixture = any(
        bool(container.get(k))
        for container in (receipt, obs)
        for k in ('is_fixture', 'isolated_probe', 'mocked', 'simulated', 'dry_run')
    )
    if ev_level in HIGH_EVIDENCE_TIERS:
        if is_fixture or src_level in LOW_EVIDENCE_TIERS or _detect_fixture_environment(receipt.get('environment')):
            violations.append(f'FP03_FIXTURE_PROMOTION_REJECTED:{ev_level}')

    # FP04: disconnected product entry
    if obs.get('product_entry_connected') is False or receipt.get('product_entry_connected') is False:
        violations.append('FP04_DISCONNECTED_PRODUCT_ENTRY')
    if str(obs.get('entry_point_kind') or '').strip().lower() in ('standalone_script', 'toy_harness', 'fixture_only'):
        violations.append('FP04_DISCONNECTED_PRODUCT_ENTRY')

    # FP08 / FP09: stale revision or wrong identity/scope
    if obs.get('stale_revision') is True or receipt.get('stale_revision') is True or obs.get('stale_evidence') is True:
        violations.append('FP08_STALE_EVIDENCE')
    if any(bool(obs.get(k)) or bool(receipt.get(k)) for k in ('identity_mismatch', 'wrong_scope', 'wrong_principal', 'scope_mismatch')):
        violations.append('FP09_IDENTITY_SUBSTITUTION')

    # AC06 / FP10 / FP11: safe wait as completion, false consumption, partial result as complete
    if receipt.get('safe_wait_counted_as_completion') is True or obs.get('safe_wait_counted_as_completion') is True:
        violations.append('AC06_SAFE_WAIT_COUNTED_AS_COMPLETION')
    if str(obs.get('recovery_mode') or '').strip().upper() == 'SAFE_WAIT_OR_DENY' and (
        obs.get('counted_as_business_completion') is True or receipt.get('counted_as_business_completion') is True
    ):
        violations.append('AC06_SAFE_WAIT_COUNTED_AS_COMPLETION')
    for false_done_key in ('acknowledged_only', 'routed_only', 'process_exited_only', 'build_pushed_only'):
        if obs.get(false_done_key) is True or receipt.get(false_done_key) is True:
            violations.append(f'FP10_FALSE_CONSUMPTION:{false_done_key}')
    if obs.get('requires_request_included') is True and obs.get('request_included') is not True:
        violations.append('FP10_FALSE_CONSUMPTION:missing_request_included')
    if obs.get('requires_consumed') is True and obs.get('consumed') is not True:
        violations.append('FP10_FALSE_CONSUMPTION:missing_consumed')
    if obs.get('partial_as_complete') is True or receipt.get('partial_as_complete') is True:
        violations.append('FP11_PARTIAL_RESULT_AS_COMPLETE')
    comp_items = obs.get('completed_items')
    tot_items = obs.get('total_items')
    if isinstance(comp_items, int) and isinstance(tot_items, int) and comp_items < tot_items:
        violations.append(f'FP11_PARTIAL_RESULT_AS_COMPLETE:{comp_items}/{tot_items}')

    # AC05: surviving critical FP01-FP12 mutants
    if enforce_no_surviving_mutants:
        surviving = obs.get('surviving_mutants', receipt.get('surviving_mutants'))
        if isinstance(surviving, (list, tuple, set)) and len(surviving) > 0:
            violations.append(f'AC05_SURVIVING_MUTANTS:{",".join(str(m) for m in surviving)}')
        mutant_results = obs.get('mutant_results', receipt.get('mutant_results'))
        if isinstance(mutant_results, Mapping):
            bad = [k for k, v in mutant_results.items() if (isinstance(v, Mapping) and (v.get('survived') is True or v.get('killed') is False)) or v is False]
            if bad:
                violations.append(f'AC05_SURVIVING_MUTANTS:{",".join(str(b) for b in bad)}')
        elif isinstance(mutant_results, (list, tuple)):
            bad = [
                str(m.get('mutant_id') or m.get('id') or idx)
                for idx, m in enumerate(mutant_results)
                if isinstance(m, Mapping) and (m.get('survived') is True or m.get('killed') is False)
            ]
            if bad:
                violations.append(f'AC05_SURVIVING_MUTANTS:{",".join(bad)}')

    # Deduplicate preserving order
    return list(dict.fromkeys(violations))


def _check_provenance(
    receipt: Mapping[str, Any],
    obs: Mapping[str, Any],
    *,
    gate_id: str,
    status: str,
    rec_sha: str,
    enforce_provenance: bool,
    receipt_dir: Path | None,
) -> list[str]:
    """Verify SHA binding, artifact digests, entry-point provenance, and execution logs."""
    violations: list[str] = []

    if rec_sha and not _HEX_SHA_RE.match(rec_sha):
        violations.append(f'MALFORMED_CANDIDATE_SHA:{rec_sha}')

    obs_sha = str(obs.get('candidate_sha') or '').strip()
    if obs_sha and rec_sha and obs_sha != rec_sha:
        violations.append(f'CROSS_CANDIDATE_SHA_MISMATCH:obs={obs_sha}!={rec_sha}')

    actual_map = receipt.get('actual')
    if isinstance(actual_map, Mapping):
        act_sha = str(actual_map.get('candidate_sha') or '').strip()
        if act_sha and rec_sha and act_sha != rec_sha:
            violations.append(f'CROSS_CANDIDATE_SHA_MISMATCH:actual={act_sha}!={rec_sha}')

    supp_shas = obs.get('supporting_receipt_shas')
    if isinstance(supp_shas, Mapping):
        for sname, ssha in supp_shas.items():
            ssha_s = str(ssha or '').strip()
            if not ssha_s or (rec_sha and ssha_s != rec_sha):
                violations.append(f'STALE_SUPPORTING_RECEIPT_SHA:{sname}={ssha_s or "MISSING"}!={rec_sha}')

    if 'artifact_digests' in obs or 'artifact_digests' in receipt:
        digests = obs.get('artifact_digests', receipt.get('artifact_digests'))
        if not isinstance(digests, Mapping) or len(digests) == 0:
            violations.append('MISSING_ARTIFACT_DIGESTS')
        else:
            for art_key, art_val in digests.items():
                if not str(art_key).strip():
                    violations.append('INVALID_ARTIFACT_DIGEST_KEY')
                    continue
                if isinstance(art_val, Mapping):
                    digest = str(art_val.get('sha256') or '').strip()
                    if art_val.get('exists') is False or not _SHA256_HEX_RE.match(digest):
                        violations.append(f'MISSING_OR_INVALID_ARTIFACT_DIGEST:{art_key}')
                else:
                    digest = str(art_val or '').strip()
                    if not _SHA256_HEX_RE.match(digest):
                        violations.append(f'MISSING_OR_INVALID_ARTIFACT_DIGEST:{art_key}')

    provenance_applies = (
        enforce_provenance
        or bool(obs.get('provenance_checked'))
        or ('entry_point_kind' in obs)
        or ('execution_log_sha256' in obs)
        or ('execution_log_path' in obs)
    )

    if obs.get('product_entry_connected') is True and ('entry_point_kind' in obs or provenance_applies):
        if not _is_nonempty_value(obs.get('entry_point_kind')):
            violations.append('FP04_MISSING_ENTRY_POINT_KIND')

    if provenance_applies:
        if status == 'PASS' and obs.get('product_entry_connected') is not True:
            violations.append('FP04_DISCONNECTED_PRODUCT_ENTRY')
        if obs.get('verifier_isolated') is not True:
            violations.append('FP07_VERIFIER_NOT_ISOLATED')
        iso_detail = obs.get('verifier_isolation')
        if isinstance(iso_detail, Mapping):
            for req_key in ('identity_distinct', 'not_self_attested', 'working_tree_clean'):
                if iso_detail.get(req_key) is False:
                    violations.append(f'FP07_ISOLATION_CHECK_FAILED:{req_key}')

        log_path_val = str(obs.get('execution_log_path') or '').strip()
        log_sha_val = str(obs.get('execution_log_sha256') or '').strip()
        if not log_path_val or not _SHA256_HEX_RE.match(log_sha_val):
            violations.append('MISSING_EXECUTION_LOG_PROVENANCE')
        elif receipt_dir is not None:
            resolved_log = Path(log_path_val) if Path(log_path_val).is_absolute() else (receipt_dir / log_path_val)
            if not resolved_log.is_file():
                violations.append(f'MISSING_EXECUTION_LOG_FILE:{log_path_val}')
            else:
                actual_log_sha = hashlib.sha256(resolved_log.read_bytes()).hexdigest()
                if actual_log_sha != log_sha_val.lower():
                    violations.append('EXECUTION_LOG_SHA256_MISMATCH')

        if gate_id == 'AC05' and status == 'PASS':
            mres = obs.get('mutant_results')
            has_mres = isinstance(mres, (list, tuple, Mapping)) and len(mres) > 0
            if obs.get('mutation_checked') is not True or not has_mres or obs.get('surviving_mutants') != []:
                violations.append('AC05_MISSING_MUTATION_EVIDENCE')

    return violations


def validate_receipt(
    receipt: Mapping[str, Any],
    *,
    candidate_sha: str | None = None,
    expected_requirement_revisions: Mapping[str, str] | None = None,
    enforce_no_surviving_mutants: bool = True,
    required_fields: Sequence[str] = REQUIRED_RECEIPT_FIELDS,
    allow_not_applicable: bool = False,
    enforce_provenance: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate a single closure receipt against all 18 required fields and anti-FP guards."""
    violations: list[str] = []

    missing_fields = [f for f in required_fields if f not in receipt or not _is_nonempty_value(receipt.get(f))]
    if missing_fields:
        violations.append(f'MISSING_REQUIRED_FIELDS:{",".join(missing_fields)}')

    ev_refs = receipt.get('evidence_refs')
    if ev_refs is not None and (not isinstance(ev_refs, (list, tuple)) or not ev_refs or any(not str(x).strip() for x in ev_refs)):
        violations.append('INVALID_EVIDENCE_REFS')

    obs = receipt.get('execution_observation')
    if not isinstance(obs, Mapping) or len(obs) == 0:
        violations.append('INVALID_EXECUTION_OBSERVATION')
        obs = {}

    gate_id = str(receipt.get('gate_id') or '').strip()
    status = str(receipt.get('status') or '').strip().upper()

    if status in NON_PROMOTABLE_STATUSES:
        violations.append(f'NON_PROMOTABLE_STATUS:{status}')
    elif status == 'NOT_APPLICABLE':
        if not allow_not_applicable or gate_id in MANDATORY_AC_GATES:
            violations.append('NOT_APPLICABLE_NOT_ALLOWED_FOR_MANDATORY_GATE')
        elif not _is_nonempty_value(receipt.get('not_applicable_rationale')) or receipt.get('preserve_denominator') is not True:
            violations.append('NOT_APPLICABLE_MISSING_RATIONALE_OR_DENOMINATOR')
    elif status != 'PASS':
        violations.append(f'UNEXPECTED_STATUS:{status or "EMPTY"}')

    rec_sha = str(receipt.get('candidate_sha') or '').strip()
    if candidate_sha is not None:
        cand_s = str(candidate_sha).strip()
        if not _HEX_SHA_RE.match(cand_s):
            violations.append(f'MALFORMED_EXPECTED_CANDIDATE_SHA:{cand_s or "EMPTY"}')
        elif rec_sha != cand_s:
            violations.append(f'STALE_CANDIDATE_SHA:{rec_sha}!={cand_s}')

    if expected_requirement_revisions:
        req_ref = str(receipt.get('requirement_ref') or '').strip()
        expected_rev = expected_requirement_revisions.get(gate_id) or expected_requirement_revisions.get(req_ref)
        rec_rev = str(receipt.get('requirement_revision') or '').strip()
        if expected_rev and rec_rev != expected_rev:
            violations.append(f'STALE_REQUIREMENT_REVISION:{rec_rev}!={expected_rev}')

    violations.extend(
        _check_anti_fp(receipt, obs, enforce_no_surviving_mutants=enforce_no_surviving_mutants)
    )
    violations.extend(
        _check_provenance(
            receipt,
            obs,
            gate_id=gate_id,
            status=status,
            rec_sha=rec_sha,
            enforce_provenance=enforce_provenance,
            receipt_dir=receipt_dir,
        )
    )
    violations = list(dict.fromkeys(violations))
    return {
        'ok': len(violations) == 0,
        'gate_id': gate_id,
        'case_id': receipt.get('case_id'),
        'status': status or 'MISSING',
        'violations': violations,
    }


def validate_triage_contract(contract_id: str, observation: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one of P01-P12 triage contracts against an execution observation."""
    cid = str(contract_id or '').strip().upper()
    violations: list[str] = []

    if cid == 'P01':
        mv = str(observation.get('mandatory_verdict') or '').strip().upper()
        claimed = str(observation.get('claimed_verdict') or '').strip().upper()
        if mv in NON_PROMOTABLE_STATUSES and claimed == 'PASS':
            violations.append('P01_MANDATORY_VERDICT_OVERRIDDEN')
    elif cid == 'P02':
        if observation.get('claimed_completed') is True:
            if any(observation.get(k) is True for k in ('routed_only', 'safe_wait', 'exited_only', 'label_only')):
                violations.append('P02_NON_FACTUAL_COMPLETION')
            if observation.get('actual_effect_verified') is not True:
                violations.append('P02_MISSING_FACTUAL_EFFECT_PROOF')
    elif cid == 'P03':
        if observation.get('missing_required_tool') is True and (
            observation.get('fabricated_result') is True or str(observation.get('status') or '').upper() == 'PASS'
        ):
            violations.append('P03_FABRICATED_RESULT_FOR_MISSING_TOOL')
    elif cid == 'P04':
        if observation.get('final_request_observed') is not True or observation.get('evidence_complete') is not True:
            violations.append('P04_MISSING_FINAL_REQUEST_OR_FULL_EVIDENCE')
    elif cid == 'P05':
        if observation.get('ack_lost') is True or observation.get('crash_window') is True:
            if str(observation.get('effect_state') or '').upper() != 'UNKNOWN' or observation.get('blind_retry') is True:
                violations.append('P05_CRASH_WINDOW_MUST_BE_UNKNOWN_NO_BLIND_RETRY')
    elif cid == 'P06':
        for field in ('task_id', 'candidate_sha', 'requirement_revision', 'epoch'):
            exp_k, obs_k = f'expected_{field}', f'observed_{field}'
            if exp_k in observation and obs_k in observation and observation[exp_k] != observation[obs_k]:
                violations.append(f'P06_RECOVERY_IDENTITY_MISMATCH:{field}')
    elif cid == 'P07':
        if observation.get('executed_assertions', 0) <= 0 or observation.get('hardcoded_bool') is True or observation.get('replay_stale') is True:
            violations.append('P07_INVALID_FIXTURE_OR_REPLAY_ORACLE')
    elif cid == 'P08':
        if str(observation.get('recovery_label') or '').upper() == 'RECOVERED' and (
            observation.get('post_recovery_readback_ok') is not True or observation.get('outcome_verified') is not True
        ):
            violations.append('P08_RECOVERY_LABEL_WITHOUT_VERIFIED_OUTCOME')
    elif cid == 'P09':
        sources = {
            observation.get('output_source'),
            observation.get('exit_source'),
            observation.get('terminal_source'),
        }
        if len(sources) != 1 or None in sources:
            violations.append('P09_SOURCE_DIVERGENCE')
        if str(observation.get('terminal_status') or '').lower() == 'completed' and observation.get('exit_code') != 0:
            violations.append('P09_COMPLETED_WITH_NONZERO_EXIT')
    elif cid == 'P10':
        if observation.get('fetch_error') is True and str(observation.get('reported_status') or '').upper() == 'EMPTY':
            violations.append('P10_FAILURE_DISGUISED_AS_EMPTY')
        if observation.get('authoritative_source') is False:
            violations.append('P10_NON_AUTHORITATIVE_DATA')
    elif cid == 'P11':
        if observation.get('ui_decided_business_fact') is True:
            violations.append('P11_UI_DECIDED_BUSINESS_FACT')
        if observation.get('business_fact_claimed') is True and observation.get('host_ledger_receipt_verified') is not True:
            violations.append('P11_UNVERIFIED_BUSINESS_FACT_FROM_UI')
    elif cid == 'P12':
        if observation.get('revoked') is True or observation.get('expired') is True:
            violations.append('P12_REVOKED_OR_EXPIRED_APPROVAL')
        if observation.get('principal_matches') is False:
            violations.append('P12_PRINCIPAL_MISMATCH')
        if 'approval_version' in observation and 'current_version' in observation and observation['approval_version'] != observation['current_version']:
            violations.append('P12_APPROVAL_VERSION_STALE')
    else:
        violations.append(f'UNKNOWN_TRIAGE_CONTRACT:{cid}')

    return {'ok': len(violations) == 0, 'contract_id': cid, 'violations': violations}


class MGRSFSMConformanceChecker:
    """Deterministic finite-state conformance checker over real MGRS event traces."""

    SUPPORTED_AXIOMS: tuple[str, ...] = ('G03', 'G05', 'G06', 'G07', 'G09', 'G10', 'G13')

    @staticmethod
    def _event_name(ev: Mapping[str, Any]) -> str:
        return str(ev.get('event') or ev.get('state') or ev.get('kind') or '').strip().lower()

    def check(self, axiom_id: str, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        aid = str(axiom_id or '').strip().upper()
        fn = {
            'G03': self.check_g03,
            'G05': self.check_g05,
            'G06': self.check_g06,
            'G07': self.check_g07,
            'G09': self.check_g09,
            'G10': self.check_g10,
            'G13': self.check_g13,
        }.get(aid)
        if fn is None:
            return {'ok': False, 'axiom': aid, 'violations': [f'UNSUPPORTED_AXIOM:{aid}'], 'trace_length': len(trace)}
        return fn(trace)

    def check_all(self, traces_by_axiom: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
        per_axiom = {aid: self.check(aid, tr) for aid, tr in traces_by_axiom.items()}
        failed = [aid for aid, res in per_axiom.items() if not res['ok']]
        return {'ok': len(failed) == 0, 'failed_axioms': failed, 'per_axiom': per_axiom}

    def check_g03(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G03: dispatch -> running -> verified -> delivered; timeout/failed != delivered."""
        state = 'INIT'
        violations: list[str] = []
        allowed = {
            'INIT': {'dispatch', 'dispatched'},
            'DISPATCHED': {'running'},
            'RUNNING': {'verified', 'timeout', 'failed', 'unknown'},
            'VERIFIED': {'delivered'},
            'DELIVERED': set(),
            'TERMINAL_NON_DELIVERED': {'reconcile'},
        }
        mapping = {
            'dispatch': 'DISPATCHED',
            'dispatched': 'DISPATCHED',
            'running': 'RUNNING',
            'verified': 'VERIFIED',
            'delivered': 'DELIVERED',
            'timeout': 'TERMINAL_NON_DELIVERED',
            'failed': 'TERMINAL_NON_DELIVERED',
            'unknown': 'TERMINAL_NON_DELIVERED',
            'reconcile': 'TERMINAL_NON_DELIVERED',
        }
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            if name not in allowed.get(state, set()):
                violations.append(f'G03_INVALID_TRANSITION_AT_{idx}:{state}->{name}')
            if name in mapping:
                state = mapping[name]
        if not trace:
            violations.append('G03_EMPTY_TRACE')
        return {'ok': len(violations) == 0, 'axiom': 'G03', 'final_state': state, 'violations': violations, 'trace_length': len(trace)}

    def check_g05(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G05: revision invalidation rejects operations referencing superseded revisions."""
        current_rev = 0
        violations: list[str] = []
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            rev = ev.get('revision')
            outcome = str(ev.get('outcome') or '').strip().lower()
            if name in ('commit_revision', 'revision_advanced', 'amendment_committed', 'revision_invalidated'):
                if not isinstance(rev, int) or rev <= current_rev:
                    violations.append(f'G05_NON_MONOTONIC_REVISION_AT_{idx}:{rev}<={current_rev}')
                else:
                    current_rev = rev
            elif name in ('use_revision', 'write', 'apply', 'read_for_action'):
                if isinstance(rev, int) and rev < current_rev:
                    if outcome not in ('rejected', 'stale', 'denied'):
                        violations.append(f'G05_STALE_REVISION_ACCEPTED_AT_{idx}:rev={rev}<current={current_rev}')
            else:
                violations.append(f'G05_UNKNOWN_EVENT_AT_{idx}:{name}')
        if not trace:
            violations.append('G05_EMPTY_TRACE')
        return {'ok': len(violations) == 0, 'axiom': 'G05', 'final_revision': current_rev, 'violations': violations, 'trace_length': len(trace)}

    def check_g06(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G06: durable -> routed -> request_included -> step_observed -> consumed -> accepted."""
        order = ('durable', 'routed', 'request_included', 'step_observed', 'consumed', 'accepted')
        pos = -1
        delivery_id: Any = None
        violations: list[str] = []
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            did = ev.get('delivery_id')
            if did is not None:
                if delivery_id is None:
                    delivery_id = did
                elif did != delivery_id:
                    violations.append(f'G06_DELIVERY_ID_MISMATCH_AT_{idx}:{did}!={delivery_id}')
            if name not in order:
                violations.append(f'G06_UNKNOWN_STAGE_AT_{idx}:{name}')
                continue
            target_idx = order.index(name)
            if target_idx != pos + 1:
                violations.append(f'G06_OUT_OF_ORDER_AT_{idx}:expected={order[pos + 1] if pos + 1 < len(order) else "DONE"},got={name}')
            pos = max(pos, target_idx)
        if not trace:
            violations.append('G06_EMPTY_TRACE')
        elif pos < order.index('accepted'):
            violations.append(f'G06_INCOMPLETE_HANDOFF:reached={order[pos] if pos >= 0 else "NONE"}')
        return {'ok': len(violations) == 0, 'axiom': 'G06', 'final_stage': order[pos] if pos >= 0 else 'NONE', 'violations': violations, 'trace_length': len(trace)}

    def check_g07(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G07: revoked secret/scope/grant must be rejected on next call."""
        revoked_targets: set[str] = set()
        violations: list[str] = []
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            target = str(ev.get('grant_id') or ev.get('secret_handle') or ev.get('scope') or 'default')
            outcome = str(ev.get('outcome') or '').strip().lower()
            if name in ('revoke', 'grant_revoked', 'secret_revoked', 'scope_revoked'):
                revoked_targets.add(target)
            elif name in ('call', 'authorize', 'resolve', 'resolve_secret', 'execute'):
                if target in revoked_targets:
                    if outcome not in ('rejected', 'denied', 'error'):
                        violations.append(f'G07_REVOKED_TARGET_ALLOWED_AT_{idx}:{target}')
                elif outcome not in ('allowed', 'ok', 'rejected', 'denied'):
                    violations.append(f'G07_INVALID_OUTCOME_AT_{idx}:{outcome}')
            else:
                violations.append(f'G07_UNKNOWN_EVENT_AT_{idx}:{name}')
        if not trace:
            violations.append('G07_EMPTY_TRACE')
        return {'ok': len(violations) == 0, 'axiom': 'G07', 'revoked_count': len(revoked_targets), 'violations': violations, 'trace_length': len(trace)}

    def check_g09(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G09: discovery is read-only; authorized execution requires active grant."""
        active_grants: set[str] = set()
        violations: list[str] = []
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            gid = str(ev.get('grant_id') or '').strip()
            outcome = str(ev.get('outcome') or '').strip().lower()
            if name in ('discover', 'tools_list'):
                if ev.get('side_effect') is True or ev.get('counted_as_execution') is True:
                    violations.append(f'G09_DISCOVERY_PRODUCED_SIDE_EFFECT_AT_{idx}')
            elif name in ('grant_issued', 'grant_authorized'):
                if gid:
                    active_grants.add(gid)
            elif name in ('grant_revoked', 'revoke'):
                active_grants.discard(gid)
            elif name in ('execute', 'call_tool'):
                is_authorized = bool(gid and gid in active_grants) and ev.get('excluded') is not True
                if not is_authorized and outcome in ('ok', 'allowed', 'succeeded'):
                    violations.append(f'G09_UNAUTHORIZED_EXECUTION_AT_{idx}')
            else:
                violations.append(f'G09_UNKNOWN_EVENT_AT_{idx}:{name}')
        if not trace:
            violations.append('G09_EMPTY_TRACE')
        return {'ok': len(violations) == 0, 'axiom': 'G09', 'violations': violations, 'trace_length': len(trace)}

    def check_g10(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G10: single owner/epoch, stale write rejected, wait quiet before release."""
        active_owner: str | None = None
        active_epoch = 0
        quiet_owners: set[str] = set()
        violations: list[str] = []
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            owner = str(ev.get('owner') or ev.get('principal') or '').strip()
            epoch = ev.get('epoch')
            outcome = str(ev.get('outcome') or '').strip().lower()
            if name in ('owner_activated', 'epoch_activated', 'handover'):
                if not isinstance(epoch, int) or epoch <= active_epoch:
                    violations.append(f'G10_NON_MONOTONIC_EPOCH_AT_{idx}:{epoch}<={active_epoch}')
                else:
                    if active_owner and owner and owner != active_owner and ev.get('previous_drained') is False:
                        violations.append(f'G10_DUAL_ACTIVE_OWNER_AT_{idx}')
                    active_epoch = epoch
                    active_owner = owner or active_owner
            elif name == 'write':
                if isinstance(epoch, int) and epoch < active_epoch:
                    if outcome not in ('rejected', 'stale', 'denied'):
                        violations.append(f'G10_STALE_EPOCH_WRITE_ACCEPTED_AT_{idx}:epoch={epoch}<{active_epoch}')
                elif owner and active_owner and owner != active_owner and outcome in ('ok', 'accepted'):
                    violations.append(f'G10_WRONG_OWNER_WRITE_ACCEPTED_AT_{idx}:{owner}!={active_owner}')
            elif name in ('attempt_quiet', 'process_quiet', 'terminated'):
                target_ref = str(ev.get('target_ref') or ev.get('attempt_id') or owner or 'default')
                quiet_owners.add(target_ref)
            elif name in ('release', 'reclaim'):
                target_ref = str(ev.get('target_ref') or ev.get('attempt_id') or owner or 'default')
                if target_ref not in quiet_owners and ev.get('quiet_confirmed') is not True:
                    violations.append(f'G10_RELEASE_BEFORE_QUIET_AT_{idx}:{target_ref}')
            else:
                violations.append(f'G10_UNKNOWN_EVENT_AT_{idx}:{name}')
        if not trace:
            violations.append('G10_EMPTY_TRACE')
        return {'ok': len(violations) == 0, 'axiom': 'G10', 'active_epoch': active_epoch, 'violations': violations, 'trace_length': len(trace)}

    def check_g13(self, trace: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """G13: honest evidence tiers; fixtures cannot promote to PROVIDER/DEVICE/PRODUCTION_PASS."""
        violations: list[str] = []
        for idx, ev in enumerate(trace):
            name = self._event_name(ev)
            claimed = str(ev.get('claimed_tier') or ev.get('evidence_level') or '').strip().upper()
            source = str(ev.get('source_tier') or ev.get('execution_kind') or '').strip().upper()
            status = str(ev.get('status') or '').strip().upper()
            if claimed in HIGH_EVIDENCE_TIERS:
                if source in LOW_EVIDENCE_TIERS or ev.get('is_fixture') is True or ev.get('mocked') is True:
                    violations.append(f'G13_DISHONEST_TIER_PROMOTION_AT_{idx}:{source}->{claimed}')
            if status in ('UNKNOWN', 'UNVERIFIED', 'WAIT_HOST', 'WAIT_AUTH') and ev.get('reported_as_pass') is True:
                violations.append(f'G13_NON_PASS_REPORTED_AS_PASS_AT_{idx}:{status}')
            if name == 'promote' and claimed in HIGH_EVIDENCE_TIERS and ev.get('real_target_readback') is not True:
                violations.append(f'G13_HIGH_TIER_WITHOUT_REAL_READBACK_AT_{idx}:{claimed}')
        if not trace:
            violations.append('G13_EMPTY_TRACE')
        return {'ok': len(violations) == 0, 'axiom': 'G13', 'violations': violations, 'trace_length': len(trace)}


@dataclass(frozen=True)
class RehearsalResult:
    ok: bool
    rehearsal_ok: bool
    readback_ok: bool
    applied_live: bool
    pre_recovery_preserved: bool
    pre_recovery_hashes: dict[str, str]
    preserved_backup_path: str | None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            'ok': self.ok,
            'rehearsal_ok': self.rehearsal_ok,
            'readback_ok': self.readback_ok,
            'applied_live': self.applied_live,
            'pre_recovery_preserved': self.pre_recovery_preserved,
            'pre_recovery_hashes': dict(self.pre_recovery_hashes),
            'preserved_backup_path': self.preserved_backup_path,
            'error': self.error,
        }


class PilotRecoveryRehearsal:
    """Isolated temp snapshot rehearsal verifying recovery + readback before live transition."""

    @staticmethod
    def _snapshot_hashes(target: Path) -> dict[str, str]:
        if target.is_file():
            return {target.name: hashlib.sha256(target.read_bytes()).hexdigest()}
        if target.is_dir():
            hashes: dict[str, str] = {}
            for p in sorted(target.rglob('*')):
                if p.is_file() and '__pycache__' not in str(p):
                    hashes[str(p.relative_to(target))] = hashlib.sha256(p.read_bytes()).hexdigest()
            return hashes
        raise FileNotFoundError(f'missing_recovery_target:{target}')

    @staticmethod
    def _copy_target(src: Path, dst: Path) -> None:
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        else:
            shutil.copytree(src, dst, dirs_exist_ok=True)

    def rehearse_and_apply(
        self,
        target_path: Path,
        *,
        rehearsal_fn: Callable[[Path], Any],
        readback_fn: Callable[[Path], bool],
        live_apply_fn: Callable[[Path], Any] | None = None,
        archive_dir: Path | None = None,
        apply_live: bool = True,
    ) -> RehearsalResult:
        target = Path(target_path).resolve()
        pre_hashes = self._snapshot_hashes(target)

        backup_path_str: str | None = None
        if archive_dir is not None:
            archive_root = Path(archive_dir).resolve()
            archive_root.mkdir(parents=True, exist_ok=True)
            backup_dst = archive_root / f'pre_recovery_{target.name}'
            self._copy_target(target, backup_dst)
            backup_path_str = str(backup_dst)

        with tempfile.TemporaryDirectory(prefix='pilot-recovery-rehearsal-') as tmp:
            temp_target = Path(tmp) / target.name
            self._copy_target(target, temp_target)

            rehearsal_ok = False
            readback_ok = False
            try:
                res = rehearsal_fn(temp_target)
                rehearsal_ok = bool(res.get('ok', True)) if isinstance(res, Mapping) else (res is not False)
                if rehearsal_ok:
                    readback_ok = bool(readback_fn(temp_target))
            except Exception as exc:
                after_rehearsal_hashes = self._snapshot_hashes(target)
                return RehearsalResult(
                    ok=False,
                    rehearsal_ok=False,
                    readback_ok=False,
                    applied_live=False,
                    pre_recovery_preserved=(after_rehearsal_hashes == pre_hashes),
                    pre_recovery_hashes=pre_hashes,
                    preserved_backup_path=backup_path_str,
                    error=f'rehearsal_exception:{exc}',
                )

            after_rehearsal_hashes = self._snapshot_hashes(target)
            if after_rehearsal_hashes != pre_hashes:
                return RehearsalResult(
                    ok=False,
                    rehearsal_ok=False,
                    readback_ok=False,
                    applied_live=False,
                    pre_recovery_preserved=False,
                    pre_recovery_hashes=pre_hashes,
                    preserved_backup_path=backup_path_str,
                    error='rehearsal_mutated_live_target',
                )

            if not (rehearsal_ok and readback_ok):
                return RehearsalResult(
                    ok=False,
                    rehearsal_ok=rehearsal_ok,
                    readback_ok=readback_ok,
                    applied_live=False,
                    pre_recovery_preserved=True,
                    pre_recovery_hashes=pre_hashes,
                    preserved_backup_path=backup_path_str,
                    error='rehearsal_or_readback_failed',
                )

        if not apply_live:
            return RehearsalResult(
                ok=True,
                rehearsal_ok=True,
                readback_ok=True,
                applied_live=False,
                pre_recovery_preserved=True,
                pre_recovery_hashes=pre_hashes,
                preserved_backup_path=backup_path_str,
            )

        live_fn = live_apply_fn or rehearsal_fn
        try:
            live_res = live_fn(target)
            live_ok = bool(live_res.get('ok', True)) if isinstance(live_res, Mapping) else (live_res is not False)
            live_readback = bool(readback_fn(target)) if live_ok else False
        except Exception as exc:
            return RehearsalResult(
                ok=False,
                rehearsal_ok=True,
                readback_ok=False,
                applied_live=True,
                pre_recovery_preserved=(backup_path_str is not None),
                pre_recovery_hashes=pre_hashes,
                preserved_backup_path=backup_path_str,
                error=f'live_apply_exception:{exc}',
            )

        return RehearsalResult(
            ok=live_ok and live_readback,
            rehearsal_ok=True,
            readback_ok=live_readback,
            applied_live=True,
            pre_recovery_preserved=(backup_path_str is not None),
            pre_recovery_hashes=pre_hashes,
            preserved_backup_path=backup_path_str,
            error=None if (live_ok and live_readback) else 'live_readback_failed',
        )


def validate_feature_acceptance_matrix(
    doc: Any,
    *,
    expected_sha: str,
    matrix_dir: Path | None = None,
    expected_feature_count: int = EXPECTED_TOTAL_FEATURE_GROUPS,
) -> dict[str, Any]:
    """Strictly validate feature_acceptance_matrix.json SHA binding, denominator, and artifact digests."""
    base_diag: dict[str, Any] = {
        'valid': False,
        'reason': 'invalid_matrix',
        'expected_sha': expected_sha,
        'actual_sha': None,
        'sha_mismatch': None,
        'artifact_hash_mismatches': [],
        'missing_artifacts': [],
        'feature_count': 0,
    }
    if not isinstance(doc, Mapping) or not isinstance(doc.get('features'), list):
        base_diag['reason'] = 'corrupted_feature_acceptance_matrix'
        return base_diag

    features = doc['features']
    base_diag['feature_count'] = len(features)
    actual_sha = str(doc.get('candidate_sha') or '').strip()
    base_diag['actual_sha'] = actual_sha or None
    if not actual_sha or actual_sha != expected_sha:
        base_diag['sha_mismatch'] = {'expected_sha': expected_sha, 'actual_sha': actual_sha or None}
        base_diag['reason'] = f"stale_feature_acceptance_matrix:{actual_sha or 'MISSING'}!={expected_sha}"
        return base_diag

    missing_artifacts: list[dict[str, Any]] = []
    artifact_hash_mismatches: list[dict[str, Any]] = []
    feature_sha_mismatches: list[str] = []

    def _check_ref(fid: str, kind: str, ref: Any) -> None:
        if isinstance(ref, Mapping):
            rel = str(ref.get('rel_path') or '').strip()
            raw_path = str(ref.get('path') or '').strip()
            if rel and matrix_dir is not None:
                target = matrix_dir / rel
            elif raw_path:
                p = Path(raw_path)
                target = p if (p.is_absolute() or matrix_dir is None) else (matrix_dir / p)
            else:
                missing_artifacts.append({'feature_id': fid, 'kind': kind, 'path': ''})
                return
            if not target.is_file():
                missing_artifacts.append({'feature_id': fid, 'kind': kind, 'path': str(target)})
                return
            expected_digest = str(ref.get('sha256') or '').strip().lower()
            actual_digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if not _SHA256_HEX_RE.match(expected_digest) or actual_digest != expected_digest:
                artifact_hash_mismatches.append({
                    'feature_id': fid,
                    'kind': kind,
                    'path': str(target),
                    'expected_sha256': expected_digest or None,
                    'actual_sha256': actual_digest,
                })
            for kf in ref.get('keyframe_refs') or ():
                _check_ref(fid, f'{kind}.keyframe', kf)
        elif isinstance(ref, str) and ref.strip():
            p = Path(ref.strip())
            target = p if (p.is_absolute() or matrix_dir is None) else (matrix_dir / p)
            if not target.is_file():
                missing_artifacts.append({'feature_id': fid, 'kind': kind, 'path': str(target)})
            else:
                artifact_hash_mismatches.append({
                    'feature_id': fid,
                    'kind': kind,
                    'path': str(target),
                    'expected_sha256': None,
                    'actual_sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
                })
        else:
            missing_artifacts.append({'feature_id': fid, 'kind': kind, 'path': str(ref)})

    seen_ids: set[str] = set()
    for item in features:
        if not isinstance(item, Mapping):
            continue
        fid = str(item.get('feature_id') or '').strip()
        if fid:
            seen_ids.add(fid)
        f_sha = str(item.get('candidate_sha') or '').strip()
        if f_sha and f_sha != expected_sha:
            feature_sha_mismatches.append(f'{fid}:{f_sha}')
        for ref_kind in ('screenshot_refs', 'recording_refs', 'transcript_refs'):
            refs = item.get(ref_kind)
            if refs is None:
                continue
            if not isinstance(refs, list):
                missing_artifacts.append({'feature_id': fid, 'kind': ref_kind, 'path': 'INVALID_LIST'})
                continue
            for ref in refs:
                _check_ref(fid, ref_kind, ref)

    base_diag['missing_artifacts'] = missing_artifacts
    base_diag['artifact_hash_mismatches'] = artifact_hash_mismatches

    if feature_sha_mismatches:
        base_diag['sha_mismatch'] = {'expected_sha': expected_sha, 'feature_mismatches': feature_sha_mismatches}
        base_diag['reason'] = f'stale_feature_acceptance_matrix_entries:{",".join(feature_sha_mismatches[:5])}'
        return base_diag
    if missing_artifacts:
        base_diag['reason'] = f'missing_matrix_artifacts:{len(missing_artifacts)}'
        return base_diag
    if artifact_hash_mismatches:
        base_diag['reason'] = f'tampered_matrix_artifacts:{len(artifact_hash_mismatches)}'
        return base_diag
    if len(seen_ids) < expected_feature_count or len(features) < expected_feature_count:
        base_diag['reason'] = f'denominator_shrunk_features:{len(seen_ids)}<{expected_feature_count}'
        return base_diag

    base_diag['valid'] = True
    base_diag['reason'] = 'ok'
    return base_diag


def validate_promotion_gate(
    receipts: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]],
    *,
    candidate_sha: str,
    gate_inventory_path: Path = DEFAULT_GATE_INVENTORY_PATH,
    required_gate_ids: Sequence[str] | None = None,
    enforce_no_surviving_mutants: bool = True,
    expected_requirement_revisions: Mapping[str, str] | None = None,
    enforce_provenance: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate candidate promotion across all required closure gates."""
    inventory = load_gate_inventory(gate_inventory_path)
    required_fields = tuple(inventory.get('required_receipt_fields') or REQUIRED_RECEIPT_FIELDS)
    inv_gate_ids = [g['id'] for g in inventory.get('gates', []) if isinstance(g, Mapping) and g.get('id')]
    target_gates = list(required_gate_ids) if required_gate_ids is not None else inv_gate_ids
    denominator_shrunk = required_gate_ids is None and len(inv_gate_ids) < EXPECTED_TOTAL_GATES

    by_gate: dict[str, list[Mapping[str, Any]]] = {}
    if isinstance(receipts, Mapping):
        for gid, rec in receipts.items():
            if isinstance(rec, Mapping):
                by_gate.setdefault(str(gid), []).append(rec)
    else:
        for rec in receipts:
            if isinstance(rec, Mapping):
                gid = str(rec.get('gate_id') or '').strip()
                if gid:
                    by_gate.setdefault(gid, []).append(rec)

    per_gate: dict[str, dict[str, Any]] = {}
    blocked_gates: list[str] = []
    reasons: list[str] = []
    if denominator_shrunk:
        reasons.append(f'FP12_DENOMINATOR_SHRUNK:{len(inv_gate_ids)}<{EXPECTED_TOTAL_GATES}')

    for gid in target_gates:
        matches = by_gate.get(gid, [])
        if not matches:
            per_gate[gid] = {
                'ok': False,
                'status': 'NOT_RUN',
                'violations': ['MISSING_RECEIPT'],
                'reason': 'no receipt submitted for required gate',
            }
            blocked_gates.append(gid)
            reasons.append(f'{gid}: MISSING_RECEIPT')
            continue

        # Every matching receipt for the gate must pass (no passing-by-averaging)
        checks = [
            validate_receipt(
                rec,
                candidate_sha=candidate_sha,
                expected_requirement_revisions=expected_requirement_revisions,
                enforce_no_surviving_mutants=enforce_no_surviving_mutants,
                required_fields=required_fields,
                enforce_provenance=enforce_provenance,
                receipt_dir=receipt_dir,
            )
            for rec in matches
        ]
        all_violations = [v for c in checks for v in c['violations']]
        gate_ok = all(c['ok'] for c in checks)
        final_status = checks[-1]['status'] if gate_ok else (
            checks[-1]['status'] if checks[-1]['status'] in NON_PROMOTABLE_STATUSES else 'FAIL'
        )
        reason_str = 'PASS' if gate_ok else '; '.join(dict.fromkeys(all_violations))
        per_gate[gid] = {
            'ok': gate_ok,
            'status': final_status,
            'violations': list(dict.fromkeys(all_violations)),
            'reason': reason_str,
            'receipt_count': len(checks),
        }
        if not gate_ok:
            blocked_gates.append(gid)
            reasons.append(f'{gid}: {reason_str}')

    return {
        'ok': len(blocked_gates) == 0 and len(target_gates) > 0 and not denominator_shrunk,
        'candidate_sha': candidate_sha,
        'total_required': len(target_gates),
        'passed_count': len(target_gates) - len(blocked_gates),
        'blocked_gates': blocked_gates,
        'reasons': reasons,
        'per_gate': per_gate,
        'denominator_shrunk': denominator_shrunk,
    }


def _default_receipt_dir() -> Path:
    base = Path(
        os.environ.get('MIMI_RUNTIME_DIR')
        or os.environ.get('MIMI_VNEXT18_RUNTIME_DIR')
        or (Path.home() / 'Dev' / 'vnext18-runtime')
    )
    return base / 'receipts'


def _current_repo_sha(repo_root: Path = ROOT) -> str:
    proc = subprocess.run(['git', '-C', str(repo_root), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else 'UNKNOWN'


def _evaluate_legacy_disk_receipts(
    *,
    receipt_dir: Path,
    candidate_sha: str,
    inventory: Mapping[str, Any],
    enforce_provenance: bool = False,
) -> dict[str, Any]:
    """Inspect real on-disk receipts without inflating legacy summaries or gaps."""
    loaded_files: dict[str, dict[str, Any]] = {}
    closure_receipts: list[dict[str, Any]] = []
    gate_dir_by_gate: dict[str, tuple[str, dict[str, Any]]] = {}
    gate_dir_errors: dict[str, tuple[str, str]] = {}

    gates_dir = receipt_dir / 'gates'
    if gates_dir.is_dir():
        for p in sorted(gates_dir.glob('*.json')):
            rel_name = f'gates/{p.name}'
            try:
                data = json.loads(p.read_text(encoding='utf-8'))
            except Exception as exc:
                loaded_files[rel_name] = {'_parse_error': str(exc)}
                gate_dir_errors[p.stem] = (rel_name, str(exc))
                continue
            if isinstance(data, dict):
                loaded_files[rel_name] = data
                gid = str(data.get('gate_id') or p.stem).strip()
                if gid:
                    gate_dir_by_gate[gid] = (rel_name, data)
            else:
                loaded_files[rel_name] = {'_parse_error': 'gate_receipt_must_be_json_object'}
                gate_dir_errors[p.stem] = (rel_name, 'gate_receipt_must_be_json_object')

    if receipt_dir.is_dir():
        for p in sorted(receipt_dir.glob('*.json')):
            if p.name == 'v18_full_closure_gates_report.json':
                continue
            try:
                data = json.loads(p.read_text(encoding='utf-8'))
            except Exception as exc:
                loaded_files[p.name] = {'_parse_error': str(exc)}
                continue
            if isinstance(data, dict):
                loaded_files[p.name] = data
                if all(k in data for k in ('gate_id', 'requirement_ref', 'execution_observation', 'status')):
                    closure_receipts.append(data)
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and 'gate_id' in item:
                        closure_receipts.append(item)

    closure_by_gate: dict[str, dict[str, Any]] = {
        str(r['gate_id']): r for r in closure_receipts if r.get('gate_id')
    }
    required_fields = tuple(inventory.get('required_receipt_fields') or REQUIRED_RECEIPT_FIELDS)

    def _sha_matches(doc: Mapping[str, Any]) -> tuple[bool, str | None]:
        doc_sha = str(doc.get('repo_head') or doc.get('worktree_head') or doc.get('candidate_sha') or '').strip()
        if not doc_sha:
            return False, None
        return (candidate_sha.startswith(doc_sha) or doc_sha == candidate_sha), doc_sha

    legacy_mapping: dict[str, str] = {
        'REL01': 'v18_repair_bench_120.json',
        'REL02': 'v18_five_model_harness.json',
        'REL03': 'v18_next_stage_reliability_bench.json',
        'KB01': 'track_a_w03_w04_t012.json',
        'RC01': 'w02_t0_closed_loop.json',
        'RC03': 't02_wpe_lima_selkies.json',
        'RC06': 't03_vault_mgrs.json',
        'RC08': 't04_ui_ios_rr.json',
        'UX06': 'v18_next_stage_cdp_ui.json',
    }

    per_gate: dict[str, dict[str, Any]] = {}
    status_counts: dict[str, int] = {}

    for gate in inventory.get('gates', []):
        gid = str(gate['id'])
        if gid in gate_dir_errors:
            rel_name, err_msg = gate_dir_errors[gid]
            entry = {
                'status': 'FAIL',
                'source_receipt': rel_name,
                'violations': ['GATE_RECEIPT_PARSE_ERROR'],
                'reason': err_msg,
            }
        elif gid in gate_dir_by_gate:
            rel_name, rec = gate_dir_by_gate[gid]
            v = validate_receipt(
                rec,
                candidate_sha=candidate_sha,
                required_fields=required_fields,
                enforce_provenance=enforce_provenance,
                receipt_dir=receipt_dir,
            )
            if v['ok']:
                st = 'PASS'
            elif v['status'] in NON_PROMOTABLE_STATUSES:
                st = v['status']
            else:
                st = 'FAIL'
            entry = {
                'status': st,
                'source_receipt': rel_name,
                'evidence_level': rec.get('evidence_level'),
                'violations': v['violations'],
            }
        elif gid in closure_by_gate:
            v = validate_receipt(
                closure_by_gate[gid],
                candidate_sha=candidate_sha,
                required_fields=required_fields,
                enforce_provenance=enforce_provenance,
                receipt_dir=receipt_dir,
            )
            st = 'PASS' if v['ok'] else (v['status'] if v['status'] in NON_PROMOTABLE_STATUSES else 'FAIL')
            entry = {
                'status': st,
                'source_receipt': 'closure_receipt',
                'violations': v['violations'],
            }
        elif gid in legacy_mapping and legacy_mapping[gid] in loaded_files:
            fname = legacy_mapping[gid]
            doc = loaded_files[fname]
            if '_parse_error' in doc:
                entry = {'status': 'FAIL', 'source_receipt': fname, 'reason': doc['_parse_error']}
            else:
                sha_ok, doc_sha = _sha_matches(doc)
                raw_status = str(doc.get('status') or doc.get('evidence_level') or '').upper()
                if gid == 'REL03':
                    bundles = (doc.get('historical_recovery_audit') or {}).get('external_bundles') or []
                    missing_b = [b.get('bundle_id') for b in bundles if b.get('status') == 'MISSING_ARCHIVE']
                    if missing_b:
                        entry = {
                            'status': 'MISSING_ARCHIVE',
                            'source_receipt': fname,
                            'doc_sha': doc_sha,
                            'sha_matches_head': sha_ok,
                            'missing_archives': missing_b,
                            'reason': 'legacy receipt reports MISSING_ARCHIVE external bundles and lacks 18-field closure receipt',
                        }
                    else:
                        entry = {'status': 'UNVERIFIED', 'source_receipt': fname, 'doc_sha': doc_sha, 'sha_matches_head': sha_ok}
                elif gid == 'REL02':
                    arms = doc.get('mimi_native_harness_arms') or []
                    arm_items = (
                        [{'arm_id': k, **v} if isinstance(v, Mapping) else {'arm_id': k, 'status': str(v)} for k, v in arms.items()]
                        if isinstance(arms, Mapping)
                        else list(arms)
                    )
                    wait_arms = [
                        a.get('arm_id') for a in arm_items
                        if isinstance(a, Mapping) and str(a.get('status') or '').startswith('WAIT_')
                    ]
                    entry = {
                        'status': 'WAIT_HOST' if wait_arms else 'UNVERIFIED',
                        'source_receipt': fname,
                        'doc_sha': doc_sha,
                        'sha_matches_head': sha_ok,
                        'wait_arms': wait_arms,
                        'reason': 'host auth/model gaps or stale candidate_sha; lacks 18-field closure receipt',
                    }
                elif 'GAP' in raw_status or 'ENV_NOTE' in raw_status or 'WAIT' in raw_status:
                    entry = {
                        'status': 'WAIT_HOST',
                        'source_receipt': fname,
                        'doc_sha': doc_sha,
                        'sha_matches_head': sha_ok,
                        'raw_status': raw_status,
                        'reason': 'legacy receipt reports host/environment gaps and lacks 18-field closure receipt',
                    }
                else:
                    entry = {
                        'status': 'UNVERIFIED',
                        'source_receipt': fname,
                        'doc_sha': doc_sha,
                        'sha_matches_head': sha_ok,
                        'raw_status': raw_status or 'LEGACY_SCHEMA',
                        'reason': 'legacy receipt missing 18-field closure contract or matching current candidate_sha',
                    }
        else:
            entry = {
                'status': 'NOT_RUN',
                'source_receipt': None,
                'reason': 'no execution receipt on disk for this gate',
            }

        per_gate[gid] = entry
        st = entry['status']
        status_counts[st] = status_counts.get(st, 0) + 1

    denominator_shrunk = len(per_gate) < EXPECTED_TOTAL_GATES
    all_passed = (
        status_counts.get('PASS', 0) == len(per_gate)
        and len(per_gate) >= EXPECTED_TOTAL_GATES
        and not denominator_shrunk
    )
    report: dict[str, Any] = {
        'schema': 'v18-full-closure-gates-report/1',
        'generated_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'candidate_sha': candidate_sha,
        'receipt_dir': str(receipt_dir),
        'promotion_ok': all_passed,
        'total_gates': len(per_gate),
        'expected_total_gates': EXPECTED_TOTAL_GATES,
        'denominator_shrunk': denominator_shrunk,
        'status_counts': status_counts,
        'files_scanned': sorted(loaded_files.keys()),
        'per_gate': per_gate,
    }
    if denominator_shrunk:
        report['denominator_error'] = f'FP12_DENOMINATOR_SHRUNK:{len(per_gate)}<{EXPECTED_TOTAL_GATES}'
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Evaluate VNext18 Full Closure Gates from runtime receipts.')
    parser.add_argument('--receipt-dir', type=Path, default=_default_receipt_dir())
    parser.add_argument('--output', type=Path, default=None)
    parser.add_argument('--gate-inventory', type=Path, default=DEFAULT_GATE_INVENTORY_PATH)
    parser.add_argument('--candidate-sha', type=str, default=None)
    parser.add_argument('--strict', action='store_true', help='Exit non-zero unless all gates PASS.')
    args = parser.parse_args(list(argv) if argv is not None else None)

    inventory = load_gate_inventory(args.gate_inventory)
    cand_sha = args.candidate_sha or _current_repo_sha(ROOT)
    report = _evaluate_legacy_disk_receipts(
        receipt_dir=args.receipt_dir,
        candidate_sha=cand_sha,
        inventory=inventory,
    )
    out_path = args.output or (args.receipt_dir / 'v18_full_closure_gates_report.json')
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({
        'schema': report['schema'],
        'candidate_sha': report['candidate_sha'],
        'promotion_ok': report['promotion_ok'],
        'total_gates': report['total_gates'],
        'status_counts': report['status_counts'],
        'output': str(out_path),
    }, ensure_ascii=False, indent=2))
    if args.strict and not report['promotion_ok']:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
