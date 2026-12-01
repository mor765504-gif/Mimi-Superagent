"""Revocable native desktop selection; browser login is never a host grant."""
from contextlib import contextmanager
from copy import deepcopy
import threading
import time
import math

from server.shared.transport import ApiError

BASE = '/api/features/desktop_target'


class DesktopTargets:
    def __init__(self, app, runtime, *, selector='live-owner', policy=None):
        self.app, self.runtime, self.selector = app, runtime, selector
        self.policy = policy or (lambda identity, sid: {})
        self.lock = threading.RLock()
        self.selections = {}
        self.revision = 0
        self.credentials = {}
        self.window_sessions = set()

    def _identity(self, auth, sid):
        if not isinstance(sid, str) or not sid.strip():
            raise ApiError(400, 'SESSION_REQUIRED', 'Native session_id required')
        fresh = self.app.services['ui26.identity_for'](self.selector)
        scope = lambda value: (value.get('principal'), value.get('profile'))
        if (not auth or auth.get('authenticated') is not True or not fresh or
                fresh.get('authenticated') is not True or scope(auth) != scope(fresh)):
            raise ApiError(403, 'DESKTOP_SCOPE_DENIED', 'Current host owner required')
        authorize = self.app.services['target_role'].get('authorize_session')
        if (sid not in auth.get('allowed_sessions', ()) or
                sid not in fresh.get('allowed_sessions', ()) or
                not callable(authorize) or not authorize(fresh, sid)):
            raise ApiError(403, 'SESSION_FORBIDDEN', 'Current owned native session required')
        profiles = self.app.services.get('mimi_profiles')
        route = profiles.call(fresh, 'resolve', sid) if profiles is not None else {}
        if (route.get('native_sid') != sid or route.get('state') != 'active' or
                route.get('available') is not True):
            raise ApiError(403, 'NATIVE_SESSION_REQUIRED', 'Verified active native session required')
        return fresh, (*scope(fresh), sid), route

    def _target(self, identity, sid):
        policy = self.policy(identity, sid)
        # A narrow grant never implies general GUI authority. Existing general
        # explicitly authorized environments retain their original branch.
        authority = self.app.services.get('mimi_environment')
        general = (isinstance(policy, dict) and policy.get('remote_desktop') is True and
            policy.get('gui') is True and authority is not self.app.services.get('desktop_window_grant'))
        if not general:
            grant = self.app.services.get('desktop_window_grant')
            if grant is None:
                return None
            try:
                env, policy = grant.target(identity, sid)
                return env, deepcopy(policy)
            except Exception:
                return None
        resolve = authority if callable(authority) else getattr(authority, 'resolve', None)
        raw = resolve(sid) if callable(resolve) else None
        if raw is None:
            return None
        # Resolve only the host's existing environment; never create a local host fallback.
        from deploy.mimi_cli.native_gui_runtime import EnvironmentIdentity
        facts = raw.to_dict() if hasattr(raw, 'to_dict') else raw
        if not isinstance(facts, dict) or not all(isinstance(facts.get(k), str) and facts[k].strip()
                for k in ('environment_id', 'node_id', 'session_id', 'lease_id')):
            return None
        env = EnvironmentIdentity.from_mapping(facts)
        if (env.session_id != sid or env.kind != 'host' or env.provider != 'macos-host' or
                env.os != 'darwin' or env.node_id != 'node:local' or
                env.lifecycle_state not in ('ready', 'running') or not env.supports_gui or
                not isinstance(policy, dict) or policy.get('remote_desktop') is not True or
                policy.get('gui') is not True):
            return None
        expires = raw.get('lease_expires_at') if isinstance(raw, dict) else getattr(raw, 'lease_expires_at', None)
        if expires is not None and (not isinstance(expires, (float, int)) or not math.isfinite(expires) or expires <= time.time()):
            return None
        if hasattr(raw, 'is_lease_expired') and raw.is_lease_expired():
            return None
        if not self.runtime.doctor(environment=env).get('ready'):
            return None
        return env, deepcopy(policy)

    def _current(self, auth, sid):
        key = (auth.get('principal'), auth.get('profile'), sid) if isinstance(auth, dict) else None
        try:
            fresh, key, route = self._identity(auth, sid)
            target = self._target(fresh, sid)
        except Exception:
            self.selections.pop(key, None)
            self.credentials.pop(key, None)
            raise
        selected = self.selections.get(key)
        credential = self.credentials.get(key)
        try:
            if selected is not None:
                if credential is None:
                    raise PermissionError('selection_login_missing')
                credential()
        except Exception:
            self.selections.pop(key, None)
            self.credentials.pop(key, None)
            selected = None
        if selected is not None and (target is None or selected[1:] != (target, route)):
            self.selections.pop(key, None)
            self.credentials.pop(key, None)
            selected = None
        return key, target, route, selected

    def targets(self, auth, sid):
        with self.lock:
            _, target, _, selected = self._current(auth, sid)
            return self._target_response(target, selected)

    @staticmethod
    def _target_response(target, selected):
        return {'targets': [] if target is None else [dict(id=target[0].environment_id,
            name='TextEdit window (read only)' if 'window_grant' in target[1] else 'Attached Mac')],
            'selected_id': selected[1][0].environment_id if selected else None}

    def select(self, auth, sid, target_id, *, credential_check):
        with self.lock:
            credential_check()
            key, target, route, _ = self._current(auth, sid)
            # Readiness can block; recheck login/session revocation before storing
            # the selection without repeating the driver permission probe.
            credential_check()
            if target_id is not None and (not isinstance(target_id, str) or
                    target is None or target[0].environment_id != target_id):
                raise ApiError(403, 'DESKTOP_TARGET_DENIED', 'Target is not currently authorized or driver is unavailable')
            self.revision += 1
            self.selections.pop(key, None)
            self.credentials.pop(key, None)
            self.window_sessions.discard(key)
            if target_id is not None:
                if 'window_grant' in target[1]:
                    self.window_sessions.add(key)
                self.selections[key] = (self.revision, target, deepcopy(route))
                self.credentials[key] = credential_check
            return self._target_response(target, self.selections.get(key))

    def credential_check(self, request, session_id=None):
        """Keep remote device revocation effective after admission and during a run."""
        auth = deepcopy(request.auth)
        token = self.app._extract_remote_token(request.headers) if self.app.remote_config.enabled else None
        def check():
            if token:
                current, _ = self.app.remote_sessions.authenticate(token)
                if current is None:
                    raise ApiError(403, 'DESKTOP_LOGIN_REVOKED', 'Remote device login revoked')
                current = self.app._current_remote_identity(current)
            else:
                provider = self.app.auth_provider
                current = provider(request) if callable(provider) else None
            if (not current or current.get('authenticated') is not True or
                    (current.get('principal'), current.get('profile')) !=
                    (auth.get('principal'), auth.get('profile'))):
                raise ApiError(403, 'DESKTOP_LOGIN_REVOKED', 'Current login required')
            if session_id is not None and session_id not in current.get('allowed_sessions', ()):
                raise ApiError(403, 'DESKTOP_LOGIN_REVOKED', 'Login scope narrowed')
        return check

    @contextmanager
    def turn(self, binding, turn, agent):
        from deploy.mimi_cli.native_gui_runtime import bind_turn_gui_context, GuardedGuiRuntime
        sid = getattr(turn, 'session_id', None)
        trusted_key = (*binding.scope, sid)
        descriptor = binding.validate()
        origin_key = (*binding.scope, descriptor.get('native_sid', sid))
        fresh = self.app.services['ui26.identity_for'](self.selector)
        with self.lock:
            window_required = trusted_key in self.window_sessions or origin_key in self.window_sessions
            try:
                key, target, route, selected = self._current(fresh, sid)
            except Exception:
                key, target, route, selected = None, None, None, None
            pin = selected
            credential = self.credentials.get(key)
        if pin is None or credential is None:
            if window_required:
                raise PermissionError('WINDOW_TURN_SELECTION_UNAVAILABLE')
            agent._mimi_window_tool_guard = None
            with bind_turn_gui_context(None):
                yield
            return

        from deploy.mimi_cli.native_gui_runtime import bind_native_gui_tool_scope, native_gui_tool_scope_matches
        tool_scope = getattr(agent, '_ui26_approval_context', None)
        if tool_scope is not None:
            if (len(tool_scope) != 3 or getattr(tool_scope[1], 'session_id', None) != sid or
                    (tool_scope[2].get('principal'), tool_scope[2].get('profile')) != key[:2]):
                tool_scope = None
            else:
                tool_scope = (tool_scope[0], tool_scope[1], deepcopy(tool_scope[2]))
        active = True
        def validate_run():
            if not active or (hasattr(binding, 'is_current') and not binding.is_current() and
                    (tool_scope is None or not native_gui_tool_scope_matches(tool_scope))):
                raise PermissionError('native_turn_ended')
            credential()
            descriptor = binding.validate()
            current_key, _, _, current = self._current(fresh, sid)
            if (binding.scope != key[:2] or descriptor.get('effective_native_sid') != sid or
                    descriptor.get('route_id') != route.get('route_id') or
                    descriptor.get('hermes_profile') != route.get('hermes_profile') or
                    getattr(agent, 'session_id', None) != sid or current_key != key or current != pin or
                    self.app.services.get('desktop_target') is not self):
                raise ApiError(403, 'DESKTOP_SELECTION_CHANGED', 'Native run or desktop selection changed')
        def guard():
            with self.lock:
                try:
                    validate_run()
                except Exception:
                    if self.selections.get(key) == pin:
                        self.selections.pop(key, None)
                        self.credentials.pop(key, None)
                    raise
        window_only = 'window_grant' in target[1]
        proxy = GuardedGuiRuntime(self.runtime, self.lock, guard)
        if window_only:
            from deploy.mimi_cli.desktop_window_grant import WindowReadRuntime
            proxy = WindowReadRuntime(proxy, target[0], sid, target[1]['window_grant'])
        from contextlib import nullcontext
        from deploy.mimi_cli.native_gui_runtime import window_turn_tools
        tools_cm = window_turn_tools(agent, guard) if window_only else nullcontext()
        if not window_only:
            agent._mimi_window_tool_guard = None
        try:
            with bind_turn_gui_context(target[0], session_id=sid, run_id=binding.operation_id,
                    message_id=getattr(turn, 'inbound_message_id', binding.operation_id), state_revision=str(pin[0]), runtime=proxy,
                    tool_guard=guard if window_only else None) as ctx:
                with bind_native_gui_tool_scope(tool_scope, ctx), tools_cm:
                    yield
        finally:
            with self.lock:
                active = False


def register(app):
    def service():
        value = app.services.get('desktop_target')
        if not isinstance(value, DesktopTargets):
            raise ApiError(503, 'DESKTOP_TARGET_UNAVAILABLE', 'Trusted desktop host binding unavailable')
        return value

    @app.route('GET', BASE + '/targets')
    def targets(request):
        sid = request.query.get('session_id')
        if isinstance(sid, list):
            sid = sid[0] if len(sid) == 1 else None
        svc = service()
        svc.credential_check(request, sid)()
        return svc.targets(request.auth, sid)

    @app.route('POST', BASE + '/select')
    def select(request):
        body = request.json
        if not isinstance(body, dict) or set(body) != {'session_id', 'target_id'}:
            raise ApiError(400, 'INVALID_SELECTION', 'session_id and target_id required')
        svc = service()
        check = svc.credential_check(request, body['session_id'])
        with svc.lock:
            return svc.select(request.auth, body['session_id'], body['target_id'], credential_check=check)
