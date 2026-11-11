"""Run the shell wrapper against disposable archives and a synthetic interpreter."""
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

SCRIPT = Path(os.environ.get('CORE_TESTS_SCRIPT', Path(__file__).parents[1] / 'core-tests.sh'))


class CoreTestsWrapperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.gha = self.root / 'gha'
        self.gha.mkdir()
        self.archive = self.root / 'src.tgz'
        self.make_archive('core/tests/__init__.py')
        self.fake = self.root / 'python'
        self.fake.write_text(f'#!{sys.executable}\n' + '''import os, signal, time
from pathlib import Path
if os.environ.get('IGNORE_TERM'):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('FAILED (failures=1)' if os.environ['CHILD_EXIT'] != '0' else 'OK', flush=True)
Path(os.environ['STARTED']).write_text(str(os.getpid()))
if os.environ.get('WAIT_CHILD'):
    time.sleep(30)
raise SystemExit(int(os.environ['CHILD_EXIT']))
''')
        self.fake.chmod(0o700)
        self.started = self.root / 'started'
        self.env = dict(os.environ, SRC_REV='abcdef123456', SRC_TGZ=str(self.archive),
                        CHILD_EXIT='7', STARTED=str(self.started))
        self.sentinel = self.gha / 'rel-abcdef123456'
        self.sentinel.mkdir()
        (self.sentinel / 'operator').write_text('keep')
        (self.gha / 'core-tests.log').write_text('operator log')

    def make_archive(self, name):
        with tarfile.open(self.archive, 'w:gz') as archive:
            content = b'# synthetic\n'
            item = tarfile.TarInfo(name)
            item.size = len(content)
            archive.addfile(item, io.BytesIO(content))
            helper = Path(__file__).parents[3] / '.github/scripts/ci_job_checkout.py'
            helper_bytes = helper.read_bytes() + getattr(self, 'helper_suffix', b'')
            helper_item = tarfile.TarInfo('.github/scripts/ci_job_checkout.py')
            helper_item.size = len(helper_bytes)
            archive.addfile(helper_item, io.BytesIO(helper_bytes))

    def source(self):
        return SCRIPT.read_text().replace('/var/tmp/gha', str(self.gha)).replace("'/usr/bin/python3', '-m'", repr(str(self.fake)) + ", '-m'").replace('/usr/bin/python3 -', sys.executable + ' -')

    def assert_clean(self):
        self.assertEqual((self.sentinel / 'operator').read_text(), 'keep')
        self.assertEqual((self.gha / 'core-tests.log').read_text(), 'operator log')
        self.assertEqual(sorted(p.name for p in self.gha.iterdir()), ['core-tests.log', self.sentinel.name])

    def run_wrapper(self, prefix=''):
        result = subprocess.run(['bash', '-c', prefix + self.source()], env=self.env,
                                text=True, capture_output=True, timeout=25)
        self.assert_clean()
        return result

    def test_child_failure_status_and_diagnostics(self):
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn('FAILED', result.stdout)

    def test_failure_status_survives_diagnostic_and_cleanup_failures(self):
        for status in (1, 2, 7, 42, 143):
            with self.subTest(status=status):
                self.env['CHILD_EXIT'] = str(status)
                result = self.run_wrapper('tail() { return 21; }\nawk() { return 22; }\nrm() { command rm "$@"; return 23; }\n')
                self.assertEqual(result.returncode, status)

    def test_child_success(self):
        self.env['CHILD_EXIT'] = '0'
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('OK', result.stdout)

    def test_setup_failures_do_not_launch_tests(self):
        for fault in ('missing_archive', 'bad_archive', 'missing_core', 'mktemp', 'mkdir', 'partial_tar'):
            with self.subTest(fault=fault):
                self.make_archive('core/tests/__init__.py')
                self.env['SRC_TGZ'] = str(self.archive)
                prefix = ''
                if fault == 'missing_archive':
                    self.env['SRC_TGZ'] = str(self.root / 'absent')
                elif fault == 'bad_archive':
                    self.archive.write_text('invalid archive')
                elif fault == 'missing_core':
                    self.make_archive('other/file')
                elif fault == 'mktemp':
                    prefix = 'mktemp() { return 19; }\n'
                elif fault == 'mkdir':
                    prefix = 'mkdir() { return 18; }\n'
                elif fault == 'partial_tar':
                    prefix = 'tar() { touch "$REL/source/partial"; return 17; }\n'
                result = self.run_wrapper(prefix)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.started.exists())

    def test_missing_variables(self):
        for name in ('SRC_REV', 'SRC_TGZ'):
            value = self.env.pop(name)
            result = self.run_wrapper()
            self.env[name] = value
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.started.exists())

    def test_signal_cleans_tree_and_reaps_child(self):
        self.env['WAIT_CHILD'] = '1'
        self.env['IGNORE_TERM'] = '1'
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(signal=signum):
                self.started.unlink(missing_ok=True)
                process = subprocess.Popen(['bash', '-c', self.source()], env=self.env,
                                           text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    deadline = time.monotonic() + 5
                    while not self.started.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(self.started.exists())
                    child = int(self.started.read_text())
                    process.send_signal(signum)
                    process.communicate(timeout=20)
                    self.assertEqual(process.returncode, 128 + signum)
                    with self.assertRaises(ProcessLookupError):
                        os.kill(child, 0)
                    self.assert_clean()
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()

    def descendant_fixture(self, *, escaped=False, ignore=False, parent_exits=False):
        descendant = self.root / 'descendant.py'
        self.descendant_pid = self.root / 'descendant-pid'
        self.descendant_stopped = self.root / 'descendant-stopped'
        descendant.write_text("""import os, signal, time
from pathlib import Path
root = Path.cwd()
def stop(signum, frame):
    time.sleep(0.25)
    Path(os.environ['STOPPED']).write_text(str(root.exists()))
    raise SystemExit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if os.environ['DESC_IGNORE'] == '1' else stop)
Path(os.environ['DESC_PID']).write_text(str(os.getpid()))
time.sleep(30)
""")
        self.env.update(DESC_PID=str(self.descendant_pid), STOPPED=str(self.descendant_stopped),
                        DESC_IGNORE='1' if ignore else '0', DESC_SCRIPT=str(descendant),
                        DESC_ESCAPE='1' if escaped else '0', PARENT_EXIT='1' if parent_exits else '0')
        self.fake.write_text(f'#!{sys.executable}\n' + """import os, subprocess, sys, time
from pathlib import Path
subprocess.Popen([sys.executable, os.environ['DESC_SCRIPT']], start_new_session=os.environ['DESC_ESCAPE']=='1',
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
while not Path(os.environ['DESC_PID']).exists(): time.sleep(0.01)
Path(os.environ['STARTED']).write_text(str(os.getpid()))
if os.environ['PARENT_EXIT'] == '1': raise SystemExit(7)
time.sleep(30)
""")
        self.fake.chmod(0o700)

    def stop_fixture_descendant(self):
        if self.descendant_pid.exists():
            pid = int(self.descendant_pid.read_text())
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def assert_descendant_exited(self):
        pid = int(self.descendant_pid.read_text())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.01)
        self.fail('owned descendant still exists after supervised cleanup')

    def test_signals_stop_descendant_before_removing_tree(self):
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(signal=signum):
                self.started.unlink(missing_ok=True)
                self.descendant_fixture()
                process = subprocess.Popen(['bash', '-c', self.source()], env=self.env,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                             start_new_session=True)
                try:
                    deadline = time.monotonic() + 5
                    while not self.started.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(self.started.exists())
                    process.send_signal(signum)
                    _, stderr = process.communicate(timeout=20)
                    self.assertEqual(process.returncode, 128 + signum, stderr)
                    self.assertEqual(self.descendant_stopped.read_text(), 'True')
                    self.assert_descendant_exited()
                    self.assertIsNone(unrelated.poll())
                    self.assert_clean()
                finally:
                    if process.poll() is None:
                        process.kill(); process.communicate()
                    self.stop_fixture_descendant()
                    unrelated.terminate(); unrelated.wait(timeout=5)

    def test_parent_failure_still_stops_term_ignoring_descendant(self):
        self.descendant_fixture(ignore=True, parent_exits=True)
        try:
            result = self.run_wrapper()
            self.assertEqual(result.returncode, 7, result.stderr)
            self.assert_descendant_exited()
        finally:
            self.stop_fixture_descendant()

    def test_escaped_active_descendant_retains_tree_and_failure(self):
        self.descendant_fixture(escaped=True, ignore=True, parent_exits=True)
        try:
            result = subprocess.run(['bash', '-c', self.source()], env=self.env,
                                    text=True, capture_output=True, timeout=25)
            self.assertEqual(result.returncode, 7, result.stderr)
            self.assertIn('retained', result.stderr)
            trees = [p for p in self.gha.glob('core-tests.*') if p.is_dir()]
            self.assertEqual(len(trees), 1)
            self.assertTrue((trees[0] / 'source/core').exists())
            self.assertFalse((trees[0] / 'idle').exists())
            os.kill(int(self.descendant_pid.read_text()), 0)
        finally:
            self.stop_fixture_descendant()

    def test_incomplete_visibility_retains_tree_and_rejects_success(self):
        self.helper_suffix = b"\ndef assert_idle(source):\n    raise RuntimeError('fixture_visibility_unavailable')\n"
        self.make_archive('core/tests/__init__.py')
        self.env['CHILD_EXIT'] = '0'
        result = subprocess.run(['bash', '-c', self.source()], env=self.env,
                                text=True, capture_output=True, timeout=25)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('fixture_visibility_unavailable', result.stderr)
        trees = [p for p in self.gha.glob('core-tests.*') if p.is_dir()]
        self.assertEqual(len(trees), 1)
        self.assertFalse((trees[0] / 'idle').exists())
        self.assertEqual((self.sentinel / 'operator').read_text(), 'keep')

    def test_concurrent_runs_own_separate_trees(self):
        self.env['WAIT_CHILD'] = '1'
        processes = []
        try:
            for index in range(2):
                env = dict(self.env, STARTED=str(self.root / f'started-{index}'))
                processes.append(subprocess.Popen(['bash', '-c', self.source()], env=env,
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE))
            deadline = time.monotonic() + 5
            while not all((self.root / f'started-{i}').exists() for i in range(2)) and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(all((self.root / f'started-{i}').exists() for i in range(2)))
            self.assertEqual(len(list(self.gha.glob('core-tests.*'))), 3)  # two trees and operator log
            processes[0].terminate()
            _, cleanup_error = processes[0].communicate(timeout=20)
            self.assertEqual(len([p for p in self.gha.glob('core-tests.*') if p.is_dir()]), 1, cleanup_error.decode())
            processes[1].terminate()
            processes[1].communicate(timeout=20)
            self.assert_clean()
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()


if __name__ == '__main__':
    unittest.main()
