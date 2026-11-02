"""Mount-v1 browser adapter. Core/notification host owns all domain state."""
from server.shared.transport import ApiError


def register(app):
    def invoke(request, operation, *args):
        auth = request.auth
        if auth.get('authenticated') is not True or not auth.get('principal') or not auth.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', '通知需要可信宿主身份')
        service = app.services.get('notifications')
        if service is None:
            raise ApiError(503, 'NOTIFICATIONS_UNAVAILABLE', '通知后端尚未绑定')
        try:
            return getattr(service, operation)(auth, *args)
        except ValueError as error:
            if hasattr(error, 'code') and hasattr(error, 'status'):
                raise ApiError(error.status, error.code, str(error), getattr(error, 'details', None)) from error
            raise

    @app.route('GET', '/api/features/notifications/items')
    def items(request):
        return invoke(request, 'list')

    @app.route('GET', '/api/features/notifications/channels')
    def channels(request):
        return invoke(request, 'channels')

    @app.route('POST', '/api/features/notifications/send')
    def send(request):
        return invoke(request, 'submit', request.json)

    @app.route('POST', '/api/features/notifications/items/<notification_id>/read')
    def mark_read(request):
        if request.json not in (None, {}):
            raise ApiError(400, 'INVALID_READ', '已读动作不接受身份或投递字段')
        return invoke(request, 'mark_read', request.params['notification_id'])
