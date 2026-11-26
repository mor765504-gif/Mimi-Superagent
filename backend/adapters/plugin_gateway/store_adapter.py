"""Canonical durable plugin state store adapter (V17P-W06).

Persists authoritative desired/package state atomically at `<state_root>/plugins/state.json`
strictly via frozen W02 `PluginStoreLayout` and `validate_state_store_document`:
- NEVER creates a second SQLite database (`.sqlite`, `.sqlite3`, `.db`, `.db-wal`, `.db-shm`).
- NEVER persists `runtime_state="ready"` or raw secret literals in `state.json` or metadata.
- Stores auxiliary non-secret gateway metadata (installation descriptors, sanitized configs,
  grant references, and W07 revocation/ABA fence watermarks) atomically under
  `<state_root>/plugins/cache/gateway-meta.json`.
- Derives cold-restart reconciliation by inspecting actual running PIDs/handles and active
  pointers (NEVER projects `runtime_state="ready"` from persisted metadata alone).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import fcntl
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    PluginContractError,
    PluginDescriptor,
    PluginStoreLayout,
    SECRET_FIELD_NAMES,
    STORE_SCHEMA_VERSION,
    assert_no_second_sqlite_db,
    contains_secret_literal,
    validate_plugin_descriptor,
    validate_plugin_id,
    validate_state_store_document,
)
from adapters.plugin_gateway.contracts.errors import check_json_value, has_path_traversal

GATEWAY_META_SCHEMA_VERSION = "v17p-gateway-meta/1"
GATEWAY_META_FILENAME = "gateway-meta.json"
STATE_LOCK_FILENAME = "gateway-state.lock"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def is_pid_alive(pid: int | None) -> bool:
    """Return True if an OS process with `pid` currently exists."""
    if type(pid) is not int or pid <= 0 or pid > 0x7FFFFFFF:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


def assert_no_secrets_in_payload(value: Any, path: str = "$") -> None:
    """Fail closed if any nested string or field carries raw secret literals or secret keys."""
    if isinstance(value, str):
        if contains_secret_literal(value):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Persisted plugin state/config must never contain raw secret literals",
                path=path,
            )
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in SECRET_FIELD_NAMES:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Secret field {k!r} is strictly forbidden in persisted plugin config/state",
                    path=f"{path}.{k}",
                )
            assert_no_secrets_in_payload(v, f"{path}.{k}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            assert_no_secrets_in_payload(item, f"{path}[{idx}]")


def _empty_state_doc(now_iso: str | None = None) -> dict[str, Any]:
    return {
        "schema_version": STORE_SCHEMA_VERSION,
        "contract_version": CONTRACT_VERSION,
        "updated_at": now_iso or utc_now_iso(),
        "installations": {},
    }


def _empty_meta_doc(now_iso: str | None = None) -> dict[str, Any]:
    return {
        "schema_version": GATEWAY_META_SCHEMA_VERSION,
        "contract_version": CONTRACT_VERSION,
        "updated_at": now_iso or utc_now_iso(),
        "descriptors": {},
        "configs": {},
        "grant_refs": {},
        "fence_state": {},
    }


def _write_json_atomic(target: Path, payload: Mapping[str, Any], *, mode: int = 0o600) -> None:
    assert_no_second_sqlite_db(str(target), "$.path")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    serialized = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    raw = serialized.encode("utf-8")

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class PluginStoreAdapter:
    """Atomic, fail-closed canonical plugin state store backed by `PluginStoreLayout`."""

    def __init__(self, state_root: Path | str) -> None:
        resolved_root = Path(state_root).resolve()
        self.layout = PluginStoreLayout(resolved_root)
        self._thread_lock = threading.RLock()
        self.ensure_layout()

    @property
    def state_root(self) -> Path:
        return self.layout.state_root

    @property
    def state_file(self) -> Path:
        return self.layout.state_file

    @property
    def metadata_file(self) -> Path:
        return self.layout.cache_entry(GATEWAY_META_FILENAME)

    def ensure_layout(self) -> None:
        self.layout.plugins_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for directory in self.layout.canonical_directories():
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    @contextmanager
    def _locked(self):
        with self._thread_lock:
            self.ensure_layout()
            lock_path = self.layout.staging_entry(STATE_LOCK_FILENAME)
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)

    # ------------------------------------------------------------------
    # Authoritative `<state_root>/plugins/state.json`
    # ------------------------------------------------------------------

    def read_state(self) -> dict[str, Any]:
        with self._locked():
            return self._read_state_unlocked()

    def _read_state_unlocked(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return _empty_state_doc()
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PluginContractError("E_BAD_MANIFEST", f"Malformed plugin state.json: {exc}") from exc
        return validate_state_store_document(raw)

    def write_state(self, doc: Mapping[str, Any]) -> dict[str, Any]:
        with self._locked():
            return self._write_state_unlocked(doc)

    def _write_state_unlocked(self, doc: Mapping[str, Any]) -> dict[str, Any]:
        validated = validate_state_store_document(dict(doc))
        _write_json_atomic(self.state_file, validated, mode=0o600)
        return validated

    def list_installations(self) -> dict[str, dict[str, Any]]:
        doc = self.read_state()
        return {pid: dict(rec) for pid, rec in doc.get("installations", {}).items()}

    def get_installation(self, plugin_id: str) -> dict[str, Any] | None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        doc = self.read_state()
        rec = doc.get("installations", {}).get(pid)
        return dict(rec) if rec is not None else None

    def upsert_installation(self, record: Mapping[str, Any]) -> dict[str, Any]:
        rec = dict(record)
        pid = validate_plugin_id(rec.get("plugin_id", ""), "$.plugin_id")
        if "runtime_state" in rec:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Observed runtime_state must not be persisted in state.json",
                path=f"$.installations.{pid}.runtime_state",
            )
        with self._locked():
            doc = self._read_state_unlocked()
            installations = dict(doc.get("installations", {}))
            installations[pid] = rec
            updated = {
                "schema_version": STORE_SCHEMA_VERSION,
                "contract_version": CONTRACT_VERSION,
                "updated_at": utc_now_iso(),
                "installations": installations,
            }
            saved = self._write_state_unlocked(updated)
            return dict(saved["installations"][pid])

    def update_installation(
        self,
        plugin_id: str,
        updater: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._locked():
            doc = self._read_state_unlocked()
            installations = dict(doc.get("installations", {}))
            existing = installations.get(pid)
            if existing is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")
            next_rec = updater(dict(existing))
            installations[pid] = next_rec
            updated = {
                "schema_version": STORE_SCHEMA_VERSION,
                "contract_version": CONTRACT_VERSION,
                "updated_at": utc_now_iso(),
                "installations": installations,
            }
            saved = self._write_state_unlocked(updated)
            return dict(saved["installations"][pid])

    def remove_installation(self, plugin_id: str) -> bool:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._locked():
            doc = self._read_state_unlocked()
            installations = dict(doc.get("installations", {}))
            existed = pid in installations
            if not existed:
                return False
            del installations[pid]
            updated = {
                "schema_version": STORE_SCHEMA_VERSION,
                "contract_version": CONTRACT_VERSION,
                "updated_at": utc_now_iso(),
                "installations": installations,
            }
            self._write_state_unlocked(updated)
            return True

    # ------------------------------------------------------------------
    # Auxiliary non-secret gateway metadata (`cache/gateway-meta.json`)
    # ------------------------------------------------------------------

    def read_metadata(self) -> dict[str, Any]:
        with self._locked():
            return self._read_metadata_unlocked()

    def _read_metadata_unlocked(self) -> dict[str, Any]:
        if not self.metadata_file.exists():
            return _empty_meta_doc()
        try:
            raw = json.loads(self.metadata_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PluginContractError("E_BAD_MANIFEST", f"Malformed gateway-meta.json: {exc}") from exc
        if not isinstance(raw, dict) or raw.get("schema_version") != GATEWAY_META_SCHEMA_VERSION:
            raise PluginContractError("E_BAD_MANIFEST", "Invalid gateway-meta.json schema")
        assert_no_secrets_in_payload(raw, "$")
        return {
            "schema_version": GATEWAY_META_SCHEMA_VERSION,
            "contract_version": CONTRACT_VERSION,
            "updated_at": raw.get("updated_at", utc_now_iso()),
            "descriptors": dict(raw.get("descriptors") or {}),
            "configs": dict(raw.get("configs") or {}),
            "grant_refs": dict(raw.get("grant_refs") or {}),
            "fence_state": dict(raw.get("fence_state") or {}),
        }

    def _write_metadata_unlocked(self, meta: Mapping[str, Any]) -> dict[str, Any]:
        doc = {
            "schema_version": GATEWAY_META_SCHEMA_VERSION,
            "contract_version": CONTRACT_VERSION,
            "updated_at": utc_now_iso(),
            "descriptors": dict(meta.get("descriptors") or {}),
            "configs": dict(meta.get("configs") or {}),
            "grant_refs": dict(meta.get("grant_refs") or {}),
            "fence_state": dict(meta.get("fence_state") or {}),
        }
        check_json_value(doc, "$", code="E_BAD_MANIFEST")
        assert_no_secrets_in_payload(doc, "$")
        _write_json_atomic(self.metadata_file, doc, mode=0o600)
        return doc

    def save_descriptor(self, descriptor: PluginDescriptor | Mapping[str, Any]) -> dict[str, Any]:
        validated = descriptor if isinstance(descriptor, PluginDescriptor) else validate_plugin_descriptor(descriptor)
        desc_dict = validated.to_dict()
        assert_no_secrets_in_payload(desc_dict, "$.descriptor")
        with self._locked():
            meta = self._read_metadata_unlocked()
            meta["descriptors"][validated.plugin_id] = desc_dict
            self._write_metadata_unlocked(meta)
        return desc_dict

    def get_descriptor(self, plugin_id: str) -> dict[str, Any] | None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        meta = self.read_metadata()
        desc = meta["descriptors"].get(pid)
        return dict(desc) if isinstance(desc, dict) else None

    def save_config(self, plugin_id: str, config: Mapping[str, Any]) -> dict[str, Any]:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        if not isinstance(config, Mapping):
            raise PluginContractError("E_BAD_MANIFEST", "Plugin config must be a JSON object", path="$.config")
        cfg_copy = dict(config)
        check_json_value(cfg_copy, "$.config", code="E_BAD_MANIFEST")
        assert_no_secrets_in_payload(cfg_copy, "$.config")
        if "runtime_state" in cfg_copy:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Plugin config must not persist runtime_state",
                path="$.config.runtime_state",
            )
        with self._locked():
            meta = self._read_metadata_unlocked()
            meta["configs"][pid] = cfg_copy
            self._write_metadata_unlocked(meta)
        return cfg_copy

    def get_config(self, plugin_id: str) -> dict[str, Any]:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        meta = self.read_metadata()
        cfg = meta["configs"].get(pid)
        return dict(cfg) if isinstance(cfg, dict) else {}

    def save_grant_ref(self, grant_id: str, grant_record: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(grant_id, str) or not grant_id.strip():
            raise PluginContractError("E_BAD_MANIFEST", "grant_id must be a non-empty string", path="$.grant_id")
        rec = dict(grant_record)
        check_json_value(rec, "$.grant_ref", code="E_BAD_MANIFEST")
        assert_no_secrets_in_payload(rec, "$.grant_ref")
        with self._locked():
            meta = self._read_metadata_unlocked()
            meta["grant_refs"][grant_id] = rec
            self._write_metadata_unlocked(meta)
        return rec

    def mark_grant_ref_revoked(self, grant_id: str, *, reason: str = "grant_revoked") -> None:
        with self._locked():
            meta = self._read_metadata_unlocked()
            rec = meta["grant_refs"].get(grant_id)
            if isinstance(rec, dict):
                rec = dict(rec)
                rec["revoked"] = True
                rec["revoked_reason"] = reason
                meta["grant_refs"][grant_id] = rec
                self._write_metadata_unlocked(meta)

    def mark_plugin_grants_revoked(self, plugin_id: str, *, reason: str = "plugin_disabled") -> None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._locked():
            meta = self._read_metadata_unlocked()
            changed = False
            for gid, rec in list(meta["grant_refs"].items()):
                if isinstance(rec, dict) and rec.get("plugin_id") == pid:
                    updated = dict(rec)
                    updated["revoked"] = True
                    updated["revoked_reason"] = reason
                    meta["grant_refs"][gid] = updated
                    changed = True
            if changed:
                self._write_metadata_unlocked(meta)

    def list_grant_refs(self, plugin_id: str | None = None) -> list[dict[str, Any]]:
        meta = self.read_metadata()
        out = []
        for gid, rec in meta["grant_refs"].items():
            if not isinstance(rec, dict):
                continue
            if plugin_id is not None and rec.get("plugin_id") != plugin_id:
                continue
            item = dict(rec)
            item.setdefault("grant_id", gid)
            out.append(item)
        return out

    def save_fence_state(self, snapshot: Mapping[str, Any]) -> None:
        snap = dict(snapshot)
        check_json_value(snap, "$.fence_state", code="E_BAD_MANIFEST")
        assert_no_secrets_in_payload(snap, "$.fence_state")
        with self._locked():
            meta = self._read_metadata_unlocked()
            meta["fence_state"] = snap
            self._write_metadata_unlocked(meta)

    def load_fence_state(self) -> dict[str, Any]:
        meta = self.read_metadata()
        return dict(meta.get("fence_state") or {})

    def delete_plugin_metadata(self, plugin_id: str) -> None:
        """Delete gateway descriptor/config for a removed plugin (preserves fence_state & domain data)."""
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._locked():
            meta = self._read_metadata_unlocked()
            meta["descriptors"].pop(pid, None)
            meta["configs"].pop(pid, None)
            for gid, rec in list(meta["grant_refs"].items()):
                if isinstance(rec, dict) and rec.get("plugin_id") == pid:
                    meta["grant_refs"].pop(gid, None)
            self._write_metadata_unlocked(meta)

    # ------------------------------------------------------------------
    # Active pointer inspection & cold-restart reconciliation
    # ------------------------------------------------------------------

    def read_active_pointer(self, plugin_id: str) -> str | None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        ptr = self.layout.active_pointer(pid)
        try:
            if ptr.is_symlink():
                return os.readlink(ptr)
        except OSError:
            return None
        return None

    def resolve_active_package_dir(self, plugin_id: str) -> Path | None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        rec = self.get_installation(pid)
        if rec is None:
            return None
        version = rec.get("active_version")
        if not version:
            return None
        pkg_dir = self.layout.package_dir(pid, version)
        if pkg_dir.is_dir():
            return pkg_dir
        return None

    def reconcile_cold_restart(
        self,
        *,
        live_pids: Mapping[str, int | None] | None = None,
        live_handles: Mapping[str, Any] | None = None,
        pid_checker: Callable[[int | None], bool] = is_pid_alive,
    ) -> dict[str, Any]:
        """Reconcile persisted package state against actual running PIDs/handles.

        NEVER projects `runtime_state="ready"` from persisted metadata alone:
        - No verified live process/handle -> `runtime_state = "stopped"`, `needs_probe = True`.
        - Live PID/handle observed without fresh probe -> `runtime_state = "unknown"`, `needs_probe = True`.
        """
        state_doc = self.read_state()
        live_pids_map = dict(live_pids or {})
        live_handles_map = dict(live_handles or {})
        reconciled_at = utc_now_iso()
        plugins_report: dict[str, dict[str, Any]] = {}

        for pid, rec in state_doc.get("installations", {}).items():
            observed_pid = live_pids_map.get(pid)
            pid_alive = bool(observed_pid is not None and pid_checker(observed_pid))
            handle = live_handles_map.get(pid)
            handle_alive = bool(
                handle is not None
                and (
                    getattr(handle, "is_connected", False)
                    or getattr(handle, "is_running", False)
                )
            )
            active_target = self.read_active_pointer(pid)
            active_version = rec.get("active_version")
            expected_target = f"../packages/{pid}/{active_version}" if active_version else None
            active_pkg_exists = bool(
                active_version and self.layout.package_dir(pid, active_version).is_dir()
            )
            # Never claim READY from persisted metadata alone!
            observed_runtime_state = "unknown" if (pid_alive or handle_alive) else "stopped"
            plugins_report[pid] = {
                "plugin_id": pid,
                "installation_id": rec["installation_id"],
                "generation": rec["generation"],
                "package_state": rec["package_state"],
                "active_version": active_version,
                "desired_version": rec.get("desired_version"),
                "enabled": rec["enabled"],
                "projection_flags": list(rec.get("projection_flags") or ()),
                "runtime_state": observed_runtime_state,
                "observed_pid": observed_pid if pid_alive else None,
                "pid_alive": pid_alive,
                "handle_alive": handle_alive,
                "active_pointer_target": active_target,
                "active_pointer_matches": active_target == expected_target if expected_target else active_target is None,
                "active_package_exists": active_pkg_exists,
                "needs_probe": True,
            }

        # Verify no forbidden SQLite files exist anywhere under plugins root
        for root_dir, _, filenames in os.walk(self.layout.plugins_root):
            for fname in filenames:
                if has_path_traversal(fname):
                    continue
                assert_no_second_sqlite_db(os.path.join(root_dir, fname), "$.store")

        return {
            "reconciled_at": reconciled_at,
            "state_file": str(self.state_file),
            "plugins": plugins_report,
        }
