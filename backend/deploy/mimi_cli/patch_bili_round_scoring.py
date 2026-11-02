"""Exact, idempotent patch for an explicit STOPPED ISOLATED installed-source copy.

Never discovers installations or copies private source into this repository.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import stat

ROUND_SHA = 'cbc1136bc8dc6d3bfe0975d0fe85ba8c098fd9a8e8ed1bc2cf8d36e9abc9cf01'
STORAGE_SHA = 'cd06f8643335516f2c633f8fe80a048de4b98ebf57cc590cada7ed03f641f4fc'
ANCHOR = '    scratch.cleanup()\n'
HOOK = '''    # UI26 opt-in: preserve full captured text before scratch cleanup.
    if os.environ.get("UI26_BILI_CAPTURE_CONTEXT"):
        from deploy.mimi_cli.ui26_bili_scoring_host import publish_round_capture
        publish_round_capture(done, Path(scratch.name),
                              Path(__file__).resolve().parent / "app/mcp_server/storage.py")
'''


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def preflight(round_bytes, storage_bytes):
    if sha(storage_bytes) != STORAGE_SHA:
        raise ValueError('unsupported_storage_source')
    source = round_bytes.decode('utf-8')
    if sha(round_bytes) == ROUND_SHA and source.count(ANCHOR) == 1:
        planned = source.replace(ANCHOR, HOOK + ANCHOR)
        compile(planned, 'bili_round.py', 'exec')
        return planned.encode('utf-8')
    if source.count(HOOK + ANCHOR) == 1:
        original = source.replace(HOOK + ANCHOR, ANCHOR)
        if sha(original.encode('utf-8')) == ROUND_SHA:
            return round_bytes
    raise ValueError('unsupported_or_partial_round_source')


def patch_stopped_copy(root):
    """Caller owns stopping/isolation; every byte is preflighted before a write."""
    root = Path(root)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise ValueError('explicit_absolute_stopped_isolated_copy_required')
    round_path = root / 'bili_round.py'
    storage_path = root / 'app/mcp_server/storage.py'
    for path in (round_path, storage_path):
        if path.is_symlink() or path.resolve().parent != path.parent.resolve():
            raise ValueError('source_copy_must_not_redirect')
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError('source_copy_must_not_redirect')
    before = round_path.read_bytes()
    original_mode = stat.S_IMODE(round_path.stat().st_mode)
    storage = storage_path.read_bytes()
    after = preflight(before, storage)
    if after != before:
        # Reuse exact installed atomic primitive; no source code is copied.
        from deploy.mimi_cli.ui26_bili_scoring_host import storage_module
        storage_module(storage_path).atomic_text(round_path, after.decode('utf-8'))
        os.chmod(round_path, original_mode)
    return {'status': 'patched' if before != after else 'unchanged',
            'original_round_sha256': ROUND_SHA, 'patched_round_sha256': sha(after),
            'storage_sha256': STORAGE_SHA}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stopped-isolated-copy', required=True, type=Path)
    args = parser.parse_args()
    import json
    print(json.dumps(patch_stopped_copy(args.stopped_isolated_copy), sort_keys=True))


if __name__ == '__main__':
    main()
