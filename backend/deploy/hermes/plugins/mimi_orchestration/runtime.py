"""Deterministic managed task runtime on the host event loop.

Native operations are short async control calls, never worker/model execution.
Every uncertain operation is reconciled against the SAME attempt. Only native
quiet evidence releases reservations; notification delivery is independent.
"""
import asyncio
import copy
from datetime import datetime, time as dt_time, timezone
import hashlib
import hmac
import json
import math
import re
import sqlite3
import time
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
from zoneinfo import ZoneInfo
from .contracts import (
    ContractError,
    canonical,
    claims,
    response,
    stable_id,
    validate_handoff_envelope,
    verify_handoff_grant,
)


_UNSET = object()


class ResultCapsuleError(ContractError):
    """Raised when a ResultCapsule body is missing or fails SHA-256 verification."""


_STOP_GATE_WAIT_REASONS = frozenset({
    'waiting_user', 'WAIT_USER',
    'waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED',
    'waiting_takeover', 'WAIT_TAKEOVER',
    'cancelled', 'CANCELLED',
    'WAIT_HOLD',
    'RECEIPT_CONFLICT',
})
_STOP_GATE_REPAIR_KINDS = frozenset({
    'waiting_user', 'waiting_auth', 'waiting_takeover', 'auth_required', 'routine_auth_required',
    'cancelled', 'result_verification_failed', 'result_verifier_unavailable',
    'result_basis_unresolved', 'failed_acceptance', 'acceptance_failed',
    'invalid_priority', 'executor_required_input_unsupported', 'executor_preflight_failed',
    'deadline_exceeded', 'zero_progress_limit_exceeded', 'result_capsule_invalid',
    'effect_class_blocks_auto_retry',
})
_RECOVERABLE_REPAIR_KINDS = frozenset({'terminal_result_unresolved', 'premature_stop', 'stranded'})
_PREMATURE_STOP_STATUSES = frozenset({'STOPPED_PREMATURELY', 'PREMATURE_STOP', 'TURN_INCOMPLETE', 'STRANDED'})
_SAFE_RETRY_EFFECT_CLASSES = frozenset({'read_only', 'idempotent', 'safe_retry'})
_UNSAFE_RETRY_EFFECT_CLASSES = frozenset({'effectful', 'external_write', 'side_effect', 'non_idempotent', 'unknown'})
_VALID_EFFECT_CLASSES = _SAFE_RETRY_EFFECT_CLASSES | _UNSAFE_RETRY_EFFECT_CLASSES
_VALID_FAN_IN_POLICIES = frozenset({'all', 'best_effort', 'partial', 'quorum'})
_ACK_ONLY_TEXTS = frozenset({
    '收到', '收到。', '收到!', '收到！', '已收到', '已收到。', '已收到！',
    '好的，收到', '好的,收到', '好的收到', '收到，正在处理', '收到，处理中',
    'ack', 'ack_only', 'received',
})


def _is_ack_only_text(text):
    if not isinstance(text, str):
        return False
    norm = re.sub(r'\s+', ' ', text.strip()).lower()
    return norm in _ACK_ONLY_TEXTS


def _classify_notify_result(res):
    """Map real notify() callback return to durable delivery truth."""
    if res is None or res is True:
        return {'status': 'DONE', 'delivered': True, 'delivery_kind': 'final'}
    if res is False:
        return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'failed', 'reason': 'notify_returned_false'}
    if isinstance(res, dict):
        raw_status = str(res.get('status') or '').strip().lower()
        delivery_kind = str(res.get('delivery_kind') or '').strip().lower()
        delivered = res.get('delivered')
        text = res.get('text') if isinstance(res.get('text'), str) else res.get('body') if isinstance(res.get('body'), str) else None
        if raw_status == 'deferred_quiet_hours':
            return {'status': 'DEFERRED_QUIET_HOURS', 'delivered': False, 'delivery_kind': delivery_kind or 'deferred'}
        if delivered is False:
            return {
                'status': 'WAIT_NOTIFICATION',
                'delivered': False,
                'delivery_kind': delivery_kind or raw_status or 'unconfirmed',
                'reason': raw_status or 'not_delivered',
            }
        if delivery_kind in ('ack', 'ack_only', 'progress', 'empty'):
            return {
                'status': 'WAIT_NOTIFICATION',
                'delivered': False,
                'delivery_kind': delivery_kind,
                'reason': f'{delivery_kind}_not_final',
            }
        if raw_status in ('ack', 'ack_only', 'progress', 'queued', 'pending', 'failed', 'error', 'unknown', 'wait_notification', 'rejected', 'empty', 'unverified'):
            return {
                'status': 'WAIT_NOTIFICATION',
                'delivered': False,
                'delivery_kind': delivery_kind or raw_status,
                'reason': raw_status,
            }
        if text is not None:
            if not text.strip():
                return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'empty', 'reason': 'empty_final_body'}
            if _is_ack_only_text(text):
                return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'ack', 'reason': 'ack_only_not_final'}
        if delivered is True or raw_status in ('done', 'delivered', 'sent', 'ok', 'completed'):
            return {'status': 'DONE', 'delivered': True, 'delivery_kind': 'final'}
        return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'unconfirmed', 'reason': 'delivery_unconfirmed'}
    return {'status': 'WAIT_NOTIFICATION', 'delivered': False, 'delivery_kind': 'unconfirmed', 'reason': 'invalid_notify_return'}


def _ui26_native_turn():
    try:
        import ui26_native_turn
        return ui26_native_turn
    except ModuleNotFoundError as exc:
        if exc.name != 'ui26_native_turn':
            raise
        from deploy.hermes import ui26_native_turn
        return ui26_native_turn


def _in_quiet_hours_window(now_ts, quiet_hours):
    """Evaluate quiet hours without affecting internal state transitions or durability."""
    if quiet_hours is None:
        return False
    if callable(quiet_hours):
        return bool(quiet_hours(now_ts))
    now_dt = datetime.fromtimestamp(float(now_ts), tz=timezone.utc)
    if isinstance(quiet_hours, (tuple, list)) and len(quiet_hours) == 3 and isinstance(quiet_hours[0], str):
        start_s, end_s, zone = quiet_hours
        start_t = dt_time.fromisoformat(start_s)
        end_t = dt_time.fromisoformat(end_s)
        if start_t.tzinfo is not None or end_t.tzinfo is not None:
            raise ValueError('quiet hours must be local wall times')
        local_t = now_dt.astimezone(ZoneInfo(zone)).time()
        return (start_t <= local_t < end_t) if start_t < end_t else ((local_t >= start_t or local_t < end_t) if start_t > end_t else False)
    if isinstance(quiet_hours, dict):
        zone = quiet_hours.get('timezone') or 'UTC'
        local_dt = now_dt.astimezone(ZoneInfo(zone))
        if 'start' in quiet_hours and 'end' in quiet_hours:
            return _in_quiet_hours_window(now_ts, (str(quiet_hours['start']), str(quiet_hours['end']), zone))
        for span in quiet_hours.get('spans', ()):
            if isinstance(span, (list, tuple)) and len(span) == 2:
                start_h, end_h = int(span[0]), int(span[1])
                if (start_h <= local_dt.hour < end_h) if start_h < end_h else ((local_dt.hour >= start_h or local_dt.hour < end_h) if start_h > end_h else False):
                    return True
    return False


