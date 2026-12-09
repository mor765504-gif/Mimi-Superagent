"""Private, atomic checkpoints for the staged reading of university mail.

One small JSON file per (message slot, stage) in ``mail-stages/`` next to
ASSISTHUB_MAIL_STATE (mode 0700 directory, 0600 files). It is a recovery aid for the
watcher, not a second business database: Core stays the only place results live.

Stages:
  extracted     first model pass: fixed input digest, model name, cleaned items, usage
  verified      second model pass: fixed input digest, model name, checked items, usage
  core_written  Core's durable receipt (ids, status, content hash; no mail content)
  failed        a message that could not be processed, listed instead of dropped

A slot is (account scope, thread id, latest message id): the same Gmail id under two
accounts is two slots. A key is "<slot>.<stage>.<digest>", the digest covering the stage,
the rule/schema version and the inputs that affect that step. ``extracted``/``verified``
are rebuildable and removed once the receipt is saved; receipts and failures are kept.
Items hold only what Core's email_extract payload already holds (titles, times, quoted
evidence of at most 200 characters); the mail body, subject and sender are not stored.

Host contract: see docs/architecture/contracts/mail-writer-host.md.
CLI/embedded hosts own nonthrowing, nonreentrant SIGINT/SIGTERM handlers from
before first manager use through final release. No process-wide fork wrappers
or at-fork callbacks are installed. A host MUST NOT fork with live mail leases
or concurrent manager operations. An inherited active registry rejects writer
entry in the child; the child must exit/exec. Fork after complete stop/drain and
outer lease release is supported. Arbitrary external fd/unlock/lockfile mutation
is outside this cooperative protocol. Unknown close failure makes drain fail;
the host must exit instead of starting another writer in that process.
"""
from __future__ import annotations

import fcntl
import errno
import hashlib
import json
import os
import re
import stat
import threading
import uuid
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

STAGES = ("extracted", "verified", "core_written", "failed")
TEMPORARY = ("extracted", "verified")
_KEY = re.compile(r"^[0-9a-f]{32}\.(%s)\.[0-9a-f]{32}$" % "|".join(STAGES))
DIR_NAME = "mail-stages"


class MailWriterBusy(RuntimeError):
    """The existing mail writer lock is held; no business mutation occurred."""


class InvalidLockToken(ValueError):
    """Not the identical live lock issued to this process/thread/root."""


class _LockToken:
    """Opaque identity capability. All lifecycle metadata lives in _Lease."""
    __slots__ = ()


@dataclass(eq=False)
class _Lease:
    root: Path
    pid: int
    owner_thread: threading.Thread
    fd: int | None
    device: int | None = None
    inode: int | None = None
    valid: bool = False
    close_state: str = 'DETACHED'
    diagnostic_fd: int | None = None
    identity_error: BaseException | None = None
    unlock_error: BaseException | None = None
    close_error: BaseException | None = None


class LockCleanupError(OSError):
    """Lease reclamation failed; callers must not report a successful drain."""
    def __init__(self, errors):
        self.errors = tuple(errors)
        super().__init__('mail_lock_cleanup_failed: ' + '; '.join(map(str, errors)))


_guard = threading.Lock()
_leases: dict[_LockToken, _Lease] = {}
_fd_leases: dict[int, _Lease] = {}


def _forget_descriptor_locked(lease):
    fd = lease.fd
    lease.valid = False
    lease.fd = None
    if lease.close_state != 'CLOSE_UNKNOWN':
        lease.close_state = 'DETACHED'
    if fd is not None and _fd_leases.get(fd) is lease:
        del _fd_leases[fd]


def _register_lease_locked(lease):
    previous = _fd_leases.get(lease.fd)
    if previous is not None:
        # Limited fault recovery: a legal open reused an externally closed fd.
        # Revoke old authorization AND ownership before publishing the successor.
        _forget_descriptor_locked(previous)
    _fd_leases[lease.fd] = lease


