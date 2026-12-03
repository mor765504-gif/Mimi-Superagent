"""V18 KB01/KB02/KB03 & AC07 Full-Closure Tests.

Covers:
1. `query_kb_readonly`: `?mode=ro`, explicit `query_status` (`OK_MATCHED` | `OK_EMPTY` |
   `ERROR_UNREADABLE` | `ERROR_SCOPE_DENIED`), FTS + `evidence_record` + `raw_json`
   extraction (`RAW_VERIFIED`), `seed_evidence`, `record_source`, `applicability`,
   `risk_observation`, and `LOCATOR_INDEX` vs `FULL_ARCHIVE`.
2. `make_store_maintenance_callbacks::_dispatch`: consumes `triage` (`kb_context`),
   builds dynamic `acceptance_refs` and embeds `kb_evidence_refs` in `decision_refs`.
3. `build_worker_kb_prompt_context` + real `InputAdapter.prepare_request` -> `final_request`
   grounding, plus fail-closed behavior on missing full archive / cross-scope mismatch.
4. `run_mgrs_runtime_health_probe`: deterministic AC07 T2C-inspired conformance checker
   with zero LLM calls on healthy cycles and deterministic fault signals on violations.
5. `kb_disposition`: synthetic FULL_ARCHIVE disposition generation, honesty checks (no
   bulk-covering), fail-closed on `LOCATOR_INDEX`, and `--write-db` CHECK constraint safety.
"""
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import hashlib
import os
import subprocess
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / 'core'), str(ROOT / 'deploy' / 'hermes' / 'plugins')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core import context as core_context  # noqa: E402
from assisthub_core.store import Store as CoreStore  # noqa: E402
from deploy.mimi_cli import kb_disposition  # noqa: E402
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry  # noqa: E402
from deploy.mimi_cli.mimi_maintenance_daemon import (  # noqa: E402
    KBContextError,
    MaintenanceDaemon,
    MaintenanceSignal,
    build_worker_kb_prompt_context,
    compute_defect_fingerprint,
    make_store_maintenance_callbacks,
    query_kb_readonly,
    run_mgrs_runtime_health_probe,
)
from engineering.parallel_control.authority import (  # noqa: E402
    Authority,
    Grant,
    HostClockSample,
    PrincipalBinding,
    RepoBinding,
)
from engineering.parallel_control.contracts import RegisterTask, ResourceClaim, TaskSpec, ControlRequest  # noqa: E402
from engineering.parallel_control.mimi_native_eval_runner import (  # noqa: E402
    make_host_authority_fixture,
    make_real_input_adapter_session,
    resolve_local_deepseek_credential,
)
from engineering.parallel_control.store import Store  # noqa: E402


