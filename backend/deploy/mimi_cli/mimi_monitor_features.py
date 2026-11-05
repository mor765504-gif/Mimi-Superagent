"""Explicit, scope-bound adapters for the existing routine and workshop ports.

Host composition owns installation and cleanup. Nothing starts a service or writes
remote state. Native capacity is configuration, claims are host-wide observations,
and neither is provider quota.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import shutil
import subprocess
import threading

from assisthub_core.ui26_routines import RoutineError
from engineering.parallel_control.ui26_workshop_deliver import GithubMonitor
from server.shared.transport import ApiError
from server.shared.workshop_control import WorkshopError


def _now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class MonitorConfig:
    scope: tuple[str, str]
    repo: str
    pull: int

    @classmethod
    def from_mapping(cls, value):
        if (not isinstance(value, dict) or set(value) != {'version', 'scope', 'repo', 'pull'}
            or type(value['version']) is not int or value['version'] != 1
            or not isinstance(value['scope'], list)):
            raise ValueError('monitor_config_invalid')
        return cls(tuple(value['scope']), value['repo'], value['pull'])

    def __post_init__(self):
        if (not isinstance(self.scope, tuple) or len(self.scope) != 2 or
            any(not isinstance(x, str) or not x for x in self.scope) or
            not isinstance(self.repo, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', self.repo) or
            any(x in ('.', '..') for x in self.repo.split('/')) or
            type(self.pull) is not int or self.pull < 1):
            raise ValueError('explicit_monitor_scope_repo_and_pr_required')


class ScopedRoutine:
    def __init__(self, routine, authorize):
        self._routine, self._authorize = routine, authorize

    def __getattr__(self, name):
        return getattr(self._routine, name)

    def call(self, operation, payload, identity):
        if operation == 'quota_access':
            self._authorize(identity)
        return self._routine.call(operation, payload, identity)

    def usage(self, identity):
        self._authorize(identity)
        return self._routine.usage(identity)


class LocalMonitor:
    def __init__(self, native_gateway):
        self.gateway = native_gateway

    def status(self):
        # Match native scheduler's held calculation: non-quiet attempts, including
        # unobserved/reserved attempts. This is aggregate host data, not scoped
        # task detail or a guarantee that a new task can be admitted.
        store = self.gateway.runtime.store
        with store.lock:
            version = store.version
            attempts = store.all('attempts')
            held = {}
            for attempt in attempts:
                if attempt.get('quiet') is not False:
                    continue
                for name, units in attempt.get('claims', {}).items():
                    if not isinstance(name, str) or type(units) is not int or units < 0:
                        raise ApiError(503, 'MONITOR_SOURCE_INVALID', 'Native claims invalid')
                    held[name] = held.get(name, 0) + units
            count = sum(a.get('quiet') is False for a in attempts)
            # Invalid/unknown quiet must not be silently counted as idle.
            uncertain = sum(type(a.get('quiet')) is not bool for a in attempts)
        config = self.gateway.policy.config.get('resource_capacities')
        capacities = (dict(config) if isinstance(config, dict) and config and
            all(isinstance(k, str) and type(v) is int and v > 0 for k, v in config.items()) else None)
        stamp = _now()
        return {'sources': {
            'quotas': {'status': 'unknown', 'source': 'provider_quota_unavailable', 'observed_at': stamp,
                'items': [{'label': 'Provider quota', 'status': 'unknown', 'remaining_pct': None,
                           'source': 'provider_quota_unavailable', 'observed_at': stamp}]},
            'execution': {'source': 'native_orchestration_store', 'observed_at': stamp,
                'counts': {'non_quiet_attempts': count, 'unknown_quiet_attempts': uncertain,
                           'held_claims': held, 'configured_resource_capacities': capacities},
                'counter_scope': 'host_wide_all_scopes', 'store_version': version,
                'capacity_source': 'gateway_policy_config', 'lower_bound': uncertain > 0,
                'note': 'Configured capacity and held claims are not provider quota or guaranteed admission.'}}}


class _Transport:
    def __init__(self, fallback, monitor):
        self.fallback, self.monitor = fallback, monitor

    def request(self, service, path, method='GET', body=None, headers=None):
        if service != 'monitor':
            return self.fallback.request(service, path, method=method, body=body, headers=headers)
        if path != '/api/status' or method != 'GET' or body is not None or headers:
            raise ApiError(403, 'MONITOR_OPERATION_FORBIDDEN', 'Only local status is available')
        return self.monitor.status()


class PullMonitor:
    def __init__(self, config, authorize, gh=None):
        self.config, self.authorize = config, authorize
        self.gh = gh or shutil.which('gh')
        if not self.gh:
            raise ValueError('gh_executable_required')
        self.lock = threading.Lock()
        self.value = {'status': 'unknown', 'reason': 'not_refreshed', 'observed_at': None}

    def request(self, path, method='GET'):
        if (path, method) == ('/api/status', 'GET'):
            with self.lock:
                return dict(self.value)
        if (path, method) != ('/api/refresh', 'POST'):
            raise WorkshopError(403, 'MONITOR_OPERATION_FORBIDDEN', 'Only status and refresh are available')
        # Lock serializes reads and prevents an older response replacing a newer one.
        with self.lock:
            try:
                result = subprocess.run([self.gh, 'api', '--hostname', 'github.com', '--method', 'GET',
                    f'repos/{self.config.repo}/pulls/{self.config.pull}'], stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20, check=True)
                if len(result.stdout) > 4 * 1024 * 1024:
                    raise ValueError('response_too_large')
                data = json.loads(result.stdout)
                head, base = data['head'], data['base']
                if (data['number'] != self.config.pull or base['repo']['full_name'].lower() != self.config.repo.lower()
                    or data['state'] not in ('open', 'closed') or type(data['draft']) is not bool
                    or type(data['merged']) is not bool or not re.fullmatch(r'[0-9a-f]{40}', head['sha'])
                    or not isinstance(head['ref'], str) or not isinstance(base['ref'], str)):
                    raise ValueError('invalid_pr_response')
                self.value = {'status': 'observed', 'observed_at': _now(), 'source': 'github_api_pull',
                    'repository': base['repo']['full_name'], 'number': data['number'], 'state': data['state'],
                    'draft': data['draft'], 'merged': data['merged'], 'head_sha': head['sha'],
                    'head_ref': head['ref'], 'base_ref': base['ref'], 'updated_at': data.get('updated_at')}
            except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
                self.value = {'status': 'unavailable', 'reason': 'github_read_failed', 'observed_at': _now()}
            return dict(self.value)

def bind(app, *, profiles, native_gateway, config):
    """Mount quota transport and return the GithubMonitor for workshop build.

    The caller must restore both fields at shutdown. Configure only after the
    current ProfilesHost and native Gateway are ready. No browser config input.
    """
    if not isinstance(config, MonitorConfig):
        raise ValueError('typed_monitor_config_required')
    if config.scope not in profiles.services:
        raise ValueError('monitor_scope_unconfigured')
    def authorize(identity):
        try:
            current = profiles.scope(identity)
        except Exception as error:
            raise RoutineError('ROUTINE_FORBIDDEN', 'Monitor scope unavailable', 403) from error
        if current != config.scope:
            raise RoutineError('ROUTINE_FORBIDDEN', 'Monitor scope mismatch', 403)
    old_transport, old_routine = app.transport, app.services['routines_guard']
    local = LocalMonitor(native_gateway)
    pull = PullMonitor(config, authorize)
    # GithubMonitor receives identity only in __call__; subclass keeps type check
    # while checking current scope for every operation.
    class ScopedGithubMonitor(GithubMonitor):
        def __call__(self, operation, identity):
            try:
                authorize(identity)
            except RoutineError as error:
                raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Monitor scope mismatch') from error
            return super().__call__(operation, identity)
    github = ScopedGithubMonitor(pull.request)
    app.transport = _Transport(old_transport, local)
    app.services['routines_guard'] = ScopedRoutine(old_routine, authorize)
    def close():
        if app.transport is not transport or app.services.get('routines_guard') is not routine:
            raise RuntimeError('monitor_binding_changed')
        app.transport, app.services['routines_guard'] = old_transport, old_routine
    transport, routine = app.transport, app.services['routines_guard']
    return github, close
