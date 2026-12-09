"""Mount-v1 registration. No credentials, sample fallback or domain database."""
from server.shared.transport import ApiError
from .adapter import BASE, TasksAdapter, FIELDS


def register(app):
    adapter = app.services.get('mimi_tasks') or TasksAdapter(app.services.get('ui26.task_core'))

    @app.route('GET', BASE + '/items')
    def items(request):
        return adapter.read(request.auth)

    def handler(operation):
        def command(request):
            if not isinstance(request.json, dict):
                raise ApiError(400, 'INVALID_BODY', 'Expected a JSON object')
            return adapter.command(operation, request.json, request.auth)
        return command

    for operation in FIELDS:
        app.route('POST', BASE + '/commands/' + operation)(handler(operation))
