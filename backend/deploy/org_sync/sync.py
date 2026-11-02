#!/usr/bin/env python3
"""Reconcile a sanitized export per file, retaining organization edits and additions.

Only read-only target Git history and git merge-file are used. The caller owns a
clean, single-writer target checkout; publication and retained-tree scanning belong
to publish.py. First adoption still requires an audited inventory.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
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
REASONS = frozenset((
    'new managed path collides with target addition',
    'target deleted managed file',
    'source deletion conflicts with target edit',
    'binary target or source',
    'no recoverable source base',
    'overlapping text edits',
    'text merge unavailable',
))
MARKERS = re.compile(r'(?m)^(?:<{7}|>{7}|\|{7})|^={7}\r?$')


def managed_path(name):
    p = safe_path(name)
    if (p.parts[0] == '.git' or p.parts[:2] == ('.github', 'workflows')) or name in RETAIN or name == MANIFEST:
        raise Refusal('target-owned path in inventory')
    return p


def valid_entry(entry):
    return (isinstance(entry, dict) and set(entry) == {'sha256', 'mode'} and
            isinstance(entry['sha256'], str) and re.fullmatch(r'[0-9a-f]{64}', entry['sha256']) and
            entry['mode'] in ('644', '755'))


def load_manifest(path):
    obj = json.loads(path.read_text())
    if (not isinstance(obj, dict) or type(obj.get('version')) is not int or obj['version'] not in (1, 2) or
        not isinstance(obj.get('files'), dict) or
        not isinstance(obj.get('source_sha'), str) or not re.fullmatch(r'[0-9a-f]{40}', obj['source_sha'])):
        raise Refusal('invalid managed inventory')
    for name, entry in obj['files'].items():
        managed_path(name)
        if not valid_entry(entry):
            raise Refusal('invalid managed hash or mode')
    if obj['version'] == 1:
        if set(obj) != {'version', 'source_sha', 'files'}:
            raise Refusal('invalid legacy inventory')
        return obj
    if set(obj) != {'version', 'source_sha', 'files', 'bases', 'conflicts'} or not isinstance(obj['bases'], dict) or not isinstance(obj['conflicts'], dict):
        raise Refusal('invalid reconciliation inventory')
    for name, text in obj['bases'].items():
        managed_path(name)
        if (name not in obj['files'] or not isinstance(text, str) or
            digest(text.encode('utf-8')) != obj['files'][name]['sha256']):
            raise Refusal('invalid source base')
    for name, conflict in obj['conflicts'].items():
        managed_path(name)
        if (not isinstance(conflict, dict) or set(conflict) != {'reason', 'incoming'} or
            not isinstance(conflict['reason'], str) or conflict['reason'] not in REASONS or
            (conflict['incoming'] is not None and not valid_entry(conflict['incoming']))):
            raise Refusal('invalid reconciliation conflict')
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


def text_bytes(data):
    if b'\0' in data or any(c < 9 or 13 < c < 32 for c in data):
        return None
    try:
        return data.decode('utf-8')
    except UnicodeError:
        return None


def validate_text(data, name, privacy):
    text = text_bytes(data)
    if text is None:
        raise Refusal('invalid text base or output')
    privacy.scan(text, name)
    if MARKERS.search(text):
        raise Refusal('unresolved conflict markers')
    return text


def history_base(target, name, entry, privacy):
    """Find a regular public target-history blob matching the recorded SHA256.

    No source repository/history is consulted. Never persist or print rejected
    history bytes. Disable lazy fetch so missing objects cannot trigger a network.
    """
    if not (target/'.git').exists():
        return None
    env = dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1')
    # A caller's Git environment must not redirect reads into its source checkout.
    for variable in ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',
                     'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE'):
        env.pop(variable, None)

    def git(*args):
        stop_check()
        return subprocess.run(['git', '-C', str(target), *args], env=env, capture_output=True)

    commits = git('log', '--all', '--full-history', '--format=%H', '--', ':(literal)'+name)
    if commits.returncode:
        return None
    seen = set()
    for commit in commits.stdout.decode('ascii').splitlines():
        if not re.fullmatch(r'[0-9a-f]{40,64}', commit):
            raise Refusal('invalid target history')
        tree = git('ls-tree', '-z', commit, '--', ':(literal)'+name)
        if tree.returncode or not tree.stdout:
            continue
        header, _, path = tree.stdout.rstrip(b'\0').partition(b'\t')
        fields = header.split()
        if (path != name.encode('utf-8') or len(fields) != 3 or fields[0] not in (b'100644', b'100755') or fields[1] != b'blob'):
            continue
        oid = fields[2].decode('ascii')
        if oid in seen:
            continue
        seen.add(oid)
        blob = git('cat-file', 'blob', oid)
        if blob.returncode or digest(blob.stdout) != entry['sha256']:
            continue
        try:
            validate_text(blob.stdout, name, privacy)
        except Refusal:
            return None
        return blob.stdout
    return None


def merge_text(target_data, base, incoming):
    # merge-file reads three temporary files, never writes a repository/index.
    with tempfile.TemporaryDirectory(prefix='org-sync-merge-') as directory:
        paths = [Path(directory)/n for n in ('target', 'base', 'incoming')]
        for path, data in zip(paths, (target_data, base, incoming)):
            path.write_bytes(data)
        result = subprocess.run(['git', 'merge-file', '-p', '--diff3', '--', *map(str, paths)], capture_output=True)
        if result.returncode == 0:
            return result.stdout, None
        if 0 < result.returncode < 128:
            return None, 'overlapping text edits'
        return None, 'text merge unavailable'


def synchronize(export_dir, target, policy, baseline=None):
    stop_check()
    export_dir, target = Path(export_dir), Path(target)
    if export_dir.is_symlink() or target.is_symlink() or not target.is_dir():
        raise Refusal('unsafe synchronization root')
    if export_dir.resolve() == target.resolve() or export_dir.resolve() in target.resolve().parents or target.resolve() in export_dir.resolve().parents:
        raise Refusal('overlapping synchronization roots')
    privacy = Privacy(policy)
    new = load_manifest(checked_file(export_dir, MANIFEST))
    if new['version'] != 1:
        raise Refusal('export must be a source inventory')
    present = {p.relative_to(export_dir).as_posix() for p in export_dir.rglob('*') if p.is_file()}
    if present != set(new['files']) | {MANIFEST} or any(p.is_symlink() for p in export_dir.rglob('*')):
        raise Refusal('unexpected export entries')
    for name, entry in new['files'].items():
        f = checked_file(export_dir, name)
        if current_entry(f) != entry:
            raise Refusal('export hash mismatch')
        if name in policy.get('public_binary_fixtures', {}):
            if entry['sha256'] != policy['public_binary_fixtures'][name]:
                raise Refusal('public fixture hash mismatch')
        else:
            validate_text(f.read_bytes(), name, privacy)
    check_parents(target, MANIFEST)
    manifest_before = (target/MANIFEST).read_bytes() if (target/MANIFEST).exists() else None
    if manifest_before is not None:
        if baseline is not None:
            raise Refusal('baseline supplied after adoption')
        old = load_manifest(target/MANIFEST)
    elif baseline is not None:
        old = load_manifest(Path(baseline))
    else:
        raise Refusal('first sync requires audited baseline inventory')
    names = set(old['files']) | set(new['files']) | set(old.get('conflicts', {}))
    observed = {}
    for name in sorted(names):
        managed_path(name)
        privacy.scan(name)
        check_parents(target, name)
        observed[name] = current_entry(target/name) if (target/name).exists() else None
    # Reject conflicting inventory hierarchies even if their target files are absent.
    for name in names:
        if any(parent.as_posix() in names for parent in safe_path(name).parents if parent.as_posix() != '.'):
            raise Refusal('overlapping inventory paths')
    for name, text in old.get('bases', {}).items():
        validate_text(text.encode('utf-8'), name, privacy)
    validate_tree(export_dir)
    state = {'version': 2, 'source_sha': new['source_sha'], 'files': {}, 'bases': {}, 'conflicts': {}}
    warnings, changed, removed = [], [], []
    stage = Path(tempfile.mkdtemp(prefix='.org-sync-apply-', dir=target.parent))
    writes = {}

    def keep(name, reason):
        warnings.append({'path': name, 'reason': reason})
        state['conflicts'][name] = {'reason': reason, 'incoming': new['files'].get(name)}
        if name in old['files']:
            state['files'][name] = old['files'][name]
            if name in old.get('bases', {}):
                state['bases'][name] = old['bases'][name]

    try:
        for name in sorted(names):
            stop_check()
            prior, incoming, actual = old['files'].get(name), new['files'].get(name), observed[name]
            if incoming is None:
                if prior is not None and actual is not None:
                    if actual == prior:
                        removed.append(name)
                    else:
                        keep(name, 'source deletion conflicts with target edit')
                continue
            if prior is None and actual is not None:
                keep(name, 'new managed path collides with target addition')
                continue
            if prior is not None and actual is None:
                keep(name, 'target deleted managed file')
                continue
            data = checked_file(export_dir, name).read_bytes()
            mode = incoming['mode']
            if prior is not None and actual not in (prior, incoming):
                target_data = checked_file(target, name).read_bytes()
                if text_bytes(data) is None or text_bytes(target_data) is None or name in policy.get('public_binary_fixtures', {}):
                    keep(name, 'binary target or source')
                    continue
                base_text = old.get('bases', {}).get(name)
                base = base_text.encode('utf-8') if base_text is not None else None
                if base is None and digest(data) == prior['sha256']:
                    base = data
                if base is None:
                    base = history_base(target, name, prior, privacy)
                if base is None:
                    keep(name, 'no recoverable source base')
                    continue
                source_data = data
                if target_data == base:
                    merged, reason = data, None
                elif data == base:
                    merged, reason = target_data, None
                else:
                    merged, reason = merge_text(target_data, base, data)
                if reason:
                    keep(name, reason)
                    state['bases'][name] = validate_text(base, name, privacy)
                    continue
                validate_text(merged, name, privacy)
                mode = actual['mode'] if incoming['mode'] == prior['mode'] else incoming['mode']
                data = merged
                if data != source_data or mode != incoming['mode']:
                    state['bases'][name] = validate_text(source_data, name, privacy)
            state['files'][name] = incoming
            dst = stage/name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            dst.chmod(int(mode, 8))
            writes[name] = {'sha256': digest(data), 'mode': mode}
        # Syntax-check actual merged bytes before any target mutation.
        validate_tree(stage)
        (stage/MANIFEST).write_bytes(canonical_json(state))
        (stage/MANIFEST).chmod(0o644)
        stop_check()
        # Recheck additions, deletions, conflicts, parents, and manifest as well as writes.
        for name, entry in observed.items():
            check_parents(target, name)
            now = current_entry(target/name) if (target/name).exists() else None
            if now != entry:
                raise Refusal('target changed during staging')
        check_parents(target, MANIFEST)
        now_manifest = (target/MANIFEST).read_bytes() if (target/MANIFEST).exists() else None
        if now_manifest != manifest_before:
            raise Refusal('target inventory changed during staging')
        for name, entry in writes.items():
            if observed[name] == entry:
                continue
            dst = target/name
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage/name, dst)
            changed.append(name)
        for name in removed:
            (target/name).unlink()
        if manifest_before != (stage/MANIFEST).read_bytes():
            os.replace(stage/MANIFEST, target/MANIFEST)
        return {'changed': len(changed), 'removed': len(removed), 'managed': len(state['files']),
                'warnings': warnings}
    finally:
        shutil.rmtree(stage)


def reconciliation_report(result):
    warnings = result['warnings']
    if not warnings:
        return 'All incoming managed paths reconciled; organization additions retained.'
    lines = ['Organization edits retained; not fully synchronized:', '']
    # JSON quoting prevents path/newline ambiguity, HTML escaping prevents markup injection.
    import html
    for warning in warnings:
        path = html.escape(json.dumps(warning['path'], ensure_ascii=True))
        lines.append(f"- {path}: {warning['reason']}")
    return '\n'.join(lines)


def report_actions(result):
    report = reconciliation_report(result)
    # Plain log lines: never emit untrusted workflow commands or raw file contents.
    print(report)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as stream:
            stream.write('\n### Organization sync reconciliation\n\n' + report + '\n')
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--export', dest='export_dir', type=Path, required=True)
    p.add_argument('--target', type=Path, required=True)
    p.add_argument('--policy', type=Path, default=HERE/'private-policy.json')
    p.add_argument('--baseline', type=Path)
    a = p.parse_args()
    try:
        result = synchronize(a.export_dir, a.target, json.loads(a.policy.read_text()), a.baseline)
        report_actions(result)
        print(json.dumps({'status': 'PARTIAL' if result['warnings'] else 'PASS', 'counts': result}, sort_keys=True))
        return 0
    except (Refusal, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print('Sync refused: inventory, privacy, or validation. Nothing published.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