def _load_bootstrap_kb():
    path = ROOT / 'docs' / 'plans' / '2026-11-28-t0-maintenance' / 'bootstrap_kb.py'
    spec = importlib.util.spec_from_file_location('v18_kb_closure_bootstrap', path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _build_synthetic_full_archive_db(db_path: Path, *, extra_meta: dict[str, str] | None = None) -> list[str]:
    """Create a synthetic FULL_ARCHIVE SQLite DB using bootstrap_kb.py's exact schema."""
    bkb = _load_bootstrap_kb()
    target_sha = bkb.TARGET
    conn = sqlite3.connect(db_path)
    conn.executescript(bkb.SCHEMA)

    records = [
        (
            'A:coding-021', 'A', 'Gemini CLI', '工具发现',
            'MCP tools/list failure leaves stale transport open',
            {
                'record_key': 'A:coding-021',
                'round': 'A',
                'project': 'Gemini CLI',
                'source_record': {
                    'category': '工具发现',
                    'symptom': 'MCP tools/list failure leaves transport handle open and leaks process',
                    'mechanism': 'ensure_connected lacks cleanup in tools/list error path',
                    'fix': 'Close transport on tools/list failure and reset connection handle',
                    'status': 'merged_source_fix',
                },
                'source_urls': ['https://github.com/google-gemini/gemini-cli/pull/27619'],
            },
            [('https://github.com/google-gemini/gemini-cli/pull/27619', 'github_thread')],
        ),
        (
            'B:oc65136', 'B', 'OpenCode', 'compaction',
            'Compaction drops active amendment constraints across turns',
            {
                'record_key': 'B:oc65136',
                'round': 'B',
                'project': 'OpenCode',
                'source_record': {
                    'category': 'compaction',
                    'symptom': 'Compaction drops active user amendment constraints',
                    'mechanism': 'Summary prompt omits required_input_ids envelope',
                    'fix': 'Reinject required managed inputs on prepare_request',
                    'status': 'merged_source_fix',
                },
                'source_urls': ['https://github.com/anomalyco/opencode/pull/65136'],
            },
            [('https://github.com/anomalyco/opencode/pull/65136', 'github_thread')],
        ),
        (
            'C:OC-04', 'C', 'OpenCode', 'compaction',
            'Duplicate report of opencode compaction constraint loss',
            {
                'record_key': 'C:OC-04',
                'round': 'C',
                'project': 'OpenCode',
                'source_record': {
                    'category': 'compaction',
                    'symptom': 'Duplicate PR 65136 compaction report',
                    'mechanism': 'Duplicate of B:oc65136',
                    'fix': 'Same fix as PR 65136',
                    'status': 'merged_source_fix',
                },
                'source_urls': ['https://github.com/anomalyco/opencode/pull/65136'],
            },
            [('https://github.com/anomalyco/opencode/pull/65136', 'github_thread')],
        ),
        (
            'C:HERMES-08', 'C', 'Hermes Agent', 'task inventory',
            'New session misses hosted background task inventory',
            {
                'record_key': 'C:HERMES-08',
                'round': 'C',
                'project': 'Hermes Agent',
                'source_record': {
                    'category': 'task inventory',
                    'symptom': 'New session fails to list background hosted tasks without ID',
                    'mechanism': 'Console snapshot omitted unpinned tasks',
                    'fix': 'Query authoritative task store scoped to caller',
                    'status': 'merged_source_fix',
                },
                'source_urls': ['https://github.com/nousresearch/hermes-agent/pull/145341'],
            },
            [('https://github.com/nousresearch/hermes-agent/pull/145341', 'github_thread')],
        ),
        (
            'A:AR001', 'A', 'Claude Code 公开源码归档', 'static_archive',
            'Static snapshot of tool execution states',
            {
                'record_key': 'A:AR001',
                'round': 'A',
                'project': 'Claude Code 公开源码归档',
                'source_record': {
                    'record_type': 'static_archive',
                    'symptom': 'Static source snapshot observation only',
                    'status': 'static_archive_only',
                },
                'source_urls': ['https://example.org/static-snapshot'],
            },
            [('https://example.org/static-snapshot', 'other')],
        ),
        (
            'B:AUG-03', 'B', 'Augment IntelliJ', 'checkpoint_watcher_race',
            'IntelliJ PSI watcher deletes files after git checkout',
            {
                'record_key': 'B:AUG-03',
                'round': 'B',
                'project': 'Augment IntelliJ',
                'source_record': {
                    'category': 'checkpoint_watcher_race',
                    'symptom': 'IntelliJ IDEA plugin deletes git checkout files',
                    'fix': 'Fixed in JetBrains IntelliJ plugin',
                    'status': 'official_release',
                },
                'source_urls': ['https://example.org/augment-intellij'],
            },
            [('https://example.org/augment-intellij', 'other')],
        ),
        (
            'A:RP36', 'A', 'PersonalAgentEval (MatrAIx)', 'benchmark',
            'External benchmark comparison across 7 agents',
            {
                'record_key': 'A:RP36',
                'round': 'A',
                'project': 'PersonalAgentEval (MatrAIx)',
                'source_record': {
                    'record_type': 'benchmark',
                    'symptom': 'External benchmark 152 tasks',
                    'status': 'external_benchmark',
                },
                'source_urls': ['https://example.org/personal-agent-eval'],
            },
            [('https://example.org/personal-agent-eval', 'other')],
        ),
        (
            'C:NOVEL-01', 'C', 'OpenClaw', 'custom_keybinding',
            'Custom desktop shortcut conflict during split pane resize',
            {
                'record_key': 'C:NOVEL-01',
                'round': 'C',
                'project': 'OpenClaw',
                'source_record': {
                    'category': 'custom_keybinding',
                    'symptom': 'Desktop split pane shortcut conflicts with OS layout',
                    'mechanism': 'Hotkey table collision',
                    'fix': '',
                    'status': 'open_report',
                },
                'source_urls': ['https://example.org/openclaw-hotkey'],
            },
            [('https://example.org/openclaw-hotkey', 'other')],
        ),
        (
            'A:PRIV-01', 'A', 'Private-Tenant-X', 'secret_leak',
            'Private internal secret token rotation issue',
            {
                'record_key': 'A:PRIV-01',
                'round': 'A',
                'project': 'Private-Tenant-X',
                'source_record': {
                    'category': 'secret_leak',
                    'symptom': 'Private tenant internal credential cache stale',
                    'mechanism': 'Private rotation hook skipped',
                    'fix': 'Flush private tenant cache on rotation',
                    'status': 'merged_source_fix',
                },
                'source_urls': ['https://example.org/private-tenant'],
            },
            [('https://example.org/private-tenant', 'other')],
        ),
    ]

    with conn:
        meta = {
            'schema_version': 'mimi-maintenance-bootstrap/1',
            'baseline_sha': target_sha,
            'import_mode': 'FULL_ARCHIVE',
            'expected_archive_sha256': bkb.ARCHIVE_SHA,
            'source_verification': 'archive bytes verified; upstream claims not reverified',
        }
        if extra_meta:
            meta.update(extra_meta)
        conn.executemany('INSERT INTO metadata VALUES(?,?)', list(meta.items()))
        for rnd in ('A', 'B', 'C'):
            cnt = sum(1 for r in records if r[1] == rnd)
            conn.execute('INSERT INTO archive_round VALUES(?,?,?,?)', (rnd, f'{rnd}.json', '0' * 64, cnt))
        for rk, rnd, proj, cat, title, raw_obj, url_pairs in records:
            conn.execute(
                'INSERT INTO evidence_record VALUES(?,?,?,?,?,?,?)',
                (rk, rnd, proj, cat, title, 'RAW_VERIFIED', json.dumps(raw_obj, ensure_ascii=False)),
            )
            conn.execute('INSERT INTO evidence_fts VALUES(?,?,?,?)', (rk, proj, cat, title))
            conn.execute('INSERT INTO applicability VALUES(?,?, "UNREVIEWED", NULL, NULL)', (rk, target_sha))
            for u, kind in url_pairs:
                conn.execute('INSERT OR IGNORE INTO source_url VALUES(?,?)', (u, kind))
                conn.execute('INSERT INTO record_source VALUES(?,?)', (rk, u))

        conn.execute(
            'INSERT INTO regression_seed VALUES(?,?,?,?,?,?,?)',
            ('R03', 'MCP失败不等于空目录', 'W01', '503/timeout/revoke', 'distinguish empty vs error', 'McpManager', 'NOT_RUN'),
        )
        conn.execute('INSERT INTO seed_evidence VALUES(?,?)', ('R03', 'A:coding-021'))
        conn.execute(
            'INSERT INTO regression_seed VALUES(?,?,?,?,?,?,?)',
            ('R06', '连续两次压缩', 'W03', 'double compaction', 'preserve constraints', 'InputAdapter', 'NOT_RUN'),
        )
        conn.execute('INSERT INTO seed_evidence VALUES(?,?)', ('R06', 'B:oc65136'))
        conn.execute(
            'INSERT INTO regression_seed VALUES(?,?,?,?,?,?,?)',
            ('R01', '新会话发现托管任务', 'W01', 'create hosted tasks', 'discover scoped tasks', 'mimi_status', 'NOT_RUN'),
        )
        conn.execute('INSERT INTO seed_evidence VALUES(?,?)', ('R01', 'C:HERMES-08'))

        conn.execute(
            'INSERT INTO risk_observation VALUES(?,?,?,?,?,?,?,?)',
            ('H01', 'F10', 'P0', target_sha, 'MCP目录失败后遗留transport', 'adapters/plugin_gateway/mcp/manager.py', 'tools/list fail', 'HYPOTHESIS_NOT_RUN'),
        )
        conn.execute(
            'INSERT INTO risk_observation VALUES(?,?,?,?,?,?,?,?)',
            ('H22', 'F02', 'P1', target_sha, '严格发现与真实任务结果差异', 'docs/program/NEXT.md', 'strict discovery', 'HYPOTHESIS_NOT_RUN'),
        )
    conn.close()
    return [r[0] for r in records]


def test_query_kb_readonly_empty_vs_error_vs_scope_denied(tmp_path: Path):
    full_db = tmp_path / 'full.sqlite3'
    _build_synthetic_full_archive_db(full_db)
    mtime_before = full_db.stat().st_mtime_ns

    # 1. OK_MATCHED across FTS + raw_json + seed_evidence + record_source + risk_observation
    matched = query_kb_readonly(
        full_db,
        component='mcp/manager.py',
        query_text='tools/list leaves transport handle open',
        defect_code='H01_TRANSPORT_LEAK',
    )
    assert matched['query_status'] == 'OK_MATCHED'
    assert matched['import_mode'] == 'FULL_ARCHIVE'
    assert len(matched['matching_evidence']) >= 1
    ev = matched['matching_evidence'][0]
    assert ev['record_key'] == 'A:coding-021'
    assert ev['raw_verified'] is True
    assert 'ensure_connected' in ev['mechanism']
    assert 'Close transport' in ev['fix']
    assert ev['raw_excerpt']
    assert any(s['seed_id'] == 'R03' for s in matched['matching_seeds'])
    assert any(r['risk_id'] == 'H01' for r in matched['matching_risks'])
    assert 'https://github.com/google-gemini/gemini-cli/pull/27619' in matched['source_urls']

    # 2. OK_EMPTY never conflated with failure
    empty = query_kb_readonly(full_db, query_text='nonexistent_xyzzy_token_88421')
    assert empty['query_status'] == 'OK_EMPTY'
    assert empty['import_mode'] == 'FULL_ARCHIVE'
    assert empty['matching_evidence'] == []
    assert empty['matching_risks'] == []

    # 3. ERROR_UNREADABLE on missing or corrupt SQLite file
    missing = query_kb_readonly(tmp_path / 'does_not_exist.sqlite3', component='mcp')
    assert missing['query_status'] == 'ERROR_UNREADABLE'
    corrupt = tmp_path / 'corrupt.sqlite3'
    corrupt.write_text('not a sqlite db', encoding='utf-8')
    corrupt_res = query_kb_readonly(corrupt, component='mcp')
    assert corrupt_res['query_status'] == 'ERROR_UNREADABLE'

    # 4. ERROR_SCOPE_DENIED on denied access or restricted private project
    denied_access = query_kb_readonly(full_db, component='mcp', allowed_scope={'kb_access': False})
    assert denied_access['query_status'] == 'ERROR_SCOPE_DENIED'
    assert denied_access['matching_evidence'] == []

    denied_priv = query_kb_readonly(
        full_db,
        component='Private-Tenant-X',
        query_text='credential cache stale',
        allowed_scope={'allowed_projects': ['Gemini CLI', 'OpenCode']},
    )
    assert denied_priv['query_status'] == 'ERROR_SCOPE_DENIED'
    assert denied_priv['matching_evidence'] == []

    # 5. LOCATOR_INDEX vs FULL_ARCHIVE distinction
    bkb = _load_bootstrap_kb()
    locator_db = tmp_path / 'locator.sqlite3'
    bkb.build(locator_db)
    loc_res = query_kb_readonly(locator_db, component='mcp')
    assert loc_res['import_mode'] == 'LOCATOR_INDEX'
    assert loc_res['query_status'] == 'OK_MATCHED'
    assert all(item['raw_verified'] is False and item['raw_excerpt'] is None for item in loc_res['matching_evidence'])

    # Strictly read-only: DB mtime untouched
    assert full_db.stat().st_mtime_ns == mtime_before


def test_dispatch_consumes_triage_and_populates_dynamic_acceptance_and_decision_refs(tmp_path: Path):
    full_db = tmp_path / 'full.sqlite3'
    _build_synthetic_full_archive_db(full_db)
    state_root = tmp_path / 'state'
    state_root.mkdir(mode=0o700)

    principal = 't0:mimi:gpt-unified-e4'
    repo_id = 'mor765504-gif/assisthub'
    auth = Authority(
        clock=lambda: HostClockSample(wall_time=time.time(), monotonic_time=time.monotonic(),
                                     boot_id='explicit-local-test-clock'),
        repos=(RepoBinding(
            repo_id=repo_id,
            root=tmp_path,
            resources=(ResourceClaim(resource_id='workspace-slots', mode='exclusive', scope=repo_id),),
        ),),
        principals=(PrincipalBinding(
            principal_ref=principal, role='C0', repo_id=repo_id, grant_ref='grant:t0', controller_epoch=4,
        ),),
        grants=(Grant(
            grant_ref='grant:t0', principal_ref=principal, repo_id=repo_id, actions=('register_task', 'transition'),
        ),),
    )
    auth.bootstrap(principal, 4)
    store = Store(state_root, auth)
    try:
        dispatch_fn, block_fn = make_store_maintenance_callbacks(
            store, auth, controller_principal=principal, repo_id=repo_id, base_sha='e252817c' + '0' * 32,
        )
        daemon = MaintenanceDaemon(kb_path=full_db, dispatch_fn=dispatch_fn, on_block_fn=block_fn)
        sig = MaintenanceSignal(
            trigger_kind='health_probe',
            source_id='probe-mcp',
            component='mcp/manager.py',
            ok=False,
            defect_code='H01_TRANSPORT_LEAK',
            summary='tools/list leaves transport handle open',
            evidence_hash='ev-h01',
        )
        res = daemon.run_cycle([sig], cycle_id='kb-c1')
        assert res['dispatched_count'] == 1
        snap = store.snapshot(repo_id)
        assert len(snap.tasks) == 1
        spec = snap.tasks[0].spec
        assert 'T0-04' in spec.acceptance_refs
        assert 'T0-07' in spec.acceptance_refs
        assert 'R03' in spec.acceptance_refs
        assert 'H01' in spec.acceptance_refs
        assert 'kb_rec:A:coding-021' in spec.acceptance_refs
        assert any(ref.startswith('maint-fp:') for ref in spec.decision_refs)
        assert any(ref.startswith('kb_evidence_refs:') for ref in spec.decision_refs)
        assert 'kb_mode:FULL_ARCHIVE' in spec.decision_refs
        assert 'kb_rec:A:coding-021' in spec.decision_refs
    finally:
        store.close()


def test_kb_context_passes_through_input_adapter_prepare_and_final_request(tmp_path: Path):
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
    prompt_ctx = build_worker_kb_prompt_context(sig, {'kb_context': kb_ctx}, max_chars=2400)

    assert len(prompt_ctx) <= 2400
    assert '[kb_rec:A:coding-021]' in prompt_ctx
    assert 'ensure_connected lacks cleanup' in prompt_ctx
    assert 'Close transport on tools/list failure' in prompt_ctx
    assert '[seed:R03]' in prompt_ctx
    assert '[risk:H01]' in prompt_ctx

    # Real InputAdapter prepare_request -> final_request -> observe_response flow
    req_item = {'message_id': 'kb-msg-1', 'amendment': prompt_ctx}
    sess = make_real_input_adapter_session(
        session_id='sess-kb-1',
        attempt_id='att-kb-1',
        required_inputs=[req_item],
    )
    ia = sess['adapter']
    child = sess['child']
    try:
        # Omission check: empty messages cannot pass consumption
        omitted_trace = None
        messages: list[dict] = []
        ia.prepare_request(child, messages)
        assert len(messages) == 1
        assert '[kb_rec:A:coding-021]' in messages[0]['content']
        assert 'ensure_connected lacks cleanup' in messages[0]['content']

        omitted_trace = ia.final_request(child, {'messages': []})
        ia.observe_response(child, omitted_trace, {'ok': True})
        assert ia.result_basis(child)['required_input_ids'] == []
        omitted_stage = ia.consumption_stage('att-kb-1', 'kb-msg-1')
        assert omitted_stage['consumed'] is False
        assert omitted_stage['stage'] == 'Routed'

        # Full grounded request inclusion -> Consumed
        trace = ia.final_request(child, {'messages': messages})
        assert ia.consumption_stage('att-kb-1', 'kb-msg-1')['consumed'] is False
        ia.observe_response(child, trace, {'ok': True})
        assert ia.tool_allowed(child)
        assert ia.result_basis(child)['required_input_ids'] == ['kb-msg-1']
        stage = ia.consumption_stage('att-kb-1', 'kb-msg-1')
        assert stage['consumed'] is True
        assert stage['stage'] == 'Consumed'
    finally:
        sess['close']()


def test_build_worker_kb_prompt_context_fails_closed_on_missing_archive_and_scope_mismatch(tmp_path: Path):
    bkb = _load_bootstrap_kb()
    locator_db = tmp_path / 'locator.sqlite3'
    bkb.build(locator_db)
    full_db = tmp_path / 'full.sqlite3'
    _build_synthetic_full_archive_db(full_db, extra_meta={'scope': 'team-alpha'})

    sig = MaintenanceSignal(
        trigger_kind='health_probe',
        source_id='probe-1',
        component='mcp',
        ok=False,
        defect_code='H01',
        summary='mcp failure',
    )

    # 1. LOCATOR_INDEX fails closed
    loc_ctx = query_kb_readonly(locator_db, component='mcp')
    with pytest.raises(KBContextError, match='KB_FULL_ARCHIVE_REQUIRED'):
        build_worker_kb_prompt_context(sig, {'kb_context': loc_ctx})

    # 2. Unreadable DB fails closed
    bad_ctx = query_kb_readonly(tmp_path / 'missing.sqlite3', component='mcp')
    with pytest.raises(KBContextError, match='KB_UNREADABLE'):
        build_worker_kb_prompt_context(sig, {'kb_context': bad_ctx})

    # 3. Scope-denied query fails closed
    denied_ctx = query_kb_readonly(full_db, component='mcp', allowed_scope={'scope': 'team-beta'})
    assert denied_ctx['query_status'] == 'ERROR_SCOPE_DENIED'
    with pytest.raises(KBContextError, match='KB_SCOPE_DENIED'):
        build_worker_kb_prompt_context(sig, {'kb_context': denied_ctx})

    # 4. Cross-scope mismatch passed in triage/signal fails closed even if kb_context had results
    ok_ctx = query_kb_readonly(full_db, component='Gemini CLI', query_text='tools/list', allowed_scope={'scope': 'team-alpha'})
    assert ok_ctx['query_status'] == 'OK_MATCHED'
    with pytest.raises(KBContextError, match='KB_CROSS_SCOPE_MISMATCH'):
        build_worker_kb_prompt_context(sig, {'kb_context': ok_ctx, 'expected_scope': 'team-beta'})

    # 5. Project allowlist mismatch fails closed
    with pytest.raises(KBContextError, match='KB_CROSS_SCOPE_MISMATCH'):
        build_worker_kb_prompt_context(sig, {'kb_context': ok_ctx, 'allowed_projects': ['OpenCode']})


def test_mgrs_runtime_health_probe_idle_zero_tokens_and_detects_violations(tmp_path: Path):
    # Healthy cycle -> zero LLM calls, IDLE
    daemon = MaintenanceDaemon(
        llm_triage_fn=lambda sig, ctx: {'tokens_used': 50},
        dispatch_fn=lambda sig, fp, tri: f'T-{fp[:6]}',
    )
    healthy_probes = run_mgrs_runtime_health_probe(
        events=[
            {'seq': 1, 'controller_epoch': 4, 'principal': 'alice', 'kind': 'tool_called', 'grant_ref': 'g1', 'grant_valid': True},
            {'seq': 2, 'controller_epoch': 4, 'principal': 'alice', 'outcome': 'PASS', 'status': 'ACCEPTED'},
        ],
        input_adapter_events=[
            {'kind': 'request_included', 'request_trace_id': 'tr-1', 'principal': 'alice'},
            {'kind': 'step_observed', 'request_trace_id': 'tr-1', 'principal': 'alice'},
            {'kind': 'handoff_accepted', 'request_trace_id': 'tr-1', 'message_id': 'm1', 'delivery_id': 'd1', 'principal': 'alice'},
        ],
        expected_scope={'principal': 'alice'},
    )
    assert len(healthy_probes) == 1
    assert healthy_probes[0].ok is True
    idle_cycle = daemon.run_cycle(healthy_probes, cycle_id='ac07-ok')
    assert idle_cycle['status'] == 'IDLE'
    assert idle_cycle['invoked_llm'] is False
    assert idle_cycle['tokens_used'] == 0
    assert daemon.llm_invocation_count == 0

    # Faulty runtime trace triggers deterministic signals across G06/G07/G09/G10/G13
    fault_signals = run_mgrs_runtime_health_probe(
        events=[
            {'seq': 5, 'controller_epoch': 4, 'principal': 'bob', 'kind': 'tool_called', 'grant_valid': False},
            {'seq': 4, 'controller_epoch': 3, 'outcome': 'UNKNOWN', 'status': 'ACCEPTED'},
        ],
        input_adapter_events=[
            {'kind': 'handoff_accepted', 'request_trace_id': 'missing-trace', 'message_id': 'm1', 'delivery_id': 'd1'},
        ],
        expected_scope={'principal': 'alice'},
    )
    codes = {s.defect_code for s in fault_signals}
    assert 'MGRS_G07_CROSS_SCOPE_LEAK' in codes
    assert 'MGRS_G09_UNAUTHORIZED_EXECUTION' in codes
    assert 'MGRS_G10_EVENT_ORDER_REGRESSION' in codes
    assert 'MGRS_G10_EPOCH_REGRESSION' in codes
    assert 'MGRS_G13_UNVERIFIED_PROMOTION' in codes
    assert 'MGRS_G06_FALSE_CONSUMPTION' in codes

    # Round 1 dispatches, Round 2 with same evidence trips 2-round circuit breaker with 0 LLM tokens
    c1 = daemon.run_cycle(fault_signals, cycle_id='ac07-f1')
    assert c1['dispatched_count'] == len(fault_signals)
    c2 = daemon.run_cycle(fault_signals, cycle_id='ac07-f2')
    assert c2['blocked_count'] == len(fault_signals)
    assert c2['invoked_llm'] is False
    assert c2['tokens_used'] == 0


# These receipts prove synthetic-record/local-product behavior only. They are never
# written into the real KB or offered as verification of the 771 historical records.
def _execution_source_hashes(nodeids):
    source_paths = [n.split('::')[0] for n in nodeids] + [
        'adapters/plugin_gateway/mcp/manager.py',
        'deploy/hermes/plugins/mimi_orchestration/input_adapter.py',
        'deploy/mimi_cli/level0_api.py',
        'deploy/mimi_cli/kb_disposition.py',
    ]
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in source_paths}


