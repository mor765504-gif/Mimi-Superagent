"""Invocation-private B05 egress port. Not a Core grant issuer or provider client.

Only an authenticated host supplies all four callables. In particular a
material read ticket never authorizes model/provider dispatch. The durable
attempt store atomically reserves a single dispatch *before* external I/O.
An uncertain attempt is reconciled read-only, never dispatched a second time.
"""
import os
import re
import secrets
import threading
import time


class EgressDenied(PermissionError):
    pass


_FIELDS = frozenset(('principal', 'task', 'source_ref', 'material_sha256',
                     'operation', 'attempt_id', 'store_epoch'))
_OPERATIONS = frozenset(('asr', 'ocr'))


def _claims(value):
    if type(value) is not dict or set(value) != _FIELDS:
        raise EgressDenied('egress_claims_invalid')
    for field in _FIELDS - {'material_sha256'}:
        val = value[field]
        if type(val) is not str or not 0 < len(val) <= 256 or any(ord(c) < 33 or ord(c) == 127 for c in val):
            raise EgressDenied('egress_claims_invalid')
    if (not re.fullmatch('[a-f0-9]{64}', value['material_sha256'])
            or value['operation'] not in _OPERATIONS):
        raise EgressDenied('egress_claims_invalid')
    return dict(value)


class EgressAuthority:
    """Fail-closed port for an in-process host with independently trusted callbacks.

    issue_verifier(request) returns exact authenticated claims, or refuses.
    current_verifier(claims) checks *current* subject/material/operation/epoch.
    reserve_dispatch(claims) atomically makes the durable attempt non-replayable
    before any provider effect, returning True only on PREPARED -> UNKNOWN.
    attempt_state(claims) returns the exact durable state (PREPARED, UNKNOWN,
    COMPLETED, ...); a mismatched identity must return a refusal/None.
    The host must never wire any of these callbacks to model-supplied flags.
    """
    def __init__(self, *, issue_verifier, current_verifier, reserve_dispatch,
                 attempt_state, clock=time.monotonic, ticket_lifetime=600):
        if (not all(callable(fn) for fn in (issue_verifier, current_verifier,
                                           reserve_dispatch, attempt_state, clock))
                or type(ticket_lifetime) is not int or not 1 <= ticket_lifetime <= 3600):
            raise ValueError('trusted_egress_host_required')
        self._issue = issue_verifier
        self._current = current_verifier
        self._reserve = reserve_dispatch
        self._state = attempt_state
        self._clock = clock
        self._lifetime = ticket_lifetime
        self._pid = os.getpid()
        self._tickets = {}
        self._lock = threading.RLock()

    def _process(self):
        if os.getpid() != self._pid:
            raise EgressDenied('egress_process_changed')

    def _current_claim(self, claims):
        try:
            return self._current(dict(claims)) is True
        except Exception:
            return False

    def issue(self, request):
        self._process()
        try:
            claims = _claims(self._issue(request))
        except EgressDenied:
            raise
        except Exception:
            raise EgressDenied('egress_issue_unavailable') from None
        if not self._current_claim(claims):
            raise EgressDenied('egress_current_authority_required')
        with self._lock:
            self._process()
            ticket = secrets.token_hex(24)
            self._tickets[ticket] = (claims, self._clock() + self._lifetime, False)
            return ticket

    def require(self, ticket, *, claims, stage):
        """Return an effect-mode, not authority to choose another operation.

        dispatch: one atomic, durable PREPARED->UNKNOWN reservation.
        resume: reconciliation/poll only, no dispatch permission.
        release: only a durable COMPLETED attempt and current authorization.
        """
        self._process()
        if type(ticket) is not str or type(stage) is not str:
            raise EgressDenied('egress_ticket_invalid')
        expected = _claims(claims)
        with self._lock:
            self._process()
            row = self._tickets.get(ticket)
            if row is None:
                raise EgressDenied('egress_ticket_invalid')
            bound, expiry, dispatched = row
            if bound != expected or self._clock() >= expiry:
                raise EgressDenied('egress_binding_or_expiry_invalid')
            if not self._current_claim(bound):
                raise EgressDenied('egress_current_authority_required')
            try:
                status = self._state(dict(bound))
            except Exception:
                raise EgressDenied('egress_attempt_state_unavailable') from None
            if stage == 'dispatch':
                if dispatched or status != 'PREPARED':
                    raise EgressDenied('egress_dispatch_not_replayable')
                # On an indeterminate reservation failure, prohibit local replay.
                self._tickets[ticket] = (bound, expiry, True)
                try:
                    reserved = self._reserve(dict(bound))
                except Exception:
                    raise EgressDenied('egress_dispatch_reservation_unknown') from None
                if reserved is not True:
                    raise EgressDenied('egress_dispatch_reservation_unknown')
                # Recheck after atomic reservation, immediately before allowing
                # one provider send. A revoked attempt stays UNKNOWN, not replayable.
                if not self._current_claim(bound):
                    raise EgressDenied('egress_current_authority_required')
                return 'dispatch_once'
            if stage == 'resume':
                if status in ('UNKNOWN', 'PENDING', 'COMPLETED'):
                    return 'reconcile_only'
                raise EgressDenied('egress_resume_not_reconcilable')
            if stage == 'release':
                if status == 'COMPLETED':
                    return 'release_bound_result'
                raise EgressDenied('egress_result_not_confirmed')
            raise EgressDenied('egress_stage_invalid')

    def revoke(self, ticket):
        self._process()
        with self._lock:
            self._tickets.pop(ticket, None)