def extract_and_verify_result_capsule(event, *, capsule_reader=None, require_capsule=False):
    """Verify ResultCapsule body + sha256 against result_ref; fail closed on missing body or mismatch."""
    if not isinstance(event, dict):
        if require_capsule:
            raise ResultCapsuleError('RESULT_CAPSULE_MISSING_BODY')
        return None
    receipt = event.get('receipt') if isinstance(event.get('receipt'), dict) else {}
    capsule_raw = (
        event.get('result_capsule')
        if 'result_capsule' in event
        else event.get('capsule')
        if 'capsule' in event
        else receipt.get('result_capsule')
        if 'result_capsule' in receipt
        else receipt.get('capsule')
    )
    inline_keys = ('body', 'content', 'sha256', 'content_sha256', 'expected_sha256')
    explicit_capsule = (
        capsule_raw is not None
        or any(k in event for k in inline_keys)
        or any(k in receipt for k in inline_keys)
    )
    has_capsule = (
        explicit_capsule
        or capsule_reader is not None
        or require_capsule
    )
    if not has_capsule:
        return None
    if capsule_raw is not None:
        if hasattr(capsule_raw, 'to_dict') and callable(capsule_raw.to_dict):
            cap = dict(capsule_raw.to_dict())
        elif isinstance(capsule_raw, dict):
            cap = dict(capsule_raw)
        else:
            raise ResultCapsuleError('RESULT_CAPSULE_INVALID')
    else:
        cap = {}
    for source_map in (receipt, event):
        for key in ('result_ref', 'body', 'content', 'text', 'sha256', 'content_sha256', 'expected_sha256'):
            if key not in cap and key in source_map and source_map[key] is not None:
                cap[key] = source_map[key]
    event_ref = event.get('result_ref')
    cap_ref = cap.get('result_ref')
    if event_ref and cap_ref and cap_ref != event_ref:
        raise ResultCapsuleError('RESULT_CAPSULE_REF_MISMATCH')
    result_ref = cap_ref or event_ref
    if not isinstance(result_ref, str) or not result_ref.strip():
        if not explicit_capsule and not require_capsule:
            return None
        raise ResultCapsuleError('RESULT_CAPSULE_REF_REQUIRED')
    body = cap.get('body') if 'body' in cap else cap.get('content') if 'content' in cap else cap.get('text')
    expected_sha = cap.get('sha256') or cap.get('content_sha256') or cap.get('expected_sha256')
    if body is None and callable(capsule_reader):
        try:
            loaded = capsule_reader(result_ref, copy.deepcopy(event))
        except ResultCapsuleError:
            raise
        except Exception as exc:
            raise ResultCapsuleError(f'RESULT_CAPSULE_UNAVAILABLE:{type(exc).__name__}') from exc
        if loaded is None and not explicit_capsule and not require_capsule:
            return None
        if isinstance(loaded, str):
            body = loaded
        elif isinstance(loaded, dict):
            if loaded.get('result_ref') and loaded.get('result_ref') != result_ref:
                raise ResultCapsuleError('RESULT_CAPSULE_REF_MISMATCH')
            body = loaded.get('body') if 'body' in loaded else loaded.get('content') if 'content' in loaded else loaded.get('text')
            if expected_sha is None:
                expected_sha = loaded.get('sha256') or loaded.get('content_sha256') or loaded.get('expected_sha256')
    if not isinstance(body, str) or body == '':
        raise ResultCapsuleError('RESULT_CAPSULE_MISSING_BODY')
    actual_sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
    if not isinstance(expected_sha, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', expected_sha):
        raise ResultCapsuleError('RESULT_CAPSULE_SHA256_MISSING')
    if not hmac.compare_digest(actual_sha, expected_sha.lower()):
        raise ResultCapsuleError('RESULT_CAPSULE_SHA256_MISMATCH')
    if '@sha256:' in result_ref:
        _, ref_digest = result_ref.rsplit('@sha256:', 1)
        if not re.fullmatch(r'[0-9a-fA-F]{64}', ref_digest) or not hmac.compare_digest(actual_sha, ref_digest.lower()):
            raise ResultCapsuleError('RESULT_CAPSULE_SHA256_MISMATCH')
    return {
        'result_ref': result_ref,
        'body': body,
        'sha256': actual_sha,
        'byte_length': len(body.encode('utf-8')),
    }


_ROUTINE_KINDS = ('routine_result', 'mimi_routine_result/1', 'routine_evidence')
_ROUTINE_ALLOWED_KEYS = frozenset({
    'kind', 'type', 'provider', 'job_id', 'run_id', 'result_ref',
    'expected_sha256', 'content_sha256', 'sha256',
    'principal', 'profile', 'seat_id', 'session_id', 'owner',
})
_ROUTINE_FORBIDDEN_KEYS = frozenset({
    'text', 'body', 'content', 'authenticated', 'allowed_seats', 'allowed_sessions', 'routine_producer',
})


def _dict_is_routine_candidate(value):
    return isinstance(value, dict) and (
        value.get('kind') in _ROUTINE_KINDS
        or value.get('type') in _ROUTINE_KINDS
        or ('kind' not in value and 'type' not in value and {'provider', 'job_id', 'run_id'} <= value.keys())
    )


def _parse_routine_ref(value):
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith('routine://'):
            parsed = urlsplit(raw)
            provider = unquote(parsed.netloc)
            parts = [unquote(part) for part in parsed.path.lstrip('/').split('/') if part]
            if not provider or len(parts) != 2 or parsed.fragment:
                raise ContractError('ROUTINE_REF_INVALID')
            data = {'kind': 'mimi_routine_result/1', 'provider': provider, 'job_id': parts[0], 'run_id': parts[1]}
            if parsed.query:
                try:
                    query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                except ValueError as exc:
                    raise ContractError('ROUTINE_REF_INVALID') from exc
                for k, vals in query.items():
                    if k not in _ROUTINE_ALLOWED_KEYS or k in ('kind', 'type', 'provider', 'job_id', 'run_id') or len(vals) != 1:
                        raise ContractError('ROUTINE_REF_INVALID')
                    data[k] = vals[0]
            value = data
        elif raw.startswith('routine:'):
            rest = raw[len('routine:'):]
            if rest.lstrip().startswith('{'):
                try:
                    value = json.loads(rest)
                except ValueError as exc:
                    raise ContractError('ROUTINE_REF_INVALID') from exc
                if not isinstance(value, dict):
                    raise ContractError('ROUTINE_REF_INVALID')
            else:
                digest = None
                if '@sha256:' in rest:
                    rest, digest = rest.rsplit('@sha256:', 1)
                parts = rest.split(':', 2)
                if len(parts) != 3 or any(not p for p in parts):
                    raise ContractError('ROUTINE_REF_INVALID')
                value = {'kind': 'mimi_routine_result/1', 'provider': parts[0], 'job_id': parts[1], 'run_id': parts[2]}
                if digest is not None:
                    value['expected_sha256'] = digest
        elif raw.startswith('{'):
            try:
                loaded = json.loads(raw)
            except ValueError:
                return None
            if not _dict_is_routine_candidate(loaded):
                return None
            value = loaded
        else:
            return None
    elif not _dict_is_routine_candidate(value):
        return None
    if not isinstance(value, dict):
        raise ContractError('ROUTINE_REF_INVALID')
    if _ROUTINE_FORBIDDEN_KEYS & value.keys() or set(value) - _ROUTINE_ALLOWED_KEYS:
        raise ContractError('ROUTINE_REF_INVALID')
    if 'kind' in value and value['kind'] not in _ROUTINE_KINDS:
        raise ContractError('ROUTINE_REF_INVALID')
    if 'type' in value and value['type'] not in _ROUTINE_KINDS:
        raise ContractError('ROUTINE_REF_INVALID')
    out = {'kind': 'mimi_routine_result/1'}
    for key in ('provider', 'job_id', 'run_id'):
        item = value.get(key)
        if not isinstance(item, str) or not item.strip() or '\0' in item:
            raise ContractError('ROUTINE_REF_INVALID')
        out[key] = item
    for key in ('result_ref', 'principal', 'profile', 'seat_id', 'session_id', 'owner'):
        if key in value and value[key] is not None:
            item = value[key]
            if not isinstance(item, str) or not item.strip() or '\0' in item:
                raise ContractError('ROUTINE_REF_INVALID')
            out[key] = item
    digests = []
    for key in ('expected_sha256', 'content_sha256', 'sha256'):
        if key in value and value[key] is not None:
            item = value[key]
            if not isinstance(item, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', item):
                raise ContractError('ROUTINE_REF_INVALID')
            digests.append(item.lower())
    if 'result_ref' in out and '@sha256:' in out['result_ref']:
        _, ref_digest = out['result_ref'].rsplit('@sha256:', 1)
        if not re.fullmatch(r'[0-9a-f]{64}', ref_digest):
            raise ContractError('ROUTINE_REF_INVALID')
        digests.append(ref_digest)
    if len(set(digests)) > 1:
        raise ContractError('ROUTINE_REF_INVALID')
    if digests:
        out['expected_sha256'] = digests[0]
    return out


class Runtime:
    def __init__(self, store, adapter, *, writer_epoch, resolve_binding,
                 verifiers=None, notify=None, interval=1.0, action_timeout=5.0, batch_size=32,
                 routine_verifier=None, clock=None, quiet_hours=None,
                 recovery_cooldown=0.5, max_zero_progress_retries=3,
                 capsule_reader=None, require_result_capsule=False,
                 grant_verifier=None, artifact_reader=None):
        if interval <= 0 or action_timeout <= 0 or batch_size <= 0:
            raise ValueError('positive pump bounds required')
        if recovery_cooldown < 0 or max_zero_progress_retries < 0:
            raise ValueError('non-negative recovery bounds required')
        self.store, self.adapter, self.writer_epoch = store, adapter, writer_epoch
        self.resolve_binding, self.verifiers, self.notify = resolve_binding, verifiers or {}, notify
        self.routine_verifier = routine_verifier
        self.capsule_reader = capsule_reader
        self.require_result_capsule = bool(require_result_capsule)
        self.grant_verifier = grant_verifier
        self.artifact_reader = artifact_reader
        self._collab_mem = {'grants': {}, 'handoffs': {}, 'revisions': {}, 'events': []}
        self._now = clock if callable(clock) else time.time
        self.quiet_hours = quiet_hours
        self.recovery_cooldown = float(recovery_cooldown)
        self.max_zero_progress_retries = int(max_zero_progress_retries)
        self.interval, self.action_timeout, self.batch_size = interval, action_timeout, batch_size
        self.max_concurrency = max(1, int(batch_size))
        self._loop = self._runner = None
        self._wake = asyncio.Event()
        self._pump_lock = asyncio.Lock()
        self._closed = False
        self._consecutive_loop_errors = 0
        self._last_loop_error = None
        self._loop_errors = []

    def wake_owner_state(self):
        runner = self._runner
        if runner is not None and not runner.done():
            return 'DRAINING' if self._closed else 'ACTIVE'
        return 'UNAVAILABLE_NO_OWNER'

    def wake(self):
        loop = self._loop
        if loop is not None:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(self._wake.set)
                    return
            except RuntimeError:
                return
        self._wake.set()

    def _task(self, ctx, task_id):
        task = self.store.get('tasks', task_id)
        if not task or (task['scope_ref'], task['principal_ref']) != (ctx['scope_ref'], ctx['principal_ref']):
            raise ContractError('SCOPE_MISMATCH')
        return task

    def _command(self, ctx, request_id, payload, operation):
        owner_state = self.wake_owner_state()
        try:
            for field in ('principal_ref', 'scope_ref', 'origin_event_id', 'writer_epoch'):
                if field not in ctx or ctx[field] is None:
                    raise ContractError('HOST_CONTEXT_REQUIRED')
            if ctx['writer_epoch'] != self.writer_epoch:
                raise ContractError('STALE_WRITER')
            key = stable_id(ctx['scope_ref'], ctx['principal_ref'], request_id)
            body = canonical(dict(payload=payload, origin_event_id=ctx['origin_event_id']))
            with self.store.atomic(self.writer_epoch):
                old = self.store.get('decisions', key)
                if old:
                    if old['body'] != body:
                        raise ContractError('IDEMPOTENCY_CONFLICT')
                    result = dict(old['response'], outcome='REPLAYED', wake_owner_state=owner_state)
                    if owner_state != 'ACTIVE' and not result.get('waiting_reason'):
                        result['waiting_reason'] = 'WAKE_OWNER_UNAVAILABLE'
                else:
                    refs, revision = operation()
                    waiting_reason = None if owner_state == 'ACTIVE' else 'WAKE_OWNER_UNAVAILABLE'
                    result = response(request_id, 'ACCEPTED', refs, revision, waiting_reason=waiting_reason)
                    result['wake_owner_state'] = owner_state
                    self.store.put('decisions', key, dict(body=body, response=result), immutable=True)
            self.wake()
            return result
        except sqlite3.Error:
            res = response(request_id, 'REJECTED', waiting_reason='PERSISTENCE_FAILED')
            res['wake_owner_state'] = owner_state
            return res
        except (ContractError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc)
            res = response(request_id, 'CONFLICT' if 'CONFLICT' in reason else 'REJECTED', waiting_reason=reason)
            res['wake_owner_state'] = owner_state
            return res

    def _action(self, kind, key, *, due=0, **payload):
        action_id = stable_id(kind, key)
        if not self.store.get('actions', action_id):
            self.store.put('actions', action_id, dict(action_id=action_id, kind=kind, state='PENDING',
                           due=due, payload=payload, created=self._now()))
        return action_id

    def _schedule_pending_action(self, kind, key, *, due=0, **payload):
        action_id = stable_id(kind, key)
        existing = self.store.get('actions', action_id)
        if existing is None:
            self.store.put('actions', action_id, dict(action_id=action_id, kind=kind, state='PENDING',
                           due=due, payload=payload, created=self._now()))
        elif existing.get('state') == 'DONE':
            existing.update(state='PENDING', due=due, payload=payload)
            self.store.put('actions', action_id, existing)
        return action_id

    def submit_plan(self, ctx, request_id, decision_revision, nodes, edges):
        def apply():
            keys = [n['node_key'] for n in nodes]
            if not keys or len(keys) != len(set(keys)):
                raise ContractError('DEPENDENCY_INVALID')
            mapping = {key: uuid.uuid4().hex for key in keys}
            tasks = {}
            now = self._now()
            for idx, node in enumerate(nodes):
                for field in ('goal', 'context_refs', 'result_rule', 'execution_profile_ref', 'environment_ref', 'resource_claims'):
                    if field not in node:
                        raise ContractError('MISSING_' + field)
                if type(node.get('priority', 0)) is not int:
                    raise ContractError('PRIORITY_INVALID')
                deadline = node.get('deadline')
                if deadline is not None:
                    if type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline <= 0:
                        raise ContractError('DEADLINE_INVALID')
                    deadline = float(deadline)
                max_retries = node.get('max_zero_progress_retries')
                if max_retries is not None and (type(max_retries) is not int or max_retries < 0):
                    raise ContractError('RETRY_LIMIT_INVALID')
                cooldown = node.get('recovery_cooldown')
                if cooldown is not None and (type(cooldown) not in (int, float) or not math.isfinite(cooldown) or cooldown < 0):
                    raise ContractError('COOLDOWN_INVALID')
                if not isinstance(node['context_refs'], (list, tuple)):
                    raise ContractError('CONTEXT_REFS_INVALID')
                for ref in node['context_refs']:
                    _parse_routine_ref(ref)
                rule = node['result_rule']
                if not isinstance(rule, dict) or rule.get('kind') not in ('artifact_contract', 'native_check', 'core_readback', 'c0_judgement') or not rule.get('name'):
                    raise ContractError('RESULT_RULE_INVALID')
                task_id = mapping[node['node_key']]
                parent_raw = node.get('parent_task_id')
                if parent_raw is not None:
                    if not isinstance(parent_raw, str) or not parent_raw.strip():
                        raise ContractError('PARENT_TASK_ID_INVALID')
                    parent_task_id = mapping.get(parent_raw, parent_raw)
                else:
                    parent_task_id = None
                for opt_key in ('environment_id', 'node_id', 'window_id'):
                    val = node.get(opt_key)
                    if val is not None and (not isinstance(val, str) or not val.strip()):
                        raise ContractError(opt_key.upper() + '_INVALID')
                effect_cls = node.get('effect_class')
                if effect_cls is not None and effect_cls not in _VALID_EFFECT_CLASSES:
                    raise ContractError('EFFECT_CLASS_INVALID')
                if type(node.get('completion_barrier', False)) is not bool:
                    raise ContractError('COMPLETION_BARRIER_INVALID')
                fan_in = node.get('fan_in_policy')
                if fan_in is not None and fan_in not in _VALID_FAN_IN_POLICIES:
                    raise ContractError('FAN_IN_POLICY_INVALID')
                min_quorum = node.get('min_quorum')
                if min_quorum is not None and (type(min_quorum) is not int or min_quorum < 1):
                    raise ContractError('MIN_QUORUM_INVALID')
                tasks[task_id] = dict(copy.deepcopy(node), task_id=task_id, parent_task_id=parent_task_id,
                    principal_ref=ctx['principal_ref'], scope_ref=ctx['scope_ref'], ui26_turn_ref=copy.deepcopy(ctx.get('ui26_turn_ref')), revision=1,
                    generation=0, current_attempt=None, original_attempt_id=None, disposition='OPEN', stop_requested=False,
                    dependencies=[], resource_claims=claims(node['resource_claims']), waiting_reason=None,
                    deadline=deadline, zero_progress_count=0, nudge_count=0, cooldown_until=0.0,
                    created=now + idx * 1e-6, last_progress_at=now, resume_requested=False, result_id=None)
            for edge in edges:
                upstream = mapping.get(edge['upstream'], edge['upstream'])
                downstream = mapping.get(edge['downstream'], edge['downstream'])
                if downstream not in tasks:
                    raise ContractError('DEPENDENCY_INVALID')
                source = tasks.get(upstream) or self._task(ctx, upstream)
                revision = edge.get('required_revision', 1)
                gate = edge.get('result_gate', 'result_verified')
                if revision != source['revision'] or gate not in ('result_verified', 'result_available', 'result_capsule'):
                    raise ContractError('DEPENDENCY_INVALID')
                edge_fan_in = edge.get('fan_in_policy')
                if edge_fan_in is not None and edge_fan_in not in _VALID_FAN_IN_POLICIES:
                    raise ContractError('DEPENDENCY_INVALID')
                dep_entry = dict(task_id=upstream, required_revision=revision, result_gate=gate)
                if edge_fan_in is not None:
                    dep_entry['fan_in_policy'] = edge_fan_in
                if edge.get('optional') is True:
                    dep_entry['optional'] = True
                tasks[downstream]['dependencies'].append(dep_entry)
            # A declared whole-plan completion barrier is an ordinary task in the
            # same DAG/ledger, but its admission may never use partial fan-in.
            # Its frozen dependency denominator includes every other node submitted
            # in this plan (plus explicitly referenced existing requirements).
            barriers = [t for t in tasks.values() if t.get('completion_barrier') is True]
            if len(barriers) > 1:
                raise ContractError('COMPLETION_BARRIER_INVALID')
            for barrier in barriers:
                deps = barrier['dependencies']
                required_ids = {e['task_id'] for e in deps}
                if (not deps or len(required_ids) != len(deps)
                        or not (set(tasks) - {barrier['task_id']}) <= required_ids
                        or barrier['task_id'] in required_ids
                        or barrier.get('fan_in_policy') not in (None, 'all')
                        or barrier.get('min_quorum') is not None
                        or any(e.get('optional') is True
                               or e['result_gate'] != 'result_verified'
                               or e.get('fan_in_policy') not in (None, 'all')
                               for e in deps)):
                    raise ContractError('COMPLETION_BARRIER_INVALID')
                barrier['fan_in_policy'] = 'all'
            visiting, visited = set(), set()
            def visit(key):
                if key in visiting:
                    raise ContractError('DEPENDENCY_INVALID')
                if key in visited or key not in tasks:
                    return
                visiting.add(key)
                for edge in tasks[key]['dependencies']:
                    visit(edge['task_id'])
                visiting.remove(key)
                visited.add(key)
            for key, task in tasks.items():
                visit(key)
                self.store.put('tasks', key, task)
                self._ensure_routine_inputs(task)
            self._action('advance', request_id)
            return mapping, 1
        return self._command(ctx, request_id, dict(command='submit_plan', decision_revision=decision_revision, nodes=nodes, edges=edges), apply)

    def _input(self, task, message_id, kind, content):
        key = stable_id(task['task_id'], message_id)
        old = self.store.get('inputs', key)
        if old:
            if old['kind'] != kind or old['content'] != content:
                raise ContractError('IDEMPOTENCY_CONFLICT')
            return
        seq = 1 + sum(i['task_id'] == task['task_id'] for i in self.store.all('inputs'))
        item = dict(message_id=message_id, task_id=task['task_id'], kind=kind, content=content,
                    revision=task['revision'], seq=seq)
        item['amendment' if kind == 'amendment' else 'content_ref'] = content
        self.store.put('inputs', key, item, immutable=True)

    def amend_task(self, ctx, request_id, task_id, expected_revision, message_id, amendment):
        def apply():
            task = self._task(ctx, task_id)
            self._public_message_id(message_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            # Authorization/environment/resource expansion is a new host decision,
            # never inferred from free text. Existing claims remain held until quiet.
            allowed = {'goal', 'context_refs', 'result_rule', 'source_ref', 'content_ref', 'text'}
            if not isinstance(amendment, dict) or set(amendment) - allowed:
                raise ContractError('AMENDMENT_INVALID')
            rule = amendment.get('result_rule', task['result_rule'])
            if not isinstance(rule, dict) or rule.get('kind') not in ('artifact_contract', 'native_check', 'core_readback', 'c0_judgement') or not rule.get('name'):
                raise ContractError('RESULT_RULE_INVALID')
            if 'context_refs' in amendment:
                if not isinstance(amendment['context_refs'], (list, tuple)):
                    raise ContractError('CONTEXT_REFS_INVALID')
                for ref in amendment['context_refs']:
                    _parse_routine_ref(ref)
            for ref_key in ('content_ref', 'source_ref'):
                if ref_key in amendment:
                    _parse_routine_ref(amendment[ref_key])
            task['revision'] += 1
            for key in ('goal', 'context_refs', 'result_rule'):
                if key in amendment:
                    task[key] = amendment[key]
            task.update(disposition='CANCELLED' if task['stop_requested'] else 'OPEN', result_id=None,
                        goal_satisfied=False,
                        zero_progress_count=0, nudge_count=0, cooldown_until=0.0, last_progress_at=self._now())
            if task.get('waiting_reason') in ('waiting_user', 'WAIT_USER', 'WAIT_INPUT', 'waiting_auth', 'WAIT_AUTH', 'waiting_takeover', 'WAIT_TAKEOVER'):
                task['waiting_reason'] = None
                task['repair_needed'] = None
            self._input(task, message_id, 'amendment', amendment)
            self._ensure_routine_inputs(task)
            self.store.put('tasks', task_id, task)
            self._invalidate_dependents(task_id)
            self._invalidate_collab_handoffs_for_task(task_id, task['revision'], reason='task_amended')
            self._action('advance', request_id)
            return {'task_id': task_id, 'message_id': message_id}, task['revision']
        return self._command(ctx, request_id, dict(command='amend_task', task_id=task_id, expected_revision=expected_revision, message_id=message_id, amendment=amendment), apply)

    def _invalidate_dependents(self, upstream):
        for task in self.store.all('tasks'):
            if any(e['task_id'] == upstream for e in task['dependencies']):
                task.update(result_id=None, goal_satisfied=False, disposition='CANCELLED' if task['stop_requested'] else 'OPEN', waiting_reason='WAIT_DEPENDENCY')
                self.store.put('tasks', task['task_id'], task)
                if task['current_attempt']:
                    self._action('stop', (task['current_attempt'], 'dependency-invalid'), attempt_id=task['current_attempt'])
                self._invalidate_dependents(task['task_id'])

    def append_context(self, ctx, request_id, task_id, message_id, content_ref):
        def apply():
            task = self._task(ctx, task_id)
            self._public_message_id(message_id)
            _parse_routine_ref(content_ref)
            self._input(task, message_id, 'context', content_ref)
            self._action('advance', request_id)
            return {'task_id': task_id, 'message_id': message_id}, task['revision']
        return self._command(ctx, request_id, dict(command='append_context', task_id=task_id, message_id=message_id, content_ref=content_ref), apply)

    @staticmethod
    def _public_message_id(message_id):
        if not isinstance(message_id, str) or not message_id:
            raise ContractError('MESSAGE_ID_INVALID')
        if message_id.startswith(('dependency:', 'routine:')):
            raise ContractError('MESSAGE_ID_RESERVED')

    def stop_task(self, ctx, request_id, task_id, expected_generation, reason):
        def apply():
            task = self._task(ctx, task_id)
            if task['generation'] != expected_generation:
                raise ContractError('GENERATION_CONFLICT')
            task.update(stop_requested=True, disposition='CANCELLED', stop_reason=reason, resume_requested=False)
            self.store.put('tasks', task_id, task)
            self._invalidate_dependents(task_id)
            if task['current_attempt']:
                self._action('stop', (task['current_attempt'], request_id), attempt_id=task['current_attempt'])
            return {'task_id': task_id}, task['revision']
        return self._command(ctx, request_id, dict(command='stop_task', task_id=task_id, expected_generation=expected_generation, reason=reason), apply)

    def resume_task(self, ctx, request_id, task_id, expected_revision):
        def apply():
            task = self._task(ctx, task_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            repair = task.get('repair_needed') if isinstance(task.get('repair_needed'), dict) else None
            repair_kind = repair.get('kind') if repair else None
            task.update(resume_requested=True, goal_satisfied=False, zero_progress_count=0, nudge_count=0,
                        cooldown_until=0.0, last_progress_at=self._now())
            if (task.get('waiting_reason') in ('waiting_user', 'WAIT_USER', 'waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED',
                                               'waiting_takeover', 'WAIT_TAKEOVER', 'WAIT_INPUT', 'WAIT_PROVIDER', 'RECONCILING')
                    or repair_kind in ('result_verification_failed', 'failed_acceptance', 'result_verifier_unavailable')):
                task['waiting_reason'] = None
                task['repair_needed'] = None
                # Preserve failed result record in store['results'] for permanent audit; clear current pointer for rework.
                cur_res = self.store.get('results', task['result_id']) if task.get('result_id') else None
                if cur_res and (not cur_res.get('valid') or not cur_res.get('verified')):
                    task['result_id'] = None
            # Stop intent survives until reconciliation proves old execution quiet.
            if not task['current_attempt']:
                task.update(stop_requested=False, disposition='OPEN')
            else:
                self._action('observe', (task['current_attempt'], request_id), attempt_id=task['current_attempt'])
            self.store.put('tasks', task_id, task)
            self._action('advance', request_id)
            return {'task_id': task_id}, task['revision']
        return self._command(ctx, request_id, dict(command='resume_task', task_id=task_id, expected_revision=expected_revision), apply)

    def rebind_dependency_revisions(self, ctx, request_id, task_id, expected_revision):
        """Explicitly advance dependency required_revision edges to current upstream revisions after amendment."""
        def apply():
            task = self._task(ctx, task_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            updated = {}
            for edge in task.get('dependencies', []):
                source = self.store.get('tasks', edge['task_id'])
                if source is None or (source['principal_ref'], source['scope_ref']) != (task['principal_ref'], task['scope_ref']):
                    raise ContractError('DEPENDENCY_UNKNOWN')
                if edge['required_revision'] != source['revision']:
                    edge['required_revision'] = source['revision']
                    updated[edge['task_id']] = source['revision']
            if updated:
                task.update(result_id=None, goal_satisfied=False,
                            disposition='CANCELLED' if task['stop_requested'] else 'OPEN',
                            waiting_reason='WAIT_DEPENDENCY')
            self.store.put('tasks', task_id, task)
            self._action('advance', request_id)
            return {'task_id': task_id, 'rebound_revisions': updated}, task['revision']
        return self._command(ctx, request_id, dict(command='rebind_dependency_revisions', task_id=task_id, expected_revision=expected_revision), apply)

    def convergence_status(self, ctx, barrier_task_id=None):
        """MGRS §6.4 read-only whole-goal convergence & 4-state termination projection over Store."""
        with self.store.lock:
            scope_tasks = [
                t for t in self.store.all('tasks')
                if (t.get('scope_ref'), t.get('principal_ref')) == (ctx['scope_ref'], ctx['principal_ref'])
            ]
            by_id = {t['task_id']: t for t in scope_tasks}
            barrier = None
            if barrier_task_id is not None:
                barrier = by_id.get(barrier_task_id)
                if barrier is None or barrier.get('completion_barrier') is not True:
                    raise ContractError('COMPLETION_BARRIER_UNKNOWN')
            else:
                barriers = [t for t in scope_tasks if t.get('completion_barrier') is True]
                barrier = barriers[-1] if barriers else None

            if barrier is not None:
                denom_ids = [e['task_id'] for e in barrier.get('dependencies', [])] + [barrier['task_id']]
                denom_tasks = [by_id[tid] for tid in denom_ids if tid in by_id]
                missing_ids = [tid for tid in denom_ids if tid not in by_id]
            else:
                denom_ids = [t['task_id'] for t in scope_tasks]
                denom_tasks = list(scope_tasks)
                missing_ids = []

            now = self._now()
            satisfied_ids = []
            active_ids = []
            ready_ids = []
            user_paused = []
            local_blockers = []
            for t in denom_tasks:
                tid = t['task_id']
                cur_aid = t.get('current_attempt')
                cur_att = self.store.get('attempts', cur_aid) if cur_aid else None
                res = self.store.get('results', t['result_id']) if t.get('result_id') else None
                is_verified_sat = (
                    t.get('disposition') == 'SATISFIED'
                    and not t.get('resume_requested')
                    and not t.get('stop_requested')
                    and res is not None
                    and bool(res.get('valid'))
                    and bool(res.get('verified'))
                )
                if is_verified_sat and (not t.get('completion_barrier') or bool(t.get('goal_satisfied'))):
                    satisfied_ids.append(tid)
                    continue
                if cur_att is not None and not cur_att.get('quiet') and cur_att.get('phase') in ('RESERVED', 'STARTING', 'RUNNING', 'STOPPING'):
                    active_ids.append(tid)
                    continue
                if t.get('admission_held') is True or t.get('stop_requested') or str(t.get('disposition', '')).upper() == 'CANCELLED':
                    user_paused.append({'task_id': tid, 'reason': t.get('hold_reason') or t.get('stop_reason') or 'user_paused'})
                    continue
                deadline = t.get('deadline')
                if deadline is not None and now >= deadline:
                    user_paused.append({'task_id': tid, 'reason': 'deadline_exceeded'})
                    continue
                gated, gate_reason = self._is_stop_gated(t, cur_att, now=now)
                if gated:
                    local_blockers.append({
                        'task_id': tid,
                        'waiting_reason': t.get('waiting_reason') or gate_reason,
                        'repair_needed': copy.deepcopy(t.get('repair_needed')),
                    })
                elif self._basis(t) is not None:
                    ready_ids.append(tid)
                else:
                    local_blockers.append({
                        'task_id': tid,
                        'waiting_reason': t.get('waiting_reason') or 'WAIT_DEPENDENCY',
                        'repair_needed': copy.deepcopy(t.get('repair_needed')),
                    })

            if not missing_ids and len(satisfied_ids) == len(denom_ids) and denom_ids:
                state = 'COMPLETE'
            elif active_ids or ready_ids:
                state = 'IN_PROGRESS'
            elif user_paused and not local_blockers:
                state = 'USER_PAUSED'
            elif user_paused and all(b['waiting_reason'] == 'WAIT_DEPENDENCY' for b in local_blockers):
                state = 'USER_PAUSED'
            else:
                state = 'WAITING_EXTERNAL'

            return {
                'state': state,
                'barrier_task_id': barrier['task_id'] if barrier else None,
                'denominator_total': len(denom_ids),
                'denominator_satisfied': len(satisfied_ids),
                'denominator_unfinished': len(denom_ids) - len(satisfied_ids),
                'missing_denominator_ids': missing_ids,
                'active_tasks': active_ids,
                'ready_tasks': ready_ids,
                'user_paused_tasks': user_paused,
                'local_blockers': local_blockers,
            }

    def set_hold(self, ctx, request_id, task_id, expected_revision, expected_hold_revision, held, reason):
        def apply():
            task = self._task(ctx, task_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            if task.get('hold_revision', 0) != expected_hold_revision:
                raise ContractError('HOLD_REVISION_CONFLICT')
            if type(held) is not bool or not isinstance(reason, str) or len(reason) > 1000:
                raise ContractError('HOLD_INVALID')
            task['admission_held'] = held
            task['hold_revision'] = expected_hold_revision + 1
            task['hold_reason'] = reason if held else None
            if not held and task.get('waiting_reason') == 'WAIT_HOLD':
                task['waiting_reason'] = None
            self.store.put('tasks', task_id, task)
            self._action('advance', request_id)
            return {'task_id':task_id, 'admission_held':held}, task['revision']
        return self._command(ctx, request_id, dict(command='set_hold', task_id=task_id,
            expected_revision=expected_revision, expected_hold_revision=expected_hold_revision, held=held, reason=reason), apply)

    def recheck_current_result(self, ctx, request_id, task_id, expected_revision, result_id):
        """Private host hook: rerun only the result's declared registered verifier."""
        def apply():
            task = self._task(ctx, task_id)
            result = self.store.get('results', result_id)
            if (task['revision'] != expected_revision or task.get('result_id') != result_id
                    or not result or result.get('task_id') != task_id
                    or result.get('attempt_id') != task.get('current_attempt')
                    or result.get('valid') is not True or result.get('basis') != self._basis(task)):
                raise ContractError('RESULT_STALE')
            name = task.get('result_rule', {}).get('name')
            if name not in self.verifiers:
                raise ContractError('VERIFIER_UNAVAILABLE')
            attempt = self.store.get('attempts', result['attempt_id'])
            matching = [e for e in self.store.all('events') if e.get('kind') == 'execution_finished'
                and e.get('attempt_id') == result['attempt_id'] and e.get('native_ref') == attempt.get('native_ref')
                and e.get('receipt_id') == result.get('receipt_id') and e.get('result_ref') == result.get('result_ref')
                and e.get('basis') == result.get('basis')
                and (e.get('result_id') or stable_id(result['attempt_id'], result['receipt_id'])) == result_id]
            if len(matching) != 1 or not attempt.get('native_ref') or not attempt.get('quiet') or task.get('stop_requested') or task.get('resume_requested'):
                raise ContractError('RESULT_EVIDENCE_INVALID')
            verified = result.get('verified') is True or self.verifiers[name](copy.deepcopy(task), copy.deepcopy(matching[0])) is True
            if verified:
                result['verified'] = True
                task.update(disposition='SATISFIED', waiting_reason=None, repair_needed=None)
                self.store.put('results', result_id, result)
                self.store.put('tasks', task_id, task)
                self._action('advance', ('result', result_id))
                self._action('notify', result_id, task_id=task_id, result_id=result_id)
            return {'task_id':task_id, 'result_id':result_id, 'verified':verified}, task['revision']
        return self._command(ctx, request_id, dict(command='recheck_current_result', task_id=task_id,
            expected_revision=expected_revision, result_id=result_id), apply)

    def status(self, ctx, task_ids):
        from .console_projection import project_native_console
        with self.store.lock:
            scoped_tasks = [self._task(ctx, key) for key in task_ids]
            all_tasks = [t for t in self.store.all('tasks') if (t.get('scope_ref'), t.get('principal_ref')) == (ctx['scope_ref'], ctx['principal_ref'])]
            all_attempts = self.store.all('attempts')
            all_events = self.store.all('events')
            all_results = self.store.all('results')
            per_task, _, _ = project_native_console(
                tasks=all_tasks, attempts=all_attempts, events=all_events, results=all_results,
                observed_at=self._now(),
            )
            result = []
            for task in scoped_tasks:
                key = task['task_id']
                for table in ('attempts', 'inputs', 'deliveries', 'results'):
                    task[table] = [v for v in self.store.all(table) if v.get('task_id') == key]
                task['resources'] = [a['claims'] for a in task['attempts'] if not a['quiet']]
                task['notifications'] = [v for v in self.store.all('actions') if v['kind'] == 'notify' and v['payload'].get('task_id') == key]
                proj = per_task.get(key)
                if proj:
                    for field in ('parent_task_id', 'child_task_ids', 'seat', 'environment_id', 'node_id', 'window_id', 'locks', 'activity', 'takeover', 'failure', 'cancellation', 'queued', 'log_refs', 'result_links'):
                        task[field] = proj[field]
                result.append(task)
            return result

    def console_snapshot(self, ctx=None, *, repo_id=None, resource_capacities=None):
        """Read-only Runtime Console projection over authoritative store tables."""
        from .console_projection import project_native_console
        with self.store.lock:
            revision = self.store.version
            tasks = self.store.all('tasks')
            if ctx is not None:
                tasks = [t for t in tasks if (t.get('scope_ref'), t.get('principal_ref')) == (ctx['scope_ref'], ctx['principal_ref'])]
            visible_ids = {t['task_id'] for t in tasks}
            attempts = [a for a in self.store.all('attempts') if a.get('task_id') in visible_ids]
            attempt_ids = {a['attempt_id'] for a in attempts}
            events = [e for e in self.store.all('events') if e.get('attempt_id') in attempt_ids]
            results = [r for r in self.store.all('results') if r.get('task_id') in visible_ids]
        _, _, console = project_native_console(
            tasks=tasks, attempts=attempts, events=events, results=results,
            repo_id=repo_id, revision=revision, observed_at=self._now(),
            resource_capacities=resource_capacities,
        )
        return console

    def _is_upstream_failed(self, source):
        if source is None:
            return True, 'source_missing'
        if source.get('stop_requested') or str(source.get('disposition', '')).upper() == 'CANCELLED':
            return True, 'cancelled'
        if str(source.get('disposition', '')).upper() in ('FAILED', 'FAILED_ACCEPTANCE'):
            return True, 'failed'
        repair = source.get('repair_needed') if isinstance(source.get('repair_needed'), dict) else None
        repair_kind = repair.get('kind') if repair else None
        cur_aid = source.get('current_attempt')
        cur_att = self.store.get('attempts', cur_aid) if cur_aid else None
        if repair_kind and (cur_att is None or cur_att.get('quiet') is True):
            return True, repair_kind
        if cur_att is not None and cur_att.get('quiet') is True and source.get('result_id') is None:
            if source.get('waiting_reason') in ('WAIT_PROVIDER', 'WAIT_CAPABILITY', 'WAIT_INPUT', 'RECEIPT_CONFLICT'):
                return True, source['waiting_reason']
        return False, None

    def _basis(self, task):
        edges = task['dependencies']
        deps = {}
        failed_deps = []
        pending_deps = []
        has_unstarted_pending = False
        is_barrier = task.get('completion_barrier') is True
        explicit_policy = 'all' if is_barrier else task.get('fan_in_policy')
        if is_barrier and (not edges or any(
                e.get('optional') is True or e.get('result_gate') != 'result_verified'
                or e.get('fan_in_policy') not in (None, 'all') for e in edges)):
            return None
        if explicit_policy is None:
            edge_policies = {e.get('fan_in_policy') for e in edges if e.get('fan_in_policy')}
            if 'best_effort' in edge_policies:
                explicit_policy = 'best_effort'
            elif 'partial' in edge_policies:
                explicit_policy = 'partial'
            elif 'quorum' in edge_policies:
                explicit_policy = 'quorum'
            elif 'all' in edge_policies:
                explicit_policy = 'all'
        for edge in edges:
            source = self.store.get('tasks', edge['task_id'])
            if source is not None and (source['principal_ref'], source['scope_ref']) != (task['principal_ref'], task['scope_ref']):
                return None
            if source is not None and source['revision'] != edge['required_revision'] and explicit_policy not in ('best_effort', 'partial'):
                return None
            result = self.store.get('results', source['result_id']) if source and source['result_id'] else None
            satisfied = (
                source is not None
                and result is not None
                and not source['stop_requested']
                and source['revision'] == edge['required_revision']
                and result.get('task_id') == source['task_id']
                and result.get('attempt_id') == source['current_attempt']
                and bool(result['valid'])
                and not (edge['result_gate'] in ('result_verified', 'result_capsule') and not result['verified'])
            )
            if satisfied and is_barrier:
                # A resumed or unaccepted requirement cannot close the parent
                # goal, even if a prior attempt still has a verified result.
                satisfied = (source.get('disposition') == 'SATISFIED'
                             and not source.get('resume_requested'))
            if satisfied:
                source_attempt = self.store.get('attempts', result['attempt_id'])
                if not source_attempt or source_attempt.get('task_id') != source['task_id'] or not source_attempt.get('native_ref'):
                    satisfied = False
            if satisfied:
                message_id = self._dependency_message_id(source['task_id'], result['result_id'])
                old = self.store.get('inputs', stable_id(task['task_id'], message_id))
                if old and not self._dependency_input_matches(old, source, result):
                    return None  # A pre-upgrade user row cannot impersonate internal evidence.
                deps[source['task_id']] = result['result_id']
                continue
            is_failed, fail_reason = self._is_upstream_failed(source)
            if is_failed:
                failed_deps.append(dict(
                    task_id=edge['task_id'],
                    reason=fail_reason,
                    waiting_reason=source.get('waiting_reason') if source else None,
                ))
            else:
                cur_aid = source.get('current_attempt') if source else None
                cur_att = self.store.get('attempts', cur_aid) if cur_aid else None
                if cur_aid is None or cur_att is None or cur_att.get('phase') == 'RESERVED':
                    has_unstarted_pending = True
                pending_deps.append(dict(
                    task_id=edge['task_id'],
                    state='pending',
                ))
        if failed_deps or pending_deps:
            allow_partial = False
            if explicit_policy == 'all':
                allow_partial = False
            elif explicit_policy == 'quorum':
                min_q = task.get('min_quorum', 1)
                allow_partial = len(deps) >= min_q
            elif explicit_policy in ('best_effort', 'partial'):
                allow_partial = len(deps) >= 1 and not has_unstarted_pending
            elif len(edges) > 1:
                # Multi-way fan-in: once every sibling has been attempted and at least
                # one failed while >=1 succeeded, deliver succeeded results with failed
                # and still-pending siblings reported separately rather than deadlocking.
                allow_partial = len(deps) >= 1 and len(failed_deps) >= 1 and not has_unstarted_pending
            if not allow_partial:
                return None
        required = [i['message_id'] for i in self.store.all('inputs') if i['task_id'] == task['task_id'] and i['kind'] in ('amendment', 'handoff')]
        for item in self.store.all('inputs'):
            if item['task_id'] == task['task_id'] and item['kind'] == 'context':
                try:
                    if _parse_routine_ref(item.get('content_ref')) is not None and item['message_id'] not in required:
                        required.append(item['message_id'])
                except ContractError:
                    return None
        for message_id, norm in self._context_routine_refs(task):
            if norm is None:
                return None
            old = self.store.get('inputs', stable_id(task['task_id'], message_id))
            if old and (old.get('kind') != 'routine_evidence' or old.get('content_ref') != norm or old.get('content') != norm):
                return None
            if message_id not in required:
                required.append(message_id)
        # A satisfied dependency is a scheduling fact, not proof that the child
        # saw its result. Its source-bound input uses the same native inbox and
        # final-request/response evidence as an explicit user amendment.
        required.extend(self._dependency_message_id(source, result) for source, result in sorted(deps.items()))
        out = dict(task_revision=task['revision'], dependency_results=deps, required_input_ids=required)
        if failed_deps or pending_deps:
            out['partial_fan_in'] = True
            out['failed_dependencies'] = sorted(failed_deps, key=lambda d: d['task_id'])
            out['pending_dependencies'] = sorted(pending_deps, key=lambda d: d['task_id'])
        return out

    @staticmethod
    def _routine_message_id(task_id, norm):
        return 'routine:' + stable_id(task_id, canonical(norm))

    def _context_routine_refs(self, task):
        refs = []
        seen = set()
        for raw in task.get('context_refs', ()) or ():
            try:
                norm = _parse_routine_ref(raw)
            except ContractError:
                return [(None, None)]
            if norm is None:
                continue
            message_id = self._routine_message_id(task['task_id'], norm)
            if message_id not in seen:
                seen.add(message_id)
                refs.append((message_id, norm))
        return refs

    def _ensure_routine_inputs(self, task):
        for message_id, norm in self._context_routine_refs(task):
            if message_id is None:
                continue
            if self.store.get('inputs', stable_id(task['task_id'], message_id)):
                continue
            self._input(task, message_id, 'routine_evidence', norm)

    def _routine_refs_for_message(self, task, message_id):
        if message_id.startswith('routine:'):
            for mid, norm in self._context_routine_refs(task):
                if mid == message_id and norm is not None:
                    return [norm]
            return []
        item = self.store.get('inputs', stable_id(task['task_id'], message_id))
        if not item:
            return []
        refs = []
        if item.get('kind') == 'context':
            norm = _parse_routine_ref(item.get('content_ref'))
            if norm is not None:
                refs.append(norm)
        elif item.get('kind') == 'amendment':
            amendment = item.get('amendment', item.get('content'))
            if isinstance(amendment, dict):
                for field in ('content_ref', 'source_ref'):
                    if field in amendment:
                        norm = _parse_routine_ref(amendment[field])
                        if norm is not None:
                            refs.append(norm)
        return refs

    def _routine_envelopes_valid(self, task, request_event, required_ids):
        expected_by_msg = {}
        for mid in required_ids:
            try:
                refs = self._routine_refs_for_message(task, mid)
            except ContractError:
                return False
            if refs:
                expected_by_msg[mid] = refs
        if not expected_by_msg:
            return True
        envelopes = request_event.get('routine_envelopes')
        if not isinstance(envelopes, list):
            return False
        delivery_ids = set(request_event.get('delivery_ids', []))
        for mid, refs in expected_by_msg.items():
            matched = [e for e in envelopes if isinstance(e, dict) and e.get('message_id') == mid]
            if len(matched) != len(refs):
                return False
            for ref, env in zip(refs, matched):
                if (env.get('delivery_id') not in delivery_ids
                        or env.get('provider') != ref['provider']
                        or env.get('job_id') != ref['job_id']
                        or env.get('run_id') != ref['run_id']
                        or not isinstance(env.get('result_ref'), str) or not env['result_ref'].strip()
                        or ('result_ref' in ref and env['result_ref'] != ref['result_ref'])
                        or not isinstance(env.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', env['sha256'])
                        or ('expected_sha256' in ref and env['sha256'] != ref['expected_sha256'])
                        or not isinstance(env.get('envelope_sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', env['envelope_sha256'])):
                    return False
        return True

    @staticmethod
    def _dependency_message_id(task_id, result_id):
        return 'dependency:' + stable_id(task_id, result_id)

    @staticmethod
    def _dependency_input_matches(item, source, result):
        content = item.get('content_ref')
        if not (item.get('kind') == 'dependency_result' and isinstance(content, dict)
                and item.get('content') == content
                and all(content.get(key) == value for key, value in dict(
                    kind='mimi_dependency_result/1', task_id=source['task_id'],
                    task_revision=source['revision'], result_id=result['result_id'],
                    attempt_id=result['attempt_id'], receipt_id=result['receipt_id'],
                    result_ref=result['result_ref']).items())):
            return False
        if content.get('content_status') == 'verified_capsule' or 'sha256' in content or 'body' in content:
            body = content.get('body')
            sha = content.get('sha256')
            if not isinstance(body, str) or body == '' or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
                return False
            if not hmac.compare_digest(hashlib.sha256(body.encode('utf-8')).hexdigest(), sha):
                return False
        return True

    def _ensure_dependency_inputs(self, task, basis):
        """Persist source evidence through the existing immutable logical inbox.

        Only the current, same-scope result selected by _basis can be routed.
        When a ResultCapsule or capsule_reader is present, verify sha256 and
        persist the full verified body (never only result_ref), failing closed on
        missing body or digest mismatch.
        """
        edge_by_upstream = {e['task_id']: e for e in task.get('dependencies', ())}
        for upstream_id, result_id in sorted(basis['dependency_results'].items()):
            message_id = self._dependency_message_id(upstream_id, result_id)
            existing = self.store.get('inputs', stable_id(task['task_id'], message_id))
            if existing:
                if existing.get('content_ref', {}).get('content_status') == 'verified_capsule':
                    try:
                        extract_and_verify_result_capsule(existing['content_ref'], capsule_reader=self.capsule_reader, require_capsule=True)
                    except ResultCapsuleError as exc:
                        task['waiting_reason'] = 'WAIT_INPUT'
                        task['repair_needed'] = dict(kind='result_capsule_invalid', upstream_task_id=upstream_id, result_id=result_id, reason=str(exc))
                        return False
                continue
            source = self.store.get('tasks', upstream_id)
            result = self.store.get('results', result_id)
            source_attempt = self.store.get('attempts', result['attempt_id'])
            edge = edge_by_upstream.get(upstream_id, {})
            require_capsule = bool(self.require_result_capsule or edge.get('result_gate') == 'result_capsule')
            summaries = set()
            capsules = []
            for event in self.store.all('events'):
                if (event.get('kind') != 'execution_finished'
                        or event.get('attempt_id') != result['attempt_id']
                        or event.get('native_ref') != source_attempt['native_ref']
                        or event.get('receipt_id') != result['receipt_id']
                        or event.get('result_ref') != result['result_ref']
                        or (event.get('result_id') or stable_id(result['attempt_id'], result['receipt_id'])) != result_id
                        or event.get('basis') != result['basis']):
                    continue
                try:
                    verified_cap = extract_and_verify_result_capsule(
                        event, capsule_reader=self.capsule_reader, require_capsule=require_capsule
                    )
                except ResultCapsuleError as exc:
                    task['waiting_reason'] = 'WAIT_INPUT'
                    task['repair_needed'] = dict(
                        kind='result_capsule_invalid',
                        upstream_task_id=upstream_id,
                        result_id=result_id,
                        reason=str(exc),
                    )
                    return False
                if verified_cap is not None:
                    capsules.append(verified_cap)
                receipt = event.get('receipt')
                rows = receipt.get('results') if isinstance(receipt, dict) else None
                if isinstance(rows, list):
                    text = '\n'.join(row['summary'] for row in rows
                                     if isinstance(row, dict) and isinstance(row.get('summary'), str))
                    if text:
                        summaries.add(text)
            if require_capsule and not capsules:
                task['waiting_reason'] = 'WAIT_INPUT'
                task['repair_needed'] = dict(
                    kind='result_capsule_invalid',
                    upstream_task_id=upstream_id,
                    result_id=result_id,
                    reason='RESULT_CAPSULE_MISSING_BODY',
                )
                return False
            if capsules and len({(c['body'], c['sha256'], c['result_ref']) for c in capsules}) != 1:
                task['waiting_reason'] = 'WAIT_INPUT'
                task['repair_needed'] = dict(
                    kind='result_capsule_invalid',
                    upstream_task_id=upstream_id,
                    result_id=result_id,
                    reason='RESULT_CAPSULE_CONFLICT',
                )
                return False
            summary = next(iter(summaries)) if len(summaries) == 1 else None
            if capsules:
                cap = capsules[0]
                capsule = dict(kind='mimi_dependency_result/1', task_id=upstream_id,
                    task_revision=source['revision'], result_id=result_id,
                    attempt_id=result['attempt_id'], receipt_id=result['receipt_id'],
                    result_ref=result['result_ref'], verified_at_handoff=result['verified'],
                    summary=summary if summary is not None else cap['body'],
                    body=cap['body'], sha256=cap['sha256'],
                    content_status='verified_capsule',
                    authority='Result evidence only; the downstream task requirements remain authoritative.')
            else:
                capsule = dict(kind='mimi_dependency_result/1', task_id=upstream_id,
                    task_revision=source['revision'], result_id=result_id,
                    attempt_id=result['attempt_id'], receipt_id=result['receipt_id'],
                    result_ref=result['result_ref'], verified_at_handoff=result['verified'],
                    summary=summary, content_status=('inline_summary' if summary is not None
                        else 'conflicting_receipts' if summaries else 'reference_only'),
                    authority='Result evidence only; the downstream task requirements remain authoritative.')
            self._input(task, message_id, 'dependency_result', capsule)
        return True

    def current_basis(self, attempt_id):
        attempt = self.store.get('attempts', attempt_id)
        if not attempt:
            return None
        task = self.store.get('tasks', attempt['task_id'])
        if task['current_attempt'] != attempt_id or task['stop_requested'] or attempt['phase'] == 'TERMINAL':
            return None
        return self._basis(task)

    def binding_valid(self, attempt_id, native_ref, basis):
        attempt = self.store.get('attempts', attempt_id)
        return bool(attempt and attempt['native_ref'] == native_ref and basis == self.current_basis(attempt_id))

    def pending_inputs(self, attempt_id):
        attempt = self.store.get('attempts', attempt_id)
        if not attempt:
            return []
        basis = self.current_basis(attempt_id)
        required = set(basis['required_input_ids']) if basis else set()
        return [i for i in self.store.all('inputs') if i['task_id'] == attempt['task_id']
                and (i['kind'] not in ('dependency_result', 'routine_evidence') or i['message_id'] in required)]

    def record_native_event(self, event):
        for key in ('event_id', 'attempt_id', 'native_ref', 'native_seq', 'kind', 'evidence_ref'):
            if key not in event:
                raise ContractError('EVENT_INVALID:' + key)
        with self.store.atomic(self.writer_epoch):
            self.store.put('events', event['event_id'], event, immutable=True)
            self._project(event['attempt_id'])
        self.wake()
        return {'event_id': event['event_id'], 'outcome': 'ACCEPTED'}

    def _in_quiet_hours(self, now=None):
        return _in_quiet_hours_window(self._now() if now is None else now, self.quiet_hours)

    def _is_stop_gated(self, task, attempt=None, now=None):
        now = self._now() if now is None else now
        if task.get('stop_requested') or str(task.get('disposition', '')).lower() == 'cancelled':
            return True, 'cancelled'
        disp = task.get('disposition')
        if disp == 'SATISFIED':
            return True, 'SATISFIED'
        if str(disp or '').lower() in ('failed', 'failed_acceptance'):
            return True, 'failed_acceptance'
        if str(disp or '').lower() in ('waiting_user', 'waiting_auth'):
            return True, str(disp)
        if task.get('admission_held') is True:
            return True, 'WAIT_HOLD'
        wr = task.get('waiting_reason')
        if wr in _STOP_GATE_WAIT_REASONS:
            return True, wr
        if wr in ('UNKNOWN', 'unknown'):
            return True, 'UNKNOWN'
        if wr == 'RECONCILING' and attempt is not None and not attempt.get('quiet'):
            return True, 'UNKNOWN'
        repair = task.get('repair_needed')
        repair_kind = repair.get('kind') if isinstance(repair, dict) else None
        if wr == 'WAIT_INPUT' and repair_kind not in _RECOVERABLE_REPAIR_KINDS:
            return True, 'WAIT_INPUT'
        if repair_kind in _STOP_GATE_REPAIR_KINDS:
            return True, repair_kind
        result = self.store.get('results', task['result_id']) if task.get('result_id') else None
        if result and not task.get('resume_requested'):
            if not result.get('valid') or not result.get('verified'):
                return True, 'failed_acceptance'
        deadline = task.get('deadline')
        if deadline is not None and now >= deadline:
            return True, 'deadline_exceeded'
        if attempt is not None and not attempt.get('quiet') and attempt.get('phase') in ('UNKNOWN', 'RECONCILING'):
            return True, 'UNKNOWN'
        return False, None

    def _project(self, attempt_id):
        attempt = self.store.get('attempts', attempt_id)
        if not attempt:
            return  # preserve orphan fact for later replay
        task = self.store.get('tasks', attempt['task_id'])
        events = [e for e in self.store.all('events') if e['attempt_id'] == attempt_id]
        # A result arriving before the binding is retained, never used to invent one.
        if attempt['native_ref'] is None:
            return
        now = self._now()
        events = [e for e in events if e['native_ref'] == attempt['native_ref']]
        is_current = task.get('current_attempt') == attempt_id
        if any(e['kind'] == 'execution_started' for e in events) and attempt['phase'] not in ('TERMINAL', 'RECONCILING'):
            attempt['phase'] = 'STOPPING' if (is_current and task['stop_requested']) else 'RUNNING'
            if is_current:
                task['last_progress_at'] = now
        if any(e['kind'] == 'execution_quiet' for e in events):
            attempt['quiet'] = True
            attempt['phase'] = 'TERMINAL'
            if task.get('disposition') == 'SATISFIED' and task.get('current_attempt') == attempt_id:
                task['goal_satisfied'] = True
            self._action('advance', ('quiet', attempt_id))
        steps = {e.get('request_trace_id') for e in events if e['kind'] == 'step_observed'}
        requests = {e['request_trace_id']: e for e in events if e['kind'] == 'request_included'}
        # C may persist its native inbox before the next scheduler pump. Rebuild
        # the projection only from the known logical Input and deterministic key.
        for queued in events:
            if queued['kind'] != 'input_queued':
                continue
            message_id = queued.get('message_id')
            item = self.store.get('inputs', stable_id(task['task_id'], message_id))
            delivery_id = stable_id(message_id, attempt_id, attempt['native_ref'])
            if item is None or queued.get('input') != item or queued.get('delivery_id') != delivery_id:
                continue
            if not self.store.get('deliveries', delivery_id):
                self.store.put('deliveries', delivery_id, dict(delivery_id=delivery_id,
                    message_id=message_id, task_id=task['task_id'], attempt_id=attempt_id,
                    native_ref=attempt['native_ref'], phase='PENDING', rank=0))
        for delivery in self.store.all('deliveries'):
            if delivery['attempt_id'] != attempt_id:
                continue
            facts = [e for e in events if e.get('delivery_id') == delivery['delivery_id']]
            stages = {'input_queued': 1, 'input_history_stored': 2}
            rank = max([stages.get(e['kind'], 0) for e in facts] + [delivery.get('rank', 0)])
            for trace, req in requests.items():
                if delivery['delivery_id'] in req.get('delivery_ids', []):
                    rank = max(rank, 4 if trace in steps else 3)
            delivery['rank'] = rank
            if rank == 0 and delivery.get('phase') == 'RECONCILING':
                delivery['phase'] = 'RECONCILING'
            else:
                delivery['phase'] = ['PENDING', 'QUEUED', 'HISTORY_STORED', 'REQUEST_INCLUDED', 'STEP_OBSERVED'][rank]
            if rank < 3 and any(e['kind'] == 'input_missed' for e in facts):
                delivery['phase'] = 'MISSED'
            self.store.put('deliveries', delivery['delivery_id'], delivery)
        for event in events:
            for meta_key in ('environment_id', 'node_id', 'window_id'):
                if isinstance(event.get(meta_key), str) and event[meta_key].strip():
                    attempt[meta_key] = event[meta_key].strip()
            if event['kind'] in ('activity_updated', 'step_observed', 'execution_started', 'waiting_takeover', 'takeover_required', 'waiting_user', 'user_input_required', 'waiting_auth', 'auth_required', 'execution_error', 'execution_finished', 'execution_quiet'):
                summary = next((event.get(f) for f in ('activity', 'summary', 'detail', 'prompt', 'reason', 'error') if isinstance(event.get(f), str) and event.get(f).strip()), None)
                attempt['activity'] = dict(
                    kind=event['kind'],
                    tool=event.get('tool') if isinstance(event.get('tool'), str) else None,
                    summary=summary[:240] if isinstance(summary, str) else None,
                    observed_at=event.get('occurred_at') if isinstance(event.get('occurred_at'), (int, float)) else now,
                )
            if event['kind'] in ('waiting_takeover', 'takeover_required') and task['current_attempt'] == attempt_id and not task['stop_requested']:
                task['waiting_reason'] = 'waiting_takeover'
                task['repair_needed'] = dict(kind='waiting_takeover', attempt_id=attempt_id,
                    reason=event.get('reason') or event.get('prompt'),
                    prompt=event.get('prompt'),
                    window_id=event.get('window_id'),
                    environment_id=event.get('environment_id'),
                    node_id=event.get('node_id'))
                attempt['premature_stop'] = False
            if event['kind'] in ('waiting_user', 'user_input_required') and task['current_attempt'] == attempt_id and not task['stop_requested']:
                task['waiting_reason'] = 'waiting_user'
                task['repair_needed'] = dict(kind='waiting_user', attempt_id=attempt_id, prompt=event.get('prompt') or event.get('reason'))
                attempt['premature_stop'] = False
            if event['kind'] in ('waiting_auth', 'auth_required') and task['current_attempt'] == attempt_id and not task['stop_requested']:
                task['waiting_reason'] = 'waiting_auth'
                task['repair_needed'] = dict(kind='waiting_auth', attempt_id=attempt_id, reason=event.get('reason') or event.get('auth_ref'))
                attempt['premature_stop'] = False
            if event['kind'] in ('worker_stopped', 'premature_stop', 'turn_incomplete') and task['current_attempt'] == attempt_id and not task['stop_requested']:
                handled = attempt.setdefault('handled_stop_events', [])
                if event['event_id'] not in handled:
                    handled.append(event['event_id'])
                    gated, _ = self._is_stop_gated(task, attempt, now)
                    if not gated:
                        attempt['premature_stop'] = True
                        task['last_recovery_reason'] = event.get('reason') or event['kind']
                        if attempt['quiet']:
                            task['repair_needed'] = dict(kind='premature_stop', attempt_id=attempt_id)
                        self._action('advance', ('premature_stop', attempt_id, event['event_id']))
            if event['kind'] == 'execution_error' and task['current_attempt'] == attempt_id:
                stop_gate = event.get('stop_gate') or event.get('waiting_reason')
                if stop_gate in ('waiting_user', 'WAIT_USER', 'waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED', 'cancelled', 'CANCELLED'):
                    task['waiting_reason'] = stop_gate
                    kind = 'waiting_user' if 'user' in stop_gate.lower() else 'waiting_auth' if 'auth' in stop_gate.lower() else 'cancelled'
                    task['repair_needed'] = dict(kind=kind, attempt_id=attempt_id, error=event.get('error'))
                    attempt['premature_stop'] = False
                elif attempt['phase'] != 'TERMINAL':
                    task['waiting_reason'] = 'WAIT_PROVIDER' if event.get('retry_state') == 'retrying' else 'RECONCILING'
            if event['kind'] != 'execution_finished':
                continue
            attempt['phase'] = 'TERMINAL'
            attempt['premature_stop'] = False
            receipt = event.get('receipt_id')
            if not receipt or not event.get('result_ref'):
                continue
            result_id = event.get('result_id') or stable_id(attempt_id, receipt)
            basis = self._basis(task)
            supplied = event.get('basis')
            # Initial basis is host persisted. Amended basis needs final-request + step evidence.
            basis_known = (supplied == attempt['basis'] and not supplied.get('required_input_ids')) or any(r.get('basis') == supplied and trace in steps and
                set(supplied.get('required_input_ids', [])) <= {d['message_id'] for d in self.store.all('deliveries') if d['delivery_id'] in r.get('delivery_ids', []) and d['attempt_id'] == attempt_id}
                and self._routine_envelopes_valid(task, r, supplied.get('required_input_ids', []))
                for trace, r in requests.items()) if supplied else False
            valid = bool(task['current_attempt'] == attempt_id and not task['stop_requested'] and not task['resume_requested'] and basis is not None and supplied == basis and basis_known)
            old = self.store.get('results', result_id)
            if old and any(old[k] != v for k, v in {'receipt_id': receipt, 'attempt_id': attempt_id, 'result_ref': event['result_ref'], 'basis': supplied}.items()):
                if is_current:
                    task['waiting_reason'] = 'RECEIPT_CONFLICT'
                continue
            require_capsule = bool(
                self.require_result_capsule
                or (task.get('result_rule', {}).get('kind') == 'artifact_contract'
                    and task.get('result_rule', {}).get('require_capsule') is True)
            )
            capsule_error = None
            capsule_info = None
            try:
                capsule_info = extract_and_verify_result_capsule(
                    event, capsule_reader=self.capsule_reader, require_capsule=require_capsule
                )
            except ResultCapsuleError as exc:
                capsule_error = str(exc)
            verified = bool(old and old['verified'] and valid and capsule_error is None)
            verifier = self.verifiers.get(task['result_rule'].get('name'))
            verification_error = capsule_error
            if capsule_error is not None:
                valid = False
                verified = False
            elif valid and not verified and verifier:
                try:
                    verified = verifier(copy.deepcopy(task), copy.deepcopy(event)) is True
                except Exception as exc:
                    verification_error = type(exc).__name__
            result = dict(result_id=result_id, task_id=task['task_id'], attempt_id=attempt_id,
                receipt_id=receipt, result_ref=event['result_ref'], basis=supplied, valid=valid, verified=verified,
                verification_error=verification_error)
            if capsule_info is not None:
                result['capsule_sha256'] = capsule_info['sha256']
                result['capsule_verified'] = True
            elif capsule_error is not None:
                result['capsule_verified'] = False
            self.store.put('results', result_id, result)
            existing_res = self.store.get('results', task['result_id']) if task.get('result_id') else None
            already_satisfied = bool(
                task.get('disposition') == 'SATISFIED'
                and existing_res is not None
                and existing_res.get('valid') is True
                and existing_res.get('verified') is True
                and existing_res.get('attempt_id') == attempt_id
            )
            if task['current_attempt'] == attempt_id and not task['stop_requested'] and not already_satisfied:
                required = set(basis['required_input_ids']) if basis else set()
                # Only actual final-request + response evidence can prove missing
                # consumption; unknown basis is never permission to repeat work.
                known_missing = required - set(supplied.get('required_input_ids', [])) if basis_known else set()
                attempt['unconsumed_input_ids'] = sorted(known_missing)
                if capsule_error is not None:
                    task['result_id'] = result_id
                    task['waiting_reason'] = 'WAIT_INPUT'
                    task['repair_needed'] = dict(kind='result_capsule_invalid', reason=capsule_error,
                        attempt_id=attempt_id, result_id=result_id)
                    self._action('notify', ('repair', result_id), task_id=task['task_id'], result_id=result_id)
                elif not valid:
                    task['waiting_reason'] = 'WAIT_DEPENDENCY' if basis is None else 'WAIT_INPUT'
                    task['repair_needed'] = dict(kind='required_input_unconsumed' if known_missing else 'result_basis_unresolved',
                        attempt_id=attempt_id, message_ids=sorted(known_missing), result_id=result_id)
                    self._action('notify', ('repair', result_id), task_id=task['task_id'], result_id=result_id)
            if valid and (not already_satisfied or (verified and result_id == task.get('result_id'))):
                task['result_id'] = result_id
                task['waiting_reason'] = None if verified else 'WAIT_INPUT'
                task['repair_needed'] = None if verified else dict(kind='result_verification_failed' if verifier else 'result_verifier_unavailable',
                    result_id=result_id, attempt_id=attempt_id)
                task['last_progress_at'] = now
                if verified:
                    task['disposition'] = 'SATISFIED'
                    task['goal_satisfied'] = bool(attempt.get('quiet'))
                    task['zero_progress_count'] = 0
                self._action('advance', ('result', result_id))
                self._action('notify', result_id, task_id=task['task_id'], result_id=result_id)
        if task['current_attempt'] == attempt_id and not task['stop_requested'] and task['disposition'] == 'OPEN':
            basis = self._basis(task)
            required = set(basis['required_input_ids']) if basis else set()
            consumed = {d['message_id'] for d in self.store.all('deliveries')
                        if d['attempt_id'] == attempt_id and d.get('rank', 0) >= 4}
            missed = {e.get('message_id') for e in events if e['kind'] == 'input_missed'
                      and e.get('delivery_id') == stable_id(e.get('message_id'), attempt_id, attempt['native_ref'])}
            missing = set(attempt.get('unconsumed_input_ids', [])) | ((missed & required) - consumed)
            if missing:
                attempt['unconsumed_input_ids'] = sorted(missing)
                task['waiting_reason'] = 'WAIT_INPUT'
                task['repair_needed'] = dict(kind='required_input_unconsumed', attempt_id=attempt_id,
                    message_ids=sorted(missing), needs_quiet=not attempt['quiet'])
            elif attempt['quiet'] and task.get('result_id') is None:
                wr = task.get('waiting_reason')
                existing_repair = task.get('repair_needed')
                existing_kind = existing_repair.get('kind') if isinstance(existing_repair, dict) else None
                if task.get('deadline') is not None and now >= task['deadline']:
                    task['waiting_reason'] = 'WAIT_CAPABILITY'
                    task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                elif existing_kind in _STOP_GATE_REPAIR_KINDS:
                    pass
                elif wr not in _STOP_GATE_WAIT_REASONS and wr not in ('UNKNOWN', 'unknown', 'WAIT_INPUT'):
                    task['waiting_reason'] = 'WAIT_PROVIDER'
                    task['repair_needed'] = dict(kind='terminal_result_unresolved', attempt_id=attempt_id)
                    if task.get('last_stranded_attempt') != attempt_id:
                        task['last_stranded_attempt'] = attempt_id
                        cooldown = task.get('recovery_cooldown', self.recovery_cooldown)
                        task['cooldown_until'] = max(task.get('cooldown_until', 0.0), now + cooldown)
        self.store.put('attempts', attempt_id, attempt)
        self.store.put('tasks', task['task_id'], task)

    def _deliveries(self, task, attempt):
        if not attempt['native_ref'] or task['stop_requested'] or attempt['phase'] == 'TERMINAL':
            return
        self._ensure_routine_inputs(task)
        basis = self._basis(task)
        if basis is None:
            return
        self._ensure_dependency_inputs(task, basis)
        for item in self.pending_inputs(attempt['attempt_id']):
            key = stable_id(item['message_id'], attempt['attempt_id'], attempt['native_ref'])
            if not self.store.get('deliveries', key):
                self.store.put('deliveries', key, dict(delivery_id=key, message_id=item['message_id'],
                    task_id=task['task_id'], attempt_id=attempt['attempt_id'], native_ref=attempt['native_ref'], phase='PENDING', rank=0))
            self._action('deliver', (key, basis), attempt_id=attempt['attempt_id'], delivery_id=key, input=item, basis=basis)

    def _process_preflight(self, binding):
        # Router selects the process port by the same pinned backend kind.
        port = getattr(self.adapter, 'process', self.adapter)
        preflight = getattr(port, 'preflight', None)
        if preflight is None:
            return dict(status='WAIT_CAPABILITY', error='executor_preflight_unavailable')
        return preflight(binding)

    def _process_supports_amended_inputs(self, binding):
        if not isinstance(binding, dict) or binding.get('backend_kind') != 'process':
            return False
        port = getattr(self.adapter, 'process', self.adapter)
        cap_fn = getattr(port, 'capabilities', None)
        if not callable(cap_fn):
            return False
        try:
            caps = cap_fn(binding)
        except Exception:
            return False
        return isinstance(caps, dict) and caps.get('amended_input_handoff') is True

    async def _process_preflight_async(self, binding, *, timeout=None):
        """Run process preflight off-loop and outside store.atomic() under a finite deadline (AWC-7)."""
        budget = self.action_timeout if timeout is None else max(0.05, float(timeout))
        port = getattr(self.adapter, 'process', self.adapter)
        preflight_async = getattr(port, 'preflight_async', None)
        if callable(preflight_async):
            try:
                return await asyncio.wait_for(preflight_async(binding, timeout=budget), timeout=budget)
            except asyncio.TimeoutError:
                return dict(status='WAIT_CAPABILITY', error='executor_preflight_timeout', phase='init_probe_timeout')
        preflight = getattr(port, 'preflight', None)
        if preflight is None:
            return dict(status='WAIT_CAPABILITY', error='executor_preflight_unavailable')
        try:
            return await asyncio.wait_for(asyncio.to_thread(preflight, copy.deepcopy(binding)), timeout=budget)
        except asyncio.TimeoutError:
            return dict(status='WAIT_CAPABILITY', error='executor_preflight_timeout', phase='init_probe_timeout')

    async def _resolve_binding_async(self, task_copy, *, timeout=None):
        """Run resolve_binding outside store.atomic()/host_db._lock and off-loop (AWC-7)."""
        budget = self.action_timeout if timeout is None else max(0.05, float(timeout))
        policy = getattr(self.resolve_binding, '__self__', None)
        if (
            policy is not None
            and isinstance(getattr(policy, 'parents', None), dict)
            and callable(getattr(policy, 'schedule_restore', None))
            and (task_copy.get('principal_ref'), task_copy.get('scope_ref')) not in policy.parents
        ):
            # Missing parent schedules an async restore task on the running event loop (non-blocking).
            try:
                binding = self.resolve_binding(task_copy)
                canonical(binding)
                return binding
            except Exception:
                return None
        try:
            binding = await asyncio.wait_for(
                asyncio.to_thread(self.resolve_binding, task_copy),
                timeout=budget,
            )
            canonical(binding)
            return binding
        except asyncio.TimeoutError:
            return dict(status='WAIT_CAPABILITY', error='resolve_binding_timeout', phase='init_probe_timeout')
        except Exception:
            return None

    @staticmethod
    def _enrich_binding(binding, task, attempt, inputs, results):
        original_attempt_id = task.get('original_attempt_id')
        prev_attempt = None
        if attempt:
            prev_attempt = {
                k: attempt[k]
                for k in ('attempt_id', 'original_attempt_id', 'generation', 'writer_epoch', 'native_ref', 'phase', 'quiet', 'basis')
                if k in attempt
            }
            prev_attempt.setdefault('original_attempt_id', original_attempt_id or attempt['attempt_id'])
            prev_attempt.setdefault('writer_epoch', attempt.get('launch_epoch'))
        return dict(
            binding,
            task_id=task['task_id'],
            scope_ref=task['scope_ref'],
            principal_ref=task['principal_ref'],
            goal=task['goal'],
            context_refs=task['context_refs'],
            execution_profile_ref=task['execution_profile_ref'],
            environment_ref=task['environment_ref'],
            retry_policy_ref=task.get('retry_policy_ref'),
            deadline=task.get('deadline'),
            recovery_context={
                'previous_attempt': prev_attempt,
                'original_attempt_id': original_attempt_id,
                'deadline': task.get('deadline'),
                'inputs': inputs,
                'results': results,
            },
        )

    def _project_attempts_in_tx(self):
        for attempt in self.store.all('attempts'):
            changed = False
            if 'writer_epoch' not in attempt and 'launch_epoch' in attempt:
                attempt['writer_epoch'] = attempt['launch_epoch']
                changed = True
            if 'original_attempt_id' not in attempt:
                task = self.store.get('tasks', attempt['task_id'])
                attempt['original_attempt_id'] = (task.get('original_attempt_id') if task else None) or attempt['attempt_id']
                changed = True
            if not attempt['quiet'] and attempt.get('reconciled_epoch', attempt['launch_epoch']) != self.writer_epoch:
                attempt['reconciled_epoch'] = self.writer_epoch
                changed = True
                for action in self.store.all('actions'):
                    if action['kind'] == 'start' and action['payload'].get('attempt_id') == attempt['attempt_id']:
                        action['state'] = 'DONE'
                        self.store.put('actions', action['action_id'], action)
                key = self._action('observe', attempt['attempt_id'], attempt_id=attempt['attempt_id'])
                action = self.store.get('actions', key)
                action.update(state='PENDING', due=0)
                self.store.put('actions', key, action)
            if changed:
                self.store.put('attempts', attempt['attempt_id'], attempt)
            self._project(attempt['attempt_id'])

    def _collect_probe_candidates_in_tx(self):
        """Return candidate tasks that will need resolve_binding / process preflight outside lock."""
        now = self._now()
        candidates = []
        all_inputs = self.store.all('inputs')
        all_results = self.store.all('results')
        for task in self.store.all('tasks'):
            if type(task.get('priority', 0)) is not int:
                continue
            attempt = self.store.get('attempts', task['current_attempt']) if task['current_attempt'] else None
            if attempt:
                if task['resume_requested'] and attempt['quiet'] and attempt.get('observed'):
                    pass
                elif task['stop_requested'] or task['disposition'] == 'SATISFIED':
                    continue
                if not attempt['quiet']:
                    continue
            if task['stop_requested'] and not (attempt and task['resume_requested'] and attempt['quiet'] and attempt.get('observed')):
                continue
            if task['disposition'] != 'OPEN' and not (attempt and task['resume_requested'] and attempt['quiet'] and attempt.get('observed')):
                continue
            if task.get('deadline') is not None and now >= task['deadline']:
                continue
            if task.get('admission_held'):
                continue
            basis = self._basis(task)
            if basis is None:
                continue
            tid = task['task_id']
            candidates.append((
                copy.deepcopy(task),
                copy.deepcopy(attempt) if attempt else None,
                copy.deepcopy(basis),
                [copy.deepcopy(i) for i in all_inputs if i['task_id'] == tid],
                [copy.deepcopy(r) for r in all_results if r['task_id'] == tid],
            ))
        return candidates

    def _advance(self, *, prefetched=None, skip_initial_project=False):
        # First project retained out-of-order facts and create durable deliveries.
        if not skip_initial_project:
            self._project_attempts_in_tx()
        held = {}
        for attempt in self.store.all('attempts'):
            if not attempt['quiet']:
                for resource, units in attempt['claims'].items():
                    held[resource] = held.get(resource, 0) + units
        now = self._now()
        eligible = []
        for task in self.store.all('tasks'):
            if type(task.get('priority', 0)) is not int:
                task['waiting_reason'] = 'WAIT_CAPABILITY'
                task['repair_needed'] = dict(kind='invalid_priority')
                self.store.put('tasks', task['task_id'], task)
                continue
            eligible.append(task)
        tasks = sorted(eligible, key=lambda t: (-(t.get('priority', 0) + int((now-t['created'])/60)), t['created'], t['task_id']))
        protected = set()
        admitted = 0
        for task in tasks:
            attempt = self.store.get('attempts', task['current_attempt']) if task['current_attempt'] else None
            if attempt:
                self._deliveries(task, attempt)
                if task['resume_requested'] and attempt['quiet'] and attempt.get('observed'):
                    task.update(stop_requested=False, disposition='OPEN', result_id=None, waiting_reason=None, repair_needed=None)
                elif task['stop_requested'] or task['disposition'] == 'SATISFIED':
                    continue
                if task.get('deadline') is not None and now >= task['deadline'] and attempt['quiet'] and task.get('result_id') is None:
                    task['waiting_reason'] = 'WAIT_CAPABILITY'
                    task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                    self.store.put('tasks', task['task_id'], task)
                    continue
                if not attempt['quiet']:
                    if attempt.get('premature_stop') and attempt.get('native_ref') is not None and not task.get('stop_requested'):
                        gated, gate_reason = self._is_stop_gated(task, attempt, now)
                        if gate_reason == 'deadline_exceeded':
                            task['waiting_reason'] = 'WAIT_CAPABILITY'
                            task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                            attempt['premature_stop'] = False
                            self.store.put('attempts', attempt['attempt_id'], attempt)
                            self.store.put('tasks', task['task_id'], task)
                        elif not gated:
                            limit = task.get('max_zero_progress_retries', self.max_zero_progress_retries)
                            if task.get('zero_progress_count', 0) >= limit:
                                task['waiting_reason'] = 'WAIT_INPUT'
                                task['repair_needed'] = dict(
                                    kind='zero_progress_limit_exceeded',
                                    attempt_id=attempt['attempt_id'],
                                    zero_progress_count=task.get('zero_progress_count', 0),
                                    max_zero_progress_retries=limit,
                                )
                                attempt['premature_stop'] = False
                                self.store.put('attempts', attempt['attempt_id'], attempt)
                                self.store.put('tasks', task['task_id'], task)
                            elif now < task.get('cooldown_until', 0.0):
                                self._schedule_pending_action(
                                    'advance',
                                    ('cooldown-nudge', task['task_id'], attempt['attempt_id'], task.get('nudge_count', 0)),
                                    due=task['cooldown_until'],
                                )
                            else:
                                cooldown = task.get('recovery_cooldown', self.recovery_cooldown)
                                task['zero_progress_count'] = task.get('zero_progress_count', 0) + 1
                                task['nudge_count'] = task.get('nudge_count', 0) + 1
                                task['cooldown_until'] = now + cooldown
                                task['last_recovery_reason'] = 'stop_nudge'
                                attempt['premature_stop'] = False
                                self.store.put('attempts', attempt['attempt_id'], attempt)
                                self.store.put('tasks', task['task_id'], task)
                                self._action(
                                    'nudge',
                                    (attempt['attempt_id'], task['nudge_count']),
                                    attempt_id=attempt['attempt_id'],
                                    nudge_seq=task['nudge_count'],
                                    reason='stop_nudge',
                                    original_attempt_id=task.get('original_attempt_id') or attempt['attempt_id'],
                                    deadline=task.get('deadline'),
                                )
                    continue
                # One explicit handoff per logical requirement, after quiet only.
                # Repeated transport/input failures wait for repair, not an endless
                # whole-task retry loop. Ordinary result verification failure never
                # grants a new attempt.
                result = self.store.get('results', task['result_id']) if task.get('result_id') else None
                if result and (not result['valid'] or not result['verified']) and not task['resume_requested']:
                    if not (result.get('valid') is False and set(attempt.get('unconsumed_input_ids', [])) - set(task.get('input_handoff_ids', []))):
                        continue
                task.pop('pending_input_handoff', None)
                missing = set(attempt.get('unconsumed_input_ids', []))
                handed = set(task.get('input_handoff_ids', []))
                handoff = bool(missing - handed)
                repair = task.get('repair_needed')
                repair_kind = repair.get('kind') if isinstance(repair, dict) else None
                stranded_recoverable = (
                    task.get('result_id') is None
                    and repair_kind in _RECOVERABLE_REPAIR_KINDS
                    and not task.get('stop_requested')
                )
                if not task['resume_requested'] and attempt['basis'] == self._basis(task) and not handoff:
                    if not stranded_recoverable:
                        continue
                    effect_cls = task.get('effect_class')
                    if effect_cls is None and isinstance(attempt.get('execution_binding'), dict):
                        effect_cls = attempt['execution_binding'].get('effect_class')
                    has_exec_error = any(
                        e.get('attempt_id') == attempt['attempt_id'] and e.get('kind') == 'execution_error'
                        for e in self.store.all('events')
                    )
                    if effect_cls in _UNSAFE_RETRY_EFFECT_CLASSES or (effect_cls is None and has_exec_error):
                        task['waiting_reason'] = 'WAIT_INPUT'
                        task['repair_needed'] = dict(
                            kind='effect_class_blocks_auto_retry',
                            effect_class=effect_cls or 'unknown',
                            attempt_id=attempt['attempt_id'],
                        )
                        self.store.put('tasks', task['task_id'], task)
                        continue
                    gated, gate_reason = self._is_stop_gated(task, attempt, now)
                    if gated:
                        if gate_reason == 'deadline_exceeded':
                            task['waiting_reason'] = 'WAIT_CAPABILITY'
                            task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                            self.store.put('tasks', task['task_id'], task)
                        continue
                    limit = task.get('max_zero_progress_retries', self.max_zero_progress_retries)
                    if task.get('zero_progress_count', 0) >= limit:
                        task['waiting_reason'] = 'WAIT_INPUT'
                        task['repair_needed'] = dict(
                            kind='zero_progress_limit_exceeded',
                            attempt_id=attempt['attempt_id'],
                            zero_progress_count=task.get('zero_progress_count', 0),
                            max_zero_progress_retries=limit,
                        )
                        self.store.put('tasks', task['task_id'], task)
                        continue
                    cd = task.get('cooldown_until', 0.0)
                    if now < cd:
                        self._schedule_pending_action(
                            'advance',
                            ('cooldown', task['task_id'], attempt['attempt_id'], task.get('zero_progress_count', 0)),
                            due=cd,
                        )
                        continue
                    cooldown = task.get('recovery_cooldown', self.recovery_cooldown)
                    task['zero_progress_count'] = task.get('zero_progress_count', 0) + 1
                    task['cooldown_until'] = now + cooldown
                    task['last_recovery_reason'] = 'stranded_recovery'
                if handoff:
                    task['pending_input_handoff'] = dict(from_attempt=attempt['attempt_id'], message_ids=sorted(missing))
            else:
                gated, gate_reason = self._is_stop_gated(task, None, now)
                if gated and not task.get('resume_requested'):
                    if gate_reason == 'deadline_exceeded':
                        task['waiting_reason'] = 'WAIT_CAPABILITY'
                        task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                        self.store.put('tasks', task['task_id'], task)
                    elif gate_reason == 'WAIT_HOLD' and task.get('waiting_reason') != 'WAIT_HOLD':
                        task['waiting_reason'] = 'WAIT_HOLD'
                        self.store.put('tasks', task['task_id'], task)
                    continue
            if task['stop_requested'] or task['disposition'] != 'OPEN':
                continue
            if task.get('deadline') is not None and now >= task['deadline']:
                task['waiting_reason'] = 'WAIT_CAPABILITY'
                task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                self.store.put('tasks', task['task_id'], task)
                continue
            if task.get('admission_held'):
                task['waiting_reason'] = 'WAIT_HOLD'
                self.store.put('tasks', task['task_id'], task)
                continue
            self._ensure_routine_inputs(task)
            basis = self._basis(task)
            if basis is None:
                task['waiting_reason'] = 'WAIT_DEPENDENCY'
                self.store.put('tasks', task['task_id'], task)
                continue
            if not self._ensure_dependency_inputs(task, basis):
                self.store.put('tasks', task['task_id'], task)
                continue
            prefetched_entry = prefetched.get(task['task_id']) if prefetched is not None else None
            if prefetched_entry is not None:
                binding, prefetched_failure = prefetched_entry
            else:
                prefetched_failure = _UNSET
                try:
                    binding = self.resolve_binding(copy.deepcopy(task))
                    canonical(binding)  # host binding is public JSON, never credentials/objects
                except Exception:
                    binding = None
            if (binding and binding.get('backend_kind') == 'process'
                    and basis['required_input_ids']
                    and not self._process_supports_amended_inputs(binding)):
                # Default process profiles cannot acknowledge required inputs.
                # Refuse before reserving resources: a preflight failure after
                # admission would keep unrelated process work waiting forever.
                task['waiting_reason'] = 'WAIT_CAPABILITY'
                task['repair_needed'] = dict(kind='executor_required_input_unsupported',
                    message_ids=list(basis['required_input_ids']))
                self.store.put('tasks', task['task_id'], task)
                continue
            if binding:
                binding = self._enrich_binding(
                    binding,
                    task,
                    attempt,
                    [i for i in self.store.all('inputs') if i['task_id'] == task['task_id']],
                    [r for r in self.store.all('results') if r['task_id'] == task['task_id']],
                )
            if binding and binding.get('backend_kind') == 'process':
                failure = self._process_preflight(binding) if prefetched_failure is _UNSET else prefetched_failure
                if failure is not None:
                    task['waiting_reason'] = failure['status']
                    repair_info = dict(kind='executor_preflight_failed', error=failure.get('error'))
                    if failure.get('phase'):
                        repair_info['phase'] = failure['phase']
                    task['repair_needed'] = repair_info
                    self.store.put('tasks', task['task_id'], task)
                    continue
            capacities = binding.get('resource_capacities', {}) if binding else {}
            needed = task['resource_claims']
            if binding and binding.get('status') in ('WAIT_CAPABILITY', 'WAIT_ENVIRONMENT', 'WAIT_RESOURCE', 'WAIT_PROVIDER'):
                task['waiting_reason'] = binding['status']
                if binding.get('phase') == 'init_probe_timeout':
                    task['repair_needed'] = dict(kind='executor_preflight_failed', error=binding.get('error'), phase=binding['phase'])
            elif not binding or not needed or any(type(capacities.get(k)) is not int or capacities[k] < v for k, v in needed.items()):
                task['waiting_reason'] = 'WAIT_CAPABILITY'
            elif set(needed) & protected or any(held.get(k, 0) + v > capacities[k] for k, v in needed.items()):
                task['waiting_reason'] = 'WAIT_RESOURCE'
                # Prevent younger single-resource jobs starving a multi-resource waiter.
                protected.update(needed)
            elif admitted < self.batch_size:
                attempt_id = uuid.uuid4().hex
                original_attempt_id = task.get('original_attempt_id') or attempt_id
                task['original_attempt_id'] = original_attempt_id
                binding['recovery_context']['original_attempt_id'] = original_attempt_id
                handoff = task.pop('pending_input_handoff', None)
                if handoff:
                    task['input_handoff_ids'] = sorted(set(task.get('input_handoff_ids', [])) | set(handoff['message_ids']))
                    binding['recovery_context']['input_handoff'] = handoff
                task.update(generation=task['generation']+1, current_attempt=attempt_id, waiting_reason=None,
                            repair_needed=None, resume_requested=False)
                attempt = dict(attempt_id=attempt_id, original_attempt_id=original_attempt_id,
                    task_id=task['task_id'], generation=task['generation'],
                    launch_epoch=self.writer_epoch, writer_epoch=self.writer_epoch,
                    basis=basis, execution_binding=binding, native_ref=None,
                    deadline=task.get('deadline'),
                    phase='RESERVED', quiet=False, claims=needed, observed=False)
                self.store.put('attempts', attempt_id, attempt)
                self._action('start', attempt_id, attempt_id=attempt_id)
                for resource, units in needed.items():
                    held[resource] = held.get(resource, 0) + units
                admitted += 1
            self.store.put('tasks', task['task_id'], task)

    async def _validate_ui26(self, task):
        ref = task.get('ui26_turn_ref')
        if ref is not None:
            policy = getattr(self.resolve_binding, '__self__', None)
            await asyncio.to_thread(_ui26_native_turn().validate_ref, getattr(policy, 'runner', None), ref)

    async def _execute(self, action):
        # pump schedules an explicit Task after the INFLIGHT transaction.
        # Fence again in this actual dispatch turn, before any adapter invocation.
        with self.store.lock:
            self.store.check_writer(self.writer_epoch)
        payload, kind = action['payload'], action['kind']
        if kind == 'advance':
            return {'status': 'DONE'}
        if kind == 'notify':
            if self._in_quiet_hours():
                return {'status': 'DEFERRED_QUIET_HOURS'}
            if self.notify is None:
                return {'status': 'WAIT_NOTIFICATION'}
            task = self.store.get('tasks', payload['task_id'])
            await self._validate_ui26(task)
            with self.store.lock:
                self.store.check_writer(self.writer_epoch)
            notify_res = await self.notify(dict(payload, action_id=action['action_id']))
            return _classify_notify_result(notify_res)
        attempt = self.store.get('attempts', payload['attempt_id'])
        task = self.store.get('tasks', attempt['task_id'])
        if kind in ('start', 'deliver', 'nudge'):
            await self._validate_ui26(task)
            with self.store.lock:
                self.store.check_writer(self.writer_epoch)
        if kind == 'start':
            if attempt['quiet']:
                return {'status': 'SUPERSEDED'}
            # The task may have been held while C1 was being checked.
            task = self.store.get('tasks', attempt['task_id'])
            if task.get('admission_held'):
                return {'status':'WAIT_HOLD'}
            if type(task.get('priority', 0)) is not int:
                return {'status': 'WAIT_CAPABILITY', 'error': 'PRIORITY_INVALID'}
            gated, gate_reason = self._is_stop_gated(task, attempt)
            if gated and gate_reason not in ('UNKNOWN', 'cancelled'):
                return {'status': gate_reason}
            if task['stop_requested'] or self._basis(task) != attempt['basis']:
                return {'status': 'RECONCILING'}
            return await self.adapter.ensure_started(attempt['attempt_id'], attempt['basis'], attempt['execution_binding'])
        if kind == 'observe':
            observed = await self.adapter.observe(attempt['attempt_id'])
            snapshot = await self.adapter.recovery_snapshot(attempt['attempt_id'])
            return dict(observed, events=observed.get('events', []) + snapshot.get('events', []))
        if kind == 'stop':
            if attempt['quiet']:
                return {'status': 'ALREADY_TERMINAL'}
            return await self.adapter.request_stop(attempt['attempt_id'], attempt['native_ref'], action['action_id'])
        if kind == 'deliver':
            if not self.binding_valid(attempt['attempt_id'], attempt['native_ref'], payload['basis']):
                return {'status': 'SUPERSEDED'}
            return await self.adapter.deliver(payload['delivery_id'], attempt['native_ref'], dict(payload['input'], delivery_id=payload['delivery_id']), payload['basis'])
        if kind == 'nudge':
            gated, gate_reason = self._is_stop_gated(task, attempt)
            if attempt['quiet'] or attempt['native_ref'] is None or gated:
                return {'status': 'SUPERSEDED'}
            nudge_fn = getattr(self.adapter, 'nudge', None)
            nudge_payload = {
                'nudge_seq': payload.get('nudge_seq', 1),
                'reason': payload.get('reason', 'stop_nudge'),
                'original_attempt_id': payload.get('original_attempt_id', attempt['attempt_id']),
                'deadline': payload.get('deadline'),
                'basis': self.current_basis(attempt['attempt_id']),
            }
            if callable(nudge_fn):
                return await nudge_fn(attempt['attempt_id'], attempt['native_ref'], nudge_payload)
            basis = nudge_payload['basis']
            if basis is None:
                return {'status': 'SUPERSEDED'}
            delivery_id = stable_id('nudge', payload.get('nudge_seq', 1), attempt['attempt_id'], attempt['native_ref'])
            nudge_input = {
                'message_id': f"nudge:{payload.get('nudge_seq', 1)}",
                'kind': 'continuation_nudge',
                'content_ref': nudge_payload,
                'seq': payload.get('nudge_seq', 1),
                'revision': task['revision'],
            }
            return await self.adapter.deliver(delivery_id, attempt['native_ref'], dict(nudge_input, delivery_id=delivery_id), basis)
        raise ContractError('ACTION_INVALID')

    def _complete(self, action, answer, *, not_started_preflight=_UNSET):
        now = self._now()
        action = self.store.get('actions', action['action_id'])
        status = answer.get('status', 'UNKNOWN')
        action.update(state='DONE', last_status=status)
        attempt_id = action['payload'].get('attempt_id')
        if attempt_id:
            attempt = self.store.get('attempts', attempt_id)
            task = self.store.get('tasks', attempt['task_id'])
            is_current = task.get('current_attempt') == attempt_id
            ref = answer.get('native_ref')
            if ref is not None:
                if attempt['native_ref'] is not None and attempt['native_ref'] != ref:
                    raise ContractError('NATIVE_BINDING_MISMATCH')
                attempt['native_ref'] = ref
            if action['kind'] == 'observe':
                attempt['observed'] = True
            if status in ('BOUND', 'RUNNING', 'STOPPING') and attempt['phase'] != 'TERMINAL':
                # RUNNING still requires an execution_started fact.
                attempt['phase'] = 'STOPPING' if (is_current and task['stop_requested']) else 'BOUND'
                if is_current and task.get('waiting_reason') == 'RECONCILING':
                    task['waiting_reason'] = None
            if is_current and status in _PREMATURE_STOP_STATUSES and not attempt['quiet'] and not task.get('stop_requested'):
                gated, _ = self._is_stop_gated(task, attempt, now)
                if not gated:
                    attempt['premature_stop'] = True
                    task['last_recovery_reason'] = answer.get('reason') or status.lower()
            if is_current and status in ('waiting_user', 'WAIT_USER', 'waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED', 'waiting_takeover', 'WAIT_TAKEOVER'):
                task['waiting_reason'] = status
                kind = 'waiting_user' if 'user' in status.lower() else 'waiting_takeover' if 'takeover' in status.lower() else 'waiting_auth'
                task['repair_needed'] = dict(kind=kind, attempt_id=attempt_id)
            if is_current and status in ('cancelled', 'CANCELLED'):
                task['stop_requested'] = True
                task['disposition'] = 'CANCELLED'
                task['waiting_reason'] = 'cancelled'
            if status == 'NOT_STARTED' and answer.get('evidence_ref'):
                if not is_current:
                    attempt.update(quiet=True, phase='TERMINAL', no_start_evidence=answer['evidence_ref'])
                else:
                    # A current no-start observation permits a bounded settlement of
                    # a legacy reservation. UNKNOWN never takes this branch.
                    binding = attempt['execution_binding']
                    if binding.get('backend_kind') == 'process':
                        failure = (
                            self._process_preflight(binding)
                            if not_started_preflight is _UNSET
                            else not_started_preflight
                        )
                    else:
                        failure = None
                    invalid_priority = type(task.get('priority', 0)) is not int
                    if failure is not None or invalid_priority:
                        attempt.update(quiet=True, phase='TERMINAL', no_start_evidence=answer['evidence_ref'])
                        task['waiting_reason'] = 'WAIT_CAPABILITY'
                        task['repair_needed'] = dict(kind='invalid_priority' if invalid_priority else 'executor_preflight_failed',
                                                     evidence_ref=answer['evidence_ref'])
                        start_key = self._action('start', attempt_id, attempt_id=attempt_id)
                        start = self.store.get('actions', start_key)
                        start.update(state='DONE', last_status='NOT_STARTED')
                        self.store.put('actions', start_key, start)
                    elif task['stop_requested'] or self._basis(task) != attempt['basis']:
                        attempt.update(quiet=True, phase='TERMINAL')
                    elif task.get('deadline') is not None and now >= task['deadline']:
                        attempt.update(quiet=True, phase='TERMINAL')
                        task['waiting_reason'] = 'WAIT_CAPABILITY'
                        task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                    else:
                        start_key = self._action('start', attempt_id, attempt_id=attempt_id)
                        start = self.store.get('actions', start_key)
                        start.update(state='PENDING', due=now+self.interval)
                        self.store.put('actions', start_key, start)
            if status in ('UNKNOWN', 'RECONCILING'):
                if attempt['phase'] != 'TERMINAL':
                    attempt['phase'] = 'RECONCILING'
                if is_current:
                    task['waiting_reason'] = 'RECONCILING'
            if is_current and status.startswith('WAIT_'):
                task['waiting_reason'] = status
            self.store.put('attempts', attempt_id, attempt)
            self.store.put('tasks', task['task_id'], task)
            for event in answer.get('events', []):
                if event.get('attempt_id') != attempt_id:
                    raise ContractError('NATIVE_BINDING_MISMATCH')
                self.store.put('events', event['event_id'], event, immutable=True)
            self._project(attempt_id)
            if action['kind'] in ('start', 'stop', 'observe') and status != 'WAIT_HOLD':
                attempt = self.store.get('attempts', attempt_id)
                if not attempt['quiet']:
                    key = self._action('observe', attempt_id, attempt_id=attempt_id)
                    follow = self.store.get('actions', key)
                    follow.update(state='PENDING', due=now+self.interval)
                    self.store.put('actions', key, follow)
                    if key == action['action_id']:
                        action = follow
                elif action['kind'] == 'observe' and is_current and task.get('resume_requested'):
                    self._schedule_pending_action('advance', ('observed-resume', attempt_id, action['action_id']), due=0)
            if action['kind'] == 'stop' and not self.store.get('attempts', attempt_id)['quiet']:
                # Same stable stop_id is safe to resend until quiet is evidenced,
                # including when the response or the original request was lost.
                action.update(state='PENDING', due=now+self.interval)
            if status in ('WAIT_CAPABILITY', 'WAIT_RESOURCE') and action['kind'] == 'start':
                # Preserve reservation until observe proves NOT_STARTED; never sync fallback.
                pass
            if status == 'WAIT_HOLD' and action['kind'] == 'start':
                action.update(state='PENDING', due=now+self.interval)
            if action['kind'] == 'deliver':
                if status in ('UNKNOWN', 'RECONCILING'):
                    # Do NOT blindly retry a mutating delivery with unknown outcome;
                    # hold delivery in RECONCILING and schedule readback observe.
                    action.update(state='RECONCILING', last_status=status)
                    deliv_id = action['payload'].get('delivery_id')
                    if deliv_id:
                        deliv = self.store.get('deliveries', deliv_id)
                        if deliv is not None:
                            deliv['phase'] = 'RECONCILING'
                            self.store.put('deliveries', deliv_id, deliv)
                    if not self.store.get('attempts', attempt_id)['quiet']:
                        obs_key = self._action('observe', attempt_id, attempt_id=attempt_id)
                        obs_follow = self.store.get('actions', obs_key)
                        obs_follow.update(state='PENDING', due=now+self.interval)
                        self.store.put('actions', obs_key, obs_follow)
                elif status not in ('QUEUED', 'ALREADY_PRESENT', 'TARGET_ENDED', 'CONFLICT', 'SUPERSEDED'):
                    action.update(state='PENDING', due=now+self.interval)
            if action['kind'] == 'nudge':
                if status in ('TARGET_ENDED', 'NOT_STARTED'):
                    key = self._action('observe', attempt_id, attempt_id=attempt_id)
                    follow = self.store.get('actions', key)
                    follow.update(state='PENDING', due=0)
                    self.store.put('actions', key, follow)
                elif status not in ('NUDGED', 'QUEUED', 'ALREADY_PRESENT', 'DONE', 'SUPERSEDED', 'TARGET_ENDED', 'CONFLICT') and status not in _PREMATURE_STOP_STATUSES and status not in _STOP_GATE_WAIT_REASONS:
                    action.update(state='PENDING', due=now+self.interval)
        elif status == 'DEFERRED_QUIET_HOURS':
            action.update(state='PENDING', due=now+self.interval, deferred_reason='quiet_hours', delivered=False)
        elif status.startswith('WAIT_') or status == 'UNKNOWN':
            action.update(state='PENDING', due=now+self.interval, delivered=False)
            if answer.get('delivery_kind'):
                action['delivery_kind'] = answer['delivery_kind']
        elif action['kind'] == 'notify':
            action['delivered'] = bool(answer.get('delivered', status == 'DONE'))
            action['delivery_kind'] = answer.get('delivery_kind', 'final')
        self.store.put('actions', action['action_id'], action)

    def _recover_stranded_in_tx(self):
        now = self._now()
        scheduled = 0
        for attempt in self.store.all('attempts'):
            if not attempt['quiet']:
                self._schedule_pending_action('observe', attempt['attempt_id'], due=0, attempt_id=attempt['attempt_id'])
                scheduled += 1
        for task in self.store.all('tasks'):
            if task.get('disposition') != 'OPEN' or task.get('stop_requested'):
                continue
            attempt = self.store.get('attempts', task['current_attempt']) if task.get('current_attempt') else None
            gated, gate_reason = self._is_stop_gated(task, attempt, now)
            if gated:
                if gate_reason == 'deadline_exceeded':
                    task['waiting_reason'] = 'WAIT_CAPABILITY'
                    task['repair_needed'] = dict(kind='deadline_exceeded', deadline=task.get('deadline'))
                    self.store.put('tasks', task['task_id'], task)
                continue
            due = max(0.0, float(task.get('cooldown_until', 0.0)))
            due_ts = 0 if due <= now else due
            self._schedule_pending_action('advance', ('recover', task['task_id'], task.get('generation', 0)), due=due_ts)
            scheduled += 1
        return scheduled

    async def recover_stranded(self):
        with self.store.atomic(self.writer_epoch):
            count = self._recover_stranded_in_tx()
        if count:
            self.wake()
        return count

    async def notify_coordinator_stopped(self, scope_ref=None):
        """Wake and recover any remaining continuable tasks when a coordinator turn stops."""
        with self.store.atomic(self.writer_epoch):
            for task in self.store.all('tasks'):
                if scope_ref is not None and task.get('scope_ref') != scope_ref:
                    continue
                if task.get('disposition') == 'OPEN' and not task.get('stop_requested'):
                    gated, _ = self._is_stop_gated(
                        task,
                        self.store.get('attempts', task['current_attempt']) if task.get('current_attempt') else None,
                    )
                    if not gated:
                        task['last_recovery_reason'] = task.get('last_recovery_reason') or 'coordinator_stopped'
                        self.store.put('tasks', task['task_id'], task)
            count = self._recover_stranded_in_tx()
        self.wake()
        return count

    async def pump(self):
        async with self._pump_lock:
            with self.store.atomic(self.writer_epoch):
                self._project_attempts_in_tx()
                candidates = self._collect_probe_candidates_in_tx()
            # AWC-7: execute resolve_binding and ProcessBridge.preflight outside store.atomic()/host_db._lock and off-loop.
            prefetched = {}
            for task_copy, attempt_copy, basis_copy, inputs_copy, results_copy in candidates:
                binding = await self._resolve_binding_async(task_copy)
                failure = _UNSET
                if (binding and binding.get('backend_kind') == 'process'
                        and (not basis_copy['required_input_ids']
                             or self._process_supports_amended_inputs(binding))):
                    enriched = self._enrich_binding(binding, task_copy, attempt_copy, inputs_copy, results_copy)
                    failure = await self._process_preflight_async(enriched)
                prefetched[task_copy['task_id']] = (binding, failure)
            with self.store.atomic(self.writer_epoch):
                self._advance(prefetched=prefetched, skip_initial_project=True)
                # Abandoned in-flight actions never restart blindly, even after takeover.
                for action in self.store.all('actions'):
                    if action['state'] == 'INFLIGHT':
                        if action['kind'] == 'start':
                            action.update(state='DONE')
                            key = self._action('observe', action['payload']['attempt_id'], attempt_id=action['payload']['attempt_id'])
                            follow = self.store.get('actions', key)
                            follow.update(state='PENDING', due=0)
                            self.store.put('actions', key, follow)
                        elif (
                            action['kind'] in ('stop', 'observe', 'advance')
                            or action.get('idempotent') is True
                            or action.get('payload', {}).get('idempotent') is True
                        ):
                            action['state'] = 'PENDING'
                        else:
                            # Non-start mutating INFLIGHT actions enter RECONCILING readback state
                            # before any retry unless explicitly proven idempotent.
                            action.update(state='RECONCILING', last_status=action.get('last_status') or 'UNKNOWN')
                            deliv_id = action.get('payload', {}).get('delivery_id')
                            if action['kind'] == 'deliver' and deliv_id:
                                deliv = self.store.get('deliveries', deliv_id)
                                if deliv is not None and deliv.get('phase') != 'STEP_OBSERVED':
                                    deliv['phase'] = 'RECONCILING'
                                    self.store.put('deliveries', deliv_id, deliv)
                            att_id = action.get('payload', {}).get('attempt_id')
                            if att_id:
                                att_row = self.store.get('attempts', att_id)
                                if att_row is not None and att_row.get('phase') != 'TERMINAL':
                                    att_row['phase'] = 'RECONCILING'
                                    self.store.put('attempts', att_id, att_row)
                                obs_key = self._action('observe', att_id, attempt_id=att_id)
                                obs_follow = self.store.get('actions', obs_key)
                                obs_follow.update(state='PENDING', due=0)
                                self.store.put('actions', obs_key, obs_follow)
                        self.store.put('actions', action['action_id'], action)
                now = self._now()
                in_quiet = self._in_quiet_hours(now)
                pending = [
                    a for a in self.store.all('actions')
                    if a['state'] == 'PENDING' and a['due'] <= now and not (in_quiet and a['kind'] == 'notify')
                ]
                order = {'stop': 0, 'observe': 1, 'deliver': 2, 'nudge': 3, 'advance': 4, 'start': 5, 'notify': 6}
                pending.sort(key=lambda a: (order[a['kind']], a['created']))
                # Rotate each attempted action via due time; finite batch per pass.
                buckets = [[a for a in pending if order[a['kind']] == rank] for rank in range(7)]
                pending = []
                while len(pending) < self.batch_size and any(buckets):
                    for bucket in buckets:
                        if bucket and len(pending) < self.batch_size:
                            pending.append(bucket.pop(0))
            claimed = []
            if pending:
                with self.store.atomic(self.writer_epoch):
                    for action in pending:
                        fresh = self.store.get('actions', action['action_id'])
                        if fresh is None or fresh['state'] != 'PENDING':
                            continue
                        fresh.update(state='INFLIGHT', epoch=self.writer_epoch)
                        self.store.put('actions', fresh['action_id'], fresh)
                        claimed.append(fresh)
            if claimed:
                sem = asyncio.Semaphore(max(1, int(getattr(self, 'max_concurrency', self.batch_size))))

                async def _exec_claimed(fresh_action):
                    async with sem:
                        try:
                            # Python 3.11+ wait_for can await a coroutine inline. Explicit
                            # scheduling preserves the dispatch-turn writer fence.
                            dispatch = asyncio.create_task(self._execute(fresh_action))
                            answer = await asyncio.wait_for(dispatch, self.action_timeout)
                        except asyncio.CancelledError:
                            raise
                        except ContractError as exc:
                            if str(exc) == 'STALE_WRITER':
                                raise
                            answer = {'status': 'UNKNOWN', 'error': str(exc)}
                        except Exception as exc:
                            answer = {'status': 'UNKNOWN', 'error': type(exc).__name__}
                        not_started_preflight = _UNSET
                        if isinstance(answer, dict) and answer.get('status') == 'NOT_STARTED' and answer.get('evidence_ref'):
                            attempt_id = fresh_action['payload'].get('attempt_id')
                            if attempt_id:
                                try:
                                    with self.store.lock:
                                        attempt_snap = self.store.get('attempts', attempt_id)
                                    binding_snap = attempt_snap.get('execution_binding') if attempt_snap else None
                                    if isinstance(binding_snap, dict) and binding_snap.get('backend_kind') == 'process':
                                        not_started_preflight = await self._process_preflight_async(binding_snap)
                                except Exception:
                                    not_started_preflight = _UNSET
                        return fresh_action, answer, not_started_preflight

                results = await asyncio.gather(*(_exec_claimed(f) for f in claimed), return_exceptions=True)
                for item in results:
                    if isinstance(item, asyncio.CancelledError):
                        raise item
                for item in results:
                    if isinstance(item, ContractError) and str(item) == 'STALE_WRITER':
                        raise item
                with self.store.atomic(self.writer_epoch):
                    for idx, item in enumerate(results):
                        if isinstance(item, BaseException):
                            self._complete(claimed[idx], {'status': 'UNKNOWN', 'error': type(item).__name__})
                        else:
                            fresh_action, answer, not_started_preflight = item
                            self._complete(fresh_action, answer, not_started_preflight=not_started_preflight)
            return len(claimed)

    async def start(self):
        if self._runner and not self._runner.done():
            return
        self._closed = False
        self._loop = asyncio.get_running_loop()
        with self.store.atomic(self.writer_epoch):
            self._recover_stranded_in_tx()
        self._runner = self._loop.create_task(self._run())
        self.wake()

    async def _run(self):
        while not self._closed:
            self._wake.clear()  # BEFORE processing; a commit during pump cannot lose its wake
            try:
                count = await self.pump()
                self._consecutive_loop_errors = 0
            except asyncio.CancelledError:
                raise
            except ContractError as exc:
                if str(exc) == 'STALE_WRITER':
                    return
                self._consecutive_loop_errors += 1
                diag = {
                    'at': self._now(),
                    'error_type': type(exc).__name__,
                    'error': str(exc),
                    'consecutive': self._consecutive_loop_errors,
                }
                self._last_loop_error = diag
                self._loop_errors.append(diag)
                if len(self._loop_errors) > 50:
                    self._loop_errors = self._loop_errors[-50:]
                backoff_s = min(max(self.interval, 1.0), 0.02 * (2 ** min(self._consecutive_loop_errors - 1, 6)))
                await asyncio.sleep(backoff_s)
                continue
            except Exception as exc:
                self._consecutive_loop_errors += 1
                diag = {
                    'at': self._now(),
                    'error_type': type(exc).__name__,
                    'error': str(exc),
                    'consecutive': self._consecutive_loop_errors,
                }
                self._last_loop_error = diag
                self._loop_errors.append(diag)
                if len(self._loop_errors) > 50:
                    self._loop_errors = self._loop_errors[-50:]
                backoff_s = min(max(self.interval, 1.0), 0.02 * (2 ** min(self._consecutive_loop_errors - 1, 6)))
                await asyncio.sleep(backoff_s)
                continue
            if count >= self.batch_size:
                await asyncio.sleep(0)
                continue
            wait_for_s = self.interval
            immediate_due = False
            try:
                with self.store.lock:
                    now = self._now()
                    in_quiet = self._in_quiet_hours(now)
                    pending_actions = [
                        a for a in self.store.all('actions')
                        if a['state'] == 'PENDING' and not (in_quiet and a['kind'] == 'notify')
                    ]
                    if any(a['due'] <= now for a in pending_actions):
                        immediate_due = True
                    else:
                        dues = [a['due'] for a in pending_actions if a['due'] > now]
                        if dues:
                            wait_for_s = min(self.interval, max(0.001, min(dues) - now))
            except Exception:
                pass
            if immediate_due:
                await asyncio.sleep(0)
                continue
            try:
                await asyncio.wait_for(self._wake.wait(), wait_for_s)
            except asyncio.TimeoutError:
                pass

    async def close(self):
        self._closed = True
        if self._runner:
            self._runner.cancel()
            try:
                await self._runner
            except asyncio.CancelledError:
                pass
            self._runner = None
        self._loop = None

    # ------------------------------------------------------------------
    # COL02-COL04: Durable cross-window / cross-group handoffs & MGRS grants
    # ------------------------------------------------------------------

    def _collab_conn(self):
        return getattr(self.store, 'connection', None)

    def _ensure_collab_tables_in_tx(self):
        conn = self._collab_conn()
        if conn is None:
            return None
        conn.execute(
            'CREATE TABLE IF NOT EXISTS mimi_collab_grants '
            '(grant_id TEXT PRIMARY KEY, data TEXT NOT NULL)'
        )
        conn.execute(
            'CREATE TABLE IF NOT EXISTS mimi_collab_handoffs '
            '(delivery_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL, '
            'source_session_id TEXT NOT NULL, target_session_id TEXT NOT NULL, '
            'task_id TEXT, revision INTEGER NOT NULL, stage TEXT NOT NULL, data TEXT NOT NULL)'
        )
        conn.execute(
            'CREATE TABLE IF NOT EXISTS mimi_collab_revisions '
            '(rev_key TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL)'
        )
        conn.execute(
            'CREATE TABLE IF NOT EXISTS mimi_collab_events '
            '(seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, '
            'kind TEXT NOT NULL, scope_ref TEXT, group_id TEXT, session_id TEXT, '
            'task_id TEXT, delivery_id TEXT, data TEXT NOT NULL)'
        )
        return conn

    def _collab_put_grant_in_tx(self, grant):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            self._collab_mem['grants'][grant['grant_id']] = copy.deepcopy(grant)
            return
        conn.execute(
            'INSERT INTO mimi_collab_grants VALUES (?,?) ON CONFLICT(grant_id) DO UPDATE SET data=excluded.data',
            (grant['grant_id'], canonical(grant)),
        )

    def _collab_get_grant_in_tx(self, grant_id):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            g = self._collab_mem['grants'].get(grant_id)
            return copy.deepcopy(g) if g else None
        row = conn.execute('SELECT data FROM mimi_collab_grants WHERE grant_id=?', (grant_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def _collab_put_handoff_in_tx(self, record):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            self._collab_mem['handoffs'][record['delivery_id']] = copy.deepcopy(record)
            return
        conn.execute(
            'INSERT INTO mimi_collab_handoffs VALUES (?,?,?,?,?,?,?,?) '
            'ON CONFLICT(delivery_id) DO UPDATE SET '
            'revision=excluded.revision, stage=excluded.stage, data=excluded.data',
            (
                record['delivery_id'],
                record['idempotency_key'],
                record['envelope']['source_session_id'],
                record['envelope']['target_session_id'],
                record['envelope'].get('task_id'),
                record['envelope']['revision'],
                record['stage'],
                canonical(record),
            ),
        )

    def _collab_get_handoff_in_tx(self, delivery_id):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            h = self._collab_mem['handoffs'].get(delivery_id)
            return copy.deepcopy(h) if h else None
        row = conn.execute('SELECT data FROM mimi_collab_handoffs WHERE delivery_id=?', (delivery_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def _collab_all_handoffs_in_tx(self):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            return [copy.deepcopy(v) for v in self._collab_mem['handoffs'].values()]
        rows = conn.execute('SELECT data FROM mimi_collab_handoffs ORDER BY rowid').fetchall()
        return [json.loads(r[0]) for r in rows]

    def _collab_get_revision_in_tx(self, rev_key):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            rec = self._collab_mem['revisions'].get(rev_key)
            return copy.deepcopy(rec) if rec else None
        row = conn.execute('SELECT data FROM mimi_collab_revisions WHERE rev_key=?', (rev_key,)).fetchone()
        return json.loads(row[0]) if row else None

    def _collab_put_revision_in_tx(self, rev_key, revision, data):
        conn = self._ensure_collab_tables_in_tx()
        if conn is None:
            self._collab_mem['revisions'][rev_key] = copy.deepcopy(data)
            return
        conn.execute(
            'INSERT INTO mimi_collab_revisions VALUES (?,?,?) '
            'ON CONFLICT(rev_key) DO UPDATE SET revision=excluded.revision, data=excluded.data',
            (rev_key, int(revision), canonical(data)),
        )

    def _collab_emit_event_in_tx(self, *, event_id, kind, scope_ref=None, group_id=None, session_id=None, task_id=None, delivery_id=None, payload=None):
        conn = self._ensure_collab_tables_in_tx()
        record = {
            'event_id': event_id,
            'kind': kind,
            'scope_ref': scope_ref,
            'group_id': group_id,
            'session_id': session_id,
            'task_id': task_id,
            'delivery_id': delivery_id,
            'occurred_at': self._now(),
            **(payload or {}),
        }
        if conn is None:
            existing = next((e for e in self._collab_mem['events'] if e['event_id'] == event_id), None)
            if existing is not None:
                return copy.deepcopy(existing)
            record['seq'] = len(self._collab_mem['events']) + 1
            self._collab_mem['events'].append(copy.deepcopy(record))
            return record
        existing = conn.execute('SELECT seq, data FROM mimi_collab_events WHERE event_id=?', (event_id,)).fetchone()
        if existing is not None:
            loaded = json.loads(existing[1])
            loaded['seq'] = existing[0]
            return loaded
        cur = conn.execute(
            'INSERT INTO mimi_collab_events (event_id, kind, scope_ref, group_id, session_id, task_id, delivery_id, data) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (event_id, kind, scope_ref, group_id, session_id, task_id, delivery_id, canonical(record)),
        )
        record['seq'] = cur.lastrowid
        return record

    def _current_requirement_revision_in_tx(self, envelope):
        revs = []
        task_id = envelope.get('task_id')
        if task_id:
            t = self.store.get('tasks', task_id)
            if t is not None:
                revs.append(int(t.get('revision', 1)))
            t_rev = self._collab_get_revision_in_tx('task:' + task_id)
            if t_rev:
                revs.append(int(t_rev['revision']))
        src_sid = envelope.get('source_session_id')
        if src_sid:
            s_rev = self._collab_get_revision_in_tx('session:' + src_sid)
            if s_rev:
                revs.append(int(s_rev['revision']))
        return max(revs) if revs else None

    def _invalidate_collab_handoffs_for_task(self, task_id, new_revision, *, reason='requirement_updated'):
        affected = []
        for rec in self._collab_all_handoffs_in_tx():
            env = rec['envelope']
            if env.get('task_id') == task_id and env.get('revision', 1) < new_revision and not rec.get('invalidated'):
                rec['invalidated'] = True
                rec['invalidated_reason'] = 'STALE_REVISION'
                rec['invalidated_detail'] = reason
                rec['current_revision'] = new_revision
                self._collab_put_handoff_in_tx(rec)
                self._collab_emit_event_in_tx(
                    event_id=stable_id('collab-rev-inv', rec['delivery_id'], new_revision),
                    kind='revision_invalidated',
                    scope_ref=env.get('scope_ref'),
                    group_id=env.get('target_group_id') or env.get('source_group_id'),
                    session_id=env.get('target_session_id'),
                    task_id=task_id,
                    delivery_id=rec['delivery_id'],
                    payload={'revision': env['revision'], 'new_revision': new_revision, 'reason': reason},
                )
                affected.append(rec['delivery_id'])
        return affected

    def register_collab_grant(self, ctx, request_id, *, grant_id, profile, allowed_groups=None, allowed_sessions=None, allowed_artifacts=None, min_revision=1):
        def apply():
            grant = {
                'grant_id': grant_id,
                'scope_ref': ctx['scope_ref'],
                'principal_ref': ctx['principal_ref'],
                'profile': profile,
                'allowed_groups': sorted(set(allowed_groups)) if allowed_groups is not None else None,
                'allowed_sessions': sorted(set(allowed_sessions)) if allowed_sessions is not None else None,
                'allowed_artifacts': sorted(set(allowed_artifacts)) if allowed_artifacts is not None else None,
                'min_revision': int(min_revision),
                'revoked': False,
                'grant_version': 1,
            }
            self._collab_put_grant_in_tx(grant)
            return {'grant_id': grant_id}, 1
        return self._command(
            ctx,
            request_id,
            dict(
                command='register_collab_grant',
                grant_id=grant_id,
                profile=profile,
                allowed_groups=allowed_groups,
                allowed_sessions=allowed_sessions,
                allowed_artifacts=allowed_artifacts,
                min_revision=min_revision,
            ),
            apply,
        )

    def revoke_collab_grant(self, ctx, request_id, *, grant_id, reason='revoked'):
        def apply():
            grant = self._collab_get_grant_in_tx(grant_id)
            if grant is None:
                raise ContractError('GRANT_MISSING')
            if (grant['scope_ref'], grant['principal_ref']) != (ctx['scope_ref'], ctx['principal_ref']):
                raise ContractError('SCOPE_MISMATCH')
            grant['revoked'] = True
            grant['revoke_reason'] = reason
            grant['grant_version'] = int(grant.get('grant_version', 1)) + 1
            self._collab_put_grant_in_tx(grant)
            invalidated = []
            for rec in self._collab_all_handoffs_in_tx():
                env = rec['envelope']
                gref = env.get('grant_ref')
                gid = gref.get('grant_id') if isinstance(gref, dict) else gref
                if gid == grant_id and not rec.get('invalidated'):
                    rec['invalidated'] = True
                    rec['invalidated_reason'] = 'GRANT_REVOKED'
                    rec['invalidated_detail'] = reason
                    self._collab_put_handoff_in_tx(rec)
                    self._collab_emit_event_in_tx(
                        event_id=stable_id('collab-grant-inv', rec['delivery_id'], grant['grant_version']),
                        kind='grant_revoked',
                        scope_ref=env.get('scope_ref'),
                        group_id=env.get('target_group_id') or env.get('source_group_id'),
                        session_id=env.get('target_session_id'),
                        task_id=env.get('task_id'),
                        delivery_id=rec['delivery_id'],
                        payload={'grant_id': grant_id, 'reason': reason, 'revision': env['revision']},
                    )
                    invalidated.append(rec['delivery_id'])
            return {'grant_id': grant_id, 'invalidated_delivery_ids': invalidated}, grant['grant_version']
        return self._command(ctx, request_id, dict(command='revoke_collab_grant', grant_id=grant_id, reason=reason), apply)

    def get_collab_grant(self, grant_id):
        with self.store.lock:
            return self._collab_get_grant_in_tx(grant_id)

    def verify_handoff_grant(self, envelope, state=None):
        """Live MGRS G05/G07 verifier port for InputAdapter & Runtime."""
        if callable(self.grant_verifier):
            res = self.grant_verifier(copy.deepcopy(envelope), copy.deepcopy(state))
            if res is False:
                raise ContractError('GRANT_REVOKED')
        env = validate_handoff_envelope(envelope)
        gref = env.get('grant_ref')
        grant_id = gref.get('grant_id') if isinstance(gref, dict) else gref
        with self.store.lock:
            grant = self._collab_get_grant_in_tx(grant_id)
            if grant is None:
                raise ContractError('GRANT_MISSING')
            cur_rev = self._current_requirement_revision_in_tx(env)
            verify_handoff_grant(
                env,
                grant,
                target_group_id=env.get('target_group_id'),
                target_profile=env.get('profile'),
                target_session_id=env.get('target_session_id'),
                current_revision=cur_rev,
            )
        return True

    def propagate_requirement_revision(self, ctx, request_id, *, source_session_id, new_revision, task_id=None, source_group_id=None, reason='requirement_updated'):
        def apply():
            if type(new_revision) is not int or new_revision < 1:
                raise ContractError('REVISION_INVALID')
            rev_data = {
                'source_session_id': source_session_id,
                'source_group_id': source_group_id,
                'task_id': task_id,
                'revision': new_revision,
                'reason': reason,
                'updated_at': self._now(),
            }
            self._collab_put_revision_in_tx('session:' + source_session_id, new_revision, rev_data)
            if task_id:
                self._collab_put_revision_in_tx('task:' + task_id, new_revision, rev_data)
            invalidated = []
            for rec in self._collab_all_handoffs_in_tx():
                env = rec['envelope']
                matches_source = env.get('source_session_id') == source_session_id or (
                    task_id is not None and env.get('task_id') == task_id
                ) or any(
                    (isinstance(c, dict) and (c.get('session_id') == source_session_id or (task_id and c.get('task_id') == task_id)))
                    for c in env.get('causality_chain', ())
                )
                if matches_source and env.get('revision', 1) < new_revision and not rec.get('invalidated'):
                    rec['invalidated'] = True
                    rec['invalidated_reason'] = 'STALE_REVISION'
                    rec['invalidated_detail'] = reason
                    rec['current_revision'] = new_revision
                    self._collab_put_handoff_in_tx(rec)
                    self._collab_emit_event_in_tx(
                        event_id=stable_id('collab-prop-inv', rec['delivery_id'], new_revision),
                        kind='revision_invalidated',
                        scope_ref=env.get('scope_ref'),
                        group_id=env.get('target_group_id') or env.get('source_group_id'),
                        session_id=env.get('target_session_id'),
                        task_id=env.get('task_id'),
                        delivery_id=rec['delivery_id'],
                        payload={'revision': env['revision'], 'new_revision': new_revision, 'reason': reason, 'source_session_id': source_session_id},
                    )
                    invalidated.append(rec['delivery_id'])
            return {'source_session_id': source_session_id, 'new_revision': new_revision, 'invalidated_delivery_ids': invalidated}, new_revision
        return self._command(
            ctx,
            request_id,
            dict(command='propagate_requirement_revision', source_session_id=source_session_id, new_revision=new_revision, task_id=task_id, reason=reason),
            apply,
        )

    def submit_handoff(self, ctx, request_id, envelope):
        def apply():
            env = validate_handoff_envelope(
                envelope,
                expected_scope=ctx.get('scope_ref'),
            )
            gref = env.get('grant_ref')
            grant_id = gref.get('grant_id') if isinstance(gref, dict) else gref
            grant = self._collab_get_grant_in_tx(grant_id)
            cur_rev = self._current_requirement_revision_in_tx(env)
            verify_handoff_grant(
                env,
                grant,
                target_group_id=env.get('target_group_id'),
                target_profile=env.get('profile'),
                target_session_id=env.get('target_session_id'),
                current_revision=cur_rev,
            )
            for cap in env.get('capsule_refs', ()):
                extract_and_verify_result_capsule(cap, capsule_reader=self.capsule_reader, require_capsule=True)
            conn = self._ensure_collab_tables_in_tx()
            existing = None
            if conn is not None:
                row = conn.execute('SELECT data FROM mimi_collab_handoffs WHERE idempotency_key=?', (env['idempotency_key'],)).fetchone()
                existing = json.loads(row[0]) if row else None
            else:
                existing = next((h for h in self._collab_mem['handoffs'].values() if h['idempotency_key'] == env['idempotency_key']), None)
            if existing is not None:
                if existing['envelope']['envelope_sha256'] != env['envelope_sha256']:
                    raise ContractError('IDEMPOTENCY_CONFLICT')
                return {'delivery_id': existing['delivery_id'], 'message_id': existing['message_id'], 'stage': existing['stage']}, env['revision']
            record = {
                'delivery_id': env['delivery_id'],
                'message_id': env['message_id'],
                'idempotency_key': env['idempotency_key'],
                'envelope': env,
                'stage': 'Durable',
                'durable': True,
                'routed': False,
                'consumed': False,
                'accepted': False,
                'invalidated': False,
                'invalidated_reason': None,
                'request_included': False,
                'step_observed': False,
                'request_trace_id': None,
                'acceptance_proof': None,
                'delivery_receipt': {
                    'delivery_id': env['delivery_id'],
                    'idempotency_key': env['idempotency_key'],
                    'status': 'DURABLE',
                    'source_session_id': env['source_session_id'],
                    'target_session_id': env['target_session_id'],
                },
                'created_at': self._now(),
                'updated_at': self._now(),
            }
            self._collab_put_handoff_in_tx(record)
            ev = self._collab_emit_event_in_tx(
                event_id=stable_id('collab-durable', env['delivery_id']),
                kind='handoff_durable',
                scope_ref=env.get('scope_ref') or ctx['scope_ref'],
                group_id=env.get('target_group_id') or env.get('source_group_id'),
                session_id=env['target_session_id'],
                task_id=env.get('task_id'),
                delivery_id=env['delivery_id'],
                payload={'message_id': env['message_id'], 'revision': env['revision'], 'stage': 'Durable'},
            )
            record['seq'] = ev['seq']
            self._collab_put_handoff_in_tx(record)
            if env.get('task_id'):
                task = self.store.get('tasks', env['task_id'])
                if task is not None and (task['scope_ref'], task['principal_ref']) == (ctx['scope_ref'], ctx['principal_ref']):
                    self._input(task, env['message_id'], 'handoff', {'handoff_envelope': env})
                    self._action('advance', ('handoff', env['delivery_id']))
            return {'delivery_id': env['delivery_id'], 'message_id': env['message_id'], 'stage': 'Durable', 'seq': ev['seq']}, env['revision']
        return self._command(ctx, request_id, dict(command='submit_handoff', envelope=envelope), apply)

    def route_handoff(self, ctx, request_id, delivery_id, *, target_session_id=None, target_group_id=None, attempt_id=None):
        def apply():
            rec = self._collab_get_handoff_in_tx(delivery_id)
            if rec is None:
                raise ContractError('HANDOFF_NOT_FOUND')
            if rec.get('invalidated'):
                raise ContractError(rec.get('invalidated_reason') or 'HANDOFF_INVALIDATED')
            env = rec['envelope']
            if target_session_id is not None and env['target_session_id'] != target_session_id:
                raise ContractError('SESSION_FORBIDDEN')
            if target_group_id is not None and env.get('target_group_id') != target_group_id:
                raise ContractError('WRONG_GROUP')
            gref = env.get('grant_ref')
            grant_id = gref.get('grant_id') if isinstance(gref, dict) else gref
            grant = self._collab_get_grant_in_tx(grant_id)
            verify_handoff_grant(
                env,
                grant,
                target_group_id=target_group_id or env.get('target_group_id'),
                target_profile=env.get('profile'),
                target_session_id=target_session_id or env.get('target_session_id'),
                current_revision=self._current_requirement_revision_in_tx(env),
            )
            if not rec['routed']:
                rec['routed'] = True
                if rec['stage'] == 'Durable':
                    rec['stage'] = 'Routed'
                rec['routed_attempt_id'] = attempt_id or env.get('attempt_id')
                rec['delivery_receipt'] = {
                    **rec['delivery_receipt'],
                    'status': 'ROUTED',
                    'target_session_id': env['target_session_id'],
                    'target_group_id': env.get('target_group_id'),
                    'attempt_id': rec['routed_attempt_id'],
                }
                rec['updated_at'] = self._now()
                ev = self._collab_emit_event_in_tx(
                    event_id=stable_id('collab-routed', delivery_id),
                    kind='handoff_routed',
                    scope_ref=env.get('scope_ref') or ctx['scope_ref'],
                    group_id=env.get('target_group_id') or env.get('source_group_id'),
                    session_id=env['target_session_id'],
                    task_id=env.get('task_id'),
                    delivery_id=delivery_id,
                    payload={'message_id': env['message_id'], 'revision': env['revision'], 'stage': rec['stage'], 'attempt_id': rec['routed_attempt_id']},
                )
                rec['seq'] = ev['seq']
                self._collab_put_handoff_in_tx(rec)
            return {'delivery_id': delivery_id, 'stage': rec['stage'], 'seq': rec.get('seq')}, env['revision']
        return self._command(ctx, request_id, dict(command='route_handoff', delivery_id=delivery_id, target_session_id=target_session_id, target_group_id=target_group_id, attempt_id=attempt_id), apply)

    def record_handoff_consumption(self, ctx, request_id, delivery_id, *, request_trace_id, request_included=True, step_observed=False, proof=None):
        def apply():
            rec = self._collab_get_handoff_in_tx(delivery_id)
            if rec is None:
                raise ContractError('HANDOFF_NOT_FOUND')
            if rec.get('invalidated'):
                raise ContractError(rec.get('invalidated_reason') or 'HANDOFF_INVALIDATED')
            env = rec['envelope']
            gref = env.get('grant_ref')
            grant_id = gref.get('grant_id') if isinstance(gref, dict) else gref
            grant = self._collab_get_grant_in_tx(grant_id)
            verify_handoff_grant(
                env,
                grant,
                target_group_id=env.get('target_group_id'),
                target_profile=env.get('profile'),
                target_session_id=env.get('target_session_id'),
                current_revision=self._current_requirement_revision_in_tx(env),
            )
            if not isinstance(request_trace_id, str) or not request_trace_id.strip():
                raise ContractError('REQUEST_TRACE_REQUIRED')
            if not rec['routed']:
                rec['routed'] = True
                if rec['stage'] == 'Durable':
                    rec['stage'] = 'Routed'
            if request_included:
                rec['request_included'] = True
                rec['request_trace_id'] = request_trace_id
            if step_observed and rec['request_included'] and rec.get('request_trace_id') == request_trace_id:
                rec['step_observed'] = True
                rec['consumed'] = True
                if rec['stage'] in ('Durable', 'Routed'):
                    rec['stage'] = 'Consumed'
            rec['consumption_proof'] = {
                'request_trace_id': request_trace_id,
                'request_included': rec['request_included'],
                'step_observed': rec['step_observed'],
                **(proof if isinstance(proof, dict) else {}),
            }
            rec['updated_at'] = self._now()
            ev = self._collab_emit_event_in_tx(
                event_id=stable_id('collab-consume', delivery_id, request_trace_id, bool(rec['step_observed'])),
                kind='handoff_consumed' if rec['consumed'] else 'handoff_request_included',
                scope_ref=env.get('scope_ref') or ctx['scope_ref'],
                group_id=env.get('target_group_id') or env.get('source_group_id'),
                session_id=env['target_session_id'],
                task_id=env.get('task_id'),
                delivery_id=delivery_id,
                payload={
                    'message_id': env['message_id'],
                    'revision': env['revision'],
                    'stage': rec['stage'],
                    'request_included': rec['request_included'],
                    'step_observed': rec['step_observed'],
                    'request_trace_id': request_trace_id,
                },
            )
            rec['seq'] = ev['seq']
            self._collab_put_handoff_in_tx(rec)
            return {'delivery_id': delivery_id, 'stage': rec['stage'], 'consumed': rec['consumed'], 'seq': ev['seq']}, env['revision']
        return self._command(
            ctx,
            request_id,
            dict(command='record_handoff_consumption', delivery_id=delivery_id, request_trace_id=request_trace_id, request_included=bool(request_included), step_observed=bool(step_observed)),
            apply,
        )

    def accept_handoff(self, ctx, request_id, delivery_id, *, result_ref=None, capsule=None, acceptance_proof=None):
        def apply():
            rec = self._collab_get_handoff_in_tx(delivery_id)
            if rec is None:
                raise ContractError('HANDOFF_NOT_FOUND')
            if rec.get('invalidated'):
                raise ContractError(rec.get('invalidated_reason') or 'HANDOFF_INVALIDATED')
            if not (rec.get('consumed') and rec.get('request_included') and rec.get('step_observed')):
                raise ContractError('HANDOFF_NOT_CONSUMED')
            env = rec['envelope']
            gref = env.get('grant_ref')
            grant_id = gref.get('grant_id') if isinstance(gref, dict) else gref
            grant = self._collab_get_grant_in_tx(grant_id)
            verify_handoff_grant(
                env,
                grant,
                target_group_id=env.get('target_group_id'),
                target_profile=env.get('profile'),
                target_session_id=env.get('target_session_id'),
                current_revision=self._current_requirement_revision_in_tx(env),
            )
            cap_info = None
            if capsule is not None:
                cap_info = extract_and_verify_result_capsule(capsule, capsule_reader=self.capsule_reader, require_capsule=True)
            rec['accepted'] = True
            rec['stage'] = 'Accepted'
            rec['acceptance_proof'] = {
                'result_ref': result_ref or (cap_info['result_ref'] if cap_info else None),
                'capsule_sha256': cap_info['sha256'] if cap_info else None,
                'request_trace_id': rec.get('request_trace_id'),
                'revision': env['revision'],
                **(acceptance_proof if isinstance(acceptance_proof, dict) else {}),
            }
            rec['delivery_receipt'] = {
                **rec['delivery_receipt'],
                'status': 'ACCEPTED',
                'result_ref': rec['acceptance_proof']['result_ref'],
            }
            rec['updated_at'] = self._now()
            ev = self._collab_emit_event_in_tx(
                event_id=stable_id('collab-accepted', delivery_id),
                kind='handoff_accepted',
                scope_ref=env.get('scope_ref') or ctx['scope_ref'],
                group_id=env.get('target_group_id') or env.get('source_group_id'),
                session_id=env['target_session_id'],
                task_id=env.get('task_id'),
                delivery_id=delivery_id,
                payload={
                    'message_id': env['message_id'],
                    'revision': env['revision'],
                    'stage': 'Accepted',
                    'acceptance_proof': rec['acceptance_proof'],
                    'delivery_receipt': rec['delivery_receipt'],
                },
            )
            rec['seq'] = ev['seq']
            self._collab_put_handoff_in_tx(rec)
            return {'delivery_id': delivery_id, 'stage': 'Accepted', 'acceptance_proof': rec['acceptance_proof'], 'seq': ev['seq']}, env['revision']
        return self._command(
            ctx,
            request_id,
            dict(command='accept_handoff', delivery_id=delivery_id, result_ref=result_ref, capsule=capsule, acceptance_proof=acceptance_proof),
            apply,
        )

    def reconcile_handoff(self, delivery_id=None, *, idempotency_key=None):
        with self.store.lock:
            if delivery_id is not None:
                rec = self._collab_get_handoff_in_tx(delivery_id)
                if rec is not None:
                    return rec
            if idempotency_key is not None:
                conn = self._ensure_collab_tables_in_tx()
                if conn is not None:
                    row = conn.execute('SELECT data FROM mimi_collab_handoffs WHERE idempotency_key=?', (idempotency_key,)).fetchone()
                    if row is not None:
                        return json.loads(row[0])
                else:
                    match = next((h for h in self._collab_mem['handoffs'].values() if h['idempotency_key'] == idempotency_key), None)
                    if match is not None:
                        return copy.deepcopy(match)
            return {'status': 'UNKNOWN', 'delivery_id': delivery_id, 'idempotency_key': idempotency_key}

    def get_handoff(self, delivery_id):
        with self.store.lock:
            return self._collab_get_handoff_in_tx(delivery_id)

    def list_handoffs(self, *, session_id=None, group_id=None, task_id=None):
        with self.store.lock:
            out = []
            for rec in self._collab_all_handoffs_in_tx():
                env = rec['envelope']
                if session_id is not None and session_id not in (env.get('source_session_id'), env.get('target_session_id')):
                    continue
                if group_id is not None and group_id not in (env.get('source_group_id'), env.get('target_group_id')):
                    continue
                if task_id is not None and env.get('task_id') != task_id:
                    continue
                out.append(rec)
            return out

    def collab_events(self, *, after_seq=0, limit=100, scope_ref=None, group_id=None, session_id=None, task_id=None):
        if type(after_seq) is not int or after_seq < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ContractError('INVALID_QUERY')
        with self.store.lock:
            conn = self._ensure_collab_tables_in_tx()
            if conn is None:
                rows = [copy.deepcopy(e) for e in self._collab_mem['events'] if e['seq'] > after_seq]
            else:
                db_rows = conn.execute(
                    'SELECT seq, data FROM mimi_collab_events WHERE seq > ? ORDER BY seq ASC',
                    (after_seq,),
                ).fetchall()
                rows = []
                for seq, raw in db_rows:
                    item = json.loads(raw)
                    item['seq'] = seq
                    rows.append(item)
            filtered = []
            for ev in rows:
                if scope_ref is not None and ev.get('scope_ref') != scope_ref:
                    continue
                if group_id is not None and ev.get('group_id') != group_id:
                    continue
                if session_id is not None and ev.get('session_id') != session_id:
                    continue
                if task_id is not None and ev.get('task_id') != task_id:
                    continue
                filtered.append(ev)
                if len(filtered) >= limit:
                    break
            return filtered
