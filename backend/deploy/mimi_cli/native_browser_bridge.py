"""Explicit model bridge to the browser already owned by the local UI host.

Install only after the app and kernel have started; call close before closing the
browser. The bridge never accepts identity or session identifiers from a model,
and enforces SEAM-05 / VNext17 Seam-4 EgoLite handoff, bidirectional takeover,
explicit environment_id binding (no silent host fallback), and verified download
handoff into environment.handoff_dir.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import inspect
import json
import threading
from typing import Any, Callable

from adapters.browser_runtime.engine import (
    BrowserEnvironmentBinding,
    EnvironmentTransportError,
    discover_egolite_app,
    validate_environment_binding,
)
from adapters.browser_runtime.takeover import (
    HANDOFF_BROWSER_APP,
    HandoffCoordinator,
    classify_handoff_gate,
    redact_sensitive_data,
)

TOOL_NAME = 'mimi_browser_navigate'
TOOLSET = 'mimi_orchestration'
PRODUCT_BROWSER_APP = 'mimi_browser'
DEFAULT_ENGINE_FAMILY = 'wpe-webkit'
LEGACY_ENGINE_FAMILY = 'ego-lite'
SCHEMA = {
    'name': TOOL_NAME,
    'description': (
        'Navigate, observe, click or press a key in the current authorized Mimi Browser session. '
        'Observe first; click/key require the returned observation_id. '
        'A user takeover or SEAM-05 handoff pauses agent control immediately. '
        'Optional environment_id must match the active execution environment (no host fallback).'
    ),
    'parameters': {
        'type': 'object',
        'properties': {
            'operation': {'type': 'string', 'enum': ['navigate', 'observe', 'click', 'key']},
            'url': {'type': 'string'},
            'x': {'type': 'number'},
            'y': {'type': 'number'},
            'key': {'type': 'string', 'maxLength': 128},
            'observation_id': {'type': 'string'},
            'environment_id': {'type': 'string'},
            'action_id': {'type': 'string'},
            'idempotency_key': {'type': 'string'},
        },
        'required': [],
        'additionalProperties': False,
    },
}


class NativeBrowserBridge:
    def __init__(
        self,
        app,
        kernel,
        *,
        selector='live-owner',
        egolite_app_path=None,
        event_sink=None,
        handoffs=None,
        environment_resolver: Callable[[str], BrowserEnvironmentBinding | dict[str, Any] | None] | None = None,
        engine_family: str = DEFAULT_ENGINE_FAMILY,
    ):
        from tools.registry import registry
        self.app, self.kernel, self.selector, self.registry = app, kernel, selector, registry
        self.browser = app.services['browser_runtime']
        self.egolite_app_path = egolite_app_path
        self.engine_family = str(engine_family or DEFAULT_ENGINE_FAMILY)
        self._event_sink = event_sink
        self._environment_resolver = environment_resolver
        self._lock = threading.RLock()
        self._guards = {}
        self._action_seq = 0
        self._closed = False
        service = getattr(self.browser, 'service', None)
        self._original_authorizer = service.authorizer

        if handoffs is not None:
            self.handoffs = handoffs
        elif getattr(service, 'handoffs', None) is not None:
            self.handoffs = service.handoffs
        else:
            self.handoffs = HandoffCoordinator()
            if service is not None:
                service.handoffs = self.handoffs
        self._events = []

        if registry.get_entry(TOOL_NAME) is not None:
            raise ValueError('browser_tool_already_registered')

        def authorize(*, principal, profile, session_id):
            if self._original_authorizer(principal=principal, profile=profile, session_id=session_id) is not True:
                return False
            guard = self._guards.get((principal, profile, session_id))
            if guard is None:
                return True
            try:
                return guard() is True
            except Exception:
                return False

        self._authorizer = authorize
        service.authorizer = authorize
        try:
            registry.register(name=TOOL_NAME, toolset=TOOLSET, schema=SCHEMA, handler=self._handle)
            self._entry = registry.get_entry(TOOL_NAME)
            if self._entry is None or self._entry.handler != self._handle:
                raise RuntimeError('browser_tool_registration_failed')
        except BaseException:
            service.authorizer = self._original_authorizer
            raise

    def discover_egolite(self) -> dict:
        """Inspect local /Applications/ego lite.app bundle without fabricating readiness."""
        return discover_egolite_app(self.egolite_app_path)

    def get_runtime_routing(self, session_id: str | None = None) -> dict:
        """Return product-facing Mimi Browser / WPE routing & legacy EgoLite compatibility info."""
        active_engine = self.engine_family
        stream_state = None
        service = getattr(self.browser, 'service', None)
        if service is not None and session_id:
            for scope, binding in getattr(service, '_bindings', {}).items():
                if len(scope) == 3 and scope[2] == session_id:
                    eng = binding['bound'].engine
                    active_engine = getattr(eng, 'engine_family', None) or (
                        DEFAULT_ENGINE_FAMILY
                        if str(getattr(eng, 'transport_mode', '')).startswith('wpe_')
                        else LEGACY_ENGINE_FAMILY
                    )
                    streams = getattr(service, 'streams', None)
                    if streams is not None:
                        stream_state = streams.get_stream(session_id)
                    break
        return {
            'browser_app': PRODUCT_BROWSER_APP,
            'engine_family': active_engine,
            'default_engine_family': DEFAULT_ENGINE_FAMILY,
            'legacy_engine_family': LEGACY_ENGINE_FAMILY,
            'legacy_migration_compatible': True,
            'cdp_enabled': active_engine == LEGACY_ENGINE_FAMILY,
            'stream': stream_state,
        }

    def set_stream_mode(self, session_id: str, mode: str) -> dict:
        """Hot-switch Selkies Normal <-> Performance mode while preserving session & owner."""
        service = getattr(self.browser, 'service', None)
        if service is None:
            raise PermissionError('browser_unavailable')
        matching = [
            scope for scope in getattr(service, '_bindings', {})
            if len(scope) == 3 and scope[2] == session_id
        ]
        if not matching:
            raise PermissionError('browser_unavailable')
        principal, profile, _ = matching[0]
        return service.call(
            'stream_mode',
            {'session_id': session_id, 'mode': mode},
            {'authenticated': True, 'principal': principal, 'profile': profile},
        )

    def get_stream_state(self, session_id: str) -> dict:
        service = getattr(self.browser, 'service', None)
        if service is None:
            raise PermissionError('browser_unavailable')
        matching = [
            scope for scope in getattr(service, '_bindings', {})
            if len(scope) == 3 and scope[2] == session_id
        ]
        if not matching:
            raise PermissionError('browser_unavailable')
        principal, profile, _ = matching[0]
        return service.call(
            'stream_status',
            {'session_id': session_id},
            {'authenticated': True, 'principal': principal, 'profile': profile},
        )

    def _resolve_environment(
        self,
        session_id: str,
        *,
        requested_environment_id: str | None = None,
    ) -> BrowserEnvironmentBinding | None:
        raw_env = None
        if callable(self._environment_resolver):
            raw_env = self._environment_resolver(session_id)
        else:
            env_service = self.app.services.get('mimi_environment')
            if callable(env_service):
                raw_env = env_service(session_id)
            elif env_service is not None and callable(getattr(env_service, 'resolve', None)):
                raw_env = env_service.resolve(session_id)
            if raw_env is not None:
                caps = (raw_env.get('capabilities') if isinstance(raw_env, dict)
                        else getattr(raw_env, 'capabilities', None))
                if isinstance(caps, (list, tuple, set, frozenset)) and 'browser' not in caps:
                    # Ignore GUI-only environment identities (e.g. DesktopWindowGrant)
                    # and fall through to the browser binding's own environment.
                    raw_env = None

        service = getattr(self.browser, 'service', None)
        binding = None
        if service is not None:
            for scope, candidate in getattr(service, '_bindings', {}).items():
                if len(scope) == 3 and scope[2] == session_id:
                    binding = candidate
                    break
        if raw_env is None and binding is not None:
            raw_env = binding.get('environment')

        if raw_env is None:
            if requested_environment_id is not None:
                raise EnvironmentTransportError(
                    409,
                    'ENVIRONMENT_MISMATCH',
                    f'no environment bound for session {session_id}; requested {requested_environment_id}',
                )
            return None

        validated = validate_environment_binding(
            raw_env,
            expected_environment_id=requested_environment_id,
            expected_session_id=session_id,
            require_browser=True,
            require_ready=True,
        )
        # Never allow a VM environment to silently fall back to a local host browser engine.
        if validated.kind == 'vm' and binding is not None:
            engine = binding['bound'].engine
            mode = getattr(engine, 'transport_mode', None)
            if mode in ('egolite_persistent', 'egolite_ephemeral'):
                raise EnvironmentTransportError(
                    503,
                    'VM_TRANSPORT_UNAVAILABLE',
                    f'VM environment {validated.environment_id} cannot execute on host browser engine',
                )
        return validated

    def _dispatch_event(self, event: dict) -> None:
        clean = redact_sensitive_data(event)
        with self._lock:
            self._events.append(deepcopy(clean))
            if len(self._events) > 256:
                del self._events[:-256]
        if callable(self._event_sink):
            self._event_sink(deepcopy(clean))
        service_sink = self.app.services.get('mimi_ui.emit')
        if callable(service_sink):
            service_sink(deepcopy(clean))

    def _check_live_session_ready(self, session_id: str, *, require_egolite_app: bool = False) -> bool:
        with self._lock:
            if self._closed or self.app.services.get('browser_runtime') is not self.browser:
                return False
        if require_egolite_app and not self.discover_egolite()['ready']:
            return False
        service = getattr(self.browser, 'service', None)
        if service is None:
            return False
        loop = getattr(service, 'loop', None)
        if loop is None or not loop.is_running() or loop.is_closed() or getattr(service, '_closed', False):
            return False
        bindings = getattr(service, '_bindings', {})
        matching = [b for scope, b in bindings.items() if len(scope) == 3 and scope[2] == session_id]
        if not matching:
            return False
        for binding in matching:
            if service._unknown(binding) or binding.get('closing'):
                return False
            try:
                current = asyncio.run_coroutine_threadsafe(
                    binding['authority'].query(), loop
                ).result(getattr(service, 'timeout', 5))
            except Exception:
                return False
            if current.get('status') != 'confirmed' or current.get('closed') is not False:
                return False
        return True

    def request_handoff(
        self,
        session_id: str | None = None,
        *,
        reason: str,
        target_url: str,
        provider_id: str | None = None,
        environment_id: str | None = None,
        initiated_by: str | None = None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
        details: dict | None = None,
    ) -> dict:
        """Emit structured browser.handoff (waiting_user) and pause automation immediately."""
        sid = session_id
        if sid is None:
            scope, *_ = self._binding()
            sid = scope[2]
        env_id = environment_id
        if env_id is None:
            try:
                env = self._resolve_environment(sid)
                env_id = env.environment_id if env is not None else None
            except EnvironmentTransportError:
                env_id = None
        egolite = self.discover_egolite()
        result = self.handoffs.request_handoff(
            session_id=sid,
            reason=reason,
            target_url=target_url,
            provider_id=provider_id,
            environment_id=env_id,
            initiated_by=initiated_by,
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
            details=details,
            egolite_ready=egolite['ready'],
        )
        self._dispatch_event(result['event'])
        return redact_sensitive_data(result)

    def request_user_takeover(
        self,
        session_id: str | None = None,
        *,
        target_url: str = 'about:blank',
        environment_id: str | None = None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """User-initiated bidirectional takeover: pauses agent and surfaces visible human control."""
        return self.request_handoff(
            session_id=session_id,
            reason='manual',
            target_url=target_url,
            environment_id=environment_id,
            initiated_by='user',
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
        )

    def resume_after_user_auth(
        self,
        handoff_id: str,
        *,
        user_confirmed: bool = False,
        require_egolite_app: bool = False,
        session_ready=None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """Verify live session readiness and resume ONLY after explicit user confirmation."""
        def check_ready(sid: str, _rec: dict) -> bool:
            if not self._check_live_session_ready(sid, require_egolite_app=require_egolite_app):
                return False
            if callable(session_ready):
                return session_ready(sid, _rec) is True
            return True

        result = self.handoffs.resume_after_user_auth(
            handoff_id,
            user_confirmed=user_confirmed,
            session_ready=check_ready,
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
        )
        self._dispatch_event(result['event'])
        return redact_sensitive_data(result)

    def return_control_to_agent(
        self,
        handoff_id: str,
        *,
        user_confirmed: bool = True,
        require_egolite_app: bool = False,
        session_ready=None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """Explicit human-to-agent handback restoring agent browser control."""
        return self.resume_after_user_auth(
            handoff_id,
            user_confirmed=user_confirmed,
            require_egolite_app=require_egolite_app,
            session_ready=session_ready,
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
        )

    def cancel_handoff(
        self,
        handoff_id: str,
        *,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """Cancel handoff cleanly (cancelled) with zero retry or submit."""
        result = self.handoffs.cancel_handoff(
            handoff_id,
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
        )
        self._dispatch_event(result['event'])
        return redact_sensitive_data(result)

    def inspect_page_gate(
        self,
        session_id: str,
        *,
        url: str = '',
        title: str = '',
        body_text: str = '',
        has_password_field: bool = False,
        has_payment_field: bool = False,
        has_captcha: bool = False,
        has_mfa: bool = False,
        provider_id: str | None = None,
        environment_id: str | None = None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """Detect login/MFA/payment/CAPTCHA gates and pause immediately via request_handoff."""
        reason = classify_handoff_gate(
            url=url,
            title=title,
            body_text=body_text,
            has_password_field=has_password_field,
            has_payment_field=has_payment_field,
            has_captcha=has_captcha,
            has_mfa=has_mfa,
        )
        if reason is None:
            return {'status': 'clear', 'paused': False, 'browser_app': HANDOFF_BROWSER_APP}
        return self.request_handoff(
            session_id=session_id,
            reason=reason,
            target_url=url,
            provider_id=provider_id,
            environment_id=environment_id,
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
        )

    def get_handoff_status(self, handoff_id: str | None = None, *, session_id: str | None = None) -> dict | None:
        if handoff_id is not None:
            return self.handoffs.get_handoff(handoff_id)
        if session_id is not None:
            return self.handoffs.session_status(session_id)
        raise ValueError('handoff_id_or_session_id_required')

    def get_control_state(self, session_id: str) -> dict:
        """Return unified bidirectional control view for UI and agent callers."""
        status = self.handoffs.session_status(session_id)
        service = getattr(self.browser, 'service', None)
        loop = getattr(service, 'loop', None)
        cb_human = False
        generation = None
        if service is not None and loop is not None and loop.is_running() and not loop.is_closed():
            for scope, binding in getattr(service, '_bindings', {}).items():
                if len(scope) == 3 and scope[2] == session_id:
                    try:
                        current = asyncio.run_coroutine_threadsafe(
                            binding['authority'].query(), loop
                        ).result(getattr(service, 'timeout', 5))
                        ref = current['session']
                        generation = ref['generation']
                        cb_human = ref['control_owner'] != ref['identity']
                    except Exception:
                        pass
                    if binding.get('environment') is not None and not status.get('environment_id'):
                        status['environment_id'] = binding['environment'].environment_id
                    break
        if cb_human:
            status['control_owner'] = 'human'
            status['human_takeover_active'] = True
        status['generation'] = generation
        status['egolite'] = self.discover_egolite()
        return redact_sensitive_data(status)

    def get_auth_coordination(self, provider_id: str | None = None, *, session_id: str | None = None) -> dict:
        """Return SEAM-04 compatible auth status and EgoLite bundle readiness without secrets."""
        status = self.handoffs.auth_status(provider_id, session_id=session_id)
        status['egolite'] = self.discover_egolite()
        return redact_sensitive_data(status)

    def download_to_environment(
        self,
        session_id: str,
        *,
        filename: str | None = None,
        data: bytes | None = None,
        trigger=None,
        source_origin: str = 'about:blank',
        mime_type: str = 'application/octet-stream',
        environment_id: str | None = None,
    ) -> dict:
        """Execute a fenced browser download into the active environment's handoff_dir."""
        with self._lock:
            if self._closed or self.app.services.get('browser_runtime') is not self.browser:
                raise PermissionError('browser_unavailable')
            env = self._resolve_environment(session_id, requested_environment_id=environment_id)
            if env is None:
                raise EnvironmentTransportError(
                    400,
                    'ENVIRONMENT_REQUIRED',
                    f'explicit environment binding required for download in session {session_id}',
                )
            service = getattr(self.browser, 'service', None)
            if service is None:
                raise PermissionError('browser_unavailable')
            matching = [
                (scope, binding)
                for scope, binding in getattr(service, '_bindings', {}).items()
                if len(scope) == 3 and scope[2] == session_id
            ]
            if not matching:
                raise PermissionError('browser_unavailable')
            scope, binding = matching[0]

            async def _perform():
                current = await binding['authority'].query()
                payload: dict[str, Any]
                if callable(trigger):
                    payload = {'trigger': trigger, 'filename': filename}
                elif filename and isinstance(data, (bytes, bytearray)):
                    payload = {
                        'filename': filename,
                        'data': bytes(data),
                        'source_origin': source_origin,
                        'mime_type': mime_type,
                    }
                else:
                    raise ValueError('download_trigger_or_bytes_required')
                _, receipt = await service.agent_call(
                    principal=scope[0],
                    profile=scope[1],
                    session_id=session_id,
                    reference=current['session'],
                    operation='download',
                    payload=payload,
                    environment_id=env.environment_id,
                )
                return receipt

            receipt = asyncio.run_coroutine_threadsafe(_perform(), service.loop).result(
                getattr(service, 'timeout', 30)
            )
            self._dispatch_event({
                'contract': 'mimi-ui/1',
                'type': 'browser.download',
                'session_id': session_id,
                'payload': deepcopy(receipt),
            })
            return redact_sensitive_data(receipt)

    def list_environment_downloads(self, session_id: str, *, environment_id: str | None = None) -> dict:
        """Return verified download receipts for the active environment."""
        service = getattr(self.browser, 'service', None)
        if service is None:
            raise PermissionError('browser_unavailable')
        matching = [
            scope
            for scope in getattr(service, '_bindings', {})
            if len(scope) == 3 and scope[2] == session_id
        ]
        if not matching:
            raise PermissionError('browser_unavailable')
        principal, profile, _ = matching[0]
        payload = {'session_id': session_id}
        if environment_id is not None:
            payload['environment_id'] = environment_id
        return service.call(
            'downloads',
            payload,
            {'authenticated': True, 'principal': principal, 'profile': profile},
        )

    def drain_events(self) -> list[dict]:
        with self._lock:
            drained = deepcopy(self._events)
            self._events.clear()
            return drained

    @property
    def events(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._events)

    def _binding(self):
        from mimi_orchestration.gateway import _TURN
        from ui26_native_turn import validate_ref
        binding = _TURN.get()
        if binding is None:
            raise PermissionError('trusted_turn_required')
        service, turn, agent = binding
        runner = self.kernel.runner
        if service is not getattr(runner, '_mimi_orchestration', None) or service.closed:
            raise PermissionError('gateway_changed')
        ref = getattr(turn, 'ui26_turn_ref', None)
        if ref is None:
            raise PermissionError('native_turn_required')
        descriptor = validate_ref(runner, ref)
        identity = self.app.services['ui26.identity_for'](self.selector)
        if not isinstance(identity, dict) or identity.get('authenticated') is not True:
            raise PermissionError('identity_required')
        principal, profile = identity.get('principal'), identity.get('profile')
        sid = getattr(turn, 'session_id', None)
        if (ref.get('scope') not in ((principal, profile), [principal, profile]) or
                descriptor.get('effective_native_sid') != sid or getattr(agent, 'session_id', None) != sid):
            raise PermissionError('turn_scope_changed')
        route = self.app.services['mimi_profiles'].call(identity, 'resolve', sid)
        if route.get('native_sid') != sid or route.get('state') != 'active' or route.get('available') is not True:
            raise PermissionError('session_changed')
        return (principal, profile, sid), dict(identity), descriptor, route, ref

    def _handle(self, args, **_kwargs):
        try:
            if self.browser.service._owner_loop():
                raise PermissionError('off_owner_loop_required')
            if type(args) is not dict:
                raise ValueError('invalid_arguments')
            operation = args.get('operation', 'navigate')
            fields = {'navigate': {'url'}, 'observe': set(),
                      'click': {'x', 'y', 'observation_id'},
                      'key': {'key', 'observation_id'}}
            if type(operation) is not str or operation not in fields:
                raise ValueError('invalid_arguments')
            extra_allowed = {'operation', 'environment_id'}
            if operation in ('click', 'navigate', 'key'):
                extra_allowed |= {'action_id', 'idempotency_key'}
            if not fields[operation].issubset(args) or not set(args).issubset(fields[operation] | extra_allowed):
                raise ValueError('invalid_arguments')
            payload = {key: args[key] for key in fields[operation]}
            req_env_id = args.get('environment_id')
            if req_env_id is not None and (type(req_env_id) is not str or not req_env_id.strip()):
                raise ValueError('invalid_arguments')
            req_action_id = args.get('action_id') if operation in ('click', 'navigate', 'key') else None
            req_idem_key = args.get('idempotency_key') if operation in ('click', 'navigate', 'key') else None
            for val in (req_action_id, req_idem_key):
                if val is not None and (type(val) is not str or val != val.strip() or not val or len(val) > 256 or '\x00' in val):
                    raise ValueError('invalid_arguments')
            with self._lock:
                if self._closed or self.app.services.get('browser_runtime') is not self.browser:
                    raise PermissionError('browser_unavailable')
                scope, identity, descriptor, route, ref = self._binding()
                action_id = req_action_id
                idempotency_key = req_idem_key
                if operation in ('click', 'navigate', 'key') and (action_id is None or idempotency_key is None):
                    self._action_seq += 1
                    seq = self._action_seq
                    seed = json.dumps({'sid': scope[2], 'op': operation, 'payload': payload, 'seq': seq},
                                      sort_keys=True, separators=(',', ':'))
                    digest = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]
                    if action_id is None:
                        action_id = (
                            f'act-{hashlib.sha256(f"{scope[2]}:{operation}:{idempotency_key}".encode()).hexdigest()[:16]}'
                            if idempotency_key is not None else f'act-{seq}-{digest}'
                        )
                    if idempotency_key is None:
                        idempotency_key = f'idem-{action_id}' if req_action_id is not None else f'idem-{seq}-{digest}'
                try:
                    resolved_env = self._resolve_environment(scope[2], requested_environment_id=req_env_id)
                except EnvironmentTransportError as exc:
                    return json.dumps(redact_sensitive_data({
                        'status': 'environment_error',
                        'code': exc.code,
                        'environment_id': req_env_id,
                    }))
                if self.handoffs.is_session_paused(scope[2]):
                    active = self.handoffs.active_handoff(scope[2])
                    return json.dumps(redact_sensitive_data({
                        'status': 'handoff_required',
                        'code': 'HANDOFF_REQUIRED',
                        'auth_state': 'AUTH_REQUIRED',
                        'handoff_id': active['handoff_id'] if active else None,
                        'reason': active['reason'] if active else None,
                        'environment_id': resolved_env.environment_id if resolved_env else None,
                    }))
                # Allocation may establish the first environment; freeze it before effects.
                environment_frozen = [resolved_env is not None]
                gateway = getattr(self.kernel.runner, '_mimi_orchestration', None)
                # Validation runs again on the owner loop immediately before effects.
                def guard():
                    current_scope, current_identity, current_descriptor, current_route = self._binding_on_owner(scope, identity, ref)
                    return (
                        not self._closed
                        and getattr(self.kernel.runner, '_mimi_orchestration', None) is gateway
                        and not gateway.closed
                        and current_scope == scope
                        and current_identity == identity
                        and current_descriptor == descriptor
                        and current_route == route
                        and (not environment_frozen[0] or
                             self._resolve_environment(scope[2], requested_environment_id=req_env_id) == resolved_env)
                    )
                self._guards[scope] = guard
                try:
                    state = self.browser.call('open', {'session_id': scope[2]}, identity)
                    self.browser.call('disconnect', {'handle': state['handle'], 'generation': state['generation']}, identity)
                    resolved_env = self._resolve_environment(scope[2], requested_environment_id=req_env_id)
                    environment_frozen[0] = True
                    exec_fn = self.browser.exec_browser_action
                    exec_kwargs = {}
                    if operation in ('click', 'navigate', 'key'):
                        try:
                            exec_params = inspect.signature(exec_fn).parameters.values()
                        except (TypeError, ValueError):
                            exec_params = ()
                        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in exec_params)
                        param_names = {p.name for p in exec_params}
                        if has_varkw or 'action_id' in param_names:
                            exec_kwargs['action_id'] = action_id
                        if has_varkw or 'idempotency_key' in param_names:
                            exec_kwargs['idempotency_key'] = idempotency_key
                    result, value = exec_fn(*scope, operation, payload, **exec_kwargs)
                finally:
                    self._guards.pop(scope, None)
            out = {'status': 'ok', 'engine_family': self.get_runtime_routing(scope[2])['engine_family']}
            if operation == 'observe':
                out['observation'] = value
            elif operation in ('click', 'navigate', 'key'):
                base_receipt = dict(value) if isinstance(value, dict) else {}
                receipt = {
                    'action_id': base_receipt.get('action_id') or action_id,
                    'idempotency_key': base_receipt.get('idempotency_key') or idempotency_key,
                    'operation': base_receipt.get('operation') or operation,
                    'before_url': base_receipt.get('before_url'),
                    'after_url': base_receipt.get('after_url'),
                    'before_frame_sha256': base_receipt.get('before_frame_sha256'),
                    'after_frame_sha256': base_receipt.get('after_frame_sha256'),
                    'scene_generation': base_receipt.get('scene_generation'),
                    'confirmed': bool(base_receipt.get('confirmed', True)),
                }
                if resolved_env is not None:
                    receipt['environment_id'] = resolved_env.environment_id
                out['operation_receipt'] = receipt
                try:
                    self._dispatch_event({
                        'contract': 'mimi-ui/1',
                        'type': 'browser:action-receipt',
                        'session_id': scope[2],
                        'payload': deepcopy(receipt),
                    })
                except Exception:
                    pass
            if resolved_env is not None:
                out['environment_id'] = resolved_env.environment_id
                out['handoff_dir'] = resolved_env.handoff_dir
            return json.dumps(out)
        except Exception:
            return json.dumps({'status': 'denied_or_unavailable'})

    def _binding_on_owner(self, scope, identity, ref):
        # ContextVars do not cross into the browser loop. The opaque reference is
        # captured from the trusted turn; validate it again via its Core client.
        from ui26_native_turn import validate_ref
        principal, profile, sid = scope
        current = self.app.services['ui26.identity_for'](self.selector)
        if current != identity or self.app.services.get('browser_runtime') is not self.browser:
            raise PermissionError('identity_changed')
        new_descriptor = validate_ref(self.kernel.runner, ref)
        new_route = self.app.services['mimi_profiles'].call(current, 'resolve', sid)
        if (self.app.services['ui26.identity_for'](self.selector) != identity or
                self.app.services.get('browser_runtime') is not self.browser or
                validate_ref(self.kernel.runner, ref) != new_descriptor):
            raise PermissionError('authority_changed')
        return scope, current, new_descriptor, new_route

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self.registry.get_entry(TOOL_NAME) is self._entry:
                self.registry.deregister(TOOL_NAME)
            if self.browser.service.authorizer is self._authorizer:
                self.browser.service.authorizer = self._original_authorizer


def mount(
    app,
    kernel,
    *,
    selector='live-owner',
    egolite_app_path=None,
    event_sink=None,
    handoffs=None,
    environment_resolver=None,
    engine_family=DEFAULT_ENGINE_FAMILY,
):
    return NativeBrowserBridge(
        app,
        kernel,
        selector=selector,
        egolite_app_path=egolite_app_path,
        event_sink=event_sink,
        handoffs=handoffs,
        environment_resolver=environment_resolver,
        engine_family=engine_family,
    )
