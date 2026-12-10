"""Scoped Credential & OAuth 2.0 PKCE Broker for V17P-W07.

Security invariants:
- Resolves scoped `credential_ref` handles ONLY at connect/invoke time for the exact bound
  endpoint, scope `(principal, profile, account)`, and active non-revoked generation.
- Raw token values NEVER appear in model context, marketplace responses, UI state payloads,
  receipts, logs, or error strings (enforced via W02 `redact_secrets` + exact-token scrubbing).
- Supports OAuth 2.0 Authorization Code + PKCE (S256), restricted broker token storage,
  automatic expiry detection (`E_AUTH_EXPIRED`), refresh/reauthorization, and immediate
  revocation invalidating cached connection handles before transport (`E_GRANT_REVOKED`).
- Enforces `ui26_connections` `(principal, profile)` scope ownership — refuses sharing a
  runtime/connection handle across profiles or principals.
"""
from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import uuid

from adapters.plugin_gateway.contracts import (
    HostIdentityRef,
    PluginContractError,
    SUPPORTED_AUTH_MODES,
    contains_secret_literal,
    redact_secrets,
    sanitize_error_message,
)
from adapters.plugin_gateway.contracts.manifest import CREDENTIAL_REF_ID_RE
from .revocation import RevocationFence, RevocationReport
from .vault import MimiVault, VaultEntryMetadata, is_vault_handle


