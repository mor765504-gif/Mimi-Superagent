"""Default-only isolated SSH provider using Hermes BaseEnvironment/file tools."""
import base64
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import uuid

KEY = '/home/hermes/.hermes/mimi-sandbox-key'
HOST_MEDIA = '/home/hermes/.hermes/cache/documents/sandbox'

# Seam-4 explicit classification: MTS-1 is historical offline terminal isolation,
# never a full VM and never exposes browser or GUI capabilities.
MTS1_ENVIRONMENT_KIND = 'sandbox'
MTS1_PROVIDER_ID = 'mts1'
MTS1_CAPABILITIES = ('shell', 'files')
MTS1_UNSUPPORTED_CAPABILITIES = ('browser', 'gui')


def environment_identity(
    *,
    environment_id='env:sandbox:mts1-default',
    node_id='node:local',
    session_id='default',
    lease_id='lease:mts1-default',
    arch='x86_64',
    lifecycle_state='ready',
):
    """Return Seam-4 compatible identity metadata for historical MTS-1 sandbox."""
    return {
        'environment_id': environment_id,
        'node_id': node_id,
        'session_id': session_id,
        'lease_id': lease_id,
        'kind': MTS1_ENVIRONMENT_KIND,
        'provider': MTS1_PROVIDER_ID,
        'os': 'linux',
        'arch': arch,
        'capabilities': list(MTS1_CAPABILITIES),
        'lifecycle_state': lifecycle_state,
        'workspace_root': '/workspace',
        'handoff_dir': '/outbox',
        'is_full_vm': False,
        'network_policy': 'offline',
    }


def ssh_args():
    return ['ssh', '-F', '/dev/null', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'UserKnownHostsFile=/etc/mimi-sandbox/known_hosts',
            '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=5',
            '-i', KEY, '-p', '2227', 'mimi-sandbox@127.0.0.1']


def default_profile():
    from hermes_constants import get_hermes_home
    return str(get_hermes_home()) == '/home/hermes/.hermes'


def provider():
    from agent.terminal_env_provider import TerminalEnvironmentProvider
    from tools.environments.base import BaseEnvironment, FileFetchError
    from tools.environments.base_output import _popen_bash

    class SandboxEnvironment(BaseEnvironment):
        def __init__(self, cwd, timeout):
            if not default_profile(): raise RuntimeError('mimi sandbox is default-only')
            super().__init__(cwd=cwd, timeout=timeout)
            self.init_session()
            if not self._snapshot_ready: raise RuntimeError('sandbox bootstrap failed; refusing local fallback')

        def _run_bash(self, cmd_string, *, login=False, timeout=120, stdin_data=None):
            token = uuid.uuid4().hex
            payload = base64.b64encode(cmd_string.encode()).decode()
            # Never pass gateway env, SendEnv, credential_files, skills or caches.
            clean = {'PATH': '/usr/bin:/bin', 'HOME': '/home/hermes', 'LANG': 'C.UTF-8'}
            proc = _popen_bash(ssh_args() + [f'run {token} {min(180, max(1, int(timeout)))} {payload}'],
                               stdin_data, env=clean)
            proc._mts_token = token
            return proc

        def _kill_process(self, proc):
            try:
                result = subprocess.run(ssh_args() + ['cancel ' + proc._mts_token],
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
                                        env={'PATH': '/usr/bin:/bin', 'HOME': '/home/hermes'})
                if result.returncode:
                    raise RuntimeError('remote cancellation unconfirmed '
                                       f'(control exit {result.returncode}); remote work may still be running')
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise RuntimeError('remote cancellation unconfirmed; remote work may still be running') from exc
            finally:
                # BaseEnvironment kills but does not reap. Always collect this
                # local SSH handle, including control failures/timeouts.
                try:
                    super()._kill_process(proc)
                finally:
                    proc.kill()
                    proc.wait(timeout=5)

        def fetch_realpath(self, remote_path):
            if not str(remote_path).startswith('/outbox/'): return None
            resolved = super().fetch_realpath(remote_path)
            return resolved if resolved and resolved.startswith('/outbox/') else None

        def fetch_file(self, remote_path, local_dest, *, max_bytes):
            resolved = self.fetch_realpath(remote_path)
            if not resolved: raise FileFetchError('only /outbox regular artifacts may leave sandbox')
            return super().fetch_file(resolved, local_dest, max_bytes=max_bytes)

        def cleanup(self):
            # No sync-back into HERMES_HOME. Preserve delivered artifacts.
            proc = self._run_bash('rm -f ' + shlex.quote(self._snapshot_path) + ' ' + shlex.quote(self._cwd_file), timeout=5)
            self._wait_for_process(proc, timeout=5)

    class SandboxProvider(TerminalEnvironmentProvider):
        name = 'mimi_sandbox'
        display_name = 'Mimi isolated SSH'
        is_remote = True
        is_container = True
        skip_container_guards = False  # unconditional hardline floor precedes mode=off
        environment_kind = MTS1_ENVIRONMENT_KIND
        provider_id = MTS1_PROVIDER_ID
        capabilities = MTS1_CAPABILITIES
        is_full_vm = False

        def is_available(self): return default_profile() and Path(KEY).is_file() and bool(shutil.which('ssh'))

        def create_environment(self, *, cwd, timeout, **kwargs):
            return SandboxEnvironment(cwd=cwd, timeout=timeout)

    return SandboxProvider()


