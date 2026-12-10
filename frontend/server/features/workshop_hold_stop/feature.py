"""Mount-v1 routes; all state and effects go through the host's U17 port."""
from server.shared.workshop_control import WorkshopError


def build_runtime_console(snapshot):
    """Normalize any authoritative workshop snapshot into a Seam-5 Runtime Console.

    Preserves native ``runtime_console`` when supplied by ``NativeWorkshop`` and
    truthfully derives the same contract from ``WorkshopControl`` snapshots,
    leaving unknown fields as ``None`` (never hardcoded demo numbers).
    """
    if isinstance(snapshot, dict) and isinstance(snapshot.get('runtime_console'), dict):
        return snapshot['runtime_console']
    if not isinstance(snapshot, dict):
        return None
    tasks = snapshot.get('tasks') if isinstance(snapshot.get('tasks'), list) else []
    workers = snapshot.get('workers') if isinstance(snapshot.get('workers'), list) else []
    attempts = snapshot.get('attempts') if isinstance(snapshot.get('attempts'), list) else []
    claims = snapshot.get('claims') if isinstance(snapshot.get('claims'), list) else []
    events = snapshot.get('events') if isinstance(snapshot.get('events'), list) else []
    holds = snapshot.get('holds') if isinstance(snapshot.get('holds'), list) else []
    active_holds = {h.get('task_id'): h for h in holds if isinstance(h, dict) and h.get('active') is True}
    attempts_by_id = {a.get('attempt_id'): a for a in attempts if isinstance(a, dict) and a.get('attempt_id')}
    workers_by_id = {w.get('attempt_id'): w for w in workers if isinstance(w, dict) and w.get('attempt_id')}

    active_workers = []
    seat_counts = {}
    locks = []
    for c in claims:
        if not isinstance(c, dict):
            continue
        owner = c.get('owner_ref')
        worker = workers_by_id.get(owner) or {}
        locks.append({
            'owner_ref': owner,
            'task_id': worker.get('task_id'),
            'seat': worker.get('seat') or worker.get('executor'),
            'resource': c.get('resource') or c.get('resource_key') or 'UNKNOWN',
            'units': c.get('units'),
            'environment_id': worker.get('environment_id'),
            'held': True,
        })

    for w in workers:
        if not isinstance(w, dict):
            continue
        state = w.get('state')
        quiet = w.get('quiet')
        if quiet is not True and state not in ('EXITED', 'FAILED', 'CANCELLED', 'SUPERSEDED'):
            seat = w.get('seat') or w.get('executor')
            seat_key = seat or 'UNKNOWN'
            seat_counts[seat_key] = seat_counts.get(seat_key, 0) + 1
            active_workers.append({
                'attempt_id': w.get('attempt_id'),
                'task_id': w.get('task_id'),
                'parent_task_id': w.get('parent_task_id'),
                'seat': seat,
                'state': state,
                'quiet': quiet,
                'stop_requested': w.get('stop_requested') is True or state == 'CANCEL_REQUESTED',
                'admission_held': w.get('admission_held') is True or (w.get('task_id') in active_holds),
                'environment_id': w.get('environment_id'),
                'node_id': w.get('node_id'),
                'window_id': w.get('window_id'),
                'model': w.get('model'),
                'activity': w.get('activity'),
                'locks': [l for l in locks if l['owner_ref'] == w.get('attempt_id')],
                'log_refs': list(w.get('log_refs') or []),
                'result_links': [{'ref': r, 'attempt_id': w.get('attempt_id'), 'verification': None} for r in (w.get('output_refs') or [])],
            })

    task_tree = []
    waiting_takeover = []
    failures = []
    cancellations = []
    queues = []
    all_logs = []
    all_results = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        spec = t.get('spec') if isinstance(t.get('spec'), dict) else {}
        tid = spec.get('task_id')
        aid = t.get('current_attempt_id')
        att = attempts_by_id.get(aid) or {}
        worker = workers_by_id.get(aid) or {}
        hold_row = active_holds.get(tid)
        admission_held = t.get('admission_held') is True or hold_row is not None
        hold_reason = t.get('hold_reason') or (hold_row.get('reason') if hold_row else None)
        stop_requested = t.get('stop_requested') is True or t.get('state') in ('CANCEL_REQUESTED', 'CANCELLED') or att.get('state') in ('CANCEL_REQUESTED', 'CANCELLED', 'STOPPING')
        phase = att.get('state')
        seat = t.get('seat') or worker.get('seat') or worker.get('executor') or att.get('runner_ref')
        env_id = t.get('environment_id') or worker.get('environment_id')
        node_id = t.get('node_id') or worker.get('node_id')
        window_id = t.get('window_id') or worker.get('window_id')
        t_locks = [l for l in locks if l['owner_ref'] == aid]
        t_logs = list(t.get('log_refs') or worker.get('log_refs') or [])
        t_results = list(t.get('result_links') or [{'ref': r, 'attempt_id': aid, 'verification': None} for r in (att.get('result_refs') or worker.get('output_refs') or [])])
        takeover = t.get('takeover') or worker.get('takeover')
        failure = t.get('failure') or (
            {'kind': 'failed', 'error': None, 'attempt_id': aid}
            if phase == 'FAILED' or t.get('state') == 'BLOCKED' and not admission_held else None
        )
        cancellation = t.get('cancellation') or (
            {'stop_requested': True, 'confirmed': phase == 'CANCELLED' or t.get('state') == 'CANCELLED' or att.get('quiet') is True, 'quiet': att.get('quiet'), 'phase': phase, 'reason': None, 'attempt_id': aid}
            if stop_requested else None
        )
        queued = t.get('queued') if isinstance(t.get('queued'), bool) else (
            t.get('state') in ('PLANNED', 'READY') or admission_held or phase == 'RESERVED'
        )
        t_events = [e for e in events if isinstance(e, dict) and e.get('task_id') == tid]
        activity = t.get('activity') or worker.get('activity') or (
            {'attempt_id': aid, 'phase': phase, 'quiet': att.get('quiet'), 'active': phase in ('RESERVED', 'STARTING', 'RUNNING', 'STOPPING'),
             'kind': t_events[-1].get('event_type') if t_events else None, 'tool': None, 'summary': None,
             'observed_at': t_events[-1].get('observed_at') if t_events else None}
            if (aid or t_events) else None
        )
        node = {
            'task_id': tid,
            'parent_task_id': t.get('parent_task_id'),
            'child_task_ids': list(t.get('child_task_ids') or []),
            'dependencies': list(spec.get('dependencies') or []),
            'goal': spec.get('goal'),
            'state': t.get('state'),
            'disposition': t.get('native_disposition'),
            'phase': phase,
            'quiet': att.get('quiet'),
            'current_attempt_id': aid,
            'seat': seat,
            'environment_id': env_id,
            'node_id': node_id,
            'window_id': window_id,
            'waiting_reason': t.get('waiting_reason'),
            'admission_held': admission_held,
            'hold_reason': hold_reason,
            'stop_requested': stop_requested,
            'activity': activity,
            'takeover': takeover,
            'failure': failure,
            'cancellation': cancellation,
            'queued': queued,
            'locks': t_locks,
            'log_refs': t_logs,
            'result_links': t_results,
        }
        task_tree.append(node)
        if takeover:
            waiting_takeover.append({'task_id': tid, 'goal': spec.get('goal'), 'seat': seat, 'environment_id': env_id, 'node_id': node_id, 'window_id': window_id, **takeover})
        if failure:
            failures.append({'task_id': tid, 'goal': spec.get('goal'), 'seat': seat, 'environment_id': env_id, 'node_id': node_id, **failure})
        if cancellation:
            cancellations.append({'task_id': tid, 'goal': spec.get('goal'), 'seat': seat, 'environment_id': env_id, 'node_id': node_id, **cancellation})
        if queued:
            queues.append({'task_id': tid, 'goal': spec.get('goal'), 'seat': seat, 'phase': phase, 'waiting_reason': t.get('waiting_reason'), 'admission_held': admission_held, 'hold_reason': hold_reason, 'dependencies': list(spec.get('dependencies') or []), 'environment_id': env_id, 'node_id': node_id})
        for ref in t_logs:
            all_logs.append({'task_id': tid, 'ref': ref})
        for link in t_results:
            all_results.append({'task_id': tid, **link})

    return {
        'repo_id': snapshot.get('repo_id'),
        'revision': snapshot.get('revision'),
        'source': snapshot.get('source'),
        'observed_at': snapshot.get('observed_at'),
        'disconnect_policy': 'client_disconnect_preserves_workers',
        'seat_occupancy': {
            'occupied': len(active_workers),
            'capacity': None,
            'resource_capacities': None,
            'by_seat': [{'seat': s, 'occupied': c, 'capacity': None} for s, c in sorted(seat_counts.items())],
        },
        'task_tree': task_tree,
        'active_workers': active_workers,
        'waiting_takeover': waiting_takeover,
        'failures': failures,
        'cancellations': cancellations,
        'queues': queues,
        'locks': locks,
        'links': {'logs': all_logs, 'results': all_results},
    }


