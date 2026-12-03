"""Exercise the guest Bash boundary; package data is an isolated dpkg fixture.

These shell regressions do not establish live Lima/browser acceptance.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

from adapters.browser_runtime.engine import EnvironmentTransportError
from adapters.browser_runtime.wpe_driver import LimaWPEBackend


class GuestPackageQueryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='wpe-guest-query-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.capture = self.root / 'argv.json'
        self.fixture = self.root / 'dpkg_fixture.py'
        self.fixture.write_text('''import json, os, sys
from pathlib import Path
args = sys.argv[1:]
Path(os.environ['QUERY_ARGV']).write_text(json.dumps(args))
assert args[:1] == ['chroot'] and args[2:4] == ['dpkg-query', '-W']
assert args[4].startswith('-f=')
fmt = args[4][3:]
versions = {'libwpewebkit-2.0-1': os.environ['QUERY_WPE_VERSION'],
            'weston': '16.0.2-1', 'at-spi2-core': '2.62.2-1'}
for package in args[5:]:
    version = versions[package]
    if version:
        sys.stdout.write(fmt.replace('${Package}', package)
                            .replace('${Version}', version).replace('\\\\n', '\\n'))
''', encoding='utf-8')

    def runner(self, *, poisoned=False, version='2.54.3-1'):
        env = dict(os.environ)
        env.pop('Package', None)
        env.pop('Version', None)
        if poisoned:
            env.update(Package='wrong-package', Version='9.99.0')
        env.update(QUERY_ARGV=str(self.capture), QUERY_WPE_VERSION=version)
        # Only sudo/chroot/dpkg are isolated. The production command is parsed by
        # a real bash -lc subprocess, with its format argument reaching a process.
        prefix = (
            f'sudo() {{ {shlex.quote(sys.executable)} '
            f'{shlex.quote(str(self.fixture))} "$@"; }}; '
        )

        def run(argv, timeout=20.0):
            self.assertEqual(argv[1:6], ['shell', 'mimi-v18-guest', '--', 'bash', '-lc'])
            return subprocess.run(
                ['/bin/bash', '-lc', prefix + argv[-1]], env=env,
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=timeout, check=False,
            )
        return run

    def prepare(self, runner):
        backend = LimaWPEBackend(
            runner=runner, production=True,
            rootfs_path="/isolated/root fs's $literal; root",
        )
        return asyncio.run(backend.prepare(
            environment=None, session_id='shell-regression', profile_dir=None,
            viewport={'width': 1280, 'height': 800}, wpe_platform='wayland',
        ))

    def test_prepare_preserves_dpkg_placeholders_through_guest_shell(self):
        for poisoned in (False, True):
            with self.subTest(poisoned_environment=poisoned):
                result = self.prepare(self.runner(poisoned=poisoned))
                self.assertEqual(result['wpe_version'], '2.54.3-1')
                self.assertTrue(result['atspi_available'])
                self.assertEqual(len(result['packages']), 3)
                self.assertEqual(result['packages']['weston'], '16.0.2-1')
                args = json.loads(self.capture.read_text())
                self.assertEqual(args[1], "/isolated/root fs's $literal; root")
                self.assertEqual(args[4], '-f=${Package}=${Version}\\n')

    def test_old_double_quotes_expand_before_dpkg(self):
        command = (
            'sudo chroot /isolated/root dpkg-query -W '
            '-f="${Package}=${Version}\\n" libwpewebkit-2.0-1 weston at-spi2-core'
        )
        for poisoned, expected in ((False, '=\n' * 3), (True, 'wrong-package=9.99.0\n' * 3)):
            with self.subTest(poisoned_environment=poisoned):
                proc = self.runner(poisoned=poisoned)(
                    ['limactl', 'shell', 'mimi-v18-guest', '--', 'bash', '-lc', command],
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout, expected)

    def test_missing_and_unsupported_versions_remain_rejected(self):
        for version in ('', '2.53.9-1', '2.55.0-1'):
            with self.subTest(version=version):
                with self.assertRaises(EnvironmentTransportError) as err:
                    self.prepare(self.runner(version=version))
                self.assertEqual(err.exception.code, 'WPE_VERSION_UNSUPPORTED')


if __name__ == '__main__':
    unittest.main()
