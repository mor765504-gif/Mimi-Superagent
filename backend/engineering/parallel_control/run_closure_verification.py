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
    res = {
        'command': ' '.join(cmd),
        'exit_code': rc,
        'duration_ms': duration_ms,
        'stdout': stdout,
        'stderr': stderr,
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


def _content_identity(path: Path) -> dict[str, Any]:
    """Measure bytes locally; a digest establishes integrity, never provenance."""
    result: dict[str, Any] = {'path': str(path), 'status': 'UNVERIFIED'}
    try:
        digest = hashlib.sha256()
        size = 0
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
                size += len(chunk)
        result.update(status='OBSERVED', sha256=digest.hexdigest(), bytes=size)
    except OSError as exc:
        result['reason'] = type(exc).__name__
    return result


def _feature_media_identity(matrix_path: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """Check the existing matrix media format without trusting its hash labels."""
    identities: dict[str, list[dict[str, Any]]] = {}
    for kind in ('screenshot_refs', 'recording_refs'):
        checked = identities[kind] = []
        refs = row.get(kind)
        if not isinstance(refs, list):
            refs = []
        for ref in refs:
            item: dict[str, Any] = {'status': 'UNVERIFIED'}
            if isinstance(ref, Mapping):
                raw_path = ref.get('rel_path') or ref.get('path')
                if isinstance(raw_path, str) and raw_path:
                    path = (matrix_path.parent / raw_path).resolve()
                    # A caller-controlled matrix is not authority to read secrets.
                    if path.is_relative_to(matrix_path.parent.resolve()):
                        item = _content_identity(path)
                        item['expected_sha256'] = ref.get('sha256')
                        item['matches'] = (
                            item['status'] == 'OBSERVED' and item['bytes'] > 0
                            and item['sha256'] == ref.get('sha256')
                            and (ref.get('bytes') is None or ref['bytes'] == item['bytes'])
                        )
                    else:
                        item['reason'] = 'MEDIA_OUTSIDE_SELECTED_MATRIX'
            checked.append(item)
    return {
        'matrix': _content_identity(matrix_path),
        'source_candidate_sha': row.get('candidate_sha'),
        'media': identities,
        'content_verified': all(identities.values()) and all(
            item.get('matches') is True for items in identities.values() for item in items
        ),
        'provenance_verification': 'NOT_RUN',
    }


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
    return {
        'command': ' && '.join(commands),
        'exit_code': exit_code,
        'executed_assertions': executed_assertions,
        'passed': passed,
        'failed': failed,
        'errors': errors,
        'skipped_count': skipped_count,
        'duration_ms': duration_ms,
        'output_tail': '\n---\n'.join(tails)[-2000:],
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
) -> dict[str, Any]:
    req_prefix = 'RETIREMENT' if gate_id.startswith('RET') else 'FULL_CLOSURE'
    observed = dict(observation)
    unverified_claims = {}
    for key, positive in (('verifier_isolated', True), ('product_entry_connected', True),
                          ('surviving_mutants', [])):
        if key in observed and observed[key] == positive:
            unverified_claims[key] = observed[key]
            observed[key] = None
    obs = {
        'executed': True,
        'command': command,
        'implementer': IMPLEMENTER_IDENTITY,
        'verifier': ORACLE_IDENTITY,
        'oracle_owner': ORACLE_IDENTITY,
        # Command success does not observe isolation, product wiring or mutation.
        'verifier_isolated': None,
        'product_entry_connected': None,
        'surviving_mutants': None,
        **observed,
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
        validation = cg.validate_receipt(rec, candidate_sha=candidate_sha)
        if not validation['ok']:
            rec['status'] = 'FAIL'
            rec['actual'] = {
                **dict(actual),
                'receipt_validation_violations': validation['violations'],
            }
            rec['downstream_impact']['blocks_promotion'] = True
        else:
            # No independent provenance checker is wired to this runner. Keep
            # the successful command result, but do not turn labels/booleans
            # supplied by a caller into AC02/AC04/AC05 acceptance evidence.
            rec['status'] = 'UNVERIFIED'
            rec['actual']['proposed_status'] = status
            rec['actual']['provenance_verification'] = 'NOT_RUN'
            rec['actual']['unverified_claims'] = [
                'verifier_isolated', 'product_entry_connected', 'surviving_mutants',
            ]
            rec['downstream_impact']['blocks_promotion'] = True
    if unverified_claims:
        rec['actual']['unverified_provenance_claims'] = unverified_claims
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
        ok = build_proc.returncode == 0 and verify_rc == 0
        duration_ms = int((time.monotonic() - t0) * 1000)
        return {
            'command': f'{python_bin} tools/public_release/build_vps_deploy_bundle.py --repo-root . --output <temp> --verify-tar <temp>',
            'exit_code': 0 if ok else 1,
            'executed_assertions': 2,
            'passed': (1 if build_proc.returncode == 0 else 0) + (1 if verify_rc == 0 else 0),
            'failed': (0 if build_proc.returncode == 0 else 1) + (0 if verify_rc == 0 else 1),
            'errors': 0,
            'skipped_count': 0,
            'duration_ms': duration_ms,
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
        'PARTIAL_OBSERVED': 'PARTIAL_SOAK_PROBE',
        'UNVERIFIED': 'HOST_PROBE',
        'MISSING_ARCHIVE': 'ARCHIVE_AUDIT',
    }.get(final_status, 'CI_GUARD')


def _load_feature_acceptance_matrix(
    rdir: Path, *, candidate_sha: str | None = None,
) -> tuple[Path | None, dict[str, Mapping[str, Any]]]:
    if not candidate_sha:
        return None, {}
    candidates = [
        rdir.parent / 'acceptance' / 'v18-final-closure' / 'feature_acceptance_matrix.json',
        rdir / 'feature_acceptance_matrix.json',
    ]
    for cand in candidates:
        if not cand.exists():
            continue
        ok, doc = _read_json_safe(cand)
        # An invalid selected artifact must not fall through to a different run.
        if not (ok and isinstance(doc, Mapping) and doc.get('candidate_sha') == candidate_sha
                and isinstance(doc.get('features'), list)):
            return None, {}
        by_id: dict[str, Mapping[str, Any]] = {}
        for item in doc['features']:
            if not (isinstance(item, Mapping) and item.get('feature_id')
                    and item.get('candidate_sha') == candidate_sha):
                return None, {}
            fid = str(item['feature_id'])
            if fid in by_id:
                return None, {}
            by_id[fid] = item
        return cand, by_id
    return None, {}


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
    gates_dir.mkdir(parents=True, exist_ok=True)

    observed_head = cg._current_repo_sha(root)
    sha = candidate_sha or observed_head
    source_identity = {
        'repo_root': str(root),
        'requested_candidate_sha': sha,
        'observed_git_head': observed_head,
        'candidate_matches_checkout': sha == observed_head and observed_head != 'UNKNOWN',
        'runner_content': _content_identity(Path(__file__).resolve()),
    }
    try:
        state = subprocess.run(
            ['git', 'status', '--porcelain', '--untracked-files=normal'], cwd=root,
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15,
        )
        source_identity['worktree_changes'] = state.stdout.splitlines() if state.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        source_identity['worktree_changes'] = None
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

    # Inspect live on-disk receipts / probes
    _, kb_doc = _read_json_safe(rdir / 'v18_kb_771_disposition.json')
    _, repair_doc = _read_json_safe(rdir / 'v18_repair_bench_120.json')
    _, five_model_real_doc = _read_json_safe(rdir / 'v18_five_model_e2e_real.json')
    _, five_model_doc = _read_json_safe(rdir / 'v18_five_model_harness.json')
    _, rel_bench_doc = _read_json_safe(rdir / 'v18_next_stage_reliability_bench.json')
    _, rc02_doc = _read_json_safe(rdir / 'v18_rc02_277_services_disposition.json')
    _, wpe_probe_doc = _read_json_safe(rdir / 'v18_ret02_live_guest_wpe_probe.json')
    _, lima_doc = _read_json_safe(rdir / 'v18_rc03_live_lima_readback.json')
    _, ux_cdp_doc = _read_json_safe(rdir / 'v18_ux01_ux08_cdp_ergonomics.json')
    _, next_cdp_doc = _read_json_safe(rdir / 'v18_next_stage_cdp_ui.json')
    _, human_study_doc = _read_json_safe(rdir / 'v18_human_usability_study.json')
    _, l04_soak_doc = _read_json_safe(rdir / 'v18_l04_real_soak.json')
    matrix_path, feature_by_id = _load_feature_acceptance_matrix(rdir, candidate_sha=sha)
    feature_media = {
        fid: _feature_media_identity(matrix_path, row)
        for fid, row in feature_by_id.items()
    } if matrix_path is not None else {}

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

    def record(
        gid: str,
        *,
        run: Mapping[str, Any],
        status: str | None = None,
        evidence_level: str = 'CONTROLLED_PASS',
        expected: Mapping[str, Any] | None = None,
        actual: Mapping[str, Any] | None = None,
        evidence_refs: Sequence[str] = (),
        gate_group: str = 'closure',
    ) -> None:
        rc_ok = run.get('exit_code') == 0 and run.get('executed_assertions', 0) > 0 and run.get('passed', 0) > 0 and run.get('failed', 0) == 0 and run.get('errors', 0) == 0 and run.get('skipped_count', 0) == 0
        final_status = status if status is not None else ('PASS' if rc_ok else 'FAIL')
        actual_data = dict(actual) if actual is not None else {
            key: run.get(key, 0) for key in (
                'exit_code', 'executed_assertions', 'passed', 'failed', 'skipped_count',
            )
        }
        actual_data['source_identity'] = source_identity
        if matrix_path is not None and str(matrix_path) in evidence_refs:
            actual_data['feature_media_content'] = feature_media
        content_refs = []
        for ref in evidence_refs:
            if ref.startswith('receipt://'):
                path, boundary = rdir / ref[len('receipt://'):], rdir
            elif '://' not in ref:
                path = root / ref
                boundary = rdir.parent if path.is_absolute() and path.is_relative_to(rdir.parent) else root
            else:
                continue
            if path.resolve().is_relative_to(boundary.resolve()):
                content_refs.append(_content_identity(path))
        actual_data['evidence_content'] = content_refs
        if final_status == 'PASS' and not source_identity['candidate_matches_checkout']:
            actual_data.update(proposed_status='PASS', candidate_binding_verification='MISMATCH')
            final_status = 'UNVERIFIED'
        final_ev_level = _evidence_level_for_status(final_status, evidence_level)
        obs = {
            'executed': True,
            'executed_assertions': int(run.get('executed_assertions', 0)),
            'passed': int(run.get('passed', 0)),
            'failed': int(run.get('failed', 0)),
            'errors': int(run.get('errors', 0)),
            'skipped_count': int(run.get('skipped_count', 0)),
            'exit_code': int(run.get('exit_code', 1)),
            'duration_ms': int(run.get('duration_ms', 0)),
            'output_tail': str(run.get('output_tail') or ''),
        }
        rec = _make_receipt(
            gate_id=gid,
            candidate_sha=sha,
            attempt_id=f'verify-{gid}-{attempt_suffix}',
            status=final_status,
            evidence_level=final_ev_level,
            expected=expected or {'exit_code': 0, 'executed_assertions_gt': 0, 'failed': 0},
            actual=actual_data,
            evidence_refs=list(evidence_refs) or [f'cmd://{gid}'],
            observation=obs,
            command=str(run.get('command') or ''),
            gate_group=gate_group,
        )
        (gates_dir / f'{gid}.json').write_text(json.dumps(rec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        written_receipts[gid] = rec

    # --- AC01 - AC08 ---
    record(
        'AC01',
        run=pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', '-k', 'RequiredReceiptFieldsAndAC01ToAC08Tests']),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'docs/plans/2026-11-28-v18-ios-testflight-motion/FULL_CLOSURE_GATES.json'],
        gate_group='AC',
    )
    record(
        'AC02',
        run=pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_ci_registration.py']),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_ci_registration.py'],
        gate_group='AC',
    )
    record(
        'AC03',
        run=pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_t0_unified_controller.py']),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_t0_unified_controller.py'],
        gate_group='AC',
    )
    record(
        'AC04',
        run=pytest_run(['engineering/parallel_control/tests/test_ci_registration.py', 'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py']),
        evidence_refs=['.github/scripts/run_required_tests.py', 'engineering/parallel_control/tests/test_ci_registration.py'],
        gate_group='AC',
    )
    record(
        'AC05',
        run=pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', '-k', 'All12FalsePositiveMutantsTests']),
        evidence_refs=['engineering/parallel_control/closure_gates.py', 'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py'],
        gate_group='AC',
    )
    record(
        'AC06',
        run=pytest_run(['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', '-k', 'ControllerClosureGateEnforcementTests']),
        evidence_refs=['engineering/parallel_control/t0_unified_controller.py', 'engineering/parallel_control/store.py'],
        gate_group='AC',
    )
    record(
        'AC07',
        run=pytest_run(['engineering/parallel_control/tests/test_v18_mgrs_invariants.py', 'deploy/mimi_cli/tests/test_v18_kb_full_closure.py']),
        evidence_refs=['engineering/parallel_control/mgrs_coverage_matrix.py', 'engineering/parallel_control/tests/test_v18_mgrs_invariants.py'],
        gate_group='AC',
    )
    record(
        'AC08',
        run=pytest_run([
            'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py',
            'engineering/parallel_control/tests/test_t0_unified_controller.py',
            'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py',
        ]),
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
    record(
        'KB01',
        run=kb_run,
        status='PASS' if (kb_run['exit_code'] == 0 and kb_run['passed'] > 0 and kb_inv_ok) else 'FAIL',
        expected={'pytest_exit_code': 0, 'import_mode': 'FULL_ARCHIVE', 'total_records': 771, 'raw_verified_records': 771},
        actual={
            'pytest_exit_code': kb_run['exit_code'],
            'import_mode': kb_doc.get('import_mode') if isinstance(kb_doc, Mapping) else None,
            'total_records': kb_doc.get('total_records') if isinstance(kb_doc, Mapping) else None,
            'raw_verified_records': kb_doc.get('raw_verified_records') if isinstance(kb_doc, Mapping) else None,
        },
        evidence_refs=['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'receipt://v18_kb_771_disposition.json'],
        gate_group='KB',
    )
    record(
        'KB02',
        run=pytest_run(['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'deploy/mimi_cli/tests/test_v18_w03_maintenance.py']),
        evidence_refs=['deploy/mimi_cli/mimi_maintenance_daemon.py', 'deploy/mimi_cli/tests/test_v18_kb_full_closure.py'],
        gate_group='KB',
    )
    record(
        'KB03',
        run=pytest_run([
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py',
            'engineering/parallel_control/tests/test_v18_t0_12_eval.py',
            'deploy/mimi_cli/tests/test_v18_w04_run_control_risks.py',
        ]),
        evidence_refs=['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'engineering/parallel_control/tests/test_v18_t0_12_eval.py'],
        gate_group='KB',
    )

    # --- REL01 - REL03 ---
    rel01_run = pytest_run(['engineering/parallel_control/tests/test_v18_repair_bench.py'])
    record(
        'REL01',
        run=rel01_run,
        actual={
            'pytest_exit_code': rel01_run['exit_code'],
            'executed_assertions': rel01_run['executed_assertions'],
            'repair_bench_summary': repair_doc.get('summary') if isinstance(repair_doc, Mapping) else None,
        },
        evidence_refs=['engineering/parallel_control/repair_bench.py', 'engineering/parallel_control/tests/test_v18_repair_bench.py', 'receipt://v18_repair_bench_120.json'],
        gate_group='REL',
    )

    rel02_run = pytest_run(['engineering/parallel_control/tests/test_v18_five_model_harness.py'])
    five_model_source_name = 'v18_five_model_e2e_real.json'
    five_model_active_doc = five_model_real_doc if (
        isinstance(five_model_real_doc, Mapping) and five_model_real_doc.get('mimi_native_harness_arms')
    ) else five_model_doc
    if five_model_active_doc is five_model_doc:
        five_model_source_name = 'v18_five_model_harness.json'
    arm_statuses: dict[str, Any] = {}
    wait_arms: list[str] = []
    partial_or_fail_arms: list[str] = []
    if isinstance(five_model_active_doc, Mapping):
        raw_arms = five_model_active_doc.get('mimi_native_harness_arms')
        arm_iter: list[tuple[str, Mapping[str, Any]]] = []
        if isinstance(raw_arms, Mapping):
            arm_iter = [(k, v) for k, v in raw_arms.items() if isinstance(v, Mapping)]
        elif isinstance(raw_arms, list):
            arm_iter = [(str(a.get('arm_id') or idx), a) for idx, a in enumerate(raw_arms) if isinstance(a, Mapping)]
        for arm_id, arm in arm_iter:
            st = str(arm.get('status') or 'UNKNOWN').upper()
            arm_statuses[arm_id] = {
                key: arm.get(key) for key in (
                    'status', 'passed', 'applicable', 'executed', 'failed',
                    'partial', 'unverified', 'safe_waits', 'strict_pass_rate',
                )
            }
            if st.startswith('WAIT_'):
                wait_arms.append(arm_id)
            elif st in ('FAIL', 'PARTIAL_OR_FAIL') or (
                isinstance(arm.get('failed'), int) and arm['failed'] > 0
            ):
                partial_or_fail_arms.append(arm_id)

    source_candidate = five_model_active_doc.get('repo_head') if isinstance(five_model_active_doc, Mapping) else None
    candidate_matches = source_candidate == sha
    if rel02_run['exit_code'] != 0:
        rel02_status = 'FAIL'
    elif not candidate_matches:
        rel02_status = 'UNVERIFIED'
    elif partial_or_fail_arms:
        rel02_status = 'FAIL'
    elif (len(arm_statuses) == 5 and len(wait_arms) == 5
          and len({str(arm_statuses[a]['status']).upper() for a in wait_arms}) == 1):
        # Preserve the observed dependency state without calling it completion.
        rel02_status = str(arm_statuses[wait_arms[0]]['status']).upper()
    else:
        # These reports contain smoke/diagnostic arm summaries. Neither 5/5 nor
        # a larger count proves the frozen full applicable set, critical 100%,
        # strict >=95%, or the normal product entry and independent oracle.
        # There is no trusted full-contract verifier wired here; fail closed.
        rel02_status = 'UNVERIFIED'
    record(
        'REL02',
        run=rel02_run,
        status=rel02_status,
        expected={
            'contracts': ['FULL_CLOSURE:REL02', 'RELIABILITY:3,6', 'FINAL_RELEASE_FIDELITY:5'],
            'five_native_arms_same_frozen_applicable_set': True,
            'critical_pass_rate': 1.0, 'strict_pass_rate_min': 0.95,
            'pytest_exit_code': 0,
        },
        actual={
            'pytest_exit_code': rel02_run['exit_code'],
            'source_receipt': five_model_source_name,
            'source_candidate_sha': source_candidate,
            'candidate_matches': candidate_matches,
            'full_contract_verification': 'NOT_RUN',
            'missing_trusted_producer': {
                'owner': 'T01 (FULL_CLOSURE:REL02 independent_verifier)',
                'reason': 'No independent full-contract producer is wired to this runner; native arm summaries are diagnostics.',
                'required_binding': ['actual_candidate_and_source_content', 'frozen_full_applicable_set',
                                     'five_native_model_identities', 'per_case_world_state_readback',
                                     'isolated_oracle_and_mutation_results'],
            },
            'unverified_requirements': [
                'frozen_full_applicable_set', 'critical_100_percent',
                'strict_applicable_95_percent', 'normal_product_entry',
                'independent_world_state_oracle',
            ],
            'arm_statuses': arm_statuses,
            'wait_arms': wait_arms,
            'partial_or_fail_arms': partial_or_fail_arms,
            'raw_harness_verdict': 'PARTIAL_OR_FAIL' if partial_or_fail_arms else rel02_status,
        },
        evidence_refs=['engineering/parallel_control/mimi_native_eval_runner.py', f'receipt://{five_model_source_name}'],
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
        'output_tail': f'recovered={recovered_bundles} missing={missing_bundles}',
    }
    record(
        'REL03',
        run=rel03_run,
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
    record(
        'RC01',
        run=pytest_run(['deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py', 'engineering/parallel_control/tests/test_t0_unified_controller.py']),
        evidence_refs=['engineering/parallel_control/t0_unified_controller.py', 'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py'],
        gate_group='RC',
    )
    rc02_run = pytest_run(['deploy/mimi_cli/tests/test_v18_native_services_and_level0_api.py'])
    rc02_inv_ok = (
        isinstance(rc02_doc, Mapping)
        and rc02_doc.get('total_candidates') == 277
        and rc02_doc.get('omitted_candidates') == []
    )
    record(
        'RC02',
        run=rc02_run,
        status='PASS' if (rc02_run['exit_code'] == 0 and rc02_run['passed'] > 0 and rc02_inv_ok) else 'FAIL',
        expected={'pytest_exit_code': 0, 'total_candidates': 277, 'omitted_candidates': []},
        actual={
            'pytest_exit_code': rc02_run['exit_code'],
            'total_candidates': rc02_doc.get('total_candidates') if isinstance(rc02_doc, Mapping) else None,
            'counts': rc02_doc.get('counts') if isinstance(rc02_doc, Mapping) else None,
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
    elif live_wpe_ready and live_lima_ready:
        rc03_status = 'PASS'
    else:
        rc03_status = 'WAIT_HOST'
    record(
        'RC03',
        run=rc03_tests,
        status=rc03_status,
        expected={'pytest_exit_code': 0, 'live_guest_wpe_e2e_navigation_and_input': True, 'live_lima_readback_pass': True},
        actual={
            'pytest_exit_code': rc03_tests['exit_code'],
            'live_guest_wpe_e2e_ready': live_wpe_ready,
            'live_lima_readback_ready': live_lima_ready,
            'prior_0713_binary_probe_wpe_ready': bool(isinstance(wpe_probe_doc, Mapping) and ((wpe_probe_doc.get('guest_probe') or {}).get('wpe_ready') is True)),
            'reason': (
                'live_guest_wpe_e2e_and_lima_ready'
                if (live_wpe_ready and live_lima_ready)
                else str((wpe_probe_doc or {}).get('host_recheck_reason') or 'lima_mimi_v18_guest_absent_or_e2e_not_verified')
            ),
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
    record(
        'RC04',
        run=pytest_run(['deploy/mimi_cli/tests/test_v18_workshop_collaboration.py', 'deploy/mimi_cli/tests/test_v18_rc_wiring_closure.py']),
        evidence_refs=['deploy/mimi_cli/mimi_workshop.py', 'deploy/mimi_cli/tests/test_v18_workshop_collaboration.py'],
        gate_group='RC',
    )
    record(
        'RC05',
        run=pytest_run(['deploy/mimi_cli/tests/test_v18_cloud_onboarding.py', 'deploy/mimi_cli/tests/test_v18_native_services_and_level0_api.py']),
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
    record(
        'UX01',
        run=_combine_runs([
            node_run(['tests/v18_uf_design_motion_ic_mo05.test.mjs']),
            pytest_run(['tools/public_release/tests/test_frontend_shape.py']),
        ]),
        evidence_refs=['frontend/web/shell/main.js', 'frontend/tests/v18_uf_design_motion_ic_mo05.test.mjs'],
        gate_group='UX',
    )
    record(
        'UX02',
        run=node_run(['tests/v18_ux01_ux08_ergonomics.test.mjs']),
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs', 'receipt://v18_ux01_ux08_cdp_ergonomics.json'],
        gate_group='UX',
    )
    ux03_run = node_run(['tests/v18_ux01_ux08_ergonomics.test.mjs'])
    ux03_cdp_ok = isinstance(ux_cdp_doc, Mapping) and bool((ux_cdp_doc.get('continuityCheck') or {}).get('draftRestoredExact'))
    record(
        'UX03',
        run=ux03_run,
        status='PASS' if (ux03_run['exit_code'] == 0 and ux03_run['passed'] > 0 and ux03_cdp_ok) else 'FAIL',
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs', 'receipt://v18_ux01_ux08_cdp_ergonomics.json'],
        gate_group='UX',
    )
    ux04_vps = (ux_cdp_doc or {}).get('viewports') if isinstance(ux_cdp_doc, Mapping) else {}
    ux04_cdp_ok = all(
        isinstance(ux04_vps.get(k), Mapping) and ux04_vps[k].get('minW', 0) >= 44 and ux04_vps[k].get('minH', 0) >= 44
        for k in ('tablet1024', 'phone390', 'phone375')
    )
    record(
        'UX04',
        run=ux03_run,
        status='PASS' if (ux03_run['exit_code'] == 0 and ux03_run['passed'] > 0 and ux04_cdp_ok) else 'FAIL',
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs', 'receipt://v18_ux01_ux08_cdp_ergonomics.json'],
        gate_group='UX',
    )
    record(
        'UX05',
        run=node_run(['tests/v18_commerce_payment_genui.test.mjs', 'tests/v18_ux01_ux08_ergonomics.test.mjs']),
        evidence_refs=['frontend/tests/v18_commerce_payment_genui.test.mjs', 'frontend/tests/v18_ux01_ux08_ergonomics.test.mjs'],
        gate_group='UX',
    )
    record(
        'UX06',
        run=node_run(['tests/v18_themes_motion_rr.test.mjs', 'tests/v18_uf_design_motion_ic_mo05.test.mjs']),
        evidence_refs=['frontend/tests/v18_themes_motion_rr.test.mjs', 'receipt://v18_next_stage_cdp_ui.json'],
        gate_group='UX',
    )
    ux07_run = node_run(['tests/v18_ux01_ux08_ergonomics.test.mjs', 'tests/v18_themes_motion_rr.test.mjs'])
    ux07_cdp_ok = (
        isinstance(ux_cdp_doc, Mapping) and ux_cdp_doc.get('status') == 'PASS'
        and isinstance(next_cdp_doc, Mapping) and next_cdp_doc.get('status') == 'PASS'
    )
    record(
        'UX07',
        run=ux07_run,
        status='PASS' if (ux07_run['exit_code'] == 0 and ux07_run['passed'] > 0 and ux07_cdp_ok) else 'FAIL',
        evidence_refs=['receipt://v18_ux01_ux08_cdp_ergonomics.json', 'receipt://v18_next_stage_cdp_ui.json'],
        gate_group='UX',
    )
    ux08_human_ok = (
        isinstance(human_study_doc, Mapping)
        and human_study_doc.get('status') == 'PASS'
        and human_study_doc.get('human_study_completed') is True
    )
    record(
        'UX08',
        run=ux03_run,
        status='PASS' if (ux03_run['exit_code'] == 0 and ux08_human_ok) else 'WAIT_HOST',
        expected={'automated_ux_baseline_pass': True, 'real_human_usability_study_completed': True},
        actual={
            'automated_ux_exit_code': ux03_run['exit_code'],
            'real_human_usability_study_completed': ux08_human_ok,
            'reason': 'human_study_completed' if ux08_human_ok else 'real_human_usability_study_not_run',
        },
        evidence_refs=['frontend/tests/v18_ux01_ux08_ergonomics.test.mjs'],
        gate_group='UX',
    )

    # --- RET01 - RET10 ---
    ret_anti_tests = pytest_run(['engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'])
    rg_checks = (strict_rg.get('parsed_verdict') or {}).get('checks') or {}

    record(
        'RET01',
        run=_combine_runs([strict_rg, ret_anti_tests]),
        evidence_refs=['engineering/parallel_control/retirement_guard.py', 'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'],
        gate_group='RET',
    )

    ret02_tests = pytest_run(['adapters/browser_runtime/tests/test_v18_track_b_wpe.py', 'adapters/browser_runtime/tests/test_v18_ret02_ret03_wpe_retirement.py'])
    ret02_code_ok = bool((rg_checks.get('agent_browser_wpe_only') or {}).get('ok')) and ret02_tests['exit_code'] == 0
    if not ret02_code_ok:
        ret02_status = 'FAIL'
    elif live_wpe_ready:
        ret02_status = 'PASS'
    else:
        ret02_status = 'WAIT_HOST'
    record(
        'RET02',
        run=ret02_tests,
        status=ret02_status,
        expected={'legacy_browser_retired_in_code': True, 'live_guest_wpe_e2e_navigation_and_input': True},
        actual={
            'code_retirement_ok': ret02_code_ok,
            'live_guest_wpe_e2e_ready': live_wpe_ready,
            'reason': (
                'live_guest_wpe_e2e_ready'
                if live_wpe_ready
                else str((wpe_probe_doc or {}).get('host_recheck_reason') or 'lima_mimi_v18_guest_absent_or_e2e_not_verified')
            ),
        },
        evidence_refs=['adapters/browser_runtime/engine.py', 'deploy/mimi_cli/mimi_vm_runtime.py', 'receipt://v18_ret02_live_guest_wpe_probe.json'],
        gate_group='RET',
    )

    ret03_rg = rg_run(include_retired_dirs_check=False)
    ret03_ok = bool((rg_checks.get('browser_requirements') or {}).get('ok')) and ret03_rg['exit_code'] == 0 and ret_anti_tests['exit_code'] == 0
    record(
        'RET03',
        run=_combine_runs([ret03_rg, ret_anti_tests]),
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
        status='PASS' if ret04_ok else 'FAIL',
        evidence_refs=['docs/history/retirement-20261129', 'engineering/parallel_control/retirement_guard.py'],
        gate_group='RET',
    )

    record(
        'RET05',
        run=kb_run,
        status='PASS' if (kb_run['exit_code'] == 0 and kb_run['passed'] > 0 and kb_inv_ok) else 'FAIL',
        evidence_refs=['deploy/mimi_cli/tests/test_v18_kb_full_closure.py', 'receipt://v18_kb_771_disposition.json'],
        gate_group='RET',
    )

    record(
        'RET06',
        run=pytest_run([
            'engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py',
            'engineering/parallel_control/tests/test_ci_registration.py',
            'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py',
        ]),
        evidence_refs=['engineering/parallel_control/tests/test_v18_full_closure_ac_gates.py', 'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'],
        gate_group='RET',
    )

    record(
        'RET07',
        run=_combine_runs([
            strict_rg,
            pytest_run([
                'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py',
                'deploy/mimi_cli/tests/test_v18_rc_wiring_closure.py',
                'adapters/browser_runtime/tests/test_v18_track_b_wpe.py',
            ]),
        ]),
        evidence_refs=['deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py', 'engineering/parallel_control/retirement_guard.py'],
        gate_group='RET',
    )

    record(
        'RET08',
        run=_combine_runs([strict_rg, ret_anti_tests]),
        evidence_refs=['engineering/parallel_control/retirement_guard.py', 'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py'],
        gate_group='RET',
    )

    ret09_tests = _combine_runs([
        vps_bundle_res,
        v17m_run('payload-closure'),
        pytest_run(['tests/test_release_export_closure.py', 'tests/test_public_release.py']),
    ])
    ret09_wf_ok = bool((rg_checks.get('vps_deploy_workflow') or {}).get('ok'))
    record(
        'RET09',
        run=ret09_tests,
        status='PASS' if (ret09_tests['exit_code'] == 0 and ret09_tests['passed'] > 0 and ret09_wf_ok) else 'FAIL',
        evidence_refs=['tools/public_release/build_vps_deploy_bundle.py', '.github/workflows/vps-run.yml', 'tools/public_release/v17m_ci_audit.py'],
        gate_group='RET',
    )

    ret10_ok = bool((rg_checks.get('maintenance_context_isolation') or {}).get('ok')) and kb_run['exit_code'] == 0
    record(
        'RET10',
        run=kb_run,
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
        record(
            gid,
            run=l_tests,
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
    elif l04_passed and l04_actual_dur >= 86400 and l04_r18 == 'PASS_OBSERVED' and l04_b18 == 'PASS_OBSERVED':
        l04_status = 'PASS'
    elif l04_passed and l04_actual_dur > 0:
        l04_status = 'PARTIAL_OBSERVED'
    else:
        l04_status = 'NOT_RUN'
    record(
        'L04',
        run=l_tests,
        status=l04_status,
        expected={
            'pytest_exit_code': 0,
            'actual_duration_seconds_min': 86400,
            'r18_02_24h_status': 'PASS_OBSERVED',
            'b18_09_72h_status': 'PASS_OBSERVED',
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
        isinstance(f15, Mapping)
        and f15.get('status') == 'PASS'
        and bool(f15.get('screenshot_refs'))
        and bool(f15.get('recording_refs'))
        and feature_media['F15']['content_verified']
    )
    matrix_ref = str(matrix_path) if matrix_path is not None else 'acceptance://feature_acceptance_matrix.json'
    record(
        'U05',
        run=commercial_ui_mjs,
        status='PASS' if (commercial_ui_mjs['exit_code'] == 0 and commercial_ui_mjs['passed'] > 0 and f15_ok) else 'FAIL',
        expected={'node_exit_code': 0, 'feature_F15_status': 'PASS', 'screenshots_and_recordings_present': True},
        actual={
            'node_exit_code': commercial_ui_mjs['exit_code'],
            'feature_F15_status': f15.get('status') if isinstance(f15, Mapping) else None,
            'screenshot_count': len(f15.get('screenshot_refs') or []) if isinstance(f15, Mapping) else 0,
            'recording_count': len(f15.get('recording_refs') or []) if isinstance(f15, Mapping) else 0,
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
        status=a03_status,
        expected={'sandbox_oidc_pytest_exit_code': 0, 'production_qq_wechat_google_credentials_verified': True},
        actual={
            'sandbox_oidc_pytest_exit_code': a_tests['exit_code'],
            'production_oauth_credentials_present': prod_oauth_ready,
            'reason': 'production_oauth_credentials_ready' if prod_oauth_ready else 'production_qq_wechat_google_oauth_credentials_and_review_absent',
        },
        evidence_refs=['deploy/mimi_cli/account_auth.py', 'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py', matrix_ref],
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
        status=a04_status,
        expected={'apple_4_8_config_pytest_exit_code': 0, 'xcode_app_and_iphoneos_sdk_present': True},
        actual={
            'apple_4_8_config_pytest_exit_code': a_tests['exit_code'],
            'iphoneos_sdk_present': ios_sdk_present,
            'xcode_app_present': Path('/Applications/Xcode.app').is_dir(),
            'xcrun_output': xcrun_res['output_tail'],
        },
        evidence_refs=['deploy/mimi_cli/account_auth.py', 'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py', matrix_ref],
        gate_group='A',
    )

    a05_run = _combine_runs([a_tests, commercial_ui_mjs])
    f11 = feature_by_id.get('F11')
    f11_ui_ok = (
        isinstance(f11, Mapping)
        and bool(f11.get('screenshot_refs'))
        and bool(f11.get('recording_refs'))
        and bool((f11.get('motion_assertions') or {}).get('switcher_and_delete_dialog'))
        and feature_media['F11']['content_verified']
    )
    record(
        'A05',
        run=a05_run,
        status='PASS' if (a05_run['exit_code'] == 0 and a05_run['passed'] > 0 and f11_ui_ok) else 'FAIL',
        expected={'auth_ui_and_server_exit_code': 0, 'feature_F11_ui_screenshots_and_recording': True},
        actual={
            'auth_ui_and_server_exit_code': a05_run['exit_code'],
            'f11_screenshot_count': len(f11.get('screenshot_refs') or []) if isinstance(f11, Mapping) else 0,
            'f11_recording_count': len(f11.get('recording_refs') or []) if isinstance(f11, Mapping) else 0,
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

    f01_ok = isinstance(f01, Mapping) and f01.get('status') == 'PASS'
    f12_ui_ok = (isinstance(f12, Mapping) and bool(f12.get('screenshot_refs'))
                  and bool(f12.get('recording_refs')) and feature_media['F12']['content_verified'])
    f14_ok = isinstance(f14, Mapping) and f14.get('status') == 'PASS'
    f16_ok = isinstance(f16, Mapping) and f16.get('status') == 'PASS'
    f17_ok = isinstance(f17, Mapping) and f17.get('status') == 'PASS'

    record(
        'BZ01',
        run=_combine_runs([bz_official_pure_py, bz_billing_py, bz_server_py]),
        evidence_refs=['deploy/mimi_cli/official_services.py', 'deploy/mimi_cli/hosted_metering.py', 'deploy/mimi_cli/tests/test_v18_official_services_and_pure.py'],
        gate_group='BZ',
    )

    bz02_run = _combine_runs([bz_referral_py, bz_server_py, commercial_ui_mjs])
    record(
        'BZ02',
        run=bz02_run,
        status='PASS' if (bz02_run['exit_code'] == 0 and bz02_run['passed'] > 0 and f01_ok) else 'FAIL',
        evidence_refs=['deploy/mimi_cli/mimi_onboarding.py', 'frontend/tests/v18_commercial_auth_ota_ui.test.mjs', matrix_ref],
        gate_group='BZ',
    )

    record(
        'BZ03',
        run=_combine_runs([bz_official_pure_py, bz_server_py, commercial_ui_mjs]),
        evidence_refs=['deploy/mimi_cli/official_services.py', 'deploy/mimi_cli/tests/test_v18_official_services_and_pure.py'],
        gate_group='BZ',
    )

    bz04_run = _combine_runs([bz_official_pure_py, bz_server_py, commercial_ui_mjs])
    record(
        'BZ04',
        run=bz04_run,
        status='PASS' if (bz04_run['exit_code'] == 0 and bz04_run['passed'] > 0 and f14_ok) else 'FAIL',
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
        status=bz05_status,
        expected={'cps_validation_tests_exit_code': 0, 'verified_personal_tencent_cps_url_configured': True},
        actual={
            'cps_validation_tests_exit_code': bz05_run['exit_code'],
            'live_referral_configured': live_referral_ready,
            'reason': 'verified_cps_url_configured' if live_referral_ready else 'real_personal_tencent_cps_referral_url_not_configured',
        },
        evidence_refs=['deploy/mimi_cli/cloud_onboarding.py', 'deploy/mimi_cli/tests/test_v18_tencent_referral_and_onboarding.py', matrix_ref],
        gate_group='BZ',
    )

    record(
        'BZ06',
        run=_combine_runs([bz_referral_py, bz_ops_py, commercial_ui_mjs]),
        evidence_refs=['deploy/mimi_cli/cloud_onboarding.py', 'deploy/mimi_cli/commercial_ops.py', 'deploy/mimi_cli/tests/test_v18_tencent_referral_and_onboarding.py'],
        gate_group='BZ',
    )

    record(
        'BZ07',
        run=_combine_runs([bz_billing_py, bz_comp_mjs, bz_server_py]),
        evidence_refs=['deploy/mimi_cli/hosted_metering.py', 'frontend/web/shared/workshop/quota.js', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py'],
        gate_group='BZ',
    )

    record(
        'BZ08',
        run=_combine_runs([bz_billing_py, bz_level0_py, bz_official_pure_py]),
        evidence_refs=['deploy/mimi_cli/commercial_payments.py', 'deploy/mimi_cli/level0_api.py', 'deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py'],
        gate_group='BZ',
    )

    record(
        'BZ09',
        run=_combine_runs([bz_billing_py, bz_server_py]),
        evidence_refs=['deploy/mimi_cli/hosted_metering.py', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py'],
        gate_group='BZ',
    )

    record(
        'BZ10',
        run=_combine_runs([bz_billing_py, bz_level0_py]),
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
        status=bz11_status,
        expected={'sandbox_payment_tests_exit_code': 0, 'live_merchant_and_deepseek_commercial_auth': True},
        actual={
            'sandbox_payment_tests_exit_code': bz11_run['exit_code'],
            'live_merchant_and_commercial_auth_ready': live_commercial_ready,
            'reason': 'live_commercial_authorized' if live_commercial_ready else 'live_payment_merchant_credentials_and_upstream_resale_auth_absent',
        },
        evidence_refs=['deploy/mimi_cli/commercial_payments.py', 'deploy/mimi_cli/tests/test_v18_commercial_billing.py', matrix_ref],
        gate_group='BZ',
    )

    bz12_run = _combine_runs([bz_level0_py, bz_server_py])
    record(
        'BZ12',
        run=bz12_run,
        status='PASS' if (bz12_run['exit_code'] == 0 and bz12_run['passed'] > 0 and f16_ok) else 'FAIL',
        evidence_refs=['deploy/mimi_cli/level0_api.py', 'deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py', matrix_ref],
        gate_group='BZ',
    )

    bz13_run = _combine_runs([bz_billing_py, commercial_ui_mjs, bz_comp_mjs])
    record(
        'BZ13',
        run=bz13_run,
        status='PASS' if (bz13_run['exit_code'] == 0 and bz13_run['passed'] > 0 and f12_ui_ok) else 'FAIL',
        evidence_refs=['frontend/web/features/commercial/feature.js', 'frontend/tests/v18_commercial_auth_ota_ui.test.mjs', matrix_ref],
        gate_group='BZ',
    )

    bz14_run = _combine_runs([bz_ops_py, bz_server_py])
    record(
        'BZ14',
        run=bz14_run,
        status='PASS' if (bz14_run['exit_code'] == 0 and bz14_run['passed'] > 0 and f17_ok) else 'FAIL',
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
        bz15_run['exit_code'] == 0
        and bz15_run['passed'] > 0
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
    if not chains_ok:
        bz15_status = 'FAIL'
    elif not external_blockers:
        bz15_status = 'PASS'
    else:
        bz15_status = 'WAIT_COMMERCIAL'
    record(
        'BZ15',
        run=bz15_run,
        status=bz15_status,
        expected={
            'four_sandbox_free_byok_pure_ota_chains_pass': True,
            'live_merchant_and_referral_ready': True,
        },
        actual={
            'tests_exit_code': bz15_run['exit_code'],
            'four_sandbox_free_byok_pure_ota_chains_passed': chains_ok,
            'matrix_chains': {'F01': f01_ok, 'F14': f14_ok, 'F15': f15_ok, 'F16': f16_ok, 'F17': f17_ok},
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

    # Evaluate all 69 gates via closure_gates (zero-inflation enforced)
    report = cg._evaluate_legacy_disk_receipts(
        receipt_dir=rdir,
        candidate_sha=sha,
        inventory=inventory,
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
