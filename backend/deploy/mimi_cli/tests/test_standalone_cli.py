"""Tests for standalone natural-language CLI (W01 / SEAM-01)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from deploy.mimi_cli import chat_cli, config as mimi_config, mimi_harness


class DummyPrivacyHook:
    def __init__(self):
        self.redacted_payloads = []
        self.restored_responses = []
        self.tool_checks = []

    def redact_request(self, payload, *, scope):
        self.redacted_payloads.append((payload, scope))
        redacted = json.loads(json.dumps(payload).replace('secret-token', '<PII:TOKEN>'))
        ctx = chat_cli.RedactionContext(
            principal=scope['principal'],
            profile=scope['profile'],
            account=scope['account'],
            lineage=scope['lineage'],
            auth_generation=scope['auth_generation'],
            placeholders={'<PII:TOKEN>': 'secret-token'},
        )
        return redacted, ctx

    def restore_response(self, chunk_or_message, ctx):
        self.restored_responses.append(chunk_or_message)
        if isinstance(chunk_or_message, str):
            for k, v in ctx.placeholders.items():
                chunk_or_message = chunk_or_message.replace(k, v)
        return chunk_or_message

    def restore_authorized_tool_args(self, tool_name, args, ctx, authority_check):
        self.tool_checks.append(tool_name)
        if authority_check is not None and not authority_check(tool_name, args, ctx):
            raise PermissionError(f'denied:{tool_name}')
        restored = {}
        for k, v in args.items():
            if isinstance(v, str):
                for placeholder, secret in ctx.placeholders.items():
                    if placeholder in v:
                        v = v.replace(placeholder, secret)
                if '<FORGED:' in v:
                    raise ValueError('forged_placeholder')
            restored[k] = v
        return restored


class StandaloneCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='mimi-w01-', dir='/private/tmp')
        self.root = Path(self._tmp.name)
        self.root.chmod(0o700)

    def tearDown(self):
        self._tmp.cleanup()

    def test_launches_cleanly_outside_source_checkout(self):
        repo_root = Path(__file__).resolve().parents[3]
        env = dict(os.environ)
        env['PYTHONPATH'] = os.pathsep.join([str(repo_root), str(repo_root / 'core')])
        env['DEEPSEEK_API_KEY'] = 'test-deepseek-key'
        # Run --help from /private/tmp (outside source checkout) without frontend.
        proc = subprocess.run(
            [sys.executable, '-m', 'deploy.mimi_cli.chat_cli', '--help'],
            cwd='/private/tmp',
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('Standalone natural-language CLI', proc.stdout)

    def test_missing_credential_refuses_explicitly_without_inventing_keys(self):
        out = io.StringIO()
        code = chat_cli.run_cli(
            state_root=self.root,
            provider='deepseek',
            model='deepseek-flash',
            env={},
            output_stream=out,
        )
        self.assertEqual(code, 2)
        self.assertIn('missing_provider_credential:DEEPSEEK_API_KEY', out.getvalue())

    def test_default_deepseek_and_byok_provider_switching(self):
        env = {'DEEPSEEK_API_KEY': 'ds-key', 'OPENAI_API_KEY': 'oa-key'}
        rt = chat_cli.StandaloneChatRuntime(state_root=self.root, env=env)
        self.assertEqual(rt.provider_cfg['provider'], 'deepseek')
        self.assertEqual(rt.provider_cfg['model'], 'deepseek-flash')
        self.assertEqual(rt.provider_cfg['billing_mode'], 'byok')

        switched = rt.switch_provider('openai', 'gpt-4o')
        self.assertEqual(switched['provider'], 'openai')
        self.assertEqual(switched['model'], 'gpt-4o')
        self.assertEqual(switched['billing_mode'], 'byok')

        with self.assertRaises(mimi_config.MissingCredentialError):
            rt.switch_provider('anthropic', 'claude-3-7-sonnet')

    def test_turn_loop_tool_calls_privacy_hooks_events_and_usage(self):
        hook = DummyPrivacyHook()
        events = []
        usages = []
        executed_tools = []
        calls = {'n': 0}

        def model_caller(payload, provider_cfg):
            calls['n'] += 1
            # Ensure decrypted secret never reaches outbound model history.
            self.assertNotIn('secret-token', json.dumps(payload))
            if calls['n'] == 1:
                return {
                    'model': 'deepseek-flash',
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': '',
                            'tool_calls': [{
                                'id': 'call_1',
                                'function': {
                                    'name': 'echo_tool',
                                    'arguments': json.dumps({'token': '<PII:TOKEN>'}),
                                },
                            }],
                        }
                    }],
                    # Intentionally omit usage on first call to verify None is never coerced to 0.
                }
            return {
                'model': 'deepseek-flash',
                'choices': [{'message': {'role': 'assistant', 'content': 'Done with <PII:TOKEN>'}}],
                'usage': {'prompt_tokens': 12, 'completion_tokens': 5, 'total_tokens': 17},
            }

        def tool_executor(name, args):
            executed_tools.append((name, args))
            return {'ok': True}

        rt = chat_cli.StandaloneChatRuntime(
            state_root=self.root,
            env={'DEEPSEEK_API_KEY': 'ds-key'},
            privacy_hook=hook,
            event_emitter=events.append,
            usage_callback=usages.append,
            model_caller=model_caller,
            tool_executor=tool_executor,
            authority_check=lambda name, args, ctx: name == 'echo_tool',
        )
        result = rt.run_turn('Use secret-token')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['text'], 'Done with secret-token')
        self.assertEqual(executed_tools, [('echo_tool', {'token': 'secret-token'})])

        # Verify SEAM-01 mimi-ui/1 event stream
        types = [e['type'] for e in events]
        self.assertEqual(types, ['turn.started', 'tool.status', 'tool.status', 'text.delta', 'turn.completed'])
        for ev in events:
            self.assertEqual(ev['contract'], 'mimi-ui/1')
            self.assertIsInstance(ev['session_id'], str)
            self.assertIsInstance(ev['message_id'], str)
            self.assertIsInstance(ev['run_id'], str)
            self.assertIsInstance(ev['state_revision'], str)
            self.assertIn('event: ', chat_cli.format_sse_frame(ev))

        # Verify SEAM-01 UsageObservation: unknown stays None (never 0)
        self.assertEqual(len(usages), 2)
        self.assertIsNone(usages[0].prompt_tokens)
        self.assertIsNone(usages[0].completion_tokens)
        self.assertIsNone(usages[0].total_tokens)
        self.assertEqual(usages[1].total_tokens, 17)
        self.assertEqual(usages[1].billing_mode, 'byok')

    def test_clean_exit_and_session_resume(self):
        env = {'DEEPSEEK_API_KEY': 'ds-key'}
        in1 = io.StringIO('hello\n/exit\n')
        out1 = io.StringIO()

        def caller(payload, cfg):
            return {'model': cfg['model'], 'choices': [{'message': {'role': 'assistant', 'content': 'hi there'}}]}

        code1 = chat_cli.run_cli(
            state_root=self.root,
            session_id='resume-test',
            env=env,
            input_stream=in1,
            output_stream=out1,
            model_caller=caller,
        )
        self.assertEqual(code1, 0)
        self.assertIn('hi there', out1.getvalue())

        rt2 = chat_cli.StandaloneChatRuntime(
            state_root=self.root,
            resume='resume-test',
            env=env,
            model_caller=caller,
        )
        self.assertEqual(rt2.session['session_id'], 'resume-test')
        self.assertEqual(len(rt2.session['messages']), 2)
        self.assertEqual(rt2.session['messages'][0]['content'], 'hello')

    def test_harness_status_and_start_without_frontend(self):
        cfg = self.root / 'product.json'
        cfg.write_text('{}')
        status = mimi_harness.status(self.root, None, cfg)
        self.assertFalse(status['frontend'])
        with self.assertRaisesRegex(ValueError, 'frontend_root_required_for_web_server'):
            mimi_harness.start(self.root, None, cfg, 18260)


if __name__ == '__main__':
    unittest.main()
