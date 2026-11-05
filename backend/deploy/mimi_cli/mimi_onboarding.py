"""Private, one-time provider configuration for a Mimi-owned state directory.

The HTTP host is responsible for authentication and same-origin checks before
calling this module. The provider credential is never returned to that host.
"""
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat


class Onboarding:
    def __init__(self, state_root, config_path):
        self.root = Path(state_root).resolve(strict=True)
        self.path = Path(config_path).absolute()
        st = self.root.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('state_root_must_be_private_and_owned')
        if not (self.root / 'mimi-setup.json').is_file():
            raise ValueError('mimi_setup_required')

    def _read(self):
        try:
            st = self.path.lstat()
        except FileNotFoundError:
            return {'version': 1}
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('private_config_required')
        data = json.loads(self.path.read_text())
        if not isinstance(data, dict) or data.get('version') != 1:
            raise ValueError('unsupported_config_version')
        return data

    def _configured(self, data):
        if not all(isinstance(data.get(k), str) and data[k].strip() for k in
                   ('model', 'provider', 'provider_key_file', 'workspace')):
            return False
        key = Path(data['provider_key_file']).expanduser()
        workspace = Path(data['workspace']).expanduser()
        try:
            st = key.lstat()
            return (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                    and not st.st_mode & 0o077 and workspace.is_dir())
        except OSError:
            return False

    def status(self):
        try:
            return {'configured': self._configured(self._read())}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {'configured': False}

    def configure(self, value):
        if not isinstance(value, dict) or set(value) != {'model', 'provider', 'credential', 'workspace'}:
            raise ValueError('invalid_configuration_fields')
        for name in ('model', 'provider', 'credential', 'workspace'):
            v = value[name]
            if not isinstance(v, str) or not v.strip() or len(v) > 4096 or '\x00' in v or '\n' in v or '\r' in v:
                raise ValueError('invalid_' + name)
        workspace = Path(value['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace_must_be_directory')
        lock_path = self.root / '.onboarding.lock'
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                data = self._read()
            except (json.JSONDecodeError, UnicodeDecodeError):
                # Preserve the original damaged private file before replacement.
                backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
                os.link(self.path, backup, follow_symlinks=False)
                data = {'version': 1}
            if self._configured(data):
                raise ValueError('configuration_already_started')
            if any(data.get(k) for k in ('model', 'provider', 'provider_key_file', 'workspace')):
                backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
                os.link(self.path, backup, follow_symlinks=False)
            # Unique private credential prevents overwriting an existing key. A crash
            # before config replacement can leave an unreferenced file, never a false
            # configured state; retry can create a new one safely.
            key = self.root / 'authority' / ('provider-' + secrets.token_hex(16))
            key_fd = os.open(str(key), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            try:
                with os.fdopen(key_fd, 'w') as stream:
                    stream.write(value['credential'])
                    stream.flush(); os.fsync(stream.fileno())
                data.update(model=value['model'].strip(), provider=value['provider'].strip(),
                            provider_key_file=str(key), workspace=str(workspace))
                tmp = self.path.with_name('.' + self.path.name + '.' + secrets.token_hex(12))
                try:
                    cfg_fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(cfg_fd, 'w') as stream:
                        json.dump(data, stream, indent=2); stream.write('\n')
                        stream.flush(); os.fsync(stream.fileno())
                    os.replace(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
            except BaseException:
                key.unlink(missing_ok=True)
                raise
        finally:
            os.close(fd)
        return {'configured': True}

    def update(self, value):
        """Update a configured installation without modifying the running service."""
        if not isinstance(value, dict) or set(value) != {'model', 'provider', 'credential', 'workspace'}:
            raise ValueError('invalid_configuration_fields')
        for name in ('model', 'provider', 'credential', 'workspace'):
            v = value[name]
            if not isinstance(v, str) or (name != 'credential' and not v.strip()) or len(v) > 4096 or any(c in v for c in '\x00\n\r'):
                raise ValueError('invalid_' + name)
        if value['credential'] and not value['credential'].strip():
            raise ValueError('invalid_credential')
        workspace = Path(value['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace_must_be_directory')
        fd = os.open(str(self.root / '.onboarding.lock'), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            data = self._read()
            if not self._configured(data):
                raise ValueError('configuration_not_ready')
            old_key = Path(data['provider_key_file']).expanduser()
            if not value['credential']:
                keyfd = os.open(str(old_key), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
                try:
                    st = os.fstat(keyfd)
                    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or not os.read(keyfd, 1):
                        raise ValueError('existing_credential_invalid')
                finally:
                    os.close(keyfd)
            backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
            os.link(self.path, backup, follow_symlinks=False)
            new_key = None
            try:
                if value['credential']:
                    new_key = self.root / 'authority' / ('provider-' + secrets.token_hex(16))
                    keyfd = os.open(str(new_key), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                    with os.fdopen(keyfd, 'w') as stream:
                        stream.write(value['credential']); stream.flush(); os.fsync(stream.fileno())
                data.update(model=value['model'].strip(), provider=value['provider'].strip(),
                            workspace=str(workspace), provider_key_file=str(new_key or old_key))
                tmp = self.path.with_name('.' + self.path.name + '.' + secrets.token_hex(12))
                try:
                    cfgfd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(cfgfd, 'w') as stream:
                        json.dump(data, stream, indent=2); stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
                    os.replace(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
            except BaseException:
                if new_key is not None:
                    new_key.unlink(missing_ok=True)
                raise
        finally:
            os.close(fd)
        return {'configured': True, 'restart_required': True}
