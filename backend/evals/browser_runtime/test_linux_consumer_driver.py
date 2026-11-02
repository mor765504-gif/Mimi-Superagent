"""Local boundary tests; these do not run Linux or a browser."""
import unittest
import json
import tempfile
import threading
import time
import sys
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
import linux_consumer_driver as d

class DriverBoundaryTest(unittest.TestCase):
    def test_short_prescribed_root_has_unix_socket_budget(self):
        budget = d.socket_path_budget(Path('/tmp/b.ABCDEFGH/t/b-abcdefgh'))
        self.assertTrue(budget['fits'])
        self.assertLessEqual(budget['projected_bytes'], budget['safe_max_bytes'])

    def test_deep_and_multibyte_roots_fail_before_launch(self):
        for root in (Path('/tmp/' + 'x' * 100), Path('/tmp/' + '界' * 30)):
            self.assertFalse(d.socket_path_budget(root)['fits'])
            with self.assertRaisesRegex(ValueError, 'socket path budget'):
                d.require_socket_budget(root)

    def test_socket_budget_exact_boundary(self):
        base = '/tmp/'
        overhead = d.socket_path_budget(Path(base + 'x'))['projected_bytes'] - 1
        good = Path(base + 'x' * (99 - overhead))
        self.assertEqual(d.socket_path_budget(good)['projected_bytes'], 99)
        self.assertTrue(d.socket_path_budget(good)['fits'])
        self.assertFalse(d.socket_path_budget(Path(str(good) + 'x'))['fits'])

    def test_failure_trace_retains_late_fatal_reason_in_private_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'trace.log'
            try:
                raise RuntimeError('prefix' * 100 + '\nFATAL: Socket path too long: /tmp/fixture/SingletonSocket')
            except RuntimeError as exc:
                outcome = d.record_failure(exc, path)
            self.assertIn('FATAL: Socket path too long', path.read_text())
            self.assertIn('Traceback', path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(outcome['diagnostic_path'], str(path))

    def test_oversized_trace_preserves_fatal_and_marks_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'trace.log'
            try:
                raise RuntimeError('a' * 150000 + '\nFATAL: Socket path too long\n' + 'b' * 150000)
            except RuntimeError as exc:
                outcome = d.record_failure(exc, path)
            self.assertTrue(outcome['diagnostic_truncated'])
            self.assertIn('FATAL: Socket path too long', path.read_text())
            self.assertLessEqual(path.stat().st_size, 262144)

    def test_main_rejects_overlong_before_any_browser_probe(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            manifest.write_text(json.dumps({'sha256': {'fixture': 'digest'}}))
            deep = Path(tmp) / ('x' * 100)
            deep.mkdir(mode=0o700)
            with patch.object(d.sys, 'platform', 'linux'), \
                    patch.object(d.sys, 'argv', ['driver', '--manifest', str(manifest), '--executable', '/browser']), \
                    patch.object(d, 'identities', return_value={'fixture': 'digest'}), \
                    patch.dict(d.os.environ, {'TMPDIR': str(deep)}), \
                    patch.object(d.subprocess, 'run') as probe, patch.object(d, 'run') as benchmark, \
                    patch.object(d.sys, 'stdout', output):
                self.assertEqual(d.main(), 2)
            report = json.loads(output.getvalue())
            self.assertEqual(report['status'], 'NOT_RUN')
            self.assertIn('socket path budget', report['reason'])
            self.assertFalse(report['singleton_socket_preflight']['fits'])
            self.assertTrue(Path(report['owned_profile_root']).is_dir())
            probe.assert_not_called()
            benchmark.assert_not_called()

    def test_missing_or_nonprivate_tmpdir_never_falls_back(self):
        with patch.dict(d.os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'TMPDIR'):
                d.prepare_private_root()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'shared'; path.mkdir(mode=0o755); path.chmod(0o755)
            with patch.dict(d.os.environ, {'TMPDIR': str(path)}), \
                    self.assertRaisesRegex(ValueError, 'owner-only'):
                d.prepare_private_root()

    def test_descendant_browser_in_new_session_and_owned_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); proc = root / 'proc'; proc.mkdir()
            owned = root / 'owned'; owned.mkdir()
            profile = owned / 'chrome-data'; profile.mkdir()
            executable = root / 'chrome'; executable.write_text('fixture')
            def add(pid, ppid, group, session, start, args):
                entry = proc / str(pid); entry.mkdir()
                fields = ['S', str(ppid), str(group), str(session)] + ['0'] * 15 + [str(start)] + ['0'] * 4
                (entry / 'stat').write_text(f'{pid} (test proc) ' + ' '.join(fields))
                (entry / 'cmdline').write_bytes(b'\0'.join(a.encode() for a in args) + b'\0')
            add(10, 1, 10, 10, 100, ['python'])
            add(11, 10, 10, 10, 101, ['node'])
            add(12, 11, 12, 12, 102, ['/opt/chrome', '--user-data-dir=' + str(profile)])
            add(13, 12, 12, 12, 103, ['/opt/chrome', '--type=renderer'])
            add(14, 1, 14, 14, 104, ['/opt/chrome', '--user-data-dir=' + str(profile)])
            (proc / '12' / 'exe').symlink_to(executable)
            result = d.descendant_snapshot(10, owned, proc=proc, executable=executable)
            self.assertEqual([p['pid'] for p in result['identities']], [10, 11, 12, 13])
            self.assertEqual(result['browser_processes'][0]['identity']['pid'], 12)
            self.assertEqual(result['browser_processes'][0]['user_data_dir'], str(profile))
            self.assertTrue(result['browser_processes'][0]['within_owned_root'])
            self.assertTrue(result['browser_processes'][0]['executable_matches'])
            self.assertEqual(result['browser_profile_evidence'], 'OBSERVED')
            self.assertEqual(result['coverage'], 'INCOMPLETE')

    def test_outside_profile_and_unreadable_descendant_are_not_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); proc = root / 'proc'; proc.mkdir(); owned = root / 'owned'; owned.mkdir()
            for pid, parent in ((10, 1), (11, 10), (12, 10)):
                entry = proc / str(pid); entry.mkdir()
                fields = ['S', str(parent), str(pid), str(pid)] + ['0'] * 15 + [str(pid)] + ['0'] * 4
                (entry / 'stat').write_text(f'{pid} (proc) ' + ' '.join(fields))
            (proc/'10'/'cmdline').write_bytes(b'python\0')
            (proc/'11'/'cmdline').write_bytes(b'chrome\0--user-data-dir=/outside\0')
            result = d.descendant_snapshot(10, owned, proc=proc)
            self.assertFalse(result['browser_processes'][0]['within_owned_root'])
            self.assertEqual(result['browser_profile_evidence'], 'INCOMPLETE')
            self.assertTrue(result['errors'])
            self.assertEqual(result['coverage'], 'INCOMPLETE')

    def test_cleanup_same_start_changed_group_remains_residual(self):
        with patch.object(d, 'read_identity', return_value={'pid': 7, 'start': 10, 'group': 8, 'session': 8}):
            audit = d.audit_identities([{'pid': 7, 'start': 10, 'group': 7, 'session': 7}])
        self.assertEqual(audit['entries'][0]['state'], 'RESIDUAL')

    def test_profile_symlink_escape_is_not_owned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); proc = root / 'proc'; proc.mkdir(); owned = root / 'owned'; owned.mkdir()
            outside = root / 'outside'; outside.mkdir()
            (owned / 'link').symlink_to(outside, target_is_directory=True)
            for pid, parent in ((10, 1), (11, 10)):
                entry = proc / str(pid); entry.mkdir()
                fields = ['S', str(parent), str(pid), str(pid)] + ['0'] * 15 + [str(pid)] + ['0'] * 4
                (entry / 'stat').write_text(f'{pid} (proc) ' + ' '.join(fields))
                (entry / 'cmdline').write_bytes(b'chrome\0' + (('--user-data-dir=' + str(owned / 'link')).encode() if pid == 11 else b'') + b'\0')
            result = d.descendant_snapshot(10, owned, proc=proc)
            self.assertFalse(result['browser_processes'][0]['within_owned_root'])

    def test_identity_binding_rejects_changed_copy(self):
        self.assertTrue(d.identity_matches({'x': 'abc'}, {'x': 'abc'}))
        self.assertFalse(d.identity_matches({'x': 'abc'}, {'x': 'def'}))
        self.assertFalse(d.identity_matches({'x': 'abc'}, {}))

    def test_cleanup_refuses_recycled_or_unverified_identity(self):
        with patch.object(d, 'read_identity', return_value={'pid': 7, 'start': 99, 'group': 7, 'session': 7}):
            audit = d.audit_identities([{'pid': 7, 'start': 10, 'group': 7, 'session': 7}])
        self.assertEqual(audit['status'], 'INCOMPLETE')
        self.assertEqual(audit['entries'][0]['state'], 'PID_REUSED')
        with patch.object(d, 'read_identity', side_effect=PermissionError()):
            self.assertEqual(d.audit_identities([{'pid': 7, 'start': 10, 'group': 7, 'session': 7}])['status'], 'INCOMPLETE')

    def test_result_never_promotes_incomplete(self):
        samples = [{'phase':'cold', 'action_outcome':{'status':'PASS'}, 'launch':{'complete':True}, 'idle':{'complete':True}, 'action':{'complete':True}, 'teardown':{'status':'SIGNALS_SENT'}}]
        self.assertEqual(d.overall_status(samples, {'status':'INCOMPLETE'}), 'INCOMPLETE')
        self.assertEqual(d.overall_status([], {'status':'PASS'}), 'INCOMPLETE')

    def test_action_handshake_returns_child_outcome_not_synthetic_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '123.ready').write_text('ready')
            def worker():
                deadline = time.monotonic() + 2
                while not (root / '123.go').exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                (root / '123.json').write_text(json.dumps({'status':'FAIL', 'steps': {'screenshot':'FAIL'}}))
            thread = threading.Thread(target=worker)
            thread.start()
            result = d.action(SimpleNamespace(pid=123), root)
            thread.join()
            self.assertEqual(result['status'], 'FAIL')
            self.assertEqual(result['steps']['screenshot'], 'FAIL')


