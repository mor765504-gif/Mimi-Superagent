"""MC03: Workspace AEAD Envelope Encryption, Atomic Migration/Rollback, & Plaintext Leak Scanner.

Security invariants:
- Workspace data is encrypted using AES-256-GCM with AAD strictly bound to
  `profile_id|workspace_id|format_version` (cross-profile or cross-workspace ciphertext
  substitution fails AEAD tag verification).
- Workspace DEKs are wrapped/unwrapped via KEK stored in MimiVault / KeychainBackend.
- Fail-closed when workspace is locked (`E_WORKSPACE_LOCKED`): DEK material is wiped from
  active memory and any encrypt/decrypt call refuses immediately.
- Atomic plaintext-to-encrypted migration writes a durable pre-mutation journal and staging
  backups so crash/interruption mid-migration rolls back cleanly with zero data loss.
- Plaintext leak scanner inspects workspace, SQLite `.sqlite`/`.db` + `-wal`/`-shm`/`-journal`,
  temp, log, backup, and export directories for unencrypted secrets or SQLite plaintext leaks.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
from typing import Any, Mapping, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from adapters.plugin_gateway.contracts import PluginContractError, contains_secret_literal
from .vault import KeychainBackend, MimiVault

FORMAT_VERSION = "mimi-ws-aead/1"
ENVELOPE_MAGIC = b"MIMIWS1\x00"
MIGRATION_JOURNAL_NAME = ".mimi-migration.journal.json"
MIGRATION_BACKUP_DIR = ".mimi-migration-backup"

_SQLITE_HEADER = b"SQLite format 3\x00"


def build_workspace_aad(
    profile_id: str,
    workspace_id: str,
    format_version: str = FORMAT_VERSION,
) -> bytes:
    """Build canonical AEAD AAD bound to `profile_id|workspace_id|format_version`."""
    for label, val in (("profile_id", profile_id), ("workspace_id", workspace_id), ("format_version", format_version)):
        if not isinstance(val, str) or not val.strip() or "|" in val or "\x00" in val:
            raise PluginContractError("E_BAD_MANIFEST", f"Invalid {label} for workspace AAD")
    return f"{profile_id}|{workspace_id}|{format_version}".encode("utf-8")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class WrappedDEKRecord:
    """KEK-wrapped DEK metadata (never contains raw DEK or KEK)."""

    profile_id: str
    workspace_id: str
    format_version: str
    key_version: int
    wrap_nonce_b64: str
    wrapped_dek_b64: str
    vault_handle: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "workspace_id": self.workspace_id,
            "format_version": self.format_version,
            "key_version": self.key_version,
            "wrap_nonce_b64": self.wrap_nonce_b64,
            "wrapped_dek_b64": self.wrapped_dek_b64,
            "vault_handle": self.vault_handle,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WrappedDEKRecord":
        return cls(
            profile_id=str(data["profile_id"]),
            workspace_id=str(data["workspace_id"]),
            format_version=str(data["format_version"]),
            key_version=int(data["key_version"]),
            wrap_nonce_b64=str(data["wrap_nonce_b64"]),
            wrapped_dek_b64=str(data["wrapped_dek_b64"]),
            vault_handle=data.get("vault_handle"),
        )


@dataclass(frozen=True)
class LeakFinding:
    area: str
    path: str
    reason: str
    matched_rule: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "area": self.area,
            "path": self.path,
            "reason": self.reason,
            "matched_rule": self.matched_rule,
        }


@dataclass(frozen=True)
class LeakScanReport:
    clean: bool
    scanned_files: int
    checked_areas: tuple[str, ...]
    findings: tuple[LeakFinding, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "clean": self.clean,
            "scanned_files": self.scanned_files,
            "checked_areas": list(self.checked_areas),
            "findings": [f.to_dict() for f in self.findings],
        }


class WorkspaceCryptoManager:
    """Workspace-level AEAD envelope encryption manager with KEK wrapping, lock/unlock, and migration."""

    def __init__(
        self,
        *,
        profile_id: str,
        workspace_id: str,
        workspace_dir: str | Path,
        vault: MimiVault | None = None,
        keychain_backend: KeychainBackend | None = None,
        kek_service: str = "ai.mimi.workspace.kek",
        format_version: str = FORMAT_VERSION,
    ) -> None:
        self.profile_id = profile_id
        self.workspace_id = workspace_id
        self.workspace_dir = Path(workspace_dir)
        self.format_version = format_version
        self._aad = build_workspace_aad(profile_id, workspace_id, format_version)
        self._vault = vault or MimiVault(backend=keychain_backend)
        self._kek_service = kek_service
        self._kek_account = f"{profile_id}:{workspace_id}"
        self._lock = threading.RLock()
        self._dek: bytearray | None = None
        self._key_version = 1
        self._manifest_path = self.workspace_dir / ".mimi-workspace-key.json"
        self._wrapped_record: WrappedDEKRecord | None = None

    @property
    def is_unlocked(self) -> bool:
        with self._lock:
            return self._dek is not None

    def _require_unlocked_dek_locked(self) -> bytes:
        if self._dek is None:
            raise PluginContractError(
                "E_AUTH_REQUIRED",
                f"Workspace {self.workspace_id!r} for profile {self.profile_id!r} is locked",
                details={"reason": "workspace_locked", "workspace_id": self.workspace_id, "profile_id": self.profile_id},
            )
        return bytes(self._dek)

    def _get_or_create_kek_bytes(self) -> bytes:
        return self._vault.get_or_create_workspace_kek(
            profile_id=self.profile_id,
            workspace_id=self.workspace_id,
            service_name=self._kek_service,
        )

    def initialize_and_unlock(self) -> WrappedDEKRecord:
        """Create (or load) wrapped workspace DEK via Vault/Keychain KEK and unlock in memory."""
        with self._lock:
            self.workspace_dir.mkdir(parents=True, exist_ok=True)
            if self._manifest_path.is_file():
                return self.unlock()

            kek = self._get_or_create_kek_bytes()
            dek = secrets.token_bytes(32)
            wrap_nonce = secrets.token_bytes(12)
            wrapped_dek = AESGCM(kek).encrypt(wrap_nonce, dek, self._aad)
            rec = WrappedDEKRecord(
                profile_id=self.profile_id,
                workspace_id=self.workspace_id,
                format_version=self.format_version,
                key_version=self._key_version,
                wrap_nonce_b64=base64.b64encode(wrap_nonce).decode("ascii"),
                wrapped_dek_b64=base64.b64encode(wrapped_dek).decode("ascii"),
                vault_handle=f"vault://workspace-kek/{self.profile_id}.{self.workspace_id}",
            )
            _atomic_write_bytes(
                self._manifest_path,
                json.dumps(rec.to_dict(), indent=2, sort_keys=True).encode("utf-8"),
            )
            self._wrapped_record = rec
            self._dek = bytearray(dek)
            return rec

    def unlock(self) -> WrappedDEKRecord:
        """Unwrap DEK from Vault/Keychain KEK using bound workspace AAD."""
        with self._lock:
            if not self._manifest_path.is_file():
                raise PluginContractError("E_AUTH_REQUIRED", "Workspace key manifest not initialized")
            raw = json.loads(self._manifest_path.read_text(encoding="utf-8"))
            rec = WrappedDEKRecord.from_dict(raw)
            if (rec.profile_id, rec.workspace_id, rec.format_version) != (
                self.profile_id,
                self.workspace_id,
                self.format_version,
            ):
                raise PluginContractError("E_GRANT_DENIED", "Workspace key manifest scope mismatch")

            kek = self._vault.load_workspace_kek(
                profile_id=self.profile_id,
                workspace_id=self.workspace_id,
                service_name=self._kek_service,
            )
            if kek is None:
                raise PluginContractError("E_AUTH_REQUIRED", "Workspace KEK missing from Vault/Keychain")
            try:
                dek = AESGCM(kek).decrypt(
                    base64.b64decode(rec.wrap_nonce_b64),
                    base64.b64decode(rec.wrapped_dek_b64),
                    self._aad,
                )
            except InvalidTag as exc:
                raise PluginContractError("E_GRANT_DENIED", "Workspace DEK unwrap AEAD verification failed") from exc

            self._wrapped_record = rec
            self._key_version = rec.key_version
            self._dek = bytearray(dek)
            return rec

    def lock(self) -> None:
        """Wipe in-memory DEK bytes and fail closed until explicitly unlocked."""
        with self._lock:
            if self._dek is not None:
                for i in range(len(self._dek)):
                    self._dek[i] = 0
                self._dek = None

    def export_recovery_bundle(self, recovery_passkey: bytes) -> dict[str, str]:
        """Wrap current DEK with a user-held 32-byte recovery key for legitimate user recovery."""
        if len(recovery_passkey) != 32:
            raise PluginContractError("E_BAD_MANIFEST", "Recovery key must be 32 bytes")
        with self._lock:
            dek = self._require_unlocked_dek_locked()
            nonce = secrets.token_bytes(12)
            ct = AESGCM(recovery_passkey).encrypt(nonce, dek, self._aad + b"|recovery")
            return {
                "profile_id": self.profile_id,
                "workspace_id": self.workspace_id,
                "format_version": self.format_version,
                "nonce_b64": base64.b64encode(nonce).decode("ascii"),
                "wrapped_dek_b64": base64.b64encode(ct).decode("ascii"),
            }

    def recover_with_bundle(self, bundle: Mapping[str, Any], recovery_passkey: bytes) -> WrappedDEKRecord:
        """Recover workspace DEK from user recovery bundle and re-wrap under current Vault/Keychain KEK."""
        if len(recovery_passkey) != 32:
            raise PluginContractError("E_BAD_MANIFEST", "Recovery key must be 32 bytes")
        with self._lock:
            try:
                dek = AESGCM(recovery_passkey).decrypt(
                    base64.b64decode(str(bundle["nonce_b64"])),
                    base64.b64decode(str(bundle["wrapped_dek_b64"])),
                    self._aad + b"|recovery",
                )
            except InvalidTag as exc:
                raise PluginContractError("E_GRANT_DENIED", "Invalid workspace recovery key or bundle") from exc
            kek = self._get_or_create_kek_bytes()
            wrap_nonce = secrets.token_bytes(12)
            wrapped_dek = AESGCM(kek).encrypt(wrap_nonce, dek, self._aad)
            self._key_version += 1
            rec = WrappedDEKRecord(
                profile_id=self.profile_id,
                workspace_id=self.workspace_id,
                format_version=self.format_version,
                key_version=self._key_version,
                wrap_nonce_b64=base64.b64encode(wrap_nonce).decode("ascii"),
                wrapped_dek_b64=base64.b64encode(wrapped_dek).decode("ascii"),
                vault_handle=f"vault://workspace-kek/{self.profile_id}.{self.workspace_id}",
            )
            self.workspace_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(
                self._manifest_path,
                json.dumps(rec.to_dict(), indent=2, sort_keys=True).encode("utf-8"),
            )
            self._wrapped_record = rec
            self._dek = bytearray(dek)
            return rec

    def encrypt_bytes(self, plaintext: bytes) -> bytes:
        with self._lock:
            dek = self._require_unlocked_dek_locked()
            nonce = secrets.token_bytes(12)
            ct = AESGCM(dek).encrypt(nonce, plaintext, self._aad)
            return ENVELOPE_MAGIC + nonce + ct

    def decrypt_bytes(self, envelope: bytes) -> bytes:
        with self._lock:
            dek = self._require_unlocked_dek_locked()
            if not isinstance(envelope, (bytes, bytearray)) or len(envelope) < len(ENVELOPE_MAGIC) + 12 + 16:
                raise PluginContractError("E_BAD_MANIFEST", "Malformed encrypted workspace envelope")
            if not envelope.startswith(ENVELOPE_MAGIC):
                raise PluginContractError("E_BAD_MANIFEST", "Invalid encrypted workspace envelope magic")
            nonce = bytes(envelope[len(ENVELOPE_MAGIC):len(ENVELOPE_MAGIC) + 12])
            ct = bytes(envelope[len(ENVELOPE_MAGIC) + 12:])
            try:
                return AESGCM(dek).decrypt(nonce, ct, self._aad)
            except InvalidTag as exc:
                raise PluginContractError("E_GRANT_DENIED", "Workspace AEAD authentication failed") from exc

    def write_encrypted_file(self, relative_path: str, data: bytes | str) -> Path:
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        target = self._resolve_workspace_child(relative_path)
        sealed = self.encrypt_bytes(raw)
        _atomic_write_bytes(target, sealed)
        return target

    def read_encrypted_file(self, relative_path: str) -> bytes:
        target = self._resolve_workspace_child(relative_path)
        return self.decrypt_bytes(target.read_bytes())

    def _resolve_workspace_child(self, relative_path: str) -> Path:
        rel = Path(relative_path)
        if not relative_path or rel.is_absolute() or ".." in rel.parts:
            raise PluginContractError("E_BAD_MANIFEST", f"Unsafe workspace relative path: {relative_path!r}")
        root = self.workspace_dir.resolve()
        candidate = (root / rel).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise PluginContractError("E_GRANT_DENIED", "Workspace path escape rejected") from exc
        return candidate

    def migrate_plaintext_workspace(
        self,
        *,
        crash_after_files: int | None = None,
    ) -> dict[str, Any]:
        """Atomically encrypt existing plaintext files in `workspace_dir` with rollback on crash."""
        with self._lock:
            self._require_unlocked_dek_locked()
            root = self.workspace_dir.resolve()
            journal_path = root / MIGRATION_JOURNAL_NAME
            backup_dir = root / MIGRATION_BACKUP_DIR
            if journal_path.is_file():
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    "Incomplete migration journal exists; recover or rollback first",
                    details={"reason": "migration_in_progress"},
                )

            targets: list[Path] = []
            for p in sorted(root.rglob("*")):
                if not p.is_file() or p.is_symlink():
                    continue
                if p.name in (MIGRATION_JOURNAL_NAME, ".mimi-workspace-key.json") or MIGRATION_BACKUP_DIR in p.parts:
                    continue
                if p.name.endswith(".mimienc") or p.name.endswith(".tmp"):
                    continue
                raw = p.read_bytes()
                if raw.startswith(ENVELOPE_MAGIC):
                    continue
                targets.append(p)

            journal = {
                "state": "in_progress",
                "profile_id": self.profile_id,
                "workspace_id": self.workspace_id,
                "files": [
                    {
                        "rel": str(p.relative_to(root)),
                        "encrypted_rel": str(p.relative_to(root)) + ".mimienc",
                        "backup_rel": str(p.relative_to(root)),
                    }
                    for p in targets
                ],
            }
            backup_dir.mkdir(parents=True, exist_ok=True)
            for item in journal["files"]:
                src = root / item["rel"]
                bak = backup_dir / item["backup_rel"]
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, bak)

            _atomic_write_bytes(journal_path, json.dumps(journal, indent=2, sort_keys=True).encode("utf-8"))

            migrated_count = 0
            for idx, item in enumerate(journal["files"]):
                if crash_after_files is not None and idx >= crash_after_files:
                    raise RuntimeError(f"simulated_migration_crash_after_{idx}_files")
                src = root / item["rel"]
                enc = root / item["encrypted_rel"]
                plaintext = src.read_bytes()
                sealed = self.encrypt_bytes(plaintext)
                _atomic_write_bytes(enc, sealed)
                # Verify newly written encrypted file decrypts cleanly before unlinking plaintext.
                if self.decrypt_bytes(enc.read_bytes()) != plaintext:
                    raise RuntimeError("migration_decrypt_verification_failed")
                src.unlink()
                migrated_count += 1

            shutil.rmtree(backup_dir, ignore_errors=True)
            journal_path.unlink(missing_ok=True)
            return {"status": "migrated", "migrated_files": migrated_count}

    def rollback_interrupted_migration(self) -> dict[str, Any]:
        """Restore original plaintext files from backup and remove partial `.mimienc` artifacts."""
        with self._lock:
            root = self.workspace_dir.resolve()
            journal_path = root / MIGRATION_JOURNAL_NAME
            backup_dir = root / MIGRATION_BACKUP_DIR
            if not journal_path.is_file():
                return {"status": "no_pending_migration", "restored_files": 0}
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
            restored = 0
            for item in journal.get("files") or []:
                src = root / item["rel"]
                enc = root / item["encrypted_rel"]
                bak = backup_dir / item["backup_rel"]
                if bak.is_file():
                    src.parent.mkdir(parents=True, exist_ok=True)
                    _atomic_write_bytes(src, bak.read_bytes())
                    restored += 1
                enc.unlink(missing_ok=True)
            for tmp in root.rglob("*.tmp"):
                tmp.unlink(missing_ok=True)
            shutil.rmtree(backup_dir, ignore_errors=True)
            journal_path.unlink(missing_ok=True)
            return {"status": "rolled_back", "restored_files": restored}


def scan_plaintext_leaks(
    *,
    directories: Mapping[str, str | Path],
    canary_secrets: Sequence[str] = (),
    require_encrypted_workspace: bool = True,
) -> LeakScanReport:
    """Scan workspace, SQLite WAL/SHM/journal, temp, log, backup, and export dirs for plaintext leaks."""
    findings: list[LeakFinding] = []
    scanned = 0
    checked_areas = tuple(sorted(directories.keys()))
    canaries = [c for c in canary_secrets if isinstance(c, str) and len(c) >= 4]

    for area, raw_dir in sorted(directories.items()):
        base = Path(raw_dir)
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if path.name in (MIGRATION_JOURNAL_NAME, ".mimi-workspace-key.json") or MIGRATION_BACKUP_DIR in path.parts:
                continue
            scanned += 1
            data = path.read_bytes()

            if data.startswith(ENVELOPE_MAGIC):
                # Encrypted envelope: ensure no canary leaked into ciphertext header/raw bytes anyway
                for canary in canaries:
                    if canary.encode("utf-8") in data:
                        findings.append(LeakFinding(area, str(path), "canary_found_in_encrypted_file", "canary"))
                continue

            # Check unencrypted SQLite database or WAL/journal sidecars
            low_name = path.name.lower()
            if data.startswith(_SQLITE_HEADER) or low_name.endswith(("-wal", "-shm", "-journal", ".sqlite", ".sqlite3", ".db")):
                findings.append(
                    LeakFinding(area, str(path), "unencrypted_sqlite_or_wal_artifact", "sqlite_plaintext")
                )

            text = data.decode("utf-8", errors="ignore")
            for canary in canaries:
                if canary in text:
                    findings.append(LeakFinding(area, str(path), "plaintext_canary_secret_leaked", "canary"))
            if contains_secret_literal(text):
                findings.append(LeakFinding(area, str(path), "secret_literal_pattern_detected", "secret_literal"))
            elif require_encrypted_workspace and area == "workspace" and not path.name.endswith(".mimienc"):
                findings.append(LeakFinding(area, str(path), "unencrypted_file_in_workspace", "unencrypted_workspace"))

    return LeakScanReport(
        clean=len(findings) == 0,
        scanned_files=scanned,
        checked_areas=checked_areas,
        findings=tuple(findings),
    )
