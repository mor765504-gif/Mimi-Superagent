#!/usr/bin/env python3
"""Install a Mimi app into an explicit directory; preserve old versions."""
import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid


def stop_managed_cua_before_swap(mimi_home):
    """Stop ONLY Mimi-managed cua-driver daemons scoped to *mimi_home* before app swap."""
    if not mimi_home:
        return None
    runtime_root = Path(mimi_home).expanduser().resolve() / 'runtime'
    if not (runtime_root / 'cua-driver' / 'daemons').is_dir():
        return None
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    try:
        from deploy.mimi_cli.cua_driver_bundle import stop_managed_daemons
    except ImportError:
        return None
    return stop_managed_daemons(runtime_root)


def install(source, destination):
    source, destination = Path(source).resolve(strict=True), Path(destination).resolve(strict=True)
    if not (source.name == 'Mimi.app' or (source.name.startswith('Mimi.previous-') and source.name.endswith('.app'))) or not (source / 'Contents/MacOS/Mimi').is_file() or not (source / 'Contents/Info.plist').is_file():
        raise ValueError('source is not a complete Mimi.app')
    if not destination.is_dir() or destination == source or source in destination.parents:
        raise ValueError('invalid destination')
    target = destination / 'Mimi.app'
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise ValueError('refusing non-directory target')
    if source == target:
        raise ValueError('source and target are the same')
    stage = Path(tempfile.mkdtemp(prefix='.mimi-install-', dir=destination))
    previous = None
    try:
        shutil.copytree(source, stage / 'Mimi.app', symlinks=True)
        if target.exists():
            previous = destination / ('Mimi.previous-' + uuid.uuid4().hex + '.app')
            os.rename(target, previous)
        try:
            os.rename(stage / 'Mimi.app', target)
        except BaseException:
            if previous is not None:
                os.rename(previous, target)
            raise
        return target, previous
    finally:
        # The signed source tree is intentionally read-only. Only make our own
        # staging directories writable; never follow links or touch the app/state.
        for directory, dirs, _ in os.walk(stage, topdown=True, followlinks=False):
            os.chmod(directory, 0o700, follow_symlinks=False)
            for name in dirs:
                child = Path(directory) / name
                if not child.is_symlink():
                    os.chmod(child, 0o700, follow_symlinks=False)
        shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path, help='existing directory, e.g. ~/Applications')
    parser.add_argument('--mimi-home', type=Path, default=None, help='optional Mimi home whose managed cua-driver daemons should stop cleanly before swap')
    args = parser.parse_args()
    if args.mimi_home is not None:
        stop_managed_cua_before_swap(args.mimi_home)
    target, previous = install(args.source, args.destination)
    print('Installed:', target)
    if previous:
        print('Previous app retained:', previous)


if __name__ == '__main__':
    main()
