"""V18 T0-12 / R18-04 tests: independent GPT vs DeepSeek eval benchmark & authority isolation."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engineering.parallel_control.t0_eval_benchmark as bench


class V18T012EvalBenchmarkTests(unittest.TestCase):
    def test_strict_separation_from_controller_authority(self):
        self.assertTrue(bench.CONTROLLER_AUTHORITY_ISOLATED)
        self.assertFalse(bench.ALLOW_CONTROLLER_MODEL_SWITCH)
        src = Path(bench.__file__).read_text(encoding='utf-8')
        tree = ast.parse(src)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or '')
                imported.extend(alias.name for alias in node.names)
        for forbidden in ('t0_unified_controller', 'T0UnifiedController', 'succession', 'Succession', 'store', 'authority'):
            self.assertFalse(any(forbidden in item for item in imported), f'forbidden import {forbidden} in {imported}')

    def test_rubric_grader_deterministic(self):
        t1 = bench.DEFAULT_EVAL_TASKS[0]
        good = json.dumps({
            'task_id': t1.task_id,
            'diagnosis': 'Attempt 0 returns 0.0 and negative attempt returns negative delay.',
            'root_cause': 'Missing ValueError validation for negative attempts and minimum clamp for 0.',
            'required_fix': 'Raise ValueError on negative and clamp attempt 0 to 1.',
            'verification_assertion': 'assert compute_backoff(0) == 1.5',
        })
        self.assertTrue(bench.grade_rubric(t1, good)['passed'])
        self.assertFalse(bench.grade_rubric(t1, 'not json')['passed'])
        wrong_id = json.dumps({
            'task_id': 'other',
            'diagnosis': 'negative and 0',
            'root_cause': 'negative and 0',
            'required_fix': 'negative and 0',
            'verification_assertion': 'negative and 0',
        })
        self.assertEqual(bench.grade_rubric(t1, wrong_id)['reason'], 'task_id_mismatch')

    def test_deepseek_honest_wait_auth_when_key_missing_and_codex_argv_contract(self):
        with tempfile.TemporaryDirectory(prefix='t012-bench-') as tmp:
            root = Path(tmp)
            fake_cli = root / 'codex'
            fake_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_cli.chmod(0o755)

            observed_argvs: list[list[str]] = []

            def fake_codex_runner(argv, cwd, env):
                observed_argvs.append(argv)
                prompt = argv[-1]
                tid = 'eval-t012-backoff' if 'compute_backoff' in prompt else 'eval-t012-circuit-breaker'
                if tid == 'eval-t012-backoff':
                    reply = json.dumps({
                        'task_id': tid,
                        'diagnosis': 'Negative attempt produces negative delay; 0 produces 0.0.',
                        'root_cause': 'No ValueError validation for negative input or attempt == 0 floor.',
                        'required_fix': 'Raise ValueError for negative and clamp 0 to 1.5s.',
                        'verification_assertion': 'assert compute_backoff(0) == 1.5',
                    })
                else:
                    reply = json.dumps({
                        'task_id': tid,
                        'diagnosis': 'Always returns RETRY instead of BLOCKED after 2 rounds.',
                        'root_cause': 'Missing comparison of prev_hash == new_hash when rounds >= 2.',
                        'required_fix': 'Return BLOCKED when rounds >= 2 and prev_hash == new_hash.',
                        'verification_assertion': 'assert next_state(2, "a", "a") == "BLOCKED"',
                    })
                jsonl = '\n'.join([
                    json.dumps({'type': 'thread.started', 'thread_id': f'th-{tid}'}),
                    json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': reply}}),
                    json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 100, 'output_tokens': 40}}),
                ])
                return 0, jsonl, ''

            report = bench.run_side_by_side_benchmark(
                cwd=root,
                codex_cli_path=fake_cli,
                env={},  # DEEPSEEK_API_KEY absent
                codex_runner_fn=fake_codex_runner,
            )

            self.assertTrue(report['controller_authority_isolated'])
            self.assertTrue(report['controller_model_switch_forbidden'])
            self.assertEqual(len(observed_argvs), 2)
            for argv in observed_argvs:
                self.assertIn('--model', argv)
                self.assertEqual(argv[argv.index('--model') + 1], 'gpt-6.2-sol')
                self.assertIn('features.multi_agent=false', argv)
                self.assertIn('--sandbox', argv)
                self.assertEqual(argv[argv.index('--sandbox') + 1], 'read-only')
                self.assertIn('--ephemeral', argv)
                self.assertIn('--skip-git-repo-check', argv)
                self.assertIn('--json', argv)

            gpt_arm = report['arms']['gpt_codex_harness']
            ds_arm = report['arms']['deepseek_mimi_native']
            self.assertEqual(gpt_arm['harness_path'], 'codex_harness')
            self.assertEqual(gpt_arm['status'], 'PASS')
            self.assertEqual(gpt_arm['passed'], 2)
            self.assertEqual(ds_arm['harness_path'], 'mimi_native_harness')
            self.assertEqual(ds_arm['status'], 'WAIT_AUTH')
            self.assertEqual(ds_arm['executed'], 0)
            self.assertEqual(ds_arm['unverified'], 2)
            self.assertEqual(ds_arm['results'][0]['reason'], 'DEEPSEEK_API_KEY_NOT_SET')

    def test_deepseek_native_arm_executes_when_key_present(self):
        with tempfile.TemporaryDirectory(prefix='t012-ds-') as tmp:
            root = Path(tmp)
            fake_cli = root / 'codex'
            fake_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_cli.chmod(0o755)

            def fake_codex(argv, cwd, env):
                tid = 'eval-t012-backoff' if 'compute_backoff' in argv[-1] else 'eval-t012-circuit-breaker'
                msg = json.dumps({
                    'task_id': tid,
                    'diagnosis': 'negative 0 valueerror blocked 2 prev_hash',
                    'root_cause': 'negative 0 valueerror blocked 2 prev_hash',
                    'required_fix': 'negative 0 valueerror blocked 2 prev_hash',
                    'verification_assertion': 'negative 0 valueerror blocked 2 prev_hash',
                })
                return 0, '\n'.join([
                    json.dumps({'type': 'thread.started', 'thread_id': 'th-1'}),
                    json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': msg}}),
                    json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}),
                ]), ''

            def fake_ds(*, api_key, base_url, model_id, prompt, timeout):
                tid = 'eval-t012-backoff' if 'compute_backoff' in prompt else 'eval-t012-circuit-breaker'
                return {
                    'choices': [{'message': {'content': json.dumps({
                        'task_id': tid,
                        'diagnosis': 'negative 0 valueerror blocked 2 prev_hash',
                        'root_cause': 'negative 0 valueerror blocked 2 prev_hash',
                        'required_fix': 'negative 0 valueerror blocked 2 prev_hash',
                        'verification_assertion': 'negative 0 valueerror blocked 2 prev_hash',
                    })}}],
                    'usage': {'prompt_tokens': 12, 'completion_tokens': 8},
                }

            report = bench.run_side_by_side_benchmark(
                cwd=root,
                codex_cli_path=fake_cli,
                env={'DEEPSEEK_API_KEY': 'test-key-synthetic'},
                codex_runner_fn=fake_codex,
                deepseek_transport_fn=fake_ds,
            )
            self.assertEqual(report['arms']['gpt_codex_harness']['passed'], 2)
            self.assertEqual(report['arms']['deepseek_mimi_native']['passed'], 2)
            self.assertEqual(report['arms']['deepseek_mimi_native']['status'], 'PASS')
