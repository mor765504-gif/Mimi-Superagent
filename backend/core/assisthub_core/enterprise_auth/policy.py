"""Exact, default-deny enterprise authorization; no persistence or effects."""
from dataclasses import dataclass
from datetime import datetime, timezone
from .grants import AuthorityPort, AuthoritySnapshot, Grant


def _identity(value):
    return type(value) is str and bool(value) and value == value.strip()


def _time(value):
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


class Policy:
    def __init__(self, authority: AuthorityPort):
        self._authority = authority

    def authorize(self, *, domain: str, role: str, object_kind: str, object_id: str, action: str,
                  now: datetime) -> Decision:
        # No request parameter can assert a principal or a grant.
        try:
            if not all(_identity(x) for x in (domain, role, object_kind, object_id, action)) or not _time(now):
                return Decision(False, 'invalid_request')
        except Exception:
            return Decision(False, 'invalid_request')
        try:
            snapshot = self._authority.current()
            if not isinstance(snapshot, AuthoritySnapshot):
                return Decision(False, 'authority_unavailable')
            if not _identity(snapshot.principal) or snapshot.active is not True or type(snapshot.grants) is not tuple:
                return Decision(False, 'authority_unavailable')
            # A malformed snapshot is unknown, even if another grant matches.
            for grant in snapshot.grants:
                if (not isinstance(grant, Grant) or
                    not all(_identity(x) for x in (grant.domain, grant.principal, grant.role, grant.object_kind, grant.object_id, grant.action)) or
                    type(grant.revoked) is not bool or not _time(grant.expires_at)):
                    return Decision(False, 'authority_unavailable')
            matching = [g for g in snapshot.grants if
                        (g.domain, g.principal, g.role, g.object_kind, g.object_id, g.action) ==
                        (domain, snapshot.principal, role, object_kind, object_id, action)]
            if any(g.revoked for g in matching):
                return Decision(False, 'no_current_grant')
            if any(now.astimezone(timezone.utc) < g.expires_at.astimezone(timezone.utc) for g in matching):
                return Decision(True, 'allowed')
            return Decision(False, 'no_current_grant')
        except Exception:
            return Decision(False, 'authority_unavailable')
