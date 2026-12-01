"""mount-v1 browser boundary; all domain bindings remain in Core."""
from __future__ import annotations


def register(app):
    # I0 injects a verifier of its host session, never a browser header parser.
    verifier = app.services.get('connections_auth')
    if verifier is not None:
        app.set_auth_provider(verifier)

    def call(request, method):
        from server.shared.transport import ApiError
        identity = request.auth
        if (not identity or identity.get('authenticated') is not True
                or not identity.get('principal') or not identity.get('profile')):
            raise ApiError(401, 'AUTHENTICATION_REQUIRED', '请先通过宿主身份认证')
        service = app.services.get('connections')
        if service is None:
            raise ApiError(503, 'CONNECTIONS_UNAVAILABLE', '连接服务尚未挂载')
        try:
            if method == 'list':
                return service.list(identity)
            result = service.action(identity, request.json)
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

    def capability_entries(request, preset):
        from adapters.ui26_connections import get_connection_status, observed_connection_state
        from deploy.mimi_cli.capabilities import build_capability_catalog

        rows = {row['source']: row for row in call(request, 'list')['sources']}
        statuses = {}
        verified = {}
        for provider_id, row in rows.items():
            statuses[provider_id] = {
                'state': observed_connection_state(row),
                'receipt_ref': row.get('receipt_ref'),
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

    @app.route('GET', '/api/features/capabilities/catalog')
    def capability_catalog(request):
        from deploy.mimi_cli.capabilities import CATALOG_PRESETS
        from server.shared.transport import ApiError
        values = request.query.get('preset', ['cn'])
        if len(values) != 1 or values[0] not in CATALOG_PRESETS:
            raise ApiError(400, 'INVALID_PRESET', '不支持的能力目录')
        return {'entries': capability_entries(request, values[0])}

    @app.route('POST', '/api/features/capabilities/auth/resume')
    def resume_capability(request):
        from deploy.mimi_cli.capabilities import DEFAULT_CAPABILITY_CATALOG
        from server.shared.transport import ApiError
        body = request.json
        if not isinstance(body, dict) or set(body) != {'provider_id'} or not isinstance(body['provider_id'], str):
            raise ApiError(400, 'INVALID_PROVIDER', '请指定要核验的连接器')
        provider_id = body['provider_id']
        for definition in DEFAULT_CAPABILITY_CATALOG:
            if definition['id'] == provider_id:
                preset = 'cn' if definition['preset'] == 'both' else definition['preset']
                entries = capability_entries(request, preset)
                entry = next(item for item in entries if item['id'] == provider_id)
                return {'connection': entry['connection'],
                        'official_mcp_verified': entry['official_mcp_verified']}
        raise ApiError(404, 'UNKNOWN_PROVIDER', '目录中没有这个连接器')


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
