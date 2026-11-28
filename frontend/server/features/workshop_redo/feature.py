"""Browser adapter only. U17 owns the trusted workshop control host binding."""
import re
from server.shared.transport import ApiError

PREFIX = '/api/features/workshop_redo'


def _scope_from_identity(identity):
    return {
        'principal': identity.get('principal'),
        'profile': identity.get('profile'),
    }


def _derive_stage(row, attempt=None):
    if isinstance(row.get('stage'), str) and row['stage']:
        return row['stage']
    del_receipt = row.get('delivery_receipt')
    if isinstance(del_receipt, dict) and del_receipt.get('delivered') is True:
        return 'Delivered'
    acc_proof = row.get('acceptance_proof')
    if isinstance(acc_proof, dict) and acc_proof.get('accepted') is True:
        return 'Accepted'
    state = str(row.get('state') or '')
    if state == 'ACCEPTED':
        return 'Accepted'
    if attempt is not None and attempt.get('quiet') is True:
        return 'Consumed' if row.get('result_links') else 'Routed'
    if attempt is not None or row.get('current_attempt_id'):
        return 'Routed'
    return 'Durable'


def _project_snapshot(data, identity):
    if not isinstance(data, dict):
        return data
    scope = data.get('scope') if isinstance(data.get('scope'), dict) else _scope_from_identity(identity)
    revision = data.get('revision')
    attempts_by_id = {
        a.get('attempt_id'): a
        for a in (data.get('attempts') or ())
        if isinstance(a, dict) and a.get('attempt_id')
    }
    events = data.get('events') if isinstance(data.get('events'), list) else None
    task_last_seq = {}
    if events is not None:
        for ev in events:
            if isinstance(ev, dict) and ev.get('task_id') and isinstance(ev.get('seq'), int):
                task_last_seq[ev['task_id']] = max(task_last_seq.get(ev['task_id'], 0), ev['seq'])

    out = dict(data)
    out.setdefault('scope', scope)
    if events is not None:
        max_seq = max((e.get('seq', 0) for e in events if isinstance(e, dict) and isinstance(e.get('seq'), int)), default=0)
        out.setdefault('cursor_seq', max_seq)
    else:
        out.setdefault('cursor_seq', 0)

    if isinstance(data.get('tasks'), list):
        projected_tasks = []
        for row in data['tasks']:
            if not isinstance(row, dict):
                projected_tasks.append(row)
                continue
            spec = row.get('spec') if isinstance(row.get('spec'), dict) else {}
            tid = row.get('task_id') or spec.get('task_id')
            aid = row.get('attempt_id') or row.get('current_attempt_id')
            att = attempts_by_id.get(aid)
            item = dict(row)
            item.setdefault('scope', scope)
            item.setdefault('group_id', None)
            item.setdefault('session_id', None)
            item.setdefault('message_id', None)
            item.setdefault('task_id', tid)
            item.setdefault('attempt_id', aid)
            item.setdefault('revision', revision)
            item.setdefault('seq', task_last_seq.get(tid, 0))
            item.setdefault('acceptance_proof', None)
            item.setdefault('delivery_receipt', None)
            item['stage'] = _derive_stage(item, att)
            projected_tasks.append(item)
        out['tasks'] = projected_tasks

    if events is not None:
        task_index = {
            t.get('task_id'): t
            for t in out.get('tasks', ())
            if isinstance(t, dict) and t.get('task_id')
        }
        projected_events = []
        for idx, ev in enumerate(events, 1):
            if not isinstance(ev, dict):
                projected_events.append(ev)
                continue
            tid = ev.get('task_id')
            t_meta = task_index.get(tid) or {}
            item = dict(ev)
            item.setdefault('scope', scope)
            item.setdefault('group_id', t_meta.get('group_id'))
            item.setdefault('session_id', t_meta.get('session_id'))
            item.setdefault('message_id', t_meta.get('message_id'))
            item.setdefault('task_id', tid)
            item.setdefault('attempt_id', ev.get('attempt_id') or t_meta.get('attempt_id'))
            item.setdefault('revision', t_meta.get('revision', revision))
            item.setdefault('seq', idx)
            item.setdefault('stage', t_meta.get('stage'))
            item.setdefault('acceptance_proof', None)
            item.setdefault('delivery_receipt', t_meta.get('delivery_receipt'))
            projected_events.append(item)
        out['events'] = projected_events
    return out


