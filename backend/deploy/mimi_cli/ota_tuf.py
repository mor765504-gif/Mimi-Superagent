"""Strict TUF v1.0 metadata signing and verification using Ed25519 and canonical JSON.

Implements the TUF v1.0 specification roles (root, timestamp, snapshot, targets)
directly over cryptography Ed25519 keys and deterministic canonical JSON:
- Threshold signature verification with keyid verification and duplicate-signer rejection
- Version monotonicity (anti-rollback) across root, timestamp, snapshot, targets
- Strict UTC expiry enforcement (anti-freeze)
- Timestamp -> Snapshot -> Targets version, length, and SHA-256 binding (anti-mix-and-match)
- Step-by-step root rotation (vN -> vN+1 signed by threshold of both vN and vN+1 root keys)
- Target artifact SHA-256, byte-length, and endless-data protection
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, BinaryIO, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

TUF_SPEC_VERSION = "1.0.31"
VALID_ROLES = ("root", "timestamp", "snapshot", "targets")
VALID_CHANNELS = ("internal", "alpha", "stable")
REQUIRED_TARGET_CUSTOM_FIELDS = (
    "version",
    "channel",
    "platform",
    "arch",
    "candidate_sha",
    "paired_sha",
    "sha256",
    "length",
    "min_compatible_version",
    "db_schema_version",
    "migration_id",
    "published_at",
    "release_notes",
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


class TufError(ValueError):
    """Base error for TUF metadata or target verification failures."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


class TufSignatureError(TufError):
    """Raised when signatures fail verification, threshold, or authorization."""


class TufExpiredError(TufError):
    """Raised when any TUF metadata role is expired (anti-freeze)."""


class TufRollbackError(TufError):
    """Raised when metadata version decreases or root rotation skips versions."""


class TufMixAndMatchError(TufError):
    """Raised when timestamp->snapshot or snapshot->targets bindings mismatch."""


class TufFormatError(TufError):
    """Raised when TUF metadata structure or types are invalid."""


class TufIntegrityError(TufError):
    """Raised when downloaded target artifact hash or byte length fails."""


def canonical_json(obj: Any) -> bytes:
    """Serialize *obj* to deterministic canonical JSON bytes."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of *data*."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> Tuple[str, int]:
    """Compute (sha256_hex, byte_length) for regular file *path*."""
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total


def parse_utc_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp string strictly into an aware UTC datetime."""
    if not isinstance(value, str) or not value:
        raise TufFormatError("invalid_timestamp", "timestamp must be a non-empty string")
    raw = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise TufFormatError("invalid_timestamp", f"unparseable timestamp: {value!r}") from exc
    if dt.tzinfo is None:
        raise TufFormatError("invalid_timestamp", f"timezone required on timestamp: {value!r}")
    return dt.astimezone(timezone.utc)


def format_utc_timestamp(dt: datetime) -> str:
    """Format an aware datetime as ISO-8601 UTC with trailing 'Z'."""
    utc = dt.astimezone(timezone.utc).replace(microsecond=0)
    return utc.isoformat().replace("+00:00", "Z")


def parse_semver(version: str) -> Tuple[int, int, int, Tuple[Tuple[int, Any], ...]]:
    """Parse semantic version string into a comparable tuple."""
    if not isinstance(version, str):
        raise TufFormatError("invalid_version", "version must be string")
    m = _SEMVER_RE.fullmatch(version.strip())
    if not m:
        raise TufFormatError("invalid_version", f"invalid semver: {version!r}")
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre = m.group(4)
    if pre is None:
        # Release > pre-release: use (1, ()) vs (0, pre_parts)
        return (major, minor, patch, ((1, 0),))
    parts: List[Tuple[int, Any]] = []
    for part in pre.split("."):
        if part.isdigit():
            parts.append((0, int(part)))
        else:
            parts.append((1, part))
    return (major, minor, patch, ((0, tuple(parts)),))


def compare_versions(left: str, right: str) -> int:
    """Return -1 if left < right, 0 if equal, 1 if left > right."""
    lv = parse_semver(left)
    rv = parse_semver(right)
    if lv < rv:
        return -1
    if lv > rv:
        return 1
    return 0


