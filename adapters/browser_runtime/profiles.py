"""Profile lifecycle with process-held locks and injected credential/engine ports.

The ports are interfaces only: neither credential storage nor a browser is supplied.
A caller must keep the lease open until the browser is stopped.
"""
from __future__ import annotations

import fcntl
import asyncio
import hashlib
import json
import os
import secrets
import threading
from copy import deepcopy
from contextlib import ExitStack
from pathlib import Path
from typing import Protocol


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


def _key(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError('reference must be a nonempty string')
    return hashlib.sha256(value.encode()).hexdigest()


def _write(path: Path, value: dict) -> None:
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as out:
        json.dump(value, out, sort_keys=True)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_at(directory_fd, value):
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


def _read_at(directory_fd):
    try:
        fd = os.open('.profile-state.json', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
    except FileNotFoundError:
        return _MISSING_STATE
    with os.fdopen(fd, 'r', encoding='utf-8') as source:
        return json.load(source)


class _PendingOpenRecovery:
    """Host-only ownership of a known engine and lock after a failed open."""
    def __init__(self, manager, key, slot, lock, directory_fd, identity, ref, engine):
        self._manager, self._key, self._slot = manager, key, slot
        self._lock, self._directory_fd, self._identity = lock, directory_fd, identity
        self._ref, self._engine = deepcopy(ref), engine
        self._serial = asyncio.Lock()
        self._state = 'unknown'

    def _mark_unknown(self):
        _write_at(self._directory_fd, {'identity': self._identity, 'status': 'starting',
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
        self.root = Path(root).resolve()
        self.credentials, self.engine = credentials, engine

    def open(self, profile_ref: str, identity: str, credential_ref: str) -> 'ProfileLease':
        # The lock is keyed only by profile, never by identity or runtime instance.
        key, owner = _key(profile_ref), _key(identity)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = self.root / key
        directory.mkdir(mode=0o700, exist_ok=True)
        lock = open(directory / '.lock', 'a+b')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            raise ProfileError('profile busy') from None
        try:
            state_path = directory / '.profile-state.json'
            if state_path.exists():
                state = json.loads(state_path.read_text(encoding='utf-8'))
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
                    _write(state_path, {'identity': owner, 'status': 'closed'})
            else:
                _write(state_path, {'identity': owner, 'status': 'closed'})
            try:
                handle = self.credentials.resolve(credential_ref, identity)
            except Exception:
                raise ProfileError('credential reference unavailable') from None
            _write(state_path, {'identity': owner, 'status': 'starting'})
            try:
                instance = self.engine.start(directory, handle)
            except Exception:
                # An uncertain start must not be retried as if no process exists.
                raise ProfileError('start outcome unknown') from None
            if not isinstance(instance, str) or not instance:
                raise ProfileError('invalid instance reference')
            _write(state_path, {'identity': owner, 'status': 'active', 'instance': instance})
            return ProfileLease(lock, state_path, owner, instance, self.engine)
        except BaseException:
            lock.close()
            raise


class ProfileLease:
    def __init__(self, lock, path, identity, instance, engine):
        self._lock, self._path, self._identity = lock, path, identity
        self.instance, self._engine = instance, engine

    def close(self):
        if self._lock is None:
            return
        try:
            try:
                self._engine.stop(self.instance)
            except Exception:
                raise ProfileError('stop failed; recovery required') from None
            _write(self._path, {'identity': self._identity, 'status': 'closed'})
        finally:
            self._lock.close()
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
        self.root = Path(root).resolve()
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
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = self.root / key
        directory.mkdir(mode=0o700, exist_ok=True)
        lock = open(directory / '.lock', 'a+b')
        directory_fd = None
        known_engine = None
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ProfileError('profile busy') from None
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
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
                            _write_at(directory_fd, {'identity': owner, 'status': 'closed'})
                    else:
                        _write_at(directory_fd, {'identity': owner, 'status': 'closed'})
                    try:
                        handle = self.credentials.resolve(credential_ref, ref['identity'])
                    except Exception:
                        raise ProfileError('credential reference unavailable') from None
                    instance = ref['runtime_instance']
                    if guard is not None:
                        guard.check()
                    _write_at(directory_fd, {'identity': owner, 'status': 'starting', 'instance': instance})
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
                    _write_at(directory_fd, {'identity': owner, 'status': 'active', 'instance': instance})
                    return engine

                result, engine = await self.authority.execute(deepcopy(request), start)
                self.validate_result(result, request)
                if result['outcome'] != 'success':
                    raise ProfileError('session not authorized')
                if known_engine is None or engine is not known_engine:
                    raise ProfileError('session launch unavailable')
                bound = self.bound_session(engine, self.authority, ref,
                                           self.validate_request, self.validate_result)
                lease = AsyncProfileLease(lock, path, owner, bound, ref['runtime_instance'])
            return lease
        except BaseException as failure:
            if known_engine is None:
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
    def __init__(self, lock, path, identity, bound, instance):
        self._lock, self._path, self._identity, self._bound = lock, path, identity, bound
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
                    _write(self._path, {'identity': self._identity, 'status': 'closed',
                                        'instance': self._instance})
                    self._lock.close()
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
            state = json.loads(self._path.read_text(encoding='utf-8'))
            if (state.get('identity') != self._identity or
                    state.get('instance') != self._instance or
                    state.get('status') not in ('starting', 'active', 'closed')):
                raise ProfileError('profile recovery state mismatch')
            if await reconcile(self._instance) is not True:
                raise ProfileError('recovery outcome unknown')
            # A failed close-state commit may already have replaced the file.
            # Re-establish the recovery marker before giving up the lock.
            _write(self._path, {'identity': self._identity, 'status': 'active',
                                'instance': self._instance})
            self._lock.close()
            self._lock = None
