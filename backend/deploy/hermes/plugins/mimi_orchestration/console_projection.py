"""Pure read-only Runtime Console projection over authoritative orchestration facts.

Every missing identity, capacity, environment, node, window or metric remains
``None`` (rendered as ``UNKNOWN`` in UI). Never invents demo counts, synthetic
capacities, or fake running states.
"""
from __future__ import annotations

import re

_SAFE_TOKEN = re.compile(r'^[A-Za-z0-9._:@/+=-]{1,160}$')
_SAFE_REF = re.compile(r'^(?:mimi|exec)-[0-9a-f]{32}:result$|^artifact:[A-Za-z0-9._:/-]{1,160}$|^[A-Za-z0-9._:-]{1,160}$')

TAKEOVER_WAIT_REASONS = frozenset({
    'waiting_user', 'WAIT_USER',
    'waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED',
    'waiting_takeover', 'WAIT_TAKEOVER',
})
TAKEOVER_EVENT_KINDS = frozenset({
    'waiting_user', 'user_input_required',
    'waiting_auth', 'auth_required',
    'waiting_takeover', 'takeover_required',
})
FAILURE_REPAIR_KINDS = frozenset({
    'result_verification_failed', 'result_verifier_unavailable',
    'result_basis_unresolved', 'failed_acceptance', 'acceptance_failed',
    'invalid_priority', 'executor_required_input_unsupported', 'executor_preflight_failed',
    'deadline_exceeded', 'zero_progress_limit_exceeded', 'result_capsule_invalid',
    'required_input_unconsumed', 'terminal_result_unresolved', 'premature_stop', 'stranded',
    'provider_failed', 'effect_class_blocks_auto_retry',
})


def sanitize_token(value):
    """Return a clean non-path token string, or None when missing/unsafe."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or '/' in text or '\\' in text or '..' in text:
        return None
    return text if _SAFE_TOKEN.fullmatch(text) else None


def sanitize_id(value):
    """Return a safe environment/node/window/task identifier, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or '\0' in text or len(text) > 160:
        return None
    if text.startswith('/') or '\\' in text or '..' in text:
        return None
    return text


