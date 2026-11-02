"""Local fixtures only: these checks do not establish production disconnection."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

import yaml

SCRIPT = Path(__file__).resolve().parents[1] / 'wecom_finalize.py'
spec = importlib.util.spec_from_file_location('wecom_finalize', SCRIPT)
wf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wf)

MAIN = '/home/hermes/.hermes/config.yaml'
PROFILE = '/home/hermes/.hermes/profiles/specialist/config.yaml'
ABSENT = '/home/hermes/.hermes/profiles/no-feishu/config.yaml'
DISABLED = '/home/hermes/.hermes/profiles/disabled/config.yaml'
SCHOOL = '/var/lib/assisthub-school/.hermes/profiles/school/config.yaml'
MAIN_STATE = '/home/hermes/.hermes/gateway_state.json'
SCHOOL_STATE = '/var/lib/assisthub-school/.hermes/profiles/school/gateway_state.json'
NOW = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
SECRET = 'fixture-only-secret-never-report'
UNSAFE_FLAG_CONFIGS = tuple(
    b'platforms:\n  feishu:\n    enabled: ' + scalar + b'\nother: retained\n'
    for scalar in (b'!!bool # retain-this-comment\n      true',
                   b'!!bool true', b'&flag true',
                   b'&flag # retain-this-comment\n      true'))


class FinalizeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='wecom-finalize-fixture-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.p('/run').mkdir()
        text = ('# preserve comments and formatting\nplatforms:\n'
                '  feishu:\n    enabled: true # switch only this token\n'
                f'    app_secret: {SECRET}\n'
                '  wecom: {enabled: true, token: other-fixture-secret}\n'
                'model: {name: deepseek, temperature: 0.42}\n'
                'session: {id: unchanged}\n')
        for path in (MAIN, PROFILE, SCHOOL):
            self.put(path, text)
        self.put(ABSENT, f'platforms: {{wecom: {{enabled: true}}}}\nsecret: {SECRET}\n')
        self.put(DISABLED, text.replace('enabled: true #', 'enabled: false #'))
        self.put('/home/hermes/.hermes/sessions.sqlite', b'fixture-session-database')
        self.put('/home/hermes/.hermes/sessions/active.json', b'fixture-active-session')
        for path, pid in ((MAIN_STATE, 111), (SCHOOL_STATE, 222)):
            self.state(path, pid=pid)
        self.runtime = wf.Runtime(
            main_pid=lambda unit: {'hermes-gateway-7944f2ae.service': 111,
                                   'assisthub-school.service': 222}[unit],
            pid_alive=lambda pid: pid in (111, 222),
            now=lambda: NOW, euid=lambda: 0)
        self.tool = wf.Finalizer(self.root, runtime=self.runtime)

    def p(self, path):
        return self.root / path.lstrip('/')

    def put(self, path, value):
        p = self.p(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(value if isinstance(value, bytes) else value.encode())
        p.chmod(0o640)

    def state(self, path=MAIN_STATE, **changes):
        record = dict(active_agents=0, pid=111, updated_at=NOW.isoformat())
        record.update(changes)
        self.put(path, json.dumps(record))

    def snapshot(self):
        return {str(p.relative_to(self.root)): (p.read_bytes(), p.stat().st_ino,
                p.stat().st_uid, p.stat().st_gid, stat.S_IMODE(p.stat().st_mode),
                p.stat().st_mtime_ns)
                for p in self.root.rglob('*') if p.is_file()
                and '/root/hermes-patch-backups/' not in str(p)
                and p.name != 'assisthub-deploy.lock'}

    def backup_dirs(self):
        return list(self.p('/root/hermes-patch-backups').glob('wecom-finalize-*'))

    def assert_rejected_unchanged(self, command='apply-config', backup_dir=None):
        before = self.snapshot()
        with self.assertRaises(wf.FinalizeError):
            self.tool.run(command, backup_dir=backup_dir)
        self.assertEqual(self.snapshot(), before)

    def test_plan_then_apply_preserves_all_other_bytes_metadata_and_sessions(self):
        before = self.snapshot()
        plan = self.tool.run('plan')
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.backup_dirs(), [])
        self.assertFalse(plan['runtime_reload_required'])
        result = self.tool.run('apply-config')
        self.assertTrue(result['runtime_reload_required'])
        after = self.snapshot()
        for name, snap in before.items():
            expected = snap[0]
            if '/' + name in (MAIN, PROFILE, SCHOOL):
                expected = expected.replace(b'enabled: true #', b'enabled: false #')
                self.assertEqual(after[name][1:5], snap[1:5])
            else:
                self.assertEqual(after[name], snap)
            self.assertEqual(after[name][0], expected)
        report = json.dumps(result)
        self.assertNotIn(SECRET, report)
        self.assertNotIn('other-fixture-secret', report)
        for row in result['files']:
            self.assertLessEqual(set(row), {'path', 'before_enabled', 'after_enabled'})
            for key in ('before_enabled', 'after_enabled'):
                if key in row:
                    self.assertIs(type(row[key]), bool)

    def test_backup_permissions_manifest_no_secrets_and_idempotent_apply(self):
        result = self.tool.run('apply-config')
        backup = self.p(result['backup_dir'])
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
        for path in backup.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        manifest = json.loads((backup / 'manifest.json').read_text())
        self.assertEqual({r['path'] for r in manifest['files']}, {MAIN, PROFILE, SCHOOL})
        for row in manifest['files']:
            self.assertEqual(set(row), {'path', 'mode', 'uid', 'gid',
                                        'before_enabled', 'after_enabled'})
            self.assertIs(row['before_enabled'], True)
            self.assertIs(row['after_enabled'], False)
        self.assertNotIn(SECRET, json.dumps(manifest))
        before = self.snapshot()
        again = self.tool.run('apply-config')
        self.assertFalse(again['runtime_reload_required'])
        self.assertIsNone(again['backup_dir'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.backup_dirs()), 1)

    def test_busy_stale_invalid_states_never_write(self):
        invalid = [dict(active_agents=1), dict(active_agents=False),
                   dict(active_agents='0'), dict(active_agents=0.0),
                   dict(active_agents=-1), dict(active_agents=None),
                   dict(updated_at=(NOW-timedelta(seconds=91)).isoformat()),
                   dict(updated_at=(NOW+timedelta(seconds=1)).isoformat()),
                   dict(updated_at='bad'), dict(updated_at='2026-10-19T12:00:00'),
                   dict(updated_at=None), dict(pid=False), dict(pid=0),
                   dict(pid=-1), dict(pid='111'), dict(pid=333)]
        for state_path, pid in ((MAIN_STATE, 111), (SCHOOL_STATE, 222)):
            for changes in invalid:
                with self.subTest(path=state_path, changes=changes):
                    self.state(state_path, **({'pid': pid} | changes))
                    self.assert_rejected_unchanged()
                    self.assertEqual(self.backup_dirs(), [])
            self.state(state_path, pid=pid)

    def test_missing_malformed_and_duplicate_state_fail_closed(self):
        for content in ('{}', '[]', 'not-json',
                        '{"active_agents":1,"active_agents":0}',
                        '{"active_agents":0,"pid":111,"updated_at":NaN}'):
            self.put(MAIN_STATE, content)
            self.assert_rejected_unchanged()
        self.p(MAIN_STATE).unlink()
        self.assert_rejected_unchanged()

    def test_stale_alternate_school_state_is_not_silently_ignored(self):
        self.state('/var/lib/assisthub-school/.hermes/gateway_state.json',
                   pid=222, active_agents=1)
        self.assert_rejected_unchanged()

    def test_school_root_state_fallback_and_exact_90_second_boundary(self):
        self.p(SCHOOL_STATE).unlink()
        self.state('/var/lib/assisthub-school/.hermes/gateway_state.json', pid=222,
                   updated_at=(NOW-timedelta(seconds=90)).isoformat())
        self.state(updated_at=(NOW-timedelta(seconds=90)).isoformat())
        self.assertTrue(self.tool.run('apply-config')['runtime_reload_required'])

    def test_dead_process_wrong_mainpid_and_backend_failure(self):
        for runtime in (
                wf.Runtime(main_pid=lambda unit: 333, pid_alive=lambda pid: True,
                           now=lambda: NOW, euid=lambda: 0),
                wf.Runtime(main_pid=self.runtime.main_pid, pid_alive=lambda pid: False,
                           now=lambda: NOW, euid=lambda: 0),
                wf.Runtime(main_pid=lambda unit: False, pid_alive=lambda pid: True,
                           now=lambda: NOW, euid=lambda: 0)):
            self.tool = wf.Finalizer(self.root, runtime=runtime)
            self.assert_rejected_unchanged()
        self.tool = wf.Finalizer(self.root, runtime=self.runtime)
        with mock.patch.object(self.runtime, 'main_pid', side_effect=OSError('private diagnostic')):
            self.assert_rejected_unchanged()

    def test_nonblocking_lock_and_production_root_guard(self):
        import fcntl
        lock = self.p('/run/assisthub-deploy.lock')
        with lock.open('w') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assert_rejected_unchanged()
        runtime = wf.Runtime(euid=lambda: 1000)
        with self.assertRaises(wf.FinalizeError):
            wf.Finalizer(runtime=runtime).run('apply-config')
        with self.assertRaises(wf.FinalizeError):
            wf.Finalizer(runtime=runtime).run('rollback-config', backup_dir='/unused')

    def test_invalid_config_paths_and_flags_are_rejected_before_any_write(self):
        original = self.p(PROFILE).read_bytes()
        for value in ('[]', 'platforms: []', 'platforms: {feishu: false}',
                      'platforms: {feishu: {enabled: "true"}}',
                      'platforms: {feishu: {enabled: 1}}',
                      'platforms: {feishu: {enabled: true, enabled: false}}',
                      'platforms: [private-diagnostic', 'a: &a [*a]'):
            with self.subTest(value=value):
                self.put(PROFILE, value)
                self.assert_rejected_unchanged()
                self.assertEqual(self.backup_dirs(), [])
        self.put(PROFILE, original)
        self.p(PROFILE).unlink()
        self.assert_rejected_unchanged()
        self.p(PROFILE).symlink_to(self.p(MAIN))
        self.assert_rejected_unchanged()

    def test_symlink_directory_state_lock_and_backup_rejected(self):
        for logical in (MAIN_STATE, '/run/assisthub-deploy.lock'):
            path = self.p(logical)
            saved = path.read_bytes() if path.exists() else b''
            path.unlink(missing_ok=True)
            other = self.root / 'symlink-target'
            other.write_bytes(saved)
            path.symlink_to(other)
            self.assert_rejected_unchanged()
            path.unlink()
            path.write_bytes(saved)
        path = self.p('/home/hermes/.hermes/profiles/specialist')
        moved = self.root / 'moved-profile'
        path.rename(moved)
        path.symlink_to(moved, target_is_directory=True)
        self.assert_rejected_unchanged()

    def test_write_error_recovers_partial_and_previously_written_files(self):
        before = self.snapshot()
        real_write = wf.write_in_place
        calls = []

        def broken(handle, data):
            calls.append(handle.logical)
            if len(calls) == 2:
                os.lseek(handle.fd, 0, os.SEEK_SET)
                os.write(handle.fd, data[:20])
                os.ftruncate(handle.fd, 20)
                raise OSError('private write diagnostic')
            return real_write(handle, data)

        with mock.patch.object(wf, 'write_in_place', side_effect=broken):
            with self.assertRaises(wf.FinalizeError):
                self.tool.run('apply-config')
        for name, value in before.items():
            after = self.snapshot()[name]
            self.assertEqual(after[:5], value[:5])
        self.assertGreaterEqual(len(calls), 4)
        manifest = json.loads((self.backup_dirs()[0] / 'manifest.json').read_text())
        self.assertEqual(manifest['files'], [])

    def test_rechecks_state_before_each_write_and_recovers_if_busy(self):
        original = self.p(MAIN).read_bytes()
        real_write = wf.write_in_place

        def become_busy(handle, data):
            result = real_write(handle, data)
            if handle.logical == MAIN:
                self.state(active_agents=1)
            return result

        with mock.patch.object(wf, 'write_in_place', side_effect=become_busy):
            with self.assertRaises(wf.FinalizeError):
                self.tool.run('apply-config')
        self.assertEqual(self.p(MAIN).read_bytes(), original)
        self.assertIn(b'enabled: true #', self.p(PROFILE).read_bytes())

    def test_rollback_only_switch_preserving_later_edits_and_idempotency(self):
        result = self.tool.run('apply-config')
        for path in (MAIN, PROFILE, SCHOOL):
            with self.p(path).open('a') as stream:
                stream.write('later_setting: keep-me\n')
        # These switches were NOT changed by this batch. Subsequent operator
        # changes here must survive rollback of the three original targets.
        self.put(DISABLED, self.p(DISABLED).read_bytes().replace(
            b'enabled: false #', b'enabled: true #'))
        with self.p(ABSENT).open('a') as stream:
            stream.write('later_setting: untouched\n')
        before = self.snapshot()
        rolled = self.tool.run('rollback-config', backup_dir=result['backup_dir'])
        self.assertTrue(rolled['runtime_reload_required'])
        for name, value in before.items():
            expected = value[0]
            if '/' + name in (MAIN, PROFILE, SCHOOL):
                expected = expected.replace(b'enabled: false #', b'enabled: true #')
                self.assertEqual(self.snapshot()[name][1:5], value[1:5])
            self.assertEqual(self.snapshot()[name][0], expected)
        again = self.tool.run('rollback-config', backup_dir=result['backup_dir'])
        self.assertFalse(again['runtime_reload_required'])

    def test_rollback_busy_missing_config_manifest_or_backup_never_writes(self):
        backup = self.tool.run('apply-config')['backup_dir']
        self.state(SCHOOL_STATE, pid=222, active_agents=1)
        self.assert_rejected_unchanged('rollback-config', backup)
        self.state(SCHOOL_STATE, pid=222)
        self.p(PROFILE).unlink()
        self.assert_rejected_unchanged('rollback-config', backup)
        self.assert_rejected_unchanged('rollback-config', '/root/elsewhere')

    def test_backup_symlink_permissions_malformed_manifest_and_missing_copy(self):
        backup = self.tool.run('apply-config')['backup_dir']
        manifest = self.p(backup + '/manifest.json')
        saved = manifest.read_bytes()
        original = json.loads(saved)
        variants = [b'{}', b'[]', b'{"files":false}',
                    json.dumps({'files': [dict(original['files'][0], path='/etc/passwd')]}).encode(),
                    json.dumps({'files': [dict(original['files'][0], before_enabled=False)]}).encode(),
                    json.dumps({'files': original['files'] * 2}).encode()]
        for content in variants:
            manifest.write_bytes(content)
            self.assert_rejected_unchanged('rollback-config', backup)
        manifest.write_bytes(saved)
        for path in (self.p(backup), manifest, self.p(backup + '/config-0000.yaml')):
            mode = stat.S_IMODE(path.stat().st_mode)
            path.chmod(0o755 if path.is_dir() else 0o644)
            self.assert_rejected_unchanged('rollback-config', backup)
            path.chmod(mode)
        manifest.unlink()
        other = self.root / 'manifest-copy.json'
        other.write_bytes(saved)
        manifest.symlink_to(other)
        self.assert_rejected_unchanged('rollback-config', backup)
        manifest.unlink()
        manifest.write_bytes(saved)
        manifest.chmod(0o600)
        self.p(backup + '/config-0000.yaml').unlink()
        self.assert_rejected_unchanged('rollback-config', backup)

    def test_rollback_write_error_restores_pre_rollback_state_with_later_edits(self):
        backup = self.tool.run('apply-config')['backup_dir']
        for path in (MAIN, PROFILE, SCHOOL):
            with self.p(path).open('a') as stream:
                stream.write('later_setting: must-survive-error\n')
        before = self.snapshot()
        real_write = wf.write_in_place
        count = 0

        def broken(handle, data):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('private diagnostic')
            return real_write(handle, data)

        with mock.patch.object(wf, 'write_in_place', side_effect=broken):
            with self.assertRaises(wf.FinalizeError):
                self.tool.run('rollback-config', backup_dir=backup)
        for name, snap in before.items():
            self.assertEqual(self.snapshot()[name][:5], snap[:5])

    def test_failed_recovery_is_reported_with_backup_and_nonzero_exit(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(wf, 'write_in_place', side_effect=OSError(SECRET)):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = wf.main(['apply-config', '--root', str(self.root)], runtime=self.runtime)
        self.assertEqual(code, 1)
        result = json.loads(stderr.getvalue())
        self.assertEqual(result['error'], 'recovery_incomplete')
        self.assertTrue(result['runtime_reload_required'])
        self.assertTrue(self.p(result['backup_dir']).is_dir())
        self.assertNotIn(SECRET, stdout.getvalue() + stderr.getvalue())

    def test_backup_creation_error_and_hardlink_never_change_config(self):
        with mock.patch.object(self.tool, 'manifest', side_effect=OSError(SECRET)):
            self.assert_rejected_unchanged()
        os.link(self.p(MAIN), self.root / 'hardlink-to-config')
        self.assert_rejected_unchanged()

    def test_cli_success_with_both_root_positions_and_targeted_rollback(self):
        reports = []
        for args in (['--root', str(self.root), 'plan'],
                     ['apply-config', '--root', str(self.root)]):
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = wf.main(args, runtime=self.runtime)
            self.assertEqual(code, 0, stderr.getvalue())
            self.assertNotIn(SECRET, stdout.getvalue())
            reports.append(json.loads(stdout.getvalue()))
        self.assertFalse(reports[0]['runtime_reload_required'])
        self.assertTrue(reports[1]['runtime_reload_required'])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = wf.main(['rollback-config', '--root', str(self.root),
                            '--backup-dir', reports[1]['backup_dir']], runtime=self.runtime)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(stdout.getvalue())['runtime_reload_required'])

    def test_yaml_alias_cannot_change_another_platform(self):
        self.put(MAIN, 'platforms:\n  feishu: {enabled: &flag true}\n'
                       '  wecom: {enabled: *flag}\n')
        self.assert_rejected_unchanged()

    def test_replace_flag_rejects_non_plain_boolean_spans(self):
        for raw in UNSAFE_FLAG_CONFIGS:
            for desired in (False, True):
                original = raw if not desired else raw.replace(b'true', b'false')
                with self.subTest(raw=original, desired=desired):
                    with self.assertRaises(wf.FinalizeError) as caught:
                        wf.replace_flag(original, MAIN, desired)
                    self.assertEqual(caught.exception.code, 'ambiguous_flag')
                    self.assertEqual(caught.exception.path, MAIN)

    def test_apply_unsafe_scalar_never_writes_or_creates_deployment_state(self):
        self.put(wf.LOCK, b'fixture-existing-deploy-lock\n')
        lock = self.p(wf.LOCK)
        for raw in UNSAFE_FLAG_CONFIGS:
            with self.subTest(raw=raw):
                # MAIN and PROFILE are valid earlier targets: none may be
                # written before the unsafe SCHOOL scalar is rejected.
                self.put(SCHOOL, raw)
                before = self.snapshot()
                paths_before = set(self.root.rglob('*'))
                lock_before = (lock.read_bytes(), lock.stat().st_mtime_ns)
                with mock.patch.object(wf, 'write_in_place', wraps=wf.write_in_place) as write:
                    with self.assertRaises(wf.FinalizeError) as caught:
                        self.tool.run('apply-config')
                    self.assertEqual(caught.exception.code, 'ambiguous_flag')
                    self.assertEqual(caught.exception.path, SCHOOL)
                    self.assertIsNone(caught.exception.backup_dir)
                    self.assertFalse(caught.exception.reload_required)
                    write.assert_not_called()
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(set(self.root.rglob('*')), paths_before)
                self.assertEqual((lock.read_bytes(), lock.stat().st_mtime_ns), lock_before)
                self.assertFalse(self.p(wf.BACKUPS).exists())

    def test_unicode_crlf_flow_style_and_no_feishu_node(self):
        self.put(PROFILE, ('# 中文\r\nplatforms: {feishu: {enabled: TRUE, token: '
                           + SECRET + '}, wecom: {enabled: true}}\r\n').encode())
        before = self.p(PROFILE).read_bytes()
        self.tool.run('apply-config')
        self.assertEqual(self.p(PROFILE).read_bytes(), before.replace(b'TRUE', b'false'))
        self.assertNotIn('feishu', yaml.safe_load(self.p(ABSENT).read_text())['platforms'])

    def test_cli_errors_never_echo_yaml_or_backend_diagnostics(self):
        self.put(PROFILE, 'platforms: [ ' + SECRET)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = wf.main(['apply-config', '--root', str(self.root)], runtime=self.runtime)
        self.assertEqual(code, 1)
        self.assertNotIn(SECRET, stdout.getvalue() + stderr.getvalue())
        json.loads(stderr.getvalue())

    def test_default_systemctl_is_read_only_and_liveness_has_no_signal(self):
        with mock.patch.object(wf.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, '111\n', '')
            self.assertEqual(wf.system_main_pid('hermes-gateway-7944f2ae.service'), 111)
        args = run.call_args.args[0]
        self.assertEqual(args, ['systemctl', 'show', 'hermes-gateway-7944f2ae.service',
                                '--property=MainPID', '--value'])
        for output in ('0\n', 'False\n', '1.0\n', '111\n222\n', ''):
            with mock.patch.object(wf.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 0, output, SECRET)
                with self.assertRaises(wf.FinalizeError):
                    wf.system_main_pid('assisthub-school.service')
        with mock.patch.object(Path, 'read_text', return_value='111 (gateway name) S 0 0'):
            self.assertTrue(wf.process_alive(111))
        with mock.patch.object(Path, 'read_text', return_value='111 (gateway name) Z 0 0'):
            self.assertFalse(wf.process_alive(111))


if __name__ == '__main__':
    unittest.main()
