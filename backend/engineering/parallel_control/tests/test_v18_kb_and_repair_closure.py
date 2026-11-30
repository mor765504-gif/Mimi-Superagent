"""V18 Closure Tests for E2E Real Tasks, KB-771 Cluster Disposition, and Extended RepairBench."""
from __future__ import annotations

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

from deploy.mimi_cli import kb_disposition  # noqa: E402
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
        self.assertEqual(len(proofs), 49)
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
            self.assertEqual(out['cross_references']['test_sources_found'], 49)
            self.assertEqual(out['cross_references']['test_proofs_total'], 49)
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


if __name__ == '__main__':
    unittest.main()