def sanitize_ref(value):
    """Return a safe log/result reference token (never a raw filesystem path)."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or '\0' in text or text.startswith('/') or '\\' in text or '..' in text:
        return None
    return text if _SAFE_REF.fullmatch(text) else None


def _pick_first(*values, sanitizer=sanitize_id):
    for value in values:
        cleaned = sanitizer(value)
        if cleaned is not None:
            return cleaned
    return None


def _extract_env_fields(task, attempt=None, task_events=()):
    binding = (attempt or {}).get('execution_binding') if isinstance(attempt, dict) else None
    if not isinstance(binding, dict):
        binding = {}
    latest_env = None
    latest_node = None
    latest_window = None
    for ev in reversed(task_events):
        if not isinstance(ev, dict):
            continue
        if latest_env is None:
            latest_env = sanitize_id(ev.get('environment_id'))
        if latest_node is None:
            latest_node = sanitize_id(ev.get('node_id'))
        if latest_window is None:
            latest_window = sanitize_id(ev.get('window_id'))
        if latest_env and latest_node and latest_window:
            break
    env_ref = sanitize_id(task.get('environment_ref'))
    environment_id = _pick_first(
        latest_env,
        (attempt or {}).get('environment_id') if isinstance(attempt, dict) else None,
        binding.get('environment_id'),
        task.get('environment_id'),
        env_ref,
    )
    node_id = _pick_first(
        latest_node,
        (attempt or {}).get('node_id') if isinstance(attempt, dict) else None,
        binding.get('node_id'),
        task.get('node_id'),
    )
    window_id = _pick_first(
        latest_window,
        (attempt or {}).get('window_id') if isinstance(attempt, dict) else None,
        binding.get('window_id'),
        task.get('window_id'),
    )
    return environment_id, env_ref, node_id, window_id


def _extract_takeover(task, attempt=None, task_events=()):
    wr = task.get('waiting_reason')
    repair = task.get('repair_needed') if isinstance(task.get('repair_needed'), dict) else {}
    repair_kind = repair.get('kind')
    latest_ev = next(
        (e for e in reversed(task_events) if isinstance(e, dict) and e.get('kind') in TAKEOVER_EVENT_KINDS),
        None,
    )
    pending = (
        task.get('stop_requested') is not True
        and task.get('disposition') != 'SATISFIED'
        and (wr in TAKEOVER_WAIT_REASONS or repair_kind in ('waiting_user', 'waiting_auth', 'waiting_takeover', 'auth_required'))
    )
    if not pending:
        return None
    kind = (
        repair_kind
        or (wr if wr in TAKEOVER_WAIT_REASONS else None)
        or (latest_ev.get('kind') if latest_ev else None)
        or 'waiting_takeover'
    )
    reason = None
    prompt = None
    for candidate in (
        repair.get('prompt'),
        latest_ev.get('prompt') if latest_ev else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            prompt = candidate.strip()[:500]
            break
    for candidate in (
        repair.get('reason'),
        repair.get('error'),
        latest_ev.get('reason') if latest_ev else None,
        wr,
    ):
        if isinstance(candidate, str) and candidate.strip():
            reason = candidate.strip()[:500]
            break
    return {
        'pending': True,
        'kind': kind,
        'reason': reason,
        'prompt': prompt,
        'attempt_id': (attempt or {}).get('attempt_id') if isinstance(attempt, dict) else task.get('current_attempt'),
    }


def _extract_activity(task, attempt=None, task_events=()):
    attempt_id = (attempt or {}).get('attempt_id') if isinstance(attempt, dict) else task.get('current_attempt')
    phase = (attempt or {}).get('phase') if isinstance(attempt, dict) else None
    quiet = (attempt or {}).get('quiet') if isinstance(attempt, dict) else None
    latest = task_events[-1] if task_events else None
    stored_act = (attempt or {}).get('activity') if isinstance(attempt, dict) and isinstance(attempt.get('activity'), dict) else {}
    kind = None
    summary = None
    tool = None
    observed_at = None
    if isinstance(latest, dict):
        kind = latest.get('kind') or latest.get('event_type')
        for field in ('activity', 'summary', 'detail', 'prompt', 'reason', 'error'):
            val = latest.get(field)
            if isinstance(val, str) and val.strip():
                summary = val.strip()[:240]
                break
        if isinstance(latest.get('tool'), str) and latest['tool'].strip():
            tool = latest['tool'].strip()[:120]
        if isinstance(latest.get('occurred_at'), (int, float)):
            observed_at = latest['occurred_at']
        elif isinstance(latest.get('observed_at'), (int, float)):
            observed_at = latest['observed_at']
    if kind is None:
        kind = stored_act.get('kind')
    if summary is None and isinstance(stored_act.get('summary'), str):
        summary = stored_act['summary'][:240]
    if tool is None and isinstance(stored_act.get('tool'), str):
        tool = stored_act['tool'][:120]
    if observed_at is None and isinstance(stored_act.get('observed_at'), (int, float)):
        observed_at = stored_act['observed_at']
    active = bool(attempt and not quiet and phase in ('RESERVED', 'BOUND', 'STARTING', 'RUNNING', 'STOPPING', 'TERMINAL'))
    if not any((kind, summary, tool, phase, attempt_id)):
        return None
    return {
        'attempt_id': attempt_id,
        'phase': phase,
        'quiet': quiet,
        'active': active,
        'kind': kind,
        'tool': tool,
        'summary': summary,
        'observed_at': observed_at,
    }


def _extract_failure(task, attempt=None, task_events=(), task_results=()):
    repair = task.get('repair_needed') if isinstance(task.get('repair_needed'), dict) else None
    repair_kind = repair.get('kind') if repair else None
    last_error_ev = next(
        (e for e in reversed(task_events) if isinstance(e, dict) and e.get('kind') == 'execution_error'),
        None,
    )
    current_result = next(
        (r for r in task_results if r.get('result_id') == task.get('result_id')),
        None,
    )
    invalid_result = bool(current_result and (current_result.get('valid') is False or current_result.get('verification_error')))
    attempt_failed = bool(isinstance(attempt, dict) and attempt.get('phase') == 'FAILED')
    if repair_kind in FAILURE_REPAIR_KINDS or last_error_ev or invalid_result or attempt_failed:
        error_msg = None
        for candidate in (
            repair.get('error') if repair else None,
            repair.get('reason') if repair else None,
            last_error_ev.get('error') if last_error_ev else None,
            last_error_ev.get('error_class') if last_error_ev else None,
            current_result.get('verification_error') if current_result else None,
        ):
            if isinstance(candidate, str) and candidate.strip():
                error_msg = candidate.strip()[:300]
                break
        return {
            'kind': repair_kind or (last_error_ev.get('error_class') if last_error_ev else None) or ('invalid_result' if invalid_result else 'failed'),
            'error': error_msg,
            'attempt_id': (attempt or {}).get('attempt_id') if isinstance(attempt, dict) else task.get('current_attempt'),
        }
    return None


def _extract_cancellation(task, attempt=None):
    stop_requested = task.get('stop_requested') is True
    cancelled = task.get('disposition') == 'CANCELLED' or (isinstance(attempt, dict) and attempt.get('phase') in ('CANCELLED', 'CANCEL_REQUESTED', 'STOPPING'))
    if not (stop_requested or cancelled):
        return None
    quiet = (attempt or {}).get('quiet') if isinstance(attempt, dict) else None
    phase = (attempt or {}).get('phase') if isinstance(attempt, dict) else None
    confirmed = bool(quiet is True or phase == 'CANCELLED' or (not attempt and task.get('disposition') == 'CANCELLED'))
    reason = task.get('stop_reason') if isinstance(task.get('stop_reason'), str) and task.get('stop_reason').strip() else None
    return {
        'stop_requested': stop_requested,
        'confirmed': confirmed,
        'quiet': quiet,
        'phase': phase,
        'reason': reason,
        'attempt_id': (attempt or {}).get('attempt_id') if isinstance(attempt, dict) else None,
    }


def _extract_links(task_events=(), task_results=()):
    log_refs = []
    result_links = []
    seen_logs = set()
    seen_results = set()
    for ev in task_events:
        if not isinstance(ev, dict):
            continue
        for key in ('log_ref', 'evidence_ref'):
            ref = sanitize_ref(ev.get(key))
            if ref and ref not in seen_logs:
                seen_logs.add(ref)
                log_refs.append(ref)
        ref = sanitize_ref(ev.get('result_ref'))
        if ref and ref not in seen_results:
            seen_results.add(ref)
            result_links.append({'ref': ref, 'attempt_id': ev.get('attempt_id'), 'verification': None})
    for res in task_results:
        if not isinstance(res, dict):
            continue
        ref = sanitize_ref(res.get('result_ref'))
        if not ref:
            continue
        valid, verified = res.get('valid'), res.get('verified')
        verification = (
            'verified' if valid is True and verified is True
            else 'unverified' if valid is True and verified is False
            else 'invalid' if valid is False
            else None
        )
        if ref in seen_results:
            for item in result_links:
                if item['ref'] == ref:
                    item['result_id'] = res.get('result_id')
                    item['verification'] = verification
        else:
            seen_results.add(ref)
            result_links.append({
                'ref': ref,
                'result_id': res.get('result_id'),
                'attempt_id': res.get('attempt_id'),
                'verification': verification,
            })
    return log_refs, result_links


def project_native_console(*, tasks, attempts, events, results, repo_id=None, revision=None, observed_at=None, source='mimi_orchestration.store', resource_capacities=None):
    """Build a complete, truthful Runtime Console projection from native store rows.

    Returns ``(per_task, per_attempt, console)`` where every missing field is
    ``None`` (never fabricated).
    """
    tasks_by_id = {t['task_id']: t for t in tasks if isinstance(t, dict) and t.get('task_id')}
    attempts_by_id = {a['attempt_id']: a for a in attempts if isinstance(a, dict) and a.get('attempt_id')}

    # Build child relationships from explicit parent_task_id (and track dependency edges separately).
    children_map = {tid: [] for tid in tasks_by_id}
    for tid, task in tasks_by_id.items():
        parent_id = sanitize_id(task.get('parent_task_id'))
        if parent_id and parent_id in children_map and parent_id != tid:
            children_map[parent_id].append(tid)

    events_by_attempt = {}
    events_by_task = {tid: [] for tid in tasks_by_id}
    for ev in events:
        if not isinstance(ev, dict):
            continue
        aid = ev.get('attempt_id')
        if aid in attempts_by_id:
            events_by_attempt.setdefault(aid, []).append(ev)
            tid = attempts_by_id[aid].get('task_id')
            if tid in events_by_task:
                events_by_task[tid].append(ev)

    results_by_task = {tid: [] for tid in tasks_by_id}
    for res in results:
        if isinstance(res, dict) and res.get('task_id') in results_by_task:
            results_by_task[res['task_id']].append(res)

    # Observe resource capacities only from explicit host config or attempt bindings.
    observed_capacities = {}
    if isinstance(resource_capacities, dict):
        for k, v in resource_capacities.items():
            if isinstance(k, str) and type(v) is int and v > 0:
                observed_capacities[k] = v
    for a in attempts_by_id.values():
        binding = a.get('execution_binding') if isinstance(a.get('execution_binding'), dict) else {}
        caps = binding.get('resource_capacities')
        if isinstance(caps, dict):
            for k, v in caps.items():
                if isinstance(k, str) and type(v) is int and v > 0 and k not in observed_capacities:
                    observed_capacities[k] = v

    per_task = {}
    per_attempt = {}
    locks = []
    seat_counts = {}
    active_workers = []
    waiting_takeover = []
    failures = []
    cancellations = []
    queues = []
    all_log_refs = []
    all_result_links = []
    seen_all_logs = set()
    seen_all_results = set()

    for aid, attempt in attempts_by_id.items():
        tid = attempt.get('task_id')
        task = tasks_by_id.get(tid, {})
        a_events = events_by_attempt.get(aid, [])
        a_results = [r for r in results_by_task.get(tid, []) if r.get('attempt_id') == aid]
        env_id, env_ref, node_id, window_id = _extract_env_fields(task, attempt, a_events)
        activity = _extract_activity(task, attempt, a_events)
        log_refs, result_links = _extract_links(a_events, a_results)
        seat = sanitize_id(task.get('execution_profile_ref'))
        active_locks = []
        if not attempt.get('quiet'):
            for res_key, units in sorted((attempt.get('claims') or {}).items()):
                lock_row = {
                    'owner_ref': aid,
                    'task_id': tid,
                    'seat': seat,
                    'resource': res_key,
                    'units': units,
                    'environment_id': env_id,
                    'held': True,
                }
                active_locks.append(lock_row)
                locks.append(lock_row)
        binding = attempt.get('execution_binding') if isinstance(attempt.get('execution_binding'), dict) else {}
        model = binding.get('model') if isinstance(binding.get('model'), str) and binding.get('model').strip() else None
        per_attempt[aid] = {
            'seat': seat,
            'environment_id': env_id,
            'environment_ref': env_ref,
            'node_id': node_id,
            'window_id': window_id,
            'model': model,
            'activity': activity,
            'locks': active_locks,
            'log_refs': log_refs,
            'result_links': result_links,
        }
        if not attempt.get('quiet') and attempt.get('phase') in ('RESERVED', 'BOUND', 'STARTING', 'RUNNING', 'STOPPING', 'RECONCILING', 'UNKNOWN', 'TERMINAL'):
            seat_key = seat or 'UNKNOWN'
            seat_counts[seat_key] = seat_counts.get(seat_key, 0) + 1
            worker_state = 'AWAITING_QUIET' if attempt.get('phase') == 'TERMINAL' else attempt.get('phase')
            active_workers.append({
                'attempt_id': aid,
                'task_id': tid,
                'parent_task_id': sanitize_id(task.get('parent_task_id')),
                'seat': seat,
                'state': worker_state,
                'quiet': attempt.get('quiet'),
                'stop_requested': task.get('stop_requested') is True,
                'admission_held': task.get('admission_held') is True,
                'environment_id': env_id,
                'node_id': node_id,
                'window_id': window_id,
                'model': model,
                'activity': activity,
                'locks': active_locks,
                'log_refs': log_refs,
                'result_links': result_links,
            })

    task_tree = []
    for tid, task in tasks_by_id.items():
        current_aid = task.get('current_attempt')
        attempt = attempts_by_id.get(current_aid)
        t_events = events_by_task.get(tid, [])
        t_results = results_by_task.get(tid, [])
        env_id, env_ref, node_id, window_id = _extract_env_fields(task, attempt, t_events)
        parent_id = sanitize_id(task.get('parent_task_id'))
        child_ids = list(children_map.get(tid, []))
        seat = sanitize_id(task.get('execution_profile_ref'))
        activity = _extract_activity(task, attempt, t_events)
        takeover = _extract_takeover(task, attempt, t_events)
        failure = _extract_failure(task, attempt, t_events, t_results)
        cancellation = _extract_cancellation(task, attempt)
        log_refs, result_links = _extract_links(t_events, t_results)
        task_locks = list(per_attempt[current_aid]['locks']) if current_aid in per_attempt else []
        phase = attempt.get('phase') if attempt else None
        is_running = bool(attempt and not attempt.get('quiet') and phase in ('BOUND', 'RUNNING', 'STOPPING', 'TERMINAL'))
        queued = bool(
            task.get('disposition') == 'OPEN'
            and task.get('stop_requested') is not True
            and not is_running
            and failure is None
            and (
                attempt is None
                or phase == 'RESERVED'
                or task.get('admission_held') is True
                or task.get('waiting_reason') in ('WAIT_DEPENDENCY', 'WAIT_RESOURCE', 'WAIT_HOLD', 'WAIT_ENVIRONMENT', 'WAIT_CAPABILITY', 'WAIT_PROVIDER')
            )
        )
        per_task[tid] = {
            'parent_task_id': parent_id,
            'child_task_ids': child_ids,
            'seat': seat,
            'environment_id': env_id,
            'environment_ref': env_ref,
            'node_id': node_id,
            'window_id': window_id,
            'locks': task_locks,
            'activity': activity,
            'takeover': takeover,
            'failure': failure,
            'cancellation': cancellation,
            'queued': queued,
            'log_refs': log_refs,
            'result_links': result_links,
        }
        raw_disp = str(task.get('disposition', 'UNKNOWN'))
        task_state = (
            'NATIVE_AWAITING_QUIET'
            if raw_disp == 'SATISFIED' and attempt is not None and attempt.get('quiet') is False
            else 'NATIVE_' + raw_disp
        )
        task_tree.append({
            'task_id': tid,
            'parent_task_id': parent_id,
            'child_task_ids': child_ids,
            'dependencies': [d.get('task_id') for d in task.get('dependencies', []) if isinstance(d, dict) and d.get('task_id')],
            'goal': task.get('goal'),
            'state': task_state,
            'disposition': task.get('disposition'),
            'goal_satisfied': bool(raw_disp == 'SATISFIED' and (attempt is None or attempt.get('quiet') is True)),
            'phase': phase,
            'quiet': attempt.get('quiet') if attempt else None,
            'current_attempt_id': current_aid,
            'seat': seat,
            'environment_id': env_id,
            'node_id': node_id,
            'window_id': window_id,
            'waiting_reason': task.get('waiting_reason'),
            'admission_held': task.get('admission_held') is True,
            'hold_reason': task.get('hold_reason'),
            'stop_requested': task.get('stop_requested') is True,
            'activity': activity,
            'takeover': takeover,
            'failure': failure,
            'cancellation': cancellation,
            'queued': queued,
            'locks': task_locks,
            'log_refs': log_refs,
            'result_links': result_links,
        })
        if takeover:
            waiting_takeover.append({
                'task_id': tid,
                'goal': task.get('goal'),
                'seat': seat,
                'environment_id': env_id,
                'node_id': node_id,
                'window_id': window_id,
                **takeover,
            })
        if failure:
            failures.append({
                'task_id': tid,
                'goal': task.get('goal'),
                'seat': seat,
                'environment_id': env_id,
                'node_id': node_id,
                **failure,
            })
        if cancellation:
            cancellations.append({
                'task_id': tid,
                'goal': task.get('goal'),
                'seat': seat,
                'environment_id': env_id,
                'node_id': node_id,
                **cancellation,
            })
        if queued:
            queues.append({
                'task_id': tid,
                'goal': task.get('goal'),
                'seat': seat,
                'phase': phase,
                'waiting_reason': task.get('waiting_reason'),
                'admission_held': task.get('admission_held') is True,
                'hold_reason': task.get('hold_reason'),
                'dependencies': [d.get('task_id') for d in task.get('dependencies', []) if isinstance(d, dict) and d.get('task_id')],
                'environment_id': env_id,
                'node_id': node_id,
            })
        for ref in log_refs:
            if ref not in seen_all_logs:
                seen_all_logs.add(ref)
                all_log_refs.append({'task_id': tid, 'ref': ref})
        for link in result_links:
            if link['ref'] not in seen_all_results:
                seen_all_results.add(link['ref'])
                all_result_links.append({'task_id': tid, **link})

    total_capacity = sum(observed_capacities.values()) if observed_capacities else None
    by_seat = [
        {'seat': name, 'occupied': count, 'capacity': None}
        for name, count in sorted(seat_counts.items())
    ]
    console = {
        'repo_id': repo_id,
        'revision': revision,
        'source': source,
        'observed_at': observed_at,
        'disconnect_policy': 'client_disconnect_preserves_workers',
        'seat_occupancy': {
            'occupied': len(active_workers),
            'capacity': total_capacity,
            'resource_capacities': observed_capacities if observed_capacities else None,
            'by_seat': by_seat,
        },
        'task_tree': task_tree,
        'active_workers': active_workers,
        'waiting_takeover': waiting_takeover,
        'failures': failures,
        'cancellations': cancellations,
        'queues': queues,
        'locks': locks,
        'links': {
            'logs': all_log_refs,
            'results': all_result_links,
        },
    }
    return per_task, per_attempt, console
