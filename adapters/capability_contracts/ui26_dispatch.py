"""Stable UI26 seat selection. Registry names never confer routing or permission."""
from .models import ContractError, resolve_role


class DispatchRejected(ValueError):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.status = code, status


def select_seat(registry, seat_id, expected_version, identity, roles):
    if not identity.get('authenticated') or not identity.get('principal'):
        raise DispatchRejected('AUTH_REQUIRED', 'Trusted host identity required', 401)
    if seat_id not in (identity.get('allowed_seats') or []):
        raise DispatchRejected('SEAT_FORBIDDEN', 'Host has not authorized this seat', 403)
    if expected_version != registry['version']:
        raise DispatchRejected('SEAT_CHANGED', 'Registry changed; reselect the seat')
    matches = [row for row in registry['seats'] if row.get('seat_id', row.get('id')) == seat_id]
    if len(matches) != 1:
        raise DispatchRejected('SEAT_NOT_FOUND', 'Stable seat is missing or ambiguous', 404)
    seat = matches[0]
    if seat.get('status') != 'active':
        raise DispatchRejected('SEAT_UNAVAILABLE', 'Seat is paused or archived')
    # role_id is a host binding to the actual EngineeringRole.role key. A display
    # name or registry model label never selects an executable role/model.
    role_id = seat.get('role_id')
    if not isinstance(role_id, str) or not role_id:
        raise DispatchRejected('ROLE_UNBOUND', 'Seat has no trusted runtime role binding', 503)
    try:
        result = resolve_role(roles, role_id)
    except ContractError as error:
        raise DispatchRejected('ROLE_INVALID', str(error), 503) from error
    if result.status != 'ok':
        raise DispatchRejected('ROLE_UNAVAILABLE', '; '.join(result.gaps), 503)
    return {'seat_id': seat_id, 'role_id': role_id, 'registry_version': registry['version'],
            **{k: result.data[k] for k in ('model_id', 'effort', 'verified_at')}}
