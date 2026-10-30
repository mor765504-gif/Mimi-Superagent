"""On-demand browser control over an injected, atomically fenced authority.

The authority owns session state and must serialize validation, effects and
state transitions across *all* clients. No local state is authoritative.
"""
from __future__ import annotations
from copy import deepcopy
import asyncio
from typing import Protocol, Callable, Any, Awaitable


class SessionAuthority(Protocol):
    def execute(self, request: dict, effect: Callable[[], Any] | None = None) -> tuple[dict, Any]:
        """Atomically check the C-B request, execute effect if permitted, and
        commit its transition. Return the C-B result and effect value. A failed
        effect must not commit a transition. Never invoke effect on denial or a
        stale request. This guarantee must include other input consumers.
        """
        ...


class BrowserPort(Protocol):
    def capture(self, session: dict) -> Any: ...
    def input(self, session: dict, event: Any) -> Any: ...


class Takeover:
    def __init__(self, authority: SessionAuthority, browser: BrowserPort):
        self.authority = authority
        self.browser = browser

    def _execute(self, operation, actor, session, effect=None):
        request = {'operation': operation, 'actor': actor,
                   'session': deepcopy(session), 'closed': False}
        return self.authority.execute(request, effect)

    def preview(self, actor, session):
        """Capture a single frame on demand; no background streaming."""
        return self._execute('observe', actor, session,
                             lambda: self.browser.capture(deepcopy(session)))

    def takeover(self, actor, session):
        return self._execute('takeover', actor, session)[0]

    def input(self, actor, session, event):
        return self._execute('input', actor, session,
                             lambda: self.browser.input(deepcopy(session), event))

    def release(self, actor, session):
        return self._execute('release', actor, session)[0]

    def disconnect(self, actor, session):
        """Release only the exact generation owned by this connection.

        Repeated or delayed disconnects must be rejected by the authority as
        stale, so they cannot release a later owner's session.
        """
        return self.release(actor, session)


class AsyncSessionAuthority(Protocol):
    async def execute(self, request: dict, effect: Callable[[], Awaitable[Any]] | None = None) -> tuple[dict, Any]:
        """Fence and await the effect in the same serialized authority operation.

        Return a C-B result bound to request. Denied or stale operations must
        never run effect. All input consumers must share this fencing boundary.
        An effect that partially fails, especially close, may have an unknown
        outcome and must be reconciled by the authority, not blindly retried.
        """
        ...


class AtomicSessionAuthority:
    """Single-event-loop C-B executor for one engine and all of its consumers.

    This is process-local: the host must route every engine effect through this
    instance and prevent direct engine access. It is not a distributed lock or
    a protected controller binding. Unknown effects require external recovery.
    """
    def __init__(self, session, engine, validate_request, validate_result, version):
        self._session = deepcopy(session)
        self.engine = engine
        self._validate_request = validate_request
        self._validate_result = validate_result
        self._version = version
        self._closed = False
        self._unknown = False
        self._lock = asyncio.Lock()
        validate_request(dict(operation='observe', actor=session['identity'],
                              session=deepcopy(session), closed=False))

    async def query(self):
        """Return last confirmed state, explicitly distinguishing uncertainty."""
        async with self._lock:
            return dict(session=deepcopy(self._session), closed=self._closed,
                        status='unknown' if self._unknown else 'confirmed')

    async def execute(self, request, effect=None):
        request = deepcopy(request)
        self._validate_request(request)
        op, actor, ref = request['operation'], request['actor'], request['session']
        if op in ('observe', 'input', 'close') and effect is None:
            raise ValueError('effect required')
        if op in ('takeover', 'release') and effect is not None:
            raise ValueError('unexpected effect')
        async with self._lock:
            outcome, reason, value = 'success', None, None
            if self._unknown:
                outcome, reason = 'unknown', 'unavailable'
            elif ref != self._session or request['closed'] != self._closed:
                outcome, reason = 'failure', 'stale'
            elif self._closed:
                outcome, reason = 'denial', 'closed'
            elif op in ('input', 'release', 'close') and actor != ref['control_owner']:
                outcome, reason = 'denial', 'not_owner'
            elif op == 'takeover' and actor == ref['control_owner']:
                outcome, reason = 'denial', 'already_owner'
            if outcome == 'success' and effect is not None:
                try:
                    value = await effect()
                except asyncio.CancelledError:
                    self._unknown = True
                    raise
                except Exception:
                    self._unknown = True
                    outcome, reason = 'unknown', 'unavailable'
                except BaseException:
                    self._unknown = True
                    raise
            result_ref, result_closed = deepcopy(ref), request['closed']
            if outcome == 'success':
                if op in ('takeover', 'release', 'close'):
                    result_ref['generation'] += 1
                if op == 'takeover':
                    result_ref['control_owner'] = actor
                elif op == 'release':
                    result_ref['control_owner'] = ref['identity']
                elif op == 'close':
                    result_closed = True
            result = dict(version=self._version, request=deepcopy(request), outcome=outcome,
                          reason=reason, session=result_ref, closed=result_closed)
            try:
                self._validate_result(result, request)
            except BaseException:
                if effect is not None and outcome == 'success':
                    self._unknown = True
                raise
            if outcome == 'success':
                self._session, self._closed = deepcopy(result_ref), result_closed
            return result, value


class AsyncTakeover:
    """Bind a single already-created BrowserEngine to one runtime instance."""
    def __init__(self, authority: AsyncSessionAuthority, engine, runtime_instance: str):
        if not isinstance(runtime_instance, str) or not runtime_instance:
            raise ValueError('runtime_instance required')
        if isinstance(authority, AtomicSessionAuthority) and authority.engine is not engine:
            raise ValueError('authority bound to a different engine')
        self.authority = authority
        self.engine = engine
        self.runtime_instance = runtime_instance

    async def _execute(self, operation, actor, session, effect=None):
        snapshot = deepcopy(session)
        if snapshot.get('runtime_instance') != self.runtime_instance:
            raise ValueError('session does not belong to this browser instance')
        request = {'operation': operation, 'actor': actor,
                   'session': snapshot, 'closed': False}
        return await self.authority.execute(request, effect)

    async def preview(self, actor, session):
        return await self._execute('observe', actor, session, self.engine.screenshot)

    async def takeover(self, actor, session):
        return (await self._execute('takeover', actor, session))[0]

    async def click(self, actor, session, x, y):
        return await self._execute('input', actor, session, lambda: self.engine.click(x, y))

    async def key(self, actor, session, key):
        return await self._execute('input', actor, session, lambda: self.engine.key(key))

    async def release(self, actor, session):
        return (await self._execute('release', actor, session))[0]

    async def disconnect(self, actor, session):
        return await self.release(actor, session)

    async def close(self, actor, session):
        return await self._execute('close', actor, session, self.engine.close)