def register(app):
    def call(request, operation, payload):
        identity = request.auth
        if not identity.get('authenticated') or not identity.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted workshop identity required')
        control = app.services.get('workshop_control')
        if control is None or not callable(getattr(control, 'call', None)):
            raise ApiError(503, 'WORKSHOP_UNAVAILABLE', 'U17 workshop control is not bound')
        repo_id = app.services.get('workshop_redo_repo_id')
        if not isinstance(repo_id, str) or not repo_id:
            raise ApiError(503, 'WORKSHOP_REPO_UNBOUND', 'Host workshop repository is not configured')
        try:
            return control.call(operation, dict(payload, repo_id=repo_id), identity)
        except ApiError:
            raise
        except Exception as error:
            if hasattr(error, 'status') and hasattr(error, 'code'):
                raise ApiError(error.status, error.code, str(error)) from error
            if isinstance(error, PermissionError):
                raise ApiError(403, 'WORKSHOP_FORBIDDEN', str(error)) from error
            if isinstance(error, (ValueError, TypeError)):
                raise ApiError(400, 'INVALID_REQUEST', str(error)) from error
            if isinstance(error, (ConnectionError, TimeoutError, OSError)):
                raise ApiError(503, 'CONTROL_UNAVAILABLE',
                               'Control acknowledgement unavailable; continue with the same request_key') from error
            raise

    @app.route('GET', PREFIX + '/tasks')
    def tasks(request):
        data = call(request, 'workshop_redo.tasks', {})
        return _project_snapshot(data, request.auth)

    @app.route('GET', PREFIX + '/events')
    def events(request):
        allowed_q = {'after_seq', 'limit', 'group_id', 'session_id', 'task_id'}
        if set(request.query) - allowed_q:
            raise ApiError(400, 'INVALID_QUERY', 'Unexpected event query parameter')
        for k, v in request.query.items():
            if len(v) != 1 or not v[0]:
                raise ApiError(400, 'INVALID_QUERY', 'Invalid query parameter value')
        raw_after = request.query.get('after_seq', ['0'])[0]
        raw_limit = request.query.get('limit', ['100'])[0]
        if not re.fullmatch(r'0|[1-9][0-9]*', raw_after) or not re.fullmatch(r'[1-9][0-9]*', raw_limit):
            raise ApiError(400, 'INVALID_QUERY', 'after_seq and limit must be integers')
        after_seq = int(raw_after)
        limit = int(raw_limit)
        if limit < 1 or limit > 1000:
            raise ApiError(400, 'INVALID_QUERY', 'limit must be between 1 and 1000')
        raw_events = call(request, 'events', {'after_seq': after_seq, 'limit': limit})
        scope = raw_events.get('scope') if isinstance(raw_events, dict) and isinstance(raw_events.get('scope'), dict) else _scope_from_identity(request.auth)
        items = raw_events.get('events') if isinstance(raw_events, dict) and isinstance(raw_events.get('events'), list) else []
        group_id = request.query.get('group_id', [None])[0]
        session_id = request.query.get('session_id', [None])[0]
        task_id = request.query.get('task_id', [None])[0]
        normalized = []
        for idx, ev in enumerate(items, 1):
            if not isinstance(ev, dict):
                continue
            seq_val = ev.get('seq') if isinstance(ev.get('seq'), int) else idx
            if seq_val <= after_seq and all(isinstance(x.get('seq'), int) for x in items if isinstance(x, dict)):
                continue
            item = dict(ev)
            item.setdefault('scope', scope)
            item.setdefault('group_id', None)
            item.setdefault('session_id', None)
            item.setdefault('message_id', None)
            item.setdefault('task_id', None)
            item.setdefault('attempt_id', None)
            item.setdefault('revision', raw_events.get('revision') if isinstance(raw_events, dict) else None)
            item['seq'] = seq_val
            item.setdefault('stage', None)
            item.setdefault('acceptance_proof', None)
            item.setdefault('delivery_receipt', None)
            if group_id is not None and item.get('group_id') != group_id:
                continue
            if session_id is not None and item.get('session_id') != session_id:
                continue
            if task_id is not None and item.get('task_id') != task_id:
                continue
            normalized.append(item)
        cursor_seq = raw_events.get('cursor_seq') if isinstance(raw_events, dict) and isinstance(raw_events.get('cursor_seq'), int) else (
            normalized[-1]['seq'] if normalized else after_seq
        )
        next_seq = normalized[-1]['seq'] if normalized else after_seq
        return {
            'events': normalized[:limit],
            'after_seq': after_seq,
            'next_seq': next_seq,
            'cursor_seq': cursor_seq,
            'has_more': bool(raw_events.get('has_more')) if isinstance(raw_events, dict) and 'has_more' in raw_events else len(normalized) > limit,
            'revision': raw_events.get('revision') if isinstance(raw_events, dict) else None,
            'scope': scope,
            'source': raw_events.get('source') if isinstance(raw_events, dict) else None,
        }

    @app.route('GET', PREFIX + '/request-status')
    def request_status(request):
        if set(request.query) != {'operation','task_id','request_key'} or any(len(v)!=1 or not v[0] for v in request.query.values()):
            raise ApiError(400,'INVALID_REQUEST','Operation, task and request key required')
        return call(request,'workshop_request_status',{k:v[0] for k,v in request.query.items()})

    def mutation(request, operation):
        if not isinstance(request.json, dict):
            raise ApiError(400, 'INVALID_REQUEST', 'Expected a JSON object')
        payload = request.json
        allowed = {'task_id', 'attempt_id', 'request_key', 'expected_version'}
        if operation.endswith('.redo'):
            allowed |= {'runner_ref', 'task_spec'}
        if set(payload) - allowed:
            raise ApiError(400, 'INVALID_REQUEST', 'Unexpected control fields')
        if not isinstance(payload.get('task_id'), str) or not payload['task_id']:
            raise ApiError(400, 'TASK_REQUIRED', 'A native task_id is required')
        if not isinstance(payload.get('request_key'), str) or not payload['request_key']:
            raise ApiError(400, 'REQUEST_KEY_REQUIRED', 'A stable request_key is required')
        return call(request, operation, payload)

    @app.route('POST', PREFIX + '/redo')
    def redo(request):
        return mutation(request, 'workshop_redo.redo')

    @app.route('POST', PREFIX + '/collect')
    def collect(request):
        return mutation(request, 'workshop_redo.collect')
