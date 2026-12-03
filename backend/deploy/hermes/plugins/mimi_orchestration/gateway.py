"""Gateway-owned assembly. No credentials, transport, database or model defaults."""
import asyncio
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar, copy_context
import hashlib
import hmac
import inspect
import json
from pathlib import Path
import re
import threading
import uuid
import os
import time
import copy
from types import SimpleNamespace


CANONICAL_COLLAB_CONTRACT = 'mimi-ui/1'
CANONICAL_COLLAB_EVENT_TYPES = (
    'collab.plan',
    'collab.task.updated',
    'collab.worker.status',
    'collab.completed',
)
CANONICAL_COLLAB_STATUSES = (
    'idle',
    'thinking',
    'running',
    'done',
    'blocked',
    'wait_auth',
    'sleeping',
    'cancelled',
)
AGENT_STATE_EXPRESSIONS = {
    'idle': 'idle',
    'thinking': 'thinking',
    'running': 'writing',
    'done': 'done',
    'blocked': 'waiting',
    'wait_auth': 'waiting',
    'sleeping': 'sleeping',
    'cancelled': 'sleeping',
}
CANONICAL_COLLAB_TASK_FIELDS = (
    'task_id',
    'attempt_id',
    'run_id',
    'parent_task_id',
    'agent_id',
    'seat_id',
    'agent_name',
    'model',
    'status',
    'summary',
    'detail',
    'progress',
    'completed_count',
    'total_count',
    'avatar_spec',
    'updated_at',
)

_COLLAB_SECRET_PATTERNS = (
    (re.compile(r'\bBearer\s+[A-Za-z0-9._~+/=-]{8,}', re.IGNORECASE), 'Bearer [REDACTED]'),
    (
        re.compile(
            r'\b(password|passwd|pwd|secret|otp|totp|passcode|token|access_token|refresh_token|id_token|session_token|bearer|cookie|cookies|authorization|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&"\',;]+)',
            re.IGNORECASE,
        ),
        r'\1\2[REDACTED]',
    ),
    (re.compile(r'\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,})\b'), '[REDACTED]'),
    (re.compile(r'(https?://)([^/\s:@]+):([^/\s@]+)@', re.IGNORECASE), r'\1'),
)


