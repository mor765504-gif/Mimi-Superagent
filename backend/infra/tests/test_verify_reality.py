"""Offline REALITY verifier contracts. Every process/network boundary is stubbed."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location('verify_reality', Path(__file__).parents[1] / 'scripts/verify-reality.py')
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def credentials():
    return {'users': [{'name': 'alice-ai', 'uuid': '00000000-0000-4000-8000-000000000001'},
                      {'name': 'ops_user', 'uuid': '00000000-0000-4000-8000-000000000002'}],
            'reality': {'server_name': 'fixture.invalid', 'public_key': 'FAKE', 'short_id': 'FAKE'}}


class RealityVerifierTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.client.pid = 12345
        self.client.poll.return_value = None
        self.client.stdin = io.StringIO()
        self.cred = credentials()

    def probe(self, result=None, readiness=None, owned=True):
        result = result or subprocess.CompletedProcess([], 0, '200', '')
        with patch.object(helper, 'listener_inodes', return_value=set()), \
                patch.object(helper.subprocess, 'Popen', return_value=self.client), \
                patch.object(helper, 'wait_ready', side_effect=readiness), \
                patch.object(helper, 'owns_listener', return_value=owned), \
                patch.object(helper.subprocess, 'run', return_value=result) as curl:
            helper.verify_user(self.cred['users'][0], self.cred['reality'], 11080)
            return curl

    def test_success_forces_socks_and_disables_curlrc_and_no_proxy(self):
        with patch.dict(os.environ, {'NO_PROXY': '*', 'no_proxy': '*', 'HTTPS_PROXY': 'fixture'}):
            curl = self.probe()
        args = curl.call_args.args[0]
        self.assertEqual(args[:2], ['curl', '-q'])
        self.assertEqual(args[args.index('--noproxy') + 1], '')
        self.assertEqual(args[args.index('--proxy') + 1], 'socks5h://127.0.0.1:11080')
        self.assertFalse(any(k.lower().endswith('_proxy') for k in curl.call_args.kwargs['env']))
        self.client.terminate.assert_called_once()
        self.client.wait.assert_called_once_with(timeout=5)

    def test_curl_failure_http_failure_and_lost_owner_propagate(self):
        for rc, status, owned in ((7, '', True), (0, '407', True), (0, '000', True), (0, '200', False)):
            with self.subTest(rc=rc, status=status, owned=owned):
                self.client.stdin = io.StringIO()
                with self.assertRaises(RuntimeError):
                    self.probe(subprocess.CompletedProcess([], rc, status, ''), owned=owned)
        self.assertEqual(self.client.terminate.call_count, 4)

    def test_dead_or_unready_client_never_runs_curl(self):
        with patch.object(helper, 'listener_inodes', return_value=set()), \
                patch.object(helper.subprocess, 'Popen', return_value=self.client), \
                patch.object(helper, 'wait_ready', side_effect=RuntimeError('readiness failed')), \
                patch.object(helper.subprocess, 'run') as curl:
            with self.assertRaisesRegex(RuntimeError, 'readiness'):
                helper.verify_user(self.cred['users'][0], self.cred['reality'], 11080)
            curl.assert_not_called()
        self.client.wait.assert_called_once_with(timeout=5)

    def test_port_collision_never_starts_client(self):
        with patch.object(helper, 'listener_inodes', return_value={'occupied'}), \
                patch.object(helper.subprocess, 'Popen') as start:
            with self.assertRaisesRegex(RuntimeError, 'occupied'):
                helper.verify_user(self.cred['users'][0], self.cred['reality'], 11080)
            start.assert_not_called()

    def test_readiness_detects_actual_exit_and_timeout(self):
        self.client.poll.return_value = 23
        self.client.returncode = 23
        with self.assertRaisesRegex(RuntimeError, 'exit 23'):
            helper.wait_ready(self.client, 11080)
        self.client.poll.return_value = None
        with patch.object(helper.time, 'monotonic', side_effect=[0, 0, 6]), \
                patch.object(helper.time, 'sleep'), patch.object(helper, 'owns_listener', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                helper.wait_ready(self.client, 11080)

    def test_cleanup_kills_and_reaps_with_bounded_waits(self):
        self.client.wait.side_effect = [subprocess.TimeoutExpired('fixture', 5), 0]
        helper.stop_client(self.client)
        self.client.kill.assert_called_once()
        self.assertEqual([c.kwargs['timeout'] for c in self.client.wait.call_args_list], [5, 5])

    def test_proc_readiness_matches_owned_socket_inode(self):
        fd = MagicMock()
        fd.readlink.return_value = Path('socket:[42]')
        with patch.object(helper, 'listener_inodes', return_value={'42'}), \
                patch.object(Path, 'iterdir', return_value=iter([fd])):
            self.assertTrue(helper.owns_listener(self.client, 11080))
        with patch.object(helper, 'listener_inodes', return_value={'99'}), \
                patch.object(Path, 'iterdir', return_value=iter([fd])):
            self.assertFalse(helper.owns_listener(self.client, 11080))

    def test_child_exit_during_fd_scan_is_unready(self):
        with patch.object(helper, 'listener_inodes', return_value={'42'}), \
                patch.object(Path, 'iterdir', side_effect=FileNotFoundError()):
            self.assertFalse(helper.owns_listener(self.client, 11080))

    def test_proc_listener_parser_includes_ipv6_and_wildcard_collisions(self):
        # No socket is created. This is a textual /proc fixture.
        header = 'sl local_address rem_address st tx_queue tr retrnsmt uid timeout inode\n'
        row = '0: 00000000:2B48 00000000:0000 0A 0:0 00:0 0 0 0 42\n'
        with patch.object(Path, 'read_text', side_effect=[header + row, header + row.replace('42', '99')]):
            self.assertEqual(helper.listener_inodes(11080), {'42', '99'})

    def run_main(self, cred, verifier):
        with patch('builtins.open', return_value=io.StringIO(json.dumps(cred))), \
                patch.object(helper, 'verify_user', side_effect=verifier) as verify, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return helper.main(), verify

    def test_main_accepts_nondigit_names_assigns_distinct_ports_and_aggregates(self):
        rc, verify = self.run_main(self.cred, [RuntimeError('rejected auth'), None])
        self.assertEqual(rc, 1)
        self.assertEqual([call.args[2] for call in verify.call_args_list], [11080, 11081])
        rc, _ = self.run_main(self.cred, [None, None])
        self.assertEqual(rc, 0)

    def test_main_rejects_malformed_credentials_before_processes(self):
        for cred in ({}, dict(self.cred, users=[]), dict(self.cred, users=[{'name': 'alice', 'uuid': 'bad'}])):
            rc, verify = self.run_main(cred, None)
            self.assertEqual(rc, 1)
            verify.assert_not_called()

    def test_timeout_and_broken_pipe_still_reap_client(self):
        with patch.object(helper, 'listener_inodes', return_value=set()), \
                patch.object(helper.subprocess, 'Popen', return_value=self.client), \
                patch.object(helper, 'wait_ready'), \
                patch.object(helper.subprocess, 'run', side_effect=subprocess.TimeoutExpired('curl', 25)):
            with self.assertRaises(subprocess.TimeoutExpired):
                helper.verify_user(self.cred['users'][0], self.cred['reality'], 11080)
        self.client.wait.assert_called_once_with(timeout=5)

    def test_missing_ipv6_proc_table_keeps_ipv4_verification(self):
        header = 'sl local_address rem_address st tx_queue tr retrnsmt uid timeout inode\n'
        row = '0: 0100007F:2B48 00000000:0000 0A 0:0 00:0 0 0 0 42\n'
        with patch.object(Path, 'read_text', side_effect=[header + row, FileNotFoundError()]):
            self.assertEqual(helper.listener_inodes(11080), {'42'})

    def test_main_normal_entry_propagates_failed_actual_probe(self):
        self.cred['users'] = self.cred['users'][:1]
        with patch('builtins.open', return_value=io.StringIO(json.dumps(self.cred))), \
                patch.object(helper, 'listener_inodes', return_value=set()), \
                patch.object(helper.subprocess, 'Popen', return_value=self.client), \
                patch.object(helper, 'wait_ready'), \
                patch.object(helper.subprocess, 'run', return_value=subprocess.CompletedProcess([], 7, '', '')), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(helper.main(), 1)
        self.client.wait.assert_called_once_with(timeout=5)

    def test_broken_pipe_still_reaps_client(self):
        self.client.stdin = MagicMock()
        self.client.stdin.write.side_effect = BrokenPipeError('fixture')
        with patch.object(helper, 'listener_inodes', return_value=set()), \
                patch.object(helper.subprocess, 'Popen', return_value=self.client):
            with self.assertRaises(BrokenPipeError):
                helper.verify_user(self.cred['users'][0], self.cred['reality'], 11080)
        self.client.stdin.close.assert_called_once()
        self.client.wait.assert_called_once_with(timeout=5)


if __name__ == '__main__':
    unittest.main()
