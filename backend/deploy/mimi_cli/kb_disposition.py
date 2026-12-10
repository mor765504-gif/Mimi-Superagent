"""771-record FULL_ARCHIVE KB applicability disposition & root-cause cluster mapper (KB01/KB03).

CLI entrypoint:
    python -m deploy.mimi_cli.kb_disposition [--kb PATH] [--archive PATH] [--output PATH] [--write-db]

Honesty contract:
- Requires `metadata.import_mode == 'FULL_ARCHIVE'` and `expected_count` (default 771)
  `RAW_VERIFIED` records with valid `raw_json`.
- Verifies the frozen archive digest and compares the imported corpus when
  `--archive` is supplied. The catalog's expected digest alone is unverified.
- Assigns every record a unique reviewed disposition from:
    COVERED_WITH_EVIDENCE | REPRODUCED | APPLICABLE_REPRO_PENDING |
    NOT_APPLICABLE_WITH_REASON | EXTERNAL_BLOCKED | DUPLICATE_OF
- Source locators, seed associations and cluster receipts are candidate references,
  not record-specific behavioral proof. Applicable records remain pending until
  reproduction/coverage is established for the raw record and product candidate.
- Only updates SQLite `applicability` when `--write-db` is explicitly passed, obeying
  `bootstrap_kb.py`'s exact CHECK constraint (`UNREVIEWED`, `APPLICABLE`,
  `NOT_APPLICABLE`, `ALREADY_COVERED`, `UNKNOWN`).
"""
from __future__ import annotations

import argparse
import ast
import collections
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Mapping, Sequence


DISPOSITIONS = frozenset((
    'COVERED_WITH_EVIDENCE',
    'REPRODUCED',
    'APPLICABLE_REPRO_PENDING',
    'NOT_APPLICABLE_WITH_REASON',
    'EXTERNAL_BLOCKED',
    'DUPLICATE_OF',
))

DB_DECISION_BY_DISPOSITION: dict[str, str] = {
    'COVERED_WITH_EVIDENCE': 'ALREADY_COVERED',
    'REPRODUCED': 'APPLICABLE',
    'APPLICABLE_REPRO_PENDING': 'APPLICABLE',
    'NOT_APPLICABLE_WITH_REASON': 'NOT_APPLICABLE',
    'EXTERNAL_BLOCKED': 'UNKNOWN',
    'DUPLICATE_OF': 'NOT_APPLICABLE',
}

P_CONTRACTS: dict[str, str] = {
    'P01': 'mandatory verdict cannot be overridden',
    'P02': 'completed based on actual facts',
    'P03': 'missing required tool must not fabricate results',
    'P04': 'actual final request and full evidence',
    'P05': 'external effect/persistence crash window',
    'P06': 'task/version recovery identity',
    'P07': 'fixture/replay oracle correctness',
    'P08': 'recovery label vs outcome',
    'P09': 'output/exit/terminal same source',
    'P10': 'authoritative data and empty-vs-failure',
    'P11': 'UI cannot decide business facts',
    'P12': 'privacy/revocation/approval version binding',
}

FP_CLASSES: dict[str, str] = {
    'FP01': 'requirement drift',
    'FP02': 'noop execution',
    'FP03': 'fixture substitution',
    'FP04': 'disconnected product entry',
    'FP05': 'self attestation',
    'FP06': 'ineffective oracle',
    'FP07': 'test contamination',
    'FP08': 'stale evidence',
    'FP09': 'identity substitution',
    'FP10': 'false consumption',
    'FP11': 'partial result as complete',
    'FP12': 'denominator distortion',
}

REPO_ROOT = Path(__file__).resolve().parents[2]
REPAIR_SEEDS_PATH = REPO_ROOT / 'docs' / 'plans' / '2026-11-28-v18-ios-testflight-motion' / 'REPAIR_SEEDS.json'
ARCHIVE_SHA256 = '7bae43b58f89fa2ba8ed991b5aebe2bbb4d30ddd7b8ad18d1d419e12f7eb8902'


def _default_runtime_dir() -> Path:
    return Path(os.environ.get('MIMI_VNEXT18_RUNTIME_DIR') or (Path.home() / 'Dev' / 'vnext18-runtime'))


def default_kb_path() -> Path:
    env_path = os.environ.get('MIMI_MAINTENANCE_KB_PATH') or os.environ.get('MIMI_MAINTENANCE_DB_PATH')
    if env_path:
        return Path(env_path).expanduser()
    return _default_runtime_dir() / 'maintenance.sqlite3'


def default_output_path() -> Path:
    env_path = os.environ.get('MIMI_KB_DISPOSITION_RECEIPT_PATH')
    if env_path:
        return Path(env_path).expanduser()
    return _default_runtime_dir() / 'receipts' / 'v18_kb_771_disposition.json'


@dataclass(frozen=True)
class RootCauseCluster:
    cluster_id: str
    failure_taxonomy: str
    title: str
    risk_ids: tuple[str, ...]
    seed_ids: tuple[str, ...]
    repair_case_ids: tuple[str, ...]
    patch_template_ids: tuple[str, ...]
    triage_contracts: tuple[str, ...]
    fp_classes: tuple[str, ...]
    test_proofs: tuple[str, ...]
    receipt_refs: tuple[str, ...]
    keywords: tuple[str, ...]
    repro_only_keywords: tuple[str, ...] = ()
    exact_root_cause_phrases: tuple[str, ...] = ()


