"""Scratch-only filesystem regressions; these do not assert runtime/business success."""
import errno
import importlib.util
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch

from deploy.mimi_cli import mimi_context_features as features


class RollbackPermissionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='plugin-rollback-')
        self.root = Path(self.temp.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.name = 'mimi_orchestration'
        self.v1 = self.source('v1')
        self.v2 = self.source('v2')

    def tearDown(self):
        # Test-owned scratch only; also clean deliberately read-only fixtures.
        for directory, _, _ in os.walk(self.root, followlinks=False):
            os.chmod(directory, 0o700)
        self.temp.cleanup()

    def source(self, version):
        source = self.root / version
        tree = source / self.name
        (tree / 'nested').mkdir(parents=True)
        (tree / 'nested/plugin.py').write_text(version)
        (tree / 'nested/plugin.py').chmod(0o444)
        (tree / 'nested').chmod(0o555)
        tree.chmod(0o555)
        return source

    def install(self, source):
        return features.install_plugins(self.home, source, names=(self.name,))

    def snapshot(self, root):
        return {str(p.relative_to(root)): (stat.S_IMODE(p.lstat().st_mode),
                p.read_bytes() if p.is_file() else None)
                for p in [root, *root.rglob('*')]}

    def assert_writable(self):
        target = self.home / 'plugins' / self.name
        for path in [target, *target.rglob('*')]:
            if path.is_dir():
                self.assertEqual(path.stat().st_mode & 0o700, 0o700)
        self.assertEqual((target / 'nested/plugin.py').stat().st_mode & 0o777, 0o444)

    def test_two_versions_repeat_upgrade_and_rollback_preserve_sources(self):
        original = [self.snapshot(src) for src in (self.v1, self.v2)]
        for source in (self.v1, self.v2, self.v1, self.v2, self.v1):
            self.install(source)
            self.assert_writable()
            self.assertEqual(features.component_hash(self.home/'plugins'/self.name),
                             features.component_hash(source/self.name))
        self.assertEqual(original, [self.snapshot(src) for src in (self.v1, self.v2)])

    def legacy(self):
        import json
        target = self.home / 'plugins' / self.name
        target.parent.mkdir()
        shutil.copytree(self.v1/self.name, target)
        (self.home/'mimi-context-plugin-hashes.json').write_text(
            json.dumps({self.name: features.component_hash(target)}))
        return target

    def test_legacy_identical_readonly_tree_is_repaired(self):
        self.legacy()
        self.install(self.v1)
        self.assert_writable()

    def test_legacy_duplicate_backup_can_be_removed(self):
        target = self.legacy()
        backups = self.home/'mimi-context-plugin-backups'
        backups.mkdir()
        shutil.copytree(target, backups/(self.name+'-'+features.component_hash(target)))
        self.install(self.v2)
        self.assert_writable()
        self.assertEqual(len(list(backups.iterdir())), 1)

    def test_user_edits_and_unrelated_files_are_untouched(self):
        target = self.legacy()
        (target/'nested').chmod(0o755)
        (target/'nested/plugin.py').chmod(0o644)
        (target/'nested/plugin.py').write_text('user edit')
        (target/'nested').chmod(0o555)
        unrelated = self.home/'user.txt'
        unrelated.write_text('keep'); unrelated.chmod(0o400)
        before = self.snapshot(target), self.snapshot(unrelated)
        with self.assertRaisesRegex(ValueError, 'plugin_local_changes'):
            self.install(self.v2)
        self.assertEqual(before, (self.snapshot(target), self.snapshot(unrelated)))

    def test_symlink_boundaries(self):
        outside = self.root/'outside'; outside.mkdir()
        for relative in ('plugins', 'mimi-context-plugin-backups', 'mimi-context-plugin-hashes.json'):
            with self.subTest(relative=relative):
                link = self.home/relative
                link.symlink_to(outside)
                with self.assertRaisesRegex(ValueError, 'plugin_symlink_not_allowed'):
                    self.install(self.v1)
                link.unlink()
                self.assertEqual(list(outside.iterdir()), [])
        (self.home/'plugins').rmdir()
        target = self.legacy()
        (target/'nested').chmod(0o755)
        (target/'nested/link').symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'plugin_symlink_not_allowed'):
            self.install(self.v2)
        self.assertEqual(list(outside.iterdir()), [])

    def test_source_root_symlink_rejected(self):
        alias = self.root/'alias'; alias.mkdir()
        (alias/self.name).symlink_to(self.v1/self.name)
        with self.assertRaisesRegex(ValueError, 'plugin_symlink_not_allowed'):
            self.install(alias)

    def test_home_symlink_rejected(self):
        alias = self.root/'home-alias'; alias.symlink_to(self.home)
        with self.assertRaisesRegex(ValueError, 'plugin_symlink_not_allowed'):
            features.install_plugins(alias, self.v1, names=(self.name,))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_missing_home_remains_supported(self):
        self.home.rmdir()
        self.install(self.v1)
        self.assert_writable()

    def test_success_preserves_unmanaged_tree_and_hardlinked_file(self):
        target = self.legacy()
        user_plugin = self.home/'plugins/custom_plugin'
        user_plugin.mkdir(); (user_plugin/'user.txt').write_text('keep')
        user_plugin.chmod(0o555)
        outside = self.root/'user-hardlink'
        os.link(target/'nested/plugin.py', outside)
        before = self.snapshot(user_plugin), self.snapshot(outside)
        self.install(self.v1)
        self.assert_writable()
        self.assertEqual(before, (self.snapshot(user_plugin), self.snapshot(outside)))

    def test_foreign_owned_entry_rejected_before_chmod(self):
        target = self.legacy()
        original = Path.lstat
        def foreign(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path == target/'nested/plugin.py':
                fields = list(result); fields[4] = os.geteuid()+1
                return os.stat_result(fields)
            return result
        before = self.snapshot(target)
        with patch.object(Path, 'lstat', foreign):
            with self.assertRaisesRegex(ValueError, 'plugin_not_owned'):
                self.install(self.v2)
        self.assertEqual(before, self.snapshot(target))

    def test_failed_copy_cleans_readonly_stage(self):
        original = shutil.copytree
        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError(errno.EIO, 'injected copy failure')
        with patch.object(features.shutil, 'copytree', fail):
            with self.assertRaisesRegex(OSError, 'injected copy failure'):
                self.install(self.v1)
        self.assertEqual(list((self.home/'plugins').iterdir()), [])

    def test_failed_promotion_restores_previous_copy(self):
        before = self.install(self.v1)
        original = os.rename
        def fail(src, dst):
            if Path(src).name.startswith('.'+self.name+'-'):
                raise OSError(errno.EIO, 'injected promotion failure')
            return original(src, dst)
        with patch.object(features.os, 'rename', fail):
            with self.assertRaisesRegex(OSError, 'injected promotion failure'):
                self.install(self.v2)
        self.assertEqual(features.component_hash(self.home/'plugins'/self.name), before[self.name])
        self.assert_writable()
        self.assertEqual(len(list((self.home/'plugins').iterdir())), 1)

    def test_backup_symlink_rejected(self):
        target = self.legacy()
        backups = self.home/'mimi-context-plugin-backups'; backups.mkdir()
        outside = self.root/'outside'; outside.mkdir()
        (backups/(self.name+'-'+features.component_hash(target))).symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'plugin_symlink_not_allowed'):
            self.install(self.v2)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(len(list((self.home/'plugins').iterdir())), 1)

    @unittest.skipUnless(os.environ.get('MIMI_ROLLBACK_PREDECESSOR'),
                         'set MIMI_ROLLBACK_PREDECESSOR to retained release module')
    def test_unchanged_retained_predecessor_can_replace_new_copy(self):
        # Load exact retained code, never patch the installed release.
        spec = importlib.util.spec_from_file_location('retained_context_features',
                                                     os.environ['MIMI_ROLLBACK_PREDECESSOR'])
        old = importlib.util.module_from_spec(spec); spec.loader.exec_module(old)
        old.install_plugins(self.home, self.v1, names=(self.name,))
        self.install(self.v2)
        old.install_plugins(self.home, self.v1, names=(self.name,))
        self.assertEqual(features.component_hash(self.home/'plugins'/self.name),
                         features.component_hash(self.v1/self.name))
        self.install(self.v2)
        old.install_plugins(self.home, self.v1, names=(self.name,))
