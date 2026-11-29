"""Signed TUF repository publisher with isolated offline root keys and rollout controls.

Implements U01 and U02:
- Builds signed TUF repository bundles (root, timestamp, snapshot, targets) from paired
  dual-repo release artifacts (`candidate_sha`, `paired_sha`).
- Offline root keys live strictly outside `repo_dir`, logs, and client payloads; normal
  release/channel operations only load online signing keys.
- Supports channels (`internal`, `alpha`, `stable`), signed publish, channel promotion,
  percentage/allowlist rollout, pause/halt, resume, release revocation, and root key rotation.
- Enforces admin authentication (SHA-256 token verification, constant-time compare),
  append-only audit logging (secret-scrubbed), request idempotency, and exclusive file locking.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, FrozenSet, Iterator, List, Mapping, Optional, Sequence, Tuple

from .ota_tuf import (
    TUF_SPEC_VERSION,
    VALID_CHANNELS,
    Ed25519KeyPair,
    TufError,
    canonical_json,
    format_utc_timestamp,
    generate_ed25519_keypair,
    parse_metadata_bytes,
    parse_semver,
    sha256_bytes,
    sha256_file,
    sign_metadata,
)

CHANNEL_ORDER = {"internal": 0, "alpha": 1, "stable": 2}
DEFAULT_EXPIRY_DAYS = {
    "root": 365,
    "targets": 90,
    "snapshot": 30,
    "timestamp": 7,
}


class OtaPublisherError(ValueError):
    """Error raised by the OTA TUF publisher."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


class OtaAuthError(OtaPublisherError):
    """Raised when admin authentication or authorization fails."""


class OtaIdempotencyConflictError(OtaPublisherError):
    """Raised when an idempotency key is reused with different parameters."""


@dataclass(frozen=True)
class AdminPrincipal:
    """Authorized release administrator with SHA-256 hashed credential and scopes."""

    actor: str
    token_sha256: str
    scopes: FrozenSet[str]


class AdminAuthRegistry:
    """Constant-time credential verifier for publisher administrative operations."""

    def __init__(self, principals: Optional[Sequence[AdminPrincipal]] = None) -> None:
        self._principals: Dict[str, AdminPrincipal] = {}
        if principals:
            for p in principals:
                self._principals[p.actor] = p

    @classmethod
    def hash_token(cls, raw_token: str) -> str:
        """Hash a raw admin token with SHA-256 for storage."""
        if not isinstance(raw_token, str) or not raw_token:
            raise OtaAuthError("invalid_token_format", "token must be a non-empty string")
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    def register(self, actor: str, raw_token: str, scopes: Sequence[str]) -> None:
        """Register an administrator with raw token (only SHA-256 digest is retained)."""
        if not isinstance(actor, str) or not actor.strip():
            raise OtaAuthError("invalid_actor", "actor must be non-empty")
        self._principals[actor] = AdminPrincipal(
            actor=actor,
            token_sha256=self.hash_token(raw_token),
            scopes=frozenset(scopes),
        )

    def authenticate(self, actor: str, raw_token: str, required_scope: str) -> AdminPrincipal:
        """Authenticate *actor* with *raw_token* and verify *required_scope*."""
        principal = self._principals.get(actor)
        if principal is None or not isinstance(raw_token, str) or not raw_token:
            raise OtaAuthError("admin_auth_failed", f"unauthorized actor {actor!r}")
        presented = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(presented, principal.token_sha256):
            raise OtaAuthError("admin_auth_failed", f"invalid credential for {actor!r}")
        if required_scope not in principal.scopes and "*" not in principal.scopes:
            raise OtaAuthError(
                "admin_scope_denied",
                f"actor {actor!r} lacks scope {required_scope!r}",
            )
        return principal


