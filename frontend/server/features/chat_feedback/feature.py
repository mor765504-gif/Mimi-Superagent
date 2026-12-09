"""U25 mount-v1 routes; Core is the only persistence/permission authority."""


def bind_core(store, hermes_transport):
    """Concrete composition for I0's existing Store and native Hermes JSON port.

    Caller installs the pending SQL through the Core migration owner, never here.
    No shared checkout import, implicit credentials, local DB or sample fallback.
    """
    from assisthub_core.chat_feedback import ChatFeedbackService, HermesMessageAuthorizer
    return ChatFeedbackService(store, HermesMessageAuthorizer(hermes_transport))


def register(app):
    from server.shared.transport import ApiError

    def service(request):
        identity = request.auth
        if not identity or identity.get('authenticated') is not True or not identity.get('principal') or not identity.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', '请先通过宿主身份认证')
        binding = app.services.get('chat_feedback')
        if binding is None:
            raise ApiError(503, 'CHAT_FEEDBACK_UNAVAILABLE', '评价服务尚未挂载')
        return binding

    def invoke(request, method, *args):
        binding = service(request)
        try:
            return getattr(binding, method)(request.auth, *args)
        except Exception as error:
            if isinstance(error, ApiError):
                raise
            if isinstance(getattr(error, 'code', None), str) and type(getattr(error, 'status', None)) is int:
                raise ApiError(error.status, error.code, '评价未保存：' + error.code) from None
            raise ApiError(503, 'CHAT_FEEDBACK_UPSTREAM_FAILED', '评价服务暂不可用，请查询或重试') from None

    def one(request, key):
        values = request.query.get(key, [])
        if len(values) != 1:
            raise ApiError(400, 'INVALID_QUERY', '缺少或重复参数：' + key)
        return values[0]

    @app.route('GET', '/api/features/chat_feedback/ratings')
    def ratings(request):
        return invoke(request, 'get_chat_feedback', one(request, 'session_id'), request.query.get('message_id', []))

    @app.route('POST', '/api/features/chat_feedback/rating')
    def rating(request):
        body = request.json
        fields = {'session_id', 'message_id', 'rating', 'request_key', 'expected_version'}
        if not isinstance(body, dict) or set(body) != fields:
            raise ApiError(400, 'INVALID_BODY', '评价参数不完整或包含非契约字段')
        return invoke(request, 'set_chat_feedback', body['session_id'], body['message_id'],
                      body['rating'], body['request_key'], body['expected_version'])

    @app.route('GET', '/api/features/chat_feedback/request')
    def request_status(request):
        return invoke(request, 'get_chat_feedback_request', one(request, 'session_id'),
                      one(request, 'message_id'), one(request, 'request_key'))
