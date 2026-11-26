"""Setup entry-point recovery with private synthetic interpreters and homes.

No pip install, model call, user migration, download, or UI launch is performed.
"""
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPT = Path(__file__).with_name('setup_runtime.sh')

# One fake executable acts as both the initial interpreter and the private venv.
# All real Python work (dependency metadata and retry quoting) executes normally.
FAKE = r'''
import json, os, pathlib, signal, sys, time
root = pathlib.Path(os.environ['MIMI_HOME'])
args = sys.argv[1:]
with open(os.environ['SETUP_CALLS'], 'a') as out:
    out.write(json.dumps(args) + '\n')
mode = os.environ.get('SETUP_FAILURE', '')
if args[:2] == ['-m', 'venv']:
    target = pathlib.Path(args[2]) / 'bin'
    target.mkdir(parents=True)
    private = target / 'python3'
    private.write_bytes(pathlib.Path(__file__).read_bytes())
    private.chmod(0o700)
    if mode == 'venv':
        sys.exit(22)
elif args[:2] == ['-m', 'pip']:
    late = 'hermes-requirements.txt' in ' '.join(args)
    if mode == 'first' and not late or mode == 'late' and late:
        sys.exit(23)
    if mode == 'crash' and not late:
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(24)
    if mode == 'signal' and not late:
        os.kill(os.getppid(), signal.SIGTERM)
        sys.exit(24)
    if mode == 'pause' and not late:
        pathlib.Path(os.environ['SETUP_READY']).touch()
        while not pathlib.Path(os.environ['SETUP_CONTINUE']).exists():
            time.sleep(.01)
    if mode == 'new-data' and not late:
        (root / 'config.json').write_text('new user data')
        sys.exit(23)
    if mode == 'replacement' and not late:
        (root / 'runtime').rename(root / 'owned-runtime')
        (root / 'runtime').mkdir()
        (root / 'runtime' / 'user-file').write_text('keep')
        sys.exit(23)
elif args[:2] == ['-m', 'deploy.mimi_cli.mimi_harness'] or args[:1] == ['-c'] and 'ARCHIVE_URL' in args[1]:
    backend = os.environ['SETUP_BACKEND']
    assert os.environ['PYTHONPATH'] == backend + os.pathsep + str(pathlib.Path(backend) / 'core')
    state = pathlib.Path(args[args.index('--state-root') + 1])
    (state / 'kernel').mkdir(parents=True)
    (state / 'kernel' / 'pyproject.toml').write_text('[project]\ndependencies = ["fixture==1"]\n[project.optional-dependencies]\nhomeassistant = ["aiohttp==1"]\n')
    (root / 'config.json').write_text('fixture config')
    (state / 'keep').write_text('fixture state')
elif args[:2] == ['-m', 'deploy.mimi_cli.cua_driver_bundle']:
    if mode == 'cua-fail':
        sys.exit(25)
    rt_root = pathlib.Path(args[args.index('--runtime-root') + 1])
    cua_bin = rt_root / 'bin' / 'cua-driver'
    cua_bin.write_text('#!/bin/sh\necho cua-driver 0.62.1\n')
    cua_bin.chmod(0o700)
else:
    os.execv(sys.executable, [sys.executable, *args])
'''


@unittest.skipUnless((3, 11) <= sys.version_info[:2] < (3, 14),
                     'Setup recovery requires a supported Python 3.11-3.13 interpreter')
