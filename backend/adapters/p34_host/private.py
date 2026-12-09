"""Private host state. Same-UID processes are inside this trust boundary."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile


def read_secure(path, limit=65536):
    path=Path(path)
    for parent in (path.parent, *path.parent.parents):
        if parent.is_symlink() or parent.stat().st_mode & 0o022 and parent != Path('/tmp') and parent != Path('/private/tmp'):
            raise ValueError('unsafe_host_path')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_mode & 0o137 or s.st_uid not in (0,os.geteuid()):
            raise ValueError('unsafe_host_file')
        data=f.read(limit+1)
        if len(data)>limit:raise ValueError('host_file_limit')
        return data


def directory(path):
    path=Path(path).absolute()
    # Check existing components before mkdir; never traverse a symlink into state.
    for p in (path,*path.parents):
        if p.is_symlink():raise ValueError('unsafe_state_path')
    missing=[]
    for p in (path,*path.parents):
        if p.exists():break
        missing.append(p)
    for p in reversed(missing):
        try:p.mkdir(mode=0o700)
        except FileExistsError:
            if p.is_symlink():raise ValueError('unsafe_state_path')
        if p.stat().st_mode & 0o077 or p.stat().st_uid!=os.geteuid():raise ValueError('private_state_required')
    if path.stat().st_mode & 0o077 or path.stat().st_uid!=os.geteuid():raise ValueError('private_state_required')
    return path


def write_json(path,value):
    path=Path(path); directory(path.parent)
    fd,temp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value,f,sort_keys=True,ensure_ascii=False,allow_nan=False); f.flush(); os.fsync(f.fileno())
        os.replace(temp,path)
        d=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(d)
        finally:os.close(d)
    finally:
        if os.path.exists(temp):os.unlink(temp)


@contextmanager
def locked(root):
    root=directory(root)
    fd=os.open(root/'.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield


def load_json(path):
    return json.loads(read_secure(path,1024*1024))
