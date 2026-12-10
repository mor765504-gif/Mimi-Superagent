"""Preferences and consumer receipts on the existing Core single writer.

Construct PreferencesService(core_store) in the trusted host after I0 registers
ui26_schema_preferences.sql. No alternate database, writer, or migration runner.
Profile/timezone and principal are host facts, never browser update fields.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import hashlib
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_CAPABILITY_QUEUE_KEY = '_capability_queue_paused_by_profile'

DEFAULTS = {
    'off_peak_browsing_enabled': True,
    'auto_collect_follow_enabled': True,
    'proactive_suggestions_enabled': False,
}


class PreferenceError(ValueError):
    def __init__(self, code, message, status=400, details=None):
        super().__init__(message)
        self.code, self.status, self.details = code, status, details


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def local_time(profile, now):
    name = profile.get('timezone') if isinstance(profile, dict) else None
    if not isinstance(name, str) or not name:
        raise PreferenceError('TIMEZONE_REQUIRED', 'Trusted profile timezone is required', 503)
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise PreferenceError('TIMEZONE_INVALID', 'Trusted profile timezone is invalid', 503) from exc
    if now.tzinfo is None or now.utcoffset() is None:
        raise PreferenceError('CLOCK_INVALID', 'Clock must be timezone aware', 503)
    return now.astimezone(zone)


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise PreferenceError('INVALID_INPUT', name + ' is required (max 1024 characters)')
    return value


def _identity(principal):
    return _text(principal, 'trusted principal')


class PreferencesService:
    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @contextmanager
    def _transaction(self):
        with self.store._lock:
            conn = self.store.conn
            conn.execute('BEGIN IMMEDIATE')
            try:
                yield conn
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise

    def _stored(self, conn, principal):
        _identity(principal)
        row = conn.execute('SELECT value_json,version FROM ui26_preferences WHERE principal=?',
                           (principal,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else ({}, 0)

    def _write(self, conn, principal, values, version, now):
        conn.execute('INSERT INTO ui26_preferences VALUES(?,?,?,?) ON CONFLICT(principal) DO UPDATE '
                     'SET value_json=excluded.value_json,version=excluded.version,updated_at=excluded.updated_at',
                     (principal, _json(values), version, now.isoformat()))

    def _read(self, conn, principal, profile, now):
        local = local_time(profile, now)
        values, version = self._stored(conn, principal)
        consumers = {r[0]: {'version': r[1], 'reason': r[2], 'observed_at': r[3]}
                     for r in conn.execute('SELECT consumer,version,reason,observed_at FROM '
                                           'ui26_preference_consumers WHERE principal=?', (principal,))}
        # A catalog-only record must not bump the habit revision seen by existing consumers.
        return {'values': {key: values.get(key, default) for key, default in DEFAULTS.items()},
                'version': version if any(key in values for key in DEFAULTS) else 0,
                'timezone': local.tzinfo.key,
                'consumers': consumers}

    def get(self, principal, profile):
        with self._transaction() as conn:
            return self._read(conn, principal, profile, self.clock())

    def save(self, principal, profile, changes, *, expected_version, request_key):
        _text(request_key, 'request_key')
        if type(expected_version) is not int or expected_version < 0:
            raise PreferenceError('INVALID_INPUT', 'expected_version must be a nonnegative integer')
        if not isinstance(changes, dict) or not changes or set(changes) - DEFAULTS.keys():
            raise PreferenceError('INVALID_INPUT', 'Only the three habit fields can be updated')
        if any(type(value) is not bool for value in changes.values()):
            raise PreferenceError('INVALID_INPUT', 'Habit values must be booleans')
        payload = _json({'changes': changes, 'expected_version': expected_version})
        now = self.clock()
        with self._transaction() as conn:
            current = self._read(conn, principal, profile, now)
            previous = conn.execute('SELECT payload_json,saved_version FROM ui26_preference_requests '
                                    'WHERE principal=? AND request_key=?', (principal, request_key)).fetchone()
            if previous:
                if previous[0] != payload:
                    raise PreferenceError('REQUEST_KEY_CONFLICT', 'request_key was used for another update', 409)
                return {'applied': False, 'reason': 'replayed', 'saved_version': previous[1],
                        'preferences': current}
            if current['version'] != expected_version:
                raise PreferenceError('VERSION_CONFLICT', 'Preferences changed; reload before saving', 409, current)
            values = {**current['values'], **changes}
            version = current['version'] + (values != current['values'])
            # A no-op at version zero also persists explicit defaults.
            version = max(1, version)
            stored, _ = self._stored(conn, principal)
            self._write(conn, principal, {**stored, **values}, version, now)
            conn.execute('INSERT INTO ui26_preference_requests VALUES(?,?,?,?)',
                         (principal, request_key, payload, version))
            return {'applied': values != current['values'] or current['version'] == 0,
                    'reason': None, 'saved_version': version,
                    'preferences': self._read(conn, principal, profile, now)}

    def capability_queue_disabled(self, principal, profile):
        """Return presentation preferences only; no runtime authorization."""
        _text(profile, 'trusted profile')
        with self._transaction() as conn:
            values, _ = self._stored(conn, principal)
            return list(values.get(_CAPABILITY_QUEUE_KEY, {}).get(profile, ()))

    def set_capability_queue_enabled(self, principal, profile, provider_id, enabled):
        """Store an explicit opt-out scoped to this profile; restore the default otherwise."""
        _text(profile, 'trusted profile')
        _text(provider_id, 'provider_id')
        if type(enabled) is not bool:
            raise PreferenceError('INVALID_INPUT', 'enabled must be a boolean')
        with self._transaction() as conn:
            values, habit_version = self._stored(conn, principal)
            by_profile = values.get(_CAPABILITY_QUEUE_KEY, {})
            previous = set(by_profile.get(profile, ()))
            paused = previous - {provider_id} if enabled else previous | {provider_id}
            if paused != previous:
                if paused:
                    by_profile[profile] = sorted(paused)
                else:
                    by_profile.pop(profile, None)
                if by_profile:
                    values[_CAPABILITY_QUEUE_KEY] = by_profile
                else:
                    values.pop(_CAPABILITY_QUEUE_KEY, None)
                self._write(conn, principal, values, max(1, habit_version), self.clock())
            return {'provider_id': provider_id, 'enabled': provider_id not in paused}

    def _observe(self, conn, principal, consumer, version, reason, now):
        conn.execute('INSERT INTO ui26_preference_consumers VALUES(?,?,?,?,?) '
                     'ON CONFLICT(principal,consumer) DO UPDATE SET version=excluded.version,'
                     'reason=excluded.reason,observed_at=excluded.observed_at',
                     (principal, consumer, version, reason, now.isoformat()))

    def browse_decision(self, principal, profile):
        now = self.clock()
        with self._transaction() as conn:
            current = self._read(conn, principal, profile, now)
            hour = local_time(profile, now).hour
            allowed = current['values']['off_peak_browsing_enabled'] and (hour < 9 or 12 <= hour < 14 or hour >= 18)
            reason = 'allowed' if allowed else ('disabled' if not current['values']['off_peak_browsing_enabled'] else 'outside_window')
            self._observe(conn, principal, 'bili_browse', current['version'], reason, now)
            return {'allowed': allowed, 'reason': reason, 'version': current['version']}

    def begin_effect(self, principal, profile, consumer, request_key, payload):
        """Reserve before an external effect; unknown results never auto-retry.

        payload for collect/follow includes stable source identity, numeric score
        and trusted source rule threshold. U24 up/down is deliberately not mapped.
        Proposals consume at most two pending/succeeded/unknown slots per local day.
        """
        if consumer not in ('bili_collect', 'bili_follow', 'proactive', 'mimi_rating'):
            raise PreferenceError('INVALID_INPUT', 'Unknown preference consumer')
        _text(request_key, 'request_key')
        if not isinstance(payload, dict):
            raise PreferenceError('INVALID_INPUT', 'Effect payload must be an object')
        if consumer == 'mimi_rating':
            fields = {'source_event_id', 'content_id', 'owner', 'profile_id',
                      'content_hash', 'interests_hash', 'profile_hash'}
            if set(payload) != fields or any(not isinstance(v, str) or not v.strip() for v in payload.values()):
                raise PreferenceError('INVALID_INPUT', 'Bound native rating source required')
            if (payload['owner'] != principal or payload['profile_hash'] != hashlib.sha256(
                    json.dumps(profile, sort_keys=True, ensure_ascii=False, allow_nan=False,
                               separators=(',', ':')).encode()).hexdigest()
                    or request_key != payload['source_event_id'] + ':' + payload['content_id']):
                raise PreferenceError('INVALID_INPUT', 'Rating reservation scope/key mismatch')
        if consumer in ('bili_collect', 'bili_follow'):
            for key in ('score', 'threshold'):
                if type(payload.get(key)) not in (int, float) or not math.isfinite(payload[key]):
                    raise PreferenceError('RATING_REQUIRED', 'Finite numeric score and trusted threshold required')
        encoded = _json(payload)
        now = self.clock()
        with self._transaction() as conn:
            current = self._read(conn, principal, profile, now)
            version = current['version']
            previous = conn.execute('SELECT payload_json,status,receipt_json,version FROM ui26_preference_effects '
                                    'WHERE principal=? AND consumer=? AND request_key=?',
                                    (principal, consumer, request_key)).fetchone()
            if previous:
                if previous[0] != encoded:
                    raise PreferenceError('REQUEST_KEY_CONFLICT', 'Effect identity changed', 409)
                self._observe(conn, principal, consumer, version, 'duplicate', now)
                return {'allowed': False, 'reason': 'duplicate', 'version': version,
                        'effect_version': previous[3], 'status': previous[1],
                        'receipt': json.loads(previous[2]) if previous[2] else None}
            flag = 'proactive_suggestions_enabled' if consumer == 'proactive' else 'auto_collect_follow_enabled'
            reason = 'allowed'
            day = local_time(profile, now).date().isoformat()
            if consumer != 'mimi_rating' and not current['values'][flag]:
                reason = 'disabled'
            elif consumer == 'proactive':
                used = conn.execute("SELECT COUNT(*) FROM ui26_preference_effects WHERE principal=? AND "
                                    "consumer='proactive' AND local_day=? AND status != 'failed'", (principal, day)).fetchone()[0]
                if used >= 2:
                    reason = 'daily_limit'
            elif consumer in ('bili_collect', 'bili_follow') and payload['score'] < payload['threshold']:
                reason = 'below_threshold'
            self._observe(conn, principal, consumer, version, reason, now)
            if reason != 'allowed':
                return {'allowed': False, 'reason': reason, 'version': version}
            conn.execute('INSERT INTO ui26_preference_effects VALUES(?,?,?,?,?,?,?,NULL)',
                         (principal, consumer, request_key, encoded, day, version, 'pending'))
            return {'allowed': True, 'reason': reason, 'version': version, 'local_day': day}

    def finish_effect(self, principal, consumer, request_key, status, receipt):
        _identity(principal)
        if status not in ('succeeded', 'failed', 'unknown'):
            raise PreferenceError('INVALID_INPUT', 'Invalid external effect status')
        with self._transaction() as conn:
            changed = conn.execute("UPDATE ui26_preference_effects SET status=?,receipt_json=? WHERE "
                                   "principal=? AND consumer=? AND request_key=? AND status='pending'",
                                   (status, _json(receipt), principal, consumer, request_key)).rowcount
            if not changed:
                raise PreferenceError('EFFECT_NOT_PENDING', 'Effect is absent or already finalized', 409)


class CorePreferencesHost:
    """Exact host-only IPC implementation for I0 registration (not yet registered).

    bindings maps opaque selectors to trusted {principal, profile} facts. Wire
    callers select a binding, and can never supply either fact in operation args.
    """
    FIELDS = {
        'get': set(),
        'save': {'changes', 'expected_version', 'request_key'},
        'browse_decision': set(),
        'begin_effect': {'consumer', 'request_key', 'payload'},
        'finish_effect': {'consumer', 'request_key', 'status', 'receipt'},
    }

    def __init__(self, store, bindings, clock=None):
        self.service = PreferencesService(store, clock)
        self.bindings = bindings

    def call(self, request, *, privileged=False):
        try:
            if privileged is not True:
                raise PreferenceError('HOST_CHANNEL_REQUIRED', 'Preferences require the owner-only Core socket', 403)
            if not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}:
                raise PreferenceError('INVALID_INPUT', 'Expected selector, operation and args')
            operation, args = request['operation'], request['args']
            if not isinstance(operation, str) or operation not in self.FIELDS or not isinstance(args, dict) or set(args) != self.FIELDS[operation]:
                raise PreferenceError('INVALID_INPUT', 'Unknown operation or invalid arguments')
            selector = request['selector']
            if not isinstance(selector, str) or selector not in self.bindings:
                raise PreferenceError('PREFERENCE_SCOPE_UNAVAILABLE', 'No trusted preferences binding', 403)
            identity = self.bindings[selector]
            principal, profile = identity['principal'], identity['profile']
            method = getattr(self.service, operation)
            if operation == 'finish_effect':
                return method(principal, **args)
            return method(principal, profile, **args)
        except PreferenceError as exc:
            return {'preference_error': {'code': exc.code, 'status': exc.status,
                                         'message': str(exc), 'details': exc.details}}


class PreferencesClient:
    """Concrete existing CoreClient transport for lab and scheduler consumers.

    selector_by_principal is installed by the trusted host. No browser field or
    model argument selects a Core identity. The new op requires I0 registration.
    """
    def __init__(self, core_client, selector_by_principal):
        self.client, self.selectors = core_client, selector_by_principal

    def _call(self, principal, operation, args):
        selector = self.selectors.get(principal)
        if not selector:
            raise PreferenceError('PREFERENCE_SCOPE_UNAVAILABLE', 'No host preferences binding', 403)
        result = self.client.call('ui26_preferences', {'selector': selector, 'operation': operation, 'args': args})
        if isinstance(result, dict) and 'preference_error' in result:
            error = result['preference_error']
            raise PreferenceError(error['code'], error['message'], error['status'], error.get('details'))
        return result

    def get(self, principal, profile):
        return self._call(principal, 'get', {})

    def save(self, principal, profile, changes, *, expected_version, request_key):
        return self._call(principal, 'save', {'changes': changes, 'expected_version': expected_version, 'request_key': request_key})

    def browse_decision(self, principal, profile):
        return self._call(principal, 'browse_decision', {})

    def begin_effect(self, principal, profile, consumer, request_key, payload):
        return self._call(principal, 'begin_effect', {'consumer': consumer, 'request_key': request_key, 'payload': payload})

    def finish_effect(self, principal, consumer, request_key, status, receipt):
        return self._call(principal, 'finish_effect', {'consumer': consumer, 'request_key': request_key,
                                                   'status': status, 'receipt': receipt})
