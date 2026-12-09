"""Focused private composition lifecycle tests; generic Core policy is untouched."""
import errno
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from workshop_candidate import WorkshopCandidate, _validate_private


class CandidateLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u26-recovery-', dir='/tmp')
        self.root = Path(self.temp.name).resolve()
        self.control = self.root/'control'
        self.control.mkdir(mode=0o700)
        self.path = self.control/'c.sock'
        self.addCleanup(self.temp.cleanup)

    def stale(self):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(self.path))
        return self.path.lstat()

    def candidate(self):
        return WorkshopCandidate(self.root, principal='owner')

    def test_without_isolated_reaper_original_generic_policy_still_refuses(self):
        original = self.stale()
        with patch('workshop_candidate._reap_candidate_socket'):
            with self.assertRaisesRegex(ValueError, 'existing socket path; refuse replacement'):
                self.candidate()
        self.assertEqual(original, self.path.lstat())

    def test_stale_then_usable_and_exclusive_lock(self):
        self.stale()
        first = self.candidate()
        try:
            self.assertEqual(first.client.snapshot('isolated').revision, 0)
            identity = self.path.lstat()
            with self.assertRaisesRegex(RuntimeError, 'another control writer'):
                self.candidate()
            self.assertEqual(self.path.lstat().st_ino, identity.st_ino)
            self.assertEqual(first.client.snapshot('isolated').revision, 0)
        finally:
            first.close()
        self.assertFalse(self.path.exists())
        second = self.candidate()
        second.close()

    def test_live_listener_not_replaced_and_failed_start_releases_store(self):
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(self.path)); listener.listen()
            original = self.path.lstat()
            with self.assertRaisesRegex(ValueError, 'live socket'):
                self.candidate()
            self.assertEqual(original.st_ino, self.path.lstat().st_ino)
        # same inode is now stale; failed candidate must have released its writer
        recovered = self.candidate(); recovered.close()

    def test_non_socket_nodes_unchanged(self):
        for kind in ('file','fifo','directory','symlink'):
            with self.subTest(kind=kind):
                if kind == 'file': self.path.write_text('retain')
                elif kind == 'fifo': os.mkfifo(self.path)
                elif kind == 'directory': self.path.mkdir()
                else: self.path.symlink_to(self.root/'absent')
                original = self.path.lstat()
                with self.assertRaises(ValueError): self.candidate()
                self.assertEqual(original, self.path.lstat())
                if kind == 'directory': self.path.rmdir()
                else: self.path.unlink()

    def test_explicit_foreign_uid_validator(self):
        original = self.stale()
        with self.assertRaisesRegex(ValueError, 'foreign'):
            _validate_private(self.path, uid=os.getuid()+1)
        self.assertEqual(original, self.path.lstat())

    def test_uncertain_probe_errors_unchanged(self):
        original = self.stale()
        for error in (TimeoutError(), PermissionError(errno.EACCES, 'denied'),
                      OSError(errno.EIO, 'uncertain'), OSError(errno.ENOENT, 'race')):
            with self.subTest(error=error):
                with patch('workshop_candidate.socket.socket') as factory:
                    factory.return_value.__enter__.return_value.connect.side_effect = error
                    with self.assertRaisesRegex(ValueError, 'uncertain'): self.candidate()
                self.assertEqual(original, self.path.lstat())

    def test_replacement_between_probe_and_recheck_preserved(self):
        self.stale()
        parked = self.control/'original.sock'
        def replace(_):
            self.path.rename(parked)
            self.path.write_text('replacement')
            raise ConnectionRefusedError(errno.ECONNREFUSED, 'stale')
        with patch('workshop_candidate.socket.socket') as factory:
            factory.return_value.__enter__.return_value.connect.side_effect = replace
            with self.assertRaises(ValueError): self.candidate()
        self.assertEqual(self.path.read_text(), 'replacement')
        self.assertTrue(parked.exists())

    def test_replaced_socket_inode_is_not_unlinked(self):
        self.stale()
        parked = self.control/'original.sock'
        replacement = []
        def replace(_):
            self.path.rename(parked)
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(str(self.path))
            replacement.append(self.path.lstat())
            raise ConnectionRefusedError(errno.ECONNREFUSED, 'stale')
        real_socket = socket.socket
        with patch('workshop_candidate.socket.socket') as factory:
            def replace_with_real(path):
                with patch('workshop_candidate.socket.socket', real_socket):
                    replace(path)
            factory.return_value.__enter__.return_value.connect.side_effect = replace_with_real
            with self.assertRaisesRegex(ValueError, 'changed'): self.candidate()
        self.assertEqual(replacement[0], self.path.lstat())
        self.assertTrue(parked.exists())

    def test_private_parent_refusal_before_store_can_chmod(self):
        self.control.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'private owned directory'): self.candidate()
        self.assertEqual(self.control.stat().st_mode & 0o777, 0o755)
        self.control.rmdir()
        target = self.root/'other'; target.mkdir(mode=0o700)
        self.control.symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError): self.candidate()
        self.assertTrue(self.control.is_symlink())
        self.assertEqual(list(target.iterdir()), [])

    def test_post_bind_failure_closes_listener_and_writer(self):
        with patch('engineering.parallel_control.ui26_workshop_hold.WorkshopControlClient', side_effect=RuntimeError('injected')):
            with self.assertRaisesRegex(RuntimeError, 'injected'): self.candidate()
        self.assertFalse(self.path.exists())
        recovered = self.candidate(); recovered.close()

    def test_factory_startup_failure_closes_native_control_and_store(self):
        from assisthub_core.store import Store
        from assisthub_core.service_host import CoreServiceHost
        import isolated_host
        core = Store(self.root/'core.db', self.root/'blobs')
        host = CoreServiceHost(core, scopes={})
        natives, candidates = [], []
        original_native = isolated_host.NativeProtocol
        def native(*args):
            value = original_native(*args); natives.append(value); return value
        def candidate(*args, **kwargs):
            value = WorkshopCandidate(*args, **kwargs); candidates.append(value); return value
        try:
            with patch('isolated_host.NativeProtocol', side_effect=native), patch('workshop_candidate.WorkshopCandidate', side_effect=candidate), patch('server.shared.ui26_host.create_application', side_effect=RuntimeError('app startup')):
                with self.assertRaisesRegex(RuntimeError, 'app startup'):
                    isolated_host.build(host, Path(__file__).resolve().parents[3], self.root)
            self.assertFalse(natives[0].thread.is_alive())
            self.assertEqual(natives[0].server.fileno(), -1)
            self.assertTrue(candidates[0].store._closed)
            self.assertTrue(candidates[0].service._closed)
            self.assertFalse(self.path.exists())
            recovered = self.candidate(); recovered.close()
            # The already-running P5 writer must survive a second factory's failure.
            active = self.candidate()
            try:
                with patch('isolated_host.NativeProtocol', side_effect=native):
                    with self.assertRaisesRegex(RuntimeError, 'another control writer'):
                        isolated_host.build(host, Path(__file__).resolve().parents[3], self.root)
                self.assertFalse(natives[-1].thread.is_alive())
                self.assertEqual(natives[-1].server.fileno(), -1)
                active.client.snapshot('isolated')
            finally:
                active.close()
        finally:
            if host.memory.recovery_guard: host.memory.recovery_guard.retire()
            host.material_authority.close(); core.close()


if __name__ == '__main__': unittest.main()
