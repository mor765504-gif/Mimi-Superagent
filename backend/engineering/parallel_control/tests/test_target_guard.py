"""F02/F15/F16: isolated locks and service permission lifecycle probes."""
import os
from pathlib import Path
import pwd
import tempfile
import unittest

from engineering.parallel_control.target_guard import (
    ServiceIdentity, ServicePreflight, TargetBusy, TargetGuard,
)


class TargetGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='p3-guard-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.root.chmod(0o755)
        self.release = self.root / 'release'
        self.release.mkdir(mode=0o755)
        self.config = self.release / 'config'
        self.config.write_text('synthetic config')
        self.config.chmod(0o644)
        nobody = pwd.getpwnam('nobody')  # Existing identity, never created or switched.
        self.identity = ServiceIdentity(nobody.pw_uid, (nobody.pw_gid,))

    def test_F02_target_exclusion_across_entrypoints(self):
        first = TargetGuard(self.root / 'locks', 'host:synthetic-service').acquire()
        self.addCleanup(first.close)
        second = TargetGuard(self.root / 'locks', 'host:synthetic-service')
        self.addCleanup(second.close)
        with self.assertRaises(TargetBusy):
            second.acquire()
        independent = TargetGuard(self.root / 'locks', 'host:other-service').acquire()
        independent.close()
        first.close()
        second.acquire().close()

    def test_F15_service_user_before_stop(self):
        self.config.chmod(0o600)
        stops = []
        preflight = ServicePreflight(self.release, self.config, self.identity, lambda _: None)
        with self.assertRaises(PermissionError):
            preflight.check()
            stops.append('stop')
        self.assertEqual(stops, [])
        self.assertEqual(self.config.read_text(), 'synthetic config')

    def test_F16_normal_atomic_rewrite_loses_permissions(self):
        def rewrite(path):
            staged = path.with_suffix('.new')
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write('rewritten')
            os.replace(staged, path)
        preflight = ServicePreflight(self.release, self.config, self.identity, rewrite)
        with self.assertRaises(PermissionError):
            preflight.check()
        self.assertEqual(self.config.read_text(), 'synthetic config')
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)

    def test_rewrite_preserves_access_and_current_identity_real_read(self):
        def rewrite(path):
            staged = path.with_suffix('.new')
            staged.write_text('normal rewrite')
            staged.chmod(0o644)
            os.replace(staged, path)
        ServicePreflight(self.release, self.config, self.identity, rewrite).check()
        current = ServiceIdentity(os.getuid(), tuple(os.getgroups()) + (os.getgid(),))
        ServicePreflight(self.release, self.config, current, rewrite).check()

    def test_unsearchable_release_rejected_before_rewrite(self):
        self.release.chmod(0o700)
        called = []
        with self.assertRaises(PermissionError):
            ServicePreflight(self.release, self.config, self.identity, lambda _: called.append(True)).check()
        self.assertEqual(called, [])

    def test_symlink_lock_root_is_rejected(self):
        real = self.root / 'real'
        real.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            TargetGuard(alias, 'host:synthetic').acquire()


if __name__ == '__main__':
    unittest.main()
