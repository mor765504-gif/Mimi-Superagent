"""U26 host registration. No chat transport or browser capability-write route."""
from pathlib import Path
from deploy.hermes.ui26_gu_injection import CapabilityInjector
from server.shared.transport import ApiError


def register(app):
    if 'gu_injection' in app.services:
        raise ValueError('gu_injection_already_registered')
    injector = CapabilityInjector(
        Path(app.root) / 'prompts/genui/catalog.generated.json',
        capability_provider=app.services.get('genui_capability_provider'))
    app.services['gu_injection'] = injector

    @app.route('GET', '/api/features/gu_injection/sessions/<session_id>/capabilities')
    def capabilities(request):
        try:
            return injector.describe(request.auth, request.params['session_id'])
        except PermissionError as error:
            raise ApiError(403, 'GENUI_SESSION_FORBIDDEN', str(error)) from error
        except ValueError as error:
            raise ApiError(503, 'GENUI_CAPABILITY_INVALID', str(error)) from error

    @app.route('GET', '/api/features/gu_injection/guidance')
    def guidance(request):
        try:
            return injector.guidance(request.auth)
        except PermissionError as error:
            raise ApiError(403, 'GENUI_SESSION_FORBIDDEN', str(error)) from error
