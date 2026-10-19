#!/usr/bin/env python3
"""Change only existing Feishu enabled booleans; never reload or signal services.

Python 3.11 + PyYAML. Commands: plan, apply-config, rollback-config --backup-dir
/root/hermes-patch-backups/wecom-finalize-<UTC>-<unique>. --root maps logical
absolute paths into a local fixture. Runtime callbacks are injectable in fixture
unit tests; the CLI always uses real read-only systemctl/PID probes.

Both main and school need a fresh, idle state matching their service MainPID.
School may publish at its profile home or root home; ALL present candidates
must validate. No state for either service is an error. The deployment lock
serializes cooperating operators; it does not drain ingress. The controller
must separately arrange/verify a safe native graceful reload. Disk flags alone
never prove runtime disconnection. In-place writes retain inode/owner/mode and
ACLs but are not crash-atomic: private local backups support recovery.
"""
import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import uuid

import yaml
from yaml.nodes import MappingNode, ScalarNode

HOME = '/home/hermes/.hermes'
MAIN = HOME + '/config.yaml'
PROFILES = HOME + '/profiles'
SCHOOL_HOME = '/var/lib/assisthub-school/.hermes'
SCHOOL = SCHOOL_HOME + '/profiles/school/config.yaml'
BACKUPS = '/root/hermes-patch-backups'
LOCK = '/run/assisthub-deploy.lock'
GATEWAYS = (
    ('hermes-gateway-7944f2ae.service', (HOME + '/gateway_state.json',)),
    ('assisthub-school.service', (SCHOOL_HOME + '/profiles/school/gateway_state.json',
                                SCHOOL_HOME + '/gateway_state.json')),
)


class FinalizeError(Exception):
    """Only fixed codes and logical paths are safe to expose to the operator."""
    def __init__(self, code, path=None, *, backup_dir=None, reload_required=False):
        super().__init__(code)
        self.code, self.path = code, path
        self.backup_dir, self.reload_required = backup_dir, reload_required


def system_main_pid(unit):
    try:
        result = subprocess.run(
            ['systemctl', 'show', unit, '--property=MainPID', '--value'],
            check=True, capture_output=True, text=True, timeout=10)
        raw = result.stdout.strip()
        if not re.fullmatch(r'[1-9][0-9]*', raw):
            raise ValueError()
        return int(raw)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise FinalizeError('service_pid_unavailable') from None


def process_alive(pid):
    """Linux /proc probe, including zombie rejection. No signal, even signal 0."""
    try:
        raw = Path(f'/proc/{pid}/stat').read_text()
        return raw[raw.rindex(')') + 2:].split()[0] not in ('Z', 'X', 'x')
    except (OSError, ValueError, IndexError):
        return False


class Runtime:
    def __init__(self, *, main_pid=system_main_pid, pid_alive=process_alive,
                 now=None, euid=os.geteuid):
        self.main_pid, self.pid_alive, self.euid = main_pid, pid_alive, euid
        self.now = now or (lambda: datetime.now(timezone.utc))


def logical_path(value):
    if not isinstance(value, str):
        raise FinalizeError('unsafe_path')
    path = PurePosixPath(value)
    if (not value.startswith('/') or str(path) != value
            or '..' in path.parts or any(ord(c) < 32 for c in value)):
        raise FinalizeError('unsafe_path')
    return path


