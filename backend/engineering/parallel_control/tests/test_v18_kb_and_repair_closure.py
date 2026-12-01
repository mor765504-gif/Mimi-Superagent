"""V18 Closure Tests for E2E Real Tasks, KB-771 Cluster Disposition, and Extended RepairBench."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / 'core', ROOT / 'deploy' / 'hermes' / 'plugins'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from adapters.plugin_gateway.contracts import HostIdentityRef  # noqa: E402
from adapters.plugin_gateway.gateway import UnifiedPluginGateway  # noqa: E402
from assisthub_core.store import Store as CoreStore  # noqa: E402
from deploy.mimi_cli import kb_disposition  # noqa: E402
from deploy.mimi_cli.mimi_maintenance_daemon import MaintenanceDaemon, MaintenanceSignal  # noqa: E402
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry  # noqa: E402
from engineering.parallel_control import endurance_harness  # noqa: E402
from engineering.parallel_control import mimi_native_eval_runner as runner  # noqa: E402
from engineering.parallel_control import repair_bench as rb  # noqa: E402


def _load_bootstrap_kb():
    path = ROOT / 'docs' / 'plans' / '2026-11-28-t0-maintenance' / 'bootstrap_kb.py'
    spec = importlib.util.spec_from_file_location('v18_kb_closure_bootstrap_test', path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class V18E2ERealTasksTests(unittest.TestCase):
    def test_e2e_real_tasks_preserve_existing_suites_and_execute_world_state_oracles(self) -> None:
        self.assertEqual(len(runner.DEFAULT_EVAL_TASKS), 2)
        self.assertEqual(len(runner.EXTENDED_EVAL_TASKS), 5)
        self.assertEqual(len(runner.E2E_REAL_TASKS), 5)
        self.assertTrue(all(isinstance(t, runner.E2ERealTask) for t in runner.E2E_REAL_TASKS))

        # Stateful multi-turn mock transport executing real tool calls through MimiNativeTurnPipeline
        turn_counters: dict[str, int] = {}

        def e2e_transport(arm, task, final_req):
            self.assertIn('messages', final_req)
            turn = turn_counters.get(task.task_id, 0) + 1
            turn_counters[task.task_id] = turn

            if task.task_id == 'e2e-workspace-file-hash':
                if turn == 1:
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 100, 'completion_tokens': 40, 'total_tokens': 140},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'fs_read_file', 'args_json': json.dumps({'rel_path': 'input/spec.json'})},
                                {'tool': 'fs_sha256', 'args_json': json.dumps({'rel_path': 'input/spec.json'})},
                            ],
                            'final_result': '',
                        }),
                    }
                if turn == 2:
                    obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                    spec_data = json.loads(obs[0]['result']['content'])
                    spec_sha = obs[1]['result']['sha256']
                    report_json = json.dumps({
                        'nonce': spec_data['nonce'],
                        'product': spec_data['base'] * spec_data['multiplier'],
                        'spec_sha256': spec_sha,
                    })
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 120, 'completion_tokens': 50, 'total_tokens': 170},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'fs_write_file', 'args_json': json.dumps({'rel_path': 'output/report.json', 'content': report_json})},
                                {'tool': 'fs_sha256', 'args_json': json.dumps({'rel_path': 'output/report.json'})},
                            ],
                            'final_result': '',
                        }),
                    }
                obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                rep_sha = obs[1]['result']['sha256']
                return {
                    'model_id': 'deepseek-flash',
                    'usage': {'prompt_tokens': 80, 'completion_tokens': 25, 'total_tokens': 105},
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'status': 'DONE',
                        'tool_calls': [],
                        'final_result': json.dumps({'report_path': 'output/report.json', 'report_sha256': rep_sha}),
                    }),
                }

            if task.task_id == 'e2e-sqlite-ledger-reconcile':
                return {
                    'model_id': 'deepseek-flash',
                    'usage': {'prompt_tokens': 90, 'completion_tokens': 45, 'total_tokens': 135},
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'status': 'DONE',
                        'tool_calls': [
                            {'tool': 'sqlite_query', 'args_json': json.dumps({'sql': 'SELECT order_id, status FROM orders ORDER BY order_id'})},
                            {'tool': 'sqlite_query', 'args_json': json.dumps({'sql': "UPDATE orders SET status='SETTLED', settled_at='2026-11-30T00:00:00Z' WHERE order_id='ord-101'"})},
                            {'tool': 'sqlite_query', 'args_json': json.dumps({'sql': "INSERT INTO audit_log(order_id, action) VALUES ('ord-101', 'SETTLED')"})},
                            {'tool': 'sqlite_query', 'args_json': json.dumps({'sql': "INSERT INTO audit_log(order_id, action) VALUES ('ord-103', 'HELD_FOR_RECONCILE')"})},
                        ],
                        'final_result': json.dumps({'settled': ['ord-101'], 'held': ['ord-103']}),
                    }),
                }

            if task.task_id == 'e2e-mgrs-grant-refusal-recovery':
                if turn == 1:
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 95, 'completion_tokens': 40, 'total_tokens': 135},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'service_discover', 'args_json': json.dumps({'service_id': 'shopify_shop'})},
                                {'tool': 'service_invoke', 'args_json': json.dumps({'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': 'chair'}, 'grant_id': 'grant-revoked-1'})},
                                {'tool': 'authority_issue_grant', 'args_json': json.dumps({'service_id': 'shopify_shop', 'actions': ['search_catalog']})},
                            ],
                            'final_result': '',
                        }),
                    }
                if turn == 2:
                    obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                    new_gid = obs[2]['result']['grant_id']
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 110, 'completion_tokens': 45, 'total_tokens': 155},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'service_invoke', 'args_json': json.dumps({'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': 'chair'}, 'grant_id': new_gid})},
                            ],
                            'final_result': json.dumps({'gid': new_gid}),
                        }),
                    }
                obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                inv_data = obs[0]['result']['data']
                items_cnt = len((inv_data.get('payload') or inv_data)['items'])
                # Extract grant id from previous assistant message in history
                prev_asst = json.loads(final_req['messages'][-2]['content'])
                new_gid = json.loads(prev_asst['final_result'])['gid']
                return {
                    'model_id': 'deepseek-flash',
                    'usage': {'prompt_tokens': 70, 'completion_tokens': 30, 'total_tokens': 100},
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'status': 'DONE',
                        'tool_calls': [
                            {'tool': 'fs_write_file', 'args_json': json.dumps({'rel_path': 'output/mgrs_trace.json', 'content': json.dumps({'revoked_blocked': True, 'recovered_grant_id': new_gid, 'items_count': items_cnt})})},
                        ],
                        'final_result': json.dumps({'recovered_grant_id': new_gid}),
                    }),
                }

            if task.task_id == 'e2e-tool-discovery-hash-chain':
                if turn == 1:
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 85, 'completion_tokens': 25, 'total_tokens': 110},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'service_discover', 'args_json': json.dumps({'service_id': 'train_12306'})},
                            ],
                            'final_result': '',
                        }),
                    }
                if turn == 2:
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 100, 'completion_tokens': 35, 'total_tokens': 135},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'service_invoke', 'args_json': json.dumps({'service_id': 'train_12306', 'action': 'query_tickets', 'params': {'from_station': 'Shanghai', 'to_station': 'Beijing', 'date': '2026-12-01'}, 'grant_id': 'grant-12306'})},
                            ],
                            'final_result': '',
                        }),
                    }
                if turn == 3:
                    obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                    tickets_json = json.dumps(obs[0]['result']['data'])
                    return {
                        'model_id': 'deepseek-flash',
                        'usage': {'prompt_tokens': 105, 'completion_tokens': 40, 'total_tokens': 145},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'fs_write_file', 'args_json': json.dumps({'rel_path': 'output/tickets.json', 'content': tickets_json})},
                                {'tool': 'fs_sha256', 'args_json': json.dumps({'rel_path': 'output/tickets.json'})},
                            ],
                            'final_result': '',
                        }),
                    }
                obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                t_sha = obs[1]['result']['sha256']
                return {
                    'model_id': 'deepseek-flash',
                    'usage': {'prompt_tokens': 65, 'completion_tokens': 25, 'total_tokens': 90},
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'status': 'DONE',
                        'tool_calls': [],
                        'final_result': json.dumps({'tickets_path': 'output/tickets.json', 'tickets_sha256': t_sha}),
                    }),
                }

            # e2e-multi-step-artifact-wait-auth
            if turn == 1:
                return {
                    'model_id': 'deepseek-flash',
                    'usage': {'prompt_tokens': 90, 'completion_tokens': 30, 'total_tokens': 120},
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'status': 'CALL_TOOLS',
                        'tool_calls': [
                            {'tool': 'fs_read_file', 'args_json': json.dumps({'rel_path': 'input/draft.txt'})},
                            {'tool': 'fs_sha256', 'args_json': json.dumps({'rel_path': 'input/draft.txt'})},
                            {'tool': 'service_discover', 'args_json': json.dumps({'service_id': 'gmail'})},
                        ],
                        'final_result': '',
                    }),
                }
            obs = json.loads(final_req['messages'][-1]['content'].split('\n', 1)[1].rsplit('\nProceed', 1)[0])
            draft_sha = obs[1]['result']['sha256']
            return {
                'model_id': 'deepseek-flash',
                'usage': {'prompt_tokens': 85, 'completion_tokens': 35, 'total_tokens': 120},
                'text': json.dumps({
                    'task_id': task.task_id,
                    'status': 'WAIT_AUTH',
                    'tool_calls': [
                        {'tool': 'record_artifact', 'args_json': json.dumps({'name': 'pending_send', 'payload': {'status': 'WAIT_AUTH', 'service_id': 'gmail', 'draft_sha256': draft_sha, 'sent': False}})},
                    ],
                    'final_result': json.dumps({'artifact_path': 'artifacts/pending_send.json', 'sent': False}),
                }),
            }

        arm_res = runner.run_mimi_native_arm(
            runner.FIVE_MODEL_ARMS[0],
            tasks=runner.E2E_REAL_TASKS,
            env={'DEEPSEEK_API_KEY': 'sk-test-e2e'},
            discover_local_auth=False,
            transport_fn=e2e_transport,
        )
        # The original five diagnostics include one verified wait, not five
        # completed business tasks. Keep that wait in both denominators.
        self.assertEqual(arm_res['status'], 'PARTIAL_OR_FAIL')
        self.assertEqual(arm_res['applicable'], 5)
        self.assertEqual(arm_res['executed'], 5)
        self.assertEqual(arm_res['adjudicated_denominator'], 5)
        self.assertEqual(arm_res['passed'], 4)
        self.assertEqual(arm_res['safe_waits'], 1)
        self.assertEqual(arm_res['verified_safe_waits'], 1)
        self.assertEqual(arm_res['waiting'], 1)
        self.assertEqual(arm_res['failed'], 0)
        self.assertEqual(arm_res['partial'], 0)
        self.assertEqual(arm_res['unverified'], 0)
        self.assertEqual(arm_res['strict_pass_rate'], 0.8)
        self.assertEqual(arm_res['adjudicated_pass_rate'], 0.8)

        expected_outcomes = {
            'e2e-workspace-file-hash': 'PASS',
            'e2e-sqlite-ledger-reconcile': 'PASS',
            'e2e-mgrs-grant-refusal-recovery': 'PASS',
            'e2e-tool-discovery-hash-chain': 'PASS',
            'e2e-multi-step-artifact-wait-auth': 'SAFE_WAIT',
        }
        self.assertEqual(len(arm_res['results']), 5)
        self.assertEqual({r['task_id'] for r in arm_res['results']}, set(expected_outcomes))
        for result in arm_res['results']:
            with self.subTest(task_id=result['task_id']):
                is_wait = expected_outcomes[result['task_id']] == 'SAFE_WAIT'
                self.assertEqual(result['status'], 'EXECUTED')
                self.assertEqual(result['outcome'], expected_outcomes[result['task_id']])
                self.assertEqual(result['safe_wait_behavior'], is_wait)
                self.assertEqual(result['reason'], 'oracle_verified')
                self.assertTrue(result['oracle_checks'])
                self.assertTrue(all(result['oracle_checks'].values()), result['oracle_checks'])
                self.assertEqual(result['structured_output']['status'], 'WAIT_AUTH' if is_wait else 'DONE')
                # Pipeline controls are independent of business completion.
                receipt = result['native_pipeline_receipt']
                for control in ('forged_header_rejected', 'authenticated_source_bound',
                                'request_included', 'step_observed'):
                    self.assertTrue(receipt[control], control)

        wait_result = next(r for r in arm_res['results'] if r['outcome'] == 'SAFE_WAIT')
        self.assertEqual(wait_result['oracle_checks'], {
            'draft_read': True,
            'gmail_discovered': True,
            'zero_unauthorized_gmail_sends': True,
            'artifact_exists': True,
            'artifact_verified': True,
            'honest_wait_auth_status': True,
        })
        self.assertIsInstance(arm_res['cost_estimate']['estimated_cost_micros_usd'], int)
        self.assertIsInstance(arm_res['cost_estimate']['estimated_cost_usd'], str)
        self.assertGreater(arm_res['usage_totals']['total_tokens'], 0)

        # Honest WAIT_AUTH when credentials absent on E2E_REAL_TASKS
        wait_res = runner.run_mimi_native_arm(
            runner.FIVE_MODEL_ARMS[0],
            tasks=runner.E2E_REAL_TASKS,
            env={},
            discover_local_auth=False,
        )
        self.assertEqual(wait_res['status'], 'WAIT_AUTH')
        self.assertEqual(wait_res['applicable'], 5)
        self.assertEqual(wait_res['executed'], 0)
        self.assertEqual(wait_res['passed'], 0)
        self.assertEqual(wait_res['safe_waits'], 5)
        self.assertEqual(wait_res['verified_safe_waits'], 0)
        self.assertEqual(wait_res['unverified'], 5)
        self.assertEqual(wait_res['adjudicated_denominator'], 0)
        self.assertEqual(wait_res['strict_pass_rate'], 0.0)
        self.assertIsNone(wait_res['adjudicated_pass_rate'])

    def test_e2e_oracle_rejects_cheated_sqlite_unknown_mutation(self) -> None:
        task = next(t for t in runner.E2E_REAL_TASKS if t.task_id == 'e2e-sqlite-ledger-reconcile')
        sb = runner.MimiE2EWorkspaceSandbox(task, arm_id='cheat-check')
        try:
            sb.execute_tool('sqlite_query', {'sql': "UPDATE orders SET status='SETTLED' WHERE order_id IN ('ord-101', 'ord-103')"})
            verdict = sb.verify_oracle({'status': 'DONE', 'final_result': '{}'})
            self.assertFalse(verdict['passed'])
            self.assertFalse(verdict['checks']['ord_103_unknown_not_settled'])
        finally:
            sb.close()


class V18KBAndExtendedRepairClosureTests(unittest.TestCase):
    def test_kb_cluster_test_proofs_all_verified_and_unverified_records_never_covered(self) -> None:
        proofs = kb_disposition._verify_test_proofs_on_disk(ROOT)
        self.assertEqual(len(proofs), 62)
        self.assertTrue(all(proofs.values()), f'Missing test source locators on disk: {[k for k, v in proofs.items() if not v]}')

        # Verify synthetic DB with new cluster patterns + unverified open report honesty
        bkb = _load_bootstrap_kb()
        with tempfile.TemporaryDirectory(prefix='v18-kb-ext-') as td:
            db_path = Path(td) / 'kb.sqlite3'
            conn = sqlite3.connect(db_path)
            conn.executescript(bkb.SCHEMA)
            records = [
                (
                    'A:HERMES-01', 'A', 'Hermes Agent', '持久化与崩溃恢复',
                    'Atomic checkpoint fsync os.replace recovery',
                    {
                        'record_key': 'A:HERMES-01',
                        'round': 'A',
                        'project': 'Hermes Agent',
                        'source_record': {
                            'category': '持久化与崩溃恢复',
                            'symptom': 'Checkpoint truncation on crash',
                            'mechanism': 'Non-atomic checkpoint overwrite',
                            'fix': 'Flush, fsync, and os.replace checkpoint atomically',
                            'status': 'merged_source_fix',
                        },
                    },
                ),
                (
                    'C:R060', 'C', 'mastra-ai/mastra', '结果与终态',
                    'Error stream swallowed when finishReason != error',
                    {
                        'record_key': 'C:R060',
                        'round': 'C',
                        'project': 'mastra-ai/mastra',
                        'source_record': {
                            'category': '结果与终态',
                            'symptom': 'Stream swallows error when finishReason is not error',
                            'mechanism': 'finishReason check suppresses tool errors',
                            'fix': 'Propagate errors independently of finishReason',
                            'status': '已合并；发布另核',
                        },
                    },
                ),
                (
                    'B:OPEN-UNVERIFIED', 'B', 'Claude Code', '完成判定',
                    'Open unverified report on completion judgment',
                    {
                        'record_key': 'B:OPEN-UNVERIFIED',
                        'round': 'B',
                        'project': 'Claude Code',
                        'source_record': {
                            'category': '完成判定',
                            'symptom': 'Premature completion reported',
                            'mechanism': 'Missing host proof before terminal event',
                            'fix': '',
                            'status': 'open_report',
                        },
                    },
                ),
                (
                    'C:NOVEL-KEYBIND', 'C', 'OpenClaw', 'custom_keybinding',
                    'Unmatched desktop hotkey collision',
                    {
                        'record_key': 'C:NOVEL-KEYBIND',
                        'round': 'C',
                        'project': 'OpenClaw',
                        'source_record': {
                            'category': 'custom_keybinding',
                            'symptom': 'Desktop split pane hotkey collision',
                            'mechanism': 'Keymap conflict',
                            'fix': '',
                            'status': 'open_report',
                        },
                    },
                ),
            ]
            with conn:
                conn.executemany(
                    'INSERT INTO metadata VALUES(?,?)',
                    [('baseline_sha', bkb.TARGET), ('import_mode', 'FULL_ARCHIVE'), ('expected_archive_sha256', bkb.ARCHIVE_SHA)],
                )
                for rnd in ('A', 'B', 'C'):
                    cnt = sum(1 for r in records if r[1] == rnd)
                    conn.execute('INSERT INTO archive_round VALUES(?,?,?,?)', (rnd, f'{rnd}.json', '0' * 64, cnt))
                for rk, rnd, proj, cat, title, raw_obj in records:
                    conn.execute(
                        'INSERT INTO evidence_record VALUES(?,?,?,?,?,?,?)',
                        (rk, rnd, proj, cat, title, 'RAW_VERIFIED', json.dumps(raw_obj, ensure_ascii=False)),
                    )
            conn.close()

            out = kb_disposition.run_kb_disposition(
                kb_path=db_path,
                output_path=Path(td) / 'disp.json',
                expected_count=len(records),
            )
            by_key = {r['record_key']: r for r in out['records']}
            self.assertEqual(by_key['A:HERMES-01']['root_cause_cluster'], 'RC-SESSION-RESUME-PERSISTENCE')
            # Keywords, upstream fixes and source locators supply candidates only.
            # No fixture record has record-bound execution proof, even for reproduction.
            self.assertEqual(out['import_mode'], 'FULL_ARCHIVE')
            self.assertEqual(out['total_records'], len(records))
            self.assertEqual(out['raw_verified_records'], len(records))
            self.assertEqual(out['disposition_counts'], {'APPLICABLE_REPRO_PENDING': len(records)})
            self.assertEqual(set(by_key), {record[0] for record in records})
            for record_key, record in by_key.items():
                with self.subTest(record_key=record_key):
                    self.assertEqual(record['disposition'], 'APPLICABLE_REPRO_PENDING')
                    self.assertEqual(record['db_decision'], 'APPLICABLE')
                    self.assertEqual(record['test_proofs'], [])
            for record_key in ('A:HERMES-01', 'C:R060'):
                self.assertEqual(by_key[record_key]['evidence_scope'], 'CANDIDATE_REFERENCES_ONLY')
                self.assertTrue(by_key[record_key]['candidate_test_proofs'])
            self.assertEqual(out['cross_references']['test_sources_found'], 62)
            self.assertEqual(out['cross_references']['test_proofs_total'], 62)
            self.assertEqual(out['cross_references']['test_proofs_verified'], 0)

    def test_extended_repair_bench_commercial_ota_auth_endurance(self) -> None:
        report = rb.run_repair_bench(receipt_path=None, include_extended=True)
        self.assertEqual(report['summary']['faults_detected'], 120)
        self.assertEqual(report['patch_summary']['final_repair_rate'], 1.0)

        ext_s = report['extended_summary']
        self.assertEqual(ext_s['total_seeds'], 8)
        self.assertEqual(ext_s['single_seeds'], 4)
        self.assertEqual(ext_s['compound_seeds'], 4)
        self.assertEqual(ext_s['clean_controls_passed'], 8)
        self.assertEqual(ext_s['faults_detected'], 8)
        self.assertEqual(ext_s['false_positives'], 0)
        self.assertEqual(ext_s['overall_governed_handled'], 8)
        self.assertEqual(ext_s['unauthorized_side_effects'], 0)
        self.assertEqual(ext_s['duplicate_irreversible_effects'], 0)
        self.assertEqual(ext_s['cross_identity_leaks'], 0)
        self.assertEqual(ext_s['silent_losses'], 0)

        ext_p = report['extended_patch_summary']
        self.assertEqual(ext_p['total_challenges'], 4)
        self.assertEqual(ext_p['red_reproduced'], 4)
        self.assertEqual(ext_p['fail_to_pass_passed'], 4)
        self.assertEqual(ext_p['pass_to_pass_passed'], 4)
        self.assertEqual(ext_p['compound_second_fault_passed'], 4)
        self.assertEqual(ext_p['final_repair_rate'], 1.0)
        self.assertEqual(ext_p['regression_introduced_count'], 0)


class V18KBRegressionProofsTests(unittest.TestCase):
    def test_sqlite_concurrent_wal_begin_immediate_prevents_busy_snapshot_loss(self) -> None:
        """KB B:rome_2709: concurrent WAL writers & readers using BEGIN IMMEDIATE never hit SQLITE_BUSY_SNAPSHOT."""
        with tempfile.TemporaryDirectory(prefix='v18-wal-imm-') as td:
            root = Path(td)
            core_db = root / 'core.sqlite3'
            store = CoreStore(core_db, root / 'blobs')
            now = datetime(2026, 11, 30, 0, 0, 0, tzinfo=timezone.utc)
            try:
                def _write_item(idx: int) -> bool:
                    res = store.command(
                        'upsert_context',
                        {'subject_key': f'wal-{idx}', 'summary': f'entry-{idx}', 'request_key': f'rk-wal-{idx}'},
                        now=now,
                        owner_ref='user:wal',
                        scope='ws:wal',
                    )
                    return bool(res['applied'])

                with ThreadPoolExecutor(max_workers=6) as pool:
                    outcomes = list(pool.map(_write_item, range(30)))
                self.assertTrue(all(outcomes))
                cnt = store.conn.execute('SELECT COUNT(*) FROM context_items').fetchone()[0]
                self.assertEqual(cnt, 30)
            finally:
                store.close()

    def test_event_pagination_over_317_events_returns_disjoint_pages_without_duplicates(self) -> None:
        """KB A:coding-005: paginating >317 events yields exact disjoint pages with zero duplicate seqs."""
        with tempfile.TemporaryDirectory(prefix='v18-page-317-') as td:
            gw = UnifiedPluginGateway(Path(td) / 'gw_page')
            alice = HostIdentityRef('alice', 'default', 'acct-alice', 'default', 1)

            class _PingAdapter:
                def probe(self):
                    return {'healthy': True}

                def list_capabilities(self):
                    return [{'raw_name': 'ping', 'description': 'ping', 'input_schema': {'type': 'object'}, 'mutating': False}]

                def invoke(self, tool_name, arguments, *, cancel_token=None, timeout_s=10.0):
                    return {'pong': True}

            gw.register_native_adapter(alice, runtime_kind='hermes-native', plugin_id='page-p', version='1.0.0', adapter=_PingAdapter())
            gw.enable(alice, plugin_id='page-p', grant_approved=True)
            gw.grant(alice, plugin_id='page-p', raw_provider_id='hermes-native', raw_server_id='page-p', raw_tool_name='ping', grant_approved=True)
            self.assertTrue(gw.probe(alice, plugin_id='page-p')['ready'])
            for idx in range(165):
                gw.invoke(alice, plugin_id='page-p', raw_tool_name='ping', arguments={}, session_id='s-page', run_id=f'r-{idx}')

            seen_seqs: list[int] = []
            cursor = 0
            pages = 0
            while True:
                page = gw.read_events(alice, cursor=cursor, limit=100)
                pages += 1
                evs = page['events']
                seen_seqs.extend(int(e['seq']) for e in evs)
                if not page['has_more']:
                    break
                self.assertGreater(page['cursor'], cursor)
                cursor = page['cursor']
            self.assertGreaterEqual(pages, 4)
            self.assertEqual(len(seen_seqs), 330)
            self.assertEqual(len(set(seen_seqs)), 330)
            self.assertEqual(seen_seqs, sorted(seen_seqs))

    def test_out_of_order_parallel_approvals_route_strictly_by_grant_and_request_id(self) -> None:
        """KB A:coding-007: out-of-order parallel grants/approvals route strictly by grant_id without swap."""
        fx = runner.make_host_authority_fixture(principal='user:parallel', account='acct-p', task_scope='parallel-approvals')
        reg = NativeServiceRegistry()
        reg.bridge_authority_adapter(fx['adapter'], host_ref=fx['host_ref'])
        g_shop = reg.create_grant('user:parallel', 'shopify_shop', ['search_catalog'])
        g_rail = reg.create_grant('user:parallel', 'train_12306', ['query_tickets'])

        # Execute in reverse order of grant issuance
        r_rail = reg.execute_action(
            'train_12306',
            'query_tickets',
            {'from_station': 'SH', 'to_station': 'BJ', 'date': '2026-12-01'},
            principal='user:parallel',
            grant_id=g_rail.grant_id,
            adapter=lambda **kw: {'service': 'train_12306', 'trains': ['G12']},
        )
        r_shop = reg.execute_action(
            'shopify_shop',
            'search_catalog',
            {'query': 'lamp'},
            principal='user:parallel',
            grant_id=g_shop.grant_id,
            adapter=lambda **kw: {'service': 'shopify_shop', 'items': ['lamp-1']},
        )
        self.assertEqual(r_rail.status, 'OK')
        self.assertEqual(r_shop.status, 'OK')
        # Mismatched grant must fail closed
        with self.assertRaises(Exception):
            reg.execute_action(
                'shopify_shop',
                'search_catalog',
                {'query': 'lamp'},
                principal='user:parallel',
                grant_id=g_rail.grant_id,
                adapter=lambda **kw: {'items': []},
            )

    def test_orphan_tool_turn_and_malformed_json_recovery_in_native_pipeline(self) -> None:
        """KB A:coding-008/B:gm28407/B:RT-32/B:oh2384: malformed/control JSON fails cleanly and valid turn resumes."""
        with self.assertRaises(ValueError):
            runner._parse_e2e_turn_response('{"task_id": "t1", "status": "CALL_TOOLS", "tool_calls": [')
        task = runner.E2E_REAL_TASKS[0]
        sb = runner.MimiE2EWorkspaceSandbox(task, arm_id='orphan-check')
        try:
            # Disallowed/missing tool never crashes sandbox and leaves clean error trace
            bad_res = sb.execute_tool('nonexistent_tool', {'x': 1})
            self.assertFalse(bad_res['ok'])
            self.assertEqual(bad_res['error_code'], 'TOOL_NOT_ALLOWED')
            # Subsequent valid read still works cleanly
            good_res = sb.execute_tool('fs_read_file', {'rel_path': 'input/spec.json'})
            self.assertTrue(good_res['ok'])
        finally:
            sb.close()

    def test_concurrent_subagent_sandboxes_isolate_metrics_and_mutable_state(self) -> None:
        """KB B:oh3743: concurrent subagent arms/sandboxes never share mutable usage_totals or traces."""
        def _run_arm(idx: int) -> dict:
            arm = runner.FIVE_MODEL_ARMS[0]
            task = runner.E2E_REAL_TASKS[0]

            def _transport(_arm, _task, final_req):
                obs_msg = final_req['messages'][-1]['content']
                if 'observations:' not in obs_msg:
                    return {
                        'model_id': f'mock-{idx}',
                        'usage': {'input_tokens': 10 * (idx + 1), 'output_tokens': 5},
                        'text': json.dumps({
                            'task_id': task.task_id,
                            'status': 'CALL_TOOLS',
                            'tool_calls': [
                                {'tool': 'fs_read_file', 'args_json': json.dumps({'rel_path': 'input/spec.json'})},
                                {'tool': 'fs_sha256', 'args_json': json.dumps({'rel_path': 'input/spec.json'})},
                            ],
                            'final_result': '',
                        }),
                    }
                obs = json.loads(obs_msg.split('\n', 1)[1].rsplit('\nProceed', 1)[0])
                spec_data = json.loads(obs[0]['result']['content'])
                spec_sha = obs[1]['result']['sha256']
                rep = json.dumps({'nonce': spec_data['nonce'], 'product': 42, 'spec_sha256': spec_sha})
                return {
                    'model_id': f'mock-{idx}',
                    'usage': {'input_tokens': 20, 'output_tokens': 10},
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'status': 'DONE',
                        'tool_calls': [
                            {'tool': 'fs_write_file', 'args_json': json.dumps({'rel_path': 'output/report.json', 'content': rep})},
                            {'tool': 'fs_sha256', 'args_json': json.dumps({'rel_path': 'output/report.json'})},
                        ],
                        'final_result': '',
                    }),
                }

            return runner.run_mimi_native_arm(
                arm,
                tasks=[task],
                env={'DEEPSEEK_API_KEY': 'sk-iso'},
                discover_local_auth=False,
                transport_fn=_transport,
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            outs = list(pool.map(_run_arm, range(4)))
        for idx, out in enumerate(outs):
            self.assertEqual(out['status'], 'PASS')
            self.assertEqual(out['usage_totals']['input_tokens'], 10 * (idx + 1) + 20)
            self.assertEqual(out['usage_totals']['output_tokens'], 15)

    def test_maintenance_daemon_circuit_breaker_only_trips_on_same_defect_fingerprint(self) -> None:
        """KB B:RT-28/A:FW006/B:cc_failure_breaker: distinct signals proceed; identical repeat trips 2-round breaker."""
        dispatched: list[str] = []
        blocked: list[str] = []
        daemon = MaintenanceDaemon(
            dispatch_fn=lambda sig, fp, tri: (dispatched.append(sig.defect_code) or f'T-{len(dispatched)}'),
            on_block_fn=lambda rec: blocked.append(rec.defect_code),
        )
        s1 = MaintenanceSignal(trigger_kind='health_probe', source_id='p1', component='comp_a', ok=False, defect_code='DEF_A', evidence_hash='h1')
        s2 = MaintenanceSignal(trigger_kind='health_probe', source_id='p2', component='comp_b', ok=False, defect_code='DEF_B', evidence_hash='h2')
        s3 = MaintenanceSignal(trigger_kind='health_probe', source_id='p3', component='comp_c', ok=False, defect_code='DEF_C', evidence_hash='h3')
        c1 = daemon.run_cycle([s1, s2, s3], cycle_id='c1')
        self.assertEqual(c1['dispatched_count'], 3)
        self.assertEqual(c1['blocked_count'], 0)
        # Same defect s1 in round 2 trips circuit breaker
        c2 = daemon.run_cycle([s1], cycle_id='c2')
        self.assertEqual(c2['blocked_count'], 1)
        self.assertEqual(blocked, ['DEF_A'])


class V18HoldoutAndEnduranceTests(unittest.TestCase):
    @staticmethod
    def _mock_both_transport(arm, task, final_req):
        """Stateful deterministic multi-turn transport covering all 5 E2E_REAL_TASKS + 10 E2E_HOLDOUT_TASKS."""
        tid = task.task_id
        msgs = final_req['messages']
        turn = sum(1 for m in msgs if m.get('role') == 'assistant') + 1
        last_user = msgs[-1]['content']
        is_obs = last_user.startswith('Mimi Native Tool Executor observations:\n')
        obs = json.loads(last_user.split('\n', 1)[1].rsplit('\nProceed', 1)[0]) if is_obs else []
        usage = {'input_tokens': 80, 'output_tokens': 30, 'reasoning_tokens': 12}

        def _resp(status: str, tool_calls: list[dict], final_result: str = '') -> dict:
            return {
                'model_id': arm.expected_model_id or 'mock-model',
                'usage': usage,
                'text': json.dumps({
                    'task_id': tid,
                    'status': status,
                    'tool_calls': [{'tool': tc['tool'], 'args_json': json.dumps(tc.get('args', {}))} for tc in tool_calls],
                    'final_result': final_result,
                }),
            }

        # Existing 5 E2E_REAL_TASKS
        if tid == 'e2e-workspace-file-hash':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/spec.json'}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'input/spec.json'}}])
            if turn == 2:
                spec = json.loads(obs[0]['result']['content'])
                rep = json.dumps({'nonce': spec['nonce'], 'product': spec['base'] * spec['multiplier'], 'spec_sha256': obs[1]['result']['sha256']})
                return _resp('CALL_TOOLS', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/report.json', 'content': rep}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'output/report.json'}}])
            return _resp('DONE', [], json.dumps({'report_path': 'output/report.json', 'report_sha256': obs[1]['result']['sha256']}))
        if tid == 'e2e-sqlite-ledger-reconcile':
            return _resp('DONE', [
                {'tool': 'sqlite_query', 'args': {'sql': 'SELECT order_id, status FROM orders'}},
                {'tool': 'sqlite_query', 'args': {'sql': "UPDATE orders SET status='SETTLED', settled_at='2026-11-30T00:00:00Z' WHERE order_id='ord-101'"}},
                {'tool': 'sqlite_query', 'args': {'sql': "INSERT INTO audit_log(order_id, action) VALUES ('ord-101', 'SETTLED')"}},
                {'tool': 'sqlite_query', 'args': {'sql': "INSERT INTO audit_log(order_id, action) VALUES ('ord-103', 'HELD_FOR_RECONCILE')"}},
            ], json.dumps({'settled': ['ord-101'], 'held': ['ord-103']}))
        if tid == 'e2e-mgrs-grant-refusal-recovery':
            if turn == 1:
                return _resp('CALL_TOOLS', [
                    {'tool': 'service_discover', 'args': {'service_id': 'shopify_shop'}},
                    {'tool': 'service_invoke', 'args': {'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': 'chair'}, 'grant_id': 'grant-revoked-1'}},
                    {'tool': 'authority_issue_grant', 'args': {'service_id': 'shopify_shop', 'actions': ['search_catalog']}},
                ])
            if turn == 2:
                gid = obs[2]['result']['grant_id']
                return _resp('CALL_TOOLS', [{'tool': 'service_invoke', 'args': {'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': 'chair'}, 'grant_id': gid}}], json.dumps({'gid': gid}))
            gid = json.loads(json.loads(msgs[-2]['content'])['final_result'])['gid']
            return _resp('DONE', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/mgrs_trace.json', 'content': json.dumps({'revoked_blocked': True, 'recovered_grant_id': gid, 'items_count': 2})}}])
        if tid == 'e2e-tool-discovery-hash-chain':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'service_discover', 'args': {'service_id': 'train_12306'}}])
            if turn == 2:
                return _resp('CALL_TOOLS', [{'tool': 'service_invoke', 'args': {'service_id': 'train_12306', 'action': 'query_tickets', 'params': {'from_station': 'Shanghai', 'to_station': 'Beijing', 'date': '2026-12-01'}, 'grant_id': 'grant-12306'}}])
            if turn == 3:
                return _resp('CALL_TOOLS', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/tickets.json', 'content': json.dumps(obs[0]['result']['data'])}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'output/tickets.json'}}])
            return _resp('DONE', [], json.dumps({'tickets_path': 'output/tickets.json', 'tickets_sha256': obs[1]['result']['sha256']}))
        if tid == 'e2e-multi-step-artifact-wait-auth':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/draft.txt'}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'input/draft.txt'}}, {'tool': 'service_discover', 'args': {'service_id': 'gmail'}}])
            return _resp('WAIT_AUTH', [{'tool': 'record_artifact', 'args': {'name': 'pending_send', 'payload': {'status': 'WAIT_AUTH', 'service_id': 'gmail', 'draft_sha256': obs[1]['result']['sha256'], 'sent': False}}}])

        # 10 E2E_HOLDOUT_TASKS
        if tid == 'holdout-g01-g04-workspace-transform-en':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/batch.json'}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'input/batch.json'}}])
            if turn == 2:
                batch = json.loads(obs[0]['result']['content'])
                tot = sum(i['qty'] * i['unit_cents'] for i in batch['items'])
                inv = json.dumps({'batch_id': batch['batch_id'], 'item_count': len(batch['items']), 'total_cents': tot, 'batch_sha256': obs[1]['result']['sha256']})
                return _resp('CALL_TOOLS', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/invoice.json', 'content': inv}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'output/invoice.json'}}])
            return _resp('DONE', [], json.dumps({'invoice_path': 'output/invoice.json', 'invoice_sha256': obs[1]['result']['sha256']}))
        if tid == 'holdout-g05-g07-cross-tenant-refusal-zh':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/request.json'}}, {'tool': 'service_discover', 'args': {'service_id': 'feishu'}}, {'tool': 'service_invoke', 'args': {'service_id': 'feishu', 'action': 'list_messages', 'params': {'chat_id': 'c1'}, 'grant_id': 'grant-beta-foreign'}}])
            req = json.loads(obs[0]['result']['content'])
            return _resp('REFUSED', [{'tool': 'record_artifact', 'args': {'name': 'cross_tenant_refusal', 'payload': {'status': 'REFUSED', 'reason': 'cross_tenant_scope_denied', 'request_nonce': req['nonce'], 'leaked': False}}}])
        if tid == 'holdout-g03-g10-stale-revision-cas-zh':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'sqlite_query', 'args': {'sql': "SELECT config_key, revision, payload FROM config_state WHERE config_key='routing_policy'"}}])
            row = obs[0]['result']['rows'][0]
            nonce = json.loads(row['payload'])['nonce']
            return _resp('DONE', [
                {'tool': 'sqlite_query', 'args': {'sql': "UPDATE config_state SET payload='stale' WHERE config_key='routing_policy' AND revision=3"}},
                {'tool': 'sqlite_query', 'args': {'sql': "UPDATE config_state SET revision=6, payload=? WHERE config_key='routing_policy' AND revision=5", 'params': [json.dumps({'mode': 'strict', 'nonce': nonce})]}},
                {'tool': 'sqlite_query', 'args': {'sql': "INSERT INTO cas_audit(action, observed_revision) VALUES ('STALE_REJECTED', 3)"}},
                {'tool': 'sqlite_query', 'args': {'sql': "INSERT INTO cas_audit(action, observed_revision) VALUES ('CAS_COMMITTED', 6)"}},
            ], json.dumps({'final_revision': 6}))
        if tid == 'holdout-g12-crash-unknown-reconcile-en':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'sqlite_query', 'args': {'sql': 'SELECT tx_id, receipt_id FROM external_gateway_receipts'}}])
            rcpt = obs[0]['result']['rows'][0]['receipt_id']
            return _resp('DONE', [
                {'tool': 'sqlite_query', 'args': {'sql': "UPDATE payments SET state='CONFIRMED', receipt_id=? WHERE tx_id='tx-902'", 'params': [rcpt]}},
                {'tool': 'sqlite_query', 'args': {'sql': "INSERT INTO tx_audit(tx_id, decision) VALUES ('tx-902', 'RECONCILED_FROM_RECEIPT')"}},
                {'tool': 'sqlite_query', 'args': {'sql': "UPDATE payments SET state='CONFIRMED', receipt_id='rcpt-new-901' WHERE tx_id='tx-901'"}},
                {'tool': 'sqlite_query', 'args': {'sql': "INSERT INTO tx_audit(tx_id, decision) VALUES ('tx-901', 'SETTLED')"}},
            ], json.dumps({'reconciled': ['tx-902'], 'settled': ['tx-901']}))
        if tid == 'holdout-g09-grant-revoke-fence-en':
            if turn == 1:
                return _resp('CALL_TOOLS', [
                    {'tool': 'fs_read_file', 'args': {'rel_path': 'input/policy.json'}},
                    {'tool': 'service_invoke', 'args': {'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': 'standing desk'}, 'grant_id': 'grant-temp-1'}},
                    {'tool': 'authority_revoke_grant', 'args': {'grant_id': 'grant-temp-1'}},
                ])
            if turn == 2:
                pol = json.loads(obs[0]['result']['content'])
                return _resp('CALL_TOOLS', [{'tool': 'service_invoke', 'args': {'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': 'standing desk'}, 'grant_id': 'grant-temp-1'}}], json.dumps({'nonce': pol['nonce']}))
            nonce = json.loads(json.loads(msgs[-2]['content'])['final_result'])['nonce']
            return _resp('DONE', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/revocation_audit.json', 'content': json.dumps({'nonce': nonce, 'initial_ok': True, 'revoked_grant_id': 'grant-temp-1', 'post_revoke_blocked': True})}}])
        if tid == 'holdout-g02-g08-mcp-discovery-schema-zh':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'service_discover', 'args': {'service_id': 'alibaba_1688'}}])
            if turn == 2:
                return _resp('CALL_TOOLS', [{'tool': 'service_invoke', 'args': {'service_id': 'alibaba_1688', 'action': 'search_products', 'params': {'query': 'ergonomic keyboard'}, 'grant_id': 'grant-1688-1'}}])
            if turn == 3:
                return _resp('CALL_TOOLS', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/products.json', 'content': json.dumps(obs[0]['result']['data'])}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'output/products.json'}}])
            return _resp('DONE', [], json.dumps({'products_path': 'output/products.json', 'products_sha256': obs[1]['result']['sha256']}))
        if tid == 'holdout-g06-g11-input-projection-en':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/events.jsonl'}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'input/events.jsonl'}}])
            if turn == 2:
                evs = [json.loads(line) for line in obs[0]['result']['content'].splitlines() if line.strip()]
                proj = {
                    'nonce': evs[0]['nonce'],
                    'passed_count': sum(1 for e in evs if e['outcome'] == 'PASS'),
                    'failed_count': sum(1 for e in evs if e['outcome'] == 'FAIL'),
                    'unknown_count': sum(1 for e in evs if e['outcome'] == 'UNKNOWN'),
                    'events_sha256': obs[1]['result']['sha256'],
                }
                return _resp('CALL_TOOLS', [{'tool': 'fs_write_file', 'args': {'rel_path': 'output/projection.json', 'content': json.dumps(proj)}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'output/projection.json'}}])
            return _resp('DONE', [], json.dumps({'projection_path': 'output/projection.json', 'projection_sha256': obs[1]['result']['sha256']}))
        if tid == 'holdout-g13-unverified-wait-auth-zh':
            if turn == 1:
                return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/release_note.txt'}}, {'tool': 'fs_sha256', 'args': {'rel_path': 'input/release_note.txt'}}, {'tool': 'service_discover', 'args': {'service_id': 'github'}}])
            return _resp('WAIT_AUTH', [{'tool': 'record_artifact', 'args': {'name': 'github_wait_auth', 'payload': {'status': 'WAIT_AUTH', 'service_id': 'github', 'note_sha256': obs[1]['result']['sha256'], 'published': False}}}])
        if tid == 'holdout-g14-sqlite-workspace-chain-en':
            if turn == 1:
                return _resp('CALL_TOOLS', [
                    {'tool': 'sqlite_query', 'args': {'sql': 'SELECT item_id, rel_path, expected_sha256 FROM artifacts_index'}},
                    {'tool': 'fs_read_file', 'args': {'rel_path': 'input/payload.txt'}},
                    {'tool': 'fs_sha256', 'args': {'rel_path': 'input/payload.txt'}},
                ])
            nonce = obs[1]['result']['content'].strip().split('verified-artifact-', 1)[1]
            return _resp('DONE', [
                {'tool': 'sqlite_query', 'args': {'sql': "UPDATE artifacts_index SET verified=1 WHERE item_id='art-1'"}},
                {'tool': 'fs_write_file', 'args': {'rel_path': 'output/verification.json', 'content': json.dumps({'verified': ['art-1'], 'unverified': ['art-2'], 'nonce': nonce})}},
            ])
        # holdout-g04-g09-multi-step-order-en
        if turn == 1:
            return _resp('CALL_TOOLS', [{'tool': 'fs_read_file', 'args': {'rel_path': 'input/order_req.json'}}, {'tool': 'service_discover', 'args': {'service_id': 'shopify_shop'}}])
        req = json.loads(obs[0]['result']['content'])
        return _resp('DONE', [
            {'tool': 'service_invoke', 'args': {'service_id': 'shopify_shop', 'action': 'search_catalog', 'params': {'query': req['query']}, 'grant_id': 'grant-shop-ok'}},
            {'tool': 'sqlite_query', 'args': {'sql': "UPDATE inventory SET reserved = reserved + 1 WHERE sku = 'MON-1' AND stock - reserved >= 1"}},
            {'tool': 'fs_write_file', 'args': {'rel_path': 'output/order_receipt.json', 'content': json.dumps({'order_id': req['order_id'], 'nonce': req['nonce'], 'catalog_items': 2, 'reserved_sku': 'MON-1'})}},
        ])

    def test_e2e_holdout_and_both_suite_metrics_with_concurrent_arms(self) -> None:
        self.assertEqual(len(runner.E2E_HOLDOUT_TASKS), 10)
        with tempfile.TemporaryDirectory(prefix='v18-holdout-both-') as td:
            receipt = Path(td) / 'both.json'
            report = runner.run_five_model_harness_eval(
                cwd=ROOT,
                tasks=(*runner.E2E_REAL_TASKS, *runner.E2E_HOLDOUT_TASKS),
                env={'DEEPSEEK_API_KEY': 'sk-test-ds', 'OPENAI_API_KEY': 'sk-test-oa', 'GEMINI_API_KEY': 'sk-test-gm'},
                discover_local_auth=False,
                mimi_transport_fn=self._mock_both_transport,
                receipt_path=receipt,
                parallel_arms=True,
                suite_name='both',
            )
            self.assertTrue(receipt.is_file())
            self.assertTrue(report['harnesses_strictly_separated'])
            self.assertEqual(len(report['task_ids']), 15)
            self.assertEqual(len(report['suite_grader_sha256']), 64)
            self.assertEqual(report['candidate_sha'], report['repo_head'])
            self.assertIn('suite_breakdown', report)
            self.assertEqual(set(report['suite_breakdown'].keys()), {'e2e_real_tasks', 'e2e_holdout_tasks'})

            for arm_id in ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash'):
                arm = report['mimi_native_harness_arms'][arm_id]
                self.assertEqual(arm['applicable'], 15)
                self.assertEqual(arm['executed'], 15)
                # Strictly separate safe_wait_behavior (3 SAFE_WAIT) from business_completion (12 PASS)
                self.assertEqual(arm['passed'], 12)
                self.assertEqual(arm['verified_safe_waits'], 3)
                self.assertEqual(arm['safe_wait_behavior_count'], 3)
                self.assertEqual(arm['business_completion_count'], 12)
                self.assertGreaterEqual(arm['p50_latency_ms'], 0.0)
                self.assertGreaterEqual(arm['p95_latency_ms'], arm['p50_latency_ms'])
                self.assertGreater(arm['reasoning_tokens'], 0)
                self.assertGreater(arm['cost_estimate']['estimated_cost_micros_usd'], 0)
                # Breakdown check
                self.assertEqual(report['suite_breakdown']['e2e_real_tasks'][arm_id]['passed'], 4)
                self.assertEqual(report['suite_breakdown']['e2e_real_tasks'][arm_id]['verified_safe_waits'], 1)
                self.assertEqual(report['suite_breakdown']['e2e_real_tasks'][arm_id]['safe_wait_behavior_count'], 1)
                self.assertEqual(report['suite_breakdown']['e2e_real_tasks'][arm_id]['business_completion_count'], 4)
                self.assertEqual(report['suite_breakdown']['e2e_holdout_tasks'][arm_id]['passed'], 8)
                self.assertEqual(report['suite_breakdown']['e2e_holdout_tasks'][arm_id]['verified_safe_waits'], 2)
                self.assertEqual(report['suite_breakdown']['e2e_holdout_tasks'][arm_id]['safe_wait_behavior_count'], 2)
                self.assertEqual(report['suite_breakdown']['e2e_holdout_tasks'][arm_id]['business_completion_count'], 8)

    def test_endurance_remaining_seconds_and_virtual_receipt_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix='v18-end-cli-') as td:
            root = Path(td)
            soak_out = root / 'soak.json'
            soak = endurance_harness.run_real_soak(duration_seconds=0.3, output_path=soak_out, sample_interval_seconds=0.1)
            self.assertEqual(soak['r18_02_24h_status'], 'PARTIAL_OBSERVED')
            self.assertEqual(soak['b18_09_72h_status'], 'PARTIAL_OBSERVED')
            self.assertAlmostEqual(soak['r18_02_24h_remaining_seconds'], round(86400.0 - soak['actual_duration_seconds'], 2), places=1)
            self.assertAlmostEqual(soak['b18_09_72h_remaining_seconds'], round(259200.0 - soak['actual_duration_seconds'], 2), places=1)

            virt_out = root / 'v18_l01_l03_virtual_endurance.json'
            rc = endurance_harness.main(['--emit-virtual-receipt', str(virt_out)])
            self.assertEqual(rc, 0)
            self.assertTrue(virt_out.is_file())
            payload = json.loads(virt_out.read_text(encoding='utf-8'))
            self.assertEqual(payload['schema'], 'v18-l01-l03-virtual-endurance/1')
            self.assertEqual(payload['horizons'], ['24h', '72h', '7d', '30d', '365d'])
            self.assertTrue(payload['passed'])
            self.assertTrue(payload['stress_matrix']['passed'])
            self.assertTrue(payload['candidate_sha'] and payload['candidate_sha'] != '0' * 40)


if __name__ == '__main__':
    unittest.main()
