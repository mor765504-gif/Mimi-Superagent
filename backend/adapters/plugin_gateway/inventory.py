"""Single logical plugin & capability inventory (V17P-W06).

Aggregates configured and installed plugins across all 4 supported runtime kinds:
- `mcp` (stdio / Streamable HTTP via W05 CanonicalMcpManager)
- `dsh-native` (isolated Node/Cordis via W04/W07 CordisWorkerBridge)
- `hermes-native` (pluggable adapter preserving existing Hermes native seams)
- `external-agent` (pluggable adapter for existing authorized external agent ports)

Guarantees:
- Preserves raw `(raw_provider_id, raw_server_id, raw_tool_name)` completely separate
  from informational `display_alias`. Colliding display aliases NEVER collide in routing.
- Keeps `package_state`, `runtime_state`, `enabled`, `active_grant`, and `projection_flags`
  strictly separated in every catalog projection.
- Immediate tool visibility retirement (`retire_plugin`) on disable, revoke, remove, or crash.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import threading
from typing import Any

from adapters.plugin_gateway.contracts import (
    PACKAGE_STATES,
    PROJECTION_FLAGS,
    PluginContractError,
    RUNTIME_STATES,
    SUPPORTED_CAPABILITY_KINDS,
    SUPPORTED_RUNTIME_KINDS,
    validate_plugin_id,
    validate_semver,
)
from adapters.plugin_gateway.contracts.errors import require_cond, require_nonblank_str
from adapters.plugin_gateway.contracts.manifest import RAW_CAPABILITY_NAME_RE


def _validate_raw_component(value: str, path: str) -> str:
    txt = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=128)
    require_cond(
        RAW_CAPABILITY_NAME_RE.fullmatch(txt) is not None,
        "E_BAD_MANIFEST",
        f"Invalid raw identity component {txt!r}",
        path=path,
    )
    return txt


@dataclass(frozen=True)
class CatalogCapabilityEntry:
    """One callable capability in the unified plugin catalog."""

    plugin_id: str
    installation_id: str
    version: str
    generation: int
    runtime_kind: str
    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    kind: str = "tool"
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})
    output_schema: dict[str, Any] | None = None
    display_alias: str | None = None
    description: str = ""
    mutating: bool = False
    meta: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        validate_plugin_id(self.plugin_id, "$.capability.plugin_id")
        require_nonblank_str(self.installation_id, "$.capability.installation_id", max_len=128)
        validate_semver(self.version, "$.capability.version")
        require_cond(
            type(self.generation) is int and self.generation >= 1,
            "E_BAD_MANIFEST",
            "generation must be an integer >= 1",
            path="$.capability.generation",
        )
        require_cond(
            self.runtime_kind in SUPPORTED_RUNTIME_KINDS,
            "E_UNSUPPORTED",
            f"Unsupported runtime_kind {self.runtime_kind!r}",
            path="$.capability.runtime_kind",
        )
        _validate_raw_component(self.raw_provider_id, "$.capability.raw_provider_id")
        _validate_raw_component(self.raw_server_id, "$.capability.raw_server_id")
        _validate_raw_component(self.raw_tool_name, "$.capability.raw_tool_name")
        require_cond(
            self.kind in SUPPORTED_CAPABILITY_KINDS,
            "E_UNSUPPORTED",
            f"Unsupported capability kind {self.kind!r}",
            path="$.capability.kind",
        )
        if not isinstance(self.input_schema, Mapping):
            object.__setattr__(self, "input_schema", {"type": "object"})
        else:
            object.__setattr__(self, "input_schema", dict(self.input_schema))
        if isinstance(self.output_schema, Mapping):
            object.__setattr__(self, "output_schema", dict(self.output_schema))
        if isinstance(self.meta, Mapping):
            object.__setattr__(self, "meta", dict(self.meta))

    def raw_key(self) -> tuple[str, str, str]:
        return (self.raw_provider_id, self.raw_server_id, self.raw_tool_name)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "installation_id": self.installation_id,
            "version": self.version,
            "generation": self.generation,
            "runtime_kind": self.runtime_kind,
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
            "kind": self.kind,
            "input_schema": dict(self.input_schema),
            "description": self.description,
            "mutating": bool(self.mutating),
        }
        if self.display_alias is not None:
            out["display_alias"] = self.display_alias
        if self.output_schema is not None:
            out["output_schema"] = dict(self.output_schema)
        if self.meta is not None:
            out["_meta"] = dict(self.meta)
        return out


@dataclass
class CatalogPluginEntry:
    """Authoritative catalog record for one installed or registered plugin."""

    plugin_id: str
    installation_id: str
    version: str
    generation: int
    runtime_kind: str
    source_kind: str
    package_state: str = "installed_disabled"
    runtime_state: str = "stopped"
    enabled: bool = False
    active_grant: bool = False
    compatible: bool = True
    compatibility_class: str = "standard_mcp"
    projection_flags: tuple[str, ...] = ()
    raw_provider_id: str = "mcp"
    raw_server_id: str = ""
    display_alias: str | None = None
    capabilities: list[CatalogCapabilityEntry] = field(default_factory=list)
    resources: list[dict[str, Any]] = field(default_factory=list)
    descriptor: dict[str, Any] | None = None
    healthy_probe: bool = False
    probe_observed_at: str | None = None
    last_error: dict[str, Any] | None = None
    active_version: str | None = None
    rollback_version: str | None = None

    def __post_init__(self) -> None:
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        validate_semver(self.version, "$.version")
        if not self.raw_server_id:
            self.raw_server_id = self.plugin_id
        if self.active_version is None:
            self.active_version = self.version
        require_cond(
            self.runtime_kind in SUPPORTED_RUNTIME_KINDS,
            "E_UNSUPPORTED",
            f"Unsupported runtime_kind {self.runtime_kind!r}",
        )
        require_cond(
            self.package_state in PACKAGE_STATES,
            "E_BAD_MANIFEST",
            f"Invalid package_state {self.package_state!r}",
        )
        require_cond(
            self.runtime_state in RUNTIME_STATES,
            "E_BAD_MANIFEST",
            f"Invalid runtime_state {self.runtime_state!r}",
        )
        for flag in self.projection_flags:
            require_cond(
                flag in PROJECTION_FLAGS,
                "E_BAD_MANIFEST",
                f"Invalid projection flag {flag!r}",
            )

    def to_dict(self, *, include_capabilities: bool = True) -> dict[str, Any]:
        callable_caps = (
            [c.raw_tool_name for c in self.capabilities]
            if (
                self.enabled
                and self.active_grant
                and "revoked" not in self.projection_flags
                and self.runtime_state == "ready"
                and self.healthy_probe
            )
            else []
        )
        out: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "installation_id": self.installation_id,
            "version": self.version,
            "active_version": self.active_version,
            "rollback_version": self.rollback_version,
            "generation": self.generation,
            "runtime_kind": self.runtime_kind,
            "source_kind": self.source_kind,
            "compatibility_class": self.compatibility_class,
            "compatible": bool(self.compatible),
            "package_state": self.package_state,
            "runtime_state": self.runtime_state,
            "enabled": bool(self.enabled),
            "active_grant": bool(self.active_grant),
            "healthy_probe": bool(self.healthy_probe),
            "projection_flags": list(self.projection_flags),
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "callable_capability_count": len(self.capabilities),
            "callable_capabilities": callable_caps,
            "resource_count": len(self.resources),
        }
        if self.display_alias is not None:
            out["display_alias"] = self.display_alias
        if self.probe_observed_at is not None:
            out["probe_observed_at"] = self.probe_observed_at
        if self.last_error is not None:
            out["last_error"] = dict(self.last_error)
        if include_capabilities:
            out["capabilities"] = [c.to_dict() for c in self.capabilities]
            out["resources"] = [dict(r) for r in self.resources]
        return out


class PluginInventory:
    """Thread-safe logical catalog indexed by `plugin_id` and isolated `(plugin_id, provider, server, tool)`."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._plugins: dict[str, CatalogPluginEntry] = {}
        self._capabilities: dict[tuple[str, str, str, str], CatalogCapabilityEntry] = {}

    @staticmethod
    def _cap_index_key(cap: CatalogCapabilityEntry) -> tuple[str, str, str, str]:
        return (cap.plugin_id, cap.raw_provider_id, cap.raw_server_id, cap.raw_tool_name)

    def upsert_plugin(self, entry: CatalogPluginEntry) -> CatalogPluginEntry:
        with self._lock:
            old = self._plugins.get(entry.plugin_id)
            if old is not None:
                for key in [k for k, existing in self._capabilities.items() if existing.plugin_id == entry.plugin_id]:
                    self._capabilities.pop(key, None)
            self._plugins[entry.plugin_id] = entry
            if entry.enabled and entry.active_grant and "revoked" not in entry.projection_flags:
                for cap in entry.capabilities:
                    if cap.plugin_id != entry.plugin_id:
                        raise PluginContractError(
                            "E_BAD_MANIFEST",
                            f"Capability plugin_id {cap.plugin_id!r} does not match plugin {entry.plugin_id!r}",
                        )
                    self._capabilities[self._cap_index_key(cap)] = cap
            return entry

    def set_plugin_capabilities(
        self,
        plugin_id: str,
        capabilities: Sequence[CatalogCapabilityEntry],
        *,
        resources: Sequence[Mapping[str, Any]] | None = None,
    ) -> list[CatalogCapabilityEntry]:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._lock:
            entry = self._plugins.get(pid)
            if entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} not found in inventory")
            new_caps = list(capabilities)
            for cap in new_caps:
                if cap.plugin_id != pid:
                    raise PluginContractError(
                        "E_BAD_MANIFEST",
                        f"Capability plugin_id {cap.plugin_id!r} does not match plugin {pid!r}",
                    )
            # Clear previous capability keys owned by this plugin only
            for key, existing in list(self._capabilities.items()):
                if existing.plugin_id == pid:
                    self._capabilities.pop(key, None)

            entry.capabilities = new_caps
            if resources is not None:
                entry.resources = [dict(r) for r in resources]

            # Expose capabilities ONLY if plugin is enabled, granted, and not revoked
            if entry.enabled and entry.active_grant and "revoked" not in entry.projection_flags:
                for cap in new_caps:
                    self._capabilities[self._cap_index_key(cap)] = cap
            return list(new_caps)

    def retire_plugin(
        self,
        plugin_id: str,
        *,
        runtime_state: str = "stopped",
        enabled: bool | None = None,
        active_grant: bool | None = None,
        projection_flags: tuple[str, ...] | None = None,
        generation: int | None = None,
        last_error: Mapping[str, Any] | None = None,
    ) -> int:
        """Immediately retire all exposed tool visibility for `plugin_id`."""
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        removed_count = 0
        with self._lock:
            for key, cap in list(self._capabilities.items()):
                if cap.plugin_id == pid:
                    self._capabilities.pop(key, None)
                    removed_count += 1
            entry = self._plugins.get(pid)
            if entry is not None:
                entry.capabilities = []
                entry.runtime_state = runtime_state
                entry.healthy_probe = False
                if enabled is not None:
                    entry.enabled = bool(enabled)
                if active_grant is not None:
                    entry.active_grant = bool(active_grant)
                if projection_flags is not None:
                    entry.projection_flags = tuple(projection_flags)
                if generation is not None:
                    entry.generation = int(generation)
                if last_error is not None:
                    entry.last_error = dict(last_error)
        return removed_count

    def remove_plugin(self, plugin_id: str) -> bool:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._lock:
            for key, cap in list(self._capabilities.items()):
                if cap.plugin_id == pid:
                    self._capabilities.pop(key, None)
            return self._plugins.pop(pid, None) is not None

    def get_plugin(self, plugin_id: str) -> CatalogPluginEntry | None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._lock:
            return self._plugins.get(pid)

    def list_plugins(self, *, runtime_kind: str | None = None) -> list[CatalogPluginEntry]:
        with self._lock:
            entries = list(self._plugins.values())
        if runtime_kind is not None:
            entries = [e for e in entries if e.runtime_kind == runtime_kind]
        entries.sort(key=lambda e: e.plugin_id)
        return entries

    def find_capabilities_by_raw_key(
        self,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
    ) -> list[CatalogCapabilityEntry]:
        """Return all callable capabilities matching `(raw_provider_id, raw_server_id, raw_tool_name)`."""
        raw_key = (raw_provider_id, raw_server_id, raw_tool_name)
        with self._lock:
            matches = [cap for cap in self._capabilities.values() if cap.raw_key() == raw_key]
        matches.sort(key=lambda c: c.plugin_id)
        return matches

    def get_capability(
        self,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
        *,
        plugin_id: str | None = None,
    ) -> CatalogCapabilityEntry | None:
        """Exact raw-identity lookup; NEVER falls back to `display_alias`.

        When `plugin_id` is provided, looks up the isolated `(plugin_id, provider, server, tool)` entry.
        When `plugin_id` is omitted and multiple distinct plugins share the same raw triple,
        fails closed by returning `None` instead of returning a clobbering owner.
        """
        with self._lock:
            if plugin_id is not None:
                pid = validate_plugin_id(plugin_id, "$.plugin_id")
                return self._capabilities.get((pid, raw_provider_id, raw_server_id, raw_tool_name))
            raw_key = (raw_provider_id, raw_server_id, raw_tool_name)
            matches = [cap for cap in self._capabilities.values() if cap.raw_key() == raw_key]
            if len(matches) == 1:
                return matches[0]
            return None

    def find_plugin_capability(
        self,
        plugin_id: str,
        raw_tool_name: str,
    ) -> CatalogCapabilityEntry | None:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        with self._lock:
            for cap in self._capabilities.values():
                if cap.plugin_id == pid and cap.raw_tool_name == raw_tool_name:
                    return cap
        return None

    def list_capabilities(
        self,
        *,
        plugin_id: str | None = None,
        runtime_kind: str | None = None,
        only_callable: bool = True,
    ) -> list[CatalogCapabilityEntry]:
        with self._lock:
            if only_callable:
                caps = list(self._capabilities.values())
            else:
                caps = []
                for entry in self._plugins.values():
                    caps.extend(entry.capabilities)
        if plugin_id is not None:
            caps = [c for c in caps if c.plugin_id == plugin_id]
        if runtime_kind is not None:
            caps = [c for c in caps if c.runtime_kind == runtime_kind]
        caps.sort(key=lambda c: (c.raw_key(), c.plugin_id))
        return caps