class Paths:
    def __init__(self, root):
        # Resolve only the fixture anchor (macOS /tmp is an OS symlink). Every
        # logical component below it is opened with O_NOFOLLOW thereafter.
        self.root = Path(root).resolve(strict=True) if root is not None else Path('/')
        self.fixture = self.root != Path('/')

    @contextmanager
    def parent(self, logical, *, create=False):
        parts = logical_path(logical).parts[1:]
        if not parts:
            raise FinalizeError('unsafe_path', logical)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=fd)
                os.close(fd)
                fd = new
            yield fd, parts[-1]
        finally:
            os.close(fd)

    def open_file(self, logical, *, writable=False, create=False):
        with self.parent(logical) as (parent, name):
            flags = (os.O_RDWR if writable else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK
            if create:
                flags |= os.O_CREAT
            fd = os.open(name, flags, 0o600, dir_fd=parent)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise FinalizeError('unsafe_file', logical)
                return Handle(self, logical, fd, info)
            except BaseException:
                os.close(fd)
                raise

    def read(self, logical):
        with self.open_file(logical) as handle:
            return handle.read()

    def exists(self, logical):
        # Missing parent directories count as absent, but symlinks and access
        # failures are errors, never alternative-state fallbacks.
        try:
            with self.parent(logical) as (parent, name):
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    raise FinalizeError('unsafe_file', logical)
                return True
        except FileNotFoundError:
            return False

    def config_paths(self):
        with self.parent(PROFILES + '/_') as (fd, _):
            profiles = []
            for name in sorted(os.listdir(fd)):
                logical = PROFILES + '/' + name
                logical_path(logical)
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    raise FinalizeError('unsafe_file', logical)
                if stat.S_ISDIR(info.st_mode):
                    profiles.append(logical + '/config.yaml')
        return [MAIN, *profiles, SCHOOL]


class Handle:
    def __init__(self, paths, logical, fd, info):
        self.paths, self.logical, self.fd, self.info = paths, logical, fd, info

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        os.close(self.fd)

    def read(self):
        os.lseek(self.fd, 0, os.SEEK_SET)
        chunks = []
        while chunk := os.read(self.fd, 65536):
            chunks.append(chunk)
        return b''.join(chunks)

    def check_identity(self):
        with self.paths.parent(self.logical) as (parent, name):
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        original = self.info
        if ((current.st_dev, current.st_ino, current.st_uid, current.st_gid,
             current.st_mode, current.st_nlink) !=
                (original.st_dev, original.st_ino, original.st_uid, original.st_gid,
                 original.st_mode, original.st_nlink)):
            raise FinalizeError('file_changed', self.logical)


def write_in_place(handle, data):
    handle.check_identity()
    os.lseek(handle.fd, 0, os.SEEK_SET)
    pending = memoryview(data)
    while pending:
        written = os.write(handle.fd, pending)
        if written <= 0:
            raise OSError('short_write')
        pending = pending[written:]
    os.ftruncate(handle.fd, len(data))
    os.fsync(handle.fd)
    handle.check_identity()
    if handle.read() != data:
        raise FinalizeError('write_readback_failed', handle.logical)


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        # Validate explicit duplicates BEFORE flattening YAML merge keys. Merge
        # precedence stays PyYAML's normal safe semantics.
        seen = set()
        for key, _ in node.value:
            if key.tag == 'tag:yaml.org,2002:merge':
                continue
            item = self.construct_object(key, deep=True)
            if item in seen:
                raise ValueError('duplicate_key')
            seen.add(item)
        return super().construct_mapping(node, deep=deep)


def tree(value, *, desired=None, path=(), ancestors=()):
    """Clone without alias sharing, and reject recursive YAML containers."""
    if desired is not None and path == ('platforms', 'feishu', 'enabled'):
        return desired
    if isinstance(value, (dict, list)):
        if id(value) in ancestors:
            raise ValueError('recursive_alias')
        ancestors = (*ancestors, id(value))
        if isinstance(value, dict):
            return {k: tree(v, desired=desired, path=(*path, k), ancestors=ancestors)
                    for k, v in value.items()}
        return [tree(v, desired=desired, path=(*path, i), ancestors=ancestors)
                for i, v in enumerate(value)]
    return value


def parse_config(raw, logical):
    try:
        text = raw.decode('utf-8')
        cfg = yaml.load(text, Loader=UniqueLoader)
        if not isinstance(cfg, dict):
            raise ValueError()
        tree(cfg)
        platforms = cfg.get('platforms', {})
        if not isinstance(platforms, dict):
            raise ValueError()
        if 'feishu' not in platforms:
            return text, cfg, None
        feishu = platforms['feishu']
        if not isinstance(feishu, dict):
            raise ValueError()
        flag = feishu.get('enabled')
        if 'enabled' in feishu and type(flag) is not bool:
            raise ValueError()
        return text, cfg, flag
    except (UnicodeError, yaml.YAMLError, ValueError, TypeError, RecursionError):
        raise FinalizeError('invalid_config', logical) from None


def replace_flag(raw, logical, desired):
    text, cfg, before = parse_config(raw, logical)
    if before is None:
        raise FinalizeError('missing_flag', logical)
    if before is desired:
        return raw
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        for key in ('platforms', 'feishu', 'enabled'):
            if not isinstance(node, MappingNode):
                raise ValueError()
            matches = [v for k, v in node.value if isinstance(k, ScalarNode) and k.value == key]
            if len(matches) != 1:
                raise ValueError()
            node = matches[0]
        if not isinstance(node, ScalarNode) or node.tag != 'tag:yaml.org,2002:bool':
            raise ValueError()
        # Marks include explicit tags/anchors and any intervening comments.
        # Replacing such a span would discard bytes unrelated to the switch.
        span = text[node.start_mark.index:node.end_mark.index]
        if node.style is not None or not re.fullmatch(
                r'true|false|yes|no|on|off', span, flags=re.IGNORECASE):
            raise ValueError()
        changed = (text[:node.start_mark.index] + ('true' if desired else 'false')
                   + text[node.end_mark.index:]).encode('utf-8')
        _, actual, flag = parse_config(changed, logical)
        if flag is not desired or tree(actual) != tree(cfg, desired=desired):
            raise ValueError()
        return changed
    except (yaml.YAMLError, ValueError, TypeError, RecursionError, FinalizeError):
        raise FinalizeError('ambiguous_flag', logical) from None


def unique_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError()
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError()
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)