def _utc_now(now: str | datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(now.replace("Z", "+00:00"))


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _pkce_s256(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _normalize_endpoint(url: str) -> tuple[str, str, int, str]:
    """Normalize HTTP(S) endpoint URL into (scheme, host_lower, port, path) for strict matching."""
    if not isinstance(url, str) or not url.strip():
        raise PluginContractError("E_BAD_MANIFEST", "Endpoint URL must be a non-empty string")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise PluginContractError("E_BAD_MANIFEST", f"Invalid endpoint URL scheme/host: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise PluginContractError("E_BAD_MANIFEST", "Endpoint URL must not contain embedded credentials")
    if parsed.scheme == "http" and parsed.hostname.lower() not in ("127.0.0.1", "localhost", "::1"):
        raise PluginContractError("E_BAD_MANIFEST", "Plain HTTP is only permitted for loopback endpoints")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    return (parsed.scheme.lower(), parsed.hostname.lower(), port, path)


def _endpoint_matches(target_url: str, allowed_endpoints: tuple[str, ...]) -> bool:
    t_scheme, t_host, t_port, t_path = _normalize_endpoint(target_url)
    for allowed in allowed_endpoints:
        a_scheme, a_host, a_port, a_path = _normalize_endpoint(allowed)
        if (t_scheme, t_host, t_port) != (a_scheme, a_host, a_port):
            continue
        if a_path == "/":
            return True
        if t_path == a_path:
            return True
        prefix = a_path if a_path.endswith("/") else a_path + "/"
        if t_path.startswith(prefix):
            return True
    return False


def validate_profile_scope_ownership(runtimes_by_scope: Mapping[tuple[str, str], Mapping[str, object]]) -> None:
    """Enforce `ui26_connections` scope ownership: refuse sharing mutable runtime objects across (principal, profile)."""
    seen_runtime_ids: set[int] = set()
    for scope, entries in runtimes_by_scope.items():
        if not isinstance(scope, tuple) or len(scope) != 2 or not all(isinstance(x, str) and x.strip() for x in scope):
            raise PluginContractError("E_BAD_MANIFEST", "Runtime scope must be a non-empty (principal, profile) tuple")
        if not isinstance(entries, Mapping):
            raise PluginContractError("E_BAD_MANIFEST", "Scope entries must be a mapping")
        for _, runtime in entries.items():
            rid = id(runtime)
            if rid in seen_runtime_ids:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Shared runtime across (principal, profile) boundaries is strictly forbidden",
                )
            seen_runtime_ids.add(rid)


@dataclass(frozen=True)
class OAuthClientConfig:
    """OAuth 2.0 Authorization Code + PKCE client registration bound to exact resource endpoints."""

    provider: str
    client_id: str
    authorization_endpoint: str
    token_endpoint: str
    redirect_uri: str
    allowed_resource_endpoints: tuple[str, ...]
    scopes: tuple[str, ...] = ()
    auth_mode: str = "oauth"

    def __post_init__(self):
        if isinstance(self.allowed_resource_endpoints, list):
            object.__setattr__(self, "allowed_resource_endpoints", tuple(self.allowed_resource_endpoints))
        if isinstance(self.scopes, list):
            object.__setattr__(self, "scopes", tuple(self.scopes))
        if self.auth_mode != "oauth":
            raise PluginContractError("E_UNSUPPORTED", f"Unsupported OAuth auth_mode {self.auth_mode!r}")
        if not self.provider or not self.client_id:
            raise PluginContractError("E_BAD_MANIFEST", "OAuth provider and client_id are required")
        _normalize_endpoint(self.authorization_endpoint)
        _normalize_endpoint(self.token_endpoint)
        _normalize_endpoint(self.redirect_uri)
        if not self.allowed_resource_endpoints:
            raise PluginContractError("E_BAD_MANIFEST", "allowed_resource_endpoints must be non-empty")
        for ep in self.allowed_resource_endpoints:
            _normalize_endpoint(ep)


@dataclass(frozen=True)
class OAuthAuthorizationRequest:
    """Sanitized PKCE authorization request metadata (NEVER contains code_verifier or secrets)."""

    session_id: str
    ref_id: str
    provider: str
    principal: str
    profile: str
    account: str
    authorization_url: str
    state: str
    code_challenge: str
    code_challenge_method: str
    scopes: tuple[str, ...]
    expires_at: str

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "ref_id": self.ref_id,
            "provider": self.provider,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "authorization_url": self.authorization_url,
            "state": self.state,
            "code_challenge": self.code_challenge,
            "code_challenge_method": self.code_challenge_method,
            "scopes": list(self.scopes),
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class CredentialLeaseMetadata:
    """Sanitized credential metadata safe for UI/receipts/readback (ZERO raw token values)."""

    ref_id: str
    provider: str
    auth_mode: str
    principal: str
    profile: str
    account: str
    installation_id: str
    plugin_id: str
    grant_id: str
    generation: int
    allowed_endpoints: tuple[str, ...]
    scopes: tuple[str, ...]
    issued_at: str
    expires_at: str
    status: str

    def to_dict(self) -> dict:
        return {
            "ref_id": self.ref_id,
            "provider": self.provider,
            "auth_mode": self.auth_mode,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "installation_id": self.installation_id,
            "plugin_id": self.plugin_id,
            "grant_id": self.grant_id,
            "generation": self.generation,
            "allowed_endpoints": list(self.allowed_endpoints),
            "scopes": list(self.scopes),
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "status": self.status,
        }


class _SecretCredentialRecord:
    """Internal restricted broker store record; __repr__ never reveals token values."""

    __slots__ = (
        "ref_id",
        "provider",
        "auth_mode",
        "principal",
        "profile",
        "account",
        "installation_id",
        "plugin_id",
        "grant_id",
        "generation",
        "allowed_endpoints",
        "scopes",
        "token_type",
        "access_token",
        "refresh_token",
        "token_endpoint",
        "client_id",
        "issued_at",
        "expires_at",
        "revoked",
    )

    def __init__(
        self,
        *,
        ref_id: str,
        provider: str,
        auth_mode: str,
        principal: str,
        profile: str,
        account: str,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        allowed_endpoints: tuple[str, ...],
        scopes: tuple[str, ...],
        token_type: str,
        access_token: str,
        refresh_token: str | None,
        token_endpoint: str | None,
        client_id: str | None,
        issued_at: datetime,
        expires_at: datetime,
    ):
        self.ref_id = ref_id
        self.provider = provider
        self.auth_mode = auth_mode
        self.principal = principal
        self.profile = profile
        self.account = account
        self.installation_id = installation_id
        self.plugin_id = plugin_id
        self.grant_id = grant_id
        self.generation = generation
        self.allowed_endpoints = allowed_endpoints
        self.scopes = scopes
        self.token_type = token_type
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.token_endpoint = token_endpoint
        self.client_id = client_id
        self.issued_at = issued_at
        self.expires_at = expires_at
        self.revoked = False

    def __repr__(self) -> str:
        return (
            f"<SecretCredentialRecord ref_id={self.ref_id!r} "
            f"scope=({self.principal!r},{self.profile!r},{self.account!r}) "
            f"grant_id={self.grant_id!r} gen={self.generation} revoked={self.revoked}>"
        )

    def metadata(self, now_dt: datetime) -> CredentialLeaseMetadata:
        if self.revoked:
            status = "revoked"
        elif now_dt >= self.expires_at:
            status = "expired"
        else:
            status = "authorized"
        return CredentialLeaseMetadata(
            ref_id=self.ref_id,
            provider=self.provider,
            auth_mode=self.auth_mode,
            principal=self.principal,
            profile=self.profile,
            account=self.account,
            installation_id=self.installation_id,
            plugin_id=self.plugin_id,
            grant_id=self.grant_id,
            generation=self.generation,
            allowed_endpoints=self.allowed_endpoints,
            scopes=self.scopes,
            issued_at=_iso_z(self.issued_at),
            expires_at=_iso_z(self.expires_at),
            status=status,
        )


class _PendingPkceSession:
    """Internal pending PKCE session holding the private code_verifier."""

    __slots__ = (
        "session_id",
        "ref_id",
        "config",
        "principal",
        "profile",
        "account",
        "installation_id",
        "plugin_id",
        "grant_id",
        "generation",
        "state",
        "code_verifier",
        "expires_at",
    )

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)

    def __repr__(self) -> str:
        return f"<PendingPkceSession session_id={self.session_id!r} ref_id={self.ref_id!r}>"


class ScopedConnectionHandle:
    """Cached transport handle owned strictly by one (principal, profile) and (grant_id, generation).

    Never exposes raw credential values; invalidated immediately on grant/plugin revocation.
    """

    def __init__(
        self,
        *,
        handle_id: str,
        ref_id: str,
        principal: str,
        profile: str,
        account: str,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        endpoint: str,
    ):
        self.handle_id = handle_id
        self.ref_id = ref_id
        self.principal = principal
        self.profile = profile
        self.account = account
        self.installation_id = installation_id
        self.plugin_id = plugin_id
        self.grant_id = grant_id
        self.generation = generation
        self.endpoint = endpoint
        self.invalidated = False
        self.invalidation_reason: str | None = None

    @property
    def profile_scope(self) -> tuple[str, str]:
        return (self.principal, self.profile)

    @property
    def account_scope(self) -> tuple[str, str, str]:
        return (self.principal, self.profile, self.account)

    def to_dict(self) -> dict:
        return {
            "handle_id": self.handle_id,
            "ref_id": self.ref_id,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "installation_id": self.installation_id,
            "plugin_id": self.plugin_id,
            "grant_id": self.grant_id,
            "generation": self.generation,
            "endpoint": self.endpoint,
            "invalidated": self.invalidated,
        }


@dataclass(frozen=True)
class BrokeredHttpResult:
    """Sanitized result of a broker-authenticated HTTP call (zero raw credentials)."""

    status_code: int
    body_text: str
    headers: dict[str, str]
    call_id: str
    receipt: dict


def _default_http_open(req: Request, timeout: float) -> tuple[int, dict[str, str], bytes]:
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except HTTPError as exc:
        body = exc.read() if exc.fp is not None else b""
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, body
    except URLError as exc:
        raise PluginContractError(
            "E_TRANSPORT_FAILURE",
            f"HTTP transport error: {sanitize_error_message(str(exc.reason))}",
        ) from exc


class CredentialBroker:
    """Host-owned scoped credential and OAuth 2.0 PKCE broker.

    - Enforces `(principal, profile)` ownership isolation (`ui26_connections` convention).
    - Injects credentials strictly at transport time for the exact bound endpoint/scope/generation.
    - Never leaks raw secrets into model context, UI payloads, logs, receipts, or error strings.
    - Subscribes to `RevocationFence` so revoking a grant or disabling a plugin immediately
      invalidates cached handles BEFORE transport.
    """

    def __init__(self, *, revocation_fence: RevocationFence | None = None, vault: MimiVault | None = None):
        self.revocation_fence = revocation_fence or RevocationFence()
        self._vault = vault
        self._lock = threading.RLock()
        self._records: dict[str, _SecretCredentialRecord] = {}
        self._pkce_sessions: dict[str, _PendingPkceSession] = {}
        self._handles: dict[str, ScopedConnectionHandle] = {}
        # Track issued secret literals (non-empty strings >= 6 chars) for exact-value scrubbing
        self._known_secret_literals: set[str] = set()
        # Enforce unique (principal, profile) runtime ownership
        self._handle_owner_scope: dict[int, tuple[str, str]] = {}
        self.revocation_fence.register_listener(self._on_revocation_event)

    def attach_vault(self, vault: MimiVault) -> None:
        """Attach a host-owned MimiVault for sealed `vault://...` credential resolution."""
        if not isinstance(vault, MimiVault):
            raise PluginContractError("E_BAD_MANIFEST", "vault must be a MimiVault instance")
        with self._lock:
            self._vault = vault

    def _on_revocation_event(self, kind: str, target_id: str, reason: str) -> None:
        with self._lock:
            if kind == "grant_revoked":
                self._invalidate_for_grant_locked(target_id, reason)
            elif kind == "plugin_disabled":
                self._invalidate_for_plugin_locked(target_id, reason)
            elif kind == "generation_fenced":
                self._invalidate_for_installation_locked(target_id, reason)

    def _invalidate_for_grant_locked(self, grant_id: str, reason: str) -> None:
        for rec in self._records.values():
            if rec.grant_id == grant_id:
                rec.revoked = True
                rec.access_token = ""
                rec.refresh_token = None
        for handle in self._handles.values():
            if handle.grant_id == grant_id:
                handle.invalidated = True
                handle.invalidation_reason = reason

    def _invalidate_for_plugin_locked(self, plugin_id: str, reason: str) -> None:
        for rec in self._records.values():
            if rec.plugin_id == plugin_id:
                rec.revoked = True
                rec.access_token = ""
                rec.refresh_token = None
        for handle in self._handles.values():
            if handle.plugin_id == plugin_id:
                handle.invalidated = True
                handle.invalidation_reason = reason

    def _invalidate_for_installation_locked(self, installation_id: str, reason: str) -> None:
        min_gen = self.revocation_fence.min_allowed_generation(installation_id)
        for rec in self._records.values():
            if rec.installation_id == installation_id and rec.generation < min_gen:
                rec.revoked = True
                rec.access_token = ""
                rec.refresh_token = None
        for handle in self._handles.values():
            if handle.installation_id == installation_id and handle.generation < min_gen:
                handle.invalidated = True
                handle.invalidation_reason = reason

    def _remember_secret_locked(self, token: str | None) -> None:
        if isinstance(token, str) and len(token) >= 6:
            self._known_secret_literals.add(token)

    def sanitize_text(self, text: str) -> str:
        """Redact both pattern-matched secrets (W02) and exact broker-managed token values."""
        if not isinstance(text, str):
            return ""
        out = sanitize_error_message(text, max_len=16384)
        if self._vault is not None:
            out = self._vault.sanitize_text(out)
        with self._lock:
            secrets_snapshot = tuple(self._known_secret_literals)
        for secret_val in secrets_snapshot:
            if secret_val and secret_val in out:
                out = out.replace(secret_val, "[REDACTED]")
        return out

    def sanitize_payload(self, value):
        """Recursively scrub secrets and known broker token literals from receipts/UI/logs."""
        redacted = redact_secrets(value)
        if self._vault is not None:
            redacted = self._vault.sanitize_payload(redacted)
        with self._lock:
            secrets_snapshot = tuple(self._known_secret_literals)

        def _scrub(node):
            if isinstance(node, str):
                out = node
                for secret_val in secrets_snapshot:
                    if secret_val and secret_val in out:
                        out = out.replace(secret_val, "[REDACTED]")
                return out
            if isinstance(node, Mapping):
                return {k: _scrub(v) for k, v in node.items()}
            if isinstance(node, (list, tuple)):
                return [_scrub(item) for item in node]
            return node

        return _scrub(redacted)

    @staticmethod
    def _validate_ref_id(ref_id: str) -> str:
        if (
            not isinstance(ref_id, str)
            or not ref_id.strip()
            or CREDENTIAL_REF_ID_RE.fullmatch(ref_id) is None
            or contains_secret_literal(ref_id)
        ):
            raise PluginContractError("E_BAD_MANIFEST", "ref_id must be a safe non-secret identifier")
        return ref_id

    # ------------------------------------------------------------------
    # Direct scoped credential registration (bearer_ref / api_key_ref)
    # ------------------------------------------------------------------

    def store_scoped_credential(
        self,
        *,
        ref_id: str,
        provider: str,
        auth_mode: str,
        host_identity: HostIdentityRef,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        allowed_endpoints: tuple[str, ...],
        access_token: str,
        scopes: tuple[str, ...] = (),
        token_type: str = "Bearer",
        refresh_token: str | None = None,
        ttl_seconds: int = 300,
        now: str | datetime | None = None,
    ) -> CredentialLeaseMetadata:
        """Store a scoped credential in restricted broker memory; returns sanitized metadata only."""
        self._validate_ref_id(ref_id)
        if auth_mode not in SUPPORTED_AUTH_MODES:
            raise PluginContractError("E_UNSUPPORTED", f"Unsupported auth_mode {auth_mode!r}")
        if not isinstance(host_identity, HostIdentityRef):
            raise PluginContractError("E_BAD_MANIFEST", "host_identity must be HostIdentityRef")
        if not isinstance(access_token, str) or not access_token.strip():
            raise PluginContractError("E_BAD_MANIFEST", "access_token must be a non-empty string")
        if not allowed_endpoints:
            raise PluginContractError("E_BAD_MANIFEST", "allowed_endpoints must be non-empty")
        for ep in allowed_endpoints:
            _normalize_endpoint(ep)
        self.revocation_fence.assert_not_revoked(
            grant_id=grant_id,
            plugin_id=plugin_id,
            installation_id=installation_id,
            generation=generation,
        )

        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=ttl_seconds)
        rec = _SecretCredentialRecord(
            ref_id=ref_id,
            provider=provider,
            auth_mode=auth_mode,
            principal=host_identity.principal,
            profile=host_identity.profile,
            account=host_identity.account,
            installation_id=installation_id,
            plugin_id=plugin_id,
            grant_id=grant_id,
            generation=generation,
            allowed_endpoints=tuple(allowed_endpoints),
            scopes=tuple(scopes),
            token_type=token_type,
            access_token=access_token,
            refresh_token=refresh_token,
            token_endpoint=None,
            client_id=None,
            issued_at=now_dt,
            expires_at=expires_dt,
        )
        with self._lock:
            self._remember_secret_locked(access_token)
            self._remember_secret_locked(refresh_token)
            self._records[ref_id] = rec
            return rec.metadata(now_dt)

    def store_vault_credential(
        self,
        *,
        host_identity: HostIdentityRef,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        origin: str,
        access_token: str,
        token_type: str = "Bearer",
        ttl_seconds: int = 300,
        handle: str | None = None,
        now: str | datetime | None = None,
    ) -> VaultEntryMetadata:
        """Seal an external credential inside the attached MimiVault and return an opaque `vault://...` handle."""
        if self._vault is None:
            raise PluginContractError("E_UNSUPPORTED", "MimiVault is not attached to CredentialBroker")
        if not isinstance(host_identity, HostIdentityRef):
            raise PluginContractError("E_BAD_MANIFEST", "host_identity must be HostIdentityRef")
        if not isinstance(access_token, str) or not access_token.strip():
            raise PluginContractError("E_BAD_MANIFEST", "access_token must be a non-empty string")
        payload = json.dumps({"token_type": token_type, "access_token": access_token}, separators=(",", ":"))
        with self._lock:
            self._remember_secret_locked(access_token)
        return self._vault.store_secret(
            secret_value=payload,
            principal=host_identity.principal,
            profile=host_identity.profile,
            account=host_identity.account,
            origin=origin,
            scope="credential.use",
            grant_id=grant_id,
            grant_generation=generation,
            host_generation=host_identity.generation,
            ttl_seconds=ttl_seconds,
            namespace="credentials",
            handle=handle,
            plugin_id=plugin_id,
            installation_id=installation_id,
            now=now,
        )

    def acquire_vault_connection_handle(
        self,
        vault_handle: str,
        *,
        host_identity: HostIdentityRef,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        endpoint: str,
        now: str | datetime | None = None,
    ) -> ScopedConnectionHandle:
        """Acquire a ScopedConnectionHandle backed by an opaque `vault://...` handle."""
        if self._vault is None:
            raise PluginContractError("E_UNSUPPORTED", "MimiVault is not attached to CredentialBroker")
        if not is_vault_handle(vault_handle):
            raise PluginContractError("E_BAD_MANIFEST", "vault_handle must be a valid vault:// handle")
        norm_ep = _normalize_endpoint(endpoint)
        origin = f"{norm_ep[0]}://{norm_ep[1]}:{norm_ep[2]}"
        now_dt = _utc_now(now)
        self.revocation_fence.assert_not_revoked(
            grant_id=grant_id,
            plugin_id=plugin_id,
            installation_id=installation_id,
            generation=generation,
        )
        # Verify existence, scope, origin, expiry, and ABA generation without returning secrets.
        self._vault.resolve_secret_bytes(
            vault_handle,
            principal=host_identity.principal,
            profile=host_identity.profile,
            account=host_identity.account,
            origin=origin,
            scope="credential.use",
            grant_id=grant_id,
            grant_generation=generation,
            host_generation=host_identity.generation,
            now=now_dt,
        )
        handle = ScopedConnectionHandle(
            handle_id=f"ch-{uuid.uuid4().hex[:16]}",
            ref_id=vault_handle,
            principal=host_identity.principal,
            profile=host_identity.profile,
            account=host_identity.account,
            installation_id=installation_id,
            plugin_id=plugin_id,
            grant_id=grant_id,
            generation=generation,
            endpoint=endpoint,
        )
        with self._lock:
            self._handles[handle.handle_id] = handle
            self._handle_owner_scope[id(handle)] = handle.profile_scope
        return handle

    # ------------------------------------------------------------------
    # OAuth 2.0 Authorization Code + PKCE (S256)
    # ------------------------------------------------------------------

    def start_pkce_authorization(
        self,
        *,
        ref_id: str,
        config: OAuthClientConfig,
        host_identity: HostIdentityRef,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        session_ttl_seconds: int = 300,
        now: str | datetime | None = None,
    ) -> OAuthAuthorizationRequest:
        """Start an OAuth 2.0 Authorization Code + PKCE S256 flow; keeps code_verifier broker-private."""
        self._validate_ref_id(ref_id)
        if not isinstance(config, OAuthClientConfig):
            raise PluginContractError("E_BAD_MANIFEST", "config must be OAuthClientConfig")
        if not isinstance(host_identity, HostIdentityRef):
            raise PluginContractError("E_BAD_MANIFEST", "host_identity must be HostIdentityRef")
        self.revocation_fence.assert_not_revoked(
            grant_id=grant_id,
            plugin_id=plugin_id,
            installation_id=installation_id,
            generation=generation,
        )

        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=session_ttl_seconds)
        session_id = f"pkce-{uuid.uuid4().hex[:16]}"
        state = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = _pkce_s256(code_verifier)

        query = urlencode({
            "response_type": "code",
            "client_id": config.client_id,
            "redirect_uri": config.redirect_uri,
            "scope": " ".join(config.scopes),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        })
        sep = "&" if "?" in config.authorization_endpoint else "?"
        auth_url = f"{config.authorization_endpoint}{sep}{query}"

        pending = _PendingPkceSession(
            session_id=session_id,
            ref_id=ref_id,
            config=config,
            principal=host_identity.principal,
            profile=host_identity.profile,
            account=host_identity.account,
            installation_id=installation_id,
            plugin_id=plugin_id,
            grant_id=grant_id,
            generation=generation,
            state=state,
            code_verifier=code_verifier,
            expires_at=expires_dt,
        )
        with self._lock:
            self._remember_secret_locked(code_verifier)
            self._pkce_sessions[session_id] = pending

        return OAuthAuthorizationRequest(
            session_id=session_id,
            ref_id=ref_id,
            provider=config.provider,
            principal=host_identity.principal,
            profile=host_identity.profile,
            account=host_identity.account,
            authorization_url=auth_url,
            state=state,
            code_challenge=code_challenge,
            code_challenge_method="S256",
            scopes=config.scopes,
            expires_at=_iso_z(expires_dt),
        )

    def complete_pkce_exchange(
        self,
        session_id: str,
        *,
        code: str,
        state: str,
        timeout: float = 10.0,
        now: str | datetime | None = None,
        http_opener: Callable[[Request, float], tuple[int, dict[str, str], bytes]] | None = None,
    ) -> CredentialLeaseMetadata:
        """Exchange PKCE authorization code for short-lived token and store in restricted broker store."""
        now_dt = _utc_now(now)
        with self._lock:
            pending = self._pkce_sessions.pop(session_id, None)
        if pending is None:
            raise PluginContractError("E_AUTH_REQUIRED", "Unknown or already consumed OAuth PKCE session")
        if now_dt >= pending.expires_at:
            raise PluginContractError("E_AUTH_EXPIRED", "OAuth PKCE authorization session has expired")
        if not isinstance(state, str) or not hmac.compare_digest(pending.state, state):
            raise PluginContractError("E_GRANT_DENIED", "OAuth PKCE state parameter mismatch")
        if not isinstance(code, str) or not code.strip():
            raise PluginContractError("E_AUTH_REQUIRED", "Authorization code is required")

        self.revocation_fence.assert_not_revoked(
            grant_id=pending.grant_id,
            plugin_id=pending.plugin_id,
            installation_id=pending.installation_id,
            generation=pending.generation,
        )

        form_body = urlencode({
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending.config.redirect_uri,
            "client_id": pending.config.client_id,
            "code_verifier": pending.code_verifier,
        }).encode("utf-8")
        req = Request(
            pending.config.token_endpoint,
            data=form_body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            method="POST",
        )
        opener = http_opener or _default_http_open
        status, _, raw_body = opener(req, timeout)
        if status != 200:
            raise PluginContractError(
                "E_AUTH_REQUIRED",
                f"OAuth token exchange failed with HTTP {status}",
                details={"http_status": status},
            )
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise PluginContractError("E_AUTH_REQUIRED", "OAuth token endpoint returned malformed JSON") from exc

        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise PluginContractError("E_AUTH_REQUIRED", "OAuth token response missing access_token")
        expires_in = payload.get("expires_in", 300)
        if not isinstance(expires_in, (int, float)) or expires_in <= 0:
            raise PluginContractError("E_AUTH_REQUIRED", "OAuth token response has invalid expires_in")
        token_type = payload.get("token_type", "Bearer")
        if not isinstance(token_type, str) or not token_type.strip():
            token_type = "Bearer"
        refresh_token = payload.get("refresh_token")
        if refresh_token is not None and not isinstance(refresh_token, str):
            refresh_token = None
        granted_scopes = (
            tuple(s for s in str(payload["scope"]).split() if s)
            if payload.get("scope")
            else pending.config.scopes
        )

        # Re-check revocation before storing new token
        self.revocation_fence.assert_not_revoked(
            grant_id=pending.grant_id,
            plugin_id=pending.plugin_id,
            installation_id=pending.installation_id,
            generation=pending.generation,
        )

        expires_dt = now_dt + timedelta(seconds=float(expires_in))
        rec = _SecretCredentialRecord(
            ref_id=pending.ref_id,
            provider=pending.config.provider,
            auth_mode="oauth",
            principal=pending.principal,
            profile=pending.profile,
            account=pending.account,
            installation_id=pending.installation_id,
            plugin_id=pending.plugin_id,
            grant_id=pending.grant_id,
            generation=pending.generation,
            allowed_endpoints=pending.config.allowed_resource_endpoints,
            scopes=granted_scopes,
            token_type=token_type,
            access_token=access_token,
            refresh_token=refresh_token,
            token_endpoint=pending.config.token_endpoint,
            client_id=pending.config.client_id,
            issued_at=now_dt,
            expires_at=expires_dt,
        )
        with self._lock:
            self._remember_secret_locked(access_token)
            self._remember_secret_locked(refresh_token)
            self._records[pending.ref_id] = rec
            return rec.metadata(now_dt)

    def refresh_oauth_token(
        self,
        ref_id: str,
        *,
        host_identity: HostIdentityRef,
        installation_id: str,
        grant_id: str,
        generation: int,
        timeout: float = 10.0,
        now: str | datetime | None = None,
        http_opener: Callable[[Request, float], tuple[int, dict[str, str], bytes]] | None = None,
    ) -> CredentialLeaseMetadata:
        """Refresh an expired OAuth 2.0 credential if grant is still active and refresh_token exists."""
        now_dt = _utc_now(now)
        with self._lock:
            rec = self._records.get(ref_id)
            if rec is None:
                raise PluginContractError("E_AUTH_REQUIRED", f"No credential stored for {ref_id!r}")
            self._verify_record_binding_locked(
                rec,
                principal=host_identity.principal,
                profile=host_identity.profile,
                account=host_identity.account,
                installation_id=installation_id,
                grant_id=grant_id,
                generation=generation,
                check_expiry=False,
                now_dt=now_dt,
            )
            if not rec.refresh_token or not rec.token_endpoint or not rec.client_id:
                raise PluginContractError("E_AUTH_REQUIRED", "Refresh token unavailable; full OAuth reauthorization required")
            token_endpoint = rec.token_endpoint
            client_id = rec.client_id
            refresh_token = rec.refresh_token

        form_body = urlencode({
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        }).encode("utf-8")
        req = Request(
            token_endpoint,
            data=form_body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            method="POST",
        )
        opener = http_opener or _default_http_open
        status, _, raw_body = opener(req, timeout)
        if status != 200:
            raise PluginContractError("E_AUTH_REQUIRED", f"OAuth token refresh failed with HTTP {status}")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise PluginContractError("E_AUTH_REQUIRED", "OAuth refresh response returned malformed JSON") from exc

        new_token = payload.get("access_token")
        if not isinstance(new_token, str) or not new_token.strip():
            raise PluginContractError("E_AUTH_REQUIRED", "OAuth refresh response missing access_token")
        expires_in = payload.get("expires_in", 300)
        if not isinstance(expires_in, (int, float)) or expires_in <= 0:
            raise PluginContractError("E_AUTH_REQUIRED", "OAuth refresh response has invalid expires_in")
        new_refresh = payload.get("refresh_token")

        with self._lock:
            rec = self._records.get(ref_id)
            if rec is None or rec.revoked:
                raise PluginContractError("E_GRANT_REVOKED", "Grant was revoked during token refresh")
            self.revocation_fence.assert_not_revoked(
                grant_id=rec.grant_id,
                plugin_id=rec.plugin_id,
                installation_id=rec.installation_id,
                generation=rec.generation,
            )
            rec.access_token = new_token
            if isinstance(new_refresh, str) and new_refresh.strip():
                rec.refresh_token = new_refresh
            rec.issued_at = now_dt
            rec.expires_at = now_dt + timedelta(seconds=float(expires_in))
            self._remember_secret_locked(rec.access_token)
            self._remember_secret_locked(rec.refresh_token)
            return rec.metadata(now_dt)

    # ------------------------------------------------------------------
    # Handle acquisition & transport-time credential injection
    # ------------------------------------------------------------------

    def _verify_record_binding_locked(
        self,
        rec: _SecretCredentialRecord,
        *,
        principal: str,
        profile: str,
        account: str,
        installation_id: str,
        grant_id: str,
        generation: int,
        endpoint: str | None = None,
        check_expiry: bool = True,
        now_dt: datetime,
    ) -> None:
        if rec.revoked:
            raise PluginContractError("E_GRANT_REVOKED", f"Credential {rec.ref_id!r} has been revoked")
        self.revocation_fence.assert_not_revoked(
            grant_id=grant_id,
            plugin_id=rec.plugin_id,
            installation_id=installation_id,
            generation=generation,
        )
        if (rec.principal, rec.profile, rec.account) != (principal, profile, account):
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Credential scope mismatch (cross-principal/profile/account denied)",
            )
        if rec.installation_id != installation_id or rec.grant_id != grant_id:
            raise PluginContractError("E_GRANT_DENIED", "Credential installation or grant binding mismatch")
        if rec.generation != generation:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"Credential generation mismatch ({generation} != {rec.generation})",
            )
        if endpoint is not None and not _endpoint_matches(endpoint, rec.allowed_endpoints):
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Target endpoint is outside credential_ref bound endpoints",
            )
        if check_expiry and now_dt >= rec.expires_at:
            raise PluginContractError("E_AUTH_EXPIRED", f"Credential {rec.ref_id!r} has expired")

    def acquire_connection_handle(
        self,
        ref_id: str,
        *,
        host_identity: HostIdentityRef,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        endpoint: str,
        now: str | datetime | None = None,
    ) -> ScopedConnectionHandle:
        """Acquire a profile-owned ScopedConnectionHandle bound to exact scope, endpoint, and generation."""
        self._validate_ref_id(ref_id)
        _normalize_endpoint(endpoint)
        now_dt = _utc_now(now)

        with self._lock:
            self.revocation_fence.assert_not_revoked(
                grant_id=grant_id,
                plugin_id=plugin_id,
                installation_id=installation_id,
                generation=generation,
            )
            rec = self._records.get(ref_id)
            if rec is None:
                raise PluginContractError("E_AUTH_REQUIRED", f"Credential {ref_id!r} is not configured")
            if rec.plugin_id != plugin_id:
                raise PluginContractError("E_GRANT_DENIED", "Credential plugin_id mismatch")
            self._verify_record_binding_locked(
                rec,
                principal=host_identity.principal,
                profile=host_identity.profile,
                account=host_identity.account,
                installation_id=installation_id,
                grant_id=grant_id,
                generation=generation,
                endpoint=endpoint,
                check_expiry=True,
                now_dt=now_dt,
            )
            handle = ScopedConnectionHandle(
                handle_id=f"ch-{uuid.uuid4().hex[:16]}",
                ref_id=ref_id,
                principal=host_identity.principal,
                profile=host_identity.profile,
                account=host_identity.account,
                installation_id=installation_id,
                plugin_id=plugin_id,
                grant_id=grant_id,
                generation=generation,
                endpoint=endpoint,
            )
            self._handles[handle.handle_id] = handle
            self._handle_owner_scope[id(handle)] = handle.profile_scope
            return handle

    def get_metadata(self, ref_id: str, *, host_identity: HostIdentityRef, now: str | datetime | None = None) -> CredentialLeaseMetadata:
        """Read sanitized credential metadata for UI/status readback (never raw secrets)."""
        now_dt = _utc_now(now)
        with self._lock:
            rec = self._records.get(ref_id)
            if rec is None:
                raise PluginContractError("E_AUTH_REQUIRED", f"Credential {ref_id!r} is not configured")
            if (rec.principal, rec.profile, rec.account) != (
                host_identity.principal,
                host_identity.profile,
                host_identity.account,
            ):
                raise PluginContractError("E_GRANT_DENIED", "Cross-scope credential metadata access denied")
            return rec.metadata(now_dt)

    def invoke_authenticated_http(
        self,
        handle: ScopedConnectionHandle,
        *,
        host_identity: HostIdentityRef,
        url: str,
        method: str = "GET",
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 10.0,
        mutating: bool = False,
        raw_provider_id: str = "remote_mcp",
        raw_server_id: str = "oauth_resource",
        raw_tool_name: str = "http_call",
        now: str | datetime | None = None,
        http_opener: Callable[[Request, float], tuple[int, dict[str, str], bytes]] | None = None,
        on_before_transport: Callable[[str], None] | None = None,
    ) -> BrokeredHttpResult:
        """Resolve credential strictly at transport time, inject Authorization header, and reconcile revocation.

        Fails closed BEFORE any HTTP transport if handle is invalidated, grant is revoked,
        token is expired, caller scope differs, or target URL is outside bound endpoints.
        """
        if not isinstance(handle, ScopedConnectionHandle):
            raise PluginContractError("E_BAD_MANIFEST", "handle must be ScopedConnectionHandle")
        if not isinstance(host_identity, HostIdentityRef):
            raise PluginContractError("E_BAD_MANIFEST", "host_identity must be HostIdentityRef")

        now_dt = _utc_now(now)

        # 1. Enforce (principal, profile, account) ownership strictly before transport
        if (host_identity.principal, host_identity.profile) != handle.profile_scope:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Cross-principal/profile reuse of connection handle is forbidden",
            )
        if host_identity.account != handle.account:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Cross-account reuse of connection handle is forbidden",
            )

        with self._lock:
            owner_scope = self._handle_owner_scope.get(id(handle))
            if owner_scope != handle.profile_scope or handle.handle_id not in self._handles:
                raise PluginContractError("E_GRANT_DENIED", "Unregistered or forged connection handle")
            if handle.invalidated:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    "Cached connection handle was invalidated by revocation",
                    details={"handle_id": handle.handle_id, "reason": handle.invalidation_reason or "revoked"},
                )
            if not _endpoint_matches(url, (handle.endpoint,)):
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Request URL does not match handle's bound endpoint",
                )
            if is_vault_handle(handle.ref_id):
                if self._vault is None:
                    raise PluginContractError("E_UNSUPPORTED", "MimiVault is not attached to CredentialBroker")
                ep = _normalize_endpoint(url)
                origin = f"{ep[0]}://{ep[1]}:{ep[2]}"
                raw_json = self._vault.resolve_secret(
                    handle.ref_id,
                    principal=host_identity.principal,
                    profile=host_identity.profile,
                    account=host_identity.account,
                    origin=origin,
                    scope="credential.use",
                    grant_id=handle.grant_id,
                    grant_generation=handle.generation,
                    host_generation=host_identity.generation,
                    now=now_dt,
                )
                parsed = json.loads(raw_json)
                auth_header_value = f"{parsed['token_type']} {parsed['access_token']}"
            else:
                rec = self._records.get(handle.ref_id)
                if rec is None:
                    raise PluginContractError("E_AUTH_REQUIRED", "Credential record not found")
                self._verify_record_binding_locked(
                    rec,
                    principal=host_identity.principal,
                    profile=host_identity.profile,
                    account=host_identity.account,
                    installation_id=handle.installation_id,
                    grant_id=handle.grant_id,
                    generation=handle.generation,
                    endpoint=url,
                    check_expiry=True,
                    now_dt=now_dt,
                )
                auth_header_value = f"{rec.token_type} {rec.access_token}"

        # 2. Register in-flight call under RevocationFence BEFORE transport
        call_handle = self.revocation_fence.begin_call(
            installation_id=handle.installation_id,
            plugin_id=handle.plugin_id,
            grant_id=handle.grant_id,
            generation=handle.generation,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            raw_tool_name=raw_tool_name,
            mutating=mutating,
            now=now_dt,
        )

        # Strip any caller-supplied Authorization header so only broker-resolved header is sent
        out_headers: dict[str, str] = {}
        if headers:
            for k, v in headers.items():
                if k.lower() in ("authorization", "proxy-authorization"):
                    continue
                out_headers[k] = v
        out_headers["Authorization"] = auth_header_value

        req = Request(url, data=body, headers=out_headers, method=method.upper())

        dispatched = False
        try:
            # Mark dispatched immediately before network I/O (rejects if revoked in the meantime!)
            self.revocation_fence.mark_dispatched(call_handle.call_id)
            dispatched = True
            if on_before_transport is not None:
                on_before_transport(call_handle.call_id)
            opener = http_opener or _default_http_open
            status_code, resp_headers, raw_body = opener(req, timeout)
        except PluginContractError as exc:
            if dispatched and (
                (mutating and exc.code in ("E_UNKNOWN_SIDE_EFFECT", "E_DEADLINE", "E_TRANSPORT_FAILURE", "E_CANCELLED"))
                or (call_handle.fenced and exc.code in ("E_CANCELLED", "E_UNKNOWN_SIDE_EFFECT"))
            ):
                rec = self.revocation_fence.finalize_unknown(
                    call_handle.call_id,
                    reason=call_handle.fence_reason or exc.code,
                )
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"Mutating HTTP call outcome is UNKNOWN after dispatch ({exc.code}); requires reconciliation",
                    details={
                        "call_id": call_handle.call_id,
                        "reconciliation_id": rec.record_id if rec is not None else None,
                        "status": "unknown",
                        "rollback_claimed": False,
                        "cause": exc.code,
                    },
                ) from exc
            self.revocation_fence.abort_call(call_handle.call_id)
            raise
        except Exception as exc:
            if dispatched and mutating:
                rec = self.revocation_fence.finalize_unknown(
                    call_handle.call_id,
                    reason=call_handle.fence_reason or type(exc).__name__,
                )
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"Mutating HTTP transport failed after dispatch; outcome is UNKNOWN and requires reconciliation: {self.sanitize_text(str(exc))}",
                    details={
                        "call_id": call_handle.call_id,
                        "reconciliation_id": rec.record_id if rec is not None else None,
                        "status": "unknown",
                        "rollback_claimed": False,
                        "error_type": type(exc).__name__,
                    },
                ) from exc
            self.revocation_fence.abort_call(call_handle.call_id)
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Transport failed: {self.sanitize_text(str(exc))}",
            ) from exc

        # 3. Finalize through RevocationFence (blocks stale response / marks UNKNOWN on mid-flight revoke!)
        self.revocation_fence.complete_call(call_handle.call_id)

        # 4. Sanitize response headers, body, and receipt so raw tokens NEVER leak
        safe_headers = {
            k: self.sanitize_text(v)
            for k, v in resp_headers.items()
            if k.lower() not in ("authorization", "set-cookie", "cookie")
        }
        decoded_body = raw_body.decode("utf-8", errors="replace")
        safe_body = self.sanitize_text(decoded_body)
        receipt = self.sanitize_payload({
            "call_id": call_handle.call_id,
            "handle_id": handle.handle_id,
            "ref_id": handle.ref_id,
            "grant_id": handle.grant_id,
            "generation": handle.generation,
            "method": method.upper(),
            "endpoint": handle.endpoint,
            "status_code": status_code,
            "mutating": mutating,
        })
        return BrokeredHttpResult(
            status_code=status_code,
            body_text=safe_body,
            headers=safe_headers,
            call_id=call_handle.call_id,
            receipt=receipt,
        )

    def revoke_grant(self, grant_id: str, *, plugin_id: str | None = None, reason: str = "grant_revoked") -> RevocationReport:
        """Immediately wipe tokens, invalidate all cached handles, and fence grant_id."""
        with self._lock:
            self._invalidate_for_grant_locked(grant_id, reason)
        if self._vault is not None:
            self._vault.revoke_grant(grant_id, reason=reason)
        return self.revocation_fence.revoke(grant_id, plugin_id=plugin_id, reason=reason)

    def revoke_credential(self, ref_id: str, *, reason: str = "credential_revoked") -> RevocationReport | None:
        """Revoke a specific credential_ref or vault:// handle and invalidate all associated handles."""
        if is_vault_handle(ref_id) and self._vault is not None:
            self._vault.revoke_handle(ref_id, reason=reason)
        grant_id = None
        plugin_id = None
        with self._lock:
            rec = self._records.get(ref_id)
            if rec is not None:
                rec.revoked = True
                rec.access_token = ""
                rec.refresh_token = None
                grant_id = rec.grant_id
                plugin_id = rec.plugin_id
            for handle in self._handles.values():
                if handle.ref_id == ref_id:
                    handle.invalidated = True
                    handle.invalidation_reason = reason
        if grant_id is not None:
            return self.revocation_fence.revoke(grant_id, plugin_id=plugin_id, reason=reason)
        return None
