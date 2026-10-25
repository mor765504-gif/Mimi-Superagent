"""U11 thin host routes; all domain state is owned by the injected Core authority."""
from server.shared.transport import ApiError

PREFIX = '/api/features/approval/items'


def register(app):
    def invoke(request, operation):
        auth = request.auth or {}
        if not auth.get('authenticated') or not auth.get('principal') or not auth.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        if request.method == 'GET':
            payload = {}
            for name in ('session_id', 'run_id'):
                values = request.query.get(name, [])
                if len(values) > 1:
                    raise ApiError(400, 'AMBIGUOUS_TARGET', 'Only one '+name+' is allowed')
                if values:
                    payload[name] = values[0]
        else:
            if not isinstance(request.json, dict):
                raise ApiError(400, 'INVALID_BODY', 'Approval request must be a JSON object')
            payload = dict(request.json)
            allowed = {'session_id','run_id','request_id','request_key','expected_version','choice'}
            if set(payload) - allowed:
                raise ApiError(400, 'INVALID_FIELDS', 'Only approval target, choice and retry fields are accepted')
        if request.params.get('approval_id'):
            payload['approval_id'] = request.params['approval_id']
        session_id = payload.get('session_id')
        if not isinstance(session_id, str) or session_id not in auth.get('allowed_sessions', []):
            raise ApiError(403, 'SESSION_FORBIDDEN', 'Session is not granted by the host')
        if operation != 'list' and not isinstance(payload.get('run_id'), str):
            raise ApiError(400, 'RUN_REQUIRED', 'The original run must be bound')
        service = app.services.get('approval')
        if service is None or not callable(getattr(service, 'call', None)):
            raise ApiError(503, 'APPROVAL_UNAVAILABLE', 'Core approval authority is not connected')
        try:
            # Host context is passed separately; no browser principal/profile wins.
            return service.call(operation, payload, auth)
        except ApiError:
            raise
        except Exception as error:
            if hasattr(error, 'status') and hasattr(error, 'code'):
                raise ApiError(error.status, error.code, str(error)) from error
            raise

    @app.route('GET', PREFIX)
    def items(request):
        return invoke(request, 'list')

    @app.route('GET', PREFIX+'/<approval_id>')
    def item(request):
        return invoke(request, 'read')

    @app.route('POST', PREFIX+'/<approval_id>/decision')
    def decision(request):
        return invoke(request, 'decision')

    @app.route('POST', PREFIX+'/<approval_id>/undo')
    def undo(request):
        return invoke(request, 'undo')

    @app.route('POST', PREFIX+'/<approval_id>/stop')
    def stop(request):
        return invoke(request, 'stop')
