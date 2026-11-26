"""Mount-v1 registration. No credentials, sample fallback or domain database."""
from server.shared.transport import ApiError
from server.shared.workshop_control import WorkshopError
from server.features.workshop_hold_stop.feature import build_runtime_console
from .adapter import BASE, TasksAdapter, FIELDS, identity_key


def register(app):
    adapter = app.services.get('mimi_tasks') or TasksAdapter(app.services.get('ui26.task_core'))

    @app.route('GET', BASE + '/items')
    def items(request):
        return adapter.read(request.auth)

    @app.route('GET', BASE + '/runtime-console')
    def runtime_console(request):
        identity_key(request.auth)
        port = app.services.get('workshop_control')
        setup = app.services.get('workshop_setup')
        repo_id = (request.query.get('repo_id') or [''])[0]
        if not repo_id and isinstance(setup, dict) and setup.get('configured') is True:
            repo_id = setup.get('repo_id') or ''
        if port is None or not repo_id:
            reason = (setup.get('reason') if isinstance(setup, dict) and setup.get('reason') else 'WORKSHOP_UNCONFIGURED')
            return {
                'configured': False,
                'reason': reason,
                'repo_id': None,
                'revision': None,
                'console': None,
                'snapshot': None,
            }
        try:
            snap = port.call('snapshot', {'repo_id': repo_id}, request.auth)
        except WorkshopError as error:
            raise ApiError(error.status, error.code, str(error), error.details) from error
        return {
            'configured': True,
            'repo_id': snap.get('repo_id', repo_id),
            'revision': snap.get('revision'),
            'console': build_runtime_console(snap),
            'snapshot': snap,
        }

    def handler(operation):
        def command(request):
            if not isinstance(request.json, dict):
                raise ApiError(400, 'INVALID_BODY', 'Expected a JSON object')
            return adapter.command(operation, request.json, request.auth)
        return command

    for operation in FIELDS:
        app.route('POST', BASE + '/commands/' + operation)(handler(operation))
