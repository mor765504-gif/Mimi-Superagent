"""mount-v1 browser boundary; all domain bindings remain in Core."""
from __future__ import annotations

from functools import lru_cache


CAPABILITY_REGIONS = frozenset(('CN', 'HK', 'US', 'KR', 'SG', 'GLOBAL'))

# Only protocol endpoints belong here. A registry documentation URL is never
# an MCP endpoint. Explicit registry metadata takes precedence.
MCP_ENDPOINTS = {
    'shopify_shop': 'https://mcp.shop.com/',
    'github': 'https://api.githubcopilot.com/mcp/',
}


@lru_cache(maxsize=1)
def _default_registry():
    from deploy.mimi_cli.native_service_registry import NativeServiceRegistry
    return NativeServiceRegistry()


def capability_registry(app):
    registry = app.services.get('native_service_registry')
    return registry if registry is not None else _default_registry()


def region_availability(record, region):
    supported = record.get('supported_regions') or ()
    blocked = record.get('blocked_regions') or ()
    if region == 'GLOBAL':
        return True if 'GLOBAL' in supported else None
    if region in blocked:
        return False
    if supported:
        return region in supported or 'GLOBAL' in supported
    return None


def registry_state(record, can_connect):
    from deploy.mimi_cli.native_service_registry import EXCLUDED_ROLES

    states = record.get('states') or {}
    auth_mode = record.get('auth_mode')
    if record.get('role') == 'financial_public_info_deferred':
        return 'DEFERRED_INVESTIGATION'
    if (record.get('excluded') or record.get('provenance') == 'excluded'
            or record.get('role') in EXCLUDED_ROLES or record.get('disposition') == 'HARD_EXCLUDED'):
        return 'HARD_EXCLUDED'
    if record.get('tier') == 'E' or record.get('disposition') in (
            'INVESTIGATION_PENDING', 'DEFERRED_INVESTIGATION'):
        return 'DEFERRED_INVESTIGATION'
    if states.get('enabled') is False:
        return 'DISABLED'
    if states.get('auth_state') in ('WAIT_AUTH', 'AUTH_REQUIRED', 'EXPIRED', 'REVOKED'):
        return 'WAIT_AUTH'
    if states.get('probe_state') in ('PROBE_FAILED', 'UNSUPPORTED'):
        return 'UNAVAILABLE'
    if auth_mode in ('api_key', 'oauth', 'native_cli', 'browser_handoff'):
        return 'WAIT_AUTH'
    return 'NOT_CONNECTED' if can_connect else 'UNAVAILABLE'


def mcp_endpoint(record):
    return (record.get('mcp_endpoint') or record.get('mcp_url')
            or MCP_ENDPOINTS.get(record.get('service_id')))