class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mimi setup's ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source's export"
        (self.source / 'deploy/mimi_cli').mkdir(parents=True)
        (self.source / 'deploy/mimi_cli/mimi_harness.py').touch()
        (self.source / 'frontend/server').mkdir(parents=True)
        (self.source / 'frontend/server/app.py').touch()
        (self.source / 'requirements-convergence.txt').write_text('fixture==1\n')
        self.home = self.root / 'Mimi home'
        self.python = self.root / 'fake-python'
        self.python.write_text('#!' + sys.executable + '\n' + FAKE)
        self.python.chmod(0o700)
        self.calls = self.root / 'calls'
        self.env = dict(os.environ, MIMI_HOME=str(self.home), SETUP_CALLS=str(self.calls),
                        SETUP_BACKEND=str(self.source), SETUP_READY=str(self.root / 'ready'),
                        SETUP_CONTINUE=str(self.root / 'continue'))
        self.command = ['sh', str(SCRIPT), str(self.source), '', str(self.python)]

    def run_setup(self, failure=''):
        return subprocess.run(self.command, env=dict(self.env, SETUP_FAILURE=failure),
                              text=True, capture_output=True, timeout=15)

    def discard(self, token):
        return subprocess.run(['sh', str(SCRIPT), '--discard-uncommitted', token,
                               str(self.source)], env=self.env, text=True,
                              capture_output=True, timeout=15)

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Mimi setup complete', result.stdout)
        self.assertEqual((self.home / 'config.json').read_text(), 'fixture config')
        self.assertEqual((self.home / 'state/keep').read_text(), 'fixture state')
        self.assertFalse((self.home / 'runtime/.setup-uncommitted').exists())
        self.assertEqual((self.home / 'runtime/hermes-requirements.txt').read_text(),
                         'fixture==1\naiohttp==1\n')

    def test_fresh_setup_and_repeat_preserves_committed_data(self):
        self.assert_success(self.run_setup())
        before = self.calls.read_bytes()
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertEqual(self.calls.read_bytes(), before)
        self.assertEqual((self.home / 'state/keep').read_text(), 'fixture state')

    def test_dependency_and_partial_venv_failure_allow_original_command_retry(self):
        self.home.mkdir()
        unrelated = self.home / 'user-preferences'
        unrelated.write_text('keep unrelated data')
        for failure in ('first', 'venv', 'signal'):
            with self.subTest(failure=failure):
                result = self.run_setup(failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('rerun the original setup command', result.stderr)
                self.assertFalse((self.home / 'runtime').exists())
                self.assertFalse((self.home / 'config.json').exists())
                self.assertFalse((self.home / 'state').exists())
        self.assert_success(self.run_setup())
        self.assertEqual(unrelated.read_text(), 'keep unrelated data')

    def test_hard_crash_requires_matching_explicit_discard_then_startover(self):
        result = self.run_setup('crash')
        self.assertEqual(result.returncode, -signal.SIGKILL)
        token = (self.home / 'runtime/.setup-uncommitted').read_text().strip()
        self.assertIn('--discard-uncommitted ' + token, result.stderr)
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertNotEqual(self.discard('wrongtoken').returncode, 0)
        self.assertTrue((self.home / 'runtime/bin/python3').exists())
        self.assertEqual(self.discard(token).returncode, 0)
        self.assertFalse((self.home / 'runtime').exists())
        self.assert_success(self.run_setup())

    def test_existing_runtime_config_state_and_dangling_links_preserved(self):
        self.home.mkdir()
        for name in ('runtime', 'config.json', 'state'):
            with self.subTest(name=name):
                path = self.home / name
                path.write_text('preexisting user data')
                self.assertNotEqual(self.run_setup().returncode, 0)
                self.assertEqual(path.read_text(), 'preexisting user data')
                self.assertNotEqual(self.discard('unknown').returncode, 0)
                path.unlink()
                path.symlink_to(self.root / 'absent')
                self.assertNotEqual(self.run_setup().returncode, 0)
                self.assertTrue(path.is_symlink())
                path.unlink()
        self.assertFalse(self.calls.exists())

    def test_data_created_during_failure_prevents_cleanup(self):
        self.assertEqual(self.run_setup('new-data').returncode, 23)
        token = (self.home / 'runtime/.setup-uncommitted').read_text().strip()
        self.assertNotEqual(self.discard(token).returncode, 0)
        self.assertEqual((self.home / 'config.json').read_text(), 'new user data')
        self.assertTrue((self.home / 'runtime/bin/python3').exists())

    def test_replaced_runtime_preserved_on_failure_and_discard(self):
        result = self.run_setup('replacement')
        self.assertEqual(result.returncode, 23)
        token = (self.home / 'owned-runtime/.setup-uncommitted').read_text().strip()
        self.assertNotEqual(self.discard(token).returncode, 0)
        self.assertEqual((self.home / 'runtime/user-file').read_text(), 'keep')

    def test_late_dependency_failure_prints_executable_quoted_retry(self):
        result = self.run_setup('late')
        self.assertEqual(result.returncode, 1, result.stderr)
        retry = shlex.split(result.stderr.splitlines()[-1])
        self.assertEqual(retry, [str(self.home / 'runtime/bin/python3'), '-m', 'pip',
                               'install', '-r', str(self.home / 'runtime/hermes-requirements.txt'),
                               '-r', str(self.source / 'requirements-convergence.txt')])
        self.assertEqual((self.home / 'config.json').read_text(), 'fixture config')
        self.assertEqual((self.home / 'state/keep').read_text(), 'fixture state')
        self.assertEqual(subprocess.run(retry, env=self.env, timeout=15).returncode, 0)
        self.assertNotEqual(self.discard('unknown').returncode, 0)

    def test_concurrent_setup_does_not_adopt_or_clean_active_runtime(self):
        proc = subprocess.Popen(self.command, env=dict(self.env, SETUP_FAILURE='pause'),
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 10
            while not (self.root / 'ready').exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue((self.root / 'ready').exists())
            self.assertNotEqual(self.run_setup().returncode, 0)
            self.assertTrue((self.home / 'runtime/.setup-uncommitted').exists())
            (self.root / 'continue').touch()
            out, err = proc.communicate(timeout=15)
            self.assert_success(subprocess.CompletedProcess(self.command, proc.returncode, out, err))
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()

    def test_real_private_venv_failure_can_restart_without_global_pip(self):
        # Build an actual venv without pip so the real private interpreter fails
        # at the first dependency command. No package installation is attempted.
        self.python.write_text('#!' + sys.executable + '\n' +
            "import os, subprocess, sys\n"
            "if sys.argv[1:3] == ['-m', 'venv']:\n"
            "    sys.exit(subprocess.call([sys.executable, '-m', 'venv', '--without-pip', sys.argv[3]]))\n"
            "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n")
        for _ in range(2):
            result = self.run_setup()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('No module named pip', result.stderr)
            self.assertIn('rerun the original setup command', result.stderr)
            self.assertFalse((self.home / 'runtime').exists())
            self.assertFalse((self.home / 'state').exists())
            self.assertFalse((self.home / 'config.json').exists())

    def test_explicit_discard_preserves_symlinked_runtime_and_marker(self):
        self.run_setup('crash')
        runtime = self.home / 'runtime'
        token = (runtime / '.setup-uncommitted').read_text().strip()
        runtime.rename(self.home / 'owned-runtime')
        runtime.symlink_to(self.home / 'owned-runtime')
        self.assertNotEqual(self.discard(token).returncode, 0)
        self.assertTrue(runtime.is_symlink())
        runtime.unlink()
        (self.home / 'owned-runtime').rename(runtime)
        marker = runtime / '.setup-uncommitted'
        marker.rename(self.root / 'saved-marker')
        marker.symlink_to(self.root / 'saved-marker')
        self.assertNotEqual(self.discard(token).returncode, 0)
        self.assertEqual((self.root / 'saved-marker').read_text().strip(), token)

    def test_paired_export_uses_backend_pythonpath(self):
        (self.source / 'deploy').rename(self.source / 'old-deploy')
        (self.source / 'backend').mkdir()
        (self.source / 'old-deploy').rename(self.source / 'backend/deploy')
        self.env['SETUP_BACKEND'] = str(self.source / 'backend')
        self.assert_success(self.run_setup())

    def test_setup_delivers_cua_driver_and_prints_retry_on_cua_failure(self):
        (self.source / 'deploy/mimi_cli/cua_driver_bundle.py').write_text('# fixture marker\n')
        failed = self.run_setup('cua-fail')
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn('Cua Driver installation failed', failed.stderr)
        self.assertIn('deploy.mimi_cli.cua_driver_bundle', failed.stderr)
        self.assertEqual((self.home / 'config.json').read_text(), 'fixture config')
        self.assertEqual((self.home / 'state/keep').read_text(), 'fixture state')

        # Fresh home succeeds and delivers runtime/bin/cua-driver.
        self.home = self.root / 'Mimi home cua ok'
        self.env['MIMI_HOME'] = str(self.home)
        result = self.run_setup()
        self.assert_success(result)
        self.assertTrue((self.home / 'runtime/bin/cua-driver').is_file())


if __name__ == '__main__':
    unittest.main()
