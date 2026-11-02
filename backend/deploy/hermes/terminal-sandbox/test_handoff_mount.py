"""Run as root in a PRIVATE Linux mount namespace; never touches production mounts.

unshare --mount --propagation private python3 test_handoff_mount.py
Only systemd activation is simulated (systemd is outside this namespace).
mount, remount, findmnt, filesystem mutation and open are real kernel operations.
"""
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).parent


@unittest.skipUnless(sys.platform == 'linux' and os.getuid() == 0,
                     'requires root and a private Linux mount namespace')
class HandoffMountTests(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(os.readlink('/proc/self/ns/mnt'), os.readlink('/proc/1/ns/mnt'),
                            'run with unshare --mount --propagation private')
        self.tmp = tempfile.TemporaryDirectory(prefix='mts1-mount-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source'
        self.target = self.root / 'target'
        self.units = self.root / 'units'
        self.bin = self.root / 'bin'
        for path in (self.source, self.target, self.units, self.bin): path.mkdir()
        # Execute the actual setup function, without any user/service/package setup.
        setup = (HERE / 'setup.sh').read_text()
        start = setup.find('setup_handoff_mount() {\n')
        self.assertGreaterEqual(start, 0, 'setup lacks independently runnable handoff enforcement')
        end = setup.index('\n}\n', start) + 3
        self.function = self.root / 'function.sh'
        self.function.write_text('set -euo pipefail\n' + setup[start:end])
        systemctl = self.bin / 'systemctl'
        systemctl.write_text('''#!/usr/bin/python3
import configparser, os, pathlib, subprocess, sys
if sys.argv[1] == 'daemon-reload': sys.exit(0)
assert sys.argv[1:3] == ['enable', '--now'], sys.argv
cfg = configparser.ConfigParser(interpolation=None)
cfg.read(pathlib.Path(os.environ['TEST_UNITS']) / sys.argv[3])
m = cfg['Mount']; target = m['Where']
if subprocess.run(['mountpoint','-q',target]).returncode:
    subprocess.run(['mount','-o',m['Options'],m['What'],target],check=True)
''')
        systemctl.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'], TEST_UNITS=str(self.units))
        self.addCleanup(self.unmount)

    def unmount(self):
        if subprocess.run(['mountpoint', '-q', str(self.target)]).returncode == 0:
            subprocess.run(['umount', str(self.target)], check=True)

    def setup_mount(self, check=True):
        return subprocess.run(['bash', '-c', 'source "$1"; setup_handoff_mount "$2" "$3" test.mount "$4"',
                               'mts1', str(self.function), str(self.source), str(self.target), str(self.units)],
                              env=self.env, text=True, capture_output=True, check=check)

    def assert_kernel_boundary(self):
        options = subprocess.check_output(['findmnt', '-rn', '-M', str(self.target), '-o', 'VFS-OPTIONS'], text=True)
        self.assertTrue({'ro', 'nosuid', 'nodev', 'noexec', 'nosymfollow'} <= set(options.strip().split(',')), options)
        with zipfile.ZipFile(self.source / 'normal.zip', 'w') as z: z.writestr('public.txt', 'public')
        with zipfile.ZipFile(self.target / 'normal.zip') as z: self.assertEqual(z.read('public.txt'), b'public')
        with self.assertRaises(OSError): (self.target / 'write-denied').write_text('denied')
        # Source remains writable, while gateway file and parent symlink traversal fails.
        saved_file = self.target / 'normal.zip'
        (self.source / 'normal.zip').unlink()
        (self.source / 'normal.zip').symlink_to(self.root / 'canary')
        (self.root / 'canary').write_text('synthetic')
        with self.assertRaises(OSError) as caught: saved_file.read_bytes()
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        (self.source / 'parent').mkdir()
        (self.source / 'parent' / 'public.txt').write_text('public')
        saved_parent = self.target / 'parent' / 'canary'
        (self.source / 'parent').rename(self.source / 'parent-saved')
        (self.source / 'parent').symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError) as caught: saved_parent.read_bytes()
        self.assertEqual(caught.exception.errno, errno.ELOOP)

    def test_first_mount_and_repeat_enforce_kernel_boundary(self):
        self.setup_mount()
        self.setup_mount()
        self.assert_kernel_boundary()
        rows = subprocess.check_output(['findmnt', '-rn', '-M', str(self.target), '-o', 'TARGET'], text=True)
        self.assertEqual(len(rows.splitlines()), 1, 'idempotency must not stack mounts')

    def test_existing_legacy_mount_is_remounted_and_repeat_is_safe(self):
        subprocess.run(['mount', '--bind', str(self.source), str(self.target)], check=True)
        subprocess.run(['mount', '-o', 'remount,bind,ro,nosuid,nodev,noexec', str(self.target)], check=True)
        self.setup_mount()
        self.setup_mount()
        self.assert_kernel_boundary()

    def test_remount_failure_cannot_silently_downgrade(self):
        subprocess.run(['mount', '--bind', str(self.source), str(self.target)], check=True)
        shim = self.bin / 'mount'
        shim.write_text('#!/bin/sh\necho "simulated kernel rejection" >&2\nexit 32\n')
        shim.chmod(0o755)
        self.assertNotEqual(self.setup_mount(check=False).returncode, 0)

    def test_actual_option_readback_is_required(self):
        shim = self.bin / 'findmnt'
        shim.write_text('#!/bin/sh\ncase "$*" in *VFS-OPTIONS*) echo ro,nosuid,nodev,noexec;; *) exec /usr/bin/findmnt "$@";; esac\n')
        shim.chmod(0o755)
        result = self.setup_mount(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nosymfollow', result.stderr)


if __name__ == '__main__': unittest.main()