@pytest.fixture(scope='session')
def local_record_execution(tmp_path_factory):
    runtime = tmp_path_factory.mktemp('record-execution')
    nodeids = [
        'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h01_ensure_connected_closes_transport_on_tools_list_failure',
        'deploy/hermes/plugins/mimi_orchestration/tests/test_input_adapter.py::test_omission_compression_response_and_stale_tool',
        'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_inventory_omission_reproduction_fixture',
        'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_mcp_healthy_transport_clean_control',
    ]
    fixture_db = runtime / 'fixture.sqlite3'
    _build_synthetic_full_archive_db(fixture_db)
    candidate = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    with sqlite3.connect(fixture_db) as conn:
        raw_hashes = {key: hashlib.sha256(raw.encode()).hexdigest()
                      for key, raw in conn.execute('SELECT record_key, raw_json FROM evidence_record')}
    bindings = {node: {'kb_record_key': key, 'kb_raw_sha256': raw_hashes[key],
                       'kb_candidate_sha': candidate,
                       'kb_sources_sha256': hashlib.sha256(kb_disposition._canonical_json(_execution_source_hashes(nodeids)).encode()).hexdigest(),
                       'kb_stages': json.dumps(['reproduction', 'regression'] if node == nodeids[0] else ['clean_control'] if node == nodeids[3] else ['reproduction'] if key == 'C:HERMES-08' else ['reproduction', 'regression', 'clean_control'])}
                for node, key in zip(nodeids, ('A:coding-021', 'B:oc65136', 'C:HERMES-08', 'A:coding-021'))}
    (runtime / 'bindings.json').write_text(json.dumps(bindings))
    (runtime / 'binding_probe.py').write_text(
        'import json\nfrom pathlib import Path\n'
        'def pytest_collection_modifyitems(items):\n'
        '    bindings = json.loads((Path(__file__).parent / "bindings.json").read_text())\n'
        '    for item in items:\n'
        '        item.user_properties.extend(bindings.get(item.nodeid, {}).items())\n')
    report = runtime / 'execution.xml'
    command = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p', 'binding_probe',
               '--basetemp=' + str(runtime / 'pytest'), '--junitxml=' + str(report), *nodeids]
    run = subprocess.run(command, cwd=ROOT, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1',
                         'TMPDIR': str(runtime), 'PYTHONPATH': str(runtime) + os.pathsep + str(ROOT)}, capture_output=True, text=True, timeout=90)
    assert run.returncode == 0, run.stdout + run.stderr
    # Run a genuine red control in a separate process. Only that process mutates
    # InputAdapter: dropping managed input preparation must fail the same oracle.
    (runtime / 'fault_probe.py').write_text(
        'def pytest_runtest_setup(item):\n'
        '    item.module.InputAdapter.prepare_request = lambda self, child, messages: None\n')
    red_command = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p', 'binding_probe', '-p', 'fault_probe',
                   '--basetemp=' + str(runtime / 'red-pytest'),
                   '--junitxml=' + str(runtime / 'failed.xml'), nodeids[1]]
    red = subprocess.run(red_command, cwd=ROOT,
                         env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(runtime),
                              'PYTHONPATH': str(runtime) + os.pathsep + str(ROOT)},
                         capture_output=True, text=True, timeout=90)
    assert red.returncode == 1, red.stdout + red.stderr
    assert 'assert 0 == 1' in red.stdout, red.stdout
    (runtime / 'red-output.txt').write_text(red.stdout + red.stderr)
    return runtime, report, nodeids


