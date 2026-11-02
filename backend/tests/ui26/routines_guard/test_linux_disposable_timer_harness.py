"""Local harness/config tests only: no systemd or native invocation is executed.

The command runner and Linux platform are explicit fixtures for the timeout
path. Actual timer execution, artifacts and Core readback remain C0's proof.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    'linux_disposable_timer', Path(__file__).with_name('linux_disposable_timer.py'))
harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(harness)


class LinuxTimerHarnessTests(unittest.TestCase):
    def timeout_fixture(self, fail_diagnostic=False):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            home, evidence = directory / 'home', directory / 'evidence'
            home.mkdir(); evidence.mkdir()
            generated = {}

            def fake_run(args, **kwargs):
                if 'disable' in args:
                    # The diagnostic bytes must survive even if later cleanup
                    # fails; retaining them only in memory is insufficient.
                    diagnostic_records = json.loads((evidence / 'failure-diagnostics.json').read_text())
                    self.assertEqual(len(diagnostic_records), 3)
                    self.assertEqual(json.loads((evidence / 'failure.json').read_text())['error'], 'TimeoutError')
                if 'enable' in args:
                    units = home / '.config/systemd/user'
                    generated.update({p.suffix: p.read_text() for p in units.iterdir()})
                output = ''
                if 'show' in args:
                    unit = args[args.index('show') + 1]
                    output = (f'Id={unit}\nLoadState=loaded\nActiveState=active\n'
                              'UnitFileState=enabled\nFragmentPath=fixture-only\n')
                    if unit.endswith('.service'):
                        if fail_diagnostic:
                            raise subprocess.TimeoutExpired(args, kwargs['timeout'], output='fixture diagnostic timeout')
                        output += 'ExecMainStatus=0\nResult=success\n'
                if args[0] == 'journalctl':
                    output = '-- fixture: no service entries --\n'
                return subprocess.CompletedProcess(args, 0, output, '')

            # One deadline calculation and one expired check; no real waiting.
            with patch.object(harness.platform, 'system', return_value='Linux'), \
                 patch.object(harness.Path, 'home', return_value=home), \
                 patch.object(harness.tempfile, 'mkdtemp', return_value=str(evidence)), \
                 patch.object(harness.subprocess, 'run', side_effect=fake_run), \
                 patch.object(harness.time, 'monotonic', side_effect=[0, 13]), \
                 contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(TimeoutError, 'Disposable native terminal artifact absent'):
                    harness.main()
            self.assertFalse(list((home / '.config/systemd/user').glob('ui26-u22-disposable-*')))
            return generated, json.loads((evidence / 'commands.json').read_text())

    def test_short_timer_has_explicit_accuracy_and_no_jitter(self):
        generated, _ = self.timeout_fixture()
        import configparser
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(generated['.timer'])
        self.assertEqual(config['Timer']['OnActiveSec'], '1s')
        self.assertEqual(config['Timer']['OnUnitActiveSec'], '1h')
        self.assertEqual(config['Timer'].get('AccuracySec'), '1ms')
        self.assertEqual(config['Timer'].get('RandomizedDelaySec'), '0')
        self.assertNotIn('INVOCATION_ID', generated['.service'])

    def test_timeout_collects_unique_timer_service_and_journal_before_cleanup(self):
        _, records = self.timeout_fixture()
        commands = [r['command'] for r in records]
        cleanup = next(i for i, args in enumerate(commands) if 'disable' in args)
        timer = next(args[-1] for args in commands if 'enable' in args)
        service = timer.removesuffix('.timer') + '.service'
        before = commands[:cleanup]
        timer_show = next(args for args in before if 'show' in args and
                          timer in args and any('AccuracyUSec' in arg for arg in args))
        self.assertTrue(any('LastTriggerUSec' in arg and 'NextElapseUSecMonotonic' in arg
                            and 'TimersMonotonic' in arg for arg in timer_show))
        self.assertTrue(any('show' in args and service in args and
                            any('ExecMainStatus' in arg for arg in args) for args in before))
        journal = next(args for args in before if args[0] == 'journalctl')
        self.assertEqual([arg for arg in journal if arg.startswith('--unit=')],
                         ['--unit=' + timer, '--unit=' + service])
        self.assertIn('--user', journal)
        self.assertTrue(all('start' not in args for args in commands))

    def test_failed_diagnostic_is_logged_and_does_not_mask_original_timeout(self):
        _, records = self.timeout_fixture(fail_diagnostic=True)
        failures = [r for r in records if r.get('error') == 'TimeoutExpired']
        self.assertEqual(len(failures), 1)
        self.assertIsNone(failures[0]['exit'])
        self.assertIn('fixture diagnostic timeout', failures[0]['stdout'])
        self.assertTrue(any(r['command'][0] == 'journalctl' for r in records))


if __name__ == '__main__':
    unittest.main()
