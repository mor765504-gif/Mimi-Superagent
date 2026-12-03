"""Thin mount-v1 adapter. Core service owns policies; providers own schedules."""
from server.shared.transport import ApiError


def register(app):
    def service(request):
        if not request.auth.get('authenticated') or not request.auth.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        bound = app.services.get('routines_guard')
        if bound is None:
            raise ApiError(503, 'FEATURE_UNAVAILABLE', 'Core routines service is not bound')
        return bound

    def invoke(request, operation):
        bound = service(request)
        body = request.json if request.json is not None else {}
        if not isinstance(body, dict):
            raise ApiError(400, 'INVALID_REQUEST', 'Object payload required')
        try:
            # No identity from body, URL, custom browser header, or prototype owner.
            return bound.call(operation, body, request.auth)
        except Exception as error:
            if hasattr(error, 'code') and hasattr(error, 'status'):
                raise ApiError(error.status, error.code, str(error)) from error
            raise

    @app.route('GET', '/api/features/routines_guard/items')
    def items(request):
        return invoke(request, 'list')

    for operation in ('get', 'set_guard', 'undo_guard', 'set_enabled', 'result', 'mark_result_viewed'):
        def handler(request, op=operation):
            return invoke(request, op)
        app.route('POST', '/api/features/routines_guard/' + operation)(handler)

    @app.route('GET', '/api/features/routines_guard/usage')
    def usage(request):
        try:
            payload = service(request).usage(request.auth)
            metering = app.services.get('hosted_metering')
            if metering is not None and isinstance(payload, dict) and 'hosted_balance' not in payload:
                try:
                    bal = metering.balance_readback(request.auth) if hasattr(metering, 'balance_readback') else None
                except Exception:
                    bal = {'billing_mode': 'unknown', 'balance_usd': None, 'currency': None, 'status': 'unknown'}
                if isinstance(bal, dict):
                    payload = {**payload, 'hosted_balance': bal}
            return payload
        except Exception as error:
            if hasattr(error, 'code') and hasattr(error, 'status'):
                raise ApiError(error.status, error.code, str(error)) from error
            raise

    @app.route('GET', '/api/features/routines_guard/quota')
    def quota(request):
        # Existing monitor GET /api/status, server-configured upstream only.
        invoke(request, 'quota_access')
        return app.transport.request('monitor', '/api/status')
