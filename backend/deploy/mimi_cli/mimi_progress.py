"""Read-only projection of native managed work, fenced by C1 authority."""
import re
from assisthub_core.ui26_profiles import ProfileError
from server.shared.transport import ApiError
from mimi_orchestration.contracts import stable_id

_NATIVE_RESULT = re.compile(r'^(?:mimi|exec)-[0-9a-f]{32}:result$')
_ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_REASONS = {'WAIT_INPUT', 'WAIT_DEPENDENCY', 'WAIT_PROVIDER', 'WAIT_CAPABILITY', 'WAIT_HOLD',
            'WAIT_RESOURCE', 'WAIT_ENVIRONMENT', 'RECONCILING', 'RECEIPT_CONFLICT'}
_DISPOSITIONS = {'OPEN', 'SATISFIED', 'CANCELLED'}


def _identifier(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def install_managed_progress(app, *, core_host, profile_host, kernel, loop, principal, core_profile):
    """Install GET readback; cleanup removes only this route, never native work."""
    scope = (principal, core_profile)
    if profile_host.services[scope].store is not core_host.store:
        raise ValueError('progress_store_mismatch')
    path = '/api/features/mimi_progress/sessions/<session_id>'
    active = [True]

    @app.route('GET', path)
    def read(request):
        if not active[0]:
            raise ApiError(503, 'PROGRESS_UNAVAILABLE', 'Progress reader closed')
        identity, sid = request.auth, request.params['session_id']
        if profile_host.scope(identity) != scope:
            raise ApiError(403, 'PROFILE_UNAVAILABLE', 'Profile scope unavailable')
        route = profile_host.call(identity, 'resolve', sid)
        service, port = profile_host.services[scope], profile_host.ports[scope]
        native = kernel.runner._mimi_orchestration.runtime
        # Snapshot under the native host mutex. No Core lock spans native I/O.
        with native.store.lock:
            tasks = native.store.all('tasks')
            results = native.store.all('results')
            attempts = native.store.all('attempts')
            events = native.store.all('events')
        rows = []
        for task in tasks:
            ref = task.get('ui26_turn_ref')
            if not isinstance(ref, dict) or set(ref) != {'scope', 'operation_id'} or ref['scope'] != list(scope):
                continue
            tid, oid = _identifier(task.get('task_id')), _identifier(ref.get('operation_id'))
            if not tid or not oid:
                continue
            try:
                descriptor = service.validate_operation(port, oid)
            except ProfileError:
                continue
            if descriptor['route_id'] != route['route_id']:
                continue
            projected = []
            task_attempts = {a.get('attempt_id'): a for a in attempts if a.get('task_id') == tid and _identifier(a.get('attempt_id'))}
            for result in results:
                rid = _identifier(result.get('result_id'))
                if result.get('task_id') != tid or not rid:
                    continue
                valid, verified = result.get('valid'), result.get('verified')
                verification = ('invalid' if valid is False else 'verified' if valid is True and verified is True
                                else 'unverified' if valid is True and verified is False else 'unknown')
                reference = result.get('result_ref')
                attempt_id, receipt_id = result.get('attempt_id'), result.get('receipt_id')
                attempt_for_result = task_attempts.get(attempt_id)
                matching = []
                if attempt_for_result and attempt_for_result.get('native_ref') is not None and isinstance(receipt_id, str) and receipt_id and reference:
                    for event in events:
                        if (event.get('kind') != 'execution_finished' or event.get('attempt_id') != attempt_id
                                or event.get('native_ref') != attempt_for_result.get('native_ref')
                                or event.get('receipt_id') != receipt_id or event.get('result_ref') != reference
                                or event.get('basis') != result.get('basis')
                                or (event.get('result_id') or stable_id(attempt_id, receipt_id)) != rid):
                            continue
                        receipt = event.get('receipt')
                        entries = receipt.get('results') if isinstance(receipt, dict) else None
                        if isinstance(entries, list) and entries and all(isinstance(e, dict) and isinstance(e.get('summary'), str) for e in entries):
                            matching.append([e['summary'] for e in entries])
                summaries = matching[0] if matching and all(x == matching[0] for x in matching) else None
                receipt_state = 'available' if summaries is not None else 'conflict' if matching else 'missing'
                is_current = (None if not attempt_id or not task.get('current_attempt') else
                              attempt_id == task['current_attempt'] and
                              (task.get('result_id') is None or task.get('result_id') == rid))
                projected.append({'result_id': rid, 'current': is_current, 'receipt_state': receipt_state,
                                  'summaries': summaries, 'result_ref': reference if isinstance(reference, str) and _NATIVE_RESULT.fullmatch(reference) else None,
                                  'verification': verification})
            current = next((r for r in projected if r['result_id'] == task.get('result_id')), None)
            attempt = next((a for a in attempts if a.get('attempt_id') == task.get('current_attempt') and a.get('task_id') == tid), None)
            phase = attempt.get('phase') if attempt else None
            if phase not in {'RESERVED', 'RUNNING', 'STOPPING', 'TERMINAL', 'RECONCILING'}:
                phase = 'unknown'
            verified = bool(current and current['verification'] == 'verified' and task.get('disposition') == 'SATISFIED')
            rows.append({'task_id': tid, 'goal': task.get('goal') if isinstance(task.get('goal'), str) else None, 'operation_id': oid,
                         'state': 'verified' if verified else task.get('disposition') if task.get('disposition') in _DISPOSITIONS - {'SATISFIED'} else 'unknown',
                         'phase': phase, 'admission_held': task.get('admission_held') is True,
                         'waiting_reason': task.get('waiting_reason') if task.get('waiting_reason') in _REASONS or task.get('waiting_reason') is None else 'UNKNOWN',
                         'approval': 'unknown', 'results': projected})
        # Resolve again after native reads/operation validation, rejecting rotation or revocation races.
        if profile_host.scope(identity) != scope or profile_host.call(identity, 'resolve', sid) != route:
            raise ApiError(409, 'SESSION_CHANGED', 'Session changed; refresh progress')
        return {'session_id': route['native_sid'], 'tasks': rows}

    def cleanup():
        active[0] = False
        app.routes[:] = [r for r in app.routes if not (r[0] == 'GET' and r[1] == path and r[3] is read)]
    return cleanup
