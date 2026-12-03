"""69-Gate 18-Field Verification Runner for VNext18 Full Closure & Retirement.

Executes real test suites, retirement guards, VPS allowlist bundle builds,
CI audits, and host/live-receipt probes, emitting standardized 18-field
closure receipts under ``<receipt_dir>/gates/<GATE_ID>.json`` for all 69 gates
(40 core/AC/KB/REL/RC/UX/RET + 29 launch durability/OTA/auth/commercial L/U/A/BZ)
and regenerating ``v18_full_closure_gates_report.json`` without status inflation.
"""
from __future__ import annotations

import argparse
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
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / 'core'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import closure_gates as cg  # noqa: E402
from engineering.parallel_control import retirement_guard as rg  # noqa: E402

REQUIREMENT_REVISION = '2026-11-29/v18-full-closure-static-gate-extension/1'
ORACLE_IDENTITY = 'verifier:independent-closure-runner:t01-t04'
ORACLE_VERSION = 'v18-closure-runner/1'
IMPLEMENTER_IDENTITY = 'worker:v18-implementation'

_PYTEST_NUM_RE = {
    'passed': re.compile(r'(\d+)\s+passed\b'),
    'failed': re.compile(r'(\d+)\s+failed\b'),
    'errors': re.compile(r'(\d+)\s+errors?\b'),
    'skipped': re.compile(r'(\d+)\s+skipped\b'),
    'subtests': re.compile(r'(\d+)\s+subtests?\s+passed\b'),
}
_NODE_PASS_RE = re.compile(r'(?:^|\s)(?:ℹ|#)\s+pass\s+(\d+)\b', re.MULTILINE)
_NODE_FAIL_RE = re.compile(r'(?:^|\s)(?:ℹ|#)\s+fail\s+(\d+)\b', re.MULTILINE)
_NODE_TESTS_RE = re.compile(r'(?:^|\s)(?:ℹ|#)\s+tests\s+(\d+)\b', re.MULTILINE)
_NODE_SKIP_RE = re.compile(r'(?:^|\s)(?:ℹ|#)\s+skipped\s+(\d+)\b', re.MULTILINE)


def _resolve_runtime_dir() -> Path:
    return Path(
        os.environ.get('MIMI_RUNTIME_DIR')
        or os.environ.get('MIMI_VNEXT18_RUNTIME_DIR')
        or (Path.home() / 'Dev' / 'vnext18-runtime')
    )


def _resolve_python_bin() -> str:
    candidate = _resolve_runtime_dir() / 'venv' / 'bin' / 'python'
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return sys.executable


def _resolve_node_bin() -> str:
    found = shutil.which('node')
    if found:
        return found
    local_node = Path.home() / '.local' / 'bin' / 'node'
    if local_node.is_file() and os.access(local_node, os.X_OK):
        return str(local_node)
    return 'node'


def _build_pythonpath(repo_root: Path) -> str:
    parts = [
        str(repo_root),
        str(repo_root / 'core'),
        str(repo_root / 'frontend'),
        str(repo_root / 'deploy' / 'hermes' / 'plugins'),
    ]
    existing = os.environ.get('PYTHONPATH', '')
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


def _parse_pytest_summary(output: str, returncode: int) -> dict[str, int]:
    passed = int((_PYTEST_NUM_RE['passed'].search(output) or [0, 0])[1])
    failed = int((_PYTEST_NUM_RE['failed'].search(output) or [0, 0])[1])
    errors = int((_PYTEST_NUM_RE['errors'].search(output) or [0, 0])[1])
    skipped = int((_PYTEST_NUM_RE['skipped'].search(output) or [0, 0])[1])
    subtests = int((_PYTEST_NUM_RE['subtests'].search(output) or [0, 0])[1])
    total = passed + failed + errors + subtests
    if returncode != 0 and failed == 0 and errors == 0:
        errors = 1
    return {
        'executed_assertions': total,
        'passed': passed + subtests,
        'failed': failed,
        'errors': errors,
        'skipped_count': skipped,
    }


def _parse_node_summary(output: str, returncode: int) -> dict[str, int]:
    passed = sum(int(m.group(1)) for m in _NODE_PASS_RE.finditer(output))
    failed = sum(int(m.group(1)) for m in _NODE_FAIL_RE.finditer(output))
    tests = sum(int(m.group(1)) for m in _NODE_TESTS_RE.finditer(output))
    skipped = sum(int(m.group(1)) for m in _NODE_SKIP_RE.finditer(output))
    if returncode != 0 and failed == 0:
        failed = 1
    return {
        'executed_assertions': max(tests, passed + failed),
        'passed': passed,
        'failed': failed,
        'errors': 0,
        'skipped_count': skipped,
    }


def _run_cmd(
    cache: dict[tuple[str, ...], dict[str, Any]],
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    kind: str,
    timeout: int = 180,
) -> dict[str, Any]:
    key = (kind, str(cwd), *cmd)
    if key in cache:
        return dict(cache[key])

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            env=dict(env),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
        rc = proc.returncode
        stdout = proc.stdout or ''
        stderr = proc.stderr or ''
        combined = (stdout + '\n' + stderr).strip()
    except Exception as exc:
        rc = 1
        stdout = ''
        stderr = str(exc)
        combined = stderr

    duration_ms = int((time.monotonic() - t0) * 1000)
    if kind == 'pytest':
        counts = _parse_pytest_summary(combined, rc)
    elif kind == 'node':
        counts = _parse_node_summary(combined, rc)
    else:
        counts = {
            'executed_assertions': 1,
            'passed': 1 if rc == 0 else 0,
            'failed': 0 if rc == 0 else 1,
            'errors': 0,
            'skipped_count': 0,
        }

    tail_source = stdout.strip() if stdout.strip() else combined
    if rc != 0 and stderr.strip() and stderr.strip() not in tail_source:
        tail_source = (tail_source + '\n' + stderr.strip()).strip()
    full_output = f'$ {" ".join(cmd)}\n[exit_code={rc}]\n{stdout}'.strip()
    if stderr.strip():
        full_output = f'{full_output}\n[stderr]\n{stderr.strip()}'.strip()
    res = {
        'command': ' '.join(cmd),
        'exit_code': rc,
        'duration_ms': duration_ms,
        'stdout': stdout,
        'stderr': stderr,
        'full_output': full_output,
        'output_tail': '\n'.join(tail_source.splitlines()[-12:]),
        **counts,
    }
    cache[key] = res
    return dict(res)


def _read_json_safe(path: Path) -> tuple[bool, Any]:
    if not path.is_file():
        return False, None
    try:
        return True, json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return False, None


