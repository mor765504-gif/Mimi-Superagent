"""V18-W15 Authorized Cookie Import (WPE CookieManager) & Controlled Password Injection Contract.

Security invariants:
- Cookie import requires explicit user authorization (`explicit_user_approval=True`) and is
  strictly bound to `(principal, profile, account, authorized_origin, grant_id, grant_generation)`.
- Every cookie is validated for `Secure=True`, `HttpOnly=True`, `domain` matching the
  authorized origin (rejecting public suffixes / cross-site domains), valid `path`,
  valid `SameSite` (`Strict` | `Lax` | `None`), and non-expired `expiry`.
- Cookie values and raw password values are sealed in `MimiVault` under opaque `vault://...`
  handles; ZERO cookie bytes or password bytes are ever exposed to the model, receipts, or logs.
- Controlled password injection resolves the secret strictly inside the host injector boundary
  for the exact `(principal, profile, account, target_origin, field_selector, grant_generation)`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
import threading
from urllib.parse import urlsplit
import uuid

from adapters.plugin_gateway.contracts import PluginContractError, sanitize_error_message
from .vault import MimiVault, _iso_z, _utc_now, normalize_origin

_COOKIE_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$")
_SAME_SITE_CANONICAL = {
    "strict": "Strict",
    "lax": "Lax",
    "none": "None",
}
_FORBIDDEN_PUBLIC_SUFFIXES = frozenset((
    "com", "org", "net", "edu", "gov", "io", "ai", "dev", "app", "co", "uk", "cn", "jp",
    "co.uk", "com.cn", "org.uk", "github.io", "local",
))


def _validate_cookie_domain(cookie_domain: str, origin_host: str) -> str:
    if not isinstance(cookie_domain, str) or not cookie_domain.strip():
        raise PluginContractError("E_BAD_MANIFEST", "Cookie domain must be non-empty")
    dom = cookie_domain.strip().lower()
    if any(ch in dom for ch in ("/", "\\", ":", " ", "\t", "\r", "\n", "\x00", "*")):
        raise PluginContractError("E_BAD_MANIFEST", "Cookie domain contains forbidden characters")

    if dom.startswith("."):
        base = dom[1:]
        if not base or "." not in base or base in _FORBIDDEN_PUBLIC_SUFFIXES:
            raise PluginContractError("E_GRANT_DENIED", "Overbroad or public-suffix cookie domain rejected")
        if origin_host != base and not origin_host.endswith("." + base):
            raise PluginContractError("E_GRANT_DENIED", "Cookie domain does not match authorized origin host")
        return dom

    if dom != origin_host:
        raise PluginContractError("E_GRANT_DENIED", "Host-only cookie domain must match authorized origin host")
    return dom


def _validate_cookie_path(cookie_path: str) -> str:
    if not isinstance(cookie_path, str) or not cookie_path.startswith("/"):
        raise PluginContractError("E_BAD_MANIFEST", "Cookie path must start with '/'")
    if any(ch in cookie_path for ch in ("\r", "\n", "\x00", ";", "\\")) or ".." in cookie_path.split("/"):
        raise PluginContractError("E_BAD_MANIFEST", "Cookie path contains unsafe characters or traversal")
    return cookie_path


@dataclass(frozen=True)
class CookieCandidate:
    """Input cookie descriptor submitted by the host/user during authorized import."""

    name: str
    value: str = field(repr=False)
    domain: str
    path: str = "/"
    secure: bool = True
    http_only: bool = True
    same_site: str = "Lax"
    expiry: int | float | str | datetime = 0


@dataclass(frozen=True)
class ValidatedCookie:
    """Validated cookie ready for vault sealing or host-side WPE CookieManager injection."""

    name: str
    value: str = field(repr=False)
    domain: str
    path: str
    secure: bool
    http_only: bool
    same_site: str
    expires_at_epoch: int
    expires_at_iso: str

    def sanitized_descriptor(self) -> dict:
        """Sanitized descriptor with ZERO cookie value/bytes."""
        return {
            "domain": self.domain,
            "path": self.path,
            "secure": self.secure,
            "http_only": self.http_only,
            "same_site": self.same_site,
            "expires_at": self.expires_at_iso,
        }

    def to_wpe_payload(self) -> dict:
        """Host-internal WPE CookieManager cookie dict (never returned to model/UI)."""
        return {
            "name": self.name,
            "value": self.value,
            "domain": self.domain,
            "path": self.path,
            "secure": self.secure,
            "http_only": self.http_only,
            "same_site": self.same_site,
            "expires": self.expires_at_epoch,
        }


def validate_cookie_for_origin(
    cookie: CookieCandidate | Mapping,
    *,
    authorized_origin: str,
    now: str | datetime | None = None,
) -> ValidatedCookie:
    """Strictly validate Secure, HttpOnly, domain, path, SameSite, and expiry against `authorized_origin`."""
    norm_origin = normalize_origin(authorized_origin)
    parsed_origin = urlsplit(norm_origin)
    origin_host = (parsed_origin.hostname or "").lower()
    if parsed_origin.scheme != "https":
        raise PluginContractError("E_GRANT_DENIED", "Authorized cookie import requires HTTPS origin")

    if isinstance(cookie, Mapping):
        name = cookie.get("name")
        value = cookie.get("value")
        domain = cookie.get("domain")
        path = cookie.get("path", "/")
        secure = cookie.get("secure")
        http_only = cookie.get("http_only", cookie.get("httpOnly"))
        same_site = cookie.get("same_site", cookie.get("sameSite", ""))
        expiry = cookie.get("expiry", cookie.get("expires"))
    elif isinstance(cookie, CookieCandidate):
        name = cookie.name
        value = cookie.value
        domain = cookie.domain
        path = cookie.path
        secure = cookie.secure
        http_only = cookie.http_only
        same_site = cookie.same_site
        expiry = cookie.expiry
    else:
        raise PluginContractError("E_BAD_MANIFEST", "Cookie must be CookieCandidate or Mapping")

    if not isinstance(name, str) or _COOKIE_NAME_RE.fullmatch(name) is None:
        raise PluginContractError("E_BAD_MANIFEST", "Invalid cookie name")
    if not isinstance(value, str) or not value or any(ch in value for ch in ("\r", "\n", "\x00", ";")):
        raise PluginContractError("E_BAD_MANIFEST", "Invalid or empty cookie value")

    if type(secure) is not bool or not secure:
        raise PluginContractError("E_GRANT_DENIED", "Imported cookie must set Secure=True")
    if type(http_only) is not bool or not http_only:
        raise PluginContractError("E_GRANT_DENIED", "Imported cookie must set HttpOnly=True")

    if not isinstance(same_site, str) or same_site.strip().lower() not in _SAME_SITE_CANONICAL:
        raise PluginContractError("E_BAD_MANIFEST", "Cookie SameSite must be Strict, Lax, or None")
    norm_same_site = _SAME_SITE_CANONICAL[same_site.strip().lower()]

    norm_domain = _validate_cookie_domain(domain, origin_host)
    norm_path = _validate_cookie_path(path)

    now_dt = _utc_now(now)
    if isinstance(expiry, (int, float)) and type(expiry) is not bool:
        exp_epoch = int(expiry)
        if exp_epoch <= 0:
            raise PluginContractError("E_BAD_MANIFEST", "Cookie expiry must be a positive timestamp")
        exp_dt = _utc_now(datetime.fromtimestamp(exp_epoch, tz=timezone.utc))
    elif isinstance(expiry, (str, datetime)):
        exp_dt = _utc_now(expiry)
        exp_epoch = int(exp_dt.timestamp())
    else:
        raise PluginContractError("E_BAD_MANIFEST", "Cookie expiry must be a valid timestamp or ISO datetime")

    if exp_dt <= now_dt:
        raise PluginContractError("E_AUTH_EXPIRED", "Expired cookie cannot be imported")

    return ValidatedCookie(
        name=name,
        value=value,
        domain=norm_domain,
        path=norm_path,
        secure=True,
        http_only=True,
        same_site=norm_same_site,
        expires_at_epoch=exp_epoch,
        expires_at_iso=_iso_z(exp_dt),
    )


class WpeCookieManagerPort(ABC):
    """Port abstracting WPE WebKit `WebKitCookieManager` bound to a single `(principal, profile)`."""

    @property
    @abstractmethod
    def profile_scope(self) -> tuple[str, str]:
        """Return `(principal, profile)` owning this WPE CookieManager instance."""

    @abstractmethod
    def add_cookie(self, cookie: Mapping) -> None:
        """Install one validated cookie into the WPE profile cookie jar."""


class InMemoryWpeCookieManager(WpeCookieManagerPort):
    """Profile-isolated in-memory WPE CookieManager test double / host adapter."""

    def __init__(self, *, principal: str, profile: str):
        self._principal = principal
        self._profile = profile
        self._cookies: list[dict] = []
        self._lock = threading.RLock()

    def __repr__(self) -> str:
        return (
            f"<InMemoryWpeCookieManager scope=({self._principal!r},{self._profile!r}) "
            f"count={len(self._cookies)}>"
        )

    @property
    def profile_scope(self) -> tuple[str, str]:
        return (self._principal, self._profile)

    def add_cookie(self, cookie: Mapping) -> None:
        with self._lock:
            self._cookies.append(dict(cookie))

    def snapshot_for_host_test(self) -> list[dict]:
        """Host/test-only inspection of injected WPE cookies."""
        with self._lock:
            return [dict(c) for c in self._cookies]


@dataclass(frozen=True)
class CookieImportBundleReceipt:
    """Sanitized cookie bundle metadata safe for model/UI (ZERO cookie values or raw bytes)."""

    vault_handle: str
    principal: str
    profile: str
    account: str
    authorized_origin: str
    grant_id: str
    grant_generation: int
    cookie_count: int
    cookie_descriptors: tuple[dict, ...]
    expires_at: str

    def to_dict(self) -> dict:
        return {
            "vault_handle": self.vault_handle,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "authorized_origin": self.authorized_origin,
            "grant_id": self.grant_id,
            "grant_generation": self.grant_generation,
            "cookie_count": self.cookie_count,
            "cookie_descriptors": [dict(d) for d in self.cookie_descriptors],
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class WpeCookieInjectionReceipt:
    """Sanitized receipt after host-side injection into WPE CookieManager."""

    vault_handle: str
    principal: str
    profile: str
    account: str
    authorized_origin: str
    injected_count: int
    status: str
    injected_at: str

    def to_dict(self) -> dict:
        return {
            "vault_handle": self.vault_handle,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "authorized_origin": self.authorized_origin,
            "injected_count": self.injected_count,
            "status": self.status,
            "injected_at": self.injected_at,
        }


class AuthorizedCookieImporter:
    """User-authorized cookie validator, vault sealer, and WPE CookieManager injector."""

    @staticmethod
    def authorize_and_seal(
        vault: MimiVault,
        *,
        cookies: Sequence[CookieCandidate | Mapping],
        principal: str,
        profile: str,
        account: str,
        authorized_origin: str,
        grant_id: str,
        grant_generation: int = 1,
        host_generation: int = 1,
        explicit_user_approval: bool = False,
        ttl_seconds: int = 300,
        now: str | datetime | None = None,
    ) -> CookieImportBundleReceipt:
        if not explicit_user_approval:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Explicit user authorization is required before importing cookies",
            )
        if not cookies:
            raise PluginContractError("E_BAD_MANIFEST", "cookies sequence must be non-empty")

        norm_origin = normalize_origin(authorized_origin)
        now_dt = _utc_now(now)
        validated = [
            validate_cookie_for_origin(c, authorized_origin=norm_origin, now=now_dt)
            for c in cookies
        ]
        # Register each cookie value with vault redaction scrubbing too
        serialized = json.dumps([v.to_wpe_payload() for v in validated], separators=(",", ":"))
        meta = vault.store_secret(
            secret_value=serialized,
            principal=principal,
            profile=profile,
            account=account,
            origin=norm_origin,
            scope="cookie.import",
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            ttl_seconds=ttl_seconds,
            namespace="cookies",
            label=f"cookie_bundle:{len(validated)}",
            now=now_dt,
        )
        with vault._lock:
            for v in validated:
                vault._remember_secret_locked(v.value)

        return CookieImportBundleReceipt(
            vault_handle=meta.handle,
            principal=meta.principal,
            profile=meta.profile,
            account=meta.account,
            authorized_origin=meta.origin,
            grant_id=meta.grant_id,
            grant_generation=meta.grant_generation,
            cookie_count=len(validated),
            cookie_descriptors=tuple(v.sanitized_descriptor() for v in validated),
            expires_at=meta.expires_at,
        )

    @staticmethod
    def inject_into_wpe(
        vault: MimiVault,
        *,
        vault_handle: str,
        wpe_cookie_manager: WpeCookieManagerPort,
        principal: str,
        profile: str,
        account: str,
        target_origin: str,
        grant_id: str,
        grant_generation: int,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> WpeCookieInjectionReceipt:
        """Resolve sealed cookies strictly inside host boundary and load into profile-matched WPE CookieManager."""
        if not isinstance(wpe_cookie_manager, WpeCookieManagerPort):
            raise PluginContractError("E_BAD_MANIFEST", "wpe_cookie_manager must implement WpeCookieManagerPort")
        if wpe_cookie_manager.profile_scope != (principal, profile):
            raise PluginContractError(
                "E_GRANT_DENIED",
                "WPE CookieManager profile ownership mismatch (cross-profile cookie injection denied)",
            )
        norm_origin = normalize_origin(target_origin)
        now_dt = _utc_now(now)

        def _inject(raw_json: str) -> int:
            rows = json.loads(raw_json)
            validated = [
                validate_cookie_for_origin(r, authorized_origin=norm_origin, now=now_dt)
                for r in rows
            ]
            for item in validated:
                wpe_cookie_manager.add_cookie(item.to_wpe_payload())
            return len(validated)

        injected_count = vault.use_secret(
            vault_handle,
            principal=principal,
            profile=profile,
            account=account,
            origin=norm_origin,
            scope="cookie.import",
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            now=now_dt,
            consumer=_inject,
        )
        return WpeCookieInjectionReceipt(
            vault_handle=vault_handle,
            principal=principal,
            profile=profile,
            account=account,
            authorized_origin=norm_origin,
            injected_count=injected_count,
            status="injected",
            injected_at=_iso_z(now_dt),
        )


@dataclass(frozen=True)
class PasswordInjectionHandle:
    """Opaque handle contract for controlled browser/form password injection (ZERO raw password)."""

    handle_id: str
    vault_handle: str
    principal: str
    profile: str
    account: str
    origin: str
    field_selector: str
    grant_id: str
    grant_generation: int
    expires_at: str
    max_uses: int = 1

    def to_dict(self) -> dict:
        return {
            "handle_id": self.handle_id,
            "vault_handle": self.vault_handle,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "origin": self.origin,
            "field_selector": self.field_selector,
            "grant_id": self.grant_id,
            "grant_generation": self.grant_generation,
            "expires_at": self.expires_at,
            "max_uses": self.max_uses,
        }


@dataclass(frozen=True)
class PasswordInjectionReceipt:
    handle_id: str
    vault_handle: str
    origin: str
    field_selector: str
    status: str
    uses_remaining: int
    injected_at: str

    def to_dict(self) -> dict:
        return {
            "handle_id": self.handle_id,
            "vault_handle": self.vault_handle,
            "origin": self.origin,
            "field_selector": self.field_selector,
            "status": self.status,
            "uses_remaining": self.uses_remaining,
            "injected_at": self.injected_at,
        }


class PasswordInjectionContract:
    """Host-controlled password injection via opaque `vault://...` handles (zero password in model/logs)."""

    def __init__(self, vault: MimiVault):
        self._vault = vault
        self._lock = threading.RLock()
        self._handles: dict[str, PasswordInjectionHandle] = {}
        self._uses_remaining: dict[str, int] = {}

    def issue_password_handle(
        self,
        *,
        password: str,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        field_selector: str,
        grant_id: str,
        grant_generation: int = 1,
        host_generation: int = 1,
        explicit_user_approval: bool = False,
        ttl_seconds: int = 180,
        max_uses: int = 1,
        now: str | datetime | None = None,
    ) -> PasswordInjectionHandle:
        if not explicit_user_approval:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Explicit user approval is required to issue a password injection handle",
            )
        if not isinstance(field_selector, str) or not field_selector.strip():
            raise PluginContractError("E_BAD_MANIFEST", "field_selector must be non-empty")
        if type(max_uses) is not int or not (1 <= max_uses <= 10):
            raise PluginContractError("E_BAD_MANIFEST", "max_uses must be an integer in [1, 10]")

        norm_origin = normalize_origin(origin)
        now_dt = _utc_now(now)
        meta = self._vault.store_secret(
            secret_value=password,
            principal=principal,
            profile=profile,
            account=account,
            origin=norm_origin,
            scope="password.fill",
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            ttl_seconds=ttl_seconds,
            namespace="passwords",
            label=f"password_field:{sanitize_error_message(field_selector, max_len=64)}",
            now=now_dt,
        )
        handle = PasswordInjectionHandle(
            handle_id=f"pwh-{uuid.uuid4().hex[:16]}",
            vault_handle=meta.handle,
            principal=meta.principal,
            profile=meta.profile,
            account=meta.account,
            origin=meta.origin,
            field_selector=field_selector.strip(),
            grant_id=meta.grant_id,
            grant_generation=meta.grant_generation,
            expires_at=meta.expires_at,
            max_uses=max_uses,
        )
        with self._lock:
            self._handles[handle.handle_id] = handle
            self._uses_remaining[handle.handle_id] = max_uses
        return handle

    def inject_password(
        self,
        handle: PasswordInjectionHandle,
        *,
        target_origin: str,
        principal: str,
        profile: str,
        account: str,
        grant_id: str,
        grant_generation: int,
        injector_callback: Callable[[str, str], None],
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> PasswordInjectionReceipt:
        """Inject password directly into target field via host callback without exposing secret bytes."""
        if not isinstance(handle, PasswordInjectionHandle):
            raise PluginContractError("E_BAD_MANIFEST", "handle must be PasswordInjectionHandle")
        if not callable(injector_callback):
            raise PluginContractError("E_BAD_MANIFEST", "injector_callback must be callable")

        norm_origin = normalize_origin(target_origin)
        now_dt = _utc_now(now)

        with self._lock:
            stored = self._handles.get(handle.handle_id)
            if stored is None or stored != handle:
                raise PluginContractError("E_GRANT_DENIED", "Unknown or forged password injection handle")
            rem = self._uses_remaining.get(handle.handle_id, 0)
            if rem <= 0:
                raise PluginContractError("E_GRANT_REVOKED", "Password injection handle has no uses remaining")

        def _do_inject(secret_pw: str) -> None:
            injector_callback(handle.field_selector, secret_pw)

        self._vault.use_secret(
            handle.vault_handle,
            principal=principal,
            profile=profile,
            account=account,
            origin=norm_origin,
            scope="password.fill",
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            now=now_dt,
            consumer=_do_inject,
        )

        with self._lock:
            new_rem = max(0, self._uses_remaining.get(handle.handle_id, 1) - 1)
            self._uses_remaining[handle.handle_id] = new_rem

        return PasswordInjectionReceipt(
            handle_id=handle.handle_id,
            vault_handle=handle.vault_handle,
            origin=norm_origin,
            field_selector=handle.field_selector,
            status="injected",
            uses_remaining=new_rem,
            injected_at=_iso_z(now_dt),
        )
