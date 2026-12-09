"""mount-v1 adapter: trusted host config -> actual file -> authorized projection."""
from server.shared.transport import ApiError
from .registry import RegistryReader


def register(app):
    @app.route('GET', '/api/features/org_formal/registry')
    def registry(request):
        config = app.services.get('org_formal')
        if not isinstance(config, dict) or not config.get('registry_path'):
            raise ApiError(503, 'REGISTRY_NOT_CONFIGURED', 'Trusted organization registry path is not configured')
        auth = request.auth
        if not request.fixture and (not auth.get('authenticated') or not auth.get('principal')):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        kind = config.get('source_kind')
        if kind not in ('registry', 'fixture') or not isinstance(config.get('source_id'), str) or not config['source_id']:
            raise ApiError(503, 'REGISTRY_NOT_CONFIGURED', 'Host must identify the registry source and kind')
        if kind == 'fixture' and not request.fixture:
            raise ApiError(403, 'FIXTURE_FORBIDDEN', 'Sample organization requires explicit fixture mode')
        full = request.fixture or auth.get('principal') in config.get('registry_readers', [])
        allowed = auth.get('allowed_seats') or []
        if not full and not allowed:
            raise ApiError(403, 'SEAT_ACCESS_DENIED', 'No organization seats are authorized')
        try:
            result = RegistryReader(config['registry_path'], source_kind=kind, source_id=config['source_id']).read()
        except ApiError as error:
            if not full:
                raise ApiError(error.status, error.code, error.message) from error
            raise
        if not full:
            result['seats'] = [seat for seat in result['seats'] if seat['seat_id'] in allowed]
            visible = {seat['seat_id'] for seat in result['seats']}
            for seat in result['seats']:
                if seat.get('parent') not in visible:
                    seat['parent'] = None
                if isinstance(seat.get('called_via'), list):
                    seat['called_via'] = [ref for ref in seat['called_via'] if ref in visible]
            # Validation paths can identify hidden records; never return them to scoped readers.
            result['diagnostics'] = []
        provider = config.get('instances')
        if provider is not None:
            if not callable(provider):
                raise ApiError(503, 'INSTANCES_NOT_CONFIGURED', 'Host instances provider must be callable')
            data = provider(auth)
            if not isinstance(data, list) or any(not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ('run_id', 'spawned_by', 'seat', 'status')) for item in data):
                raise ApiError(502, 'INSTANCES_INVALID', 'Expected run_id/spawned_by/seat instance records')
            visible = {seat['seat_id'] for seat in result['seats']}
            result['instances'] = [{key: item[key] for key in ('run_id', 'spawned_by', 'seat', 'status')} for item in data if item['spawned_by'] in visible and item.get('status') in ('running', 'run')]
        return result