class FixtureBoundaryTest(unittest.IsolatedAsyncioTestCase):
    async def test_launch_failure_retains_trace_and_reports_path(self):
        bundle = Path(__file__).resolve().parents[2] / 'work/d03/BR04/epoch5/output/bundle'
        if not (bundle / 'manifest.json').exists():
            self.skipTest('frozen bundle required for contract fixture boundary')
        sys.path.insert(0, str(bundle))
        sys.path.insert(0, str(bundle / 'core'))
        from adapters.browser_runtime.engine import BrowserEngine
        error = RuntimeError('x' * 400 + '\nFATAL: Socket path too long')
        with tempfile.TemporaryDirectory() as directory, patch.object(d, 'ROOT', bundle), \
                patch.object(BrowserEngine, 'launch', AsyncMock(side_effect=error)):
            result_file = Path(directory) / 'result.json'
            await d.perform('/fake/browser', Path(directory), result_file)
            result = json.loads(result_file.read_text())
            self.assertEqual(result['status'], 'FAIL')
            self.assertIn('FATAL: Socket path too long', Path(result['diagnostic_path']).read_text())
            self.assertFalse(result['diagnostic_truncated'])

    async def test_real_bound_session_with_fake_engine_port(self):
        bundle = Path(__file__).resolve().parents[2] / 'work/d03/BR04/epoch5/output/bundle'
        if not (bundle / 'manifest.json').exists():
            self.skipTest('frozen bundle required for contract fixture boundary')
        sys.path.insert(0, str(bundle))
        sys.path.insert(0, str(bundle / 'core'))
        from adapters.browser_runtime.engine import BrowserEngine
        label = SimpleNamespace(inner_text=AsyncMock(return_value='BR01 synthetic local fixture'))
        target = SimpleNamespace(get_attribute=AsyncMock(return_value='yes'),
                                 evaluate=AsyncMock(return_value={'value':'A', 'key':'A'}))
        engine = SimpleNamespace(_page=SimpleNamespace(locator=lambda s: label if s == '#label' else target),
                                 navigate=AsyncMock(), screenshot=AsyncMock(return_value=b'\x89PNG\r\n\x1a\nfixture'),
                                 click=AsyncMock(), key=AsyncMock(), close=AsyncMock())
        with tempfile.TemporaryDirectory() as directory, patch.object(d, 'ROOT', bundle), \
                patch.object(BrowserEngine, 'launch', AsyncMock(return_value=engine)), \
                patch.object(d, 'descendant_snapshot', return_value={'identities':[], 'errors':[], 'browser_processes':[], 'coverage':'INCOMPLETE'}):
            result_file = Path(directory) / 'result.json'
            await d.perform('/fake/browser', Path(directory), result_file)
            result = json.loads(result_file.read_text())
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(set(result['steps']), {'launch', 'navigate_readiness', 'screenshot', 'coordinate_input', 'keyboard_input', 'close'})
        engine.navigate.assert_awaited_once()
        engine.click.assert_awaited_once_with(100, 120)
        engine.key.assert_awaited_once_with('A')
        engine.close.assert_awaited_once()

if __name__ == '__main__': unittest.main()
