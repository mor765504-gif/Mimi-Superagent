"""Core-owned routine guard. Uses the existing Store connection and writer lock.

Providers and bindings are trusted host configuration, never request fields.
Call record_terminal only from a verified provider terminal event consumer.
No migrations, polling threads, network calls or database opens on import.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo


class RoutineError(Exception):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.status = code, status


def aware(value):
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise RoutineError('INVALID_TIME', 'Timezone-aware time required', 400)
    return dt.astimezone(timezone.utc)


def iso(value):
    return aware(value).isoformat(timespec='microseconds')


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def fingerprint(configuration):
    return hashlib.sha256(encoded(configuration).encode()).hexdigest()


class RoutineService:
    """Host service: call(operation, payload, identity), with exact source bindings.

    binding: provider, job_id, principals, name, owner (UI stable seat id),
    timezone, history_complete, optional profile/session_id, guard_after (20),
    inactivity_seconds (259200). Providers implement read/set_enabled/read_result.
    read() -> {enabled: bool, configuration: dict, ...native projection}.
    configuration must include provider revision when one exists, excluding run stats.
    """
    def __init__(self, store, providers, bindings, clock=None):
        self.store, self.conn, self.providers = store, store.conn, providers
        self.bindings = {(b['provider'], b['job_id']): dict(b) for b in bindings}
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        for b in bindings:
            ZoneInfo(b['timezone'])

    def _now(self):
        return aware(self.clock())

    def _binding(self, payload, identity):
        if not identity.get('authenticated') or not identity.get('principal'):
            raise RoutineError('AUTH_REQUIRED', 'Trusted host identity required', 401)
        key = (payload.get('provider'), payload.get('job_id'))
        b = self.bindings.get(key)
        if not b or identity['principal'] not in b['principals']:
            raise RoutineError('ROUTINE_FORBIDDEN', 'Routine is outside this identity', 403)
        if b.get('profile') and identity.get('profile') != b['profile']:
            raise RoutineError('ROUTINE_FORBIDDEN', 'Routine profile mismatch', 403)
        if b.get('seat_id') and b['seat_id'] not in identity.get('allowed_seats', []):
            raise RoutineError('ROUTINE_FORBIDDEN', 'Routine seat is outside this identity', 403)
        if b.get('session_id') and b['session_id'] not in identity.get('allowed_sessions', []):
            raise RoutineError('ROUTINE_FORBIDDEN', 'Routine session is outside this identity', 403)
        return key, b

    def _load(self, key):
        row = self.conn.execute('SELECT state_json FROM ui26_routines WHERE provider=? AND job_id=?', key).fetchone()
        return json.loads(row[0]) if row else {'version': 0, 'guard': None, 'prompt': None, 'last_viewed_at': None}

    def _save(self, key, state):
        self.conn.execute('INSERT INTO ui26_routines VALUES (?,?,?) ON CONFLICT(provider,job_id) DO UPDATE SET state_json=excluded.state_json', (*key, encoded(state)))
        self.conn.commit()

    def _source(self, key):
        source = self.providers[key[0]].read(key[1])
        if type(source.get('enabled')) is not bool or not isinstance(source.get('configuration'), dict):
            raise RoutineError('INVALID_SOURCE', 'Provider state is unknown', 502)
        return source

    def _runs(self, key):
        rows = self.conn.execute('SELECT run_id,terminal_at,status,result_ref FROM ui26_routine_runs WHERE provider=? AND job_id=? ORDER BY terminal_at DESC,run_id DESC', key).fetchall()
        return [dict(zip(('run_id', 'terminal_at', 'status', 'result_ref'), r)) for r in rows]

    def record_terminal(self, provider, job_id, run_id, status, terminal_at, result_ref=None):
        """Trusted host event ingress; duplicates do not count, failure counts too."""
        key = (provider, job_id)
        if key not in self.bindings or not isinstance(run_id, str) or not run_id or status not in ('succeeded', 'failed', 'cancelled'):
            raise RoutineError('INVALID_TERMINAL', 'Explicit source and terminal run identity required', 400)
        stamp = iso(terminal_at)
        with self.store._lock:
            existing = self.conn.execute('SELECT job_id,status,result_ref FROM ui26_routine_runs WHERE provider=? AND run_id=?', (provider, run_id)).fetchone()
            if existing:
                if tuple(existing) != (job_id, status, result_ref):
                    raise RoutineError('TERMINAL_CONFLICT', 'Run identity already has a different terminal result')
                return False
            self.conn.execute('INSERT INTO ui26_routine_runs VALUES (?,?,?,?,?,?)', (*key, run_id, stamp, status, result_ref))
            self.conn.commit()
            return True

    def _view(self, key, b, state, source):
        runs = self._runs(key)
        count = len(runs) if b.get('history_complete') is True else None
        guard = state['guard']
        now = self._now()
        suppress = bool(guard and (
            guard['mode'] == 'pause' or
            (guard['mode'] == 'snooze' and now < aware(guard['suppress_until'])) or
            (guard['mode'] == 'keep' and count is not None and count < guard['remind_at_count'])))
        last_seen = state['last_viewed_at'] or (runs[-1]['terminal_at'] if runs else None)
        initial_due = bool(count is not None and count >= b.get('guard_after', 20) and
                           last_seen and (now - aware(last_seen)).total_seconds() >= b.get('inactivity_seconds', 3 * 86400))
        # Inactivity triggers the initial offer. An explicit decision instead
        # promises its own boundary; a recent view must not extend that promise.
        policy_due = bool(guard and guard['mode'] in ('snooze', 'keep') and not suppress)
        due = bool(source['enabled'] and count is not None and not suppress and (initial_due or policy_due))
        return {**{k: b.get(k) for k in ('name', 'owner', 'timezone', 'session_id')},
                'id': key[0] + ':' + key[1], 'provider': key[0], 'job_id': key[1],
                'enabled': source['enabled'], 'configuration_revision': fingerprint(source['configuration']),
                'schedule': source.get('schedule'), 'run_count': count, 'observed_run_count': len(runs),
                'counter_scope': 'provider_terminal_run_id', 'coverage': 'complete' if count is not None else 'lower_bound',
                'last_run_at': runs[0]['terminal_at'] if runs else None,
                'last_result_ref': runs[0]['result_ref'] if runs else None,
                'last_viewed_at': state['last_viewed_at'], 'runs': runs, 'guard': guard,
                'version': state['version'], 'should_prompt': due, 'prompt': state['prompt'], 'observed_at': iso(now)}

    def _get(self, key, b, identity):
        state, source = self._load(key), self._source(key)
        view = self._view(key, b, state, source)
        if state['prompt'] and self._now() >= aware(state['prompt']['deadline']):
            reqkey = 'auto:' + state['prompt']['opened_at']
            pending = self.conn.execute('SELECT response_json FROM ui26_routine_requests WHERE principal=? AND request_key=?', (identity['principal'], reqkey)).fetchone()
            if pending and pending[0] is None:
                return self._change('set_guard', key, b, {'provider': key[0], 'job_id': key[1], 'mode': 'pause', 'expected_version': state['version'], 'request_key': reqkey}, identity)
        # Actual reminder consumer. Host poll and browser refresh use the same durable policy.
        if view['should_prompt']:
            if not state['prompt']:
                now = self._now()
                state['prompt'] = {'opened_at': iso(now), 'deadline': iso(now + timedelta(days=1))}
                self._save(key, state)
            elif self._now() >= aware(state['prompt']['deadline']):
                payload = {'provider': key[0], 'job_id': key[1], 'mode': 'pause',
                           'expected_version': state['version'], 'request_key': 'auto:' + state['prompt']['opened_at']}
                return self._change('set_guard', key, b, payload, identity)
        elif state['prompt']:
            state['prompt'] = None
            self._save(key, state)
        return self._view(key, b, state, source)

    def poll(self, identity):
        """Host timer entry; handles expiration even when the browser is closed."""
        return self.call('list', {}, identity)

    def call(self, operation, payload, identity):
        if not isinstance(payload, dict):
            raise RoutineError('INVALID_REQUEST', 'Object payload required', 400)
        with self.store._lock:
            if operation == 'quota_access':
                for key in self.bindings:
                    try:
                        self._binding({'provider': key[0], 'job_id': key[1]}, identity)
                        return {'authorized': True}
                    except RoutineError as exc:
                        if exc.code == 'AUTH_REQUIRED':
                            raise
                raise RoutineError('ROUTINE_FORBIDDEN', 'No monitor projection is bound to this identity', 403)
            if operation == 'list':
                items = []
                if not identity.get('authenticated') or not identity.get('principal'):
                    raise RoutineError('AUTH_REQUIRED', 'Trusted host identity required', 401)
                for key, b in self.bindings.items():
                    if identity.get('principal') not in b['principals']:
                        continue
                    try:
                        self._binding({'provider': key[0], 'job_id': key[1]}, identity)
                    except RoutineError as exc:
                        if exc.code == 'ROUTINE_FORBIDDEN':
                            continue
                        raise
                    items.append(self._get(key, b, identity))
                return {'items': items}
            key, b = self._binding(payload, identity)
            if operation == 'get':
                return self._get(key, b, identity)
            if operation in ('set_guard', 'undo_guard', 'set_enabled'):
                return self._change(operation, key, b, payload, identity)
            if operation == 'result':
                run = next((r for r in self._runs(key) if r['run_id'] == payload.get('run_id')), None)
                if not run or not run['result_ref']:
                    raise RoutineError('RESULT_UNAVAILABLE', 'No recorded result for this run', 404)
                result = self.providers[key[0]].read_result(key[1], run['result_ref'])
                if not isinstance(result, dict) or not isinstance(result.get('text'), str):
                    raise RoutineError('RESULT_UNAVAILABLE', 'Result did not load', 502)
                state = self._load(key)
                token = str(uuid4())
                state.setdefault('pending_views', {})[identity['principal']] = {'token': token, 'run_id': run['run_id']}
                self._save(key, state)
                return {'result': result, 'view_token': token, 'routine': self._view(key, b, state, self._source(key))}
            if operation == 'mark_result_viewed':
                state = self._load(key)
                pending = state.get('pending_views', {}).get(identity['principal'])
                if not pending or pending['token'] != payload.get('view_token') or pending['run_id'] != payload.get('run_id'):
                    raise RoutineError('VIEW_CONFLICT', 'A successfully loaded result is required before marking viewed')
                if not pending.get('viewed_at'):
                    pending['viewed_at'] = iso(self._now())
                    state['last_viewed_at'] = pending['viewed_at']
                    state['prompt'] = None
                self._save(key, state)
                return self._view(key, b, state, self._source(key))
            raise RoutineError('UNKNOWN_OPERATION', 'Unknown routine operation', 400)

    def _change(self, operation, key, b, p, identity):
        reqkey = p.get('request_key')
        if not isinstance(reqkey, str) or not reqkey or type(p.get('expected_version')) is not int:
            raise RoutineError('INVALID_REQUEST', 'request_key and expected_version required', 400)
        principal = identity['principal']
        payload_json = encoded({'operation': operation, 'payload': p})
        saved = self.conn.execute('SELECT payload_json,plan_json,response_json FROM ui26_routine_requests WHERE principal=? AND request_key=?', (principal, reqkey)).fetchone()
        if saved and saved[0] != payload_json:
            raise RoutineError('REQUEST_CONFLICT', 'request_key was already used for a different command')
        state, source = self._load(key), self._source(key)
        if saved and saved[2]:
            # Receipt remains fixed; return a separate current authoritative view.
            return {**json.loads(saved[2]), 'current': self._view(key, b, state, source)}
        if saved:
            plan = json.loads(saved[1])
            if state['version'] != p['expected_version']:
                raise RoutineError('VERSION_CONFLICT', 'A newer routine decision exists')
        else:
            if state['version'] != p['expected_version']:
                raise RoutineError('VERSION_CONFLICT', 'Read the current routine decision before changing it')
            if p.get('configuration_revision') and p['configuration_revision'] != fingerprint(source['configuration']):
                raise RoutineError('CONFIGURATION_CONFLICT', 'Provider configuration changed')
            desired, changed = None, False
            next_state = json.loads(encoded(state))
            if operation == 'undo_guard':
                g = state['guard']
                if not g or p.get('decision_ref') != g['decision_ref']:
                    raise RoutineError('DECISION_CONFLICT', 'Decision is no longer current')
                if g['changed_enabled']:
                    if fingerprint(source['configuration']) != g['after_configuration_revision']:
                        raise RoutineError('CONFIGURATION_CONFLICT', 'Provider changed after this decision; reload before correcting')
                    desired = g['previous_enabled']
                next_state['guard'] = g['previous_guard']
            elif operation == 'set_enabled':
                if type(p.get('enabled')) is not bool:
                    raise RoutineError('INVALID_REQUEST', 'enabled must be boolean', 400)
                desired = p['enabled']
                # A manual switch supersedes the guard's control of enablement.
                next_state['guard'] = None
            else:
                mode = p.get('mode')
                if mode not in ('pause', 'snooze', 'keep'):
                    raise RoutineError('INVALID_GUARD', 'Unknown guard decision', 400)
                count = self._view(key, b, state, source)['run_count']
                if mode == 'keep' and count is None:
                    raise RoutineError('COUNT_UNKNOWN', 'Cannot promise twenty more runs without a complete count')
                now = self._now()
                if mode == 'pause':
                    desired = False
                next_state['guard'] = {'decision_ref': str(uuid4()), 'mode': mode,
                    'decision_at': iso(now), 'suppress_until': iso(now + timedelta(days=30)) if mode == 'snooze' else None,
                    'remind_at_count': count + 20 if mode == 'keep' else None,
                    'previous_enabled': source['enabled'], 'previous_guard': state['guard'],
                    'changed_enabled': desired is not None and desired != source['enabled'],
                    'after_configuration_revision': None}
            changed = desired is not None and desired != source['enabled']
            next_state['version'] += 1
            next_state['prompt'] = None
            plan = {'before_configuration': source['configuration'], 'before_enabled': source['enabled'],
                    'desired': desired, 'changed': changed, 'state': next_state}
            # Journal intention before external effect, so retry/restart cannot lose the prior state.
            self.conn.execute('INSERT INTO ui26_routine_requests VALUES (?,?,?,?,NULL)', (principal, reqkey, payload_json, encoded(plan)))
            self.conn.commit()
        desired = plan['desired']
        if fingerprint(source['configuration']) != fingerprint(plan['before_configuration']):
            # Recover only a mutation whose config is exactly the planned boolean change.
            expected = self.providers[key[0]].configuration_after(plan['before_configuration'], desired)
            if desired is None or fingerprint(source['configuration']) != fingerprint(expected):
                raise RoutineError('CONFIGURATION_CONFLICT', 'Pending command observed a different provider configuration')
        if desired is not None and source['enabled'] != desired:
            self.providers[key[0]].set_enabled(key[1], desired)
            source = self._source(key)
            if source['enabled'] != desired:
                raise RoutineError('READBACK_MISMATCH', 'Provider did not retain requested enablement', 502)
        next_state = plan['state']
        # Result viewing is independent of the guard version. Preserve a successful
        # view recorded while an external command was awaiting recovery.
        next_state['last_viewed_at'] = state['last_viewed_at']
        if 'pending_views' in state:
            next_state['pending_views'] = state['pending_views']
        if operation == 'set_guard':
            next_state['guard']['after_configuration_revision'] = fingerprint(source['configuration'])
        response = self._view(key, b, next_state, source)
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            self.conn.execute('INSERT INTO ui26_routines VALUES (?,?,?) ON CONFLICT(provider,job_id) DO UPDATE SET state_json=excluded.state_json', (*key, encoded(next_state)))
            self.conn.execute('UPDATE ui26_routine_requests SET response_json=? WHERE principal=? AND request_key=?', (encoded(response), principal, reqkey))
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return response

    def usage(self, identity):
        """Read only ledger attempts explicitly associated with this host's bindings.

        No global ledger leakage; billing modes/providers remain separate records.
        """
        if not identity.get('authenticated') or not identity.get('principal'):
            raise RoutineError('AUTH_REQUIRED', 'Trusted host identity required', 401)
        allowed = set()
        for key, b in self.bindings.items():
            try:
                self._binding({'provider': key[0], 'job_id': key[1]}, identity)
            except RoutineError:
                continue
            allowed.update(b.get('usage_attempt_ids', []))
        records = []
        with self.store._lock:
            for attempt_id in sorted(allowed):
                row = self.conn.execute('SELECT attempt_id,provider,billing_mode,started_at,input_tokens,output_tokens,cost_usd,cost_status FROM usage_ledger WHERE attempt_id=?', (attempt_id,)).fetchone()
                if row:
                    records.append(dict(zip(('attempt_id', 'provider', 'billing_mode', 'observed_at', 'input_tokens', 'output_tokens', 'cost', 'cost_status'), row)))
        return {'source': 'core.usage_ledger', 'counter_scope': 'host_bound_attempt_ids',
                'currency': 'USD', 'coverage': 'bound_attempts_only', 'items': records}


def dispatch_host(service, identities, request, *, privileged=False):
    """I0 host-only CoreServiceHost branch: selector -> trusted current identity.

    This function is deliberately not added to public/model tools. The IPC host
    must check privileged before calling it. Identity mapping is host supplied;
    request args never carry an authority principal, profile, session or seat.
    """
    if not privileged:
        raise RoutineError('HOST_CHANNEL_REQUIRED', 'Routine operations require the owner-only Core socket', 403)
    if not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'} or not isinstance(request['args'], dict):
        raise RoutineError('INVALID_REQUEST', 'Invalid routine host request', 400)
    try:
        identity = identities.get(request['selector']) if isinstance(request['selector'], str) else None
        if not identity:
            raise RoutineError('ROUTINE_FORBIDDEN', 'Routine selector is not configured', 403)
        if request['operation'] == 'usage':
            return service.usage(identity)
        return service.call(request['operation'], request['args'], identity)
    except RoutineError as error:
        return {'routine_error': {'status': error.status, 'code': error.code, 'message': str(error)}}
