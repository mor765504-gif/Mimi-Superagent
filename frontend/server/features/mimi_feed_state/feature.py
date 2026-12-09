"""Thin mount-v1 adapter. All domain writes belong to the injected Core Store."""
from server.shared.transport import ApiError

BASE = '/api/features/mimi_feed_state'


def register(app):
    service = app.services.get('mimi_feed_state')
    if service is None and app.services.get('core_store') is not None and app.services.get('mimi_feed_source') is not None:
        from assisthub_core.feed_state import FeedStateService
        service = FeedStateService(app.services['core_store'], app.services['mimi_feed_source'])

    def invoke(request, operation):
        auth = request.auth
        if not auth.get('authenticated') or not isinstance(auth.get('principal'), str) or not auth['principal'].strip():
            raise ApiError(401, 'AUTH_REQUIRED', '需要可信宿主身份')
        if service is None:
            raise ApiError(503, 'FEED_STATE_UNAVAILABLE', 'Core Feed 状态服务尚未配置')
        if not isinstance(request.json, dict):
            raise ApiError(400, 'INVALID_FEED_STATE_REQUEST', '需要 JSON 对象')
        # This port is implemented by FeedStateService above, not an invented
        # HTTP endpoint or an in-lab persistence substitute.
        try:
            result = service.call(operation, request.json, auth)
        except PermissionError as exc:
            raise ApiError(403, 'CONTENT_FORBIDDEN', str(exc)) from exc
        except ValueError as exc:
            code = str(exc)
            status = 404 if code == 'content_unavailable' else 409 if code == 'request_key_conflict' else 400
            raise ApiError(status, code.upper(), code) from exc
        if result.get('reason') == 'version_conflict':
            return 409, {'error': {'code': 'FEED_STATE_CONFLICT', 'message': '状态已变化，请回读后重试', 'details': result}}
        return result

    @app.route('POST', BASE + '/get')
    def get(request):
        return invoke(request, 'get_feed_states')

    @app.route('POST', BASE + '/read')
    def read(request):
        return invoke(request, 'mark_feed_read')

    @app.route('POST', BASE + '/rating')
    def rating(request):
        return invoke(request, 'set_feed_rating')
