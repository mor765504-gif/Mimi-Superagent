"""Host-bound OAuth. No environment, desktop token, filesystem or network reads."""
from dataclasses import dataclass, field
from collections.abc import Mapping
from types import MappingProxyType
from typing import Protocol
from contextlib import AbstractContextManager
import base64
import hashlib
import math
import secrets
import threading
from urllib.parse import urlsplit, urlunsplit, parse_qs, urlencode

from adapters.capability_contracts import CapabilityResult

SCOPE_READ = 'user.localassistant.readable'
SCOPE_INVOKE = 'user.localassistant.invokable'
AUTHORIZATION_TTL = 600


class AuthorizationError(ValueError):
    """Sanitized authorization failure; never carries provider exception text."""


@dataclass(frozen=True, repr=False)
class WorkBuddyBinding:
    client_id: str
    redirect_uri: str
    explicit_scopes: frozenset
    token_store_ref: str
    credential_ref: str
    authorize_url: str
    token_url: str
    endpoints: Mapping
    pkce_supported: bool

    def __post_init__(self):
        object.__setattr__(self, 'explicit_scopes', frozenset(self.explicit_scopes))
        object.__setattr__(self, 'endpoints', MappingProxyType(dict(self.endpoints)))
        if type(self.pkce_supported) is not bool:
            raise ValueError('invalid host binding')

    def __repr__(self):
        return 'WorkBuddyBinding(<host-owned>)'


@dataclass(frozen=True)
class AuthorizationRequest:
    url: str = field(repr=False)
    state: str = field(repr=False)


@dataclass(frozen=True, repr=False)
class PendingAuthorization:
    redirect_uri: str
    scopes: frozenset
    created_at: float
    ttl: float
    binding_key: tuple
    verifier: str | None = None


@dataclass(frozen=True, repr=False)
class TokenRecord:
    access_token: str
    refresh_token: str | None
    granted_scopes: frozenset
    expires_at: float | None
    revoked: bool = False

    def __post_init__(self):
        object.__setattr__(self, 'granted_scopes', frozenset(self.granted_scopes))

    def __repr__(self):
        return 'TokenRecord(<private>)'


class StateStorePort(Protocol):
    def put(self, state: str, pending: PendingAuthorization) -> None: ...
    def consume(self, state: str) -> PendingAuthorization | None: ...


class TokenStorePort(Protocol):
    def exclusive(self, ref: str) -> AbstractContextManager: ...
    def load(self, ref: str) -> TokenRecord | None: ...
    def save(self, ref: str, token: TokenRecord) -> None: ...


def _result(status, gap=None, data=None):
    return CapabilityResult(status, data, (), (gap,) if gap else (), (), None)


def _https_url(value):
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == 'https' and parsed.hostname and parsed.username is None
                 and parsed.password is None and not parsed.fragment)
        parsed.port
        return bool(valid)
    except (TypeError, ValueError):
        return False


def _redirect_key(value):
    if not _https_url(value):
        raise AuthorizationError('invalid redirect')
    parsed = urlsplit(value)
    return parsed.scheme, parsed.hostname, parsed.port, parsed.path


def _binding_key(binding):
    return (binding.client_id, binding.redirect_uri, binding.token_store_ref,
            binding.credential_ref, binding.authorize_url, binding.token_url, binding.pkce_supported)


def _oauth_parameters(binding, scopes, state, verifier):
    """OAuth standard candidates; AUTH-4 must confirm platform compatibility."""
    parameters = dict(response_type='code', client_id=binding.client_id,
                      redirect_uri=binding.redirect_uri, scope=' '.join(sorted(scopes)), state=state)
    if verifier is not None:
        digest = hashlib.sha256(verifier.encode('ascii')).digest()
        parameters.update(code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip('='),
                          code_challenge_method='S256')
    return parameters


