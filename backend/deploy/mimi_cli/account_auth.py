"""VNext18 A01–A04: Unified Mimi Account Authority, Casdoor-Compatible OIDC/OAuth2, & Local Passkey Continuity.

Design & Security Invariants:
- Single Mimi `account_id` authority persisted in WAL SQLite (`0600` file permissions)
  with tables: `mimi_accounts`, `account_identities`, `account_sessions`,
  `device_pairings`, `oauth_transactions`, `auth_audit_log` (plus billing audit trail).
- Integrates cleanly with `frontend/server/auth/host.py` (`HostSessions`:
  `verify_session` / `identity_for`) — browser headers/body NEVER assert identity.
- Casdoor-compatible OIDC/OAuth2 registry supporting:
  * Domestic defaults: `qq`, `wechat_web_qr`, `wechat_in_app`, `wechat_mobile_sdk`
    (explicitly separated by surface capability per A03 — web QR never masquerades
    as native mobile SDK or WeChat in-app OAuth).
  * International defaults: `google`, `apple` (Apple 4.8 / 5.1.1 compliance).
  * Local/Self-hosted: `local_passkey` (WebAuthn FIDO2) & `local_account`
    (usable offline during central identity outages without bypassing commercial T0 balance).
  * Explicit region/entry switcher (never geo-locks by IP).
- Security (A01, A02):
  * Single-use TTL-enforced cryptographic `state` (SHA-256 stored), OIDC `nonce`,
    PKCE `S256` (`code_verifier` / `code_challenge`), exact `redirect_uri` allowlist.
  * `PyJWT` + `cryptography` ID-token signature and claims verification (`iss`, `aud`,
    `exp`, `nonce`; rejects `alg=none`, symmetric downgrade, and unverified tokens).
  * Minimal identity scopes ONLY (`openid`, `profile`, `snsapi_login`, `get_user_info`,
    etc.); content/mail/drive scopes remain strictly forbidden here (MGRS/Vault only).
  * Session tokens hashed with SHA-256 (raw token returned once); supports rotation,
    revocation, and device pairing/unbinding.
  * Zero admin/test login bypasses; secrets & refresh tokens never logged or returned.
- Identity linking & isolation:
  * Unique identity key `(provider_id, issuer, subject)` (plus verified WeChat
    `union_id` when present). NEVER auto-merges by email, nickname, or avatar.
  * Cross-provider linking requires proof of control of BOTH active authenticated
    Mimi session AND valid OAuth/OIDC callback from the new provider.
  * Concurrent/duplicate first-time signups are atomic & idempotent (`BEGIN IMMEDIATE`).
  * Account deletion blocks on in-flight tasks / pending billing / pending refunds,
    and retains legally required billing audit trail with explicit disclosure (BZ13/A04).
- Honest readiness reporting: external production providers without live configured
  credentials/review/live verification report `WAIT_AUTH` / `WAIT_PROVIDER` (sandbox
  callbacks NEVER mark third-party production login `PASS`/`READY`).
"""
from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import sqlite3
import ssl
import threading
import time
from typing import Any, TypeVar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import uuid

import jwt
from jwt import PyJWK

try:
    from fido2.webauthn import AttestedCredentialData
    from fido2.utils import websafe_decode, websafe_encode
    from adapters.plugin_gateway.security.passkey_rp import (
        MimiPasskeyRP,
        _PairedDeviceRecord,
    )
    _PASSKEY_AVAILABLE = True
except ImportError:  # pragma: no cover
    AttestedCredentialData = None  # type: ignore[assignment,misc]
    websafe_decode = None  # type: ignore[assignment]
    websafe_encode = None  # type: ignore[assignment]
    MimiPasskeyRP = None  # type: ignore[assignment,misc]
    _PairedDeviceRecord = None  # type: ignore[assignment,misc]
    _PASSKEY_AVAILABLE = False

try:
    from frontend.server.auth.host import HostSessions  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from server.auth.host import HostSessions  # type: ignore[import-not-found]
    except ImportError:
        HostSessions = None  # type: ignore[assignment,misc]


__all__ = [
    "ALLOWED_JWT_ALGS",
    "MINIMAL_IDENTITY_SCOPES",
    "VALID_CLIENT_SURFACES",
    "VALID_REGIONS",
    "AccountAuthAuthority",
    "AccountAuthError",
    "AccountDeletionBlockedError",
    "AccountDeletionConfirmationRequiredError",
    "AccountLinkError",
    "AuthLoginResult",
    "BillingAuditRecord",
    "CasdoorProviderRegistry",
    "CommercialEntitlementError",
    "DevicePairingError",
    "DevicePairingRecord",
    "DisallowedScopeError",
    "LinkedIdentityRecord",
    "MimiAccount",
    "OAuthAuthorizationRequest",
    "OAuthCallbackError",
    "OAuthProviderConfig",
    "OAuthStateError",
    "ProviderCapabilities",
    "ProviderConfigError",
    "ProviderReadiness",
    "ProviderSurfaceError",
    "RedirectUriError",
    "SessionAuthError",
    "SessionRecord",
    "TokenVerificationError",
    "build_default_registry",
    "compute_pkce_challenge",
]


# ---------------------------------------------------------------------------
# Constants & Scopes
# ---------------------------------------------------------------------------

MINIMAL_IDENTITY_SCOPES: frozenset[str] = frozenset({
    "openid",
    "profile",
    "email",
    "name",
    "snsapi_login",
    "snsapi_base",
    "snsapi_userinfo",
    "get_user_info",
})

ALLOWED_JWT_ALGS: frozenset[str] = frozenset({
    "RS256",
    "RS384",
    "RS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
    "PS256",
})

VALID_CLIENT_SURFACES: frozenset[str] = frozenset({
    "desktop_web",
    "wechat_in_app_browser",
    "ios_native",
    "android_native",
    "macos_native",
    "cli",
})

VALID_REGIONS: frozenset[str] = frozenset({"domestic", "international"})

_SENSITIVE_KEY_MARKERS = (
    "secret",
    "password",
    "passphrase",
    "refresh_token",
    "access_token",
    "id_token",
    "code_verifier",
    "raw_token",
    "private_key",
)

_PasskeyRegistrationResult = TypeVar("_PasskeyRegistrationResult", "AuthLoginResult", "DevicePairingRecord")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class AccountAuthError(RuntimeError):
    """Structured error for account authentication, linking, and session management."""

    code: str = "E_ACCOUNT_AUTH"

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


class ProviderConfigError(AccountAuthError):
    pass


class ProviderSurfaceError(AccountAuthError):
    pass


class RedirectUriError(AccountAuthError):
    pass


class DisallowedScopeError(AccountAuthError):
    pass


class OAuthStateError(AccountAuthError):
    pass


class OAuthCallbackError(AccountAuthError):
    pass


class TokenVerificationError(AccountAuthError):
    pass


class SessionAuthError(AccountAuthError):
    pass


class AccountLinkError(AccountAuthError):
    pass


class AccountDeletionBlockedError(AccountAuthError):
    pass


class AccountDeletionConfirmationRequiredError(AccountAuthError):
    pass


class DevicePairingError(AccountAuthError):
    pass


class CommercialEntitlementError(AccountAuthError):
    pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utc_now(clock: Callable[[], datetime] | None = None) -> datetime:
    dt = clock() if clock is not None else datetime.now(timezone.utc)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def compute_pkce_challenge(code_verifier: str) -> str:
    """RFC 7636 S256 PKCE code challenge."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _redact_mapping(
    data: Mapping[str, Any] | None,
    *,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Return a sanitized copy safe for audit logs / errors / UI."""
    if not data:
        return {}
    out: dict[str, Any] = {}
    for k, v in data.items():
        key_l = str(k).lower()
        if any(marker in key_l for marker in _SENSITIVE_KEY_MARKERS):
            out[str(k)] = "[REDACTED]"
            continue
        if isinstance(v, Mapping):
            out[str(k)] = _redact_mapping(v, extra_secrets=extra_secrets)
        elif isinstance(v, (list, tuple)):
            out[str(k)] = [_redact_value(item, extra_secrets=extra_secrets) for item in v]
        else:
            out[str(k)] = _redact_value(v, extra_secrets=extra_secrets)
    return out


def _redact_value(val: Any, *, extra_secrets: Sequence[str] = ()) -> Any:
    if isinstance(val, str):
        sanitized = val
        for secret_val in extra_secrets:
            if secret_val and len(secret_val) >= 4 and secret_val in sanitized:
                sanitized = sanitized.replace(secret_val, "[REDACTED]")
        return sanitized
    if isinstance(val, Mapping):
        return _redact_mapping(val, extra_secrets=extra_secrets)
    return val


def _validate_redirect_uri_syntax(uri: str) -> str:
    if not isinstance(uri, str) or not uri.strip() or any(c.isspace() for c in uri.strip()):
        raise RedirectUriError("E_INVALID_REDIRECT_URI", "redirect_uri must be a non-empty URI without whitespace")
    clean = uri.strip()
    parsed = urlsplit(clean)
    if parsed.fragment:
        raise RedirectUriError("E_INVALID_REDIRECT_URI", "redirect_uri must not contain a fragment")
    scheme = (parsed.scheme or "").lower()
    if not scheme or scheme in ("javascript", "data", "vbscript", "file"):
        raise RedirectUriError("E_INVALID_REDIRECT_URI", f"Forbidden redirect_uri scheme: {scheme!r}")
    if scheme == "http":
        host = (parsed.hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RedirectUriError("E_INVALID_REDIRECT_URI", "Plain HTTP redirect_uri is restricted to loopback hosts")
    return clean


# ---------------------------------------------------------------------------
# Provider Models & Casdoor-Compatible Registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProviderCapabilities:
    """Explicit client-surface capabilities (never fake web QR as native mobile SDK)."""

    supported_surfaces: tuple[str, ...]
    supports_desktop_web_qr: bool = False
    supports_wechat_in_app: bool = False
    supports_native_mobile_sdk: bool = False
    requires_system_browser_or_sdk: bool = True
    offline_capable: bool = False

    def supports_surface(self, surface: str) -> bool:
        return surface in self.supported_surfaces

    def to_dict(self) -> dict[str, Any]:
        return {
            "supported_surfaces": list(self.supported_surfaces),
            "supports_desktop_web_qr": self.supports_desktop_web_qr,
            "supports_wechat_in_app": self.supports_wechat_in_app,
            "supports_native_mobile_sdk": self.supports_native_mobile_sdk,
            "requires_system_browser_or_sdk": self.requires_system_browser_or_sdk,
            "offline_capable": self.offline_capable,
        }


@dataclass(frozen=True)
class ProviderReadiness:
    """Honest provider readiness report (WAIT_AUTH / WAIT_PROVIDER / LOCAL_READY / READY)."""

    provider_id: str
    environment: str
    status: str  # "READY" | "WAIT_PROVIDER" | "WAIT_AUTH" | "LOCAL_READY"
    production_login_pass: bool
    sandbox_integrated: bool
    offline_capable: bool
    missing_requirements: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "environment": self.environment,
            "status": self.status,
            "production_login_pass": self.production_login_pass,
            "sandbox_integrated": self.sandbox_integrated,
            "offline_capable": self.offline_capable,
            "missing_requirements": list(self.missing_requirements),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class OAuthProviderConfig:
    """OIDC / OAuth2 / Local provider definition (client_secret masked in repr & public views)."""

    provider_id: str
    display_name: str
    region_group: str  # "domestic" | "international" | "local"
    protocol: str  # "oidc" | "oauth2" | "casdoor_oidc" | "local_passkey" | "local_account"
    issuer: str
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    userinfo_endpoint: str | None = None
    jwks_uri: str | None = None
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    allowed_redirect_uris: tuple[str, ...] = ()
    default_scopes: tuple[str, ...] = ("openid", "profile")
    allowed_scopes: frozenset[str] = MINIMAL_IDENTITY_SCOPES
    pkce_required: bool = True
    use_oidc_id_token: bool = True
    is_public_client: bool = False
    environment: str = "production"  # "production" | "sandbox"
    review_approved: bool = False
    consent_published: bool = False
    real_live_verified: bool = False
    casdoor_org: str | None = None
    casdoor_app: str | None = None
    capabilities: ProviderCapabilities = field(
        default_factory=lambda: ProviderCapabilities(supported_surfaces=("desktop_web",))
    )
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.provider_id or not isinstance(self.provider_id, str):
            raise ProviderConfigError("E_PROVIDER_CONFIG", "provider_id must be a non-empty string")
        if self.region_group not in ("domestic", "international", "local"):
            raise ProviderConfigError("E_PROVIDER_CONFIG", f"Invalid region_group: {self.region_group!r}")
        if self.environment not in ("production", "sandbox"):
            raise ProviderConfigError("E_PROVIDER_CONFIG", f"Invalid environment: {self.environment!r}")
        for scope in self.default_scopes:
            if scope not in MINIMAL_IDENTITY_SCOPES or scope not in self.allowed_scopes:
                raise DisallowedScopeError(
                    "E_DISALLOWED_SCOPE",
                    f"Provider {self.provider_id!r} default scope {scope!r} violates minimal identity scope policy",
                )
        for uri in self.allowed_redirect_uris:
            _validate_redirect_uri_syntax(uri)

    def __repr__(self) -> str:
        return (
            f"OAuthProviderConfig(provider_id={self.provider_id!r}, "
            f"protocol={self.protocol!r}, issuer={self.issuer!r}, "
            f"client_id={self.client_id!r}, client_secret='***', "
            f"environment={self.environment!r})"
        )

    def evaluate_readiness(self) -> ProviderReadiness:
        if self.protocol in ("local_passkey", "local_account"):
            return ProviderReadiness(
                provider_id=self.provider_id,
                environment=self.environment,
                status="LOCAL_READY",
                production_login_pass=False,
                sandbox_integrated=False,
                offline_capable=True,
                missing_requirements=(),
                reason="Local self-hosted auth ready offline; central commercial entitlements remain enforced",
            )

        missing: list[str] = []
        if not self.client_id or self.client_id.startswith("UNCONFIGURED"):
            missing.append("client_id")
        if not self.is_public_client and (not self.client_secret or self.client_secret.startswith("UNCONFIGURED")):
            missing.append("client_secret")
        if not self.allowed_redirect_uris:
            missing.append("allowed_redirect_uris")

        if self.environment == "sandbox":
            missing_prod = tuple(
                missing + ["live_production_credentials", "provider_review_approval", "real_production_verification"]
            )
            return ProviderReadiness(
                provider_id=self.provider_id,
                environment="sandbox",
                status="WAIT_PROVIDER",
                production_login_pass=False,
                sandbox_integrated=True,
                offline_capable=False,
                missing_requirements=missing_prod,
                reason=(
                    "Sandbox OAuth/OIDC endpoint configured for integration verification only; "
                    "real third-party production login remains WAIT_PROVIDER"
                ),
            )

        if missing:
            return ProviderReadiness(
                provider_id=self.provider_id,
                environment="production",
                status="WAIT_AUTH",
                production_login_pass=False,
                sandbox_integrated=False,
                offline_capable=False,
                missing_requirements=tuple(missing),
                reason=f"Missing live production credentials/config: {', '.join(missing)}",
            )

        if not self.review_approved:
            missing.append("provider_review_approval")
        if not self.consent_published:
            missing.append("oauth_consent_published")
        if not self.real_live_verified:
            missing.append("real_live_account_verification")

        if missing:
            return ProviderReadiness(
                provider_id=self.provider_id,
                environment="production",
                status="WAIT_PROVIDER",
                production_login_pass=False,
                sandbox_integrated=False,
                offline_capable=False,
                missing_requirements=tuple(missing),
                reason=f"Awaiting external provider approval/verification: {', '.join(missing)}",
            )

        return ProviderReadiness(
            provider_id=self.provider_id,
            environment="production",
            status="READY",
            production_login_pass=True,
            sandbox_integrated=False,
            offline_capable=False,
            missing_requirements=(),
            reason="Live production provider configured, reviewed, and verified",
        )

    def to_public_dict(self) -> dict[str, Any]:
        readiness = self.evaluate_readiness()
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "region_group": self.region_group,
            "protocol": self.protocol,
            "issuer": self.issuer,
            "default_scopes": list(self.default_scopes),
            "pkce_required": self.pkce_required,
            "environment": self.environment,
            "casdoor_org": self.casdoor_org,
            "casdoor_app": self.casdoor_app,
            "capabilities": self.capabilities.to_dict(),
            "readiness": readiness.to_dict(),
            "enabled": self.enabled,
        }


