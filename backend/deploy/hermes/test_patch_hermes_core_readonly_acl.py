"""Native policy regression; no production writes, accounts or subprocess ACL tools.

HERMES_ACL_SOURCE_FILE selects the native hermes_constants.py to validate.
Linux additionally exercises the real POSIX ACL xattr/chmod mask behavior.
"""
import ast
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('core_acl_patch', HERE / 'patch_hermes_core_readonly_acl.py')
patcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(patcher)
CORE_UID = 25008


def acl(grant, mask=0, extra=()):
    entries = [(1, 7, 0xffffffff), (2, grant, CORE_UID), *extra,
               (4, 0, 0xffffffff), (16, mask, 0xffffffff), (32, 0, 0xffffffff)]
    return struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *entry) for entry in entries)


def entries(raw):
    return list(struct.iter_unpack('<HHI', raw[4:]))


class ACLKernel:
    """Model Linux's mask update; real directory descriptors/modes are still used."""
    def __init__(self):
        self.records = {}; self.environ = {}

    def __getattr__(self, name):
        return getattr(os, name)

    def key(self, path):
        info = os.fstat(path) if isinstance(path, int) else os.stat(path)
        return info.st_dev, info.st_ino

    def install(self, path, raw):
        self.records[self.key(path)] = raw

    def getxattr(self, path, name):
        if name != 'system.posix_acl_access' or self.key(path) not in self.records:
            raise OSError('no fixture ACL')
        return self.records[self.key(path)]

    def update_mask(self, path, mode):
        key = self.key(path)
        if key in self.records:
            self.records[key] = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', tag,
                (mode >> 3) & 7 if tag == 16 else perm, uid) for tag, perm, uid in entries(self.records[key]))

    def chmod(self, path, mode):
        os.chmod(path, mode); self.update_mask(path, mode)

    def fchmod(self, fd, mode):
        os.fchmod(fd, mode); self.update_mask(fd, mode)


class CoreReadonlyACLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get('HERMES_ACL_SOURCE_FILE', '/Users/run176504/.hermes/hermes-agent/hermes_constants.py')
        cls.source = Path(source).read_text()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve(); self.home = self.root / '.hermes'
        self.home.mkdir(); (self.home / 'skills').mkdir(); (self.home / 'secrets').mkdir()
        self.kernel = ACLKernel(); self.chowned = []
        self.ns = {'Path': Path, 'os': self.kernel, 'get_hermes_home': lambda: self.home,
            'get_managed_system': lambda home: None, '_container_or_chmod_skipped': lambda: False,
            '_chown_to_hermes_uid': lambda path: self.chowned.append(path)}
        tree = ast.parse(patcher.patched_source(self.source))
        nodes = [node for node in tree.body if (isinstance(node, ast.FunctionDef) and node.name in {
            '_assisthub_core_acl_chmod', 'apply_secure_dir_policy'}) or
            (isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and
                target.id == '_ASSISTHUB_CORE_ACL_HOME' for target in node.targets))]
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'native-core-acl-policy', 'exec'), self.ns)
        self.ns['_ASSISTHUB_CORE_ACL_HOME'] = self.home
        self.stack = contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('sys.platform', 'linux'))
        self.stack.enter_context(patch('pwd.getpwnam', return_value=SimpleNamespace(pw_uid=CORE_UID)))

    def secure(self, path, **kwargs):
        self.ns['apply_secure_dir_policy'](path, **kwargs)

    def mask(self, path):
        return next(perm for tag, perm, uid in entries(self.kernel.getxattr(path, 'system.posix_acl_access')) if tag == 16)

    def test_reproduces_mask_loss_then_config_initialization_preserves_exact_core_reads(self):
        for path, grant in ((self.home, 1), (self.home / 'skills', 5)):
            self.kernel.install(path, acl(grant, grant))
            self.kernel.chmod(path, 0o700)
            self.assertEqual(self.mask(path), 0)  # failing native initialization behavior
            for _ in range(3):
                self.secure(path)
                self.assertEqual(self.mask(path), grant)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 | (grant << 3))
            self.assertEqual(next(perm for tag, perm, uid in entries(self.kernel.getxattr(path,
                'system.posix_acl_access')) if tag == 4), 0)
        self.assertEqual(len(self.chowned), 6)

    def test_sensitive_siblings_other_profiles_and_absent_grants_stay_owner_only(self):
        for path in (self.home / 'secrets', self.home / 'profiles' / 'school', self.root / 'other' / 'skills'):
            path.mkdir(parents=True, exist_ok=True); self.kernel.install(path, acl(5, 5))
            self.secure(path); self.assertEqual(self.mask(path), 0)
        self.secure(self.home)
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        self.assertNotIn(self.kernel.key(self.home), self.kernel.records)
        self.kernel.install(self.home / 'skills', acl(5, 5))
        self.secure(self.home / 'skills', home=self.home / 'profiles' / 'school')
        self.assertEqual(self.mask(self.home / 'skills'), 0)

    def test_other_named_or_group_grants_and_core_write_grants_are_not_activated(self):
        path = self.home / 'skills'
        for raw in (acl(7, 7), acl(1, 1), acl(5, 0, [(2, 5, CORE_UID + 1)]),
                    acl(5, 0, [(8, 5, CORE_UID + 2)]),
                    acl(5).replace(struct.pack('<HHI', 4, 0, 0xffffffff), struct.pack('<HHI', 4, 5, 0xffffffff)),
                    b'bad ACL'):
            self.kernel.install(path, raw)
            self.assertFalse(self.ns['_assisthub_core_acl_chmod'](path, 0o700))
        self.kernel.install(path, acl(5, 0, [(2, 0, CORE_UID + 1)]))
        self.secure(path); self.assertEqual(self.mask(path), 5)

    def test_symlink_exact_target_and_parent_are_not_exempted(self):
        skills = self.home / 'skills'; skills.rmdir(); skills.symlink_to(self.home / 'secrets', target_is_directory=True)
        self.assertFalse(self.ns['_assisthub_core_acl_chmod'](skills, 0o700))
        actual = self.root / 'real-home'; self.home.rename(actual); self.home.symlink_to(actual, target_is_directory=True)
        self.assertFalse(self.ns['_assisthub_core_acl_chmod'](self.home, 0o700))

    def test_managed_container_explicit_modes_and_missing_identity_keep_native_policy(self):
        self.kernel.install(self.home, acl(1, 0))
        self.ns['get_managed_system'] = lambda home: 'managed'
        self.secure(self.home); self.assertEqual(self.mask(self.home), 0); self.assertEqual(self.chowned, [])
        self.ns['get_managed_system'] = lambda home: None
        self.ns['_container_or_chmod_skipped'] = lambda: True
        self.secure(self.home); self.assertEqual(self.mask(self.home), 0)
        self.ns['_container_or_chmod_skipped'] = lambda: False
        self.kernel.environ['HERMES_HOME_MODE'] = '700'
        self.secure(self.home); self.assertEqual(self.mask(self.home), 0)
        self.kernel.environ.clear()
        with patch('pwd.getpwnam', side_effect=KeyError):
            self.secure(self.home); self.assertEqual(self.mask(self.home), 0)

    def test_patch_is_idempotent_and_rejects_native_or_partial_drift(self):
        fixed = patcher.patched_source(self.source)
        self.assertEqual(patcher.patched_source(fixed), fixed)
        for source in (self.source.replace('explicit_mode or "700"', 'explicit_mode or "755"'),
                       fixed.replace('os.fchmod(fd, 0o700 | (required << 3))', 'os.fchmod(fd, 0o777)'),
                       fixed.replace(patcher.PATCHED_CHMOD, patcher.CHMOD)):
            with self.assertRaises(ValueError): patcher.patched_source(source)

    def test_check_apply_and_source_symlink_guard(self):
        target = self.root / 'hermes_constants.py'; target.write_text(self.source); target.chmod(0o640)
        with contextlib.redirect_stdout(io.StringIO()):
            patcher.main([str(self.root), '--check']); self.assertEqual(target.read_text(), self.source)
            patcher.main([str(self.root)]); first = target.read_text()
            patcher.main([str(self.root)]); self.assertEqual(target.read_text(), first)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
        alias = self.root / 'alias'; alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink_source'): patcher.main([str(alias), '--check'])


class LinuxACLIntegrationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'linux', 'real Linux POSIX ACL kernel required')
    def test_real_kernel_chmod_preserves_existing_named_core_grant(self):
        source = Path(os.environ['HERMES_ACL_SOURCE_FILE']).read_text()
        tree = ast.parse(patcher.patched_source(source))
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in {
            '_assisthub_core_acl_chmod', 'apply_secure_dir_policy'}]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve(); (home / 'skills').mkdir()
            ns = {'Path': Path, 'os': os, '_ASSISTHUB_CORE_ACL_HOME': home, 'get_hermes_home': lambda: home,
                'get_managed_system': lambda home: None, '_container_or_chmod_skipped': lambda: False,
                '_chown_to_hermes_uid': lambda path: None}
            exec(compile(ast.Module(body=nodes, type_ignores=[]), 'native-core-acl-linux', 'exec'), ns)
            with patch.dict(os.environ, {}, clear=True), patch('pwd.getpwnam', return_value=SimpleNamespace(pw_uid=CORE_UID)):
                for path, grant in ((home, 1), (home / 'skills', 5)):
                    os.setxattr(path, 'system.posix_acl_access', acl(grant, grant))
                    os.chmod(path, 0o700)
                    self.assertEqual(next(p for tag, p, uid in entries(os.getxattr(path,
                        'system.posix_acl_access')) if tag == 16), 0)
                    for _ in range(2): ns['apply_secure_dir_policy'](path)
                    self.assertEqual(os.getxattr(path, 'system.posix_acl_access'), acl(grant, grant))


if __name__ == '__main__':
    unittest.main()
