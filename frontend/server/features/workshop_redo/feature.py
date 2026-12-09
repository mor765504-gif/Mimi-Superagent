"""Browser adapter only. U17 owns the trusted workshop control host binding."""
from server.shared.transport import ApiError

PREFIX = '/api/features/workshop_redo'


def register(app):
    def call(request, operation, payload):
        identity = request.auth
        if not identity.get('authenticated') or not identity.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted workshop identity required')
        control = app.services.get('workshop_control')
        if control is None or not callable(getattr(control, 'call', None)):
            raise ApiError(503, 'WORKSHOP_UNAVAILABLE', 'U17 workshop control is not bound')
        repo_id = app.services.get('workshop_redo_repo_id')
        if not isinstance(repo_id, str) or not repo_id:
            raise ApiError(503, 'WORKSHOP_REPO_UNBOUND', 'Host workshop repository is not configured')
        try:
            return control.call(operation, dict(payload, repo_id=repo_id), identity)
        except ApiError:
            raise
        except Exception as error:
            if hasattr(error, 'status') and hasattr(error, 'code'):
                raise ApiError(error.status, error.code, str(error)) from error
            if isinstance(error, PermissionError):
                raise ApiError(403, 'WORKSHOP_FORBIDDEN', str(error)) from error
            if isinstance(error, (ValueError, TypeError)):
                raise ApiError(400, 'INVALID_REQUEST', str(error)) from error
            if isinstance(error, (ConnectionError, TimeoutError, OSError)):
                raise ApiError(503, 'CONTROL_UNAVAILABLE',
                               'Control acknowledgement unavailable; continue with the same request_key') from error
            raise

    @app.route('GET', PREFIX + '/tasks')
    def tasks(request):
        return call(request, 'workshop_redo.tasks', {})

    @app.route('GET', PREFIX + '/request-status')
    def request_status(request):
        if set(request.query) != {'operation','task_id','request_key'} or any(len(v)!=1 or not v[0] for v in request.query.values()):
            raise ApiError(400,'INVALID_REQUEST','Operation, task and request key required')
        return call(request,'workshop_request_status',{k:v[0] for k,v in request.query.items()})

    def mutation(request, operation):
        if not isinstance(request.json, dict):
            raise ApiError(400, 'INVALID_REQUEST', 'Expected a JSON object')
        payload = request.json
        allowed = {'task_id', 'attempt_id', 'request_key', 'expected_version'}
        if operation.endswith('.redo'):
            allowed |= {'runner_ref', 'task_spec'}
        if set(payload) - allowed:
            raise ApiError(400, 'INVALID_REQUEST', 'Unexpected control fields')
        if not isinstance(payload.get('task_id'), str) or not payload['task_id']:
            raise ApiError(400, 'TASK_REQUIRED', 'A native task_id is required')
        if not isinstance(payload.get('request_key'), str) or not payload['request_key']:
            raise ApiError(400, 'REQUEST_KEY_REQUIRED', 'A stable request_key is required')
        return call(request, operation, payload)

    @app.route('POST', PREFIX + '/redo')
    def redo(request):
        return mutation(request, 'workshop_redo.redo')

    @app.route('POST', PREFIX + '/collect')
    def collect(request):
        return mutation(request, 'workshop_redo.collect')