def build_default_registry(
    *,
    casdoor_endpoint: str | None = None,
    casdoor_org: str = "mimi",
    casdoor_app: str = "mimi-app",
    overrides: Mapping[str, OAuthProviderConfig] | None = None,
) -> "CasdoorProviderRegistry":
    """Construct default domestic + international + local/self-hosted provider registry.

    External providers default to unconfigured (`WAIT_AUTH` / `WAIT_PROVIDER`) until
    real credentials, review approval, and live verification are provided.
    """
    base = (casdoor_endpoint or "https://auth.mimi.local").rstrip("/")
    use_casdoor = casdoor_endpoint is not None

    def _ep(path: str, direct: str) -> str:
        return f"{base}{path}" if use_casdoor else direct

    defaults: dict[str, OAuthProviderConfig] = {
        "qq": OAuthProviderConfig(
            provider_id="qq",
            display_name="QQ",
            region_group="domestic",
            protocol="casdoor_oidc" if use_casdoor else "oauth2",
            issuer=base if use_casdoor else "https://graph.qq.com",
            authorization_endpoint=_ep("/login/oauth/authorize", "https://graph.qq.com/oauth2.0/authorize"),
            token_endpoint=_ep("/api/login/oauth/access_token", "https://graph.qq.com/oauth2.0/token"),
            userinfo_endpoint=_ep("/api/userinfo", "https://graph.qq.com/user/get_user_info"),
            jwks_uri=f"{base}/.well-known/jwks" if use_casdoor else None,
            default_scopes=("openid", "profile", "get_user_info") if use_casdoor else ("get_user_info",),
            allowed_scopes=frozenset({"openid", "profile", "get_user_info"}),
            use_oidc_id_token=use_casdoor,
            casdoor_org=casdoor_org if use_casdoor else None,
            casdoor_app=casdoor_app if use_casdoor else None,
            capabilities=ProviderCapabilities(
                supported_surfaces=("desktop_web", "macos_native", "ios_native", "android_native"),
                requires_system_browser_or_sdk=True,
            ),
        ),
        "wechat_web_qr": OAuthProviderConfig(
            provider_id="wechat_web_qr",
            display_name="WeChat Web QR",
            region_group="domestic",
            protocol="casdoor_oidc" if use_casdoor else "oauth2",
            issuer=base if use_casdoor else "https://open.weixin.qq.com",
            authorization_endpoint=_ep("/login/oauth/authorize", "https://open.weixin.qq.com/connect/qrconnect"),
            token_endpoint=_ep("/api/login/oauth/access_token", "https://api.weixin.qq.com/sns/oauth2/access_token"),
            userinfo_endpoint=_ep("/api/userinfo", "https://api.weixin.qq.com/sns/userinfo"),
            jwks_uri=f"{base}/.well-known/jwks" if use_casdoor else None,
            default_scopes=("openid", "snsapi_login") if use_casdoor else ("snsapi_login",),
            allowed_scopes=frozenset({"openid", "profile", "snsapi_login"}),
            use_oidc_id_token=use_casdoor,
            casdoor_org=casdoor_org if use_casdoor else None,
            casdoor_app=casdoor_app if use_casdoor else None,
            capabilities=ProviderCapabilities(
                supported_surfaces=("desktop_web", "macos_native"),
                supports_desktop_web_qr=True,
                supports_wechat_in_app=False,
                supports_native_mobile_sdk=False,
                requires_system_browser_or_sdk=True,
            ),
        ),
        "wechat_in_app": OAuthProviderConfig(
            provider_id="wechat_in_app",
            display_name="WeChat In-App",
            region_group="domestic",
            protocol="casdoor_oidc" if use_casdoor else "oauth2",
            issuer=base if use_casdoor else "https://open.weixin.qq.com",
            authorization_endpoint=_ep("/login/oauth/authorize", "https://open.weixin.qq.com/connect/oauth2/authorize"),
            token_endpoint=_ep("/api/login/oauth/access_token", "https://api.weixin.qq.com/sns/oauth2/access_token"),
            userinfo_endpoint=_ep("/api/userinfo", "https://api.weixin.qq.com/sns/userinfo"),
            jwks_uri=f"{base}/.well-known/jwks" if use_casdoor else None,
            default_scopes=("snsapi_userinfo",),
            allowed_scopes=frozenset({"openid", "snsapi_base", "snsapi_userinfo"}),
            use_oidc_id_token=use_casdoor,
            casdoor_org=casdoor_org if use_casdoor else None,
            casdoor_app=casdoor_app if use_casdoor else None,
            capabilities=ProviderCapabilities(
                supported_surfaces=("wechat_in_app_browser",),
                supports_desktop_web_qr=False,
                supports_wechat_in_app=True,
                supports_native_mobile_sdk=False,
                requires_system_browser_or_sdk=True,
            ),
        ),
        "wechat_mobile_sdk": OAuthProviderConfig(
            provider_id="wechat_mobile_sdk",
            display_name="WeChat Mobile SDK",
            region_group="domestic",
            protocol="casdoor_oidc" if use_casdoor else "oauth2",
            issuer=base if use_casdoor else "https://open.weixin.qq.com",
            authorization_endpoint=_ep("/login/oauth/authorize", "weixin://app/oauth"),
            token_endpoint=_ep("/api/login/oauth/access_token", "https://api.weixin.qq.com/sns/oauth2/access_token"),
            userinfo_endpoint=_ep("/api/userinfo", "https://api.weixin.qq.com/sns/userinfo"),
            jwks_uri=f"{base}/.well-known/jwks" if use_casdoor else None,
            default_scopes=("snsapi_userinfo",),
            allowed_scopes=frozenset({"openid", "snsapi_userinfo"}),
            use_oidc_id_token=use_casdoor,
            casdoor_org=casdoor_org if use_casdoor else None,
            casdoor_app=casdoor_app if use_casdoor else None,
            capabilities=ProviderCapabilities(
                supported_surfaces=("ios_native", "android_native"),
                supports_desktop_web_qr=False,
                supports_wechat_in_app=False,
                supports_native_mobile_sdk=True,
                requires_system_browser_or_sdk=True,
            ),
        ),
        "google": OAuthProviderConfig(
            provider_id="google",
            display_name="Google",
            region_group="international",
            protocol="casdoor_oidc" if use_casdoor else "oidc",
            issuer=base if use_casdoor else "https://accounts.google.com",
            authorization_endpoint=_ep("/login/oauth/authorize", "https://accounts.google.com/o/oauth2/v2/auth"),
            token_endpoint=_ep("/api/login/oauth/access_token", "https://oauth2.googleapis.com/token"),
            userinfo_endpoint=_ep("/api/userinfo", "https://openidconnect.googleapis.com/v1/userinfo"),
            jwks_uri=f"{base}/.well-known/jwks" if use_casdoor else "https://www.googleapis.com/oauth2/v3/certs",
            default_scopes=("openid", "profile"),
            allowed_scopes=frozenset({"openid", "profile", "email"}),
            use_oidc_id_token=True,
            casdoor_org=casdoor_org if use_casdoor else None,
            casdoor_app=casdoor_app if use_casdoor else None,
            capabilities=ProviderCapabilities(
                supported_surfaces=("desktop_web", "macos_native", "ios_native", "android_native", "cli"),
                requires_system_browser_or_sdk=True,
            ),
        ),
        "apple": OAuthProviderConfig(
            provider_id="apple",
            display_name="Sign in with Apple",
            region_group="international",
            protocol="casdoor_oidc" if use_casdoor else "oidc",
            issuer=base if use_casdoor else "https://appleid.apple.com",
            authorization_endpoint=_ep("/login/oauth/authorize", "https://appleid.apple.com/auth/authorize"),
            token_endpoint=_ep("/api/login/oauth/access_token", "https://appleid.apple.com/auth/token"),
            userinfo_endpoint=None,
            jwks_uri=f"{base}/.well-known/jwks" if use_casdoor else "https://appleid.apple.com/auth/keys",
            default_scopes=("openid", "name", "email"),
            allowed_scopes=frozenset({"openid", "profile", "name", "email"}),
            use_oidc_id_token=True,
            casdoor_org=casdoor_org if use_casdoor else None,
            casdoor_app=casdoor_app if use_casdoor else None,
            capabilities=ProviderCapabilities(
                supported_surfaces=("ios_native", "macos_native", "desktop_web", "android_native"),
                requires_system_browser_or_sdk=True,
            ),
        ),
        "local_passkey": OAuthProviderConfig(
            provider_id="local_passkey",
            display_name="Local Passkey (WebAuthn)",
            region_group="local",
            protocol="local_passkey",
            issuer="webauthn://mimi.local",
            default_scopes=("openid",),
            allowed_scopes=frozenset({"openid", "profile"}),
            pkce_required=False,
            use_oidc_id_token=False,
            capabilities=ProviderCapabilities(
                supported_surfaces=tuple(sorted(VALID_CLIENT_SURFACES)),
                requires_system_browser_or_sdk=False,
                offline_capable=True,
            ),
        ),
        "local_account": OAuthProviderConfig(
            provider_id="local_account",
            display_name="Local Account",
            region_group="local",
            protocol="local_account",
            issuer="local://mimi.local",
            default_scopes=("openid",),
            allowed_scopes=frozenset({"openid", "profile"}),
            pkce_required=False,
            use_oidc_id_token=False,
            capabilities=ProviderCapabilities(
                supported_surfaces=tuple(sorted(VALID_CLIENT_SURFACES)),
                requires_system_browser_or_sdk=False,
                offline_capable=True,
            ),
        ),
    }

    if overrides:
        defaults.update(overrides)
    return CasdoorProviderRegistry(defaults.values(), casdoor_endpoint=casdoor_endpoint)


class CasdoorProviderRegistry:
    """Registry of Casdoor-compatible OIDC/OAuth2 and local/self-hosted identity providers."""

    def __init__(
        self,
        providers: Sequence[OAuthProviderConfig] | Iterable[OAuthProviderConfig] = (),
        *,
        casdoor_endpoint: str | None = None,
    ) -> None:
        self._casdoor_endpoint = casdoor_endpoint
        self._providers: dict[str, OAuthProviderConfig] = {}
        for cfg in providers:
            self.register(cfg)

    def register(self, cfg: OAuthProviderConfig) -> None:
        self._providers[cfg.provider_id] = cfg

    def get(self, provider_id: str) -> OAuthProviderConfig:
        cfg = self._providers.get(provider_id)
        if cfg is None or not cfg.enabled:
            raise ProviderConfigError("E_UNKNOWN_PROVIDER", f"Unknown or disabled provider: {provider_id!r}")
        return cfg

    def list_providers(self) -> tuple[OAuthProviderConfig, ...]:
        return tuple(self._providers.values())

    def validate_surface(self, provider_id: str, client_surface: str) -> OAuthProviderConfig:
        if client_surface not in VALID_CLIENT_SURFACES:
            raise ProviderSurfaceError("E_INVALID_SURFACE", f"Unsupported client_surface: {client_surface!r}")
        cfg = self.get(provider_id)
        if not cfg.capabilities.supports_surface(client_surface):
            raise ProviderSurfaceError(
                "E_SURFACE_UNSUPPORTED",
                (
                    f"Provider {provider_id!r} cannot be used on surface {client_surface!r}; "
                    f"supported surfaces={list(cfg.capabilities.supported_surfaces)}"
                ),
                details={
                    "provider_id": provider_id,
                    "client_surface": client_surface,
                    "supported_surfaces": list(cfg.capabilities.supported_surfaces),
                },
            )
        return cfg

    def get_login_entry_options(
        self,
        *,
        region: str = "domestic",
        client_surface: str = "desktop_web",
        client_ip: str | None = None,  # Ignored intentionally: never geo-lock by IP!
    ) -> dict[str, Any]:
        """Return region-appropriate login options with explicit switcher and Apple 4.8/5.1.1 metadata."""
        _ = client_ip  # Explicitly unused: region switching is user-controlled, never IP-locked.
        if region not in VALID_REGIONS:
            raise ProviderConfigError("E_INVALID_REGION", f"region must be one of {sorted(VALID_REGIONS)}")
        if client_surface not in VALID_CLIENT_SURFACES:
            raise ProviderSurfaceError("E_INVALID_SURFACE", f"Unsupported client_surface: {client_surface!r}")

        if region == "domestic":
            preferred_order = [
                "qq",
                "wechat_web_qr",
                "wechat_in_app",
                "wechat_mobile_sdk",
                "apple",
                "google",
                "local_passkey",
                "local_account",
            ]
        else:
            preferred_order = [
                "google",
                "apple",
                "qq",
                "wechat_web_qr",
                "wechat_in_app",
                "wechat_mobile_sdk",
                "local_passkey",
                "local_account",
            ]

        selected: list[dict[str, Any]] = []
        selected_ids: list[str] = []
        for pid in preferred_order:
            cfg = self._providers.get(pid)
            if cfg is None or not cfg.enabled:
                continue
            if not cfg.capabilities.supports_surface(client_surface):
                continue
            # Keep default list focused by region while allowing explicit switcher to the other region
            if cfg.region_group not in (region, "local"):
                # On iOS native, Apple 4.8 requires Sign in with Apple whenever any third-party social login is present
                if not (client_surface == "ios_native" and pid == "apple"):
                    continue
            selected.append(cfg.to_public_dict())
            selected_ids.append(pid)

        social_ids = [
            pid for pid in selected_ids if pid not in ("local_passkey", "local_account")
        ]
        apple_4_8_compliant = True
        if client_surface == "ios_native" and social_ids and "apple" not in selected_ids:
            apple_4_8_compliant = False

        return {
            "region": region,
            "client_surface": client_surface,
            "explicit_region_switcher": True,
            "available_regions": sorted(VALID_REGIONS),
            "ip_geo_locked": False,
            "providers": selected,
            "provider_ids": selected_ids,
            "apple_4_8_compliant": apple_4_8_compliant,
            "apple_5_1_1_deletion_supported": True,
        }

    def evaluate_readiness_summary(self) -> dict[str, Any]:
        items = {cfg.provider_id: cfg.evaluate_readiness().to_dict() for cfg in self._providers.values()}
        external = [v for k, v in items.items() if k not in ("local_passkey", "local_account")]
        all_external_prod_ready = bool(external) and all(v["production_login_pass"] for v in external)
        return {
            "providers": items,
            "third_party_production_login_pass": all_external_prod_ready,
            "local_offline_ready": any(
                v["status"] == "LOCAL_READY" for v in items.values()
            ),
        }


