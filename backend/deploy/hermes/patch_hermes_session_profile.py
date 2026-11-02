#!/usr/bin/env python3
"""Propagate the native, already-bound runtime profile into session ContextVars.

Usage: python3 patch_hermes_session_profile.py HERMES_SOURCE_ROOT [--check]
Refuse source drift; validate and compile before writing. No identity resolution,
raw-profile/ambient fallback, service installation, or restart happens here.
"""
import argparse
import ast
import os
from pathlib import Path
import tempfile

MARKER = 'assisthub-canonical-session-profile-v1'
ANCHOR = '        from gateway.session_context import set_session_vars\n'
BLOCK = '''        # assisthub-canonical-session-profile-v1: consume ingress identity; never infer default.
        from gateway.session_identity import identity_of
        _session_identity = identity_of(context.source)
        if _session_identity is None or not _session_identity.runtime_profile:
            raise ValueError("canonical_session_identity_required")
'''
OLD = '            profile=getattr(context.source, "profile", "") or "",\n'
NEW = '            profile=_session_identity.runtime_profile,\n'


def patched_source(source):
    if MARKER in source:
        if source.count(MARKER) != 1 or source.count(ANCHOR + BLOCK) != 1 or source.count(NEW) != 1:
            raise ValueError('session_profile_partial_or_changed_patch')
        original = source.replace(ANCHOR + BLOCK, ANCHOR, 1).replace(NEW, OLD, 1)
    else:
        original = source
    tree = ast.parse(original)
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'GatewayRunner']
    if len(classes) != 1:
        raise ValueError('session_profile_class_anchor_missing')
    methods = [n for n in classes[0].body if isinstance(n, ast.FunctionDef) and n.name == '_set_session_env']
    if len(methods) != 1:
        raise ValueError('session_profile_method_anchor_missing')
    method = ast.get_source_segment(original, methods[0])
    parts = (ANCHOR.strip(), 'return set_session_vars(', OLD.strip(), 'cron_session="")')
    if any(method.count(part) != 1 for part in parts):
        raise ValueError('session_profile_source_anchor_changed')
    if [method.index(part) for part in parts] != sorted(method.index(part) for part in parts):
        raise ValueError('session_profile_source_order_changed')
    if original.count(ANCHOR) != 1 or original.count(OLD) != 1:
        raise ValueError('session_profile_ambiguous_anchor')
    result = original.replace(ANCHOR, ANCHOR + BLOCK, 1).replace(OLD, NEW, 1)
    compile(result, 'gateway/run.py', 'exec')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = args.source_root / 'gateway/run.py'
    if path.is_symlink() or not path.is_file():
        raise ValueError('session_profile_regular_source_required')
    source = path.read_text(encoding='utf-8')
    result = patched_source(source)
    if not args.check and result != source:
        fd, temporary = tempfile.mkstemp(prefix='.session-profile-', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(result)
            os.chmod(temporary, path.stat().st_mode & 0o777)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    print('canonical session profile: validated' if args.check else 'canonical session profile: installed or already present')


if __name__ == '__main__':
    main()
