"""V18 5-Model Mimi Native + Codex Reference Harness tests."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / 'core', ROOT / 'deploy' / 'hermes' / 'plugins'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from engineering.parallel_control import mimi_native_eval_runner as runner  # noqa: E402
from engineering.parallel_control import t0_eval_benchmark as bench  # noqa: E402


class V18FiveModelHarnessTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
