"""On-demand browser control over an injected, atomically fenced authority.

The authority owns session state and must serialize validation, effects and
state transitions across *all* clients. No local state is authoritative.
"""
from __future__ import annotations
from copy import deepcopy
from contextlib import contextmanager
import asyncio
import re
import threading
import time
import uuid
from typing import Protocol, Callable, Any, Awaitable
from urllib.parse import urlsplit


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


def _is_input_validation_transport_error(exc: BaseException) -> bool:
    """Return True for pre-I/O input-validation EnvironmentTransportError(status=400)."""
    if getattr(exc, 'status', None) != 400 or not isinstance(getattr(exc, 'code', None), str):
        return False
    return any(cls.__name__ == 'EnvironmentTransportError' for cls in type(exc).__mro__)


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
                except Exception as exc:
                    if _is_input_validation_transport_error(exc):
                        raise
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


# --- SEAM-05 / VNext17 Seam-4: Mimi Browser Bidirectional Handoff, Pause/Resume & Secret Redaction ---

MIMI_BROWSER_APP = 'mimi_browser'
HANDOFF_BROWSER_APP = MIMI_BROWSER_APP
HANDOFF_REASONS = frozenset({'login', 'mfa', 'payment', 'captcha'})
SENSITIVE_CAPTURE_SIGNALS = frozenset({'sensitive_input_guard', 'vault_reveal', 'payment_handoff'})
USER_TAKEOVER_REASONS = frozenset({'manual'})
ALL_HANDOFF_REASONS = HANDOFF_REASONS | USER_TAKEOVER_REASONS
HANDOFF_STATUSES = frozenset({'waiting_user', 'resumed', 'cancelled'})
HANDOFF_AUTH_STATES = frozenset({'AUTH_REQUIRED', 'AUTHORIZED', 'CANCELLED'})
HANDOFF_INITIATORS = frozenset({'agent', 'user'})
HANDOFF_CONTROL_OWNERS = frozenset({'agent', 'human'})
HANDOFF_CODE_REQUIRED = 'HANDOFF_REQUIRED'
HANDOFF_CODE_RESUMED = 'HANDOFF_RESUMED'
HANDOFF_CODE_CANCELLED = 'HANDOFF_CANCELLED'
UI_CONTRACT = 'mimi-ui/1'
REDACTED_VALUE = '[REDACTED]'

_SAFE_METADATA_KEYS = frozenset({
    'handoff_id', 'browser_app', 'session_id', 'reason', 'target_url_origin',
    'status', 'code', 'auth_state', 'provider_id', 'receipt_ref',
    'manual_fallback_url', 'contract', 'type', 'message_id', 'run_id',
    'state_revision', 'paused', 'bundle_id', 'seam04_state',
    'retry_allowed', 'submit_allowed', 'created_at', 'updated_at',
    'environment_id', 'initiated_by', 'control_owner', 'generation',
    'screenshot_blocked', 'human_takeover_active',
})

_SENSITIVE_KEY_TOKENS = frozenset({
    'password', 'passwd', 'pwd', 'secret', 'secrets', 'token', 'tokens',
    'otp', 'totp', 'mfa', 'pin', 'passcode', 'verification_code',
    'cookie', 'cookies', 'set_cookie', 'authorization', 'auth_header',
    'auth_headers', 'api_key', 'apikey', 'bearer', 'csrf', 'session_token',
    'card', 'card_number', 'cardnumber', 'pan', 'cvv', 'cvc', 'csc',
    'expiry', 'exp_month', 'exp_year', 'iban', 'routing_number',
    'account_number', 'payment_input', 'payment_inputs', 'payment_secret',
    'payment_secrets', 'payment_method', 'credential', 'credentials',
})

_KEY_SPLIT_RE = re.compile(r'[^a-z0-9]+')
_AUTH_SCHEME_RE = re.compile(r'(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}')
_HEADER_SECRET_RE = re.compile(r'(?im)\b(authorization|cookie|set-cookie|x-api-key)\s*:\s*[^\r\n,;]+')
_KV_SECRET_RE = re.compile(
    r'(?i)\b(password|passwd|pwd|otp|totp|passcode|token|secret|api_key|apikey|'
    r'cookie|authorization|cvv|cvc|card_number|cardnumber|pin)\s*[:=]\s*([^\s,&;"\'\n]+)'
)
_CARD_DIGITS_RE = re.compile(r'\b(?:\d[ -]*?){13,19}\b')