def _same_input(target, temp):
    """Reuse identical regular inputs without following destination symlinks."""
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as existing, temp.open('rb') as staged:
            info = os.fstat(existing.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != temp.stat().st_size: return False
            while True:
                chunk = staged.read(1024 * 1024)
                if existing.read(len(chunk) or 1) != chunk: return False
                if not chunk: return True
    except OSError:
        return False


def _open_directory(root):
    """Pin the configured cache without following any directory symlink."""
    root = Path(root)
    if '..' in root.parts: raise ValueError('parent traversal in cache root')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root.anchor or '.', flags)
    try:
        for part in root.parts[1:] if root.anchor else root.parts:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _open_input(root_fd, relative):
    """Return a bounded regular-file FD reached only through pinned directories."""
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError('input must be relative without parent traversal')
    directory = os.dup(root_fd)
    try:
        for part in relative.parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=directory)
            os.close(directory)
            directory = next_fd
        fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=directory)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024 * 1024:
                raise ValueError('input must be a bounded regular file')
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(directory)


def stage_documents(user_message, root, inbox):
    """Copy selected bounded regular inputs; never traverse symlink components."""
    imported = []
    seen = set()
    if not isinstance(user_message, str): return imported
    pattern = re.escape(str(root)) + r"/[^\s\]\)\'\"<>]+"
    try:
        root_fd = _open_directory(root)
    except (OSError, ValueError):
        return imported
    try:
        for raw in re.findall(pattern, user_message):
            path = Path(raw.rstrip('.,;'))
            try:
                source_relative = path.relative_to(root)
                if (not source_relative.parts or '..' in source_relative.parts or
                        source_relative.parts[0] == 'sandbox'): continue
                if source_relative in seen: continue
                temp = inbox / ('.mts-input-' + uuid.uuid4().hex)
                try:
                    digest = hashlib.sha256(os.fsencode(str(source_relative)) + b'\0')
                    fd = _open_input(root_fd, source_relative)
                    with os.fdopen(fd, 'rb', buffering=0) as src, temp.open('xb') as dst:
                        seen.add(source_relative)
                        size = 0
                        while chunk := src.read(min(1024 * 1024, 64 * 1024 * 1024 - size + 1)):
                            size += len(chunk)
                            if size > 64 * 1024 * 1024: raise ValueError('input exceeds size limit')
                            digest.update(chunk)
                            dst.write(chunk)
                    temp.chmod(0o644)
                    # Nested sources always have stable source/content names. A root-level
                    # file may retain its legacy basename, but only if it cannot overwrite.
                    stem, suffix = source_relative.stem, source_relative.suffix
                    while len(os.fsencode(stem)) > 100: stem = stem[:-1]
                    while len(os.fsencode(suffix)) > 32: suffix = suffix[:-1]
                    unique = stem + '--' + digest.hexdigest()
                    target = inbox / (unique + suffix)
                    if '/inbox/' + target.name in imported or not _same_input(target, temp):
                        names = [source_relative.name] if len(source_relative.parts) == 1 else []
                        names.append(unique + suffix)
                        attempt = 0
                        while True:
                            name = names[attempt] if attempt < len(names) else (
                                unique + '--' + str(attempt - len(names) + 1) + suffix)
                            attempt += 1
                            target = inbox / name
                            if '/inbox/' + name in imported: continue
                            try:
                                # Atomic create-if-absent: concurrent calls cannot clobber.
                                os.link(temp, target)
                                break
                            except FileExistsError:
                                if _same_input(target, temp): break
                finally: temp.unlink(missing_ok=True)
                imported.append('/inbox/' + target.name)
            except (OSError, ValueError): continue
    finally:
        os.close(root_fd)
    return imported


def pre_llm_call(user_message=None, **kwargs):
    if not default_profile(): return None
    imported = stage_documents(user_message, Path('/home/hermes/.hermes/cache/documents'),
                               Path('/srv/mimi-sandbox/inbox'))
    return {'context': '本轮隔离工作区已导入：' + ', '.join(imported)} if imported else None


def pre_tool_call(tool_name='', args=None, **kwargs):
    if not default_profile() or tool_name != 'terminal' or not isinstance(args, dict): return None
    new = dict(args, background=False, force=False)
    if isinstance(new.get('timeout'), (int, float)): new['timeout'] = min(120, max(1, new['timeout']))
    return {'action': 'modify', 'args': new}


def register(ctx):
    ctx.register_terminal_environment_provider(provider())
    ctx.register_hook('pre_llm_call', pre_llm_call)
    ctx.register_hook('pre_tool_call', pre_tool_call)
