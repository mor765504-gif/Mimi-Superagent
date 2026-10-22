#!/usr/bin/env python3
"""Apply an export using a hash inventory; never delete target-owned additions.

No network or git. The caller supplies a clean target checkout. All conflict checks
and staging happen before mutation. First adoption requires an audited baseline.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from export import (MANIFEST, Refusal, Privacy, canonical_json, checked_file,
                    digest, safe_path, stop_check, validate_tree, HERE)

RETAIN = frozenset((
    'deploy/hermes/FEISHU_SUMMON_DEPLOYMENT_2026-10-14.md',
    'deploy/hermes/patch_hermes_feishu_summon.py',
    'deploy/hermes/test_patch_hermes_feishu_summon.py',
    'deploy/hermes/verify_production_admission.py',
))


def managed_path(name):
    p = safe_path(name)
    if (p.parts[0] == '.git' or p.parts[:2] == ('.github', 'workflows')) or name in RETAIN or name == MANIFEST:
        raise Refusal('target-owned path in inventory')
    return p


def load_manifest(path):
    obj = json.loads(path.read_text())
    if obj.get('version') != 1 or not isinstance(obj.get('files'), dict):
        raise Refusal('invalid managed inventory')
    for name, entry in obj['files'].items():
        managed_path(name)
        if (not isinstance(entry, dict) or set(entry) != {'sha256', 'mode'} or
            not isinstance(entry['sha256'], str) or len(entry['sha256']) != 64 or
            any(c not in '0123456789abcdef' for c in entry['sha256']) or entry['mode'] not in ('644', '755')):
            raise Refusal('invalid managed hash or mode')
    return obj


def current_entry(path):
    return {'sha256': digest(path.read_bytes()), 'mode': '755' if path.stat().st_mode & 0o111 else '644'}


def check_parents(root, name):
    current = root
    for part in safe_path(name).parts[:-1]:
        current = current/part
        if current.is_symlink() or (current.exists() and not current.is_dir()):
            raise Refusal('unsafe target parent')
    leaf = root/name
    if leaf.is_symlink() or (leaf.exists() and not leaf.is_file()):
        raise Refusal('unsafe target file')


def synchronize(export_dir, target, policy, baseline=None):
    stop_check()
    export_dir, target = Path(export_dir), Path(target)
    if export_dir.is_symlink() or target.is_symlink() or not target.is_dir():
        raise Refusal('unsafe synchronization root')
    if export_dir.resolve() == target.resolve() or export_dir.resolve() in target.resolve().parents or target.resolve() in export_dir.resolve().parents:
        raise Refusal('overlapping synchronization roots')
    privacy = Privacy(policy)
    new = load_manifest(checked_file(export_dir, MANIFEST))
    present = {p.relative_to(export_dir).as_posix() for p in export_dir.rglob('*') if p.is_file()}
    if present != set(new['files']) | {MANIFEST} or any(p.is_symlink() for p in export_dir.rglob('*')):
        raise Refusal('unexpected export entries')
    for name, entry in new['files'].items():
        f = checked_file(export_dir, name)
        if current_entry(f) != entry:
            raise Refusal('export hash mismatch')
        if name not in policy.get('public_binary_fixtures', {}):
            privacy.scan(f.read_text(encoding='utf-8'), name)
    check_parents(target, MANIFEST)
    if (target/MANIFEST).exists():
        if baseline is not None:
            raise Refusal('baseline supplied after adoption')
        old = load_manifest(target/MANIFEST)
    elif baseline is not None:
        # The root creates this full hash inventory after separately auditing retained files.
        old = load_manifest(Path(baseline))
    else:
        raise Refusal('first sync requires audited baseline inventory')
    for name in set(old['files']) | set(new['files']):
        check_parents(target, name)
        p = target/name
        if name in old['files']:
            if not p.exists() or current_entry(p) != old['files'][name]:
                raise Refusal('organization edited a managed file; reconcile explicitly')
        elif p.exists():
            # Even identical additions are target-owned until explicitly adopted.
            raise Refusal('new managed path collides with organization addition')
    validate_tree(export_dir)
    stage = Path(tempfile.mkdtemp(prefix='.org-sync-apply-', dir=target.parent))
    changed = []
    removed = sorted(set(old['files']) - set(new['files']))
    try:
        for name in new['files']:
            src = checked_file(export_dir, name)
            dst = stage/name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            dst.chmod(int(new['files'][name]['mode'], 8))
        (stage/MANIFEST).write_bytes(canonical_json(new))
        stop_check()
        # Recheck immediately before applying. Caller must hold single-writer checkout ownership.
        for name, entry in old['files'].items():
            if current_entry(checked_file(target, name)) != entry:
                raise Refusal('target changed during staging')
        for name, entry in new['files'].items():
            dst = target/name
            if dst.exists() and current_entry(dst) == entry:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage/name, dst)
            changed.append(name)
        for name in removed:
            (target/name).unlink()
        os.replace(stage/MANIFEST, target/MANIFEST)
        return {'changed': len(changed), 'removed': len(removed), 'managed': len(new['files'])}
    finally:
        shutil.rmtree(stage)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--export', dest='export_dir', type=Path, required=True)
    p.add_argument('--target', type=Path, required=True)
    p.add_argument('--policy', type=Path, default=HERE/'private-policy.json')
    p.add_argument('--baseline', type=Path)
    a = p.parse_args()
    try:
        result = synchronize(a.export_dir, a.target, json.loads(a.policy.read_text()), a.baseline)
        print(json.dumps({'status': 'PASS', 'counts': result}, sort_keys=True))
        return 0
    except (Refusal, OSError, ValueError, KeyError, TypeError):
        print('Sync refused: inventory, privacy, or organization conflict. Nothing published.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
