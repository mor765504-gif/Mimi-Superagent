"""I0 integration snippet: bind to the existing Store, never open a second one."""
from assisthub_core.goals import GoalsService


def bind_goals(app, core_host):
    app.services['mimi_goals'] = GoalsService(core_host.store)
