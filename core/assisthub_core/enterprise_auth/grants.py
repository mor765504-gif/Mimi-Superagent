"""Types for an isolated, host-supplied current authority snapshot.

The authority implementation is trusted to authenticate the caller and return a
fresh, coherent snapshot on every check. These types do not authenticate data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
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