def bind_local_record_execution(db_path, execution):
    runtime, report, nodeids = execution
    # Fixed test candidate = repository commit plus observed source digests. No Git
    # mutation or runtime archive baseline substitution is involved.
    candidate = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    source_hashes = _execution_source_hashes(nodeids)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE metadata SET value=? WHERE key='baseline_sha'", (candidate,))
        conn.execute('UPDATE applicability SET target_sha=?', (candidate,))
        for key, node, stages in [
            ('A:coding-021', nodeids[0], ('reproduction', 'regression', 'clean_control')),
            ('B:oc65136', nodeids[1], ('reproduction', 'regression', 'clean_control')),
            ('C:HERMES-08', nodeids[2], ('reproduction',)),
        ]:
            raw = conn.execute('SELECT raw_json FROM evidence_record WHERE record_key=?', (key,)).fetchone()[0]
            ref = key.replace(':', '-') + '.json'
            (runtime / ref).write_text(json.dumps({
                'schema': 'v18-kb-record-execution/1', 'record_key': key,
                'raw_sha256': hashlib.sha256(raw.encode()).hexdigest(),
                'candidate_sha': candidate, 'source_sha256': source_hashes,
                'junit_path': report.name,
                'assertions': [{'nodeid': nodeids[3] if key == 'A:coding-021' and stage == 'clean_control' else node,
                                'stage': stage} for stage in stages],
            }))
            conn.execute('INSERT OR REPLACE INTO receipt_index VALUES (?,?,?,?,?,?,?)',
                         (ref, 'local-synthetic-product-check', key, None, None, candidate,
                          hashlib.sha256(report.read_bytes()).hexdigest()))
    return candidate