def _is_sensitive_key(key: str) -> bool:
    low = key.strip().lower()
    if low in _SAFE_METADATA_KEYS:
        return False
    norm = low.replace('-', '_')
    if norm in _SENSITIVE_KEY_TOKENS:
        return True
    tokens = [tok for tok in _KEY_SPLIT_RE.split(norm) if tok]
    if any(tok in _SENSITIVE_KEY_TOKENS for tok in tokens):
        # Allow explicit non-secret handoff metadata keys such as payment reason if ever passed.
        return True
    return False


def redact_sensitive_value(text: str) -> str:
    """Scrub bearer tokens, cookies, auth headers, OTPs, passwords, and payment digits."""
    if not isinstance(text, str):
        return text
    cleaned = _HEADER_SECRET_RE.sub(lambda m: f'{m.group(1)}: {REDACTED_VALUE}', text)
    cleaned = _AUTH_SCHEME_RE.sub(lambda m: f'{m.group(1)} {REDACTED_VALUE}', cleaned)
    cleaned = _KV_SECRET_RE.sub(lambda m: f'{m.group(1)}={REDACTED_VALUE}', cleaned)
    cleaned = _CARD_DIGITS_RE.sub(REDACTED_VALUE, cleaned)
    return cleaned


def redact_sensitive_data(value: Any) -> Any:
    """Recursively redact/strip sensitive fields and secret substrings."""
    if isinstance(value, dict):
        sanitized = {}
        for raw_key, raw_val in value.items():
            key = str(raw_key)
            if _is_sensitive_key(key):
                sanitized[key] = REDACTED_VALUE
            else:
                sanitized[key] = redact_sensitive_data(raw_val)
        return sanitized
    if isinstance(value, list):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_sensitive_data(item) for item in value)
    if isinstance(value, str):
        return redact_sensitive_value(value)
    return value


def sanitize_url_origin(url: str) -> str:
    """Extract only scheme://host[:port], stripping userinfo, path, query, and fragments."""
    if not isinstance(url, str):
        raise ValueError('invalid_target_url')
    raw = url.strip()
    if not raw or any(ord(ch) < 32 for ch in raw):
        raise ValueError('invalid_target_url')
    parsed = urlsplit(raw)
    scheme = (parsed.scheme or '').lower()
    if not scheme:
        raise ValueError('invalid_target_url')
    if scheme == 'file':
        return 'file://local'
    if scheme == 'about':
        return 'about:blank'
    if scheme not in ('http', 'https'):
        raise ValueError('unsupported_target_url_scheme')
    hostname = parsed.hostname
    if not hostname:
        raise ValueError('invalid_target_url')
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('invalid_target_url') from exc
    host_repr = f'[{hostname}]' if ':' in hostname else hostname.lower()
    if port is not None:
        return f'{scheme}://{host_repr}:{port}'
    return f'{scheme}://{host_repr}'


def classify_handoff_gate(
    *,
    url: str = '',
    title: str = '',
    body_text: str = '',
    has_password_field: bool = False,
    has_payment_field: bool = False,
    has_captcha: bool = False,
    has_mfa: bool = False,
) -> str | None:
    """Classify whether a browser state hits a SEAM-05 human handoff gate."""
    if has_captcha:
        return 'captcha'
    if has_mfa:
        return 'mfa'
    if has_payment_field:
        return 'payment'
    if has_password_field:
        return 'login'

    parsed_path = ''
    if isinstance(url, str) and url.strip():
        try:
            parsed = urlsplit(url.strip())
            parsed_path = f'{parsed.path or ""} {parsed.query or ""}'.lower()
        except ValueError:
            parsed_path = ''
    haystack = ' '.join(
        part.lower() for part in (parsed_path, title or '', body_text or '') if isinstance(part, str)
    )
    if not haystack.strip():
        return None
    if any(tok in haystack for tok in (
        'captcha', 'recaptcha', 'hcaptcha', 'turnstile', 'verify you are human', 'anti-bot',
    )):
        return 'captcha'
    if any(tok in haystack for tok in (
        'two-factor', '2fa', 'mfa', 'one-time passcode', 'verification code', 'totp', 'enter otp',
    )):
        return 'mfa'
    if any(tok in haystack for tok in (
        '/checkout', '/payment', '/billing', 'credit card', 'card number', 'cvv', 'place order', 'pay now',
    )):
        return 'payment'
    if any(tok in haystack for tok in (
        '/login', '/signin', '/sign-in', '/auth', '/oauth/authorize', 'sign in', 'log in', 'password',
    )):
        return 'login'
    return None


