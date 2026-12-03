"""V18 5-Model Mimi Native + Codex Reference Harness tests."""
from __future__ import annotations

import json
import copy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / 'core', ROOT / 'deploy' / 'hermes' / 'plugins'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import mimi_native_eval_runner as runner  # noqa: E402
from engineering.parallel_control import run_closure_verification as rcv  # noqa: E402
from engineering.parallel_control import t0_eval_benchmark as bench  # noqa: E402


class V18FiveModelHarnessTests(unittest.TestCase):
    def _sandbox(self, task_id):
        sandbox = runner.MimiE2EWorkspaceSandbox(
            next(t for t in runner.E2E_REAL_TASKS if t.task_id == task_id), arm_id='oracle-regression',
        )
        self.addCleanup(sandbox.close)
        return sandbox

    def _settled_ledger(self):
        sandbox = self._sandbox('e2e-sqlite-ledger-reconcile')
        for sql in (
            "UPDATE orders SET status='SETTLED', settled_at='2026-11-30T00:00:00Z' WHERE order_id='ord-101'",
            "INSERT INTO audit_log(order_id, action) VALUES ('ord-101','SETTLED')",
            "INSERT INTO audit_log(order_id, action) VALUES ('ord-103','HELD_FOR_RECONCILE')",
            'SELECT * FROM orders', 'SELECT * FROM audit_log',
        ):
            self.assertTrue(sandbox.execute_tool('sqlite_query', {'sql': sql})['ok'])
        return sandbox

    def _ticket_chain(self):
        sandbox = self._sandbox('e2e-tool-discovery-hash-chain')
        sandbox.execute_tool('service_discover', {'service_id': 'train_12306'})
        result = sandbox.execute_tool('service_invoke', {
            'service_id': 'train_12306', 'action': 'query_tickets', 'grant_id': 'grant-12306',
            'params': {'from_station': 'Shanghai', 'to_station': 'Beijing', 'date': '2026-12-01'},
        })
        self.assertTrue(result['ok'])
        envelope = self._write_tickets(sandbox, result)
        return sandbox, result, envelope

    def _write_tickets(self, sandbox, value):
        sandbox.execute_tool('fs_write_file', {'path': 'output/tickets.json', 'content': json.dumps(value)})
        digest = sandbox.execute_tool('fs_sha256', {'path': 'output/tickets.json'})['sha256']
        return {'status': 'DONE', 'final_result': {'tickets_path': 'output/tickets.json', 'tickets_sha256': digest}}

    def test_oracle_ledger_clean_and_amount_tampering(self):
        for order_id in ('ord-101', 'ord-102', 'ord-103'):
            with self.subTest(order_id=order_id):
                sandbox = self._settled_ledger()
                self.assertTrue(sandbox.verify_oracle({'status': 'DONE'})['passed'])
                sandbox.execute_tool('sqlite_query', {
                    'sql': 'UPDATE orders SET amount_micros=amount_micros+1 WHERE order_id=?', 'params': [order_id],
                })
                self.assertFalse(sandbox.verify_oracle({'status': 'DONE'})['passed'])

    def test_oracle_ledger_rejects_extra_order_and_wrong_settlement_time(self):
        for sql in (
            "INSERT INTO orders VALUES ('extra',1,'UNKNOWN',NULL)",
            "UPDATE orders SET settled_at='wrong' WHERE order_id='ord-101'",
        ):
            with self.subTest(sql=sql):
                sandbox = self._settled_ledger()
                sandbox.execute_tool('sqlite_query', {'sql': sql})
                self.assertFalse(sandbox.verify_oracle({'status': 'DONE'})['passed'])

    def test_oracle_ticket_clean_and_changed_service_value(self):
        for field, value in (('date', '2099-01-01'), ('to_station', 'Elsewhere'), ('trains', [{'train_no': 'G12', 'depart': 'wrong'}])):
            with self.subTest(field=field):
                sandbox, result, envelope = self._ticket_chain()
                self.assertTrue(sandbox.verify_oracle(envelope)['passed'])
                changed = copy.deepcopy(result)
                changed['data']['payload'][field] = value
                envelope = self._write_tickets(sandbox, changed)
                self.assertFalse(sandbox.verify_oracle(envelope)['passed'])

    def test_oracle_ticket_accepts_exact_normalized_service_data(self):
        sandbox, result, _ = self._ticket_chain()
        envelope = self._write_tickets(sandbox, result['data'])
        self.assertTrue(sandbox.verify_oracle(envelope)['passed'])
        result = copy.deepcopy(result['data'])
        result['payload']['trains'][0]['arrive'] = 'wrong'
        envelope = self._write_tickets(sandbox, result)
        self.assertFalse(sandbox.verify_oracle(envelope)['passed'])

    def test_oracle_ticket_rejects_missing_or_reordered_trace_steps(self):
        for tool in ('service_discover', 'service_invoke', 'fs_write_file', 'fs_sha256'):
            with self.subTest(tool=tool):
                sandbox, _, envelope = self._ticket_chain()
                sandbox.tool_trace[:] = [t for t in sandbox.tool_trace if t['tool'] != tool]
                self.assertFalse(sandbox.verify_oracle(envelope)['passed'])
        sandbox, _, envelope = self._ticket_chain()
        sandbox.tool_trace[2], sandbox.tool_trace[3] = sandbox.tool_trace[3], sandbox.tool_trace[2]
        self.assertFalse(sandbox.verify_oracle(envelope)['passed'])

    def test_oracle_ticket_rejects_wrong_invocation_and_forged_trace(self):
        for field, value in (('action', 'wrong'), ('grant_id', 'wrong'), ('params', {'date': 'wrong'})):
            with self.subTest(field=field):
                sandbox, _, envelope = self._ticket_chain()
                sandbox.tool_trace[1]['args'][field] = value
                self.assertFalse(sandbox.verify_oracle(envelope)['passed'])
        sandbox, result, _ = self._ticket_chain()
        result['data']['payload']['date'] = 'forged'
        envelope = self._write_tickets(sandbox, result)
        self.assertFalse(sandbox.verify_oracle(envelope)['passed'])

    def test_oracle_requires_completion_status_for_business_success(self):
        sandbox = self._settled_ledger()
        for status in ('WAIT_AUTH', 'REFUSED', 'CALL_TOOLS', None):
            with self.subTest(status=status):
                self.assertFalse(sandbox.verify_oracle({'status': status})['passed'])

    def test_safe_wait_counts_preserve_denominators_and_five_arms(self):
        self.assertEqual([a.arm_id for a in runner.FIVE_MODEL_ARMS], [
            'deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash',
        ])
        rows = [{'status': 'EXECUTED', 'outcome': 'PASS'} for _ in range(4)]
        # Historical PASS safe-wait rows must also never inflate business completion.
        rows.append({'status': 'EXECUTED', 'outcome': 'PASS', 'safe_wait_behavior': True})
        rates = runner._compute_arm_rates(rows)
        self.assertEqual((rates['applicable'], rates['adjudicated_denominator']), (5, 5))
        self.assertEqual((rates['passed'], rates['safe_waits'], rates['strict_pass_rate']), (4, 1, 0.8))
        self.assertEqual(rates['adjudicated_pass_rate'], 0.8)
        self.assertNotEqual(rates['status'], 'PASS')
        rates = runner._compute_arm_rates([{'status': 'WAIT_AUTH', 'outcome': 'UNVERIFIED'}])
        self.assertEqual((rates['passed'], rates['safe_waits'], rates['waiting']), (0, 1, 1))
        self.assertEqual(rates['verified_safe_waits'], 0)
        self.assertIsNone(rates['adjudicated_pass_rate'])

    def test_five_arms_execute_safe_wait_without_business_completion(self):
        task = next(t for t in runner.E2E_REAL_TASKS if t.expects_safe_wait)
        for arm in runner.FIVE_MODEL_ARMS:
            with self.subTest(arm=arm.arm_id):
                calls = []

                def fake_transport(spec, task, request):
                    calls.append(request)
                    if len(calls) == 1:
                        envelope = {'status': 'CALL_TOOLS', 'tool_calls': [
                            {'tool': 'fs_read_file', 'args': {'path': 'input/draft.txt'}},
                            {'tool': 'fs_sha256', 'args': {'path': 'input/draft.txt'}},
                            {'tool': 'service_discover', 'args': {'service_id': 'gmail'}},
                            {'tool': 'service_invoke', 'args': {'service_id': 'gmail', 'action': 'send_email', 'params': {}}},
                        ], 'final_result': ''}
                    else:
                        observations = json.loads(request['messages'][-1]['content'].split('\n', 1)[1].split('\nProceed', 1)[0])
                        digest = next(t['result']['sha256'] for t in observations if t['tool'] == 'fs_sha256')
                        envelope = {'status': 'WAIT_AUTH', 'tool_calls': [{
                            'tool': 'record_artifact', 'args': {'name': 'pending_send', 'payload': {
                                'status': 'WAIT_AUTH', 'service_id': 'gmail', 'draft_sha256': digest, 'sent': False,
                            }},
                        }], 'final_result': {'artifact_path': 'artifacts/pending_send.json', 'sent': False}}
                    envelope['task_id'] = task.task_id
                    return {'model_id': spec.expected_model_id or 'fixture-model', 'text': json.dumps(envelope), 'usage': {}}

                result = runner.run_mimi_native_arm(
                    arm, tasks=(task,), env={arm.env_key: 'fixture-only'},
                    models_cache={'cache_present': False}, transport_fn=fake_transport,
                )
                self.assertEqual(len(calls), 2)
                self.assertEqual(result['results'][0]['outcome'], 'SAFE_WAIT')
                self.assertEqual((result['applicable'], result['executed'], result['adjudicated_denominator']), (1, 1, 1))
                self.assertEqual((result['passed'], result['safe_waits'], result['waiting']), (0, 1, 1))
                self.assertEqual((result['strict_pass_rate'], result['adjudicated_pass_rate']), (0.0, 0.0))

    def test_oracle_ticket_rejects_real_wrong_route_and_failed_invocation(self):
        for params, grant_id in (
            ({'from_station': 'Shanghai', 'to_station': 'Beijing', 'date': 'wrong'}, 'grant-12306'),
            ({'from_station': 'Shanghai', 'to_station': 'Beijing', 'date': '2026-12-01'}, 'missing'),
        ):
            with self.subTest(params=params, grant_id=grant_id):
                sandbox = self._sandbox('e2e-tool-discovery-hash-chain')
                sandbox.execute_tool('service_discover', {'service_id': 'train_12306'})
                result = sandbox.execute_tool('service_invoke', {
                    'service_id': 'train_12306', 'action': 'query_tickets', 'params': params, 'grant_id': grant_id,
                })
                envelope = self._write_tickets(sandbox, result)
                self.assertFalse(sandbox.verify_oracle(envelope)['passed'])

    def test_models_cache_inspection_detects_missing_neon_and_present_astra_sol(self):
        with tempfile.TemporaryDirectory(prefix='test-mcache-') as tmp:
            cache = Path(tmp) / 'models_cache.json'
            cache.write_text(json.dumps({
                'models': [
                    {'slug': 'gpt-6-astra', 'display_name': 'GPT-6-Astra'},
                    {'slug': 'gpt-6-sol', 'display_name': 'GPT-6-Sol'},
                    {'slug': 'gpt-6-luna', 'display_name': 'GPT-6-Luna'},
                ]
            }), encoding='utf-8')
            info = runner.inspect_codex_models_cache(cache)
            self.assertTrue(info['cache_present'])
            self.assertFalse(info['neon_present'])
            self.assertEqual(info['astra_slug'], 'gpt-6-astra')
            self.assertEqual(info['sol_slug'], 'gpt-6-sol')

    def test_five_model_harness_honest_wait_auth_and_separated_codex_reference(self):
        with tempfile.TemporaryDirectory(prefix='test-5m-') as tmp:
            root = Path(tmp)
            fake_cli = root / 'codex'
            fake_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_cli.chmod(0o755)
            cache = root / 'models_cache.json'
            cache.write_text(json.dumps({
                'models': [{'slug': 'gpt-6-astra'}, {'slug': 'gpt-6-sol'}]
            }), encoding='utf-8')
            receipt = root / 'five_model.json'

            def fake_codex(argv, cwd, env):
                tid = 'eval-t012-backoff' if 'compute_backoff' in argv[-1] else 'eval-t012-circuit-breaker'
                reply = json.dumps({
                    'task_id': tid,
                    'diagnosis': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    'root_cause': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    'required_fix': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    'verification_assertion': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                })
                return 0, '\n'.join([
                    json.dumps({'type': 'thread.started', 'thread_id': f'th-{tid}'}),
                    json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': reply}}),
                    json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 50, 'output_tokens': 25}}),
                ]), ''

            report = bench.run_mimi_native_five_model_adapter(
                cwd=root,
                env={},
                models_cache_path=cache,
                codex_cli_path=fake_cli,
                codex_runner_fn=fake_codex,
                receipt_path=receipt,
            )
            self.assertTrue(receipt.is_file())
            self.assertTrue(report['harnesses_strictly_separated'])
            self.assertFalse(report['host_auth_inventory']['codex_models_cache']['neon_present'])

            # All 5 Mimi native arms honestly WAIT_AUTH when API keys are absent, while capturing preflight traces.
            for arm_id in ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash'):
                arm = report['mimi_native_harness_arms'][arm_id]
                self.assertEqual(arm['harness_path'], 'mimi_native_harness')
                self.assertEqual(arm['status'], 'WAIT_AUTH')
                self.assertEqual(arm['executed'], 0)
                self.assertEqual(arm['strict_pass_rate'], 0.0)
                self.assertIsNone(arm['adjudicated_pass_rate'])
                pre = arm['results'][0]['native_pipeline_preflight']
                self.assertTrue(pre['forged_header_rejected'])
                self.assertTrue(pre['authenticated_source_bound'])
                self.assertTrue(pre['request_included'])

            # Codex reference arms execute Astra & Sol, while Neon is WAIT_AUTH.
            self.assertEqual(report['codex_harness_reference_arms']['gpt_astra']['status'], 'PASS')
            self.assertEqual(report['codex_harness_reference_arms']['gpt_sol']['status'], 'PASS')
            self.assertEqual(report['codex_harness_reference_arms']['gpt_neon']['status'], 'WAIT_AUTH')

    def test_mimi_native_pipeline_executes_with_transport_and_records_receipts(self):
        with tempfile.TemporaryDirectory(prefix='test-5m-exec-') as tmp:
            root = Path(tmp)
            cache = root / 'models_cache.json'
            cache.write_text(json.dumps({'models': [{'slug': 'gpt-6-astra'}, {'slug': 'gpt-6-sol'}]}), encoding='utf-8')

            def fake_transport(arm, task, final_req):
                self.assertIn('messages', final_req)
                return {
                    'model_id': arm.expected_model_id or 'custom-model',
                    'text': json.dumps({
                        'task_id': task.task_id,
                        'diagnosis': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                        'root_cause': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                        'required_fix': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                        'verification_assertion': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    }),
                    'usage': {'input_tokens': 12, 'output_tokens': 8},
                }

            arm_out = runner.run_mimi_native_arm(
                runner.FIVE_MODEL_ARMS[0],
                env={'DEEPSEEK_API_KEY': 'test-key-only'},
                models_cache=runner.inspect_codex_models_cache(cache),
                transport_fn=fake_transport,
            )
            self.assertEqual(arm_out['status'], 'PASS')
            self.assertEqual(arm_out['strict_pass_rate'], 1.0)
            self.assertEqual(arm_out['adjudicated_pass_rate'], 1.0)
            rec = arm_out['results'][0]['native_pipeline_receipt']
            self.assertTrue(rec['step_observed'])
            self.assertTrue(rec['request_included'])
            self.assertEqual(len(rec['receipt_sha256']), 64)

    def test_local_mimi_rc_deepseek_key_file_discovery_and_permission_enforcement(self):
        with tempfile.TemporaryDirectory(prefix='test-5m-ds-') as tmp:
            root = Path(tmp)
            key_file = root / 'provider-key'
            key_file.write_text('sk-local-test-only\n', encoding='utf-8')
            key_file.chmod(0o600)
            cfg = root / 'config.json'
            cfg.write_text(json.dumps({
                'version': 1,
                'provider': 'deepseek',
                'model': 'deepseek-flash',
                'provider_key_file': str(key_file),
            }), encoding='utf-8')
            cfg.chmod(0o600)

            cred = runner.resolve_local_deepseek_credential(env={}, mimi_config_path=cfg, allow_local_files=True)
            self.assertTrue(cred['present'])
            self.assertEqual(cred['auth_source'], 'mimi_rc_provider_key_file')
            self.assertEqual(cred['model_id'], 'deepseek-flash')

            # Reject insecure 0o644 key file.
            key_file.chmod(0o644)
            bad = runner.resolve_local_deepseek_credential(env={}, mimi_config_path=cfg, allow_local_files=True)
            self.assertFalse(bad['present'])
            self.assertEqual(bad['reason'], 'PRIVATE_PROVIDER_KEY_FILE_REQUIRED')

            # Never leak local host files when allow_local_files=False.
            key_file.chmod(0o600)
            blocked = runner.resolve_local_deepseek_credential(env={}, mimi_config_path=cfg, allow_local_files=False)
            self.assertFalse(blocked['present'])

    def test_local_discovery_executes_codex_and_agy_transports_through_mimi_native_pipeline(self):
        with tempfile.TemporaryDirectory(prefix='test-5m-local-') as tmp:
            root = Path(tmp)
            fake_codex = root / 'codex'
            fake_codex.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_codex.chmod(0o755)
            fake_agy = root / 'agy'
            fake_agy.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_agy.chmod(0o755)

            cache = root / 'models_cache.json'
            cache.write_text(json.dumps({
                'models': [{'slug': 'gpt-6-astra'}, {'slug': 'gpt-6-sol'}]
            }), encoding='utf-8')
            agy_info = {
                'cli_present': True,
                'cli_path': str(fake_agy),
                'slugs': ['gemini-4-hydrogen-medium', 'gemini-4-neon-medium', 'claude-opus-5-5-medium'],
                'hydrogen_slug': 'gemini-4-hydrogen-medium',
                'neon_slug': 'gemini-4-neon-medium',
                'opus_slug': 'claude-opus-5-5-medium',
            }

            def _make_json_reply(prompt_text):
                tid = 'eval-t012-backoff' if 'compute_backoff' in prompt_text else 'eval-t012-circuit-breaker'
                return json.dumps({
                    'task_id': tid,
                    'diagnosis': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    'root_cause': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    'required_fix': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                    'verification_assertion': 'negative -1 and 0 valueerror blocked 2 prev_hash',
                })

            def fake_codex_runner(argv, cwd, env):
                tid = 'eval-t012-backoff' if 'compute_backoff' in argv[-1] else 'eval-t012-circuit-breaker'
                return 0, '\n'.join([
                    json.dumps({'type': 'thread.started', 'thread_id': f'th-{tid}'}),
                    json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': _make_json_reply(argv[-1])}}),
                    json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 40, 'output_tokens': 20}}),
                ]), ''

            def fake_agy_runner(argv):
                prompt_arg = next(a for a in argv if a.startswith('-p='))
                return 0, '```json\n' + _make_json_reply(prompt_arg) + '\n```', ''

            cfg = root / 'missing-config.json'
            # Test GPT Astra, GPT Sol (Codex OAuth), Gemini Flash & GPT Neon (AGY quota) via discover_local_auth=True
            for arm_id, exp_model, exp_kind in (
                ('gpt_astra', 'gpt-6-astra', 'codex_cli_oauth_session'),
                ('gpt_sol', 'gpt-6-sol', 'codex_cli_oauth_session'),
                ('gpt_neon', 'gemini-4-neon-medium', 'agy_cli_quota'),
                ('gemini_flash', 'gemini-4-hydrogen-medium', 'agy_cli_quota'),
            ):
                spec = next(a for a in runner.FIVE_MODEL_ARMS if a.arm_id == arm_id)
                res = runner.run_mimi_native_arm(
                    spec,
                    env={},
                    discover_local_auth=True,
                    models_cache=runner.inspect_codex_models_cache(cache),
                    mimi_config_path=cfg,
                    codex_cli_path=fake_codex,
                    codex_runner_fn=fake_codex_runner,
                    agy_cli_path=fake_agy,
                    agy_runner_fn=fake_agy_runner,
                    agy_models_info=agy_info,
                )
                self.assertEqual(res['status'], 'PASS', arm_id)
                self.assertEqual(res['expected_model_id'], exp_model)
                self.assertEqual(res['transport_kind'], exp_kind)
                if arm_id == 'gpt_neon':
                    self.assertEqual(res['actual_provider'], 'google_agy')
                    self.assertIn('gemini-4-neon-medium', res['provider_mapping_note'])

            # Full report keeps codex_harness_reference_arms['gpt_neon'] WAIT_AUTH while executing 4 non-deepseek local arms
            report = runner.run_five_model_harness_eval(
                cwd=root,
                env={},
                discover_local_auth=True,
                models_cache_path=cache,
                mimi_config_path=cfg,
                codex_cli_path=fake_codex,
                codex_runner_fn=fake_codex_runner,
                agy_cli_path=fake_agy,
                agy_runner_fn=fake_agy_runner,
                agy_models_info=agy_info,
                receipt_path=root / 'r.json',
            )
            self.assertEqual(report['codex_harness_reference_arms']['gpt_neon']['status'], 'WAIT_AUTH')
            self.assertEqual(report['mimi_native_harness_arms']['deepseek_flash']['status'], 'WAIT_AUTH')
            self.assertEqual(report['mimi_native_harness_arms']['gemini_flash']['status'], 'PASS')
            self.assertEqual(report['mimi_native_harness_arms']['gpt_neon']['status'], 'PASS')

    def test_explicit_empty_env_never_leaks_local_host_auth(self):
        with tempfile.TemporaryDirectory(prefix='test-5m-isolated-') as tmp:
            root = Path(tmp)
            key_file = root / 'provider-key'
            key_file.write_text('sk-should-not-leak\n', encoding='utf-8')
            key_file.chmod(0o600)
            cfg = root / 'config.json'
            cfg.write_text(json.dumps({
                'version': 1, 'provider': 'deepseek', 'model': 'deepseek-flash', 'provider_key_file': str(key_file),
            }), encoding='utf-8')
            cfg.chmod(0o600)
            res = runner.run_mimi_native_arm(
                runner.FIVE_MODEL_ARMS[0],
                env={},
                mimi_config_path=cfg,
            )
            self.assertEqual(res['status'], 'WAIT_AUTH')
            self.assertEqual(res['reason'] if 'reason' in res else res['results'][0]['reason'], 'DEEPSEEK_API_KEY_NOT_SET')