def _combine_runs(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    commands = [str(r['command']) for r in runs]
    exit_code = 0 if all(r.get('exit_code') == 0 for r in runs) else 1
    executed_assertions = sum(int(r.get('executed_assertions', 0)) for r in runs)
    passed = sum(int(r.get('passed', 0)) for r in runs)
    failed = sum(int(r.get('failed', 0)) for r in runs)
    errors = sum(int(r.get('errors', 0)) for r in runs)
    skipped_count = sum(int(r.get('skipped_count', 0)) for r in runs)
    duration_ms = sum(int(r.get('duration_ms', 0)) for r in runs)
    tails = [str(r.get('output_tail') or '') for r in runs if r.get('output_tail')]
    full_chunks = [str(r.get('full_output') or r.get('output_tail') or '') for r in runs if (r.get('full_output') or r.get('output_tail'))]
    return {
        'command': ' && '.join(commands),
        'exit_code': exit_code,
        'executed_assertions': executed_assertions,
        'passed': passed,
        'failed': failed,
        'errors': errors,
        'skipped_count': skipped_count,
        'duration_ms': duration_ms,
        'full_output': '\n===\n'.join(full_chunks),
        'output_tail': '\n---\n'.join(tails)[-2000:],
    }


def _git_status_porcelain(repo_root: Path) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            ['git', '-C', str(repo_root), 'status', '--porcelain'],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
        return proc.returncode == 0, proc.stdout.strip()
    except Exception:
        return False, ''


def _compute_verifier_isolation(
    repo_root: Path,
    receipt_dir: Path,
    *,
    implementer: str,
    verifier: str,
    oracle_owner: str,
    self_attested: bool = False,
    pre_git_porcelain: str | None = None,
) -> dict[str, Any]:
    """Compute verifier_isolated strictly from identity, self-attestation, and repo cleanliness/RO checks."""
    imp_norm = implementer.strip().lower()
    ver_norm = verifier.strip().lower()
    own_norm = oracle_owner.strip().lower()
    identity_distinct = bool(imp_norm and ver_norm and own_norm and ver_norm != imp_norm and own_norm != imp_norm)
    not_self_attested = not bool(self_attested)

    git_ok, post_porcelain = _git_status_porcelain(repo_root)
    working_tree_clean = git_ok and (post_porcelain == '')
    read_only_repo_check = git_ok and (pre_git_porcelain is None or post_porcelain == pre_git_porcelain)

    repo_resolved = repo_root.resolve()
    rdir_resolved = receipt_dir.resolve()
    receipt_dir_outside_repo = (
        rdir_resolved != repo_resolved
        and not str(rdir_resolved).startswith(str(repo_resolved) + os.sep)
    )

    isolated = bool(
        identity_distinct
        and not_self_attested
        and git_ok
        and working_tree_clean
        and read_only_repo_check
        and receipt_dir_outside_repo
    )
    return {
        'verifier_isolated': isolated,
        'details': {
            'identity_distinct': identity_distinct,
            'not_self_attested': not_self_attested,
            'git_status_checked': git_ok,
            'working_tree_clean': working_tree_clean,
            'read_only_repo_check': read_only_repo_check,
            'receipt_dir_outside_repo': receipt_dir_outside_repo,
        },
    }


def _make_receipt(
    *,
    gate_id: str,
    candidate_sha: str,
    attempt_id: str,
    status: str,
    evidence_level: str,
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
    evidence_refs: Sequence[str],
    observation: Mapping[str, Any],
    command: str,
    gate_group: str,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    req_prefix = 'RETIREMENT' if gate_id.startswith('RET') else 'FULL_CLOSURE'
    obs = {
        'executed': True,
        'command': command,
        'implementer': IMPLEMENTER_IDENTITY,
        'verifier': ORACLE_IDENTITY,
        'oracle_owner': ORACLE_IDENTITY,
        **dict(observation),
    }
    rec = {
        'requirement_ref': f'{req_prefix}:{gate_id}',
        'requirement_revision': REQUIREMENT_REVISION,
        'gate_id': gate_id,
        'case_id': f'V18-{gate_id}-CLOSURE',
        'candidate_sha': candidate_sha,
        'artifact_identity': f'assisthub-vnext18:{gate_id}:{candidate_sha[:12]}',
        'environment': f'host:{sys.platform}',
        'attempt_id': attempt_id,
        'expected': dict(expected),
        'actual': dict(actual),
        'oracle_identity': ORACLE_IDENTITY,
        'oracle_version': ORACLE_VERSION,
        'evidence_level': evidence_level,
        'evidence_refs': list(evidence_refs),
        'execution_observation': obs,
        'status': status,
        'reproducibility': {
            'deterministic': True,
            'command': command,
        },
        'downstream_impact': {
            'gate_group': gate_group,
            'blocks_promotion': status != 'PASS',
        },
    }
    if rec['status'] == 'PASS':
        validation = cg.validate_receipt(
            rec,
            candidate_sha=candidate_sha,
            enforce_provenance=True,
            receipt_dir=receipt_dir,
        )
        if not validation['ok']:
            rec['status'] = 'FAIL'
            rec['actual'] = {
                **dict(actual),
                'receipt_validation_violations': validation['violations'],
            }
            rec['downstream_impact']['blocks_promotion'] = True
    return rec


def _evaluate_vps_bundle_probe(python_bin: str, repo_root: Path, env: Mapping[str, str]) -> dict[str, Any]:
    script = repo_root / 'tools' / 'public_release' / 'build_vps_deploy_bundle.py'
    if not script.is_file():
        return {
            'command': f'{python_bin} tools/public_release/build_vps_deploy_bundle.py',
            'exit_code': 1,
            'executed_assertions': 1,
            'passed': 0,
            'failed': 1,
            'errors': 0,
            'skipped_count': 0,
            'duration_ms': 0,
            'full_output': 'missing tools/public_release/build_vps_deploy_bundle.py',
            'output_tail': 'missing tools/public_release/build_vps_deploy_bundle.py',
        }
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='v18-vps-bundle-') as tmp:
        tmp_path = Path(tmp)
        tar_path = tmp_path / 'vps-bundle.tar.gz'
        manifest_path = tmp_path / 'vps-manifest.json'
        build_proc = subprocess.run(
            [
                python_bin,
                str(script),
                '--repo-root',
                str(repo_root),
                '--output',
                str(tar_path),
                '--manifest-out',
                str(manifest_path),
            ],
            cwd=str(repo_root),
            env=dict(env),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
        verify_rc = 1
        verify_out = ''
        verify_err = ''
        if build_proc.returncode == 0 and tar_path.is_file():
            verify_proc = subprocess.run(
                [python_bin, str(script), '--verify-tar', str(tar_path)],
                cwd=str(repo_root),
                env=dict(env),
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=60,
            )
            verify_rc = verify_proc.returncode
            verify_out = verify_proc.stdout.strip()
            verify_err = verify_proc.stderr.strip()
        ok = build_proc.returncode == 0 and verify_rc == 0
        duration_ms = int((time.monotonic() - t0) * 1000)
        full_output = (
            f'build_rc={build_proc.returncode}\n{build_proc.stdout}\n{build_proc.stderr}\n'
            f'verify_rc={verify_rc}\n{verify_out}\n{verify_err}'
        ).strip()
        return {
            'command': f'{python_bin} tools/public_release/build_vps_deploy_bundle.py --repo-root . --output <temp> --verify-tar <temp>',
            'exit_code': 0 if ok else 1,
            'executed_assertions': 2,
            'passed': (1 if build_proc.returncode == 0 else 0) + (1 if verify_rc == 0 else 0),
            'failed': (0 if build_proc.returncode == 0 else 1) + (0 if verify_rc == 0 else 1),
            'errors': 0,
            'skipped_count': 0,
            'duration_ms': duration_ms,
            'full_output': full_output,
            'output_tail': f'build={build_proc.stdout.strip()} verify={verify_out}',
        }


def _evidence_level_for_status(final_status: str, pass_level: str) -> str:
    if final_status == 'PASS':
        return pass_level
    return {
        'WAIT_HOST': 'HOST_PROBE',
        'WAIT_PROVIDER': 'PROVIDER_PROBE',
        'WAIT_COMMERCIAL': 'COMMERCIAL_PROBE',
        'WAIT_REFERRAL': 'REFERRAL_PROBE',
        'WAIT_AUTH': 'AUTH_PROBE',
        'PARTIAL_OBSERVED': 'PARTIAL_SOAK_PROBE',
        'UNVERIFIED': 'HOST_PROBE',
        'MISSING_ARCHIVE': 'ARCHIVE_AUDIT',
    }.get(final_status, 'CI_GUARD')


def _validate_external_receipt(doc: Any, *, expected_sha: str) -> dict[str, Any]:
    """Verify an external supporting receipt is present and bound to expected_sha."""
    if doc is None or not isinstance(doc, Mapping):
        return {
            'valid': False,
            'stale': False,
            'actual_sha': None,
            'expected_sha': expected_sha,
            'reason': 'missing_or_invalid_supporting_receipt',
        }
    actual_sha = str(doc.get('candidate_sha') or doc.get('repo_head') or doc.get('worktree_head') or '').strip()
    if not actual_sha:
        return {
            'valid': False,
            'stale': True,
            'actual_sha': None,
            'expected_sha': expected_sha,
            'reason': f'stale_supporting_receipt:MISSING!={expected_sha}',
        }
    if actual_sha != expected_sha:
        return {
            'valid': False,
            'stale': True,
            'actual_sha': actual_sha,
            'expected_sha': expected_sha,
            'reason': f'stale_supporting_receipt:{actual_sha}!={expected_sha}',
        }
    return {
        'valid': True,
        'stale': False,
        'actual_sha': actual_sha,
        'expected_sha': expected_sha,
        'reason': 'ok',
    }


def _evaluate_ret02_web_entry(*, code_ok: bool, guest_doc: Any, product_doc: Any,
                              expected_sha: str, receipt_dir: Path, repo_root: Path = ROOT) -> dict[str, Any]:
    """Keep isolated guest transport and authenticated product entry as separate assertions."""
    from tools.acceptance.check_web_browser_entry import validate_evidence

    guest_check = _validate_external_receipt(guest_doc, expected_sha=expected_sha)
    guest = guest_doc if isinstance(guest_doc, Mapping) else {}
    guest_ready = bool(
        guest_check['valid']
        and guest.get('live_wpe_e2e_navigation_and_input') is True
        and guest.get('live_guest_currently_running') is True
        and (guest.get('guest_probe') or {}).get('wpe_ready') is True
        and (guest.get('live_wpe_e2e_evidence') or {}).get('ok') is True
    )
    product = validate_evidence(product_doc, expected_sha=expected_sha, receipt_dir=receipt_dir, repo_root=repo_root)
    if not code_ok:
        status, reason = 'FAIL', 'legacy_browser_retirement_check_failed'
    elif product['status'] == 'FAIL':
        status, reason = 'FAIL', product['reason']
    elif not guest_check['valid']:
        status, reason = 'UNVERIFIED', guest_check['reason']
    elif not guest_ready:
        status, reason = 'UNVERIFIED', 'isolated_guest_wpe_e2e_not_verified'
    else:
        status, reason = product['status'], product['reason']
    return {'status': status, 'reason': reason,
            'product_entry_connected': product['product_entry_connected'],
            'fixed_running_build_verified': product['fixed_running_build_verified'],
            'isolated_guest_transport_verified': guest_ready,
            'wpe_probe_validation': guest_check, 'web_product_validation': product}


def _load_feature_acceptance_matrix(
    rdir: Path,
    *,
    expected_sha: str,
) -> tuple[Path | None, dict[str, Mapping[str, Any]], dict[str, Any]]:
    """Load and strictly validate feature_acceptance_matrix.json for expected_sha."""
    candidates = [
        rdir.parent / 'acceptance' / 'v18-final-closure' / 'feature_acceptance_matrix.json',
        rdir / 'feature_acceptance_matrix.json',
    ]
    for cand in candidates:
        if not cand.exists():
            continue
        ok, doc = _read_json_safe(cand)
        if not ok:
            return cand, {}, {
                'valid': False,
                'reason': 'corrupted_feature_acceptance_matrix',
                'expected_sha': expected_sha,
                'actual_sha': None,
                'sha_mismatch': None,
                'artifact_hash_mismatches': [],
                'missing_artifacts': [],
                'feature_count': 0,
                'matrix_path': str(cand),
            }
        diag = cg.validate_feature_acceptance_matrix(
            doc,
            expected_sha=expected_sha,
            matrix_dir=cand.parent,
        )
        diag['matrix_path'] = str(cand)
        if not diag['valid']:
            return cand, {}, diag
        by_id: dict[str, Mapping[str, Any]] = {}
        for item in doc['features']:
            if isinstance(item, Mapping) and item.get('feature_id'):
                by_id[str(item['feature_id'])] = item
        return cand, by_id, diag

    return None, {}, {
        'valid': False,
        'reason': 'missing_feature_acceptance_matrix',
        'expected_sha': expected_sha,
        'actual_sha': None,
        'sha_mismatch': None,
        'artifact_hash_mismatches': [],
        'missing_artifacts': [],
        'feature_count': 0,
        'matrix_path': None,
    }


_SHORTCUT_TRANSPORTS = frozenset({
    'deepseek_http_direct',
    'codex_cli_oauth_session',
    'agy_cli_quota',
    'custom_transport',
    'http_direct',
})
_REQUIRED_FIVE_ARMS = ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash')
_FORMAL_REL02_MIN_DENOMINATOR = 1600
_REL02_PARTIAL_REASON = (
    'diagnostic_and_holdout_passed_but_formal_unified_mimi_native_harness_and_full_1600_400_1000_denominator_incomplete'
)


def evaluate_rel02_five_model_contract(
    five_model_real_doc: Any,
    *,
    expected_sha: str,
    pytest_run: Mapping[str, Any],
    holdout_doc: Any = None,
) -> dict[str, Any]:
    """Strictly judge REL02 across diagnostic, holdout, and formal Mimi-native full-denominator tiers."""
    ext_check = _validate_external_receipt(five_model_real_doc, expected_sha=expected_sha)
    arm_details: dict[str, dict[str, Any]] = {}
    wait_auth_arms: list[str] = []
    failed_or_partial_arms: list[str] = []
    shortcut_arms: dict[str, str] = {}
    non_unified_arms: list[str] = []

    if isinstance(five_model_real_doc, Mapping):
        raw_arms = five_model_real_doc.get('mimi_native_harness_arms')
        arm_iter: list[tuple[str, Mapping[str, Any]]] = []
        if isinstance(raw_arms, Mapping):
            arm_iter = [(str(k), v) for k, v in raw_arms.items() if isinstance(v, Mapping)]
        elif isinstance(raw_arms, list):
            arm_iter = [(str(a.get('arm_id') or idx), a) for idx, a in enumerate(raw_arms) if isinstance(a, Mapping)]

        for arm_id, arm in arm_iter:
            st = str(arm.get('status') or 'UNKNOWN').upper()
            tk = str(arm.get('transport_kind') or '').strip()
            applicable = int(arm.get('applicable') or 0)
            executed = int(arm.get('executed') or 0)
            passed = int(arm.get('passed') or 0)
            failed = int(arm.get('failed') or 0)
            safe_waits = int(arm.get('safe_waits') or 0)
            arm_details[arm_id] = {
                'status': st,
                'transport_kind': tk or None,
                'applicable': applicable,
                'executed': executed,
                'passed': passed,
                'failed': failed,
                'safe_waits': safe_waits,
                'strict_pass_rate': arm.get('strict_pass_rate'),
                'avg_latency_ms': arm.get('avg_latency_ms'),
                'total_latency_ms': arm.get('total_latency_ms'),
                'cost': arm.get('cost_estimate') or arm.get('cost'),
            }
            if st.startswith('WAIT_'):
                wait_auth_arms.append(arm_id)
            elif st != 'PASS' or applicable <= 0 or passed != applicable or failed > 0 or executed != applicable:
                failed_or_partial_arms.append(arm_id)

            if tk in _SHORTCUT_TRANSPORTS or not tk:
                shortcut_arms[arm_id] = tk or 'MISSING_TRANSPORT_KIND'
                non_unified_arms.append(arm_id)
            elif 'mimi_native' not in tk.lower():
                non_unified_arms.append(arm_id)

    missing_arms = [a for a in _REQUIRED_FIVE_ARMS if a not in arm_details]
    all_five_present = len(missing_arms) == 0 and len(arm_details) == 5
    diag_all_pass = all_five_present and not wait_auth_arms and not failed_or_partial_arms

    if not isinstance(five_model_real_doc, Mapping) or not ext_check['valid']:
        diagnostic_status = 'UNVERIFIED'
    elif diag_all_pass:
        diagnostic_status = 'PASS'
    elif wait_auth_arms and not failed_or_partial_arms:
        diagnostic_status = 'WAIT_AUTH'
    else:
        diagnostic_status = 'FAIL'

    holdout_source = holdout_doc if isinstance(holdout_doc, Mapping) else (
        five_model_real_doc.get('independent_holdout_5arm') if isinstance(five_model_real_doc, Mapping) else None
    )
    if isinstance(holdout_source, Mapping):
        holdout_check = _validate_external_receipt(holdout_source, expected_sha=expected_sha) if 'repo_head' in holdout_source or 'candidate_sha' in holdout_source else ext_check
        holdout_status = str(holdout_source.get('status') or ('UNVERIFIED' if not holdout_check['valid'] else 'UNKNOWN')).upper()
        if not holdout_check['valid']:
            holdout_status = 'UNVERIFIED'
    else:
        holdout_status = 'NOT_RUN'

    min_applicable = min((a['applicable'] for a in arm_details.values()), default=0)
    full_denominator_complete = (
        all_five_present
        and min_applicable >= _FORMAL_REL02_MIN_DENOMINATOR
        and bool(isinstance(five_model_real_doc, Mapping) and five_model_real_doc.get('sealed_blind_holdout_verified'))
    )
    unified_native_harness = all_five_present and not shortcut_arms and not non_unified_arms

    tests_ok = pytest_run.get('exit_code') == 0 and pytest_run.get('passed', 0) > 0
    formal_contract_ok = (
        tests_ok
        and ext_check['valid']
        and diag_all_pass
        and unified_native_harness
        and full_denominator_complete
    )

    if not tests_ok:
        rel02_status = 'FAIL'
        reason = 'five_model_harness_pytest_failed'
    elif not isinstance(five_model_real_doc, Mapping):
        rel02_status = 'UNVERIFIED'
        reason = 'missing_five_model_e2e_real_receipt'
    elif not ext_check['valid']:
        rel02_status = 'UNVERIFIED'
        reason = ext_check['reason']
    elif wait_auth_arms:
        rel02_status = 'WAIT_AUTH'
        reason = f'arms_wait_auth:{",".join(wait_auth_arms)}'
    elif failed_or_partial_arms or missing_arms:
        rel02_status = 'FAIL'
        reason = f'arms_failed_or_missing:{",".join(failed_or_partial_arms + missing_arms)}'
    elif formal_contract_ok:
        rel02_status = 'PASS'
        reason = 'formal_unified_mimi_native_harness_and_full_denominator_passed'
    else:
        rel02_status = 'PARTIAL_OBSERVED'
        reason = _REL02_PARTIAL_REASON

    return {
        'status': rel02_status,
        'reason': reason,
        'diagnostic_status': diagnostic_status,
        'product_entry_connected': formal_contract_ok,
        'entry_point_kind': 'mimi_native_harness' if unified_native_harness else 'heterogeneous_cli_and_http_diagnostic',
        'ext_check': ext_check,
        'actual': {
            'pytest_exit_code': pytest_run.get('exit_code'),
            'source_receipt': 'v18_five_model_e2e_real.json',
            'receipt_sha_validation': ext_check,
            'diagnostic_status': diagnostic_status,
            'diagnostic_e2e_5arm': {
                'status': diagnostic_status,
                'suite': five_model_real_doc.get('suite') if isinstance(five_model_real_doc, Mapping) else None,
                'arm_statuses': arm_details,
            },
            'independent_holdout_5arm': {
                'status': holdout_status,
            },
            'formal_rel02_contract': {
                'status': rel02_status,
                'unified_mimi_native_harness': unified_native_harness,
                'shortcut_transports': shortcut_arms,
                'non_unified_arms': non_unified_arms,
                'missing_arms': missing_arms,
                'min_applicable_denominator': min_applicable,
                'required_min_denominator': _FORMAL_REL02_MIN_DENOMINATOR,
                'full_denominator_complete': full_denominator_complete,
            },
            'arm_statuses': arm_details,
            'wait_arms': wait_auth_arms,
            'partial_or_fail_arms': failed_or_partial_arms,
            'reason': reason,
        },
    }


def verify_all_69_gates(
    *,
    repo_root: Path = ROOT,
    receipt_dir: Path | None = None,
    candidate_sha: str | None = None,
    allow_retired_dirs: bool = False,
) -> dict[str, Any]:
    """Execute real checks for all 69 gates and write 18-field receipts under gates/."""
    root = Path(repo_root).resolve()
    rdir = Path(receipt_dir).resolve() if receipt_dir is not None else cg._default_receipt_dir()
    gates_dir = rdir / 'gates'
    logs_dir = rdir / 'logs'
    gates_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    sha = candidate_sha or cg._current_repo_sha(root)
    _, pre_porcelain = _git_status_porcelain(root)
    inventory = cg.load_gate_inventory()
    python_bin = _resolve_python_bin()
    node_bin = _resolve_node_bin()
    env = dict(os.environ)
    env['PYTHONPATH'] = _build_pythonpath(root)
    env['PYTHONDONTWRITEBYTECODE'] = '1'

    cmd_cache: dict[tuple[str, ...], dict[str, Any]] = {}
    attempt_suffix = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())

    def pytest_run(args: Sequence[str]) -> dict[str, Any]:
        return _run_cmd(cmd_cache, [python_bin, '-m', 'pytest', *args, '-q'], cwd=root, env=env, kind='pytest')

    def node_run(files: Sequence[str]) -> dict[str, Any]:
        return _run_cmd(
            cmd_cache,
            [node_bin, '--test', *files],
            cwd=root / 'frontend',
            env=env,
            kind='node',
        )

    def rg_run(*, include_retired_dirs_check: bool) -> dict[str, Any]:
        cmd = [python_bin, '-m', 'engineering.parallel_control.retirement_guard', '--repo-root', str(root), '--strict']
        if not include_retired_dirs_check:
            cmd.append('--allow-retired-dirs')
        res = _run_cmd(cmd_cache, cmd, cwd=root, env=env, kind='guard')
        try:
            parsed = json.loads(res['stdout'])
            checks = parsed.get('checks') or {}
            res['executed_assertions'] = max(1, len(checks))
            res['passed'] = sum(1 for c in checks.values() if isinstance(c, Mapping) and c.get('ok'))
            res['failed'] = len(parsed.get('violations') or [])
            res['parsed_verdict'] = parsed
        except Exception:
            pass
        return res

    def v17m_run(subcmd: str) -> dict[str, Any]:
        res = _run_cmd(
            cmd_cache,
            [python_bin, 'tools/public_release/v17m_ci_audit.py', subcmd, '--source-root', str(root)],
            cwd=root,
            env=env,
            kind='ci_audit',
        )
        try:
            parsed = json.loads(res['stdout'])
            res['executed_assertions'] = max(1, len(parsed.get('targets', parsed.get('checks', {'ok': True}))))
            res['passed'] = res['executed_assertions'] if parsed.get('ok') else 0
            res['failed'] = 0 if parsed.get('ok') else 1
        except Exception:
            pass
        return res

    # Inspect live on-disk receipts / probes with strict expected_sha binding
    _, kb_doc = _read_json_safe(rdir / 'v18_kb_771_disposition.json')
    _, repair_doc = _read_json_safe(rdir / 'v18_repair_bench_120.json')
    _, five_model_real_doc = _read_json_safe(rdir / 'v18_five_model_e2e_real.json')
    _, five_model_holdout_doc = _read_json_safe(rdir / 'v18_five_model_holdout.json')
    _, rel_bench_doc = _read_json_safe(rdir / 'v18_next_stage_reliability_bench.json')
    _, rc02_doc = _read_json_safe(rdir / 'v18_rc02_277_services_disposition.json')
    _, wpe_probe_doc = _read_json_safe(rdir / 'v18_ret02_live_guest_wpe_probe.json')
    _, lima_doc = _read_json_safe(rdir / 'v18_rc03_live_lima_readback.json')
    _, ux_cdp_doc = _read_json_safe(rdir / 'v18_ux01_ux08_cdp_ergonomics.json')
    _, next_cdp_doc = _read_json_safe(rdir / 'v18_next_stage_cdp_ui.json')
    _, human_study_doc = _read_json_safe(rdir / 'v18_human_usability_study.json')
    _, l04_soak_doc = _read_json_safe(rdir / 'v18_l04_real_soak.json')
    l01_l03_path = rdir / 'v18_l01_l03_virtual_endurance.json'
    _, l01_l03_doc = _read_json_safe(l01_l03_path)
    mcp_icon_path = rdir / 'v18_mcp_brand_icon_audit.json'
    _, mcp_icon_doc = _read_json_safe(mcp_icon_path)

    kb_check = _validate_external_receipt(kb_doc, expected_sha=sha)
    repair_check = _validate_external_receipt(repair_doc, expected_sha=sha)
    rc02_check = _validate_external_receipt(rc02_doc, expected_sha=sha)
    wpe_check = _validate_external_receipt(wpe_probe_doc, expected_sha=sha)
    lima_check = _validate_external_receipt(lima_doc, expected_sha=sha)
    ux_cdp_check = _validate_external_receipt(ux_cdp_doc, expected_sha=sha)
    next_cdp_check = _validate_external_receipt(next_cdp_doc, expected_sha=sha)
    l04_check = _validate_external_receipt(l04_soak_doc, expected_sha=sha)
    l01_l03_check = _validate_external_receipt(l01_l03_doc, expected_sha=sha) if l01_l03_path.exists() else None
    mcp_icon_check = _validate_external_receipt(mcp_icon_doc, expected_sha=sha) if mcp_icon_path.exists() else None
    human_study_check = _validate_external_receipt(human_study_doc, expected_sha=sha) if (rdir / 'v18_human_usability_study.json').exists() else None

    matrix_path, feature_by_id, matrix_diag = _load_feature_acceptance_matrix(rdir, expected_sha=sha)
    matrix_fail_or_unverified = (
        'FAIL'
        if str(matrix_diag.get('reason') or '').startswith(('corrupted_', 'tampered_', 'missing_matrix_artifacts', 'denominator_shrunk'))
        else 'UNVERIFIED'
    )

    fdesetup_res = _run_cmd(cmd_cache, ['fdesetup', 'status'], cwd=root, env=env, kind='host_probe', timeout=15)
    xcrun_res = _run_cmd(
        cmd_cache,
        ['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'],
        cwd=root,
        env=env,
        kind='host_probe',
        timeout=15,
    )
    vps_bundle_res = _evaluate_vps_bundle_probe(python_bin, root, env)
    strict_rg = rg_run(include_retired_dirs_check=not allow_retired_dirs)

    written_receipts: dict[str, dict[str, Any]] = {}
    ac05_mutation_status: str | None = None

    def record(
        gid: str,
        *,
        run: Mapping[str, Any],
        entry_point_kind: str,
        product_entry_connected: bool,
        status: str | None = None,
        evidence_level: str = 'CONTROLLED_PASS',
        expected: Mapping[str, Any] | None = None,
        actual: Mapping[str, Any] | None = None,
        evidence_refs: Sequence[str] = (),
        gate_group: str = 'closure',
        mutation_checked: bool = False,
        surviving_mutants: Sequence[str] | None = None,
        mutant_results: Sequence[Mapping[str, Any]] | None = None,
        extra_obs: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        rc_ok = (
            run.get('exit_code') == 0
            and run.get('executed_assertions', 0) > 0
            and run.get('passed', 0) > 0
            and run.get('failed', 0) == 0
            and run.get('errors', 0) == 0
            and run.get('skipped_count', 0) == 0
        )
        final_status = status if status is not None else ('PASS' if rc_ok else 'FAIL')
        final_ev_level = _evidence_level_for_status(final_status, evidence_level)

        log_path = logs_dir / f'{gid}.log'
        log_body = str(run.get('full_output') or run.get('output_tail') or f"$ {run.get('command', '')}\n[exit_code={run.get('exit_code', 1)}]")
        log_path.write_text(log_body + '\n', encoding='utf-8')
        log_sha256 = hashlib.sha256(log_path.read_bytes()).hexdigest()

        iso = _compute_verifier_isolation(
            root,
            rdir,
            implementer=IMPLEMENTER_IDENTITY,
            verifier=ORACLE_IDENTITY,
            oracle_owner=ORACLE_IDENTITY,
            self_attested=False,
            pre_git_porcelain=pre_porcelain,
        )

        obs: dict[str, Any] = {
            'executed': True,
            'provenance_checked': True,
            'executed_assertions': int(run.get('executed_assertions', 0)),
            'passed': int(run.get('passed', 0)),
            'failed': int(run.get('failed', 0)),
            'errors': int(run.get('errors', 0)),
            'skipped_count': int(run.get('skipped_count', 0)),
            'exit_code': int(run.get('exit_code', 1)),
            'duration_ms': int(run.get('duration_ms', 0)),
            'output_tail': str(run.get('output_tail') or ''),
            'execution_log_path': str(log_path),
            'execution_log_sha256': log_sha256,
            'verifier_isolated': iso['verifier_isolated'],
            'verifier_isolation': iso['details'],
            'product_entry_connected': bool(product_entry_connected),
            'entry_point_kind': entry_point_kind,
            'mutation_checked': bool(mutation_checked),
        }
        if mutation_checked:
            obs['surviving_mutants'] = list(surviving_mutants or ())
            if mutant_results is not None:
                obs['mutant_results'] = [dict(m) for m in mutant_results]
        elif ac05_mutation_status == 'PASS':
            obs['ac05_mutation_receipt_ref'] = 'gates/AC05.json'
            obs['ac05_mutation_status'] = ac05_mutation_status
        elif ac05_mutation_status is not None:
            obs['ac05_mutation_status'] = ac05_mutation_status

        if extra_obs:
            obs.update(dict(extra_obs))

        rec = _make_receipt(
            gate_id=gid,
            candidate_sha=sha,
            attempt_id=f'verify-{gid}-{attempt_suffix}',
            status=final_status,
            evidence_level=final_ev_level,
            expected=expected or {'exit_code': 0, 'executed_assertions_gt': 0, 'failed': 0},
            actual=actual or {
                'exit_code': obs['exit_code'],
                'executed_assertions': obs['executed_assertions'],
                'passed': obs['passed'],
                'failed': obs['failed'],
                'skipped_count': obs['skipped_count'],
            },
            evidence_refs=list(evidence_refs) or [f'cmd://{gid}'],
            observation=obs,
            command=str(run.get('command') or ''),
            gate_group=gate_group,
            receipt_dir=rdir,
        )
        (gates_dir / f'{gid}.json').write_text(json.dumps(rec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        written_receipts[gid] = rec
        return rec

    def _run_ok(r: Mapping[str, Any]) -> bool:
        return r.get('exit_code') == 0 and r.get('passed', 0) > 0 and r.get('failed', 0) == 0 and r.get('errors', 0) == 0

    # --- AC05 first so non-AC05 gates can reference verified current-SHA AC05 receipt ---
    ac05_run = pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', '-k', 'All12FalsePositiveMutantsTests'])
    ac05_ok = _run_ok(ac05_run)
    ac05_mutant_results = [
        {
            'mutant_id': fp_id,
            'killed': ac05_ok,
            'survived': not ac05_ok,
            'test_suite': 'All12FalsePositiveMutantsTests',
        }
        for fp_id in cg.FP_CLASSES
    ]
    ac05_rec = record(
        'AC05',
        run=ac05_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=ac05_ok,
        evidence_refs=['engineering/parallel_control/closure_gates.py', 'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py'],
        gate_group='AC',
        mutation_checked=True,
        surviving_mutants=[] if ac05_ok else list(cg.FP_CLASSES),
        mutant_results=ac05_mutant_results,
    )
    ac05_mutation_status = ac05_rec['status']

    # --- AC01 - AC04, AC06 - AC08 ---
    ac01_run = pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', '-k', 'RequiredReceiptFieldsAndAC01ToAC08Tests'])
    record(
        'AC01',
        run=ac01_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=_run_ok(ac01_run),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'docs/plans/2026-11-28-v18-ios-testflight-motion/FULL_CLOSURE_GATES.json'],
        gate_group='AC',
    )
    ac02_run = pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_ci_registration.py'])
    record(
        'AC02',
        run=ac02_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=_run_ok(ac02_run),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_ci_registration.py'],
        gate_group='AC',
    )
    ac03_run = pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_t0_unified_controller.py'])
    record(
        'AC03',
        run=ac03_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(ac03_run),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_t0_unified_controller.py'],
        gate_group='AC',
    )
    ac04_run = pytest_run(['engineering/parallel_control/tests/test_ci_registration.py', 'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py'])
    record(
        'AC04',
        run=ac04_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=_run_ok(ac04_run),
        evidence_refs=['.github/scripts/run_required_tests.py', 'engineering/parallel_control/tests/test_ci_registration.py'],
        gate_group='AC',
    )
    ac06_run = pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', '-k', 'ControllerClosureGateEnforcementTests'])
    record(
        'AC06',
        run=ac06_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(ac06_run),
        evidence_refs=['engineering/parallel_control/t0_unified_controller.py', 'engineering/parallel_control/store.py'],
        gate_group='AC',
    )
    ac07_run = pytest_run(['engineering/parallel_control/tests/test_v18_mgrs_invariants.py', 'deploy/mimi_cli/tests/test_v18_kb_full_closure.py'])
    record(
        'AC07',
        run=ac07_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(ac07_run),
        evidence_refs=['engineering/parallel_control/mgrs_coverage_matrix.py', 'engineering/parallel_control/tests/test_v18_mgrs_invariants.py'],
        gate_group='AC',
    )
    ac08_run = pytest_run([
        'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py',
        'engineering/parallel_control/tests/test_t0_unified_controller.py',
        'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py',
    ])
    record(
        'AC08',
        run=ac08_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(ac08_run),
        evidence_refs=['engineering/parallel_control/closure_gates.py', 'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py'],
        gate_group='AC',
    )

    # --- KB01 - KB03 ---
    kb_run = pytest_run(['deploy/mimi_cli/tests/test_v18_kb_full_closure.py'])
    kb_inv_ok = (
        isinstance(kb_doc, Mapping)
        and kb_doc.get('import_mode') == 'FULL_ARCHIVE'
        and kb_doc.get('total_records') == 771
        and kb_doc.get('raw_verified_records') == 771
    )
    if not _run_ok(kb_run):
        kb01_status = 'FAIL'
    elif not kb_check['valid']:
        kb01_status = 'UNVERIFIED'
    elif not kb_inv_ok:
        kb01_status = 'FAIL'
    else:
        kb01_status = 'PASS'
    record(
        'KB01',
        run=kb_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=(kb01_status == 'PASS'),
        status=kb01_status,
        expected={'pytest_exit_code': 0, 'import_mode': 'FULL_ARCHIVE', 'total_records': 771, 'raw_verified_records': 771, 'candidate_sha': sha},
        actual={
            'pytest_exit_code': kb_run['exit_code'],
            'import_mode': kb_doc.get('import_mode') if isinstance(kb_doc, Mapping) else None,
            'total_records': kb_doc.get('total_records') if isinstance(kb_doc, Mapping) else None,
            'raw_verified_records': kb_doc.get('raw_verified_records') if isinstance(kb_doc, Mapping) else None,
            'reason': kb_check['reason'],
            'supporting_receipt_validation': kb_check,
        },
        evidence_refs=['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'receipt://v18_kb_771_disposition.json'],
        gate_group='KB',
    )
    kb02_run = pytest_run(['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'deploy/mimi_cli/tests/test_v18_w03_maintenance.py'])
    record(
        'KB02',
        run=kb02_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(kb02_run),
        evidence_refs=['deploy/mimi_cli/mimi_maintenance_daemon.py', 'deploy/mimi_cli/tests/test_v18_kb_full_closure.py'],
        gate_group='KB',
    )
    kb03_run = pytest_run([
        'deploy/mimi_cli/tests/test_v18_kb_full_closure.py',
        'engineering/parallel_control/tests/test_v18_t0_12_eval.py',
        'deploy/mimi_cli/tests/test_v18_w04_run_control_risks.py',
    ])
    record(
        'KB03',
        run=kb03_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(kb03_run),
        evidence_refs=['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'engineering/parallel_control/tests/test_v18_t0_12_eval.py'],
        gate_group='KB',
    )

    # --- REL01 - REL03 ---
    rel01_run = pytest_run(['engineering/parallel_control/tests/test_v18_repair_bench.py'])
    if not _run_ok(rel01_run):
        rel01_status = 'FAIL'
    elif not repair_check['valid']:
        rel01_status = 'UNVERIFIED'
    else:
        rel01_status = 'PASS'
    record(
        'REL01',
        run=rel01_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=(rel01_status == 'PASS'),
        status=rel01_status,
        actual={
            'pytest_exit_code': rel01_run['exit_code'],
            'executed_assertions': rel01_run['executed_assertions'],
            'repair_bench_summary': repair_doc.get('summary') if isinstance(repair_doc, Mapping) else None,
            'reason': repair_check['reason'],
            'supporting_receipt_validation': repair_check,
        },
        evidence_refs=['engineering/parallel_control/repair_bench.py', 'engineering/parallel_control/tests/test_v18_repair_bench.py', 'receipt://v18_repair_bench_120.json'],
        gate_group='REL',
    )

    rel02_run = pytest_run(['engineering/parallel_control/tests/test_v18_five_model_harness.py'])
    rel02_eval = evaluate_rel02_five_model_contract(
        five_model_real_doc,
        expected_sha=sha,
        pytest_run=rel02_run,
        holdout_doc=five_model_holdout_doc,
    )
    record(
        'REL02',
        run=rel02_run,
        entry_point_kind=rel02_eval['entry_point_kind'],
        product_entry_connected=rel02_eval['product_entry_connected'],
        status=rel02_eval['status'],
        expected={
            'all_5_arms_unified_mimi_native_harness': True,
            'full_1600_400_1000_denominator': True,
            'candidate_sha': sha,
            'pytest_exit_code': 0,
        },
        actual=rel02_eval['actual'],
        evidence_refs=['engineering/parallel_control/mimi_native_eval_runner.py', 'receipt://v18_five_model_e2e_real.json'],
        gate_group='REL',
    )

    # REL03: MUST remain MISSING_ARCHIVE when raw 1600/400/MCP-500 archives are absent
    bundles = ((rel_bench_doc or {}).get('historical_recovery_audit') or {}).get('external_bundles') or []
    missing_bundles = [b.get('bundle_id') for b in bundles if isinstance(b, Mapping) and b.get('status') == 'MISSING_ARCHIVE']
    recovered_bundles = [b.get('bundle_id') for b in bundles if isinstance(b, Mapping) and b.get('status') == 'FULL_ARCHIVE_RECOVERED']
    rel03_has_missing = bool(missing_bundles) or not isinstance(rel_bench_doc, Mapping)
    rel03_run = {
        'command': 'inspect v18_next_stage_reliability_bench.json historical_recovery_audit',
        'exit_code': 0,
        'executed_assertions': max(1, len(bundles)),
        'passed': len(recovered_bundles),
        'failed': len(missing_bundles),
        'errors': 0,
        'skipped_count': 0,
        'duration_ms': 1,
        'full_output': f'recovered={recovered_bundles}\nmissing={missing_bundles}',
        'output_tail': f'recovered={recovered_bundles} missing={missing_bundles}',
    }
    record(
        'REL03',
        run=rel03_run,
        entry_point_kind='archive_audit',
        product_entry_connected=False,
        status='MISSING_ARCHIVE' if rel03_has_missing else 'UNVERIFIED',
        expected={'raw_1600_400_500_archives_present': True, 'v17r_771_full_archive_recovered': True},
        actual={
            'recovered_bundles': recovered_bundles,
            'v17r_771_status': 'FULL_ARCHIVE_RECOVERED' if 'V17R-evidence-handoff-20261127.zip' in recovered_bundles else 'UNKNOWN',
            'missing_archives': missing_bundles or ['historical_1600_non_blind', 'historical_400_blind_and_27_fail_5_unverified', 'historical_500_mcp_layer_a'],
        },
        evidence_refs=['receipt://v18_next_stage_reliability_bench.json', 'receipt://v18_kb_771_disposition.json'],
        gate_group='REL',
    )

    # --- RC01 - RC08 ---
    rc01_run = pytest_run(['deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py', 'engineering/parallel_control/tests/test_t0_unified_controller.py'])
    record(
        'RC01',
        run=rc01_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(rc01_run),
        evidence_refs=['engineering/parallel_control/t0_unified_controller.py', 'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py'],
        gate_group='RC',
    )
    rc02_run = pytest_run(['deploy/mimi_cli/tests/test_v18_native_services_and_level0_api.py'])
    rc02_inv_ok = (
        isinstance(rc02_doc, Mapping)
        and rc02_doc.get('total_candidates') == 277
        and rc02_doc.get('omitted_candidates') == []
    )
    if not _run_ok(rc02_run):
        rc02_status = 'FAIL'
    elif not rc02_check['valid']:
        rc02_status = 'UNVERIFIED'
    elif mcp_icon_check is not None and not mcp_icon_check['valid']:
        rc02_status = 'UNVERIFIED'
    elif not rc02_inv_ok:
        rc02_status = 'FAIL'
    else:
        rc02_status = 'PASS'
    record(
        'RC02',
        run=rc02_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=(rc02_status == 'PASS'),
        status=rc02_status,
        expected={'pytest_exit_code': 0, 'total_candidates': 277, 'omitted_candidates': [], 'candidate_sha': sha},
        actual={
            'pytest_exit_code': rc02_run['exit_code'],
            'total_candidates': rc02_doc.get('total_candidates') if isinstance(rc02_doc, Mapping) else None,
            'counts': rc02_doc.get('counts') if isinstance(rc02_doc, Mapping) else None,
            'reason': (mcp_icon_check['reason'] if (mcp_icon_check and not mcp_icon_check['valid']) else rc02_check['reason']),
            'supporting_receipt_validation': rc02_check,
        },
        evidence_refs=['deploy/mimi_cli/native_service_registry.py', 'receipt://v18_rc02_277_services_disposition.json'],
        gate_group='RC',
    )

    rc03_tests = pytest_run(['adapters/browser_runtime/tests/test_v18_track_b_wpe.py', 'deploy/mimi_cli/tests/test_v18_wpe_lima_gui.py', 'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py'])
    live_wpe_ready = bool(
        isinstance(wpe_probe_doc, Mapping)
        and wpe_probe_doc.get('live_wpe_e2e_navigation_and_input') is True
        and wpe_probe_doc.get('live_guest_currently_running') is True
        and ((wpe_probe_doc.get('guest_probe') or {}).get('wpe_ready') is True)
        and ((wpe_probe_doc.get('live_wpe_e2e_evidence') or {}).get('ok') is True)
    )
    live_lima_ready = bool(
        isinstance(lima_doc, Mapping)
        and lima_doc.get('status') == 'PASS'
        and ((lima_doc.get('probe') or {}).get('readback_matched') is True)
    )
    if rc03_tests['exit_code'] != 0:
        rc03_status = 'FAIL'
        rc03_reason = 'rc03_tests_failed'
    elif (wpe_probe_doc is not None and not wpe_check['valid']) or (lima_doc is not None and not lima_check['valid']):
        rc03_status = 'UNVERIFIED'
        rc03_reason = wpe_check['reason'] if (wpe_probe_doc is not None and not wpe_check['valid']) else lima_check['reason']
    elif live_wpe_ready and live_lima_ready and wpe_check['valid'] and lima_check['valid']:
        rc03_status = 'PASS'
        rc03_reason = 'live_guest_wpe_e2e_and_lima_ready'
    else:
        rc03_status = 'WAIT_HOST'
        rc03_reason = str((wpe_probe_doc or {}).get('host_recheck_reason') or 'lima_mimi_v18_guest_absent_or_e2e_not_verified')
    record(
        'RC03',
        run=rc03_tests,
        entry_point_kind='live_lima_wpe_guest',
        product_entry_connected=(rc03_status == 'PASS'),
        status=rc03_status,
        expected={'pytest_exit_code': 0, 'live_guest_wpe_e2e_navigation_and_input': True, 'live_lima_readback_pass': True, 'candidate_sha': sha},
        actual={
            'pytest_exit_code': rc03_tests['exit_code'],
            'live_guest_wpe_e2e_ready': live_wpe_ready,
            'live_lima_readback_ready': live_lima_ready,
            'wpe_probe_validation': wpe_check,
            'lima_readback_validation': lima_check,
            'prior_0713_binary_probe_wpe_ready': bool(isinstance(wpe_probe_doc, Mapping) and ((wpe_probe_doc.get('guest_probe') or {}).get('wpe_ready') is True)),
            'reason': rc03_reason,
            'lima_readback_status': lima_doc.get('status') if isinstance(lima_doc, Mapping) else None,
        },
        evidence_refs=[
            'adapters/browser_runtime/tests/test_v18_track_b_wpe.py',
            'deploy/mimi_cli/tests/test_v18_wpe_lima_gui.py',
            'receipt://v18_ret02_live_guest_wpe_probe.json',
            'receipt://v18_rc03_live_lima_readback.json',
        ],
        gate_group='RC',
    )
    rc04_run = pytest_run(['deploy/mimi_cli/tests/test_v18_workshop_collaboration.py', 'deploy/mimi_cli/tests/test_v18_rc_wiring_closure.py'])
    record(
        'RC04',
        run=rc04_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(rc04_run),
        evidence_refs=['deploy/mimi_cli/mimi_workshop.py', 'deploy/mimi_cli/tests/test_v18_workshop_collaboration.py'],
        gate_group='RC',
    )
    rc05_run = pytest_run(['deploy/mimi_cli/tests/test_v18_cloud_onboarding.py', 'deploy/mimi_cli/tests/test_v18_native_services_and_level0_api.py'])
    record(
        'RC05',
        run=rc05_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(rc05_run),
        evidence_refs=['deploy/mimi_cli/level0_api.py', 'deploy/mimi_cli/tests/test_v18_cloud_onboarding.py'],
        gate_group='RC',
    )

    rc06_tests = pytest_run(['deploy/mimi_cli/tests/test_v18_mac_confidential.py', 'deploy/mimi_cli/tests/test_v18_payment_sandbox_mgrs.py'])
    filevault_on = fdesetup_res['exit_code'] == 0 and 'filevault is on' in fdesetup_res['stdout'].lower()
    if rc06_tests['exit_code'] != 0:
        rc06_status = 'FAIL'
    elif filevault_on:
        rc06_status = 'PASS'
    else:
        rc06_status = 'UNVERIFIED'
    record(
        'RC06',
        run=rc06_tests,
        entry_point_kind='host_probe',
        product_entry_connected=(rc06_status == 'PASS'),
        status=rc06_status,
        expected={'pytest_exit_code': 0, 'filevault_on': True},
        actual={
            'pytest_exit_code': rc06_tests['exit_code'],
            'fdesetup_status': fdesetup_res['stdout'].strip() or fdesetup_res['output_tail'],
            'filevault_on': filevault_on,
        },
        evidence_refs=['deploy/mimi_cli/payment_sandbox.py', 'deploy/mimi_cli/tests/test_v18_mac_confidential.py'],
        gate_group='RC',
    )

    rc07_run = _combine_runs([
        pytest_run([
            'deploy/mimi_cli/tests/test_mimi_skill_features.py',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py',
            'deploy/mimi_cli/tests/test_v18_workshop_collaboration.py',
        ]),
        node_run(['tests/v18_commerce_payment_genui.test.mjs', 'tests/v18_ux01_ux08_ergonomics.test.mjs']),
    ])
    record(
        'RC07',
        run=rc07_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(rc07_run),
        evidence_refs=[
            'deploy/mimi_cli/tests/test_mimi_skill_features.py',
            'frontend/tests/v18_commerce_payment_genui.test.mjs',
        ],
        gate_group='RC',
    )

    rc08_tests = _combine_runs([
        pytest_run(['tests/test_public_release.py', 'tests/test_release_export_closure.py']),
        v17m_run('payload-closure'),
    ])
    ios_sdk_present = (
        xcrun_res['exit_code'] == 0
        and bool(xcrun_res['stdout'].strip())
        and Path('/Applications/Xcode.app').is_dir()
    )
    if rc08_tests['exit_code'] != 0:
        rc08_status = 'FAIL'
    elif ios_sdk_present:
        rc08_status = 'PASS'
    else:
        rc08_status = 'WAIT_HOST'
    record(
        'RC08',
        run=rc08_tests,
        entry_point_kind='host_probe',
        product_entry_connected=(rc08_status == 'PASS'),
        status=rc08_status,
        expected={'pytest_and_audit_exit_code': 0, 'iphoneos_sdk_present': True},
        actual={
            'pytest_and_audit_exit_code': rc08_tests['exit_code'],
            'iphoneos_sdk_present': ios_sdk_present,
            'xcrun_output': xcrun_res['output_tail'],
        },
        evidence_refs=['tools/public_release/export_candidate.py', 'tools/public_release/v17m_ci_audit.py'],
        gate_group='RC',
    )

    # --- UX01 - UX08 ---
    ux01_run = _combine_runs([
        node_run(['tests/v18_uf_design_motion_ic_mo05.test.mjs']),
        pytest_run(['tools/public_release/tests/test_frontend_shape.py']),
    ])
    if not _run_ok(ux01_run):
        ux01_status = 'FAIL'
    elif mcp_icon_check is not None and not mcp_icon_check['valid']:
        ux01_status = 'UNVERIFIED'
    else:
        ux01_status = 'PASS'
    record(
        'UX01',
        run=ux01_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=(ux01_status == 'PASS'),
        status=ux01_status,
        actual={
            'exit_code': ux01_run['exit_code'],
            'reason': mcp_icon_check['reason'] if (mcp_icon_check and not mcp_icon_check['valid']) else 'ok',
        },
        evidence_refs=['frontend/web/shell/main.js', 'frontend/tests/v18_uf_design_motion_ic_mo05.test.mjs'],
        gate_group='UX',
    )

    ux02_run = node_run(['tests/v18_ux01_ux08_ergonomics.test.mjs'])
    if not _run_ok(ux02_run):
        ux02_status = 'FAIL'
    elif not ux_cdp_check['valid']:
        ux02_status = 'UNVERIFIED'
    elif ux_cdp_doc.get('status') != 'PASS':
        ux02_status = 'FAIL'
    else:
        ux02_status = 'PASS'
    record(
        'UX02',
        run=ux02_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(ux02_status == 'PASS'),
        status=ux02_status,
        actual={
            'node_exit_code': ux02_run['exit_code'],
            'reason': ux_cdp_check['reason'],
            'supporting_receipt_validation': ux_cdp_check,
        },
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs', 'receipt://v18_ux01_ux08_cdp_ergonomics.json'],
        gate_group='UX',
    )

    ux03_run = node_run(['tests/v18_ux01_ux08_ergonomics.test.mjs'])
    ux03_cdp_ok = isinstance(ux_cdp_doc, Mapping) and bool((ux_cdp_doc.get('continuityCheck') or {}).get('draftRestoredExact'))
    if not _run_ok(ux03_run):
        ux03_status = 'FAIL'
    elif not ux_cdp_check['valid']:
        ux03_status = 'UNVERIFIED'
    elif not ux03_cdp_ok:
        ux03_status = 'FAIL'
    else:
        ux03_status = 'PASS'
    record(
        'UX03',
        run=ux03_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(ux03_status == 'PASS'),
        status=ux03_status,
        actual={
            'node_exit_code': ux03_run['exit_code'],
            'draft_restored_exact': ux03_cdp_ok,
            'reason': ux_cdp_check['reason'],
            'supporting_receipt_validation': ux_cdp_check,
        },
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs', 'receipt://v18_ux01_ux08_cdp_ergonomics.json'],
        gate_group='UX',
    )

    ux04_vps = (ux_cdp_doc or {}).get('viewports') if isinstance(ux_cdp_doc, Mapping) else {}
    ux04_cdp_ok = all(
        isinstance(ux04_vps.get(k), Mapping) and ux04_vps[k].get('minW', 0) >= 44 and ux04_vps[k].get('minH', 0) >= 44
        for k in ('tablet1024', 'phone390', 'phone375')
    )
    if not _run_ok(ux03_run):
        ux04_status = 'FAIL'
    elif not ux_cdp_check['valid']:
        ux04_status = 'UNVERIFIED'
    elif not ux04_cdp_ok:
        ux04_status = 'FAIL'
    else:
        ux04_status = 'PASS'
    record(
        'UX04',
        run=ux03_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(ux04_status == 'PASS'),
        status=ux04_status,
        actual={
            'node_exit_code': ux03_run['exit_code'],
            'viewports_ok': ux04_cdp_ok,
            'reason': ux_cdp_check['reason'],
            'supporting_receipt_validation': ux_cdp_check,
        },
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs', 'receipt://v18_ux01_ux08_cdp_ergonomics.json'],
        gate_group='UX',
    )

    ux05_run = node_run(['tests/v18_commerce_payment_genui.test.mjs', 'tests/v18_ux01_ux08_ergonomics.test.mjs'])
    record(
        'UX05',
        run=ux05_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=_run_ok(ux05_run),
        evidence_refs=['frontend/tests/v18_commerce_payment_genui.test.mjs', 'frontend/tests/v18_ux01_ux08_ergonomics.test.mjs'],
        gate_group='UX',
    )

    ux06_run = node_run(['tests/v18_themes_motion_rr.test.mjs', 'tests/v18_uf_design_motion_ic_mo05.test.mjs'])
    if not _run_ok(ux06_run):
        ux06_status = 'FAIL'
    elif not next_cdp_check['valid']:
        ux06_status = 'UNVERIFIED'
    elif mcp_icon_check is not None and not mcp_icon_check['valid']:
        ux06_status = 'UNVERIFIED'
    elif next_cdp_doc.get('status') != 'PASS':
        ux06_status = 'FAIL'
    else:
        ux06_status = 'PASS'
    record(
        'UX06',
        run=ux06_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(ux06_status == 'PASS'),
        status=ux06_status,
        actual={
            'node_exit_code': ux06_run['exit_code'],
            'reason': (mcp_icon_check['reason'] if (mcp_icon_check and not mcp_icon_check['valid']) else next_cdp_check['reason']),
            'supporting_receipt_validation': next_cdp_check,
        },
        evidence_refs=['frontend/tests/v18_themes_motion_rr.test.mjs', 'receipt://v18_next_stage_cdp_ui.json'],
        gate_group='UX',
    )

    ux07_run = node_run(['tests/v18_ux01_ux08_ergonomics.test.mjs', 'tests/v18_themes_motion_rr.test.mjs'])
    ux07_cdp_ok = (
        isinstance(ux_cdp_doc, Mapping) and ux_cdp_doc.get('status') == 'PASS'
        and isinstance(next_cdp_doc, Mapping) and next_cdp_doc.get('status') == 'PASS'
    )
    if not _run_ok(ux07_run):
        ux07_status = 'FAIL'
    elif not ux_cdp_check['valid'] or not next_cdp_check['valid']:
        ux07_status = 'UNVERIFIED'
    elif not ux07_cdp_ok:
        ux07_status = 'FAIL'
    else:
        ux07_status = 'PASS'
    record(
        'UX07',
        run=ux07_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(ux07_status == 'PASS'),
        status=ux07_status,
        actual={
            'node_exit_code': ux07_run['exit_code'],
            'ux_cdp_validation': ux_cdp_check,
            'next_cdp_validation': next_cdp_check,
            'reason': ux_cdp_check['reason'] if not ux_cdp_check['valid'] else next_cdp_check['reason'],
        },
        evidence_refs=['receipt://v18_ux01_ux08_cdp_ergonomics.json', 'receipt://v18_next_stage_cdp_ui.json'],
        gate_group='UX',
    )

    ux08_human_ok = (
        isinstance(human_study_doc, Mapping)
        and (human_study_check is None or human_study_check['valid'])
        and human_study_doc.get('status') == 'PASS'
        and human_study_doc.get('human_study_completed') is True
    )
    if ux03_run['exit_code'] != 0:
        ux08_status = 'FAIL'
        ux08_reason = 'automated_ux_baseline_failed'
    elif human_study_check is not None and not human_study_check['valid']:
        ux08_status = 'UNVERIFIED'
        ux08_reason = human_study_check['reason']
    elif ux08_human_ok:
        ux08_status = 'PASS'
        ux08_reason = 'human_study_completed'
    else:
        ux08_status = 'WAIT_HOST'
        ux08_reason = 'real_human_usability_study_not_run'
    record(
        'UX08',
        run=ux03_run,
        entry_point_kind='host_probe',
        product_entry_connected=(ux08_status == 'PASS'),
        status=ux08_status,
        expected={'automated_ux_baseline_pass': True, 'real_human_usability_study_completed': True},
        actual={
            'automated_ux_exit_code': ux03_run['exit_code'],
            'real_human_usability_study_completed': ux08_human_ok,
            'reason': ux08_reason,
        },
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs'],
        gate_group='UX',
    )

    # --- RET01 - RET10 ---
    ret_anti_tests = pytest_run(['engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'])
    rg_checks = (strict_rg.get('parsed_verdict') or {}).get('checks') or {}

    ret01_run = _combine_runs([strict_rg, ret_anti_tests])
    record(
        'RET01',
        run=ret01_run,
        entry_point_kind='real_cli_subprocess',
        product_entry_connected=_run_ok(ret01_run),
        evidence_refs=['engineering/parallel_control/retirement_guard.py', 'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'],
        gate_group='RET',
    )

    ret02_tests = pytest_run(['adapters/browser_runtime/tests/test_v18_track_b_wpe.py', 'adapters/browser_runtime/tests/test_v18_ret02_ret03_wpe_retirement.py'])
    ret02_code_ok = bool((rg_checks.get('agent_browser_wpe_only') or {}).get('ok')) and ret02_tests['exit_code'] == 0
    web_entry_dir = rdir / 'ret02-web-browser'
    _, web_entry_doc = _read_json_safe(web_entry_dir / 'v18_ret02_web_browser_entry.json')
    ret02_eval = _evaluate_ret02_web_entry(
        code_ok=ret02_code_ok, guest_doc=wpe_probe_doc, product_doc=web_entry_doc,
        expected_sha=sha, receipt_dir=web_entry_dir, repo_root=root,
    )
    record(
        'RET02',
        run=ret02_tests,
        entry_point_kind='authenticated_web_host_api',
        product_entry_connected=ret02_eval['product_entry_connected'],
        status=ret02_eval['status'],
        expected={'legacy_browser_retired_in_code': True, 'live_guest_wpe_e2e_navigation_and_input': True,
                  'authenticated_web_product_target_readback': True, 'fixed_running_build_verified': True, 'candidate_sha': sha},
        actual={'code_retirement_ok': ret02_code_ok, **ret02_eval},
        evidence_refs=['adapters/browser_runtime/engine.py', 'deploy/mimi_cli/mimi_vm_runtime.py',
                       'receipt://v18_ret02_live_guest_wpe_probe.json',
                       'receipt://ret02-web-browser/v18_ret02_web_browser_entry.json'],
        gate_group='RET',
    )

    ret03_rg = rg_run(include_retired_dirs_check=False)
    ret03_ok = bool((rg_checks.get('browser_requirements') or {}).get('ok')) and ret03_rg['exit_code'] == 0 and ret_anti_tests['exit_code'] == 0
    record(
        'RET03',
        run=_combine_runs([ret03_rg, ret_anti_tests]),
        entry_point_kind='real_cli_subprocess',
        product_entry_connected=ret03_ok,
        status='PASS' if ret03_ok else 'FAIL',
        evidence_refs=['requirements-convergence.txt', 'requirements-dev-browser-tests.txt', 'engineering/parallel_control/retirement_guard.py'],
        gate_group='RET',
    )

    ret04_archive_present = (root / 'docs' / 'history' / 'retirement-20261129').is_dir()
    ret04_ok = (
        bool((rg_checks.get('canonical_authorities') or {}).get('ok'))
        and bool((rg_checks.get('retired_trees') or {}).get('ok'))
        and ret04_archive_present
        and ret_anti_tests['exit_code'] == 0
    )
    record(
        'RET04',
        run=_combine_runs([strict_rg, ret_anti_tests]),
        entry_point_kind='real_cli_subprocess',
        product_entry_connected=ret04_ok,
        status='PASS' if ret04_ok else 'FAIL',
        evidence_refs=['docs/history/retirement-20261129', 'engineering/parallel_control/retirement_guard.py'],
        gate_group='RET',
    )

    if not _run_ok(kb_run):
        ret05_status = 'FAIL'
    elif not kb_check['valid']:
        ret05_status = 'UNVERIFIED'
    elif not kb_inv_ok:
        ret05_status = 'FAIL'
    else:
        ret05_status = 'PASS'
    record(
        'RET05',
        run=kb_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=(ret05_status == 'PASS'),
        status=ret05_status,
        actual={
            'pytest_exit_code': kb_run['exit_code'],
            'reason': kb_check['reason'],
            'supporting_receipt_validation': kb_check,
        },
        evidence_refs=['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'receipt://v18_kb_771_disposition.json'],
        gate_group='RET',
    )

    ret06_run = pytest_run([
        'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py',
        'engineering/parallel_control/tests/test_ci_registration.py',
        'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py',
    ])
    record(
        'RET06',
        run=ret06_run,
        entry_point_kind='unit_contract_suite',
        product_entry_connected=_run_ok(ret06_run),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'],
        gate_group='RET',
    )

    ret07_run = _combine_runs([
        strict_rg,
        pytest_run([
            'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py',
            'deploy/mimi_cli/tests/test_v18_rc_wiring_closure.py',
            'adapters/browser_runtime/tests/test_v18_track_b_wpe.py',
        ]),
    ])
    record(
        'RET07',
        run=ret07_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=_run_ok(ret07_run),
        evidence_refs=['deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py', 'engineering/parallel_control/retirement_guard.py'],
        gate_group='RET',
    )

    ret08_run = _combine_runs([strict_rg, ret_anti_tests])
    record(
        'RET08',
        run=ret08_run,
        entry_point_kind='real_cli_subprocess',
        product_entry_connected=_run_ok(ret08_run),
        evidence_refs=['engineering/parallel_control/retirement_guard.py', 'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'],
        gate_group='RET',
    )

    ret09_tests = _combine_runs([
        vps_bundle_res,
        v17m_run('payload-closure'),
        pytest_run(['tests/test_release_export_closure.py', 'tests/test_public_release.py']),
    ])
    ret09_wf_ok = bool((rg_checks.get('vps_deploy_workflow') or {}).get('ok'))
    ret09_ok = _run_ok(ret09_tests) and ret09_wf_ok
    record(
        'RET09',
        run=ret09_tests,
        entry_point_kind='real_cli_subprocess',
        product_entry_connected=ret09_ok,
        status='PASS' if ret09_ok else 'FAIL',
        evidence_refs=['tools/public_release/build_vps_deploy_bundle.py', '.github/workflows/vps-run.yml', 'tools/public_release/v17m_ci_audit.py'],
        gate_group='RET',
    )

    ret10_ok = bool((rg_checks.get('maintenance_context_isolation') or {}).get('ok')) and kb_run['exit_code'] == 0
    record(
        'RET10',
        run=kb_run,
        entry_point_kind='real_core_store_service',
        product_entry_connected=ret10_ok,
        status='PASS' if ret10_ok else 'FAIL',
        actual={
            'maintenance_context_isolation_ok': bool((rg_checks.get('maintenance_context_isolation') or {}).get('ok')),
            'kb_tests_exit_code': kb_run['exit_code'],
        },
        evidence_refs=['deploy/mimi_cli/mimi_maintenance_daemon.py', 'deploy/mimi_cli/tests/test_v18_kb_full_closure.py'],
        gate_group='RET',
    )

    # --- L01 - L04 (Virtual-Time Endurance & Real Soak) ---
    l_tests = pytest_run([
        'engineering/parallel_control/tests/test_v18_endurance_l01_l04.py',
        'deploy/mimi_cli/tests/test_v18_w03_maintenance.py',
    ])
    for gid in ('L01', 'L02', 'L03'):
        if not _run_ok(l_tests):
            l_gid_status = 'FAIL'
        elif l01_l03_check is not None and not l01_l03_check['valid']:
            l_gid_status = 'UNVERIFIED'
        else:
            l_gid_status = 'PASS'
        record(
            gid,
            run=l_tests,
            entry_point_kind='real_core_store_service',
            product_entry_connected=(l_gid_status == 'PASS'),
            status=l_gid_status,
            actual={
                'pytest_exit_code': l_tests['exit_code'],
                'reason': l01_l03_check['reason'] if (l01_l03_check and not l01_l03_check['valid']) else 'ok',
            },
            evidence_refs=[
                'engineering/parallel_control/endurance_harness.py',
                'engineering/parallel_control/tests/test_v18_endurance_l01_l04.py',
                'deploy/mimi_cli/tests/test_v18_w03_maintenance.py',
            ],
            gate_group='L',
        )

    l04_actual_dur = float(l04_soak_doc.get('actual_duration_seconds') or 0.0) if isinstance(l04_soak_doc, Mapping) else 0.0
    l04_passed = bool(isinstance(l04_soak_doc, Mapping) and l04_soak_doc.get('passed') is True)
    l04_r18 = str((l04_soak_doc or {}).get('r18_02_24h_status') or 'NOT_RUN')
    l04_b18 = str((l04_soak_doc or {}).get('b18_09_72h_status') or 'NOT_RUN')
    if l_tests['exit_code'] != 0:
        l04_status = 'FAIL'
        l04_reason = 'endurance_tests_failed'
    elif l04_soak_doc is not None and not l04_check['valid']:
        l04_status = 'UNVERIFIED'
        l04_reason = l04_check['reason']
    elif l04_passed and l04_actual_dur >= 86400 and l04_r18 == 'PASS_OBSERVED' and l04_b18 == 'PASS_OBSERVED':
        l04_status = 'PASS'
        l04_reason = 'real_24h_72h_soak_observed'
    elif l04_passed and l04_actual_dur > 0:
        l04_status = 'PARTIAL_OBSERVED'
        l04_reason = f'partial_real_soak_only:{l04_actual_dur}s<86400s'
    else:
        l04_status = 'NOT_RUN'
        l04_reason = 'real_soak_not_run'
    record(
        'L04',
        run=l_tests,
        entry_point_kind='real_core_store_service',
        product_entry_connected=(l04_status == 'PASS'),
        status=l04_status,
        expected={
            'pytest_exit_code': 0,
            'actual_duration_seconds_min': 86400,
            'r18_02_24h_status': 'PASS_OBSERVED',
            'b18_09_72h_status': 'PASS_OBSERVED',
            'candidate_sha': sha,
        },
        actual={
            'pytest_exit_code': l_tests['exit_code'],
            'soak_passed': l04_passed,
            'actual_duration_seconds': l04_actual_dur,
            'r18_02_24h_status': l04_r18,
            'b18_09_72h_status': l04_b18,
            'ops_completed': l04_soak_doc.get('ops_completed') if isinstance(l04_soak_doc, Mapping) else 0,
            'virtual_days_not_substituted_for_real_gates': bool(
                isinstance(l04_soak_doc, Mapping) and l04_soak_doc.get('virtual_days_not_substituted_for_real_gates')
            ),
            'supporting_receipt_validation': l04_check,
            'reason': l04_reason,
        },
        evidence_refs=[
            'engineering/parallel_control/tests/test_v18_endurance_l01_l04.py',
            'receipt://v18_l04_real_soak.json',
        ],
        gate_group='L',
    )

    # --- U01 - U05 (Signed TUF OTA Updates) ---
    u_tests = pytest_run([
        'deploy/mimi_cli/tests/test_v18_ota_tuf_u01_u04.py',
        'frontend/tests/test_v18_commercial_auth_ota_server.py',
    ])
    for gid in ('U01', 'U02', 'U03', 'U04'):
        record(
            gid,
            run=u_tests,
            entry_point_kind='live_http_app_server',
            product_entry_connected=_run_ok(u_tests),
            evidence_refs=[
                'deploy/mimi_cli/ota_tuf.py',
                'deploy/mimi_cli/tests/test_v18_ota_tuf_u01_u04.py',
                'frontend/tests/test_v18_commercial_auth_ota_server.py',
            ],
            gate_group='U',
        )

    commercial_ui_mjs = node_run(['tests/v18_commercial_auth_ota_ui.test.mjs'])
    f15 = feature_by_id.get('F15')
    f15_ok = (
        matrix_diag['valid']
        and isinstance(f15, Mapping)
        and f15.get('status') == 'PASS'
        and bool(f15.get('screenshot_refs'))
        and bool(f15.get('recording_refs'))
    )
    matrix_ref = str(matrix_path) if matrix_path is not None else 'acceptance://feature_acceptance_matrix.json'
    if not _run_ok(commercial_ui_mjs):
        u05_status = 'FAIL'
    elif not matrix_diag['valid']:
        u05_status = matrix_fail_or_unverified
    elif not f15_ok:
        u05_status = 'FAIL'
    else:
        u05_status = 'PASS'
    record(
        'U05',
        run=commercial_ui_mjs,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(u05_status == 'PASS'),
        status=u05_status,
        expected={'node_exit_code': 0, 'feature_F15_status': 'PASS', 'screenshots_and_recordings_present': True, 'matrix_valid_for_sha': sha},
        actual={
            'node_exit_code': commercial_ui_mjs['exit_code'],
            'feature_F15_status': f15.get('status') if isinstance(f15, Mapping) else None,
            'screenshot_count': len(f15.get('screenshot_refs') or []) if isinstance(f15, Mapping) else 0,
            'recording_count': len(f15.get('recording_refs') or []) if isinstance(f15, Mapping) else 0,
            'matrix_validation': matrix_diag,
        },
        evidence_refs=['frontend/tests/v18_commercial_auth_ota_ui.test.mjs', matrix_ref],
        gate_group='U',
    )

    # --- A01 - A05 (Account Auth, OIDC/PKCE, Providers, Apple 4.8/5.1.1, Auth UI) ---
    a_tests = pytest_run([
        'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py',
        'frontend/tests/test_v18_commercial_auth_ota_server.py',
    ])
    for gid in ('A01', 'A02'):
        record(
            gid,
            run=a_tests,
            entry_point_kind='live_http_app_server',
            product_entry_connected=_run_ok(a_tests),
            evidence_refs=[
                'deploy/mimi_cli/account_auth.py',
                'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py',
                'frontend/tests/test_v18_commercial_auth_ota_server.py',
            ],
            gate_group='A',
        )

    prod_oauth_ready = (
        env.get('MIMI_OAUTH_PRODUCTION_READY', '').strip() == '1'
        and all(
            bool(env.get(k, '').strip())
            for k in (
                'MIMI_QQ_APP_ID',
                'MIMI_QQ_APP_SECRET',
                'MIMI_WECHAT_APP_ID',
                'MIMI_WECHAT_APP_SECRET',
                'MIMI_GOOGLE_CLIENT_ID',
                'MIMI_GOOGLE_CLIENT_SECRET',
            )
        )
    )
    if a_tests['exit_code'] != 0:
        a03_status = 'FAIL'
    elif prod_oauth_ready:
        a03_status = 'PASS'
    else:
        a03_status = 'WAIT_PROVIDER'
    record(
        'A03',
        run=a_tests,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(a03_status == 'PASS'),
        status=a03_status,
        expected={'sandbox_oidc_pytest_exit_code': 0, 'production_qq_wechat_google_credentials_verified': True},
        actual={
            'sandbox_oidc_pytest_exit_code': a_tests['exit_code'],
            'production_oauth_credentials_present': prod_oauth_ready,
            'reason': 'production_oauth_credentials_ready' if prod_oauth_ready else 'production_qq_wechat_google_oauth_credentials_and_review_absent',
        },
        evidence_refs=['deploy/mimi_cli/account_auth.py', 'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py'],
        gate_group='A',
    )

    if a_tests['exit_code'] != 0:
        a04_status = 'FAIL'
    elif ios_sdk_present:
        a04_status = 'PASS'
    else:
        a04_status = 'WAIT_HOST'
    record(
        'A04',
        run=a_tests,
        entry_point_kind='host_probe',
        product_entry_connected=(a04_status == 'PASS'),
        status=a04_status,
        expected={'apple_4_8_config_pytest_exit_code': 0, 'xcode_app_and_iphoneos_sdk_present': True},
        actual={
            'apple_4_8_config_pytest_exit_code': a_tests['exit_code'],
            'iphoneos_sdk_present': ios_sdk_present,
            'xcode_app_present': Path('/Applications/Xcode.app').is_dir(),
            'xcrun_output': xcrun_res['output_tail'],
        },
        evidence_refs=['deploy/mimi_cli/account_auth.py', 'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py'],
        gate_group='A',
    )

    a05_run = _combine_runs([a_tests, commercial_ui_mjs])
    f11 = feature_by_id.get('F11')
    f11_ui_ok = (
        matrix_diag['valid']
        and isinstance(f11, Mapping)
        and bool(f11.get('screenshot_refs'))
        and bool(f11.get('recording_refs'))
        and bool((f11.get('motion_assertions') or {}).get('switcher_and_delete_dialog'))
    )
    if not _run_ok(a05_run):
        a05_status = 'FAIL'
    elif not matrix_diag['valid']:
        a05_status = matrix_fail_or_unverified
    elif not f11_ui_ok:
        a05_status = 'FAIL'
    else:
        a05_status = 'PASS'
    record(
        'A05',
        run=a05_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(a05_status == 'PASS'),
        status=a05_status,
        expected={'auth_ui_and_server_exit_code': 0, 'feature_F11_ui_screenshots_and_recording': True, 'matrix_valid_for_sha': sha},
        actual={
            'auth_ui_and_server_exit_code': a05_run['exit_code'],
            'f11_screenshot_count': len(f11.get('screenshot_refs') or []) if isinstance(f11, Mapping) else 0,
            'f11_recording_count': len(f11.get('recording_refs') or []) if isinstance(f11, Mapping) else 0,
            'matrix_validation': matrix_diag,
        },
        evidence_refs=['frontend/tests/v18_commercial_auth_ota_ui.test.mjs', 'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py', matrix_ref],
        gate_group='A',
    )

    # --- BZ01 - BZ15 (Commercial Closed Loop & Open-Source Optionality) ---
    bz_billing_py = pytest_run(['deploy/mimi_cli/tests/test_v18_commercial_billing.py'])
    bz_level0_py = pytest_run(['deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py'])
    bz_ops_py = pytest_run(['deploy/mimi_cli/tests/test_v18_commercial_ops.py'])
    bz_official_pure_py = pytest_run(['deploy/mimi_cli/tests/test_v18_official_services_and_pure.py'])
    bz_referral_py = pytest_run(['deploy/mimi_cli/tests/test_v18_tencent_referral_and_onboarding.py'])
    bz_server_py = pytest_run(['frontend/tests/test_v18_commercial_auth_ota_server.py'])
    bz_comp_mjs = node_run(['tests/test_v18_confirmed_components_and_beam.mjs'])

    f01 = feature_by_id.get('F01')
    f12 = feature_by_id.get('F12')
    f14 = feature_by_id.get('F14')
    f16 = feature_by_id.get('F16')
    f17 = feature_by_id.get('F17')

    f01_ok = matrix_diag['valid'] and isinstance(f01, Mapping) and f01.get('status') == 'PASS'
    f12_ui_ok = matrix_diag['valid'] and isinstance(f12, Mapping) and bool(f12.get('screenshot_refs')) and bool(f12.get('recording_refs'))
    f14_ok = matrix_diag['valid'] and isinstance(f14, Mapping) and f14.get('status') == 'PASS'
    f16_ok = matrix_diag['valid'] and isinstance(f16, Mapping) and f16.get('status') == 'PASS'
    f17_ok = matrix_diag['valid'] and isinstance(f17, Mapping) and f17.get('status') == 'PASS'

    bz01_run = _combine_runs([bz_official_pure_py, bz_billing_py, bz_server_py])
    record(
        'BZ01',
        run=bz01_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz01_run),
        evidence_refs=['deploy/mimi_cli/official_services.py', 'deploy/mimi_cli/hosted_metering.py', 'deploy/mimi_cli/tests/test_v18_official_services_and_pure.py'],
        gate_group='BZ',
    )

    bz02_run = _combine_runs([bz_referral_py, bz_server_py, commercial_ui_mjs])
    bz02_status = 'FAIL' if not _run_ok(bz02_run) else (matrix_fail_or_unverified if not matrix_diag['valid'] else ('PASS' if f01_ok else 'FAIL'))
    record(
        'BZ02',
        run=bz02_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz02_status == 'PASS'),
        status=bz02_status,
        actual={'exit_code': bz02_run['exit_code'], 'f01_ok': f01_ok, 'matrix_validation': matrix_diag},
        evidence_refs=['deploy/mimi_cli/mimi_onboarding.py', 'frontend/tests/v18_commercial_auth_ota_ui.test.mjs', matrix_ref],
        gate_group='BZ',
    )

    bz03_run = _combine_runs([bz_official_pure_py, bz_server_py, commercial_ui_mjs])
    record(
        'BZ03',
        run=bz03_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz03_run),
        evidence_refs=['deploy/mimi_cli/official_services.py', 'deploy/mimi_cli/tests/test_v18_official_services_and_pure.py'],
        gate_group='BZ',
    )

    bz04_run = _combine_runs([bz_official_pure_py, bz_server_py, commercial_ui_mjs])
    bz04_status = 'FAIL' if not _run_ok(bz04_run) else (matrix_fail_or_unverified if not matrix_diag['valid'] else ('PASS' if f14_ok else 'FAIL'))
    record(
        'BZ04',
        run=bz04_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz04_status == 'PASS'),
        status=bz04_status,
        actual={'exit_code': bz04_run['exit_code'], 'f14_ok': f14_ok, 'matrix_validation': matrix_diag},
        evidence_refs=['plugins/mimi-pure/mimi_pure.py', 'deploy/mimi_cli/tests/test_v18_official_services_and_pure.py', matrix_ref],
        gate_group='BZ',
    )

    bz05_run = _combine_runs([bz_referral_py, bz_ops_py, bz_server_py])
    live_referral_url = env.get('MIMI_TENCENT_CPS_REFERRAL_URL', '').strip()
    live_referral_ready = bool(live_referral_url) and env.get('MIMI_TENCENT_CPS_REFERRAL_VERIFIED', '').strip() == '1'
    if bz05_run['exit_code'] != 0:
        bz05_status = 'FAIL'
    elif live_referral_ready:
        bz05_status = 'PASS'
    else:
        bz05_status = 'WAIT_REFERRAL'
    record(
        'BZ05',
        run=bz05_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz05_status == 'PASS'),
        status=bz05_status,
        expected={'cps_validation_tests_exit_code': 0, 'verified_personal_tencent_cps_url_configured': True},
        actual={
            'cps_validation_tests_exit_code': bz05_run['exit_code'],
            'live_referral_configured': live_referral_ready,
            'reason': 'verified_cps_url_configured' if live_referral_ready else 'real_personal_tencent_cps_referral_url_not_configured',
        },
        evidence_refs=['deploy/mimi_cli/cloud_onboarding.py', 'deploy/mimi_cli/tests/test_v18_tencent_referral_and_onboarding.py'],
        gate_group='BZ',
    )

    bz06_run = _combine_runs([bz_referral_py, bz_ops_py, commercial_ui_mjs])
    record(
        'BZ06',
        run=bz06_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz06_run),
        evidence_refs=['deploy/mimi_cli/cloud_onboarding.py', 'deploy/mimi_cli/commercial_ops.py', 'deploy/mimi_cli/tests/test_v18_tencent_referral_and_onboarding.py'],
        gate_group='BZ',
    )

    bz07_run = _combine_runs([bz_billing_py, bz_comp_mjs, bz_server_py])
    record(
        'BZ07',
        run=bz07_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz07_run),
        evidence_refs=['deploy/mimi_cli/hosted_metering.py', 'frontend/web/shared/workshop/quota.js', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py'],
        gate_group='BZ',
    )

    bz08_run = _combine_runs([bz_billing_py, bz_level0_py, bz_official_pure_py])
    record(
        'BZ08',
        run=bz08_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz08_run),
        evidence_refs=['deploy/mimi_cli/commercial_payments.py', 'deploy/mimi_cli/level0_api.py', 'deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py'],
        gate_group='BZ',
    )

    bz09_run = _combine_runs([bz_billing_py, bz_server_py])
    record(
        'BZ09',
        run=bz09_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz09_run),
        evidence_refs=['deploy/mimi_cli/hosted_metering.py', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py'],
        gate_group='BZ',
    )

    bz10_run = _combine_runs([bz_billing_py, bz_level0_py])
    record(
        'BZ10',
        run=bz10_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=_run_ok(bz10_run),
        evidence_refs=['deploy/mimi_cli/hosted_metering.py', 'deploy/mimi_cli/level0_api.py', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py'],
        gate_group='BZ',
    )

    bz11_run = _combine_runs([bz_billing_py, bz_server_py, commercial_ui_mjs])
    live_commercial_ready = (
        env.get('MIMI_LIVE_MERCHANT_VERIFIED', '').strip() == '1'
        and env.get('MIMI_DEEPSEEK_COMMERCIAL_RESALE_AUTHORIZED', '').strip() == '1'
    )
    if bz11_run['exit_code'] != 0:
        bz11_status = 'FAIL'
    elif live_commercial_ready:
        bz11_status = 'PASS'
    else:
        bz11_status = 'WAIT_COMMERCIAL'
    record(
        'BZ11',
        run=bz11_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz11_status == 'PASS'),
        status=bz11_status,
        expected={'sandbox_payment_tests_exit_code': 0, 'live_merchant_and_deepseek_commercial_auth': True},
        actual={
            'sandbox_payment_tests_exit_code': bz11_run['exit_code'],
            'live_merchant_and_commercial_auth_ready': live_commercial_ready,
            'reason': 'live_commercial_authorized' if live_commercial_ready else 'live_payment_merchant_credentials_and_upstream_resale_auth_absent',
        },
        evidence_refs=['deploy/mimi_cli/commercial_payments.py', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py'],
        gate_group='BZ',
    )

    bz12_run = _combine_runs([bz_level0_py, bz_server_py])
    bz12_status = 'FAIL' if not _run_ok(bz12_run) else (matrix_fail_or_unverified if not matrix_diag['valid'] else ('PASS' if f16_ok else 'FAIL'))
    record(
        'BZ12',
        run=bz12_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz12_status == 'PASS'),
        status=bz12_status,
        actual={'exit_code': bz12_run['exit_code'], 'f16_ok': f16_ok, 'matrix_validation': matrix_diag},
        evidence_refs=['deploy/mimi_cli/level0_api.py', 'deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py', matrix_ref],
        gate_group='BZ',
    )

    bz13_run = _combine_runs([bz_billing_py, commercial_ui_mjs, bz_comp_mjs])
    bz13_status = 'FAIL' if not _run_ok(bz13_run) else (matrix_fail_or_unverified if not matrix_diag['valid'] else ('PASS' if f12_ui_ok else 'FAIL'))
    record(
        'BZ13',
        run=bz13_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz13_status == 'PASS'),
        status=bz13_status,
        actual={'exit_code': bz13_run['exit_code'], 'f12_ui_ok': f12_ui_ok, 'matrix_validation': matrix_diag},
        evidence_refs=['frontend/web/features/commercial/feature.js', 'frontend/tests/v18_commercial_auth_ota_ui.test.mjs', matrix_ref],
        gate_group='BZ',
    )

    bz14_run = _combine_runs([bz_ops_py, bz_server_py])
    bz14_status = 'FAIL' if not _run_ok(bz14_run) else (matrix_fail_or_unverified if not matrix_diag['valid'] else ('PASS' if f17_ok else 'FAIL'))
    record(
        'BZ14',
        run=bz14_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz14_status == 'PASS'),
        status=bz14_status,
        actual={'exit_code': bz14_run['exit_code'], 'f17_ok': f17_ok, 'matrix_validation': matrix_diag},
        evidence_refs=['deploy/mimi_cli/commercial_ops.py', 'deploy/mimi_cli/tests/test_v18_commercial_ops.py', matrix_ref],
        gate_group='BZ',
    )

    bz15_run = _combine_runs([
        bz_billing_py,
        bz_level0_py,
        bz_ops_py,
        bz_official_pure_py,
        bz_referral_py,
        bz_server_py,
        commercial_ui_mjs,
        bz_comp_mjs,
    ])
    chains_ok = (
        _run_ok(bz15_run)
        and f01_ok
        and f14_ok
        and f15_ok
        and f16_ok
        and f17_ok
    )
    external_blockers: list[str] = []
    if not live_commercial_ready:
        external_blockers.append('WAIT_COMMERCIAL')
    if not live_referral_ready:
        external_blockers.append('WAIT_REFERRAL')
    if not _run_ok(bz15_run):
        bz15_status = 'FAIL'
    elif not matrix_diag['valid']:
        bz15_status = matrix_fail_or_unverified
    elif not chains_ok:
        bz15_status = 'FAIL'
    elif not external_blockers:
        bz15_status = 'PASS'
    else:
        bz15_status = 'WAIT_COMMERCIAL'
    record(
        'BZ15',
        run=bz15_run,
        entry_point_kind='live_http_app_server',
        product_entry_connected=(bz15_status == 'PASS'),
        status=bz15_status,
        expected={
            'four_sandbox_free_byok_pure_ota_chains_pass': True,
            'live_merchant_and_referral_ready': True,
            'matrix_valid_for_sha': sha,
        },
        actual={
            'tests_exit_code': bz15_run['exit_code'],
            'four_sandbox_free_byok_pure_ota_chains_passed': chains_ok,
            'matrix_chains': {'F01': f01_ok, 'F14': f14_ok, 'F15': f15_ok, 'F16': f16_ok, 'F17': f17_ok},
            'matrix_validation': matrix_diag,
            'external_blockers': external_blockers,
        },
        evidence_refs=[
            'deploy/mimi_cli/tests/test_v18_commercial_billing.py',
            'deploy/mimi_cli/tests/test_v18_official_services_and_pure.py',
            'frontend/tests/v18_commercial_auth_ota_ui.test.mjs',
            matrix_ref,
        ],
        gate_group='BZ',
    )

    # Evaluate all 69 gates via closure_gates (zero-inflation and provenance enforced)
    report = cg._evaluate_legacy_disk_receipts(
        receipt_dir=rdir,
        candidate_sha=sha,
        inventory=inventory,
        enforce_provenance=True,
    )
    report_path = rdir / 'v18_full_closure_gates_report.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


