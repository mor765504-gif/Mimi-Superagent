"""Trusted host facts only. U07 can install the verifier; browser claims never bind identity."""
from server.shared.transport import ApiError


def anonymous():
    return {'authenticated': False, 'principal': None, 'profile': None,
            'allowed_sessions': [], 'allowed_seats': []}


def normalize(facts):
    if facts is None:
        return anonymous()
    if not isinstance(facts, dict):
        raise ApiError(503, 'AUTH_UNAVAILABLE', 'Identity provider returned invalid facts')
    authenticated = facts.get('authenticated') is True
    principal = facts.get('principal')
    if authenticated and not principal:
        raise ApiError(503, 'AUTH_UNAVAILABLE', 'Verified principal is missing')
    if not authenticated:
        return anonymous()
    return {'authenticated': True, 'principal': principal, 'profile': facts.get('profile'),
            'allowed_sessions': list(facts.get('allowed_sessions') or []),
            'allowed_seats': list(facts.get('allowed_seats') or [])}
