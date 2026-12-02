"""TUF-verified atomic staged OTA client for Mac, Linux, and self-hosted Mimi installs.

Implements U03 and U04:
- Apple 2.5.2 / 2.4.5 compliance guard: refuses self-OTA on `platform == "ios"` with
  error code `APP_STORE_TESTFLIGHT_MANAGED`.
- Zero central account dependency; supports HTTP/HTTPS/file mirrors, HTTP proxy,
  `auto_update` toggle, and manual check/download/install.
- Strict TUF v1.0 verification (root rotation, threshold Ed25519 signatures, anti-rollback,
  anti-freeze expiry, anti-mix-and-match bindings, SHA-256 + byte-length + endless-data guard).
- Staged download, preflight, SQLite task and Pure-plugin checkpoint/drain, and an atomic
  release switch with post-upgrade health and recovery readback.
- Optional signed preflight.py probes run against a disposable installation view and DB copy.
- Compatible rollback retains all live SQLite records and TUF trust state. Incompatible
  changes require a forward fix with effectful dispatch paused.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform as _platform
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
import urllib.error
import urllib.request
import zipfile

from .ota_tuf import (
    VALID_CHANNELS,
    TufError,
    VerifiedTufState,
    canonical_json,
    check_not_expired,
    compare_versions,
    format_utc_timestamp,
    parse_metadata_bytes,
    parse_semver,
    validate_target_custom,
    verify_signatures,
    verify_target_stream,
    verify_tuf_workflow,
)


class OtaClientError(RuntimeError):
    """Base error for OTA client failures with machine-readable code."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


class OtaPlatformComplianceError(OtaClientError):
    """Raised when self-OTA is attempted on an App Store / TestFlight managed platform."""


class OtaConcurrencyError(OtaClientError):
    """Raised when an OTA update is already running under lock."""


class OtaDiskSpaceError(OtaClientError):
    """Raised when available disk space is insufficient for staging/install."""


class OtaCompatibilityError(OtaClientError):
    """Raised when version or min_compatible_version checks fail."""


class OtaMigrationError(OtaClientError):
    """Raised when DB migration fails or irreversible downgrade is attempted."""


class OtaHealthCheckError(OtaClientError):
    """Raised when post-swap health check or task recovery fails."""


