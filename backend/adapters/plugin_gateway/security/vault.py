"""V18-W14 Mimi Vault: Cryptographically Sealed Scoped Secret Store.

Security invariants:
- Secrets are encrypted at rest/in memory with AES-256-GCM using per-record keys
  derived via HKDF-SHA256 from a Keychain-backed (or isolated temp-store) 256-bit
  master key and bound via AEAD Associated Data to
  `(handle, principal, profile, account, origin, scope, grant_id, grant_generation)`.
- Exposes ONLY opaque `vault://...` handles and sanitized `VaultEntryMetadata` to
  callers, model context, UI payloads, logs, and receipts.
- Enforces immediate revocation (via explicit calls and `RevocationFence` events),
  monotonic ABA host/grant generation fencing (`E_STALE_GENERATION`), and strict
  non-resurrection across restarts.
- Guarantees raw secret values NEVER appear in model context, logs, exceptions, or UI payloads.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import base64
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
from typing import TypeVar
from urllib.parse import urlsplit

try:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    _CRYPTO_IMPORT_ERROR: ImportError | None = None
except ImportError as _exc:  # pragma: no cover - stdlib-only check environments
    InvalidTag = None  # type: ignore[assignment,misc]
    hashes = None  # type: ignore[assignment]
    AESGCM = None  # type: ignore[assignment,misc]
    HKDF = None  # type: ignore[assignment,misc]
    _CRYPTO_IMPORT_ERROR = _exc

from adapters.plugin_gateway.contracts import (
    PluginContractError,
    contains_secret_literal,
    redact_secrets,
    sanitize_error_message,
)
from .revocation import RevocationFence


def _require_cryptography() -> None:
    if AESGCM is None or HKDF is None or hashes is None or InvalidTag is None:
        raise PluginContractError(
            "E_CRYPTO_UNAVAILABLE",
            f"cryptography package required for MimiVault: {_CRYPTO_IMPORT_ERROR}",
        )

T = TypeVar("T")

VAULT_HANDLE_RE = re.compile(
    r"^vault://([a-z0-9][a-z0-9._-]{0,63})/([a-z0-9][a-z0-9._-]{0,127})$"
)
_SUPPORTED_VAULT_SCOPES = frozenset((
    "credential.use",
    "cookie.import",
    "password.fill",
    "oauth.token",
    "passkey.rp",
    "secret.use",
    "card.reference",
))
_FORBIDDEN_CARD_FIELDS = frozenset((
    "pan", "card_number", "cvv", "cvc", "cvv2", "cid", "security_code", "pin", "track1", "track2",
))
_CARD_NUMBER_RE = re.compile(r"(?:[0-9][ -]?){12}[0-9]")


def _utc_now(now: str | datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(now.replace("Z", "+00:00"))


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_origin(origin: str) -> str:
    """Canonicalize an HTTP(S) origin to `scheme://host:port` (fail closed on bad URLs)."""
    if not isinstance(origin, str) or not origin.strip():
        raise PluginContractError("E_BAD_MANIFEST", "Origin must be a non-empty string")
    parsed = urlsplit(origin.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise PluginContractError("E_BAD_MANIFEST", f"Invalid origin scheme or host: {scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise PluginContractError("E_BAD_MANIFEST", "Origin must not contain embedded credentials")
    host = parsed.hostname.lower()
    if scheme == "http" and host not in ("127.0.0.1", "localhost", "::1"):
        raise PluginContractError("E_GRANT_DENIED", "Plain HTTP origin is only permitted for loopback hosts")
    if parsed.query or parsed.fragment or (parsed.path and parsed.path != "/"):
        raise PluginContractError("E_BAD_MANIFEST", "Origin must not contain path, query, or fragment")
    port = parsed.port or (443 if scheme == "https" else 80)
    host_fmt = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host_fmt}:{port}"


def is_vault_handle(value: str) -> bool:
    return isinstance(value, str) and VAULT_HANDLE_RE.fullmatch(value) is not None


class KeychainBackend(ABC):
    """Abstract master-key persistence backend for MimiVault."""

    @abstractmethod
    def load_master_key(self, service: str, account: str) -> bytes | None:
        """Load 32-byte master key, or None if not initialized."""

    @abstractmethod
    def store_master_key(self, service: str, account: str, key_bytes: bytes) -> None:
        """Persist 32-byte master key securely."""

    @abstractmethod
    def delete_master_key(self, service: str, account: str) -> None:
        """Delete stored master key."""

    def get_or_create_master_key(self, service: str, account: str) -> bytes:
        existing = self.load_master_key(service, account)
        if existing is not None:
            if len(existing) != 32:
                raise PluginContractError("E_BAD_MANIFEST", "Corrupted vault master key length")
            return existing
        fresh = secrets.token_bytes(32)
        self.store_master_key(service, account, fresh)
        return fresh


class MacOSKeychainBackend(KeychainBackend):
    """macOS Keychain backend via `keyring` or `/usr/bin/security` CLI."""

    def __init__(self, *, use_keyring: bool = True, security_bin: str = "/usr/bin/security"):
        self._use_keyring = use_keyring
        self._security_bin = security_bin

    def __repr__(self) -> str:
        mode = "keyring" if self._use_keyring else "security_cli"
        return f"<MacOSKeychainBackend mode={mode!r}>"

    @staticmethod
    def _encode_key(key_bytes: bytes) -> str:
        if len(key_bytes) != 32:
            raise PluginContractError("E_BAD_MANIFEST", "Master key must be 32 bytes")
        return base64.urlsafe_b64encode(key_bytes).decode("ascii")

    @staticmethod
    def _decode_key(encoded: str) -> bytes:
        try:
            raw = base64.urlsafe_b64decode(encoded.strip().encode("ascii"))
        except Exception as exc:
            raise PluginContractError("E_BAD_MANIFEST", "Failed to decode keychain master key") from exc
        if len(raw) != 32:
            raise PluginContractError("E_BAD_MANIFEST", "Decoded keychain master key has invalid length")
        return raw

    def load_master_key(self, service: str, account: str) -> bytes | None:
        if self._use_keyring:
            try:
                import keyring

                secret_val = keyring.get_password(service, account)
            except Exception:
                raise PluginContractError("E_AUTH_REQUIRED", "Keychain read failed") from None
            return self._decode_key(secret_val) if secret_val else None

        proc = subprocess.run(
            [self._security_bin, "find-generic-password", "-s", service, "-a", account, "-w"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return self._decode_key(proc.stdout)

    def store_master_key(self, service: str, account: str, key_bytes: bytes) -> None:
        encoded = self._encode_key(key_bytes)
        if self._use_keyring:
            try:
                import keyring

                keyring.set_password(service, account, encoded)
                return
            except Exception:
                raise PluginContractError("E_AUTH_REQUIRED", "Keychain write failed") from None

        # Security's interactive parser accepts double quotes and backslash escapes.
        # Keep the command on one line and below the CLI's 4096-byte buffer.
        def quote_arg(value: str) -> str:
            if any(char in value for char in "\x00\r\n"):
                raise PluginContractError("E_BAD_MANIFEST", "Invalid Keychain identifier")
            escaped = value.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'

        command = f"add-generic-password -U -s {quote_arg(service)} -a {quote_arg(account)} -w {encoded}\n"
        if len(command.encode("utf-8")) >= 4096:
            raise PluginContractError("E_BAD_MANIFEST", "Keychain identifiers are too long")
        proc = subprocess.run(
            [self._security_bin, "-i"],
            input=command,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise PluginContractError("E_AUTH_REQUIRED", "macOS security CLI failed to store master key")

    def delete_master_key(self, service: str, account: str) -> None:
        if self._use_keyring:
            try:
                import keyring

                keyring.delete_password(service, account)
            except Exception:
                return
            return
        subprocess.run(
            [self._security_bin, "delete-generic-password", "-s", service, "-a", account],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )


class TempStoreKeychainBackend(KeychainBackend):
    """Isolated temp-directory master key store (0700 dir, 0600 file) for tests and sandboxes."""

    def __init__(self, store_dir: str | Path):
        self._dir = Path(store_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._dir, 0o700)
        self._lock = threading.RLock()

    def __repr__(self) -> str:
        return f"<TempStoreKeychainBackend store_dir={str(self._dir)!r}>"

    def _key_path(self, service: str, account: str) -> Path:
        digest = hashlib.sha256(f"{service}\x00{account}".encode("utf-8")).hexdigest()[:32]
        return self._dir / f"mk_{digest}.key"

    def load_master_key(self, service: str, account: str) -> bytes | None:
        path = self._key_path(service, account)
        with self._lock:
            if not path.is_file():
                return None
            raw = base64.urlsafe_b64decode(path.read_text(encoding="ascii").strip().encode("ascii"))
            return raw

    def store_master_key(self, service: str, account: str, key_bytes: bytes) -> None:
        if len(key_bytes) != 32:
            raise PluginContractError("E_BAD_MANIFEST", "Master key must be 32 bytes")
        path = self._key_path(service, account)
        encoded = base64.urlsafe_b64encode(key_bytes).decode("ascii")
        with self._lock:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, encoded.encode("ascii"))
            finally:
                os.close(fd)
            os.chmod(path, 0o600)

    def delete_master_key(self, service: str, account: str) -> None:
        path = self._key_path(service, account)
        with self._lock:
            if path.exists():
                path.unlink()


class InMemoryKeychainBackend(KeychainBackend):
    """Ephemeral in-memory master key store for unit tests."""

    def __init__(self):
        self._keys: dict[tuple[str, str], bytes] = {}
        self._lock = threading.RLock()

    def __repr__(self) -> str:
        return "<InMemoryKeychainBackend>"

    def load_master_key(self, service: str, account: str) -> bytes | None:
        with self._lock:
            return self._keys.get((service, account))

    def store_master_key(self, service: str, account: str, key_bytes: bytes) -> None:
        if len(key_bytes) != 32:
            raise PluginContractError("E_BAD_MANIFEST", "Master key must be 32 bytes")
        with self._lock:
            self._keys[(service, account)] = key_bytes

    def delete_master_key(self, service: str, account: str) -> None:
        with self._lock:
            self._keys.pop((service, account), None)


@dataclass(frozen=True)
class VaultEntryMetadata:
    """Sanitized vault entry metadata safe for model context, UI payloads, logs, and receipts."""

    handle: str
    principal: str
    profile: str
    account: str
    origin: str
    scope: str
    grant_id: str
    grant_generation: int
    host_generation: int
    issued_at: str
    expires_at: str
    status: str
    label: str | None = None

    def to_dict(self) -> dict:
        out = {
            "handle": self.handle,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "origin": self.origin,
            "scope": self.scope,
            "grant_id": self.grant_id,
            "grant_generation": self.grant_generation,
            "host_generation": self.host_generation,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "status": self.status,
        }
        if self.label is not None:
            out["label"] = self.label
        return out


@dataclass(frozen=True)
class CardReferenceRecord:
    """Tokenized card reference and display metadata."""

    card_ref: str
    network: str
    last4: str
    exp_month: int
    exp_year: int
    billing_label: str | None = None
    token_ref: str | None = None
    provider: str | None = None
    status: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.last4, str) or re.fullmatch(r"[0-9]{4}", self.last4) is None:
            raise PluginContractError("E_BAD_MANIFEST", "last4 must contain exactly four ASCII digits")
        if type(self.exp_month) is not int or not 1 <= self.exp_month <= 12:
            raise PluginContractError("E_BAD_MANIFEST", "exp_month must be an integer from 1 to 12")
        if type(self.exp_year) is not int or not 2000 <= self.exp_year <= 9999:
            raise PluginContractError("E_BAD_MANIFEST", "exp_year must be a four-digit year")
        for name in ("card_ref", "network", "billing_label", "token_ref", "provider", "status"):
            value = getattr(self, name)
            if value is None and name not in ("card_ref", "network"):
                continue
            if not isinstance(value, str) or not value.strip() or len(value) > 256 or not value.isprintable():
                raise PluginContractError("E_BAD_MANIFEST", f"Invalid card reference field: {name}")
            if _CARD_NUMBER_RE.search(value) or contains_secret_literal(value):
                raise PluginContractError("E_BAD_MANIFEST", f"Sensitive data is forbidden in card reference field: {name}")

    @classmethod
    def from_mapping(cls, data: Mapping) -> "CardReferenceRecord":
        if not isinstance(data, Mapping):
            raise PluginContractError("E_BAD_MANIFEST", "Card reference must be an object")
        for key in data:
            if isinstance(key, str) and key.strip().lower() in _FORBIDDEN_CARD_FIELDS:
                raise PluginContractError("E_BAD_MANIFEST", f"Forbidden card data field: {key.strip().lower()}")
        if data.keys() - {field.name for field in fields(cls)}:
            raise PluginContractError("E_BAD_MANIFEST", "Card reference contains an unsupported field")
        if not {"card_ref", "network", "last4", "exp_month", "exp_year"} <= data.keys():
            raise PluginContractError("E_BAD_MANIFEST", "Card reference requires card_ref, network, last4, exp_month and exp_year")
        return cls(**data)

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value is not None}


class _SealedVaultRecord:
    """Internal sealed vault entry; stores ONLY AES-GCM ciphertext, salt, nonce, and binding metadata."""

    __slots__ = (
        "handle",
        "principal",
        "profile",
        "account",
        "origin",
        "scope",
        "grant_id",
        "grant_generation",
        "host_generation",
        "plugin_id",
        "installation_id",
        "issued_at",
        "expires_at",
        "salt",
        "nonce",
        "ciphertext",
        "label",
        "revoked",
    )

    def __init__(
        self,
        *,
        handle: str,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        scope: str,
        grant_id: str,
        grant_generation: int,
        host_generation: int,
        plugin_id: str | None,
        installation_id: str | None,
        issued_at: datetime,
        expires_at: datetime,
        salt: bytes,
        nonce: bytes,
        ciphertext: bytes,
        label: str | None,
        revoked: bool = False,
    ):
        self.handle = handle
        self.principal = principal
        self.profile = profile
        self.account = account
        self.origin = origin
        self.scope = scope
        self.grant_id = grant_id
        self.grant_generation = grant_generation
        self.host_generation = host_generation
        self.plugin_id = plugin_id
        self.installation_id = installation_id
        self.issued_at = issued_at
        self.expires_at = expires_at
        self.salt = salt
        self.nonce = nonce
        self.ciphertext = ciphertext
        self.label = label
        self.revoked = revoked

    def __repr__(self) -> str:
        return (
            f"<SealedVaultRecord handle={self.handle!r} "
            f"scope=({self.principal!r},{self.profile!r},{self.account!r}) "
            f"origin={self.origin!r} grant_id={self.grant_id!r} "
            f"grant_gen={self.grant_generation} revoked={self.revoked}>"
        )

    def aad_bytes(self) -> bytes:
        payload = "|".join((
            self.handle,
            self.principal,
            self.profile,
            self.account,
            self.origin,
            self.scope,
            self.grant_id,
            str(self.grant_generation),
        ))
        return payload.encode("utf-8")

    def metadata(self, now_dt: datetime) -> VaultEntryMetadata:
        if self.revoked:
            status = "revoked"
        elif now_dt >= self.expires_at:
            status = "expired"
        else:
            status = "active"
        return VaultEntryMetadata(
            handle=self.handle,
            principal=self.principal,
            profile=self.profile,
            account=self.account,
            origin=self.origin,
            scope=self.scope,
            grant_id=self.grant_id,
            grant_generation=self.grant_generation,
            host_generation=self.host_generation,
            issued_at=_iso_z(self.issued_at),
            expires_at=_iso_z(self.expires_at),
            status=status,
            label=self.label,
        )

    def to_sealed_dict(self) -> dict:
        return {
            "handle": self.handle,
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "origin": self.origin,
            "scope": self.scope,
            "grant_id": self.grant_id,
            "grant_generation": self.grant_generation,
            "host_generation": self.host_generation,
            "plugin_id": self.plugin_id,
            "installation_id": self.installation_id,
            "issued_at": _iso_z(self.issued_at),
            "expires_at": _iso_z(self.expires_at),
            "salt": base64.b64encode(self.salt).decode("ascii"),
            "nonce": base64.b64encode(self.nonce).decode("ascii"),
            "ciphertext": base64.b64encode(self.ciphertext).decode("ascii"),
            "label": self.label,
            "revoked": self.revoked,
        }

    @classmethod
    def from_sealed_dict(cls, data: Mapping) -> "_SealedVaultRecord":
        return cls(
            handle=str(data["handle"]),
            principal=str(data["principal"]),
            profile=str(data["profile"]),
            account=str(data["account"]),
            origin=str(data["origin"]),
            scope=str(data["scope"]),
            grant_id=str(data["grant_id"]),
            grant_generation=int(data["grant_generation"]),
            host_generation=int(data["host_generation"]),
            plugin_id=data.get("plugin_id"),
            installation_id=data.get("installation_id"),
            issued_at=_utc_now(str(data["issued_at"])),
            expires_at=_utc_now(str(data["expires_at"])),
            salt=base64.b64decode(str(data["salt"])),
            nonce=base64.b64decode(str(data["nonce"])),
            ciphertext=base64.b64decode(str(data["ciphertext"])),
            label=data.get("label"),
            revoked=bool(data.get("revoked", False)),
        )


class MimiVault:
    """Host-owned AES-GCM + HKDF secret vault with opaque `vault://...` handles and Keychain master key."""

    def __init__(
        self,
        *,
        backend: KeychainBackend | None = None,
        store_dir: str | Path | None = None,
        persistence_path: str | Path | None = None,
        service_name: str = "ai.mimi.vault",
        key_account: str = "master-key-v1",
        revocation_fence: RevocationFence | None = None,
    ):
        if backend is not None:
            self._backend = backend
        elif store_dir is not None:
            self._backend = TempStoreKeychainBackend(store_dir)
        else:
            self._backend = InMemoryKeychainBackend()
        self._service_name = service_name
        self._key_account = key_account
        self.revocation_fence = revocation_fence or RevocationFence()
        self._persistence_path = Path(persistence_path) if persistence_path is not None else None
        self._lock = threading.RLock()
        self._records: dict[str, _SealedVaultRecord] = {}
        self._revoked_handles: set[str] = set()
        self._deleted_handles: set[str] = set()
        self._revoked_grants: set[str] = set()
        self._host_gen_high_water: dict[str, int] = {}
        self._grant_gen_high_water: dict[str, int] = {}
        self._fenced_grant_generations: dict[str, int] = {}
        self._known_secret_literals: dict[str | None, set[str]] = {}
        self._master_key = self._backend.get_or_create_master_key(service_name, key_account)
        self.revocation_fence.register_listener(self._on_revocation_event)
        if self._persistence_path is not None and self._persistence_path.is_file():
            self._load_persisted_locked()

    def __repr__(self) -> str:
        return (
            f"<MimiVault backend={self._backend!r} "
            f"entries={len(self._records)} revoked={len(self._revoked_handles)}>"
        )

    def _derive_record_key(self, rec_aad: bytes, salt: bytes) -> bytes:
        _require_cryptography()
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"mimi-vault-v18:" + rec_aad,
        )
        return hkdf.derive(self._master_key)

    def _index_digest(self, kind: str, *parts: str) -> str:
        # Keep persisted fences without retaining deleted handles or identities.
        data = json.dumps([kind, *parts], separators=(",", ":")).encode("ascii")
        return hmac.digest(self._master_key, b"mimi-vault-index:" + data, "sha256").hex()

    def _on_revocation_event(self, kind: str, target_id: str, _reason: str) -> None:
        with self._lock:
            if kind == "grant_revoked":
                self._revoke_grant_locked(target_id)
            elif kind == "plugin_disabled":
                self._revoke_plugin_locked(target_id)
            elif kind == "generation_fenced":
                self._fence_installation_locked(target_id)
            self._persist_locked()

    def _revoke_record_locked(self, rec: _SealedVaultRecord) -> None:
        rec.revoked = True
        rec.ciphertext = b""
        rec.nonce = b""
        rec.salt = b""
        self._revoked_handles.add(self._index_digest("handle", rec.handle))
        grant_key = self._index_digest("grant", rec.grant_id)
        prev = self._fenced_grant_generations.get(grant_key, 0)
        self._fenced_grant_generations[grant_key] = max(prev, rec.grant_generation)

    def _revoke_grant_locked(self, grant_id: str) -> None:
        self._revoked_grants.add(self._index_digest("grant", grant_id))
        for rec in self._records.values():
            if rec.grant_id == grant_id:
                self._revoke_record_locked(rec)

    def _revoke_plugin_locked(self, plugin_id: str) -> None:
        for rec in self._records.values():
            if rec.plugin_id == plugin_id:
                self._revoke_record_locked(rec)

    def _fence_installation_locked(self, installation_id: str) -> None:
        min_gen = self.revocation_fence.min_allowed_generation(installation_id)
        for rec in self._records.values():
            if rec.installation_id == installation_id and rec.grant_generation < min_gen:
                self._revoke_record_locked(rec)

    def _remember_secret_locked(self, secret_text: str, *, handle: str | None = None) -> None:
        if len(secret_text) >= 4:
            self._known_secret_literals.setdefault(handle, set()).add(secret_text)

    def _secret_literals_locked(self) -> set[str]:
        return set().union(*self._known_secret_literals.values())

    def _persist_locked(self) -> None:
        if self._persistence_path is None:
            return
        self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "schema": "mimi-vault/2",
            "records": {h: r.to_sealed_dict() for h, r in self._records.items()},
            "revoked_handles": sorted(self._revoked_handles),
            "deleted_handles": sorted(self._deleted_handles),
            "revoked_grants": sorted(self._revoked_grants),
            "host_gen_high_water": dict(self._host_gen_high_water),
            "grant_gen_high_water": dict(self._grant_gen_high_water),
            "fenced_grant_generations": dict(self._fenced_grant_generations),
        }
        raw = json.dumps(doc, sort_keys=True, indent=2).encode("utf-8")
        tmp_path = self._persistence_path.with_suffix(".tmp")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, self._persistence_path)

    def _load_persisted_locked(self) -> None:
        doc = json.loads(self._persistence_path.read_text(encoding="utf-8"))
        schema = doc.get("schema", "mimi-vault/1")
        if schema not in ("mimi-vault/1", "mimi-vault/2"):
            raise PluginContractError("E_BAD_MANIFEST", "Unsupported vault persistence schema")
        legacy = schema == "mimi-vault/1"
        if not legacy:
            self._deleted_handles.update(doc.get("deleted_handles") or ())
        for key in doc.get("revoked_handles") or ():
            self._revoked_handles.add(self._index_digest("handle", key) if legacy else key)
        for key in doc.get("revoked_grants") or ():
            self._revoked_grants.add(self._index_digest("grant", key) if legacy else key)
        for key, gen in (doc.get("host_gen_high_water") or {}).items():
            if legacy:
                parts = key.split("|")
                if len(parts) != 3:
                    continue
                key = self._index_digest("host", *parts)
            self._host_gen_high_water[key] = int(gen)
        for field, index in (
            ("grant_gen_high_water", self._grant_gen_high_water),
            ("fenced_grant_generations", self._fenced_grant_generations),
        ):
            for key, gen in (doc.get(field) or {}).items():
                index[self._index_digest("grant", key) if legacy else key] = int(gen)
        for handle, raw_rec in (doc.get("records") or {}).items():
            rec = _SealedVaultRecord.from_sealed_dict(raw_rec)
            if handle != rec.handle:
                raise PluginContractError("E_BAD_MANIFEST", "Vault record handle mismatch")
            handle_key = self._index_digest("handle", handle)
            if handle_key in self._deleted_handles:
                continue
            if handle_key in self._revoked_handles or self._index_digest("grant", rec.grant_id) in self._revoked_grants:
                rec.revoked = True
                rec.ciphertext = b""
            self._records[handle] = rec

    @staticmethod
    def _validate_nonempty(value: str, name: str) -> str:
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise PluginContractError("E_BAD_MANIFEST", f"{name} must be a non-empty string")
        return value.strip()

    @staticmethod
    def _validate_handle(handle: str) -> str:
        if not is_vault_handle(handle) or contains_secret_literal(handle):
            raise PluginContractError("E_BAD_MANIFEST", "Vault handle must match vault://<namespace>/<id>")
        return handle

    def _is_revoked_locked(self, handle: str, grant_id: str) -> bool:
        handle_key = self._index_digest("handle", handle)
        return (
            handle_key in self._revoked_handles or handle_key in self._deleted_handles
            or self._index_digest("grant", grant_id) in self._revoked_grants
        )

    def _check_and_update_generations_locked(
        self,
        *,
        principal: str,
        profile: str,
        account: str,
        grant_id: str,
        grant_generation: int,
        host_generation: int,
        is_store: bool,
    ) -> None:
        if type(grant_generation) is not int or grant_generation < 1:
            raise PluginContractError("E_BAD_MANIFEST", "grant_generation must be an integer >= 1")
        if type(host_generation) is not int or host_generation < 1:
            raise PluginContractError("E_BAD_MANIFEST", "host_generation must be an integer >= 1")

        host_key = self._index_digest("host", principal, profile, account)
        host_hw = self._host_gen_high_water.get(host_key, 0)
        if host_generation < host_hw:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"ABA host generation regression detected ({host_generation} < {host_hw})",
            )
        if host_generation > host_hw:
            self._host_gen_high_water[host_key] = host_generation

        grant_key = self._index_digest("grant", grant_id)
        fenced_grant_gen = self._fenced_grant_generations.get(grant_key, 0)
        if grant_generation <= fenced_grant_gen:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"Grant generation {grant_generation} is fenced (<= {fenced_grant_gen})",
            )
        grant_hw = self._grant_gen_high_water.get(grant_key, 0)
        if grant_generation < grant_hw:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"ABA grant generation regression detected ({grant_generation} < {grant_hw})",
            )
        if is_store and grant_generation > grant_hw:
            self._grant_gen_high_water[grant_key] = grant_generation

    def store_secret(
        self,
        *,
        secret_value: str | bytes,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        scope: str,
        grant_id: str,
        grant_generation: int = 1,
        host_generation: int = 1,
        ttl_seconds: int = 300,
        namespace: str = "secrets",
        handle: str | None = None,
        label: str | None = None,
        plugin_id: str | None = None,
        installation_id: str | None = None,
        now: str | datetime | None = None,
    ) -> VaultEntryMetadata:
        """Seal a secret inside MimiVault and return ONLY an opaque `vault://...` handle + metadata."""
        principal = self._validate_nonempty(principal, "principal")
        profile = self._validate_nonempty(profile, "profile")
        account = self._validate_nonempty(account, "account")
        norm_origin = normalize_origin(origin)
        scope = self._validate_nonempty(scope, "scope")
        if scope not in _SUPPORTED_VAULT_SCOPES:
            raise PluginContractError("E_UNSUPPORTED", f"Unsupported vault scope {scope!r}")
        grant_id = self._validate_nonempty(grant_id, "grant_id")
        if type(ttl_seconds) is not int or not (1 <= ttl_seconds <= 86400 * 30):
            raise PluginContractError("E_BAD_MANIFEST", "ttl_seconds must be an integer in [1, 2592000]")

        if isinstance(secret_value, bytes):
            plaintext_bytes = secret_value
            secret_text = secret_value.decode("utf-8", errors="replace")
        elif isinstance(secret_value, str):
            secret_text = secret_value
            plaintext_bytes = secret_value.encode("utf-8")
        else:
            raise PluginContractError("E_BAD_MANIFEST", "secret_value must be str or bytes")
        if not plaintext_bytes:
            raise PluginContractError("E_BAD_MANIFEST", "secret_value must not be empty")
        if scope == "card.reference":
            self._decode_card_reference(plaintext_bytes)

        if handle is None:
            ns = re.sub(r"[^a-z0-9._-]", "-", namespace.lower()).strip("-") or "secrets"
            resolved_handle = f"vault://{ns}/{secrets.token_hex(16)}"
        else:
            resolved_handle = self._validate_handle(handle)

        if label is not None:
            label = sanitize_error_message(str(label), max_len=128)
            if contains_secret_literal(label):
                label = "[REDACTED]"

        self.revocation_fence.assert_not_revoked(
            grant_id=grant_id,
            plugin_id=plugin_id,
            installation_id=installation_id,
            generation=grant_generation if installation_id else None,
        )

        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=ttl_seconds)

        with self._lock:
            if self._is_revoked_locked(resolved_handle, grant_id):
                raise PluginContractError("E_GRANT_REVOKED", "Revoked vault handle or grant cannot be reused")
            self._check_and_update_generations_locked(
                principal=principal,
                profile=profile,
                account=account,
                grant_id=grant_id,
                grant_generation=grant_generation,
                host_generation=host_generation,
                is_store=True,
            )

            salt = secrets.token_bytes(16)
            nonce = secrets.token_bytes(12)
            rec = _SealedVaultRecord(
                handle=resolved_handle,
                principal=principal,
                profile=profile,
                account=account,
                origin=norm_origin,
                scope=scope,
                grant_id=grant_id,
                grant_generation=grant_generation,
                host_generation=host_generation,
                plugin_id=plugin_id,
                installation_id=installation_id,
                issued_at=now_dt,
                expires_at=expires_dt,
                salt=salt,
                nonce=nonce,
                ciphertext=b"",
                label=label,
                revoked=False,
            )
            aad = rec.aad_bytes()
            key = self._derive_record_key(aad, salt)
            rec.ciphertext = AESGCM(key).encrypt(nonce, plaintext_bytes, aad)
            self._remember_secret_locked(secret_text, handle=resolved_handle)
            self._records[resolved_handle] = rec
            self._persist_locked()
            return rec.metadata(now_dt)

    @staticmethod
    def _decode_card_reference(raw: bytes) -> CardReferenceRecord:
        def unique_fields(pairs: list[tuple[str, object]]) -> dict:
            data = dict(pairs)
            if len(data) != len(pairs):
                raise PluginContractError("E_BAD_MANIFEST", "Card reference fields must be unique")
            return data

        try:
            data = json.loads(raw, object_pairs_hook=unique_fields)
        except (UnicodeError, json.JSONDecodeError):
            raise PluginContractError("E_BAD_MANIFEST", "Card reference is malformed") from None
        return CardReferenceRecord.from_mapping(data)

    def store_card_reference(self, record: CardReferenceRecord | Mapping, **binding) -> VaultEntryMetadata:
        """Seal validated card metadata and return its scoped vault handle."""
        if not isinstance(record, CardReferenceRecord):
            record = CardReferenceRecord.from_mapping(record)
        return self.store_secret(
            secret_value=json.dumps(record.to_dict()), scope="card.reference", namespace="cards", **binding,
        )

    def resolve_card_reference(self, handle: str, **binding) -> CardReferenceRecord:
        """Resolve card reference metadata through the host-only vault scope checks."""
        return self._decode_card_reference(self.resolve_secret_bytes(handle, scope="card.reference", **binding))

    def _resolve_bytes_locked(
        self,
        handle: str,
        *,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        scope: str,
        grant_id: str,
        grant_generation: int,
        host_generation: int,
        now_dt: datetime,
    ) -> bytes:
        self._validate_handle(handle)
        norm_origin = normalize_origin(origin)

        if self._is_revoked_locked(handle, grant_id):
            raise PluginContractError("E_GRANT_REVOKED", f"Vault handle {handle!r} has been revoked")

        rec = self._records.get(handle)
        if rec is None:
            raise PluginContractError("E_AUTH_REQUIRED", f"Unknown vault handle {handle!r}")
        if rec.revoked:
            raise PluginContractError("E_GRANT_REVOKED", f"Vault handle {handle!r} has been revoked")

        self.revocation_fence.assert_not_revoked(
            grant_id=rec.grant_id,
            plugin_id=rec.plugin_id,
            installation_id=rec.installation_id,
            generation=grant_generation if rec.installation_id else None,
        )

        self._check_and_update_generations_locked(
            principal=principal,
            profile=profile,
            account=account,
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            is_store=False,
        )

        if (rec.principal, rec.profile, rec.account) != (principal, profile, account):
            raise PluginContractError("E_GRANT_DENIED", "Vault scope (principal, profile, account) mismatch")
        if not hmac.compare_digest(rec.origin, norm_origin):
            raise PluginContractError("E_GRANT_DENIED", "Vault origin binding mismatch")
        if rec.scope != scope:
            raise PluginContractError("E_GRANT_DENIED", "Vault capability scope mismatch")
        if rec.grant_id != grant_id:
            raise PluginContractError("E_GRANT_DENIED", "Vault grant_id mismatch")
        if rec.grant_generation != grant_generation:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"Vault grant_generation mismatch ({grant_generation} != {rec.grant_generation})",
            )
        if now_dt >= rec.expires_at:
            raise PluginContractError("E_AUTH_EXPIRED", f"Vault handle {handle!r} has expired")

        aad = rec.aad_bytes()
        key = self._derive_record_key(aad, rec.salt)
        try:
            return AESGCM(key).decrypt(rec.nonce, rec.ciphertext, aad)
        except InvalidTag as exc:
            raise PluginContractError("E_GRANT_DENIED", "Vault AEAD integrity verification failed") from exc

    def resolve_secret_bytes(
        self,
        handle: str,
        *,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        scope: str,
        grant_id: str,
        grant_generation: int,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> bytes:
        """Host-only secret resolution; fails closed on revocation, expiry, scope, origin, or ABA mismatch."""
        now_dt = _utc_now(now)
        with self._lock:
            return self._resolve_bytes_locked(
                handle,
                principal=principal,
                profile=profile,
                account=account,
                origin=origin,
                scope=scope,
                grant_id=grant_id,
                grant_generation=grant_generation,
                host_generation=host_generation,
                now_dt=now_dt,
            )

    def resolve_secret(
        self,
        handle: str,
        *,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        scope: str,
        grant_id: str,
        grant_generation: int,
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> str:
        """Host-only UTF-8 secret resolution."""
        raw = self.resolve_secret_bytes(
            handle,
            principal=principal,
            profile=profile,
            account=account,
            origin=origin,
            scope=scope,
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            now=now,
        )
        return raw.decode("utf-8")

    def use_secret(
        self,
        handle: str,
        *,
        principal: str,
        profile: str,
        account: str,
        origin: str,
        scope: str,
        grant_id: str,
        grant_generation: int,
        consumer: Callable[[str], T],
        host_generation: int = 1,
        now: str | datetime | None = None,
    ) -> T:
        """Resolve secret strictly for `consumer`, scrubbing any exception text before re-raising."""
        secret_val = self.resolve_secret(
            handle,
            principal=principal,
            profile=profile,
            account=account,
            origin=origin,
            scope=scope,
            grant_id=grant_id,
            grant_generation=grant_generation,
            host_generation=host_generation,
            now=now,
        )
        try:
            return consumer(secret_val)
        except PluginContractError:
            raise
        except Exception as exc:
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Vault secret consumer failed: {self.sanitize_text(str(exc))}",
            ) from None

    def get_metadata(
        self,
        handle: str,
        *,
        principal: str,
        profile: str,
        account: str,
        now: str | datetime | None = None,
    ) -> VaultEntryMetadata:
        """Read sanitized metadata for UI/model/status (NEVER raw secrets)."""
        self._validate_handle(handle)
        now_dt = _utc_now(now)
        with self._lock:
            rec = self._records.get(handle)
            if rec is None:
                raise PluginContractError("E_AUTH_REQUIRED", f"Unknown vault handle {handle!r}")
            if (rec.principal, rec.profile, rec.account) != (principal, profile, account):
                raise PluginContractError("E_GRANT_DENIED", "Cross-scope vault metadata access denied")
            return rec.metadata(now_dt)

    def revoke_handle(self, handle: str, *, reason: str = "handle_revoked") -> bool:
        """Immediately revoke a vault handle and wipe its ciphertext."""
        self._validate_handle(handle)
        with self._lock:
            handle_key = self._index_digest("handle", handle)
            if handle_key in self._deleted_handles:
                return False
            self._revoked_handles.add(handle_key)
            rec = self._records.get(handle)
            if rec is None:
                self._persist_locked()
                return False
            self._revoke_record_locked(rec)
            self._persist_locked()
            return True

    def _delete_records_locked(self, records: dict[str, _SealedVaultRecord]) -> None:
        if not records:
            return
        tombstones = {self._index_digest("handle", handle) for handle in records}
        previously_revoked = self._revoked_handles & tombstones
        self._deleted_handles.update(tombstones)
        self._revoked_handles.difference_update(tombstones)
        for handle in records:
            del self._records[handle]
        try:
            self._persist_locked()
        except Exception:
            self._records.update(records)
            self._deleted_handles.difference_update(tombstones)
            self._revoked_handles.update(previously_revoked)
            raise
        for handle in records:
            self._known_secret_literals.pop(handle, None)

    def delete_handle(self, handle: str, *, principal: str, profile: str, account: str) -> bool:
        """Delete a scope-owned entry and tombstone the handle against reuse."""
        self._validate_handle(handle)
        with self._lock:
            rec = self._records.get(handle)
            if rec is None:
                return False
            if (rec.principal, rec.profile, rec.account) != (principal, profile, account):
                raise PluginContractError("E_GRANT_DENIED", "Cross-scope vault deletion denied")
            self._delete_records_locked({handle: rec})
            return True

    def purge_scope(self, principal: str, profile: str) -> int:
        """Delete all entries for the given principal and profile across accounts."""
        principal = self._validate_nonempty(principal, "principal")
        profile = self._validate_nonempty(profile, "profile")
        with self._lock:
            records = {
                handle: rec for handle, rec in self._records.items()
                if (rec.principal, rec.profile) == (principal, profile)
            }
            self._delete_records_locked(records)
            return len(records)

    def revoke_grant(self, grant_id: str, *, reason: str = "grant_revoked") -> int:
        """Immediately revoke all vault entries bound to `grant_id`."""
        with self._lock:
            count = sum(1 for r in self._records.values() if r.grant_id == grant_id and not r.revoked)
            self._revoke_grant_locked(grant_id)
            self._persist_locked()
        self.revocation_fence.revoke(grant_id, reason=reason)
        return count

    def fence_grant_generation(self, grant_id: str, through_generation: int) -> None:
        """Fence all grant generations <= `through_generation` to prevent ABA replay."""
        with self._lock:
            grant_key = self._index_digest("grant", grant_id)
            prev = self._fenced_grant_generations.get(grant_key, 0)
            self._fenced_grant_generations[grant_key] = max(prev, through_generation)
            for rec in self._records.values():
                if rec.grant_id == grant_id and rec.grant_generation <= through_generation:
                    self._revoke_record_locked(rec)
            self._persist_locked()

    def advance_host_generation(self, principal: str, profile: str, account: str, new_generation: int) -> int:
        """Advance host ABA generation high-water mark so stale generations are rejected."""
        with self._lock:
            key = self._index_digest("host", principal, profile, account)
            prev = self._host_gen_high_water.get(key, 0)
            if new_generation < prev:
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"Cannot regress host generation ({new_generation} < {prev})",
                )
            self._host_gen_high_water[key] = new_generation
            self._persist_locked()
            return new_generation

    def sanitize_text(self, text: str) -> str:
        """Redact pattern-matched secrets and every vault-managed raw secret literal."""
        if not isinstance(text, str):
            return ""
        out = sanitize_error_message(text, max_len=16384)
        with self._lock:
            literals = tuple(sorted(self._secret_literals_locked(), key=len, reverse=True))
        for secret_val in literals:
            if secret_val and secret_val in out:
                out = out.replace(secret_val, "[REDACTED]")
        return out

    def sanitize_payload(self, value):
        """Recursively redact secrets for model context, logs, exceptions, and UI payloads."""
        redacted = redact_secrets(value)
        with self._lock:
            literals = tuple(sorted(self._secret_literals_locked(), key=len, reverse=True))

        def _scrub(node):
            if isinstance(node, str):
                out = node
                for secret_val in literals:
                    if secret_val and secret_val in out:
                        out = out.replace(secret_val, "[REDACTED]")
                return out
            if isinstance(node, Mapping):
                return {k: _scrub(v) for k, v in node.items()}
            if isinstance(node, (list, tuple)):
                return [_scrub(item) for item in node]
            return node

        return _scrub(redacted)

    def assert_zero_raw_secrets(self, payload) -> None:
        """Fail closed if any vault-managed raw secret or pattern secret exists in `payload`."""
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True) if not isinstance(payload, str) else payload
        if contains_secret_literal(serialized):
            raise PluginContractError("E_GRANT_DENIED", "Payload contains a raw secret literal")
        with self._lock:
            literals = self._secret_literals_locked()
        for secret_val in literals:
            if secret_val and secret_val in serialized:
                raise PluginContractError("E_GRANT_DENIED", "Payload contains a vault-protected raw secret")

    def get_or_create_workspace_kek(
        self,
        *,
        profile_id: str,
        workspace_id: str,
        service_name: str = "ai.mimi.workspace.kek",
    ) -> bytes:
        """Load or create a 32-byte workspace KEK in the Vault's KeychainBackend."""
        pid = self._validate_nonempty(profile_id, "profile_id")
        wid = self._validate_nonempty(workspace_id, "workspace_id")
        account = f"{pid}:{wid}"
        with self._lock:
            return self._backend.get_or_create_master_key(service_name, account)

    def load_workspace_kek(
        self,
        *,
        profile_id: str,
        workspace_id: str,
        service_name: str = "ai.mimi.workspace.kek",
    ) -> bytes | None:
        """Load an existing 32-byte workspace KEK from the Vault's KeychainBackend."""
        pid = self._validate_nonempty(profile_id, "profile_id")
        wid = self._validate_nonempty(workspace_id, "workspace_id")
        account = f"{pid}:{wid}"
        with self._lock:
            return self._backend.load_master_key(service_name, account)

    def delete_workspace_kek(
        self,
        *,
        profile_id: str,
        workspace_id: str,
        service_name: str = "ai.mimi.workspace.kek",
    ) -> None:
        """Delete a workspace KEK from the Vault's KeychainBackend."""
        pid = self._validate_nonempty(profile_id, "profile_id")
        wid = self._validate_nonempty(workspace_id, "workspace_id")
        account = f"{pid}:{wid}"
        with self._lock:
            self._backend.delete_master_key(service_name, account)
