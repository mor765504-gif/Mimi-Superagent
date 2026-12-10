"""Today projection over real Core tools; no lab persistence or implicit identity."""
from datetime import datetime, timezone
from urllib.parse import quote
from server.shared.transport import ApiError

READS = {'get_brief', 'get_schedule'}
COMMANDS = {'record_event', 'confirm_event', 'cancel_event', 'plan_schedule', 'move_day_plan'}
IDENTITY_FIELDS = {'owner', 'owner_ref', 'principal', 'profile', 'scope', 'identity', 'auth'}


def identity_key(identity):
    principal, profile = identity.get('principal'), identity.get('profile')
    if identity.get('authenticated') is not True or not isinstance(principal,str) or not principal.strip():
        raise ApiError(401, 'AUTH_REQUIRED', 'Trusted principal required')
    if profile is not None and not isinstance(profile,str):
        raise ApiError(403, 'INVALID_PROFILE', 'Profile must be a trusted stable identifier')
    return principal, profile or ''


class BoundCoreTools:
    """Host bindings are ToolContexts for distinct authorized Core stores.

    Core tasks/events are store-scoped, not row-owner-scoped. A shared Core store
    must only be bound to identities authorized for that entire store.
    """
    def __init__(self, contexts):
        self.contexts = dict(contexts)

    def call(self, name, payload, identity):
        from assisthub_core.tools.registry import call_tool
        context = self.contexts.get(identity_key(identity))
        if context is None:
            raise ApiError(403, 'CORE_SCOPE_DENIED', 'No authorized Core binding')
        return call_tool(name, payload, context)


class SocketCoreTools:
    """Concrete native CoreClient bridge; no invented HTTP tool endpoint."""
    def __init__(self, clients):
        self.clients = dict(clients)

    def call(self, name, payload, identity):
        client = self.clients.get(identity_key(identity))
        if client is None:
            raise ApiError(403, 'CORE_SCOPE_DENIED', 'No authorized Core socket')
        return client.tool(name, payload)


class HermesMorningJob:
    """Read an explicitly host-bound job through Hermes' actual GET /api/jobs/id.

    Job mutation belongs to U22. No name matching or default 08:00 schedule.
    Headers are supplied by the host, never request headers from the browser.
    """
    def __init__(self, transport, bindings, clock=None):
        self.transport, self.bindings = transport, dict(bindings)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def read(self, identity):
        binding = self.bindings.get(identity_key(identity))
        if binding is None:
            raise ApiError(503, 'JOB_UNAVAILABLE', 'Morning job binding is unavailable')
        job_id = str(binding['job_id'])
        result = self.transport.request(binding['service'], '/api/jobs/' + quote(job_id, safe=''),
                                        headers=binding.get('headers'))
        job = result.get('job')
        if not isinstance(job, dict) or str(job.get('id', job.get('job_id'))) != job_id:
            raise ApiError(502, 'INVALID_JOB', 'Job identity does not match the host binding')
        # Retain native schedule/timezone/weekend/next_run fields without interpreting cron.
        return {'status': 'ok', 'as_of': self.clock().isoformat(), 'job_id': job_id, 'job': job}


class CalendarProjection:
    """Real existing gcal desired_events/reconcile with host-bound state and client.

    Binding values: load(), client, identity_provider(client), persist(state).
    The existing adapter owns its durable sidecar; lab never stores calendar data.
    """
    def __init__(self, bindings, clock=None):
        self.bindings = dict(bindings)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def call(self, operation, schedule, identity):
        from adapters.gcal_projection.projection import desired_events, reconcile
        binding = self.bindings.get(identity_key(identity))
        if binding is None:
            raise ApiError(503, 'CALENDAR_UNAVAILABLE', 'Calendar projection is not bound')
        state = binding['load']()
        if operation == 'reconcile':
            result = reconcile(state, desired_events(schedule), binding['client'], self.clock(),
                               identity_provider=binding['identity_provider'], persist=binding['persist'])
            binding['persist'](state)
            return dict(result, binding=state.get('binding'), events=state.get('events'),
                        as_of=self.clock().isoformat())
        if operation == 'read':
            return {k: state.get(k) for k in ('binding', 'events', 'drift', 'unknown', 'pending', 'recovery')}
        raise ApiError(400, 'INVALID_OPERATION', 'Unknown calendar operation')


def unavailable(error, as_of=None):
    return {'status': 'unavailable', 'as_of': as_of, 'error': str(error)}


def section(response, as_of=None):
    if not isinstance(response, dict):
        return unavailable('source returned no object', as_of)
    return {**response, 'status': response.get('status', 'unknown'),
            'as_of': response.get('as_of', as_of)}


