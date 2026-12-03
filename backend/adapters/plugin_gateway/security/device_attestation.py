"""MC02 + MC06: Challenge-Response Device Attestation & TEE-ready Evidence Contract.

Security invariants:
- Challenge-response device pairing using ECDSA P-256 (`SECP256R1`) or Ed25519
  (`cryptography`), bound to `(device_id, workspace_id, audience, epoch)`.
- Single-use anti-replay challenge nonces with strict TTL expiry; consumed atomically on
  verification attempt so replayed challenges fail closed.
- Immediate, non-resurrectable device revocation registry (persisted atomically).
- Honest Secure Enclave capability binding: verifies `com.apple.application-identifier`
  entitlement via `codesign`; rejects claiming hardware Secure Enclave backing when
  entitlement is absent (honest Keychain/software fallback status).
- TEE-ready `EvidenceEnvelope` and `AttestationVerifier` for AMD SEV-SNP / Intel TDX:
  rejects bad nonce, wrong measurement, untrusted signer key, stale TCB, pubkey mismatch,
  expired report, or non-CVM host (including macOS) claiming `HARDWARE_CVM`.
- Live SNP/TDX execution probe honestly reports `WAIT_HOST` when hardware is absent.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess
import threading
from typing import Any, Callable, Mapping, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from adapters.plugin_gateway.contracts import PluginContractError

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]

SUPPORTED_ALGORITHMS = frozenset({"ecdsa-p256", "ed25519"})
VALID_KEY_BACKINGS = frozenset({"secure_enclave", "keychain_software_fallback", "software_ephemeral"})
VALID_CVM_PLATFORMS = frozenset({"amd_sev_snp", "intel_tdx"})


def _utc_now(now: str | datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(now.replace("Z", "+00:00"))


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def _default_runner(argv: Sequence[str], *, timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _load_public_key(public_key_pem: str | bytes, algorithm: str):
    raw = public_key_pem.encode("utf-8") if isinstance(public_key_pem, str) else bytes(public_key_pem)
    try:
        key = serialization.load_pem_public_key(raw)
    except Exception as exc:
        raise PluginContractError("E_BAD_MANIFEST", f"Invalid public key PEM: {exc}") from exc
    if algorithm == "ecdsa-p256":
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
            raise PluginContractError("E_BAD_MANIFEST", "Public key must be ECDSA P-256 (secp256r1)")
    elif algorithm == "ed25519":
        if not isinstance(key, ed25519.Ed25519PublicKey):
            raise PluginContractError("E_BAD_MANIFEST", "Public key must be Ed25519")
    else:
        raise PluginContractError("E_UNSUPPORTED", f"Unsupported device key algorithm: {algorithm!r}")
    return key


def _verify_sig(public_key, algorithm: str, payload: bytes, signature: bytes) -> bool:
    try:
        if algorithm == "ecdsa-p256":
            public_key.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
            return True
        if algorithm == "ed25519":
            public_key.verify(signature, payload)
            return True
    except InvalidSignature:
        return False
    return False


# --- MC02: Secure Enclave Capability & Entitlement Binding ---


@dataclass(frozen=True)
class SecureEnclaveBindingStatus:
    """Honest Secure Enclave vs Keychain fallback status for the current binary/host."""

    hardware_available: bool
    app_id_entitled: bool
    hardware_attested_storage: bool
    status: str
    app_identifier: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "hardware_available": self.hardware_available,
            "app_id_entitled": self.app_id_entitled,
            "hardware_attested_storage": self.hardware_attested_storage,
            "status": self.status,
            "app_identifier": self.app_identifier,
            "reason": self.reason,
        }


def probe_secure_enclave_capability(
    *,
    binary_path: str | Path | None = None,
    runner: CommandRunner = _default_runner,
    os_override: str | None = None,
    arch_override: str | None = None,
) -> SecureEnclaveBindingStatus:
    """Probe whether current binary has Secure Enclave hardware + com.apple.application-identifier entitlement."""
    os_name = (os_override or platform.system()).strip().lower()
    arch = (arch_override or platform.machine()).strip().lower()
    if os_name != "darwin":
        return SecureEnclaveBindingStatus(
            hardware_available=False,
            app_id_entitled=False,
            hardware_attested_storage=False,
            status="keychain_software_fallback",
            app_identifier=None,
            reason=f"non_darwin_host:{os_name}",
        )

    hw_avail = arch in ("arm64", "aarch64")
    target = str(binary_path) if binary_path is not None else os.path.realpath(os.sys.executable)
    app_id: str | None = None
    try:
        proc = runner(["codesign", "-d", "--entitlements", "-", target], timeout=8.0)
        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        if proc.returncode == 0:
            m = re.search(
                r"(?:<key>com\.apple\.application-identifier</key>\s*<string>([^<]+)</string>"
                r"|\[Key\]\s+com\.apple\.application-identifier\s*\n\s*\[Value\]\s*\n\s*\[String\]\s+([^\s\n]+))",
                combined,
            )
            if m:
                app_id = (m.group(1) or m.group(2) or "").strip() or None
    except (OSError, subprocess.TimeoutExpired):
        app_id = None

    if hw_avail and app_id:
        return SecureEnclaveBindingStatus(
            hardware_available=True,
            app_id_entitled=True,
            hardware_attested_storage=True,
            status="secure_enclave_entitled",
            app_identifier=app_id,
            reason="apple_silicon_with_application_identifier_entitlement",
        )
    if hw_avail:
        return SecureEnclaveBindingStatus(
            hardware_available=True,
            app_id_entitled=False,
            hardware_attested_storage=False,
            status="keychain_software_fallback_no_app_id_entitlement",
            app_identifier=None,
            reason="binary_lacks_com.apple.application-identifier_entitlement",
        )
    return SecureEnclaveBindingStatus(
        hardware_available=False,
        app_id_entitled=bool(app_id),
        hardware_attested_storage=False,
        status="keychain_software_fallback",
        app_identifier=app_id,
        reason="no_apple_silicon_secure_enclave_detected",
    )


@dataclass(frozen=True)
class PairedDeviceRecord:
    """Registered device public key & binding metadata (zero private keys)."""

    device_id: str
    principal: str
    profile: str
    workspace_id: str
    algorithm: str
    public_key_pem: str
    key_fingerprint_sha256: str
    key_backing: str
    hardware_attested: bool
    label: str
    epoch: int
    registered_at: str
    last_verified_at: str | None = None
    revoked: bool = False
    revocation_reason: str | None = None
    revoked_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "principal": self.principal,
            "profile": self.profile,
            "workspace_id": self.workspace_id,
            "algorithm": self.algorithm,
            "public_key_pem": self.public_key_pem,
            "key_fingerprint_sha256": self.key_fingerprint_sha256,
            "key_backing": self.key_backing,
            "hardware_attested": self.hardware_attested,
            "label": self.label,
            "epoch": self.epoch,
            "registered_at": self.registered_at,
            "last_verified_at": self.last_verified_at,
            "revoked": self.revoked,
            "revocation_reason": self.revocation_reason,
            "revoked_at": self.revoked_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PairedDeviceRecord":
        return cls(
            device_id=str(data["device_id"]),
            principal=str(data["principal"]),
            profile=str(data["profile"]),
            workspace_id=str(data["workspace_id"]),
            algorithm=str(data["algorithm"]),
            public_key_pem=str(data["public_key_pem"]),
            key_fingerprint_sha256=str(data["key_fingerprint_sha256"]),
            key_backing=str(data["key_backing"]),
            hardware_attested=bool(data["hardware_attested"]),
            label=str(data.get("label") or ""),
            epoch=int(data.get("epoch", 1)),
            registered_at=str(data["registered_at"]),
            last_verified_at=data.get("last_verified_at"),
            revoked=bool(data.get("revoked", False)),
            revocation_reason=data.get("revocation_reason"),
            revoked_at=data.get("revoked_at"),
        )


@dataclass(frozen=True)
class DeviceChallenge:
    """Single-use anti-replay challenge bound to device, workspace, audience, and epoch."""

    challenge_id: str
    device_id: str
    workspace_id: str
    audience: str
    epoch: int
    nonce: str
    issued_at: str
    expires_at: str

    def signing_payload(self) -> bytes:
        text = "|".join((
            "mimi-device-challenge/1",
            self.challenge_id,
            self.device_id,
            self.workspace_id,
            self.audience,
            str(self.epoch),
            self.nonce,
            self.expires_at,
        ))
        return text.encode("utf-8")

    def to_dict(self) -> dict[str, Any]:
        return {
            "challenge_id": self.challenge_id,
            "device_id": self.device_id,
            "workspace_id": self.workspace_id,
            "audience": self.audience,
            "epoch": self.epoch,
            "nonce": self.nonce,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class DeviceAuthReceipt:
    """Verified challenge-response authentication receipt."""

    challenge_id: str
    device_id: str
    workspace_id: str
    audience: str
    epoch: int
    algorithm: str
    key_backing: str
    hardware_attested: bool
    verified_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "challenge_id": self.challenge_id,
            "device_id": self.device_id,
            "workspace_id": self.workspace_id,
            "audience": self.audience,
            "epoch": self.epoch,
            "algorithm": self.algorithm,
            "key_backing": self.key_backing,
            "hardware_attested": self.hardware_attested,
            "verified_at": self.verified_at,
        }


class DeviceAttestationRegistry:
    """Challenge-response device pairing, rotation, anti-replay, and revocation authority."""

    def __init__(self, *, state_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self._state_path = Path(state_path) if state_path is not None else None
        self._devices: dict[str, PairedDeviceRecord] = {}
        self._revoked_devices: dict[str, str] = {}
        self._challenges: dict[str, dict[str, Any]] = {}
        self._consumed_nonces: set[str] = set()
        if self._state_path is not None and self._state_path.is_file():
            self._load_locked()

    def _persist_locked(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "schema": "mimi-device-attestation/1",
            "devices": {k: v.to_dict() for k, v in self._devices.items()},
            "revoked_devices": dict(self._revoked_devices),
        }
        tmp = self._state_path.with_name(f".{self._state_path.name}.{secrets.token_hex(6)}.tmp")
        data = json.dumps(doc, indent=2, sort_keys=True).encode("utf-8")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._state_path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _load_locked(self) -> None:
        assert self._state_path is not None
        doc = json.loads(self._state_path.read_text(encoding="utf-8"))
        self._revoked_devices = {str(k): str(v) for k, v in (doc.get("revoked_devices") or {}).items()}
        self._devices = {
            k: PairedDeviceRecord.from_dict(v)
            for k, v in (doc.get("devices") or {}).items()
        }

    def register_device(
        self,
        *,
        device_id: str,
        principal: str,
        profile: str,
        workspace_id: str,
        algorithm: str,
        public_key_pem: str | bytes,
        key_backing: str = "keychain_software_fallback",
        entitlement_verified: bool = False,
        label: str = "",
        epoch: int = 1,
        now: str | datetime | None = None,
    ) -> PairedDeviceRecord:
        if not device_id or not isinstance(device_id, str):
            raise PluginContractError("E_BAD_MANIFEST", "device_id must be non-empty")
        if algorithm not in SUPPORTED_ALGORITHMS:
            raise PluginContractError("E_UNSUPPORTED", f"Unsupported algorithm: {algorithm!r}")
        if key_backing not in VALID_KEY_BACKINGS:
            raise PluginContractError("E_BAD_MANIFEST", f"Invalid key_backing: {key_backing!r}")
        if key_backing == "secure_enclave" and not entitlement_verified:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Cannot register secure_enclave device without verified com.apple.application-identifier entitlement",
            )

        pub = _load_public_key(public_key_pem, algorithm)
        canonical_pem = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")
        fp = hashlib.sha256(canonical_pem.encode("ascii")).hexdigest()
        now_iso = _iso_z(_utc_now(now))

        with self._lock:
            if device_id in self._revoked_devices:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    f"Device {device_id!r} was revoked and cannot be re-registered",
                )
            if device_id in self._devices:
                raise PluginContractError("E_BAD_MANIFEST", f"Device {device_id!r} already registered")
            rec = PairedDeviceRecord(
                device_id=device_id,
                principal=principal,
                profile=profile,
                workspace_id=workspace_id,
                algorithm=algorithm,
                public_key_pem=canonical_pem,
                key_fingerprint_sha256=fp,
                key_backing=key_backing,
                hardware_attested=bool(key_backing == "secure_enclave" and entitlement_verified),
                label=label,
                epoch=int(epoch),
                registered_at=now_iso,
            )
            self._devices[device_id] = rec
            self._persist_locked()
            return rec

    def issue_challenge(
        self,
        *,
        device_id: str,
        workspace_id: str,
        audience: str = "mimi-workspace",
        ttl_seconds: int = 60,
        now: str | datetime | None = None,
    ) -> DeviceChallenge:
        if type(ttl_seconds) is not int or not (1 <= ttl_seconds <= 900):
            raise PluginContractError("E_BAD_MANIFEST", "ttl_seconds must be in [1, 900]")
        now_dt = _utc_now(now)
        exp_dt = now_dt + timedelta(seconds=ttl_seconds)
        with self._lock:
            if device_id in self._revoked_devices:
                raise PluginContractError("E_GRANT_REVOKED", f"Device {device_id!r} is revoked")
            rec = self._devices.get(device_id)
            if rec is None:
                raise PluginContractError("E_AUTH_REQUIRED", f"Unknown device {device_id!r}")
            if rec.revoked:
                raise PluginContractError("E_GRANT_REVOKED", f"Device {device_id!r} is revoked")
            if rec.workspace_id != workspace_id:
                raise PluginContractError("E_GRANT_DENIED", "Device workspace_id mismatch")

            challenge = DeviceChallenge(
                challenge_id=f"dchal-{secrets.token_hex(12)}",
                device_id=device_id,
                workspace_id=workspace_id,
                audience=audience,
                epoch=rec.epoch,
                nonce=_b64u_encode(secrets.token_bytes(32)),
                issued_at=_iso_z(now_dt),
                expires_at=_iso_z(exp_dt),
            )
            self._challenges[challenge.challenge_id] = {
                "challenge": challenge,
                "expires_dt": exp_dt,
                "used": False,
            }
            return challenge

    def verify_challenge_response(
        self,
        *,
        challenge_id: str,
        signature: bytes | str,
        expected_workspace_id: str | None = None,
        expected_audience: str | None = None,
        now: str | datetime | None = None,
    ) -> DeviceAuthReceipt:
        now_dt = _utc_now(now)
        sig_bytes = _b64u_decode(signature) if isinstance(signature, str) else bytes(signature)

        with self._lock:
            entry = self._challenges.get(challenge_id)
            if entry is None:
                raise PluginContractError("E_AUTH_REQUIRED", f"Unknown challenge_id {challenge_id!r}")
            challenge: DeviceChallenge = entry["challenge"]
            if entry["used"] or challenge.nonce in self._consumed_nonces:
                raise PluginContractError("E_GRANT_REVOKED", "Challenge replay detected")
            # Consume challenge immediately to block concurrent or retry replay.
            entry["used"] = True
            self._consumed_nonces.add(challenge.nonce)

            if now_dt >= entry["expires_dt"]:
                raise PluginContractError("E_AUTH_EXPIRED", "Device challenge nonce expired")
            if expected_workspace_id is not None and challenge.workspace_id != expected_workspace_id:
                raise PluginContractError("E_GRANT_DENIED", "Challenge workspace_id mismatch")
            if expected_audience is not None and challenge.audience != expected_audience:
                raise PluginContractError("E_GRANT_DENIED", "Challenge audience mismatch")

            if challenge.device_id in self._revoked_devices:
                raise PluginContractError("E_GRANT_REVOKED", f"Device {challenge.device_id!r} is revoked")
            rec = self._devices.get(challenge.device_id)
            if rec is None or rec.revoked:
                raise PluginContractError("E_GRANT_REVOKED", f"Device {challenge.device_id!r} is revoked")
            if rec.epoch != challenge.epoch:
                raise PluginContractError("E_STALE_GENERATION", "Device key epoch rotated since challenge")

            pub = _load_public_key(rec.public_key_pem, rec.algorithm)
            if not _verify_sig(pub, rec.algorithm, challenge.signing_payload(), sig_bytes):
                raise PluginContractError("E_GRANT_DENIED", "Device challenge signature verification failed")

            verified_iso = _iso_z(now_dt)
            self._devices[rec.device_id] = PairedDeviceRecord(
                **{**rec.to_dict(), "last_verified_at": verified_iso},
            )
            self._persist_locked()
            return DeviceAuthReceipt(
                challenge_id=challenge.challenge_id,
                device_id=rec.device_id,
                workspace_id=rec.workspace_id,
                audience=challenge.audience,
                epoch=rec.epoch,
                algorithm=rec.algorithm,
                key_backing=rec.key_backing,
                hardware_attested=rec.hardware_attested,
                verified_at=verified_iso,
            )

    def rotate_device_key(
        self,
        *,
        device_id: str,
        new_algorithm: str,
        new_public_key_pem: str | bytes,
        new_key_backing: str | None = None,
        entitlement_verified: bool = False,
    ) -> PairedDeviceRecord:
        if new_algorithm not in SUPPORTED_ALGORITHMS:
            raise PluginContractError("E_UNSUPPORTED", f"Unsupported algorithm: {new_algorithm!r}")
        pub = _load_public_key(new_public_key_pem, new_algorithm)
        canonical_pem = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")
        fp = hashlib.sha256(canonical_pem.encode("ascii")).hexdigest()

        with self._lock:
            if device_id in self._revoked_devices:
                raise PluginContractError("E_GRANT_REVOKED", f"Cannot rotate revoked device {device_id!r}")
            rec = self._devices.get(device_id)
            if rec is None or rec.revoked:
                raise PluginContractError("E_AUTH_REQUIRED", f"Unknown or revoked device {device_id!r}")
            backing = new_key_backing or rec.key_backing
            if backing not in VALID_KEY_BACKINGS:
                raise PluginContractError("E_BAD_MANIFEST", f"Invalid key_backing: {backing!r}")
            if backing == "secure_enclave" and not entitlement_verified:
                raise PluginContractError("E_GRANT_DENIED", "Secure Enclave backing requires entitlement")
            updated = PairedDeviceRecord(
                **{
                    **rec.to_dict(),
                    "algorithm": new_algorithm,
                    "public_key_pem": canonical_pem,
                    "key_fingerprint_sha256": fp,
                    "key_backing": backing,
                    "hardware_attested": bool(backing == "secure_enclave" and entitlement_verified),
                    "epoch": rec.epoch + 1,
                }
            )
            self._devices[device_id] = updated
            self._persist_locked()
            return updated

    def revoke_device(
        self,
        device_id: str,
        *,
        reason: str = "user_revoked",
        now: str | datetime | None = None,
    ) -> bool:
        now_iso = _iso_z(_utc_now(now))
        with self._lock:
            self._revoked_devices[device_id] = reason
            rec = self._devices.get(device_id)
            if rec is None:
                self._persist_locked()
                return False
            self._devices[device_id] = PairedDeviceRecord(
                **{
                    **rec.to_dict(),
                    "revoked": True,
                    "revocation_reason": reason,
                    "revoked_at": now_iso,
                }
            )
            self._persist_locked()
            return True

    def get_device(self, device_id: str) -> PairedDeviceRecord | None:
        with self._lock:
            return self._devices.get(device_id)


# --- MC06: TEE-Ready EvidenceEnvelope & AttestationVerifier ---


@dataclass(frozen=True)
class EvidenceEnvelope:
    """TEE-ready attestation evidence envelope for AMD SEV-SNP / Intel TDX / non-CVM hosts."""

    platform: str
    host_os: str
    nonce: str
    measurement: str
    tcb_version: str
    signer_key_id: str
    signer_algorithm: str
    report_signature: str
    peer_pubkey_fingerprint: str
    issued_at: str
    expires_at: str
    simulated: bool = False
    raw_report: dict[str, Any] = field(default_factory=dict)

    def canonical_report_bytes(self) -> bytes:
        body = {
            "schema": "mimi-tee-evidence/1",
            "platform": self.platform,
            "host_os": self.host_os,
            "nonce": self.nonce,
            "measurement": self.measurement,
            "tcb_version": self.tcb_version,
            "signer_key_id": self.signer_key_id,
            "peer_pubkey_fingerprint": self.peer_pubkey_fingerprint,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "simulated": self.simulated,
        }
        return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "host_os": self.host_os,
            "nonce": self.nonce,
            "measurement": self.measurement,
            "tcb_version": self.tcb_version,
            "signer_key_id": self.signer_key_id,
            "signer_algorithm": self.signer_algorithm,
            "report_signature": self.report_signature,
            "peer_pubkey_fingerprint": self.peer_pubkey_fingerprint,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "simulated": self.simulated,
            "raw_report": dict(self.raw_report),
        }


@dataclass(frozen=True)
class AttestationPolicy:
    """Verification policy for TEE EvidenceEnvelope."""

    expected_nonce: str
    allowed_measurements: frozenset[str]
    trusted_signing_keys: Mapping[str, tuple[str, str]]  # key_id -> (algorithm, pem)
    min_tcb_version: str | None = None
    expected_peer_pubkey_fingerprint: str | None = None
    require_hardware_cvm: bool = True
    max_age_seconds: int = 300


@dataclass(frozen=True)
class AttestationVerdict:
    """Result of TEE EvidenceEnvelope verification (never silently downgrades CVM failures)."""

    verified: bool
    security_tier: str
    platform: str
    failure_reason: str | None
    measurement: str
    peer_pubkey_fingerprint: str
    verified_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "security_tier": self.security_tier,
            "platform": self.platform,
            "failure_reason": self.failure_reason,
            "measurement": self.measurement,
            "peer_pubkey_fingerprint": self.peer_pubkey_fingerprint,
            "verified_at": self.verified_at,
        }


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    parts = [int(x) for x in re.findall(r"\d+", str(ver or ""))]
    return tuple(parts)


class AttestationVerifier:
    """Verifies TEE EvidenceEnvelopes and fails closed on any mismatch or non-CVM host."""

    def verify(
        self,
        envelope: EvidenceEnvelope,
        policy: AttestationPolicy,
        *,
        now: str | datetime | None = None,
        strict: bool = False,
    ) -> AttestationVerdict:
        now_dt = _utc_now(now)
        now_iso = _iso_z(now_dt)

        def _fail(reason: str) -> AttestationVerdict:
            if strict:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"TEE attestation rejected: {reason}",
                    details={"reason": reason, "platform": envelope.platform},
                )
            return AttestationVerdict(
                verified=False,
                security_tier="UNVERIFIED",
                platform=envelope.platform,
                failure_reason=reason,
                measurement=envelope.measurement,
                peer_pubkey_fingerprint=envelope.peer_pubkey_fingerprint,
                verified_at=now_iso,
            )

        if policy.require_hardware_cvm:
            if envelope.host_os.lower() != "linux" or envelope.platform not in VALID_CVM_PLATFORMS:
                return _fail("non_cvm_host_cannot_claim_hardware_cvm")
            if envelope.simulated:
                return _fail("simulated_evidence_rejected_for_hardware_cvm")

        if not envelope.nonce or envelope.nonce != policy.expected_nonce:
            return _fail("bad_nonce")

        issued_dt = _utc_now(envelope.issued_at)
        expires_dt = _utc_now(envelope.expires_at)
        if now_dt >= expires_dt:
            return _fail("expired_report")
        if (now_dt - issued_dt).total_seconds() > policy.max_age_seconds:
            return _fail("report_exceeds_max_age")

        if envelope.measurement not in policy.allowed_measurements:
            return _fail("wrong_measurement")

        if policy.min_tcb_version is not None:
            if _parse_version_tuple(envelope.tcb_version) < _parse_version_tuple(policy.min_tcb_version):
                return _fail("stale_tcb_version")

        if (
            policy.expected_peer_pubkey_fingerprint is not None
            and envelope.peer_pubkey_fingerprint != policy.expected_peer_pubkey_fingerprint
        ):
            return _fail("peer_pubkey_binding_mismatch")

        key_entry = policy.trusted_signing_keys.get(envelope.signer_key_id)
        if key_entry is None:
            return _fail("untrusted_signer_key")

        expected_alg, pem = key_entry
        if envelope.signer_algorithm != expected_alg:
            return _fail("signer_algorithm_mismatch")

        try:
            pub = _load_public_key(pem, expected_alg)
            sig_bytes = _b64u_decode(envelope.report_signature)
        except Exception:
            return _fail("malformed_signature_or_key")

        if not _verify_sig(pub, expected_alg, envelope.canonical_report_bytes(), sig_bytes):
            return _fail("invalid_report_signature")

        return AttestationVerdict(
            verified=True,
            security_tier="HARDWARE_CVM",
            platform=envelope.platform,
            failure_reason=None,
            measurement=envelope.measurement,
            peer_pubkey_fingerprint=envelope.peer_pubkey_fingerprint,
            verified_at=now_iso,
        )


def probe_live_cvm_host(*, os_override: str | None = None) -> dict[str, Any]:
    """Read-only probe for live AMD SEV-SNP / Intel TDX guest devices; reports WAIT_HOST when absent."""
    os_name = (os_override or platform.system()).strip().lower()
    if os_name != "linux":
        return {
            "status": "WAIT_HOST",
            "available": False,
            "platform": None,
            "host_os": os_name,
            "reason": "no_snp_or_tdx_hardware_on_non_linux_host",
        }
    sev_dev = Path("/dev/sev-guest").exists()
    tdx_dev = Path("/dev/tdx_guest").exists() or Path("/dev/tdx-guest").exists()
    if sev_dev:
        return {"status": "HOST_DEVICE_PRESENT", "available": True, "platform": "amd_sev_snp", "host_os": "linux"}
    if tdx_dev:
        return {"status": "HOST_DEVICE_PRESENT", "available": True, "platform": "intel_tdx", "host_os": "linux"}
    return {
        "status": "WAIT_HOST",
        "available": False,
        "platform": None,
        "host_os": "linux",
        "reason": "no_sev_or_tdx_guest_device",
    }
