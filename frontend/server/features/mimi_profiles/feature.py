"""Explicit optional I0 extension, outside the frozen 26 worklines."""
from server.shared.transport import ApiError
BASE = '/api/features/mimi_profiles'


def register(app):
    host = app.services['mimi_profiles']
    @app.route('GET', BASE + '/bindings')
    def bindings(request):
        return host.bindings(request.auth)
    @app.route('POST', BASE + '/bootstrap')
    def bootstrap(request):
        body = request.json
        if not isinstance(body, dict) or set(body) != {'request_key'} or not isinstance(body.get('request_key'), str) or not body['request_key'] or len(body['request_key']) > 240:
            raise ApiError(400, 'INVALID_BOOTSTRAP', 'Request key required')
        rows = []
        for bot in host.bindings(request.auth)['bindings']:
            try:
                rows.append(host.provision(request.auth, bot, body['request_key'] + ':' + bot, bootstrap=True))
            except ApiError as e:
                rows.append({'bot_id': bot, 'state': 'unavailable', 'error': e.code})
        return {'routes': rows}
    @app.route('POST', BASE + '/<bot_id>/sessions')
    def create(request):
        body = request.json
        if not isinstance(body, dict) or set(body) - {'request_key', 'title'}:
            raise ApiError(400, 'INVALID_SESSION', 'Request key and optional title required')
        return host.create_session(request.auth, {**body, 'bot_id': request.params['bot_id']})
