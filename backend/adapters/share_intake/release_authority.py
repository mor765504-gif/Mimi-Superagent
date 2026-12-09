"""Durable, fail-closed single-owner share release authority and intent receipts.

State/receipts live outside snapshot GC. A restore must rotate the epoch.
Trusted download issuance records (snapshot_id, exp) -> epoch; receiving a
signed locator never creates an issuance record. No sender lives here.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import http.server
import json
import math
import os
import pathlib
import re
import stat
import time
import uuid

from .cache import ID_RE, SNAPSHOT_TTL, SnapshotStore
from .delivery_recovery import ReleaseBinding, _canonical, _text, snapshot_material
from .signer import LINK_TTL


_LOCATOR_RETENTION_SECONDS = 24 * 60 * 60


def _observed_time(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0):
        raise ValueError('authority_observed_time_invalid')
    return value


@contextmanager
def _directory(path, *, create=False, private=False):
    """Pin every path component with O_NOFOLLOW; never resolve through links."""
    path = pathlib.Path(os.path.abspath(path))
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                else:
                    os.fsync(fd)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        if private:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid():
                raise PermissionError('private_directory_owner_mismatch')
            if stat.S_IMODE(info.st_mode) != 0o700:
                os.fchmod(fd, 0o700)
                os.fsync(fd)
        yield fd
    finally:
        os.close(fd)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _read_json(dfd, name):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=dfd)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        _private_file(info)
        return json.loads(stream.read(), object_pairs_hook=_pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def _private_file(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise PermissionError('private_file_owner_and_mode_required')


def _atomic_json(dfd, name, value, *, absent=False):
    # cache._write lacks no-follow, exclusive temp creation and directory fsync.
    # Do not reuse it for the canonical authority or receipt store.
    data = _canonical(value).encode('utf-8')
    temp = '.' + uuid.uuid4().hex + '.tmp'
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if absent:
            # Publish only fully written pending records. link is an atomic
            # absent->present operation and never overwrites an existing name.
            os.link(temp, name, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
            os.unlink(temp, dir_fd=dfd)
        else:
            os.replace(temp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
        os.fsync(dfd)
    finally:
        try:
            os.unlink(temp, dir_fd=dfd)
        except FileNotFoundError:
            pass


@contextmanager
def _locked(root):
    with _directory(root, private=True) as dfd:
        fd = os.open('.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                     0o600, dir_fd=dfd)
        try:
            info = os.fstat(fd)
            _private_file(info)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield dfd
        finally:
            os.close(fd)  # also releases the process-safe flock


def _snapshot_id(value):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError('snapshot_id_required')
    return value


class ShareAuthorityState:
    """Persisted current epoch + revocations for ONE share store. Not a grant."""

    def __init__(self, root: pathlib.Path, *, principal: str):
        if not _text(principal):
            raise ValueError('principal_required')
        self.root = pathlib.Path(root)
        self.principal = principal
        with _directory(self.root, create=True, private=True):
            pass
        with _locked(self.root) as dfd:
            try:
                self._read(dfd)
            except FileNotFoundError:
                # Persist bootstrap intent first. Losing state.json later (or
                # crashing during first initialization) must not silently wipe
                # revocations and create an apparently permissive fresh store.
                _atomic_json(dfd, '.initialized', dict(version=1), absent=True)
                epoch = uuid.uuid4().hex
                _atomic_json(dfd, 'state.json', dict(version=2, principal=principal,
                    epoch=epoch, used_epochs=[epoch], locator_epochs={}, revocations={},
                    max_observed_time=0), absent=True)

    def _read(self, dfd):
        row = _read_json(dfd, 'state.json')
        if (not isinstance(row, dict) or row.get('version') != 2
                or row.get('principal') != self.principal):
            raise ValueError('authority_state_identity_invalid')
        if _read_json(dfd, '.initialized') != dict(version=1):
            raise ValueError('authority_initialization_invalid')
        # Existing version-2 states gain the high-water mark on their next write.
        _observed_time(row.setdefault('max_observed_time', 0))
        epochs = row.get('used_epochs')
        if (not isinstance(epochs, list) or not epochs
                or any(not isinstance(e, str) or len(e) != 32
                       or any(c not in '0123456789abcdef' for c in e) for e in epochs)
                or len(set(epochs)) != len(epochs) or row.get('epoch') != epochs[-1]):
            raise ValueError('authority_epoch_invalid')
        locators = row.get('locator_epochs')
        if not isinstance(locators, dict):
            raise ValueError('authority_locator_epochs_invalid')
        for sid, issued in locators.items():
            _snapshot_id(sid)
            if not isinstance(issued, dict):
                raise ValueError('authority_locator_record_invalid')
            for exp, epoch in issued.items():
                if (not isinstance(exp, str) or not exp.isascii() or not exp.isdecimal()
                        or str(int(exp)) != exp or epoch not in epochs):
                    raise ValueError('authority_locator_record_invalid')
        revoked = row.get('revocations')
        if not isinstance(revoked, dict):
            raise ValueError('authority_revocations_invalid')
        for sid, record in revoked.items():
            _snapshot_id(sid)
            if not isinstance(record, dict) or not _text(record.get('reason')):
                raise ValueError('authority_revocation_invalid')
        return row

    def _write(self, dfd, row, *, now):
        # Caller holds the same flock used for registration, rotation and revoke.
        now = _observed_time(now)
        maximum = row['max_observed_time']
        if now >= maximum:
            cutoff = now - _LOCATOR_RETENTION_SECONDS
            for sid, issued in list(row['locator_epochs'].items()):
                retained = {exp: epoch for exp, epoch in issued.items() if int(exp) >= cutoff}
                if retained:
                    row['locator_epochs'][sid] = retained
                else:
                    del row['locator_epochs'][sid]
        row['max_observed_time'] = max(maximum, now)
        _atomic_json(dfd, 'state.json', row)

    def current_epoch(self) -> str:
        with _locked(self.root) as dfd:
            return self._read(dfd)['epoch']

    def rotate_epoch(self, *, reason: str) -> str:
        if not _text(reason):
            raise ValueError('rotation_reason_required')
        with _locked(self.root) as dfd:
            row = self._read(dfd)
            epoch = uuid.uuid4().hex
            while epoch in row['used_epochs']:
                epoch = uuid.uuid4().hex
            row['epoch'] = epoch
            row['used_epochs'].append(epoch)
            row['rotation_reason'] = reason
            self._write(dfd, row, now=time.time())
            return epoch

    def revoke(self, snapshot_id: str, *, reason: str) -> None:
        _snapshot_id(snapshot_id)
        if not _text(reason):
            raise ValueError('revocation_reason_required')
        with _locked(self.root) as dfd:
            row = self._read(dfd)
            if snapshot_id not in row['revocations']:
                row['revocations'][snapshot_id] = dict(reason=reason)
            self._write(dfd, row, now=time.time())

    def revocation(self, snapshot_id: str, material_ref: dict | None = None) -> bool | None:
        try:
            _snapshot_id(snapshot_id)
            with _locked(self.root) as dfd:
                return snapshot_id in self._read(dfd)['revocations']
        except Exception:
            return None  # unreadable/unknown never becomes known-current


class ShareReleaseAuthority:
    """Implements the #330 authority port: authorize(binding) -> literal True only."""

    def __init__(self, state: ShareAuthorityState, *, store: SnapshotStore,
                 channels: Mapping[str, str], clock: Callable[[], float] = time.time):
        self.state, self.store, self.channels, self.clock = state, store, dict(channels), clock

    def _meta(self, snapshot_id):
        _snapshot_id(snapshot_id)
        with _directory(self.store.root) as root:
            dfd = os.open(snapshot_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
            try:
                meta = _read_json(dfd, 'meta.json')
            finally:
                os.close(dfd)
        if not isinstance(meta, dict) or meta.get('snapshot_id') != snapshot_id:
            raise ValueError('snapshot_identity_invalid')
        digest = meta.get('content_sha256')
        if (not isinstance(digest, str) or len(digest) != 64
                or any(c not in '0123456789abcdef' for c in digest)):
            raise ValueError('snapshot_digest_invalid')
        return meta

    def binding_for(self, snapshot_id: str, *, operation: str,
                    content_sha256: str | None = None,
                    destination: str | None = None,
                    idempotency_key: str | None = None) -> ReleaseBinding:
        meta = self._meta(snapshot_id)
        with _locked(self.state.root) as dfd:
            row = self.state._read(dfd)
            binding = self._binding(meta, row['epoch'], operation=operation,
                content_sha256=content_sha256, destination=destination, idempotency_key=idempotency_key)
            if operation == 'download':
                # The trusted signer must use this same clock instant and the
                # standard LINK_TTL. Never register a locator in the callback.
                now = _observed_time(self.clock())
                at = datetime.fromtimestamp(now, timezone.utc)
                exp = str(int((at + LINK_TTL).timestamp()))
                issued = row['locator_epochs'].setdefault(snapshot_id, {})
                if exp in issued and issued[exp] != row['epoch']:
                    raise PermissionError('locator_exp_already_used')
                # Once collected, an exp must never be reintroduced after a
                # large clock rollback: its prior epoch can no longer be known.
                if (exp not in issued
                        and int(exp) < row['max_observed_time'] - _LOCATOR_RETENTION_SECONDS):
                    raise PermissionError('locator_exp_already_used')
                issued[exp] = row['epoch']
                self.state._write(dfd, row, now=now)
            return binding

    def _binding(self, meta, epoch, *, operation, content_sha256=None,
                 destination=None, idempotency_key=None):
        return ReleaseBinding(material_ref=snapshot_material(meta), principal=self.state.principal,
            operation=operation, epoch=epoch, snapshot_id=meta['snapshot_id'],
            content_sha256=meta['content_sha256'] if content_sha256 is None else content_sha256,
            destination=destination, idempotency_key=idempotency_key)

    def authorize(self, binding: ReleaseBinding) -> bool:
        try:
            # Reconstruct to reject even malformed/forged ReleaseBinding instances.
            if not isinstance(binding, ReleaseBinding) or ReleaseBinding(**binding.to_dict()) != binding:
                return False
            if binding.principal != self.state.principal or binding.epoch != self.state.current_epoch():
                return False
            meta = self._meta(binding.snapshot_id)
            now = datetime.fromtimestamp(self.clock(), timezone.utc)
            created, expires = (datetime.fromisoformat(meta[key]) for key in ('created_at', 'expires_at'))
            if (created.tzinfo is None or expires.tzinfo is None
                    or now < created or now >= min(expires, created + SNAPSHOT_TTL)):
                return False
            if self.state.revocation(binding.snapshot_id, binding.material_ref) is not False:
                return False
            if _canonical(binding.material_ref) != _canonical(snapshot_material(meta)):
                return False
            if binding.operation == 'download' and binding.content_sha256 != meta['content_sha256']:
                return False
            if binding.operation not in ('download', 'export', 'publish', 'deliver'):
                return False
            if binding.operation in ('publish', 'deliver') and (
                    binding.destination not in self.channels.values() or not _text(binding.idempotency_key)):
                return False
            # Re-read after metadata/revocation checks: no cached epoch or grants.
            with _locked(self.state.root) as dfd:
                row = self.state._read(dfd)
                return (row['epoch'] == binding.epoch
                        and binding.snapshot_id not in row['revocations'])
        except Exception:
            return False


def _intent(binding):
    if not isinstance(binding, ReleaseBinding):
        raise ValueError('release_binding_required')
    value = binding.to_dict()
    ReleaseBinding(**value)
    value.pop('epoch')
    return hashlib.sha256(_canonical(value).encode('utf-8')).hexdigest() + '.json'


class ShareReceiptJournal:
    """Canonical external-intent receipts; epoch changes never hide an effect."""

    def __init__(self, root: pathlib.Path):
        self.root = pathlib.Path(root)
        with _directory(self.root, create=True, private=True):
            pass

    def _lookup(self, dfd, binding):
        try:
            row = _read_json(dfd, _intent(binding))
        except FileNotFoundError:
            return dict(status='absent', binding=binding.to_dict())
        if not isinstance(row, dict) or row.get('status') not in ('pending', 'unknown', 'failed', 'confirmed'):
            raise ValueError('receipt_record_invalid')
        recorded = ReleaseBinding(**row['binding'])
        if _intent(recorded) != _intent(binding):
            raise ValueError('receipt_intent_mismatch')
        if row['status'] == 'confirmed' and not _text(row.get('receipt_id')):
            raise ValueError('receipt_id_required')
        return row

    def lookup(self, binding: ReleaseBinding) -> dict:
        with _locked(self.root) as dfd:
            return self._lookup(dfd, binding)

    def begin(self, binding: ReleaseBinding) -> None:
        with _locked(self.root) as dfd:
            _atomic_json(dfd, _intent(binding), dict(status='pending', binding=binding.to_dict()), absent=True)

    def attach_outbox(self, binding: ReleaseBinding, message_id: str, digest: str) -> None:
        if str(uuid.UUID(message_id)) != message_id or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('outbox_identity_invalid')
        with _locked(self.root) as dfd:
            row = self._lookup(dfd, binding)
            if row['status'] not in ('pending', 'unknown') or row['binding'] != binding.to_dict():
                raise ValueError('outbox_intent_not_pending')
            items = row.setdefault('outbox', [])
            if any(item['id'] == message_id for item in items):
                raise ValueError('outbox_already_attached')
            items.append(dict(id=message_id, sha256=digest))
            _atomic_json(dfd, _intent(binding), row)

    def seal_outbox(self, binding: ReleaseBinding, message_id: str) -> None:
        """All parts of this logical dispatch have been durably enqueued."""
        with _locked(self.root) as dfd:
            row = self._lookup(dfd, binding)
            if (row['status'] not in ('pending', 'unknown')
                    or not row.get('outbox') or row['outbox'][-1]['id'] != message_id):
                raise ValueError('outbox_dispatch_incomplete')
            row['outbox_complete'] = True
            _atomic_json(dfd, _intent(binding), row)

    def confirm(self, binding: ReleaseBinding, receipt_id: str, **transport) -> None:
        if not _text(receipt_id):
            raise ValueError('receipt_id_required')
        if {'status', 'binding', 'receipt_id'} & transport.keys():
            raise ValueError('reserved_receipt_field')
        with _locked(self.root) as dfd:
            row = self._lookup(dfd, binding)
            if row['status'] == 'confirmed':
                if row['receipt_id'] != receipt_id:
                    raise ValueError('receipt_already_confirmed')
                return
            _atomic_json(dfd, _intent(binding), dict(transport, status='confirmed',
                binding=row['binding'], receipt_id=receipt_id), absent=row['status'] == 'absent')

    def mark_unknown(self, binding: ReleaseBinding, *, reason: str) -> None:
        if not _text(reason):
            raise ValueError('unknown_reason_required')
        with _locked(self.root) as dfd:
            row = self._lookup(dfd, binding)
            if row['status'] != 'confirmed':
                _atomic_json(dfd, _intent(binding), dict(row, status='unknown', reason=reason),
                             absent=row['status'] == 'absent')


def make_download_context(store: SnapshotStore, authority: ShareReleaseAuthority) \
        -> Callable[[http.server.BaseHTTPRequestHandler], tuple[ReleaseBinding, ShareReleaseAuthority]]:
    if store is not authority.store:
        raise ValueError('download_authority_store_mismatch')

    def context(handler):
        # Only the controlled HTTP branch sets this after verifying exp/sig.
        # Neither the URL query nor its signature is a release grant.
        snapshot_id = _snapshot_id(handler.snapshot_id)
        exp = str(handler.snapshot_exp)
        with _locked(authority.state.root) as dfd:
            row = authority.state._read(dfd)
            if row['locator_epochs'].get(snapshot_id, {}).get(exp) != row['epoch']:
                raise PermissionError('locator_not_issued_in_current_epoch')
            epoch = row['epoch']
        return authority._binding(authority._meta(snapshot_id), epoch, operation='download'), authority

    return context
