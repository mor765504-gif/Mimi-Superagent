"""Mount-v1 routes; lab has no UI domain database or network sender."""
from server.shared.transport import ApiError


def register(app):
    def invoke(request, operation, *args):
        service = app.services.get('gu_actions')
        if service is None:
            raise ApiError(503, 'BACKEND_UNAVAILABLE', 'Core U14 action service is not configured')
        try:
            return getattr(service, operation)(*args, identity=request.auth)
        except ValueError as error:
            raise ApiError(getattr(error, 'status', 400), getattr(error, 'code', 'INVALID_ACTION'), str(error)) from error

    @app.route('POST', '/api/features/gu_actions/turns')
    def turn(request):
        return invoke(request, 'submit', request.json)

    @app.route('POST', '/api/features/gu_actions/status')
    def status(request):
        return invoke(request, 'status', request.json)

    @app.route('GET', '/api/features/gu_actions/plain')
    def plain(request):
        sid = (request.query.get('session_id') or [None])[0]
        mid = (request.query.get('message_id') or [None])[0]
        if not sid or not mid:
            raise ApiError(400, 'INVALID_ACTION', 'session_id and message_id required')
        return invoke(request, 'plain', sid, mid)
