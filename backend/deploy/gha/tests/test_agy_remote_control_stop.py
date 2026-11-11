"""Synthetic rollback fixtures. Every service command is a shell function."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

SCRIPT = Path(os.environ.get('AGY_STOP_SCRIPT', Path(__file__).parents[1] / 'agy-remote-control-stop.sh'))
INSTALLER = Path(__file__).parents[1] / 'agy-remote-control-install.sh'
UNIT = 'antigravity-cli-daemon.service'


class RemoteControlStopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.units = self.home / '.config/systemd/user'
        self.dropins = self.units / (UNIT + '.d')
        self.dropins.mkdir(parents=True)
        self.fragment = self.units / UNIT
        self.fragment.write_text('[Service]\nExecStart=synthetic\n')
        self.workspace = str(self.home / 'workspaces/assisthub')
        installer = INSTALLER.read_text()
        proxy = installer.split('<<\'EOF\'\n', 1)[1].split('\nEOF', 1)[0] + '\n'
        (self.dropins / '10-proxy.conf').write_text(proxy)
        (self.dropins / '20-workdir.conf').write_text(f'[Service]\nWorkingDirectory={self.workspace}\n')
        self.operator = self.dropins / 'operator.conf'
        self.operator.write_text('operator-owned\n')
        self.unrelated = []
        for unit in ('unrelated-remote-backup', 'antigravity-other', 'agy-other', 'assisthub-agy'):
            directory = self.units / (unit + '.service.d')
            directory.mkdir()
            marker = directory / 'operator.conf'
            marker.write_text('operator-owned\n')
            self.unrelated.append(marker)
        self.command = ('{ path=' + str(self.home) + '/.local/bin/agy ; argv[]=' +
                        str(self.home) + '/.local/bin/agy remote-control serve ; ignore_errors=no ; pid=0 ; }')

    def run_stop(self, *, fragment=None, command=None, workspace=None, fault=''):
        stubs = '''
id() { echo 1234; }
runuser() {
  case "$*" in
    *'show '*FragmentPath*) printf '%s\\n' "$FIX_FRAGMENT";;
    *'show '*ExecStart*) printf '%s\\n' "$FIX_COMMAND";;
    *'show '*WorkingDirectory*) printf '%s\\n' "$FIX_WORKSPACE";;
    *'cat antigravity-cli-daemon.service'*) return 0;;
    *list-units*) printf 'unrelated-remote-backup.service loaded active running backup\\nagy-other.service loaded active running other\\n';;
    *) printf 'EFFECT %s\\n' "$*";;
  esac
  case "$*" in *"$FIX_FAULT"*) [ -z "$FIX_FAULT" ] || return 9;; esac
  return 0
}
pgrep() { return 1; }
ls() { return 0; }
'''
        source = SCRIPT.read_text().replace('H=/var/lib/assisthub-agy', 'H=' + shlex.quote(str(self.home)))
        env = dict(os.environ, FIX_FRAGMENT=str(self.fragment) if fragment is None else fragment,
                   FIX_COMMAND=self.command if command is None else command,
                   FIX_WORKSPACE=self.workspace if workspace is None else workspace, FIX_FAULT=fault)
        result = subprocess.run(['bash', '-c', stubs + source], env=env, text=True, capture_output=True, timeout=10)
        for marker in self.unrelated:
            self.assertEqual(marker.read_text(), 'operator-owned\n')
        self.assertEqual(self.operator.read_text(), 'operator-owned\n')
        self.assertNotIn('stop unrelated-remote-backup.service', result.stdout)
        self.assertNotIn('stop agy-other.service', result.stdout)
        self.assertNotIn('agy remote-control stop', result.stdout)
        return result

    def test_exact_installation_removes_only_known_files(self):
        result = self.run_stop()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('stop ' + UNIT, result.stdout)
        self.assertIn('disable ' + UNIT, result.stdout)
        self.assertFalse((self.dropins / '10-proxy.conf').exists())
        self.assertFalse((self.dropins / '20-workdir.conf').exists())
        self.assertTrue(self.fragment.exists())

    def test_unknown_unit_or_workspace_or_command_has_no_effect(self):
        for overrides in ({'fragment': ''}, {'fragment': '/elsewhere/unit.service'},
                          {'workspace': '/operator'}, {'command': self.command + ' ' + self.command}, {'command': '{ path=/bin/other ; argv[]=/bin/other ; }'}):
            with self.subTest(overrides=overrides):
                result = self.run_stop(**overrides)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn('EFFECT', result.stdout)
                self.assertTrue((self.dropins / '10-proxy.conf').exists())

    def test_modified_known_files_survive(self):
        for name in ('10-proxy.conf', '20-workdir.conf'):
            (self.dropins / name).write_text('operator override\n')
        result = self.run_stop()
        self.assertEqual(result.returncode, 2)
        for name in ('10-proxy.conf', '20-workdir.conf'):
            self.assertEqual((self.dropins / name).read_text(), 'operator override\n')

    def test_symlink_file_survives(self):
        file = self.dropins / '10-proxy.conf'
        target = self.home / 'operator-target'
        target.write_bytes(file.read_bytes())
        file.unlink()
        file.symlink_to(target)
        self.assertEqual(self.run_stop().returncode, 2)
        self.assertTrue(file.is_symlink())
        self.assertTrue(target.exists())

    def test_redirected_directory_has_no_effect(self):
        moved = self.units / 'operator-dir'
        self.dropins.rename(moved)
        self.dropins.symlink_to(moved, target_is_directory=True)
        result = self.run_stop()
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('EFFECT', result.stdout)
        self.assertTrue((moved / '10-proxy.conf').exists())

    def test_missing_artifacts_are_idempotent(self):
        (self.dropins / '10-proxy.conf').unlink()
        (self.dropins / '20-workdir.conf').unlink()
        self.assertEqual(self.run_stop().returncode, 0)
        self.assertEqual(self.run_stop().returncode, 0)

    def test_service_failures_preserve_configuration(self):
        for fault in ('stop ' + UNIT, 'disable ' + UNIT, 'show ' + UNIT):
            with self.subTest(fault=fault):
                result = self.run_stop(fault=fault)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue((self.dropins / '10-proxy.conf').exists())


if __name__ == '__main__':
    unittest.main()
