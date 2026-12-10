"""Five concrete source readers and Core-owned connection bindings.

The host supplies the *existing Core Store*, exact source objects and grants.
No database, account, URL, unit, path or credential is selected by the browser.
No schema is installed here. I0 registers the pending Core SQL fragment.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

SOURCE_IDS = ('wecom', 'zotero', 'bilibili', 'gmail', 'calendar')
STALE_AFTER_S = 300
CONNECTION_STATES = (
    'UNCONFIGURED',
    'AUTH_REQUIRED',
    'AUTHORIZED',
    'EXPIRED',
    'REVOKED',
    'ERROR',
    'DISABLED',
)
OFFICIAL_SHARED_AUTH_PROVIDERS = {
    'google': frozenset({'gmail', 'calendar'}),
}
MANUAL_FALLBACK_URLS = {
    'wecom': 'mimi://settings/connections/wecom',
    'zotero': 'mimi://settings/connections/zotero',
    'bilibili': 'mimi://settings/connections/bilibili',
    'gmail': 'mimi://settings/connections/google',
    'calendar': 'mimi://settings/connections/google',
    'tencent_docs': 'mimi://settings/connections/tencent_docs',
    'tencent_cos': 'mimi://settings/connections/tencent_cos',
    'feishu': 'mimi://settings/connections/feishu',
    'github': 'mimi://settings/connections/github',
    'youtube': 'mimi://settings/connections/youtube',
    'web_search': 'mimi://settings/connections/web_search',
}
REPAIR_HINTS = {
    'wecom': '在宿主核对当前 profile 的机器人凭据与原有 Hermes 网关，然后重试连接。',
    'zotero': '在宿主选择可读的 Zotero 文献库；本入口保持只读，然后回读。',
    'bilibili': '在宿主现有登录入口更新账号授权，并绑定此账号独立的 job 控制器，然后重试。',
    'gmail': '在宿主既有 Google 授权入口核对当前邮箱读取权限，然后重试；网页不接收凭据。',
    'calendar': '在宿主既有 Google 授权入口核对账户、目标日历和权限，然后重试。',
}


class ConnectionError(Exception):
    def __init__(self, code, status=409, details=None):
        self.code, self.status, self.details = code, status, details
        super().__init__(code)


def utcnow():
    return datetime.now(timezone.utc)


def _failure(exc):
    # Exception strings from providers/commands may contain credentials or mail.
    if isinstance(exc, ConnectionError):
        return exc.code
    if isinstance(exc, FileNotFoundError):
        return 'host_resource_missing'
    status = getattr(exc, 'status', None)
    if type(status) is int:
        return 'provider_http_%s' % status
    if isinstance(exc, (TimeoutError, URLError, subprocess.TimeoutExpired)):
        return 'provider_timeout_or_unreachable'
    if isinstance(exc, sqlite3.Error):
        return 'library_unreadable'
    return 'provider_failed_' + type(exc).__name__


class SystemdUnit:
    """One host-dedicated unit, never a shared gateway/timer selected by a user.

    Provision only when this entire unit belongs to this principal/profile/source.
    Outputs are parsed, never returned to the browser or logged.
    """
    def __init__(self, unit, *, user=False, run=subprocess.run):
        if not re.fullmatch(r'[A-Za-z0-9_@.:-]+\.(service|timer)', unit):
            raise ValueError('dedicated_unit_invalid')
        self.unit, self.user, self.run = unit, user, run

    def _call(self, *args):
        result = self.run(['systemctl'] + (['--user'] if self.user else []) + list(args),
                          capture_output=True, text=True, timeout=15, check=False)
        if result.returncode:
            raise ConnectionError('host_unit_command_failed', 503)
        return result.stdout

    def enabled(self):
        fields = dict(line.split('=', 1) for line in self._call(
            'show', self.unit, '--property=LoadState,ActiveState').splitlines() if '=' in line)
        if fields.get('LoadState') != 'loaded':
            raise ConnectionError('host_unit_not_loaded', 503)
        state = fields.get('ActiveState')
        if state not in ('active', 'inactive', 'failed'):
            raise ConnectionError('host_unit_transitioning', 503)
        return state == 'active'

    def activate(self, enabled):
        self._call('start' if enabled else 'stop', self.unit)
        if self.enabled() != enabled:
            raise ConnectionError('host_unit_readback_mismatch', 502)


class Source:
    """Default activation scope is the guarded Core binding, not account revocation."""
    permissions = ('read',)

    def __init__(self, lifecycle=None):
        self.lifecycle = lifecycle

    def activate(self, enabled):
        if self.lifecycle is not None:
            self.lifecycle.activate(enabled)

    def observe(self):
        result = self.probe()
        result['lifecycle_enabled'] = self.lifecycle.enabled() if self.lifecycle else None
        result['activation_scope'] = 'dedicated_host_unit' if self.lifecycle else 'core_binding'
        result['permissions'] = list(result.get('permissions', self.permissions))
        return result


class ZoteroSource(Source):
    """Bind an existing selected library through SQLite mode=ro; never edits Zotero."""
    def __init__(self, path, library_id, *, lifecycle=None):
        super().__init__(lifecycle)
        self.path, self.library_id = Path(path), int(library_id)

    def probe(self):
        if not self.path.is_file():
            raise ConnectionError('zotero_library_missing', 503)
        with sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro', uri=True) as conn:
            library = conn.execute('SELECT libraryID FROM libraries WHERE libraryID=?',
                                   (self.library_id,)).fetchone()
            if not library:
                raise ConnectionError('zotero_library_not_found', 404)
            # A real read proves the selected library is readable, including empty libraries.
            conn.execute('SELECT itemID FROM items WHERE libraryID=? LIMIT 1',
                         (self.library_id,)).fetchall()
        return dict(configured=True, authorized=True, healthy=True,
                    target='library:%s' % self.library_id)


class GmailSource(Source):
    """Uses the existing GoogleApi token refresh/client, read-only profile + metadata."""
    def __init__(self, api, account_ref, *, lifecycle=None):
        super().__init__(lifecycle)
        self.api, self.account_ref = api, account_ref.strip().lower()

    def probe(self):
        from adapters.google_sources.gmail import API, normalize_account
        profile = self.api.fetch(API + '/profile')
        actual = normalize_account(profile.get('emailAddress'))
        if actual != self.account_ref:
            raise ConnectionError('gmail_account_mismatch', 403)
        # Profile alone does not prove mailbox-read permission.
        self.api.fetch(API + '/messages', {'maxResults': 1})
        return dict(configured=True, authorized=True, healthy=True, target=actual)


class CalendarSource(Source):
    def __init__(self, client, account_ref, *, lifecycle=None):
        super().__init__(lifecycle)
        self.client, self.account_ref = client, account_ref.strip().lower()

    def probe(self):
        # Account identity is from the actual authenticated primary calendar.
        primary = self.client._call('GET', '/users/me/calendarList/primary')
        if str(primary.get('id', '')).lower() != self.account_ref:
            raise ConnectionError('calendar_account_mismatch', 403)
        target = self.client.calendar_id
        entry = self.client._call('GET', '/users/me/calendarList/' + quote(target, safe=''))
        if entry.get('id') != target:
            raise ConnectionError('calendar_target_mismatch', 403)
        role = entry.get('accessRole')
        if role not in ('reader', 'writer', 'owner'):
            raise ConnectionError('calendar_read_permission_missing', 403)
        self.client._call('GET', '/calendars/' + quote(target, safe='') + '/events',
                          query={'maxResults': 1})
        permissions = ['read'] + (['calendar.write'] if role in ('writer', 'owner') else [])
        return dict(configured=True, authorized=True, healthy=True,
                    target=self.account_ref + '/' + target, permissions=permissions)


def json_http(method, url, headers=None, body=None, timeout=15):
    try:
        with urlopen(Request(url, data=body, headers=headers or {}, method=method), timeout=timeout) as response:
            return response.status, json.loads(response.read(1024 * 1024))
    except HTTPError as exc:
        raise ConnectionError('provider_http_%s' % exc.code, 502) from None
    except (URLError, OSError):
        raise ConnectionError('provider_unreachable', 503) from None


class BilibiliSource(Source):
    """Host-only cookie reader; accepts CookieStore bridge or existing host secret loader.

    CookieStore is absent in the locked main snapshot. No shadow CookieStore or
    credential writer is created. The host supplies its existing cookie header.
    """
    def __init__(self, cookie_reader, account_id, *, lifecycle=None, http=json_http,
                 installed_operations=None):
        super().__init__(lifecycle)
        self.cookie_reader, self.account_id, self.http = cookie_reader, str(account_id), http
        # Host declares the actual account-bound BiliAPI methods it installed.
        # Capability is separate from the current Core grant, checked per read.
        from types import MappingProxyType
        operations = {} if installed_operations is None else installed_operations
        if (not isinstance(operations, dict) or set(operations) - {'collect', 'follow'}
                or any(not callable(value) for value in operations.values())):
            raise ValueError('bilibili_installed_operations_invalid')
        self.installed_operations = MappingProxyType(dict(operations))

    def probe(self):
        cookie = self.cookie_reader()
        if not isinstance(cookie, str) or not cookie or '\n' in cookie or '\r' in cookie:
            raise ConnectionError('bilibili_credentials_missing', 503)
        status, data = self.http('GET', 'https://api.bilibili.com/x/web-interface/nav',
                                 {'Cookie': cookie, 'User-Agent': 'Mozilla/5.0'})
        if status != 200 or data.get('code') != 0 or not data.get('data', {}).get('isLogin'):
            raise ConnectionError('bilibili_authorization_expired', 403)
        actual = str(data['data'].get('mid', ''))
        if actual != self.account_id:
            raise ConnectionError('bilibili_account_mismatch', 403)
        return dict(configured=True, authorized=True, healthy=True, target=actual,
                    permissions=['read'] + sorted(self.installed_operations), consumer_ready=self.lifecycle is not None,
                    reason=None if self.lifecycle else 'bilibili_job_control_missing')

    def activate(self, enabled):
        if self.lifecycle is None:
            raise ConnectionError('bilibili_job_control_missing', 503)
        super().activate(enabled)


class WecomSource(Source):
    """Bridge the *existing* Hermes WeCom adapter on its existing runtime loop.

    runner._authorization_adapter(Platform.WECOM, profile), is_connected,
    _bot_id and async disconnect are direct existing producer symbols. Native
    connect performs the bot authentication; no corporate-app token API or
    duplicate long connection is substituted. Invoke from Core's host thread,
    never from that runtime loop. The host owns profile/adapter selection.
    """
    def __init__(self, profile, bot_id, adapter, loop):
        super().__init__()
        self.profile, self.bot_id, self.adapter, self.loop = profile, bot_id, adapter, loop

    def _on_loop(self, coroutine):
        try:
            if asyncio.get_running_loop() is self.loop:
                coroutine.close()
                raise ConnectionError('wecom_use_core_host_thread', 503)
        except RuntimeError:
            pass
        if not self.loop.is_running():
            coroutine.close()
            raise ConnectionError('wecom_runtime_unavailable', 503)
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout=15)
        except TimeoutError:
            future.cancel()
            raise ConnectionError('wecom_runtime_timeout', 503) from None

    def _check_adapter(self):
        if getattr(self.adapter, '_bot_id', None) != self.bot_id:
            raise ConnectionError('wecom_bot_binding_mismatch', 403)

    def probe(self):
        async def read():
            self._check_adapter()
            connected = self.adapter.is_connected is True
            return dict(configured=bool(self.bot_id), authorized=connected, healthy=connected,
                        target=self.profile + '/' + self.bot_id, permissions=['receive'],
                        lifecycle_enabled=connected, activation_scope='hermes_profile_bot',
                        reason=None if connected else 'wecom_bot_disconnected')
        return self._on_loop(read())

    def observe(self):
        return self.probe()

    def activate(self, enabled):
        async def change():
            self._check_adapter()
            if enabled and not self.adapter.is_connected:
                await self.adapter.connect()
            elif not enabled and self.adapter.is_connected:
                await self.adapter.disconnect()
            if (self.adapter.is_connected is True) != enabled:
                raise ConnectionError('wecom_adapter_readback_failed', 502)
        self._on_loop(change())


class RemoteWecomSource(Source):
    """Core-side concrete source; kernel-authenticated native gateway IPC only.

    Host constructs BridgeClient with fixed socket/selector/profile/bot_id. The
    browser never supplies these values. Native secrets stay inside Hermes.
    """
    def __init__(self, client):
        super().__init__()
        self.client = client
        self.profile, self.bot_id = client.profile, client.bot_id

    def _call(self, operation):
        from deploy.hermes.ui26_connections_bridge import BridgeError
        try:
            return self.client.call(operation)
        except BridgeError as exc:
            raise ConnectionError(exc.code, exc.status) from None

    def observe(self):
        return self._call('observe')

    def activate(self, enabled):
        result = self._call('connect' if enabled else 'disconnect')
        if result['lifecycle_enabled'] is not enabled:
            raise ConnectionError('wecom_adapter_readback_failed', 502)


class ConnectionService:
    """Called inside Core's trusted service host, never opens a second Core writer.

    grants: {(principal, profile): {source: {'read','connect','disconnect','receive',...}}}.
    sources: {(principal, profile): {source: concrete Source}}. Source scope never
    crosses owner/profile. read_binding is the guarded consumer entry.
    """
    def __init__(self, store, sources, grants, *, clock=utcnow):
        self.store, self.sources, self.grants, self.clock = store, sources, grants, clock

    def _scope(self, identity, source=None, operation='read'):
        if not identity or identity.get('authenticated') is not True:
            raise ConnectionError('authentication_required', 401)
        principal, profile = identity.get('principal'), identity.get('profile')
        if not isinstance(principal, str) or not principal or not isinstance(profile, str) or not profile:
            raise ConnectionError('trusted_identity_missing', 403)
        scope = (principal, profile)
        if source is not None:
            if source not in SOURCE_IDS:
                raise ConnectionError('source_unknown', 404)
            if operation not in self.grants.get(scope, {}).get(source, ()):
                raise ConnectionError('source_permission_denied', 403)
        return scope

    def _binding(self, scope, source):
        row = self.store.conn.execute(
            'SELECT target, enabled, version FROM ui26_source_bindings WHERE principal=? AND profile=? AND source=?',
            (*scope, source)).fetchone()
        return dict(target=row[0], enabled=bool(row[1]), version=row[2]) if row else dict(target=None, enabled=False, version=0)

    def _observe(self, scope, source):
        runtime = self.sources.get(scope, {}).get(source)
        now = self.clock()
        observation = dict(configured=runtime is not None, authorized=False, healthy=False,
                           target=None, permissions=[], lifecycle_enabled=None,
                           observed_at=None, reason='source_configuration_missing')
        if runtime is not None:
            try:
                raw = runtime.observe()
                # Whitelist facts: never serialize a raw provider response.
                for key in ('configured', 'authorized', 'healthy', 'target', 'permissions',
                            'lifecycle_enabled', 'activation_scope', 'consumer_ready', 'reason'):
                    if key in raw:
                        observation[key] = raw[key]
                observation['observed_at'] = raw.get('observed_at', now.isoformat())
                if observation['healthy'] and not raw.get('reason'):
                    observation['reason'] = None
            except Exception as exc:
                observation['reason'] = _failure(exc)
                # Keep last actual observation time after failed recheck.
                previous = self.store.conn.execute(
                    'SELECT observation FROM ui26_source_observations WHERE principal=? AND profile=? AND source=?',
                    (*scope, source)).fetchone()
                if previous:
                    observation['observed_at'] = json.loads(previous[0]).get('observed_at')
        try:
            when = datetime.fromisoformat(observation['observed_at'].replace('Z', '+00:00'))
            age = (now - when).total_seconds()
            if when.tzinfo is None or age < 0:
                raise ValueError('invalid_time')
        except (AttributeError, TypeError, ValueError):
            age = None
        observation['freshness_s'] = age
        observation['checked_at'] = now.isoformat()
        observation['last_verified'] = observation['observed_at']
        observation['fresh'] = age is not None and age <= STALE_AFTER_S
        observation['healthy'] = observation['healthy'] is True and observation['fresh']
        if not observation['fresh'] and not observation['reason']:
            observation['reason'] = 'observation_stale_or_missing'
        return observation

    def _status(self, scope, source, observation=None):
        binding = self._binding(scope, source)
        obs = observation or self._observe(scope, source)
        matches = binding['target'] is not None and binding['target'] == obs['target']
        ready = (binding['enabled'] and matches and obs['authorized'] is True and obs['healthy'] is True
                 and obs.get('lifecycle_enabled') is not False and obs.get('consumer_ready') is not False)
        actions = [op for op in ('connect', 'disconnect') if op in self.grants.get(scope, {}).get(source, ())]
        result = dict(obs, source=source, **binding, binding_target=binding['target'],
                      observed_target=obs['target'], bound=matches, full_ready=bool(ready),
                      executable=bool(ready), actions=actions, color='green' if obs['healthy'] else 'yellow',
                      activation_scope=obs.get('activation_scope', 'core_binding'))
        previous = self.store.conn.execute(
            'SELECT observation FROM ui26_source_observations WHERE principal=? AND profile=? AND source=?',
            (*scope, source)).fetchone()
        result['last_action_error'] = (obs.get('last_action_error') if 'last_action_error' in obs
            else json.loads(previous[0]).get('last_action_error') if previous else None)
        if binding['target'] and not matches:
            result['reason'] = obs['reason'] or 'binding_target_changed'
        if not binding['enabled'] and not result['reason']:
            result['reason'] = 'binding_disabled'
        if obs.get('lifecycle_enabled') is False and not result['reason']:
            result['reason'] = 'host_consumer_inactive'
        result['next_action'] = REPAIR_HINTS[source] if not ready else None
        return result

    def list(self, identity):
        scope = self._scope(identity)
        with self.store._lock:
            statuses = []
            for source in SOURCE_IDS:
                try:
                    self._scope(identity, source)
                    statuses.append(self._status(scope, source))
                except ConnectionError as exc:
                    if exc.code != 'source_permission_denied':
                        raise
                    statuses.append(dict(source=source, configured=None, healthy=None, enabled=None,
                        full_ready=False, executable=False, version=None, actions=[],
                        reason=exc.code, permissions=[], last_verified=None, freshness_s=None))
        return dict(sources=statuses, identity=dict(principal=scope[0], profile=scope[1],
                    allowed_sessions=list(identity.get('allowed_sessions') or []),
                    allowed_seats=list(identity.get('allowed_seats') or [])))

    def capability_preferences(self, identity):
        from assisthub_core.preferences import PreferencesService
        principal, profile = self._scope(identity)
        return {'disabled_provider_ids': PreferencesService(self.store, self.clock)
                .capability_queue_disabled(principal, profile)}

    def update_capability_preference(self, identity, payload):
        from assisthub_core.preferences import PreferencesService
        from deploy.mimi_cli.capabilities import DEFAULT_CAPABILITY_CATALOG
        principal, profile = self._scope(identity)
        if (not isinstance(payload, dict) or set(payload) != {'provider_id', 'enabled'}
                or not isinstance(payload['provider_id'], str) or type(payload['enabled']) is not bool):
            raise ConnectionError('invalid_capability_preference', 400)
        provider_id = payload['provider_id']
        if not any(row['id'] == provider_id and row['enabled'] for row in DEFAULT_CAPABILITY_CATALOG):
            raise ConnectionError('unknown_capability_preference_provider', 404)
        return PreferencesService(self.store, self.clock).set_capability_queue_enabled(
            principal, profile, provider_id, payload['enabled'])

    def action(self, identity, payload):
        from contextlib import nullcontext
        fence=getattr(self.store,'notification_fence',None)
        with fence.mutation() if fence is not None else nullcontext():
            return self._action(identity,payload)

    def _action(self, identity, payload):
        if not isinstance(payload, dict) or set(payload) != {'source', 'operation', 'request_key', 'expected_version'}:
            raise ConnectionError('action_fields_invalid', 400)
        source, operation = payload['source'], payload['operation']
        if operation not in ('connect', 'disconnect'):
            raise ConnectionError('operation_unknown', 400)
        scope = self._scope(identity, source, operation)
        self._scope(identity, source, 'read')
        key, version = payload['request_key'], payload['expected_version']
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', key):
            raise ConnectionError('request_key_invalid', 400)
        if type(version) is not int or version < 0:
            raise ConnectionError('expected_version_invalid', 400)
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self.store._lock:
            conn = self.store.conn
            previous = conn.execute('SELECT fingerprint,state,receipt FROM ui26_source_requests '
                'WHERE principal=? AND profile=? AND request_key=?', (*scope, key)).fetchone()
            if previous:
                if previous[0] != fingerprint:
                    raise ConnectionError('request_key_conflict', 409)
                if previous[1] == 'pending':
                    raise ConnectionError('action_outcome_unknown_refresh_before_retry', 409)
                return dict(json.loads(previous[2]), replayed=True,
                            current=self._status(scope, source))
            if self._binding(scope, source)['version'] != version:
                raise ConnectionError('source_version_conflict', 409)
            # Durable reservation BEFORE an external start/stop; a crash is not retried.
            conn.execute('BEGIN IMMEDIATE')
            try:
                conn.execute('INSERT INTO ui26_source_requests VALUES(?,?,?,?,?,NULL)',
                             (*scope, key, fingerprint, 'pending'))
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise
            runtime = self.sources.get(scope, {}).get(source)
            succeeded, reason, target = False, None, None
            try:
                if runtime is None:
                    raise ConnectionError('source_configuration_missing', 503)
                if operation == 'connect':
                    before = self._observe(scope, source)
                    # Native WeCom authentication happens during adapter.connect.
                    if ((before['authorized'] is not True and not isinstance(runtime, (WecomSource, RemoteWecomSource)))
                            or not before['target']):
                        raise ConnectionError(before['reason'] or 'source_authorization_missing', 403)
                    target = before['target']
                runtime.activate(operation == 'connect')
                after = self._observe(scope, source)
                if operation == 'connect':
                    if (after['authorized'] is not True or after['healthy'] is not True
                            or after['target'] != target or after.get('lifecycle_enabled') is False):
                        raise ConnectionError(after['reason'] or 'connection_readback_failed', 502)
                elif after.get('lifecycle_enabled') is True:
                    raise ConnectionError('disconnect_readback_failed', 502)
                succeeded = True
            except Exception as exc:
                reason = _failure(exc)
                after = self._observe(scope, source)
            after['last_action_error'] = reason
            conn.execute('BEGIN IMMEDIATE')
            try:
                if succeeded:
                    old = self._binding(scope, source)
                    conn.execute('INSERT INTO ui26_source_bindings VALUES(?,?,?,?,?,?) '
                        'ON CONFLICT(principal,profile,source) DO UPDATE SET '
                        'target=excluded.target,enabled=excluded.enabled,version=excluded.version',
                        (*scope, source, target if operation == 'connect' else old['target'],
                         int(operation == 'connect'), version + 1))
                conn.execute('INSERT INTO ui26_source_observations VALUES(?,?,?,?) '
                    'ON CONFLICT(principal,profile,source) DO UPDATE SET observation=excluded.observation',
                    (*scope, source, json.dumps(after)))
                status = self._status(scope, source, after)
                receipt = dict(status='PASS' if succeeded else 'FAIL', source=source,
                    operation=operation, request_key=key, reason=reason, current=status,
                    effect_scope=status['activation_scope'], third_party_authorization_revoked=False,
                    replayed=False)
                conn.execute('UPDATE ui26_source_requests SET state=?,receipt=? '
                    'WHERE principal=? AND profile=? AND request_key=?',
                    ('done', json.dumps(receipt), *scope, key))
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise
            return receipt

    def read_binding(self, identity, source, *, permission='read', session_id=None):
        """Consumer gate: resolves host object only after current authorization/readback.

        The requested permission needs both a current host grant and an observed
        provider capability; neither grants the other.
        Existing autonomous readers must be wired here by their owner; this gate
        makes no claim to have revoked access in any other consumer or channel.
        """
        scope = self._scope(identity, source, operation=permission)
        if session_id is not None and session_id not in (identity.get('allowed_sessions') or []):
            raise ConnectionError('session_permission_denied', 403)
        with self.store._lock:
            status = self._status(scope, source)
            if not status['full_ready'] or permission not in status['permissions']:
                raise ConnectionError(status['reason'] or 'source_not_executable', 403)
            return self.sources[scope][source], status


def _epoch_from_iso(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None


def observed_connection_state(status):
    reason = str(status.get('reason') or '')
    if reason == 'source_permission_denied':
        return 'AUTH_REQUIRED'
    if status.get('full_ready') is True:
        return 'AUTHORIZED'
    if 'revoked' in reason:
        return 'REVOKED'
    if 'expired' in reason:
        return 'EXPIRED'
    if reason == 'binding_disabled' or (
        status.get('enabled') is False
        and status.get('configured') is True
        and status.get('authorized') is True
    ):
        return 'DISABLED'
    if status.get('configured') is not True:
        return 'UNCONFIGURED'
    if status.get('authorized') is not True:
        return 'AUTH_REQUIRED'
    return 'ERROR'


def get_connection_status(
    provider_id,
    *,
    service=None,
    identity=None,
    registry=None,
    disabled=False,
    shared_auth_provider=None,
    manual_fallback_url=None,
):
    """Return SEAM-04 shared auth state query for a provider.

    Shared auth is merged ONLY when the upstream provider officially supports
    shared auth scopes (OFFICIAL_SHARED_AUTH_PROVIDERS), while preserving
    separate per-consumer receipts and manual fallback paths.
    """
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError('provider_id_invalid')
    fallback = manual_fallback_url if manual_fallback_url is not None else MANUAL_FALLBACK_URLS.get(provider_id)
    records = registry if isinstance(registry, dict) else {}
    own = records.get(provider_id) if isinstance(records.get(provider_id), dict) else {}
    receipt_ref = own.get('receipt_ref')
    last_verified_at = _epoch_from_iso(own.get('last_verified_at'))

    if disabled:
        return {
            'provider_id': provider_id,
            'state': 'DISABLED',
            'receipt_ref': receipt_ref,
            'manual_fallback_url': fallback,
            'last_verified_at': last_verified_at,
        }

    if service is not None and identity is not None and provider_id in SOURCE_IDS:
        try:
            scope = service._scope(identity, provider_id, 'read')
            with service.store._lock:
                status = service._status(scope, provider_id)
            ts = _epoch_from_iso(status.get('last_verified'))
            return {
                'provider_id': provider_id,
                'state': observed_connection_state(status),
                'receipt_ref': receipt_ref or status.get('binding_target'),
                'manual_fallback_url': fallback,
                'last_verified_at': ts if ts is not None else last_verified_at,
            }
        except ConnectionError as exc:
            err_state = 'AUTH_REQUIRED' if exc.status in (401, 403) else 'ERROR'
            return {
                'provider_id': provider_id,
                'state': err_state,
                'receipt_ref': receipt_ref,
                'manual_fallback_url': fallback,
                'last_verified_at': last_verified_at,
            }

    state = own.get('state') if own.get('state') in CONNECTION_STATES else 'UNCONFIGURED'
    # Official-only shared auth merge when consumer is not directly authorized/revoked.
    if (
        state in ('UNCONFIGURED', 'AUTH_REQUIRED')
        and isinstance(shared_auth_provider, str)
        and provider_id in OFFICIAL_SHARED_AUTH_PROVIDERS.get(shared_auth_provider, ())
    ):
        upstream = records.get(shared_auth_provider)
        if isinstance(upstream, dict) and upstream.get('official_shared_auth') is True:
            upstream_state = upstream.get('state')
            if upstream_state in ('AUTHORIZED', 'EXPIRED', 'REVOKED'):
                state = upstream_state
                if receipt_ref is None and isinstance(upstream.get('receipt_ref'), str):
                    receipt_ref = f"{provider_id}:{upstream['receipt_ref']}"
                if last_verified_at is None:
                    last_verified_at = _epoch_from_iso(upstream.get('last_verified_at'))

    return {
        'provider_id': provider_id,
        'state': state,
        'receipt_ref': receipt_ref,
        'manual_fallback_url': fallback,
        'last_verified_at': last_verified_at,
    }


def merge_provider_auth(
    registry,
    *,
    source_provider,
    target_provider,
    shared_provider,
    official_support=False,
    consumer_receipt_ref=None,
):
    """Merge auth across providers ONLY when officially supported, keeping separate receipts."""
    if not isinstance(registry, dict):
        raise ValueError('auth_registry_invalid')
    allowed = OFFICIAL_SHARED_AUTH_PROVIDERS.get(shared_provider, ())
    if not official_support or source_provider not in allowed or target_provider not in allowed:
        raise ValueError('shared_auth_not_officially_supported')
    source_rec = registry.get(source_provider)
    if not isinstance(source_rec, dict) or source_rec.get('state') != 'AUTHORIZED':
        raise ValueError('source_provider_not_authorized')
    source_receipt = source_rec.get('receipt_ref')
    target_receipt = consumer_receipt_ref or f"{target_provider}:{source_receipt or 'shared'}"
    if source_receipt is not None and target_receipt == source_receipt:
        target_receipt = f"{target_provider}:{source_receipt}"
    now_ts = utcnow().timestamp()
    registry[shared_provider] = {
        'state': 'AUTHORIZED',
        'official_shared_auth': True,
        'receipt_ref': source_receipt,
        'last_verified_at': source_rec.get('last_verified_at', now_ts),
    }
    registry[target_provider] = {
        'state': 'AUTHORIZED',
        'shared_auth_provider': shared_provider,
        'receipt_ref': target_receipt,
        'manual_fallback_url': MANUAL_FALLBACK_URLS.get(target_provider),
        'last_verified_at': source_rec.get('last_verified_at', now_ts),
    }
    return registry[target_provider]


def revoke_provider_auth(registry, provider_id, *, shared_provider=None, revoke_shared=False):
    """Mark provider (and optionally officially shared consumers) REVOKED while keeping receipts."""
    if not isinstance(registry, dict):
        raise ValueError('auth_registry_invalid')
    targets = [provider_id]
    if revoke_shared and isinstance(shared_provider, str) and shared_provider in OFFICIAL_SHARED_AUTH_PROVIDERS:
        if shared_provider in registry and isinstance(registry[shared_provider], dict):
            registry[shared_provider] = dict(registry[shared_provider], state='REVOKED')
        for member in OFFICIAL_SHARED_AUTH_PROVIDERS[shared_provider]:
            if member not in targets and isinstance(registry.get(member), dict):
                targets.append(member)
    for target in targets:
        existing = registry.get(target) if isinstance(registry.get(target), dict) else {}
        registry[target] = dict(
            existing,
            state='REVOKED',
            manual_fallback_url=existing.get('manual_fallback_url') or MANUAL_FALLBACK_URLS.get(target),
        )
    return registry[provider_id]
