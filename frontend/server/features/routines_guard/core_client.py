"""Existing CoreClient owner-only IPC transport. Registration belongs to I0.

No local database, owner forwarded from a browser, or success fallback.
"""
from server.shared.transport import ApiError


class CoreRoutines:
    def __init__(self, client, selectors):
        # Explicit principal -> selector mapping, installed by the trusted host.
        self.client, self.selectors = client, dict(selectors)

    def call(self, operation, payload, identity):
        if identity.get('authenticated') is not True or not identity.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        scope = self.selectors.get(identity['principal'])
        if not scope or any(scope.get(field) != identity.get(field) for field in ('profile','allowed_sessions','allowed_seats')):
            raise ApiError(403, 'ROUTINE_FORBIDDEN', 'Current host identity no longer matches its Core scope')
        selector = scope.get('selector')
        if not isinstance(selector,str) or not selector:

            raise ApiError(403, 'ROUTINE_FORBIDDEN', 'No routine scope bound to this host identity')
        try:
            response = self.client.call('ui26_routines', {'selector':selector,'operation':operation,'args':payload})
        except Exception as error:
            if type(error).__name__ in ('CoreUnavailable','CoreError'):
                raise ApiError(503,'CORE_UNAVAILABLE','Core routine host is unavailable') from error
            raise
        if isinstance(response,dict) and 'routine_error' in response:
            error=response['routine_error']
            raise ApiError(error['status'],error['code'],error['message'])
        return response

    def usage(self, identity):
        return self.call('usage',{},identity)
