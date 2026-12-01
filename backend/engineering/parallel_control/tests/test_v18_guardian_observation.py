"""Isolated guardian fault injection; no native attempt or ledger is modified."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from engineering.parallel_control import supervisor as module
from engineering.parallel_control.contracts import ProcessRef, from_wire, to_wire
from engineering.parallel_control.runners import RunnerBinding


class ObservationBoundary(Exception):
    """Stop an intentionally unresolved guardian at the test observation bound."""


class GuardianObservationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='v18-guardian-')
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name)
        self.binding = RunnerBinding(runner_ref='synthetic', kind='synthetic',
            argv=(sys.executable, '-c', 'pass'), cwd=self.path,
            model_id='synthetic', effort='test',
            cancel_grants=('cancel-test',))
        module._write(self.path / 'starting.json', dict(start_token='original-token',
            boot_identity='test-boot', binding=module._manifest(self.binding)))
        self.child = Mock(pid=100)
        self.phase = 0

    def identity(self, pid):
        if pid == 100:
            return 'root-start' if self.phase <= 1 else None
        if pid == 200:
            return 'descendant-start' if self.phase < 4 else None
        return 'guardian-start'

    def tree(self):
        return json.loads((self.path / 'tree.json').read_text())

    def test_transient_timeout_retains_identity_until_fresh_table_recovers(self):
        self.child.poll.side_effect = [None, 0, 0]

        def sample():
            self.phase += 1
            if self.phase == 1:
                return {100: (1, 100), 200: (100, 200)}
            if self.phase == 2:
                # The root has exited, but this failed observation must neither
                # prune its identity nor forget the descendant's new session.
                self.assertEqual(self.tree(), {'100': 'root-start', '200': 'descendant-start'})
                raise subprocess.TimeoutExpired(['/bin/ps'], 2)
            if self.phase == 3:
                self.assertEqual(self.tree(), {'100': 'root-start', '200': 'descendant-start'})
                self.assertEqual(self.child.poll.call_count, 1)
                self.assertFalse((self.path / 'terminal.json').exists())
                return {200: (1, 200)}  # Reparented, outside the root's group.
            self.assertEqual(self.tree(), {'200': 'descendant-start'})
            self.assertFalse((self.path / 'terminal.json').exists())
            return {}

        with patch.object(module, 'boot_identity', return_value='test-boot'), \
                patch.object(module, '_identity', side_effect=self.identity), \
                patch.object(module.subprocess, 'Popen', return_value=self.child) as spawn, \
                patch.object(module, '_table', side_effect=sample), \
                patch.object(module.time, 'sleep'), \
                patch.object(module, '_signal_checked') as send:
            module._guard(self.path)
            spawn.assert_called_once()
            send.assert_not_called()
        self.assertEqual(self.phase, 4)
        self.assertEqual(self.child.poll.call_count, 3)
        terminal = module._read(self.path / 'terminal.json')
        self.assertEqual(terminal['state'], 'EXITED')
        self.assertEqual(terminal['exit_code'], 0)
        self.assertEqual(terminal['process_ref'], module._read(self.path / 'running.json')['process_ref'])
        self.assertEqual(self.tree(), {})

    def test_persistent_observation_failure_never_confirms_exit_or_respawns(self):
        self.child.poll.return_value = 0

        def sample():
            self.phase += 1
            if self.phase == 1:
                return {100: (1, 100), 200: (100, 200)}
            raise subprocess.TimeoutExpired(['/bin/ps'], 2)

        def pause(_):
            if self.phase == 1:
                self.retained_tree = (self.path / 'tree.json').read_bytes()
                running = module._read(self.path / 'running.json')
                module._write(self.path / 'cancel.json',
                    {'process_ref': running['process_ref'], 'grant_ref': 'cancel-test'})
            if self.phase == 6:
                raise ObservationBoundary()

        with patch.object(module, 'boot_identity', return_value='test-boot'), \
                patch.object(module, '_identity', side_effect=self.identity) as identities, \
                patch.object(module.subprocess, 'Popen', return_value=self.child) as spawn, \
                patch.object(module, '_table', side_effect=sample), \
                patch.object(module.time, 'sleep', side_effect=pause), \
                patch.object(module, '_signal_checked') as send:
            with self.assertRaises(ObservationBoundary):
                module._guard(self.path)
            # Five failed samples never recheck/prune known identities, poll the
            # exited root, act on cancellation, or create terminal evidence.
            self.assertEqual(identities.call_count, 4)
            self.assertEqual(self.child.poll.call_count, 1)
            self.assertEqual((self.path / 'tree.json').read_bytes(), self.retained_tree)
            self.assertFalse((self.path / 'terminal.json').exists())
            process = from_wire(ProcessRef, module._read(self.path / 'running.json')['process_ref'])
            owner = object.__new__(module.Supervisor)
            owner._find = Mock(return_value=self.path)
            observed = owner.inspect(process)
            self.assertEqual(observed.state, 'UNKNOWN')
            self.assertFalse(observed.confirmed_terminal)
            # Even a duplicate guardian cannot replay an unresolved launch.
            module._guard(self.path)
            spawn.assert_called_once()
            send.assert_not_called()
        self.assertEqual(self.phase, 6)
        self.assertEqual(to_wire(process)['start_token'], 'original-token')


if __name__ == '__main__':
    unittest.main()