def register(app):
    # I0 injects a verifier of its host session, never a browser header parser.
    verifier = app.services.get('connections_auth')
    if verifier is not None:
        app.set_auth_provider(verifier)

    def require_identity(request):
        from server.shared.transport import ApiError
        identity = request.auth
        if (not identity or identity.get('authenticated') is not True
                or not identity.get('principal') or not identity.get('profile')):
            raise ApiError(401, 'AUTHENTICATION_REQUIRED', '请先通过宿主身份认证')
        return identity

    def call(request, method, payload=None):
        from server.shared.transport import ApiError
        identity = require_identity(request)
        service = app.services.get('connections')
        if service is None:
            raise ApiError(503, 'CONNECTIONS_UNAVAILABLE', '连接服务尚未挂载')
        try:
            if method == 'list':
                return service.list(identity)
            if method in ('capability_preferences', 'update_capability_preference'):
                handler = getattr(service, method, None)
                if not callable(handler):
                    raise ApiError(503, 'CAPABILITY_PREFERENCES_UNAVAILABLE', '能力中心偏好暂不可用')
                return handler(identity) if method == 'capability_preferences' else handler(identity, request.json)
            result = service.action(identity, request.json if payload is None else payload)
            # Domain failures retain the actual readback, not a generic success.
            if result['status'] != 'PASS':
                raise ApiError(409, result['reason'], result['reason'], result)
            return result
        except Exception as exc:
            if isinstance(exc, ApiError):
                raise
            code = getattr(exc, 'code', None)
            status = getattr(exc, 'status', None)
            if isinstance(code, str) and type(status) is int:
                raise ApiError(status, code, code, getattr(exc, 'details', None)) from None
            raise ApiError(503, 'CONNECTIONS_UPSTREAM_FAILED', '连接来源暂不可用') from None

    @app.route('GET', '/api/features/connections/sources')
    def sources(request):
        return call(request, 'list')

    @app.route('POST', '/api/features/connections/action')
    def action(request):
        return call(request, 'action')

    def capability_entries(request, preset, *, rows=None):
        from adapters.ui26_connections import get_connection_status, observed_connection_state
        from deploy.mimi_cli.capabilities import build_capability_catalog

        if rows is None:
            rows = {row['source']: row for row in call(request, 'list')['sources']}
        statuses = {}
        verified = {}
        for provider_id, row in rows.items():
            statuses[provider_id] = {
                'state': observed_connection_state(row),
                'receipt_ref': row.get('receipt_ref') or row.get('binding_target'),
                'last_verified_at': row.get('last_verified'),
            }
            verified[provider_id] = row.get('official_mcp_verified') is True
        entries = build_capability_catalog(preset, auth_statuses=statuses,
                                           runtime_verifications=verified)
        for entry in entries:
            provider_id = entry['id']
            connection = get_connection_status(provider_id, registry=statuses)
            row = rows.get(provider_id)
            connection['reason'] = row.get('reason') if row else 'provider_readback_unavailable'
            entry['connection'] = connection
        return entries

    def resolve_capability_provider(request):
        from deploy.mimi_cli.capabilities import DEFAULT_CAPABILITY_CATALOG
        from server.shared.transport import ApiError
        body = request.json
        if not isinstance(body, dict) or set(body) != {'provider_id'} or not isinstance(body['provider_id'], str):
            raise ApiError(400, 'INVALID_PROVIDER', '请指定要核验的连接器')
        provider_id = body['provider_id']
        for definition in DEFAULT_CAPABILITY_CATALOG:
            if definition['id'] == provider_id:
                preset = 'cn' if definition['preset'] == 'both' else definition['preset']
                return provider_id, preset
        raise ApiError(404, 'UNKNOWN_PROVIDER', '目录中没有这个连接器')

    def run_capability_auth(request, operation):
        import secrets
        from adapters.ui26_connections import SOURCE_IDS
        require_identity(request)
        provider_id, preset = resolve_capability_provider(request)
        if provider_id not in SOURCE_IDS:
            return 501, {
                'error': 'PROVIDER_AUTH_FLOW_UNAVAILABLE',
                'status': 'WAIT_AUTH',
                'provider_id': provider_id,
            }
        rows = {row['source']: row for row in call(request, 'list')['sources']}
        row = rows.get(provider_id) or {}
        version = row.get('version') if isinstance(row.get('version'), int) else 0
        receipt = call(request, 'action', {
            'source': provider_id,
            'operation': operation,
            'request_key': f'cap-{operation}-{secrets.token_hex(12)}',
            'expected_version': version,
        })
        entries = capability_entries(request, preset)
        entry = next(item for item in entries if item['id'] == provider_id)
        payload = {
            'connection': entry['connection'],
            'official_mcp_verified': entry['official_mcp_verified'],
            'operation': operation,
            'status': receipt['status'],
        }
        if operation == 'disconnect':
            payload['third_party_authorization_revoked'] = bool(
                receipt.get('third_party_authorization_revoked', False)
            )
        return payload

    @app.route('GET', '/api/features/capabilities/catalog')
    def capability_catalog(request):
        from adapters.ui26_connections import SOURCE_IDS
        from deploy.mimi_cli.capabilities import CATALOG_PRESETS
        from server.shared.transport import ApiError

        def query(name, default):
            values = request.query.get(name, [default])
            if not isinstance(values, (list, tuple)) or len(values) != 1:
                raise ApiError(400, 'INVALID_CATALOG_QUERY', 'Expected one value per catalog filter')
            return values[0]

        identity = require_identity(request)
        preset = query('preset', 'cn')
        if preset not in CATALOG_PRESETS:
            raise ApiError(400, 'INVALID_PRESET', '不支持的能力目录')
        if 'preset' in request.query and not {'region', 'q', 'include_unavailable'} & request.query.keys():
            result = {'entries': capability_entries(request, preset)}
        else:
            region = query('region', 'GLOBAL')
            include_unavailable = query('include_unavailable', '0')
            search = query('q', '')
            if (not isinstance(region, str) or region not in CAPABILITY_REGIONS
                    or include_unavailable not in ('0', '1') or not isinstance(search, str) or len(search) > 256):
                raise ApiError(400, 'INVALID_CATALOG_QUERY', 'Invalid region, search or availability filter')
            search = search.strip().casefold()

            rows = {}
            if app.services.get('connections') is not None:
                try:
                    rows = {row['source']: row for row in call(request, 'list')['sources']}
                except ApiError as exc:
                    if exc.status != 503:
                        raise
            order = ('cn', 'global') if region == 'CN' else ('global', 'cn')
            presets = {}
            for group in order:
                for item in capability_entries(request, group, rows=rows):
                    presets.setdefault(item['id'], item)
            records = {row['service_id']: row for row in capability_registry(app).list_records()}
            lifecycle = app.services.get('capability_mcp')
            managed = lifecycle.catalog(identity) if lifecycle is not None else {}
            can_configure_local = lifecycle is not None and lifecycle.can_configure_local(request)
            entries = []
            for service_id in dict.fromkeys((*presets, *records, *managed)):
                record = records.get(service_id, {})
                base = presets.get(service_id)
                binding = managed.get(service_id)
                available = region_availability(record, region)
                if available is False and include_unavailable == '0':
                    continue
                name = (base or {}).get('name') or record.get('name') or binding['name']
                if search not in ' '.join((
                        service_id, name, record.get('name') or '',
                        (base or {}).get('category') or record.get('category') or '',
                )).casefold():
                    continue
                endpoint = mcp_endpoint(record)
                auth_mode = (binding or {}).get('auth_mode') or record.get('auth_mode') or (base or {}).get('auth_mode')
                core_managed = service_id in SOURCE_IDS
                allowed_mode = auth_mode in ('api_key', 'oauth', 'public_unauthenticated')
                connectable = (
                    lifecycle is not None and allowed_mode and bool(endpoint or binding)
                    and (auth_mode != 'oauth' or can_configure_local)
                    and (not binding or binding['transport'] != 'stdio' or can_configure_local)
                )
                state = registry_state(record, connectable)
                if state not in ('HARD_EXCLUDED', 'DEFERRED_INVESTIGATION'):
                    if core_managed:
                        observed = (base or {}).get('connection', {}).get('state')
                        state = {
                            'AUTHORIZED': 'CONNECTED', 'DISABLED': 'DISABLED',
                            'AUTH_REQUIRED': 'WAIT_AUTH', 'EXPIRED': 'WAIT_AUTH',
                            'REVOKED': 'WAIT_AUTH', 'ERROR': 'UNAVAILABLE',
                        }.get(observed, 'NOT_CONNECTED' if service_id in rows else 'UNAVAILABLE')
                    elif binding is not None:
                        state = binding['state']
                    elif not record and allowed_mode:
                        state = 'WAIT_AUTH'
                reason = binding['reason'] if binding else (base or {}).get('connection', {}).get('reason')
                entries.append({
                    **(base or {}),
                    'id': service_id,
                    'name': name,
                    'category': (base or {}).get('category') or record.get('category') or 'mcp',
                    'auth_mode': auth_mode,
                    'is_preset': base is not None,
                    'core_managed': core_managed,
                    'provenance': record.get('provenance') or ('custom_mcp' if binding else None),
                    'role': record.get('role'),
                    'tier': record.get('tier'),
                    'official_mcp_verified': bool((base or {}).get('official_mcp_verified')),
                    'region_available': available,
                    'supported_regions': record.get('supported_regions') or [],
                    'blocked_regions': record.get('blocked_regions') or [],
                    'official_entry': record.get('doc_url'),
                    'record_origin': record.get('record_origin'),
                    'state': 'UNAVAILABLE' if available is False else state,
                    'reason': 'region_unavailable' if available is False else reason,
                    'mcp': {
                        'connectable': connectable and available is not False and state not in (
                            'HARD_EXCLUDED', 'DEFERRED_INVESTIGATION'),
                        'managed': binding is not None,
                        'bound': bool((binding or {}).get('bound')),
                        'state': state,
                        'transport': (binding or {}).get('transport'),
                    } if not core_managed and (connectable or binding) else None,
                })
            result = {
                'entries': entries, 'region': region, 'registry_total': len(records),
                'custom_mcp_available': can_configure_local,
            }
        if callable(getattr(app.services.get('connections'), 'capability_preferences', None)):
            try:
                result.update(call(request, 'capability_preferences'))
            except ApiError as exc:
                if exc.status != 503 or 'region' not in result:
                    raise
        return result

    @app.route('POST', '/api/features/capabilities/toggle')
    def toggle_capability_queue_preference(request):
        return call(request, 'update_capability_preference')

    @app.route('POST', '/api/features/capabilities/auth/start')
    def start_capability_auth(request):
        return run_capability_auth(request, 'connect')

    @app.route('POST', '/api/features/capabilities/auth/revoke')
    def revoke_capability_auth(request):
        return run_capability_auth(request, 'disconnect')

    @app.route('POST', '/api/features/capabilities/auth/resume')
    def resume_capability(request):
        provider_id, preset = resolve_capability_provider(request)
        entries = capability_entries(request, preset)
        entry = next(item for item in entries if item['id'] == provider_id)
        return {'connection': entry['connection'],
                'official_mcp_verified': entry['official_mcp_verified']}


def get_connections_summary(app, identity):
    """Read-only summary hook for Settings IA Privacy & Data Permissions."""
    service = app.services.get('connections')
    if service is None or not identity or identity.get('authenticated') is not True:
        return {'mounted': service is not None, 'sources': []}
    try:
        data = service.list(identity)
        return {'mounted': True, 'sources': list(data.get('sources') or [])}
    except Exception:
        return {'mounted': True, 'sources': []}