def _owns_descriptor_locked(lease):
    fd = lease.fd
    if fd is None or _fd_leases.get(fd) is not lease:
        _forget_descriptor_locked(lease)
        return False
    try:
        info = os.fstat(fd)
    except OSError as exc:
        lease.valid = False
        if exc.errno != errno.EBADF:
            raise
        _forget_descriptor_locked(lease)
        return False
    if (not stat.S_ISREG(info.st_mode)
            or (info.st_dev, info.st_ino) != (lease.device, lease.inode)):
        _forget_descriptor_locked(lease)
        return False
    return True


def _lease_errors(lease):
    # Allocate/format only AFTER all required resource disposal. The original
    # exception objects also live on the lease if even this summary cannot build.
    return tuple(e for e in (lease.identity_error, lease.unlock_error, lease.close_error)
                 if e is not None)


def _raise_cleanup_failures_locked():
    for lease in _leases.values():
        if lease.close_state == 'CLOSE_UNKNOWN':
            raise LockCleanupError(_lease_errors(lease))


def _release_lease_locked(token, lease, *, unlock=True):
    """One close attempt consumes operation rights, before entering os.close.

    _fd_leases indexes only OWNED resources. CLOSE_UNKNOWN diagnostic records
    never authorize identity probing, unlock or close, including in fork children.
    Independent fixed exception slots avoid allocating an error aggregate between
    failed fstat/unlock and the still-required close. Repeated cleanup preserves
    earlier failure, even for a DETACHED resource.
    """
    lease.valid = False
    owned = lease.fd is not None and _fd_leases.get(lease.fd) is lease
    if owned and lease.device is not None:
        try:
            owned = _owns_descriptor_locked(lease)
        except BaseException as exc:
            lease.identity_error = exc  # synchronous failure is not loss of ownership
    if owned:
        fd = lease.fd
        try:
            if unlock:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except BaseException as exc:
            lease.unlock_error = exc
        finally:
            # Do not allocate error summaries here. Revoke operation rights first
            # so syscall success followed by exception allocation cannot resurrect
            # the cached number. Even a pre-syscall failure is nonretryable.
            lease.diagnostic_fd = fd
            lease.close_state = 'CLOSE_UNKNOWN'
            _forget_descriptor_locked(lease)
            try:
                os.close(fd)
            except BaseException as exc:
                lease.close_error = exc
            else:
                lease.close_state = 'DETACHED'
    else:
        _forget_descriptor_locked(lease)
    if any((lease.identity_error, lease.unlock_error, lease.close_error)):
        _leases[token] = lease  # preserve diagnostics, not fd operation authority
        errors = _lease_errors(lease)
        raise LockCleanupError(errors) from errors[0]
    _leases.pop(token, None)


_registry_pid = os.getpid()


def assert_writer_process():
    """Reject inherited live writers before touching a possibly inherited lock.

    This is a fail-closed child check, not permission to fork active writers.
    The host owns the no-fork precondition, including concurrent manager entry.
    A quiescent fork has no descriptors/leases to inherit and starts a new guard.
    """
    global _guard, _registry_pid
    pid = os.getpid()
    if pid == _registry_pid:
        return
    if _leases or _fd_leases:
        raise InvalidLockToken('mail_fork_with_active_writer')
    _guard = threading.Lock()
    _registry_pid = pid


@contextmanager
def exclusive_roots(roots, *, tokens=None):
    """Finite mail pass: acquire every existing root/.lock in absolute path order.

    Yield None on contention after releasing any partial acquisition. A supplied
    map must contain exactly the needed, live caller-owned tokens; never re-lock.
    """
    checkpoints = {Path(root).resolve(): Checkpoints(root) for root in roots}
    ordered = sorted(checkpoints)
    if tokens is not None:
        if not isinstance(tokens, dict) or set(tokens) != set(ordered):
            raise InvalidLockToken("invalid_mail_lock_set")
        for root in ordered:
            checkpoints[root].validate_token(tokens[root])
        yield tokens
        return
    with ExitStack() as stack:
        owned = {}
        for root in ordered:
            token = stack.enter_context(checkpoints[root].exclusive())
            if token is None:
                stack.close()
                yield None
                return
            owned[root] = token
        yield owned


