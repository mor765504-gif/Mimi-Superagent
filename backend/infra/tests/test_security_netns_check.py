"""Unit tests for security_netns_check.py CLI and platform logic."""
import subprocess
import sys
import unittest
from unittest.mock import patch
import security_netns_check as helper
import io
import contextlib


class TestSecurityNetnsCheckCLI(unittest.TestCase):
    def test_refuse_root_uid_0(self):
        proc = subprocess.run(
            [sys.executable, "infra/scripts/security_netns_check.py", "--uid", "0"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("root UID 0 is strictly forbidden", proc.stderr)

    def test_refuse_negative_uid(self):
        proc = subprocess.run(
            [sys.executable, "infra/scripts/security_netns_check.py", "--uid", "-5"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("root UID 0 is strictly forbidden", proc.stderr)

    def test_dry_run_or_platform_check_on_darwin(self):
        proc = subprocess.run(
            [sys.executable, "infra/scripts/security_netns_check.py", "--dry-run"],
            capture_output=True,
            text=True,
        )
        if sys.platform != "linux":
            self.assertEqual(proc.returncode, 0)
            self.assertIn("table inet assisthub_security", proc.stdout)


class NetnsOwnershipTests(unittest.TestCase):
    def run_helper(self, args, fake):
        with patch.object(sys, 'argv', ['netns'] + args), patch.object(sys, 'platform', 'linux'), \
                patch.object(helper.os, 'geteuid', return_value=0), \
                patch.object(helper.shutil, 'which', return_value='/stub'), \
                patch.object(helper.subprocess, 'run', side_effect=fake) as calls, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return helper.main(), calls

    def test_dry_run_has_zero_commands(self):
        rc, calls = self.run_helper(['--dry-run'], AssertionError('no commands permitted'))
        self.assertEqual(rc, 0)
        calls.assert_not_called()

    def test_dry_run_validates_inputs(self):
        for args in (['--proxy-port', '0'], ['--proxy-ip', 'bad'], ['--timeout', '0'],
                     ['--netns-name', '../bad']):
            with self.subTest(args=args):
                rc, calls = self.run_helper(['--dry-run'] + args, AssertionError('no commands'))
                self.assertEqual(rc, 1)
                calls.assert_not_called()

    def test_failed_acquisition_never_cleans(self):
        for failure in (subprocess.CalledProcessError(1, ['ip']),
                        subprocess.TimeoutExpired(['ip'], 1), OSError('fixture')):
            rc, calls = self.run_helper(['--allow-test-run'], failure)
            self.assertEqual(rc, 1)
            self.assertEqual(calls.call_count, 1)

    def test_owned_cleanup_is_bounded_on_success_and_failure(self):
        for fail_at in (None, 2, 3, 4, 5, 6, 7):
            with self.subTest(fail_at=fail_at):
                count = 0
                def fake(argv, **kw):
                    nonlocal count
                    count += 1
                    if count == fail_at:
                        raise subprocess.TimeoutExpired(argv, 3)
                    rc = int(count == 6)
                    return subprocess.CompletedProcess(argv, rc, 'meta skuid != 987 accept', '')
                rc, calls = self.run_helper(['--allow-test-run', '--timeout', '3'], fake)
                self.assertEqual(rc, 0 if fail_at is None else 1)
                self.assertEqual(calls.call_args.args[0][:3], ['ip', 'netns', 'del'])
                self.assertEqual(calls.call_args.kwargs['timeout'], 3)
                self.assertTrue(calls.call_args.kwargs['check'])


if __name__ == "__main__":
    unittest.main()