def enforce_platform_ota_guard(platform_name: str) -> None:
    """Refuse self-OTA executable download/install on iOS (Apple 2.5.2 / 2.4.5)."""
    normalized = (platform_name or "").strip().lower()
    if normalized == "ios":
        raise OtaPlatformComplianceError(
            "APP_STORE_TESTFLIGHT_MANAGED",
            "Self-OTA executable download/install is prohibited on iOS; use App Store / TestFlight.",
        )


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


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
        _sync_directory(path.parent)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _atomic_symlink(target: Path, link_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = link_path.parent / f".{link_path.name}.tmp.{os.getpid()}"
    if tmp_link.exists() or tmp_link.is_symlink():
        tmp_link.unlink()
    os.symlink(str(target), str(tmp_link))
    os.replace(str(tmp_link), str(link_path))
    _sync_directory(link_path.parent)


def _safe_extract_archive(archive_path: Path, dest_dir: Path) -> None:
    """Extract .tar.gz/.tgz or .zip into *dest_dir* rejecting traversal and escape symlinks."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    name = archive_path.name.lower()

    if name.endswith((".tar.gz", ".tgz", ".tar")):
        mode = "r:gz" if name.endswith((".tar.gz", ".tgz")) else "r:"
        with tarfile.open(archive_path, mode) as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise OtaClientError("unsafe_archive_entry", f"disallowed link/device: {member.name}")
                member_path = (dest_root / member.name).resolve()
                if member_path != dest_root and not member_path.is_relative_to(dest_root):
                    raise OtaClientError("archive_path_traversal", f"unsafe path: {member.name}")
            for member in tf.getmembers():
                target_path = (dest_root / member.name).resolve()
                if member.isdir():
                    target_path.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    if src is None:
                        raise OtaClientError("archive_read_error", f"cannot read {member.name}")
                    with src, target_path.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    os.chmod(target_path, 0o755 if (member.mode & 0o111) else 0o644)
        return

    if name.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                # Reject symlinks encoded in unix external_attr
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise OtaClientError("unsafe_archive_entry", f"disallowed symlink: {info.filename}")
                target_path = (dest_root / info.filename).resolve()
                if target_path != dest_root and not target_path.is_relative_to(dest_root):
                    raise OtaClientError("archive_path_traversal", f"unsafe path: {info.filename}")
            for info in zf.infolist():
                target_path = (dest_root / info.filename).resolve()
                if info.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                else:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, target_path.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    unix_mode = (info.external_attr >> 16) & 0o777
                    os.chmod(target_path, 0o755 if (unix_mode & 0o111) else 0o644)
        return

    raise OtaClientError("unsupported_archive_format", f"unsupported archive: {archive_path.name}")


def _rollout_bucket(version: str, channel: str, instance_id: str) -> int:
    digest = hashlib.sha256(f"{version}:{channel}:{instance_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % 100


def _is_instance_eligible(custom: Mapping[str, Any], instance_id: str) -> Tuple[bool, str]:
    rollout = custom.get("rollout") or {}
    if rollout.get("revoked"):
        return False, "release_revoked"
    if rollout.get("paused"):
        return False, "channel_or_release_paused"
    allowlist = rollout.get("allowlist") or []
    percentage = rollout.get("percentage", 100)
    if instance_id in allowlist:
        return True, "allowlisted"
    if percentage <= 0:
        return False, "instance_not_in_allowlist"
    bucket = _rollout_bucket(custom["version"], custom["channel"], instance_id)
    if bucket < percentage:
        return True, "percentage_eligible"
    return False, "outside_rollout_percentage"


class LocalRuntimeStateStore:
    """Real SQLite store for local tasks, external-effect receipts, Pure plugins, and schema."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def initialize(self, schema_version: int = 1, migration_id: str = "init-v1") -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    checkpoint_json TEXT NOT NULL DEFAULT '{}',
                    effect_idempotency_key TEXT NOT NULL,
                    external_effect_state TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pure_plugins (
                    plugin_id TEXT PRIMARY KEY,
                    version TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task_checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    task_ids_json TEXT NOT NULL,
                    plugin_ids_json TEXT NOT NULL,
                    drained INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(schema_version),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('migration_id', ?)",
                (migration_id,),
            )
            conn.execute(
                "INSERT OR IGNORE INTO runtime_state (key, value) VALUES ('dispatch_mode', 'active')"
            )

    def schema_info(self) -> Tuple[int, str]:
        with self._connect() as conn:
            rows = {
                r["key"]: r["value"]
                for r in conn.execute("SELECT key, value FROM schema_meta").fetchall()
            }
        return int(rows.get("schema_version", "1")), rows.get("migration_id", "init-v1")

    def dispatch_mode(self) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM runtime_state WHERE key='dispatch_mode'"
            ).fetchone()
        return row["value"] if row else "active"

    def set_dispatch_mode(self, mode: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO runtime_state (key, value) VALUES ('dispatch_mode', ?)",
                (mode,),
            )

    def add_task(
        self,
        *,
        task_id: str,
        status: str,
        payload: Mapping[str, Any],
        effect_idempotency_key: str,
        external_effect_state: str = "pending",
        now: Optional[datetime] = None,
    ) -> None:
        ts = format_utc_timestamp(now or datetime.now(timezone.utc))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO tasks
                    (task_id, status, payload_json, checkpoint_json,
                     effect_idempotency_key, external_effect_state, updated_at)
                VALUES (?, ?, ?, '{}', ?, ?, ?)
                """,
                (
                    task_id,
                    status,
                    json.dumps(dict(payload), sort_keys=True),
                    effect_idempotency_key,
                    external_effect_state,
                    ts,
                ),
            )

    def register_pure_plugin(
        self,
        *,
        plugin_id: str,
        version: str,
        config: Mapping[str, Any],
        state: Mapping[str, Any],
        enabled: bool = True,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO pure_plugins
                    (plugin_id, version, config_json, state_json, enabled)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    plugin_id,
                    version,
                    json.dumps(dict(config), sort_keys=True),
                    json.dumps(dict(state), sort_keys=True),
                    1 if enabled else 0,
                ),
            )

    def checkpoint_and_drain(
        self,
        checkpoint_id: str,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Pause new effectful dispatches and checkpoint all tasks and Pure plugins."""
        ts = format_utc_timestamp(now or datetime.now(timezone.utc))
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO runtime_state (key, value) VALUES ('dispatch_mode', 'draining')"
            )
            tasks = conn.execute(
                "SELECT task_id, status, external_effect_state FROM tasks ORDER BY task_id"
            ).fetchall()
            plugins = conn.execute(
                "SELECT plugin_id, version, enabled FROM pure_plugins ORDER BY plugin_id"
            ).fetchall()
            for row in tasks:
                cp = json.dumps(
                    {
                        "checkpoint_id": checkpoint_id,
                        "status": row["status"],
                        "external_effect_state": row["external_effect_state"],
                        "checkpointed_at": ts,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    "UPDATE tasks SET checkpoint_json=? WHERE task_id=?",
                    (cp, row["task_id"]),
                )
            task_ids = [r["task_id"] for r in tasks]
            plugin_ids = [r["plugin_id"] for r in plugins]
            conn.execute(
                """
                INSERT OR REPLACE INTO task_checkpoints
                    (checkpoint_id, created_at, task_ids_json, plugin_ids_json, drained)
                VALUES (?, ?, ?, ?, 1)
                """,
                (checkpoint_id, ts, json.dumps(task_ids), json.dumps(plugin_ids)),
            )
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return {
            "checkpoint_id": checkpoint_id,
            "task_ids": task_ids,
            "plugin_ids": plugin_ids,
            "drained": True,
        }

    def verify_recovery_readback(self, checkpoint: Mapping[str, Any]) -> Dict[str, Any]:
        """Independently read back tasks & Pure plugins and verify zero loss / no duplicate effects."""
        with self._connect() as conn:
            tasks = conn.execute(
                "SELECT task_id, status, external_effect_state, effect_idempotency_key FROM tasks ORDER BY task_id"
            ).fetchall()
            plugins = conn.execute(
                "SELECT plugin_id, version, enabled FROM pure_plugins ORDER BY plugin_id"
            ).fetchall()
        actual_task_ids = [r["task_id"] for r in tasks]
        actual_plugin_ids = [r["plugin_id"] for r in plugins]
        expected_task_ids = list(checkpoint.get("task_ids", []))
        expected_plugin_ids = list(checkpoint.get("plugin_ids", []))
        if not set(expected_task_ids) <= set(actual_task_ids):
            raise OtaHealthCheckError("task_recovery_loss", "missing checkpointed tasks after update")
        if not set(expected_plugin_ids) <= set(actual_plugin_ids):
            raise OtaHealthCheckError("plugin_recovery_loss", "missing Pure plugins after update")
        effect_keys = [r["effect_idempotency_key"] for r in tasks]
        if len(set(effect_keys)) != len(effect_keys):
            raise OtaHealthCheckError("duplicate_effect_detected", "duplicate effect keys found")
        return {
            "tasks_count": len(actual_task_ids),
            "plugins_count": len(actual_plugin_ids),
            "tasks": [dict(r) for r in tasks],
            "plugins": [dict(r) for r in plugins],
        }

    def backup_to(self, dest_db_path: Path) -> None:
        dest_db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as src, sqlite3.connect(str(dest_db_path)) as dst:
            src.backup(dst)

    def restore_from(self, backup_db_path: Path, *, expected_schema: Optional[int] = None) -> None:
        """Restore schema markers only if the live database has the same SQL schema."""
        if not backup_db_path.is_file():
            raise OtaMigrationError("db_backup_missing", f"missing DB backup {backup_db_path}")
        schema_query = "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
        marker_query = "SELECT key, value FROM schema_meta WHERE key IN ('schema_version', 'migration_id')"
        with sqlite3.connect(backup_db_path.resolve().as_uri() + "?mode=ro", uri=True) as src, self._connect() as dst:
            dst.execute("BEGIN IMMEDIATE")
            backup_schema = src.execute(schema_query).fetchall()
            if backup_schema != [tuple(row) for row in dst.execute(schema_query)]:
                raise OtaMigrationError(
                    "forward_fix_required",
                    "live database schema changed; rollback would require a compatible release",
                )
            if any(kind == "trigger" and table == "schema_meta" for kind, _, table, _ in backup_schema):
                raise OtaMigrationError("forward_fix_required", "schema markers have write triggers")
            markers = dict(src.execute(marker_query))
            if set(markers) != {"schema_version", "migration_id"}:
                raise OtaMigrationError("db_backup_invalid", "backup lacks schema markers")
            if expected_schema is not None and int(markers["schema_version"]) != expected_schema:
                raise OtaMigrationError("forward_fix_required", "backup schema differs from rollback release")
            dst.executemany("UPDATE schema_meta SET value=? WHERE key=?", [(value, key) for key, value in markers.items()])

    def apply_forward_migration(self, target_schema_version: int, migration_id: str) -> None:
        current_ver, _ = self.schema_info()
        if target_schema_version < current_ver:
            raise OtaMigrationError(
                "irreversible_schema_downgrade_refused",
                f"refusing automatic schema downgrade {current_ver} -> {target_schema_version}",
            )
        if target_schema_version == current_ver:
            return
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(target_schema_version),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('migration_id', ?)",
                (migration_id,),
            )
            conn.commit()