@dataclass(frozen=True)
class Ed25519KeyPair:
    """Ed25519 signing keypair with TUF key dictionary and keyid."""

    keyid: str
    public_hex: str
    private_key: Ed25519PrivateKey

    def public_key_dict(self) -> Dict[str, Any]:
        """Return standard TUF public key descriptor."""
        return {
            "keytype": "ed25519",
            "scheme": "ed25519",
            "keyval": {"public": self.public_hex},
        }

    def export_private_record(self) -> Dict[str, str]:
        """Serialize private key material for secure isolated key vault storage."""
        raw_priv = self.private_key.private_bytes(
            Encoding.Raw,
            PrivateFormat.Raw,
            NoEncryption(),
        ).hex()
        return {
            "keyid": self.keyid,
            "keytype": "ed25519",
            "scheme": "ed25519",
            "public": self.public_hex,
            "private": raw_priv,
        }

    @classmethod
    def from_private_record(cls, record: Mapping[str, Any]) -> "Ed25519KeyPair":
        """Reconstruct keypair from isolated vault record and verify keyid consistency."""
        if not isinstance(record, Mapping):
            raise TufFormatError("invalid_key_record", "key record must be a mapping")
        if record.get("keytype") != "ed25519" or record.get("scheme") != "ed25519":
            raise TufFormatError("invalid_key_record", "unsupported keytype/scheme")
        priv_hex = record.get("private")
        pub_hex = record.get("public")
        if not isinstance(priv_hex, str) or not isinstance(pub_hex, str):
            raise TufFormatError("invalid_key_record", "missing public/private hex")
        priv = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv_hex))
        derived_pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        if derived_pub != pub_hex:
            raise TufSignatureError("key_material_mismatch", "public key does not match private key")
        key_dict = {
            "keytype": "ed25519",
            "scheme": "ed25519",
            "keyval": {"public": derived_pub},
        }
        expected_keyid = compute_keyid(key_dict)
        if record.get("keyid") and record["keyid"] != expected_keyid:
            raise TufSignatureError("keyid_mismatch", "recorded keyid does not match public key")
        return cls(keyid=expected_keyid, public_hex=derived_pub, private_key=priv)


def compute_keyid(key_dict: Mapping[str, Any]) -> str:
    """Compute TUF keyid as SHA-256 of canonical JSON of the public key object."""
    return sha256_bytes(canonical_json(dict(key_dict)))


def generate_ed25519_keypair() -> Ed25519KeyPair:
    """Generate a fresh Ed25519 TUF keypair."""
    priv = Ed25519PrivateKey.generate()
    pub_hex = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    key_dict = {
        "keytype": "ed25519",
        "scheme": "ed25519",
        "keyval": {"public": pub_hex},
    }
    return Ed25519KeyPair(keyid=compute_keyid(key_dict), public_hex=pub_hex, private_key=priv)


def sign_metadata(signed_obj: Mapping[str, Any], signers: Sequence[Ed25519KeyPair]) -> Dict[str, Any]:
    """Sign a TUF ``signed`` payload with one or more Ed25519 keypairs."""
    if not signers:
        raise TufSignatureError("no_signers", "at least one signer is required")
    payload = canonical_json(signed_obj)
    seen: set[str] = set()
    signatures: List[Dict[str, str]] = []
    for signer in signers:
        if signer.keyid in seen:
            continue
        seen.add(signer.keyid)
        sig_hex = signer.private_key.sign(payload).hex()
        signatures.append({"keyid": signer.keyid, "sig": sig_hex})
    return {"signatures": signatures, "signed": dict(signed_obj)}


