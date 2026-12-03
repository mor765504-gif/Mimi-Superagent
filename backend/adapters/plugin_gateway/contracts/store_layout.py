"""Canonical Store Layout Contract for V17P plugin state and package storage.

Defines:
- `<state_root>/plugins/state.json` (authoritative additive JSON store alongside existing Core state;
  NO second SQLite DB, NO Core schema migration breaking `test_public_extract.py`)
- `<state_root>/plugins/{packages,staging,active,cache,domain}/`

Enforces path containment (no `..` traversal, no absolute injection, no SQLite DB creation).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

from .errors import (
    CONTRACT_VERSION,
    PluginContractError,
    SECRET_FIELD_NAMES,
    STORE_SCHEMA_VERSION,
    check_json_value,
    contains_secret_literal,
    has_path_traversal,
    require_bool,
    require_cond,
    require_int,
    require_iso_timestamp,
    require_mapping,
    require_nonblank_str,
)
from .lifecycle import PACKAGE_STATES, PROJECTION_FLAGS
from .manifest import SUPPORTED_SOURCE_KINDS, SourceRef, validate_plugin_id, validate_semver

PLUGINS_ROOT_DIRNAME = "plugins"
STATE_FILENAME = "state.json"
CANONICAL_SUBDIRS = ("packages", "staging", "active", "cache", "domain")
FORBIDDEN_DB_EXTENSIONS = (".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")

SAFE_ENTRY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def assert_no_second_sqlite_db(path_str: str, path: str = "$.path") -> None:
    lower = path_str.lower()
    for ext in FORBIDDEN_DB_EXTENSIONS:
        if lower.endswith(ext):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Second SQLite database file ({ext}) is forbidden under plugin store layout",
                path=path,
            )


def _safe_segment(value: str, path: str) -> str:
    text_val = require_nonblank_str(value, path, max_len=128)
    if (
        has_path_traversal(text_val)
        or "/" in text_val
        or "\\" in text_val
        or text_val in (".", "..")
        or not SAFE_ENTRY_NAME_RE.fullmatch(text_val)
    ):
        raise PluginContractError("E_BAD_MANIFEST", "Path segment must be a safe filename without traversal", path=path)
    assert_no_second_sqlite_db(text_val, path)
    return text_val


@dataclass(frozen=True)
class PluginStoreLayout:
    state_root: Path

    def __post_init__(self):
        raw = str(self.state_root)
        if not raw or "\x00" in raw:
            raise PluginContractError("E_BAD_MANIFEST", "state_root must be a valid non-empty path", path="$.state_root")
        if has_path_traversal(raw):
            raise PluginContractError("E_BAD_MANIFEST", "state_root must not contain '..' segments", path="$.state_root")
        p = Path(self.state_root)
        if not p.is_absolute():
            raise PluginContractError("E_BAD_MANIFEST", "state_root must be an absolute path", path="$.state_root")
        object.__setattr__(self, "state_root", p)

    @property
    def plugins_root(self) -> Path:
        return self.state_root / PLUGINS_ROOT_DIRNAME

    @property
    def state_file(self) -> Path:
        return self.plugins_root / STATE_FILENAME

    @property
    def packages_dir(self) -> Path:
        return self.plugins_root / "packages"

    @property
    def staging_dir(self) -> Path:
        return self.plugins_root / "staging"

    @property
    def active_dir(self) -> Path:
        return self.plugins_root / "active"

    @property
    def cache_dir(self) -> Path:
        return self.plugins_root / "cache"

    @property
    def domain_dir(self) -> Path:
        return self.plugins_root / "domain"

    def canonical_directories(self) -> tuple[Path, ...]:
        return tuple(self.plugins_root / sub for sub in CANONICAL_SUBDIRS)

    def package_dir(self, plugin_id: str, version: str) -> Path:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        ver = validate_semver(version, "$.version")
        return self.packages_dir / pid / ver

    def staging_entry(self, stage_id: str) -> Path:
        sid = _safe_segment(stage_id, "$.stage_id")
        return self.staging_dir / sid

    def active_pointer(self, plugin_id: str) -> Path:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        return self.active_dir / pid

    def cache_entry(self, name: str) -> Path:
        cname = _safe_segment(name, "$.cache_name")
        return self.cache_dir / cname

    def domain_dir_for(self, plugin_id: str) -> Path:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        return self.domain_dir / pid

    def resolve_contained_path(self, subdir: str, *parts: str) -> Path:
        require_cond(
            subdir in CANONICAL_SUBDIRS,
            "E_BAD_MANIFEST",
            f"Unknown canonical plugin store subdir {subdir!r}",
            path="$.subdir",
        )
        require_cond(len(parts) > 0, "E_BAD_MANIFEST", "At least one relative path segment is required", path="$.parts")
        rel = PurePosixPath()
        for idx, part in enumerate(parts):
            seg = _safe_segment(part, f"$.parts[{idx}]")
            rel = rel / seg
        base = self.plugins_root / subdir
        candidate = base / Path(*rel.parts)
        assert_no_second_sqlite_db(str(candidate), "$.path")
        return candidate


def _scan_store_for_secrets(value, path: str) -> None:
    if isinstance(value, str):
        if contains_secret_literal(value):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "state.json must never persist raw secrets or tokens",
                path=path,
            )
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if k.lower() in SECRET_FIELD_NAMES:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Forbidden secret field {k!r} in state.json",
                    path=f"{path}.{k}",
                )
            _scan_store_for_secrets(v, f"{path}.{k}")
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _scan_store_for_secrets(item, f"{path}[{idx}]")


def validate_state_store_document(payload) -> dict:
    """Validate `<state_root>/plugins/state.json` additive store schema.

    Persists desired/package state only — NEVER persists runtime `ready` claims or raw secrets.
    """
    obj = require_mapping(payload, "$")
    check_json_value(obj, "$")
    allowed_top = {"schema_version", "contract_version", "updated_at", "installations"}
    unknown_top = set(obj.keys()) - allowed_top
    if unknown_top:
        raise PluginContractError("E_BAD_MANIFEST", f"Unknown state.json top-level fields: {sorted(unknown_top)}", path="$")
    require_cond(
        obj.get("schema_version") == STORE_SCHEMA_VERSION,
        "E_BAD_MANIFEST",
        f"state.json schema_version must be {STORE_SCHEMA_VERSION!r}",
        path="$.schema_version",
    )
    require_cond(
        obj.get("contract_version") == CONTRACT_VERSION,
        "E_BAD_MANIFEST",
        f"state.json contract_version must be {CONTRACT_VERSION!r}",
        path="$.contract_version",
    )
    require_iso_timestamp(obj.get("updated_at"), "$.updated_at")
    installations = require_mapping(obj.get("installations"), "$.installations")
    _scan_store_for_secrets(dict(obj), "$")

    allowed_record = {
        "installation_id", "plugin_id", "generation", "package_state",
        "desired_version", "active_version", "rollback_version", "enabled",
        "source_kind", "source_ref", "projection_flags", "installed_at",
    }
    for key, rec in installations.items():
        pid = validate_plugin_id(key, f"$.installations.{key}")
        record = require_mapping(rec, f"$.installations.{key}")
        if "runtime_state" in record:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Observed runtime_state must not be persisted as authoritative state in state.json",
                path=f"$.installations.{key}.runtime_state",
            )
        unknown = set(record.keys()) - allowed_record
        if unknown:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Unknown installation record fields: {sorted(unknown)}",
                path=f"$.installations.{key}",
            )
        require_nonblank_str(record.get("installation_id"), f"$.installations.{key}.installation_id", max_len=128)
        rec_pid = validate_plugin_id(record.get("plugin_id"), f"$.installations.{key}.plugin_id")
        require_cond(rec_pid == pid, "E_BAD_MANIFEST", "Record plugin_id must match map key", path=f"$.installations.{key}.plugin_id")
        require_int(record.get("generation"), f"$.installations.{key}.generation", min_value=1)
        pstate = record.get("package_state")
        require_cond(isinstance(pstate, str) and pstate in PACKAGE_STATES, "E_BAD_MANIFEST", f"Invalid package_state {pstate!r}", path=f"$.installations.{key}.package_state")
        if record.get("desired_version") is not None:
            validate_semver(record["desired_version"], f"$.installations.{key}.desired_version")
        if record.get("active_version") is not None:
            validate_semver(record["active_version"], f"$.installations.{key}.active_version")
        if record.get("rollback_version") is not None:
            validate_semver(record["rollback_version"], f"$.installations.{key}.rollback_version")
        require_bool(record.get("enabled"), f"$.installations.{key}.enabled")
        skind = record.get("source_kind")
        require_cond(isinstance(skind, str) and skind in SUPPORTED_SOURCE_KINDS, "E_UNSUPPORTED", f"Unsupported source_kind {skind!r}", path=f"$.installations.{key}.source_kind")
        sref = SourceRef.from_dict(record.get("source_ref"), f"$.installations.{key}.source_ref")
        require_cond(sref.kind == skind, "E_BAD_MANIFEST", "source_ref.kind must match source_kind", path=f"$.installations.{key}.source_ref.kind")
        flags = record.get("projection_flags", ())
        require_cond(isinstance(flags, (list, tuple)), "E_BAD_MANIFEST", "projection_flags must be an array", path=f"$.installations.{key}.projection_flags")
        for idx, flag in enumerate(flags):
            require_cond(isinstance(flag, str) and flag in PROJECTION_FLAGS, "E_BAD_MANIFEST", f"Unknown projection flag {flag!r}", path=f"$.installations.{key}.projection_flags[{idx}]")
        require_iso_timestamp(record.get("installed_at"), f"$.installations.{key}.installed_at")
    return dict(obj)