# ---------------------------------------------------------------------------
# Public Domain Records (Zero Raw Secrets)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MimiAccount:
    account_id: str
    display_name: str
    primary_region: str
    status: str
    local_passkey_enabled: bool
    commercial_tier: str
    hosted_balance_micros: int
    created_at: str
    updated_at: str
    deleted_at: str | None = None
    billing_audit_retained: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "display_name": self.display_name,
            "primary_region": self.primary_region,
            "status": self.status,
            "local_passkey_enabled": self.local_passkey_enabled,
            "commercial_tier": self.commercial_tier,
            "hosted_balance_micros": self.hosted_balance_micros,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "deleted_at": self.deleted_at,
            "billing_audit_retained": self.billing_audit_retained,
        }


@dataclass(frozen=True)
class LinkedIdentityRecord:
    identity_id: str
    account_id: str
    provider_id: str
    issuer: str
    subject: str
    wechat_union_id: str | None
    profile_name: str | None
    profile_email: str | None
    email_verified: bool
    linked_at: str
    last_login_at: str | None
    revoked: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity_id": self.identity_id,
            "account_id": self.account_id,
            "provider_id": self.provider_id,
            "issuer": self.issuer,
            "subject": self.subject,
            "wechat_union_id": self.wechat_union_id,
            "profile_name": self.profile_name,
            "profile_email": self.profile_email,
            "email_verified": self.email_verified,
            "linked_at": self.linked_at,
            "last_login_at": self.last_login_at,
            "revoked": self.revoked,
        }


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    account_id: str
    provider_id: str
    device_id: str | None
    generation: int
    issued_at: str
    expires_at: str
    last_rotated_at: str | None
    revoked: bool
    revocation_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "account_id": self.account_id,
            "provider_id": self.provider_id,
            "device_id": self.device_id,
            "generation": self.generation,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "last_rotated_at": self.last_rotated_at,
            "revoked": self.revoked,
            "revocation_reason": self.revocation_reason,
        }


@dataclass(frozen=True)
class DevicePairingRecord:
    device_id: str
    account_id: str
    device_label: str
    platform: str
    credential_id: str | None
    sign_count: int
    paired_at: str
    last_seen_at: str | None
    revoked: bool
    revocation_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "account_id": self.account_id,
            "device_label": self.device_label,
            "platform": self.platform,
            "credential_id": self.credential_id,
            "sign_count": self.sign_count,
            "paired_at": self.paired_at,
            "last_seen_at": self.last_seen_at,
            "revoked": self.revoked,
            "revocation_reason": self.revocation_reason,
        }


@dataclass(frozen=True)
class OAuthAuthorizationRequest:
    tx_id: str
    provider_id: str
    flow_type: str
    authorization_url: str
    state: str
    redirect_uri: str
    scopes: tuple[str, ...]
    code_challenge: str
    code_challenge_method: str
    expires_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "tx_id": self.tx_id,
            "provider_id": self.provider_id,
            "flow_type": self.flow_type,
            "authorization_url": self.authorization_url,
            "state": self.state,
            "redirect_uri": self.redirect_uri,
            "scopes": list(self.scopes),
            "code_challenge": self.code_challenge,
            "code_challenge_method": self.code_challenge_method,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class AuthLoginResult:
    account: MimiAccount
    identity: LinkedIdentityRecord
    session: SessionRecord
    raw_session_token: str = field(repr=False)
    created_new_account: bool
    device: DevicePairingRecord | None = None
    provider_readiness: ProviderReadiness | None = None

    def to_public_dict(self) -> dict[str, Any]:
        """Sanitized public view (omits raw_session_token for logs/telemetry)."""
        return {
            "account": self.account.to_dict(),
            "identity": self.identity.to_dict(),
            "session": self.session.to_dict(),
            "created_new_account": self.created_new_account,
            "device": self.device.to_dict() if self.device else None,
            "provider_readiness": self.provider_readiness.to_dict() if self.provider_readiness else None,
        }


@dataclass(frozen=True)
class BillingAuditRecord:
    audit_entry_id: str
    account_id: str
    event_kind: str
    amount_micros: int
    currency: str
    reference_id: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "audit_entry_id": self.audit_entry_id,
            "account_id": self.account_id,
            "event_kind": self.event_kind,
            "amount_micros": self.amount_micros,
            "currency": self.currency,
            "reference_id": self.reference_id,
            "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# Main Account Authority
# ---------------------------------------------------------------------------

