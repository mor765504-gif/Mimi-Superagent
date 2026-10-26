"""mount-v1 browser boundary; all domain bindings remain in Core."""
from __future__ import annotations


def register(app):
    # I0 injects a verifier of its host session, never a browser header parser.
    verifier = app.services.get('connections_auth')
    if verifier is not None:
        app.set_auth_provider(verifier)

    def call(request, method):
        from server.shared.transport import ApiError
        identity = request.auth
        if (not identity or identity.get('authenticated') is not True
                or not identity.get('principal') or not identity.get('profile')):
            raise ApiError(401, 'AUTHENTICATION_REQUIRED', '请先通过宿主身份认证')
        service = app.services.get('connections')
        if service is None:
            raise ApiError(503, 'CONNECTIONS_UNAVAILABLE', '连接服务尚未挂载')
        try:
            if method == 'list':
                return service.list(identity)
            result = service.action(identity, request.json)
            # Domain failures retain the actual readback, not a generic success.
            if result['status'] != 'PASS':
                raise ApiError(409, result['reason'], result['reason'], result)
            return result
        except Exception as exc:
            if isinstance(exc, ApiError):
                raise
            code = getattr(exc, 'code', None)
            status = getattr(exc, 'status', None)
            if isinstance(code, str) and type(status) is int:
                raise ApiError(status, code, code, getattr(exc, 'details', None)) from None
            raise ApiError(503, 'CONNECTIONS_UPSTREAM_FAILED', '连接来源暂不可用') from None

    @app.route('GET', '/api/features/connections/sources')
    def sources(request):
        return call(request, 'list')

    @app.route('POST', '/api/features/connections/action')
    def action(request):
        return call(request, 'action')
