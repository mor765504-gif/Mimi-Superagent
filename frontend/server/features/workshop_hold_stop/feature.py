"""Mount-v1 routes; all state and effects go through the host's U17 port."""
from server.shared.workshop_control import WorkshopError


def register(app):
    from server.shared.transport import ApiError

    def call(request, operation, payload):
        port = app.services.get('workshop_control')
        if port is None:
            raise ApiError(503, 'WORKSHOP_UNAVAILABLE', '可信工坊控制宿主尚未连接')
        try:
            return port.call(operation, payload, request.auth)
        except WorkshopError as error:
            raise ApiError(error.status, error.code, str(error), error.details) from error

    @app.route('GET', '/api/features/workshop_hold_stop/snapshot')
    def snapshot(request):
        return call(request, 'snapshot', {'repo_id': (request.query.get('repo_id') or [''])[0]})

    @app.route('GET', '/api/features/workshop_hold_stop/events')
    def events(request):
        try:
            payload = {key: (request.query.get(key) or [default])[0] for key, default in
                       [('repo_id', ''), ('after_seq', '0'), ('limit', '100')]}
            payload['after_seq'], payload['limit'] = int(payload['after_seq']), int(payload['limit'])
        except ValueError as error:
            raise ApiError(400, 'INVALID_QUERY', '事件序号与上限需要整数') from error
        return call(request, 'events', payload)

    # Explicit feature-owned browser routes, registered here rather than claimed
    # to be existing upstream HTTP endpoints.
    for operation in ('hold', 'resume', 'stop', 'inspect', 'release'):
        def handler(request, operation=operation):
            return call(request, operation, request.json)
        app.route('POST', '/api/features/workshop_hold_stop/' + operation)(handler)
