"""Metadata fixtures only: no real systemd, credential changes or Linux claim."""
import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    'proof_a5', Path(__file__).with_name('verify_cross_uid_linux_a4.py'))
proof = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(proof)


class RuntimeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.hermes = SimpleNamespace(pw_name='hermes-fixture', pw_uid=1001, pw_gid=1001)
        self.core = SimpleNamespace(pw_name='core-fixture', pw_uid=994, pw_gid=984)
        self.accounts = {x.pw_name: x for x in (self.hermes, self.core)}
        self.units = {'hermes-fixture.service': self.metadata('hermes-fixture', '1001', 111),
                      'core-fixture.service': self.metadata('core-fixture', '984', 222)}
        self.proc = {111: self.process(1001, 1001, [980, 984, 1001, 1002]),
                     222: self.process(994, 984, [984, 1002]),
                     333: self.process(994, 984, [984, 1002])}
        self.start = {111: 10001, 222: 10002, 333: 10003}
        self.calls = []
        self.patches = [
            patch.object(proof.pwd, 'getpwnam', side_effect=self.accounts.__getitem__),
            patch.object(proof.grp, 'getgrnam', return_value=SimpleNamespace(gr_gid=1002)),
            patch.object(proof.os, 'getgrouplist', side_effect=lambda n, g: [g]),
            patch.object(proof, 'unit_metadata', side_effect=self.unit_metadata),
            patch.object(proof, 'proc_starttime', side_effect=lambda pid: self.start[pid]),
            patch.object(proof, 'proc_identity', side_effect=lambda pid: copy.deepcopy(self.proc[pid])),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def metadata(user, group, pid):
        return dict(Id=('hermes-fixture.service' if pid == 111 else 'core-fixture.service'),
                    LoadState='loaded', ActiveState='active', MainPID=str(pid),
                    User=user, Group=group, SupplementaryGroups='shared-fixture')

    @staticmethod
    def process(uid, gid, groups):
        return dict(uids=[uid]*4, gids=[gid]*4, groups=groups)

    def unit_metadata(self, unit):
        self.calls.append(unit)
        return copy.deepcopy(self.units[unit])

    def plan(self, **changes):
        args = dict(hermes_user=self.hermes.pw_name, core_user=self.core.pw_name,
                    group='shared-fixture', hermes_group=None, core_group=None,
                    hermes_unit='hermes-fixture.service', core_unit='core-fixture.service')
        args.update(changes)
        return proof.identity_plan(SimpleNamespace(**args))

    def test_runtime_groups_override_account_database_without_modification(self):
        plan = self.plan()
        self.assertEqual(plan['core']['groups'], [984, 1002])
        self.assertEqual(plan['hermes']['groups'], [980, 984, 1001, 1002])
        with patch.object(proof.os, 'getgrouplist', side_effect=AssertionError('NSS groups used')):
            proof.check_identities(plan)
        self.assertEqual(proof.child_credentials(plan['core']),
                         dict(user=994, group=984, extra_groups=[984, 1002]))

    def test_account_mode_preserves_membership_requirement(self):
        with self.assertRaisesRegex(proof.IdentityError, 'shared group'):
            self.plan(hermes_unit=None, core_unit=None)
        with patch.object(proof.os, 'getgrouplist', side_effect=lambda n, g: [g, 1002]):
            self.assertEqual(self.plan(hermes_unit=None, core_unit=None)['source'], 'account')

    def test_both_explicit_units_required(self):
        for key in ('hermes_unit', 'core_unit'):
            with self.subTest(key=key), self.assertRaises(proof.IdentityError):
                self.plan(**{key: None})

    def test_unit_metadata_rejections(self):
        for key, bad in [('User', '1001'), ('Group', '1001'), ('MainPID', '0'),
                         ('MainPID', '1'), ('MainPID', 'no-pid'), ('Id', 'other.service'),
                         ('LoadState', 'not-found'), ('ActiveState', 'inactive')]:
            with self.subTest(key=key, value=bad):
                original = self.units['core-fixture.service'][key]
                self.units['core-fixture.service'][key] = bad
                with self.assertRaises(proof.IdentityError):
                    self.plan()
                self.units['core-fixture.service'][key] = original

    def test_numeric_user_and_default_systemd_group(self):
        self.units['core-fixture.service'].update(User='994', Group='')
        self.assertEqual(self.plan()['core']['gid'], 984)

    def test_proc_credentials_and_missing_shared_group_reject(self):
        for key, bad in [('uids', [994, 0, 994, 994]), ('uids', [994]*3),
                         ('gids', [984, 984, 0, 984]), ('groups', [984]),
                         ('groups', [984, 1002, 1002]), ('groups', [-1, 1002])]:
            with self.subTest(key=key, value=bad):
                original = self.proc[222][key]
                self.proc[222][key] = bad
                with self.assertRaises(proof.IdentityError):
                    self.plan()
                self.proc[222][key] = original

    def test_expected_group_can_differ_from_account_primary(self):
        self.units['core-fixture.service']['Group'] = '1002'
        self.proc[222]['gids'] = [1002]*4
        plan = self.plan(core_group='shared-fixture')
        self.assertEqual(proof.child_credentials(plan['core'])['group'], 1002)

    def test_pid_reuse_during_snapshot_rejects(self):
        with patch.object(proof, 'proc_starttime', side_effect=[10, 11]):
            with self.assertRaisesRegex(proof.IdentityError, 'changed'):
                self.plan()

    def test_service_change_during_snapshot_rejects(self):
        first = self.units['hermes-fixture.service']
        second = {**first, 'MainPID': '333'}
        with patch.object(proof, 'unit_metadata', side_effect=[first, second]):
            with self.assertRaisesRegex(proof.IdentityError, 'changed'):
                self.plan()

    def test_group_change_with_same_pid_during_snapshot_rejects(self):
        first = self.proc[111]
        second = {**first, 'groups': [980, 984, 1001, 1002, 1003]}
        with patch.object(proof, 'proc_identity', side_effect=[first, second]):
            with self.assertRaisesRegex(proof.IdentityError, 'changed'):
                self.plan()

    def test_post_check_rejects_restarted_or_changed_process(self):
        for change in ('start', 'groups', 'pid'):
            with self.subTest(change=change):
                plan = self.plan()
                if change == 'start':
                    self.start[222] += 1
                elif change == 'groups':
                    self.proc[222]['groups'].append(980)
                else:
                    self.units['core-fixture.service']['MainPID'] = '333'
                with self.assertRaises(proof.IdentityError):
                    proof.check_identities(plan)
                self.start[222] = 10002
                self.proc[222] = self.process(994, 984, [984, 1002])
                self.units['core-fixture.service']['MainPID'] = '222'

    def test_no_metadata_or_proc_read_errors_are_swallowed(self):
        for name in ('unit_metadata', 'proc_starttime', 'proc_identity'):
            with self.subTest(name=name), patch.object(proof, name, side_effect=OSError('gone')):
                with self.assertRaises(OSError):
                    self.plan()


class MetadataParsingTests(unittest.TestCase):
    def test_read_only_systemctl_and_strict_output(self):
        valid = ('Id=sample.service\nLoadState=loaded\nActiveState=active\nMainPID=222\n'
                 'User=994\nGroup=984\nSupplementaryGroups=shared-fixture\n')
        with patch.object(proof.subprocess, 'run', return_value=SimpleNamespace(stdout=valid)) as run:
            self.assertEqual(proof.unit_metadata('sample.service')['MainPID'], '222')
            command = run.call_args.args[0]
            self.assertEqual(command[0:2], ['systemctl', 'show'])
            self.assertEqual(command[-2:], ['--', 'sample.service'])
        for bad in (valid+'MainPID=333\n', valid.replace('User=994\n', ''), 'bad-output'):
            with self.subTest(bad=bad), patch.object(proof.subprocess, 'run',
                    return_value=SimpleNamespace(stdout=bad)):
                with self.assertRaises(proof.IdentityError):
                    proof.unit_metadata('sample.service')
        for bad in ('--system', '*.service', 'foo\n.service', '../a.service', 'sample.socket'):
            with self.subTest(unit=bad), self.assertRaises(proof.IdentityError):
                proof.unit_metadata(bad)

    def test_proc_status_parser_rejects_malformed_fields(self):
        valid = 'Pid:\t222\nUid:\t994\t994\t994\t994\nGid:\t984\t984\t984\t984\nGroups:\t984 1002\n'
        with patch.object(proof.Path, 'read_text', return_value=valid):
            self.assertEqual(proof.proc_identity(222)['groups'], [984, 1002])
        for bad in (valid.replace('Pid:\t222', 'Pid:\t333'),
                    valid.replace('Groups:\t984 1002\n', ''),
                    valid+'Uid:\t0 0 0 0\n', valid.replace('984 1002', '984 nope')):
            with self.subTest(bad=bad), patch.object(proof.Path, 'read_text', return_value=bad):
                with self.assertRaises(proof.IdentityError):
                    proof.proc_identity(222)

    def test_proc_stat_handles_parentheses_and_pid_mismatch(self):
        text = '222 (name with ) spaces) ' + ' '.join(['S']+['0']*18+['777']+['0']*5)
        with patch.object(proof.Path, 'read_text', return_value=text):
            self.assertEqual(proof.proc_starttime(222), 777)
            with self.assertRaises(proof.IdentityError):
                proof.proc_starttime(333)


if __name__ == '__main__':
    unittest.main()
