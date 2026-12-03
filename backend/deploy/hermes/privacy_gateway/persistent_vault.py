"""PG07: AEAD + HMAC-authenticated persistent privacy vault with scope/lineage/generation isolation."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import stat
from threading import RLock
import time
from typing import Any, Callable, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .gateway import LABEL, PREFIX, PrivacyRefusal, SECRET_LABELS


_FORMAT_VERSION = 1


def _validate_scope_component(name: str, value: str) -> str:
    if not isinstance(value, str) or not value or "|" in value or "\x00" in value:
        raise PrivacyRefusal(f"invalid host scope")
    return value


def _scope_aad(principal: str, profile: str, account: str) -> bytes:
    p = _validate_scope_component("principal", principal)
    pr = _validate_scope_component("profile", profile)
    a = _validate_scope_component("account", account)
    return f"mimi-pv1|{p}|{pr}|{a}".encode("utf-8")


def _scope_id(aad: bytes) -> str:
    return hashlib.sha256(aad).hexdigest()[:32]


def _ensure_private_dir(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.exists():
        info = resolved.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise PrivacyRefusal("insecure privacy vault directory")
        if info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise PrivacyRefusal("insecure privacy vault directory permissions")
        return resolved
    resolved.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(resolved, 0o700)
    info = resolved.lstat()
    if info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise PrivacyRefusal("insecure privacy vault directory permissions")
    return resolved


def _verify_private_file(path: Path) -> None:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise PrivacyRefusal("insecure privacy vault file")
    if info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise PrivacyRefusal("insecure privacy vault file permissions")


def _atomic_write_private(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_or_create_master_key(key_file: Path) -> bytes:
    if key_file.exists():
        _verify_private_file(key_file)
        raw = key_file.read_bytes()
        if len(raw) != 32:
            raise PrivacyRefusal("corrupt privacy vault key")
        return raw
    key = secrets.token_bytes(32)
    _atomic_write_private(key_file, key)
    return key


class PersistentVault:
    """Encrypted, authenticated, scope-isolated persistent token vault (`0o600`).

    Protects placeholder mappings across turns, worker processes, and restarts without
    writing plaintext PII or raw keys to logs, reports, or non-private files.
    """

    def __init__(
        self,
        vault_dir: Path | str,
        *,
        master_key: bytes | None = None,
        key_file: Path | str | None = None,
        max_entries: int = 4096,
        clock: Callable[[], float] | None = None,
    ):
        if type(max_entries) is not int or max_entries < 1:
            raise PrivacyRefusal("invalid vault bound")
        self.vault_dir = _ensure_private_dir(Path(vault_dir))
        self.max_entries = max_entries
        self._clock = clock or time.time
        self._lock = RLock()
        if master_key is not None:
            if not isinstance(master_key, (bytes, bytearray)) or len(master_key) != 32:
                raise PrivacyRefusal("invalid privacy vault master key")
            self._master_key = bytes(master_key)
        else:
            kf = Path(key_file).expanduser().resolve() if key_file is not None else (self.vault_dir / ".vault.key")
            _ensure_private_dir(kf.parent)
            self._master_key = _load_or_create_master_key(kf)

    def _derive_keys(self, aad: bytes) -> tuple[bytes, bytes]:
        salt = hashlib.sha256(aad).digest()
        enc_key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"mimi-privacy-vault-enc-v1",
        ).derive(self._master_key)
        mac_key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"mimi-privacy-vault-mac-v1",
        ).derive(self._master_key)
        return enc_key, mac_key

    def _paths(self, aad: bytes) -> tuple[Path, Path]:
        sid = _scope_id(aad)
        return self.vault_dir / f"{sid}.pvault", self.vault_dir / f"{sid}.lock"

    @contextmanager
    def _locked_scope(self, aad: bytes):
        vault_path, lock_path = self._paths(aad)
        with self._lock:
            if lock_path.exists():
                _verify_private_file(lock_path)
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            try:
                os.fchmod(fd, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    yield vault_path
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _read_state_locked(self, vault_path: Path, aad: bytes, *, now: float) -> dict[str, Any]:
        if not vault_path.exists():
            return {
                "v": _FORMAT_VERSION,
                "min_valid_generation": 0,
                "revoked": False,
                "expires_at": None,
                "entries": {},
            }
        _verify_private_file(vault_path)
        try:
            envelope = json.loads(vault_path.read_bytes().decode("utf-8"))
        except Exception:
            raise PrivacyRefusal("corrupt or unauthenticated privacy vault") from None
        if (
            not isinstance(envelope, dict)
            or envelope.get("v") != _FORMAT_VERSION
            or envelope.get("scope_id") != _scope_id(aad)
        ):
            raise PrivacyRefusal("corrupt or mismatched privacy vault")
        try:
            nonce = base64.b64decode(envelope["nonce_b64"], validate=True)
            ciphertext = base64.b64decode(envelope["ciphertext_b64"], validate=True)
            mac = base64.b64decode(envelope["hmac_b64"], validate=True)
        except Exception:
            raise PrivacyRefusal("corrupt or unauthenticated privacy vault") from None
        if len(nonce) != 12:
            raise PrivacyRefusal("corrupt or unauthenticated privacy vault")
        enc_key, mac_key = self._derive_keys(aad)
        expected_mac = hmac.new(mac_key, aad + b"|" + nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected_mac):
            raise PrivacyRefusal("corrupt or unauthenticated privacy vault")
        try:
            plaintext = AESGCM(enc_key).decrypt(nonce, ciphertext, aad)
            state = json.loads(plaintext.decode("utf-8"))
        except (InvalidTag, ValueError, UnicodeDecodeError):
            raise PrivacyRefusal("corrupt or unauthenticated privacy vault") from None
        if not isinstance(state, dict) or not isinstance(state.get("entries"), dict):
            raise PrivacyRefusal("corrupt or unauthenticated privacy vault")
        if state.get("revoked"):
            raise PrivacyRefusal("inactive or revoked scope")
        exp = state.get("expires_at")
        if exp is not None and now >= float(exp):
            raise PrivacyRefusal("expired privacy vault")
        return state

    def _write_state_locked(self, vault_path: Path, aad: bytes, state: dict[str, Any]) -> None:
        enc_key, mac_key = self._derive_keys(aad)
        nonce = secrets.token_bytes(12)
        plaintext = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ciphertext = AESGCM(enc_key).encrypt(nonce, plaintext, aad)
        mac = hmac.new(mac_key, aad + b"|" + nonce + ciphertext, hashlib.sha256).digest()
        envelope = {
            "v": _FORMAT_VERSION,
            "scope_id": _scope_id(aad),
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
            "hmac_b64": base64.b64encode(mac).decode("ascii"),
        }
        _atomic_write_private(vault_path, json.dumps(envelope, sort_keys=True).encode("utf-8"))

    def check_scope(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        generation: int,
    ) -> dict[str, Any]:
        if type(generation) is not int or generation < 0:
            raise PrivacyRefusal("invalid host scope")
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            state = self._read_state_locked(vault_path, aad, now=now)
            if generation < int(state.get("min_valid_generation", 0)):
                raise PrivacyRefusal("inactive or revoked scope")
            return {
                "min_valid_generation": int(state.get("min_valid_generation", 0)),
                "entry_count": len(state["entries"]),
                "expires_at": state.get("expires_at"),
            }

    def issue(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        label: str,
        value: str,
        lineage: str,
        generation: int,
        ttl_seconds: float | None = None,
    ) -> str:
        if type(generation) is not int or generation < 0:
            raise PrivacyRefusal("invalid host scope")
        _validate_scope_component("lineage", lineage)
        if not isinstance(value, str) or not value or PREFIX in value or not LABEL.fullmatch(label) or label in SECRET_LABELS:
            raise PrivacyRefusal("unsupported sensitive value")
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            state = self._read_state_locked(vault_path, aad, now=now)
            min_gen = int(state.get("min_valid_generation", 0))
            if generation < min_gen:
                raise PrivacyRefusal("inactive or revoked scope")
            entries: dict[str, dict[str, Any]] = state["entries"]
            for tok, rec in entries.items():
                rec_exp = rec.get("expires_at")
                if rec_exp is not None and now >= float(rec_exp):
                    continue
                if int(rec.get("generation", 0)) < min_gen:
                    continue
                if rec.get("value") == value and rec.get("label") == label:
                    return tok
            active_count = sum(
                1 for rec in entries.values()
                if (rec.get("expires_at") is None or now < float(rec["expires_at"]))
                and int(rec.get("generation", 0)) >= min_gen
            )
            if active_count >= self.max_entries:
                raise PrivacyRefusal("vault capacity exhausted")
            token = f"{PREFIX}{label}:{secrets.token_hex(16)}>>"
            while token in entries:
                token = f"{PREFIX}{label}:{secrets.token_hex(16)}>>"
            entry_exp = (now + float(ttl_seconds)) if ttl_seconds is not None else None
            entries[token] = {
                "label": label,
                "value": value,
                "lineage": lineage,
                "generation": generation,
                "expires_at": entry_exp,
            }
            if ttl_seconds is not None:
                vault_exp = state.get("expires_at")
                state["expires_at"] = max(float(vault_exp), entry_exp) if vault_exp is not None else entry_exp
            self._write_state_locked(vault_path, aad, state)
            return token

    def has_token(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        token: str,
        generation: int,
    ) -> bool:
        if type(generation) is not int or generation < 0:
            raise PrivacyRefusal("invalid host scope")
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            state = self._read_state_locked(vault_path, aad, now=now)
            min_gen = int(state.get("min_valid_generation", 0))
            if generation < min_gen:
                raise PrivacyRefusal("inactive or revoked scope")
            rec = state["entries"].get(token)
            if not isinstance(rec, dict):
                return False
            if int(rec.get("generation", 0)) < min_gen:
                return False
            rec_exp = rec.get("expires_at")
            if rec_exp is not None and now >= float(rec_exp):
                return False
            return True

    def token_label(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        token: str,
        generation: int,
    ) -> str | None:
        if type(generation) is not int or generation < 0:
            raise PrivacyRefusal("invalid host scope")
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            state = self._read_state_locked(vault_path, aad, now=now)
            min_gen = int(state.get("min_valid_generation", 0))
            if generation < min_gen:
                raise PrivacyRefusal("inactive or revoked scope")
            rec = state["entries"].get(token)
            if not isinstance(rec, dict):
                return None
            if int(rec.get("generation", 0)) < min_gen:
                return None
            rec_exp = rec.get("expires_at")
            if rec_exp is not None and now >= float(rec_exp):
                return None
            return str(rec.get("label"))

    def resolve(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        token: str,
        generation: int,
        allow: Callable[[str, str], bool],
        lineage: str | None = None,
        require_lineage: bool = False,
    ) -> str:
        if type(generation) is not int or generation < 0:
            raise PrivacyRefusal("invalid host scope")
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            state = self._read_state_locked(vault_path, aad, now=now)
            min_gen = int(state.get("min_valid_generation", 0))
            if generation < min_gen:
                raise PrivacyRefusal("inactive or revoked scope")
            rec = state["entries"].get(token)
            if not isinstance(rec, dict):
                raise PrivacyRefusal("placeholder not authorized")
            if int(rec.get("generation", 0)) < min_gen:
                raise PrivacyRefusal("inactive or revoked scope")
            rec_exp = rec.get("expires_at")
            if rec_exp is not None and now >= float(rec_exp):
                raise PrivacyRefusal("expired privacy vault entry")
            if require_lineage and rec.get("lineage") != lineage:
                raise PrivacyRefusal("placeholder lineage mismatch")
            label = str(rec["label"])
            if allow(token, label) is not True:
                raise PrivacyRefusal("placeholder not authorized")
            return str(rec["value"])

    def active_items(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        generation: int,
    ) -> tuple[tuple[str, str], ...]:
        """Return active (label, value) pairs solely for intra-scope masking consistency and wire auditing."""
        if type(generation) is not int or generation < 0:
            raise PrivacyRefusal("invalid host scope")
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            state = self._read_state_locked(vault_path, aad, now=now)
            min_gen = int(state.get("min_valid_generation", 0))
            if generation < min_gen:
                raise PrivacyRefusal("inactive or revoked scope")
            items: list[tuple[str, str]] = []
            for rec in state["entries"].values():
                if int(rec.get("generation", 0)) < min_gen:
                    continue
                rec_exp = rec.get("expires_at")
                if rec_exp is not None and now >= float(rec_exp):
                    continue
                lbl = rec.get("label")
                val = rec.get("value")
                if isinstance(lbl, str) and isinstance(val, str) and val:
                    items.append((lbl, val))
            return tuple(items)

    def active_values(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        generation: int,
    ) -> tuple[str, ...]:
        """Return active plaintext values in memory solely for outbound wire leak auditing."""
        return tuple(val for _lbl, val in self.active_items(principal, profile, account, generation=generation))

    def revoke(
        self,
        principal: str,
        profile: str,
        account: str,
        *,
        min_generation: int | None = None,
    ) -> None:
        aad = _scope_aad(principal, profile, account)
        now = float(self._clock())
        with self._locked_scope(aad) as vault_path:
            if not vault_path.exists():
                state = {
                    "v": _FORMAT_VERSION,
                    "min_valid_generation": 0,
                    "revoked": False,
                    "expires_at": None,
                    "entries": {},
                }
            else:
                try:
                    state = self._read_state_locked(vault_path, aad, now=now)
                except PrivacyRefusal as exc:
                    if "inactive or revoked" in str(exc) or "expired" in str(exc):
                        state = {
                            "v": _FORMAT_VERSION,
                            "min_valid_generation": 0,
                            "revoked": True,
                            "expires_at": None,
                            "entries": {},
                        }
                    else:
                        raise
            if min_generation is None:
                state["revoked"] = True
                state["entries"] = {}
            else:
                if type(min_generation) is not int or min_generation < 0:
                    raise PrivacyRefusal("invalid host scope")
                new_min = max(int(state.get("min_valid_generation", 0)), min_generation)
                state["min_valid_generation"] = new_min
                state["entries"] = {
                    tok: rec
                    for tok, rec in state["entries"].items()
                    if int(rec.get("generation", 0)) >= new_min
                }
            self._write_state_locked(vault_path, aad, state)

    def delete_scope(self, principal: str, profile: str, account: str) -> bool:
        aad = _scope_aad(principal, profile, account)
        with self._locked_scope(aad) as vault_path:
            existed = vault_path.exists()
            if existed:
                _verify_private_file(vault_path)
                vault_path.unlink()
            return existed

    def verify_no_plaintext_leak(self, forbidden_values: Sequence[str]) -> list[str]:
        """Audit all persisted vault files on disk to prove zero plaintext or key leakage."""
        leaks: list[str] = []
        for path in sorted(self.vault_dir.glob("*.pvault")):
            raw = path.read_text(encoding="utf-8", errors="replace")
            for val in forbidden_values:
                if val and val in raw:
                    leaks.append(f"{path.name}:contains_forbidden_value")
        return leaks
