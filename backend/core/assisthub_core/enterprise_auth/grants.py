"""Types for an isolated, host-supplied current authority snapshot.

The authority implementation is trusted to authenticate the caller and return a
fresh, coherent snapshot on every check. These types do not authenticate data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
from threading import RLock
from typing import Protocol


@dataclass(frozen=True)
class Grant:
    domain: str
    principal: str
    role: str
    object_kind: str
    object_id: str
    action: str
    expires_at: datetime
    revoked: bool


@dataclass(frozen=True)
class AuthoritySnapshot:
    principal: str
    active: bool
    grants: tuple[Grant, ...]


class AuthorityPort(Protocol):
    def current(self) -> AuthoritySnapshot | None:
        """Return current authenticated authority; None means unknown."""
        ...


def _validated_snapshot(snapshot):
    """Validate host data without changing the policy's matching rules."""
    if snapshot is None:
        return None

    def identity(value):
        return type(value) is str and bool(value) and value == value.strip()
    if (type(snapshot) is not AuthoritySnapshot or not identity(snapshot.principal)
            or type(snapshot.active) is not bool or type(snapshot.grants) is not tuple):
        raise ValueError('invalid_authority_snapshot')
    for grant in snapshot.grants:
        try:
            valid = (type(grant) is Grant and all(identity(value) for value in (
                grant.domain, grant.principal, grant.role, grant.object_kind,
                grant.object_id, grant.action)) and type(grant.revoked) is bool
                and isinstance(grant.expires_at, datetime)
                and grant.expires_at.tzinfo is not None
                and grant.expires_at.utcoffset() is not None)
        except Exception:
            valid = False
        if not valid:
            raise ValueError('invalid_authority_grant')
    return snapshot


class FencedAuthorityPort:
    """Trusted-host, process-local authority guarded by the effect lock domain.

    The host must pass the same NotificationFence used by the effect consumer,
    based on the canonical Store DB path. OS locking coordinates updates with
    effects, but this object does not replicate snapshots between processes.
    """
    def __init__(self, snapshot, fence):
        try:
            path = os.fspath(fence.path)
            valid_fence = (isinstance(path, (str, bytes)) and bool(path)
                           and callable(fence.acquire) and callable(fence.mutation))
            if valid_fence:
                mutation = fence.mutation()
                valid_fence = (callable(getattr(mutation, '__enter__', None))
                               and callable(getattr(mutation, '__exit__', None)))
        except Exception:
            valid_fence = False
        if not valid_fence:
            raise ValueError('invalid_effect_fence')
        self._snapshot = _validated_snapshot(snapshot)
        self._fence = fence
        self._lock = RLock()
        self._listeners = set()

    def add_listener(self, callback):
        if not callable(callback):
            raise ValueError('invalid_authority_listener')
        with self._lock:
            self._listeners.add(callback)

    def remove_listener(self, callback):
        with self._lock:
            self._listeners.discard(callback)

    @property
    def effect_fence(self):
        return self._fence

    def current(self):
        with self._lock:
            snapshot = self._snapshot
            if snapshot is None:
                return None
            return AuthoritySnapshot(snapshot.principal, snapshot.active, snapshot.grants)

    def replace(self, snapshot):
        """Replace current host authority while holding the effect fence."""
        snapshot = _validated_snapshot(snapshot)
        with self._fence.mutation():
            with self._lock:
                self._snapshot = snapshot
                listeners = tuple(self._listeners)
            for callback in listeners:
                callback()