def test_mcp_healthy_transport_clean_control(tmp_path):
    """Healthy stdio MCP is retained, discovers its tool, and disposes cleanly."""
    from adapters.plugin_gateway.mcp import CanonicalMcpManager, McpServerConfig
    script = tmp_path / 'healthy.py'
    script.write_text(
        'import json, sys\n'
        'for line in sys.stdin:\n'
        '    request = json.loads(line)\n'
        '    if "id" not in request: continue\n'
        '    result = {"protocolVersion":"2025-03-26", "capabilities":{}, "serverInfo":{"name":"clean"}} if request["method"] == "initialize" else {"tools":[{"name":"probe", "inputSchema":{"type":"object"}}]}\n'
        '    print(json.dumps({"jsonrpc":"2.0", "id":request["id"], "result":result}), flush=True)\n')
    mgr = CanonicalMcpManager()
    cfg = McpServerConfig(scope_key='fixture:clean', connection_key='clean', raw_provider_id='mcp',
                          raw_server_id='clean', transport='stdio', command=(sys.executable, str(script)),
                          cwd=str(tmp_path), request_timeout_s=2, close_timeout_s=0.5)
    try:
        mgr.register_server(cfg, auto_connect=False)
        mgr.ensure_connected(cfg.owner_key)
        entry = mgr._get_entry(cfg.owner_key)
        assert entry.transport.is_connected
        assert len(mgr.list_tools(cfg.owner_key)) == 1
        assert entry.last_error is None
    finally:
        mgr.dispose()
    assert entry.transport is None


