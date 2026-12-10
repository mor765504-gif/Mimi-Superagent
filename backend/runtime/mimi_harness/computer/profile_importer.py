"""Lightweight One-Shot Browser Profile Importer (MIT Cookie Migrator + OpenCookie design).

Scope boundaries (locked):
- One-shot migration on VM first launch + manual re-import trigger.
- Per-site explicit domain authorization (`allowed_domains` whitelist).
- Encrypted authenticated transfer envelope into Playwright Persistent Context
  (`storage_state.json` + IndexedDB snapshot).
- NO Browser Use framework, NO extra daemon/service, NO continuous background sync.
- Explicit honesty notice: cookie/storage migration != full profile clone;
  device-bound login sessions may still require re-authentication inside the VM.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import time
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import urlsplit


def _domain_matches(host_or_domain: str, allowed_domains: Sequence[str]) -> bool:
    clean = host_or_domain.strip().lower().lstrip(".")
    if "://" in clean:
        clean = (urlsplit(clean).hostname or "").lower()
    for allowed in allowed_domains:
        a = allowed.strip().lower().lstrip(".")
        if clean == a or clean.endswith("." + a):
            return True
    return False


def _xor_keystream(data: bytes, key: bytes, nonce: bytes) -> bytes:
    """Deterministic SHA-256 CTR keystream (stdlib-only, paired with HMAC-SHA256 Encrypt-then-MAC)."""
    out = bytearray(len(data))
    counter = 0
    pos = 0
    while pos < len(data):
        block = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        take = min(len(block), len(data) - pos)
        for i in range(take):
            out[pos + i] = data[pos + i] ^ block[i]
        pos += take
        counter += 1
    return bytes(out)


@dataclass(frozen=True)
class BrowserStateBundle:
    source_browser: str  # "chrome" | "edge" | "brave"
    profile_name: str
    allowed_domains: tuple[str, ...]
    cookies: tuple[dict[str, Any], ...] = ()
    local_storage: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    indexed_db: Mapping[str, Any] = field(default_factory=dict)
    exported_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class EncryptedTransferEnvelope:
    version: str
    nonce_b64: str
    ciphertext_b64: str
    mac_hex: str
    allowed_domains: tuple[str, ...]
    created_at: float


class ProfileImporter:
    """One-shot per-site browser state migrator into VM Playwright Persistent Context."""

    DEVICE_BOUND_NOTICE = (
        "Cookie/LocalStorage/IndexedDB migration is not a full browser profile clone; "
        "device-bound or hardware-attested sessions may still require re-authentication in the VM."
    )

    def __init__(
        self,
        vm_profile_dir: str | Path,
        *,
        remote_sync_fn: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
    ) -> None:
        self.vm_profile_dir = Path(vm_profile_dir).expanduser().resolve()
        self.vm_profile_dir.mkdir(parents=True, exist_ok=True)
        self._remote_sync_fn = remote_sync_fn
        self._state_marker = self.vm_profile_dir / "mimi_profile_import_meta.json"
        self._storage_state_path = self.vm_profile_dir / "storage_state.json"
        self._indexeddb_path = self.vm_profile_dir / "indexeddb_snapshot.json"

    def needs_first_launch_prompt(self) -> bool:
        return not self._state_marker.is_file()

    def filter_for_authorized_sites(
        self,
        bundle: BrowserStateBundle,
        allowed_domains: Sequence[str],
    ) -> BrowserStateBundle:
        """Strictly strip every cookie/origin outside the user's per-site authorization whitelist."""
        if not allowed_domains:
            raise ValueError("allowed_domains_whitelist_required")
        norm_domains = tuple(sorted({d.strip().lower().lstrip(".") for d in allowed_domains if d.strip()}))
        filtered_cookies = tuple(
            dict(c)
            for c in bundle.cookies
            if isinstance(c, Mapping) and _domain_matches(str(c.get("domain") or ""), norm_domains)
        )
        filtered_ls = {
            origin: dict(kv)
            for origin, kv in bundle.local_storage.items()
            if _domain_matches(origin, norm_domains)
        }
        filtered_idb = {
            origin: data
            for origin, data in bundle.indexed_db.items()
            if _domain_matches(origin, norm_domains)
        }
        return BrowserStateBundle(
            source_browser=bundle.source_browser,
            profile_name=bundle.profile_name,
            allowed_domains=norm_domains,
            cookies=filtered_cookies,
            local_storage=filtered_ls,
            indexed_db=filtered_idb,
            exported_at=bundle.exported_at,
        )

    def encrypt_bundle(self, bundle: BrowserStateBundle, transfer_key: bytes) -> EncryptedTransferEnvelope:
        if len(transfer_key) < 32:
            raise ValueError("transfer_key_must_be_at_least_32_bytes")
        plaintext = json.dumps(
            {
                "source_browser": bundle.source_browser,
                "profile_name": bundle.profile_name,
                "allowed_domains": list(bundle.allowed_domains),
                "cookies": list(bundle.cookies),
                "local_storage": {k: dict(v) for k, v in bundle.local_storage.items()},
                "indexed_db": dict(bundle.indexed_db),
                "exported_at": bundle.exported_at,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        nonce = secrets.token_bytes(16)
        enc_key = hashlib.sha256(transfer_key + b":enc").digest()
        mac_key = hashlib.sha256(transfer_key + b":mac").digest()
        ciphertext = _xor_keystream(plaintext, enc_key, nonce)
        mac = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).hexdigest()
        return EncryptedTransferEnvelope(
            version="mimi-cookie-xfer/1",
            nonce_b64=base64.b64encode(nonce).decode("ascii"),
            ciphertext_b64=base64.b64encode(ciphertext).decode("ascii"),
            mac_hex=mac,
            allowed_domains=bundle.allowed_domains,
            created_at=time.time(),
        )

    def decrypt_envelope(self, envelope: EncryptedTransferEnvelope, transfer_key: bytes) -> BrowserStateBundle:
        nonce = base64.b64decode(envelope.nonce_b64)
        ciphertext = base64.b64decode(envelope.ciphertext_b64)
        enc_key = hashlib.sha256(transfer_key + b":enc").digest()
        mac_key = hashlib.sha256(transfer_key + b":mac").digest()
        expected_mac = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_mac, envelope.mac_hex):
            raise ValueError("encrypted_transfer_mac_verification_failed")
        plaintext = _xor_keystream(ciphertext, enc_key, nonce)
        data = json.loads(plaintext.decode("utf-8"))
        return BrowserStateBundle(
            source_browser=data["source_browser"],
            profile_name=data["profile_name"],
            allowed_domains=tuple(data["allowed_domains"]),
            cookies=tuple(data["cookies"]),
            local_storage=data["local_storage"],
            indexed_db=data["indexed_db"],
            exported_at=float(data["exported_at"]),
        )

    def import_into_vm_context(
        self,
        envelope: EncryptedTransferEnvelope,
        transfer_key: bytes,
    ) -> dict[str, Any]:
        """Decrypt and materialize Playwright storage_state.json + IndexedDB snapshot privately (0o600)."""
        bundle = self.decrypt_envelope(envelope, transfer_key)
        origins = [
            {
                "origin": origin,
                "localStorage": [{"name": k, "value": v} for k, v in kv.items()],
            }
            for origin, kv in bundle.local_storage.items()
        ]
        playwright_storage_state = {
            "cookies": list(bundle.cookies),
            "origins": origins,
        }
        self._write_private_json(self._storage_state_path, playwright_storage_state)
        if bundle.indexed_db:
            self._write_private_json(self._indexeddb_path, dict(bundle.indexed_db))

        remote_synced = False
        if self._remote_sync_fn is not None:
            sync_res = self._remote_sync_fn({
                "storage_state": playwright_storage_state,
                "indexed_db": dict(bundle.indexed_db),
            })
            remote_synced = bool((sync_res or {}).get("ok", True))

        meta = {
            "imported_at": time.time(),
            "source_browser": bundle.source_browser,
            "profile_name": bundle.profile_name,
            "allowed_domains": list(bundle.allowed_domains),
            "cookie_count": len(bundle.cookies),
            "local_storage_origins": len(origins),
            "indexed_db_origins": len(bundle.indexed_db),
            "continuous_sync": False,
            "remote_synced": remote_synced,
            "notice": self.DEVICE_BOUND_NOTICE,
        }
        self._write_private_json(self._state_marker, meta)
        return meta

    @staticmethod
    def _write_private_json(path: Path, obj: Any) -> None:
        raw = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
        fd = os.open(str(tmp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, path)
            os.chmod(path, 0o600)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
