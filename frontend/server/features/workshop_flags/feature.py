"""Thin mount-v1 adapter. Persistence and identity fencing stay in the control host."""
from server.shared.transport import ApiError

PREFIX = '/api/features/workshop_flags'
ERROR_STATUS = {'DENIED': 403, 'STALE': 409, 'VERSION_CONFLICT': 409,
                'IDEMPOTENCY_CONFLICT': 409, 'REDO_UNRESOLVED': 409, 'NOT_FOUND': 404,
                'INVALID_REQUEST': 400, 'INVALID_SOURCE': 502}


def register(app):
    def invoke(request, operation, payload):
        identity = request.auth
        if not identity.get('authenticated') or not identity.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', '需要可信宿主身份')
        control = app.services.get('workshop_control')
        if control is None or not callable(getattr(control, 'call', None)):
            raise ApiError(503, 'WORKSHOP_CONTROL_UNAVAILABLE', '工程控制尚未连接')
        repo_id = app.services.get('workshop_flags_repo_id')
        if not isinstance(repo_id, str) or not repo_id:
            raise ApiError(503, 'WORKSHOP_REPO_UNBOUND', '工坊工程尚未由宿主绑定')
        try:
            result = control.call(operation, {**payload, 'repo_id': repo_id}, identity)
        except Exception as error:
            code = getattr(error, 'code', None)
            if code in ERROR_STATUS:
                raise ApiError(ERROR_STATUS[code], code, str(error), getattr(error, 'current', None)) from error
            if isinstance(error, ApiError):
                raise
            status = getattr(error, 'status', None)
            if type(status) is int and 400 <= status <= 599 and isinstance(code, str):
                raise ApiError(status, code, str(error), getattr(error, 'details', None)) from error
            raise ApiError(503, 'WORKSHOP_CONTROL_UNAVAILABLE', '决定读写未取得回执，请重试同一请求') from error
        if not isinstance(result, dict):
            raise ApiError(502, 'INVALID_CONTROL_RESPONSE', '工程控制返回了无效回执')
        return result

    @app.route('GET', PREFIX + '/incidents')
    def incidents(request):
        return invoke(request, 'read_ui_incidents', {})

    @app.route('GET', PREFIX + '/decisions')
    def decisions(request):
        values = request.query.get('incident_id', [])
        if len(values) != 1 or not values[0]:
            raise ApiError(400, 'INVALID_REQUEST', '需要唯一 incident_id')
        return invoke(request, 'read_ui_decisions', {'incident_id': values[0]})

    def body(request):
        if not isinstance(request.json, dict):
            raise ApiError(400, 'INVALID_REQUEST', '需要 JSON 对象')
        return request.json

    @app.route('POST', PREFIX + '/decisions')
    def decide(request):
        return invoke(request, 'record_ui_decision', body(request))

    @app.route('POST', PREFIX + '/corrections')
    def correct(request):
        return invoke(request, 'correct_ui_decision', body(request))

    @app.route('POST', PREFIX + '/redo')
    def resume(request):
        return invoke(request, 'resume_ui_redo', body(request))