def test_inventory_omission_reproduction_fixture():
    """Inject the legacy omitted-view fault; do not claim a live inventory defect.

    Real local Level0 state is the independent oracle. No full cross-session
    console/inventory closure is established by this reproduction fixture.
    """
    from deploy.mimi_cli.level0_api import Level0APIService
    from deploy.mimi_cli.native_service_registry import NativeServiceRegistry
    api = Level0APIService(NativeServiceRegistry())
    session = api.create_session('fixture-owner', client_mode='hosted_api', allowed_services=['zhihu'])
    sid = session['session_id']
    task = api.create_task(sid, principal='fixture-owner', service_id='zhihu', discover_only=True)
    actual = api.resume_session(sid, principal='fixture-owner')
    assert task['task_id'] in {t['task_id'] for t in actual['tasks']}
    omitted_console_view = {**actual, 'tasks': []}  # explicit fault injection
    assert {t['task_id'] for t in actual['tasks']} - {t['task_id'] for t in omitted_console_view['tasks']} == {task['task_id']}


def test_kb_disposition_on_synthetic_temp_db_and_write_db_constraint(tmp_path: Path, local_record_execution):
    full_db = tmp_path / 'full.sqlite3'
    keys = _build_synthetic_full_archive_db(full_db)
    out_json = tmp_path / 'receipts' / 'disp.json'
    candidate = bind_local_record_execution(full_db, local_record_execution)
    runtime = local_record_execution[0]

    # 1. Dry-run without write_db
    payload = kb_disposition.run_kb_disposition(
        kb_path=full_db,
        output_path=out_json,
        write_db=False,
        expected_count=len(keys),
        target_sha=candidate, runtime_dir=runtime,
    )
    assert out_json.is_file()
    assert payload['import_mode'] == 'FULL_ARCHIVE'
    assert payload['total_records'] == len(keys)
    assert payload['unreviewed_count'] == 0
    assert payload['db_applicability_rows_updated'] == 0

    by_key = {r['record_key']: r for r in payload['records']}
    assert by_key['A:coding-021']['disposition'] == 'COVERED_WITH_EVIDENCE'
    assert by_key['B:oc65136']['disposition'] == 'COVERED_WITH_EVIDENCE'
    assert by_key['C:OC-04']['disposition'] == 'DUPLICATE_OF'
    assert by_key['C:OC-04']['duplicate_of'] == 'B:oc65136'
    assert by_key['C:HERMES-08']['disposition'] == 'REPRODUCED'
    assert by_key['A:AR001']['disposition'] == 'NOT_APPLICABLE_WITH_REASON'
    assert by_key['B:AUG-03']['disposition'] == 'NOT_APPLICABLE_WITH_REASON'
    assert by_key['A:RP36']['disposition'] == 'EXTERNAL_BLOCKED'
    assert by_key['C:NOVEL-01']['disposition'] == 'APPLICABLE_REPRO_PENDING'

    unbound = kb_disposition.run_kb_disposition(
        kb_path=full_db, output_path=tmp_path / 'unbound.json',
        expected_count=len(keys), runtime_dir=runtime,
    )
    unbound_by_key = {r['record_key']: r for r in unbound['records']}
    for key in ('A:coding-021', 'B:oc65136', 'C:HERMES-08'):
        assert unbound_by_key[key]['disposition'] == 'APPLICABLE_REPRO_PENDING'
        assert unbound_by_key[key]['test_proofs'] == []
    assert unbound_by_key['C:NOVEL-01']['disposition'] == 'APPLICABLE_REPRO_PENDING'

    # Verify DB remained UNREVIEWED when write_db=False
    conn_ro = sqlite3.connect(full_db.as_uri() + '?mode=ro', uri=True)
    decisions_before = {r[0] for r in conn_ro.execute('SELECT DISTINCT decision FROM applicability').fetchall()}
    conn_ro.close()
    assert decisions_before == {'UNREVIEWED'}

    # 2. Write DB mode respects bootstrap_kb.py's CHECK constraint and persists JSON reason
    payload_written = kb_disposition.run_kb_disposition(
        kb_path=full_db,
        output_path=out_json,
        write_db=True,
        expected_count=len(keys),
        target_sha=candidate, runtime_dir=runtime,
    )
    assert payload_written['db_applicability_rows_updated'] == len(keys)

    conn_ro = sqlite3.connect(full_db.as_uri() + '?mode=ro', uri=True)
    conn_ro.row_factory = sqlite3.Row
    app_rows = conn_ro.execute('SELECT record_key, decision, reason, receipt_ref FROM applicability').fetchall()
    conn_ro.close()
    assert len(app_rows) == len(keys)
    allowed_db_decisions = {'UNREVIEWED', 'APPLICABLE', 'NOT_APPLICABLE', 'ALREADY_COVERED', 'UNKNOWN'}
    for row in app_rows:
        assert row['decision'] in allowed_db_decisions
        assert row['decision'] != 'UNREVIEWED'
        parsed = json.loads(row['reason'])
        assert parsed['disposition'] == by_key[row['record_key']]['disposition']

    # 3. Fail closed on LOCATOR_INDEX DB
    bkb = _load_bootstrap_kb()
    locator_db = tmp_path / 'locator.sqlite3'
    bkb.build(locator_db)
    with pytest.raises(ValueError, match='FULL_ARCHIVE_REQUIRED'):
        kb_disposition.run_kb_disposition(kb_path=locator_db, output_path=tmp_path / 'fail.json', expected_count=771)


