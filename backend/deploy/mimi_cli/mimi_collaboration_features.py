"""Owned, on-demand browser host; integration does not mint meeting grants.

The host's authorization callback must verify current owner/session authority on
*every* call. The browser is an ephemeral Playwright context, never a user's
existing browser profile. All effects use the same C-B authority.
"""
import asyncio
import threading
import uuid

from adapters.browser_runtime.engine import BrowserEngine, BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService, BrowserHostError
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from assisthub_core import enterprise_contracts as cb


class OwnedBrowser:
    def __init__(self, authorize, *, executable=None, args=None, timeout=30):
        if not callable(authorize):
            raise ValueError('trusted_authorizer_required')
        self.authorize, self.executable, self.args = authorize, executable, args
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name='mimi-browser', daemon=True)
        self.thread.start()
        ready = threading.Event()
        self.loop.call_soon_threadsafe(ready.set)
        if not ready.wait(timeout):
            raise RuntimeError('browser_loop_unavailable')
        self.service = BrowserHostService(self.loop, authorize, timeout=timeout)
        self._lock = threading.RLock()
        self._scopes = {}
        self._launches = []
        self._closed = False
        self._closing = False
        self.timeout = timeout

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(self.timeout)

    async def _start(self, scope):
        principal, profile, session_id = scope
        if self.authorize(principal=principal, profile=profile, session_id=session_id) is not True:
            raise PermissionError('browser_scope_denied')
        engine = await BrowserEngine.launch(self.executable, self.args)
        try:
            token = lambda: 'opaque:' + uuid.uuid4().hex
            identity = token()
            ref = dict(customer_domain=token(), identity=identity, profile_ref=token(),
                       runtime_instance=token(), generation=1, control_owner=identity)
            authority = AtomicSessionAuthority(ref, engine, cb.validate_cb_operational_request,
                                               cb.validate_cb_result, cb.CB_VERSION)
            bound = BoundBrowserSession(engine, authority, ref, cb.validate_cb_operational_request,
                                        cb.validate_cb_result)
            await self.service.register(principal=principal, profile=profile, session_id=session_id,
                reference=ref, bound=bound, authority=authority, viewport={'width':1366,'height':900},
                close_callback=engine.close)
            return ref, authority
        except BaseException:
            await engine.close()
            raise

    def call(self, operation, payload, identity):
        # BrowserHostService still checks identity, schema and authority for each call.
        if operation == 'context':
            result = self.service.call(operation, payload, identity)
            scope = (identity['principal'], identity['profile'], payload['session_id'])
            with self._lock:
                if self._closed or self._closing or (scope in self._scopes and self._scopes[scope] is None):
                    result['availability'] = 'paused'
                elif result['availability'] == 'unconfigured':
                    result['availability'] = 'available'
            return result
        if operation == 'open':
            # Validate the entire scope and current host permission before
            # allocating any browser process, including direct host callers.
            self.service.call('context', payload, identity)
            scope = (identity.get('principal'), identity.get('profile'), payload['session_id'])
            with self._lock:
                if self._closed or self._closing:
                    raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
                if scope not in self._scopes:
                    # Never cancel an uncertain launch and never automatically retry it.
                    future = asyncio.run_coroutine_threadsafe(self._start(scope), self.loop)
                    self._launches.append(future)
                    try:
                        self._scopes[scope] = future.result(self.timeout)
                    except BaseException:
                        self._scopes[scope] = None
                        raise BrowserHostError(503, 'BROWSER_UNKNOWN') from None
                if self._scopes[scope] is None:
                    raise BrowserHostError(503, 'BROWSER_UNKNOWN')
        return self.service.call(operation, payload, identity)

    def navigate(self, principal, profile, session_id, url):
        """Agent navigation, fenced against the same current C-B authority."""
        scope = (principal, profile, session_id)
        with self._lock:
            item = self._scopes.get(scope)
            if self._closed or self._closing or item is None:
                raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
            async def perform():
                current = await item[1].query()
                return await self.service.agent_call(principal=principal, profile=profile,
                    session_id=session_id, reference=current['session'], operation='navigate', payload={'url':url})
            return self._run(perform())

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closing = True
            # On failure leave the owner loop alive: an in-flight or uncertain
            # effect must not be represented as successful cleanup.
            for future in self._launches:
                if not future.done():
                    future.result(self.timeout)
            self._run(self.service.shutdown())
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(self.timeout)
            if self.thread.is_alive():
                raise RuntimeError('browser_cleanup_unknown')
            self.loop.close()
            self._closed = True


def meeting_options(enterprise, *, audio=None):
    """Options for an already-bound MimiEnterprise; no grant creation occurs.

    Caller must install and renew the exact grants from a trusted user operation.
    Optional audio is the existing meeting-audio call(operation, args, auth) port.
    """
    if enterprise.core is None or enterprise.app is None:
        raise ValueError('bound_enterprise_required')
    if audio is not None and not callable(getattr(audio, 'call', None)):
        raise ValueError('invalid_audio_port')
    services = {'enterprise_meetings': {'client':enterprise.client,
                'selectors': {(enterprise.principal, enterprise.profile): 'live-owner'}}}
    if audio is not None:
        services['meeting_audio'] = audio
    return services