def _valid_handoff_text(value: Any, *, field: str) -> str:
    if type(value) is not str or not value.strip() or value != value.strip() or len(value) > 256 or '\x00' in value:
        raise ValueError(f'invalid_{field}')
    return value


class HandoffCoordinator:
    """SEAM-05 / VNext17 Seam-4 bidirectional browser handoff, takeover visibility & auth state."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        readiness_check: Callable[[str, dict], bool | dict] | None = None,
        event_sink: Callable[[dict], None] | None = None,
        browser_app: str = HANDOFF_BROWSER_APP,
    ):
        self._lock = threading.RLock()
        self._clock = clock
        self._readiness_check = readiness_check
        self._event_sink = event_sink
        self._browser_app = str(browser_app or HANDOFF_BROWSER_APP)
        self._handoffs: dict[str, dict] = {}
        self._session_handoffs: dict[str, list[str]] = {}
        self._provider_auth: dict[str, dict] = {}
        self._control_states: dict[str, dict] = {}
        self._events: list[dict] = []
        self._capture_pauses: dict[str, tuple[str | None, str]] = {}

    def pause_sensitive_capture(self, reason: str, *, session_id: str | None = None) -> str:
        """Hold capture for one session, or for all sessions when the host has no session ID."""
        if reason not in SENSITIVE_CAPTURE_SIGNALS:
            raise ValueError('invalid_capture_pause_signal')
        if session_id is not None:
            _valid_handoff_text(session_id, field='session_id')
        with self._lock:
            token = uuid.uuid4().hex
            self._capture_pauses[token] = (session_id, reason)
            return token

    def release_sensitive_capture(self, token: str) -> None:
        with self._lock:
            self._capture_pauses.pop(token, None)

    @contextmanager
    def sensitive_input_guard(self, *, session_id: str | None = None, reason: str = 'sensitive_input_guard'):
        token = self.pause_sensitive_capture(reason, session_id=session_id)
        try:
            yield
        finally:
            self.release_sensitive_capture(token)

    def is_sensitive_capture_paused(self, session_id: str) -> bool:
        with self._lock:
            return any(sid is None or sid == session_id for sid, _ in self._capture_pauses.values())

    def _emit_event(
        self,
        record: dict,
        *,
        message_id: str,
        run_id: str,
        state_revision: str,
    ) -> dict:
        payload = {
            'handoff_id': record['handoff_id'],
            'browser_app': HANDOFF_BROWSER_APP,
            'session_id': record['session_id'],
            'reason': record['reason'],
            'target_url_origin': record['target_url_origin'],
            'status': record['status'],
            'code': record['code'],
            'auth_state': record['auth_state'],
            'initiated_by': record.get('initiated_by', 'agent'),
            'control_owner': record.get('control_owner', 'human' if record['status'] == 'waiting_user' else 'agent'),
        }
        if record.get('provider_id'):
            payload['provider_id'] = record['provider_id']
        if record.get('environment_id'):
            payload['environment_id'] = record['environment_id']
        event = redact_sensitive_data({
            'contract': UI_CONTRACT,
            'type': 'browser.handoff',
            'session_id': record['session_id'],
            'message_id': str(message_id),
            'run_id': str(run_id),
            'state_revision': str(state_revision),
            'payload': payload,
        })
        self._events.append(deepcopy(event))
        if len(self._events) > 256:
            del self._events[:-256]
        if callable(self._event_sink):
            self._event_sink(deepcopy(event))
        return event

    def record_takeover_control(
        self,
        session_id: str,
        *,
        control_owner: str,
        generation: int | None = None,
        environment_id: str | None = None,
        initiated_by: str = 'user',
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """Record live C-B takeover/release ownership so both UI and agent observe control state."""
        sid = _valid_handoff_text(session_id, field='session_id')
        if control_owner not in HANDOFF_CONTROL_OWNERS:
            raise ValueError('invalid_control_owner')
        if initiated_by not in HANDOFF_INITIATORS:
            raise ValueError('invalid_initiated_by')
        now = float(self._clock())
        with self._lock:
            entry = {
                'session_id': sid,
                'browser_app': HANDOFF_BROWSER_APP,
                'control_owner': control_owner,
                'human_takeover_active': control_owner == 'human',
                'generation': generation,
                'environment_id': environment_id,
                'initiated_by': initiated_by,
                'updated_at': now,
            }
            self._control_states[sid] = entry
            event = redact_sensitive_data({
                'contract': UI_CONTRACT,
                'type': 'browser.control',
                'session_id': sid,
                'message_id': str(message_id),
                'run_id': str(run_id),
                'state_revision': str(state_revision),
                'payload': deepcopy(entry),
            })
            self._events.append(deepcopy(event))
            if len(self._events) > 256:
                del self._events[:-256]
            if callable(self._event_sink):
                self._event_sink(deepcopy(event))
            return deepcopy(entry)

    def _update_provider_auth(self, record: dict) -> None:
        provider_id = record.get('provider_id')
        if not provider_id:
            return
        auth_state = record['auth_state']
        seam04_state = 'AUTH_REQUIRED' if auth_state == 'CANCELLED' else auth_state
        entry = {
            'provider_id': provider_id,
            'state': seam04_state,
            'auth_state': auth_state,
            'browser_app': HANDOFF_BROWSER_APP,
            'session_id': record['session_id'],
            'handoff_id': record['handoff_id'],
            'receipt_ref': record.get('receipt_ref'),
            'manual_fallback_url': record['target_url_origin'],
            'last_verified_at': record['updated_at'] if auth_state == 'AUTHORIZED' else None,
        }
        self._provider_auth[provider_id] = entry

    def request_handoff(
        self,
        *,
        session_id: str,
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
        sid = _valid_handoff_text(session_id, field='session_id')
        if reason not in ALL_HANDOFF_REASONS:
            raise ValueError('invalid_handoff_reason')
        origin = sanitize_url_origin(target_url)
        clean_provider = _valid_handoff_text(provider_id, field='provider_id') if provider_id is not None else None
        clean_env = _valid_handoff_text(environment_id, field='environment_id') if environment_id is not None else None
        initiator = initiated_by if initiated_by is not None else ('user' if reason in USER_TAKEOVER_REASONS else 'agent')
        if initiator not in HANDOFF_INITIATORS:
            raise ValueError('invalid_initiated_by')
        sanitized_details = redact_sensitive_data(details) if isinstance(details, dict) else {}
        now = float(self._clock())
        handoff_id = 'hoff_' + uuid.uuid4().hex[:16]

        with self._lock:
            record = {
                'handoff_id': handoff_id,
                'browser_app': HANDOFF_BROWSER_APP,
                'session_id': sid,
                'reason': reason,
                'target_url_origin': origin,
                'status': 'waiting_user',
                'code': HANDOFF_CODE_REQUIRED,
                'auth_state': 'AUTH_REQUIRED',
                'paused': True,
                'initiated_by': initiator,
                'control_owner': 'human',
                'screenshot_blocked': reason in HANDOFF_REASONS,
                'provider_id': clean_provider,
                'environment_id': clean_env,
                'receipt_ref': None,
                'retry_allowed': False,
                'submit_allowed': False,
                'details': sanitized_details,
                'created_at': now,
                'updated_at': now,
            }
            self._handoffs[handoff_id] = record
            self._session_handoffs.setdefault(sid, []).append(handoff_id)
            self._control_states[sid] = {
                'session_id': sid,
                'browser_app': HANDOFF_BROWSER_APP,
                'control_owner': 'human',
                'human_takeover_active': True,
                'generation': self._control_states.get(sid, {}).get('generation'),
                'environment_id': clean_env or self._control_states.get(sid, {}).get('environment_id'),
                'initiated_by': initiator,
                'updated_at': now,
            }
            self._update_provider_auth(record)
            event = self._emit_event(
                record,
                message_id=message_id,
                run_id=run_id,
                state_revision=state_revision,
            )
            out = deepcopy(record)
            out['event'] = event
            return out

    def request_user_takeover(
        self,
        *,
        session_id: str,
        target_url: str = 'about:blank',
        environment_id: str | None = None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        """User-initiated bidirectional takeover: pauses agent and marks human control."""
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
        session_ready: Callable[[str, dict], bool | dict] | None = None,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        hid = _valid_handoff_text(handoff_id, field='handoff_id')
        with self._lock:
            record = self._handoffs.get(hid)
            if record is None:
                raise ValueError('handoff_not_found')
            if record['status'] == 'cancelled':
                raise RuntimeError('handoff_cancelled')
            if record['status'] == 'resumed':
                raise RuntimeError('handoff_already_resumed')
            if user_confirmed is not True:
                raise PermissionError('explicit_user_confirmation_required')

            checker = session_ready if session_ready is not None else self._readiness_check
            if checker is not None:
                verdict = checker(record['session_id'], deepcopy(record))
                if isinstance(verdict, dict):
                    ready = (
                        verdict.get('ready') is True
                        and verdict.get('closed') is not True
                        and verdict.get('status') != 'unknown'
                    )
                else:
                    ready = verdict is True
                if not ready:
                    raise RuntimeError('browser_session_not_ready')

            now = float(self._clock())
            record['status'] = 'resumed'
            record['code'] = HANDOFF_CODE_RESUMED
            record['auth_state'] = 'AUTHORIZED'
            record['paused'] = False
            record['control_owner'] = 'agent'
            record['screenshot_blocked'] = False
            record['receipt_ref'] = f'handoff:{hid}'
            record['updated_at'] = now
            sid = record['session_id']
            if not self.is_session_paused(sid):
                self._control_states[sid] = {
                    'session_id': sid,
                    'browser_app': HANDOFF_BROWSER_APP,
                    'control_owner': 'agent',
                    'human_takeover_active': False,
                    'generation': self._control_states.get(sid, {}).get('generation'),
                    'environment_id': record.get('environment_id') or self._control_states.get(sid, {}).get('environment_id'),
                    'initiated_by': 'user',
                    'updated_at': now,
                }
            self._update_provider_auth(record)
            event = self._emit_event(
                record,
                message_id=message_id,
                run_id=run_id,
                state_revision=state_revision,
            )
            out = deepcopy(record)
            out['event'] = event
            return out

    def cancel_handoff(
        self,
        handoff_id: str,
        *,
        message_id: str = 'msg-0',
        run_id: str = 'run-0',
        state_revision: str = '0',
    ) -> dict:
        hid = _valid_handoff_text(handoff_id, field='handoff_id')
        with self._lock:
            record = self._handoffs.get(hid)
            if record is None:
                raise ValueError('handoff_not_found')
            if record['status'] == 'resumed':
                raise RuntimeError('handoff_already_resumed')
            if record['status'] == 'cancelled':
                out = deepcopy(record)
                out['event'] = self._emit_event(
                    record,
                    message_id=message_id,
                    run_id=run_id,
                    state_revision=state_revision,
                )
                return out

            now = float(self._clock())
            record['status'] = 'cancelled'
            record['code'] = HANDOFF_CODE_CANCELLED
            record['auth_state'] = 'CANCELLED'
            record['paused'] = False
            record['control_owner'] = 'agent'
            record['screenshot_blocked'] = False
            record['retry_allowed'] = False
            record['submit_allowed'] = False
            record['updated_at'] = now
            sid = record['session_id']
            if not self.is_session_paused(sid):
                self._control_states[sid] = {
                    'session_id': sid,
                    'browser_app': HANDOFF_BROWSER_APP,
                    'control_owner': 'agent',
                    'human_takeover_active': False,
                    'generation': self._control_states.get(sid, {}).get('generation'),
                    'environment_id': record.get('environment_id') or self._control_states.get(sid, {}).get('environment_id'),
                    'initiated_by': 'user',
                    'updated_at': now,
                }
            self._update_provider_auth(record)
            event = self._emit_event(
                record,
                message_id=message_id,
                run_id=run_id,
                state_revision=state_revision,
            )
            out = deepcopy(record)
            out['event'] = event
            return out

    def is_session_paused(self, session_id: str) -> bool:
        with self._lock:
            ids = self._session_handoffs.get(session_id, ())
            return any(self._handoffs[hid]['status'] == 'waiting_user' for hid in ids if hid in self._handoffs)

    def is_screenshot_blocked(self, session_id: str) -> bool:
        """Block screenshot capture whenever user is handling a sensitive gated handoff."""
        with self._lock:
            if self.is_sensitive_capture_paused(session_id):
                return True
            ids = self._session_handoffs.get(session_id, ())
            return any(
                self._handoffs[hid]['status'] == 'waiting_user'
                and self._handoffs[hid].get('screenshot_blocked', True)
                for hid in ids
                if hid in self._handoffs
            )

    def active_handoff(self, session_id: str) -> dict | None:
        with self._lock:
            for hid in reversed(self._session_handoffs.get(session_id, ())):
                rec = self._handoffs.get(hid)
                if rec and rec['status'] == 'waiting_user':
                    return deepcopy(rec)
            return None

    def get_handoff(self, handoff_id: str) -> dict | None:
        with self._lock:
            rec = self._handoffs.get(handoff_id)
            return deepcopy(rec) if rec is not None else None

    def session_status(self, session_id: str) -> dict:
        with self._lock:
            ids = self._session_handoffs.get(session_id, ())
            latest = self._handoffs.get(ids[-1]) if ids else None
            paused = self.is_session_paused(session_id)
            ctrl = self._control_states.get(session_id)
            control_owner = 'human' if paused else (ctrl['control_owner'] if ctrl else 'agent')
            if latest is None:
                return {
                    'session_id': session_id,
                    'browser_app': HANDOFF_BROWSER_APP,
                    'paused': False,
                    'status': 'idle',
                    'auth_state': 'UNCONFIGURED',
                    'control_owner': control_owner,
                    'human_takeover_active': control_owner == 'human',
                    'environment_id': ctrl.get('environment_id') if ctrl else None,
                    'active_handoff': None,
                }
            return {
                'session_id': session_id,
                'browser_app': HANDOFF_BROWSER_APP,
                'paused': paused,
                'status': latest['status'],
                'code': latest['code'],
                'auth_state': latest['auth_state'],
                'control_owner': control_owner,
                'human_takeover_active': control_owner == 'human',
                'environment_id': latest.get('environment_id') or (ctrl.get('environment_id') if ctrl else None),
                'active_handoff': self.active_handoff(session_id),
            }

    def auth_status(self, provider_id: str | None = None, *, session_id: str | None = None) -> dict:
        """Return SEAM-04 compatible auth coordination state without secrets."""
        with self._lock:
            if provider_id is not None and provider_id in self._provider_auth:
                return deepcopy(self._provider_auth[provider_id])
            if session_id is not None:
                status = self.session_status(session_id)
                auth_state = status['auth_state']
                seam04_state = 'AUTH_REQUIRED' if auth_state == 'CANCELLED' else auth_state
                return {
                    'provider_id': provider_id,
                    'state': seam04_state,
                    'auth_state': auth_state,
                    'browser_app': HANDOFF_BROWSER_APP,
                    'session_id': session_id,
                    'handoff_id': status['active_handoff']['handoff_id'] if status['active_handoff'] else None,
                    'receipt_ref': None,
                    'manual_fallback_url': (
                        status['active_handoff']['target_url_origin'] if status['active_handoff'] else None
                    ),
                    'last_verified_at': None,
                }
            return {
                'provider_id': provider_id,
                'state': 'UNCONFIGURED',
                'auth_state': 'UNCONFIGURED',
                'browser_app': HANDOFF_BROWSER_APP,
                'session_id': session_id,
                'handoff_id': None,
                'receipt_ref': None,
                'manual_fallback_url': None,
                'last_verified_at': None,
            }

    def seam04_auth_records(self) -> dict[str, dict]:
        """Return provider auth map suitable for SEAM-04 build_capability_catalog(..., auth_statuses=...)."""
        with self._lock:
            return {
                pid: {
                    'state': rec['state'],
                    'receipt_ref': rec.get('receipt_ref'),
                    'last_verified_at': rec.get('last_verified_at'),
                }
                for pid, rec in self._provider_auth.items()
            }

    def drain_events(self) -> list[dict]:
        with self._lock:
            drained = deepcopy(self._events)
            self._events.clear()
            return drained

    @property
    def events(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._events)
