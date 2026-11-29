"""V18 RET05 / RET06 / RET10 KB Isolation, Authorized Historical Retrieval, and Regression Mapping Tests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / 'core'), str(ROOT / 'deploy' / 'hermes' / 'plugins')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.mimi_cli.mimi_maintenance_daemon import (  # noqa: E402
    DEFAULT_EXCLUDED_CONTEXT_PREFIXES,
    DEFAULT_EXCLUDED_PATH_PARTS,
    HISTORICAL_RESEARCH_AUTHORIZED_SCOPE,
    MaintenanceSignal,
    build_default_workspace_context,
    build_worker_kb_prompt_context,
    filter_default_workspace_paths,
    is_path_excluded_from_default_context,
    query_authorized_historical_evidence,
    query_kb_readonly,
)
from deploy.mimi_cli.tests.test_v18_kb_full_closure import _build_synthetic_full_archive_db  # noqa: E402


def _resolve_runtime_kb_path() -> Path | None:
    env_path = os.environ.get('MIMI_MAINTENANCE_DB_PATH') or os.environ.get('MIMI_MAINTENANCE_KB_PATH')
    if env_path:
        cand = Path(env_path).expanduser()
        if cand.is_file():
            return cand
    runtime_dir = Path(os.environ.get('MIMI_VNEXT18_RUNTIME_DIR') or (Path.home() / 'Dev' / 'vnext18-runtime'))
    cand = runtime_dir / 'maintenance.sqlite3'
    return cand if cand.is_file() else None


def test_default_context_excludes_retired_and_evidence_trees(tmp_path: Path):
    assert DEFAULT_EXCLUDED_CONTEXT_PREFIXES == (
        'incoming/',
        'projects/',
        'research/',
        'materials/',
        'docs/history/',
    )
    assert DEFAULT_EXCLUDED_PATH_PARTS == ('evidence',)

    excluded_samples = [
        'incoming/mimi-product/core/server.py',
        './incoming/mimi-ui-original/app.js',
        'projects/asli-video-pipeline/main.py',
        'research/research-os/notes.md',
        'materials/design-pack.zip',
        'docs/history/retirement-20261129/EVIDENCE_AND_DOCS_MAP.json',
        'frontend/tests/features/gu_renderer/evidence/browser.png',
        'frontend/tests/features/gu_renderer/ci_fixture/evidence/results.json',
    ]
    for p in excluded_samples:
        assert is_path_excluded_from_default_context(p) is True, f'Expected excluded: {p}'

    active_samples = [
        'deploy/mimi_cli/mimi_maintenance_daemon.py',
        'docs/program/NEXT.md',
        'frontend/web/app.js',
        'frontend/tests/features/asr/action_recovery.test.mjs',
        'adapters/browser_runtime/engine.py',
    ]
    for p in active_samples:
        assert is_path_excluded_from_default_context(p) is False, f'Expected allowed: {p}'

    filtered = filter_default_workspace_paths(excluded_samples + active_samples)
    assert filtered == active_samples

    ws_ctx = build_default_workspace_context(
        excluded_samples + active_samples,
        active_rule_paths=[
            'AGENTS.md',
            'incoming/mimi-product/AGENTS.md',
            'docs/history/REPOSITORY_CLEANUP_V1.1.md',
            'docs/program/NEXT.md',
        ],
    )
    assert ws_ctx['isolation_enforced'] is True
    assert ws_ctx['included_paths'] == active_samples
    assert ws_ctx['excluded_paths'] == excluded_samples
    assert ws_ctx['included_rule_paths'] == ['AGENTS.md', 'docs/program/NEXT.md']
    assert ws_ctx['excluded_rule_paths'] == [
        'incoming/mimi-product/AGENTS.md',
        'docs/history/REPOSITORY_CLEANUP_V1.1.md',
    ]

    full_db = tmp_path / 'full.sqlite3'
    _build_synthetic_full_archive_db(full_db)
    sig = MaintenanceSignal(
        trigger_kind='health_probe',
        source_id='probe-mcp',
        component='mcp/manager.py',
        ok=False,
        defect_code='H01_TRANSPORT_LEAK',
        summary='tools/list leaves transport handle open',
    )
    kb_ctx = query_kb_readonly(full_db, component=sig.component, query_text=sig.summary, defect_code=sig.defect_code)
    # Inject a simulated retired source_ref into risk to ensure default prompt redacts it
    kb_ctx['matching_risks'].append({
        'risk_id': 'H99',
        'priority': 'P1',
        'mechanism': 'F01',
        'title': 'Retired ref check',
        'source_ref': 'docs/history/legacy_contract.md',
        'repro': 'test',
    })
    prompt = build_worker_kb_prompt_context(
        sig,
        {'kb_context': kb_ctx},
        max_chars=2400,
        workspace_paths=['incoming/old.py', 'projects/x/a.py', 'deploy/mimi_cli/mimi_maintenance_daemon.py'],
        active_rule_paths=['docs/history/old_rule.md', 'frontend/tests/features/gu_renderer/evidence/x.json', 'docs/program/NEXT.md'],
    )
    assert 'incoming/' not in prompt
    assert 'projects/' not in prompt
    assert 'docs/history/' not in prompt
    assert '/evidence/' not in prompt
    assert 'deploy/mimi_cli/mimi_maintenance_daemon.py' in prompt
    assert 'docs/program/NEXT.md' in prompt
    assert '[excluded_retired_path]' in prompt
    assert '[kb_rec:A:coding-021]' in prompt


def test_authorized_historical_query_against_real_full_archive_kb(tmp_path: Path):
    runtime_kb = _resolve_runtime_kb_path()
    if runtime_kb is None:
        pytest.skip('runtime maintenance.sqlite3 not present on host')

    res = query_kb_readonly(
        runtime_kb,
        query_text='tools/list',
        allowed_scope=HISTORICAL_RESEARCH_AUTHORIZED_SCOPE,
        limit=5,
    )
    assert res['query_status'] == 'OK_MATCHED'
    assert res['import_mode'] == 'FULL_ARCHIVE'
    assert res['historical_research_authorized'] is True
    assert res['inventory_counts'] == {
        'evidence_records': 771,
        'raw_verified_records': 771,
        'source_urls': 1106,
        'record_source_links': 1402,
    }
    assert set(res['archive_rounds'].keys()) == {'A', 'B', 'C'}
    assert sum(r['expected_count'] for r in res['archive_rounds'].values()) == 771
    assert len(res['matching_evidence']) >= 1

    ev = res['matching_evidence'][0]
    assert ev['record_id'] == ev['record_key']
    assert ev['raw_verified'] is True
    assert isinstance(ev['full_text'], str) and len(ev['full_text']) > 100
    assert ev['archive_round']['round_id'] in ('A', 'B', 'C')
    assert len(ev['archive_round']['sha256']) == 64
    assert len(ev['sha256']) == 64
    assert isinstance(ev['source_urls'], list)
    assert ev['locator']['kb_table'] == 'evidence_record'
    assert ev['locator']['record_id'] == ev['record_id']
    assert ev['locator']['archive_round_sha256'] == ev['archive_round']['sha256']

    exact = query_authorized_historical_evidence(
        runtime_kb,
        record_id='B:RT-25',
        allowed_scope=HISTORICAL_RESEARCH_AUTHORIZED_SCOPE,
        limit=3,
    )
    assert exact['query_status'] == 'OK_MATCHED'
    assert exact['full_archive_verified'] is True
    assert exact['matching_evidence'][0]['record_id'] == 'B:RT-25'
    assert '3347506e229b3ba60a12f11146e95669789c53c9' in exact['matching_evidence'][0]['full_text']
    assert len(exact['matching_evidence'][0]['source_urls']) >= 1


def test_unauthorized_historical_scope_denied(tmp_path: Path):
    full_db = tmp_path / 'full.sqlite3'
    _build_synthetic_full_archive_db(full_db, extra_meta={'scope': 'team-alpha'})

    for bad_scope in (None, 'default_workspace', 'unauthorized', 'team-alpha', {'kb_access': False}, {'historical_research': False}):
        denied = query_authorized_historical_evidence(
            full_db,
            record_id='A:coding-021',
            allowed_scope=bad_scope,
        )
        assert denied['query_status'] == 'ERROR_SCOPE_DENIED'
        assert denied['matching_evidence'] == []
        assert denied['matching_risks'] == []

    # Cross-scope tenant mismatch against query_kb_readonly
    denied_ro = query_kb_readonly(
        full_db,
        query_text='tools/list',
        allowed_scope='default_workspace',
    )
    assert denied_ro['query_status'] == 'ERROR_SCOPE_DENIED'
    assert denied_ro['matching_evidence'] == []

    # Cross-scope tenant mismatch even when historical_research_authorized is passed on wrong tenant KB
    cross_tenant = query_authorized_historical_evidence(
        full_db,
        record_id='A:coding-021',
        allowed_scope={'scope': 'historical_research_authorized', 'tenant': 'team-beta'},
    )
    assert cross_tenant['query_status'] == 'ERROR_SCOPE_DENIED'


def test_requirement_regression_map_covers_all_40_gates_and_preserves_denominators():
    gates_path = ROOT / 'docs' / 'plans' / '2026-11-28-v18-ios-testflight-motion' / 'FULL_CLOSURE_GATES.json'
    map_path = ROOT / 'docs' / 'history' / 'retirement-20261129' / 'REQUIREMENT_REGRESSION_MAP.json'

    gates_doc = json.loads(gates_path.read_text(encoding='utf-8'))
    reg_map = json.loads(map_path.read_text(encoding='utf-8'))

    expected_gate_ids = [g['id'] for g in gates_doc['gates']]
    assert len(expected_gate_ids) == 40
    mapped_gate_ids = [g['id'] for g in reg_map['gates']]
    assert mapped_gate_ids == expected_gate_ids

    denoms = reg_map['denominators_preserved']
    assert denoms['closure_gates_total'] == 40
    assert denoms['archive_records_total'] == 771
    assert denoms['archive_source_urls'] == 1106
    assert denoms['archive_record_source_links'] == 1402
    assert denoms['prior_regression_seeds'] == 24
    assert denoms['prior_risk_seeds'] == 22
    assert denoms['repair_bench_seeds'] == 120
    assert denoms['patch_templates'] == 12
    assert denoms['service_candidate_records'] == 277
    assert denoms['history_nonblind'] == 1600
    assert denoms['history_blind'] == 400
    assert denoms['history_failed'] == 27
    assert denoms['history_unverified'] == 5
    assert denoms['strict_mcp_discovery_total'] == 500
    assert denoms['strict_mcp_discovery_previously_not_passed'] == 394

    for gate in reg_map['gates']:
        assert gate['test_paths'], f"Gate {gate['id']} missing test_paths"
        assert gate['negative_counterexamples'], f"Gate {gate['id']} missing negative_counterexamples"
        for tp in gate['test_paths']:
            rel_file = tp.split('::', 1)[0]
            assert (ROOT / rel_file).is_file(), f'Referenced test file missing: {rel_file}'

    prior = reg_map['prior_contracts']
    assert [r['id'] for r in prior['regression_seeds_r01_r24']] == [f'R{i:02d}' for i in range(1, 25)]
    assert [h['id'] for h in prior['risk_seeds_h01_h22']] == [f'H{i:02d}' for i in range(1, 23)]
    h22 = next(h for h in prior['risk_seeds_h01_h22'] if h['id'] == 'H22')
    assert h22['current_status'] == 'EXTERNAL_BLOCKED'
    assert prior['repair_bench_120']['total_seeds'] == 120
    assert prior['repair_bench_120']['patch_templates_total'] == 12


def test_evidence_and_docs_map_preserves_counts_and_git_locators():
    ev_map_path = ROOT / 'docs' / 'history' / 'retirement-20261129' / 'EVIDENCE_AND_DOCS_MAP.json'
    raw_text = ev_map_path.read_text(encoding='utf-8')
    assert Path.home().as_posix() not in raw_text

    ev_map = json.loads(raw_text)
    assert ev_map['pre_retirement_locator_commit'] == 'a983dab38a6269a72c1bc71174ba56f28ba18dfb'
    assert ev_map['summary']['evidence_directories_total'] == 22
    assert ev_map['summary']['total_files'] == 748
    assert ev_map['summary']['keep_referenced_by_test_count'] >= 5

    dispositions = {d['disposition'] for d in ev_map['evidence_directories']}
    assert dispositions == {'KEEP_REFERENCED_BY_TEST', 'UNREFERENCED_REBUILDABLE_OR_HISTORICAL_EVIDENCE'}
    for d in ev_map['evidence_directories']:
        assert d['git_locator']['commit'] == 'a983dab38a6269a72c1bc71174ba56f28ba18dfb'
        assert len(d['sha256_tree']) == 64
        assert d['file_count'] == len(d['entries'])
