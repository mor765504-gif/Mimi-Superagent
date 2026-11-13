"""Explicit private Mimi socket recovery under the owning Core writer lock."""
import errno
import fcntl
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading


class OwnedSocketRecovery:
    """Host-only proof; never constructed from browser input or generic config."""
    def __init__(self, core, state_root):
        from .server import CoreServer
        if type(core) is not CoreServer or core.services.store is not core.store:
            raise ValueError('owned_socket_core_required')
        self.store = core.store
        self.root = Path(state_root)
        self.lock = threading.RLock()
        self._check_owner()

    def _check_owner(self):
        root = self.root
        if not root.is_absolute() or root.resolve() != root:
            raise ValueError('owned_socket_root_invalid')
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('owned_socket_root_not_private')
        if Path(self.store.db_path) != root/'core.db' or self.store._lock_fd < 0:
            raise ValueError('owned_socket_writer_required')
        descriptor = os.fstat(self.store._lock_fd)
        path = (root/'core.db.lock').lstat()
        if not stat.S_ISREG(path.st_mode) or (descriptor.st_dev,descriptor.st_ino) != (path.st_dev,path.st_ino):
            raise ValueError('owned_socket_writer_changed')
        # A Store owns this descriptor for its entire SQLite lifetime. Reassert
        # the exclusive lock; another process cannot pass this operation.
        fcntl.flock(self.store._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        setup = root/'mimi-setup.json'
        meta = setup.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise ValueError('owned_socket_setup_required')
        if json.loads(setup.read_text()).get('version') != 1:
            raise ValueError('owned_socket_setup_invalid')

    def _path(self, path):
        path = Path(path)
        if path.parent != self.root or path.name not in ('turn.sock','lineage.sock'):
            raise ValueError('owned_socket_path_not_authorized')
        return path

    @property
    def _journal(self):
        return self.root/'authority'/'owned-sockets.json'

    def _read(self):
        p = self._journal
        parent = p.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError('owned_socket_authority_not_private')
        try: info = p.lstat()
        except FileNotFoundError: return {}
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('owned_socket_journal_not_private')
        fd = os.open(p, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'r') as source:
            opened = os.fstat(source.fileno())
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError('owned_socket_journal_changed')
            data = json.load(source)
        if not isinstance(data, dict) or any(k not in ('turn.sock','lineage.sock') for k in data):
            raise ValueError('owned_socket_journal_invalid')
        return data

    def record(self, path):
        with self.lock, self.store._lock:
            self._check_owner(); path = self._path(path)
            info = path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('owned_socket_endpoint_invalid')
            parent = self._journal.parent.lstat()
            if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
                raise ValueError('owned_socket_authority_not_private')
            data = self._read()
            data[path.name] = {
                'dev': info.st_dev, 'ino': info.st_ino,
                'mtime_ns': info.st_mtime_ns, 'ctime_ns': info.st_ctime_ns,
            }
            fd, name = tempfile.mkstemp(prefix='.owned-sockets-', dir=self._journal.parent)
            try:
                with os.fdopen(fd,'w') as out:
                    json.dump(data,out,sort_keys=True);out.flush();os.fsync(out.fileno())
                os.replace(name,self._journal)
                directory = os.open(self._journal.parent, os.O_RDONLY)
                try: os.fsync(directory)
                finally: os.close(directory)
            finally:
                if os.path.exists(name):os.unlink(name)

    def reclaim(self, path):
        with self.lock, self.store._lock:
            self._check_owner(); path = self._path(path)
            info = path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('owned_socket_endpoint_invalid')
            expected = self._read().get(path.name)
            if expected != {
                'dev': info.st_dev, 'ino': info.st_ino,
                'mtime_ns': info.st_mtime_ns, 'ctime_ns': info.st_ctime_ns,
            }:
                raise ValueError('owned_socket_unproven')
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(1)
                try: probe.connect(str(path))
                except OSError as exc:
                    if exc.errno != errno.ECONNREFUSED:
                        raise ValueError('owned_socket_listener_ambiguous') from exc
                else:
                    raise ValueError('owned_socket_listener_live')
            finally: probe.close()
            self._check_owner()
            after = path.lstat()
            if (after.st_dev, after.st_ino, after.st_mode, after.st_uid, after.st_mtime_ns, after.st_ctime_ns) != (
                    info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_mtime_ns, info.st_ctime_ns):
                raise ValueError('owned_socket_endpoint_changed')
            path.unlink()
