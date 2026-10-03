"""Offline ACL deployment: real archive/Bash, synthetic paths and command fakes."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'deploy/gha/hermes-config-acl.sh'
NAMES = ('hermes-config-acl.sh', 'hermes-config-acl.path', 'hermes-config-acl.service')

FAKE = r'''
import hashlib, json, os, shutil, signal, stat, subprocess, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
root = Path(os.environ['HERMES_CONFIG_ACL_TEST_ROOT'])
with (root/'calls').open('a') as log:
    log.write(json.dumps([name, *args])+'\n')
fail = os.environ.get('FAIL_AT', '')
config = root/'home/hermes/.hermes/config.yaml'
if name == 'id':
    if args == ['-u']: print('1000' if fail == 'root' else '0')
    elif args == ['hermes'] or args == ['assisthub-core']:
        if fail == 'missing-user': sys.exit(1)
    else: sys.exit(98)
elif name == 'stat':
    assert args[-1] == str(config)
    changed = (root/'grant').exists()
    if args[1] == '%U':
        print('other' if fail == 'owner' or (fail == 'owner-change' and changed) else 'hermes')
    elif args[1] == '%u:%g:%a':
        s = config.stat()
        uid = s.st_uid + (fail == 'uid-change' and changed)
        gid = s.st_gid + (fail == 'group-change' and changed)
        print(f'{uid}:{gid}:{stat.S_IMODE(s.st_mode):o}')
    else: sys.exit(98)
elif name == 'sha256sum':
    print(hashlib.sha256(Path(args[-1]).read_bytes()).hexdigest()+'  '+args[-1])
elif name == 'systemd-analyze':
    assert args[0] == 'verify' and len(args) == 3
    if fail == 'unit-verify': sys.exit(9)
elif name == 'install':
    if args[0] == '-d':
        mode = int(args[args.index('-m')+1], 8)
        dest = Path(args[-1]); dest.mkdir(parents=True, exist_ok=True); dest.chmod(mode)
    else:
        assert args[:4] == ['-o', 'root', '-g', 'root']
        mode = int(args[args.index('-m')+1], 8)
        dest = Path(args[-1]); shutil.copyfile(args[-2], dest); dest.chmod(mode)
        if fail == 'install' and dest.name == 'hermes-config-acl.path': sys.exit(9)
elif name == 'systemctl':
    settled = (root/'settled').exists()
    if args == ['enable', '--now', 'hermes-config-acl.path']:
        (root/'enabled').touch()
        (root/'settled').unlink(missing_ok=True)
    elif args == ['reset-failed', 'hermes-config-acl.path', 'hermes-config-acl.service']:
        if fail == 'reset-failed': sys.exit(9)
    elif args == ['start', 'hermes-config-acl.service']:
        if fail == 'start': sys.exit(9)
        (root/'grant').touch()
        if fail == 'content': config.write_text('synthetic replacement\n')
        if fail == 'mode': config.chmod(0o600)
        if fail in ('signal', 'signal-hup', 'signal-int'):
            os.kill(os.getppid(), {'signal': signal.SIGTERM,
                                  'signal-hup': signal.SIGHUP,
                                  'signal-int': signal.SIGINT}[fail])
    elif args == ['is-active', 'hermes-config-acl.path']:
        if fail == 'active': print('inactive'); sys.exit(3)
        if fail == 'delayed-path-limit' and settled: print('failed'); sys.exit(3)
        print('active')
    elif args == ['show', 'hermes-config-acl.service', '--property=ActiveState', '--value']:
        print('failed' if settled and fail == 'delayed-service-failed' else 'inactive')
    elif args == ['show', 'hermes-config-acl.service', '--property=Result', '--value']:
        if settled and fail in ('delayed-path-limit', 'delayed-service-limit'):
            print('start-limit-hit')
        else: print('exit-code' if fail == 'result' else 'success')
    elif args not in ([ 'daemon-reload' ],
                      ['enable', '--now', 'hermes-config-acl.path'],
                      ['disable', '--now', 'hermes-config-acl.path'],
                      ['stop', 'hermes-config-acl.service']): sys.exit(98)
elif name == 'sleep':
    assert len(args) == 1 and (root/'enabled').exists() and (root/'grant').exists()
    if fail.startswith('delayed-'):
        # Before the settle boundary, the path still reports active.
        result = subprocess.run(['systemctl', 'is-active', 'hermes-config-acl.path'],
                                capture_output=True, text=True)
        assert result.returncode == 0 and result.stdout.strip() == 'active'
    (root/'settled').touch()  # Advance the synthetic window without a real wait.
elif name == 'getfacl':
    assert args == ['-cp', '--', str(config)]
    if fail == 'getfacl':
        print('synthetic private diagnostic', file=sys.stderr); sys.exit(9)
    print('user::rw-\ngroup::r--\nother::---')
    if (root/'grant').exists() and fail != 'acl': print('user:assisthub-core:r--')
elif name == 'runuser':
    assert args == ['-u', 'assisthub-core', '--', 'test', '-r', str(config)]
    if fail == 'readback': sys.exit(9)
elif name == 'setfacl': sys.exit(98)  # Only the unchanged watcher may set ACLs.
else: sys.exit(98)
'''


class DeployTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='synthetic-acl-deploy-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root/'bin'
        self.bin.mkdir()
        self.config = self.root/'home/hermes/.hermes/config.yaml'
        self.config.parent.mkdir(parents=True)
        self.config.write_text('synthetic config only\n')
        self.config.chmod(0o640)
        self.destinations = [self.root/'usr/local/libexec/assisthub'/NAMES[0],
                             *(self.root/'etc/systemd/system'/n for n in NAMES[1:])]
        self.env = os.environ.copy()
        self.env.update(HERMES_CONFIG_ACL_TEST_ROOT=str(self.root),
                        HERMES_CONFIG_ACL_SETTLE_SECONDS='0.25',
                        PATH=str(self.bin)+os.pathsep+self.env['PATH'], TMPDIR=str(self.root),
                        SRC_REV='abcdef1234567', SRC_TGZ=str(self.root/'source.tgz'))
        for name in ('id', 'stat', 'sha256sum', 'systemctl', 'systemd-analyze',
                     'getfacl', 'setfacl', 'runuser', 'install', 'sleep'):
            path = self.bin/name
            path.write_text(f'#!{sys.executable}\n'+FAKE)
            path.chmod(0o755)
        self.archive()

    def archive(self, bad_shell=False, missing=False, symlink=False):
        with tarfile.open(self.env['SRC_TGZ'], 'w:gz') as tar:
            for name in NAMES:
                if missing and name == NAMES[1]: continue
                data = (ROOT/'deploy/systemd'/name).read_bytes()
                if bad_shell and name == NAMES[0]: data = b'if then\n'
                member = tarfile.TarInfo('deploy/systemd/'+name)
                if symlink and name == NAMES[0]:
                    member.type = tarfile.SYMTYPE; member.linkname = str(self.config)
                    tar.addfile(member)
                else:
                    member.size = len(data); member.mode = 0o644
                    tar.addfile(member, io.BytesIO(data))
            # An unrelated member must never be extracted/installed.
            member = tarfile.TarInfo('unrelated'); member.size = 6
            tar.addfile(member, io.BytesIO(b'ignore'))

    def calls(self):
        path = self.root/'calls'
        return [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []

    def snapshot(self, path):
        s = path.stat()
        return path.read_bytes(), s.st_uid, s.st_gid, s.st_mode, s.st_mtime_ns

    def run_deploy(self, fail=''):
        self.env['FAIL_AT'] = fail
        result = subprocess.run(['bash', str(SCRIPT)], env=self.env,
                                capture_output=True, text=True, timeout=20)
        output = result.stdout+result.stderr
        for secret in ('synthetic config only', 'synthetic private diagnostic',
                       'synthetic replacement',
                       'user:assisthub-core:r--', hashlib.sha256(self.config.read_bytes()).hexdigest()):
            self.assertNotIn(secret, output)
        # Runtime invariant: every systemctl effect is confined to this watcher.
        for call in self.calls():
            if call[0] == 'systemctl' and call[1] in ('stop', 'restart', 'disable', 'enable', 'start'):
                self.assertNotEqual(call[1], 'restart')
                self.assertIn(call[-1], NAMES[1:])
        self.assertFalse(list(self.root.glob('hermes-config-acl-stage-*')))
        return result

    def assert_rollback(self):
        calls = self.calls()
        self.assertIn(['systemctl', 'disable', '--now', NAMES[1]], calls)
        self.assertIn(['systemctl', 'stop', NAMES[2]], calls)
        self.assertEqual(calls[-1], ['systemctl', 'daemon-reload'])
        rollback_stop = max(i for i, c in enumerate(calls)
                            if c == ['systemctl', 'stop', NAMES[2]])
        self.assertIn(['systemctl', 'reset-failed', NAMES[1], NAMES[2]],
                      calls[rollback_stop + 1:])

    def test_happy_path_install_order_readback_and_repeat(self):
        before = self.snapshot(self.config)
        for _ in range(2):
            count = len(self.calls())
            result = self.run_deploy()
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = self.calls()[count:]
            verify = next(i for i, c in enumerate(calls) if c[:2] == ['systemd-analyze', 'verify'])
            installs = [c for c in calls if c[0] == 'install' and '-d' not in c]
            self.assertEqual([c[-1] for c in installs], list(map(str, self.destinations)))
            self.assertLess(verify, calls.index(installs[0]))
            reload = calls.index(['systemctl', 'daemon-reload'])
            enable = calls.index(['systemctl', 'enable', '--now', NAMES[1]])
            start = calls.index(['systemctl', 'start', NAMES[2]])
            reset = calls.index(['systemctl', 'reset-failed', NAMES[1], NAMES[2]])
            settle = calls.index(['sleep', '0.25'])
            self.assertLess(calls.index(installs[-1]), reload)
            self.assertLess(reload, reset); self.assertLess(reset, enable)
            self.assertLess(enable, start); self.assertLess(start, settle)
            for check in (['systemctl', 'is-active', NAMES[1]],
                          ['systemctl', 'show', NAMES[2], '--property=ActiveState', '--value'],
                          ['systemctl', 'show', NAMES[2], '--property=Result', '--value'],
                          ['getfacl', '-cp', '--', str(self.config)],
                          ['runuser', '-u', 'assisthub-core', '--', 'test', '-r', str(self.config)]):
                self.assertLess(settle, calls.index(check))
            self.assertEqual(calls.count(['systemctl', 'start', NAMES[2]]), 1)
            self.assertNotIn(['systemctl', 'disable', '--now', NAMES[1]], calls)
            self.assertIn(['runuser', '-u', 'assisthub-core', '--', 'test', '-r', str(self.config)], calls)
            self.assertEqual(self.snapshot(self.config), before)
        for path, mode in zip(self.destinations, (0o755, 0o644, 0o644)):
            self.assertEqual(path.read_bytes(), (ROOT/'deploy/systemd'/path.name).read_bytes())
            self.assertEqual(path.stat().st_mode & 0o777, mode)
        self.assertEqual(self.destinations[0].parent.stat().st_mode & 0o777, 0o755)
        backups = list((self.root/'root/runcaihub-backups').glob('hermes-config-acl-*'))
        self.assertEqual(len(backups), 2)
        self.assertFalse(any(p.name == 'unrelated' for p in self.root.rglob('*')))
        self.assertFalse(any(p.name.startswith('hermes-config-acl-stage-') for p in self.root.rglob('*')))

    def test_candidate_validation_failure_installs_nothing(self):
        for fail, bad in (('unit-verify', False), ('', True)):
            with self.subTest(fail=fail, bad_shell=bad):
                self.archive(bad_shell=bad)
                before = self.snapshot(self.config)
                count = len(self.calls())
                result = self.run_deploy(fail)
                self.assertNotEqual(result.returncode, 0)
                calls = self.calls()[count:]
                self.assertFalse(any(c[0] == 'install' and '-d' not in c for c in calls))
                self.assertEqual(any(c[0] == 'systemd-analyze' for c in calls), not bad)
                self.assertFalse(any(p.exists() for p in self.destinations))
                self.assertEqual(self.snapshot(self.config), before)
                self.assert_rollback()

    def test_verify_failure_removes_new_files(self):
        before = self.snapshot(self.config)
        for fail in ('active', 'result', 'acl', 'getfacl', 'readback', 'start', 'install', 'signal', 'signal-hup', 'signal-int'):
            with self.subTest(fail=fail):
                result = self.run_deploy(fail)
                self.assertNotEqual(result.returncode, 0)
                stage = 'INSTALL' if fail == 'install' else 'ENABLE' if fail in ('start', 'signal', 'signal-hup', 'signal-int') else 'VERIFY'
                self.assertIn(stage, result.stdout.splitlines())
                self.assert_rollback()
                self.assertFalse(any(p.exists() for p in self.destinations))
                self.assertEqual(self.snapshot(self.config), before)

    def test_verify_failure_restores_existing_files_and_attributes(self):
        for i, path in enumerate(self.destinations):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'synthetic old file {i}\n'); path.chmod(0o600+i)
        before = [self.snapshot(p) for p in self.destinations]
        config = self.snapshot(self.config)
        self.assertNotEqual(self.run_deploy('acl').returncode, 0)
        self.assert_rollback()
        self.assertEqual([self.snapshot(p) for p in self.destinations], before)
        self.assertEqual(self.snapshot(self.config), config)
        backups = list((self.root/'root/runcaihub-backups').glob('hermes-config-acl-*'))
        self.assertEqual(len(backups), 1)
        for original, saved in zip(before, NAMES):
            self.assertEqual(self.snapshot(backups[0]/saved), original)

    def test_config_content_change_is_allowed_without_attribute_changes(self):
        before = self.snapshot(self.config)
        result = self.run_deploy('content')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.config.read_text(), 'synthetic replacement\n')
        self.assertEqual(self.snapshot(self.config)[1:4], before[1:4])
        self.assertNotIn('ROLLBACK', result.stdout.splitlines())

    def test_config_owner_group_or_mode_change_is_rejected_and_never_repaired(self):
        for fail in ('owner-change', 'uid-change', 'group-change', 'mode'):
            with self.subTest(fail=fail):
                self.config.write_text('synthetic config only\n'); self.config.chmod(0o640)
                # Each mutation must occur after this scenario's preflight.
                (self.root/'grant').unlink(missing_ok=True)
                result = self.run_deploy(fail)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('VERIFY', result.stdout.splitlines())
                self.assert_rollback()
                self.assertEqual(self.config.read_text(), 'synthetic config only\n')
                self.assertEqual(self.config.stat().st_mode & 0o777, 0o600 if fail == 'mode' else 0o640)

    def test_delayed_rate_limit_or_failed_service_rolls_back(self):
        before = self.snapshot(self.config)
        for fail in ('delayed-path-limit', 'delayed-service-failed', 'delayed-service-limit'):
            with self.subTest(fail=fail):
                count = len(self.calls())
                result = self.run_deploy(fail)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('VERIFY', result.stdout.splitlines())
                self.assertIn('no', result.stdout.splitlines())
                calls = self.calls()[count:]
                checks = [i for i, c in enumerate(calls)
                          if c == ['systemctl', 'is-active', NAMES[1]]]
                self.assertEqual(len(checks), 2)
                sleep = calls.index(['sleep', '0.25'])
                reset = calls.index(['systemctl', 'reset-failed', NAMES[1], NAMES[2]])
                enable = calls.index(['systemctl', 'enable', '--now', NAMES[1]])
                self.assertLess(reset, enable); self.assertLess(sleep, checks[0])
                self.assertLess(checks[0], checks[1])
                self.assert_rollback()
                self.assertFalse(any(p.exists() for p in self.destinations))
                self.assertEqual(self.snapshot(self.config), before)

    def test_settle_default_and_injected_duration_use_fake_sleep(self):
        self.env.pop('HERMES_CONFIG_ACL_SETTLE_SECONDS')
        self.assertEqual(self.run_deploy().returncode, 0)
        self.assertIn(['sleep', '12'], self.calls())
        count = len(self.calls())
        self.env['HERMES_CONFIG_ACL_SETTLE_SECONDS'] = '1.75'
        self.assertEqual(self.run_deploy().returncode, 0)
        self.assertIn(['sleep', '1.75'], self.calls()[count:])

    def test_reset_failed_errors_are_ignored_for_enable_and_rollback(self):
        self.assertEqual(self.run_deploy('reset-failed').returncode, 0)
        count = len(self.calls())
        self.archive(bad_shell=True)
        self.assertNotEqual(self.run_deploy('reset-failed').returncode, 0)
        self.assert_rollback()
        self.assertIn(['systemctl', 'reset-failed', NAMES[1], NAMES[2]], self.calls()[count:])

    def test_preflight_refuses_invalid_inputs_without_install(self):
        for fail in ('root', 'missing-user', 'owner'):
            with self.subTest(fail=fail):
                self.assertNotEqual(self.run_deploy(fail).returncode, 0)
        self.env['SRC_REV'] = 'invalid revision'
        self.assertNotEqual(self.run_deploy().returncode, 0)
        self.env['SRC_REV'] = 'abcdef1234567'
        self.env['SRC_TGZ'] = str(self.root/'missing.tgz')
        self.assertNotEqual(self.run_deploy().returncode, 0)
        self.assertFalse(any(c[0] == 'install' for c in self.calls()))
        self.assertFalse(any(c[0] == 'systemctl' for c in self.calls()))

    def test_config_symlink_refused(self):
        target = self.root/'synthetic-target'; self.config.rename(target)
        self.config.symlink_to(target)
        self.assertNotEqual(self.run_deploy().returncode, 0)
        self.assertFalse(any(c[0] == 'systemctl' for c in self.calls()))
        self.assertEqual(target.read_text(), 'synthetic config only\n')

    def test_missing_or_symlink_archive_member_refused(self):
        for missing, symlink in ((True, False), (False, True)):
            with self.subTest(missing=missing, symlink=symlink):
                self.archive(missing=missing, symlink=symlink)
                self.assertNotEqual(self.run_deploy().returncode, 0)
                self.assertFalse(any(p.exists() for p in self.destinations))
                self.assert_rollback()

    def test_syntax_and_static_invariants(self):
        self.assertTrue(SCRIPT.is_file())
        source = SCRIPT.read_text()
        self.assertEqual(subprocess.run(['bash', '-n', str(SCRIPT)], capture_output=True).returncode, 0)
        for token in ('set -eEuo pipefail', 'ERR HUP INT TERM', 'step PREFLIGHT',
                      'step BACKUP', 'step INSTALL', 'step ENABLE', 'step VERIFY',
                      'ROLLBACK', '--no-same-owner', 'bash -n', 'systemd-analyze verify',
                      'cp -a', '/root/runcaihub-backups',
                      '/usr/local/libexec/assisthub', '/etc/systemd/system',
                      '/home/hermes/.hermes/config.yaml'):
            self.assertIn(token, source)
        self.assertNotIn('/opt/assisthub-lean', source)
        self.assertNotIn('sha256sum', source)
        self.assertNotRegex(source, r'\b(?:chmod|chown)\b')
        self.assertNotRegex(source, r'systemctl\s+restart\b')
        for unit in re.findall(r'systemctl\s+(?:stop|start|enable|disable)\s+(?:--now\s+)?([^\s;]+)', source):
            self.assertIn(unit, NAMES[1:])


if __name__ == '__main__':
    unittest.main()
