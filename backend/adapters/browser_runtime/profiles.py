"""Profile lifecycle with process-held locks and injected credential/engine ports.

The ports are interfaces only: neither credential storage nor a browser is supplied.
A caller must keep the lease open until the browser is stopped.

VNext17 Seam-4 / VNext18 WPE extensions:
- EnvironmentProfileStore provides isolated persistent Mimi Browser (WPE) profile directories
  keyed strictly by (environment_id, session_id).
- Enforces exclusive per-profile flock + in-process mutex for concurrent session isolation.
- Preserves persistent user_data_dir across clean disconnect/restart so login state survives.
- Safely reaps orphaned/crashed profile leases and verifies PID/user_data_dir binding before
  terminating any leftover browser process (never touches active sessions or unrelated PIDs).
"""
from __future__ import annotations

import asyncio
import errno
import fcntl
import hashlib
import json
import os
import secrets
import signal
import stat
import subprocess
import threading
import time
from copy import deepcopy
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol


class CredentialRefProvider(Protocol):
    def resolve(self, reference: str, identity: str) -> object:
        """Return an opaque handle; implementations must not expose credential bytes."""


class ProfileEngine(Protocol):
    def start(self, directory: Path, credential_handle: object) -> str: ...
    def stop(self, instance: str) -> None: ...
    def recover(self, instance: str) -> None:
        """Fence/stop the old instance or raise if its status is unknown."""


class ProfileError(RuntimeError):
    pass


# Hold failed, known launches even if their manager is otherwise discarded.
# These guards are process-local; filesystem ownership remains a host duty.
_OPENING_PROFILES = set()
_RETAINED_OPEN_HANDLES = {}
_PROFILE_MUTEX = threading.Lock()
_MISSING_STATE = object()

_ENV_ACTIVE_LEASES: dict[str, 'IsolatedProfileLease'] = {}
_ENV_LEASE_MUTEX = threading.Lock()


def _key(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError('reference must be a nonempty string')
    return hashlib.sha256(value.encode()).hexdigest()


def profile_scope_key(environment_id: str, session_id: str) -> str:
    """Deterministic, collision-free profile key scoped by (environment_id, session_id)."""
    if (
        type(environment_id) is not str
        or not environment_id.strip()
        or environment_id != environment_id.strip()
        or '\x00' in environment_id
    ):
        raise ValueError('environment_id must be a trimmed nonempty string')
    if (
        type(session_id) is not str
        or not session_id.strip()
        or session_id != session_id.strip()
        or '\x00' in session_id
    ):
        raise ValueError('session_id must be a trimmed nonempty string')
    return _key(json.dumps([environment_id, session_id], separators=(',', ':')))


def _pid_alive(pid: int) -> bool:
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _verify_pid_matches_user_data_dir(pid: int, user_data_dir: Path) -> bool:
    """Fail-closed check that `pid` is actually a WPE MiniBrowser process bound to `--profile-dir`."""
    if not _pid_alive(pid):
        return False
    want = str(user_data_dir.resolve())
    try:
        proc = subprocess.run(
            ['ps', '-p', str(pid), '-o', 'command='],
            capture_output=True,
            text=True,
            timeout=2,
            stdin=subprocess.DEVNULL,
        )
        if proc.returncode != 0:
            return False
        cmdline = (proc.stdout or '').strip()
        return bool(cmdline) and f'--profile-dir={want}' in cmdline
    except (OSError, subprocess.SubprocessError):
        return False


def _profile_root(root: str | Path) -> Path:
    # Honor OS aliases above the configured root while checking the root itself.
    path = Path(os.path.abspath(root))
    return path.parent.resolve() / path.name


def _open_private_directory(
    name: str | Path, parent_fd: int | None = None, *, create: bool = True,
) -> int:
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ENOTDIR, errno.ELOOP):
            raise ProfileError('unsafe profile directory') from None
        raise
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid():
            raise ProfileError('profile directory belongs to another OS user')
        if stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(fd, 0o700)
        return fd
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def _profile_directory(root: Path, *components: str, create: bool = True) -> Iterator[int]:
    if create:
        root.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        fd = _open_private_directory(root, create=create)
        stack.callback(os.close, fd)
        for component in components:
            fd = _open_private_directory(component, fd, create=create)
            stack.callback(os.close, fd)
        yield fd


