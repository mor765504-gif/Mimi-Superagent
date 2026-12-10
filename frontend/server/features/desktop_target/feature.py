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
        self.cloud_handles = {}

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

    def remote_target_for_turn(self, ref, env_id, descriptor):
        from deploy.mimi_cli.mimi_environment import paired_remote_target

        fresh = self.app.services['ui26.identity_for'](self.selector)
        scope = tuple(ref['scope'])
        if not fresh or fresh.get('authenticated') is not True or scope != (fresh.get('principal'), fresh.get('profile')):
            raise PermissionError('REMOTE_ENVIRONMENT_SCOPE_DENIED')
        sid = descriptor['effective_native_sid']
        if not any(descriptor.get(key) in fresh.get('allowed_sessions', ())
                   for key in ('native_sid', 'effective_native_sid')):
            raise PermissionError('REMOTE_ENVIRONMENT_SESSION_DENIED')
        store = self.app.services.get('environments_store')
        if store is None:
            raise ValueError('REMOTE_ENVIRONMENT_STORE_UNAVAILABLE')
        return paired_remote_target(store, env_id, sid, scope=scope)

    def _turn_admission(self, binding, descriptor):
        store = self.app.services.get('environments_store')
        if store is None:
            return None
        env_id = store.get_sync_state()['active_environment_id']
        if env_id == 'local':
            return None
        try:
            env, _, _, _ = self.remote_target_for_turn(binding.reference, env_id, descriptor)
            if env.lifecycle_state not in ('ready', 'running'):
                return {'error': 'REMOTE_ENVIRONMENT_STOPPED'}
            return {'pin': dict(env.to_seam_dict(), provider_ref=env_id)}
        except (RuntimeError, ValueError, PermissionError):
            return {'error': 'REMOTE_ENVIRONMENT_UNAVAILABLE'}

    def cloud_catalog_entry(self, auth, env_id):
        from server.features.providers_env.environments_store import EnvironmentsStoreError

        scope = (auth or {}).get('principal'), (auth or {}).get('profile')
        fresh = self.app.services['ui26.identity_for'](self.selector)
        if (not auth or auth.get('authenticated') is not True or not fresh or
                fresh.get('authenticated') is not True or scope != (fresh.get('principal'), fresh.get('profile'))):
            raise ApiError(403, 'DESKTOP_SCOPE_DENIED', 'Current host owner required')
        store = self.app.services.get('environments_store')
        if store is None:
            raise ApiError(503, 'REMOTE_ENVIRONMENT_UNAVAILABLE', 'Environment catalog unavailable')
        try:
            env = store.get_environment(env_id)
            if env.get('kind') not in ('cloud_pc', 'remote_host', 'cloud_vm') or not env.get('ssh_config'):
                raise ApiError(404, 'REMOTE_ENVIRONMENT_UNAVAILABLE', 'Remote environment required')
            return store, env, store._build_spec(env['ssh_config'])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, 'Remote environment unavailable') from None

    def pair_cloud_runtime(self, auth, env_id):
        from server.features.providers_env.environments_store import EnvironmentsStoreError

        store, env, spec = self.cloud_catalog_entry(auth, env_id)
        cloud = store.cloud
        host = cloud.installed_runtime(spec, env['install_job_id'])
        pem = cloud.request_runtime(spec, host, {'operation': 'pair_key'})['result']
        body = {
            'device_public_key_pem': pem, 'device_id': f"dev-runtime-{host['job_id']}",
            'principal': auth['principal'], 'profile': auth['profile'],
        }
        try:
            paired = store.pair_cloud_pc(env_id, payload=body)
        except EnvironmentsStoreError as exc:
            if exc.code != 'WAIT_DEVICE_SIGNATURE':
                raise ApiError(exc.status, exc.code, str(exc)) from None
            challenge = exc.details
            signature = cloud.request_runtime(spec, host, {
                'operation': 'pair_signature', 'challenge': challenge['signing_payload_b64'],
            })['result']
            try:
                paired = store.pair_cloud_pc(env_id, payload=dict(body,
                    challenge_id=challenge['challenge']['challenge_id'], signature=signature))
            except EnvironmentsStoreError as rejected:
                raise ApiError(rejected.status, rejected.code, str(rejected)) from None
        if paired.get('paired_device_id') != body['device_id']:
            raise ApiError(409, 'REMOTE_PAIRING_UNCONFIRMED', 'Remote device pairing could not be confirmed')
        cloud.record_runtime_pairing(spec, env['install_job_id'], body['device_id'])
        return {'env_id': env_id, 'paired': True}

    def cloud_status(self, auth, env_id):
        store, env, spec = self.cloud_catalog_entry(auth, env_id)
        metrics = store.cloud.probe_runtime(spec, env['install_job_id'])
        gateway = self.app.services.get('mimi_orchestration_gateway')
        session = gateway.policy.remote_session(auth, env_id) if gateway else None
        started = (session or {}).get('started_at')
        metrics['session_uptime_seconds'] = int(max(0, time.time() - started)) if started else None
        return {'env_id': env_id, 'metrics': metrics}

    def cloud_desktop(self, auth, env_id):
        view = self.cloud_status(auth, env_id)
        if view['metrics'].get('display_present') is False:
            return dict(view, supported=False, reason='GUI_UNSUPPORTED_HEADLESS',
                        viewport_kind='none', full_desktop_available=False)
        gateway = self.app.services.get('mimi_orchestration_gateway')
        session = gateway.policy.remote_session(auth, env_id) if gateway else None
        if session is None:
            return dict(view, supported=False, reason='REMOTE_BROWSER_SESSION_UNAVAILABLE',
                        viewport_kind='wpe_browser_viewport', full_desktop_available=False)
        return dict(view, supported=True, transport='wpe-viewport',
                    viewport_kind='wpe_browser_viewport', full_desktop_available=False,
                    stream_protocol='selkies/1',
                    session_id=session['session_id'], lease_id=session['lease_id'])

    def cloud_browser(self, auth, env_id, sid, lease_id, operation, body):
        from deploy.mimi_cli.cloud_onboarding import _REMOTE_BROWSER_OPS
        from deploy.mimi_cli.mimi_environment import paired_remote_target

        if operation not in _REMOTE_BROWSER_OPS or not isinstance(body, dict):
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'Invalid remote browser request')
        store, _, _ = self.cloud_catalog_entry(auth, env_id)
        gateway = self.app.services.get('mimi_orchestration_gateway')
        authorized = gateway.policy.remote_session(auth, env_id, session_id=sid) if gateway else None
        if not authorized or authorized['lease_id'] != lease_id:
            raise ApiError(403, 'REMOTE_BROWSER_SESSION_DENIED', 'Remote browser session unavailable')
        env, manager, spec, host = paired_remote_target(store, env_id, sid, scope=(auth['principal'], auth['profile']))
        if env.lease_id != lease_id:
            raise ApiError(409, 'REMOTE_ENVIRONMENT_CHANGED', 'Remote environment binding changed')
        now = time.monotonic()
        handle = body.get('handle')
        if operation != 'open' and not isinstance(handle, str):
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'Browser handle required')
        with self.lock:
            self.cloud_handles = {k: v for k, v in self.cloud_handles.items() if v > now}
            if operation != 'open' and (lease_id, sid, handle) not in self.cloud_handles:
                raise ApiError(410, 'BROWSER_HANDLE_EXPIRED', 'Reopen the remote viewport')
        reply = manager.request_runtime(spec, host, dict(session_id=sid, operation=operation, body=body))
        if reply.get('status') != 200:
            error = (reply.get('result') or {}).get('error') or {}
            status = reply.get('status')
            if status not in (400, 401, 403, 409, 410, 503):
                status = 502
            raise ApiError(status, error.get('code', 'REMOTE_BROWSER_UNAVAILABLE'), 'Remote browser operation unavailable')
        result = reply['result']
        with self.lock:
            if operation in ('open', 'renew') and isinstance(result.get('handle'), str):
                self.cloud_handles[(lease_id, sid, result['handle'])] = time.monotonic() + 35
            elif operation == 'disconnect':
                self.cloud_handles.pop((lease_id, sid, handle), None)
        return result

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
        admission = self._turn_admission(binding, descriptor)
        agent._mimi_remote_admission = admission
        if admission is not None:
            # C0 can coordinate and query the Harness. General local tools are
            # fenced for the duration of a remote-bound turn.
            from agent.tool_guardrails import ToolGuardrailDecision
            from mimi_orchestration.gateway import METHODS
            allowed = {f'mimi_{name}' for name in METHODS}
            guardrails = agent._tool_guardrails
            before_call = guardrails.before_call

            def remote_tool_check(name, args):
                if name not in allowed:
                    return ToolGuardrailDecision(action='block', code='REMOTE_ENVIRONMENT_REQUIRED',
                        message='Use managed orchestration for execution on the selected remote environment',
                        tool_name=name)
                return before_call(name, args)

            guardrails.before_call = remote_tool_check
            tools = getattr(agent, 'tools', None)
            names = getattr(agent, 'valid_tool_names', None)
            agent._mimi_window_tool_guard = None
            agent.tools = [tool for tool in (tools or ()) if tool.get('function', {}).get('name') in allowed]
            agent.valid_tool_names = set(names or ()) & allowed
            try:
                with bind_turn_gui_context(None):
                    yield
            finally:
                guardrails.before_call = before_call
                agent.tools = tools
                agent.valid_tool_names = names
            return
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
    # The native gateway needs the persisted selection on its first turn,
    # before the settings catalog has received an HTTP request after restart.
    from pathlib import Path
    state_root = app.services.get('v18_state_root')
    if (state_root and (Path(state_root) / 'environments_sync.sqlite3').is_file()
            and app.services.get('environments_store') is None):
        from server.features.providers_env.environments_store import EnvironmentsStore
        app.services['environments_store'] = EnvironmentsStore(
            state_root, cloud_manager=app.services.get('cloud_onboarding'),
            ssh_runner=app.services.get('cloud_ssh_runner'))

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


    def cloud_call(request, handler):
        from deploy.mimi_cli.cloud_onboarding import CloudOnboardingError, SSHHostKeyError
        from deploy.mimi_cli.mimi_environment import EnvironmentErrorBase
        from subprocess import TimeoutExpired
        svc = service()
        svc.credential_check(request)()
        try:
            return handler(svc)
        except SSHHostKeyError as exc:
            raise ApiError(403, exc.code, str(exc)) from None
        except (CloudOnboardingError, EnvironmentErrorBase) as exc:
            raise ApiError(409, exc.code, str(exc)) from None
        except (TimeoutExpired, OSError, ValueError):
            raise ApiError(502, 'REMOTE_ENVIRONMENT_UNAVAILABLE', 'Remote environment did not return a valid response') from None

    @app.route('GET', BASE + '/cloud/<env_id>/status')
    def cloud_status(request):
        env_id = request.params['env_id']
        return cloud_call(request, lambda svc: svc.cloud_status(request.auth, env_id))

    @app.route('POST', BASE + '/cloud/<env_id>/<operation>')
    def cloud_control(request):
        env_id = request.params['env_id']
        operation = request.params['operation']
        if operation not in ('install', 'start', 'stop', 'pair'):
            raise ApiError(400, 'INVALID_SERVICE_OPERATION', 'Unknown remote service operation')
        def control(svc):
            if operation == 'pair':
                return svc.pair_cloud_runtime(request.auth, env_id)
            store, env, spec = svc.cloud_catalog_entry(request.auth, env_id)
            if operation == 'install':
                from server.features.providers_env.environments_store import EnvironmentsStoreError
                try:
                    installed = store.install_cloud_pc(env_id, payload={
                        'principal': request.auth['principal'], 'profile': request.auth['profile'],
                    })
                except EnvironmentsStoreError as exc:
                    raise ApiError(exc.status, exc.code, str(exc)) from None
                return {k: installed.get(k) for k in ('env_id', 'status', 'install_job_id')}
            return store.cloud.control_runtime(spec, env['install_job_id'], operation)
        return cloud_call(request, control)

    @app.route('GET', BASE + '/cloud/<env_id>/viewport')
    def cloud_desktop(request):
        env_id = request.params['env_id']
        return cloud_call(request, lambda svc: svc.cloud_desktop(request.auth, env_id))

    @app.route('POST', BASE + '/cloud/<env_id>/browser/<operation>')
    def cloud_browser(request):
        env_id = request.params['env_id']
        operation = request.params['operation']
        data = request.json
        if (not isinstance(data, dict) or set(data) != {'session_id', 'lease_id', 'body'}
                or not all(isinstance(data[key], str) and data[key] for key in ('session_id', 'lease_id'))):
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'Remote session binding required')
        return cloud_call(request, lambda svc: svc.cloud_browser(
            request.auth, env_id, data['session_id'], data['lease_id'], operation, data['body']))


    @app.route('POST', BASE + '/runtime_stream')
    def runtime_stream(request):
        # Called on the remote Harness via its loopback owner session. Use the
        # existing BrowserHostService and its Selkies manager for this session.
        from server.features.browser_runtime import feature as browser_feature
        data = request.json
        if not isinstance(data, dict) or set(data) != {'session_id', 'operation', 'body'}:
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'Remote stream session required')
        sid, operation, body = data['session_id'], data['operation'], data['body']
        if not browser_feature.text(sid) or operation not in ('open', 'frame') or not isinstance(body, dict):
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'Invalid remote stream request')
        svc = service()
        svc.credential_check(request, sid)()
        svc._identity(request.auth, sid)
        browser = app.services.get('browser_runtime')
        if browser is None:
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'WPE session unavailable')
        try:
            if operation == 'open':
                result = browser.call('open', {'session_id': sid}, request.auth)
                browser.call('stream_status', {'session_id': sid}, request.auth)
                if not browser_feature.state(result):
                    raise ApiError(503, 'BROWSER_UNKNOWN', 'Invalid browser state')
            else:
                import base64
                result = browser.call('frame', body, request.auth)
                if not browser_feature.frame(result):
                    raise ApiError(503, 'BROWSER_UNKNOWN', 'Invalid browser frame')
                browser.service.streams.record_frame(sid, base64.b64decode(result['frame']['data_base64']))
            return result
        except ApiError:
            raise
        except Exception as exc:
            browser_feature._raise_typed(exc, 'Remote browser stream unavailable')