class Finalizer:
    def __init__(self, root=None, *, runtime=None):
        self.paths = Paths(root)
        self.runtime = runtime or Runtime()

    def guard(self):
        for unit, candidates in GATEWAYS:
            available = [p for p in candidates if self.paths.exists(p)]
            if not available:
                raise FinalizeError('missing_gateway_state', candidates[0])
            for path in available:
                try:
                    record = unique_json(self.paths.read(path))
                    if not isinstance(record, dict):
                        raise ValueError()
                    active, pid = record.get('active_agents'), record.get('pid')
                    if type(active) is not int or active != 0:
                        raise ValueError()
                    if type(pid) is not int or pid <= 0:
                        raise ValueError()
                    stamp = record.get('updated_at')
                    if not isinstance(stamp, str):
                        raise ValueError()
                    updated = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                    if updated.tzinfo is None:
                        raise ValueError()
                    age = (self.runtime.now() - updated).total_seconds()
                    if not 0 <= age <= 90:
                        raise ValueError()
                    service_pid = self.runtime.main_pid(unit)
                    if (type(service_pid) is not int or service_pid != pid
                            or self.runtime.pid_alive(pid) is not True):
                        raise ValueError()
                except (OSError, ValueError, TypeError, KeyError, OverflowError,
                        RecursionError, FinalizeError):
                    raise FinalizeError('gateway_not_proven_idle', path) from None

    @contextmanager
    def locked(self):
        if not self.paths.fixture and self.runtime.euid() != 0:
            raise FinalizeError('root_required')
        with self.paths.open_file(LOCK, writable=True, create=True) as handle:
            try:
                fcntl.flock(handle.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise FinalizeError('deploy_lock_busy', LOCK) from None
            yield

    def new_backup(self, changes):
        path = BACKUPS + '/wecom-finalize-' + datetime.now(timezone.utc).strftime(
            '%Y%m%dT%H%M%S.%fZ-') + uuid.uuid4().hex
        with self.paths.parent(path, create=True) as (parent, name):
            os.mkdir(name, mode=0o700, dir_fd=parent)
        # Opening through O_NOFOLLOW also checks every backup ancestor.
        with self.paths.parent(path + '/_') as (fd, _):
            os.fchmod(fd, 0o700)
            for index, (handle, original, _) in enumerate(changes):
                backup_fd = os.open(f'config-{index:04d}.yaml',
                                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                    0o600, dir_fd=fd)
                with os.fdopen(backup_fd, 'wb') as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(original)
                    stream.flush()
                    os.fsync(stream.fileno())
            os.fsync(fd)
        return path

    def manifest(self, backup, rows):
        with self.paths.parent(backup + '/manifest.json') as (fd, name):
            temp = 'manifest-' + uuid.uuid4().hex + '.tmp'
            stream_fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                0o600, dir_fd=fd)
            try:
                with os.fdopen(stream_fd, 'w', encoding='utf-8') as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    json.dump({'files': rows}, stream, indent=2)
                    stream.write('\n')
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                try:
                    os.unlink(temp, dir_fd=fd)
                except FileNotFoundError:
                    pass

    def rollback_rows(self, backup, allowed):
        if (not isinstance(backup, str) or not re.fullmatch(
                re.escape(BACKUPS) + r'/wecom-finalize-[0-9]{8}T[0-9]{6}\.[0-9]{6}Z-[0-9a-f]{32}',
                backup)):
            raise FinalizeError('invalid_backup_path')
        with self.paths.parent(backup + '/_') as (fd, _):
            info = os.fstat(fd)
            if stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
                raise FinalizeError('unsafe_backup', backup)
        try:
            with self.paths.open_file(backup + '/manifest.json') as handle:
                if stat.S_IMODE(handle.info.st_mode) != 0o600 or handle.info.st_uid != os.geteuid():
                    raise ValueError()
                manifest = unique_json(handle.read())
            if type(manifest) is not dict or set(manifest) != {'files'}:
                raise ValueError()
            rows = manifest['files']
            if type(rows) is not list:
                raise ValueError()
            seen = set()
            for index, row in enumerate(rows):
                if type(row) is not dict or set(row) != {
                        'path', 'mode', 'uid', 'gid', 'before_enabled', 'after_enabled'}:
                    raise ValueError()
                path = row['path']
                if path not in allowed or path in seen:
                    raise ValueError()
                seen.add(path)
                if row['before_enabled'] is not True or row['after_enabled'] is not False:
                    raise ValueError()
                if any(type(row[k]) is not int or row[k] < 0 for k in ('mode', 'uid', 'gid')):
                    raise ValueError()
                if row['mode'] > 0o7777:
                    raise ValueError()
                with self.paths.open_file(backup + f'/config-{index:04d}.yaml') as handle:
                    if stat.S_IMODE(handle.info.st_mode) != 0o600 or handle.info.st_uid != os.geteuid():
                        raise ValueError()
                    if parse_config(handle.read(), path)[2] is not True:
                        raise ValueError()
            return rows
        except (ValueError, TypeError, KeyError, yaml.YAMLError):
            raise FinalizeError('invalid_backup_manifest', backup) from None

    def transaction(self, changes, backup, rows, *, applying):
        attempted = []
        try:
            for index, (handle, original, changed) in enumerate(changes):
                self.guard()
                handle.check_identity()
                if handle.read() != original:
                    raise FinalizeError('file_changed', handle.logical)
                if applying:
                    # Journal before touching the inode so an interrupted write
                    # is recoverable. Only attempted files enter the manifest.
                    self.manifest(backup, rows[:index + 1])
                attempted.append((handle, original, changed))
                write_in_place(handle, changed)
            self.guard()
        except (OSError, FinalizeError):
            failed = False
            # Emergency unwind under the same lock restores exact pre-write
            # bytes, including a partially written inode. Unlike an explicit
            # later rollback it has no intervening operator-edit window.
            for handle, original, changed in reversed(attempted):
                try:
                    write_in_place(handle, original)
                except (OSError, FinalizeError):
                    failed = True
            if applying and not failed:
                try:
                    self.manifest(backup, [])
                except OSError:
                    failed = True
            raise FinalizeError('recovery_incomplete' if failed else 'transaction_aborted_restored',
                                backup_dir=backup, reload_required=failed) from None

    def run(self, command, *, backup_dir=None):
        if command not in ('plan', 'apply-config', 'rollback-config'):
            raise FinalizeError('invalid_command')
        try:
            if command == 'plan':
                self.guard()
                return self.config_operation(command, backup_dir)
            with self.locked():
                self.guard()
                return self.config_operation(command, backup_dir)
        except (OSError, UnicodeError):
            raise FinalizeError('filesystem_error') from None

    def config_operation(self, command, backup):
        with ExitStack() as stack:
            paths = self.paths.config_paths()
            handles = {p: stack.enter_context(self.paths.open_file(
                p, writable=command != 'plan')) for p in paths}
            snapshots = {p: h.read() for p, h in handles.items()}
            parsed = {p: parse_config(raw, p) for p, raw in snapshots.items()}
            rollback = command == 'rollback-config'
            rows = self.rollback_rows(backup, set(paths)) if rollback else None
            targets = {r['path'] for r in rows} if rollback else set(paths)
            changes, reports, manifest_rows = [], [], []
            desired = rollback
            for path, handle in handles.items():
                flag = parsed[path][2]
                row = {'path': path}
                after = desired if path in targets and flag is not None else flag
                if flag is not None:
                    row.update(before_enabled=flag, after_enabled=after)
                reports.append(row)
                if rollback and path in targets and flag is None:
                    raise FinalizeError('missing_flag', path)
                if flag is None or flag is after:
                    continue
                original = snapshots[path]
                changed = replace_flag(original, path, after)
                changes.append((handle, original, changed))
                info = handle.info
                manifest_rows.append(dict(path=path, mode=stat.S_IMODE(info.st_mode),
                                          uid=info.st_uid, gid=info.st_gid,
                                          before_enabled=flag, after_enabled=after))
            self.guard()
            if command != 'plan' and changes:
                if not rollback:
                    backup = self.new_backup(changes)
                    self.manifest(backup, [])
                self.transaction(changes, backup, manifest_rows, applying=not rollback)
            return {'files': reports, 'backup_dir': backup,
                    'runtime_reload_required': command != 'plan' and bool(changes)}


def main(argv=None, *, runtime=None):
    parser = argparse.ArgumentParser(description=__doc__)
    # Both `--root X command` and `command --root X` are accepted.
    parser.add_argument('--root', default=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('plan', 'apply-config', 'rollback-config'):
        sub = commands.add_parser(command)
        sub.add_argument('--root', default=argparse.SUPPRESS)
        if command == 'rollback-config':
            sub.add_argument('--backup-dir', required=True)
    args = parser.parse_args(argv)
    try:
        result = Finalizer(getattr(args, 'root', None), runtime=runtime).run(
            args.command, backup_dir=getattr(args, 'backup_dir', None))
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except (FinalizeError, OSError) as error:
        if not isinstance(error, FinalizeError):
            error = FinalizeError('filesystem_error')
        result = {'error': error.code, 'runtime_reload_required': error.reload_required}
        if error.path:
            result['path'] = error.path
        if error.backup_dir:
            result['backup_dir'] = error.backup_dir
        print(json.dumps(result, ensure_ascii=True), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