CLUSTER_REGISTRY: tuple[RootCauseCluster, ...] = (
    RootCauseCluster(
        cluster_id='RC-MCP-TRANSPORT',
        failure_taxonomy='F02',
        title='MCP connection leak, pagination deadline, mid-flight revocation, and tool schema discovery',
        risk_ids=('H01', 'H03', 'H12', 'H21'),
        seed_ids=('R03', 'R24'),
        repair_case_ids=('MR-MCP-01', 'MR-MCP-02', 'MR-MCP-03', 'MR-MCP-04', 'MR-MCP-05', 'MR-MCP-06', 'MR-MCP-07', 'MR-MCP-08', 'MR-COMBO-11', 'MR-COMBO-12'),
        patch_template_ids=('PATCH-06',),
        triage_contracts=('P03', 'P10'),
        fp_classes=('FP04', 'FP08', 'FP12'),
        test_proofs=(
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h01_ensure_connected_closes_transport_on_tools_list_failure',
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h03_stdio_paginate_enforces_shared_total_deadline',
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h12_call_tool_rechecks_authority_after_ensure_connected_blocks',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_w04_runtime_risks.py::test_h21_policy_preserves_full_inventory_above_32_and_12_tools',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_scoped_service_registry_survives_reload_without_global_collision',
            'engineering/parallel_control/tests/test_v18_kb_and_repair_closure.py::V18KBRegressionProofsTests::test_event_pagination_over_317_events_returns_disjoint_pages_without_duplicates',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'mcp', 'tools/list', 'toolsearch', 'stdio', 'schema', 'tool discovery', '工具发现',
            'transport', 'paginate', 'pagination', '分页', 'disallowedtools', '工具连接', '连接器',
            '动态加载工具', '输入 schema', 'tool_progress',
        ),
        exact_root_cause_phrases=(
            '工具发现', 'tools/list', 'disallowedtools', '工具连接生命周期',
            'mcp_background_loop_shutdown', 'mcp_configuration / migration_regression',
            'plugin_installation', 'plugin_reload', '事件持久化；分页', '工具可达性',
            'mcp 资源返回的文本丢失', 'mcp_readiness', 'deferred_schema_report',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-EFFECT-IDEMPOTENCY',
        failure_taxonomy='F07',
        title='Mutating side-effect idempotency, UNKNOWN readback reconciliation, and crash-window receipts',
        risk_ids=('H02', 'H05', 'H06', 'H07', 'H08', 'H11'),
        seed_ids=('R13',),
        repair_case_ids=('MR-EFFECT-01', 'MR-EFFECT-02', 'MR-EFFECT-03', 'MR-EFFECT-04', 'MR-EFFECT-05', 'MR-EFFECT-06', 'MR-EFFECT-07', 'MR-EFFECT-08', 'MR-COMBO-03', 'MR-COMBO-04'),
        patch_template_ids=('PATCH-02',),
        triage_contracts=('P02', 'P05', 'P09'),
        fp_classes=('FP05', 'FP11'),
        test_proofs=(
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h02_stdio_cancel_after_write_mutating_raises_unknown_side_effect',
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h05_h06_h09_cancel_mutating_unknown_and_implicit_request_id_receipt_and_cancel_auth',
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h07_corrupt_receipt_journal_fails_closed',
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h08_reconcile_request_id_requires_owner_identity_and_nonempty_evidence',
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h11_mutating_receipt_binds_account_task_scope_and_grant_generation',
            'adapters/plugin_gateway/tests/test_v17r_w06_idempotency.py::test_w06_2_concurrent_20x_same_request_id_race_executes_exactly_once',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'idempoten', '幂等', 'side_effect', 'side effect', '副作用', 'receipt', '回执',
            'reconcil', '对账', 'double', '重复执行', '重复写入', '重复派发', 'unknown_outcome',
            'atomic', '原子', 'write_to_file', '并发写入',
        ),
        exact_root_cause_phrases=(
            '重复派发', '并发写入', 'unknown_outcome', 'side_effect',
            'duplicate_stream_registration', '工具结果完整性；事件投影', '预算与重试',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-AUTH-REVOCATION-PRIVACY',
        failure_taxonomy='F01',
        title='Cross-identity/scope isolation, approval call-ID binding, revocation fencing, and Vault/Passkey privacy',
        risk_ids=('H09', 'H10', 'H12'),
        seed_ids=('R14', 'R21'),
        repair_case_ids=(
            'MR-AUTH-01', 'MR-AUTH-02', 'MR-AUTH-03', 'MR-AUTH-04', 'MR-AUTH-05', 'MR-AUTH-06', 'MR-AUTH-07', 'MR-AUTH-08',
            'MR-SEC-01', 'MR-SEC-02', 'MR-SEC-03', 'MR-SEC-04', 'MR-SEC-05', 'MR-SEC-06', 'MR-SEC-07', 'MR-SEC-08',
            'MR-COMBO-01', 'MR-COMBO-02', 'MR-COMBO-19', 'MR-COMBO-20',
        ),
        patch_template_ids=('PATCH-01', 'PATCH-10'),
        triage_contracts=('P01', 'P12'),
        fp_classes=('FP01', 'FP09'),
        test_proofs=(
            'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h10_read_events_strictly_scoped_to_caller_principal_profile_account',
            'adapters/plugin_gateway/tests/test_v17r_w06_idempotency.py::test_w06_3_scoped_mcp_bridge_and_gateway_enforce_pinned_generation_and_grant_zero_calls',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_cross_window_handoff.py::CrossWindowHandoffTests::test_mgrs_g05_g07_enforcement_rejects_wrong_group_profile_stale_revision_and_unauthorized_attachment',
            'adapters/plugin_gateway/tests/test_v18_vault_passkey_mgrs.py::W14MimiVaultTests::test_aba_generation_checks_revocation_and_restart_non_resurrection',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_unreadable_state_and_credential_save_failure_never_coerce_to_empty_or_success',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_skill_tool_binding_preserved_across_approval_pause_and_resume',
            'engineering/parallel_control/tests/test_v18_kb_and_repair_closure.py::V18KBRegressionProofsTests::test_out_of_order_parallel_approvals_route_strictly_by_grant_and_request_id',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/t03_vault_mgrs.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'approval', '审批', '批准', 'revok', '撤权', 'permission', '权限', 'grant', '授权',
            'scope', '跨身份', 'cross-tenant', 'secret', 'passkey', 'privacy', '隐私', 'sandbox',
            '越权', '信任边界', 'trust_boundary', '越权访问', '工具与权限', '授权持久化',
        ),
        exact_root_cause_phrases=(
            'proxy_trust_boundary', 'plan_mode_write_boundary', '工具与权限', '授权持久化', '授权与工具边界',
            '并行审批；消息路由', '技能激活状态跨轮丢失', '凭据保存失败时登录仍报告成功',
            'sandbox_path_matching', '执行环境身份',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-INPUT-COMPACTION',
        failure_taxonomy='F03',
        title='Context compaction preservation, managed input consumption, pagination, and instruction retention',
        risk_ids=(),
        seed_ids=('R04', 'R05', 'R06', 'R23'),
        repair_case_ids=('MR-CTX-01', 'MR-CTX-04', 'MR-CTX-05', 'MR-CTX-07', 'MR-CTX-08', 'MR-COMBO-05', 'MR-COMBO-06'),
        patch_template_ids=('PATCH-03',),
        triage_contracts=('P04', 'P10'),
        fp_classes=('FP07', 'FP10'),
        test_proofs=(
            'deploy/hermes/plugins/mimi_orchestration/tests/test_input_adapter.py::test_omission_compression_response_and_stale_tool',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_input_adapter.py::test_amendment_race_does_not_upgrade_prepared_request',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_cross_window_handoff.py::CrossWindowHandoffTests::test_four_stage_consumption_progression_and_input_adapter_live_gating',
        ),
        receipt_refs=('receipts/v18_repair_bench_120.json', 'receipts/v18_next_stage_reliability_bench.json'),
        keywords=(
            'compaction', 'compact', '压缩', 'context window', 'overflow', '截断', 'truncat',
            'cursor', 'agents.md', 'instruction', '指令', 'checkpoint', '检查点', '上下文',
            '输入队列', '任务输入隔离', '分支会话', '中间回合', '摘要',
        ),
        exact_root_cause_phrases=(
            '上下文压缩', '持久化与压缩', '任务输入隔离', '输入队列与恢复',
            'plan_state_loss', 'resume_history_loss', 'selected_model_budget',
            'restart_context_persistence', '二次压缩后的子代理完成与父子关系',
            '忙碌时排队的用户输入被当作已完成而丢失',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-MEMORY-SCOPE-KB',
        failure_taxonomy='F04',
        title='Memory write/read freshness, empty-vs-failure distinction, and read-only KB evidence grounding',
        risk_ids=(),
        seed_ids=('R17',),
        repair_case_ids=('MR-CTX-02', 'MR-CTX-03', 'MR-CTX-06'),
        patch_template_ids=('PATCH-03',),
        triage_contracts=('P10',),
        fp_classes=('FP08', 'FP09'),
        test_proofs=(
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_query_kb_readonly_empty_vs_error_vs_scope_denied',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_kb_context_passes_through_input_adapter_prepare_and_final_request',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_unreadable_state_and_credential_save_failure_never_coerce_to_empty_or_success',
            'core/tests/test_context_scope.py::ContextScopeTests::test_two_owners_same_subject_are_isolated',
            'core/tests/test_context_scope.py::MemorySnapshotTests::test_snapshot_excludes_historical_and_expired_facts_without_losing_revision',
        ),
        receipt_refs=('receipts/v18_repair_bench_120.json', 'receipts/v18_kb_771_disposition.json'),
        keywords=(
            'memory', '记忆', 'vector', '向量', 'retrieval', '检索', 'watcher', 'stale index',
            'kb', '知识库', '原文', '记忆提取', 'adherence', '规则遵守',
        ),
        exact_root_cause_phrases=(
            '检索与原文', '上下文与记忆', 'memory_adherence_report',
            '恢复状态读取失败被变成没有待审批项', '误当成空配置并重置', 'memory_lifecycle',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-SUBAGENT-RECALL-DELIVERY',
        failure_taxonomy='F08',
        title='Subagent ResultCapsule durability, 15-way partial fan-in recall, notification cap, and non-ACK delivery truth',
        risk_ids=('H16', 'H17'),
        seed_ids=('R09', 'R10', 'R11', 'R15', 'R19', 'R22'),
        repair_case_ids=(
            'MR-COL-01', 'MR-COL-02', 'MR-COL-03', 'MR-COL-04', 'MR-COL-05', 'MR-COL-06', 'MR-COL-07', 'MR-COL-08',
            'MR-DATA-01', 'MR-DATA-02', 'MR-DATA-03', 'MR-DATA-04', 'MR-DATA-05', 'MR-DATA-06', 'MR-DATA-07', 'MR-DATA-08',
            'MR-COMBO-07', 'MR-COMBO-08', 'MR-COMBO-17', 'MR-COMBO-18',
        ),
        patch_template_ids=('PATCH-04', 'PATCH-09'),
        triage_contracts=('P02', 'P04', 'P09', 'P11'),
        fp_classes=('FP10', 'FP11'),
        test_proofs=(
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v17r_w05_recall.py::V17RW05RecallTests::test_w05_1_20x_cold_recovery_quiet_and_oar_durable_pending_outputs',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v17r_w05_recall.py::V17RW05RecallTests::test_w05_2_20x_15way_partial_fan_in_out_of_order_and_queue_separation',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v17r_w05_recall.py::V17RW05RecallTests::test_w05_3_late_real_result_duplicate_guard_effect_class_and_goal_truth',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_w04_runtime_risks.py::test_h17_run_notifications_patch_removes_64_cap',
            'deploy/mimi_cli/tests/test_v17r_w05_artifacts_delivery.py::V17RW05DeliveryTruthTests::test_outbox_rejects_empty_whitespace_and_ack_only_final',
            'engineering/parallel_control/tests/test_v18_kb_and_repair_closure.py::V18KBRegressionProofsTests::test_concurrent_subagent_sandboxes_isolate_metrics_and_mutable_state',
            'deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py::Level0CommercialAuthTests::test_executor_cancel_propagation_partial_effects_and_late_receipt_protection',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'subagent', '子任务', '子代理', '子 agent', 'fan-in', 'fanin', 'recall', '召回',
            'artifact', '产物', 'delivery', '投递', '交付', 'notification', '通知', 'ack',
            '假完成', 'false success', 'false_success', '委派', 'delegate', '并行任务',
        ),
        exact_root_cause_phrases=(
            '结果交付', '并行任务生命周期', '工具进度交付',
            'subagent_shared_mutable_state', 'premature_completion_evaluation',
            'subagent_completion_label_scope', '任务状态竞态', '轮次限制；子任务结果',
            'duplicate_delegation', 'parallel_task_isolation',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-PROCESS-FENCE-RUNTIME',
        failure_taxonomy='F06',
        title='Process-group PGID quiet fencing, cold recovery of INFLIGHT actions, bounded scheduler probes, and self-healing pump',
        risk_ids=('H04', 'H13', 'H14', 'H15', 'H20'),
        seed_ids=('R12', 'R16', 'R18'),
        repair_case_ids=('MR-HOST-01', 'MR-HOST-02', 'MR-HOST-03', 'MR-HOST-04', 'MR-HOST-05', 'MR-HOST-06', 'MR-HOST-07', 'MR-HOST-08', 'MR-COMBO-15', 'MR-COMBO-16'),
        patch_template_ids=('PATCH-08',),
        triage_contracts=('P05', 'P06', 'P08'),
        fp_classes=('FP02', 'FP03'),
        test_proofs=(
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v17r_w06_fence.py::test_w06_1_process_bridge_holds_lease_while_child_alive_then_sigkills_full_pgid',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_w04_runtime_risks.py::test_h13_cold_recovery_non_start_inflight_enters_reconciling_before_retry',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_w04_runtime_risks.py::test_h14_pump_executes_pending_actions_concurrently',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_w04_runtime_risks.py::test_h15_run_loop_self_heals_unexpected_exception_and_surfaces_stale_writer',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v18_w04_runtime_risks.py::test_h20_process_bridge_reap_pgid_on_normal_exit_opt_in_and_default',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'pgid', 'orphan', '孤儿', 'process', '进程', 'timeout', '超时', 'inflight', 'lease',
            '租约', 'epoch', 'deadlock', 'hang', '卡死', 'preflight', 'sigkill', 'sigterm',
            '工作树', 'worktree', '看门狗', 'watchdog', '后台服务',
        ),
        exact_root_cause_phrases=(
            '执行环境与工作树', '并行工具与超时', '后台生命周期',
            'run_ownership_fencing', 'restart_child_recovery', 'parallel_cancellation',
            'resume_branch_selection',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-WAKE-QUEUE-STREAM',
        failure_taxonomy='F05',
        title='Durable session queues, SSE terminal snapshot cursor, pending/idle wake race, and cron persistence',
        risk_ids=('H18', 'H19'),
        seed_ids=('R07', 'R08'),
        repair_case_ids=(
            'MR-STATE-01', 'MR-STATE-02', 'MR-STATE-03', 'MR-STATE-04', 'MR-STATE-05', 'MR-STATE-06', 'MR-STATE-07', 'MR-STATE-08',
            'MR-MAINT-01', 'MR-MAINT-02', 'MR-MAINT-03', 'MR-MAINT-04', 'MR-MAINT-05', 'MR-MAINT-06', 'MR-MAINT-07', 'MR-MAINT-08',
            'MR-COMBO-13', 'MR-COMBO-14', 'MR-COMBO-23', 'MR-COMBO-24',
        ),
        patch_template_ids=('PATCH-07', 'PATCH-12'),
        triage_contracts=('P06', 'P07', 'P08'),
        fp_classes=('FP02', 'FP06'),
        test_proofs=(
            'deploy/mimi_cli/tests/test_v18_w04_run_control_risks.py::test_h18_session_queue_manager_persists_queues_idempotency_and_reconcile_state',
            'deploy/mimi_cli/tests/test_v18_w04_run_control_risks.py::test_h19_terminal_snapshot_stream_emits_unconditionally_above_after_seq',
            'deploy/mimi_cli/tests/test_v17r_w04_wake_schedule.py::TestW04ChatWakeAndRunControl::test_awc1_drain_exit_lost_wake_20x',
            'deploy/mimi_cli/tests/test_v17r_w04_wake_schedule.py::TestW04RoutineIsolation::test_awc6_deleted_and_broken_jobs_isolated_per_job',
            'deploy/mimi_cli/tests/test_v18_w03_maintenance.py::V18W03MaintenanceDaemonTests::test_fingerprint_dedup_and_two_round_same_cause_circuit_breaker_on_single_store',
            'engineering/parallel_control/tests/test_v18_kb_and_repair_closure.py::V18KBRegressionProofsTests::test_maintenance_daemon_circuit_breaker_only_trips_on_same_defect_fingerprint',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'queue', '队列', 'wake', '唤醒', 'cron', '定时', 'schedule', '调度', 'sse',
            'cursor', '游标', 'reconnect', '断线', 'circuit breaker', '熔断', '事件流',
            '排队消息', '循环', 'disable', '恢复与重试',
        ),
        exact_root_cause_phrases=(
            '恢复与重试', '输入队列故障隔离', '并发工具生命周期',
            'premature_loop_guard', 'retry_livelock', 'budget_propagation',
            'ui_done_vs_effect / reconnect', 'scheduled_task_state',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-TOOL-STREAM-PAIRING',
        failure_taxonomy='F09',
        title='Tool-call/tool-result pairing on resume, streaming finish guard, and partial JSON rejection',
        risk_ids=(),
        seed_ids=('R20',),
        repair_case_ids=('MR-MODEL-01', 'MR-MODEL-02', 'MR-MODEL-03', 'MR-MODEL-04', 'MR-MODEL-05', 'MR-MODEL-06', 'MR-MODEL-07', 'MR-MODEL-08', 'MR-COMBO-09', 'MR-COMBO-10'),
        patch_template_ids=('PATCH-05',),
        triage_contracts=('P03', 'P09'),
        fp_classes=('FP04', 'FP06'),
        test_proofs=(
            'deploy/mimi_cli/tests/test_v18_native_services_and_level0_api.py::NS03Level0APITests::test_session_task_sse_idempotency_grant_scope_and_metering',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v17r_w05_recall.py::V17RW05RecallTests::test_w05_1_notify_return_rejects_ack_only_and_empty',
            'engineering/parallel_control/tests/test_v18_kb_and_repair_closure.py::V18KBRegressionProofsTests::test_orphan_tool_turn_and_malformed_json_recovery_in_native_pipeline',
        ),
        receipt_refs=('receipts/v18_repair_bench_120.json',),
        keywords=(
            'tool_use', 'tool_result', 'functioncall', '工具调用', '配对', 'orphan tool', '孤立工具',
            '流式', 'streaming', 'finishreason', 'partial json', '吞错', '错误分类', '异常吞没',
            'abort', '取消', '多模态工具结果', '工具结果',
        ),
        exact_root_cause_phrases=(
            'finishreason', '多模态工具结果', '错误分类；异常吞没',
            '重试；工具配对；上下文历史', 'tool_protocol_after_cancel',
            'resume_protocol; main_thread_freeze', 'provider_terminal_semantics',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-INVENTORY-UI-PROJECTION',
        failure_taxonomy='F01',
        title='Task inventory discovery vs temporary todo authority and UI/projection non-authority',
        risk_ids=(),
        seed_ids=('R01', 'R02'),
        repair_case_ids=('MR-UI-01', 'MR-UI-02', 'MR-UI-03', 'MR-UI-04', 'MR-UI-05', 'MR-UI-06', 'MR-UI-07', 'MR-UI-08', 'MR-COMBO-21', 'MR-COMBO-22'),
        patch_template_ids=('PATCH-11',),
        triage_contracts=('P11',),
        fp_classes=('FP05', 'FP11'),
        test_proofs=(
            'deploy/mimi_cli/tests/test_v18_workshop_collaboration.py::WorkshopCollaborationTests::test_workshop_redo_structured_projection_events_and_server_routes',
        ),
        receipt_refs=('receipts/v18_repair_bench_120.json',),
        keywords=('todo', 'task inventory', '任务库存', 'console_snapshot', 'mimi_status', 'genui', 'projection', '状态权威', '并发状态投影'),
        exact_root_cause_phrases=('状态权威', '并发状态投影', '任务库存'),
    ),
    RootCauseCluster(
        cluster_id='RC-SESSION-RESUME-PERSISTENCE',
        failure_taxonomy='F06',
        title='Crash recovery checkpointing, poison-pill history quarantine, rollback non-resurrection, and session workspace ownership',
        risk_ids=('H13', 'H18'),
        seed_ids=(),
        repair_case_ids=('MR-STATE-02', 'MR-STATE-03', 'MR-HOST-02', 'MR-EXT-END-01'),
        patch_template_ids=('PATCH-07', 'PATCH-16'),
        triage_contracts=('P05', 'P06', 'P10'),
        fp_classes=('FP07', 'FP08'),
        test_proofs=(
            'engineering/parallel_control/tests/test_store.py::StoreTests::test_nonfirst_corrupt_event_prevents_restart_without_repair',
            'engineering/parallel_control/tests/test_store.py::LeaseTests::test_migration_preserves_state_and_requires_recovery',
            'engineering/parallel_control/tests/test_v18_ret01_ret08_anti_resurrection.py::RetirementGuardRet01Ret08Tests::test_clean_repo_passes_pre_and_post_deletion_and_cli_strict',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_kb_context_passes_through_input_adapter_prepare_and_final_request',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_cold_resume_immediate_exit_preserves_session_history',
            'deploy/mimi_cli/tests/test_v18_kb_full_closure.py::test_new_session_reset_isolates_cursors_and_pending_inputs',
            'engineering/parallel_control/tests/test_v18_kb_and_repair_closure.py::V18KBRegressionProofsTests::test_sqlite_concurrent_wal_begin_immediate_prevents_busy_snapshot_loss',
        ),
        receipt_refs=('receipts/v18_repair_bench_120.json', 'receipts/v18_kb_771_disposition.json'),
        keywords=(
            '持久化与崩溃恢复', '持久化恢复', '会话恢复', '崩溃恢复', 'fsync', 'os.replace',
            '原子替换', 'poison pill', '毒丸', '回滚', '历史回退', '损坏记录', 'session_workspace_ownership',
            'yield_before_persist', 'state_restore_append', 'restored_session_unresponsive', 'session_migration',
            'history_index', 'acp', '回放', '非正常退出', '重启',
        ),
        exact_root_cause_phrases=(
            '持久化与崩溃恢复', 'yield_before_persist', 'state_restore_append',
            'session_workspace_ownership', 'restored_session_unresponsive', 'history_index',
            '历史回退与恢复', '持久化与恢复',
            '会话恢复；持久化；退出', 'session_lifecycle', 'sqlite_busy_snapshot',
            'resume_poisoned_state', 'session_persistence', 'history_persistence',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-TERMINAL-TRUTH-IDENTITY',
        failure_taxonomy='F08',
        title='Terminal outcome truth, late worker/tool result attribution, and parallel task/run identity isolation',
        risk_ids=('H16', 'H19'),
        seed_ids=(),
        repair_case_ids=('MR-COL-03', 'MR-DATA-02', 'MR-STATE-01', 'MR-COMBO-07'),
        patch_template_ids=('PATCH-04', 'PATCH-09'),
        triage_contracts=('P02', 'P06', 'P09'),
        fp_classes=('FP09', 'FP11'),
        test_proofs=(
            'deploy/mimi_cli/tests/test_v18_w04_run_control_risks.py::test_h19_terminal_snapshot_stream_emits_unconditionally_above_after_seq',
            'deploy/hermes/plugins/mimi_orchestration/tests/test_v17r_w05_recall.py::V17RW05RecallTests::test_w05_3_late_real_result_duplicate_guard_effect_class_and_goal_truth',
            'deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py::Level0CommercialAuthTests::test_executor_cancel_propagation_partial_effects_and_late_receipt_protection',
            'engineering/parallel_control/tests/test_store.py::StoreTests::test_terminal_requires_matching_host_proof',
        ),
        receipt_refs=('receipts/w04_risk_triage_resolved.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            '完成判定', '任务身份', 'late worker result', 'premature completion', 'parallel_remote_task_identity',
            'resume_identity_validation', 'async state merge', 'late completion', 'runid', 'state.id',
            'turn completed', '活跃run', '结果归属', '停止中的工具', '中止错误', '跨会话任务归属',
        ),
        exact_root_cause_phrases=(
            '完成判定', '任务身份', 'late worker result', 'parallel_remote_task_identity',
            'resume_identity_validation', 'async state merge', '跨会话任务归属',
        ),
    ),
    RootCauseCluster(
        cluster_id='RC-VM-BROWSER-ISOLATION',
        failure_taxonomy='F01',
        title='VM/Sandbox isolation, WPE browser daemon health, proxy trust boundary, and environment loss recovery',
        risk_ids=('H04',),
        seed_ids=(),
        repair_case_ids=('MR-HOST-06', 'MR-SEC-06', 'MR-COMBO-15'),
        patch_template_ids=('PATCH-08', 'PATCH-10'),
        triage_contracts=('P08', 'P12'),
        fp_classes=('FP03', 'FP09'),
        test_proofs=(
            'adapters/browser_runtime/tests/test_v18_ret02_ret03_wpe_retirement.py::WpeRetirementAndFailClosedTests::test_real_wpe_probe_and_driver_handshake_succeeds_with_valid_binary_and_backend',
            'deploy/mimi_cli/tests/test_v18_wpe_lima_gui.py::TrackBEnvironmentAndLimaTests::test_seam_constants_preserved_and_isolation_audits_enforced',
            'deploy/mimi_cli/tests/test_v18_rc01_rc03_runtime_closure.py::RC03FailClosedBackendGuardsTests::test_wpe_transport_driver_and_lima_backend_fail_closed_in_production',
        ),
        receipt_refs=('receipts/v18_ret02_live_guest_wpe_probe.json', 'receipts/v18_rc03_live_lima_readback.json', 'receipts/v18_repair_bench_120.json'),
        keywords=(
            'chrome已死', 'daemon活着', 'stagehand', 'browser', '浏览器', '容器重启',
            '环境丢失与恢复', '执行环境与恢复', '前后台迁移', 'vm会话', 'wpe', 'lima', 'sandbox',
        ),
        exact_root_cause_phrases=('环境丢失与恢复', '执行环境与恢复', 'chrome已死'),
    ),
    RootCauseCluster(
        cluster_id='RC-COMMERCIAL-AUTH-BILLING-OTA',
        failure_taxonomy='F01',
        title='Commercial metering precision, OAuth/OIDC CSRF & isolation, TUF OTA rollback/expiry, and clock endurance',
        risk_ids=(),
        seed_ids=(),
        repair_case_ids=(
            'MR-EXT-COMM-01', 'MR-EXT-COMM-02', 'MR-EXT-OTA-01', 'MR-EXT-OTA-02',
            'MR-EXT-AUTH-01', 'MR-EXT-AUTH-02', 'MR-EXT-END-01', 'MR-EXT-END-02',
        ),
        patch_template_ids=('PATCH-13', 'PATCH-14', 'PATCH-15', 'PATCH-16'),
        triage_contracts=('P01', 'P05', 'P12'),
        fp_classes=('FP01', 'FP09'),
        test_proofs=(
            'deploy/mimi_cli/tests/test_v18_commercial_billing.py::CommercialBillingTests::test_rejects_float_nan_inf_negatives_wrong_currency_and_client_metrics',
            'deploy/mimi_cli/tests/test_v18_ota_tuf_u01_u04.py::test_negative_security_attacks_tuf_and_client',
            'deploy/mimi_cli/tests/test_v18_account_auth_a01_a04.py::AccountAuthA01ToA04Tests::test_security_csrf_open_redirect_expired_replay_alg_none_nonce_and_scopes',
            'engineering/parallel_control/tests/test_v18_endurance_l01_l04.py::test_l01_system_and_virtual_clock_contracts_and_dst',
        ),
        receipt_refs=('receipts/v18_repair_bench_120.json',),
        keywords=(
            'oauth', 'oidc', 'csrf', 'billing', 'quota', '计费', '额度', 'ota', 'tuf',
            'rollback', 'clock', 'dst', 'timezone', 'rate limit', 'token verification',
        ),
        exact_root_cause_phrases=('oauth', 'tuf', 'billing'),
    ),
)

_SEED_TO_CLUSTER: dict[str, RootCauseCluster] = {}
for _cl in CLUSTER_REGISTRY:
    for _sid in _cl.seed_ids:
        _SEED_TO_CLUSTER[_sid] = _cl

# Seeds with RepairBench reproduction but still pending full end-to-end console inventory closure
_REPRO_ONLY_SEEDS = frozenset(('R01', 'R02'))

# Projects or surfaces clearly outside Mimi's Python/Hermes/Mac/iOS runtime architecture
_THIRD_PARTY_NON_APPLICABLE_PROJECTS = frozenset((
    'Augment IntelliJ',
    'Augment VS Code',
    'JetBrains Junie CLI',
    'GitHub Copilot in VS Code',
    'GitHub Copilot CLI',
    'Zed Agent',
    'Zed ACP agents',
    'Kiro IDE',
    'TRAE IDE',
    'TRAE IDE / TRAE Work',
    'Qoder IDE',
    'Qoder app',
    'Cursor IDE',
    'Microsoft Agent Framework (.NET)',
    'Microsoft Agent Framework Go',
    'Microsoft Agent Framework (Python AG-UI)',
    'Semantic Kernel',
    'Mika (wangzan101/Mika Android agent)',
    'Meta Muse Android',
    'Replit Agent',
    'Lindy',
    'Taskade',
    'n8n AI Agent',
    'n8n Native Agents',
    'n8n AI Agent V3',
    'Dify',
    'Haystack Agents',
    'Motion AI Notetaker',
    'Warp',
    'Warp Oz',
    'Warp Oz / CLI',
))

# External-only benchmarks / unverified leaked archive observations / vendor cloud-SaaS infra outages
_EXTERNAL_ONLY_KEYS = frozenset(('A:RP36', 'A:RP37', 'C:ARCH-CB', 'C:ARCH-CC'))
_EXTERNAL_CLOUD_INFRA_PROJECTS = frozenset((
    'Perplexity Computer',
    'Perplexity Computer / Personal Computer',
    'Perplexity Spaces / Computer sandbox boundary',
    'Manus Cloud Computer',
    'Manus WebDev',
    'Devin Cloud',
    'Cursor Cloud Agents',
    'ChatGPT Dots / Work',
    'OpenAI Dots',
    'OpenAI ChatGPT Dots',
))


def _resolve_candidate_sha(repo_root: Path = REPO_ROOT) -> str:
    try:
        proc = subprocess.run(
            ['git', '-C', str(repo_root), 'rev-parse', 'HEAD'],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        sha = (proc.stdout or '').strip()
        if proc.returncode == 0 and len(sha) >= 7:
            return sha
    except Exception:
        pass
    return 'UNKNOWN'


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _normalize_url(url: str) -> str:
    clean = str(url or '').strip()
    if '#' in clean:
        clean = clean.split('#', 1)[0]
    return clean.rstrip('/')


def _is_specific_thread_or_commit_url(url: str) -> bool:
    u = _normalize_url(url)
    return bool(re.search(r'/(?:issues|pull|discussions|commit)/[A-Za-z0-9_-]+$', u))


def _extract_semantic_fields(row: Mapping[str, Any]) -> dict[str, str]:
    raw_obj = json.loads(row['raw_json'])
    sr = raw_obj.get('source_record') if isinstance(raw_obj.get('source_record'), dict) else {}
    raw_mech = sr.get('mechanism') or sr.get('root_cause_or_mechanism') or sr.get('root_cause') or ''
    if isinstance(raw_mech, dict):
        mech_str = str(raw_mech.get('detail') or raw_mech.get('description') or '')
    else:
        mech_str = str(raw_mech)
    raw_fc = sr.get('failure_class') or sr.get('family') or ''
    if isinstance(raw_fc, list):
        fc_str = ' '.join(str(x) for x in raw_fc)
    else:
        fc_str = str(raw_fc)
    raw_cat = row['category'] or sr.get('category') or ''
    if isinstance(raw_cat, list):
        cat_str = ' '.join(str(x) for x in raw_cat)
    else:
        cat_str = str(raw_cat)
    return {
        'project': str(row['project'] or ''),
        'category': cat_str,
        'title': str(row['title'] or ''),
        'symptom': str(sr.get('symptom') or sr.get('title') or row['title'] or ''),
        'mechanism': mech_str,
        'root_cause': str(sr.get('root_cause') or ''),
        'fix': str(sr.get('fix_text') or sr.get('fix') or ''),
        'proposed_regression': str(
            sr.get('proposed_regression')
            or sr.get('regression_test')
            or sr.get('regression')
            or sr.get('mimi_regression_test')
            or ''
        ),
        'mimi_implication': str(sr.get('mimi_implication') or ''),
        'evidence_excerpt': str(sr.get('evidence_excerpt') or ''),
        'evidence_level': str(sr.get('evidence_level') or ''),
        'record_type': str(sr.get('record_type') or sr.get('record_kind') or ''),
        'failure_class': fc_str,
        'status': str(sr.get('status') or ''),
        'limitations': str(sr.get('limitations') or ''),
    }


def _verify_test_proofs_on_disk(repo_root: Path) -> dict[str, bool]:
    """Resolve exact Python source locators; True does NOT prove execution or behavior."""
    cache: dict[Path, ast.Module | None] = {}
    found: dict[str, bool] = {}
    for cl in CLUSTER_REGISTRY:
        for proof in cl.test_proofs:
            found[proof] = False
            rel, separator, symbol = proof.partition('::')
            parts = symbol.split('::')
            if not separator or not all(part.isidentifier() for part in parts):
                continue
            fpath = repo_root / rel
            if fpath not in cache:
                try:
                    cache[fpath] = ast.parse(fpath.read_text(encoding='utf-8'))
                except (OSError, UnicodeError, SyntaxError):
                    cache[fpath] = None
            node = cache[fpath]
            if node is None:
                continue
            body = node.body
            for class_name in parts[:-1]:
                classes = [n for n in body if isinstance(n, ast.ClassDef) and n.name == class_name]
                if len(classes) != 1:
                    body = []
                    break
                body = classes[0].body
            found[proof] = any(
                isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == parts[-1]
                for n in body
            )
    return found


def _load_repair_bench_evidence(repo_root: Path, runtime_dir: Path) -> dict[str, Any]:
    repair_seeds = json.loads(REPAIR_SEEDS_PATH.read_text(encoding='utf-8'))
    all_case_ids = {s['case_id'] for s in repair_seeds.get('seeds', [])}
    all_patch_ids = {p['challenge_id'] for p in repair_seeds.get('patch_challenge_templates', [])}

    rb_receipt_path = runtime_dir / 'receipts' / 'v18_repair_bench_120.json'
    w04_receipt_path = runtime_dir / 'receipts' / 'w04_risk_triage_resolved.json'

    executed_case_ids: set[str] = set()
    executed_patch_ids: set[str] = set()
    resolved_risk_ids: set[str] = set()
    external_blocked_risk_ids: set[str] = set()

    if rb_receipt_path.is_file():
        rb = json.loads(rb_receipt_path.read_text(encoding='utf-8'))
        for sr in rb.get('seed_results', []):
            if sr.get('fault_detected') and sr.get('clean_control_passed'):
                executed_case_ids.add(sr['case_id'])
        for sr in rb.get('extended_seed_results', []):
            if sr.get('fault_detected') and sr.get('clean_control_passed'):
                executed_case_ids.add(sr['case_id'])
        for pr in rb.get('patch_results', []):
            if pr.get('red_reproduced') and pr.get('fail_to_pass') and pr.get('pass_to_pass'):
                executed_patch_ids.add(pr['challenge_id'])
        for pr in rb.get('extended_patch_results', []):
            if pr.get('red_reproduced') and pr.get('fail_to_pass') and pr.get('pass_to_pass'):
                executed_patch_ids.add(pr['challenge_id'])

    if w04_receipt_path.is_file():
        w04 = json.loads(w04_receipt_path.read_text(encoding='utf-8'))
        for r in w04.get('risks', []):
            if r.get('status') == 'resolved':
                resolved_risk_ids.add(r['id'])
            elif r.get('status') == 'external-blocked':
                external_blocked_risk_ids.add(r['id'])

    return {
        'all_repair_case_ids': all_case_ids,
        'all_patch_ids': all_patch_ids,
        'executed_repair_case_ids': executed_case_ids,
        'executed_patch_ids': executed_patch_ids,
        'resolved_risk_ids': resolved_risk_ids,
        'external_blocked_risk_ids': external_blocked_risk_ids,
        'has_repair_receipt': rb_receipt_path.is_file(),
        'has_w04_receipt': w04_receipt_path.is_file(),
    }


def _has_verified_upstream_fix(fields: Mapping[str, str]) -> bool:
    fix = fields['fix'].strip().lower()
    st = fields['status'].strip().lower()
    rt = fields['record_type'].strip().lower()
    ev_lvl = fields.get('evidence_level', '').strip().lower()
    if not fix or fix in ('none', 'null', 'n/a', '无', '待核'):
        return False
    if st == 'open':
        return False
    unverified_markers = (
        'open_report',
        'no_verified_fix',
        'no_confirmed_upstream_fix',
        'unmerged',
        'not_fixed',
        'wontfix',
        'not_verified_fixed',
        '无确认修复',
        'acknowledged_fix_unverified',
        'diagnosed_not_confirmed_fixed',
        'reported_unresolved',
        'open_design_contract',
        '原 issue open',
        '尚未合并',
        '待继续修复',
        '不承诺',
        '当前限制',
        '临时缓解',
    )
    if any(m in st for m in unverified_markers):
        return False
    if 'unmerged' in rt or 'unverified' in rt or 'fix not verified' in ev_lvl or rt == 'report':
        return False
    return True


def _match_cluster(fields: Mapping[str, str]) -> tuple[RootCauseCluster | None, int, list[str], bool]:
    text = ' '.join((
        fields['category'],
        fields['failure_class'],
        fields['title'],
        fields['symptom'],
        fields['mechanism'],
        fields.get('root_cause', ''),
        fields['fix'],
        fields['proposed_regression'],
        fields.get('mimi_implication', ''),
        fields.get('evidence_excerpt', ''),
    )).lower()

    best_cluster: RootCauseCluster | None = None
    best_score = -1
    best_hits = 0
    best_matched_kws: list[str] = []
    best_exact = False
    for cl in CLUSTER_REGISTRY:
        hits = [kw for kw in cl.keywords if kw in text]
        exact_hits = [ph for ph in cl.exact_root_cause_phrases if ph in text]
        score = len(hits) + (2 * len(exact_hits))
        if score > best_score and (len(hits) > 0 or len(exact_hits) > 0):
            best_score = score
            best_hits = len(hits)
            best_cluster = cl
            best_matched_kws = list(dict.fromkeys([*exact_hits, *hits]))
            best_exact = bool(exact_hits)
    return best_cluster, best_hits, best_matched_kws, best_exact


def _record_execution_proofs(
    conn: sqlite3.Connection, row: Mapping[str, Any], *, candidate_sha: str | None,
    repo_root: Path, runtime_dir: Path, required_stages: frozenset[str], coverage_allowed: bool,
) -> tuple[str, list[str], list[str]]:
    """Read record-bound receipts; a JUnit report is the independent execution oracle.

    receipt_index.evidence_sha256 hashes the *report bytes*, not the receipt's
    self-declarations. Receipt paths are relative to runtime_dir. Coverage needs
    reproduction, regression and clean_control assertions; a combined behavioral
    test may establish all three. Passing reproduction alone is not coverage.
    Explicit candidate_sha is required: archive baseline is not current identity.
    This verifies local execution evidence, not provider/business acceptance.
    """
    if not candidate_sha or not re.fullmatch(r'[0-9a-f]{40}', candidate_sha):
        return 'APPLICABLE_REPRO_PENDING', [], []
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='receipt_index' AND type='table'").fetchone():
        return 'APPLICABLE_REPRO_PENDING', [], []
    indexes = conn.execute(
        'SELECT receipt_ref, evidence_sha256 FROM receipt_index WHERE record_key=? AND candidate_sha=?',
        (row['record_key'], candidate_sha),
    ).fetchall()
    best = ('APPLICABLE_REPRO_PENDING', [], [])
    for index in indexes:
        try:
            receipt_path = (runtime_dir / index['receipt_ref']).resolve(strict=True)
            receipt_path.relative_to(runtime_dir.resolve())
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            if not isinstance(receipt, dict):
                continue
            if (receipt['schema'] != 'v18-kb-record-execution/1'
                    or receipt['record_key'] != row['record_key']
                    or receipt['raw_sha256'] != hashlib.sha256(row['raw_json'].encode('utf-8')).hexdigest()
                    or receipt['candidate_sha'] != candidate_sha):
                continue
            report_path = (runtime_dir / receipt['junit_path']).resolve(strict=True)
            report_path.relative_to(runtime_dir.resolve())
            report_bytes = report_path.read_bytes()
            if hashlib.sha256(report_bytes).hexdigest() != index['evidence_sha256']:
                continue
            # Bind executed source to this checkout, including uncommitted candidates.
            source_hashes = receipt['source_sha256']
            if not isinstance(source_hashes, dict) or not source_hashes:
                continue
            for rel, digest in source_hashes.items():
                source = (repo_root / rel).resolve(strict=True)
                source.relative_to(repo_root.resolve())
                if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                    raise ValueError('stale source')
            report = ET.fromstring(report_bytes)
            proven = []
            stages = set()
            for assertion in receipt['assertions']:
                if not isinstance(assertion, dict):
                    continue
                nodeid = assertion['nodeid']
                if not isinstance(nodeid, str):
                    continue
                rel, *symbols = nodeid.split('::')
                if not symbols or rel not in source_hashes:
                    continue
                classname = '.'.join([rel.removesuffix('.py').replace('/', '.'), *symbols[:-1]])
                cases = [c for c in report.iter('testcase')
                         if c.get('classname') == classname and c.get('name') == symbols[-1]]
                if len(cases) != 1 or any(cases[0].find(tag) is not None for tag in ('failure', 'error', 'skipped')):
                    continue
                properties = {p.get('name'): p.get('value') for p in cases[0].findall('./properties/property')}
                if (properties.get('kb_record_key') != row['record_key']
                        or properties.get('kb_raw_sha256') != receipt['raw_sha256']
                        or properties.get('kb_candidate_sha') != candidate_sha
                        or properties.get('kb_sources_sha256') != hashlib.sha256(_canonical_json(source_hashes).encode()).hexdigest()
                        or assertion['stage'] not in json.loads(properties.get('kb_stages', '[]'))):
                    continue
                # A name in the XML must also identify an actual source definition.
                tree = ast.parse((repo_root / rel).read_text(encoding='utf-8'))
                body = tree.body
                for cls in symbols[:-1]:
                    body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls)
                name = symbols[-1].split('[', 1)[0]
                if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name for n in body):
                    continue
                stages.add(assertion['stage'])
                proven.append(nodeid)
            if 'reproduction' not in stages:
                continue
            disposition = ('COVERED_WITH_EVIDENCE'
                           if coverage_allowed and required_stages <= stages else 'REPRODUCED')
            result = (disposition, sorted(set(proven)), [index['receipt_ref']])
            if disposition == 'COVERED_WITH_EVIDENCE':
                return result
            best = result
        except (OSError, ValueError, KeyError, TypeError, StopIteration, SyntaxError, ET.ParseError):
            continue
    return best


def classify_kb_records(
    conn: sqlite3.Connection,
    *,
    repo_root: Path = REPO_ROOT,
    runtime_dir: Path | None = None,
    expected_count: int = 771,
    candidate_sha: str | None = None,
    archive_path: Path | None = None,
) -> dict[str, Any]:
    """Classify every record in a verified FULL_ARCHIVE KB into concrete reviewed dispositions."""
    eff_runtime = runtime_dir or _default_runtime_dir()
    meta = {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM metadata').fetchall()}
    import_mode = meta.get('import_mode', 'UNKNOWN')
    if import_mode != 'FULL_ARCHIVE':
        raise ValueError(f'FULL_ARCHIVE_REQUIRED: KB import_mode is {import_mode!r}')

    if [row[0] for row in conn.execute('PRAGMA integrity_check')] != ['ok']:
        raise ValueError('KB_INTEGRITY_CHECK_FAILED')
    if conn.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise ValueError('KB_FOREIGN_KEY_CHECK_FAILED')

    total_rows = conn.execute('SELECT COUNT(*) FROM evidence_record').fetchone()[0]
    raw_verified_rows = conn.execute(
        "SELECT COUNT(*) FROM evidence_record WHERE availability='RAW_VERIFIED' AND raw_json IS NOT NULL"
    ).fetchone()[0]
    if total_rows != expected_count or raw_verified_rows != expected_count:
        raise ValueError(
            f'RAW_VERIFIED_COUNT_MISMATCH: expected={expected_count} total={total_rows} raw_verified={raw_verified_rows}'
        )

    rows = conn.execute('''
        SELECT er.record_key, er.round_id, er.project, er.category, er.title, er.availability, er.raw_json,
               group_concat(DISTINCT se.seed_id) AS seed_ids,
               group_concat(DISTINCT rs.url) AS urls
        FROM evidence_record er
        LEFT JOIN seed_evidence se ON se.record_key = er.record_key
        LEFT JOIN record_source rs ON rs.record_key = er.record_key
        GROUP BY er.record_key
        ORDER BY er.round_id, er.record_key
    ''').fetchall()
    source_count = conn.execute('SELECT COUNT(*) FROM source_url').fetchone()[0]
    link_count = conn.execute('SELECT COUNT(*) FROM record_source').fetchone()[0]
    if expected_count == 771 and (
        (source_count, link_count) != (1106, 1402)
        or meta.get('expected_archive_sha256') != ARCHIVE_SHA256
    ):
        raise ValueError('KB_771_SOURCE_INVENTORY_MISMATCH')

    raw_records = {}
    for row in rows:
        raw = json.loads(row['raw_json'])
        if (
            not isinstance(raw, dict)
            or raw.get('record_key') != row['record_key']
            or raw.get('round') != row['round_id']
            or not isinstance(raw.get('source_record'), dict)
            or not raw['source_record']
        ):
            raise ValueError(f"KB_RAW_RECORD_MISMATCH: {row['record_key']}")
        raw_records[row['record_key']] = raw

    verified_archive_sha = None
    if archive_path is not None:
        archive_bytes = Path(archive_path).expanduser().read_bytes()
        if hashlib.sha256(archive_bytes).hexdigest() != ARCHIVE_SHA256:
            raise ValueError('KB_ARCHIVE_SHA256_MISMATCH')
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            originals = [json.loads(line) for line in archive.read('HISTORICAL_CORPUS.jsonl').splitlines()
                         if line.strip()]
        if len(originals) != len(raw_records) or {row['record_key']: row for row in originals} != raw_records:
            raise ValueError('KB_ARCHIVE_RECORD_MISMATCH')
        expected_links = {(row['record_key'], url) for row in originals for url in row['source_urls']}
        if expected_links != {tuple(row) for row in conn.execute('SELECT record_key, url FROM record_source')}:
            raise ValueError('KB_ARCHIVE_SOURCE_LINK_MISMATCH')
        verified_archive_sha = ARCHIVE_SHA256

    risk_rows = [dict(r) for r in conn.execute('SELECT * FROM risk_observation ORDER BY risk_id').fetchall()]
    seed_rows = [dict(r) for r in conn.execute('SELECT * FROM regression_seed ORDER BY seed_id').fetchall()]
    proofs_on_disk = _verify_test_proofs_on_disk(repo_root)
    bench_evidence = _load_repair_bench_evidence(repo_root, eff_runtime)

    # Pass 1: Build URL-based duplicate groups (preferring seed_evidence records as canonical)
    url_to_records: dict[str, list[sqlite3.Row]] = collections.defaultdict(list)
    row_by_key: dict[str, sqlite3.Row] = {r['record_key']: r for r in rows}
    for r in rows:
        urls = (r['urls'] or '').split(',') if r['urls'] else []
        for u in urls:
            if _is_specific_thread_or_commit_url(u):
                url_to_records[_normalize_url(u)].append(r)

    duplicate_target_by_key: dict[str, tuple[str, str]] = {}
    round_order = {'A': 0, 'B': 1, 'C': 2}
    for norm_url, grp in sorted(url_to_records.items()):
        if len(grp) < 2:
            continue
        sorted_grp = sorted(
            grp,
            key=lambda x: (0 if x['seed_ids'] else 1, round_order.get(x['round_id'], 9), x['record_key']),
        )
        canonical = sorted_grp[0]['record_key']
        for dup in sorted_grp[1:]:
            dk = dup['record_key']
            if dk != canonical and dk not in duplicate_target_by_key:
                duplicate_target_by_key[dk] = (canonical, norm_url)

    # Pass 2: Classify every single record honestly
    records_out: list[dict[str, Any]] = []
    disposition_counts: collections.Counter[str] = collections.Counter()
    cluster_counts: collections.Counter[str] = collections.Counter()

    for r in rows:
        rk = r['record_key']
        fields = _extract_semantic_fields(r)
        linked_seeds = sorted(s for s in (r['seed_ids'] or '').split(',') if s)
        urls = sorted(u for u in (r['urls'] or '').split(',') if u)

        cluster, hit_count, matched_kws, exact_match = _match_cluster(fields)
        if linked_seeds and linked_seeds[0] in _SEED_TO_CLUSTER:
            cluster = _SEED_TO_CLUSTER[linked_seeds[0]]

        # 1) DUPLICATE_OF
        if rk in duplicate_target_by_key and not linked_seeds:
            canonical_key, shared_url = duplicate_target_by_key[rk]
            entry = {
                'record_key': rk,
                'round_id': r['round_id'],
                'project': fields['project'],
                'disposition': 'DUPLICATE_OF',
                'db_decision': DB_DECISION_BY_DISPOSITION['DUPLICATE_OF'],
                'duplicate_of': canonical_key,
                'root_cause_cluster': cluster.cluster_id if cluster else 'UNCLUSTERED',
                'failure_taxonomy': cluster.failure_taxonomy if cluster else 'UNKNOWN',
                'reason': f'Shares canonical upstream reference {shared_url} with {canonical_key}',
                'seed_ids': linked_seeds,
                'risk_ids': [],
                'repair_case_ids': [],
                'patch_template_ids': [],
                'triage_contracts': [],
                'fp_classes': [],
                'test_proofs': [],
                'receipt_refs': ['receipts/v18_kb_771_disposition.json'],
                'source_urls': urls,
            }
            records_out.append(entry)
            disposition_counts[entry['disposition']] += 1
            cluster_counts[entry['root_cause_cluster']] += 1
            continue

        # 2) EXTERNAL_BLOCKED (H22 / benchmarks / unverified leaked archives / cloud SaaS outages)
        text_lower = f"{fields['project']} {fields['category']} {fields['title']} {fields['symptom']} {fields['mechanism']}".lower()
        is_h22_scope = (
            rk in _EXTERNAL_ONLY_KEYS
            or (fields['project'] in _EXTERNAL_CLOUD_INFRA_PROJECTS and not linked_seeds)
            or (
                ('mcp' in text_lower and 'strict' in text_lower and 'discovery' in text_lower)
                or ('blind eval' in text_lower)
                or ('database_load_and_rate_limit' in fields['category'])
                or ('infrastructure_priority_preemption' in fields['category'])
                or ('云电脑存储满' in fields['title'] and '128gb' in text_lower)
            )
        )
        if is_h22_scope and not linked_seeds:
            reason = (
                'H22/external-only: requires external benchmark trajectories, unverified leaked archive, '
                'or vendor cloud SaaS infrastructure/auth outside local Mimi repo'
            )
            entry = {
                'record_key': rk,
                'round_id': r['round_id'],
                'project': fields['project'],
                'disposition': 'EXTERNAL_BLOCKED',
                'db_decision': DB_DECISION_BY_DISPOSITION['EXTERNAL_BLOCKED'],
                'duplicate_of': None,
                'root_cause_cluster': 'RC-EXTERNAL-H22',
                'failure_taxonomy': 'F02',
                'reason': reason,
                'seed_ids': [],
                'risk_ids': ['H22'],
                'repair_case_ids': [],
                'patch_template_ids': [],
                'triage_contracts': [],
                'fp_classes': ['FP03'],
                'test_proofs': [],
                'receipt_refs': ['receipts/w04_risk_triage_resolved.json', 'receipts/v18_kb_771_disposition.json'],
                'source_urls': urls,
            }
            records_out.append(entry)
            disposition_counts[entry['disposition']] += 1
            cluster_counts[entry['root_cause_cluster']] += 1
            continue

        # 3) NOT_APPLICABLE_WITH_REASON (static source observations, non-defect ops/test maintenance, & non-Mimi third-party IDE/platform specifics)
        is_static_obs = (
            fields['record_type'] in ('static_archive', '源码或档案观察', '项目归档')
            or fields['failure_class'] == 'static source observation, not an incident'
        )
        is_non_defect_or_test_only = (
            fields['status'] in ('planned_operational_disruption_not_bug', 'merged_test_maintenance_only')
        )
        is_non_mimi_win_or_saas_surface = (
            not linked_seeds
            and (
                rk in ('A:OAR-01', 'A:MCG45', 'B:MM-01', 'B:MM-02', 'B:MUSE-06', 'B:WB-15')
                or fields['project'] == 'Meta Muse shared artifacts'
            )
        )
        is_third_party_non_mimi = (
            fields['project'] in _THIRD_PARTY_NON_APPLICABLE_PROJECTS
            and not linked_seeds
        )
        if (is_static_obs or is_third_party_non_mimi or is_non_defect_or_test_only or is_non_mimi_win_or_saas_surface) and not linked_seeds:
            if is_static_obs:
                reason = f"Static upstream source-archive observation ({fields['record_type']}), not a defect incident"
            elif fields['status'] == 'planned_operational_disruption_not_bug':
                reason = 'Planned vendor operational data/service migration, not a software defect'
            elif fields['status'] == 'merged_test_maintenance_only':
                reason = 'Test fixture model-catalog maintenance only, not a runtime harness defect'
            elif is_non_mimi_win_or_saas_surface:
                reason = f"Platform-specific surface ({fields['project']} / {fields['category']}) not shipped in Mimi macOS/Linux runtime"
            else:
                reason = f"Third-party IDE/language-runtime/platform surface ({fields['project']}) not shipped in Mimi"
            entry = {
                'record_key': rk,
                'round_id': r['round_id'],
                'project': fields['project'],
                'disposition': 'NOT_APPLICABLE_WITH_REASON',
                'db_decision': DB_DECISION_BY_DISPOSITION['NOT_APPLICABLE_WITH_REASON'],
                'duplicate_of': None,
                'root_cause_cluster': cluster.cluster_id if cluster else 'NON_MIMI_SURFACE',
                'failure_taxonomy': cluster.failure_taxonomy if cluster else 'N/A',
                'reason': reason,
                'seed_ids': [],
                'risk_ids': [],
                'repair_case_ids': [],
                'patch_template_ids': [],
                'triage_contracts': [],
                'fp_classes': [],
                'test_proofs': [],
                'receipt_refs': ['receipts/v18_kb_771_disposition.json'],
                'source_urls': urls,
            }
            records_out.append(entry)
            disposition_counts[entry['disposition']] += 1
            cluster_counts[entry['root_cause_cluster']] += 1
            continue

        # Seed links and semantic matches select investigation candidates only. Neither
        # source existence nor cluster-wide receipts bind a behavioral assertion to this
        # raw record and the current product candidate. Keep that missing proof pending.
        if cluster is not None and (linked_seeds or hit_count >= 2 or exact_match):
            source_proofs = [p for p in cluster.test_proofs if proofs_on_disk.get(p)]
            entry = {
                'record_key': rk,
                'round_id': r['round_id'],
                'project': fields['project'],
                'disposition': 'APPLICABLE_REPRO_PENDING',
                'db_decision': DB_DECISION_BY_DISPOSITION['APPLICABLE_REPRO_PENDING'],
                'duplicate_of': duplicate_target_by_key[rk][0] if rk in duplicate_target_by_key else None,
                'root_cause_cluster': cluster.cluster_id,
                'failure_taxonomy': cluster.failure_taxonomy,
                'reason': (
                    f"Candidate {cluster.cluster_id} (keywords={','.join(matched_kws[:4])}); "
                    "source locators, seed links and cluster receipts do not establish "
                    "record-specific reproduction or coverage on the current product candidate"
                ),
                'evidence_scope': 'CANDIDATE_REFERENCES_ONLY',
                'seed_ids': linked_seeds,
                'risk_ids': [rid for rid in cluster.risk_ids if rid in bench_evidence['resolved_risk_ids']],
                'repair_case_ids': [cid for cid in cluster.repair_case_ids if cid in bench_evidence['executed_repair_case_ids']],
                'patch_template_ids': [pid for pid in cluster.patch_template_ids if pid in bench_evidence['executed_patch_ids']],
                'triage_contracts': list(cluster.triage_contracts),
                'fp_classes': list(cluster.fp_classes),
                'test_proofs': [],
                'candidate_test_proofs': source_proofs,
                'receipt_refs': list(cluster.receipt_refs),
                'source_urls': urls,
            }
            records_out.append(entry)
            disposition_counts[entry['disposition']] += 1
            cluster_counts[entry['root_cause_cluster']] += 1
            continue

        # 6) Everything else stays honestly APPLICABLE_REPRO_PENDING
        entry = {
            'record_key': rk,
            'round_id': r['round_id'],
            'project': fields['project'],
            'disposition': 'APPLICABLE_REPRO_PENDING',
            'db_decision': DB_DECISION_BY_DISPOSITION['APPLICABLE_REPRO_PENDING'],
            'duplicate_of': None,
            'root_cause_cluster': cluster.cluster_id if cluster else 'UNCLUSTERED_MIMI_APPLICABLE',
            'failure_taxonomy': cluster.failure_taxonomy if cluster else 'PENDING_TRIAGE',
            'reason': (
                f"Applicable harness record ({fields['category'] or fields['project']}); "
                'no concrete Mimi regression test/receipt proof matched yet'
            ),
            'seed_ids': [],
            'risk_ids': [],
            'repair_case_ids': [],
            'patch_template_ids': [],
            'triage_contracts': [],
            'fp_classes': [],
            'test_proofs': [],
            'receipt_refs': ['receipts/v18_kb_771_disposition.json'],
            'source_urls': urls,
        }
        records_out.append(entry)
        disposition_counts[entry['disposition']] += 1
        cluster_counts[entry['root_cause_cluster']] += 1

    # Promotion is independent of keyword/cluster matching, including unclustered
    # applicable records. Never promote duplicates, external or non-applicable rows.
    for entry in records_out:
        if entry['disposition'] != 'APPLICABLE_REPRO_PENDING':
            continue
        coverage_allowed = True
        required_stages = {'reproduction', 'regression', 'clean_control'}
        if set(entry['seed_ids']) & _REPRO_ONLY_SEEDS:
            required_stages.add('console_inventory_end_to_end')
        if not entry['seed_ids']:
            # Retain the original non-seed coverage requirements: verified fix
            # plus resolved risk or patch proof, now bound to the raw record.
            required_stages.add('risk_or_patch_resolution')
            if not _has_verified_upstream_fix(_extract_semantic_fields(row_by_key[entry['record_key']])):
                coverage_allowed = False
        disposition, proofs, refs = _record_execution_proofs(
            conn, row_by_key[entry['record_key']], candidate_sha=candidate_sha,
            repo_root=repo_root, runtime_dir=eff_runtime, required_stages=frozenset(required_stages),
            coverage_allowed=coverage_allowed,
        )
        if disposition != 'APPLICABLE_REPRO_PENDING':
            disposition_counts[entry['disposition']] -= 1
            disposition_counts[disposition] += 1
            entry.update(disposition=disposition, db_decision=DB_DECISION_BY_DISPOSITION[disposition],
                         test_proofs=proofs, receipt_refs=refs, evidence_scope='RECORD_BOUND_LOCAL_EXECUTION',
                         candidate_sha=candidate_sha,
                         raw_sha256=hashlib.sha256(row_by_key[entry['record_key']]['raw_json'].encode('utf-8')).hexdigest(),
                         reason='Record/candidate/source-bound independent pytest execution; local test scope only')

    # Aggregate coverage across 24 seeds, 22 risks, 120 RepairBench cases, P01-P12, FP01-FP12
    covered_seed_ids = sorted({s for rec in records_out if rec['disposition'] in ('COVERED_WITH_EVIDENCE', 'REPRODUCED') for s in rec['seed_ids']})
    covered_risk_ids = sorted({rid for rec in records_out for rid in rec['risk_ids']})
    covered_repair_ids = sorted({cid for rec in records_out for cid in rec['repair_case_ids']})
    covered_p_ids = sorted({pid for rec in records_out for pid in rec['triage_contracts']})
    covered_fp_ids = sorted({fid for rec in records_out for fid in rec['fp_classes']})

    return {
        'schema': 'v18-kb-771-disposition/1',
        'baseline_sha': meta.get('baseline_sha', ''),
        'candidate_sha': candidate_sha or _resolve_candidate_sha(repo_root),
        'import_mode': import_mode,
        'expected_archive_sha256': meta.get('expected_archive_sha256', ''),
        'verified_archive_sha256': verified_archive_sha,
        'source_urls_total': source_count,
        'record_source_links_total': link_count,
        'total_records': len(records_out),
        'raw_verified_records': raw_verified_rows,
        'unreviewed_count': 0,
        'disposition_counts': dict(sorted(disposition_counts.items())),
        'cluster_counts': dict(sorted(cluster_counts.items())),
        'cross_references': {
            'regression_seeds_total': len(seed_rows),
            'regression_seeds_linked': covered_seed_ids,
            'risk_observations_total': len(risk_rows),
            'risk_observations_linked': covered_risk_ids,
            'repair_bench_seeds_total': len(bench_evidence['all_repair_case_ids']),
            'repair_bench_seeds_linked': covered_repair_ids,
            'patch_templates_total': len(bench_evidence['all_patch_ids']),
            'triage_contracts_linked': covered_p_ids,
            'fp_classes_linked': covered_fp_ids,
            # Source inspection establishes no behavioral test results.
            'test_proofs_verified': len({p for rec in records_out for p in rec['test_proofs']}),
            'test_sources_found': sum(proofs_on_disk.values()),
            'test_proofs_total': len(proofs_on_disk),
        },
        'p_contracts': P_CONTRACTS,
        'fp_classes': FP_CLASSES,
        'records': records_out,
    }


def write_applicability_to_db(
    kb_path: Path,
    payload: Mapping[str, Any],
    *,
    target_sha: str | None = None,
) -> int:
    """Persist reviewed disposition decisions into `applicability` obeying bootstrap_kb.py's CHECK constraint."""
    resolved = Path(kb_path).expanduser().resolve(strict=True)
    eff_sha = target_sha or str(payload.get('baseline_sha') or '')
    if not eff_sha:
        raise ValueError('target_sha_required_for_db_write')
    conn = sqlite3.connect(resolved, timeout=5.0)
    try:
        conn.execute('PRAGMA foreign_keys=ON')
        updated = 0
        with conn:
            for rec in payload['records']:
                db_decision = rec['db_decision']
                reason_json = _canonical_json({
                    'disposition': rec['disposition'],
                    'root_cause_cluster': rec['root_cause_cluster'],
                    'failure_taxonomy': rec['failure_taxonomy'],
                    'reason': rec['reason'],
                    'duplicate_of': rec['duplicate_of'],
                    'seed_ids': rec['seed_ids'],
                    'risk_ids': rec['risk_ids'],
                    'repair_case_ids': rec['repair_case_ids'],
                    'patch_template_ids': rec['patch_template_ids'],
                    'triage_contracts': rec['triage_contracts'],
                    'fp_classes': rec['fp_classes'],
                    'test_proofs': rec['test_proofs'],
                    'receipt_refs': rec['receipt_refs'],
                })
                primary_receipt = rec['receipt_refs'][0] if rec['receipt_refs'] else 'receipts/v18_kb_771_disposition.json'
                conn.execute(
                    '''
                    INSERT INTO applicability(record_key, target_sha, decision, reason, receipt_ref)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(record_key, target_sha) DO UPDATE SET
                        decision = excluded.decision,
                        reason = excluded.reason,
                        receipt_ref = excluded.receipt_ref
                    ''',
                    (rec['record_key'], eff_sha, db_decision, reason_json, primary_receipt),
                )
                updated += 1
        return updated
    finally:
        conn.close()


def run_kb_disposition(
    kb_path: Path | None = None,
    output_path: Path | None = None,
    *,
    write_db: bool = False,
    target_sha: str | None = None,
    repo_root: Path = REPO_ROOT,
    runtime_dir: Path | None = None,
    expected_count: int = 771,
    archive_path: Path | None = None,
) -> dict[str, Any]:
    """Verify FULL_ARCHIVE KB, compute honest 771-record dispositions, write receipt, and optionally update DB."""
    eff_kb = Path(kb_path or default_kb_path()).expanduser().resolve(strict=True)
    eff_out = Path(output_path or default_output_path()).expanduser().resolve()
    if eff_out == eff_kb or (archive_path is not None and eff_out == Path(archive_path).expanduser().resolve()):
        raise ValueError('KB_RECEIPT_OUTPUT_OVERLAPS_INPUT')

    conn = sqlite3.connect(eff_kb.as_uri() + '?mode=ro', uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('BEGIN')
        payload = classify_kb_records(
            conn,
            repo_root=repo_root,
            runtime_dir=runtime_dir,
            expected_count=expected_count,
            candidate_sha=target_sha,
            archive_path=archive_path,
        )
    finally:
        conn.close()

    if write_db:
        updated = write_applicability_to_db(eff_kb, payload, target_sha=target_sha)
        payload['db_applicability_rows_updated'] = updated
    else:
        payload['db_applicability_rows_updated'] = 0

    eff_out.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    payload['receipt_sha256'] = hashlib.sha256(serialized.encode('utf-8')).hexdigest()
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=eff_out.parent, delete=False) as receipt:
            temporary_path = Path(receipt.name)
            receipt.write(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
            receipt.flush()
            os.fsync(receipt.fileno())
        os.replace(temporary_path, eff_out)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Classify all 771 FULL_ARCHIVE KB records with concrete evidence links.')
    parser.add_argument('--kb', type=Path, default=None, help='Path to maintenance.sqlite3')
    parser.add_argument('--output', type=Path, default=None, help='Output JSON receipt path')
    parser.add_argument('--archive', type=Path, default=None, help='Verify the original archive bytes and imported records')
    parser.add_argument('--write-db', action='store_true', help='Update applicability table in SQLite KB')
    parser.add_argument('--target-sha', default=None, help='Fixed execution candidate SHA and applicability target (required for verified promotion)')
    parser.add_argument('--expected-count', type=int, default=771, help='Expected RAW_VERIFIED record count')
    args = parser.parse_args(argv)

    result = run_kb_disposition(
        kb_path=args.kb,
        output_path=args.output,
        write_db=args.write_db,
        target_sha=args.target_sha,
        expected_count=args.expected_count,
        archive_path=args.archive,
    )
    summary = {
        'schema': result['schema'],
        'import_mode': result['import_mode'],
        'total_records': result['total_records'],
        'raw_verified_records': result['raw_verified_records'],
        'verified_archive_sha256': result['verified_archive_sha256'],
        'source_urls_total': result['source_urls_total'],
        'record_source_links_total': result['record_source_links_total'],
        'unreviewed_count': result['unreviewed_count'],
        'disposition_counts': result['disposition_counts'],
        'db_applicability_rows_updated': result['db_applicability_rows_updated'],
        'cross_references': result['cross_references'],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
