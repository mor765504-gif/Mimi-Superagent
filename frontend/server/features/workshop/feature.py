"""Workshop HTTP entry for the same host-owned T0 continuous dispatch loop."""

from server.shared.transport import ApiError
from server.shared.workshop_control import WorkshopError


BASE = '/api/features/workshop'


def register(app):
    def call(request, operation):
        auth = request.auth
        if auth.get('authenticated') is not True or not auth.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        control = app.services.get('workshop_control')
        repo_id = app.services.get('workshop_redo_repo_id')
        if control is None or not repo_id:
            raise ApiError(503, 'CONVERGENCE_UNAVAILABLE', 'Host convergence controller is not bound')
        payload = {'repo_id': repo_id}
        if operation == 'dispatch':
            payload.update(request.json)
        try:
            return control.call(f'convergence.{operation}', payload, auth)
        except WorkshopError as error:
            raise ApiError(error.status, error.code, str(error), error.details) from error
        except PermissionError as error:
            raise ApiError(403, 'WORKSHOP_FORBIDDEN', 'Controller authority is unavailable') from error
        except ValueError as error:
            raise ApiError(409, 'MANDATE_NOT_BOUND', 'Mandate does not match the trusted run') from error
        except RuntimeError as error:
            raise ApiError(503, 'CONVERGENCE_STEP_FAILED', 'Read back the current Workshop status') from error

    @app.route('GET', BASE + '/status')
    def status(request):
        if request.query:
            raise ApiError(400, 'INVALID_REQUEST', 'Status takes no arguments')
        return call(request, 'status')

    @app.route('POST', BASE + '/step')
    def step(request):
        if request.json not in (None, {}):
            raise ApiError(400, 'INVALID_REQUEST', 'Step takes no arguments')
        return call(request, 'step')

    @app.route('POST', BASE + '/dispatch')
    def dispatch(request):
        body = request.json
        if (not isinstance(body, dict) or set(body) != {'request_key', 'goal'}
                or any(not isinstance(value, str) or not value.strip() for value in body.values())):
            raise ApiError(400, 'INVALID_REQUEST', 'Mandate requires request_key and goal')
        return call(request, 'dispatch')
