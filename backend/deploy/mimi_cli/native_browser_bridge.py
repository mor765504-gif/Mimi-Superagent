"""Explicit model bridge to the browser already owned by the local UI host.

Install only after the app and kernel have started; call close before closing the
browser. The bridge never accepts identity or session identifiers from a model.
"""
import json
import threading

TOOL_NAME = 'mimi_browser_navigate'
TOOLSET = 'mimi_orchestration'
SCHEMA = {'name': TOOL_NAME, 'description': 'Navigate the current managed browser session to a URL. A user takeover pauses agent control.',
          'parameters': {'type': 'object', 'properties': {'url': {'type': 'string'}},
                         'required': ['url'], 'additionalProperties': False}}


class NativeBrowserBridge:
    def __init__(self, app, kernel, *, selector='live-owner'):
        from tools.registry import registry
        self.app, self.kernel, self.selector, self.registry = app, kernel, selector, registry
        self.browser = app.services['browser_runtime']
        self._lock = threading.RLock()
        self._guards = {}
        self._closed = False
        self._original_authorizer = self.browser.service.authorizer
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
        self.browser.service.authorizer = authorize
        try:
            registry.register(name=TOOL_NAME, toolset=TOOLSET, schema=SCHEMA, handler=self._handle)
            self._entry = registry.get_entry(TOOL_NAME)
            if self._entry is None or self._entry.handler != self._handle:
                raise RuntimeError('browser_tool_registration_failed')
        except BaseException:
            self.browser.service.authorizer = self._original_authorizer
            raise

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
                # Validation runs again on the owner loop immediately before effects.
                def guard():
                    current_scope, current_identity, current_descriptor, current_route = self._binding_on_owner(scope, identity, ref)
                    return current_scope == scope and current_identity == identity and current_descriptor == descriptor and current_route == route
                self._guards[scope] = guard
                try:
                    state = self.browser.call('open', {'session_id':scope[2]}, identity)
                    self.browser.call('disconnect', {'handle':state['handle'], 'generation':state['generation']}, identity)
                    self.browser.navigate(*scope, args['url'])
                finally:
                    self._guards.pop(scope, None)
            return json.dumps({'status':'ok'})
        except Exception:
            return json.dumps({'status':'denied_or_unavailable'})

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


def mount(app, kernel, *, selector='live-owner'):
    return NativeBrowserBridge(app, kernel, selector=selector)