def _atomic_write_bytes(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _ensure_isolated_dirs(
    repo_dir: Path,
    state_dir: Path,
    offline_keys_dir: Path,
    online_keys_dir: Path,
) -> None:
    repo = repo_dir.resolve()
    state = state_dir.resolve()
    offline = offline_keys_dir.resolve()
    online = online_keys_dir.resolve()
    for name, sensitive in (
        ("state_dir", state),
        ("offline_keys_dir", offline),
        ("online_keys_dir", online),
    ):
        if sensitive == repo or sensitive.is_relative_to(repo) or repo.is_relative_to(sensitive):
            raise OtaPublisherError(
                "key_isolation_violation",
                f"{name} ({sensitive}) must be strictly outside repo_dir ({repo})",
            )
    if offline == online or offline.is_relative_to(online) or online.is_relative_to(offline):
        raise OtaPublisherError(
            "key_isolation_violation",
            "offline_keys_dir and online_keys_dir must be strictly isolated",
        )


def _save_role_keys(directory: Path, role: str, pairs: Sequence[Ed25519KeyPair]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    records = [p.export_private_record() for p in pairs]
    _atomic_write_bytes(
        directory / f"{role}.keys.json",
        canonical_json({"role": role, "keys": records}),
        mode=0o600,
    )


def _load_role_keys(directory: Path, role: str) -> List[Ed25519KeyPair]:
    path = directory / f"{role}.keys.json"
    if not path.is_file():
        raise OtaPublisherError("missing_signing_keys", f"missing key file for role {role!r}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("role") != role or not isinstance(data.get("keys"), list) or not data["keys"]:
        raise OtaPublisherError("invalid_signing_keys", f"corrupted key file for role {role!r}")
    return [Ed25519KeyPair.from_private_record(item) for item in data["keys"]]


def _target_name(channel: str, platform: str, arch: str, version: str, filename: str) -> str:
    clean_file = Path(filename).name
    return f"{channel}/{platform}-{arch}/{version}/{clean_file}"


class OtaPublisher:
    """TUF v1.0 release repository publisher with strict key isolation and auditability."""

    def __init__(
        self,
        *,
        repo_dir: Path,
        state_dir: Path,
        offline_keys_dir: Path,
        online_keys_dir: Path,
        auth_registry: AdminAuthRegistry,
        expiry_days: Optional[Mapping[str, int]] = None,
    ) -> None:
        self.repo_dir = Path(repo_dir).resolve()
        self.state_dir = Path(state_dir).resolve()
        self.offline_keys_dir = Path(offline_keys_dir).resolve()
        self.online_keys_dir = Path(online_keys_dir).resolve()
        _ensure_isolated_dirs(
            self.repo_dir,
            self.state_dir,
            self.offline_keys_dir,
            self.online_keys_dir,
        )
        self.auth_registry = auth_registry
        self.expiry_days = dict(DEFAULT_EXPIRY_DAYS)
        if expiry_days:
            self.expiry_days.update(expiry_days)
        self.metadata_dir = self.repo_dir / "metadata"
        self.targets_dir = self.repo_dir / "targets"
        self.audit_log_path = self.state_dir / "audit.jsonl"
        self.idempotency_path = self.state_dir / "idempotency.json"
        self.lock_path = self.state_dir / "publisher.lock"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)

    @contextmanager
    def _publisher_lock(self) -> Iterator[None]:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _append_audit(
        self,
        *,
        actor: str,
        action: str,
        idempotency_key: Optional[str],
        outcome: str,
        details: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> None:
        ts = format_utc_timestamp(now or datetime.now(timezone.utc))
        clean_details: Dict[str, Any] = {}
        if details:
            for k, v in details.items():
                if any(s in k.lower() for s in ("private", "secret", "token", "password")):
                    continue
                clean_details[k] = v
        entry = {
            "timestamp": ts,
            "actor": actor,
            "action": action,
            "idempotency_key": idempotency_key,
            "outcome": outcome,
            "details": clean_details,
        }
        line = canonical_json(entry).decode("utf-8") + "\n"
        fd = os.open(self.audit_log_path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _load_idempotency(self) -> Dict[str, Any]:
        if not self.idempotency_path.is_file():
            return {}
        return json.loads(self.idempotency_path.read_text(encoding="utf-8"))

    def _save_idempotency(self, ledger: Mapping[str, Any]) -> None:
        _atomic_write_bytes(self.idempotency_path, canonical_json(ledger), mode=0o600)

    def _check_idempotency(
        self,
        action: str,
        idempotency_key: str,
        request_params: Mapping[str, Any],
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise OtaPublisherError("invalid_idempotency_key", "idempotency_key must be non-empty")
        req_hash = sha256_bytes(canonical_json({"action": action, "params": request_params}))
        ledger = self._load_idempotency()
        existing = ledger.get(idempotency_key)
        if existing is not None:
            if existing.get("request_hash") != req_hash:
                raise OtaIdempotencyConflictError(
                    "idempotency_conflict",
                    f"idempotency_key {idempotency_key!r} already used for different parameters",
                )
            cached = dict(existing["response"])
            cached["idempotent_replay"] = True
            return req_hash, cached
        return req_hash, None

    def _record_idempotency(
        self,
        idempotency_key: str,
        req_hash: str,
        response: Mapping[str, Any],
    ) -> None:
        ledger = self._load_idempotency()
        ledger[idempotency_key] = {
            "request_hash": req_hash,
            "response": dict(response),
        }
        self._save_idempotency(ledger)

    def _authorize_and_run(
        self,
        *,
        actor: str,
        token: str,
        required_scope: str,
        action: str,
        idempotency_key: str,
        request_params: Mapping[str, Any],
        now: Optional[datetime],
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        try:
            self.auth_registry.authenticate(actor, token, required_scope)
        except OtaAuthError as exc:
            self._append_audit(
                actor=actor,
                action=action,
                idempotency_key=idempotency_key,
                outcome="denied",
                details={"reason": exc.code},
                now=now,
            )
            raise
        req_hash, cached = self._check_idempotency(action, idempotency_key, request_params)
        if cached is not None:
            self._append_audit(
                actor=actor,
                action=action,
                idempotency_key=idempotency_key,
                outcome="idempotent_replay",
                details={"action": action},
                now=now,
            )
            return None, cached
        return req_hash, None

    def _expiry(self, role: str, now: datetime) -> str:
        days = self.expiry_days[role]
        return format_utc_timestamp(now + timedelta(days=days))

    def _read_metadata(self, filename: str) -> Dict[str, Any]:
        path = self.metadata_dir / filename
        if not path.is_file():
            raise OtaPublisherError("repo_not_initialized", f"missing {filename}")
        return parse_metadata_bytes(path.read_bytes())

    def _write_metadata(self, filename: str, metadata: Mapping[str, Any]) -> bytes:
        raw = canonical_json(metadata)
        _atomic_write_bytes(self.metadata_dir / filename, raw, mode=0o644)
        return raw

    def _resign_online_chain(
        self,
        *,
        targets_map: Mapping[str, Any],
        targets_version: int,
        now: datetime,
        channel_policies: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, int]:
        """Sign and write targets.json -> snapshot.json -> timestamp.json using ONLY online keys."""
        targets_keys = _load_role_keys(self.online_keys_dir, "targets")
        snapshot_keys = _load_role_keys(self.online_keys_dir, "snapshot")
        timestamp_keys = _load_role_keys(self.online_keys_dir, "timestamp")

        targets_signed: Dict[str, Any] = {
            "_type": "targets",
            "spec_version": TUF_SPEC_VERSION,
            "version": targets_version,
            "expires": self._expiry("targets", now),
            "targets": dict(targets_map),
        }
        if channel_policies is not None:
            targets_signed["x_mimi_channels"] = dict(channel_policies)

        targets_meta = sign_metadata(targets_signed, targets_keys)
        targets_bytes = self._write_metadata("targets.json", targets_meta)

        prev_snap = self._read_metadata("snapshot.json") if (self.metadata_dir / "snapshot.json").is_file() else None
        snap_version = (prev_snap["signed"]["version"] + 1) if prev_snap else 1
        snap_signed = {
            "_type": "snapshot",
            "spec_version": TUF_SPEC_VERSION,
            "version": snap_version,
            "expires": self._expiry("snapshot", now),
            "meta": {
                "targets.json": {
                    "version": targets_version,
                    "length": len(targets_bytes),
                    "hashes": {"sha256": sha256_bytes(targets_bytes)},
                }
            },
        }
        snap_meta = sign_metadata(snap_signed, snapshot_keys)
        snap_bytes = self._write_metadata("snapshot.json", snap_meta)

        prev_ts = self._read_metadata("timestamp.json") if (self.metadata_dir / "timestamp.json").is_file() else None
        ts_version = (prev_ts["signed"]["version"] + 1) if prev_ts else 1
        ts_signed = {
            "_type": "timestamp",
            "spec_version": TUF_SPEC_VERSION,
            "version": ts_version,
            "expires": self._expiry("timestamp", now),
            "meta": {
                "snapshot.json": {
                    "version": snap_version,
                    "length": len(snap_bytes),
                    "hashes": {"sha256": sha256_bytes(snap_bytes)},
                }
            },
        }
        ts_meta = sign_metadata(ts_signed, timestamp_keys)
        self._write_metadata("timestamp.json", ts_meta)
        return {
            "targets": targets_version,
            "snapshot": snap_version,
            "timestamp": ts_version,
        }

    def initialize_repo(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str = "init-repo",
        root_key_count: int = 1,
        root_threshold: int = 1,
        targets_key_count: int = 1,
        targets_threshold: int = 1,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Bootstrap offline root keys, online role keys, and initial v1 TUF metadata."""
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="repo:init",
                action="initialize_repo",
                idempotency_key=idempotency_key,
                request_params={
                    "root_key_count": root_key_count,
                    "root_threshold": root_threshold,
                    "targets_key_count": targets_key_count,
                    "targets_threshold": targets_threshold,
                },
                now=ts_now,
            )
            if cached is not None:
                return cached
            if (self.metadata_dir / "root.json").exists():
                raise OtaPublisherError("repo_already_initialized", "root.json already exists")

            root_pairs = [generate_ed25519_keypair() for _ in range(root_key_count)]
            targets_pairs = [generate_ed25519_keypair() for _ in range(targets_key_count)]
            snapshot_pairs = [generate_ed25519_keypair()]
            timestamp_pairs = [generate_ed25519_keypair()]

            _save_role_keys(self.offline_keys_dir, "root", root_pairs)
            _save_role_keys(self.online_keys_dir, "targets", targets_pairs)
            _save_role_keys(self.online_keys_dir, "snapshot", snapshot_pairs)
            _save_role_keys(self.online_keys_dir, "timestamp", timestamp_pairs)

            all_pairs = {
                "root": root_pairs,
                "targets": targets_pairs,
                "snapshot": snapshot_pairs,
                "timestamp": timestamp_pairs,
            }
            keys_dict: Dict[str, Any] = {}
            roles_dict: Dict[str, Any] = {}
            thresholds = {
                "root": root_threshold,
                "targets": targets_threshold,
                "snapshot": 1,
                "timestamp": 1,
            }
            for role, pairs in all_pairs.items():
                for p in pairs:
                    keys_dict[p.keyid] = p.public_key_dict()
                roles_dict[role] = {
                    "keyids": [p.keyid for p in pairs],
                    "threshold": thresholds[role],
                }

            root_signed = {
                "_type": "root",
                "spec_version": TUF_SPEC_VERSION,
                "version": 1,
                "expires": self._expiry("root", ts_now),
                "consistent_snapshot": False,
                "keys": keys_dict,
                "roles": roles_dict,
            }
            root_meta = sign_metadata(root_signed, root_pairs)
            self.metadata_dir.mkdir(parents=True, exist_ok=True)
            self.targets_dir.mkdir(parents=True, exist_ok=True)
            self._write_metadata("1.root.json", root_meta)
            self._write_metadata("root.json", root_meta)

            versions = self._resign_online_chain(
                targets_map={},
                targets_version=1,
                now=ts_now,
                channel_policies={ch: {"paused": False} for ch in VALID_CHANNELS},
            )
            result = {
                "status": "initialized",
                "root_version": 1,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action="initialize_repo",
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={"root_version": 1, "metadata_versions": versions},
                now=ts_now,
            )
            return result

    def publish_release(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        artifact_path: Path,
        version: str,
        channel: str,
        platform: str,
        arch: str,
        candidate_sha: str,
        paired_sha: str,
        min_compatible_version: str,
        db_schema_version: int,
        migration_id: str,
        release_notes: str,
        rollout_percentage: int = 100,
        allowlist: Sequence[str] = (),
        paused: bool = False,
        published_at: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Sign and publish a release artifact to *channel* without touching offline root keys."""
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        artifact = Path(artifact_path).resolve()
        if channel not in VALID_CHANNELS:
            raise OtaPublisherError("invalid_channel", f"unsupported channel {channel!r}")
        parse_semver(version)
        parse_semver(min_compatible_version)
        if not (0 <= rollout_percentage <= 100):
            raise OtaPublisherError("invalid_rollout_percentage", "rollout_percentage must be 0..100")
        if not artifact.is_file():
            raise OtaPublisherError("artifact_missing", f"artifact not found: {artifact}")
        if not candidate_sha.strip() or not paired_sha.strip():
            raise OtaPublisherError("invalid_paired_sha", "candidate_sha and paired_sha are required")

        artifact_sha, artifact_len = sha256_file(artifact)
        t_name = _target_name(channel, platform, arch, version, artifact.name)
        pub_at = published_at or format_utc_timestamp(ts_now)

        req_params = {
            "target_name": t_name,
            "sha256": artifact_sha,
            "length": artifact_len,
            "version": version,
            "channel": channel,
            "platform": platform,
            "arch": arch,
            "candidate_sha": candidate_sha,
            "paired_sha": paired_sha,
            "min_compatible_version": min_compatible_version,
            "db_schema_version": db_schema_version,
            "migration_id": migration_id,
            "release_notes": release_notes,
            "rollout_percentage": rollout_percentage,
            "allowlist": list(allowlist),
            "paused": bool(paused),
        }
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="release:publish",
                action="publish_release",
                idempotency_key=idempotency_key,
                request_params=req_params,
                now=ts_now,
            )
            if cached is not None:
                return cached

            dest_artifact = self.targets_dir / t_name
            dest_artifact.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(dest_artifact, artifact.read_bytes(), mode=0o644)

            prev_targets = self._read_metadata("targets.json")
            targets_signed = prev_targets["signed"]
            targets_map = dict(targets_signed.get("targets", {}))
            channel_policies = dict(
                targets_signed.get("x_mimi_channels", {ch: {"paused": False} for ch in VALID_CHANNELS})
            )
            targets_map[t_name] = {
                "length": artifact_len,
                "hashes": {"sha256": artifact_sha},
                "custom": {
                    "version": version,
                    "channel": channel,
                    "platform": platform,
                    "arch": arch,
                    "candidate_sha": candidate_sha,
                    "paired_sha": paired_sha,
                    "sha256": artifact_sha,
                    "length": artifact_len,
                    "min_compatible_version": min_compatible_version,
                    "db_schema_version": db_schema_version,
                    "migration_id": migration_id,
                    "published_at": pub_at,
                    "release_notes": release_notes,
                    "rollout": {
                        "percentage": rollout_percentage,
                        "allowlist": list(allowlist),
                        "paused": bool(paused),
                        "revoked": False,
                    },
                },
            }
            versions = self._resign_online_chain(
                targets_map=targets_map,
                targets_version=targets_signed["version"] + 1,
                now=ts_now,
                channel_policies=channel_policies,
            )
            result = {
                "status": "published",
                "target_name": t_name,
                "version": version,
                "channel": channel,
                "sha256": artifact_sha,
                "length": artifact_len,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action="publish_release",
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={
                    "target_name": t_name,
                    "version": version,
                    "channel": channel,
                    "sha256": artifact_sha,
                    "metadata_versions": versions,
                },
                now=ts_now,
            )
            return result

    def _find_target_key(
        self,
        targets_map: Mapping[str, Any],
        *,
        channel: str,
        platform: str,
        arch: str,
        version: str,
    ) -> str:
        for t_name, entry in targets_map.items():
            custom = entry.get("custom", {})
            if (
                custom.get("channel") == channel
                and custom.get("platform") == platform
                and custom.get("arch") == arch
                and custom.get("version") == version
            ):
                return t_name
        raise OtaPublisherError(
            "target_not_found",
            f"no target for {channel}/{platform}-{arch} v{version}",
        )

    def promote_channel(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        version: str,
        from_channel: str,
        to_channel: str,
        platform: str,
        arch: str,
        rollout_percentage: int = 100,
        allowlist: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Promote a signed release artifact from *from_channel* to *to_channel*."""
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if from_channel not in VALID_CHANNELS or to_channel not in VALID_CHANNELS:
            raise OtaPublisherError("invalid_channel", "unsupported channel")
        if CHANNEL_ORDER[to_channel] <= CHANNEL_ORDER[from_channel]:
            raise OtaPublisherError(
                "invalid_channel_promotion",
                f"cannot promote from {from_channel!r} to {to_channel!r}",
            )
        req_params = {
            "version": version,
            "from_channel": from_channel,
            "to_channel": to_channel,
            "platform": platform,
            "arch": arch,
            "rollout_percentage": rollout_percentage,
            "allowlist": list(allowlist),
        }
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="channel:promote",
                action="promote_channel",
                idempotency_key=idempotency_key,
                request_params=req_params,
                now=ts_now,
            )
            if cached is not None:
                return cached

            prev_targets = self._read_metadata("targets.json")
            targets_signed = prev_targets["signed"]
            targets_map = dict(targets_signed.get("targets", {}))
            channel_policies = dict(
                targets_signed.get("x_mimi_channels", {ch: {"paused": False} for ch in VALID_CHANNELS})
            )
            src_name = self._find_target_key(
                targets_map,
                channel=from_channel,
                platform=platform,
                arch=arch,
                version=version,
            )
            src_entry = targets_map[src_name]
            src_custom = dict(src_entry["custom"])
            if src_custom.get("rollout", {}).get("revoked"):
                raise OtaPublisherError("cannot_promote_revoked", f"{src_name} is revoked")

            src_file = self.targets_dir / src_name
            dst_name = _target_name(to_channel, platform, arch, version, Path(src_name).name)
            dst_file = self.targets_dir / dst_name
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(dst_file, src_file.read_bytes(), mode=0o644)

            dst_custom = dict(src_custom)
            dst_custom["channel"] = to_channel
            dst_custom["published_at"] = format_utc_timestamp(ts_now)
            dst_custom["rollout"] = {
                "percentage": rollout_percentage,
                "allowlist": list(allowlist),
                "paused": False,
                "revoked": False,
            }
            targets_map[dst_name] = {
                "length": src_entry["length"],
                "hashes": dict(src_entry["hashes"]),
                "custom": dst_custom,
            }
            versions = self._resign_online_chain(
                targets_map=targets_map,
                targets_version=targets_signed["version"] + 1,
                now=ts_now,
                channel_policies=channel_policies,
            )
            result = {
                "status": "promoted",
                "from_target": src_name,
                "target_name": dst_name,
                "version": version,
                "channel": to_channel,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action="promote_channel",
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={
                    "from_channel": from_channel,
                    "to_channel": to_channel,
                    "version": version,
                    "metadata_versions": versions,
                },
                now=ts_now,
            )
            return result

    def set_rollout(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        version: str,
        channel: str,
        platform: str,
        arch: str,
        rollout_percentage: int,
        allowlist: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Update percentage / allowlist rollout policy for an existing release."""
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if not (0 <= rollout_percentage <= 100):
            raise OtaPublisherError("invalid_rollout_percentage", "rollout_percentage must be 0..100")
        req_params = {
            "version": version,
            "channel": channel,
            "platform": platform,
            "arch": arch,
            "rollout_percentage": rollout_percentage,
            "allowlist": list(allowlist),
        }
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="rollout:manage",
                action="set_rollout",
                idempotency_key=idempotency_key,
                request_params=req_params,
                now=ts_now,
            )
            if cached is not None:
                return cached

            prev_targets = self._read_metadata("targets.json")
            targets_signed = prev_targets["signed"]
            targets_map = dict(targets_signed.get("targets", {}))
            channel_policies = dict(
                targets_signed.get("x_mimi_channels", {ch: {"paused": False} for ch in VALID_CHANNELS})
            )
            t_name = self._find_target_key(
                targets_map,
                channel=channel,
                platform=platform,
                arch=arch,
                version=version,
            )
            entry = dict(targets_map[t_name])
            custom = dict(entry["custom"])
            rollout = dict(custom.get("rollout", {}))
            rollout["percentage"] = rollout_percentage
            rollout["allowlist"] = list(allowlist)
            custom["rollout"] = rollout
            entry["custom"] = custom
            targets_map[t_name] = entry

            versions = self._resign_online_chain(
                targets_map=targets_map,
                targets_version=targets_signed["version"] + 1,
                now=ts_now,
                channel_policies=channel_policies,
            )
            result = {
                "status": "rollout_updated",
                "target_name": t_name,
                "rollout": rollout,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action="set_rollout",
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={"target_name": t_name, "rollout": rollout},
                now=ts_now,
            )
            return result

    def _set_channel_paused(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        channel: str,
        paused: bool,
        reason: str,
        now: Optional[datetime],
    ) -> Dict[str, Any]:
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if channel not in VALID_CHANNELS:
            raise OtaPublisherError("invalid_channel", f"unsupported channel {channel!r}")
        action = "pause_channel" if paused else "resume_channel"
        req_params = {"channel": channel, "paused": paused, "reason": reason}
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="channel:pause",
                action=action,
                idempotency_key=idempotency_key,
                request_params=req_params,
                now=ts_now,
            )
            if cached is not None:
                return cached

            prev_targets = self._read_metadata("targets.json")
            targets_signed = prev_targets["signed"]
            targets_map = dict(targets_signed.get("targets", {}))
            channel_policies = dict(
                targets_signed.get("x_mimi_channels", {ch: {"paused": False} for ch in VALID_CHANNELS})
            )
            channel_policies[channel] = {"paused": paused, "reason": reason}
            for t_name, entry in list(targets_map.items()):
                if entry["custom"]["channel"] == channel:
                    e2 = dict(entry)
                    c2 = dict(e2["custom"])
                    r2 = dict(c2.get("rollout", {}))
                    r2["paused"] = paused
                    c2["rollout"] = r2
                    e2["custom"] = c2
                    targets_map[t_name] = e2

            versions = self._resign_online_chain(
                targets_map=targets_map,
                targets_version=targets_signed["version"] + 1,
                now=ts_now,
                channel_policies=channel_policies,
            )
            result = {
                "status": "paused" if paused else "resumed",
                "channel": channel,
                "paused": paused,
                "reason": reason,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action=action,
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={"channel": channel, "paused": paused, "reason": reason},
                now=ts_now,
            )
            return result

    def pause_channel(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        channel: str,
        reason: str = "halted_by_admin",
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Pause/halt further rollouts on *channel* via signed TUF metadata."""
        return self._set_channel_paused(
            actor=actor,
            token=token,
            idempotency_key=idempotency_key,
            channel=channel,
            paused=True,
            reason=reason,
            now=now,
        )

    def resume_channel(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        channel: str,
        reason: str = "resumed_by_admin",
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Resume rollouts on *channel* via signed TUF metadata."""
        return self._set_channel_paused(
            actor=actor,
            token=token,
            idempotency_key=idempotency_key,
            channel=channel,
            paused=False,
            reason=reason,
            now=now,
        )

    def revoke_release(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        version: str,
        channel: str,
        platform: str,
        arch: str,
        reason: str = "revoked_by_admin",
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Revoke a previously published release in *targets.json*."""
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        req_params = {
            "version": version,
            "channel": channel,
            "platform": platform,
            "arch": arch,
            "reason": reason,
        }
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="release:revoke",
                action="revoke_release",
                idempotency_key=idempotency_key,
                request_params=req_params,
                now=ts_now,
            )
            if cached is not None:
                return cached

            prev_targets = self._read_metadata("targets.json")
            targets_signed = prev_targets["signed"]
            targets_map = dict(targets_signed.get("targets", {}))
            channel_policies = dict(
                targets_signed.get("x_mimi_channels", {ch: {"paused": False} for ch in VALID_CHANNELS})
            )
            t_name = self._find_target_key(
                targets_map,
                channel=channel,
                platform=platform,
                arch=arch,
                version=version,
            )
            entry = dict(targets_map[t_name])
            custom = dict(entry["custom"])
            rollout = dict(custom.get("rollout", {}))
            rollout["revoked"] = True
            rollout["paused"] = True
            rollout["revoke_reason"] = reason
            custom["rollout"] = rollout
            entry["custom"] = custom
            targets_map[t_name] = entry

            versions = self._resign_online_chain(
                targets_map=targets_map,
                targets_version=targets_signed["version"] + 1,
                now=ts_now,
                channel_policies=channel_policies,
            )
            result = {
                "status": "revoked",
                "target_name": t_name,
                "version": version,
                "channel": channel,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action="revoke_release",
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={"target_name": t_name, "reason": reason},
                now=ts_now,
            )
            return result

    def rotate_root_keys(
        self,
        *,
        actor: str,
        token: str,
        idempotency_key: str,
        new_root_key_count: int = 1,
        new_root_threshold: int = 1,
        rotate_online_roles: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Rotate offline root keys (and optionally online keys) producing vN+1 root."""
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        req_params = {
            "new_root_key_count": new_root_key_count,
            "new_root_threshold": new_root_threshold,
            "rotate_online_roles": sorted(rotate_online_roles),
        }
        with self._publisher_lock():
            req_hash, cached = self._authorize_and_run(
                actor=actor,
                token=token,
                required_scope="root:rotate",
                action="rotate_root_keys",
                idempotency_key=idempotency_key,
                request_params=req_params,
                now=ts_now,
            )
            if cached is not None:
                return cached

            old_root_meta = self._read_metadata("root.json")
            old_root_signed = old_root_meta["signed"]
            old_root_pairs = _load_role_keys(self.offline_keys_dir, "root")
            new_root_pairs = [generate_ed25519_keypair() for _ in range(new_root_key_count)]

            role_pairs: Dict[str, List[Ed25519KeyPair]] = {
                "root": new_root_pairs,
                "targets": _load_role_keys(self.online_keys_dir, "targets"),
                "snapshot": _load_role_keys(self.online_keys_dir, "snapshot"),
                "timestamp": _load_role_keys(self.online_keys_dir, "timestamp"),
            }
            for role in rotate_online_roles:
                if role not in ("targets", "snapshot", "timestamp"):
                    raise OtaPublisherError("invalid_role", f"cannot rotate unknown role {role!r}")
                role_pairs[role] = [generate_ed25519_keypair() for _ in role_pairs[role]]
                _save_role_keys(self.online_keys_dir, role, role_pairs[role])

            keys_dict: Dict[str, Any] = {}
            roles_dict: Dict[str, Any] = {}
            for role, pairs in role_pairs.items():
                for p in pairs:
                    keys_dict[p.keyid] = p.public_key_dict()
                threshold = (
                    new_root_threshold
                    if role == "root"
                    else old_root_signed["roles"][role]["threshold"]
                )
                roles_dict[role] = {
                    "keyids": [p.keyid for p in pairs],
                    "threshold": threshold,
                }

            new_version = old_root_signed["version"] + 1
            new_root_signed = {
                "_type": "root",
                "spec_version": TUF_SPEC_VERSION,
                "version": new_version,
                "expires": self._expiry("root", ts_now),
                "consistent_snapshot": False,
                "keys": keys_dict,
                "roles": roles_dict,
            }
            # Sign with BOTH old and new root keys so TUF root rotation verifies seamlessly
            combined_signers = list(old_root_pairs) + list(new_root_pairs)
            new_root_meta = sign_metadata(new_root_signed, combined_signers)
            self._write_metadata(f"{new_version}.root.json", new_root_meta)
            self._write_metadata("root.json", new_root_meta)
            _save_role_keys(self.offline_keys_dir, "root", new_root_pairs)

            prev_targets = self._read_metadata("targets.json")
            versions = self._resign_online_chain(
                targets_map=prev_targets["signed"].get("targets", {}),
                targets_version=prev_targets["signed"]["version"] + (1 if rotate_online_roles else 0),
                now=ts_now,
                channel_policies=prev_targets["signed"].get("x_mimi_channels"),
            )
            result = {
                "status": "root_rotated",
                "root_version": new_version,
                "metadata_versions": versions,
                "idempotent_replay": False,
            }
            assert req_hash is not None
            self._record_idempotency(idempotency_key, req_hash, result)
            self._append_audit(
                actor=actor,
                action="rotate_root_keys",
                idempotency_key=idempotency_key,
                outcome="succeeded",
                details={"root_version": new_version, "rotated_online": list(rotate_online_roles)},
                now=ts_now,
            )
            return result
