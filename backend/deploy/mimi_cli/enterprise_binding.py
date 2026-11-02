"""Host-bound projection using injected current identity and C-A policy ports.

This sequential projection is not an atomic authorization/effect boundary.
The host must authenticate and fence the session and effect in production.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class HostBinding:
    customer: str
    principal: str
    session: str
    generation: int


class HostPort(Protocol):
    def current(self) -> HostBinding | None: ...


class PolicyPort(Protocol):
    def authorize(self, request: dict) -> dict: ...


def _text(value):
    return type(value) is str and bool(value) and value == value.strip()


def _valid(binding):
    return (type(binding) is HostBinding and
            all(_text(x) for x in (binding.customer, binding.principal, binding.session)) and
            type(binding.generation) is int and binding.generation > 0)


class EnterpriseBinding:
    def __init__(self, host: HostPort, policy: PolicyPort, matches_allow):
        self._host, self._policy, self._matches_allow = host, policy, matches_allow

    def project(self, session: str, generation: int, object_kind: str, object_id: str, action: str) -> bool:
        """Check a session reference against current host identity and policy.

        The caller can select an object and action, never customer or principal.
        Both host reads and the policy response must agree; no allow is cached.
        """
        try:
            if (not all(_text(x) for x in (session, object_kind, object_id, action)) or
                    type(generation) is not int or generation < 1):
                return False
            current = self._host.current()
            if not _valid(current) or (session, generation) != (current.session, current.generation):
                return False
            request = {'version': 'c-a/1.0', 'customer': {'id': current.customer},
                       'principal': {'id': current.principal},
                       'object': {'kind': object_kind, 'id': object_id}, 'action': action}
            # A policy adapter must not be able to mutate the comparison request.
            from copy import deepcopy
            response = self._policy.authorize(deepcopy(request))
            return (self._matches_allow(request, response) is True and
                    self._host.current() == current)
        except Exception:
            return False


@dataclass(frozen=True)
class TrustedProjection:
    """One coherent host read: session binding, server role, policy authority.

    The source must authenticate the session and resolve its customer domain;
    this value does not itself authenticate those claims.
    """
    binding: HostBinding
    role: str
    authority: object


class _SnapshotAuthority:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    def current(self):
        return self.snapshot


class CurrentPolicyProjection:
    """Injectable final-request check over the canonical T01-P Policy.

    ``source.current()`` must return a fresh coherent TrustedProjection or
    None. ``expected_binding`` comes from the authenticated host request,
    ``policy_factory`` is Policy, and ``clock`` returns an aware datetime.
    The caller supplies only the object and action. No decision is cached.
    The host still owns fencing the check with any subsequent effect.
    """
    def __init__(self, source, expected_binding, policy_factory, clock):
        self._source, self._expected = source, expected_binding
        self._policy_factory, self._clock = policy_factory, clock

    def __call__(self, object_kind: str, object_id: str, action: str) -> bool:
        try:
            current = self._source.current()
            if (type(current) is not TrustedProjection or not _valid(current.binding)
                    or not _valid(self._expected) or current.binding != self._expected
                    or not _text(current.role)
                    or getattr(current.authority, 'principal', None) != current.binding.principal):
                return False
            decision = self._policy_factory(_SnapshotAuthority(current.authority)).authorize(
                domain=current.binding.customer, role=current.role,
                object_kind=object_kind, object_id=object_id, action=action, now=self._clock())
            return decision.allowed is True and self._source.current() == current
        except Exception:
            return False
