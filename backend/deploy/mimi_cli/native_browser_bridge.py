"""Explicit model bridge to the browser already owned by the local UI host.

Install only after the app and kernel have started; call close before closing the
browser. The bridge never accepts identity or session identifiers from a model,
and enforces SEAM-05 EgoLite handoff / pause / resume / cancel boundaries.
"""
import asyncio
from copy import deepcopy
import json
import threading

from adapters.browser_runtime.engine import discover_egolite_app
from adapters.browser_runtime.takeover import (
    HANDOFF_BROWSER_APP,
    HandoffCoordinator,
    classify_handoff_gate,
    redact_sensitive_data,
)

TOOL_NAME = 'mimi_browser_navigate'
TOOLSET = 'mimi_orchestration'
SCHEMA = {'name': TOOL_NAME, 'description': 'Navigate the current managed browser session to a URL. A user takeover or SEAM-05 handoff pauses agent control.',
          'parameters': {'type': 'object', 'properties': {'url': {'type': 'string'}},
                         'required': ['url'], 'additionalProperties': False}}


class NativeBrowserBridge:
    def __init__(self, app, kernel, *, selector='live-owner', egolite_app_path=None,
                 event_sink=None, handoffs=None):
        from tools.registry import registry
        self.app, self.kernel, self.selector, self.registry = app, kernel, selector, registry
        self.browser = app.services['browser_runtime']
        self.egolite_app_path = egolite_app_path
        self._event_sink = event_sink
        self._lock = threading.RLock()
        self._guards = {}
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
        egolite = self.discover_egolite()
        result = self.handoffs.request_handoff(
            session_id=sid,
            reason=reason,
            target_url=target_url,
            provider_id=provider_id,
            message_id=message_id,
            run_id=run_id,
            state_revision=state_revision,
            details=details,
            egolite_ready=egolite['ready'],
        )
        self._dispatch_event(result['event'])
        return redact_sensitive_data(result)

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

    def get_auth_coordination(self, provider_id: str | None = None, *, session_id: str | None = None) -> dict:
        """Return SEAM-04 compatible auth status and EgoLite bundle readiness without secrets."""
        status = self.handoffs.auth_status(provider_id, session_id=session_id)
        status['egolite'] = self.discover_egolite()
        return redact_sensitive_data(status)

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
            if type(args) is not dict or set(args) != {'url'} or type(args['url']) is not str:
                raise ValueError('invalid_arguments')
            with self._lock:
                if self._closed or self.app.services.get('browser_runtime') is not self.browser:
                    raise PermissionError('browser_unavailable')
                scope, identity, descriptor, route, ref = self._binding()
                if self.handoffs.is_session_paused(scope[2]):
                    active = self.handoffs.active_handoff(scope[2])
                    return json.dumps(redact_sensitive_data({
                        'status': 'handoff_required',
                        'code': 'HANDOFF_REQUIRED',
                        'auth_state': 'AUTH_REQUIRED',
                        'handoff_id': active['handoff_id'] if active else None,
                        'reason': active['reason'] if active else None,
                    }))
                # Validation runs again on the owner loop immediately before effects.
                def guard():
                    current_scope, current_identity, current_descriptor, current_route = self._binding_on_owner(scope, identity, ref)
                    return (
                        current_scope == scope
                        and current_identity == identity
                        and current_descriptor == descriptor
                        and current_route == route
                    )
                self._guards[scope] = guard
                try:
                    state = self.browser.call('open', {'session_id': scope[2]}, identity)
                    self.browser.call('disconnect', {'handle': state['handle'], 'generation': state['generation']}, identity)
                    self.browser.navigate(*scope, args['url'])
                finally:
                    self._guards.pop(scope, None)
            return json.dumps({'status': 'ok'})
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


def mount(app, kernel, *, selector='live-owner', egolite_app_path=None, event_sink=None, handoffs=None):
    return NativeBrowserBridge(
        app,
        kernel,
        selector=selector,
        egolite_app_path=egolite_app_path,
        event_sink=event_sink,
        handoffs=handoffs,
    )