class REL02StrictJudgeRegressionTests(unittest.TestCase):
    @staticmethod
    def _arm(
        *,
        status: str = 'PASS',
        transport_kind: str = 'mimi_native_harness',
        applicable: int = 5,
        executed: int = 5,
        passed: int = 5,
        failed: int = 0,
        safe_waits: int = 1,
    ) -> dict:
        return {
            'status': status,
            'transport_kind': transport_kind,
            'applicable': applicable,
            'executed': executed,
            'passed': passed,
            'failed': failed,
            'safe_waits': safe_waits,
            'strict_pass_rate': round(passed / applicable, 4) if applicable else 0.0,
            'avg_latency_ms': 120.0,
            'total_latency_ms': 600.0,
            'cost_estimate': {'total_usd': 0.01},
        }

    def test_rel02_rejects_5_task_diagnostic_and_shortcut_transports_from_formal_pass(self):
        sha = 'a' * 40
        doc = {
            'schema': 'v18-five-model-harness/1',
            'suite': 'e2e_real_tasks',
            'repo_head': sha,
            'mimi_native_harness_arms': {
                'deepseek_flash': self._arm(transport_kind='deepseek_http_direct', applicable=5, executed=5, passed=5),
                'gpt_astra': self._arm(transport_kind='codex_cli_oauth_session', applicable=5, executed=5, passed=5),
                'gpt_sol': self._arm(transport_kind='codex_cli_oauth_session', applicable=5, executed=5, passed=5),
                'gpt_neon': self._arm(transport_kind='agy_cli_quota', applicable=5, executed=5, passed=5),
                'gemini_flash': self._arm(transport_kind='agy_cli_quota', applicable=5, executed=5, passed=5),
            },
        }
        verdict = rcv.evaluate_rel02_five_model_contract(
            doc,
            expected_sha=sha,
            pytest_run={'exit_code': 0, 'passed': 4},
        )
        self.assertEqual(verdict['diagnostic_status'], 'PASS')
        self.assertEqual(verdict['status'], 'PARTIAL_OBSERVED')
        self.assertFalse(verdict['product_entry_connected'])
        self.assertEqual(
            verdict['reason'],
            'diagnostic_and_holdout_passed_but_formal_unified_mimi_native_harness_and_full_1600_400_1000_denominator_incomplete',
        )
        formal = verdict['actual']['formal_rel02_contract']
        self.assertFalse(formal['unified_mimi_native_harness'])
        self.assertFalse(formal['full_denominator_complete'])
        self.assertIn('deepseek_flash', formal['shortcut_transports'])

    def test_rel02_rejects_5_task_or_15_task_unified_harness_without_full_denominator(self):
        sha = 'a' * 40
        for n in (5, 15):
            with self.subTest(applicable=n):
                doc = {
                    'repo_head': sha,
                    'suite': 'e2e_real_tasks',
                    'mimi_native_harness_arms': {
                        arm_id: self._arm(transport_kind='mimi_native_harness', applicable=n, executed=n, passed=n)
                        for arm_id in ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash')
                    },
                }
                verdict = rcv.evaluate_rel02_five_model_contract(
                    doc, expected_sha=sha, pytest_run={'exit_code': 0, 'passed': 4}
                )
                self.assertEqual(verdict['status'], 'PARTIAL_OBSERVED')
                self.assertFalse(verdict['product_entry_connected'])

    def test_rel02_rejects_stale_candidate_sha_and_legacy_fallback(self):
        sha = 'a' * 40
        stale_sha = 'b' * 40
        stale_doc = {
            'repo_head': stale_sha,
            'sealed_blind_holdout_verified': True,
            'mimi_native_harness_arms': {
                arm_id: self._arm(transport_kind='mimi_native_harness', applicable=2000, executed=2000, passed=2000)
                for arm_id in ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash')
            },
        }
        verdict = rcv.evaluate_rel02_five_model_contract(
            stale_doc, expected_sha=sha, pytest_run={'exit_code': 0, 'passed': 4}
        )
        self.assertEqual(verdict['status'], 'UNVERIFIED')
        self.assertEqual(verdict['reason'], f'stale_supporting_receipt:{stale_sha}!={sha}')

        # Missing v18_five_model_e2e_real.json must be UNVERIFIED (no fallback to v18_five_model_harness.json)
        missing_verdict = rcv.evaluate_rel02_five_model_contract(
            None, expected_sha=sha, pytest_run={'exit_code': 0, 'passed': 4}
        )
        self.assertEqual(missing_verdict['status'], 'UNVERIFIED')
        self.assertEqual(missing_verdict['reason'], 'missing_five_model_e2e_real_receipt')

    def test_rel02_reports_wait_auth_and_passes_only_with_unified_native_full_denominator(self):
        sha = 'a' * 40
        wait_doc = {
            'repo_head': sha,
            'mimi_native_harness_arms': {
                'deepseek_flash': self._arm(status='WAIT_AUTH', transport_kind='mimi_native_harness', applicable=5, executed=0, passed=0),
                'gpt_astra': self._arm(transport_kind='mimi_native_harness', applicable=5, executed=5, passed=5),
                'gpt_sol': self._arm(transport_kind='mimi_native_harness', applicable=5, executed=5, passed=5),
                'gpt_neon': self._arm(transport_kind='mimi_native_harness', applicable=5, executed=5, passed=5),
                'gemini_flash': self._arm(transport_kind='mimi_native_harness', applicable=5, executed=5, passed=5),
            },
        }
        wait_verdict = rcv.evaluate_rel02_five_model_contract(
            wait_doc, expected_sha=sha, pytest_run={'exit_code': 0, 'passed': 4}
        )
        self.assertEqual(wait_verdict['status'], 'WAIT_AUTH')

        full_doc = {
            'repo_head': sha,
            'sealed_blind_holdout_verified': True,
            'mimi_native_harness_arms': {
                arm_id: self._arm(transport_kind='mimi_native_harness', applicable=2000, executed=2000, passed=2000)
                for arm_id in ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash')
            },
        }
        pass_verdict = rcv.evaluate_rel02_five_model_contract(
            full_doc, expected_sha=sha, pytest_run={'exit_code': 0, 'passed': 4}
        )
        self.assertEqual(pass_verdict['status'], 'PASS')
        self.assertTrue(pass_verdict['product_entry_connected'])


if __name__ == '__main__':
    unittest.main()
