"""Mount-v1 adapter. Domain state is exclusively the injected Core service."""
from server.shared.transport import ApiError


def register(app):
    def invoke(request, write=False):
        auth = request.auth
        if (not isinstance(auth, dict) or auth.get('authenticated') is not True
                or not isinstance(auth.get('principal'), str) or not auth['principal'].strip()):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        service = app.services.get('preferences')
        if service is None:
            raise ApiError(503, 'FEATURE_UNAVAILABLE', 'Core preferences service is not registered')
        try:
            if not write:
                return service.get(auth['principal'], auth.get('profile'))
            body = request.json
            if not isinstance(body, dict) or set(body) != {'changes', 'expected_version', 'request_key'}:
                raise ApiError(400, 'INVALID_INPUT', 'Expected changes, expected_version, request_key only')
            return service.save(auth['principal'], auth.get('profile'), body['changes'],
                                expected_version=body['expected_version'], request_key=body['request_key'])
        except ValueError as exc:
            if not hasattr(exc, 'code'):
                raise
            raise ApiError(exc.status, exc.code, str(exc), exc.details) from exc

    @app.route('GET', '/api/features/preferences')
    def read(request):
        return invoke(request)

    @app.route('PATCH', '/api/features/preferences')
    def update(request):
        return invoke(request, True)
