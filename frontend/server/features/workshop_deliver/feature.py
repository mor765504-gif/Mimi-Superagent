"""U20 mount-v1 adapter. All delivery authority remains in the control host."""

PREFIX = '/api/features/workshop_deliver'


def register(app):
    def handler(operation, query=False):
        def handle(request):
            auth = request.auth
            if (not isinstance(auth, dict) or auth.get('authenticated') is not True
                    or not auth.get('principal')):
                return 401, {'error': {'code': 'authenticated_host_identity_required'}}
            payload = request.json
            if query:
                if any(len(v) != 1 for v in request.query.values()):
                    return 400, {'error': {'code': 'ambiguous_delivery_query'}}
                payload = {k: v[0] for k, v in request.query.items()}
            required = 'output_ref' if operation == 'delivery.resolve_artifact' else 'task_id'
            if not isinstance(payload, dict) or not isinstance(payload.get(required), str) or not payload[required]:
                return 400, {'error': {'code': required + '_required'}}
            # Strip browser auth/grant/argv fields; the trusted host resolves the
            # task's immutable candidate, finalizer, identity and permission.
            allowed = ('task_id', 'session_id', 'request_key', 'run_id', 'op_id',
                       'target_ref', 'action_ref', 'expected_target_version', 'material_ref', 'output_ref')
            payload = {k: v for k, v in payload.items() if k in allowed}
            try:
                control = app.services.get('workshop_control')
                if control is None or not callable(getattr(control, 'call', None)):
                    return 503, {'error': {'code': 'workshop_control_unconfigured'}}
                repo_id = app.services.get('workshop_deliver_repo_id')
                if not isinstance(repo_id, str) or not repo_id:
                    return 503, {'error': {'code': 'workshop_repository_unconfigured'}}
                # U17 resolves (trusted principal, repo_id); the browser cannot
                # select or override this host repository binding.
                return control.call(operation, dict(payload, repo_id=repo_id), auth)
            except Exception as exc:
                status = getattr(exc, 'status', 503)
                code = getattr(exc, 'code', 'delivery_host_unavailable')
                return status, {'error': {'code': code, 'message': code}}
        return handle

    for route, operation in (('binding', 'describe'), ('artifact', 'resolve_artifact'), ('artifacts', 'artifacts'),
                             ('runs', 'runs'), ('github', 'github_status')):
        app.route('GET', PREFIX + '/' + route)(handler('delivery.' + operation, query=True))
    for route, operation in (('execute', 'execute'), ('reconcile', 'reconcile'),
                             ('preview', 'preview'), ('github/refresh', 'github_refresh')):
        app.route('POST', PREFIX + '/' + route)(handler('delivery.' + operation))
