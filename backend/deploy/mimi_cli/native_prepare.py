"""Prepare a new owned isolated native tools overlay; never edit source/install."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import sys
import _imp
from . import native_mcp_authority as native

_verify_lock=threading.RLock()
_verification_attempted=False

COMMIT='c07501ec411b5364e5b12b7258c25a6a4c758545'

def source_root(path):
    root=Path(path).resolve(strict=True)
    metadata=root/'.git'
    if metadata.is_file():metadata=(root/metadata.read_text().strip().split('gitdir: ',1)[1]).resolve()
    head=(metadata/'HEAD').read_text().strip()
    if head.startswith('ref: '):
        ref=head[5:];common=metadata
        if (metadata/'commondir').exists():common=(metadata/(metadata/'commondir').read_text().strip()).resolve()
        if (common/ref).is_file():head=(common/ref).read_text().strip()
        else:head=next((line.split()[0] for line in (common/'packed-refs').read_text().splitlines() if line and not line.startswith(('#','^')) and line.split()[-1]==ref),'')
    if head!=COMMIT:raise ValueError('native_source_commit_mismatch')
    if hashlib.sha256((root/'tools/mcp_tool_handlers.py').read_bytes()).hexdigest()!=native._PIN:
        raise ValueError('native_source_handler_mismatch')
    return root

def prepare(source,destination):
    source=source_root(source);destination=Path(destination).absolute()
    if destination.exists():raise ValueError('native_destination_must_be_new')
    stage=Path(tempfile.mkdtemp(prefix='.native-prepare-',dir=destination.parent))
    try:
        for path in (source/'tools').rglob('*.py'):
            if path.is_symlink() or not path.resolve().is_relative_to(source/'tools'):raise ValueError('native_source_symlink')
            target=stage/path.relative_to(source);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,target)
        (stage/'.mcp-authority-disposable').touch()
        native.patch_disposable(stage)
        files={str(p.relative_to(stage)):hashlib.sha256(p.read_bytes()).hexdigest() for p in stage.rglob('*.py')}
        (stage/'native-prepared.json').write_text(json.dumps({'commit':COMMIT,'files':files}))
        os.rename(stage,destination)
        return destination
    finally:
        if stage.exists():shutil.rmtree(stage)

def _verify_artifact(root):
    root=Path(root).resolve(strict=True)
    if root.stat().st_uid!=os.geteuid() or root.stat().st_mode&0o022:raise ValueError('native_prepared_owner_required')
    manifest=json.loads((root/'native-prepared.json').read_text())
    if manifest['commit']!=COMMIT:raise ValueError('native_prepared_commit_mismatch')
    for name,digest in manifest['files'].items():
        path=root/name
        if path.is_symlink() or not path.resolve().is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('native_prepared_drift')
    path=root/'tools/mcp_tool_handlers.py'
    if hashlib.sha256(path.read_bytes()).hexdigest()!=native.REVIEWED_PATCH_SHA:raise ValueError('native_reviewed_patch_required')
    # Protected startup owns the first import. Reloading is unsafe: registered
    # closures from a prior module can outlive both files and module replacement.
    global _verification_attempted
    _imp.acquire_lock()
    try:
        package=sys.modules.get('tools')
        cached=package.__dict__.get('mcp_tool_handlers') if package is not None else None
        attempted=_verification_attempted
        _verification_attempted=True
        if (attempted or 'tools.mcp_tool_handlers' in sys.modules or cached is not None):
            raise ValueError('native_handlers_previously_loaded')
        from tools import mcp_tool_handlers as module
    finally:
        _imp.release_lock()
    if Path(module.__file__).resolve()!=path or module._make_tool_handler.__code__.co_filename!=str(path):
        raise ValueError('native_import_origin_mismatch')
    if module._make_utility_handler.__code__.co_filename!=str(path):raise ValueError('native_utility_origin_mismatch')
    return root

def verify(root):
    """One protected startup import attempt per clean native process.

    Even a second verified attach is refused; restart a clean process instead of
    reloading modules while older registered closures may remain reachable.
    """
    with _verify_lock:
        return _verify_artifact(root)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',required=True);parser.add_argument('--destination',required=True)
    args=parser.parse_args();print(prepare(args.source,args.destination))
if __name__=='__main__':main()
