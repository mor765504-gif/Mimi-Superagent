"""Project configured C1 bot/profile bindings into the existing U15 reader.

This is navigation metadata, not an authority or a runtime health probe.
"""
import hashlib
import json
import os
from pathlib import Path


def build(*, state_dir, scope, bindings, model_id=None):
    """Return ui26_host compose arguments for one trusted C1 scope.

    ``bindings`` must be the same validated bot-to-profile mapping used by C1.
    Runtime role health is unknown until independently verified; this helper never
    installs a dispatcher or creates permissions or sessions.
    """
    from adapters.capability_contracts.models import EngineeringRole
    root = Path(state_dir).expanduser()
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ValueError('private_owned_state_dir_required')
    st = root.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('private_owned_state_dir_required')
    if (not isinstance(scope, tuple) or len(scope) != 2 or
            any(not isinstance(x, str) or not x for x in scope)):
        raise ValueError('trusted_scope_required')
    expected = {'mimi':'default', 'a3':'maint'}
    if (not isinstance(bindings, dict) or not bindings or
            any(k not in expected or v != expected[k] for k, v in bindings.items())):
        raise ValueError('invalid_c1_bindings')
    if model_id is not None and (not isinstance(model_id, str) or not model_id):
        raise ValueError('invalid_model_id')
    names = {'mimi':'秘秘', 'a3':'A3'}
    rows = [dict(id=bot, name=names[bot], layer='core', parent=None, status='active',
                 entry='配置声明', profile_ref=profile, declaration_source='C1 bindings')
            for bot, profile in sorted(bindings.items())]
    content = json.dumps({'metadata':{'source':'配置声明', 'scope':list(scope)}, 'seats':rows},
                         ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    path = root / ('c1-registry-' + hashlib.sha256(content).hexdigest() + '.json')
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077 or path.read_bytes() != content:
            raise ValueError('registry_content_or_owner_mismatch')
    else:
        with os.fdopen(fd, 'wb') as out:
            out.write(content)
    registry = dict(registry_path=path, source_kind='registry', source_id='配置声明')
    # Bot IDs are the stable C1 binding keys. No unverified provider/model is
    # presented as available, and C1 profile is not an EngineeringRole template.
    roles = tuple(EngineeringRole(bot, model_id if profile == 'default' else None, None, None, None)
                  for bot, profile in sorted(bindings.items()))
    target_role = dict(roles=lambda: list(roles),
                       seat_bindings={bot:{'role_id':bot} for bot in bindings})
    return {'registry': registry, 'target_role': target_role}


class NativeRegistryDispatch:
    """C1-bound native dispatcher. C1 remains the final-byte turn authority.

    This adapter deliberately does not implement P1 operation journaling; its
    receipt identifies this host admission, not a durable execution record.
    """
    def __init__(self, *, app, kernel, scope, selector, model_config):
        import threading
        from types import SimpleNamespace
        self.app, self.kernel, self.scope, self.selector = app, kernel, scope, selector
        self.model_config = Path(model_config)
        self.adapter = SimpleNamespace(authority=SimpleNamespace(_lock=threading.RLock()))

    def _identity(self):
        from adapters.capability_contracts.ui26_dispatch import DispatchRejected
        facts = self.app.services['ui26.identity_for'](self.selector)
        if not facts or facts.get('authenticated') is not True or (facts.get('principal'), facts.get('profile')) != self.scope:
            raise DispatchRejected('AUTH_REQUIRED', 'Current host identity required', 401)
        return facts

    def _observation(self):
        import yaml
        from datetime import datetime, timezone
        facts = self._identity()
        profiles = self.app.services['mimi_profiles']
        bindings = profiles.bindings(facts)
        if self.kernel.runner is None or self.kernel.adapter is None or not callable(profiles.transport):
            raise ValueError('native_runtime_unavailable')
        raw = self.model_config.read_bytes()
        model = yaml.safe_load(raw).get('model')
        if not isinstance(model, dict) or not all(isinstance(model.get(k), str) and model[k] for k in ('default','provider')):
            raise ValueError('native_model_unconfigured')
        # Probe the actual authenticated API for each profile represented in C1.
        # This observes routing, not provider inference health.
        for profile in set(bindings['bindings'].values()):
            result = profiles.clients[self.scope][profile].open('GET', '/api/sessions')
            if not isinstance(result, dict) or not isinstance(result.get('data'), list):
                raise ValueError('native_api_invalid')
        return dict(bindings=bindings['bindings'], model=model['default'], provider=model['provider'],
                    version='sha256:'+hashlib.sha256(raw).hexdigest(),
                    observed_at=datetime.now(timezone.utc).isoformat())

    def roles(self):
        from adapters.capability_contracts.models import EngineeringRole
        try:
            obs = self._observation()
        except Exception:
            return []
        return [EngineeringRole(bot, obs['model'], None, True, obs['observed_at'])
                for bot, profile in obs['bindings'].items() if profile == 'default']

    def _check_route(self, identity, seat_id, session_id):
        from adapters.capability_contracts.ui26_dispatch import DispatchRejected
        profiles = self.app.services['mimi_profiles']
        try:
            route = profiles.call(identity, 'resolve', session_id)
        except Exception as exc:
            raise DispatchRejected('SESSION_FORBIDDEN', 'Current C1 session required', 403) from exc
        if route['bot_id'] != seat_id or session_id not in identity.get('allowed_sessions', []):
            raise DispatchRejected('SESSION_BINDING_MISMATCH', 'Seat does not own this session', 403)
        return route

    def admit(self, registry, roles, identity, seat_id, expected_version, session_id, message):
        import uuid
        from adapters.capability_contracts.ui26_dispatch import select_seat, DispatchRejected
        current = self._identity()
        if (identity.get('principal'), identity.get('profile')) != self.scope:
            raise DispatchRejected('AUTH_REQUIRED', 'Current host identity required', 401)
        route = self._check_route(current, seat_id, session_id)
        try:
            obs = self._observation()
        except Exception as exc:
            raise DispatchRejected('ROLE_UNAVAILABLE', 'Native routing observation unavailable', 503) from exc
        target = select_seat(registry, seat_id, expected_version, current, self.roles())
        if target['model_id'] != obs['model'] or obs['bindings'].get(seat_id) != route['hermes_profile']:
            raise DispatchRejected('ROLE_CHANGED', 'Native role configuration changed', 409)
        return dict(target=target, identity=current, session_id=session_id, route=route,
                    model_version=obs['version'], op_id='native-'+uuid.uuid4().hex,
                    enforcement_mode='c1-native-turn')

    def fence(self, receipt):
        from adapters.capability_contracts.ui26_dispatch import DispatchRejected
        identity = self._identity()
        route = self._check_route(identity, receipt['target']['seat_id'], receipt['session_id'])
        prior = receipt['route']
        if any(route[k] != prior[k] for k in ('route_id','revision','authorization_generation','hermes_profile')):
            raise DispatchRejected('SESSION_CHANGED', 'C1 session route changed', 409)
        if self.app.services['target_role_adapter'].registry()['version'] != receipt['target']['registry_version']:
            raise DispatchRejected('SEAT_CHANGED', 'Registry changed; reselect the seat', 409)
        try:
            obs = self._observation()
        except Exception as exc:
            raise DispatchRejected('ROLE_UNAVAILABLE', 'Native routing observation unavailable', 503) from exc
        if obs['version'] != receipt['model_version'] or obs['model'] != receipt['target']['model_id']:
            raise DispatchRejected('ROLE_CHANGED', 'Native model configuration changed', 409)

    def started(self, receipt, run_id): pass
    def complete(self, receipt, run): pass
    def unknown(self, receipt): pass
    def project_history(self, identity, history): return history


def mount_native(*, app, kernel, scope, selector, model_config):
    """Return U01 options to merge after C1 and the native kernel are running."""
    dispatcher = NativeRegistryDispatch(app=app, kernel=kernel, scope=scope,
                                        selector=selector, model_config=model_config)
    return {'roles': dispatcher.roles, 'dispatcher': dispatcher}
