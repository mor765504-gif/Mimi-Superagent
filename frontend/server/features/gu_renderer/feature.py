"""Thin authenticated host adapter. Core remains the UI-state persistence authority."""
from server.shared.transport import ApiError


def register(app):
    def invoke(request, operation, *args):
        service = app.services.get('gu_renderer')
        if service is None:
            raise ApiError(503, 'BACKEND_UNAVAILABLE', 'Core U13 block repository is not configured')
        try:
            return getattr(service, operation)(*args, identity=request.auth)
        except ValueError as error:
            raise ApiError(getattr(error, 'status', 400), getattr(error, 'code', 'INVALID_UI_STATE'), str(error)) from error

    @app.route('GET', '/api/features/gu_renderer/blocks')
    def blocks(request):
        sid = (request.query.get('session_id') or [None])[0]
        mid = (request.query.get('message_id') or [None])[0]
        if not sid:
            raise ApiError(400, 'SESSION_REQUIRED', 'session_id required')
        result = ({'record': invoke(request, 'get', sid, mid)} if mid
                  else {'records': invoke(request, 'history', sid)})
        capability = app.services.get('genui_control_capabilities', {})
        result['capabilities'] = {'absoluteChecklist': capability.get('absoluteChecklist') is True}
        return result

    @app.route('PUT', '/api/features/gu_renderer/state')
    def state(request):
        body = request.json
        if not isinstance(body, dict):
            raise ApiError(400, 'INVALID_UI_STATE', 'Expected a control update object')
        if any(k in body for k in ('principal', 'profile', 'status', 'terminal', 'raw_markup', 'record')):
            raise ApiError(400, 'INVALID_UI_STATE', 'Client cannot set identity, raw history or run outcome')
        if not all(k in body for k in ('session_id', 'message_id', 'block_id', 'name', 'value', 'expected_version')):
            raise ApiError(400, 'INVALID_UI_STATE', 'Missing control identity or expected_version')
        return {'record': invoke(request, 'control', body)}
