"""U10 mount-v1: authenticated browser projection to the Core ASR service."""
PREFIX = '/api/features/asr'


def register(app):
    def handler(operation, query=False):
        def handle(request):
            auth = request.auth
            if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
                return 401, {'error': {'code': 'authenticated_host_identity_required'}}
            if query:
                if any(len(values) != 1 for values in request.query.values()):
                    return 400, {'error': {'code': 'ambiguous_asr_query'}}
                payload = {key: values[0] for key, values in request.query.items()}
            else:
                payload = request.json
            if not isinstance(payload, dict):
                return 400, {'error': {'code': 'object_required'}}
            if payload.get('session_id') not in auth.get('allowed_sessions', []):
                return 403, {'error': {'code': 'session_forbidden'}}
            service = app.services.get('asr')
            if service is None:
                return 503, {'error': {'code': 'asr_host_unconfigured'}}
            try:
                return service.call(operation, payload, auth)
            except Exception as error:
                return getattr(error, 'status', 503), {'error': {'code': getattr(error, 'code', 'asr_host_unavailable')}}
        return handle
    for operation in ('prepare', 'submit', 'resume'):
        app.route('POST', PREFIX + '/' + operation)(handler(operation))
    app.route('GET', PREFIX + '/jobs')(handler('jobs', True))
