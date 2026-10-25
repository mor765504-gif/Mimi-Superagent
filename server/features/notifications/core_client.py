"""Concrete CoreClient host-only IPC adapter; I0 registers the new operation.

Selectors are host-fixed (principal, profile) mappings. Browser-supplied identity
is never serialized into a model-visible tool. No ambient checkout/DB discovery.
"""
from server.shared.transport import ApiError


class CoreNotifications:
    def __init__(self, client, selectors):
        self.client, self.selectors = client, selectors

    def _call(self, identity, operation, payload=None):
        if identity.get('authenticated') is not True:
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        selector = self.selectors.get((identity.get('principal'), identity.get('profile')))
        if not selector:
            raise ApiError(403, 'NOTIFICATION_SCOPE_UNAVAILABLE', 'No host notification scope')
        result = self.client.call('ui26_notifications', dict(selector=selector, operation=operation, payload=payload))
        if isinstance(result, dict) and 'notification_error' in result:
            error = result['notification_error']
            raise ApiError(error['status'], error['code'], error['code'], error.get('details'))
        return result

    def list(self, identity):
        return self._call(identity, 'list')

    def channels(self, identity):
        return self._call(identity, 'channels')

    def submit(self, identity, payload):
        return self._call(identity, 'submit', payload)

    def mark_read(self, identity, notification_id):
        return self._call(identity, 'mark_read', notification_id)