def test_kb_disposition_verifies_archive_and_catalog_consistency(tmp_path, monkeypatch):
    db = tmp_path / 'kb.sqlite3'
    keys = _build_synthetic_full_archive_db(db)
    archive_path = tmp_path / 'archive.zip'
    output = tmp_path / 'disposition.json'
    with sqlite3.connect(db) as conn:
        corpus = [row[0] for row in conn.execute('SELECT raw_json FROM evidence_record')]
    with zipfile.ZipFile(archive_path, 'w') as archive:
        archive.writestr('HISTORICAL_CORPUS.jsonl', '\n'.join(corpus))
    archive_sha = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    args = dict(kb_path=db, output_path=output, expected_count=len(keys), archive_path=archive_path)
    with pytest.raises(ValueError, match='KB_ARCHIVE_SHA256_MISMATCH'):
        kb_disposition.run_kb_disposition(**args)
    assert not output.exists()

    monkeypatch.setattr(kb_disposition, 'ARCHIVE_SHA256', archive_sha)
    payload = kb_disposition.run_kb_disposition(**args)
    assert payload['verified_archive_sha256'] == archive_sha
    assert payload['record_source_links_total'] >= payload['source_urls_total'] > 0
    assert sum(payload['disposition_counts'].values()) == len(keys)
    receipt_bytes = output.read_bytes()
    receipt = json.loads(receipt_bytes)
    digest = receipt.pop('receipt_sha256')
    assert digest == hashlib.sha256(json.dumps(receipt, ensure_ascii=False, indent=2).encode()).hexdigest()

    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE evidence_record SET raw_json=json_set(raw_json, '$.source_record.fix', 'altered') "
                     "WHERE record_key='A:coding-021'")
    with pytest.raises(ValueError, match='KB_ARCHIVE_RECORD_MISMATCH'):
        kb_disposition.run_kb_disposition(**args)
    assert output.read_bytes() == receipt_bytes


@pytest.mark.parametrize(('mutation', 'error'), [
    ("UPDATE evidence_record SET raw_json='{}' WHERE record_key='A:coding-021'", 'KB_RAW_RECORD_MISMATCH'),
    ("DELETE FROM source_url", 'KB_FOREIGN_KEY_CHECK_FAILED'),
])
def test_kb_disposition_rejects_corrupt_catalog(tmp_path, mutation, error):
    db = tmp_path / 'kb.sqlite3'
    keys = _build_synthetic_full_archive_db(db)
    with sqlite3.connect(db) as conn:
        conn.execute(mutation)
    output = tmp_path / 'disposition.json'
    with pytest.raises(ValueError, match=error):
        kb_disposition.run_kb_disposition(kb_path=db, output_path=output, expected_count=len(keys))
    assert not output.exists()


def test_cold_resume_immediate_exit_preserves_session_history(tmp_path: Path):
    """KB A:coding-033: cold-reopen of a persisted session followed by immediate exit never deletes prior history."""
    core_db = tmp_path / 'core.sqlite3'
    blobs_dir = tmp_path / 'blobs'
    now = datetime(2026, 11, 30, 1, 0, 0, tzinfo=timezone.utc)
    store1 = CoreStore(core_db, blobs_dir)
    try:
        res = store1.command(
            'upsert_context',
            {'subject_key': 'sess-hist-1', 'summary': 'Persisted session turn 1', 'request_key': 'rk-hist-1'},
            now=now,
            owner_ref='user:alice:ios',
            scope='ws:alpha',
        )
        assert res['applied'] is True
    finally:
        store1.close()

    # Cold reopen and immediate close without any new prompts/turns
    store2 = CoreStore(core_db, blobs_dir)
    store2.close()

    conn_ro = sqlite3.connect(core_db.as_uri() + '?mode=ro', uri=True)
    try:
        snap = core_context.get_memory_snapshot(conn_ro, owner_ref='user:alice:ios', scope='ws:alpha', now=now)
        assert len(snap['facts']) == 1
        assert snap['facts'][0]['subject_key'] == 'sess-hist-1'
        assert snap['facts'][0]['summary'] == 'Persisted session turn 1'
    finally:
        conn_ro.close()


def test_new_session_reset_isolates_cursors_and_pending_inputs():
    """KB B:hermes_1237: starting a fresh session/attempt creates clean consumption cursors without stale leakage."""
    s1 = make_real_input_adapter_session(
        session_id='sess-old',
        attempt_id='att-old',
        required_inputs=[{'message_id': 'old-msg-1', 'amendment': 'prior session rule'}],
    )
    s2 = make_real_input_adapter_session(
        session_id='sess-new',
        attempt_id='att-new',
        required_inputs=[{'message_id': 'new-msg-1', 'amendment': 'fresh session rule'}],
    )
    try:
        msgs_new: list[dict] = []
        s2['adapter'].prepare_request(s2['child'], msgs_new)
        assert len(msgs_new) == 1
        assert 'fresh session rule' in msgs_new[0]['content']
        assert 'prior session rule' not in msgs_new[0]['content']
        assert s2['adapter'].consumption_stage('att-old', 'old-msg-1')['consumed'] is False
        trace = s2['adapter'].final_request(s2['child'], {'messages': msgs_new})
        s2['adapter'].observe_response(s2['child'], trace, {'ok': True})
        assert s2['adapter'].result_basis(s2['child'])['required_input_ids'] == ['new-msg-1']
    finally:
        s1['close']()
        s2['close']()


