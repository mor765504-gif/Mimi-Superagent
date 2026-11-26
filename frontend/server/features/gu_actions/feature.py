"""Mount-v1 routes; lab has no UI domain database or network sender."""
from server.features.gu_renderer.plain_bridge import (
    PLAIN_PROJECTION_VERSION,
    PlainProjectionUnavailable,
    project_block_plain,
    project_message_plain,
)
from server.shared.transport import ApiError


def register(app):
    def invoke(request, operation, *args):
        service = app.services.get('gu_actions')
        if service is None:
            raise ApiError(503, 'BACKEND_UNAVAILABLE', 'Core U14 action service is not configured')
        try:
            return getattr(service, operation)(*args, identity=request.auth)
        except ValueError as error:
            raise ApiError(getattr(error, 'status', 400), getattr(error, 'code', 'INVALID_ACTION'), str(error)) from error

    @app.route('POST', '/api/features/gu_actions/turns')
    def turn(request):
        return invoke(request, 'submit', request.json)

    @app.route('POST', '/api/features/gu_actions/status')
    def status(request):
        return invoke(request, 'status', request.json)

    @app.route('GET', '/api/features/gu_actions/plain')
    def plain(request):
        sid = (request.query.get('session_id') or [None])[0]
        mid = (request.query.get('message_id') or [None])[0]
        bid = (request.query.get('block_id') or [None])[0]
        if not sid or not mid:
            raise ApiError(400, 'INVALID_ACTION', 'session_id and message_id required')
        base = invoke(request, 'plain', sid, mid)
        service = app.services.get('gu_actions')
        blocks_svc = getattr(service, 'blocks', None) or app.services.get('gu_renderer')
        record = None
        if blocks_svc is not None and callable(getattr(blocks_svc, 'get', None)):
            try:
                record = blocks_svc.get(sid, mid, identity=request.auth)
            except ValueError as error:
                raise ApiError(getattr(error, 'status', 400), getattr(error, 'code', 'INVALID_ACTION'), str(error)) from error
        try:
            if record is not None:
                if bid:
                    block = next((b for b in (record.get('blocks') or []) if b.get('block_id') == bid), None)
                    if block is None:
                        raise ApiError(404, 'BLOCK_NOT_FOUND', 'UI block not found')
                    projected = project_block_plain(block, options={'includeActions': True}, root=app.root)
                    return {
                        **base,
                        'block_id': bid,
                        'projection_version': projected.get('version') or PLAIN_PROJECTION_VERSION,
                        'text': projected.get('text', ''),
                    }
                projected = project_message_plain(record, options={'includeActions': True}, root=app.root)
                return {
                    **base,
                    'projection_version': projected.get('version') or PLAIN_PROJECTION_VERSION,
                    'text': projected.get('text', ''),
                    'blocks': projected.get('blocks', []),
                }
            projected = project_message_plain({'text': base.get('text', '')}, options={'includeActions': True}, root=app.root)
            return {
                **base,
                'projection_version': projected.get('version') or PLAIN_PROJECTION_VERSION,
                'text': projected.get('text', ''),
            }
        except PlainProjectionUnavailable:
            # Preserve authenticated CoreActionService readback if node/projector is unavailable.
            return {**base, 'projection_version': 'legacy-fallback'}
