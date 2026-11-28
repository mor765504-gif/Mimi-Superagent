"""V18-W15 Mimi Own WebAuthn Passkey RP (`fido2==2.2.1`).

Security invariants:
- Strictly separates Mimi's OWN WebAuthn Relying Party (`MimiPasskeyRP`) from
  third-party site Passkeys. Third-party Passkeys NEVER use Mimi's RP and ALWAYS
  require explicit user takeover (`requires_user_takeover=True`).
- Enforces single-use authentication/registration challenge anti-replay.
- Enforces strict RP ID and origin allowlist validation before and inside `fido2`.
- Enforces `(principal, profile, account)` scoping, ABA `host_generation` fencing,
  device pairing lifecycle, sign-count rollback detection, and immediate device revocation.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import secrets
import threading
import uuid

try:
    from fido2.server import Fido2Server
    from fido2.utils import websafe_encode
    from fido2.webauthn import (
        AttestationConveyancePreference,
        AttestedCredentialData,
        PublicKeyCredentialDescriptor,
        PublicKeyCredentialRpEntity,
        PublicKeyCredentialUserEntity,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )
    _FIDO2_IMPORT_ERROR: ImportError | None = None
except ImportError as _exc:  # pragma: no cover - stdlib-only check environments
    Fido2Server = None  # type: ignore[assignment,misc]
    websafe_encode = None  # type: ignore[assignment]
    AttestationConveyancePreference = None  # type: ignore[assignment,misc]
    AttestedCredentialData = None  # type: ignore[assignment,misc]
    PublicKeyCredentialDescriptor = None  # type: ignore[assignment,misc]
    PublicKeyCredentialRpEntity = None  # type: ignore[assignment,misc]
    PublicKeyCredentialUserEntity = None  # type: ignore[assignment,misc]
    ResidentKeyRequirement = None  # type: ignore[assignment,misc]
    UserVerificationRequirement = None  # type: ignore[assignment,misc]
    _FIDO2_IMPORT_ERROR = _exc

from adapters.plugin_gateway.contracts import PluginContractError, sanitize_error_message
from .vault import normalize_origin


def _require_fido2() -> None:
    if Fido2Server is None:
        raise PluginContractError(
            "E_PASSKEY_UNAVAILABLE",
            f"fido2 package required for MimiPasskeyRP: {_FIDO2_IMPORT_ERROR}",
        )

_RP_ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")


def _utc_now(now: str | datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(now.replace("Z", "+00:00"))


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_json_safe(value):
    if isinstance(value, bytes):
        return websafe_encode(value)
    if isinstance(value, Mapping):
        return {str(k): _to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_safe(v) for v in value]
    if hasattr(value, "__dict__") and not isinstance(value, (str, int, float, bool)):
        return _to_json_safe(dict(value))
    return value


@dataclass(frozen=True)
class PasskeyTargetClassification:
    """Distinguishes Mimi's own WebAuthn RP from third-party site Passkeys requiring user takeover."""

    target_origin: str
    target_rp_id: str | None
    is_mimi_rp: bool
    requires_user_takeover: bool
    action: str  # "mimi_webauthn_rp" | "user_takeover"
    reason: str

    def to_dict(self) -> dict:
        return {
            "target_origin": self.target_origin,
            "target_rp_id": self.target_rp_id,
            "is_mimi_rp": self.is_mimi_rp,
            "requires_user_takeover": self.requires_user_takeover,
            "action": self.action,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PairedPasskeyDeviceMetadata:
    """Sanitized paired device metadata (zero private keys or internal authenticator secrets)."""

    device_id: str
    credential_id_b64: str
    rp_id: str
    origin: str
    principal: str
    profile: str
    account: str
    device_label: str
    sign_count: int
    created_at: str
    last_used_at: str | None
    revoked: bool
    revocation_reason: str | None = None

    def to_dict(self) -> dict:
        return {
            "device_id": self.device_id,
            "credential_id_b64": self.credential_id_b64,
            "rp_id": self.rp_id,
            "origin": self.origin,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "device_label": self.device_label,
            "sign_count": self.sign_count,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "revoked": self.revoked,
            "revocation_reason": self.revocation_reason,
        }


@dataclass(frozen=True)
class PasskeyRegistrationChallenge:
    challenge_id: str
    rp_id: str
    principal: str
    profile: str
    account: str
    device_label: str
    public_key: dict
    expires_at: str

    def to_dict(self) -> dict:
        return {
            "challenge_id": self.challenge_id,
            "rp_id": self.rp_id,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "device_label": self.device_label,
            "publicKey": self.public_key,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class PasskeyAuthenticationChallenge:
    challenge_id: str
    rp_id: str
    principal: str
    profile: str
    account: str
    public_key: dict
    expires_at: str

    def to_dict(self) -> dict:
        return {
            "challenge_id": self.challenge_id,
            "rp_id": self.rp_id,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "publicKey": self.public_key,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class PasskeyAuthReceipt:
    device_id: str
    credential_id_b64: str
    rp_id: str
    origin: str
    principal: str
    profile: str
    account: str
    sign_count: int
    authenticated_at: str

    def to_dict(self) -> dict:
        return {
            "device_id": self.device_id,
            "credential_id_b64": self.credential_id_b64,
            "rp_id": self.rp_id,
            "origin": self.origin,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "sign_count": self.sign_count,
            "authenticated_at": self.authenticated_at,
        }


class _PairedDeviceRecord:
    __slots__ = (
        "device_id",
        "credential_id",
        "credential_id_b64",
        "credential_data",
        "rp_id",
        "origin",
        "principal",
        "profile",
        "account",
        "device_label",
        "sign_count",
        "created_at",
        "last_used_at",
        "revoked",
        "revocation_reason",
    )

    def __init__(
        self,
        *,
        device_id: str,
        credential_data: AttestedCredentialData,
        rp_id: str,
        origin: str,
        principal: str,
        profile: str,
        account: str,
        device_label: str,
        sign_count: int,
        created_at: datetime,
    ):
        self.device_id = device_id
        self.credential_id = credential_data.credential_id
        self.credential_id_b64 = websafe_encode(credential_data.credential_id)
        self.credential_data = credential_data
        self.rp_id = rp_id
        self.origin = origin
        self.principal = principal
        self.profile = profile
        self.account = account
        self.device_label = device_label
        self.sign_count = sign_count
        self.created_at = created_at
        self.last_used_at: datetime | None = None
        self.revoked = False
        self.revocation_reason: str | None = None

    def metadata(self) -> PairedPasskeyDeviceMetadata:
        return PairedPasskeyDeviceMetadata(
            device_id=self.device_id,
            credential_id_b64=self.credential_id_b64,
            rp_id=self.rp_id,
            origin=self.origin,
            principal=self.principal,
            profile=self.profile,
            account=self.account,
            device_label=self.device_label,
            sign_count=self.sign_count,
            created_at=_iso_z(self.created_at),
            last_used_at=_iso_z(self.last_used_at) if self.last_used_at else None,
            revoked=self.revoked,
            revocation_reason=self.revocation_reason,
        )


@dataclass
class _PendingChallenge:
    challenge_id: str
    kind: str  # "register" | "authenticate"
    principal: str
    profile: str
    account: str
    host_generation: int
    device_label: str
    server_state: dict
    expires_at: datetime
    target_device_id: str | None = None
    consumed: bool = False


class MimiPasskeyRP:
    """Mimi's own WebAuthn Relying Party backed by `fido2==2.2.1`."""

    def __init__(
        self,
        *,
        rp_id: str = "mimi.local",
        rp_name: str = "Mimi Assistant",
        allowed_origins: Sequence[str] = ("https://mimi.local",),
        challenge_ttl_seconds: int = 180,
    ):
        if not isinstance(rp_id, str) or not _RP_ID_RE.fullmatch(rp_id.lower()):
            raise PluginContractError("E_BAD_MANIFEST", f"Invalid WebAuthn RP ID {rp_id!r}")
        if not isinstance(rp_name, str) or not rp_name.strip():
            raise PluginContractError("E_BAD_MANIFEST", "rp_name must be a non-empty string")
        if not allowed_origins:
            raise PluginContractError("E_BAD_MANIFEST", "allowed_origins must be non-empty")

        _require_fido2()
        self.rp_id = rp_id.lower()
        self.rp_name = rp_name.strip()
        self.allowed_origins = tuple(normalize_origin(o) for o in allowed_origins)
        self._challenge_ttl_seconds = int(challenge_ttl_seconds)

        self._server = Fido2Server(
            PublicKeyCredentialRpEntity(id=self.rp_id, name=self.rp_name),
            attestation=AttestationConveyancePreference.NONE,
            verify_origin=self._verify_origin,
        )
        self._lock = threading.RLock()
        self._devices: dict[str, _PairedDeviceRecord] = {}
        self._cred_to_device: dict[bytes, str] = {}
        self._challenges: dict[str, _PendingChallenge] = {}
        self._used_challenges: set[str] = set()
        self._host_gen_high_water: dict[tuple[str, str, str], int] = {}

    def _verify_origin(self, origin: str) -> bool:
        try:
            norm = normalize_origin(origin)
        except PluginContractError:
            return False
        return norm in self.allowed_origins

    def classify_target(self, target_origin: str, *, target_rp_id: str | None = None) -> PasskeyTargetClassification:
        """Clearly separate Mimi's own RP from third-party site Passkeys (which require user takeover)."""
        norm_origin = normalize_origin(target_origin)
        rp_match = target_rp_id is None or target_rp_id.lower() == self.rp_id
        if norm_origin in self.allowed_origins and rp_match:
            return PasskeyTargetClassification(
                target_origin=norm_origin,
                target_rp_id=self.rp_id,
                is_mimi_rp=True,
                requires_user_takeover=False,
                action="mimi_webauthn_rp",
                reason="mimi_own_passkey_rp",
            )
        return PasskeyTargetClassification(
            target_origin=norm_origin,
            target_rp_id=target_rp_id.lower() if isinstance(target_rp_id, str) else None,
            is_mimi_rp=False,
            requires_user_takeover=True,
            action="user_takeover",
            reason="third_party_passkey_requires_user_takeover",
        )

    def assert_mimi_rp_origin(self, origin: str, *, rp_id: str | None = None) -> str:
        """Fail closed if `origin` or `rp_id` belongs to a third-party site rather than Mimi's RP."""
        classification = self.classify_target(origin, target_rp_id=rp_id)
        if not classification.is_mimi_rp:
            raise PluginContractError(
                "E_AUTH_REQUIRED",
                "Third-party site Passkey cannot be fulfilled by Mimi RP; user takeover is required",
                details=classification.to_dict(),
            )
        return classification.target_origin

    def _check_host_gen_locked(self, principal: str, profile: str, account: str, host_generation: int) -> None:
        if type(host_generation) is not int or host_generation < 1:
            raise PluginContractError("E_BAD_MANIFEST", "host_generation must be an integer >= 1")
        key = (principal, profile, account)
        hw = self._host_gen_high_water.get(key, 0)
        if host_generation < hw:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"ABA host generation regression detected ({host_generation} < {hw})",
            )
        if host_generation > hw:
            self._host_gen_high_water[key] = host_generation

    def begin_registration(
        self,
        *,
        principal: str,
        profile: str,
        account: str,
        user_display_name: str,
        device_label: str = "Mimi Paired Passkey",
        origin: str | None = None,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> PasskeyRegistrationChallenge:
        """Start WebAuthn registration ceremony for Mimi's own RP."""
        if origin is not None:
            self.assert_mimi_rp_origin(origin)
        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=self._challenge_ttl_seconds)

        user_id = f"{principal}|{profile}|{account}".encode("utf-8")
        user_entity = PublicKeyCredentialUserEntity(
            id=user_id,
            name=f"{account}@{profile}",
            display_name=sanitize_error_message(user_display_name, max_len=128) or account,
        )

        with self._lock:
            self._check_host_gen_locked(principal, profile, account, host_generation)
            existing_creds = [
                PublicKeyCredentialDescriptor(
                    type="public-key",
                    id=dev.credential_id,
                )
                for dev in self._devices.values()
                if (dev.principal, dev.profile, dev.account) == (principal, profile, account) and not dev.revoked
            ]
            options, state = self._server.register_begin(
                user_entity,
                credentials=existing_creds,
                resident_key_requirement=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            )
            challenge_id = f"pkreg-{secrets.token_hex(16)}"
            self._challenges[challenge_id] = _PendingChallenge(
                challenge_id=challenge_id,
                kind="register",
                principal=principal,
                profile=profile,
                account=account,
                host_generation=host_generation,
                device_label=sanitize_error_message(device_label, max_len=128) or "Paired Device",
                server_state=state,
                expires_at=expires_dt,
            )

        pk_dict = _to_json_safe(dict(options))
        public_key = pk_dict.get("publicKey", pk_dict)
        return PasskeyRegistrationChallenge(
            challenge_id=challenge_id,
            rp_id=self.rp_id,
            principal=principal,
            profile=profile,
            account=account,
            device_label=device_label,
            public_key=public_key,
            expires_at=_iso_z(expires_dt),
        )

    def complete_registration(
        self,
        challenge_id: str,
        response: Mapping,
        *,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> PairedPasskeyDeviceMetadata:
        """Complete WebAuthn registration with single-use challenge anti-replay and strict origin checks."""
        norm_origin = self.assert_mimi_rp_origin(origin)
        now_dt = _utc_now(now)

        with self._lock:
            if challenge_id in self._used_challenges:
                raise PluginContractError("E_GRANT_DENIED", "WebAuthn registration challenge replay rejected")
            pending = self._challenges.pop(challenge_id, None)
            if pending is None or pending.kind != "register":
                raise PluginContractError("E_AUTH_REQUIRED", "Unknown or consumed registration challenge")
            self._used_challenges.add(challenge_id)
            if now_dt >= pending.expires_at:
                raise PluginContractError("E_AUTH_EXPIRED", "WebAuthn registration challenge expired")
            if (pending.principal, pending.profile, pending.account) != (principal, profile, account):
                raise PluginContractError("E_GRANT_DENIED", "Registration challenge scope mismatch")
            self._check_host_gen_locked(principal, profile, account, host_generation)
            if host_generation != pending.host_generation:
                raise PluginContractError("E_STALE_GENERATION", "Host generation changed during registration")
            state = pending.server_state
            device_label = pending.device_label

        try:
            auth_data = self._server.register_complete(state, response)
        except Exception as exc:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"WebAuthn registration verification failed: {sanitize_error_message(str(exc))}",
            ) from exc

        cred_data = auth_data.credential_data
        if cred_data is None:
            raise PluginContractError("E_BAD_MANIFEST", "AuthenticatorData missing credential_data")

        with self._lock:
            existing_dev_id = self._cred_to_device.get(cred_data.credential_id)
            if existing_dev_id is not None:
                existing_dev = self._devices.get(existing_dev_id)
                if existing_dev is not None and existing_dev.revoked:
                    raise PluginContractError("E_GRANT_REVOKED", "Revoked passkey credential cannot be re-paired")
                raise PluginContractError("E_GRANT_DENIED", "Passkey credential is already paired")

            device_id = f"pkdev-{uuid.uuid4().hex[:16]}"
            rec = _PairedDeviceRecord(
                device_id=device_id,
                credential_data=cred_data,
                rp_id=self.rp_id,
                origin=norm_origin,
                principal=principal,
                profile=profile,
                account=account,
                device_label=device_label,
                sign_count=int(auth_data.counter),
                created_at=now_dt,
            )
            self._devices[device_id] = rec
            self._cred_to_device[cred_data.credential_id] = device_id
            return rec.metadata()

    def begin_authentication(
        self,
        *,
        principal: str,
        profile: str,
        account: str,
        device_id: str | None = None,
        origin: str | None = None,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> PasskeyAuthenticationChallenge:
        """Start single-use WebAuthn authentication challenge for active paired devices."""
        if origin is not None:
            self.assert_mimi_rp_origin(origin)
        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=self._challenge_ttl_seconds)

        with self._lock:
            self._check_host_gen_locked(principal, profile, account, host_generation)
            if device_id is not None:
                dev = self._devices.get(device_id)
                if dev is None or (dev.principal, dev.profile, dev.account) != (principal, profile, account):
                    raise PluginContractError("E_AUTH_REQUIRED", "Unknown paired passkey device")
                if dev.revoked:
                    raise PluginContractError("E_GRANT_REVOKED", f"Paired device {device_id!r} has been revoked")
                active_creds = [dev.credential_data]
            else:
                active_creds = [
                    dev.credential_data
                    for dev in self._devices.values()
                    if (dev.principal, dev.profile, dev.account) == (principal, profile, account) and not dev.revoked
                ]
                if not active_creds:
                    raise PluginContractError("E_AUTH_REQUIRED", "No active paired passkey devices for scope")

            options, state = self._server.authenticate_begin(
                active_creds,
                user_verification=UserVerificationRequirement.REQUIRED,
            )
            challenge_id = f"pkauth-{secrets.token_hex(16)}"
            self._challenges[challenge_id] = _PendingChallenge(
                challenge_id=challenge_id,
                kind="authenticate",
                principal=principal,
                profile=profile,
                account=account,
                host_generation=host_generation,
                device_label="",
                server_state=state,
                expires_at=expires_dt,
                target_device_id=device_id,
            )

        pk_dict = _to_json_safe(dict(options))
        public_key = pk_dict.get("publicKey", pk_dict)
        return PasskeyAuthenticationChallenge(
            challenge_id=challenge_id,
            rp_id=self.rp_id,
            principal=principal,
            profile=profile,
            account=account,
            public_key=public_key,
            expires_at=_iso_z(expires_dt),
        )

    def complete_authentication(
        self,
        challenge_id: str,
        response: Mapping,
        *,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> PasskeyAuthReceipt:
        """Verify WebAuthn assertion with strict anti-replay, origin/RP validation, and revocation checks."""
        norm_origin = self.assert_mimi_rp_origin(origin)
        now_dt = _utc_now(now)

        with self._lock:
            if challenge_id in self._used_challenges:
                raise PluginContractError("E_GRANT_DENIED", "WebAuthn authentication challenge replay rejected")
            pending = self._challenges.pop(challenge_id, None)
            if pending is None or pending.kind != "authenticate":
                raise PluginContractError("E_AUTH_REQUIRED", "Unknown or consumed authentication challenge")
            self._used_challenges.add(challenge_id)

            if now_dt >= pending.expires_at:
                raise PluginContractError("E_AUTH_EXPIRED", "WebAuthn authentication challenge expired")
            if (pending.principal, pending.profile, pending.account) != (principal, profile, account):
                raise PluginContractError("E_GRANT_DENIED", "Authentication challenge scope mismatch")
            self._check_host_gen_locked(principal, profile, account, host_generation)
            if host_generation != pending.host_generation:
                raise PluginContractError("E_STALE_GENERATION", "Host generation changed during authentication")

            if pending.target_device_id is not None:
                target_dev = self._devices.get(pending.target_device_id)
                if target_dev is None or target_dev.revoked:
                    raise PluginContractError("E_GRANT_REVOKED", "Target passkey device has been revoked")
                candidate_creds = [target_dev.credential_data]
            else:
                candidate_creds = [
                    dev.credential_data
                    for dev in self._devices.values()
                    if (dev.principal, dev.profile, dev.account) == (principal, profile, account) and not dev.revoked
                ]
            if not candidate_creds:
                raise PluginContractError("E_GRANT_REVOKED", "No active passkey devices remain for scope")
            state = pending.server_state

        try:
            matched_cred = self._server.authenticate_complete(state, candidate_creds, response)
        except Exception as exc:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"WebAuthn authentication failed: {sanitize_error_message(str(exc))}",
            ) from exc

        from fido2.webauthn import AuthenticationResponse

        parsed_resp = AuthenticationResponse.from_dict(response)
        new_counter = int(parsed_resp.response.authenticator_data.counter)

        with self._lock:
            dev_id = self._cred_to_device.get(matched_cred.credential_id)
            dev = self._devices.get(dev_id) if dev_id else None
            if dev is None or dev.revoked:
                raise PluginContractError("E_GRANT_REVOKED", "Passkey device was revoked during ceremony")
            if (dev.principal, dev.profile, dev.account) != (principal, profile, account):
                raise PluginContractError("E_GRANT_DENIED", "Passkey device scope mismatch")
            # WebAuthn §7.2 clone detection when non-zero sign counters are supported
            if (dev.sign_count > 0 or new_counter > 0) and new_counter <= dev.sign_count:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Passkey sign_count regression detected (potential cloned authenticator)",
                )
            dev.sign_count = new_counter
            dev.last_used_at = now_dt
            return PasskeyAuthReceipt(
                device_id=dev.device_id,
                credential_id_b64=dev.credential_id_b64,
                rp_id=self.rp_id,
                origin=norm_origin,
                principal=dev.principal,
                profile=dev.profile,
                account=dev.account,
                sign_count=dev.sign_count,
                authenticated_at=_iso_z(now_dt),
            )

    def revoke_device(
        self,
        device_id: str,
        *,
        principal: str,
        profile: str,
        account: str | None = None,
        reason: str = "device_revoked",
    ) -> PairedPasskeyDeviceMetadata:
        """Immediately revoke a paired passkey device and invalidate pending challenges for its scope."""
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Unknown passkey device {device_id!r}")
            if dev.principal != principal or dev.profile != profile or (account is not None and dev.account != account):
                raise PluginContractError("E_GRANT_DENIED", "Cross-scope device revocation denied")
            dev.revoked = True
            dev.revocation_reason = sanitize_error_message(reason, max_len=128) or "device_revoked"
            for cid, pend in list(self._challenges.items()):
                if (
                    pend.kind == "authenticate"
                    and (pend.principal, pend.profile, pend.account) == (dev.principal, dev.profile, dev.account)
                    and (pend.target_device_id is None or pend.target_device_id == device_id)
                ):
                    self._challenges.pop(cid, None)
                    self._used_challenges.add(cid)
            return dev.metadata()

    def list_devices(
        self,
        *,
        principal: str,
        profile: str,
        account: str | None = None,
    ) -> tuple[PairedPasskeyDeviceMetadata, ...]:
        with self._lock:
            return tuple(
                dev.metadata()
                for dev in self._devices.values()
                if dev.principal == principal
                and dev.profile == profile
                and (account is None or dev.account == account)
            )