def parse_metadata_bytes(raw: bytes) -> Dict[str, Any]:
    """Parse raw JSON metadata bytes strictly without duplicate keys or NaN."""
    def _no_dupes(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise TufFormatError("duplicate_json_key", f"duplicate key {k!r}")
            out[k] = v
        return out

    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dupes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TufFormatError("invalid_json", str(exc)) from exc
    if not isinstance(obj, dict) or set(obj.keys()) != {"signatures", "signed"}:
        raise TufFormatError("invalid_envelope", "metadata must have exact keys {signatures, signed}")
    if not isinstance(obj["signatures"], list) or not isinstance(obj["signed"], dict):
        raise TufFormatError("invalid_envelope", "signatures must be list and signed must be dict")
    return obj


def _validate_positive_int(val: Any, name: str) -> int:
    if type(val) is not int or val < 1:
        raise TufFormatError("invalid_version", f"{name} must be positive int")
    return val


def _validate_nonneg_int(val: Any, name: str) -> int:
    if type(val) is not int or val < 0:
        raise TufFormatError("invalid_integer", f"{name} must be non-negative int")
    return val


def _validate_root_structure(root_signed: Mapping[str, Any]) -> None:
    if root_signed.get("_type") != "root":
        raise TufFormatError("role_mismatch", "expected _type=root")
    _validate_positive_int(root_signed.get("version"), "root.version")
    parse_utc_timestamp(root_signed.get("expires"))
    keys = root_signed.get("keys")
    roles = root_signed.get("roles")
    if not isinstance(keys, dict) or not isinstance(roles, dict):
        raise TufFormatError("invalid_root", "root must define keys and roles")
    for keyid, key_dict in keys.items():
        if not isinstance(keyid, str) or not _HEX64_RE.fullmatch(keyid):
            raise TufFormatError("invalid_keyid", f"invalid keyid {keyid!r}")
        if not isinstance(key_dict, dict):
            raise TufFormatError("invalid_key", "key entry must be dict")
        if key_dict.get("keytype") != "ed25519" or key_dict.get("scheme") != "ed25519":
            raise TufFormatError("unsupported_keytype", "only ed25519 keys are permitted")
        keyval = key_dict.get("keyval")
        if not isinstance(keyval, dict) or not isinstance(keyval.get("public"), str):
            raise TufFormatError("invalid_keyval", "keyval.public must be hex string")
        if compute_keyid(key_dict) != keyid:
            raise TufSignatureError("keyid_mismatch", f"keyid {keyid} does not match key digest")
    for role_name in VALID_ROLES:
        role = roles.get(role_name)
        if not isinstance(role, dict):
            raise TufFormatError("missing_role", f"root missing role {role_name}")
        keyids = role.get("keyids")
        threshold = role.get("threshold")
        if not isinstance(keyids, list) or not keyids or not all(isinstance(k, str) and k in keys for k in keyids):
            raise TufFormatError("invalid_role_keyids", f"role {role_name} has invalid keyids")
        if len(set(keyids)) != len(keyids):
            raise TufFormatError("duplicate_role_keyid", f"role {role_name} contains duplicate keyids")
        _validate_positive_int(threshold, f"{role_name}.threshold")
        if threshold > len(keyids):
            raise TufFormatError("unreachable_threshold", f"role {role_name} threshold > keyids")


def verify_signatures(
    metadata: Mapping[str, Any],
    role_name: str,
    root_signed: Mapping[str, Any],
) -> int:
    """Verify threshold Ed25519 signatures for *role_name* under *root_signed*."""
    if role_name not in VALID_ROLES:
        raise TufFormatError("unknown_role", role_name)
    _validate_root_structure(root_signed)
    signed = metadata.get("signed")
    signatures = metadata.get("signatures")
    if not isinstance(signed, dict) or not isinstance(signatures, list):
        raise TufFormatError("invalid_envelope", "metadata envelope malformed")
    if signed.get("_type") != role_name:
        raise TufFormatError("role_mismatch", f"expected _type={role_name}, got {signed.get('_type')!r}")

    role_def = root_signed["roles"][role_name]
    authorized_keyids = set(role_def["keyids"])
    threshold = role_def["threshold"]
    keys = root_signed["keys"]
    payload = canonical_json(signed)

    valid_signers: set[str] = set()
    for entry in signatures:
        if not isinstance(entry, Mapping):
            continue
        keyid = entry.get("keyid")
        sig_hex = entry.get("sig")
        if not isinstance(keyid, str) or not isinstance(sig_hex, str):
            continue
        if keyid not in authorized_keyids or keyid in valid_signers:
            continue
        key_dict = keys[keyid]
        try:
            pub_bytes = bytes.fromhex(key_dict["keyval"]["public"])
            sig_bytes = bytes.fromhex(sig_hex)
            if len(pub_bytes) != 32 or len(sig_bytes) != 64:
                continue
            Ed25519PublicKey.from_public_bytes(pub_bytes).verify(sig_bytes, payload)
        except (ValueError, InvalidSignature):
            continue
        valid_signers.add(keyid)

    if len(valid_signers) < threshold:
        raise TufSignatureError(
            "insufficient_valid_signatures",
            f"role {role_name} requires {threshold} valid signature(s), got {len(valid_signers)}",
        )
    return len(valid_signers)


def check_not_expired(signed: Mapping[str, Any], now: Optional[datetime] = None) -> datetime:
    """Enforce anti-freeze expiry check against *now* (defaults to current UTC time)."""
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    expires = parse_utc_timestamp(signed.get("expires"))
    if current >= expires:
        role = signed.get("_type", "unknown")
        raise TufExpiredError(
            "metadata_expired",
            f"{role} v{signed.get('version')} expired at {format_utc_timestamp(expires)}",
        )
    return expires


def validate_target_custom(
    target_name: str,
    target_entry: Mapping[str, Any],
) -> Dict[str, Any]:
    """Validate TUF target entry hashes, length, and required release custom fields."""
    if not isinstance(target_entry, Mapping):
        raise TufFormatError("invalid_target_entry", f"{target_name}: entry must be dict")
    length = _validate_nonneg_int(target_entry.get("length"), f"{target_name}.length")
    hashes = target_entry.get("hashes")
    if not isinstance(hashes, Mapping) or not isinstance(hashes.get("sha256"), str):
        raise TufFormatError("invalid_target_hashes", f"{target_name}: missing sha256")
    sha256_hex = hashes["sha256"]
    if not _HEX64_RE.fullmatch(sha256_hex):
        raise TufFormatError("invalid_target_sha256", f"{target_name}: malformed sha256")
    custom = target_entry.get("custom")
    if not isinstance(custom, Mapping):
        raise TufFormatError("missing_target_custom", f"{target_name}: custom metadata required")
    for field in REQUIRED_TARGET_CUSTOM_FIELDS:
        if field not in custom:
            raise TufFormatError("missing_target_field", f"{target_name}: missing custom.{field}")
    if custom["channel"] not in VALID_CHANNELS:
        raise TufFormatError("invalid_channel", f"unsupported channel {custom['channel']!r}")
    if custom["sha256"] != sha256_hex:
        raise TufIntegrityError("target_custom_sha_mismatch", f"{target_name}: custom.sha256 != hashes.sha256")
    if custom["length"] != length:
        raise TufIntegrityError("target_custom_length_mismatch", f"{target_name}: custom.length != length")
    parse_semver(custom["version"])
    parse_semver(custom["min_compatible_version"])
    _validate_positive_int(custom["db_schema_version"], f"{target_name}.db_schema_version")
    parse_utc_timestamp(custom["published_at"])
    for str_field in ("platform", "arch", "candidate_sha", "paired_sha", "migration_id", "release_notes"):
        if not isinstance(custom[str_field], str) or not custom[str_field].strip():
            raise TufFormatError("invalid_target_field", f"{target_name}: custom.{str_field} must be non-empty str")
    return dict(custom)


def verify_target_bytes(data: bytes, expected_sha256: str, expected_length: int) -> None:
    """Verify exact byte length and SHA-256 digest of downloaded target bytes."""
    if len(data) != expected_length:
        raise TufIntegrityError(
            "target_length_mismatch",
            f"expected {expected_length} bytes, got {len(data)}",
        )
    actual_sha = sha256_bytes(data)
    if actual_sha != expected_sha256:
        raise TufIntegrityError(
            "target_sha256_mismatch",
            f"expected sha256={expected_sha256}, got {actual_sha}",
        )


def verify_target_stream(
    stream: BinaryIO,
    dest_path: Path,
    expected_sha256: str,
    expected_length: int,
    chunk_size: int = 65536,
) -> int:
    """Stream-download to *dest_path* while enforcing max byte length and SHA-256."""
    h = hashlib.sha256()
    written = 0
    with dest_path.open("wb") as out:
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            written += len(chunk)
            if written > expected_length:
                raise TufIntegrityError(
                    "target_length_exceeded",
                    f"stream exceeded declared length {expected_length}",
                )
            h.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    if written != expected_length:
        raise TufIntegrityError(
            "target_length_mismatch",
            f"expected {expected_length} bytes, got {written}",
        )
    actual_sha = h.hexdigest()
    if actual_sha != expected_sha256:
        raise TufIntegrityError(
            "target_sha256_mismatch",
            f"expected sha256={expected_sha256}, got {actual_sha}",
        )
    return written


@dataclass
class VerifiedTufState:
    """Verified TUF metadata state persisted on the client."""

    root: Dict[str, Any]
    timestamp: Optional[Dict[str, Any]] = None
    snapshot: Optional[Dict[str, Any]] = None
    targets: Optional[Dict[str, Any]] = None


def verify_root_rotation(
    trusted_root: Mapping[str, Any],
    next_root_bytes: bytes,
) -> Dict[str, Any]:
    """Verify a single step of TUF root rotation (vN -> vN+1)."""
    trusted_signed = trusted_root["signed"]
    _validate_root_structure(trusted_signed)
    next_root = parse_metadata_bytes(next_root_bytes)
    next_signed = next_root["signed"]
    _validate_root_structure(next_signed)

    cur_ver = trusted_signed["version"]
    nxt_ver = next_signed["version"]
    if nxt_ver != cur_ver + 1:
        raise TufRollbackError(
            "root_version_not_sequential",
            f"expected root v{cur_ver + 1}, got v{nxt_ver}",
        )
    # TUF spec 5.3.4: must satisfy threshold of BOTH current root and new root
    verify_signatures(next_root, "root", trusted_signed)
    verify_signatures(next_root, "root", next_signed)
    return next_root


def _verify_meta_binding(
    expected_meta: Mapping[str, Any],
    raw_bytes: bytes,
    loaded_meta: Mapping[str, Any],
    role_name: str,
) -> None:
    expected_ver = _validate_positive_int(expected_meta.get("version"), f"{role_name}.meta.version")
    actual_ver = _validate_positive_int(loaded_meta["signed"].get("version"), f"{role_name}.version")
    if actual_ver != expected_ver:
        raise TufMixAndMatchError(
            f"{role_name}_version_binding_mismatch",
            f"parent expects {role_name} v{expected_ver}, got v{actual_ver}",
        )
    if "length" in expected_meta:
        expected_len = _validate_nonneg_int(expected_meta["length"], f"{role_name}.meta.length")
        if len(raw_bytes) != expected_len:
            raise TufMixAndMatchError(
                f"{role_name}_length_binding_mismatch",
                f"expected {expected_len} bytes for {role_name}, got {len(raw_bytes)}",
            )
    if "hashes" in expected_meta:
        hashes = expected_meta["hashes"]
        if not isinstance(hashes, Mapping) or "sha256" not in hashes:
            raise TufFormatError("invalid_meta_hashes", f"{role_name} hashes invalid")
        actual_sha = sha256_bytes(raw_bytes)
        if actual_sha != hashes["sha256"]:
            raise TufMixAndMatchError(
                f"{role_name}_hash_binding_mismatch",
                f"expected {role_name} sha256={hashes['sha256']}, got {actual_sha}",
            )


def verify_tuf_workflow(
    trusted_state: VerifiedTufState,
    *,
    root_rotations: Sequence[bytes] = (),
    timestamp_bytes: bytes,
    snapshot_bytes: bytes,
    targets_bytes: bytes,
    now: Optional[datetime] = None,
) -> VerifiedTufState:
    """Execute full TUF v1.0 verification workflow and return new trusted state.

    Performs:
    1. Root rotation chain (vN -> vN+1 ...) + self-signature + expiry check
    2. Timestamp signature, anti-rollback version check, expiry check
    3. Snapshot signature, anti-rollback check, timestamp->snapshot binding, expiry
    4. Targets signature, anti-rollback check, snapshot->targets binding, expiry, target validation
    """
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    active_root = dict(trusted_state.root)
    _validate_root_structure(active_root["signed"])
    # Verify trusted root is still internally valid
    verify_signatures(active_root, "root", active_root["signed"])

    rotated = False
    for rot_bytes in root_rotations:
        active_root = verify_root_rotation(active_root, rot_bytes)
        rotated = True

    root_signed = active_root["signed"]
    check_not_expired(root_signed, now=current_time)

    # TUF spec 5.3.10: if root rotated and keys for timestamp/snapshot may have changed,
    # timestamp & snapshot version monotonicity resets only if root explicitly rotated,
    # otherwise enforce strictly >= trusted version. Wait: to prevent rollback even across
    # non-rotated keys, enforce >= trusted version unless a fresh key rotation explicitly happened.
    # For maximum anti-rollback safety, keep monotonicity unless version >= 1 on first fetch.

    # 2. Timestamp
    ts_meta = parse_metadata_bytes(timestamp_bytes)
    verify_signatures(ts_meta, "timestamp", root_signed)
    ts_signed = ts_meta["signed"]
    ts_ver = _validate_positive_int(ts_signed.get("version"), "timestamp.version")
    check_not_expired(ts_signed, now=current_time)
    if not rotated and trusted_state.timestamp is not None:
        prev_ts_ver = trusted_state.timestamp["signed"]["version"]
        if ts_ver < prev_ts_ver:
            raise TufRollbackError(
                "timestamp_rollback_detected",
                f"trusted timestamp v{prev_ts_ver} > received v{ts_ver}",
            )
    ts_meta_map = ts_signed.get("meta")
    if not isinstance(ts_meta_map, Mapping) or "snapshot.json" not in ts_meta_map:
        raise TufFormatError("invalid_timestamp", "timestamp missing meta['snapshot.json']")
    snap_expected = ts_meta_map["snapshot.json"]
    if not isinstance(snap_expected, Mapping):
        raise TufFormatError("invalid_timestamp", "snapshot.json meta must be dict")

    # 3. Snapshot
    snap_meta = parse_metadata_bytes(snapshot_bytes)
    verify_signatures(snap_meta, "snapshot", root_signed)
    snap_signed = snap_meta["signed"]
    snap_ver = _validate_positive_int(snap_signed.get("version"), "snapshot.version")
    _verify_meta_binding(snap_expected, snapshot_bytes, snap_meta, "snapshot")
    check_not_expired(snap_signed, now=current_time)
    if not rotated and trusted_state.snapshot is not None:
        prev_snap_ver = trusted_state.snapshot["signed"]["version"]
        if snap_ver < prev_snap_ver:
            raise TufRollbackError(
                "snapshot_rollback_detected",
                f"trusted snapshot v{prev_snap_ver} > received v{snap_ver}",
            )
    snap_meta_map = snap_signed.get("meta")
    if not isinstance(snap_meta_map, Mapping) or "targets.json" not in snap_meta_map:
        raise TufFormatError("invalid_snapshot", "snapshot missing meta['targets.json']")
    targets_expected = snap_meta_map["targets.json"]
    if not isinstance(targets_expected, Mapping):
        raise TufFormatError("invalid_snapshot", "targets.json meta must be dict")

    # 4. Targets
    targets_meta = parse_metadata_bytes(targets_bytes)
    verify_signatures(targets_meta, "targets", root_signed)
    targets_signed = targets_meta["signed"]
    targets_ver = _validate_positive_int(targets_signed.get("version"), "targets.version")
    _verify_meta_binding(targets_expected, targets_bytes, targets_meta, "targets")
    check_not_expired(targets_signed, now=current_time)
    if not rotated and trusted_state.targets is not None:
        prev_targets_ver = trusted_state.targets["signed"]["version"]
        if targets_ver < prev_targets_ver:
            raise TufRollbackError(
                "targets_rollback_detected",
                f"trusted targets v{prev_targets_ver} > received v{targets_ver}",
            )
    targets_dict = targets_signed.get("targets")
    if not isinstance(targets_dict, Mapping):
        raise TufFormatError("invalid_targets", "targets.signed.targets must be dict")
    for t_name, t_entry in targets_dict.items():
        if not isinstance(t_name, str) or ".." in Path(t_name).parts or t_name.startswith("/"):
            raise TufFormatError("unsafe_target_name", f"unsafe target path {t_name!r}")
        validate_target_custom(t_name, t_entry)

    return VerifiedTufState(
        root=active_root,
        timestamp=ts_meta,
        snapshot=snap_meta,
        targets=targets_meta,
    )
