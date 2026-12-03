"""RET01 Canonical Authority Registry & RET08 Permanent Anti-Resurrection CI Guard.

Enforces single canonical ownership across core subsystems, detects resurrected
retired trees/dependencies/fallbacks, and explicitly respects bounded
legitimate exceptions (historical guidance/retirement archives, jeon_eval,
isolated dev browser test dependencies, and legal NOTICE/LICENSE files).
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]

CANONICAL_AUTHORITIES: dict[str, dict[str, Any]] = {
    't0_controller': {
        'module': 'engineering/parallel_control/t0_unified_controller.py',
        'producer': 'T0UnifiedController',
        'consumer': 'engineering.parallel_control.store.Store',
        'entrypoint': 'engineering.parallel_control.t0_unified_controller:build_unified_authority',
    },
    'store_ledger': {
        'module': 'engineering/parallel_control/store.py',
        'producer': 'Store',
        'consumer': 'engineering.parallel_control.t0_unified_controller.T0UnifiedController',
        'entrypoint': 'engineering.parallel_control.store:Store',
    },
    'agent_browser': {
        'module': 'adapters/browser_runtime/wpe_driver.py',
        'delegate_module': 'adapters/browser_runtime/engine.py',
        'producer': 'WPENativeDriver',
        'consumer': 'adapters.browser_runtime.engine.BrowserEngine',
        'entrypoint': 'adapters.browser_runtime.wpe_driver:WPENativeDriver',
    },
    'maintenance_kb': {
        'module': 'deploy/mimi_cli/mimi_maintenance_daemon.py',
        'producer': 'MaintenanceDaemon',
        'consumer': 'engineering.parallel_control.t0_unified_controller.T0UnifiedController',
        'entrypoint': 'deploy.mimi_cli.mimi_maintenance_daemon:query_kb_readonly',
    },
    'payment_sandbox': {
        'module': 'deploy/mimi_cli/payment_sandbox.py',
        'producer': 'PaymentSandboxService',
        'consumer': 'deploy.mimi_cli.level0_api.Level0APIService',
        'entrypoint': 'deploy.mimi_cli.payment_sandbox:PaymentSandboxService',
    },
    'native_services': {
        'module': 'deploy/mimi_cli/native_service_registry.py',
        'producer': 'ChannelRegistry',
        'consumer': 'deploy.mimi_cli.level0_api.Level0APIService',
        'entrypoint': 'deploy.mimi_cli.native_service_registry:ChannelRegistry',
    },
    'level0_api': {
        'module': 'deploy/mimi_cli/level0_api.py',
        'producer': 'Level0APIService',
        'consumer': 'frontend/web/shell/main.js',
        'entrypoint': 'deploy.mimi_cli.level0_api:Level0APIService',
    },
    'frontend_shell': {
        'module': 'frontend/web/shell/main.js',
        'producer': 'frontend/web/shell/main.js',
        'consumer': 'frontend/index.html',
        'entrypoint': 'frontend/web/shell/main.js',
    },
    'public_exporter': {
        'module': 'tools/public_release/export_candidate.py',
        'producer': 'build_canonical',
        'consumer': '.github/workflows/public-extract.yml',
        'entrypoint': 'tools.public_release.export_candidate:main',
    },
    'vps_deploy_bundle': {
        'module': 'tools/public_release/build_vps_deploy_bundle.py',
        'producer': 'build_vps_deploy_bundle',
        'consumer': '.github/workflows/vps-run.yml',
        'entrypoint': 'tools.public_release.build_vps_deploy_bundle:main',
    },
}

RETIRED_DUPLICATE_TREES: tuple[str, ...] = (
    'incoming',
    'projects',
    'materials',
    'research',
)

RETIRED_FRONTEND_EVIDENCE_DIRS: tuple[str, ...] = (
    'frontend/tests/features/attachments/evidence',
    'frontend/tests/features/groups/evidence',
    'frontend/tests/features/gu_actions/evidence',
    'frontend/tests/features/gu_renderer/ci_fixture/evidence',
    'frontend/tests/features/gu_renderer/evidence',
    'frontend/tests/features/mimi_feed_source/evidence',
    'frontend/tests/features/mimi_feed_state/evidence',
    'frontend/tests/features/mimi_goals/evidence',
    'frontend/tests/features/mimi_today_brief/evidence',
    'frontend/tests/features/notifications/evidence',
    'frontend/tests/features/org_actual/evidence',
    'frontend/tests/features/org_formal/evidence',
    'frontend/tests/features/preferences/c0_native_host/evidence',
    'frontend/tests/features/preferences/evidence',
    'frontend/tests/features/workshop_flags/evidence',
    'frontend/tests/features/workshop_redo/evidence',
)

ALLOWED_TEST_REFERENCED_EVIDENCE_DIRS: frozenset[str] = frozenset({
    'frontend/tests/features/asr/evidence',
    'frontend/tests/features/chat_feedback/evidence',
    'frontend/tests/features/mimi_tasks/evidence',
    'frontend/tests/features/target_role/evidence',
    'frontend/tests/features/workshop_accept/evidence',
    'frontend/tests/features/workshop_hold_stop/evidence',
})

MAX_FRONTEND_EVIDENCE_TOTAL_BYTES: int = 15 * 1024 * 1024  # 15 MiB ceiling for remaining test-referenced fixtures

BOUNDED_EXCEPTION_PREFIXES: tuple[str, ...] = (
    'docs/history/guidance-20261111/',
    'docs/history/retirement-20261129/',
    'docs/history/retirement-20261202/',
    'evals/jeon_eval/',
)

BOUNDED_EXCEPTION_FILES: frozenset[str] = frozenset({
    'requirements-dev-browser-tests.txt',
})

LEGAL_FILE_NAMES: frozenset[str] = frozenset({
    'NOTICE',
    'NOTICE.TXT',
    'NOTICE.MD',
    'LICENSE',
    'LICENSE.TXT',
    'LICENSE.MD',
    'COPYING',
})

_PLAYWRIGHT_REQ_RE = re.compile(r'^playwright(?:\b|[=<>!~\[])', re.IGNORECASE)
_GIT_ARCHIVE_HEAD_RE = re.compile(r'git\s+archive\b[^\n]*\bHEAD\b')
_GIT_ARCHIVE_TGZ_RE = re.compile(r'git\s+archive\b[^\n]*--format=tar\.gz')


def is_bounded_legitimate_exception(rel_path: str | Path) -> bool:
    """Return True if *rel_path* is an explicitly bounded legitimate exception."""
    posix = Path(rel_path).as_posix().lstrip('./')
    if posix in BOUNDED_EXCEPTION_FILES:
        return True
    for prefix in BOUNDED_EXCEPTION_PREFIXES:
        trimmed = prefix.rstrip('/')
        if posix == trimmed or posix.startswith(prefix):
            return True
    base_upper = Path(posix).name.upper()
    if base_upper in LEGAL_FILE_NAMES or base_upper.startswith(('NOTICE.', 'LICENSE.', 'COPYING.')):
        return True
    return False


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding='utf-8')
    except OSError:
        return None


def _requirement_names(req_text: str) -> list[str]:
    names: list[str] = []
    for raw_line in req_text.splitlines():
        line = raw_line.split('#', 1)[0].strip()
        if not line or line.startswith('-'):
            continue
        names.append(line)
    return names


def _check_engine_py(engine_path: Path) -> list[str]:
    text = _read_text(engine_path)
    if text is None:
        return ['MISSING_ENGINE_FILE:adapters/browser_runtime/engine.py']

    violations: list[str] = []
    has_wpe_ref = 'WPENativeDriver' in text or 'WPEBrowserTransport' in text or 'wpe_driver' in text
    if not has_wpe_ref:
        violations.append('MISSING_WPE_DELEGATION_IN_ENGINE:adapters/browser_runtime/engine.py')

    try:
        tree = ast.parse(text, filename=str(engine_path))
    except SyntaxError as exc:
        violations.append(f'ENGINE_SYNTAX_ERROR:adapters/browser_runtime/engine.py:{exc.lineno}')
        return violations

    has_playwright_or_chromium = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if 'playwright' in (alias.name or '').lower():
                    has_playwright_or_chromium = True
        elif isinstance(node, ast.ImportFrom):
            if 'playwright' in (node.module or '').lower():
                has_playwright_or_chromium = True
        elif isinstance(node, ast.Attribute) and node.attr == 'chromium':
            has_playwright_or_chromium = True
        elif isinstance(node, ast.Name) and node.id == 'async_playwright':
            has_playwright_or_chromium = True

    if has_playwright_or_chromium:
        # Playwright/Chromium may exist ONLY behind an explicit fail-closed
        # LEGACY_BROWSER_ENGINE_RETIRED guard that blocks production & normal calls.
        guard_tokens = (
            'LEGACY_BROWSER_ENGINE_RETIRED',
            'allow_isolated_test_compat',
            '_is_production_runtime',
        )
        missing_guards = [tok for tok in guard_tokens if tok not in text]
        if missing_guards:
            violations.append(
                'LEGACY_BROWSER_FALLBACK_IN_ENGINE:adapters/browser_runtime/engine.py:'
                + ','.join(missing_guards)
            )
        else:
            guard_pos = text.find('LEGACY_BROWSER_ENGINE_RETIRED')
            pw_pos = text.find('async_playwright')
            if pw_pos != -1 and guard_pos > pw_pos:
                violations.append('UNGUARDED_PLAYWRIGHT_BEFORE_RETIREMENT_CHECK:adapters/browser_runtime/engine.py')

    return list(dict.fromkeys(violations))


def _check_vm_runtime_py(vm_path: Path) -> list[str]:
    text = _read_text(vm_path)
    if text is None:
        return ['MISSING_VM_RUNTIME:deploy/mimi_cli/mimi_vm_runtime.py']

    violations: list[str] = []
    has_wpe_probe = (
        'LEGACY_BROWSER_ENGINE_RETIRED' in text
        or (
            '_WPE_GUEST_PROBE_SCRIPT' in text
            and '_interpret_linux_guest_browser_probe' in text
            and 'wpe_ready' in text
        )
    )
    if not has_wpe_probe:
        violations.append('MISSING_WPE_RETIREMENT_GUARD:deploy/mimi_cli/mimi_vm_runtime.py')

    legacy_probe_tokens = (
        'command -v google-chrome',
        'command -v firefox',
        'command -v chromium',
        'command -v ego-browser',
        '"engine_family": "wpe-webkit" if is_wpe else ("chromium"',
        "'engine_family': 'wpe-webkit' if is_wpe else ('chromium'",
        '"reason": "egolite_app_present"',
        "'reason': 'egolite_app_present'",
    )
    for token in legacy_probe_tokens:
        if token in text:
            violations.append(f'LEGACY_BROWSER_READY_PROBE_IN_VM_RUNTIME:{token}')

    return list(dict.fromkeys(violations))


def _check_maintenance_daemon_py(daemon_path: Path) -> list[str]:
    text = _read_text(daemon_path)
    if text is None:
        return ['MISSING_MAINTENANCE_DAEMON:deploy/mimi_cli/mimi_maintenance_daemon.py']

    try:
        tree = ast.parse(text, filename=str(daemon_path))
    except SyntaxError as exc:
        return [f'MAINTENANCE_DAEMON_SYNTAX_ERROR:{exc.lineno}']

    assigned_nonempty = False
    load_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == 'DEFAULT_EXCLUDED_CONTEXT_PREFIXES':
                    if isinstance(node.value, (ast.Tuple, ast.List, ast.Set)) and len(node.value.elts) > 0:
                        assigned_nonempty = True
                    elif isinstance(node.value, ast.Call) and len(node.value.args) > 0:
                        assigned_nonempty = True
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == 'DEFAULT_EXCLUDED_CONTEXT_PREFIXES':
                if node.value is not None:
                    assigned_nonempty = True
        elif isinstance(node, ast.Name) and node.id == 'DEFAULT_EXCLUDED_CONTEXT_PREFIXES' and isinstance(node.ctx, ast.Load):
            load_count += 1

    violations: list[str] = []
    if not assigned_nonempty:
        violations.append('MISSING_RET10_EXCLUDED_PREFIXES_DEFINITION:deploy/mimi_cli/mimi_maintenance_daemon.py')
    elif load_count == 0:
        violations.append('UNUSED_RET10_EXCLUDED_PREFIXES:deploy/mimi_cli/mimi_maintenance_daemon.py')
    return violations


def audit_retirement_invariants(
    repo_root: Path = ROOT,
    *,
    require_retired_dirs_removed: bool = True,
) -> dict[str, Any]:
    """Audit RET01 canonical authority and RET08 anti-resurrection invariants."""
    root = Path(repo_root).resolve()
    violations: list[str] = []
    checks: dict[str, dict[str, Any]] = {}

    # 1. RET01: Canonical authorities exist and declare producer/consumer/entrypoint
    authority_report: dict[str, Any] = {}
    auth_violations: list[str] = []
    for subsystem, spec in CANONICAL_AUTHORITIES.items():
        mod_rel = spec['module']
        mod_ok = (root / mod_rel).is_file()
        del_rel = spec.get('delegate_module')
        del_ok = (root / del_rel).is_file() if del_rel else True
        meta_ok = all(bool(str(spec.get(k) or '').strip()) for k in ('producer', 'consumer', 'entrypoint'))
        if not mod_ok:
            auth_violations.append(f'MISSING_CANONICAL_OWNER:{subsystem}:{mod_rel}')
        if del_rel and not del_ok:
            auth_violations.append(f'MISSING_CANONICAL_DELEGATE:{subsystem}:{del_rel}')
        if not meta_ok:
            auth_violations.append(f'INCOMPLETE_CANONICAL_METADATA:{subsystem}')
        authority_report[subsystem] = {
            **spec,
            'module_exists': mod_ok,
            'delegate_exists': del_ok if del_rel else None,
        }
    violations.extend(auth_violations)
    checks['canonical_authorities'] = {
        'ok': len(auth_violations) == 0,
        'count': len(CANONICAL_AUTHORITIES),
        'violations': auth_violations,
    }

    # 2. Retired duplicate/project trees must not remain active when required
    tree_violations: list[str] = []
    tree_details: dict[str, Any] = {}
    if require_retired_dirs_removed:
        for dirname in RETIRED_DUPLICATE_TREES:
            tdir = root / dirname
            exists = tdir.exists()
            sample_files: list[str] = []
            if tdir.is_dir():
                for p in sorted(tdir.rglob('*')):
                    if p.is_file():
                        rel = p.relative_to(root).as_posix()
                        if not is_bounded_legitimate_exception(rel):
                            sample_files.append(rel)
                            if len(sample_files) >= 5:
                                break
            elif exists:
                sample_files.append(dirname)
            active = exists and (bool(sample_files) or (tdir.is_dir() and any(tdir.iterdir())))
            if exists and not tdir.is_dir():
                active = True
            if active or exists:
                tree_violations.append(f'RETIRED_TREE_ACTIVE:{dirname}')
            tree_details[dirname] = {'exists': exists, 'sample_files': sample_files}
        violations.extend(tree_violations)
        checks['retired_trees'] = {
            'ok': len(tree_violations) == 0,
            'enforced': True,
            'trees': tree_details,
            'violations': tree_violations,
        }
    else:
        checks['retired_trees'] = {
            'ok': True,
            'enforced': False,
            'trees': {d: {'exists': (root / d).exists()} for d in RETIRED_DUPLICATE_TREES},
            'violations': [],
        }

    # 3. RET03: Production requirements exclude playwright; isolated dev requirements hold it
    req_violations: list[str] = []
    prod_req_path = root / 'requirements-convergence.txt'
    dev_req_path = root / 'requirements-dev-browser-tests.txt'
    prod_text = _read_text(prod_req_path)
    if prod_text is None:
        req_violations.append('MISSING_PRODUCTION_REQUIREMENTS:requirements-convergence.txt')
    else:
        for req_line in _requirement_names(prod_text):
            if _PLAYWRIGHT_REQ_RE.match(req_line):
                req_violations.append('PLAYWRIGHT_IN_PRODUCTION_REQUIREMENTS:requirements-convergence.txt')
                break
    dev_text = _read_text(dev_req_path)
    if dev_text is None:
        req_violations.append('MISSING_ISOLATED_DEV_BROWSER_REQUIREMENTS:requirements-dev-browser-tests.txt')
    else:
        has_dev_pw = any(_PLAYWRIGHT_REQ_RE.match(line) for line in _requirement_names(dev_text))
        if not has_dev_pw:
            req_violations.append('PLAYWRIGHT_MISSING_FROM_DEV_BROWSER_REQUIREMENTS:requirements-dev-browser-tests.txt')
    violations.extend(req_violations)
    checks['browser_requirements'] = {
        'ok': len(req_violations) == 0,
        'production_file': 'requirements-convergence.txt',
        'isolated_dev_file': 'requirements-dev-browser-tests.txt',
        'isolated_dev_is_bounded_exception': is_bounded_legitimate_exception('requirements-dev-browser-tests.txt'),
        'violations': req_violations,
    }

    # 4. RET08/RET09: vps-run.yml must use build_vps_deploy_bundle.py and never git archive HEAD
    vps_violations: list[str] = []
    vps_wf_path = root / '.github' / 'workflows' / 'vps-run.yml'
    vps_text = _read_text(vps_wf_path)
    if vps_text is None:
        vps_violations.append('MISSING_VPS_WORKFLOW:.github/workflows/vps-run.yml')
    else:
        if _GIT_ARCHIVE_HEAD_RE.search(vps_text) or _GIT_ARCHIVE_TGZ_RE.search(vps_text):
            vps_violations.append('LEGACY_GIT_ARCHIVE_HEAD_IN_VPS_WORKFLOW:.github/workflows/vps-run.yml')
        if 'build_vps_deploy_bundle.py' not in vps_text:
            vps_violations.append('MISSING_VPS_DEPLOY_BUNDLE_CALL:.github/workflows/vps-run.yml')
    violations.extend(vps_violations)
    checks['vps_deploy_workflow'] = {
        'ok': len(vps_violations) == 0,
        'workflow': '.github/workflows/vps-run.yml',
        'violations': vps_violations,
    }

    # 5. RET02/RET08: WPE-only production browser engine and VM probe
    browser_violations = _check_engine_py(root / 'adapters' / 'browser_runtime' / 'engine.py')
    vm_violations = _check_vm_runtime_py(root / 'deploy' / 'mimi_cli' / 'mimi_vm_runtime.py')
    all_browser_violations = list(dict.fromkeys(browser_violations + vm_violations))
    violations.extend(all_browser_violations)
    checks['agent_browser_wpe_only'] = {
        'ok': len(all_browser_violations) == 0,
        'engine_violations': browser_violations,
        'vm_runtime_violations': vm_violations,
        'violations': all_browser_violations,
    }

    # 6. RET10: Maintenance daemon enforces DEFAULT_EXCLUDED_CONTEXT_PREFIXES
    ret10_violations = _check_maintenance_daemon_py(root / 'deploy' / 'mimi_cli' / 'mimi_maintenance_daemon.py')
    violations.extend(ret10_violations)
    checks['maintenance_context_isolation'] = {
        'ok': len(ret10_violations) == 0,
        'module': 'deploy/mimi_cli/mimi_maintenance_daemon.py',
        'violations': ret10_violations,
    }

    # 6b. C01: Retired frontend historical evidence trees must not resurrect, and active evidence stays bounded
    ev_violations: list[str] = []
    resurrected_ev_dirs: list[str] = []
    if require_retired_dirs_removed:
        for ev_rel in RETIRED_FRONTEND_EVIDENCE_DIRS:
            ev_path = root / ev_rel
            if ev_path.exists() and (not ev_path.is_dir() or any(ev_path.rglob('*'))):
                resurrected_ev_dirs.append(ev_rel)
                ev_violations.append(f'RETIRED_EVIDENCE_DIR_RESURRECTED:{ev_rel}')
    fe_features_root = root / 'frontend' / 'tests' / 'features'
    active_ev_bytes = 0
    unexpected_ev_dirs: list[str] = []
    if fe_features_root.is_dir():
        for ev_dir in sorted(fe_features_root.rglob('evidence')):
            if not ev_dir.is_dir():
                continue
            rel_ev = ev_dir.relative_to(root).as_posix()
            dir_bytes = sum(p.stat().st_size for p in ev_dir.rglob('*') if p.is_file())
            active_ev_bytes += dir_bytes
            if rel_ev not in ALLOWED_TEST_REFERENCED_EVIDENCE_DIRS and rel_ev not in RETIRED_FRONTEND_EVIDENCE_DIRS and dir_bytes > 0:
                unexpected_ev_dirs.append(rel_ev)
                ev_violations.append(f'UNDECLARED_FRONTEND_EVIDENCE_DIR:{rel_ev}')
    if active_ev_bytes > MAX_FRONTEND_EVIDENCE_TOTAL_BYTES:
        ev_violations.append(
            f'FRONTEND_EVIDENCE_BUDGET_EXCEEDED:{active_ev_bytes}>{MAX_FRONTEND_EVIDENCE_TOTAL_BYTES}'
        )
    violations.extend(ev_violations)
    checks['frontend_evidence_hygiene'] = {
        'ok': len(ev_violations) == 0,
        'retired_dirs_checked': len(RETIRED_FRONTEND_EVIDENCE_DIRS),
        'resurrected_dirs': resurrected_ev_dirs,
        'unexpected_dirs': unexpected_ev_dirs,
        'active_evidence_bytes': active_ev_bytes,
        'max_evidence_bytes': MAX_FRONTEND_EVIDENCE_TOTAL_BYTES,
        'violations': ev_violations,
    }

    # 7. Bounded legitimate exceptions inventory (never flagged as violations)
    present_exceptions: list[str] = []
    for rel in (*BOUNDED_EXCEPTION_PREFIXES, *BOUNDED_EXCEPTION_FILES):
        p = root / rel.rstrip('/')
        if p.exists() and is_bounded_legitimate_exception(rel):
            present_exceptions.append(rel)
    for legal_name in sorted(LEGAL_FILE_NAMES):
        if (root / legal_name).is_file() and is_bounded_legitimate_exception(legal_name):
            present_exceptions.append(legal_name)

    dedup_violations = list(dict.fromkeys(violations))
    return {
        'schema': 'v18-retirement-guard/1',
        'ok': len(dedup_violations) == 0,
        'repo_root': str(root),
        'require_retired_dirs_removed': require_retired_dirs_removed,
        'canonical_authorities': authority_report,
        'checks': checks,
        'bounded_exceptions': sorted(set(present_exceptions)),
        'bounded_exceptions_respected': True,
        'violations': dedup_violations,
        'violation_count': len(dedup_violations),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Audit VNext18 RET01 & RET08 retirement invariants.')
    parser.add_argument('--repo-root', type=Path, default=ROOT)
    parser.add_argument(
        '--allow-retired-dirs',
        action='store_true',
        help='Do not fail if retired top-level trees (incoming/projects/materials/research) are still present.',
    )
    parser.add_argument('--strict', action='store_true', help='Exit non-zero if any violation is detected.')
    parser.add_argument('--output', type=Path, default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)

    verdict = audit_retirement_invariants(
        args.repo_root,
        require_retired_dirs_removed=not args.allow_retired_dirs,
    )
    rendered = json.dumps(verdict, ensure_ascii=False, indent=2) + '\n'
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding='utf-8')
    print(rendered, end='')
    if args.strict and not verdict['ok']:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