def register(app):
    from server.shared.transport import ApiError

    def _require_workshop_scope(request):
        profiles = app.services.get('mimi_profiles')
        if profiles is not None:
            profiles.scope(request.auth)
            return
        if app.services.get('workshop_control') is None:
            raise ApiError(503, 'WORKSHOP_BINDING_UNAVAILABLE', 'Trusted profile host is not configured')
        auth = getattr(request, 'auth', None) or {}
        if not auth.get('authenticated') or not auth.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted workshop identity required')

    @app.route('GET', '/api/features/workshop_hold_stop/binding')
    def binding(request):
        _require_workshop_scope(request)
        setup = app.services.get('workshop_setup')
        if not isinstance(setup, dict):
            raise ApiError(503, 'WORKSHOP_BINDING_UNAVAILABLE', 'Trusted workshop setup is not configured')
        return {'configured': setup.get('configured') is True,
                'repo_id': setup.get('repo_id') if setup.get('configured') is True else None,
                'reason': setup.get('reason')}

    @app.route('GET', '/api/features/workshop_hold_stop/request-status')
    def request_status(request):
        if set(request.query) != {'operation','task_id','request_key'} or any(len(v)!=1 or not v[0] for v in request.query.values()):
            raise ApiError(400,'INVALID_REQUEST','Operation, task and request key required')
        _require_workshop_scope(request)
        setup=app.services.get('workshop_setup') or {}
        if setup.get('configured') is not True or not setup.get('repo_id'):
            raise ApiError(503,'WORKSHOP_BINDING_UNAVAILABLE','Trusted workspace is not configured')
        return call(request,'workshop_request_status',{'repo_id':setup['repo_id'],**{k:v[0] for k,v in request.query.items()}})

    def call(request, operation, payload):
        port = app.services.get('workshop_control')
        if port is None:
            raise ApiError(503, 'WORKSHOP_UNAVAILABLE', '可信工坊控制宿主尚未连接')
        try:
            return port.call(operation, payload, request.auth)
        except WorkshopError as error:
            raise ApiError(error.status, error.code, str(error), error.details) from error

    @app.route('GET', '/api/features/workshop_hold_stop/snapshot')
    def snapshot(request):
        return call(request, 'snapshot', {'repo_id': (request.query.get('repo_id') or [''])[0]})

    @app.route('GET', '/api/features/workshop_hold_stop/console')
    def runtime_console(request):
        repo_id = (request.query.get('repo_id') or [''])[0]
        if not repo_id:
            _require_workshop_scope(request)
            setup = app.services.get('workshop_setup') or {}
            if setup.get('configured') is True and setup.get('repo_id'):
                repo_id = setup['repo_id']
        snap = call(request, 'snapshot', {'repo_id': repo_id})
        return {
            'repo_id': snap.get('repo_id', repo_id),
            'revision': snap.get('revision'),
            'console': build_runtime_console(snap),
            'snapshot': snap,
        }

    @app.route('GET', '/api/features/workshop_hold_stop/events')
    def events(request):
        try:
            payload = {key: (request.query.get(key) or [default])[0] for key, default in
                       [('repo_id', ''), ('after_seq', '0'), ('limit', '100')]}
            payload['after_seq'], payload['limit'] = int(payload['after_seq']), int(payload['limit'])
        except ValueError as error:
            raise ApiError(400, 'INVALID_QUERY', '事件序号与上限需要整数') from error
        return call(request, 'events', payload)

    # Explicit feature-owned browser routes, registered here rather than claimed
    # to be existing upstream HTTP endpoints.
    for operation in ('hold', 'resume', 'stop', 'inspect', 'release'):
        def handler(request, operation=operation):
            payload = request.json
            if not isinstance(payload, dict):
                raise ApiError(400, 'INVALID_CONTROL_REQUEST', 'Expected a JSON object')
            tid = payload.get('task_id')
            if not isinstance(tid, str) or not tid.strip() or tid.strip() in ('*', 'all'):
                raise ApiError(400, 'INVALID_TARGET', 'Explicit task_id required')
            if operation in ('stop', 'inspect', 'release'):
                aid = payload.get('attempt_id')
                if not isinstance(aid, str) or not aid.strip() or aid.strip() in ('*', 'all'):
                    raise ApiError(400, 'INVALID_TARGET', 'Explicit attempt_id required')
            return call(request, operation, payload)
        app.route('POST', '/api/features/workshop_hold_stop/' + operation)(handler)