def strip_collab_secrets(value, *, max_len=None):
    """Strip inline credentials/tokens from human-facing collaboration text."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    for pattern, repl in _COLLAB_SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    if max_len is not None and len(text) > max_len:
        text = text[:max_len]
    return text


def map_canonical_collab_status(task, *, attempt=None, task_events=(), task_results=(), runtime_alive=True):
    """Map authoritative task/attempt/event state into the 8 canonical mimi-ui/1 statuses."""
    from .console_projection import FAILURE_REPAIR_KINDS, TAKEOVER_WAIT_REASONS

    if not isinstance(task, dict):
        return 'blocked'
    disp = str(task.get('disposition') or 'UNKNOWN').upper()
    wr = task.get('waiting_reason')
    repair = task.get('repair_needed') if isinstance(task.get('repair_needed'), dict) else {}
    repair_kind = repair.get('kind')
    phase = attempt.get('phase') if isinstance(attempt, dict) else None
    quiet = attempt.get('quiet') if isinstance(attempt, dict) else None

    if task.get('stop_requested') is True or disp == 'CANCELLED' or phase in ('STOPPING', 'CANCEL_REQUESTED', 'CANCELLED'):
        return 'cancelled'
    if wr in TAKEOVER_WAIT_REASONS or repair_kind in ('waiting_auth', 'auth_required', 'routine_auth_required', 'waiting_user', 'waiting_takeover'):
        return 'wait_auth'

    current_result = next(
        (r for r in task_results if isinstance(r, dict) and r.get('result_id') == task.get('result_id')),
        None,
    )
    if (
        disp in ('FAILED', 'FAILED_ACCEPTANCE')
        or phase == 'FAILED'
        or wr in ('WAIT_CAPABILITY', 'WAIT_ENVIRONMENT', 'WAIT_PROVIDER', 'WAIT_INPUT', 'RECONCILING', 'UNKNOWN')
        or repair_kind in FAILURE_REPAIR_KINDS
        or (current_result is not None and current_result.get('valid') is False)
        or (isinstance(attempt, dict) and not quiet and phase in ('RECONCILING', 'UNKNOWN'))
    ):
        return 'blocked'

    if task.get('admission_held') is True or wr == 'WAIT_HOLD' or phase == 'DEFERRED_QUIET_HOURS':
        return 'sleeping'

    if disp == 'SATISFIED':
        if attempt is None or quiet is True:
            return 'done'
        # Fail-closed rule: NATIVE_AWAITING_QUIET (quiet == False) MUST NEVER map to done.
        return 'running' if runtime_alive else 'blocked'

    if isinstance(attempt, dict) and not quiet:
        if not runtime_alive:
            # Fail-closed on cold reload with dead/offline runtime: never fabricate live spinner.
            return 'blocked'
        if phase in ('RUNNING', 'TERMINAL'):
            return 'running'
        if phase in ('RESERVED', 'BOUND', 'STARTING'):
            return 'thinking'
        return 'blocked'

    if disp == 'OPEN':
        return 'idle'
    return 'blocked'


def build_collab_avatar_spec(status, *, seat_id=None, agent_id=None):
    """Build neutral role/icon descriptor adhering to VNext18 DESIGN_REFERENCE §4."""
    expr = AGENT_STATE_EXPRESSIONS.get(status, 'waiting')
    role_key = str(seat_id or agent_id or '').lower()
    if any(tok in role_key for tok in ('fin', 'finance', 'acct')):
        icon_id, asset_id = 'i-dept-fin', 'finance'
    elif any(tok in role_key for tok in ('law', 'legal')):
        icon_id, asset_id = 'i-dept-law', 'law'
    elif any(tok in role_key for tok in ('sec', 'security')):
        icon_id, asset_id = 'i-dept-sec', 'sec'
    elif any(tok in role_key for tok in ('research', 'search', 'report')):
        icon_id, asset_id = 'i-dept-research', 'report'
    else:
        icon_id, asset_id = 'i-nav-tasks', 'default'

    if seat_id:
        kind, ident = 'seat', seat_id
    elif agent_id:
        kind, ident = 'external_agent', agent_id
    else:
        kind, ident = 'conductor', 'orchestrator'
    return {
        'kind': kind,
        'id': ident,
        'icon_id': icon_id,
        'asset_id': asset_id,
        'expression': expr,
        'state': status,
    }


def _pick_collab_agent_id(task, attempt=None, task_events=()):
    binding = (attempt or {}).get('execution_binding') if isinstance(attempt, dict) else None
    if not isinstance(binding, dict):
        binding = {}
    native_ref = (attempt or {}).get('native_ref') if isinstance(attempt, dict) else None
    if not isinstance(native_ref, dict):
        native_ref = {}
    for candidate in (
        native_ref.get('subagent_id'),
        binding.get('agent_id'),
        native_ref.get('runtime'),
        binding.get('runtime'),
        binding.get('executor_ref'),
        native_ref.get('delegation_id'),
        task.get('agent_id') if isinstance(task, dict) else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def build_canonical_collab_task(
    task,
    *,
    attempt=None,
    task_events=(),
    task_results=(),
    run_id='',
    completed_count=None,
    total_count=None,
    observed_at=None,
    runtime_alive=True,
):
    """Project one orchestration task/attempt into the 16 canonical mimi-ui/1 fields."""
    from .console_projection import (
        _extract_activity,
        _extract_cancellation,
        _extract_failure,
        _extract_takeover,
        sanitize_id,
    )

    task_id = str(task.get('task_id') or '')
    attempt_id = (attempt or {}).get('attempt_id') if isinstance(attempt, dict) else task.get('current_attempt')
    if not isinstance(attempt_id, str) or not attempt_id:
        attempt_id = None
    binding = (attempt or {}).get('execution_binding') if isinstance(attempt, dict) else None
    if not isinstance(binding, dict):
        binding = {}

    seat_id = (
        sanitize_id(task.get('seat_id'))
        or sanitize_id(binding.get('seat_id'))
        or sanitize_id(task.get('execution_profile_ref'))
    )
    agent_id = _pick_collab_agent_id(task, attempt, task_events)
    agent_name = None
    for candidate in (task.get('agent_name'), binding.get('agent_name'), seat_id, agent_id):
        if isinstance(candidate, str) and candidate.strip():
            agent_name = candidate.strip()
            break

    model = binding.get('model') if isinstance(binding.get('model'), str) and binding.get('model').strip() else None
    status = map_canonical_collab_status(
        task,
        attempt=attempt,
        task_events=task_events,
        task_results=task_results,
        runtime_alive=runtime_alive,
    )
    activity = _extract_activity(task, attempt, task_events)
    takeover = _extract_takeover(task, attempt, task_events)
    failure = _extract_failure(task, attempt, task_events, task_results)
    cancellation = _extract_cancellation(task, attempt)

    latest_ev = task_events[-1] if task_events and isinstance(task_events[-1], dict) else {}
    capsule = latest_ev.get('result_capsule') if isinstance(latest_ev.get('result_capsule'), dict) else {}
    summary = None
    for candidate in (
        capsule.get('summary'),
        activity.get('summary') if isinstance(activity, dict) else None,
        takeover.get('prompt') if isinstance(takeover, dict) else None,
        takeover.get('reason') if isinstance(takeover, dict) else None,
        task.get('goal'),
    ):
        cleaned = strip_collab_secrets(candidate, max_len=240)
        if cleaned:
            summary = cleaned
            break

    detail = None
    for candidate in (
        takeover.get('reason') if isinstance(takeover, dict) else None,
        takeover.get('prompt') if isinstance(takeover, dict) else None,
        failure.get('error') if isinstance(failure, dict) else None,
        cancellation.get('reason') if isinstance(cancellation, dict) else None,
        latest_ev.get('detail'),
    ):
        cleaned = strip_collab_secrets(candidate)
        if cleaned:
            detail = cleaned
            break

    progress = None
    if isinstance(latest_ev.get('progress'), str) and latest_ev['progress'].strip():
        progress = latest_ev['progress'].strip()
    elif isinstance(total_count, int) and total_count > 0 and isinstance(completed_count, int):
        progress = f'{completed_count}/{total_count}'

    updated_at = None
    for candidate in (
        latest_ev.get('occurred_at'),
        latest_ev.get('observed_at'),
        activity.get('observed_at') if isinstance(activity, dict) else None,
        task.get('last_progress_at'),
        task.get('created'),
        observed_at,
    ):
        if isinstance(candidate, (int, float, str)) and candidate != '':
            updated_at = candidate
            break

    return {
        'task_id': task_id,
        'attempt_id': attempt_id,
        'run_id': str(run_id or ''),
        'parent_task_id': sanitize_id(task.get('parent_task_id')),
        'agent_id': agent_id,
        'seat_id': seat_id,
        'agent_name': agent_name,
        'model': model,
        'status': status,
        'summary': summary,
        'detail': detail,
        'progress': progress,
        'completed_count': completed_count,
        'total_count': total_count,
        'avatar_spec': build_collab_avatar_spec(status, seat_id=seat_id, agent_id=agent_id),
        'updated_at': updated_at,
    }


def aggregate_collab_run_status(statuses):
    """Aggregate task statuses into a single run status without fabricating completion."""
    values = [s for s in statuses if isinstance(s, str)]
    if not values:
        return 'idle'
    if 'wait_auth' in values:
        return 'wait_auth'
    if 'running' in values:
        return 'running'
    if 'thinking' in values:
        return 'thinking'
    if 'idle' in values:
        return 'idle'
    if 'sleeping' in values:
        return 'sleeping'
    if 'blocked' in values:
        return 'blocked'
    if 'cancelled' in values:
        return 'cancelled'
    if all(s == 'done' for s in values):
        return 'done'
    return 'blocked'


def build_collab_ui_frame(
    event_type,
    *,
    session_id,
    origin_session_id,
    run_id,
    payload,
    message_id=None,
    state_revision='1',
    seq=None,
):
    """Build a canonical mimi-ui/1 collaboration SSE envelope."""
    if event_type not in CANONICAL_COLLAB_EVENT_TYPES:
        raise ValueError(f'unsupported_collab_event_type: {event_type}')
    eff_sid = str(session_id or origin_session_id or '')
    eff_origin = str(origin_session_id or eff_sid)
    eff_run_id = str(run_id or '')
    frame = {
        'contract': CANONICAL_COLLAB_CONTRACT,
        'type': event_type,
        'session_id': eff_sid,
        'origin_session_id': eff_origin,
        'message_id': str(message_id or (f'{eff_run_id}:msg' if eff_run_id else 'collab:msg')),
        'run_id': eff_run_id,
        'state_revision': str(state_revision if state_revision is not None else '1'),
        'payload': payload,
    }
    if seq is not None:
        frame['seq'] = int(seq)
    return frame


def _load_collab_meta_bindings(connection, lock=None):
    if connection is None:
        return {}
    def _query():
        rows = connection.execute(
            "SELECT key, value FROM mimi_orchestration_meta WHERE key LIKE 'collab_task:%'"
        ).fetchall()
        bindings = {}
        for k, v in rows:
            if isinstance(k, str) and k.startswith('collab_task:'):
                tid = k[len('collab_task:'):]
                try:
                    data = json.loads(v)
                    if isinstance(data, dict):
                        bindings[tid] = data
                except Exception:
                    pass
        return bindings
    if lock is not None:
        with lock:
            return _query()
    return _query()


def _load_gateway_scope_bindings(connection, lock=None):
    if connection is None:
        return {}
    def _query():
        try:
            rows = connection.execute('SELECT scope_key, metadata FROM mimi_gateway_scopes').fetchall()
        except Exception:
            return {}
        scopes = {}
        for _key, raw in rows:
            try:
                meta = json.loads(raw)
                if isinstance(meta, dict) and meta.get('principal_ref') and meta.get('scope_ref'):
                    scopes[(meta['principal_ref'], meta['scope_ref'])] = meta
            except Exception:
                pass
        return scopes
    if lock is not None:
        with lock:
            return _query()
    return _query()


def project_collab_runs_from_store(
    store,
    *,
    host_db=None,
    policy=None,
    allowed_session_ids=None,
    run_ids=None,
    principal=None,
    profile=None,
    runtime_alive=True,
    observed_at=None,
):
    """Read-only canonical mimi-ui/1 collab_runs projection from persisted orchestration store."""
    if store is None:
        return {}
    conn = getattr(host_db, '_conn', None) or getattr(store, 'connection', None)
    lock = getattr(store, 'lock', None) or getattr(host_db, '_lock', None)
    with store.lock:
        all_tasks = store.all('tasks')
        all_attempts = store.all('attempts')
        all_events = store.all('events')
        all_results = store.all('results')
    meta_bindings = _load_collab_meta_bindings(conn, lock)
    scope_bindings = _load_gateway_scope_bindings(conn, lock)
    policy_bindings = getattr(policy, '_task_run_bindings', None) if policy is not None else None

    attempts_by_id = {a['attempt_id']: a for a in all_attempts if isinstance(a, dict) and a.get('attempt_id')}
    events_by_task = {}
    for ev in all_events:
        if not isinstance(ev, dict):
            continue
        aid = ev.get('attempt_id')
        att = attempts_by_id.get(aid)
        if att and att.get('task_id'):
            events_by_task.setdefault(att['task_id'], []).append(ev)
    results_by_task = {}
    for res in all_results:
        if isinstance(res, dict) and res.get('task_id'):
            results_by_task.setdefault(res['task_id'], []).append(res)

    allowed_sids = {str(s) for s in (allowed_session_ids or ()) if isinstance(s, str) and s}
    allowed_rids = {str(r) for r in (run_ids or ()) if isinstance(r, str) and r}

    grouped = {}
    for task in all_tasks:
        if not isinstance(task, dict) or not task.get('task_id'):
            continue
        tid = task['task_id']
        ref = task.get('ui26_turn_ref') if isinstance(task.get('ui26_turn_ref'), dict) else None
        if principal and profile and ref is not None:
            ref_scope = ref.get('scope')
            if isinstance(ref_scope, list) and tuple(ref_scope) != (str(principal), str(profile)):
                continue

        binding = None
        if isinstance(policy_bindings, dict) and tid in policy_bindings:
            binding = policy_bindings[tid]
        elif tid in meta_bindings:
            binding = meta_bindings[tid]
        scope_meta = scope_bindings.get((task.get('principal_ref'), task.get('scope_ref'))) or {}

        task_profile = (binding or {}).get('runtime_profile') or scope_meta.get('runtime_profile')
        if profile and task_profile and str(task_profile) != str(profile):
            continue

        task_sid = (binding or {}).get('session_id') or scope_meta.get('session_id')
        task_origin_sid = (
            (binding or {}).get('origin_session_id')
            or scope_meta.get('origin_session_id')
            or (scope_meta.get('source') or {}).get('chat_id')
            or task_sid
        )
        task_run_id = (
            (binding or {}).get('run_id')
            or task.get('run_id')
            or (ref.get('operation_id') if ref else None)
            or scope_meta.get('run_id')
        )
        task_msg_id = (binding or {}).get('message_id') or scope_meta.get('stream_message_id')

        if allowed_sids or allowed_rids:
            sid_match = bool(
                (task_sid and str(task_sid) in allowed_sids)
                or (task_origin_sid and str(task_origin_sid) in allowed_sids)
            )
            rid_match = bool(task_run_id and str(task_run_id) in allowed_rids)
            if not (sid_match or rid_match):
                continue

        if not task_run_id:
            if not task_origin_sid and not task_sid:
                continue
            task_run_id = f'orch:{task_origin_sid or task_sid}'

        bucket = grouped.setdefault(
            str(task_run_id),
            {
                'run_id': str(task_run_id),
                'session_id': str(task_sid or task_origin_sid or ''),
                'origin_session_id': str(task_origin_sid or task_sid or ''),
                'message_id': task_msg_id,
                'tasks': [],
            },
        )
        bucket['tasks'].append(task)

    now_ts = time.time() if observed_at is None else observed_at
    collab_runs = {}
    for rid, group in grouped.items():
        raw_tasks = group['tasks']
        total_count = len(raw_tasks)
        pre_statuses = [
            map_canonical_collab_status(
                t,
                attempt=attempts_by_id.get(t.get('current_attempt')),
                task_events=events_by_task.get(t['task_id'], ()),
                task_results=results_by_task.get(t['task_id'], ()),
                runtime_alive=runtime_alive,
            )
            for t in raw_tasks
        ]
        completed_count = sum(1 for st in pre_statuses if st == 'done')
        canonical_tasks = [
            build_canonical_collab_task(
                t,
                attempt=attempts_by_id.get(t.get('current_attempt')),
                task_events=events_by_task.get(t['task_id'], ()),
                task_results=results_by_task.get(t['task_id'], ()),
                run_id=rid,
                completed_count=completed_count,
                total_count=total_count,
                observed_at=now_ts,
                runtime_alive=runtime_alive,
            )
            for t in raw_tasks
        ]
        run_status = aggregate_collab_run_status([t['status'] for t in canonical_tasks])
        updated_candidates = [t['updated_at'] for t in canonical_tasks if isinstance(t.get('updated_at'), (int, float))]
        run_updated_at = max(updated_candidates) if updated_candidates else now_ts
        collab_runs[rid] = {
            'run_id': rid,
            'session_id': group['session_id'],
            'origin_session_id': group['origin_session_id'],
            **({'message_id': group['message_id']} if group.get('message_id') else {}),
            'status': run_status,
            'completed_count': completed_count,
            'total_count': total_count,
            'updated_at': run_updated_at,
            'tasks': canonical_tasks,
        }
    return collab_runs


def _install_collab_store_observer(store, policy):
    """Wrap Store.put and Store.atomic on this instance to emit collab events post-commit."""
    if getattr(store, '_collab_observer_installed', False):
        return
    orig_atomic = store.atomic
    orig_put = store.put
    local_state = threading.local()

    def _get_stack():
        stack = getattr(local_state, 'stack', None)
        if stack is None:
            stack = []
            local_state.stack = stack
        return stack

    def observed_put(table, key, value, *, immutable=False):
        orig_put(table, key, value, immutable=immutable)
        stack = _get_stack()
        if stack and table in ('tasks', 'attempts', 'events', 'results'):
            stack[-1].append((table, key))

    @contextmanager
    def observed_atomic(epoch=None):
        stack = _get_stack()
        dirty = []
        stack.append(dirty)
        committed = False
        try:
            with orig_atomic(epoch) as s:
                yield s
            committed = True
        finally:
            stack.pop()
        if committed and dirty and not stack:
            policy.on_store_committed(dirty)

    store.put = observed_put
    store.atomic = observed_atomic
    store._collab_observer_installed = True


def _fields(**types):
    fields = {key: {'type': value} for key, value in types.items()}
    for key, schema in fields.items():
        if schema['type'] == 'array':
            schema['items'] = {'type': 'object'} if key in ('nodes', 'edges') else {'type': 'string'}
    return fields


METHODS = {
    'submit_plan': _fields(request_id='string', decision_revision='integer', nodes='array', edges='array'),
    'amend_task': _fields(request_id='string', task_id='string', expected_revision='integer', message_id='string', amendment='object'),
    'append_context': _fields(request_id='string', task_id='string', message_id='string', content_ref='string'),
    'stop_task': _fields(request_id='string', task_id='string', expected_generation='integer', reason='string'),
    'resume_task': _fields(request_id='string', task_id='string', expected_revision='integer'),
    'status': _fields(task_ids='array'),
    'list_tasks': _fields(),
}
# Public v1 schemas describe data, never trusted identity or execution secrets.
RESULT_RULE = {
    'type': 'object',
    'description': 'Declared result condition. Only a registered host verifier can mark it verified; an unregistered name remains unverified.',
    'properties': {
        'kind': {'type': 'string', 'enum': ['artifact_contract', 'native_check', 'core_readback', 'c0_judgement']},
        'name': {'type': 'string', 'minLength': 1, 'description': 'Registered verifier name. native_summary_equals and artifact_contract are built-in host verifiers.'},
        'expected': {'type': 'string', 'description': 'Required for native_summary_equals: exact expected summary from one completed native child.'},
        'refs': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Nonsecret artifact, check or Core readback references needed by the named condition.'},
        'expected_sha256': {'type': 'string', 'description': 'Optional expected lowercase SHA-256 hex digest for artifact_contract.'},
    }, 'required': ['kind', 'name'], 'additionalProperties': False,
}
NODE = {
    'type': 'object', 'properties': {
        'node_key': {'type': 'string', 'minLength': 1, 'description': 'Unique local key within this plan; accepted response maps it to durable task_id.'},
        'goal': {'type': 'string', 'minLength': 1, 'description': 'The concrete task objective and constraints.'},
        'context_refs': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Existing context/artifact references; use [] when none.'},
        'result_rule': RESULT_RULE,
        'execution_profile_ref': {'type': 'string', 'minLength': 1, 'description': 'Existing authorized execution profile reference; not a model name, provider key or command.'},
        'environment_ref': {'type': 'string', 'minLength': 1, 'description': 'Existing host-authorized environment reference, not an arbitrary path.'},
        'resource_claims': {'type': 'object', 'minProperties': 1, 'additionalProperties': {'type': 'integer', 'minimum': 1},
                            'description': 'Map configured resource keys to positive units, e.g. {"workspace-slots":1}. The host owns actual capacities.'},
        'retry_policy_ref': {'type': 'string', 'description': 'Existing native retry policy reference; omit to inherit the current native policy. No extra retry loop.'},
        'effect_class': {'type': 'string', 'enum': ['read_only', 'idempotent', 'safe_retry', 'effectful', 'external_write', 'side_effect', 'non_idempotent', 'unknown'],
                         'description': 'Optional side-effect class controlling whether stranded auto-retry is permitted.'},
        'fan_in_policy': {'type': 'string', 'enum': ['all', 'best_effort', 'partial', 'quorum'],
                          'description': 'Optional multi-dependency fan-in policy.'},
        'min_quorum': {'type': 'integer', 'minimum': 1, 'description': 'Optional minimum succeeded upstream count for quorum fan-in.'},
        'completion_barrier': {'type': 'boolean', 'description': 'True only for a bounded whole-plan final acceptance task. Include a direct result_verified edge from every other submitted required node and any earlier required tasks; strict all fan-in, no optional/draft/quorum dependencies. This task still requires its own host-verified result.'},
        'priority': {'type': 'integer', 'description': 'Optional scheduling priority; does not expand resource or tool authority.'},
        'deadline': {'type': 'number', 'description': 'Optional epoch timestamp deadline; preserved across restart/recovery and never extended.'},
        'parent_task_id': {'type': 'string', 'minLength': 1, 'description': 'Optional parent task_id or node_key in the same plan for task tree lineage.'},
        'environment_id': {'type': 'string', 'minLength': 1, 'description': 'Optional explicit Seam-4 environment_id bound to this task.'},
        'node_id': {'type': 'string', 'minLength': 1, 'description': 'Optional explicit execution node_id bound to this task.'},
        'window_id': {'type': 'string', 'minLength': 1, 'description': 'Optional explicit GUI/browser window_id bound to this task.'},
    }, 'required': ['node_key', 'goal', 'context_refs', 'result_rule', 'execution_profile_ref', 'environment_ref', 'resource_claims'],
    'additionalProperties': False,
}
EDGE = {
    'type': 'object', 'properties': {
        'upstream': {'type': 'string', 'minLength': 1, 'description': 'A node_key in this plan or existing same-scope task_id.'},
        'downstream': {'type': 'string', 'minLength': 1, 'description': 'A new node_key in this plan that depends on upstream.'},
        'required_revision': {'type': 'integer', 'minimum': 1, 'description': 'Exact current upstream requirement revision. New tasks start at 1; use status before referencing an existing task.'},
        'result_gate': {'type': 'string', 'enum': ['result_verified', 'result_available', 'result_capsule'],
                        'description': 'result_verified is the default. Use result_capsule to require verified ResultCapsule body/sha256, or result_available for an explicitly allowed draft dependency.'},
        'fan_in_policy': {'type': 'string', 'enum': ['all', 'best_effort', 'partial', 'quorum'],
                          'description': 'Optional edge fan-in policy override.'},
    }, 'required': ['upstream', 'downstream', 'required_revision'], 'additionalProperties': False,
}
METHODS['submit_plan']['nodes'].update(items=NODE, minItems=1, description='New tasks, accepted atomically with their dependency edges.')
METHODS['submit_plan']['edges'].update(items=EDGE, description='Acyclic dependencies; [] for independent tasks.')
METHODS['submit_plan']['decision_revision'].update(minimum=1, description='Revision of this C0 planning decision; not the writer epoch or attempt generation.')
METHODS['amend_task']['amendment'].update(
    properties={
        'goal': NODE['properties']['goal'], 'context_refs': NODE['properties']['context_refs'], 'result_rule': RESULT_RULE,
        'text': {'type':'string', 'description':'The new instruction to preserve through native request preparation.'},
        'source_ref': {'type':'string', 'description':'Reference to the original instruction source.'},
        'content_ref': {'type':'string', 'description':'Reference to the amendment content.'},
    }, minProperties=1, additionalProperties=False,
    description='Changes task requirements, not profile/environment/resources or permissions. Revision increments atomically; old result basis becomes stale.')
for method, fields in METHODS.items():
    for key, field in fields.items():
        if key == 'request_id':
            field.update(minLength=1, description='Stable idempotency ID for this command. Reuse only for an identical retry; changed content requires a new ID.')
        elif key == 'message_id':
            field.update(minLength=1, description='Stable ID of the logical input, preserved across redelivery and attempts.')
        elif key == 'task_id':
            field.update(minLength=1, description='Durable task_id returned by submit_plan, within the current trusted scope.')
        elif key == 'expected_revision':
            field.update(minimum=1, description='Task requirement revision observed by status; mismatch is a conflict.')
        elif key == 'expected_generation':
            field.update(minimum=0, description='Attempt generation observed by status; queued tasks use 0. Stop remains pending until native quiet is known.')
METHODS['status']['task_ids']['description'] = 'Managed orchestration task IDs in the current trusted scope. [] returns no tasks; obtain IDs from submit_plan or mimi_list_tasks.'
METHODS['append_context']['content_ref']['description'] = 'Existing context reference; adds information without changing the requirement revision or authority.'

METHOD_DESCRIPTIONS = {
    'submit_plan': 'Durably accept a new task DAG. Independent ready nodes run natively when authorized resources are available; full capacity queues rather than running inline. ACCEPTED means saved, not started or complete. Preserve returned task IDs. For a bounded multi-node goal, register all required work and its final acceptance as a completion_barrier. Reconcile every required task at batch boundaries; a local wait or worker exit is not goal completion. Continue independent authorized ready work; never silently remove requirements, exceed budgets, or retry unknown effects. Only claim whole-goal completion on current verified barrier evidence. Explicit partial delivery is not full completion.',
    'amend_task': 'Change an existing task at the expected requirement revision and persist a logical instruction. Native delivery/actual request consumption are separate states. Previously prepared actions and results become stale where their basis changed.',
    'append_context': 'Add a durable logical context input to an existing task without expanding permissions or silently changing its goal. Delivery acknowledgement does not prove consumption.',
    'stop_task': 'Persist stop intent for the observed attempt generation and request native interruption. Do not claim stopped or free resources until status has native quiet evidence.',
    'resume_task': 'Record an explicit continuation decision at the current requirement revision after reconciliation permits it. Does not resurrect an old attempt or automatically repeat unknown external actions.',
    'status': 'Read detailed state of named durable managed orchestration tasks (托管任务状态) in the trusted current scope: requirements, attempts, input delivery/consumption, results, resources and notifications. [] returns []; use mimi_list_tasks to discover task IDs. Distinct from user to-dos (get_tasks), schedule (get_schedule) and ephemeral todo_list. Unknown is not idle or successful.',
    'list_tasks': 'List durable managed orchestration tasks (托管任务清单) in the current trusted scope via a read-only console snapshot, without needing prior task_ids. Distinct from user to-dos (get_tasks), timed schedule commitments (get_schedule), and your ephemeral session working checklist (todo_list). Pass returned task_id values to mimi_status for detailed attempt and delivery state.',
}

_TURN = ContextVar('mimi_orchestration_turn', default=None)


def rejected(args, reason):
    return {'request_id': args.get('request_id'), 'outcome': 'REJECTED', 'refs': {},
            'revision': None, 'waiting_reason': reason}


@contextmanager
def gateway_turn(runner, turn, agent):
    """Called only by the native gateway, after its existing ingress ACL checks."""
    service = getattr(runner, '_mimi_orchestration', None)
    token = _TURN.set((service, turn, agent) if service else None)
    privacy_ctrl = getattr(runner, '_mimi_privacy_controller', None)
    turn_sid = (
        getattr(turn, 'session_id', None)
        or getattr(getattr(turn, 'source', None), 'chat_id', None)
        or getattr(turn, 'chat_id', None)
    )
    scoped = None
    if privacy_ctrl is not None and turn_sid and callable(getattr(privacy_ctrl, 'scope_for_session', None)):
        scoped = privacy_ctrl.scope_for_session(str(turn_sid))
    try:
        if scoped is not None and callable(getattr(privacy_ctrl, 'active_scope', None)):
            with privacy_ctrl.active_scope(scoped):
                yield
        else:
            yield
    finally:
        _TURN.reset(token)


def dispatch_tool(method, args):
    binding = _TURN.get()
    if binding is None:
        return json.dumps(rejected(args, 'CAPABILITY_UNAVAILABLE:trusted_gateway_context'))
    service, turn, agent = binding
    # Synchronous registry handlers run on native agent threads. Never block the host loop.
    try:
        if asyncio.get_running_loop() is service.loop:
            return json.dumps(rejected(args, 'CAPABILITY_UNAVAILABLE:agent_thread_required'))
    except RuntimeError:
        pass
    future = asyncio.run_coroutine_threadsafe(service.command(method, args, turn, agent), service.loop)
    return json.dumps(future.result())


def _identity(parts):
    return json.dumps(parts, separators=(',', ':'), ensure_ascii=False)


def _profile_name(source):
    from gateway.session_identity import identity_of
    identity = identity_of(source)
    return identity.runtime_profile if identity is not None else (source.profile or 'default')


def _ui26_native_turn():
    try:
        import ui26_native_turn
        return ui26_native_turn
    except ModuleNotFoundError as exc:
        if exc.name != 'ui26_native_turn':
            raise
        from deploy.hermes import ui26_native_turn
        return ui26_native_turn


class HostPolicy:
    """Concrete policy from trusted profile config and native ingress context.

    Tool arguments cannot supply principals, capacities, credentials, paths or
    parent agents. Existing ingress ACL and tool allowlists run before this seam.
    A missing live authorized parent after whole-host restart remains explicit.
    """
    def __init__(self, runner, config, host_db=None):
        self.runner, self.config, self.host_db = runner, config, host_db
        self.writer_owner = 'gateway:' + uuid.uuid4().hex
        self.parents = {}
        self.runtime = None
        self.restore_tasks, self.restore_reasons, self.retry_after, self.restore_errors = {}, {}, {}, {}
        self.delivered_notifications = []
        self.capsules = {}
        self._task_run_bindings = {}
        self._collab_fingerprints = {}
        self._completed_collab_runs = set()
        self.verifiers = {
            'native_summary_equals': self._summary_equals,
            'artifact_contract': self._artifact_contract,
        }

    @staticmethod
    def _summary_equals(task, event):
        rule = task.get('result_rule', {})
        rows = (event.get('receipt') or {}).get('results', [])
        expected = rule.get('expected')
        return (rule.get('kind') == 'native_check' and isinstance(expected, str)
                and len(rows) == 1 and rows[0].get('status') == 'completed'
                and rows[0].get('summary') == expected)

    @staticmethod
    def _artifact_contract(task, event):
        """Built-in artifact contract verifier: verifies real file existence + byte SHA-256 or verified capsule."""
        rule = task.get('result_rule', {}) if isinstance(task, dict) else {}
        if rule.get('kind') != 'artifact_contract':
            return False
        receipt = event.get('receipt') if isinstance(event, dict) and isinstance(event.get('receipt'), dict) else {}
        rows = receipt.get('results') if isinstance(receipt.get('results'), list) else []
        if rows and not all(isinstance(r, dict) and r.get('status') == 'completed' for r in rows):
            return False
        refs = rule.get('refs')
        rule_sha = rule.get('expected_sha256') or rule.get('sha256')
        if refs and task.get('remote_admission'):
            return False  # Requires a remote artifact receipt.
        base_dir_raw = (
            task.get('cwd')
            or (event.get('cwd') if isinstance(event, dict) else None)
            or receipt.get('cwd')
        )
        base_dir = Path(base_dir_raw).resolve() if isinstance(base_dir_raw, str) and base_dir_raw.strip() else None

        if isinstance(refs, list) and refs:
            for ref in refs:
                if not isinstance(ref, str) or not ref.strip():
                    return False
                raw_path = ref.strip()
                expected_sha = None
                if '@sha256:' in raw_path:
                    raw_path, expected_sha = raw_path.rsplit('@sha256:', 1)
                elif isinstance(rule_sha, str) and rule_sha.strip() and len(refs) == 1:
                    expected_sha = rule_sha.strip()
                if expected_sha is not None:
                    expected_sha = expected_sha.strip().lower().removeprefix('sha256:')
                    if not re.fullmatch(r'[0-9a-f]{64}', expected_sha):
                        return False
                candidate = Path(raw_path)
                if not candidate.is_absolute():
                    if base_dir is None:
                        return False
                    candidate = (base_dir / candidate).resolve()
                    if base_dir not in candidate.parents and candidate != base_dir:
                        return False
                if not candidate.is_file():
                    return False
                data = candidate.read_bytes()
                if expected_sha is not None:
                    actual_sha = hashlib.sha256(data).hexdigest()
                    if not hmac.compare_digest(actual_sha, expected_sha):
                        return False
                elif len(data) == 0:
                    return False
            return True

        # No explicit file refs: require a verified non-empty ResultCapsule (exit 0 + empty stdout never passes).
        from .runtime import ResultCapsuleError, extract_and_verify_result_capsule
        try:
            cap = extract_and_verify_result_capsule(event, require_capsule=True)
        except ResultCapsuleError:
            return False
        if cap is None or not cap.get('body', '').strip():
            return False
        if isinstance(rule_sha, str) and rule_sha.strip():
            norm_sha = rule_sha.strip().lower().removeprefix('sha256:')
            if not re.fullmatch(r'[0-9a-f]{64}', norm_sha) or not hmac.compare_digest(cap['sha256'], norm_sha):
                return False
        return True

    def read_result_capsule(self, result_ref, event=None):
        reader = getattr(self.runner, '_mimi_capsule_reader', None)
        if callable(reader):
            return reader(result_ref, event)
        if isinstance(result_ref, str) and result_ref in self.capsules:
            return copy.deepcopy(self.capsules[result_ref])
        return None

    async def notify(self, payload):
        """Host notification delivery callback wired into Runtime._execute(kind='notify')."""
        from .runtime import _classify_notify_result, _is_ack_only_text
        enriched = dict(payload or {})
        body = None
        is_repair = False
        if self.runtime is not None and enriched.get('task_id'):
            task = self.runtime.store.get('tasks', enriched['task_id'])
            if isinstance(task, dict):
                is_repair = bool(task.get('repair_needed')) and task.get('disposition') != 'SATISFIED'
            res_id = enriched.get('result_id')
            res = self.runtime.store.get('results', res_id) if res_id else None
            if isinstance(res, dict):
                for ev in self.runtime.store.all('events'):
                    if ev.get('kind') == 'execution_finished' and ev.get('attempt_id') == res.get('attempt_id') and ev.get('receipt_id') == res.get('receipt_id'):
                        cap = ev.get('result_capsule') if isinstance(ev.get('result_capsule'), dict) else None
                        if cap and isinstance(cap.get('body'), str) and cap['body'].strip():
                            body = cap['body']
                            break
                        rec = ev.get('receipt') if isinstance(ev.get('receipt'), dict) else {}
                        rows = rec.get('results') if isinstance(rec.get('results'), list) else []
                        summaries = [r.get('summary') for r in rows if isinstance(r, dict) and isinstance(r.get('summary'), str) and r.get('summary').strip()]
                        if summaries:
                            body = '\n'.join(summaries)
                            break
        if body is not None:
            enriched['body'] = body
        if self.runtime is not None and enriched.get('task_id'):
            self.emit_collab_for_tasks((), task_event_task_ids=(enriched['task_id'],))
        sink = getattr(self.runner, '_mimi_orchestration_notify', None)
        if not callable(sink) and isinstance(self.config, dict) and callable(self.config.get('notify')):
            sink = self.config['notify']
        if callable(sink):
            out = sink(enriched)
            if inspect.isawaitable(out):
                out = await out
            return _classify_notify_result(out)
        if not is_repair:
            text_val = enriched.get('body') if isinstance(enriched.get('body'), str) else enriched.get('text')
            if text_val is not None:
                if not text_val.strip():
                    return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'empty', 'reason': 'empty_final_body'}
                if _is_ack_only_text(text_val):
                    return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'ack', 'reason': 'ack_only_not_final'}
        record = {
            'action_id': enriched.get('action_id'),
            'task_id': enriched.get('task_id'),
            'result_id': enriched.get('result_id'),
            'delivery_kind': 'repair' if is_repair else 'final',
            'delivered': True,
            'delivered_at': time.time(),
        }
        if body is not None:
            record['body'] = body
        self.delivered_notifications.append(record)
        return {'status': 'DONE', 'delivered': True, 'delivery_kind': record['delivery_kind'], 'body': body}

    def authorize_context(self, turn, agent):
        ref = getattr(turn, 'ui26_turn_ref', None)
        if ref is not None:
            _ui26_native_turn().validate_ref(self.runner, ref)
        src = getattr(turn, 'source', None)
        message = getattr(turn, 'inbound_message_id', None)
        if src is None or not message or not getattr(src, 'user_id', None):
            return None
        if getattr(src, 'profile_route_rejected', False):
            return None
        platform = getattr(src.platform, 'value', src.platform)
        profile = _profile_name(src)
        from gateway.session_identity import transport_profile_of
        namespace = [str(platform), transport_profile_of(src), profile, getattr(src, 'scope_id', None)]
        principal = _identity(namespace + ['user', str(src.user_id)])
        scope = _identity(namespace + ['chat', str(src.chat_id), src.thread_id])
        # The source profile must be explicitly enabled; no cross-profile grant.
        settings = (getattr(turn, 'user_config', {}) or {}).get('mimi_orchestration', {})
        if settings.get('enabled') is not True:
            return None
        profiles = settings.get('execution_profiles', {})
        if not isinstance(profiles, dict):
            return None
        self.parents[(principal, scope)] = (turn, agent, settings, copy_context())
        if self.host_db is not None:
            # Only native SessionSource fields; trust flags and credentials are excluded.
            from gateway.session_identity import transport_profile_of
            source = {name: getattr(src, name, None) for name in (
                'chat_id', 'chat_type', 'user_id', 'user_id_alt', 'thread_id', 'scope_id', 'parent_chat_id', 'profile')}
            source['platform'] = str(platform)
            metadata = dict(source=source, transport_profile=transport_profile_of(src), runtime_profile=profile,
                            session_key=turn.session_key, session_id=turn.session_id,
                            inbound_message_id=str(message), principal_ref=principal, scope_ref=scope,
                            cwd=getattr(agent, 'session_cwd', None) or (None if ref is not None else os.getcwd()), ui26_turn_ref=ref)
            ctx_id = getattr(agent, '_ui26_identity_context', None)
            if isinstance(ctx_id, dict):
                for src_k, dst_k in (('origin_session_id', 'origin_session_id'), ('run_id', 'run_id'), ('stream_message_id', 'stream_message_id')):
                    if isinstance(ctx_id.get(src_k), str) and ctx_id[src_k].strip():
                        metadata[dst_k] = ctx_id[src_k].strip()
            with self.host_db._lock:
                if self.host_db._conn.in_transaction:
                    raise RuntimeError('PERSISTENCE_FAILED: host transaction active')
                with self.host_db._conn:
                    self.host_db._conn.execute(
                        'INSERT INTO mimi_gateway_scopes VALUES (?,?) ON CONFLICT(scope_key) DO UPDATE SET metadata=excluded.metadata',
                        (_identity([principal, scope]), json.dumps(metadata)))
        return dict(principal_ref=principal, scope_ref=scope, ui26_turn_ref=ref,
                    origin_event_id=_identity(namespace + ['event', str(src.chat_id), str(message)]))

    def record_task_run_binding(
        self,
        task_ids,
        *,
        run_id,
        session_id,
        origin_session_id,
        message_id=None,
        ui26_turn_ref=None,
        principal_ref=None,
        scope_ref=None,
        runtime_profile='default',
    ):
        """Associate orchestration task IDs with their originating chat session/run identity."""
        for tid in task_ids:
            if not isinstance(tid, str) or not tid:
                continue
            record = {
                'task_id': tid,
                'run_id': str(run_id or ''),
                'session_id': str(session_id or origin_session_id or ''),
                'origin_session_id': str(origin_session_id or session_id or ''),
                'message_id': str(message_id) if isinstance(message_id, str) and message_id else None,
                'ui26_turn_ref': copy.deepcopy(ui26_turn_ref) if ui26_turn_ref is not None else None,
                'principal_ref': principal_ref,
                'scope_ref': scope_ref,
                'runtime_profile': str(runtime_profile or 'default'),
            }
            self._task_run_bindings[tid] = record
            conn = getattr(self.host_db, '_conn', None) or (
                getattr(self.runtime.store, 'connection', None) if self.runtime is not None else None
            )
            lock = (
                getattr(self.runtime.store, 'lock', None) if self.runtime is not None else None
            ) or getattr(self.host_db, '_lock', None)
            if conn is not None:
                try:
                    def _write():
                        if conn.in_transaction:
                            return
                        with conn:
                            conn.execute(
                                'INSERT INTO mimi_orchestration_meta VALUES (?, ?) '
                                'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                ('collab_task:' + tid, json.dumps(record, separators=(',', ':'), ensure_ascii=False)),
                            )
                    if lock is not None:
                        with lock:
                            _write()
                    else:
                        _write()
                except Exception:
                    pass

    def _resolve_task_binding(self, task):
        if not isinstance(task, dict) or not task.get('task_id'):
            return None
        tid = task['task_id']
        binding = self._task_run_bindings.get(tid)
        if binding is not None:
            return binding
        conn = getattr(self.host_db, '_conn', None) or (
            getattr(self.runtime.store, 'connection', None) if self.runtime is not None else None
        )
        lock = (
            getattr(self.runtime.store, 'lock', None) if self.runtime is not None else None
        ) or getattr(self.host_db, '_lock', None)
        if conn is not None:
            meta_bindings = _load_collab_meta_bindings(conn, lock)
            if tid in meta_bindings:
                self._task_run_bindings[tid] = meta_bindings[tid]
                return meta_bindings[tid]
        parent_entry = self.parents.get((task.get('principal_ref'), task.get('scope_ref')))
        if parent_entry is not None:
            turn, agent = parent_entry[0], parent_entry[1]
            ctx_id = getattr(agent, '_ui26_identity_context', None) if agent is not None else None
            ref = task.get('ui26_turn_ref') if isinstance(task.get('ui26_turn_ref'), dict) else None
            run_id = (
                (ctx_id.get('run_id') if isinstance(ctx_id, dict) else None)
                or (ref.get('operation_id') if ref else None)
            )
            if run_id:
                sid = getattr(turn, 'session_id', None) or ''
                origin = (
                    (ctx_id.get('origin_session_id') if isinstance(ctx_id, dict) else None)
                    or getattr(getattr(turn, 'source', None), 'chat_id', None)
                    or sid
                )
                msg_id = ctx_id.get('stream_message_id') if isinstance(ctx_id, dict) else None
                return {
                    'task_id': tid,
                    'run_id': str(run_id),
                    'session_id': str(sid or origin),
                    'origin_session_id': str(origin or sid),
                    'message_id': msg_id,
                }
        return None

    def emit_collab_event(self, event_type, envelope):
        """Dispatch a canonical mimi-ui/1 collaboration event to the host SSE sink."""
        sink = getattr(self.runner, '_mimi_collab_event_sink', None)
        if not callable(sink) and isinstance(self.config, dict) and callable(self.config.get('collab_event_sink')):
            sink = self.config['collab_event_sink']
        if not callable(sink):
            return False
        try:
            out = sink(event_type, envelope)
            if inspect.isawaitable(out):
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(out)
                except RuntimeError:
                    pass
            return bool(out) if isinstance(out, bool) else True
        except Exception:
            return False

    def emit_collab_plan(self, task_ids):
        """Emit canonical collab.plan for a newly submitted task group."""
        if self.runtime is None or not task_ids:
            return
        with self.runtime.store.lock:
            tasks = [self.runtime.store.get('tasks', tid) for tid in task_ids]
            tasks = [t for t in tasks if isinstance(t, dict)]
            if not tasks:
                return
            attempts_by_id = {
                a['attempt_id']: a
                for a in self.runtime.store.all('attempts')
                if isinstance(a, dict) and a.get('attempt_id')
            }
            all_events = self.runtime.store.all('events')
            all_results = self.runtime.store.all('results')
        self._emit_collab_snapshot(tasks, attempts_by_id, all_events, all_results, plan_only=True)

    def emit_collab_for_tasks(self, worker_task_ids=(), *, task_event_task_ids=()):
        """Emit canonical collab.worker.status / collab.task.updated / collab.completed for affected tasks."""
        if self.runtime is None:
            return
        wanted = set(worker_task_ids) | set(task_event_task_ids)
        if not wanted:
            return
        with self.runtime.store.lock:
            all_tasks = [t for t in self.runtime.store.all('tasks') if isinstance(t, dict) and t.get('task_id')]
            attempts_by_id = {
                a['attempt_id']: a
                for a in self.runtime.store.all('attempts')
                if isinstance(a, dict) and a.get('attempt_id')
            }
            all_events = self.runtime.store.all('events')
            all_results = self.runtime.store.all('results')
        self._emit_collab_snapshot(
            all_tasks,
            attempts_by_id,
            all_events,
            all_results,
            worker_task_ids=set(worker_task_ids),
            task_event_task_ids=set(task_event_task_ids),
            plan_only=False,
        )

    def _emit_collab_snapshot(
        self,
        all_tasks,
        attempts_by_id,
        all_events,
        all_results,
        *,
        worker_task_ids=(),
        task_event_task_ids=(),
        plan_only=False,
    ):
        events_by_task = {}
        for ev in all_events:
            if not isinstance(ev, dict):
                continue
            att = attempts_by_id.get(ev.get('attempt_id'))
            if att and att.get('task_id'):
                events_by_task.setdefault(att['task_id'], []).append(ev)
        results_by_task = {}
        for res in all_results:
            if isinstance(res, dict) and res.get('task_id'):
                results_by_task.setdefault(res['task_id'], []).append(res)

        by_run = {}
        for task in all_tasks:
            binding = self._resolve_task_binding(task)
            if not binding or not binding.get('run_id'):
                continue
            rid = str(binding['run_id'])
            bucket = by_run.setdefault(rid, {'binding': binding, 'tasks': []})
            bucket['tasks'].append(task)

        now_ts = time.time()
        worker_set = set(worker_task_ids)
        task_set = set(task_event_task_ids)

        for rid, group in by_run.items():
            binding = group['binding']
            group_tasks = group['tasks']
            if not plan_only and not any(t['task_id'] in (worker_set | task_set) for t in group_tasks):
                continue
            total_count = len(group_tasks)
            statuses = [
                map_canonical_collab_status(
                    t,
                    attempt=attempts_by_id.get(t.get('current_attempt')),
                    task_events=events_by_task.get(t['task_id'], ()),
                    task_results=results_by_task.get(t['task_id'], ()),
                    runtime_alive=True,
                )
                for t in group_tasks
            ]
            completed_count = sum(1 for s in statuses if s == 'done')
            canonical_tasks = [
                build_canonical_collab_task(
                    t,
                    attempt=attempts_by_id.get(t.get('current_attempt')),
                    task_events=events_by_task.get(t['task_id'], ()),
                    task_results=results_by_task.get(t['task_id'], ()),
                    run_id=rid,
                    completed_count=completed_count,
                    total_count=total_count,
                    observed_at=now_ts,
                    runtime_alive=True,
                )
                for t in group_tasks
            ]
            rev = str(self.runtime.store.version) if self.runtime is not None else '1'
            sid = binding.get('session_id') or binding.get('origin_session_id') or ''
            origin_sid = binding.get('origin_session_id') or sid
            msg_id = binding.get('message_id')

            if plan_only:
                plan_payload = {
                    'run_id': rid,
                    'total_count': total_count,
                    'completed_count': completed_count,
                    'tasks': canonical_tasks,
                    'updated_at': now_ts,
                }
                fp = json.dumps(plan_payload, sort_keys=True, default=str)
                if self._collab_fingerprints.get((rid, 'collab.plan')) != fp:
                    self._collab_fingerprints[(rid, 'collab.plan')] = fp
                    self.emit_collab_event(
                        'collab.plan',
                        build_collab_ui_frame(
                            'collab.plan',
                            session_id=sid,
                            origin_session_id=origin_sid,
                            run_id=rid,
                            message_id=msg_id,
                            state_revision=rev,
                            payload=plan_payload,
                        ),
                    )
                continue

            for item in canonical_tasks:
                tid = item['task_id']
                if tid in worker_set:
                    fp_payload = {k: v for k, v in item.items() if k != 'updated_at'}
                    fp = json.dumps(fp_payload, sort_keys=True, default=str)
                    if self._collab_fingerprints.get((rid, 'collab.worker.status:' + tid)) != fp:
                        self._collab_fingerprints[(rid, 'collab.worker.status:' + tid)] = fp
                        self.emit_collab_event(
                            'collab.worker.status',
                            build_collab_ui_frame(
                                'collab.worker.status',
                                session_id=sid,
                                origin_session_id=origin_sid,
                                run_id=rid,
                                message_id=msg_id,
                                state_revision=rev,
                                payload=item,
                            ),
                        )
                if tid in task_set:
                    fp_payload = {k: v for k, v in item.items() if k != 'updated_at'}
                    fp = json.dumps(fp_payload, sort_keys=True, default=str)
                    if self._collab_fingerprints.get((rid, 'collab.task.updated:' + tid)) != fp:
                        self._collab_fingerprints[(rid, 'collab.task.updated:' + tid)] = fp
                        self.emit_collab_event(
                            'collab.task.updated',
                            build_collab_ui_frame(
                                'collab.task.updated',
                                session_id=sid,
                                origin_session_id=origin_sid,
                                run_id=rid,
                                message_id=msg_id,
                                state_revision=rev,
                                payload=item,
                            ),
                        )

            if canonical_tasks and all(t['status'] in ('done', 'blocked', 'cancelled') for t in canonical_tasks):
                agg = aggregate_collab_run_status([t['status'] for t in canonical_tasks])
                comp_sig = (rid, agg, completed_count, total_count)
                if comp_sig not in self._completed_collab_runs:
                    self._completed_collab_runs.add(comp_sig)
                    comp_payload = {
                        'run_id': rid,
                        'status': agg,
                        'completed_count': completed_count,
                        'total_count': total_count,
                        'tasks': canonical_tasks,
                        'updated_at': now_ts,
                    }
                    self.emit_collab_event(
                        'collab.completed',
                        build_collab_ui_frame(
                            'collab.completed',
                            session_id=sid,
                            origin_session_id=origin_sid,
                            run_id=rid,
                            message_id=msg_id,
                            state_revision=rev,
                            payload=comp_payload,
                        ),
                    )
            else:
                # If a previously settled run was amended/resumed back to active, allow future completion emission.
                for sig in list(self._completed_collab_runs):
                    if sig[0] == rid:
                        self._completed_collab_runs.discard(sig)

    def on_store_committed(self, dirty_items):
        """Translate committed Runtime store writes into canonical mimi-ui/1 collab events."""
        if self.runtime is None or not dirty_items:
            return
        worker_task_ids = set()
        task_event_task_ids = set()
        with self.runtime.store.lock:
            for table, key in dirty_items:
                if table == 'tasks':
                    task = self.runtime.store.get('tasks', key)
                    if isinstance(task, dict) and self._resolve_task_binding(task) is not None:
                        task_event_task_ids.add(key)
                elif table == 'attempts':
                    att = self.runtime.store.get('attempts', key)
                    if isinstance(att, dict) and att.get('task_id'):
                        task = self.runtime.store.get('tasks', att['task_id'])
                        if isinstance(task, dict) and self._resolve_task_binding(task) is not None:
                            worker_task_ids.add(att['task_id'])
                elif table == 'events':
                    ev = self.runtime.store.get('events', key)
                    aid = ev.get('attempt_id') if isinstance(ev, dict) else None
                    att = self.runtime.store.get('attempts', aid) if aid else None
                    if isinstance(att, dict) and att.get('task_id'):
                        task = self.runtime.store.get('tasks', att['task_id'])
                        if isinstance(task, dict) and self._resolve_task_binding(task) is not None:
                            worker_task_ids.add(att['task_id'])
                elif table == 'results':
                    res = self.runtime.store.get('results', key)
                    if isinstance(res, dict) and res.get('task_id'):
                        task = self.runtime.store.get('tasks', res['task_id'])
                        if isinstance(task, dict) and self._resolve_task_binding(task) is not None:
                            task_event_task_ids.add(res['task_id'])
        if worker_task_ids or task_event_task_ids:
            self.emit_collab_for_tasks(worker_task_ids, task_event_task_ids=task_event_task_ids)

    def schedule_restore(self, key, ui26_turn_ref=None):
        if self.host_db is None or key in self.restore_tasks or time.monotonic() < self.retry_after.get(key, 0):
            return
        job = asyncio.get_running_loop().create_task(self._restore_scope(key, ui26_turn_ref))
        self.restore_tasks[key] = job
        def done(future):
            self.restore_tasks.pop(key, None)
            try:
                future.result()
            except Exception:
                self.restore_reasons[key] = 'WAIT_CAPABILITY'
            if self.runtime is not None:
                self.runtime.wake()
        job.add_done_callback(done)

    async def restore_accepted(self, store):
        for task in store.all('tasks'):
            key = (task['principal_ref'], task['scope_ref'])
            if task['disposition'] == 'OPEN' and key not in self.parents:
                self.schedule_restore(key, task.get('ui26_turn_ref'))
        if self.restore_tasks:
            await asyncio.gather(*list(self.restore_tasks.values()))

    async def _restore_scope(self, key, ui26_turn_ref=None):
        with self.host_db._lock:
            row = self.host_db._conn.execute('SELECT metadata FROM mimi_gateway_scopes WHERE scope_key=?',
                                            (_identity(list(key)),)).fetchone()
        if row is None:
            self.restore_reasons[key] = 'WAIT_CAPABILITY'
            self.retry_after[key] = time.monotonic() + 30
            return
        metadata = json.loads(row[0])
        # Accepted task authority is immutable; latest scope metadata is only a locator.
        metadata['ui26_turn_ref'] = ui26_turn_ref
        try:
            # Use the gateway executor and its context propagation. No model turn.
            rebuilt = await self.runner._run_in_executor_with_context(self._rebuild_parent, metadata, key)
            if rebuilt is not None:
                self.parents[key] = rebuilt
                self.restore_reasons.pop(key, None)
            else:
                self.restore_reasons[key] = 'WAIT_CAPABILITY'
        except Exception as exc:
            self.restore_errors[key] = type(exc).__name__
            # Credentials/config may recover independently. Retry deterministically,
            # never retry native execution or replace an uncertain old attempt.
            self.restore_reasons[key] = 'WAIT_PROVIDER'
        self.retry_after[key] = time.monotonic() + 30

    def _rebuild_parent(self, metadata, key):
        original_session_id = metadata['session_id']
        descriptor = None
        if metadata.get('ui26_turn_ref') is not None:
            descriptor = _ui26_native_turn().validate_ref(self.runner, metadata['ui26_turn_ref'])
            metadata = dict(metadata)
            metadata['session_id'] = descriptor['effective_native_sid']
            metadata['inbound_message_id'] = descriptor['event_id']
            if metadata['source'].get('chat_id') != descriptor['route_id']:
                return None
            if not metadata.get('cwd'):
                return None
        from gateway.session import SessionSource, SessionContext, build_session_context_prompt
        from gateway.run_turn_runner import TurnRunner
        from gateway.run import _load_gateway_config, _current_max_iterations, _platform_config_key
        from hermes_cli.config import load_config_readonly
        from gateway.session_identity import transport_profile_of, identity_of, resolve_identity
        from gateway.session_context import scoped_current_session_id
        from tools.approval_context import set_current_session_key, reset_current_session_key
        from agent.runtime_cwd import set_session_cwd, reset_session_cwd
        from run_agent import AIAgent
        source = self.runner._restored_source(SimpleNamespace(
            origin=SessionSource.from_dict(metadata['source']), transport_profile=metadata.get('transport_profile')))
        if source is not None and identity_of(source) is None and not self.runner.config.multiplex_profiles:
            resolve_identity(source, runner=self.runner, **(dict(transport_profile=metadata.get('transport_profile')) if descriptor is not None else {}))
        if source is None or _profile_name(source) != metadata.get('runtime_profile') or not self.runner._resume_owner_authorized(metadata['session_key'], source):
            return None
        namespace = [source.platform.value, transport_profile_of(source), _profile_name(source), source.scope_id]
        reconstructed = (_identity(namespace + ['user', str(source.user_id)]),
                         _identity(namespace + ['chat', str(source.chat_id), source.thread_id]))
        if (metadata['principal_ref'], metadata['scope_ref']) != key or reconstructed != key:
            return None
        # Verify original parent exists; never reinterpret another user's latest
        # SessionEntry.origin as authority for this accepted task.
        parent_db = self.runner.session_store._db_for_key(metadata['session_key'])
        if parent_db is None or parent_db.get_session(original_session_id) is None or parent_db.get_session(metadata['session_id']) is None:
            return None
        if descriptor is not None:
            descriptor = _ui26_native_turn().reconcile_current_head(self.runner, metadata['ui26_turn_ref'], parent_db)
            metadata['session_id'] = descriptor['effective_native_sid']
            if parent_db.get_session(metadata['session_id']) is None:
                return None
        source.message_id = metadata['inbound_message_id']
        session_context = SessionContext(source, list(self.runner.adapters), {},
            session_key=metadata['session_key'], session_id=metadata['session_id'])
        with ExitStack() as stack:
            stack.enter_context(self.runner._profile_scope_for_source(source))
            stack.enter_context(self.runner._session_env_scope(session_context))
            stack.enter_context(scoped_current_session_id(metadata['session_id']))
            if metadata.get('ui26_turn_ref') is not None:
                current_cwd = _ui26_native_turn().configured_cwd(load_config_readonly())
                if not current_cwd or Path(current_cwd).resolve() != Path(metadata['cwd']).resolve():
                    return None
            cwd_token = set_session_cwd(metadata['cwd'])
            stack.callback(reset_session_cwd, cwd_token)
            approval_token = set_current_session_key(metadata['session_key'])
            stack.callback(reset_current_session_key, approval_token)
            user_config = load_config_readonly()
            settings = user_config.get('mimi_orchestration', {})
            if settings.get('enabled') is not True:
                return None
            local_runner = copy.copy(self.runner)
            platform = _platform_config_key(source.platform)
            enabled, disabled = local_runner._resolve_turn_toolsets(user_config, source, platform)
            model, runtime = local_runner._resolve_session_agent_runtime(
                source=source, session_key=metadata['session_key'], user_config=user_config)
            ctx = SimpleNamespace(source=source, session_key=metadata['session_key'],
                session_id=metadata['session_id'], inbound_message_id=metadata['inbound_message_id'],
                user_config=user_config, AIAgent=AIAgent, enabled_toolsets=enabled, disabled_toolsets=disabled,
                context_prompt=build_session_context_prompt(session_context), channel_prompt='',
                ui26_turn_ref=metadata.get('ui26_turn_ref'))
            factory = TurnRunner(local_runner, ctx)
            reasoning = local_runner._resolve_session_reasoning_config(
                source=source, session_key=ctx.session_key, model=model)
            local_runner._service_tier = local_runner._resolve_session_service_tier(source=source, session_key=ctx.session_key)
            route = local_runner._resolve_turn_agent_config('', model, runtime)
            parent = factory._build_fresh_agent(route, platform, factory._combined_ephemeral_prompt(),
                _current_max_iterations(), reasoning, local_runner._provider_routing, factory._skip_context_files(platform))
            parent.session_cwd = metadata['cwd']
            return ctx, parent, settings, copy_context()

    def _desktop_service(self):
        return getattr(self.runner, '_mimi_desktop_targets', None)

    def _remote_target(self, binding):
        desktop = self._desktop_service()
        ref = binding.get('ui26_turn_ref')
        if desktop is None or not isinstance(ref, dict):
            raise ValueError('WAIT_ENVIRONMENT')
        try:
            descriptor = _ui26_native_turn().validate_ref(self.runner, ref)
            target = desktop.remote_target_for_turn(ref, binding['environment_ref'], descriptor)
        except Exception as exc:
            raise ValueError('WAIT_ENVIRONMENT:remote_authority_unavailable') from exc
        env = target[0]
        if any(binding.get(k) != getattr(env, k) for k in ('environment_id', 'node_id', 'lease_id')):
            raise ValueError('WAIT_ENVIRONMENT:remote_lease_changed')
        if env.lifecycle_state not in ('ready', 'running'):
            raise ValueError('WAIT_ENVIRONMENT:remote_service_stopped')
        return target

    def pin_plan_environments(self, ctx, args, turn, agent):
        """Stamp a trusted selection into the task row before the scheduler wakes."""
        from .contracts import ContractError, stable_id
        desktop = self._desktop_service()
        if desktop is None or ctx.get('ui26_turn_ref') is None:
            return args
        store = self.runtime.store
        key = stable_id(ctx['scope_ref'], ctx['principal_ref'], args['request_id'])
        with store.lock:
            old = store.get('decisions', key)
            previous_nodes = json.loads(old['body'])['payload'].get('nodes') if old else None
        if previous_nodes is not None:
            # Replay the original host decision, even when the selection has moved.
            pinned_by_key = {node['node_key']: node for node in previous_nodes}
        else:
            pinned_by_key = {}
        admitted = getattr(agent, '_mimi_remote_admission', None)
        if not isinstance(args['nodes'], (list, tuple)):
            raise ContractError('INVALID_ARGUMENTS')
        if admitted and admitted.get('error') and previous_nodes is None:
            raise ContractError('WAIT_ENVIRONMENT:' + admitted['error'])
        nodes = []
        for node in args['nodes']:
            if not isinstance(node, dict):
                raise ContractError('INVALID_ARGUMENTS')
            persisted = pinned_by_key.get(node.get('node_key'), {})
            decision = persisted.get('remote_admission') if previous_nodes is not None else admitted
            if not decision:
                if {'remote_admission', 'lease_id', 'backend_kind'} & set(node):
                    raise ContractError('ENVIRONMENT_BINDING_FORBIDDEN')
                nodes.append(node)
                continue
            # Retain the caller's original input for idempotency comparisons.
            if {'remote_admission', 'lease_id', 'backend_kind'} & set(node):
                raise ContractError('ENVIRONMENT_BINDING_FORBIDDEN')
            pin = decision['pin']
            original = {key: node[key] for key in ('environment_ref', 'environment_id', 'node_id') if key in node}
            nodes.append(dict(node, **{
                'remote_admission': {'pin': pin, 'original': original},
                'environment_ref': pin['provider_ref'], 'environment_id': pin['environment_id'],
                'node_id': pin['node_id'], 'lease_id': pin['lease_id'],
            }))
        return dict(args, nodes=nodes)

    def remote_session(self, auth, env_id, *, session_id=None):
        """Find the latest launch whose pinned turn and pairing still belong to this owner."""
        if self.runtime is None:
            return None
        store = self.runtime.store
        with store.lock:
            tasks = [task for task in store.all('tasks') if task.get('environment_ref') == env_id
                     and task.get('remote_admission') and task.get('current_attempt')]
        for task in sorted(tasks, key=lambda row: row.get('created', 0), reverse=True):
            with store.lock:
                attempt = store.get('attempts', task['current_attempt']) or {}
            binding = attempt.get('execution_binding') or {}
            ref = binding.get('ui26_turn_ref') or {}
            allowed = auth.get('allowed_sessions', ())
            if ref.get('scope') != [auth.get('principal'), auth.get('profile')]:
                continue
            try:
                descriptor = _ui26_native_turn().validate_ref(self.runner, ref)
                if not any(descriptor.get(key) in allowed for key in ('native_sid', 'effective_native_sid')):
                    continue
                self._remote_target(binding)
            except Exception:
                continue
            bridge = getattr(self.runner, '_mimi_cloud_bridge', None)
            if bridge is not None:
                sid, _ = bridge.location(task['current_attempt'])
                if sid and (session_id is None or sid == session_id):
                    return {'session_id': sid, 'lease_id': binding['lease_id'],
                            'started_at': bridge.started_at(task['current_attempt'])}
        return None

    def _resolve_common(self, task):
        bound = self.parents.get((task.get('principal_ref'), task.get('scope_ref')))
        if bound is None:
            key = (task.get('principal_ref'), task.get('scope_ref'))
            self.schedule_restore(key, task.get('ui26_turn_ref'))
            return None, self.restore_reasons.get(key, 'WAIT_CAPABILITY')
        turn, parent, settings, context = bound
        rule = settings.get('execution_profiles', {}).get(task.get('execution_profile_ref'))
        if not isinstance(rule, dict) or rule.get('source_profile') != _profile_name(turn.source):
            return None, 'WAIT_CAPABILITY'
        if task.get('remote_admission') or task.get('backend_kind') == 'cloud_harness':
            if rule.get('executor_ref') is not None:
                return None, 'WAIT_CAPABILITY'
            try:
                env, _, _, _ = self._remote_target(task)
            except (ValueError, RuntimeError, PermissionError):
                return None, 'WAIT_ENVIRONMENT'
            capacities = settings.get('resource_capacities', {})
            if not capacities or any(type(v) is not int or v < 1 for v in capacities.values()):
                return None, 'WAIT_RESOURCE'
            return (turn, parent, settings, context, rule, capacities, env.workspace_root,
                    dict(backend_kind='cloud_harness', environment_id=env.environment_id,
                         node_id=env.node_id, lease_id=env.lease_id)), None
        if str(task.get('environment_id', '')).startswith(('env:remote_host:', 'env:cloud_vm:')):
            return None, 'WAIT_ENVIRONMENT'
        env = settings.get('environments', {}).get(task.get('environment_ref'))
        cwd = getattr(parent, 'session_cwd', None) or (None if task.get('ui26_turn_ref') is not None else os.getcwd())
        if not isinstance(env, dict) or not cwd or not env.get('cwd'):
            return None, 'WAIT_ENVIRONMENT'
        if Path(cwd).resolve() != Path(env['cwd']).resolve():
            return None, 'WAIT_ENVIRONMENT'
        capacities = settings.get('resource_capacities', {})
        if not capacities or any(not isinstance(v, int) or isinstance(v, bool) or v < 1 for v in capacities.values()):
            return None, 'WAIT_RESOURCE'
        env_meta = {k: env[k] for k in ('environment_id', 'node_id', 'window_id') if isinstance(env.get(k), str) and env[k].strip()}
        return (turn, parent, settings, context, rule, capacities, str(Path(cwd).resolve()), env_meta), None

    def _resolve(self, task):
        resolved, reason = self._resolve_common(task)
        if reason:
            return None, reason
        turn, parent, settings, context, rule, capacities, cwd, env_meta = resolved
        if env_meta.get('backend_kind') == 'cloud_harness':
            return None, 'WAIT_ENVIRONMENT'
        # An external profile is never a fallback to native model execution.
        if rule.get('executor_ref') is not None:
            return None, 'WAIT_CAPABILITY'
        # Preserve configured native delegation routing, with inherited model only
        # when the existing delegation config deliberately inherits the parent.
        cfg = dict((getattr(turn, 'user_config', {}) or {}).get('delegation') or {})
        if not cfg.get('model'):
            cfg['model'] = getattr(parent, 'model', None)
        if not cfg.get('model') or cfg.get('command'):
            return None, 'WAIT_CAPABILITY'
        capacity = cfg.get('max_concurrent_children')
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            return None, 'WAIT_RESOURCE'
        return (turn, parent, cfg, capacity, capacities, context, env_meta), None

    def _current_external_scope(self, binding, executor_ref):
        bound = self.parents.get((binding.get('principal_ref'), binding.get('scope_ref')))
        check = getattr(self.runner, '_mimi_execution_authorize', None)
        if bound is None or not callable(check):
            return False
        turn = bound[0]
        if (binding.get('native_profile_ref') != _profile_name(turn.source)
                or binding.get('native_session_key') != turn.session_key):
            return False
        try:
            ref = binding.get('ui26_turn_ref')
            if ref is not None:
                _ui26_native_turn().validate_ref(self.runner, ref)
            elif not self.runner._resume_owner_authorized(turn.session_key, turn.source):
                return False
            return check(binding, executor_ref) is True
        except Exception:
            return False

    def _external_profile(self, name):
        catalog = getattr(self.runner, '_mimi_execution_catalog', None)
        if catalog is None or not isinstance(name, str) or not name:
            return None
        profile = getattr(catalog, 'processes', {}).get(name)
        if profile is not None:
            return profile
        return getattr(catalog, 'oar', {}).get(name)

    def _external_binding(self, task, resolved):
        turn, parent, settings, context, rule, capacities, cwd, env_meta = resolved
        from .contracts import ContractError, sanitize_seat_id, validate_mcp_tool_scopes, validate_session_id
        from .execution_port import ScopedMcpBridge
        name = rule.get('executor_ref')
        profile = self._external_profile(name)
        if profile is None:
            return {'status': 'WAIT_CAPABILITY'}
        try:
            Path(profile.cwd).resolve(strict=True).relative_to(Path(cwd).resolve(strict=True))
        except (OSError, ValueError):
            return {'status': 'WAIT_ENVIRONMENT'}
        claims = task.get('resource_claims', {})
        if type(claims.get(profile.resource_key)) is not int or claims[profile.resource_key] < 1:
            return {'status': 'WAIT_RESOURCE'}
        value = dict(profile.descriptor(), ui26_turn_ref=task.get('ui26_turn_ref'),
                     resource_claims=dict(claims), resource_capacities=dict(capacities),
                     native_session_key=turn.session_key, native_profile_ref=_profile_name(turn.source),
                     **env_meta)
        if task.get('seat_id') is not None:
            try:
                value['seat_id'] = sanitize_seat_id(task['seat_id'])
            except ContractError:
                return {'status': 'WAIT_CAPABILITY'}
        raw_sid = (
            task.get('resume_session_id')
            if task.get('resume_session_id') is not None
            else task.get('external_session_id')
        )
        if raw_sid is not None or task.get('resume_required') is True:
            caps = profile.capabilities()
            if not caps.get('resume'):
                return {'status': 'WAIT_CAPABILITY'}
            if raw_sid is None:
                return {'status': 'WAIT_CAPABILITY'}
            try:
                value['external_session_id'] = validate_session_id(raw_sid)
            except ContractError:
                return {'status': 'WAIT_CAPABILITY'}
            if task.get('resume_required') is True:
                value['resume_required'] = True
        profile_scopes = getattr(profile, 'mcp_tool_scopes', ())
        if profile_scopes:
            req_scopes = task.get('mcp_tool_scopes')
            if req_scopes is not None:
                try:
                    scopes = validate_mcp_tool_scopes(req_scopes)
                except ContractError:
                    return {'status': 'WAIT_CAPABILITY'}
                if not set(scopes) <= set(profile_scopes):
                    return {'status': 'WAIT_CAPABILITY'}
            else:
                scopes = profile_scopes
            value['mcp_tool_scopes'] = list(scopes)
            mcp_bridge = getattr(self.runner, '_mimi_plugin_chat_tool_bridge', None)
            host_identity = getattr(self.runner, '_mimi_plugin_host_identity', None)
            if mcp_bridge is not None and host_identity is not None:
                listed = ScopedMcpBridge(
                    mcp_bridge,
                    host_identity,
                    scopes,
                    session_id=turn.session_key,
                    run_id=task.get('task_id'),
                ).list_scoped_tools()
                if listed.get('ok'):
                    value['mcp_tools'] = listed['tools']
        elif task.get('mcp_tool_scopes'):
            return {'status': 'WAIT_CAPABILITY'}
        if not self._current_external_scope(dict(task, **value), name):
            return {'status': 'WAIT_CAPABILITY'}
        return value

    def authorize_external(self, binding, executor_ref):
        # Recheck current authority; config/identity rotation cannot widen a pinned attempt.
        resolved, reason = self._resolve_common(binding)
        if reason or resolved[4].get('executor_ref') != executor_ref:
            return False
        value = self._external_binding(binding, resolved)
        if 'status' in value:
            return False
        pinned_keys = (
            'backend_kind', 'executor_ref', 'executor_revision', 'execution_kind',
            'native_session_key', 'native_profile_ref',
        )
        if not all(binding.get(k) == value[k] for k in pinned_keys):
            return False
        if value.get('backend_kind') == 'oar' and binding.get('oar_runtime') != value.get('oar_runtime'):
            return False
        allowed_scopes = set(value.get('mcp_tool_scopes', ()))
        requested_scopes = set(binding.get('mcp_tool_scopes', ()))
        if not requested_scopes <= allowed_scopes:
            return False
        return True

    def authorize_oar(self, binding, action, details):
        executor_ref = (binding or {}).get('executor_ref')
        if not isinstance(executor_ref, str) or not executor_ref:
            return False
        return self.authorize_external(binding, executor_ref)

    def authorize_inference(self, binding, executor_ref):
        catalog = getattr(self.runner, '_mimi_execution_catalog', None)
        return bool(catalog is not None and executor_ref in catalog.inference
                    and self._current_external_scope(binding, executor_ref))

    def resolve_binding(self, task):
        common, reason = self._resolve_common(task)
        if reason:
            return {'status': reason}
        if common[7].get('backend_kind') == 'cloud_harness':
            turn = common[0]
            return dict(common[7], ui26_turn_ref=task.get('ui26_turn_ref'),
                        resource_capacities=dict(common[5]), native_session_key=turn.session_key,
                        native_profile_ref=_profile_name(turn.source))
        if common[4].get('executor_ref') is not None:
            return self._external_binding(task, common)
        resolved, reason = self._resolve(task)
        if reason:
            return {'status': reason}
        return {'ui26_turn_ref': task.get('ui26_turn_ref'), 'resource_capacities': dict(resolved[4]), 'native_session_key': resolved[0].session_key, 'native_profile_ref': _profile_name(resolved[0].source), **resolved[6]}

    def read_native_receipt(self, binding, delegation_id):
        # Source locator was injected by this host, never supplied by tool JSON.
        key = (binding.get('principal_ref'), binding.get('scope_ref'))
        with self.host_db._lock:
            row = self.host_db._conn.execute('SELECT metadata FROM mimi_gateway_scopes WHERE scope_key=?',
                                            (_identity(list(key)),)).fetchone()
        if row is None:
            return None
        metadata = json.loads(row[0])
        session_key = binding.get('native_session_key', metadata['session_key'])
        if session_key != metadata['session_key'] or binding.get('native_profile_ref', metadata['runtime_profile']) != metadata['runtime_profile']:
            return None
        db = self.runner.session_store._db_for_key(session_key)
        if db is None:
            return None
        with db._lock:
            exists = db._conn.execute("SELECT 1 FROM sqlite_master WHERE name='async_delegations'").fetchone()
            if not exists:
                return None
            return db._conn.execute('SELECT state,result_json FROM async_delegations WHERE delegation_id=?',
                                    (delegation_id,)).fetchone()

    def resolve_native(self, binding):
        resolved, reason = self._resolve(binding)
        if reason:
            raise ValueError(reason)
        turn, parent, cfg, capacity, _, context, _env_meta = resolved
        ref = binding.get('ui26_turn_ref')
        recovery = binding.get('recovery_context')
        refs = binding.get('context_refs', [])
        child_context = context.copy()
        child_context.run(_TURN.set, None)  # native children are not the C0 ingress owner
        return dict(parent_agent=parent, goal=binding['goal'],
                    context=json.dumps({'context_refs': refs, 'recovery_context': recovery}, ensure_ascii=False),
                    credentials_cfg=cfg, max_async_children=capacity,
                    session_key=turn.session_key, origin_ui_session_id=turn.session_id,
                    origin_session_id=turn.session_id, scope_context=child_context,
                    ui26_turn_ref=ref, ui26_runner=self.runner)


class CloudHarnessBridge:
    """Runs one remote Harness turn per durable NativeExecutor reservation."""

    def __init__(self, policy):
        self.policy = policy
        self.instance_id = uuid.uuid4().hex
        self.jobs = {}

    def attach(self, executor):
        self.executor = executor

    def capabilities(self, binding=None):
        return dict(kind='agent_task', backend_kind='cloud_harness', live_input=False,
                    resume=False, native_session_id=True, cancel_receipt=True)

    def preflight(self, binding):
        if binding.get('context_refs') or (binding.get('recovery_context') or {}).get('inputs'):
            return {'status': 'WAIT_CAPABILITY', 'waiting_reason': 'remote_context_transfer_required'}
        try:
            self.policy._remote_target(binding)
        except (ValueError, PermissionError, RuntimeError):
            return {'status': 'WAIT_CAPABILITY', 'waiting_reason': 'remote_environment_unavailable'}
        return None

    def start(self, attempt_id, basis, binding, native_ref):
        job = asyncio.create_task(self._submit(attempt_id, basis, binding))
        self.jobs[attempt_id] = job
        job.add_done_callback(lambda _: self.jobs.pop(attempt_id, None))

    def location(self, attempt_id):
        for event in self.executor.read_events(attempt_id):
            if event['kind'] == 'execution_started' and event.get('remote_run_id'):
                return event['remote_session_id'], event['remote_run_id']
        return None, None

    def started_at(self, attempt_id):
        return next((event.get('occurred_at') for event in self.executor.read_events(attempt_id)
                     if event['kind'] == 'execution_started'), None)

    async def _request(self, binding, payload, receive, *, timeout):
        _, manager, spec, host = self.policy._remote_target(binding)
        argv = await asyncio.to_thread(manager.runtime_request_argv, spec, host)
        data = json.dumps(payload, ensure_ascii=False).encode()
        if len(data) > 1024 * 1024:
            raise ValueError('remote_request_too_large')
        async with asyncio.timeout(timeout):
            process = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=1024 * 1024,
            )
            try:
                process.stdin.write(data)
                await process.stdin.drain()
                process.stdin.close()
                async for line in process.stdout:
                    receive(json.loads(line))
                if await process.wait() != 0:
                    raise RuntimeError('remote_transport_failed')
            finally:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()

    async def _submit(self, attempt_id, basis, binding):
        def receive(row):
            event = row.get('event') or {}
            if event.get('type') == 'turn.started' and row.get('run_id') and row.get('session_id'):
                self.executor.bind_session(attempt_id, row['session_id'])
                self.executor.event(attempt_id, 'execution_started', dict(
                    basis=basis, environment_id=binding['environment_id'], node_id=binding['node_id'],
                    remote_session_id=row['session_id'], remote_run_id=row['run_id'], occurred_at=time.time()))
                if self.executor._row(attempt_id)['stop_id']:
                    asyncio.create_task(self.stop_remote(attempt_id))
            result = row.get('result')
            if result:
                self._finish(attempt_id, basis, result)

        try:
            await self._request(binding, {'operation': 'submit', 'goal': binding['goal']}, receive, timeout=3600)
        except (ValueError, OSError, RuntimeError, PermissionError, TimeoutError):
            self.executor.event(attempt_id, 'execution_error', {
                'error_class': 'REMOTE_TRANSPORT_UNKNOWN', 'retry_state': 'RECONCILING'})
        if self.executor._row(attempt_id)['phase'] in ('BOUND', 'RUNNING'):
            self.executor.event(attempt_id, 'execution_error', {
                'error_class': 'REMOTE_OUTCOME_UNKNOWN', 'retry_state': 'RECONCILING'})

    def _finish(self, attempt_id, basis, result):
        status = result.get('status')
        sid, rid = self.location(attempt_id)
        if rid is None or (result.get('session_id'), result.get('run_id')) != (sid, rid):
            return
        if status not in ('completed', 'failed', 'cancelled', 'interrupted'):
            return
        receipt_id = f'remote:{rid}:result'
        summary = result.get('plain_text')
        self.executor.event(attempt_id, 'execution_finished', dict(
            basis=basis, receipt_id=receipt_id, result_ref=receipt_id,
            receipt={'results': [{'status': status, 'summary': summary if isinstance(summary, str) else ''}],
                     'remote_session_id': sid, 'remote_run_id': rid}))
        # The remote turn's terminal state confirms the turn ended. Separate
        # background processes or descendant tools have no quiet receipt here.
        self.executor.event(attempt_id, 'execution_quiet', {
            'reason': 'remote_harness_turn_terminal', 'remote_run_id': rid})

    async def reconcile(self, attempt_id, row):
        if row['phase'] == 'TERMINAL' or attempt_id in self.jobs:
            return
        sid, rid = self.location(attempt_id)
        if rid is None:
            return
        try:
            await self._request(row['content']['execution_binding'],
                {'operation': 'read', 'session_id': sid, 'run_id': rid},
                lambda response: self._finish(attempt_id, row['content']['basis'], response['result']),
                timeout=30)
        except (ValueError, OSError, RuntimeError, PermissionError, TimeoutError):
            return

    def stop(self, attempt_id):
        # NativeExecutor already wrote the stop request. A local SSH process
        # ending is insufficient to claim the remote turn stopped.
        return False

    async def stop_remote(self, attempt_id):
        row = self.executor._row(attempt_id)
        sid, rid = self.location(attempt_id)
        if not row or not row['stop_id'] or rid is None:
            return False
        results = []
        try:
            await self._request(row['content']['execution_binding'],
                {'operation': 'stop', 'session_id': sid, 'run_id': rid, 'stop_id': row['stop_id']},
                lambda reply: results.append(reply['result']), timeout=20)
        except (ValueError, OSError, RuntimeError, PermissionError, TimeoutError):
            return False
        return bool(results and results[0].get('status') in ('stopping', 'cancelled', 'stopped', 'completed'))

    def snapshot(self, attempt_id):
        sid, rid = self.location(attempt_id)
        return {'known': rid is not None, 'session_id': sid, 'run_id': rid}


class GatewayService:
    def __init__(self, runtime, policy, loop, *, accepting=True):
        self.runtime, self.policy, self.loop = runtime, policy, loop
        self.accepting = accepting
        self.closed = False

    async def command(self, method, args, turn, agent):
        if method not in METHODS or not isinstance(args, dict) or set(args) != set(METHODS[method]):
            return rejected(args if isinstance(args, dict) else {}, 'INVALID_ARGUMENTS')
        owner_state = (
            self.runtime.wake_owner_state()
            if hasattr(self.runtime, 'wake_owner_state')
            else 'UNAVAILABLE_NO_OWNER'
        )
        if self.closed or (not self.accepting and method in ('submit_plan', 'resume_task')):
            res = rejected(args, 'CAPABILITY_UNAVAILABLE:intake_disabled')
            res['wake_owner_state'] = owner_state
            return res
        # The trusted host resolves scope/authorization from the actual native turn, not tool JSON.
        try:
            ctx = await asyncio.to_thread(self.policy.authorize_context, turn, agent)
        except Exception:
            return rejected(args, 'WAIT_CAPABILITY:current_authority')
        if not isinstance(ctx, dict) or not all(ctx.get(k) for k in ('principal_ref', 'scope_ref', 'origin_event_id')):
            return rejected(args, 'SCOPE_MISMATCH')
        ctx = {k: ctx[k] for k in ('principal_ref', 'scope_ref', 'origin_event_id', 'ui26_turn_ref') if k in ctx}
        ctx['writer_epoch'] = self.runtime.writer_epoch
        if method == 'list_tasks':
            snap = self.runtime.console_snapshot(ctx=ctx)
            return {**snap, 'tasks': snap['task_tree'], 'count': len(snap['task_tree'])}
        from .contracts import ContractError
        try:
            if method == 'submit_plan':
                pin = getattr(self.policy, 'pin_plan_environments', None)
                if pin is not None:
                    args = pin(ctx, args, turn, agent)
            res = getattr(self.runtime, method)(ctx, **args)
            if method != 'status' and isinstance(res, dict) and 'wake_owner_state' not in res:
                res = dict(res, wake_owner_state=owner_state)
                if owner_state != 'ACTIVE' and res.get('outcome') == 'ACCEPTED' and not res.get('waiting_reason'):
                    res['waiting_reason'] = 'WAKE_OWNER_UNAVAILABLE'
            if isinstance(res, dict) and res.get('outcome') == 'ACCEPTED':
                if method == 'submit_plan' and isinstance(res.get('refs'), dict):
                    task_ids = [tid for tid in res['refs'].values() if isinstance(tid, str) and tid]
                    if task_ids:
                        ctx_id = getattr(agent, '_ui26_identity_context', None) if agent is not None else None
                        ref = ctx.get('ui26_turn_ref') if isinstance(ctx.get('ui26_turn_ref'), dict) else None
                        src = getattr(turn, 'source', None)
                        sid = getattr(turn, 'session_id', None) or ''
                        origin_sid = (
                            (ctx_id.get('origin_session_id') if isinstance(ctx_id, dict) else None)
                            or getattr(src, 'chat_id', None)
                            or sid
                        )
                        run_id = (
                            (ctx_id.get('run_id') if isinstance(ctx_id, dict) else None)
                            or getattr(turn, 'run_id', None)
                            or (ref.get('operation_id') if ref else None)
                            or getattr(turn, 'inbound_message_id', None)
                            or f'orch:{origin_sid or sid or "default"}'
                        )
                        msg_id = (
                            (ctx_id.get('stream_message_id') if isinstance(ctx_id, dict) else None)
                            or getattr(turn, 'inbound_message_id', None)
                        )
                        try:
                            prof = _profile_name(src) if src is not None else 'default'
                        except ModuleNotFoundError:
                            prof = getattr(src, 'profile', None) or 'default'
                        self.policy.record_task_run_binding(
                            task_ids,
                            run_id=run_id,
                            session_id=sid or origin_sid,
                            origin_session_id=origin_sid or sid,
                            message_id=msg_id,
                            ui26_turn_ref=ref,
                            principal_ref=ctx.get('principal_ref'),
                            scope_ref=ctx.get('scope_ref'),
                            runtime_profile=prof,
                        )
                        self.policy.emit_collab_plan(task_ids)
                elif method in ('amend_task', 'append_context', 'stop_task', 'resume_task') and isinstance(args.get('task_id'), str):
                    self.policy.emit_collab_for_tasks((), task_event_task_ids=(args['task_id'],))
            return res
        except ContractError as exc:
            return rejected(args, str(exc))

    async def close(self):
        self.accepting = False
        await self.runtime.close()  # preserves native workers, effects and host-owned connection
        self.closed = True


def _runner_dead(runtime):
    if runtime is None:
        return True
    if getattr(runtime, '_closed', False):
        return True
    runner = getattr(runtime, '_runner', None)
    return runner is not None and runner.done()


def capabilities(runner):
    service = getattr(runner, '_mimi_orchestration', None)
    runtime = getattr(service, 'runtime', None) if service is not None else None
    dead = _runner_dead(runtime) if service is not None else True
    owner_state = (
        runtime.wake_owner_state()
        if runtime is not None and hasattr(runtime, 'wake_owner_state')
        else 'UNAVAILABLE_NO_OWNER'
    )
    waiting_reason = getattr(runner, '_mimi_orchestration_reason', None)
    if waiting_reason is None and service is not None and not service.closed:
        if dead:
            waiting_reason = 'RUNTIME_RUNNER_DEAD'
        elif owner_state != 'ACTIVE':
            waiting_reason = 'WAKE_OWNER_UNAVAILABLE'
    healthy = service is not None and not service.closed and not dead
    return {'enabled': healthy,
            'accepting': bool(healthy and service.accepting),
            'wake_owner_state': owner_state,
            'waiting_reason': waiting_reason,
            'provider_verified': False, 'live_gateway_verified': False}


async def start_gateway(runner):
    """Host startup hook; policy is installed by the authorized embedding host."""
    previous = getattr(runner, '_mimi_orchestration', None)
    if previous is not None and not previous.closed and not _runner_dead(getattr(previous, 'runtime', None)):
        return capabilities(runner)
    if previous is not None and not previous.closed and _runner_dead(getattr(previous, 'runtime', None)):
        previous.accepting = False
        previous.closed = True
        runner._mimi_orchestration = None
    # Use the same profile-local configuration source as the native gateway.
    from hermes_cli.config import load_config_readonly
    config = load_config_readonly().get('mimi_orchestration', {})
    if config.get('enabled') is not True:
        runner._mimi_orchestration_reason = 'DISABLED'
        return capabilities(runner)
    from .store import Store
    from .runtime import Runtime
    from .native_executor import NativeExecutor
    from .native_bridge import HermesNativeBridge
    session_db = getattr(runner, '_session_db', None)
    host_db = getattr(session_db, '_db', session_db)
    if host_db is None or getattr(host_db, '_conn', None) is None:
        runner._mimi_orchestration_reason = 'CAPABILITY_UNAVAILABLE:host_database'
        return capabilities(runner)
    prev_policy = getattr(previous, 'policy', None) if previous is not None else None
    policy = prev_policy if prev_policy is not None else HostPolicy(runner, config, host_db)
    runner._mimi_orchestration_policy = policy
    loop = asyncio.get_running_loop()
    store = Store(host_db._conn, lock=host_db._lock)
    epoch = store.acquire_writer(policy.writer_owner)
    bridge = getattr(runner, '_mimi_native_bridge', None)
    if bridge is None:
        bridge = HermesNativeBridge(loop, policy.resolve_native, receipt_reader=policy.read_native_receipt)
        runner._mimi_native_bridge = bridge
    runtime = Runtime(store, None, writer_epoch=epoch, resolve_binding=policy.resolve_binding,
                      verifiers=getattr(policy, 'verifiers', None), notify=getattr(policy, 'notify', None),
                      capsule_reader=getattr(policy, 'read_result_capsule', None),
                      quiet_hours=config.get('quiet_hours'),
                      recovery_cooldown=config.get('recovery_cooldown', 0.5),
                      max_zero_progress_retries=config.get('max_zero_progress_retries', 3))
    adapter = NativeExecutor(host_db._conn, bridge, runtime.record_native_event, lock=host_db._lock)
    from .input_adapter import InputAdapter
    input_bridge = bridge.input_bridge
    if input_bridge is None:
        input_bridge = InputAdapter(loop, runtime, adapter.event, adapter.read_events)
    else:
        # Live native children retain this object across writer takeover.
        input_bridge.runtime = runtime
        input_bridge.emit_event = adapter.event
        input_bridge.read_events = adapter.read_events
    adapter.input_adapter = input_bridge
    bridge.input_bridge = input_bridge
    from .execution_port import WorkdirLeaseRegistry
    from .executor_router import ExecutorRouter
    from .oar_adapter import OarExecutorAdapter
    from .process_bridge import ProcessBridge
    catalog = getattr(runner, '_mimi_execution_catalog', None)
    workdir_leases = getattr(runner, '_mimi_workdir_leases', None)
    if workdir_leases is None:
        workdir_leases = WorkdirLeaseRegistry()
        runner._mimi_workdir_leases = workdir_leases
    mcp_bridge = getattr(runner, '_mimi_plugin_chat_tool_bridge', None)
    process_bridge = getattr(runner, '_mimi_process_bridge', None)
    process_adapter = None
    if process_bridge is not None or (catalog is not None and catalog.processes):
        if process_bridge is None:
            process_bridge = ProcessBridge(
                loop, catalog.processes, policy.authorize_external,
                workdir_leases=workdir_leases, mcp_bridge=mcp_bridge,
            )
            runner._mimi_process_bridge = process_bridge
        else:
            # Keep live handles across writer takeover; never silently rebind argv.
            process_bridge.authorize = policy.authorize_external
            process_bridge.workdir_leases = workdir_leases
            process_bridge.mcp_bridge = mcp_bridge
        process_adapter = NativeExecutor(host_db._conn, process_bridge, runtime.record_native_event,
                                         input_adapter=process_bridge, lock=host_db._lock)
    oar_profiles = getattr(catalog, 'oar', None) if catalog is not None else None
    oar_adapter = getattr(runner, '_mimi_oar_adapter', None)
    if oar_adapter is not None or oar_profiles:
        if oar_adapter is None:
            oar_adapter = OarExecutorAdapter(
                connection=host_db._conn,
                store=store,
                lock=host_db._lock,
                profiles=oar_profiles,
                authorize=policy.authorize_oar,
                record_native_event=runtime.record_native_event,
                workdir_leases=workdir_leases,
                mcp_bridge=mcp_bridge,
            )
            runner._mimi_oar_adapter = oar_adapter
        else:
            # Retain live OAR session records and leases across same-host writer takeover.
            oar_adapter.connection = host_db._conn
            oar_adapter.store = store
            oar_adapter.lock = host_db._lock
            oar_adapter.authorize = policy.authorize_oar
            oar_adapter.record_native_event = runtime.record_native_event
            oar_adapter.workdir_leases = workdir_leases
            oar_adapter.mcp_bridge = mcp_bridge
    runner._mimi_inference_ports = catalog.inference_ports(policy.authorize_inference) if catalog else {}
    cloud = getattr(runner, '_mimi_cloud_bridge', None)
    if cloud is None:
        cloud = runner._mimi_cloud_bridge = CloudHarnessBridge(policy)

    class CloudExecutor(NativeExecutor):
        async def request_stop(self, attempt_id, native_ref, stop_id):
            outcome = await super().request_stop(attempt_id, native_ref, stop_id)
            if outcome.get('error') == 'stop_unconfirmed' and await self.bridge.stop_remote(attempt_id):
                return {'status': 'STOP_REQUESTED', 'native_ref': native_ref}
            return outcome

    class CloudRouter(ExecutorRouter):
        def _backend(self, binding):
            if (binding or {}).get('backend_kind') == 'cloud_harness':
                return cloud_executor
            return super()._backend(binding)

    cloud_executor = CloudExecutor(host_db._conn, cloud, runtime.record_native_event, lock=host_db._lock)
    runtime.adapter = CloudRouter(store, adapter, process_adapter, oar_adapter)
    policy.runtime = runtime
    _install_collab_store_observer(store, policy)
    await policy.restore_accepted(store)
    await adapter.replay_events()
    await runtime.start()
    runner._mimi_orchestration = GatewayService(runtime, policy, loop, accepting=config.get('accepting', True) is True)
    runner._mimi_orchestration_reason = None
    return capabilities(runner)


async def stop_gateway(runner):
    service = getattr(runner, '_mimi_orchestration', None)
    if service is not None:
        await service.close()
