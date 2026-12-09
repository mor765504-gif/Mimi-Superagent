"""Mount-v1 adapter for the concrete backend feed service; no lab persistence."""
from server.shared.transport import ApiError


def register(app):
    # C0 puts the isolated AssistHub package on PYTHONPATH (or injects the same
    # concrete FeedService instance). No checkout discovery or private DB reads.
    service = app.services.get('mimi_feed_source')
    if service is None:
        try:
            from adapters.ai_daily.ui26_feed import configured_service
        except ImportError:
            configured_service = None
        if configured_service:
            service = configured_service()

    def identity(request):
        auth = request.auth
        if not auth.get('authenticated') or not isinstance(auth.get('principal'), str) or not auth['principal']:
            raise ApiError(401, 'AUTH_REQUIRED', 'Feed requires a trusted host principal')
        if service is None:
            raise ApiError(503, 'FEED_BACKEND_UNAVAILABLE', 'AssistHub feed adapter is not configured')
        return auth

    @app.route('GET', '/api/features/mimi_feed_source/items')
    def items(request):
        auth = identity(request)
        query = (request.query.get('q') or [''])[0]
        if len(query) > 1000:
            raise ApiError(400, 'INVALID_QUERY', 'Search query exceeds limit')
        return service.snapshot(auth, query=query)

    @app.route('GET', '/api/features/mimi_feed_source/items/<content_id>')
    def detail(request):
        auth = identity(request)
        item = service.detail(auth, request.params['content_id'])
        if item is None:
            raise ApiError(404, 'CONTENT_NOT_FOUND', 'Content is unavailable for this identity')
        return {'item': item}
