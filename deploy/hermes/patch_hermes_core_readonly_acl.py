#!/usr/bin/env python3
"""Preserve existing Core read-only ACLs on the two default-profile directories.

Usage: python3 patch_hermes_core_readonly_acl.py HERMES_SOURCE_ROOT [--check]
No ACL is created. No service, namespace, credential or sibling policy is changed.
--check validates applicability/idempotence without writing; refuse source drift.
"""
import argparse
import ast
import os
from pathlib import Path
import tempfile

MARKER = 'assisthub-core-readonly-acl-v1'
CHMOD = '        os.chmod(path, mode)\n'
PATCHED_CHMOD = '''        if explicit_mode or not _assisthub_core_acl_chmod(path, mode, home=home):
            os.chmod(path, mode)
'''
POLICY_BODY = '''    if get_managed_system(home) is not None:
        return
    explicit_mode = os.environ.get("HERMES_HOME_MODE", "").strip()
    if _container_or_chmod_skipped() and not explicit_mode:
        _chown_to_hermes_uid(path)
        return
    try:
        mode = int(explicit_mode or "700", 8)
    except ValueError:
        mode = 0o700
    try:
        os.chmod(path, mode)
    except (OSError, NotImplementedError):
        pass
    _chown_to_hermes_uid(path)
'''
SIGNATURE = 'def apply_secure_dir_policy(path, *, home: str | Path | None = None) -> None:\n'
HELPER = '''# assisthub-core-readonly-acl-v1: retain existing, exclusive Core ACL grants only.
_ASSISTHUB_CORE_ACL_HOME = Path("/home/hermes/.hermes")


def _assisthub_core_acl_chmod(path, mode, *, home=None):
    import pwd
    import stat
    import struct
    import sys

    fd = None
    try:
        target = Path(path)
        default = _ASSISTHUB_CORE_ACL_HOME
        required = {default: 1, default / "skills": 5}.get(target)
        if (sys.platform != "linux" or mode != 0o700 or required is None
                or Path(home if home is not None else get_hermes_home()) != default):
            return False
        # Refuse aliases and symlink ancestors; chmod the verified descriptor.
        for node in (target, *target.parents):
            if not stat.S_ISDIR(node.lstat().st_mode):
                return False
        fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(fd)
        current = target.lstat()
        if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino) or target.resolve() != target:
            return False
        core_uid = pwd.getpwnam("assisthub-core").pw_uid
        if core_uid <= 0 or core_uid == info.st_uid:
            return False
        raw = os.getxattr(fd, "system.posix_acl_access")
        # Linux POSIX ACL xattr v2: header, then (tag, permissions, uid/gid).
        if len(raw) > 4096 or len(raw) < 4 or raw[:4] != struct.pack("<I", 2) or (len(raw)-4) % 8:
            return False
        entries = list(struct.iter_unpack("<HHI", raw[4:]))
        base = {tag: [(perm, uid) for kind, perm, uid in entries if kind == tag]
                for tag in (1, 4, 16, 32)}
        if (base[1] != [(7, 0xffffffff)] or base[4] != [(0, 0xffffffff)]
                or base[32] != [(0, 0xffffffff)] or len(base[16]) != 1
                or base[16][0][1] != 0xffffffff or base[16][0][0] > 7):
            return False
        grants = [(perm, uid) for tag, perm, uid in entries if tag == 2 and uid == core_uid]
        if grants != [(required, core_uid)]:
            return False
        for tag, perm, uid in entries:
            if tag not in (1, 2, 4, 8, 16, 32) or perm > 7:
                return False
            if tag in (2, 8) and not (tag == 2 and uid == core_uid) and perm:
                return False  # a wider mask must not activate anyone else's grant
        os.fchmod(fd, 0o700 | (required << 3))
        return True
    except (OSError, KeyError, ValueError, AttributeError, NotImplementedError):
        return False
    finally:
        if fd is not None:
            os.close(fd)


'''


def patched_source(source):
    if MARKER in source:
        if source.count(MARKER) != 1 or source.count(HELPER) != 1 or source.count(PATCHED_CHMOD) != 1:
            raise ValueError('core_acl_partial_or_changed_patch')
        original = source.replace(HELPER, '', 1).replace(PATCHED_CHMOD, CHMOD, 1)
    else:
        original = source
    tree = ast.parse(original)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == 'apply_secure_dir_policy']
    if len(functions) != 1 or any(getattr(node, 'name', '').startswith('_assisthub_core_acl') for node in tree.body):
        raise ValueError('core_acl_policy_anchor_missing_or_ambiguous')
    function = functions[0]
    expected = ast.parse(SIGNATURE + POLICY_BODY).body[0]
    body = function.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    if (ast.dump(function.args) != ast.dump(expected.args)
            or ast.dump(function.returns) != ast.dump(expected.returns)
            or function.decorator_list or [ast.dump(node) for node in body] != [ast.dump(node) for node in expected.body]):
        raise ValueError('core_acl_canonical_policy_changed')
    segment = ast.get_source_segment(original, function) + '\n'
    if segment.count(CHMOD) != 1:
        raise ValueError('core_acl_chmod_anchor_changed')
    result = original.replace(segment, HELPER + segment.replace(CHMOD, PATCHED_CHMOD, 1), 1)
    compile(result, 'hermes_constants.py', 'exec')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    path = args.source_root.absolute() / 'hermes_constants.py'
    for node in (path, *path.parents):
        if node.is_symlink():
            raise ValueError('core_acl_symlink_source_refused')
    if not path.is_file():
        raise ValueError('core_acl_regular_source_required')
    source = path.read_text(encoding='utf-8')
    result = patched_source(source)
    if not args.check and result != source:
        fd, temporary = tempfile.mkstemp(prefix='.core-readonly-acl-', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(result)
            os.chmod(temporary, path.stat().st_mode & 0o777)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    print('Core read-only ACL: validated' if args.check else 'Core read-only ACL: installed or already present')


if __name__ == '__main__':
    main()
