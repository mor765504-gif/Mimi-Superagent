"""Thin authenticated host adapter. Core remains the UI-state persistence authority."""
from server.features.gu_renderer.plain_bridge import (
    PLAIN_PROJECTION_VERSION,
    PlainProjectionUnavailable,
    enrich_records_plain,
    project_block_plain,
    project_message_plain,
)
from server.shared.transport import ApiError


def register(app):
    def invoke(request, operation, *args):
        service = app.services.get('gu_renderer')
        if service is None:
            raise ApiError(503, 'BACKEND_UNAVAILABLE', 'Core U13 block repository is not configured')
        try:
            return getattr(service, operation)(*args, identity=request.auth)
        except ValueError as error:
            raise ApiError(getattr(error, 'status', 400), getattr(error, 'code', 'INVALID_UI_STATE'), str(error)) from error

    @app.route('GET', '/api/features/gu_renderer/blocks')
    def blocks(request):
        sid = (request.query.get('session_id') or [None])[0]
        mid = (request.query.get('message_id') or [None])[0]
        include_plain = str((request.query.get('include_plain') or [''])[0]).lower() in ('1', 'true', 'yes')
        if not sid:
            raise ApiError(400, 'SESSION_REQUIRED', 'session_id required')
        if mid:
            record = invoke(request, 'get', sid, mid)
            if record is not None and (include_plain or record.get('blocks')):
                try:
                    record = enrich_records_plain([record], include_record_plain=include_plain, root=app.root)[0]
                except PlainProjectionUnavailable:
                    if include_plain:
                        raise ApiError(503, 'PROJECTION_UNAVAILABLE', 'Canonical plain projector is unavailable')
            result = {'record': record}
        else:
            records = invoke(request, 'history', sid)
            if records and (include_plain or any(r.get('blocks') for r in records)):
                try:
                    records = enrich_records_plain(records, include_record_plain=include_plain, root=app.root)
                except PlainProjectionUnavailable:
                    if include_plain:
                        raise ApiError(503, 'PROJECTION_UNAVAILABLE', 'Canonical plain projector is unavailable')
            result = {'records': records}
        capability = app.services.get('genui_control_capabilities', {})
        result['capabilities'] = {'absoluteChecklist': capability.get('absoluteChecklist') is True}
        if include_plain:
            result['projection_version'] = PLAIN_PROJECTION_VERSION
        return result

    @app.route('GET', '/api/features/gu_renderer/plain')
    def plain(request):
        sid = (request.query.get('session_id') or [None])[0]
        mid = (request.query.get('message_id') or [None])[0]
        bid = (request.query.get('block_id') or [None])[0]
        if not sid or not mid:
            raise ApiError(400, 'INVALID_UI_STATE', 'session_id and message_id required')
        record = invoke(request, 'get', sid, mid)
        if record is None:
            raise ApiError(404, 'BLOCK_NOT_FOUND', 'UI message not found')
        try:
            if bid:
                block = next((b for b in (record.get('blocks') or []) if b.get('block_id') == bid), None)
                if block is None:
                    raise ApiError(404, 'BLOCK_NOT_FOUND', 'UI block not found')
                projected = project_block_plain(block, options={'includeActions': True}, root=app.root)
                return {
                    'session_id': sid,
                    'message_id': mid,
                    'block_id': bid,
                    'projection_version': projected.get('version') or PLAIN_PROJECTION_VERSION,
                    'text': projected.get('text', ''),
                }
            projected = project_message_plain(record, options={'includeActions': True}, root=app.root)
        except PlainProjectionUnavailable as error:
            raise ApiError(503, 'PROJECTION_UNAVAILABLE', str(error)) from error
        return {
            'session_id': sid,
            'message_id': mid,
            'projection_version': projected.get('version') or PLAIN_PROJECTION_VERSION,
            'text': projected.get('text', ''),
            'blocks': projected.get('blocks', []),
        }

    @app.route('PUT', '/api/features/gu_renderer/state')
    def state(request):
        body = request.json
        if not isinstance(body, dict):
            raise ApiError(400, 'INVALID_UI_STATE', 'Expected a control update object')
        if any(k in body for k in ('principal', 'profile', 'status', 'terminal', 'raw_markup', 'record')):
            raise ApiError(400, 'INVALID_UI_STATE', 'Client cannot set identity, raw history or run outcome')
        if not all(k in body for k in ('session_id', 'message_id', 'block_id', 'name', 'value', 'expected_version')):
            raise ApiError(400, 'INVALID_UI_STATE', 'Missing control identity or expected_version')
        return {'record': invoke(request, 'control', body)}