@dataclass(frozen=True)
class UpdateCandidate:
    """Verified update candidate selected from signed TUF targets."""

    target_name: str
    custom: Dict[str, Any]
    eligibility_reason: str


@dataclass(frozen=True)
class StagedRelease:
    """Verified downloaded and extracted release ready for atomic switch."""

    target_name: str
    archive_path: Path
    extracted_dir: Path
    custom: Dict[str, Any]


class OtaClient:
    """TUF-verified staged atomic OTA updater for self-hosted/Mac/Linux instances."""

    def __init__(
        self,
        *,
        install_root: Path,
        repo_urls: Sequence[str],
        channel: str = "alpha",
        platform: Optional[str] = None,
        arch: Optional[str] = None,
        instance_id: Optional[str] = None,
        proxy_url: Optional[str] = None,
        auto_update: bool = True,
        min_free_bytes: int = 1024 * 1024,
        disk_usage_fn: Optional[Callable[[Path], Any]] = None,
        health_check_fn: Optional[Callable[[Path, Mapping[str, Any]], Mapping[str, Any]]] = None,
        migration_fn: Optional[Callable[[LocalRuntimeStateStore, Mapping[str, Any]], None]] = None,
    ) -> None:
        if channel not in VALID_CHANNELS:
            raise OtaClientError("invalid_channel", f"unsupported channel {channel!r}")
        if not repo_urls:
            raise OtaClientError("missing_repo_urls", "at least one TUF repo URL is required")

        self.install_root = Path(install_root).resolve()
        self.repo_urls = [u.rstrip("/") for u in repo_urls]
        self.channel = channel
        self.platform = (platform or _platform.system()).strip().lower()
        self.arch = (arch or _platform.machine()).strip().lower()
        self.proxy_url = proxy_url
        self.min_free_bytes = min_free_bytes
        self._disk_usage_fn = disk_usage_fn or shutil.disk_usage
        self._health_check_fn = health_check_fn
        self._migration_fn = migration_fn

        self.releases_dir = self.install_root / "releases"
        self.staging_dir = self.install_root / "staging"
        self.backups_dir = self.install_root / "backups"
        self.tuf_dir = self.install_root / "tuf_state"
        self.data_dir = self.install_root / "data"
        self.current_link = self.install_root / "current"
        self.previous_link = self.install_root / "previous"
        self.lock_path = self.install_root / "ota.lock"
        self.config_path = self.tuf_dir / "ota_config.json"
        self.lkg_path = self.tuf_dir / "lkg.json"
        self.failed_path = self.tuf_dir / "failed_releases.json"
        self.journal_path = self.tuf_dir / "ota_journal.json"
        self.history_path = self.tuf_dir / "ota_history.jsonl"

        self.store = LocalRuntimeStateStore(self.data_dir / "ota_tasks.sqlite3")
        self._ensure_layout(instance_id=instance_id, auto_update=auto_update)

    def _ensure_layout(self, *, instance_id: Optional[str], auto_update: bool) -> None:
        for d in (self.releases_dir, self.staging_dir, self.backups_dir, self.tuf_dir, self.data_dir):
            d.mkdir(parents=True, exist_ok=True)
        if not self.config_path.is_file():
            cfg = {
                "instance_id": instance_id or hashlib.sha256(os.urandom(16)).hexdigest()[:16],
                "auto_update": bool(auto_update),
                "channel": self.channel,
                "repo_urls": self.repo_urls,
                "proxy_url": self.proxy_url,
            }
            _atomic_write_bytes(self.config_path, canonical_json(cfg), mode=0o600)
        elif instance_id is not None:
            cfg = self._load_config()
            cfg["instance_id"] = instance_id
            _atomic_write_bytes(self.config_path, canonical_json(cfg), mode=0o600)

    def _load_config(self) -> Dict[str, Any]:
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    @property
    def instance_id(self) -> str:
        return str(self._load_config()["instance_id"])

    @property
    def auto_update_enabled(self) -> bool:
        return bool(self._load_config().get("auto_update", True))

    def set_auto_update(self, enabled: bool) -> None:
        cfg = self._load_config()
        cfg["auto_update"] = bool(enabled)
        _atomic_write_bytes(self.config_path, canonical_json(cfg), mode=0o600)

    def bootstrap_installation(
        self,
        *,
        version: str,
        release_dir: Path,
        trusted_root_bytes: bytes,
        db_schema_version: int = 1,
        migration_id: str = "init-v1",
    ) -> Dict[str, Any]:
        """Bootstrap an initial trusted installation N with pinned TUF root.json."""
        rel_dest = self.releases_dir / version
        if rel_dest.exists():
            shutil.rmtree(rel_dest)
        shutil.copytree(Path(release_dir).resolve(), rel_dest)
        _atomic_symlink(rel_dest, self.current_link)

        root_meta = parse_metadata_bytes(trusted_root_bytes)
        if root_meta["signed"].get("_type") != "root":
            raise OtaClientError("invalid_trusted_root", "bootstrap root must have _type=root")
        _atomic_write_bytes(self.tuf_dir / "root.json", canonical_json(root_meta), mode=0o644)

        self.store.initialize(schema_version=db_schema_version, migration_id=migration_id)
        lkg = {
            "version": version,
            "release_path": str(rel_dest),
            "db_schema_version": db_schema_version,
            "migration_id": migration_id,
            "bootstrapped_at": format_utc_timestamp(datetime.now(timezone.utc)),
        }
        _atomic_write_bytes(self.lkg_path, canonical_json(lkg), mode=0o644)
        return lkg

    @contextmanager
    def _update_lock(self) -> Iterator[None]:
        self.install_root.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise OtaConcurrencyError(
                    "concurrent_update_in_progress",
                    "another OTA update holds ota.lock",
                ) from exc
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _build_opener(self) -> urllib.request.OpenerDirector:
        handlers: List[Any] = []
        if self.proxy_url:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url}))
        return urllib.request.build_opener(*handlers)

    def _fetch_bytes(self, rel_path: str, timeout: float = 10.0) -> bytes:
        opener = self._build_opener()
        last_err: Optional[Exception] = None
        for base in self.repo_urls:
            url = f"{base}/{rel_path.lstrip('/')}"
            try:
                with opener.open(url, timeout=timeout) as resp:
                    return resp.read()
            except (urllib.error.URLError, OSError) as exc:
                last_err = exc
                continue
        raise OtaClientError("repo_fetch_failed", f"failed fetching {rel_path}: {last_err}")

    def _fetch_optional_bytes(self, rel_path: str, timeout: float = 10.0) -> Optional[bytes]:
        opener = self._build_opener()
        for base in self.repo_urls:
            url = f"{base}/{rel_path.lstrip('/')}"
            try:
                with opener.open(url, timeout=timeout) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
            except FileNotFoundError:
                return None
            except (urllib.error.URLError, OSError):
                continue
        return None

    def _fetch_to_file_verified(
        self,
        rel_path: str,
        dest_path: Path,
        expected_sha256: str,
        expected_length: int,
        timeout: float = 30.0,
    ) -> int:
        opener = self._build_opener()
        last_err: Optional[Exception] = None
        for base in self.repo_urls:
            url = f"{base}/{rel_path.lstrip('/')}"
            try:
                with opener.open(url, timeout=timeout) as resp:
                    return verify_target_stream(resp, dest_path, expected_sha256, expected_length)
            except TufError:
                dest_path.unlink(missing_ok=True)
                raise
            except (urllib.error.URLError, OSError) as exc:
                dest_path.unlink(missing_ok=True)
                last_err = exc
                continue
        raise OtaClientError("target_download_failed", f"failed downloading {rel_path}: {last_err}")

    def _load_trusted_tuf_state(self) -> VerifiedTufState:
        root_path = self.tuf_dir / "root.json"
        if not root_path.is_file():
            raise OtaClientError("trusted_root_missing", "tuf_state/root.json not found")
        root = parse_metadata_bytes(root_path.read_bytes())
        ts = parse_metadata_bytes((self.tuf_dir / "timestamp.json").read_bytes()) if (self.tuf_dir / "timestamp.json").is_file() else None
        snap = parse_metadata_bytes((self.tuf_dir / "snapshot.json").read_bytes()) if (self.tuf_dir / "snapshot.json").is_file() else None
        targets = parse_metadata_bytes((self.tuf_dir / "targets.json").read_bytes()) if (self.tuf_dir / "targets.json").is_file() else None
        return VerifiedTufState(root=root, timestamp=ts, snapshot=snap, targets=targets)

    def _save_trusted_tuf_state(self, state: VerifiedTufState) -> None:
        # Persist the timestamp floor first. Keep the files readable by older
        # executables so emergency rollback also retains the accepted metadata.
        for role in ("timestamp", "snapshot", "targets", "root"):
            metadata = getattr(state, role)
            if metadata is not None:
                _atomic_write_bytes(self.tuf_dir / f"{role}.json", canonical_json(metadata))

    def current_version(self) -> str:
        if self.lkg_path.is_file() and self.current_link.is_symlink():
            manifest_path = self.current_link.resolve() / "manifest.json"
            if manifest_path.is_file():
                return str(json.loads(manifest_path.read_text(encoding="utf-8"))["version"])
        if self.lkg_path.is_file():
            return str(json.loads(self.lkg_path.read_text(encoding="utf-8"))["version"])
        raise OtaClientError("no_installed_version", "installation not bootstrapped")

    def _load_failed_releases(self) -> List[Dict[str, str]]:
        if not self.failed_path.is_file():
            return []
        return json.loads(self.failed_path.read_text(encoding="utf-8"))

    def _record_failed_release(self, version: str, sha256_hex: str, reason: str) -> None:
        entries = self._load_failed_releases()
        key = (version, sha256_hex)
        if not any((e.get("version"), e.get("sha256")) == key for e in entries):
            entries.append({"version": version, "sha256": sha256_hex, "reason": reason})
        _atomic_write_bytes(self.failed_path, canonical_json(entries), mode=0o644)

    def _is_failed_release(self, version: str, sha256_hex: str) -> bool:
        return any(
            e.get("version") == version and e.get("sha256") == sha256_hex
            for e in self._load_failed_releases()
        )

    def _record_history(self, event: Mapping[str, Any]) -> None:
        line = canonical_json(dict(event)).decode("utf-8") + "\n"
        fd = os.open(self.history_path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o644)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def sync_tuf_metadata(self, *, now: Optional[datetime] = None) -> VerifiedTufState:
        """Fetch and strictly verify the full TUF metadata chain from repo mirrors."""
        enforce_platform_ota_guard(self.platform)
        with self._update_lock():
            return self._sync_tuf_metadata(now=now)

    def _sync_tuf_metadata(self, *, now: Optional[datetime]) -> VerifiedTufState:
        trusted = self._load_trusted_tuf_state()
        cur_root_ver = trusted.root["signed"]["version"]

        rotations: List[bytes] = []
        next_ver = cur_root_ver + 1
        while True:
            raw_next = self._fetch_optional_bytes(f"metadata/{next_ver}.root.json")
            if raw_next is None:
                break
            rotations.append(raw_next)
            next_ver += 1

        ts_bytes = self._fetch_bytes("metadata/timestamp.json")
        snap_bytes = self._fetch_bytes("metadata/snapshot.json")
        targets_bytes = self._fetch_bytes("metadata/targets.json")

        new_state = verify_tuf_workflow(
            trusted,
            root_rotations=rotations,
            timestamp_bytes=ts_bytes,
            snapshot_bytes=snap_bytes,
            targets_bytes=targets_bytes,
            now=now,
        )
        # Only persist metadata AFTER the full TUF chain verifies
        self._save_trusted_tuf_state(new_state)
        return new_state

    def check_for_update(
        self,
        *,
        now: Optional[datetime] = None,
        allow_downgrade: bool = False,
    ) -> Optional[UpdateCandidate]:
        """Verify TUF metadata and return an eligible newer UpdateCandidate, or None."""
        enforce_platform_ota_guard(self.platform)
        state = self.sync_tuf_metadata(now=now)
        assert state.targets is not None
        targets_signed = state.targets["signed"]
        channel_policy = (targets_signed.get("x_mimi_channels") or {}).get(self.channel, {})
        if channel_policy.get("paused"):
            return None

        cur_ver = self.current_version()
        candidates: List[Tuple[str, Dict[str, Any], str]] = []
        saw_downgrade_ver: Optional[str] = None
        saw_unmet_min_compat: Optional[Tuple[str, str]] = None
        saw_same_or_newer = False
        for t_name, entry in targets_signed.get("targets", {}).items():
            custom = validate_target_custom(t_name, entry)
            if (
                custom["channel"] != self.channel
                or custom["platform"].lower() != self.platform
                or custom["arch"].lower() != self.arch
            ):
                continue
            if self._is_failed_release(custom["version"], custom["sha256"]):
                continue
            eligible, reason = _is_instance_eligible(custom, self.instance_id)
            if not eligible:
                continue
            cmp_ver = compare_versions(custom["version"], cur_ver)
            if cmp_ver <= 0:
                if cmp_ver == 0:
                    saw_same_or_newer = True
                elif not allow_downgrade:
                    saw_downgrade_ver = custom["version"]
                continue
            saw_same_or_newer = True
            if compare_versions(cur_ver, custom["min_compatible_version"]) < 0:
                saw_unmet_min_compat = (cur_ver, custom["min_compatible_version"])
                continue
            candidates.append((t_name, custom, reason))

        if not candidates:
            if saw_unmet_min_compat is not None:
                c_ver, min_ver = saw_unmet_min_compat
                raise OtaCompatibilityError(
                    "min_compatible_version_unmet",
                    f"installed {c_ver} < min_compatible_version {min_ver}",
                )
            if saw_downgrade_ver is not None and not saw_same_or_newer:
                raise OtaCompatibilityError(
                    "downgrade_rejected",
                    f"target {saw_downgrade_ver} < installed {cur_ver}",
                )
            return None
        best_name, best_custom, best_reason = max(
            candidates,
            key=lambda item: parse_semver(item[1]["version"]),
        )
        return UpdateCandidate(target_name=best_name, custom=best_custom, eligibility_reason=best_reason)

    def _check_disk_space(self, required_bytes: int) -> None:
        usage = self._disk_usage_fn(self.staging_dir)
        if hasattr(usage, "free"):
            free = int(usage.free)
        elif isinstance(usage, Mapping):
            free = int(usage["free"])
        else:
            free = int(usage.f_bavail * usage.f_frsize)
        if free < required_bytes:
            raise OtaDiskSpaceError(
                "insufficient_disk_space",
                f"need {required_bytes} bytes free, only {free} bytes available",
            )

    def download_update(self, candidate: UpdateCandidate) -> StagedRelease:
        """Download, verify SHA-256 + length, and safely extract *candidate* into staging."""
        enforce_platform_ota_guard(self.platform)
        custom = candidate.custom
        expected_len = int(custom["length"])
        expected_sha = str(custom["sha256"])
        required_free = max(expected_len * 3, self.min_free_bytes)
        self._check_disk_space(required_free)

        stage_root = Path(tempfile.mkdtemp(prefix="download-", dir=self.staging_dir))
        archive_path = stage_root / Path(candidate.target_name).name
        extract_dir = stage_root / "unpacked"

        try:
            self._fetch_to_file_verified(
                f"targets/{candidate.target_name}",
                archive_path,
                expected_sha,
                expected_len,
            )
            _safe_extract_archive(archive_path, extract_dir)
            manifest_path = extract_dir / "manifest.json"
            if not manifest_path.is_file():
                raise OtaClientError("staged_manifest_missing", "extracted release lacks manifest.json")
            manifest = json.loads(manifest_path.read_bytes())
            if not isinstance(manifest, dict) or manifest.get("version") != custom["version"]:
                raise OtaClientError("staged_version_mismatch", "archive manifest version differs from TUF")
        except BaseException:
            shutil.rmtree(stage_root, ignore_errors=True)
            raise
        return StagedRelease(
            target_name=candidate.target_name,
            archive_path=archive_path,
            extracted_dir=extract_dir,
            custom=custom,
        )

    def _prepare_release(self, staged: StagedRelease, work: Path, now: datetime) -> Path:
        """Recheck trusted metadata and unpack verified bytes under the install lock."""
        state = self._load_trusted_tuf_state()
        for metadata in (state.root, state.timestamp, state.snapshot, state.targets):
            if metadata is None:
                raise OtaClientError("trusted_chain_missing", "sync TUF metadata before installing")
            check_not_expired(metadata["signed"], now=now)
        timestamp = state.timestamp["signed"]
        snapshot = state.snapshot["signed"]
        signed = state.targets["signed"]
        if (
            timestamp["meta"]["snapshot.json"]["version"] != snapshot["version"]
            or snapshot["meta"]["targets.json"]["version"] != signed["version"]
        ):
            raise OtaClientError("trusted_chain_incomplete", "sync TUF metadata before installing")
        for role in ("timestamp", "snapshot", "targets"):
            verify_signatures(getattr(state, role), role, state.root["signed"])
        entry = signed["targets"].get(staged.target_name)
        if entry is None or entry["custom"] != staged.custom:
            raise OtaCompatibilityError("staged_release_untrusted", "staged release is absent from current TUF targets")
        custom = staged.custom
        if (
            custom["channel"] != self.channel
            or custom["platform"].lower() != self.platform
            or custom["arch"].lower() != self.arch
            or (signed.get("x_mimi_channels") or {}).get(self.channel, {}).get("paused")
            or not _is_instance_eligible(custom, self.instance_id)[0]
            or self._is_failed_release(custom["version"], custom["sha256"])
        ):
            raise OtaCompatibilityError("staged_release_ineligible", "staged release is ineligible for this installation")
        archive = work / Path(staged.target_name).name
        with staged.archive_path.open("rb") as stream:
            verify_target_stream(stream, archive, custom["sha256"], custom["length"])
        release = work / "release"
        _safe_extract_archive(archive, release)
        return release

    def _run_preflight(self, release: Path, custom: Mapping[str, Any], work: Path) -> None:
        manifest = json.loads((release / "manifest.json").read_bytes())
        if not isinstance(manifest, dict):
            raise OtaHealthCheckError("preflight_manifest_invalid", "release manifest must be an object")
        for key in ("version", "platform", "arch", "db_schema_version", "migration_id"):
            if manifest.get(key) != custom[key]:
                raise OtaHealthCheckError("preflight_manifest_mismatch", f"manifest {key} differs from TUF")
        compile((release / "health.py").read_bytes(), "health.py", "exec")
        if (release / "preflight.py").is_file():
            preview = work / "preflight"
            shutil.copytree(release, preview / "current")
            self.store.backup_to(preview / "data" / self.store.db_path.name)
            self._run_probe(preview / "current" / "preflight.py", preview, custom)

    def _run_health_check(self, installed_link: Path, custom: Mapping[str, Any]) -> Dict[str, Any]:
        if self._health_check_fn is not None:
            res = dict(self._health_check_fn(installed_link, custom))
            if res.get("status") != "healthy" or res.get("version") != custom["version"]:
                raise OtaHealthCheckError(
                    "health_check_failed",
                    f"health probe unhealthy: {res!r}",
                )
            return res

        return self._run_probe(installed_link / "health.py", self.install_root, custom)

    def _run_probe(self, probe: Path, root: Path, custom: Mapping[str, Any]) -> Dict[str, Any]:
        if not probe.is_file():
            raise OtaHealthCheckError("health_probe_missing", f"missing {probe}")
        proc = subprocess.run(
            [sys.executable, str(probe), "--root", str(root)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
        )
        if proc.returncode != 0:
            raise OtaHealthCheckError(
                "health_probe_exit_nonzero",
                f"rc={proc.returncode} stderr={proc.stderr.strip()}",
            )
        try:
            res = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise OtaHealthCheckError("health_probe_invalid_json", proc.stdout) from exc
        if not isinstance(res, dict) or res.get("status") != "healthy" or res.get("version") != custom["version"]:
            raise OtaHealthCheckError("health_check_unhealthy", f"unexpected probe result: {res!r}")
        return res

    def _rollback_to_lkg(
        self,
        *,
        lkg: Mapping[str, Any],
        db_backup_path: Optional[Path],
        failed_custom: Optional[Mapping[str, Any]],
        reason: str,
        checkpoint: Optional[Mapping[str, Any]],
    ) -> Dict[str, Any]:
        lkg_release = Path(lkg["release_path"])
        if not lkg_release.is_dir():
            raise OtaClientError("lkg_release_missing", f"cannot rollback; missing {lkg_release}")
        if failed_custom is not None:
            self._record_failed_release(
                str(failed_custom["version"]),
                str(failed_custom["sha256"]),
                reason,
            )
        try:
            if db_backup_path is not None:
                self.store.restore_from(db_backup_path, expected_schema=int(lkg["db_schema_version"]))
        except OtaMigrationError as exc:
            if exc.code != "forward_fix_required":
                raise
            self.store.set_dispatch_mode("draining")
            result = {
                "status": "forward_fix_required",
                "active_version": self.current_version(),
                "failed_version": failed_custom["version"] if failed_custom else None,
                "reason": str(exc),
            }
            self._record_history({"event": "forward_fix_required", **result})
            _atomic_write_bytes(self.journal_path, canonical_json({"state": result["status"]}))
            return result
        _atomic_symlink(lkg_release, self.current_link)
        recovery = (
            self.store.verify_recovery_readback(checkpoint)
            if checkpoint is not None
            else {"tasks_count": None, "plugins_count": None}
        )
        self.store.set_dispatch_mode("active")
        _atomic_write_bytes(
            self.journal_path,
            canonical_json(
                {
                    "state": "rolled_back",
                    "restored_version": lkg["version"],
                    "failed_version": failed_custom["version"] if failed_custom else None,
                    "reason": reason,
                    "timestamp": format_utc_timestamp(datetime.now(timezone.utc)),
                }
            ),
            mode=0o644,
        )
        self._record_history(
            {
                "event": "auto_rollback",
                "restored_version": lkg["version"],
                "failed_version": failed_custom["version"] if failed_custom else None,
                "reason": reason,
                "timestamp": format_utc_timestamp(datetime.now(timezone.utc)),
            }
        )
        return {
            "status": "rolled_back",
            "active_version": lkg["version"],
            "failed_version": failed_custom["version"] if failed_custom else None,
            "reason": reason,
            "recovery": recovery,
        }

    def recover_interrupted_update(self) -> Optional[Dict[str, Any]]:
        """Recover cleanly from a crash/power interruption recorded in ota_journal.json."""
        enforce_platform_ota_guard(self.platform)
        with self._update_lock():
            return self._recover_interrupted_update()

    def _pending_transaction(self) -> Optional[Dict[str, Any]]:
        if not self.journal_path.is_file():
            return None
        journal = json.loads(self.journal_path.read_text(encoding="utf-8"))
        if journal.get("state") in ("committed", "rolled_back", "rollback_refused", "forward_fix_required", None):
            return None
        return journal

    def _recover_interrupted_update(self) -> Optional[Dict[str, Any]]:
        journal = self._pending_transaction()
        if journal is None:
            return None
        if journal["state"] == "verified":
            self._commit_verified_update(journal)
            return {"status": "updated", "active_version": journal["to_version"]}
        if journal["state"] == "emergency_rollback":
            return self._finish_emergency_rollback(journal)
        lkg = json.loads(self.lkg_path.read_bytes())
        db_backup = Path(journal["db_backup_path"]) if journal.get("db_backup_path") else None
        return self._rollback_to_lkg(
            lkg=lkg,
            db_backup_path=db_backup,
            failed_custom=journal.get("target_custom"),
            reason=f"interrupted_in_state:{journal['state']}",
            checkpoint=journal.get("checkpoint"),
        )

    def _commit_verified_update(self, journal: Mapping[str, Any]) -> None:
        new_lkg = journal["verified_lkg"]
        _atomic_symlink(Path(journal["lkg_path"]), self.previous_link)
        _atomic_write_bytes(self.lkg_path, canonical_json(new_lkg))
        self.store.set_dispatch_mode("active")
        self._record_history(
            {
                "event": "upgrade_committed",
                "from_version": journal["from_version"],
                "to_version": journal["to_version"],
                "sha256": new_lkg["sha256"],
                "candidate_sha": new_lkg["candidate_sha"],
                "paired_sha": new_lkg["paired_sha"],
                "timestamp": new_lkg["committed_at"],
            }
        )
        _atomic_write_bytes(
            self.journal_path,
            canonical_json({"state": "committed", "from_version": journal["from_version"], "to_version": journal["to_version"]}),
        )

    def emergency_rollback(self) -> Dict[str, Any]:
        """Switch to the previous local release only when its database schema is compatible."""
        enforce_platform_ota_guard(self.platform)
        with self._update_lock():
            interrupted = self._recover_interrupted_update()
            if interrupted is not None and interrupted["status"] != "updated":
                return interrupted
            if not self.previous_link.is_symlink() or self.previous_link.resolve() == self.current_link.resolve():
                raise OtaClientError("no_rollback_target", "no previous local LKG install available")
            prev_dir = self.previous_link.resolve()
            manifest_path = prev_dir / "manifest.json"
            if not prev_dir.is_relative_to(self.releases_dir) or not manifest_path.is_file():
                raise OtaClientError("invalid_rollback_target", "previous release directory or manifest missing")
            prev = json.loads(manifest_path.read_bytes())
            prev_ver = prev["version"]
            cur_ver = self.current_version()
            parse_semver(prev_ver)
            parse_semver(cur_ver)
            prev_schema = int(prev.get("db_schema_version", 1))
            lkg = json.loads(self.lkg_path.read_bytes())
            backups = sorted(
                self.backups_dir.glob(f"{prev_ver}-to-{cur_ver}-*.sqlite3"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            journal = {
                "state": "emergency_rollback",
                "from_version": cur_ver,
                "from_sha256": lkg.get("sha256") if lkg.get("version") == cur_ver else None,
                "to_version": prev_ver,
                "to_path": str(prev_dir),
                "to_schema": prev_schema,
                "db_backup_path": str(backups[0]) if backups else None,
                "dispatch_mode": self.store.dispatch_mode(),
            }
            _atomic_write_bytes(self.journal_path, canonical_json(journal))
            return self._finish_emergency_rollback(journal)

    def _finish_emergency_rollback(self, journal: Mapping[str, Any]) -> Dict[str, Any]:
        self.store.set_dispatch_mode("draining")
        try:
            if journal["db_backup_path"]:
                self.store.restore_from(Path(journal["db_backup_path"]), expected_schema=journal["to_schema"])
            elif self.store.schema_info()[0] != journal["to_schema"]:
                raise OtaMigrationError("forward_fix_required", "no compatible database backup markers available")
        except OtaMigrationError:
            self.store.set_dispatch_mode(journal["dispatch_mode"])
            _atomic_write_bytes(self.journal_path, canonical_json({"state": "rollback_refused"}))
            raise

        if journal["from_sha256"]:
            self._record_failed_release(journal["from_version"], journal["from_sha256"], "emergency_rollback")
        _atomic_symlink(Path(journal["to_path"]), self.current_link)
        schema, migration = self.store.schema_info()
        now = format_utc_timestamp(datetime.now(timezone.utc))
        new_lkg = {
            "version": journal["to_version"],
            "release_path": journal["to_path"],
            "db_schema_version": schema,
            "migration_id": migration,
            "rolled_back_at": now,
        }
        _atomic_write_bytes(self.lkg_path, canonical_json(new_lkg))
        self.store.set_dispatch_mode("active")
        self._record_history({"event": "manual_rollback", "from_version": journal["from_version"],
                              "restored_version": journal["to_version"], "timestamp": now})
        _atomic_write_bytes(self.journal_path, canonical_json({"state": "rolled_back"}))
        return {"status": "rolled_back", "from_version": journal["from_version"],
                "active_version": journal["to_version"], "release_path": journal["to_path"]}

    def install_update(
        self,
        staged: StagedRelease,
        *,
        now: Optional[datetime] = None,
        simulate_crash_before_health: bool = False,
    ) -> Dict[str, Any]:
        """Atomically switch to *staged* release with task drain, DB backup, health check, and auto-rollback."""
        enforce_platform_ota_guard(self.platform)
        custom = staged.custom
        ts_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

        with self._update_lock(), tempfile.TemporaryDirectory(prefix="install-", dir=self.staging_dir) as temp:
            if self._pending_transaction() is not None:
                raise OtaConcurrencyError("ota_recovery_required", "recover the interrupted OTA before installing")
            lkg = json.loads(self.lkg_path.read_text(encoding="utf-8"))
            from_ver = self.current_version()
            to_ver = str(custom["version"])

            if compare_versions(to_ver, from_ver) <= 0:
                raise OtaCompatibilityError(
                    "downgrade_rejected",
                    f"refusing install of {to_ver} onto {from_ver}",
                )
            if compare_versions(from_ver, custom["min_compatible_version"]) < 0:
                raise OtaCompatibilityError(
                    "min_compatible_version_unmet",
                    f"{from_ver} < min_compatible_version {custom['min_compatible_version']}",
                )

            required_free = max(int(custom["length"]) * 2, self.min_free_bytes)
            self._check_disk_space(required_free)

            live_schema, _ = self.store.schema_info()
            target_schema = int(custom["db_schema_version"])
            target_mig = str(custom["migration_id"])
            if target_schema < live_schema:
                raise OtaMigrationError(
                    "irreversible_schema_downgrade_refused",
                    f"cannot downgrade schema {live_schema} -> {target_schema}",
                )

            work = Path(temp)
            prepared = self._prepare_release(staged, work, ts_now)
            try:
                self._run_preflight(prepared, custom, work)
            except (ValueError, OSError, SyntaxError, subprocess.TimeoutExpired, OtaHealthCheckError) as exc:
                self._record_failed_release(to_ver, str(custom["sha256"]), "preflight_failed")
                self._record_history(
                    {"event": "preflight_failed", "from_version": from_ver, "to_version": to_ver,
                     "sha256": custom["sha256"], "timestamp": format_utc_timestamp(ts_now)}
                )
                raise OtaHealthCheckError("preflight_failed", str(exc)) from exc

            # Prepare the executable and backup before pausing dispatch.
            release_dest = self.releases_dir / f"{to_ver}-{custom['sha256'][:12]}"
            if release_dest.exists():
                shutil.rmtree(release_dest)
            shutil.copytree(prepared, release_dest)
            attempt = work.name
            db_backup_path = self.backups_dir / f"{from_ver}-to-{to_ver}-{attempt}.sqlite3"
            self.store.backup_to(db_backup_path)
            journal = {
                "state": "migrating",
                "from_version": from_ver,
                "to_version": to_ver,
                "lkg_path": lkg["release_path"],
                "db_backup_path": str(db_backup_path),
                "target_custom": custom,
            }
            _atomic_write_bytes(self.journal_path, canonical_json(journal))
            checkpoint = self.store.checkpoint_and_drain(f"cp-{from_ver}-to-{to_ver}-{attempt}", now=ts_now)
            journal["checkpoint"] = checkpoint
            _atomic_write_bytes(self.journal_path, canonical_json(journal))

            migrated = target_schema > live_schema
            try:
                if migrated:
                    if self._migration_fn is not None:
                        self._migration_fn(self.store, custom)
                    else:
                        self.store.apply_forward_migration(target_schema, target_mig)
                    if self.store.schema_info() != (target_schema, target_mig):
                        raise OtaMigrationError("migration_schema_mismatch", "migration did not reach signed schema")
            except Exception as exc:
                result = self._rollback_to_lkg(
                    lkg=lkg, db_backup_path=db_backup_path, failed_custom=custom,
                    reason=f"migration_failed:{exc}", checkpoint=checkpoint,
                )
                if result["status"] == "forward_fix_required":
                    return result
                raise OtaMigrationError("migration_failed", str(exc)) from exc

            journal["state"] = "switched_pending_health"
            _atomic_write_bytes(self.journal_path, canonical_json(journal))
            _atomic_symlink(release_dest, self.current_link)

            if simulate_crash_before_health:
                raise OtaClientError("simulated_power_interruption", "interrupted after switch before health check")

            # 4. Real health check & post-upgrade recovery readback
            try:
                health = self._run_health_check(self.current_link, custom)
                recovery = self.store.verify_recovery_readback(checkpoint)
            except Exception as exc:
                return self._rollback_to_lkg(
                    lkg=lkg,
                    db_backup_path=db_backup_path,
                    failed_custom=custom,
                    reason=str(exc),
                    checkpoint=checkpoint,
                )

            # 5. Commit new LKG (never modifies/weakens TUF trusted state)
            new_lkg = {
                "version": to_ver,
                "release_path": str(release_dest),
                "sha256": custom["sha256"],
                "candidate_sha": custom["candidate_sha"],
                "paired_sha": custom["paired_sha"],
                "db_schema_version": target_schema,
                "migration_id": self.store.schema_info()[1],
                "committed_at": format_utc_timestamp(ts_now),
            }
            journal.update(state="verified", verified_lkg=new_lkg)
            _atomic_write_bytes(self.journal_path, canonical_json(journal))
            self._commit_verified_update(journal)
            return {
                "status": "updated",
                "from_version": from_ver,
                "active_version": to_ver,
                "sha256": custom["sha256"],
                "health": health,
                "recovery": recovery,
                "checkpoint": checkpoint,
                "migrated": migrated,
            }

    def apply_update(
        self,
        *,
        manual: bool = False,
        now: Optional[datetime] = None,
        simulate_crash_before_health: bool = False,
    ) -> Dict[str, Any]:
        """End-to-end check -> download -> verify -> drain -> swap -> health -> commit/rollback."""
        enforce_platform_ota_guard(self.platform)
        if not manual and not self.auto_update_enabled:
            return {
                "status": "skipped",
                "reason": "auto_update_disabled",
                "active_version": self.current_version(),
            }
        candidate = self.check_for_update(now=now)
        if candidate is None:
            return {
                "status": "up_to_date",
                "active_version": self.current_version(),
            }
        staged = self.download_update(candidate)
        try:
            return self.install_update(staged, now=now, simulate_crash_before_health=simulate_crash_before_health)
        finally:
            shutil.rmtree(staged.archive_path.parent, ignore_errors=True)