verify_all_40_gates = verify_all_69_gates


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Run VNext18 69-Gate 18-Field Verification Runner.')
    parser.add_argument('--repo-root', type=Path, default=ROOT)
    parser.add_argument('--receipt-dir', type=Path, default=None)
    parser.add_argument('--candidate-sha', type=str, default=None)
    parser.add_argument(
        '--allow-retired-dirs',
        action='store_true',
        help='Pass --allow-retired-dirs to retirement_guard when verifying pre-deletion worktrees.',
    )
    parser.add_argument('--strict', action='store_true', help='Exit non-zero unless all 69 gates PASS.')
    args = parser.parse_args(list(argv) if argv is not None else None)

    report = verify_all_69_gates(
        repo_root=args.repo_root,
        receipt_dir=args.receipt_dir,
        candidate_sha=args.candidate_sha,
        allow_retired_dirs=args.allow_retired_dirs,
    )
    print(json.dumps({
        'schema': report['schema'],
        'candidate_sha': report['candidate_sha'],
        'receipt_dir': report['receipt_dir'],
        'promotion_ok': report['promotion_ok'],
        'total_gates': report['total_gates'],
        'status_counts': report['status_counts'],
    }, ensure_ascii=False, indent=2))
    if args.strict and not report['promotion_ok']:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
