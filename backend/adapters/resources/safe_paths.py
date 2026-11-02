"""Private, non-following temporary files; remote names are never local paths."""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import secrets
import stat
from urllib.parse import unquote


class UnsafePath(ValueError):
    pass


def validate_filename(name: str) -> str:
    if (not isinstance(name, str) or not name or len(name) > 240
            or name in {'.', '..'} or any(ord(c) < 32 or ord(c) == 127 for c in name)
            or any(c in name for c in '/\\:%') or unquote(name) != name):
        raise UnsafePath('unsafe filename')
    return name


def validate_archive_path(name: str) -> str:
    if (not isinstance(name, str) or not name or '\\' in name or ':' in name
            or '%' in name or name.startswith('/')
            or any(ord(c) < 32 or ord(c) == 127 for c in name)
            or any(p in {'', '.', '..'} for p in name.rstrip('/').split('/'))):
        raise UnsafePath('unsafe archive path')
    return str(PurePosixPath(name))


def open_private_directory(directory: str | Path) -> tuple[Path, int]:
    """Open each component with O_NOFOLLOW, refusing symlink and .. traversal.

    The caller owns the returned descriptor. The final directory must be owned
    by this uid and not group/world writable. No directories are created here.
    """
    path = Path(directory).absolute()
    if '..' in path.parts:
        raise UnsafePath('parent traversal')
    descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_fd
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022:
            raise UnsafePath('temporary directory must be private and owned')
        return path, descriptor
    except BaseException:
        os.close(descriptor)
        raise


def create_private_file(directory_fd: int, suffix: str = '') -> tuple[str, int]:
    if suffix not in {'', '.pdf', '.epub'}:
        raise UnsafePath('unsupported suffix')
    for _ in range(8):
        name = 'ebook-' + secrets.token_hex(16) + suffix
        try:
            descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory_fd)
            return name, descriptor
        except FileExistsError:
            continue
    raise UnsafePath('temporary name collision')
