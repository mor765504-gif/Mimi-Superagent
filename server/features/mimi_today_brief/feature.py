"""U03 mount-v1 routes. All identity comes from request.auth."""
from .adapter import BriefAdapter, COMMANDS, GoalsSummary, RoutineMorningJob
from server.shared.transport import ApiError

BASE = '/api/features/mimi_today_brief'


def register(app):
    goals = app.services.get('ui26.goal_summary')
    if goals is None and app.services.get('mimi_goals') is not None:
        goals = GoalsSummary(app.services['mimi_goals'])
    job = app.services.get('ui26.morning_job')
    if job is None and app.services.get('routines_guard') is not None:
        job = RoutineMorningJob(app.services['routines_guard'], app.services.get('ui26.morning_bindings', {}))
    adapter = app.services.get('mimi_today_brief') or BriefAdapter(
        core=app.services.get('ui26.core_tools'), feed=app.services.get('ui26.feed_summary'),
        goals=goals, job=job,
        calendar=app.services.get('ui26.calendar_projection'))

    @app.route('GET', BASE + '/today')
    def today(request):
        return adapter.today(request.auth)

    @app.route('GET', BASE + '/schedule')
    def schedule(request):
        try:
            days = int(request.query.get('days', ['14'])[0])
        except (TypeError, ValueError, IndexError):
            raise ApiError(400, 'INVALID_DAYS', 'days must be an integer')
        return adapter.schedule(request.auth, days)

    def command_handler(name):
        def command(request):
            if not isinstance(request.json, dict):
                raise ApiError(400, 'INVALID_BODY', 'Expected a JSON object')
            return adapter.command(name, request.json, request.auth)
        return command

    for name in sorted(COMMANDS):
        app.route('POST', BASE + '/schedule/' + name)(command_handler(name))

    @app.route('GET', BASE + '/calendar')
    def calendar(request):
        return adapter.projection('read', request.auth)

    @app.route('POST', BASE + '/calendar/reconcile')
    def reconcile(request):
        if request.json not in (None, {}):
            raise ApiError(400, 'HOST_CALENDAR_ONLY', 'Calendar target and identity are host-bound')
        return adapter.projection('reconcile', request.auth)