def begin_authorization(binding, *, scopes=None, state_store, clock, rng=secrets.token_bytes,
                        allow_invokable=False, ttl=AUTHORIZATION_TTL):
    scopes = frozenset((SCOPE_READ,) if scopes is None else scopes)
    if (scopes not in (frozenset((SCOPE_READ,)), frozenset((SCOPE_INVOKE,)))
            or not scopes <= binding.explicit_scopes
            or (SCOPE_INVOKE in scopes and allow_invokable is not True)):
        raise AuthorizationError('scope upgrade requires explicit host authorization')
    if (not _https_url(binding.authorize_url) or not _https_url(binding.token_url)
            or not binding.client_id or not binding.token_store_ref or not binding.credential_ref):
        raise AuthorizationError('authorization binding unavailable')
    _redirect_key(binding.redirect_uri)
    if urlsplit(binding.redirect_uri).query:
        raise AuthorizationError('redirect query must be empty')
    if type(ttl) not in (int, float) or not math.isfinite(ttl) or ttl <= 0:
        raise AuthorizationError('invalid state lifetime')
    def random_value():
        value = rng(32)
        if not isinstance(value, bytes) or len(value) < 32:
            raise AuthorizationError('insufficient state entropy')
        return base64.urlsafe_b64encode(value).decode().rstrip('=')
    state = random_value()
    verifier = random_value() if binding.pkce_supported else None
    pending = PendingAuthorization(binding.redirect_uri, scopes, clock(), ttl, _binding_key(binding), verifier)
    parameters = _oauth_parameters(binding, scopes, state, verifier)
    parsed = urlsplit(binding.authorize_url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if set(query) & set(parameters):
        raise AuthorizationError('ambiguous authorization parameters')
    query.update({key: [value] for key, value in parameters.items()})
    url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query, doseq=True), ''))
    try:
        state_store.put(state, pending)
    except Exception:
        raise AuthorizationError('authorization state unavailable') from None
    return AuthorizationRequest(url, state)


def _parse_token(payload, clock, *, previous=None):
    # These are internal normalized OAuth fields supplied by the host decoder.
    if not isinstance(payload, Mapping) or payload.get('error'):
        raise AuthorizationError('needs_authorization')
    access = payload.get('access_token')
    refresh = payload.get('refresh_token', previous.refresh_token if previous else None)
    if not isinstance(access, str) or not access or (refresh is not None and not isinstance(refresh, str)):
        raise AuthorizationError('invalid token response')
    scope = payload.get('scope')
    if scope is None and previous is not None:
        scopes = previous.granted_scopes
    elif isinstance(scope, str):
        scopes = frozenset(scope.split())
    else:
        # No granted-scope evidence does not grant the requested scopes.
        scopes = frozenset()
    duration = payload.get('expires_in')
    if duration is not None and (type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0):
        raise AuthorizationError('invalid token lifetime')
    expiry = None if duration is None else clock() + duration
    return TokenRecord(access, refresh, scopes, expiry)


def _exchange(binding, transport, secret_reader, parameters):
    endpoint = binding.endpoints.get('token')
    if endpoint is None or endpoint.url != binding.token_url or not _https_url(binding.token_url):
        raise AuthorizationError('token endpoint unavailable')
    try:
        secret = secret_reader(binding.credential_ref)
        response = transport.request(endpoint.method, binding.token_url, headers={},
                                     data=endpoint.encode(dict(parameters, client_id=binding.client_id,
                                                               client_secret=secret)))
        payload = endpoint.decode(response.body)
        if isinstance(payload, Mapping) and str(payload.get('error', '')).startswith('invalid_grant'):
            return payload, secret  # Manager persists revocation, including HTTP 400.
        if response.status_code < 200 or response.status_code >= 300:
            raise AuthorizationError('needs_authorization')
        return payload, secret
    except Exception:
        raise AuthorizationError('token exchange unavailable') from None


