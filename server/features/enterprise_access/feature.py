"""Read-only enterprise context from an explicitly configured trusted host service.

The host authenticates and fences the session and performs current policy checks.
This adapter neither authenticates users nor creates an authority store.
"""
from copy import deepcopy

from server.shared.transport import ApiError

BASE = '/api/features/enterprise_access/context'
_STATES = frozenset(('available', 'unconfigured', 'paused', 'retired', 'failed'))
_CAPABILITIES = frozenset(('finance', 'meetings', 'browser'))
_OPERATIONS = frozenset(('list_materials', 'get_revision', 'revise', 'revise_cell', 'answer', 'export',
                         'load_transcript', 'save_transcript', 'get_minutes', 'confirm_action',
                         'receipt', 'receipt_by_key'))


class HostAccess:
    """Use the host's existing authenticated selector bridge to the Core operation."""
    def __init__(self, host_call, selector_for_auth):
        self.host_call = host_call
        self.selector_for_auth = selector_for_auth

    def read_context(self, auth):
        selector = self.selector_for_auth(auth)
        if not _text(selector):
            raise ApiError(503, 'ACCESS_SESSION_UNAVAILABLE', 'Trusted session binding unavailable')
        return self.host_call('enterprise_access', {
            'selector': selector, 'operation': 'read_context', 'args': {}})


def _text(value):
    return type(value) is str and bool(value) and value == value.strip()


def _project(result, auth):
    if not isinstance(result, dict) or result.get('version') != 'enterprise-context/1':
        raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise context')
    identities = ('session_id', 'customer_id', 'principal_id')
    caps = result.get('capabilities')
    if (not all(_text(result.get(key)) for key in identities)
            or result['principal_id'] != auth['principal']
            or not isinstance(caps, dict) or set(caps) != _CAPABILITIES
            or not all(type(value) is str and value in _STATES for value in caps.values())):
        raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise context')
    projected = {'version': 'enterprise-context/1',
            **{key: result[key] for key in identities},
            'capabilities': {key: caps[key] for key in ('finance', 'meetings', 'browser')}}
    if 'operations' in result:
        operations = result['operations']
        if (not isinstance(operations, dict) or not set(operations) <= _OPERATIONS
                or not all(type(state) is str and state in _STATES for state in operations.values())):
            raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise context')
        projected['operations'] = dict(operations)
    # Other metadata has no frozen safe schema; do not forward nested secrets.
    return projected


def register(app):
    @app.route('GET', BASE)
    def context(request):
        auth = request.auth
        if not auth.get('authenticated') or not _text(auth.get('principal')) or not _text(auth.get('profile')):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        if request.query or request.json is not None or request.body:
            raise ApiError(400, 'INVALID_ACCESS_REQUEST', 'Context request takes no parameters')
        service = app.services.get('enterprise_access')
        read = getattr(service, 'read_context', None)
        if not callable(read):
            read = getattr(service, 'call', None)
        if not callable(read) and callable(service):
            read = service
        if not callable(read):
            raise ApiError(503, 'ACCESS_UNAVAILABLE', 'Enterprise context service is not configured')
        try:
            result = read(deepcopy(auth))
        except ApiError as error:
            if error.status == 403:
                raise ApiError(403, 'ACCESS_DENIED', 'Enterprise context access denied') from None
            raise ApiError(503, 'ACCESS_UNAVAILABLE', 'Enterprise context service is unavailable') from None
        except PermissionError:
            raise ApiError(403, 'ACCESS_DENIED', 'Enterprise context access denied') from None
        except Exception as error:
            if (getattr(error, 'code', None) == 'SERVICE_REJECTED'
                    or error.__class__.__name__ == 'ServiceRejected'):
                raise ApiError(403, 'ACCESS_DENIED', 'Enterprise context access denied') from None
            raise ApiError(503, 'ACCESS_UNAVAILABLE', 'Enterprise context service is unavailable') from None
        return _project(result, auth)