def _check_directory_binding(path: Path, directory_fd: int) -> None:
    try:
        current = path.stat(follow_symlinks=False)
    except OSError:
        raise ProfileError('profile directory changed') from None
    if not os.path.samestat(current, os.fstat(directory_fd)):
        raise ProfileError('profile directory changed')


def _private_file(directory_fd: int, name: str, flags: int) -> int:
    try:
        fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ProfileError('unsafe profile file') from None
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise ProfileError('unsafe profile file')
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _lock_profile(directory_fd, *, create=True):
    flags = os.O_RDWR | (os.O_CREAT if create else 0)
    lock = os.fdopen(_private_file(directory_fd, '.lock', flags), 'r+b')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException as exc:
        lock.close()
        if isinstance(exc, BlockingIOError):
            raise ProfileError('profile busy') from None
        raise
    return lock


def _write(directory_fd: int, value: dict[str, Any]) -> None:
    """Write the state inside the pinned directory, never a replaced path."""
    temporary = '.profile-state.' + secrets.token_hex(16) + '.tmp'
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory_fd)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', closefd=False) as out:
            json.dump(value, out, sort_keys=True)
            out.flush()
            os.fsync(fd)
        written = os.fstat(fd)
        entry = os.stat(temporary, dir_fd=directory_fd, follow_symlinks=False)
        if (written.st_dev, written.st_ino) != (entry.st_dev, entry.st_ino):
            raise ProfileError('profile state temporary file changed')
        os.replace(temporary, '.profile-state.json',
                   src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        os.close(fd)


def _read_at(directory_fd: int):
    try:
        fd = _private_file(directory_fd, '.profile-state.json', os.O_RDONLY)
    except FileNotFoundError:
        return _MISSING_STATE
    with os.fdopen(fd, 'r', encoding='utf-8') as source:
        state = json.load(source)
    if not isinstance(state, dict):
        raise ProfileError('invalid profile state')
    return state


class _PendingOpenRecovery:
    """Host-only ownership of a known engine and lock after a failed open."""
    def __init__(self, manager, key, slot, lock, directory_fd, identity, ref, engine):
        self._manager, self._key, self._slot = manager, key, slot
        self._lock, self._directory_fd, self._identity = lock, directory_fd, identity
        self._ref, self._engine = deepcopy(ref), engine
        self._serial = asyncio.Lock()
        self._state = 'unknown'

    def _mark_unknown(self):
        _write(self._directory_fd, {'identity': self._identity, 'status': 'starting',
                                      'instance': self._ref['runtime_instance']})

    def _release(self):
        self._lock.close()
        os.close(self._directory_fd)
        with _PROFILE_MUTEX:
            self._manager._pending.pop(self._key, None)
            _RETAINED_OPEN_HANDLES.pop(self._slot, None)

    async def reconcile(self, session, trusted_reconcile):
        """Release only after trusted host confirms stop/fence and retirement.

        The callback receives the fixed session and known engine, and must
        return exactly True only after proving this same instance is safe.
        """
        async with self._serial:
            with _PROFILE_MUTEX:
                if self._manager._pending.get(self._key) is not self:
                    raise ProfileError('recovery handle unavailable')
            if (type(session) is not dict or set(session) != set(self._ref) or
                any(type(session[k]) is not type(v) or session[k] != v for k, v in self._ref.items())):
                raise ProfileError('recovery scope mismatch')
            try:
                confirmed = await trusted_reconcile(deepcopy(self._ref), self._engine)
                if confirmed is not True:
                    raise ProfileError('recovery outcome unknown')
                self._mark_unknown()
            except asyncio.CancelledError:
                raise
            except Exception:
                raise ProfileError('recovery outcome unknown') from None
            self._release()


class ProfileManager:
    def __init__(self, root: Path, credentials: CredentialRefProvider, engine: ProfileEngine):
        self.root = _profile_root(root)
        self.credentials, self.engine = credentials, engine

    def open(self, profile_ref: str, identity: str, credential_ref: str) -> 'ProfileLease':
        # The lock is keyed only by profile, never by identity or runtime instance.
        key, owner = _key(profile_ref), _key(identity)
        directory = self.root / key
        with _profile_directory(self.root, key) as directory_fd:
            lock = _lock_profile(directory_fd)
            try:
                state = _read_at(directory_fd)
                if state is not _MISSING_STATE:
                    if state.get('identity') != owner:
                        raise ProfileError('profile belongs to another identity')
                    if state.get('status') not in ('closed', 'starting', 'active'):
                        raise ProfileError('invalid profile state')
                    if state['status'] != 'closed':
                        # A starting marker without an instance cannot be safely recovered.
                        if not state.get('instance'):
                            raise ProfileError('unresolved interrupted start')
                        try:
                            self.engine.recover(state['instance'])
                        except Exception:
                            raise ProfileError('recovery failed') from None
                        _write(directory_fd, {'identity': owner, 'status': 'closed'})
                else:
                    _write(directory_fd, {'identity': owner, 'status': 'closed'})
                try:
                    handle = self.credentials.resolve(credential_ref, identity)
                except Exception:
                    raise ProfileError('credential reference unavailable') from None
                _check_directory_binding(directory, directory_fd)
                _write(directory_fd, {'identity': owner, 'status': 'starting'})
                try:
                    instance = self.engine.start(directory, handle)
                except Exception:
                    # An uncertain start must not be retried as if no process exists.
                    raise ProfileError('start outcome unknown') from None
                if not isinstance(instance, str) or not instance:
                    raise ProfileError('invalid instance reference')
                _write(directory_fd, {'identity': owner, 'status': 'active', 'instance': instance})
                return ProfileLease(lock, os.dup(directory_fd), owner, instance, self.engine)
            except BaseException:
                lock.close()
                raise


class ProfileLease:
    def __init__(self, lock, directory_fd, identity, instance, engine):
        self._lock, self._directory_fd, self._identity = lock, directory_fd, identity
        self.instance, self._engine = instance, engine

    def close(self):
        if self._lock is None:
            return
        try:
            try:
                self._engine.stop(self.instance)
            except Exception:
                raise ProfileError('stop failed; recovery required') from None
            _write(self._directory_fd, {'identity': self._identity, 'status': 'closed'})
        finally:
            self._lock.close()
            os.close(self._directory_fd)
            self._lock = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class AsyncProfileManager:
    """Bridge a host-supplied async launcher and BR01's bound session.

    The launcher must use the directory and opaque handle, and return an actual
    engine. Recovery must prove the recorded instance stopped before returning.
    Neither a launcher, credential store nor an authority is provided here.
    A host may supply open_context(ref, actor, directory, lock), a synchronous
    context manager whose entered guard has check(). It is entered after flock
    and remains held across authority effects, recovery and launch.
    """
    def __init__(self, root, credentials, launch, recover, bound_session,
                 authority, validate_request, validate_result, open_context=None):
        self.root = _profile_root(root)
        self.credentials, self.launch, self.recover = credentials, launch, recover
        self.bound_session, self.authority = bound_session, authority
        self.validate_request, self.validate_result = validate_request, validate_result
        self.open_context = open_context
        self._pending = {}

    def pending_recovery(self, profile_ref):
        """Return a retained failed-open handle to the trusted host only."""
        with _PROFILE_MUTEX:
            return self._pending.get(_key(profile_ref))

    async def open(self, session, actor, credential_ref):
        ref = deepcopy(session)
        request = dict(operation='input', actor=actor, session=ref, closed=False)
        self.validate_request(request)
        key = _key(ref['profile_ref'])
        owner = _key(json.dumps([ref['customer_domain'], ref['identity']]))
        slot = str(self.root / key)
        with _PROFILE_MUTEX:
            if slot in _OPENING_PROFILES or slot in _RETAINED_OPEN_HANDLES:
                raise ProfileError('profile busy')
            _OPENING_PROFILES.add(slot)
        try:
            return await self._open_locked(ref, actor, credential_ref, request, key, owner, slot)
        finally:
            with _PROFILE_MUTEX:
                _OPENING_PROFILES.discard(slot)

    async def _open_locked(self, ref, actor, credential_ref, request, key, owner, slot):
        directory = self.root / key
        lock = None
        known_engine = None
        with _profile_directory(self.root, key) as fd:
            directory_fd = os.dup(fd)
        try:
            lock = _lock_profile(directory_fd)
            lock_stat = os.fstat(lock.fileno())
            entry_stat = os.stat('.lock', dir_fd=directory_fd, follow_symlinks=False)
            if (lock_stat.st_dev, lock_stat.st_ino) != (entry_stat.st_dev, entry_stat.st_ino):
                raise ProfileError('profile lock mismatch')
            with ExitStack() as contexts:
                guard = (contexts.enter_context(self.open_context(deepcopy(ref), actor, directory, lock))
                         if self.open_context is not None else None)
                if getattr(self.recover, 'requires_open_context', False) and guard is None:
                    raise ProfileError('recovery open context required')
                path = directory / '.profile-state.json'

                async def start():
                    nonlocal known_engine
                    if guard is not None:
                        guard.check()
                    state = _read_at(directory_fd)
                    if state is not _MISSING_STATE:
                        if state.get('identity') != owner:
                            raise ProfileError('profile belongs to another identity')
                        if state.get('status') not in ('closed', 'starting', 'active'):
                            raise ProfileError('invalid profile state')
                        if state['status'] != 'closed':
                            if not state.get('instance') or self.recover is None:
                                raise ProfileError('recovery outcome unknown')
                            if guard is not None:
                                guard.check()
                            try:
                                await self.recover(state['instance'])
                            except Exception:
                                raise ProfileError('recovery outcome unknown') from None
                            if state['instance'] == ref['runtime_instance']:
                                raise ProfileError('recovered instance cannot be relaunched')
                            if guard is not None:
                                guard.check()
                            _write(directory_fd, {'identity': owner, 'status': 'closed'})
                    else:
                        _write(directory_fd, {'identity': owner, 'status': 'closed'})
                    try:
                        handle = self.credentials.resolve(credential_ref, ref['identity'])
                    except Exception:
                        raise ProfileError('credential reference unavailable') from None
                    instance = ref['runtime_instance']
                    if guard is not None:
                        guard.check()
                    _check_directory_binding(directory, directory_fd)
                    _write(directory_fd, {'identity': owner, 'status': 'starting', 'instance': instance})
                    try:
                        if guard is not None:
                            guard.check()
                        engine = await self.launch(directory, handle, instance)
                        known_engine = engine
                    except Exception:
                        raise ProfileError('start outcome unknown') from None
                    if any(not callable(getattr(engine, name, None)) for name in
                           ('navigate', 'screenshot', 'click', 'key', 'close')):
                        raise ProfileError('start outcome unknown')
                    if guard is not None:
                        guard.check()
                    _write(directory_fd, {'identity': owner, 'status': 'active', 'instance': instance})
                    return engine

                result, engine = await self.authority.execute(deepcopy(request), start)
                self.validate_result(result, request)
                if result['outcome'] != 'success':
                    raise ProfileError('session not authorized')
                if known_engine is None or engine is not known_engine:
                    raise ProfileError('session launch unavailable')
                bound = self.bound_session(engine, self.authority, ref,
                                           self.validate_request, self.validate_result)
            lease = AsyncProfileLease(lock, directory_fd, path, owner, bound, ref['runtime_instance'])
            directory_fd = None  # ownership transferred to lease
            return lease
        except BaseException as failure:
            if known_engine is None:
                if lock is not None:
                    lock.close()
                raise
            pending = _PendingOpenRecovery(self, key, slot, lock, directory_fd, owner, ref, known_engine)
            with _PROFILE_MUTEX:
                self._pending[key] = pending
                _RETAINED_OPEN_HANDLES[slot] = pending
            directory_fd = None  # ownership transferred to pending before awaiting
            marker_ok = False
            try:
                pending._mark_unknown()
                marker_ok = True
            except Exception:
                pass
            closed = False
            cancelled = isinstance(failure, asyncio.CancelledError)
            try:
                close_result = await known_engine.close()
                closed = close_result is None
            except asyncio.CancelledError:
                cancelled = True
            except KeyboardInterrupt:
                raise KeyboardInterrupt() from None
            except SystemExit:
                raise SystemExit() from None
            except Exception:
                pass
            if closed and marker_ok:
                pending._release()
            if cancelled:
                raise asyncio.CancelledError() from None
            if isinstance(failure, Exception):
                raise ProfileError('profile launch failed; host recovery may be required') from None
            if isinstance(failure, KeyboardInterrupt):
                raise KeyboardInterrupt() from None
            if isinstance(failure, SystemExit):
                raise SystemExit() from None
            raise
        finally:
            if directory_fd is not None:
                os.close(directory_fd)


class AsyncProfileLease:
    def __init__(self, lock, directory_fd, path, identity, bound, instance):
        self._lock, self._path, self._identity, self._bound = lock, path, identity, bound
        self._directory_fd = directory_fd
        self._instance = instance
        self._close_lock = asyncio.Lock()
        self._uncertain = False

    def _require_open(self):
        if self._lock is None:
            raise ProfileError('profile lease closed')
        if self._uncertain:
            raise ProfileError('profile recovery required')

    async def navigate(self, actor, session, url):
        self._require_open()
        return await self._bound.navigate(actor, session, url)

    async def screenshot(self, actor, session):
        self._require_open()
        return await self._bound.screenshot(actor, session)

    async def click(self, actor, session, x, y):
        self._require_open()
        return await self._bound.click(actor, session, x, y)

    async def key(self, actor, session, key):
        self._require_open()
        return await self._bound.key(actor, session, key)

    async def close(self, actor, session):
        async with self._close_lock:
            self._require_open()
            try:
                result = await self._bound.close(actor, session)
                if result['outcome'] == 'unknown':
                    self._uncertain = True
                elif result['outcome'] == 'success':
                    _write(self._directory_fd, {'identity': self._identity, 'status': 'closed',
                                        'instance': self._instance})
                    self._lock.close()
                    os.close(self._directory_fd)
                    self._lock = None
                return result
            except BaseException:
                # The effect or its commit may have partially happened.
                self._uncertain = True
                raise

    async def recover_unknown(self, reconcile):
        """Release an uncertain lease only after the host proves this instance safe.

        The trusted host callback must stop/fence the exact instance and retire
        all its consumers/authority, returning True only on confirmed success.
        The active marker remains: a later opener must perform its own recovery.
        This does not change or certify the authority's unknown state.
        """
        async with self._close_lock:
            if self._lock is None:
                raise ProfileError('profile lease closed')
            if not self._uncertain:
                raise ProfileError('profile outcome is not unknown')
            state = _read_at(self._directory_fd)
            if state is _MISSING_STATE:
                raise ProfileError('profile recovery state mismatch')
            if (state.get('identity') != self._identity or
                    state.get('instance') != self._instance or
                    state.get('status') not in ('starting', 'active', 'closed')):
                raise ProfileError('profile recovery state mismatch')
            if await reconcile(self._instance) is not True:
                raise ProfileError('recovery outcome unknown')
            # A failed close-state commit may already have replaced the file.
            # Re-establish the recovery marker before giving up the lock.
            _write(self._directory_fd, {'identity': self._identity, 'status': 'active',
                                'instance': self._instance})
            self._lock.close()
            os.close(self._directory_fd)
            self._lock = None


# --- VNext17 Seam-4 / VNext18 WPE: Isolated Persistent Mimi Browser Profiles per (environment_id, session_id) ---


class IsolatedProfileLease:
    """Active exclusive lease over a persistent (environment_id, session_id) Mimi Browser profile."""

    def __init__(
        self,
        *,
        slot: str,
        environment_id: str,
        session_id: str,
        profile_dir: Path,
        user_data_dir: Path,
        directory_fd: int,
        lock_file,
        instance_id: str,
    ):
        self._slot = slot
        self.environment_id = environment_id
        self.session_id = session_id
        self.profile_dir = profile_dir
        self.user_data_dir = user_data_dir
        self._directory_fd = directory_fd
        self._lock = lock_file
        self.instance_id = instance_id
        self._browser_pid: int | None = None
        self._closed = False
        self._mutex = threading.Lock()

    def record_browser_pid(self, pid: int | None) -> None:
        with self._mutex:
            if self._closed or self._lock is None:
                return
            self._browser_pid = pid if isinstance(pid, int) and pid > 0 else None
            _write(self._directory_fd, {
                'environment_id': self.environment_id,
                'session_id': self.session_id,
                'instance_id': self.instance_id,
                'owner_pid': os.getpid(),
                'browser_pid': self._browser_pid,
                'user_data_dir': str(self.user_data_dir),
                'status': 'active',
                'updated_at': time.time(),
            })

    @property
    def is_open(self) -> bool:
        with self._mutex:
            return not self._closed and self._lock is not None

    def close(self, *, clean: bool = True) -> None:
        """Release the exclusive lock while preserving persistent user_data_dir login state."""
        with self._mutex:
            if self._closed:
                return
            self._closed = True
            try:
                _write(self._directory_fd, {
                    'environment_id': self.environment_id,
                    'session_id': self.session_id,
                    'instance_id': self.instance_id,
                    'owner_pid': os.getpid(),
                    'browser_pid': None if clean else self._browser_pid,
                    'user_data_dir': str(self.user_data_dir),
                    'status': 'closed' if clean else 'dirty',
                    'updated_at': time.time(),
                })
            finally:
                if self._lock is not None:
                    try:
                        fcntl.flock(self._lock, fcntl.LOCK_UN)
                    except OSError:
                        pass
                    self._lock.close()
                    self._lock = None
                os.close(self._directory_fd)
                with _ENV_LEASE_MUTEX:
                    if _ENV_ACTIVE_LEASES.get(self._slot) is self:
                        _ENV_ACTIVE_LEASES.pop(self._slot, None)

    def __enter__(self) -> 'IsolatedProfileLease':
        return self

    def __exit__(self, *_) -> None:
        self.close(clean=True)


class EnvironmentProfileStore:
    """Manages isolated persistent Mimi Browser (WPE) profiles keyed by (environment_id, session_id).

    - Different (environment_id, session_id) pairs NEVER share user_data_dir or locks.
    - Same (environment_id, session_id) reuses its persistent user_data_dir after clean
      disconnect/restart so authenticated cookies/storage survive across turns/restarts.
    - Concurrent opens of the same (environment_id, session_id) fail fast with ProfileError('profile busy').
    - reap_stale_profiles() safely cleans crashed/orphaned leases without harming active sessions
      or unrelated processes.
    """

    def __init__(self, root: str | Path):
        self.root = _profile_root(root)

    def profile_dir_for(self, environment_id: str, session_id: str) -> Path:
        env_hash = _key(environment_id)[:24]
        sess_hash = profile_scope_key(environment_id, session_id)[:32]
        return self.root / 'envs' / env_hash / 'sessions' / sess_hash

    def acquire(
        self,
        environment_id: str,
        session_id: str,
        *,
        instance_id: str | None = None,
        recover_dirty: Callable[[dict[str, Any]], None] | None = None,
        engine_family: str = 'wpe-webkit',
    ) -> IsolatedProfileLease:
        profile_dir = self.profile_dir_for(environment_id, session_id)
        user_data_dir = profile_dir / 'user_data'
        slot = str(profile_dir)
        with _ENV_LEASE_MUTEX, ExitStack() as stack:
            if slot in _ENV_ACTIVE_LEASES:
                raise ProfileError('profile busy')
            directory_fd = stack.enter_context(_profile_directory(
                self.root, *profile_dir.relative_to(self.root).parts,
            ))
            lock = _lock_profile(directory_fd)
            try:
                user_data_fd = _open_private_directory('user_data', directory_fd)
                stack.callback(os.close, user_data_fd)
                prev = _read_at(directory_fd)
                if prev is not _MISSING_STATE:
                    if (prev.get('environment_id') not in (None, environment_id)
                            or prev.get('session_id') not in (None, session_id)):
                        raise ProfileError('profile scope mismatch')
                    if prev.get('status') in ('active', 'dirty'):
                        self._reap_locked_entry(
                            profile_dir, user_data_dir, user_data_fd, prev, recover_dirty=recover_dirty,
                        )
                _check_directory_binding(user_data_dir, user_data_fd)
                inst = instance_id or ('inst_' + secrets.token_hex(8))
                _write(directory_fd, {
                    'environment_id': environment_id,
                    'session_id': session_id,
                    'instance_id': inst,
                    'owner_pid': os.getpid(),
                    'browser_pid': None,
                    'user_data_dir': str(user_data_dir),
                    'engine_family': str(engine_family or 'wpe-webkit'),
                    'status': 'active',
                    'updated_at': time.time(),
                })
                lease = IsolatedProfileLease(
                    slot=slot,
                    environment_id=environment_id,
                    session_id=session_id,
                    profile_dir=profile_dir,
                    user_data_dir=user_data_dir,
                    directory_fd=os.dup(directory_fd),
                    lock_file=lock,
                    instance_id=inst,
                )
                _ENV_ACTIVE_LEASES[slot] = lease
                return lease
            except BaseException:
                lock.close()
                raise

    @staticmethod
    def _cleanup_stale_browser_locks(user_data_fd: int) -> list[str]:
        removed = []
        for marker in ('wpe-profile.lock', 'WebKitWebsiteData.lock', 'MiniBrowser.lock'):
            try:
                os.unlink(marker, dir_fd=user_data_fd)
                removed.append(marker)
            except OSError:
                pass
        return removed

    def _reap_locked_entry(
        self,
        profile_dir: Path,
        user_data_dir: Path,
        user_data_fd: int,
        state: dict[str, Any],
        *,
        recover_dirty: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        terminated_pid = None
        browser_pid = state.get('browser_pid')
        if isinstance(browser_pid, int) and browser_pid > 0:
            if _verify_pid_matches_user_data_dir(browser_pid, user_data_dir):
                try:
                    os.kill(browser_pid, signal.SIGTERM)
                    terminated_pid = browser_pid
                except OSError:
                    pass
        if callable(recover_dirty):
            recover_dirty(deepcopy(state))
        removed_markers = self._cleanup_stale_browser_locks(user_data_fd)
        return {
            'profile_dir': str(profile_dir),
            'environment_id': state.get('environment_id'),
            'session_id': state.get('session_id'),
            'terminated_pid': terminated_pid,
            'removed_markers': removed_markers,
        }

    def _stored_profiles(self) -> Iterator[tuple[Path, int]]:
        """Walk only directories opened beneath the configured root."""
        try:
            with _profile_directory(self.root, 'envs', create=False) as envs_fd:
                for env_hash in sorted(os.listdir(envs_fd)):
                    try:
                        with _profile_directory(self.root, 'envs', env_hash, 'sessions',
                                                create=False) as sessions_fd:
                            for session_hash in sorted(os.listdir(sessions_fd)):
                                try:
                                    fd = _open_private_directory(session_hash, sessions_fd, create=False)
                                except (FileNotFoundError, ProfileError):
                                    continue
                                profile_dir = self.root / 'envs' / env_hash / 'sessions' / session_hash
                                try:
                                    yield profile_dir, fd
                                finally:
                                    os.close(fd)
                    except (FileNotFoundError, ProfileError):
                        continue
        except (FileNotFoundError, ProfileError):
            return

    def reap_stale_profiles(self) -> list[dict[str, Any]]:
        """Scan profile directories and safely reap only unlocked, dead-owner/dirty entries."""
        reaped: list[dict[str, Any]] = []
        for profile_dir, directory_fd in self._stored_profiles():
            with _ENV_LEASE_MUTEX:
                if str(profile_dir) in _ENV_ACTIVE_LEASES:
                    continue
            try:
                lock = _lock_profile(directory_fd, create=False)
            except (FileNotFoundError, ProfileError):
                continue
            with lock:
                try:
                    state = _read_at(directory_fd)
                except (OSError, ValueError, ProfileError):
                    continue
                if state is _MISSING_STATE or state.get('status') not in ('active', 'dirty'):
                    continue
                owner_pid = state.get('owner_pid')
                if state.get('status') == 'active' and isinstance(owner_pid, int) and owner_pid != os.getpid() and _pid_alive(owner_pid):
                    continue
                user_data_dir = profile_dir / 'user_data'
                try:
                    user_data_fd = _open_private_directory('user_data', directory_fd, create=False)
                except (FileNotFoundError, ProfileError):
                    continue
                try:
                    report = self._reap_locked_entry(profile_dir, user_data_dir, user_data_fd, state)
                finally:
                    os.close(user_data_fd)
                _write(directory_fd, {
                    'environment_id': state.get('environment_id'),
                    'session_id': state.get('session_id'),
                    'instance_id': state.get('instance_id'),
                    'owner_pid': None,
                    'browser_pid': None,
                    'user_data_dir': str(user_data_dir),
                    'status': 'closed',
                    'reaped_at': time.time(),
                    'updated_at': time.time(),
                })
                reaped.append(report)
        return reaped

    def list_profiles(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for profile_dir, directory_fd in self._stored_profiles():
            try:
                state = _read_at(directory_fd)
            except (OSError, ValueError, ProfileError):
                continue
            if state is _MISSING_STATE:
                continue
            with _ENV_LEASE_MUTEX:
                active_in_proc = str(profile_dir) in _ENV_ACTIVE_LEASES
            entries.append({
                'environment_id': state.get('environment_id'),
                'session_id': state.get('session_id'),
                'status': state.get('status'),
                'active_in_process': active_in_proc,
                'user_data_dir': state.get('user_data_dir'),
            })
        return entries
