import base64
import importlib.util
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('mts_launcher', HERE / 'launcher.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
REAL_POPEN = subprocess.Popen


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError('fixture condition did not become true')
        time.sleep(.01)


class LauncherCancelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'state'
        self.state.mkdir()
        self.results = []
        self.errors = []
        self.children = []
        self.threads = []
        self.addCleanup(self.cleanup_children)

    def cleanup_children(self):
        for child in self.children:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=3)
        for thread in self.threads:
            thread.join(timeout=3)

    def invoke(self, verb, token):
        command = f'{verb} {token}'
        if verb == 'run':
            command += ' 3 ' + base64.b64encode(b'fixture').decode()
        with patch.dict(os.environ, SSH_ORIGINAL_COMMAND=command):
            return launcher.main()

    def start(self, token, gate=None, descendant=False):
        ready = self.root / (token + '.ready')
        artifact = self.root / (token + '.late')
        armed = self.root / (token + '.armed')
        if not gate: armed.touch()
        script = ('from pathlib import Path; import time; '
                  f'Path({str(ready)!r}).write_text("ready")\n'
                  f'while not Path({str(armed)!r}).exists(): time.sleep(.01)\n'
                  f'time.sleep(.6); Path({str(artifact)!r}).write_text("late")')
        if descendant:
            script = ('import subprocess, sys; from pathlib import Path; '
                      f'p = subprocess.Popen([sys.executable, "-c", {script!r}]); '
                      f'Path({str(self.root / (token + ".descendant"))!r}).write_text(str(p.pid)); '
                      'p.wait()')

        def spawn(*args, **kwargs):
            child = REAL_POPEN([sys.executable, '-c', script], start_new_session=True)
            self.children.append(child)
            if gate:
                wait_until(ready.exists)
                gate.wait(3)
                armed.touch()
            return child

        # Only substitute the isolation command: lifecycle/state code stays real.
        def run():
            try:
                with patch.object(launcher.subprocess, 'Popen', side_effect=spawn):
                    self.results.append(self.invoke('run', token))
            except BaseException as exc:
                self.errors.append(exc)

        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()
        return thread, ready, artifact

    def assert_stopped(self, thread, artifact):
        thread.join(4)
        self.assertFalse(thread.is_alive(), 'launcher did not finish')
        self.assertFalse(self.errors, self.errors)
        self.assertTrue(all(p.returncode is not None for p in self.children))
        for child in self.children:
            with self.assertRaises(ProcessLookupError):
                os.kill(child.pid, 0)
        time.sleep(.7)  # Beyond the fixture's write deadline: no surviving delayed work.
        self.assertFalse(artifact.exists(), 'cancelled child produced delayed output')

    def test_cancel_before_start_prevents_spawn_and_repeated_cancel_is_safe(self):
        token = 'a' * 32
        with patch.object(launcher, 'STATE', self.state):
            self.assertEqual(self.invoke('cancel', token), 0)
            self.assertEqual(self.invoke('cancel', token), 0)
            thread, ready, artifact = self.start(token)
            self.assert_stopped(thread, artifact)
            self.assertFalse(ready.exists())
            self.assertEqual(self.invoke('cancel', token), 0)
            # Tokens stay single-use after cancellation; a replay cannot spawn.
            self.assertEqual(launcher.run_command(token, [sys.executable, '-c', 'pass'], 3), 64)
            self.assertFalse(list(self.state.glob('*.pid')))

    def test_cancel_in_spawn_publication_window_is_not_lost(self):
        token = 'b' * 32
        gate = threading.Event()
        self.addCleanup(gate.set)
        with patch.object(launcher, 'STATE', self.state):
            thread, ready, artifact = self.start(token, gate)
            wait_until(ready.exists)
            finished = threading.Event()
            receipts = []
            def cancel():
                receipts.append(self.invoke('cancel', token))
                finished.set()
            canceller = threading.Thread(target=cancel)
            self.threads.append(canceller)
            canceller.start()
            wait_until(lambda: finished.is_set() or (self.state / (token + '.cancel')).exists())
            gate.set()
            canceller.join(4)
            self.assertEqual(receipts, [0])
            self.assert_stopped(thread, artifact)
            self.assertEqual(self.invoke('cancel', token), 0)

    def test_running_cancel_kills_process_group_and_late_cancel_is_safe(self):
        token = 'c' * 32
        with patch.object(launcher, 'STATE', self.state):
            thread, ready, artifact = self.start(token, descendant=True)
            wait_until(ready.exists)
            self.assertEqual(self.invoke('cancel', token), 0)
            self.assert_stopped(thread, artifact)
            descendant = int((self.root / (token + '.descendant')).read_text())
            wait_until(lambda: self.process_gone(descendant))
            self.assertEqual(self.invoke('cancel', token), 0)
            self.assertEqual(self.invoke('cancel', token), 0)
            self.assertFalse(list(self.state.glob('*.pid')))

    @staticmethod
    def process_gone(pid):
        try: os.kill(pid, 0)
        except ProcessLookupError: return True
        return False

    def direct_run(self, token, script, seconds=3):
        results = []
        # Keep a same-group descendant through the leader's natural exit. This
        # both tests descendant cleanup and avoids macOS sandbox EPERM for an
        # already-empty group (Linux reports ESRCH for that case).
        keeper = self.root / (token + '.keeper')
        script = ('import subprocess, sys; from pathlib import Path; '
                  'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"]); '
                  f'Path({str(keeper)!r}).write_text(str(p.pid)); ' + script)
        def run():
            try:
                results.append(launcher.run_command(token, [sys.executable, '-c', script], seconds))
            except BaseException as exc:
                self.errors.append(exc)
        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()
        return thread, results

    def test_two_tokens_cancel_independently_without_killing_other_work(self):
        tokens = ('d' * 32, 'e' * 32)
        ready = [self.root / (t + '.ready') for t in tokens]
        output = [self.root / (t + '.late') for t in tokens]
        release = self.root / 'release-second'
        def script(index):
            prefix = ('import os, time; from pathlib import Path; '
                      f'Path({str(ready[index])!r}).write_text(str(os.getpid()))\n')
            delay = ('time.sleep(.6)\n' if index == 0 else
                     f'while not Path({str(release)!r}).exists(): time.sleep(.01)\n')
            return prefix + delay + f'Path({str(output[index])!r}).write_text("done")'
        with patch.object(launcher, 'STATE', self.state):
            first, result1 = self.direct_run(tokens[0], script(0))
            second, result2 = self.direct_run(tokens[1], script(1))
            wait_until(lambda: all(p.exists() for p in ready))
            self.assertEqual(launcher.cancel_command(tokens[0]), 0)
            first.join(3)
            self.assertEqual(result1, [130])
            self.assertTrue(self.process_gone(int(ready[0].read_text())))
            self.assertFalse(self.process_gone(int(ready[1].read_text())))
            release.touch()
            second.join(3)
            self.assertEqual(result2, [0])
            self.assertTrue(output[1].exists())
            for t in tokens:
                wait_until(lambda t=t: self.process_gone(int((self.root / (t + '.keeper')).read_text())))
            time.sleep(.7)
            self.assertFalse(output[0].exists())
            self.assertFalse(self.errors, self.errors)

    def test_natural_exit_cleans_descendants_before_late_cancel(self):
        token = 'f' * 32
        output = self.root / 'descendant-late'
        ready = self.root / 'descendant-ready'
        child_script = ('import os, time; from pathlib import Path; '
                        f'Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(.6); '
                        f'Path({str(output)!r}).touch()')
        parent_script = ('import subprocess, sys, time; from pathlib import Path; '
                         f'subprocess.Popen([sys.executable, "-c", {child_script!r}])\n'
                         f'while not Path({str(ready)!r}).exists(): time.sleep(.01)\n')
        with patch.object(launcher, 'STATE', self.state):
            thread, results = self.direct_run(token, parent_script)
            thread.join(3)
            self.assertEqual(results, [0])
            self.assertFalse(self.errors, self.errors)
            self.assertEqual(launcher.cancel_command(token), 0)
            time.sleep(.7)
            self.assertFalse(output.exists())
            wait_until(lambda: self.process_gone(int(ready.read_text())))

    def test_cancel_at_exit_waits_for_reaping_acknowledgement(self):
        token = '1' * 32
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        real_finish = launcher.finish
        real_flock = launcher.fcntl.flock
        cancel_attempted = threading.Event()
        def flock(fd, operation):
            if threading.current_thread().name == 'exit-canceller' and operation == launcher.fcntl.LOCK_EX:
                cancel_attempted.set()
            return real_flock(fd, operation)
        def finish(value):
            entered.set()
            release.wait(3)
            real_finish(value)
        with patch.object(launcher, 'STATE', self.state), patch.object(launcher, 'finish', side_effect=finish), \
             patch.object(launcher.fcntl, 'flock', side_effect=flock):
            thread, results = self.direct_run(token, 'pass')
            self.assertTrue(entered.wait(3))
            cancelled = []
            canceller = threading.Thread(target=lambda: cancelled.append(launcher.cancel_command(token)),
                                         name='exit-canceller')
            self.threads.append(canceller)
            canceller.start()
            self.assertTrue(cancel_attempted.wait(3))
            self.assertEqual(cancelled, [])
            release.set()
            thread.join(3); canceller.join(3)
            self.assertEqual(results, [0])
            self.assertEqual(cancelled, [0])
            self.assertFalse(self.errors, self.errors)

    def test_cancel_timeout_keeps_request_for_delayed_spawn(self):
        token = '2' * 32
        gate = threading.Event()
        self.addCleanup(gate.set)
        with patch.object(launcher, 'STATE', self.state):
            thread, ready, artifact = self.start(token, gate)
            wait_until(ready.exists)
            with patch.object(launcher.sys, 'stderr', io.StringIO()) as error:
                self.assertEqual(launcher.cancel_command(token, timeout=.05), 75)
                self.assertIn('UNCONFIRMED', error.getvalue())
            gate.set()
            self.assert_stopped(thread, artifact)
            self.assertEqual(launcher.cancel_command(token), 0)

    def test_wall_timeout_kills_real_group_without_delayed_output(self):
        token = '6' * 32
        ready = self.root / 'timeout-ready'
        artifact = self.root / 'timeout-late'
        script = ('import os, time; from pathlib import Path; '
                  f'Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(1.5); '
                  f'Path({str(artifact)!r}).touch()')
        with patch.object(launcher, 'STATE', self.state), patch.object(launcher.sys, 'stderr', io.StringIO()) as error:
            thread, results = self.direct_run(token, script, seconds=0)
            thread.join(3)
            self.assertEqual(results, [124])
            self.assertFalse(self.errors, self.errors)
            self.assertIn('MTS_SANDBOX_TIMEOUT', error.getvalue())
            self.assertTrue(self.process_gone(int(ready.read_text())))
            time.sleep(.7)
            self.assertFalse(artifact.exists())

    def test_cancel_control_in_separate_local_process_waits_for_actual_exit(self):
        token = '7' * 32
        ready = self.root / 'cross-process-ready'
        output = self.root / 'cross-process-late'
        script = ('import os, time; from pathlib import Path; '
                  f'Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(1.2); '
                  f'Path({str(output)!r}).touch()')
        control = ('import importlib.util, sys; from pathlib import Path; '
                   f's = importlib.util.spec_from_file_location("launcher", {str((HERE / "launcher.py").resolve())!r}); '
                   'm = importlib.util.module_from_spec(s); s.loader.exec_module(m); '
                   f'm.STATE = Path({str(self.state)!r}); sys.exit(m.cancel_command({token!r}))')
        with patch.object(launcher, 'STATE', self.state):
            thread, results = self.direct_run(token, script)
            wait_until(ready.exists)
            receipt = subprocess.run([sys.executable, '-c', control], capture_output=True, timeout=3)
            self.assertEqual(receipt.returncode, 0, receipt.stderr)
            self.assertTrue(self.process_gone(int(ready.read_text())))
            thread.join(3)
            self.assertEqual(results, [130])
            self.assertFalse(self.errors, self.errors)
            time.sleep(1.3)
            self.assertFalse(output.exists())

    def test_stale_pid_does_not_kill_unrelated_process_or_report_completion(self):
        token = '8' * 32
        output = self.root / 'unrelated-output'
        child = REAL_POPEN([sys.executable, '-c',
                           'import time; from pathlib import Path; time.sleep(.2); '
                           f'Path({str(output)!r}).touch()'], start_new_session=True)
        self.children.append(child)
        (self.state / (token + '.pid')).write_text(str(child.pid))
        with patch.object(launcher, 'STATE', self.state), patch.object(launcher.sys, 'stderr', io.StringIO()) as error:
            self.assertEqual(launcher.cancel_command(token, timeout=.05), 75)
            self.assertIn('UNCONFIRMED', error.getvalue())
            self.assertEqual(child.wait(timeout=3), 0)
            self.assertTrue(output.exists())

    def test_expired_state_is_pruned_but_active_tokens_are_preserved(self):
        stale = '3' * 32
        live = '4' * 32
        old = time.time() - 7200
        for suffix in ('.pid', '.cancel', '.done'):
            path = self.state / (stale + suffix)
            path.touch(); os.utime(path, (old, old))
        pending = self.state / (live + '.cancel')
        pending.touch(); os.utime(pending, (old, old))
        (self.state / (live + '.pid')).write_text('starting')
        with patch.object(launcher, 'STATE', self.state):
            self.assertEqual(launcher.cancel_command('5' * 32), 0)
            self.assertFalse(list(self.state.glob(stale + '.*')))
            self.assertTrue(pending.exists())
            self.assertTrue((self.state / (live + '.pid')).exists())
            self.assertEqual(launcher.run_command('5' * 32, [sys.executable, '-c', 'pass'], 3), 130)
            self.assertFalse((self.state / ('5' * 32 + '.cancel')).exists())
            self.assertFalse((self.state / ('5' * 32 + '.pid')).exists())


if __name__ == '__main__':
    unittest.main()
