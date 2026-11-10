"""Host-only U03 calendar projection assembly; no account or calendar provisioning.

See .local/calendar-mount-contract.json for the runtime owner's mount contract.
The caller owns the trusted session resolver and private configuration paths.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path


_REQUIRED = ('credentials_path', 'identity_path', 'state_path', 'calendar_id')


def _private_json(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding='utf-8') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o440, 0o600, 0o640)):
            raise ValueError('private_file_required')
        return json.load(stream)


def _configuration(path):
    if path is None:
        return None
    try:
        config = _private_json(path)
    except FileNotFoundError:
        return None
    if not isinstance(config, dict) or set(config) - {'version', *_REQUIRED}:
        raise ValueError('calendar_configuration_invalid')
    if any(not config.get(key) for key in _REQUIRED):
        return None
    if type(config.get('version')) is not int or config['version'] != 1:
        raise ValueError('calendar_configuration_version_invalid')
    if any(not isinstance(config[key], str) for key in _REQUIRED):
        raise ValueError('calendar_configuration_invalid')
    if any(not Path(config[key]).is_absolute() for key in _REQUIRED[:3]):
        raise ValueError('calendar_absolute_paths_required')
    if config['calendar_id'].strip() != config['calendar_id'] or config['calendar_id'] == 'primary':
        raise ValueError('calendar_secondary_target_required')
    return config


class _HostCalendar:
    def __init__(self, current_identity, selector, scope, authority, binding_ref, config_path, config, clock):
        self.current_identity, self.selector, self.scope = current_identity, selector, scope
        self.authority, self.binding_ref = authority, binding_ref
        self.config_path, self.config, self.clock = config_path, config, clock

    def call(self, operation, schedule, identity):
        from server.shared.transport import ApiError
        from server.features.mimi_today_brief.adapter import CalendarProjection, identity_key
        from adapters.gcal_projection import projection
        from adapters.gcal_projection.auth import SCOPE
        from adapters.gcal_projection.cli import locked_state, read_host_identity, save_state
        from adapters.gcal_projection.google import CalendarClient

        def authorized():
            try:
                host = self.authority.require_tool(self.binding_ref, 'get_schedule')
                return (host.principal, host.profile) == self.scope
            except Exception:
                return False

        facts = self.current_identity(self.selector)
        if (not authorized() or not isinstance(facts, dict) or facts.get('authenticated') is not True
                or (facts.get('principal'), facts.get('profile')) != self.scope
                or identity_key(identity) != self.scope):
            raise ApiError(403, 'CALENDAR_IDENTITY_DENIED', 'Current host identity changed')
        try:
            if _configuration(self.config_path) != self.config:
                raise ValueError('configuration_changed')
            credentials = _private_json(self.config['credentials_path'])
            if (not isinstance(credentials, dict) or not isinstance(credentials.get('scopes'), list)
                    or SCOPE not in credentials['scopes']):
                raise ValueError('calendar_grant_missing')
            client = CalendarClient(credentials, self.config['calendar_id'])
            def current(selected):
                facts = self.current_identity(self.selector)
                if (not authorized() or not isinstance(facts, dict) or facts.get('authenticated') is not True
                        or (facts.get('principal'), facts.get('profile')) != self.scope
                        or _configuration(self.config_path) != self.config
                        or _private_json(self.config['credentials_path']) != credentials):
                    raise projection.BindingError('unavailable')
                return read_host_identity(self.config['identity_path'], selected,
                    credentials_path=self.config['credentials_path'], state_path=self.config['state_path'])
            binding = projection.current_identity(client, current)
            with locked_state(self.config['state_path'], binding=binding) as state:
                class GuardedClient:
                    calendar_id = client.calendar_id

                    def __getattr__(self, name):
                        if name not in ('get', 'insert', 'update', 'delete'):
                            raise AttributeError(name)
                        def invoke(*args, **kwargs):
                            projection.require_binding(state, projection.current_identity(client, current))
                            return getattr(client, name)(*args, **kwargs)
                        return invoke

                guarded = GuardedClient()
                # Every freshly loaded file requires the adapter's GET-only recovery barrier.
                if operation == 'reconcile' and not state.get('recovery'):
                    state['recovery'] = {'status': 'unverified', 'quarantined': []}
                # Lock spans load, all checkpoints, provider I/O and final save.
                service = CalendarProjection({self.scope: {'load': lambda: state, 'client': guarded,
                    'identity_provider': lambda selected: current(client),
                    'persist': lambda value: save_state(self.config['state_path'], value)}}, clock=self.clock)
                return service.call(operation, schedule, identity)
        except (OSError, ValueError, projection.BindingError, projection.IncompatibleState) as exc:
            raise ApiError(503, 'CALENDAR_UNAVAILABLE', 'Calendar binding or private configuration unavailable') from exc


def build(current_identity, *, selector, scope, authority, binding_ref, config_path=None, clock=None):
    """Return services to merge before registration; missing selection stays unconfigured."""
    if (not callable(current_identity) or not isinstance(selector, str) or not selector
            or not isinstance(scope, tuple) or len(scope) != 2
            or any(not isinstance(value, str) or not value for value in scope)
            or not callable(getattr(authority, 'require_tool', None))
            or not isinstance(binding_ref, str) or not binding_ref):
        raise ValueError('trusted_calendar_identity_required')
    config = _configuration(config_path)
    if config is None:
        return {}
    return {'ui26.calendar_projection': _HostCalendar(current_identity, selector, scope, authority, binding_ref, config_path, config, clock)}