class BriefAdapter:
    def __init__(self, core=None, feed=None, goals=None, job=None, calendar=None, clock=None):
        self.core, self.feed, self.goals, self.job, self.calendar = core, feed, goals, job, calendar
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def tool(self, name, payload, identity):
        identity_key(identity)
        if name not in READS | COMMANDS:
            raise ApiError(400, 'INVALID_OPERATION', 'Operation is not owned by U03')
        if not isinstance(payload, dict) or IDENTITY_FIELDS & payload.keys():
            raise ApiError(400, 'HOST_IDENTITY_ONLY', 'Identity is host-bound')
        if self.core is None:
            raise ApiError(503, 'CORE_UNAVAILABLE', 'Core tools are not configured')
        result = self.core.call(name, payload, identity)
        if not isinstance(result, dict):
            raise ApiError(502, 'INVALID_CORE_RESPONSE', 'Expected a Core tool response')
        if result.get('status') == 'unavailable':
            error = str(result.get('error') or 'Core unavailable')
            if name in COMMANDS and error.startswith('bad_request: '):
                raise ApiError(400, 'INVALID_BODY', error.removeprefix('bad_request: '))
            raise ApiError(503, 'CORE_UNAVAILABLE', error, result)
        return result

    def _read(self, provider, identity):
        if provider is None:
            return unavailable('provider not bound')
        try:
            return section(provider.read(identity))
        except Exception as error:
            return unavailable(error)

    def today(self, identity):
        identity_key(identity)
        try:
            brief = self.tool('get_brief', {}, identity)
        except Exception as error:
            # tool() retains the native unavailable envelope in ApiError.details.
            # Keep its source clock/error instead of replacing it with a new read.
            details = error.details if isinstance(error, ApiError) else None
            brief = details if isinstance(details, dict) and details.get('status') == 'unavailable' else unavailable(error)
        data = brief.get('data')
        if not isinstance(data, dict):
            if brief.get('status') != 'unavailable':
                brief = unavailable('Core brief returned no data object', brief.get('as_of'))
            data = {}
        result = {k: data.get(k) for k in ('date', 'weekday', 'timezone', 'revision', 'notification')}
        result.update(as_of=brief.get('as_of'), status=brief.get('status', 'unknown'))
        if brief.get('status') == 'unavailable':
            result['error'] = brief.get('error')
        for name in ('tasks', 'waiting', 'schedule', 'actions'):
            result[name] = ({'status': 'unavailable', 'error': brief.get('error'), 'as_of': brief.get('as_of')}
                            if brief.get('status') == 'unavailable'
                            else section(data.get(name), brief.get('as_of')))
        result.update(feed=self._read(self.feed, identity), goals=self._read(self.goals, identity),
                      morning=self._read(self.job, identity))
        return result

    def schedule(self, identity, days=14):
        return self.tool('get_schedule', {'days': max(1, min(int(days), 90))}, identity)

    def command(self, name, payload, identity):
        if name not in COMMANDS:
            raise ApiError(400, 'INVALID_OPERATION', 'Operation is not owned by U03')
        # Preserve applied=False, conflicts and native version semantics exactly.
        return self.tool(name, payload, identity)

    def projection(self, operation, identity):
        identity_key(identity)
        if self.calendar is None:
            raise ApiError(503, 'CALENDAR_UNAVAILABLE', 'Calendar projection is not configured')
        schedule = self.schedule(identity)['data'] if operation == 'reconcile' else None
        return self.calendar.call(operation, schedule, identity)


class GoalsSummary:
    """Actual U23 GoalsService.call('summary', {}, identity) consumer."""
    def __init__(self, service, clock=None):
        self.service = service
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def read(self, identity):
        identity_key(identity)
        summary = self.service.call('summary', {}, identity)
        items = []
        for goal in summary['goals']:
            progress = goal['progress']
            items.append({**goal, 'remaining_steps': progress['total'] - progress['completed']})
        return {**summary, 'items': items, 'status': 'ok' if items else 'empty',
                'as_of': self.clock().isoformat()}


class RoutineMorningJob:
    """Actual U22 RoutineService get/result consumer with host-selected job."""
    def __init__(self, service, bindings, clock=None):
        self.service, self.bindings = service, dict(bindings)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def read(self, identity):
        binding = self.bindings.get(identity_key(identity))
        if binding is None:
            raise ApiError(503, 'JOB_UNAVAILABLE', 'Morning job binding is unavailable')
        payload = {k: binding[k] for k in ('provider', 'job_id')}
        routine = self.service.call('get', payload, identity)
        job = {**routine, 'id': routine['job_id']}
        result = None
        if routine.get('last_result_ref') and routine.get('runs'):
            result = self.service.call('result', {**payload, 'run_id': routine['runs'][0]['run_id']}, identity)
            job['last_output'] = result['result']['text']
        return {'status': routine.get('status', 'ok'), 'job_id': routine['job_id'], 'job': job,
                'as_of': self.clock().isoformat(), 'result': result}