class AccountAuthAuthority:
    """Mimi identity and sessions, independent of model and external-service auth.

    A configured vault_purge_hook(account_id) must purge only that Mimi account's
    vault scope and be idempotent. Pending purges are retried on restart with the
    hook configured. The hook runs after durable revocation and outside SQLite
    transactions.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        registry: CasdoorProviderRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
        tx_ttl_seconds: int = 300,
        session_ttl_seconds: int = 86400 * 7,
        http_timeout_seconds: float = 10.0,
        ssl_context: ssl.SSLContext | None = None,
        passkey_rp_id: str = "mimi.local",
        passkey_rp_name: str = "Mimi Assistant",
        passkey_allowed_origins: Sequence[str] = ("https://mimi.local",),
        deletion_preflight_hook: Callable[[str], Mapping[str, Any]] | None = None,
        vault_purge_hook: Callable[[str], object] | None = None,
    ) -> None:
        self._db_path = Path(db_path)
        self.registry = registry or build_default_registry()
        self._clock = clock
        self._tx_ttl_seconds = int(tx_ttl_seconds)
        self._session_ttl_seconds = int(session_ttl_seconds)
        self._http_timeout = float(http_timeout_seconds)
        self._ssl_context = ssl_context
        self._deletion_preflight_hook = deletion_preflight_hook
        self._vault_purge_hook = vault_purge_hook
        self._vault_purge_lock = threading.Lock()
        self._lock = threading.RLock()
        self._jwks_cache: dict[str, tuple[datetime, list[dict[str, Any]]]] = {}
        self._local_signup_challenges: dict[str, dict[str, Any]] = {}

        if _PASSKEY_AVAILABLE:
            self._passkey_rp = MimiPasskeyRP(
                rp_id=passkey_rp_id,
                rp_name=passkey_rp_name,
                allowed_origins=passkey_allowed_origins,
            )
        else:  # pragma: no cover
            self._passkey_rp = None

        self._conn = self._open_wal_db(self._db_path)
        self._init_schema()
        self._rehydrate_passkeys()
        self._enforce_db_permissions()
        try:
            self.retry_pending_vault_purges()
        except AccountAuthError:
            self.close()
            raise

    def close(self) -> None:
        with self._lock:
            if getattr(self, "_conn", None) is not None:
                self._conn.close()
                self._conn = None  # type: ignore[assignment]

    def __enter__(self) -> "AccountAuthAuthority":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def _now(self) -> datetime:
        return _utc_now(self._clock)

    def _known_provider_secrets(self) -> tuple[str, ...]:
        secrets_list: list[str] = []
        for cfg in self.registry.list_providers():
            if cfg.client_secret:
                secrets_list.append(cfg.client_secret)
        return tuple(secrets_list)

    # ------------------------------------------------------------------
    # SQLite Setup & Atomic Transaction Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _open_wal_db(path: Path) -> sqlite3.Connection:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        os.chmod(path, 0o600)
        conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _enforce_db_permissions(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self._db_path}{suffix}")
            if p.exists():
                os.chmod(p, 0o600)

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mimi_accounts (
                    account_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    primary_region TEXT NOT NULL DEFAULT 'domestic',
                    status TEXT NOT NULL DEFAULT 'active',
                    local_passkey_enabled INTEGER NOT NULL DEFAULT 0,
                    local_secret_hash TEXT,
                    commercial_tier TEXT NOT NULL DEFAULT 'T0',
                    hosted_balance_micros INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT,
                    deletion_disclosure_accepted INTEGER NOT NULL DEFAULT 0,
                    billing_audit_retained INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS account_identities (
                    identity_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES mimi_accounts(account_id),
                    provider_id TEXT NOT NULL,
                    issuer TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    wechat_union_id TEXT,
                    wechat_open_id TEXT,
                    profile_name TEXT,
                    profile_email TEXT,
                    avatar_url TEXT,
                    email_verified INTEGER NOT NULL DEFAULT 0,
                    linked_at TEXT NOT NULL,
                    last_login_at TEXT,
                    revoked INTEGER NOT NULL DEFAULT 0
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_active_identity_key
                    ON account_identities(provider_id, issuer, subject)
                    WHERE revoked = 0;

                CREATE INDEX IF NOT EXISTS idx_active_wechat_union_id
                    ON account_identities(wechat_union_id)
                    WHERE wechat_union_id IS NOT NULL AND wechat_union_id != '' AND revoked = 0;

                CREATE TABLE IF NOT EXISTS account_sessions (
                    session_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES mimi_accounts(account_id),
                    token_hash TEXT NOT NULL UNIQUE,
                    provider_id TEXT NOT NULL,
                    device_id TEXT,
                    generation INTEGER NOT NULL DEFAULT 1,
                    issued_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    last_rotated_at TEXT,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    revoked_at TEXT,
                    revocation_reason TEXT
                );

                CREATE TABLE IF NOT EXISTS device_pairings (
                    device_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES mimi_accounts(account_id),
                    device_label TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    credential_id TEXT,
                    credential_blob_b64 TEXT,
                    rp_id TEXT,
                    origin TEXT,
                    sign_count INTEGER NOT NULL DEFAULT 0,
                    paired_at TEXT NOT NULL,
                    last_seen_at TEXT,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    revoked_at TEXT,
                    revocation_reason TEXT
                );

                CREATE TABLE IF NOT EXISTS oauth_transactions (
                    tx_id TEXT PRIMARY KEY,
                    state_hash TEXT NOT NULL UNIQUE,
                    provider_id TEXT NOT NULL,
                    flow_type TEXT NOT NULL,
                    target_account_id TEXT,
                    nonce TEXT NOT NULL,
                    code_verifier TEXT,
                    redirect_uri TEXT NOT NULL,
                    requested_scopes TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed INTEGER NOT NULL DEFAULT 0,
                    consumed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS auth_audit_log (
                    audit_id TEXT PRIMARY KEY,
                    account_id TEXT,
                    event_type TEXT NOT NULL,
                    provider_id TEXT,
                    outcome TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS account_obligations (
                    account_id TEXT PRIMARY KEY REFERENCES mimi_accounts(account_id),
                    in_flight_tasks INTEGER NOT NULL DEFAULT 0,
                    pending_billing_count INTEGER NOT NULL DEFAULT 0,
                    pending_refund_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_vault_purges (
                    account_id TEXT PRIMARY KEY REFERENCES mimi_accounts(account_id),
                    purge_id TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS billing_audit_trail (
                    audit_entry_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    event_kind TEXT NOT NULL,
                    amount_micros INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    reference_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _run_write_tx(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        """Execute `fn(conn)` inside a `BEGIN IMMEDIATE` transaction with busy retries."""
        with self._lock:
            last_exc: Exception | None = None
            for attempt in range(8):
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                    try:
                        res = fn(self._conn)
                        self._conn.execute("COMMIT")
                        self._enforce_db_permissions()
                        return res
                    except BaseException:
                        try:
                            self._conn.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                        raise
                except sqlite3.OperationalError as exc:
                    if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                        last_exc = exc
                        time.sleep(0.01 * (attempt + 1))
                        continue
                    raise
            raise last_exc  # type: ignore[misc]

    def _append_audit_locked(
        self,
        conn: sqlite3.Connection,
        *,
        event_type: str,
        outcome: str,
        account_id: str | None = None,
        provider_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        sanitized = _redact_mapping(detail, extra_secrets=self._known_provider_secrets())
        conn.execute(
            """
            INSERT INTO auth_audit_log (audit_id, account_id, event_type, provider_id, outcome, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"aud_{secrets.token_hex(12)}",
                account_id,
                event_type,
                provider_id,
                outcome,
                json.dumps(sanitized, sort_keys=True, ensure_ascii=False),
                _iso_z(self._now()),
            ),
        )

    def list_audit_events(self, *, account_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            if account_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM auth_audit_log WHERE account_id = ? ORDER BY created_at DESC LIMIT ?",
                    (account_id, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM auth_audit_log ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [
            {
                "audit_id": r["audit_id"],
                "account_id": r["account_id"],
                "event_type": r["event_type"],
                "provider_id": r["provider_id"],
                "outcome": r["outcome"],
                "detail": json.loads(r["detail_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Row Converters
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_account(row: sqlite3.Row) -> MimiAccount:
        return MimiAccount(
            account_id=row["account_id"],
            display_name=row["display_name"],
            primary_region=row["primary_region"],
            status=row["status"],
            local_passkey_enabled=bool(row["local_passkey_enabled"]),
            commercial_tier=row["commercial_tier"],
            hosted_balance_micros=int(row["hosted_balance_micros"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            deleted_at=row["deleted_at"],
            billing_audit_retained=bool(row["billing_audit_retained"]),
        )

    @staticmethod
    def _row_to_identity(row: sqlite3.Row) -> LinkedIdentityRecord:
        return LinkedIdentityRecord(
            identity_id=row["identity_id"],
            account_id=row["account_id"],
            provider_id=row["provider_id"],
            issuer=row["issuer"],
            subject=row["subject"],
            wechat_union_id=row["wechat_union_id"],
            profile_name=row["profile_name"],
            profile_email=row["profile_email"],
            email_verified=bool(row["email_verified"]),
            linked_at=row["linked_at"],
            last_login_at=row["last_login_at"],
            revoked=bool(row["revoked"]),
        )

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> SessionRecord:
        return SessionRecord(
            session_id=row["session_id"],
            account_id=row["account_id"],
            provider_id=row["provider_id"],
            device_id=row["device_id"],
            generation=int(row["generation"]),
            issued_at=row["issued_at"],
            expires_at=row["expires_at"],
            last_rotated_at=row["last_rotated_at"],
            revoked=bool(row["revoked"]),
            revocation_reason=row["revocation_reason"],
        )

    @staticmethod
    def _row_to_device(row: sqlite3.Row) -> DevicePairingRecord:
        return DevicePairingRecord(
            device_id=row["device_id"],
            account_id=row["account_id"],
            device_label=row["device_label"],
            platform=row["platform"],
            credential_id=row["credential_id"],
            sign_count=int(row["sign_count"]),
            paired_at=row["paired_at"],
            last_seen_at=row["last_seen_at"],
            revoked=bool(row["revoked"]),
            revocation_reason=row["revocation_reason"],
        )

    # ------------------------------------------------------------------
    # OAuth2 / OIDC Login & Explicit Account Linking
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_scopes(cfg: OAuthProviderConfig, requested_scopes: Sequence[str] | None) -> tuple[str, ...]:
        scopes = tuple(requested_scopes) if requested_scopes is not None else cfg.default_scopes
        if not scopes:
            raise DisallowedScopeError("E_DISALLOWED_SCOPE", "At least one minimal identity scope is required")
        for sc in scopes:
            if not isinstance(sc, str) or sc not in MINIMAL_IDENTITY_SCOPES or sc not in cfg.allowed_scopes:
                raise DisallowedScopeError(
                    "E_DISALLOWED_SCOPE",
                    f"Scope {sc!r} is forbidden for login/identity provider {cfg.provider_id!r}; "
                    "content/mail/drive access must be authorized via MGRS/Vault",
                    details={"provider_id": cfg.provider_id, "scope": sc},
                )
        return scopes

    @staticmethod
    def _validate_exact_redirect_uri(cfg: OAuthProviderConfig, redirect_uri: str) -> str:
        clean = _validate_redirect_uri_syntax(redirect_uri)
        if clean not in cfg.allowed_redirect_uris:
            raise RedirectUriError(
                "E_INVALID_REDIRECT_URI",
                f"redirect_uri {clean!r} is not in exact allowlist for provider {cfg.provider_id!r}",
                details={"provider_id": cfg.provider_id},
            )
        return clean

    def begin_oauth_login(
        self,
        provider_id: str,
        *,
        redirect_uri: str,
        client_surface: str = "desktop_web",
        scopes: Sequence[str] | None = None,
    ) -> OAuthAuthorizationRequest:
        """Start an OAuth2/OIDC login transaction with cryptographic state, nonce, and PKCE S256."""
        return self._begin_oauth_tx(
            provider_id=provider_id,
            flow_type="login",
            target_account_id=None,
            redirect_uri=redirect_uri,
            client_surface=client_surface,
            scopes=scopes,
        )

    def begin_oauth_link(
        self,
        session_token: str,
        provider_id: str,
        *,
        redirect_uri: str,
        client_surface: str = "desktop_web",
        scopes: Sequence[str] | None = None,
    ) -> OAuthAuthorizationRequest:
        """Start explicit cross-provider identity linking bound to an authenticated Mimi session."""
        session, account = self._require_valid_session(session_token)
        if account.status != "active":
            raise AccountLinkError("E_ACCOUNT_INACTIVE", "Cannot link identity to inactive/deleted account")
        return self._begin_oauth_tx(
            provider_id=provider_id,
            flow_type="link",
            target_account_id=session.account_id,
            redirect_uri=redirect_uri,
            client_surface=client_surface,
            scopes=scopes,
        )

    def _begin_oauth_tx(
        self,
        *,
        provider_id: str,
        flow_type: str,
        target_account_id: str | None,
        redirect_uri: str,
        client_surface: str,
        scopes: Sequence[str] | None,
    ) -> OAuthAuthorizationRequest:
        cfg = self.registry.validate_surface(provider_id, client_surface)
        if cfg.protocol in ("local_passkey", "local_account"):
            raise ProviderConfigError("E_LOCAL_PROVIDER_NO_OAUTH", f"{provider_id!r} uses local auth, not OAuth")
        if not cfg.authorization_endpoint or not cfg.token_endpoint:
            raise ProviderConfigError("E_PROVIDER_CONFIG", f"Provider {provider_id!r} lacks OAuth endpoints")
        if not cfg.client_id:
            raise ProviderConfigError("E_WAIT_AUTH", f"Provider {provider_id!r} client_id is not configured")

        clean_redirect = self._validate_exact_redirect_uri(cfg, redirect_uri)
        clean_scopes = self._validate_scopes(cfg, scopes)

        tx_id = f"tx_{secrets.token_hex(16)}"
        state = secrets.token_urlsafe(32)
        state_hash = _sha256_hex(state)
        nonce = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = compute_pkce_challenge(code_verifier)
        now_dt = self._now()
        expires_dt = now_dt + timedelta(seconds=self._tx_ttl_seconds)

        params: dict[str, str] = {
            "response_type": "code",
            "client_id": cfg.client_id,
            "redirect_uri": clean_redirect,
            "scope": " ".join(clean_scopes),
            "state": state,
            "nonce": nonce,
        }
        if cfg.pkce_required:
            params["code_challenge"] = code_challenge
            params["code_challenge_method"] = "S256"
        if cfg.casdoor_app:
            params["provider"] = cfg.provider_id

        sep = "&" if "?" in cfg.authorization_endpoint else "?"
        auth_url = f"{cfg.authorization_endpoint}{sep}{urlencode(params)}"

        def _insert(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO oauth_transactions (
                    tx_id, state_hash, provider_id, flow_type, target_account_id,
                    nonce, code_verifier, redirect_uri, requested_scopes,
                    created_at, expires_at, consumed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    tx_id,
                    state_hash,
                    cfg.provider_id,
                    flow_type,
                    target_account_id,
                    nonce,
                    code_verifier,
                    clean_redirect,
                    json.dumps(list(clean_scopes)),
                    _iso_z(now_dt),
                    _iso_z(expires_dt),
                ),
            )
            self._append_audit_locked(
                conn,
                event_type=f"oauth_{flow_type}_begin",
                outcome="ok",
                account_id=target_account_id,
                provider_id=cfg.provider_id,
                detail={"tx_id": tx_id, "client_surface": client_surface, "scopes": list(clean_scopes)},
            )

        self._run_write_tx(_insert)
        return OAuthAuthorizationRequest(
            tx_id=tx_id,
            provider_id=cfg.provider_id,
            flow_type=flow_type,
            authorization_url=auth_url,
            state=state,
            redirect_uri=clean_redirect,
            scopes=clean_scopes,
            code_challenge=code_challenge,
            code_challenge_method="S256",
            expires_at=_iso_z(expires_dt),
        )

    def complete_oauth_callback(
        self,
        *,
        state: str,
        redirect_uri: str,
        code: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
        provider_id: str | None = None,
        active_session_token: str | None = None,
        device_label: str | None = None,
        platform: str = "desktop_web",
        primary_region: str = "domestic",
    ) -> AuthLoginResult:
        """Complete single-use OAuth/OIDC callback with strict state, PKCE, ID-token, and identity checks."""
        if not isinstance(state, str) or not state.strip():
            raise OAuthStateError("E_INVALID_OR_REPLAYED_STATE", "Missing OAuth state parameter")

        clean_redirect = _validate_redirect_uri_syntax(redirect_uri)
        state_hash = _sha256_hex(state.strip())
        now_dt = self._now()

        def _consume_tx(conn: sqlite3.Connection) -> dict[str, Any]:
            row = conn.execute(
                "SELECT * FROM oauth_transactions WHERE state_hash = ?",
                (state_hash,),
            ).fetchone()
            if row is None:
                self._append_audit_locked(
                    conn,
                    event_type="oauth_callback",
                    outcome="denied",
                    provider_id=provider_id,
                    detail={"reason": "unknown_state"},
                )
                raise OAuthStateError("E_INVALID_OR_REPLAYED_STATE", "Unknown OAuth state (possible CSRF)")

            cur = conn.execute(
                """
                UPDATE oauth_transactions
                SET consumed = 1, consumed_at = ?, code_verifier = NULL
                WHERE state_hash = ? AND consumed = 0
                """,
                (_iso_z(now_dt), state_hash),
            )
            if cur.rowcount != 1:
                self._append_audit_locked(
                    conn,
                    event_type="oauth_callback",
                    outcome="denied",
                    account_id=row["target_account_id"],
                    provider_id=row["provider_id"],
                    detail={"tx_id": row["tx_id"], "reason": "state_replay"},
                )
                raise OAuthStateError("E_INVALID_OR_REPLAYED_STATE", "OAuth state already consumed (replay rejected)")

            return dict(row)

        tx = self._run_write_tx(_consume_tx)

        if now_dt >= _parse_iso(tx["expires_at"]):
            self._audit_standalone("oauth_callback", "denied", tx["target_account_id"], tx["provider_id"], {"reason": "state_expired"})
            raise OAuthStateError("E_STATE_EXPIRED", "OAuth state expired")

        if provider_id is not None and provider_id != tx["provider_id"]:
            raise OAuthStateError("E_PROVIDER_MISMATCH", "Callback provider_id does not match transaction")

        if clean_redirect != tx["redirect_uri"]:
            raise RedirectUriError("E_INVALID_REDIRECT_URI", "Callback redirect_uri does not match transaction")

        if error:
            self._audit_standalone(
                "oauth_callback",
                "denied",
                tx["target_account_id"],
                tx["provider_id"],
                {"error": str(error), "error_description": str(error_description or "")},
            )
            raise OAuthCallbackError(
                "E_OAUTH_DENIED",
                f"Provider returned OAuth error {error!r}: {error_description or 'cancelled/denied'}",
                details={"provider_id": tx["provider_id"], "oauth_error": str(error)},
            )

        if not isinstance(code, str) or not code.strip():
            raise OAuthCallbackError("E_OAUTH_NO_CODE", "Missing authorization code in OAuth callback")

        if tx["flow_type"] == "link":
            if not active_session_token:
                raise AccountLinkError(
                    "E_LINK_AUTH_REQUIRED",
                    "Active authenticated Mimi session is required to complete cross-provider linking",
                )
            active_sess, active_acct = self._require_valid_session(active_session_token)
            if active_acct.status != "active" or active_sess.account_id != tx["target_account_id"]:
                raise AccountLinkError(
                    "E_LINK_AUTH_REQUIRED",
                    "Active session does not match the account that initiated identity linking",
                )

        cfg = self.registry.get(tx["provider_id"])
        token_payload = self._exchange_code_for_tokens(
            cfg=cfg,
            code=code.strip(),
            redirect_uri=tx["redirect_uri"],
            code_verifier=tx["code_verifier"],
        )

        identity_claims = self._verify_and_extract_identity(
            cfg=cfg,
            token_payload=token_payload,
            expected_nonce=tx["nonce"],
        )

        # Explicitly scrub raw provider tokens before any persistence/audit/return
        token_payload.clear()

        return self._finalize_identity_and_session(
            cfg=cfg,
            flow_type=tx["flow_type"],
            target_account_id=tx["target_account_id"],
            identity_claims=identity_claims,
            device_label=device_label,
            platform=platform,
            primary_region=primary_region,
        )

    def _audit_standalone(
        self,
        event_type: str,
        outcome: str,
        account_id: str | None,
        provider_id: str | None,
        detail: Mapping[str, Any],
    ) -> None:
        self._run_write_tx(
            lambda conn: self._append_audit_locked(
                conn,
                event_type=event_type,
                outcome=outcome,
                account_id=account_id,
                provider_id=provider_id,
                detail=detail,
            )
        )

    # ------------------------------------------------------------------
    # HTTP Exchange & Cryptographic OIDC ID Token Verification
    # ------------------------------------------------------------------

    def _http_json(
        self,
        url: str,
        *,
        method: str = "GET",
        form_data: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        req_headers = {"Accept": "application/json", **(dict(headers or {}))}
        body: bytes | None = None
        if form_data is not None:
            body = urlencode(form_data).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        req = Request(url, data=body, headers=req_headers, method=method)
        try:
            with urlopen(req, timeout=self._http_timeout, context=self._ssl_context) as resp:
                raw = resp.read().decode("utf-8")
        except HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:256]
            except Exception:
                pass
            sanitized = _redact_value(err_body, extra_secrets=self._known_provider_secrets())
            raise OAuthCallbackError(
                "E_OAUTH_EXCHANGE_FAILED",
                f"Upstream OAuth endpoint HTTP {exc.code}: {sanitized}",
                details={"status": exc.code},
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise OAuthCallbackError(
                "E_PROVIDER_UNREACHABLE",
                f"OAuth provider unreachable: {type(exc).__name__}",
            ) from exc

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OAuthCallbackError("E_OAUTH_EXCHANGE_FAILED", "Provider returned invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise OAuthCallbackError("E_OAUTH_EXCHANGE_FAILED", "Provider JSON response must be an object")
        return parsed

    def _exchange_code_for_tokens(
        self,
        *,
        cfg: OAuthProviderConfig,
        code: str,
        redirect_uri: str,
        code_verifier: str | None,
    ) -> dict[str, Any]:
        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": cfg.client_id,
        }
        if cfg.client_secret:
            form["client_secret"] = cfg.client_secret
        if cfg.pkce_required:
            if not code_verifier:
                raise OAuthCallbackError("E_PKCE_MISSING", "Missing PKCE code_verifier for transaction")
            form["code_verifier"] = code_verifier

        payload = self._http_json(cfg.token_endpoint, method="POST", form_data=form)
        if "error" in payload:
            raise OAuthCallbackError(
                "E_OAUTH_EXCHANGE_FAILED",
                f"Token endpoint error: {payload.get('error')}",
                details={"provider_id": cfg.provider_id, "oauth_error": str(payload.get("error"))},
            )
        return payload

    def _fetch_jwks(self, jwks_uri: str, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        now_dt = self._now()
        cached = self._jwks_cache.get(jwks_uri)
        if not force_refresh and cached is not None and (now_dt - cached[0]).total_seconds() < 300:
            return cached[1]
        doc = self._http_json(jwks_uri, method="GET")
        keys = doc.get("keys")
        if not isinstance(keys, list) or not keys:
            raise TokenVerificationError("E_JWKS_INVALID", "JWKS endpoint returned no signing keys")
        key_list = [k for k in keys if isinstance(k, dict)]
        self._jwks_cache[jwks_uri] = (now_dt, key_list)
        return key_list

    def _verify_id_token(
        self,
        *,
        cfg: OAuthProviderConfig,
        id_token: str,
        expected_nonce: str,
    ) -> dict[str, Any]:
        if not isinstance(id_token, str) or id_token.count(".") != 2:
            raise TokenVerificationError("E_TOKEN_INVALID", "Malformed OIDC id_token")

        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise TokenVerificationError("E_TOKEN_INVALID", f"Invalid JWT header: {exc}") from exc

        alg = header.get("alg")
        if not isinstance(alg, str) or alg.lower() == "none" or alg not in ALLOWED_JWT_ALGS:
            raise TokenVerificationError(
                "E_ALG_NONE_REJECTED",
                f"Rejected unsafe or unsupported JWT signing algorithm: {alg!r}",
            )

        if not cfg.jwks_uri:
            raise TokenVerificationError("E_JWKS_MISSING", f"Provider {cfg.provider_id!r} has no jwks_uri configured")

        kid = header.get("kid")
        keys = self._fetch_jwks(cfg.jwks_uri)
        selected_jwk_dict = self._match_jwk(keys, kid=kid, alg=alg)
        if selected_jwk_dict is None:
            keys = self._fetch_jwks(cfg.jwks_uri, force_refresh=True)
            selected_jwk_dict = self._match_jwk(keys, kid=kid, alg=alg)
        if selected_jwk_dict is None:
            raise TokenVerificationError("E_JWKS_NO_MATCH", f"No matching JWKS key for kid={kid!r}")

        signing_key = PyJWK.from_dict(selected_jwk_dict).key
        try:
            claims = jwt.decode(
                id_token,
                key=signing_key,
                algorithms=[alg],
                audience=cfg.client_id,
                issuer=cfg.issuer,
                options={
                    "require": ["exp", "iss", "aud", "sub"],
                    "verify_signature": True,
                    "verify_aud": True,
                    "verify_iss": True,
                    "verify_exp": False,  # Verified explicitly against authority clock below
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError as exc:
            raise TokenVerificationError("E_TOKEN_INVALID", f"ID token verification failed: {exc}") from exc

        now_ts = self._now().timestamp()
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)) or float(exp) <= now_ts - 30.0:
            raise TokenVerificationError("E_TOKEN_EXPIRED", "ID token has expired")
        nbf = claims.get("nbf")
        if nbf is not None and (not isinstance(nbf, (int, float)) or float(nbf) > now_ts + 30.0):
            raise TokenVerificationError("E_TOKEN_NOT_YET_VALID", "ID token nbf is in the future")

        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not secrets.compare_digest(token_nonce, expected_nonce):
            raise TokenVerificationError("E_NONCE_MISMATCH", "OIDC nonce mismatch")

        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise TokenVerificationError("E_TOKEN_INVALID", "OIDC id_token missing non-empty sub")

        return claims

    @staticmethod
    def _match_jwk(keys: Sequence[Mapping[str, Any]], *, kid: str | None, alg: str) -> dict[str, Any] | None:
        for k in keys:
            k_alg = k.get("alg")
            if k_alg is not None and k_alg != alg:
                continue
            if kid is not None:
                if k.get("kid") == kid:
                    return dict(k)
            else:
                return dict(k)
        return None

    def _verify_and_extract_identity(
        self,
        *,
        cfg: OAuthProviderConfig,
        token_payload: Mapping[str, Any],
        expected_nonce: str,
    ) -> dict[str, Any]:
        id_token = token_payload.get("id_token")
        access_token = token_payload.get("access_token")

        if id_token is not None:
            claims = self._verify_id_token(cfg=cfg, id_token=str(id_token), expected_nonce=expected_nonce)
            profile_name = claims.get("name") or claims.get("nickname")
            profile_email = claims.get("email")
            email_verified = bool(claims.get("email_verified", False))
            union_id = claims.get("unionid")
            open_id = claims.get("openid") or claims["sub"]
            return {
                "issuer": str(claims["iss"]),
                "subject": str(claims["sub"]),
                "wechat_union_id": str(union_id) if union_id else None,
                "wechat_open_id": str(open_id) if cfg.provider_id.startswith("wechat") else None,
                "profile_name": str(profile_name) if profile_name else None,
                "profile_email": str(profile_email) if profile_email else None,
                "email_verified": email_verified,
            }

        if cfg.use_oidc_id_token:
            raise TokenVerificationError(
                "E_ID_TOKEN_REQUIRED",
                f"OIDC provider {cfg.provider_id!r} response missing required id_token",
            )

        # OAuth2-only providers (e.g. direct QQ Connect or direct WeChat Open Platform)
        if not isinstance(access_token, str) or not access_token:
            raise OAuthCallbackError("E_OAUTH_NO_ACCESS_TOKEN", "OAuth2 provider response missing access_token")

        userinfo: dict[str, Any] = {}
        if cfg.userinfo_endpoint:
            userinfo = self._http_json(
                cfg.userinfo_endpoint,
                method="GET",
                headers={"Authorization": f"Bearer {access_token}"},
            )

        open_id = token_payload.get("openid") or userinfo.get("openid") or userinfo.get("sub")
        if not isinstance(open_id, str) or not open_id.strip():
            raise TokenVerificationError(
                "E_SUBJECT_MISSING",
                f"Provider {cfg.provider_id!r} did not return a verified openid/sub",
            )
        union_id = token_payload.get("unionid") or userinfo.get("unionid")
        profile_name = userinfo.get("nickname") or userinfo.get("name")
        avatar_url = userinfo.get("headimgurl") or userinfo.get("figureurl_qq_1") or userinfo.get("picture")
        return {
            "issuer": cfg.issuer,
            "subject": open_id.strip(),
            "wechat_union_id": str(union_id).strip() if union_id else None,
            "wechat_open_id": open_id.strip() if cfg.provider_id.startswith("wechat") else None,
            "profile_name": str(profile_name) if profile_name else None,
            "profile_email": None,
            "avatar_url": str(avatar_url) if avatar_url else None,
            "email_verified": False,
        }

    # ------------------------------------------------------------------
    # Identity Resolution, Concurrent Idempotent Signup, & Session Issuance
    # ------------------------------------------------------------------

    def _issue_session_locked(
        self,
        conn: sqlite3.Connection,
        *,
        account_id: str,
        provider_id: str,
        device_id: str | None = None,
        generation: int = 1,
    ) -> tuple[SessionRecord, str]:
        raw_token = f"mimi_sess_{secrets.token_urlsafe(32)}"
        token_hash = _sha256_hex(raw_token)
        session_id = f"sess_{secrets.token_hex(16)}"
        now_dt = self._now()
        expires_dt = now_dt + timedelta(seconds=self._session_ttl_seconds)

        conn.execute(
            """
            INSERT INTO account_sessions (
                session_id, account_id, token_hash, provider_id, device_id,
                generation, issued_at, expires_at, revoked
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                session_id,
                account_id,
                token_hash,
                provider_id,
                device_id,
                generation,
                _iso_z(now_dt),
                _iso_z(expires_dt),
            ),
        )
        row = conn.execute("SELECT * FROM account_sessions WHERE session_id = ?", (session_id,)).fetchone()
        return self._row_to_session(row), raw_token

    def _finalize_identity_and_session(
        self,
        *,
        cfg: OAuthProviderConfig,
        flow_type: str,
        target_account_id: str | None,
        identity_claims: Mapping[str, Any],
        device_label: str | None,
        platform: str,
        primary_region: str,
    ) -> AuthLoginResult:
        issuer = str(identity_claims["issuer"])
        subject = str(identity_claims["subject"])
        union_id = identity_claims.get("wechat_union_id")
        open_id = identity_claims.get("wechat_open_id")
        profile_name = identity_claims.get("profile_name")
        profile_email = identity_claims.get("profile_email")
        avatar_url = identity_claims.get("avatar_url")
        email_verified = 1 if identity_claims.get("email_verified") else 0
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> AuthLoginResult:
            existing_id_row = conn.execute(
                """
                SELECT * FROM account_identities
                WHERE provider_id = ? AND issuer = ? AND subject = ? AND revoked = 0
                """,
                (cfg.provider_id, issuer, subject),
            ).fetchone()

            if flow_type == "link":
                assert target_account_id is not None
                acct_row = conn.execute(
                    "SELECT * FROM mimi_accounts WHERE account_id = ?",
                    (target_account_id,),
                ).fetchone()
                if acct_row is None or acct_row["status"] != "active":
                    raise AccountLinkError("E_ACCOUNT_INACTIVE", "Target account is not active")

                if existing_id_row is not None:
                    if existing_id_row["account_id"] != target_account_id:
                        self._append_audit_locked(
                            conn,
                            event_type="identity_link",
                            outcome="denied",
                            account_id=target_account_id,
                            provider_id=cfg.provider_id,
                            detail={"reason": "identity_bound_to_other_account"},
                        )
                        raise AccountLinkError(
                            "E_IDENTITY_ALREADY_BOUND",
                            "External identity is already bound to a different Mimi account",
                        )
                    identity_id = existing_id_row["identity_id"]
                    conn.execute(
                        "UPDATE account_identities SET last_login_at = ? WHERE identity_id = ?",
                        (now_iso, identity_id),
                    )
                else:
                    if union_id:
                        other_union = conn.execute(
                            """
                            SELECT account_id FROM account_identities
                            WHERE wechat_union_id = ? AND revoked = 0 AND account_id != ?
                            """,
                            (union_id, target_account_id),
                        ).fetchone()
                        if other_union is not None:
                            raise AccountLinkError(
                                "E_IDENTITY_ALREADY_BOUND",
                                "WeChat UnionID is already bound to a different Mimi account",
                            )
                    identity_id = f"ident_{secrets.token_hex(12)}"
                    conn.execute(
                        """
                        INSERT INTO account_identities (
                            identity_id, account_id, provider_id, issuer, subject,
                            wechat_union_id, wechat_open_id, profile_name, profile_email,
                            avatar_url, email_verified, linked_at, last_login_at, revoked
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                        """,
                        (
                            identity_id,
                            target_account_id,
                            cfg.provider_id,
                            issuer,
                            subject,
                            union_id,
                            open_id,
                            profile_name,
                            profile_email,
                            avatar_url,
                            email_verified,
                            now_iso,
                            now_iso,
                        ),
                    )

                session, raw_token = self._issue_session_locked(
                    conn,
                    account_id=target_account_id,
                    provider_id=cfg.provider_id,
                )
                id_row = conn.execute(
                    "SELECT * FROM account_identities WHERE identity_id = ?", (identity_id,)
                ).fetchone()
                self._append_audit_locked(
                    conn,
                    event_type="identity_link",
                    outcome="ok",
                    account_id=target_account_id,
                    provider_id=cfg.provider_id,
                    detail={"identity_id": identity_id},
                )
                return AuthLoginResult(
                    account=self._row_to_account(acct_row),
                    identity=self._row_to_identity(id_row),
                    session=session,
                    raw_session_token=raw_token,
                    created_new_account=False,
                    provider_readiness=cfg.evaluate_readiness(),
                )

            # Login / First-time Signup flow
            created_new = False
            if existing_id_row is not None:
                account_id = existing_id_row["account_id"]
                acct_row = conn.execute(
                    "SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)
                ).fetchone()
                if acct_row is None or acct_row["status"] != "active":
                    raise SessionAuthError("E_ACCOUNT_DELETED", "This Mimi account has been deleted")
                identity_id = existing_id_row["identity_id"]
                conn.execute(
                    "UPDATE account_identities SET last_login_at = ? WHERE identity_id = ?",
                    (now_iso, identity_id),
                )
            else:
                # For WeChat channels only, verified union_id maps to the same Mimi account across WeChat apps
                matched_union_account_id: str | None = None
                if union_id and cfg.provider_id.startswith("wechat"):
                    union_row = conn.execute(
                        """
                        SELECT i.account_id FROM account_identities i
                        JOIN mimi_accounts a ON a.account_id = i.account_id
                        WHERE i.wechat_union_id = ? AND i.revoked = 0 AND a.status = 'active'
                        LIMIT 1
                        """,
                        (union_id,),
                    ).fetchone()
                    if union_row is not None:
                        matched_union_account_id = union_row["account_id"]

                if matched_union_account_id is not None:
                    account_id = matched_union_account_id
                else:
                    # NEVER auto-merge by email, nickname, or avatar! Create a brand new Mimi account_id.
                    account_id = f"mimi_{secrets.token_hex(12)}"
                    disp = (profile_name or f"Mimi User {account_id[-6:]}").strip()
                    region_val = primary_region if primary_region in VALID_REGIONS else "domestic"
                    conn.execute(
                        """
                        INSERT INTO mimi_accounts (
                            account_id, display_name, primary_region, status,
                            local_passkey_enabled, commercial_tier, hosted_balance_micros,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, 'active', 0, 'T0', 0, ?, ?)
                        """,
                        (account_id, disp, region_val, now_iso, now_iso),
                    )
                    created_new = True

                identity_id = f"ident_{secrets.token_hex(12)}"
                conn.execute(
                    """
                    INSERT INTO account_identities (
                        identity_id, account_id, provider_id, issuer, subject,
                        wechat_union_id, wechat_open_id, profile_name, profile_email,
                        avatar_url, email_verified, linked_at, last_login_at, revoked
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        identity_id,
                        account_id,
                        cfg.provider_id,
                        issuer,
                        subject,
                        union_id,
                        open_id,
                        profile_name,
                        profile_email,
                        avatar_url,
                        email_verified,
                        now_iso,
                        now_iso,
                    ),
                )

            device_rec: DevicePairingRecord | None = None
            device_id: str | None = None
            if device_label:
                device_id = f"dev_{secrets.token_hex(12)}"
                conn.execute(
                    """
                    INSERT INTO device_pairings (
                        device_id, account_id, device_label, platform,
                        paired_at, last_seen_at, revoked
                    ) VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (device_id, account_id, device_label, platform, now_iso, now_iso),
                )
                dev_row = conn.execute(
                    "SELECT * FROM device_pairings WHERE device_id = ?", (device_id,)
                ).fetchone()
                device_rec = self._row_to_device(dev_row)

            session, raw_token = self._issue_session_locked(
                conn,
                account_id=account_id,
                provider_id=cfg.provider_id,
                device_id=device_id,
            )
            acct_row = conn.execute("SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)).fetchone()
            id_row = conn.execute("SELECT * FROM account_identities WHERE identity_id = ?", (identity_id,)).fetchone()
            self._append_audit_locked(
                conn,
                event_type="oauth_login",
                outcome="ok",
                account_id=account_id,
                provider_id=cfg.provider_id,
                detail={"created_new_account": created_new, "session_id": session.session_id},
            )
            return AuthLoginResult(
                account=self._row_to_account(acct_row),
                identity=self._row_to_identity(id_row),
                session=session,
                raw_session_token=raw_token,
                created_new_account=created_new,
                device=device_rec,
                provider_readiness=cfg.evaluate_readiness(),
            )

        return self._run_write_tx(_tx)

    # ------------------------------------------------------------------
    # Unlink Identity
    # ------------------------------------------------------------------

    def unlink_identity(self, session_token: str, *, identity_id: str) -> LinkedIdentityRecord:
        session, account = self._require_valid_session(session_token)

        def _tx(conn: sqlite3.Connection) -> LinkedIdentityRecord:
            active_rows = conn.execute(
                "SELECT * FROM account_identities WHERE account_id = ? AND revoked = 0",
                (account.account_id,),
            ).fetchall()
            target = next((r for r in active_rows if r["identity_id"] == identity_id), None)
            if target is None:
                raise AccountLinkError("E_IDENTITY_NOT_FOUND", "Linked identity not found on active account")
            # A password verifier is backing material for a local identity, not
            # another login path. Count only identities that survive this unlink,
            # using the same write transaction as the revocation.
            secret_hash = conn.execute(
                "SELECT local_secret_hash FROM mimi_accounts WHERE account_id = ?",
                (account.account_id,),
            ).fetchone()["local_secret_hash"]
            usable_remaining = 0
            for row in active_rows:
                if row["identity_id"] == identity_id:
                    continue
                try:
                    cfg = self.registry.get(row["provider_id"])
                except ProviderConfigError:
                    continue
                if row["issuer"] != cfg.issuer:
                    continue
                if cfg.protocol == "local_account":
                    if not secret_hash:
                        continue
                    try:
                        scheme, salt, digest = secret_hash.split("$", 2)
                        if scheme != "scrypt" or not base64.b64decode(salt) or len(base64.b64decode(digest)) != 32:
                            continue
                    except (ValueError, TypeError):
                        continue
                elif cfg.protocol == "local_passkey":
                    if self._passkey_rp is None or not conn.execute(
                        """
                        SELECT 1 FROM device_pairings
                        WHERE account_id = ? AND credential_id = ? AND revoked = 0
                          AND credential_blob_b64 IS NOT NULL AND credential_blob_b64 != ''
                        """,
                        (account.account_id, row["subject"]),
                    ).fetchone():
                        continue
                elif not (
                    cfg.authorization_endpoint and cfg.token_endpoint
                    and cfg.client_id and not cfg.client_id.startswith("UNCONFIGURED")
                    and cfg.allowed_redirect_uris
                    and (cfg.is_public_client or (
                        cfg.client_secret and not cfg.client_secret.startswith("UNCONFIGURED")
                    ))
                ):
                    continue
                usable_remaining += 1
            if usable_remaining == 0:
                raise AccountLinkError(
                    "E_CANNOT_UNLINK_LAST_IDENTITY",
                    "Cannot unlink the last remaining login identity; use account deletion instead",
                )
            conn.execute(
                "UPDATE account_identities SET revoked = 1 WHERE identity_id = ?",
                (identity_id,),
            )
            updated = conn.execute(
                "SELECT * FROM account_identities WHERE identity_id = ?", (identity_id,)
            ).fetchone()
            self._append_audit_locked(
                conn,
                event_type="identity_unlink",
                outcome="ok",
                account_id=session.account_id,
                provider_id=target["provider_id"],
                detail={"identity_id": identity_id},
            )
            return self._row_to_identity(updated)

        return self._run_write_tx(_tx)

    def list_identities(self, session_token: str) -> tuple[LinkedIdentityRecord, ...]:
        _, account = self._require_valid_session(session_token)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM account_identities WHERE account_id = ? AND revoked = 0 ORDER BY linked_at",
                (account.account_id,),
            ).fetchall()
        return tuple(self._row_to_identity(r) for r in rows)

    # ------------------------------------------------------------------
    # Session Verification, Rotation, Revocation & HostSessions Adapter
    # ------------------------------------------------------------------

    def verify_session_token(self, raw_token: str) -> tuple[SessionRecord, MimiAccount]:
        return self._require_valid_session(raw_token)

    def _require_valid_session(self, raw_token: str) -> tuple[SessionRecord, MimiAccount]:
        if not isinstance(raw_token, str) or not raw_token.strip():
            raise SessionAuthError("E_SESSION_INVALID", "Missing session token")
        token_hash = _sha256_hex(raw_token.strip())
        now_dt = self._now()

        with self._lock:
            s_row = self._conn.execute(
                "SELECT * FROM account_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if s_row is None:
                raise SessionAuthError("E_SESSION_INVALID", "Unknown session token")
            if s_row["revoked"]:
                raise SessionAuthError("E_SESSION_REVOKED", "Session has been revoked")
            if now_dt >= _parse_iso(s_row["expires_at"]):
                raise SessionAuthError("E_SESSION_EXPIRED", "Session has expired")
            if s_row["device_id"]:
                d_row = self._conn.execute(
                    "SELECT revoked FROM device_pairings WHERE device_id = ?",
                    (s_row["device_id"],),
                ).fetchone()
                if d_row is not None and d_row["revoked"]:
                    raise SessionAuthError("E_SESSION_REVOKED", "Bound device has been unbound/revoked")

            a_row = self._conn.execute(
                "SELECT * FROM mimi_accounts WHERE account_id = ?",
                (s_row["account_id"],),
            ).fetchone()
            if a_row is None or a_row["status"] != "active":
                raise SessionAuthError("E_ACCOUNT_INACTIVE", "Account is deleted or inactive")

            return self._row_to_session(s_row), self._row_to_account(a_row)

    def rotate_session(self, raw_token: str) -> tuple[SessionRecord, str]:
        """Rotate session token atomically: old token is immediately invalidated."""
        old_session, account = self._require_valid_session(raw_token)
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> tuple[SessionRecord, str]:
            cur = conn.execute(
                """
                UPDATE account_sessions
                SET revoked = 1, revoked_at = ?, revocation_reason = 'rotated', last_rotated_at = ?
                WHERE session_id = ? AND revoked = 0
                """,
                (now_iso, now_iso, old_session.session_id),
            )
            if cur.rowcount != 1:
                raise SessionAuthError("E_SESSION_REVOKED", "Session already rotated or revoked")
            new_sess, new_raw = self._issue_session_locked(
                conn,
                account_id=account.account_id,
                provider_id=old_session.provider_id,
                device_id=old_session.device_id,
                generation=old_session.generation + 1,
            )
            self._append_audit_locked(
                conn,
                event_type="session_rotate",
                outcome="ok",
                account_id=account.account_id,
                provider_id=old_session.provider_id,
                detail={"old_session_id": old_session.session_id, "new_session_id": new_sess.session_id},
            )
            return new_sess, new_raw

        return self._run_write_tx(_tx)

    def logout(self, raw_token: str, *, reason: str = "user_logout") -> SessionRecord:
        """Revoke the session and its bound passkey, if any, and purge the account vault scope."""
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> SessionRecord:
            session, _ = self._require_valid_session(raw_token)
            conn.execute(
                """
                UPDATE account_sessions
                SET revoked = 1, revoked_at = ?, revocation_reason = ?
                WHERE session_id = ?
                """,
                (now_iso, reason, session.session_id),
            )
            if session.device_id and self._revoke_passkeys_locked(
                conn, session.account_id, now_iso, reason, device_id=session.device_id,
            ):
                conn.execute(
                    """
                    UPDATE account_sessions
                    SET revoked = 1, revoked_at = ?, revocation_reason = ?
                    WHERE account_id = ? AND device_id = ? AND revoked = 0
                    """,
                    (now_iso, reason, session.account_id, session.device_id),
                )
            self._queue_vault_purge_locked(conn, session.account_id)
            row = conn.execute(
                "SELECT * FROM account_sessions WHERE session_id = ?", (session.session_id,)
            ).fetchone()
            self._append_audit_locked(
                conn,
                event_type="session_logout",
                outcome="ok",
                account_id=session.account_id,
                provider_id=session.provider_id,
                detail={"session_id": session.session_id, "reason": reason},
            )
            return self._row_to_session(row)

        session = self._run_write_tx(_tx)
        if session.device_id:
            self._revoke_cached_passkeys(session.account_id, reason, device_id=session.device_id)
        self._purge_account_vault(session.account_id)
        return session

    def revoke_all_sessions(self, account_id: str, *, reason: str = "revoked_all") -> int:
        """Sign out the account on all devices and revoke its passkeys."""
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> tuple[int, tuple[str, ...]]:
            cur = conn.execute(
                """
                UPDATE account_sessions
                SET revoked = 1, revoked_at = ?, revocation_reason = ?
                WHERE account_id = ? AND revoked = 0
                """,
                (now_iso, reason, account_id),
            )
            devices = self._revoke_passkeys_locked(conn, account_id, now_iso, reason)
            if conn.execute(
                "SELECT 1 FROM mimi_accounts WHERE account_id = ? AND status = 'active'", (account_id,),
            ).fetchone():
                self._queue_vault_purge_locked(conn, account_id)
            self._append_audit_locked(
                conn,
                event_type="sessions_revoke_all",
                outcome="ok",
                account_id=account_id,
                detail={"count": cur.rowcount, "reason": reason},
            )
            return cur.rowcount, devices

        count, devices = self._run_write_tx(_tx)
        for device_id in devices:
            self._revoke_cached_passkeys(account_id, reason, device_id=device_id)
        self._purge_account_vault(account_id)
        return count

    def _queue_vault_purge_locked(self, conn: sqlite3.Connection, account_id: str) -> None:
        if self._vault_purge_hook is not None:
            conn.execute(
                """
                INSERT INTO pending_vault_purges (account_id, purge_id) VALUES (?, ?)
                ON CONFLICT(account_id) DO UPDATE SET purge_id = excluded.purge_id
                """,
                (account_id, uuid.uuid4().hex),
            )

    def _purge_account_vault(self, account_id: str) -> None:
        if self._vault_purge_hook is None:
            return
        with self._vault_purge_lock:
            with self._lock:
                pending = self._conn.execute(
                    "SELECT purge_id FROM pending_vault_purges WHERE account_id = ?", (account_id,),
                ).fetchone()
            if pending is None:
                return
            try:
                self._vault_purge_hook(account_id)
            except Exception:
                raise AccountAuthError(
                    "E_VAULT_PURGE_PENDING", "Account access was revoked. Vault cleanup is pending.",
                ) from None
            self._run_write_tx(lambda conn: conn.execute(
                "DELETE FROM pending_vault_purges WHERE account_id = ? AND purge_id = ?",
                (account_id, pending["purge_id"]),
            ))

    def retry_pending_vault_purges(self) -> None:
        """Retry durable vault cleanup without requiring a revoked session token."""
        if self._vault_purge_hook is None:
            return
        with self._lock:
            pending = self._conn.execute("SELECT account_id FROM pending_vault_purges").fetchall()
        for row in pending:
            self._purge_account_vault(row["account_id"])

    def host_session_adapter(
        self,
        *,
        cookie_name: str = "mimi_session",
        default_profile: str = "default",
        allowed_seats_for: Callable[[str], Sequence[str]] | None = None,
    ) -> tuple[Callable[[Any], str | None], Callable[[Any], dict[str, Any] | None]]:
        """Build `(verify_session, identity_for)` callables compatible with `frontend/server/auth/host.py`."""

        def _extract_raw_token(request: Any) -> str | None:
            headers = request.headers if hasattr(request, "headers") else (
                request.get("headers") if isinstance(request, Mapping) else None
            )
            if not headers:
                return None
            auth_hdr = headers.get("Authorization") or headers.get("authorization")
            if isinstance(auth_hdr, str) and auth_hdr.startswith("Bearer "):
                tok = auth_hdr[7:].strip()
                if tok:
                    return tok
            cookie_hdr = headers.get("Cookie") or headers.get("cookie")
            if isinstance(cookie_hdr, str) and cookie_hdr:
                jar = SimpleCookie()
                try:
                    jar.load(cookie_hdr)
                except Exception:
                    return None
                item = jar.get(cookie_name)
                if item is not None and item.value:
                    return item.value
            return None

        def verify_session(request: Any) -> str | None:
            raw_token = _extract_raw_token(request)
            if not raw_token:
                return None
            try:
                sess, _acct = self.verify_session_token(raw_token)
                return sess.session_id
            except SessionAuthError:
                return None

        def identity_for(selector: Any) -> dict[str, Any] | None:
            if not isinstance(selector, str) or not selector:
                return None
            now_dt = self._now()
            with self._lock:
                s_row = self._conn.execute(
                    "SELECT * FROM account_sessions WHERE session_id = ?",
                    (selector,),
                ).fetchone()
                if s_row is None or s_row["revoked"] or now_dt >= _parse_iso(s_row["expires_at"]):
                    return None
                a_row = self._conn.execute(
                    "SELECT * FROM mimi_accounts WHERE account_id = ?",
                    (s_row["account_id"],),
                ).fetchone()
                if a_row is None or a_row["status"] != "active":
                    return None
                active_sessions = [
                    r["session_id"]
                    for r in self._conn.execute(
                        "SELECT session_id FROM account_sessions WHERE account_id = ? AND revoked = 0",
                        (a_row["account_id"],),
                    ).fetchall()
                ]
            seats = list(allowed_seats_for(a_row["account_id"])) if allowed_seats_for else []
            return {
                "authenticated": True,
                "principal": a_row["account_id"],
                "account_id": a_row["account_id"],
                "profile": default_profile,
                "provider_id": s_row["provider_id"],
                "allowed_sessions": active_sessions,
                "allowed_seats": seats,
            }

        return verify_session, identity_for

    def make_host_sessions(
        self,
        *,
        cookie_name: str = "mimi_session",
        default_profile: str = "default",
        allowed_seats_for: Callable[[str], Sequence[str]] | None = None,
    ) -> Any:
        """Instantiate `frontend.server.auth.host.HostSessions` wired to this authority."""
        host_cls = HostSessions
        if host_cls is None:
            try:
                from frontend.server.auth.host import HostSessions as _HS  # type: ignore[import-not-found]
                host_cls = _HS
            except ImportError:
                from server.auth.host import HostSessions as _HS  # type: ignore[import-not-found]
                host_cls = _HS
        verify_session, identity_for = self.host_session_adapter(
            cookie_name=cookie_name,
            default_profile=default_profile,
            allowed_seats_for=allowed_seats_for,
        )
        return host_cls(verify_session, identity_for)

    # ------------------------------------------------------------------
    # Device Pairing & Unbinding
    # ------------------------------------------------------------------

    def pair_device(
        self,
        session_token: str,
        *,
        device_label: str,
        platform: str,
        credential_id: str | None = None,
    ) -> DevicePairingRecord:
        _, account = self._require_valid_session(session_token)
        if not device_label or not device_label.strip():
            raise DevicePairingError("E_BAD_DEVICE", "device_label must be non-empty")
        device_id = f"dev_{secrets.token_hex(12)}"
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> DevicePairingRecord:
            conn.execute(
                """
                INSERT INTO device_pairings (
                    device_id, account_id, device_label, platform, credential_id,
                    paired_at, last_seen_at, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (device_id, account.account_id, device_label.strip(), platform, credential_id, now_iso, now_iso),
            )
            row = conn.execute("SELECT * FROM device_pairings WHERE device_id = ?", (device_id,)).fetchone()
            self._append_audit_locked(
                conn,
                event_type="device_pair",
                outcome="ok",
                account_id=account.account_id,
                detail={"device_id": device_id, "platform": platform},
            )
            return self._row_to_device(row)

        return self._run_write_tx(_tx)

    def list_devices(self, session_token: str) -> tuple[DevicePairingRecord, ...]:
        _, account = self._require_valid_session(session_token)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM device_pairings WHERE account_id = ? ORDER BY paired_at",
                (account.account_id,),
            ).fetchall()
        return tuple(self._row_to_device(r) for r in rows)

    def unbind_device(
        self,
        session_token: str,
        *,
        device_id: str,
        reason: str = "device_unbound",
    ) -> DevicePairingRecord:
        _, account = self._require_valid_session(session_token)
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> DevicePairingRecord:
            row = conn.execute("SELECT * FROM device_pairings WHERE device_id = ?", (device_id,)).fetchone()
            if row is None:
                raise DevicePairingError("E_DEVICE_NOT_FOUND", f"Unknown device: {device_id!r}")
            if row["account_id"] != account.account_id:
                raise DevicePairingError("E_CROSS_ACCOUNT_DENIED", "Cannot unbind another account's device")
            conn.execute(
                """
                UPDATE device_pairings
                SET revoked = 1, revoked_at = ?, revocation_reason = ?
                WHERE device_id = ?
                """,
                (now_iso, reason, device_id),
            )
            conn.execute(
                """
                UPDATE account_sessions
                SET revoked = 1, revoked_at = ?, revocation_reason = ?
                WHERE device_id = ? AND revoked = 0
                """,
                (now_iso, reason, device_id),
            )
            updated = conn.execute("SELECT * FROM device_pairings WHERE device_id = ?", (device_id,)).fetchone()
            self._append_audit_locked(
                conn,
                event_type="device_unbind",
                outcome="ok",
                account_id=account.account_id,
                detail={"device_id": device_id, "reason": reason},
            )
            return self._row_to_device(updated)

        device = self._run_write_tx(_tx)
        self._revoke_cached_passkeys(account.account_id, reason, device_id=device_id)
        return device

    # ------------------------------------------------------------------
    # Local Passkey & Local Account Offline Continuity (No T0 Bypass!)
    # ------------------------------------------------------------------

    def _revoke_passkeys_locked(
        self,
        conn: sqlite3.Connection,
        account_id: str,
        now_iso: str,
        reason: str,
        *,
        device_id: str | None = None,
    ) -> tuple[str, ...]:
        where = """
            WHERE account_id = ? AND revoked = 0 AND credential_blob_b64 IS NOT NULL
              AND (? IS NULL OR device_id = ?)
        """
        scope = (account_id, device_id, device_id)
        rows = conn.execute(
            "SELECT device_id FROM device_pairings " + where, scope,
        ).fetchall()
        conn.execute(
            """
            UPDATE device_pairings
            SET revoked = 1, revoked_at = ?, revocation_reason = ?
            """ + where,
            (now_iso, reason, *scope),
        )
        return tuple(row["device_id"] for row in rows)

    def _revoke_cached_passkeys(self, account_id: str, reason: str, *, device_id: str | None = None) -> None:
        if self._passkey_rp is None:
            return
        scope = {"principal": account_id, "profile": "local", "account": account_id}
        for device in self._passkey_rp.list_devices(**scope):
            if not device.revoked and (device_id is None or device_id == device.device_id):
                self._passkey_rp.revoke_device(device.device_id, **scope, reason=reason)

    def _rehydrate_passkeys(self) -> None:
        """Rehydrate persisted WebAuthn passkeys into MimiPasskeyRP across cold restarts."""
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:
            return
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM device_pairings
                WHERE credential_blob_b64 IS NOT NULL AND revoked = 0
                """
            ).fetchall()
            for row in rows:
                cred_bytes = websafe_decode(row["credential_blob_b64"])
                cred_data, _ = AttestedCredentialData.unpack_from(cred_bytes)
                rec = _PairedDeviceRecord(
                    device_id=row["device_id"],
                    credential_data=cred_data,
                    rp_id=row["rp_id"] or self._passkey_rp.rp_id,
                    origin=row["origin"] or self._passkey_rp.allowed_origins[0],
                    principal=row["account_id"],
                    profile="local",
                    account=row["account_id"],
                    device_label=row["device_label"],
                    sign_count=int(row["sign_count"]),
                    created_at=_parse_iso(row["paired_at"]),
                )
                self._passkey_rp._devices[row["device_id"]] = rec
                self._passkey_rp._cred_to_device[cred_data.credential_id] = row["device_id"]

    def _persist_passkey_registration(
        self,
        record: _PairedDeviceRecord,
        register: Callable[[sqlite3.Connection], _PasskeyRegistrationResult],
    ) -> _PasskeyRegistrationResult:
        def _tx(conn: sqlite3.Connection) -> _PasskeyRegistrationResult:
            prior = conn.execute(
                """
                SELECT revoked FROM device_pairings
                WHERE credential_id = ? AND credential_blob_b64 IS NOT NULL
                ORDER BY revoked DESC LIMIT 1
                """,
                (record.credential_id_b64,),
            ).fetchone()
            if prior is not None:
                code = "E_PASSKEY_REVOKED" if prior["revoked"] else "E_PASSKEY_ALREADY_PAIRED"
                raise DevicePairingError(code, "Passkey credential was previously paired")
            return register(conn)

        try:
            return self._run_write_tx(_tx)
        except Exception:
            # The RP adds the verified credential to its cache before SQLite commits.
            with self._passkey_rp._lock:
                self._passkey_rp._devices.pop(record.device_id, None)
                self._passkey_rp._cred_to_device.pop(record.credential_id, None)
            raise

    def begin_local_passkey_signup(
        self,
        *,
        display_name: str,
        device_label: str = "Local Passkey",
        origin: str = "https://mimi.local",
        primary_region: str = "domestic",
    ) -> dict[str, Any]:
        """Begin offline WebAuthn passkey registration for a new local Mimi account."""
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:  # pragma: no cover
            raise ProviderConfigError("E_PASSKEY_UNAVAILABLE", "fido2/MimiPasskeyRP unavailable")
        prospective_account_id = f"mimi_{secrets.token_hex(12)}"
        challenge = self._passkey_rp.begin_registration(
            principal=prospective_account_id,
            profile="local",
            account=prospective_account_id,
            user_display_name=display_name,
            device_label=device_label,
            origin=origin,
            now=self._now(),
        )
        self._local_signup_challenges[challenge.challenge_id] = {
            "account_id": prospective_account_id,
            "display_name": display_name.strip() or "Local User",
            "device_label": device_label,
            "primary_region": primary_region if primary_region in VALID_REGIONS else "domestic",
            "origin": origin,
        }
        return challenge.to_dict()

    def complete_local_passkey_signup(
        self,
        challenge_id: str,
        response: Mapping[str, Any],
        *,
        origin: str = "https://mimi.local",
        platform: str = "macos_native",
    ) -> AuthLoginResult:
        """Complete offline WebAuthn signup and persist account + credential in SQLite."""
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:  # pragma: no cover
            raise ProviderConfigError("E_PASSKEY_UNAVAILABLE", "fido2/MimiPasskeyRP unavailable")
        pending = self._local_signup_challenges.pop(challenge_id, None)
        if pending is None:
            raise OAuthStateError("E_UNKNOWN_CHALLENGE", "Unknown or consumed local passkey signup challenge")

        account_id = pending["account_id"]
        meta = self._passkey_rp.complete_registration(
            challenge_id,
            response,
            principal=account_id,
            profile="local",
            account=account_id,
            origin=origin,
            now=self._now(),
        )
        rec = self._passkey_rp._devices[meta.device_id]
        cred_blob_b64 = websafe_encode(bytes(rec.credential_data))
        now_iso = _iso_z(self._now())
        cfg = self.registry.get("local_passkey")

        def _tx(conn: sqlite3.Connection) -> AuthLoginResult:
            conn.execute(
                """
                INSERT INTO mimi_accounts (
                    account_id, display_name, primary_region, status,
                    local_passkey_enabled, commercial_tier, hosted_balance_micros,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 'active', 1, 'T0', 0, ?, ?)
                """,
                (account_id, pending["display_name"], pending["primary_region"], now_iso, now_iso),
            )
            identity_id = f"ident_{secrets.token_hex(12)}"
            conn.execute(
                """
                INSERT INTO account_identities (
                    identity_id, account_id, provider_id, issuer, subject,
                    profile_name, linked_at, last_login_at, revoked
                ) VALUES (?, ?, 'local_passkey', ?, ?, ?, ?, ?, 0)
                """,
                (
                    identity_id,
                    account_id,
                    cfg.issuer,
                    meta.credential_id_b64,
                    pending["display_name"],
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO device_pairings (
                    device_id, account_id, device_label, platform, credential_id,
                    credential_blob_b64, rp_id, origin, sign_count, paired_at, last_seen_at, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    meta.device_id,
                    account_id,
                    meta.device_label,
                    platform,
                    meta.credential_id_b64,
                    cred_blob_b64,
                    meta.rp_id,
                    meta.origin,
                    meta.sign_count,
                    now_iso,
                    now_iso,
                ),
            )
            session, raw_token = self._issue_session_locked(
                conn,
                account_id=account_id,
                provider_id="local_passkey",
                device_id=meta.device_id,
            )
            acct_row = conn.execute("SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)).fetchone()
            id_row = conn.execute("SELECT * FROM account_identities WHERE identity_id = ?", (identity_id,)).fetchone()
            dev_row = conn.execute("SELECT * FROM device_pairings WHERE device_id = ?", (meta.device_id,)).fetchone()
            self._append_audit_locked(
                conn,
                event_type="local_passkey_signup",
                outcome="ok",
                account_id=account_id,
                provider_id="local_passkey",
                detail={"device_id": meta.device_id},
            )
            return AuthLoginResult(
                account=self._row_to_account(acct_row),
                identity=self._row_to_identity(id_row),
                session=session,
                raw_session_token=raw_token,
                created_new_account=True,
                device=self._row_to_device(dev_row),
                provider_readiness=cfg.evaluate_readiness(),
            )

        return self._persist_passkey_registration(rec, _tx)

    def enroll_local_passkey(
        self,
        session_token: str,
        *,
        device_label: str = "Enrolled Local Passkey",
        origin: str = "https://mimi.local",
    ) -> dict[str, Any]:
        """Begin enrolling an offline local passkey onto an existing authenticated account."""
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:  # pragma: no cover
            raise ProviderConfigError("E_PASSKEY_UNAVAILABLE", "fido2/MimiPasskeyRP unavailable")
        _, account = self._require_valid_session(session_token)
        challenge = self._passkey_rp.begin_registration(
            principal=account.account_id,
            profile="local",
            account=account.account_id,
            user_display_name=account.display_name,
            device_label=device_label,
            origin=origin,
            now=self._now(),
        )
        return challenge.to_dict()

    def complete_local_passkey_enrollment(
        self,
        session_token: str,
        challenge_id: str,
        response: Mapping[str, Any],
        *,
        origin: str = "https://mimi.local",
        platform: str = "macos_native",
    ) -> DevicePairingRecord:
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:  # pragma: no cover
            raise ProviderConfigError("E_PASSKEY_UNAVAILABLE", "fido2/MimiPasskeyRP unavailable")
        _, account = self._require_valid_session(session_token)
        meta = self._passkey_rp.complete_registration(
            challenge_id,
            response,
            principal=account.account_id,
            profile="local",
            account=account.account_id,
            origin=origin,
            now=self._now(),
        )
        rec = self._passkey_rp._devices[meta.device_id]
        cred_blob_b64 = websafe_encode(bytes(rec.credential_data))
        now_iso = _iso_z(self._now())
        cfg = self.registry.get("local_passkey")

        def _tx(conn: sqlite3.Connection) -> DevicePairingRecord:
            self._require_valid_session(session_token)
            conn.execute(
                "UPDATE mimi_accounts SET local_passkey_enabled = 1, updated_at = ? WHERE account_id = ?",
                (now_iso, account.account_id),
            )
            conn.execute(
                """
                INSERT INTO account_identities (
                    identity_id, account_id, provider_id, issuer, subject,
                    profile_name, linked_at, last_login_at, revoked
                ) VALUES (?, ?, 'local_passkey', ?, ?, ?, ?, ?, 0)
                """,
                (
                    f"ident_{secrets.token_hex(12)}",
                    account.account_id,
                    cfg.issuer,
                    meta.credential_id_b64,
                    account.display_name,
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO device_pairings (
                    device_id, account_id, device_label, platform, credential_id,
                    credential_blob_b64, rp_id, origin, sign_count, paired_at, last_seen_at, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    meta.device_id,
                    account.account_id,
                    meta.device_label,
                    platform,
                    meta.credential_id_b64,
                    cred_blob_b64,
                    meta.rp_id,
                    meta.origin,
                    meta.sign_count,
                    now_iso,
                    now_iso,
                ),
            )
            dev_row = conn.execute("SELECT * FROM device_pairings WHERE device_id = ?", (meta.device_id,)).fetchone()
            self._append_audit_locked(
                conn,
                event_type="local_passkey_enroll",
                outcome="ok",
                account_id=account.account_id,
                provider_id="local_passkey",
                detail={"device_id": meta.device_id},
            )
            return self._row_to_device(dev_row)

        return self._persist_passkey_registration(rec, _tx)

    def begin_local_passkey_login(
        self,
        *,
        account_id: str,
        origin: str = "https://mimi.local",
    ) -> dict[str, Any]:
        """Start offline WebAuthn passkey authentication for a local or passkey-enrolled account."""
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:  # pragma: no cover
            raise ProviderConfigError("E_PASSKEY_UNAVAILABLE", "fido2/MimiPasskeyRP unavailable")
        acct = self.get_account(account_id)
        if acct is None or acct.status != "active":
            raise SessionAuthError("E_ACCOUNT_INACTIVE", "Account not found or deleted")
        challenge = self._passkey_rp.begin_authentication(
            principal=account_id,
            profile="local",
            account=account_id,
            origin=origin,
            now=self._now(),
        )
        return challenge.to_dict()

    def complete_local_passkey_login(
        self,
        *,
        account_id: str,
        challenge_id: str,
        response: Mapping[str, Any],
        origin: str = "https://mimi.local",
    ) -> AuthLoginResult:
        """Complete offline WebAuthn authentication without touching central OAuth providers."""
        if not _PASSKEY_AVAILABLE or self._passkey_rp is None:  # pragma: no cover
            raise ProviderConfigError("E_PASSKEY_UNAVAILABLE", "fido2/MimiPasskeyRP unavailable")
        receipt = self._passkey_rp.complete_authentication(
            challenge_id,
            response,
            principal=account_id,
            profile="local",
            account=account_id,
            origin=origin,
            now=self._now(),
        )
        now_iso = _iso_z(self._now())
        cfg = self.registry.get("local_passkey")

        def _tx(conn: sqlite3.Connection) -> AuthLoginResult:
            updated = conn.execute(
                """
                UPDATE device_pairings SET sign_count = ?, last_seen_at = ?
                WHERE device_id = ? AND account_id = ? AND revoked = 0
                """,
                (receipt.sign_count, now_iso, receipt.device_id, account_id),
            )
            if updated.rowcount != 1:
                raise SessionAuthError("E_PASSKEY_REVOKED", "Passkey device is no longer active")
            id_row = conn.execute(
                """
                SELECT * FROM account_identities
                WHERE account_id = ? AND provider_id = 'local_passkey' AND subject = ? AND revoked = 0
                """,
                (account_id, receipt.credential_id_b64),
            ).fetchone()
            if id_row is None:
                raise SessionAuthError("E_PASSKEY_REVOKED", "Passkey identity is no longer active")
            conn.execute(
                "UPDATE account_identities SET last_login_at = ? WHERE identity_id = ?",
                (now_iso, id_row["identity_id"]),
            )
            acct_row = conn.execute("SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)).fetchone()
            dev_row = conn.execute("SELECT * FROM device_pairings WHERE device_id = ?", (receipt.device_id,)).fetchone()
            session, raw_token = self._issue_session_locked(
                conn,
                account_id=account_id,
                provider_id="local_passkey",
                device_id=receipt.device_id,
            )
            self._append_audit_locked(
                conn,
                event_type="local_passkey_login",
                outcome="ok",
                account_id=account_id,
                provider_id="local_passkey",
                detail={"device_id": receipt.device_id, "offline": True},
            )
            return AuthLoginResult(
                account=self._row_to_account(acct_row),
                identity=self._row_to_identity(id_row),
                session=session,
                raw_session_token=raw_token,
                created_new_account=False,
                device=self._row_to_device(dev_row),
                provider_readiness=cfg.evaluate_readiness(),
            )

        return self._run_write_tx(_tx)

    def register_local_account(
        self,
        *,
        username: str,
        passphrase: str,
        display_name: str | None = None,
        primary_region: str = "domestic",
    ) -> AuthLoginResult:
        """Create a self-hosted offline local account with salted scrypt verifier (no central OAuth needed)."""
        clean_user = username.strip()
        if not clean_user or len(passphrase) < 8:
            raise ProviderConfigError("E_WEAK_LOCAL_CREDENTIALS", "Username required and passphrase >= 8 chars")
        cfg = self.registry.get("local_account")
        salt = secrets.token_bytes(16)
        derived = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        secret_hash = f"scrypt${base64.b64encode(salt).decode('ascii')}${base64.b64encode(derived).decode('ascii')}"
        account_id = f"mimi_{secrets.token_hex(12)}"
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> AuthLoginResult:
            existing = conn.execute(
                """
                SELECT 1 FROM account_identities
                WHERE provider_id = 'local_account' AND issuer = ? AND subject = ? AND revoked = 0
                """,
                (cfg.issuer, clean_user),
            ).fetchone()
            if existing is not None:
                raise AccountLinkError("E_LOCAL_ACCOUNT_EXISTS", f"Local account {clean_user!r} already exists")
            conn.execute(
                """
                INSERT INTO mimi_accounts (
                    account_id, display_name, primary_region, status,
                    local_passkey_enabled, local_secret_hash, commercial_tier,
                    hosted_balance_micros, created_at, updated_at
                ) VALUES (?, ?, ?, 'active', 0, ?, 'T0', 0, ?, ?)
                """,
                (
                    account_id,
                    (display_name or clean_user).strip(),
                    primary_region if primary_region in VALID_REGIONS else "domestic",
                    secret_hash,
                    now_iso,
                    now_iso,
                ),
            )
            identity_id = f"ident_{secrets.token_hex(12)}"
            conn.execute(
                """
                INSERT INTO account_identities (
                    identity_id, account_id, provider_id, issuer, subject,
                    profile_name, linked_at, last_login_at, revoked
                ) VALUES (?, ?, 'local_account', ?, ?, ?, ?, ?, 0)
                """,
                (identity_id, account_id, cfg.issuer, clean_user, clean_user, now_iso, now_iso),
            )
            session, raw_token = self._issue_session_locked(
                conn,
                account_id=account_id,
                provider_id="local_account",
            )
            acct_row = conn.execute("SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)).fetchone()
            id_row = conn.execute("SELECT * FROM account_identities WHERE identity_id = ?", (identity_id,)).fetchone()
            self._append_audit_locked(
                conn,
                event_type="local_account_register",
                outcome="ok",
                account_id=account_id,
                provider_id="local_account",
                detail={"username": clean_user},
            )
            return AuthLoginResult(
                account=self._row_to_account(acct_row),
                identity=self._row_to_identity(id_row),
                session=session,
                raw_session_token=raw_token,
                created_new_account=True,
                provider_readiness=cfg.evaluate_readiness(),
            )

        return self._run_write_tx(_tx)

    def authenticate_local_account(self, *, username: str, passphrase: str) -> AuthLoginResult:
        """Offline local account login (never bypasses commercial T0 balance)."""
        cfg = self.registry.get("local_account")
        clean_user = username.strip()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT i.*, a.local_secret_hash, a.status
                FROM account_identities i
                JOIN mimi_accounts a ON a.account_id = i.account_id
                WHERE i.provider_id = 'local_account' AND i.issuer = ? AND i.subject = ? AND i.revoked = 0
                """,
                (cfg.issuer, clean_user),
            ).fetchone()
        if row is None or row["status"] != "active" or not row["local_secret_hash"]:
            raise SessionAuthError("E_INVALID_CREDENTIALS", "Invalid local account credentials")
        try:
            scheme, salt_b64, dk_b64 = row["local_secret_hash"].split("$", 2)
            assert scheme == "scrypt"
            salt = base64.b64decode(salt_b64)
            expected = base64.b64decode(dk_b64)
        except Exception as exc:
            raise SessionAuthError("E_INVALID_CREDENTIALS", "Corrupted local account verifier") from exc
        actual = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        if not secrets.compare_digest(actual, expected):
            raise SessionAuthError("E_INVALID_CREDENTIALS", "Invalid local account credentials")

        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> AuthLoginResult:
            conn.execute(
                "UPDATE account_identities SET last_login_at = ? WHERE identity_id = ?",
                (now_iso, row["identity_id"]),
            )
            session, raw_token = self._issue_session_locked(
                conn,
                account_id=row["account_id"],
                provider_id="local_account",
            )
            acct_row = conn.execute(
                "SELECT * FROM mimi_accounts WHERE account_id = ?", (row["account_id"],)
            ).fetchone()
            id_row = conn.execute(
                "SELECT * FROM account_identities WHERE identity_id = ?", (row["identity_id"],)
            ).fetchone()
            self._append_audit_locked(
                conn,
                event_type="local_account_login",
                outcome="ok",
                account_id=row["account_id"],
                provider_id="local_account",
                detail={"offline": True},
            )
            return AuthLoginResult(
                account=self._row_to_account(acct_row),
                identity=self._row_to_identity(id_row),
                session=session,
                raw_session_token=raw_token,
                created_new_account=False,
                provider_readiness=cfg.evaluate_readiness(),
            )

        return self._run_write_tx(_tx)

    # ------------------------------------------------------------------
    # Commercial Entitlement Guard (Integer Micro-Units, Never Float!)
    # ------------------------------------------------------------------

    def set_hosted_balance_micros(self, account_id: str, balance_micros: int) -> MimiAccount:
        if type(balance_micros) is not int or balance_micros < 0:
            raise ValueError("balance_micros must be a non-negative integer")
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> MimiAccount:
            cur = conn.execute(
                "UPDATE mimi_accounts SET hosted_balance_micros = ?, updated_at = ? WHERE account_id = ? AND status = 'active'",
                (balance_micros, now_iso, account_id),
            )
            if cur.rowcount != 1:
                raise SessionAuthError("E_ACCOUNT_INACTIVE", "Active account not found")
            row = conn.execute("SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)).fetchone()
            return self._row_to_account(row)

        return self._run_write_tx(_tx)

    def require_commercial_t0_balance(self, session_token: str, *, required_micros: int = 1) -> MimiAccount:
        """Offline local auth NEVER bypasses central commercial T0 balance."""
        if type(required_micros) is not int or required_micros < 1:
            raise ValueError("required_micros must be an integer >= 1")
        _, account = self._require_valid_session(session_token)
        if account.hosted_balance_micros < required_micros:
            raise CommercialEntitlementError(
                "E_COMMERCIAL_T0_REQUIRED",
                "Local/offline authentication cannot bypass commercial T0 balance requirement",
                details={
                    "account_id": account.account_id,
                    "hosted_balance_micros": account.hosted_balance_micros,
                    "required_micros": required_micros,
                },
            )
        return account

    # ------------------------------------------------------------------
    # Account Lookup, Obligations, & Deletion (BZ13 / A04)
    # ------------------------------------------------------------------

    def get_account(self, account_id: str) -> MimiAccount | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM mimi_accounts WHERE account_id = ?", (account_id,)
            ).fetchone()
        return self._row_to_account(row) if row is not None else None

    def set_account_obligations(
        self,
        account_id: str,
        *,
        in_flight_tasks: int = 0,
        pending_billing_count: int = 0,
        pending_refund_count: int = 0,
    ) -> None:
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO account_obligations (
                    account_id, in_flight_tasks, pending_billing_count, pending_refund_count, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    in_flight_tasks = excluded.in_flight_tasks,
                    pending_billing_count = excluded.pending_billing_count,
                    pending_refund_count = excluded.pending_refund_count,
                    updated_at = excluded.updated_at
                """,
                (account_id, int(in_flight_tasks), int(pending_billing_count), int(pending_refund_count), now_iso),
            )

        self._run_write_tx(_tx)

    def record_billing_audit(
        self,
        account_id: str,
        *,
        event_kind: str,
        amount_micros: int,
        currency: str = "USD",
        reference_id: str,
    ) -> BillingAuditRecord:
        if type(amount_micros) is not int:
            raise ValueError("amount_micros must be an integer (never float)")
        entry_id = f"baud_{secrets.token_hex(12)}"
        now_iso = _iso_z(self._now())

        def _tx(conn: sqlite3.Connection) -> BillingAuditRecord:
            conn.execute(
                """
                INSERT INTO billing_audit_trail (
                    audit_entry_id, account_id, event_kind, amount_micros, currency, reference_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (entry_id, account_id, event_kind, amount_micros, currency, reference_id, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM billing_audit_trail WHERE audit_entry_id = ?", (entry_id,)
            ).fetchone()
            return BillingAuditRecord(
                audit_entry_id=row["audit_entry_id"],
                account_id=row["account_id"],
                event_kind=row["event_kind"],
                amount_micros=int(row["amount_micros"]),
                currency=row["currency"],
                reference_id=row["reference_id"],
                created_at=row["created_at"],
            )

        return self._run_write_tx(_tx)

    def list_billing_audit(self, account_id: str) -> tuple[BillingAuditRecord, ...]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM billing_audit_trail WHERE account_id = ? ORDER BY created_at",
                (account_id,),
            ).fetchall()
        return tuple(
            BillingAuditRecord(
                audit_entry_id=r["audit_entry_id"],
                account_id=r["account_id"],
                event_kind=r["event_kind"],
                amount_micros=int(r["amount_micros"]),
                currency=r["currency"],
                reference_id=r["reference_id"],
                created_at=r["created_at"],
            )
            for r in rows
        )

    def delete_account(
        self,
        session_token: str,
        *,
        acknowledge_billing_audit_retention: bool = False,
        reason: str = "user_requested",
    ) -> dict[str, Any]:
        """Delete Mimi account with preflight blocking & legal billing audit retention (BZ13/A04)."""
        session, account = self._require_valid_session(session_token)
        now_iso = _iso_z(self._now())

        # The external check is a snapshot. Local obligations are checked in the
        # same transaction that revokes access.
        hook_data = (
            self._deletion_preflight_hook(account.account_id)
            if self._deletion_preflight_hook is not None else {}
        )
        disclosure = (
            "Deleting your account revokes all sessions, linked identities, and paired devices, "
            "while legally required billing and tax audit records remain retained under compliance retention."
        )
        if self._vault_purge_hook is not None:
            disclosure += " Configured vault credentials in the Mimi account scope are also purged."

        def _tx(conn: sqlite3.Connection) -> dict[str, Any]:
            self._require_valid_session(session_token)
            ob = conn.execute(
                "SELECT * FROM account_obligations WHERE account_id = ?",
                (account.account_id,),
            ).fetchone()
            counts = {
                key: (max(0, int(ob[key])) if ob else 0) + max(0, int(hook_data.get(key, 0)))
                for key in ("in_flight_tasks", "pending_billing_count", "pending_refund_count")
            }
            blockers = [
                f"{label}:{counts[key]}"
                for key, label in (
                    ("in_flight_tasks", "in_flight_tasks"),
                    ("pending_billing_count", "pending_billing"),
                    ("pending_refund_count", "pending_refunds"),
                )
                if counts[key] > 0
            ]
            if blockers:
                raise AccountDeletionBlockedError(
                    "E_DELETION_BLOCKED",
                    f"Account deletion blocked by active obligations: {', '.join(blockers)}",
                    details={"account_id": account.account_id, **counts, "blockers": blockers},
                )
            if not acknowledge_billing_audit_retention:
                raise AccountDeletionConfirmationRequiredError(
                    "E_DELETION_DISCLOSURE_REQUIRED",
                    disclosure,
                    details={"disclosure": disclosure, "billing_audit_will_be_retained": True},
                )

            conn.execute(
                """
                UPDATE mimi_accounts
                SET status = 'deleted',
                    display_name = '[DELETED]',
                    local_passkey_enabled = 0,
                    local_secret_hash = NULL,
                    deleted_at = ?,
                    updated_at = ?,
                    deletion_disclosure_accepted = 1,
                    billing_audit_retained = 1
                WHERE account_id = ?
                """,
                (now_iso, now_iso, account.account_id),
            )
            conn.execute(
                """
                UPDATE account_identities
                SET revoked = 1, profile_name = NULL, profile_email = NULL, avatar_url = NULL
                WHERE account_id = ?
                """,
                (account.account_id,),
            )
            conn.execute(
                """
                UPDATE account_sessions
                SET revoked = 1, revoked_at = ?, revocation_reason = 'account_deleted'
                WHERE account_id = ? AND revoked = 0
                """,
                (now_iso, account.account_id),
            )
            conn.execute(
                """
                UPDATE device_pairings
                SET revoked = 1, revoked_at = ?, revocation_reason = 'account_deleted'
                WHERE account_id = ? AND revoked = 0
                """,
                (now_iso, account.account_id),
            )
            self._queue_vault_purge_locked(conn, account.account_id)
            retained_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM billing_audit_trail WHERE account_id = ?",
                    (account.account_id,),
                ).fetchone()[0]
            )
            self._append_audit_locked(
                conn,
                event_type="account_delete",
                outcome="ok",
                account_id=account.account_id,
                provider_id=session.provider_id,
                detail={
                    "reason": reason,
                    "billing_audit_retained": True,
                    "retained_billing_records": retained_count,
                },
            )
            return {
                "account_id": account.account_id,
                "status": "deleted",
                "deleted_at": now_iso,
                "billing_audit_retained": True,
                "retained_billing_records": retained_count,
                "disclosure": disclosure,
            }

        try:
            result = self._run_write_tx(_tx)
        except AccountDeletionBlockedError as exc:
            self._audit_standalone(
                "account_delete",
                "blocked",
                account.account_id,
                session.provider_id,
                {"blockers": exc.details["blockers"]},
            )
            raise
        self._revoke_cached_passkeys(account.account_id, "account_deleted")
        self._purge_account_vault(account.account_id)
        return result
