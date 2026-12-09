"""U16 mount-v1 thin adapter. Core owns decisions, registry and aggregation."""
from server.shared.transport import ApiError


def register(app):
    # Host supplies a constructed Core service OR concrete configuration. Nothing
    # connects/writes on registration, and no browser field selects host paths.
    cached = None

    def service(request):
        nonlocal cached
        config = app.services.get('org_actual')
        if config is None:
            raise ApiError(503, 'ORG_ACTUAL_NOT_CONFIGURED', 'Trusted organization service is not bound')
        if isinstance(config, dict):
            if cached is None:
                required = ('registry_path', 'observations_path', 'source_id', 'observation_source_id', 'readers', 'writers', 'source_kind')
                if any(k not in config for k in required) or not ('store' in config or 'connection' in config):
                    raise ApiError(503, 'ORG_ACTUAL_NOT_CONFIGURED', 'Missing concrete Core registry/observation binding')
                from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations
                factory = OrgActual.from_store if 'store' in config else OrgActual
                cached = factory(config.get('store', config.get('connection')), config['registry_path'],
                    FileObservations(config['observations_path'], source_id=config['observation_source_id'],
                                     coverage_path=config.get('coverage_path'), source_kind=config['source_kind']),
                    source_id=config['source_id'], source_kind=config['source_kind'],
                    readers=config['readers'], writers=config['writers'], clock=config.get('clock'))
            backend = cached
        else:
            backend = config
        if not hasattr(backend, 'call'):
            raise ApiError(503, 'ORG_ACTUAL_NOT_CONFIGURED', 'Host organization binding has no call entry')
        if getattr(backend, 'kind', None) == 'fixture' and not request.fixture:
            raise ApiError(403, 'FIXTURE_FORBIDDEN', 'Fixture organization requires explicit fixture mode')
        return backend

    def invoke(request, operation, payload):
        # Identity ONLY comes from host-normalized request.auth, never JSON/headers.
        if not request.auth.get('authenticated') or not request.auth.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        backend = service(request)
        try:
            return backend.call(operation, payload, request.auth)
        except Exception as error:
            # DomainError is supplied by actual Core. Unknown exceptions remain
            # genuine host errors; they are never converted to sample success.
            from engineering.parallel_control.ui26_org_actual import DomainError
            if not isinstance(error, DomainError):
                raise
            raise ApiError(error.status, error.code, str(error), error.details) from error

    @app.route('GET', '/api/features/org_actual/snapshot')
    def snapshot(request):
        return invoke(request, 'snapshot', {})

    @app.route('POST', '/api/features/org_actual/decisions')
    def decide(request):
        body = request.json
        required = {'proposal_id', 'choice', 'expected_version', 'expected_registry_version', 'request_key'}
        if not isinstance(body, dict) or set(body) != required:
            raise ApiError(400, 'REQUEST_INVALID', 'Expected proposal, choice, versions and request_key only')
        return invoke(request, 'decide', body)