def complete_authorization(binding, callback_url, *, state_store, transport, token_store, secret_reader, clock):
    try:
        parsed = urlsplit(callback_url)
        parameters = parse_qs(parsed.query, keep_blank_values=True)
        if any(len(value) != 1 for value in parameters.values()):
            raise AuthorizationError('ambiguous callback')
        state = parameters.get('state', [''])[0]
        if not state:
            raise AuthorizationError('missing state')
        pending = state_store.consume(state)  # Atomic consume, including rejected callbacks.
        if (pending is None or pending.binding_key != _binding_key(binding)
                or _redirect_key(callback_url) != _redirect_key(pending.redirect_uri)
                or clock() < pending.created_at or clock() >= pending.created_at + pending.ttl):
            raise AuthorizationError('invalid authorization state')
        if 'error' in parameters:
            raise AuthorizationError('authorization denied')
        code = parameters.get('code', [''])[0]
        if not code:
            raise AuthorizationError('missing code')
        exchange = dict(grant_type='authorization_code', code=code, redirect_uri=pending.redirect_uri)
        if pending.verifier is not None:
            exchange['code_verifier'] = pending.verifier
        with token_store.exclusive(binding.token_store_ref):
            payload, _ = _exchange(binding, transport, secret_reader, exchange)
            record = _parse_token(payload, clock)
            token_store.save(binding.token_store_ref, record)
        return _result('ok', data={'granted_scopes': sorted(record.granted_scopes), 'expires_at': record.expires_at})
    except Exception:
        return _result('needs_authorization', 'oauth_authorization_required')


class TokenManager:
    def __init__(self, binding, *, transport, token_store, secret_reader, clock):
        self.binding = binding
        self._transport, self._store = transport, token_store
        self._secret_reader, self._clock = secret_reader, clock
        self._lock = threading.Lock()
        self._sensitive = set()

    def __repr__(self):
        return 'TokenManager(<private>)'

    def _remember(self, record):
        self._sensitive.update(value for value in (record.access_token, record.refresh_token) if value)

    def access_token(self, scope):
        if scope not in (SCOPE_READ, SCOPE_INVOKE) or scope not in self.binding.explicit_scopes:
            raise AuthorizationError('scope unavailable')
        try:
            with self._lock, self._store.exclusive(self.binding.token_store_ref):
                record = self._store.load(self.binding.token_store_ref)
                if record is None or record.revoked or scope not in record.granted_scopes:
                    raise AuthorizationError('needs_authorization')
                self._remember(record)
                if record.expires_at is not None and self._clock() >= record.expires_at:
                    if not record.refresh_token:
                        raise AuthorizationError('needs_authorization')
                    payload, secret = _exchange(self.binding, self._transport, self._secret_reader,
                        dict(grant_type='refresh_token', refresh_token=record.refresh_token))
                    if secret:
                        self._sensitive.add(secret)
                    if str(payload.get('error', '')).startswith('invalid_grant'):
                        from dataclasses import replace
                        self._store.save(self.binding.token_store_ref, replace(record, revoked=True))
                        raise AuthorizationError('needs_authorization')
                    new_record = _parse_token(payload, self._clock, previous=record)
                    self._store.save(self.binding.token_store_ref, new_record)  # Rotation before release.
                    record = new_record
                    self._remember(record)
                    if scope not in record.granted_scopes or (record.expires_at is not None and self._clock() >= record.expires_at):
                        raise AuthorizationError('needs_authorization')
                return record.access_token
        except Exception:
            raise AuthorizationError('needs_authorization') from None

    def public_projection(self, value):
        """Defence in depth after the host's allowlist decoder; no raw provider output."""
        forbidden = ('token', 'secret', 'authorization', 'credential', 'password', 'bearer')
        def clean(item):
            if isinstance(item, Mapping):
                return {key: clean(child) for key, child in item.items()
                        if isinstance(key, str) and not any(part in key.lower() for part in forbidden)}
            if isinstance(item, (tuple, list)):
                return [clean(child) for child in item]
            if isinstance(item, str):
                return '[redacted]' if any(secret in item for secret in self._sensitive) else item
            if item is None or type(item) in (int, float, bool):
                return item
            return None
        with self._lock:
            return clean(value)
