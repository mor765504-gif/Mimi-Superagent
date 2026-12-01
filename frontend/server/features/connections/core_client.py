"""Concrete existing CoreClient IPC binding. Op registration is an I0 delta.

No fallback database or fake success if that host-only op is not yet registered.
Use the owner-only Core socket, not the model/service-group socket.
"""


class CoreConnections:
    def __init__(self, client, selectors):
        # client is existing assisthub_core.core_protocol.CoreClient(host_socket).
        self.client, self.selectors = client, selectors

    def _call(self, identity, operation, args):
        from server.shared.transport import ApiError
        if identity.get('authenticated') is not True:
            raise ApiError(401, 'AUTHENTICATION_REQUIRED', '宿主身份缺失')
        selector = self.selectors.get((identity.get('principal'), identity.get('profile')))
        if not selector:
            raise ApiError(403, 'SOURCE_SCOPE_UNAVAILABLE', '此身份没有来源绑定')
        response = self.client.call('ui26_connections', {
            'selector': selector, 'operation': operation, 'args': args})
        if isinstance(response, dict) and 'connection_error' in response:
            error = response['connection_error']
            raise ApiError(error['status'], error['code'], error['code'], error.get('details'))
        return response

    def list(self, identity):
        return self._call(identity, 'list', {})

    def action(self, identity, payload):
        # Core's action whitelist checks all fields; no owner is copied from it.
        return self._call(identity, 'action', payload)

    def capability_preferences(self, identity):
        return self._call(identity, 'capability_preferences', {})

    def update_capability_preference(self, identity, payload):
        return self._call(identity, 'update_capability_preference', payload)