def digest(value):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def slot_of(account, thread_id, message_id):
    return digest({"account": str(account).strip().lower(), "thread": thread_id or "", "message": message_id})


def stage_key(slot, stage, **inputs):
    if stage not in STAGES:
        raise ValueError("unknown stage")
    return "%s.%s.%s" % (slot, stage, digest(dict(inputs, stage=stage)))


def default_root():
    return Path(os.environ.get("ASSISTHUB_MAIL_STATE", "/var/lib/assisthub-mail/state.json")).parent / DIR_NAME


def _fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Checkpoints:
    def __init__(self, root=None):
        assert_writer_process()
        self.root = (Path(root) if root is not None else default_root()).resolve()
        with _guard:
            self._owned_token = None

    def validate_token(self, token):
        """Validate known authorization and observable fd/path identity only.

        ACCEPTED_EXCEPTION (C1-D02): arbitrary external close/dup2, raw LOCK_UN,
        lock-mode changes, fd copies/transfers or private-registry mutation are
        outside this manager's contract. In particular raw unlock, and raw close
        followed by reopening/relocking the same inode, need not be detected.
        No probe or re-flock can establish uninterrupted ownership. Validation
        never opens a descriptor or calls flock. Writers keep .lock and its
        directory identity stable and use this same cooperative protocol.
        """
        assert_writer_process()
        with _guard:
            return self._validate_token_locked(token)

    def _validate_token_locked(self, token):
        lease = _leases.get(token) if type(token) is _LockToken else None
        # Caller mistakes refuse only that call; do not revoke the real owner.
        if (lease is None or lease.root != self.root or lease.pid != os.getpid()
                or lease.owner_thread is not threading.current_thread()):
            raise InvalidLockToken('invalid_mail_lock_token')
        if not lease.valid:
            raise InvalidLockToken('invalid_mail_lock_lease')
        try:
            if not _owns_descriptor_locked(lease):
                raise InvalidLockToken('invalid_mail_lock_descriptor')
            current = os.stat(self.root / '.lock', follow_symlinks=False)
            if (not stat.S_ISREG(current.st_mode)
                    or (current.st_dev, current.st_ino) != (lease.device, lease.inode)):
                raise InvalidLockToken('invalid_mail_lock_inode')
        except (OSError, InvalidLockToken):
            # Path failure revokes authorization, but retains the original fd
            # for exit reclamation. Descriptor failures detach it only if known.
            lease.valid = False
            raise InvalidLockToken('invalid_mail_lock_descriptor') from None
        return token

    def _path(self, key):
        if not isinstance(key, str) or not _KEY.match(key):
            raise ValueError("invalid checkpoint key")
        return self.root / (key + ".json")

    def load_stage(self, key: str) -> dict | None:
        path = self._path(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except ValueError:
            return None  # a torn or foreign file is treated as absent; the step is redone
        return data if isinstance(data, dict) and isinstance(data.get("payload"), dict) else None

    def save_stage(self, key: str, stage: str, payload: dict, *, token=None) -> None:
        with self.exclusive(token=token) as owned:
            if owned is None:
                raise MailWriterBusy("mail_writer_busy")
            self._save_stage(key, stage, payload)

    def _save_stage(self, key: str, stage: str, payload: dict) -> None:
        path = self._path(key)
        if key.split(".")[1] != stage or not isinstance(payload, dict):
            raise ValueError("stage does not match key")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = {"stage": stage, "saved_at": datetime.now(timezone.utc).isoformat(), "payload": payload}
        tmp = self.root / (".%s.%s.tmp" % (key, uuid.uuid4().hex))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(record, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise
        _fsync_dir(self.root)

    def keys(self, slot, stages=STAGES):
        if not self.root.is_dir():
            return []
        return sorted(p.name[:-5] for p in self.root.glob(slot + ".*.json") if p.name.split(".")[1] in stages)

    def discard(self, slot, stages=TEMPORARY, keep=(), *, token=None):
        with self.exclusive(token=token) as owned:
            if owned is None:
                raise MailWriterBusy("mail_writer_busy")
            return self._discard(slot, stages, keep)

    def _discard(self, slot, stages=TEMPORARY, keep=()):
        """Remove this slot's files of the given stages (except ``keep``) -> count removed."""
        removed = 0
        for key in self.keys(slot, stages):
            if key in keep:
                continue
            try:
                os.unlink(self._path(key))
                removed += 1
            except FileNotFoundError:
                pass
        if removed:
            _fsync_dir(self.root)
        return removed

    def failed(self):
        """The explicit failure list: one entry per message that could not be processed."""
        if not self.root.is_dir():
            return []
        rows = [self.load_stage(p.name[:-5]) for p in sorted(self.root.glob("*.failed.*.json"))]
        return [row["payload"] for row in rows if row]

    def _acquire_locked(self):
        _raise_cleanup_failures_locked()
        # Allocate metadata before open: failed initialization must not create
        # an unregistered fd that fork cleanup cannot see.
        lease = _Lease(self.root, os.getpid(), threading.current_thread(), None)
        token = _LockToken()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.root / '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        lease.fd = fd
        lease.close_state = 'OWNED'
        try:
            _register_lease_locked(lease)  # immediately, before fstat or flock
        except BaseException as exc:
            # A fresh open is ours even when publication fails. Install minimal
            # ownership under the same guard, then use the common safe disposer.
            previous = _fd_leases.get(fd)
            if previous is not None and previous is not lease:
                _forget_descriptor_locked(previous)
            _fd_leases[fd] = lease
            try:
                _release_lease_locked(token, lease, unlock=False)
            except LockCleanupError as cleanup:
                raise LockCleanupError((exc, *cleanup.errors)) from exc
            raise
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise InvalidLockToken('invalid_mail_lock_file')
            lease.device, lease.inode = info.st_dev, info.st_ino
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                _release_lease_locked(token, lease, unlock=False)
                return None, None
            lease.valid = True
            _leases[token] = lease
            self._owned_token = token
            return token, lease
        except LockCleanupError:
            raise  # common disposer already attempted close; never retry here
        except BaseException:
            _release_lease_locked(token, lease, unlock=False)
            raise

    @contextmanager
    def exclusive(self, *, token=None):
        """One outer owner holds flock until cleanup; borrowing never releases it.

        Same-instance/thread nesting borrows its identical live token. Other
        instances require an explicit token. stop never owns these descriptors.
        Raw fd operations are ACCEPTED_EXCEPTION as described in validate_token;
        a raw unlock still leaves this owner responsible for closing its fd.
        _guard covers fd lifecycle only, never yield, business I/O or drain waits.
        """
        assert_writer_process()
        lease = None
        with _guard:
            if token is not None:
                owned = self._validate_token_locked(token)
            else:
                existing = self._owned_token
                previous = _leases.get(existing)
                if (previous is not None and previous.pid == os.getpid()
                        and previous.owner_thread is threading.current_thread()):
                    owned = self._validate_token_locked(existing)
                else:
                    owned, lease = self._acquire_locked()
        try:
            yield owned  # includes busy None, with the module guard released
        finally:
            # A child expanding a parent's context must leave its new fd alone.
            if lease is not None and lease.pid == os.getpid():
                acquire_error = None
                while True:
                    try:
                        guard_context = _guard
                        guard_context.__enter__()
                    except BaseException as exc:
                        if acquire_error is None:
                            acquire_error = exc
                        continue
                    break
                try:
                    try:
                        _release_lease_locked(owned, lease)
                    finally:
                        if self._owned_token is owned:
                            self._owned_token = None
                finally:
                    guard_context.__exit__(None, None, None)
                if acquire_error is not None:
                    raise LockCleanupError((acquire_error,)) from acquire_error



def load_stage(key: str) -> dict | None:
    return Checkpoints().load_stage(key)


def save_stage(key: str, stage: str, payload: dict, *, token=None) -> None:
    Checkpoints().save_stage(key, stage, payload, token=token)
