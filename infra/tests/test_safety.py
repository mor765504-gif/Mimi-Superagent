"""Failure-injection and initializer tests; credentials are DUMMY or synthetic TEST-ONLY data."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from infra_validation import EXTENSIONS
from unittest import mock
from test_maintenance import OfflineCase, SCRIPTS, dummy_cred, VALID_CONF


def module(name):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class GenkeysTests(OfflineCase):
    def prepare(self):
        self.cred.unlink(missing_ok=True)
        # Run a temporary baseline shell copy; the new wrapper delegates to the
        # adjacent initializer, whose location is kept explicit here.
        source = (SCRIPTS / 'genkeys.sh').read_text().replace('OUT=/root/.runcaihub-cred.json', 'OUT=' + str(self.cred))
        script = self.base / 'genkeys.sh'
        script.write_text(source)
        if (SCRIPTS / 'genkeys.py').exists():
            (self.base / 'genkeys.py').symlink_to(SCRIPTS / 'genkeys.py')
        return ['bash', str(script), '--output', str(self.cred),
                '--user', 'dummy1=2001:db8::1', '--user', 'dummy2=2001:db8::2']

    def test_existing_credentials_never_overwritten(self):
        cmd = self.prepare()
        self.cred.write_text('DUMMY_EXISTING')
        result = subprocess.run(cmd, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.cred.read_text(), 'DUMMY_EXISTING')

    def test_failed_generation_does_not_leave_partial_file(self):
        cmd = self.prepare()
        result = subprocess.run(cmd, env=dict(self.env, DUMMY_GENERATE_FAIL='1'), capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.cred.exists())

    def test_explicit_two_users_have_subscription_fields(self):
        result = subprocess.run(self.prepare(), env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(self.cred.read_text())
        self.assertEqual([u['name'] for u in data['users']], ['dummy1', 'dummy2'])
        self.assertEqual([u['v6'] for u in data['users']], ['2001:db8::1', '2001:db8::2'])
        self.assertTrue(all(u['sub_tag'] for u in data['users']))
        self.assertEqual(len({u['sub_tag'] for u in data['users']}), 2)
        self.assertEqual(self.cred.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(data['reality']['private_key'], result.stdout + result.stderr)
        self.assertNotIn(data['reality']['public_key'], result.stdout + result.stderr)

    def test_concurrent_initializers_exactly_one_succeeds(self):
        cmd = self.prepare()
        env = dict(self.env, DUMMY_GENERATE_DELAY='0.025')
        first = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        second = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        first.communicate(timeout=15)
        second.communicate(timeout=15)
        self.assertEqual(sorted([first.returncode == 0, second.returncode == 0]), [False, True])
        self.assertEqual(len(json.loads(self.cred.read_text())['users']), 2)


class FailureTests(OfflineCase):
    def test_last_variant_validation_failure_leaves_directory_unchanged(self):
        subs = module('subs')
        (self.subs / 'DUMMY_OLD.txt').write_text('DUMMY_OLD')
        real = subs.validate_output
        count = 0
        def fail_last(ext, text):
            nonlocal count
            count += 1
            if count == 8:
                raise ValueError('DUMMY validation error')
            return real(ext, text)
        with mock.patch.object(subs, 'validate_output', side_effect=fail_last):
            with self.assertRaises(ValueError):
                subs.publish(self.cred, self.cfg, self.subs, (os.getuid(), os.getgid()))
        self.assertEqual([p.name for p in self.subs.iterdir()], ['DUMMY_OLD.txt'])
        self.assertEqual((self.subs / 'DUMMY_OLD.txt').read_text(), 'DUMMY_OLD')

    def test_exchange_failure_preserves_all_old_files(self):
        subs = module('subs')
        (self.subs / 'DUMMY_OLD.conf').write_text('DUMMY_OLD')
        with mock.patch.object(subs, 'exchange_directories', side_effect=OSError('DUMMY filesystem failure')):
            with self.assertRaises(OSError):
                subs.publish(self.cred, self.cfg, self.subs, (os.getuid(), os.getgid()))
        self.assertEqual([p.name for p in self.subs.iterdir()], ['DUMMY_OLD.conf'])
        self.assertEqual((self.subs / 'DUMMY_OLD.conf').read_text(), 'DUMMY_OLD')

    def test_cleanup_failure_reports_committed_not_unpublished(self):
        subs = module('subs')
        original = subs.shutil.rmtree
        def fail_retired(path, *args, **kwargs):
            if Path(path).name.startswith('.runcaihub-sub-'):
                raise OSError('DUMMY cleanup failure')
            return original(path, *args, **kwargs)
        with mock.patch.object(subs.shutil, 'rmtree', side_effect=fail_retired):
            self.assertTrue(subs.publish(self.cred, self.cfg, self.subs, (os.getuid(), os.getgid())))
        self.assertEqual(len(list(self.subs.iterdir())), 2 * len(EXTENSIONS))

    def test_concurrent_writer_lock_blocks_build_and_subs(self):
        io = module('infra_io')
        before = self.cfg.read_bytes()
        with io.locked(str(self.cred) + '.lock'):
            self.assertNotEqual(self.build().returncode, 0)
            self.assertNotEqual(self.generate_subs().returncode, 0)
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertEqual(list(self.subs.iterdir()), [])

    def test_symlink_destination_rejected(self):
        saved = self.base / 'original.json'
        self.cfg.rename(saved)
        self.cfg.symlink_to(saved)
        before = saved.read_bytes()
        self.assertNotEqual(self.build().returncode, 0)
        self.assertEqual(saved.read_bytes(), before)

    def test_duplicate_and_cyclic_sections_rejected(self):
        validation = module('infra_validation')
        with self.assertRaises(ValueError):
            validation.validate_conf(VALID_CONF + '\n[Rule]\nFINAL,DIRECT\n')
        with self.assertRaises(ValueError):
            validation.validate_conf(VALID_CONF.replace('AI = select, DUMMY_NODE', 'AI = select, AI'))


class InstallTests(OfflineCase):
    def test_staged_install_contains_all_commands_without_executing_services(self):
        root = self.base / 'staged-system'
        # Baseline exits at root check, safely; new --destdir mode is inert.
        result = subprocess.run(['bash', str(SCRIPTS / 'install.sh'), '--destdir', str(root)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lib = root / 'usr/local/lib/runcaihub'
        for name in ('infra_io.py', 'infra_validation.py', 'genkeys.py', 'genkeys.sh',
                     'buildconfig.py', 'subs.py', 'verify-conf.py', 'verify-v6.py', 'verify-reality.py'):
            self.assertTrue((lib / name).is_file(), name)
        for name in ('status', 'traffic', 'genkeys', 'buildconfig', 'subs', 'verify-conf', 'verify-v6', 'verify-reality'):
            self.assertTrue(os.access(root / ('usr/local/bin/runcaihub-' + name), os.X_OK), name)
        self.assertFalse((root / 'root').exists())
        self.assertFalse((root / 'etc/sing-box').exists())
        self.assertFalse((root / 'srv').exists())


if __name__ == '__main__':
    unittest.main()
