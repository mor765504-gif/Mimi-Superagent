"""Local fail-closed publication primitives; no services or network operations."""
from contextlib import contextmanager
import ctypes
import fcntl
import os
from pathlib import Path
import stat
import sys
import tempfile


@contextmanager
def locked(path):
    # Keep the lock inode: unlinking it allows a third writer to bypass flock.
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def sync_directory(path):
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def staged_file(destination, body, mode=0o600, owner=None):
    destination = Path(destination)
    if destination.is_symlink():
        raise ValueError('refusing symbolic link destination')
    fd, name = tempfile.mkstemp(prefix='.runcaihub-', dir=destination.parent)
    path = Path(name)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(body)
            stream.flush()
            if owner is not None:
                os.fchown(stream.fileno(), *owner)
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        yield path
    finally:
        path.unlink(missing_ok=True)


def exchange_directories(candidate, destination):
    """One namespace operation, never fallback to sequential per-file renames.

    Linux is the deployment target. Darwin enables real offline swap tests.
    Unsupported libc/filesystems fail before touching the destination.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    a, b = os.fsencode(candidate), os.fsencode(destination)
    if sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        call = libc.renameat2
        call.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        call.restype = ctypes.c_int
        result = call(-100, a, -100, b, 2)  # AT_FDCWD, RENAME_EXCHANGE
    elif sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        call = libc.renamex_np
        call.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        call.restype = ctypes.c_int
        result = call(a, b, 2)  # RENAME_SWAP
    else:
        raise OSError('atomic directory exchange is unavailable')
    if result:
        raise OSError(ctypes.get_errno(), 'atomic directory exchange failed')


def regular_directory(path):
    if path.is_symlink() or not stat.S_ISDIR(path.stat().st_mode):
        raise ValueError('expected real directory')
