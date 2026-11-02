"""Host-bound local target exclusion and synthetic permission lifecycle preflight.

flock is cooperative (ADVISORY), never a same-UID security boundary. Approved
children must retain the inherited lock FD through all target writes. Lock files
are permanent: unlink/replacement would split the exclusion domain. No TTL unlock.
"""
from __future__ import annotations

from dataclasses import dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Callable


class TargetBusy(RuntimeError):
    """Another entrypoint/process still owns the physical target."""


def private_root(root: Path) -> Path:
    if not isinstance(root, Path) or not root.is_absolute():
        raise ValueError('host-bound absolute private root required')
    if root.resolve() != root:
        raise ValueError('symlink private root rejected')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('private root must be owned by host UID with mode 0700')
    return root


class TargetGuard:
    def __init__(self, root: Path, target_key: str):
        if not isinstance(target_key, str) or not target_key:
            raise ValueError('host-bound target key required')
        self.root = root
        self.target_key = target_key
        self.fd: int | None = None

    def acquire(self) -> TargetGuard:
        if self.fd is not None:
            return self
        root = private_root(self.root)
        path = root / (hashlib.sha256(self.target_key.encode()).hexdigest() + '.lock')
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError('unsafe target lock file')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise TargetBusy('physical target is still locked') from exc
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        return self

    def close(self):
        if self.fd is not None:
            # DO NOT LOCK_UN: that would unlock an inherited child's shared open
            # file description too. Closing releases only this process's handle.
            fd, self.fd = self.fd, None
            os.close(fd)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()


@dataclass(frozen=True)
class ServiceIdentity:
    """Existing host-selected UID/groups, no user creation or privilege switching."""
    uid: int
    gids: tuple[int, ...]

    def __post_init__(self):
        if type(self.uid) is not int or not isinstance(self.gids, tuple) or not self.gids:
            raise ValueError('host service identity required')


def _mode_access(path: Path, identity: ServiceIdentity, needed: int):
    info = path.stat()
    mode = stat.S_IMODE(info.st_mode)
    if identity.uid == 0:
        permitted = 7 if needed != 1 or mode & 0o111 else 6
    elif identity.uid == info.st_uid:
        permitted = (mode >> 6) & 7
    elif info.st_gid in identity.gids:
        permitted = (mode >> 3) & 7
    else:
        permitted = mode & 7
    if permitted & needed != needed:
        raise PermissionError('service identity lacks required release/config permission')
    # Exercise the real identity when it is this host process. Other UIDs are
    # POSIX synthetic predictions; an actual ACL/identity probe is a host hook.
    if identity.uid == os.getuid():
        access = os.R_OK if needed == 4 else os.X_OK
        if not os.access(path, access):
            raise PermissionError('actual service access probe failed')
        if needed == 4:
            with path.open('rb') as stream:
                stream.read(1)


def _readable(path: Path, identity: ServiceIdentity):
    if path.resolve() != path:
        raise PermissionError('release/config symlink is not an approved target')
    for parent in reversed(path.parents):
        _mode_access(parent, identity, 1)
    _mode_access(path, identity, 1 if path.is_dir() else 4)


@dataclass(frozen=True)
class ServicePreflight:
    release: Path
    config: Path
    identity: ServiceIdentity
    rewrite_config: Callable[[Path], None]
    # Optional host-only real service-identity/ACL reader; receives isolated paths.
    read_probe: Callable[[Path], None] | None = None

    def check(self):
        if (not isinstance(self.release, Path) or not self.release.is_absolute()
                or not self.release.is_dir() or not isinstance(self.config, Path)
                or not self.config.is_absolute() or not self.config.is_file()
                or not self.config.is_relative_to(self.release)
                or not callable(self.rewrite_config)):
            raise ValueError('isolated host-bound release/config/rewrite required')
        _readable(self.release, self.identity)
        for path in self.release.rglob('*'):
            _readable(path, self.identity)
        if self.read_probe:
            self.read_probe(self.config)
        # Probe the normal writer against a clone BEFORE any stop. Preserve the
        # source and its permissions; exercise atomic replacement, not chmod fixup.
        with tempfile.TemporaryDirectory(prefix='.p3-rewrite-', dir=self.release) as tmp:
            root = Path(tmp)
            root.chmod(stat.S_IMODE(self.release.stat().st_mode))
            clone = root / self.config.name
            shutil.copy2(self.config, clone)
            self.rewrite_config(clone)
            _readable(clone, self.identity)
            if self.read_probe:
                self.read_probe(clone)
