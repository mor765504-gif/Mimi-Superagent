"""Mount-v1 routes; all state and effects go through the host's U17 port."""
from server.shared.workshop_control import WorkshopError


def register(app):
    from server.shared.transport import ApiError

    @app.route('GET', '/api/features/workshop_hold_stop/binding')
    def binding(request):
        profiles = app.services.get('mimi_profiles')
        if profiles is None:
            raise ApiError(503, 'WORKSHOP_BINDING_UNAVAILABLE', 'Trusted profile host is not configured')
        profiles.scope(request.auth)
        setup = app.services.get('workshop_setup')
        if not isinstance(setup, dict):
            raise ApiError(503, 'WORKSHOP_BINDING_UNAVAILABLE', 'Trusted workshop setup is not configured')
        return {'configured': setup.get('configured') is True,
                'repo_id': setup.get('repo_id') if setup.get('configured') is True else None,
                'reason': setup.get('reason')}

    @app.route('GET', '/api/features/workshop_hold_stop/request-status')
    def request_status(request):
        if set(request.query) != {'operation','task_id','request_key'} or any(len(v)!=1 or not v[0] for v in request.query.values()):
            raise ApiError(400,'INVALID_REQUEST','Operation, task and request key required')
        profiles=app.services.get('mimi_profiles')
        if profiles is None: raise ApiError(503,'WORKSHOP_BINDING_UNAVAILABLE','Trusted profile host is not configured')
        profiles.scope(request.auth)
        setup=app.services.get('workshop_setup') or {}
        if setup.get('configured') is not True or not setup.get('repo_id'):
            raise ApiError(503,'WORKSHOP_BINDING_UNAVAILABLE','Trusted workspace is not configured')
        return call(request,'workshop_request_status',{'repo_id':setup['repo_id'],**{k:v[0] for k,v in request.query.items()}})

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
