"""Real parser/CLI mode checks; no Hermes, model, network or mocked success."""
import asyncio
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('mts_acceptance', HERE / 'acceptance.py')
acceptance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acceptance)


class AcceptanceModeTests(unittest.TestCase):
    def test_no_flag_and_delivery_only_do_not_send(self):
        for argv in ([], ['--delivery-only']):
            with self.subTest(argv=argv):
                args = acceptance.parse_args(argv)
                self.assertFalse(args.send_test)
                output = io.StringIO()
                with redirect_stdout(output):
                    asyncio.run(acceptance.send_test(None, [], send=args.send_test))
                self.assertEqual(json.loads(output.getvalue()),
                                 dict(check='delivery', status='LOCAL_PATH_PASS', real_send=False))

    def test_explicit_send_is_only_send_mode(self):
        for argv in (['--send-test'], ['--delivery-only', '--send-test']):
            self.assertTrue(acceptance.parse_args(argv).send_test)
        # Parsing authorization is not a real-send PASS; no send is executed here.

    def test_readback_requires_delivery_and_never_authorizes_send(self):
        args = acceptance.parse_args(['--delivery-only', '--readback', 'synthetic-id'])
        self.assertFalse(args.send_test)
        self.assertEqual(args.readback, 'synthetic-id')
        with self.assertRaisesRegex(ValueError, 'readback cannot send'):
            asyncio.run(acceptance.send_test(None, [], 'synthetic-id', send=True))
        with self.assertRaisesRegex(ValueError, 'nonempty'):
            asyncio.run(acceptance.send_test(None, [], '', send=True))

    def test_context_only_is_non_sending(self):
        args = acceptance.parse_args(['--context-input-only'])
        self.assertTrue(args.context_input_only)
        self.assertFalse(args.send_test)

    def test_real_cli_rejects_invalid_modes_before_runtime_loading(self):
        cases = [(['--readback', 'synthetic-id'], 'requires --delivery-only'),
                 (['--delivery-only', '--readback', 'synthetic-id', '--send-test'],
                  '--readback cannot be combined'),
                 (['--context-input-only', '--send-test'], '--context-input-only cannot'),
                 (['--context-input-only', '--delivery-only'], '--context-input-only cannot'),
                 (['--delivery-only', '--readback', '', '--send-test'], 'nonempty message id'),
                 (['--delivery-only', '--readback', '   '], 'nonempty message id'),
                 (['--expect-vulnerable'], 'requires a race check')]
        for race in (['--handoff-race-only'], ['--handoff-race-child', '/tmp/synthetic']):
            for other in (['--send-test'], ['--delivery-only'], ['--context-input-only'],
                          ['--readback', 'synthetic-id']):
                cases.append((race + other, 'race check cannot be combined'))
        for argv, error in cases:
            with self.subTest(argv=argv):
                result = subprocess.run([sys.executable, '-B', str(HERE / 'acceptance.py')] + argv,
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                        timeout=10)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(error, result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                self.assertEqual(result.stdout, '')

    def test_race_modes_preserve_expect_vulnerable(self):
        for argv in (['--handoff-race-only'], ['--handoff-race-child', '/tmp/synthetic']):
            args = acceptance.parse_args(argv + ['--expect-vulnerable'])
            self.assertTrue(args.expect_vulnerable)
            self.assertFalse(args.send_test)


if __name__ == '__main__': unittest.main()
