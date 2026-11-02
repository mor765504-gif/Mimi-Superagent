"""Unit tests for security_netns_check.py CLI and platform logic."""
import subprocess
import sys
import unittest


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
            self.assertIn("NOT_RUN", proc.stdout)


if __name__ == "__main__":
    unittest.main()
