"""Thin mount-v1 routes; U17 owns all trusted control bindings."""
from server.shared.transport import ApiError

PREFIX = '/api/features/workshop_accept'


def register(app):
    def call(request, operation, payload):
        auth = request.auth
        if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        control = app.services.get('workshop_control')
        repo_id = app.services.get('workshop_accept_repo_id')
        if control is None or not callable(getattr(control, 'call', None)):
            raise ApiError(503, 'WORKSHOP_UNAVAILABLE', 'U17 control host is not bound')
        if not isinstance(repo_id, str) or not repo_id:
            raise ApiError(503, 'WORKSHOP_REPO_UNBOUND', 'Trusted repository is not bound')
        try:
            return control.call('workshop_accept.' + operation, dict(payload, repo_id=repo_id), auth)
        except Exception as error:
            if isinstance(error, ApiError):
                raise
            if hasattr(error, 'status') and hasattr(error, 'code'):
                raise ApiError(error.status, error.code, str(error), getattr(error, 'details', None)) from error
            if isinstance(error, PermissionError):
                raise ApiError(403, 'WORKSHOP_FORBIDDEN', str(error)) from error
            if isinstance(error, (ValueError, TypeError)):
                raise ApiError(400, 'INVALID_REQUEST', str(error)) from error
            if isinstance(error, (OSError, TimeoutError)):
                raise ApiError(503, 'CONTROL_UNAVAILABLE', 'Query the same request; acknowledgement unavailable') from error
            raise

    @app.route('GET', PREFIX + '/current')
    def current(request):
        if set(request.query) - {'task_id', 'attempt_id'}:
            raise ApiError(400, 'INVALID_REQUEST', 'Unexpected query fields')
        if len(request.query.get('task_id', [])) != 1 or not request.query['task_id'][0]:
            raise ApiError(400, 'TASK_REQUIRED', 'Native task_id required')
        payload = {'task_id': request.query['task_id'][0]}
        if 'attempt_id' in request.query:
            if len(request.query['attempt_id']) != 1 or not request.query['attempt_id'][0]:
                raise ApiError(400, 'INVALID_REQUEST', 'Single attempt_id required')
            payload['attempt_id'] = request.query['attempt_id'][0]
        return call(request, 'current', payload)

    @app.route('POST', PREFIX + '/dispatch')
    def dispatch(request):
        allowed = {'task_id', 'attempt_id', 'request_key', 'expected_revision',
                   'base_sha', 'candidate_sha', 'acceptance_refs'}
        if not isinstance(request.json, dict) or set(request.json) != allowed:
            raise ApiError(400, 'INVALID_REQUEST', 'Exact acceptance request fields required')
        return call(request, 'dispatch', request.json)
