import os
import io
import json
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from benchmark import LinuxCollector, disk_bytes, run, teardown_group, main


class BenchmarkTest(unittest.TestCase):
    def test_proc_group_sum(self):
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            for pid, group, rss in [(7, 7, 3), (11, 7, 4), (12, 8, 100)]:
                p = proc / str(pid)
                p.mkdir()
                fields = ['S', '1', str(group)] + ['0'] * 8 + ['10', '5'] + ['0'] * 8 + [str(rss)]
                (p / 'stat').write_text(f'{pid} (name with spaces) ' + ' '.join(fields))
            c = LinuxCollector(proc)
            sample = c.sample(7)
            self.assertEqual(sample['rss_bytes'], 7 * c.page)
            self.assertEqual(sample['cpu_seconds'], 30 / c.hz)
            self.assertEqual(sample['processes'], 2)
            self.assertTrue(sample['complete'])

    def test_unreadable_and_malformed_entries_are_not_zero_success(self):
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            (proc / '10').mkdir()
            (proc / '10' / 'stat').write_text('malformed')
            (proc / '11').mkdir()
            with patch.object(Path, 'read_text', side_effect=[PermissionError(13, 'denied'), 'malformed']):
                sample = LinuxCollector(proc).sample(7)
            self.assertFalse(sample['complete'])
            self.assertEqual({error['error'] for error in sample['errors']},
                             {'PermissionError', 'IndexError', 'LeaderNotVisible'})
            self.assertIsNone(sample['processes'])
            self.assertIsNone(sample['rss_bytes'])
            self.assertIsNone(sample['cpu_seconds'])

    def test_teardown_checks_group_and_escalates_without_waiting_for_leader(self):
        proc = Mock(pid=123, returncode=None)
        now = [0.0]
        def sleep(seconds): now[0] += seconds
        with patch('benchmark.os.killpg') as kill:
            result = teardown_group(proc, grace_seconds=0.1, clock=lambda: now[0], sleeper=sleep)
        self.assertEqual(result['status'], 'SIGNALS_SENT')
        self.assertTrue(result['sigkill_sent'])
        kill.assert_any_call(123, signal.SIGTERM)
        kill.assert_any_call(123, signal.SIGKILL)
        self.assertTrue(all(call.args[0] == 123 for call in kill.call_args_list))
        proc.wait.assert_called_once_with(timeout=3)

    def test_reaped_leader_fails_closed(self):
        proc = Mock(pid=123, returncode=0)
        with patch('benchmark.os.killpg') as kill:
            result = teardown_group(proc)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertIn('already reaped', result['errors'][0])
        kill.assert_not_called()

    def test_teardown_signal_error_is_reported(self):
        proc = Mock(pid=123, returncode=None)
        with patch('benchmark.os.killpg', side_effect=PermissionError(1, 'denied')):
            result = teardown_group(proc)
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['errors'], ['PermissionError'])

    def test_proc_enumeration_failure_is_incomplete(self):
        sample = LinuxCollector(Path('/path/that/does/not/exist')).sample(7)
        self.assertFalse(sample['complete'])
        self.assertIsNone(sample['processes'])
        self.assertEqual(sample['errors'][0]['error'], 'FileNotFoundError')

    def test_empty_or_leader_missing_proc_is_incomplete(self):
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            collector = LinuxCollector(proc)
            for with_child in (False, True):
                if with_child:
                    child = proc / '11'
                    child.mkdir()
                    fields = ['S', '1', '7'] + ['0'] * 8 + ['10', '5'] + ['0'] * 8 + ['4']
                    (child / 'stat').write_text('11 (child) ' + ' '.join(fields))
                sample = collector.sample(7)
                self.assertFalse(sample['complete'])
                self.assertIn('LeaderNotVisible', [error['error'] for error in sample['errors']])
                for metric in ('processes', 'rss_bytes', 'cpu_seconds'):
                    self.assertIsNone(sample[metric])

    def test_exited_unreaped_leader_is_still_visible(self):
        with tempfile.TemporaryDirectory() as d:
            leader = Path(d) / '7'
            leader.mkdir()
            fields = ['Z', '1', '7'] + ['0'] * 8 + ['10', '5'] + ['0'] * 8 + ['0']
            (leader / 'stat').write_text('7 (leader) ' + ' '.join(fields))
            sample = LinuxCollector(Path(d)).sample(7)
            self.assertTrue(sample['complete'])
            self.assertEqual(sample['processes'], 1)

    def test_leader_must_match_pid_and_group(self):
        with tempfile.TemporaryDirectory() as d:
            leader = Path(d) / '7'
            leader.mkdir()
            for stat_pid, group in ((7, 8), (8, 7)):
                fields = ['S', '1', str(group)] + ['0'] * 8 + ['10', '5'] + ['0'] * 8 + ['3']
                (leader / 'stat').write_text(f'{stat_pid} (leader) ' + ' '.join(fields))
                sample = LinuxCollector(Path(d)).sample(7)
                self.assertFalse(sample['complete'])
                self.assertIsNone(sample['rss_bytes'])
                self.assertIn('LeaderNotVisible', [error['error'] for error in sample['errors']])

    def test_cli_records_environment_and_declared_workload(self):
        out = io.StringIO()
        with patch('benchmark.sys.platform', 'linux'), patch('benchmark.sys.argv',
                ['benchmark', '--workload', 'fixture-v1', '--browser-version', 'v1', '--', 'browser']), \
                patch('benchmark.run', return_value=[{'phase': 'cold', 'teardown': {'status': 'INCOMPLETE'}}]), patch('sys.stdout', out):
            self.assertEqual(main(), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data['status'], 'INCOMPLETE')
        self.assertEqual(data['workload']['id'], 'fixture-v1')
        self.assertEqual(data['workload']['browser_version'], 'v1')
        self.assertEqual(data['workload']['planned_phases'], ['cold', 'warm'])
        self.assertEqual(data['workload']['observed_executed_phases'], ['cold'])
        self.assertNotIn('phases', data['workload'])
        self.assertTrue(data['environment']['python'])

    def test_incomplete_teardown_stops_before_warm(self):
        collector = Mock()
        proc = Mock(pid=123, returncode=None)
        with patch('benchmark.subprocess.Popen', return_value=proc) as popen, \
                patch('benchmark.teardown_group', return_value={'status': 'INCOMPLETE', 'errors': []}):
            records = run(['fixture-browser'], collector, lambda p, d: {'status': 'PASS'}, 0)
        self.assertEqual([r['phase'] for r in records], ['cold'])
        popen.assert_called_once()

    def test_records_and_profile_reuse(self):
        class Collector:
            def sample(self, pgid): return {'processes': 1, 'rss_bytes': 10, 'cpu_seconds': 0}
        def action(proc, profile):
            f = profile / 'state'
            warm = f.exists()
            f.write_text('abc')
            return {'status': 'PASS', 'warm': warm}
        proc = Mock(pid=123, returncode=None)
        with patch('benchmark.subprocess.Popen', return_value=proc), \
                patch('benchmark.teardown_group', return_value={'status': 'SIGNALS_SENT', 'errors': []}):
            records = run(['fixture-browser'], Collector(), action, 0)
        self.assertEqual([r['phase'] for r in records], ['cold', 'warm'])
        self.assertEqual([r['action_outcome']['warm'] for r in records], [False, True])
        self.assertEqual(records[1]['profile_bytes'], 3)
        self.assertGreaterEqual(records[0]['action_latency_seconds'], 0)

    def test_disk_ignores_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / 'x').write_bytes(b'abc')
            (p / 'link').symlink_to(p / 'x')
            self.assertEqual(disk_bytes(p), 3)


if __name__ == '__main__': unittest.main()
