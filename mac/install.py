#!/usr/bin/env python3
"""Install a Mimi app into an explicit directory; preserve old versions."""
import argparse
import os
from pathlib import Path
import shutil
import tempfile
import uuid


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
    args = parser.parse_args()
    target, previous = install(args.source, args.destination)
    print('Installed:', target)
    if previous:
        print('Previous app retained:', previous)


if __name__ == '__main__':
    main()