def test_scoped_service_registry_survives_reload_without_global_collision():
    """KB B:openclaw_82562/B:dsh_browser_identity: scoped service registries keep tool/grant identity isolated across reload."""
    fx_a = make_host_authority_fixture(principal='agent:alpha', account='acct-a', task_scope='scope-a')
    fx_b = make_host_authority_fixture(principal='agent:beta', account='acct-b', task_scope='scope-b')
    reg_a = NativeServiceRegistry()
    reg_a.bridge_authority_adapter(fx_a['adapter'], host_ref=fx_a['host_ref'])
    reg_b = NativeServiceRegistry()
    reg_b.bridge_authority_adapter(fx_b['adapter'], host_ref=fx_b['host_ref'])

    grant_a = reg_a.create_grant('agent:alpha', 'shopify_shop', ['search_catalog'])
    disc_b = reg_b.discover_tools('shopify_shop', principal='agent:beta')
    assert any(t['action'] == 'search_catalog' for t in disc_b['tools'])
    res_a = reg_a.execute_action(
        'shopify_shop',
        'search_catalog',
        {'query': 'desk'},
        principal='agent:alpha',
        grant_id=grant_a.grant_id,
        adapter=lambda **kw: {'ok': True, 'items': ['desk-1']},
    )
    assert res_a.status == 'OK'
    # Grant from reg_a must NOT authorize reg_b or another principal
    with pytest.raises(Exception):
        reg_b.execute_action(
            'shopify_shop',
            'search_catalog',
            {'query': 'desk'},
            principal='agent:beta',
            grant_id=grant_a.grant_id,
            adapter=lambda **kw: {'ok': True},
        )


def test_unreadable_state_and_credential_save_failure_never_coerce_to_empty_or_success(tmp_path: Path):
    """KB C:R021/A:CC047/A:CC051: unreadable DB/credential files fail closed, never coerced to empty or success."""
    corrupt_kb = tmp_path / 'corrupt_maint.sqlite3'
    corrupt_kb.write_bytes(b'corrupt-non-sqlite-bytes')
    res = query_kb_readonly(corrupt_kb, component='approval')
    assert res['query_status'] == 'ERROR_UNREADABLE'
    assert res['matching_evidence'] == []

    # Empty or insecurely permissioned credential file must never report present=True
    empty_key = tmp_path / 'empty-key'
    empty_key.write_text('', encoding='utf-8')
    empty_key.chmod(0o600)
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps({'provider': 'deepseek', 'model': 'deepseek-flash', 'provider_key_file': str(empty_key)}), encoding='utf-8')
    cfg.chmod(0o600)
    cred_empty = resolve_local_deepseek_credential(env={}, mimi_config_path=cfg, allow_local_files=True)
    assert cred_empty['present'] is False
    assert cred_empty['reason'] == 'PROVIDER_KEY_FILE_EMPTY'


def test_skill_tool_binding_preserved_across_approval_pause_and_resume():
    """KB C:R061: discovered skill/tool contract survives approval pause until grant is issued and executed."""
    fx = make_host_authority_fixture(principal='user:skill-1', account='acct-s1', task_scope='skill-resume')
    reg = NativeServiceRegistry()
    reg.bridge_authority_adapter(fx['adapter'], host_ref=fx['host_ref'])
    disc = reg.discover_tools('train_12306', principal='user:skill-1')
    assert any(t['action'] == 'query_tickets' for t in disc['tools'])

    # Approval pause before grant issuance fails closed
    with pytest.raises(Exception):
        reg.execute_action(
            'train_12306',
            'query_tickets',
            {'from_station': 'SH', 'to_station': 'BJ', 'date': '2026-12-01'},
            principal='user:skill-1',
            grant_id=None,
            adapter=lambda **kw: {'trains': ['G12']},
        )

    # After approval pause resolves and grant is issued, same discovered tool executes cleanly
    grant = reg.create_grant('user:skill-1', 'train_12306', ['query_tickets'])
    res = reg.execute_action(
        'train_12306',
        'query_tickets',
        {'from_station': 'SH', 'to_station': 'BJ', 'date': '2026-12-01'},
        principal='user:skill-1',
        grant_id=grant.grant_id,
        adapter=lambda **kw: {'trains': ['G12']},
    )
    assert res.status == 'OK'
    assert res.data['payload']['trains'] == ['G12']


def test_kb_disposition_embeds_candidate_sha_and_honest_non_applicable_classes(tmp_path: Path):
    """KB disposition embeds candidate_sha alongside baseline_sha and handles non-bug/test-only records honestly."""
    bkb = _load_bootstrap_kb()
    db_path = tmp_path / 'kb_audit.sqlite3'
    conn = sqlite3.connect(db_path)
    conn.executescript(bkb.SCHEMA)
    recs = [
        (
            'B:MANUS-01', 'B', 'Manus', 'planned_service_data_transition',
            'Planned region shutdown',
            {'record_key': 'B:MANUS-01', 'round': 'B', 'project': 'Manus', 'source_record': {'status': 'planned_operational_disruption_not_bug', 'symptom': 'Planned migration', 'fix': 'Backup window'}},
        ),
        (
            'B:ai4935', 'B', 'Aider', 'test_fixture_provider_maintenance',
            'Deprecated model fixtures',
            {'record_key': 'B:ai4935', 'round': 'B', 'project': 'Aider', 'source_record': {'status': 'merged_test_maintenance_only', 'symptom': 'Old model names in test', 'fix': 'Updated test fixtures'}},
        ),
    ]
    with conn:
        conn.executemany('INSERT INTO metadata VALUES(?,?)', [('baseline_sha', bkb.TARGET), ('import_mode', 'FULL_ARCHIVE'), ('expected_archive_sha256', bkb.ARCHIVE_SHA)])
        for rnd in ('A', 'B', 'C'):
            conn.execute('INSERT INTO archive_round VALUES(?,?,?,?)', (rnd, f'{rnd}.json', '0' * 64, 2 if rnd == 'B' else 0))
        for rk, rnd, proj, cat, title, raw_obj in recs:
            conn.execute('INSERT INTO evidence_record VALUES(?,?,?,?,?,?,?)', (rk, rnd, proj, cat, title, 'RAW_VERIFIED', json.dumps(raw_obj)))
    conn.close()

    out = kb_disposition.run_kb_disposition(kb_path=db_path, output_path=tmp_path / 'disp.json', expected_count=2)
    assert out['baseline_sha'] == bkb.TARGET
    assert out['candidate_sha'] and out['candidate_sha'] != 'UNKNOWN'
    by_key = {r['record_key']: r for r in out['records']}
    assert by_key['B:MANUS-01']['disposition'] == 'NOT_APPLICABLE_WITH_REASON'
    assert by_key['B:ai4935']['disposition'] == 'NOT_APPLICABLE_WITH_REASON'
