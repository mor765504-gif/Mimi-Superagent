"""Canonical MCP Manager (V17P-W05).

Responsibilities:
- Single Runtime Owner Guarantee: keyed by `OwnerKey(scope_key, connection_key)`.
  Never opens duplicate connections/subprocesses for the same `owner_key`.
  If a DSH/native host already owns that key (`transport='external'`), delegates cleanly.
- Raw Identity Preservation: maps `(raw_provider_id, raw_server_id, raw_tool_name)`
  independently of `display_alias`. Never parses `mcp__` aliases lossily.
- Pre-Transport Authority & Disabled Capability Gate: enforces
  `assert_no_model_authority_claims`, `native_mcp_authority.is_capability_disabled`,
  `authorize_invocation`, optional `authorizer` hook, and optional native authority
  BEFORE any `transport.send()` / `request()` call (zero wire traffic on denial).
- Honest Readiness: uses `evaluate_readiness` + `assert_runtime_state_consistent` from
  frozen W02 contracts; never projects `runtime_state="ready"` without a real probe
  and non-empty callable capabilities.
- Dynamic inventory refresh on `notifications/tools/list_changed`, bounded exponential
  backoff reconnect on unexpected disconnect, one-shot probe, and deterministic disposal.
- Zero Core `NAMED_TOOLS` contamination.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
import sys
import threading
import time
from typing import Any

from adapters.plugin_gateway.contracts import (
    PluginContractError,
    ReadinessEvidence,
    assert_no_model_authority_claims,
    assert_runtime_state_consistent,
    authorize_invocation,
    evaluate_readiness,
    make_error_envelope,
    validate_runtime_transition,
)
from adapters.plugin_gateway.contracts.errors import sanitize_error_message

from .models import (
    AuthCheckRequest,
    CancelToken,
    McpCloseResult,
    McpInvocationContext,
    McpProbeResult,
    McpResourceContent,
    McpResourceInfo,
    McpServerConfig,
    McpServerStatus,
    McpToolInfo,
    OwnerKey,
    TransportCounters,
    TransportStats,
    utc_now_iso,
)
from .stdio_transport import StdioMcpTransport
from .streamable_http_transport import StreamableHttpMcpTransport


def _load_native_mcp_authority():
    """Safely load Mimi native MCP authority helpers without mutating Core tables."""
    try:
        from deploy.mimi_cli import native_mcp_authority
        return native_mcp_authority
    except ImportError:
        repo_root = Path(__file__).resolve().parents[3]
        core_dir = repo_root / "core"
        if core_dir.is_dir() and str(core_dir) not in sys.path:
            sys.path.append(str(core_dir))
        if str(repo_root) not in sys.path:
            sys.path.append(str(repo_root))
        try:
            from deploy.mimi_cli import native_mcp_authority
            return native_mcp_authority
        except ImportError:
            return None


_native_mcp_authority = _load_native_mcp_authority()


def _infer_tool_mutating(raw_tool: Mapping[str, Any]) -> bool:
    if isinstance(raw_tool.get("mutating"), bool):
        return raw_tool["mutating"]
    meta = raw_tool.get("_meta")
    if isinstance(meta, Mapping) and isinstance(meta.get("mutating"), bool):
        return meta["mutating"]
    annotations = raw_tool.get("annotations")
    if isinstance(annotations, Mapping):
        if annotations.get("destructiveHint") is True:
            return True
        if annotations.get("readOnlyHint") is False:
            return True
    return False


@dataclass
class _ManagedEntry:
    config: McpServerConfig
    counters: TransportCounters = field(default_factory=TransportCounters)
    lock: threading.RLock = field(default_factory=threading.RLock)
    policy_lock: threading.RLock = field(default_factory=threading.RLock)
    transport: StdioMcpTransport | StreamableHttpMcpTransport | None = None
    runtime_state: str = "stopped"
    protocol_version: str | None = None
    server_info: dict[str, Any] | None = None
    session_id: str | None = None
    pid: int | None = None
    probe_observed_at: str | None = None
    last_error: dict[str, Any] | None = None
    tools: dict[tuple[str, str, str], McpToolInfo] = field(default_factory=dict)
    resources: dict[str, McpResourceInfo] = field(default_factory=dict)
    enabled: bool = True
    active_grant: bool = True
    projection_flags: tuple[str, ...] = ()
    generation: int = 1
    connected_at: float | None = None
    consecutive_failures: int = 0
    reconnect_timer: threading.Timer | None = None
    retired: bool = False


class CanonicalMcpManager:
    """Single-owner fleet manager for stdio, Streamable HTTP, and externally owned MCP servers."""

    def __init__(
        self,
        *,
        authorizer: Callable[[AuthCheckRequest], None] | None = None,
        on_inventory_change: Callable[[OwnerKey, list[McpToolInfo], list[McpResourceInfo]], None] | None = None,
        on_status_change: Callable[[OwnerKey, McpServerStatus], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._entries: dict[OwnerKey, _ManagedEntry] = {}
        self._disabled_servers: set[str] = set()
        self._disabled_tools: set[tuple[str, str]] = set()
        self._authorizer = authorizer
        self._on_inventory_change = on_inventory_change
        self._on_status_change = on_status_change
        self._disposed = False

    def set_disabled_capabilities(
        self,
        *,
        servers: tuple[str, ...] | list[str] | set[str] = (),
        tools: tuple[tuple[str, str], ...] | list[tuple[str, str]] | set[tuple[str, str]] = (),
    ) -> None:
        with self._lock:
            self._disabled_servers = {s for s in servers if isinstance(s, str) and s}
            self._disabled_tools = {
                (t[0], t[1]) for t in tools if isinstance(t, (tuple, list)) and len(t) == 2
            }

    def _is_capability_disabled(self, raw_server_id: str, raw_tool_name: str | None = None) -> bool:
        with self._lock:
            if raw_server_id in self._disabled_servers:
                return True
            if raw_tool_name is not None and (raw_server_id, raw_tool_name) in self._disabled_tools:
                return True
        if _native_mcp_authority is not None:
            tool_arg = raw_tool_name if raw_tool_name is not None else ""
            if _native_mcp_authority.is_capability_disabled(raw_server_id, tool_arg):
                return True
        return False

    def _transition_state(self, entry: _ManagedEntry, target_state: str) -> None:
        if entry.runtime_state == target_state:
            return
        try:
            validate_runtime_transition(entry.runtime_state, target_state)
        except PluginContractError:
            # Allow recovery transitions through unknown if an unexpected sequence occurs
            if target_state != "unknown":
                validate_runtime_transition(entry.runtime_state, "unknown")
                entry.runtime_state = "unknown"
                validate_runtime_transition("unknown", target_state)
        entry.runtime_state = target_state

    def _build_status_unlocked(self, entry: _ManagedEntry) -> McpServerStatus:
        return McpServerStatus(
            owner_key=entry.config.owner_key,
            raw_provider_id=entry.config.raw_provider_id,
            raw_server_id=entry.config.raw_server_id,
            transport=entry.config.transport,
            runtime_state=entry.runtime_state,
            package_state=entry.config.package_state,
            enabled=entry.enabled,
            active_grant=entry.active_grant,
            projection_flags=entry.projection_flags,
            protocol_version=entry.protocol_version,
            server_info=dict(entry.server_info) if entry.server_info is not None else None,
            session_id=entry.session_id,
            pid=entry.pid,
            tool_count=len(entry.tools),
            resource_count=len(entry.resources),
            probe_observed_at=entry.probe_observed_at,
            last_error=dict(entry.last_error) if entry.last_error is not None else None,
            stats=entry.counters.snapshot(),
            generation=entry.generation,
            external_owner=(entry.config.transport == "external"),
        )

    def _emit_status(self, entry: _ManagedEntry) -> None:
        if self._on_status_change is not None and not self._disposed:
            status = self._build_status_unlocked(entry)
            try:
                self._on_status_change(entry.config.owner_key, status)
            except Exception:
                pass

    def register_server(
        self,
        config: McpServerConfig,
        *,
        auto_connect: bool = False,
    ) -> McpServerStatus:
        """Register one server under its unique `OwnerKey`.

        Enforces Single Runtime Owner Guarantee: re-registering an existing `owner_key`
        returns the existing owner without spawning a duplicate connection or subprocess.
        """
        if not isinstance(config, McpServerConfig):
            raise PluginContractError("E_BAD_MANIFEST", "config must be McpServerConfig")
        with self._lock:
            if self._disposed:
                raise PluginContractError("E_TRANSPORT_FAILURE", "CanonicalMcpManager is disposed")
            existing = self._entries.get(config.owner_key)
            if existing is not None:
                if (
                    existing.config.transport != config.transport
                    or existing.config.raw_provider_id != config.raw_provider_id
                    or existing.config.raw_server_id != config.raw_server_id
                ):
                    raise PluginContractError(
                        "E_BAD_MANIFEST",
                        f"owner_key {config.owner_key} is already owned by a conflicting server identity",
                    )
                status = self._build_status_unlocked(existing)
                need_connect = auto_connect and existing.enabled and existing.runtime_state not in ("ready", "starting")
            else:
                existing = _ManagedEntry(
                    config=config,
                    enabled=config.enabled,
                    active_grant=config.active_grant,
                    projection_flags=config.projection_flags,
                    generation=config.generation,
                )
                self._entries[config.owner_key] = existing
                status = self._build_status_unlocked(existing)
                need_connect = auto_connect and config.enabled

        if need_connect:
            return self.ensure_connected(config.owner_key)
        return status

    def _get_entry(self, owner_key: OwnerKey) -> _ManagedEntry:
        with self._lock:
            entry = self._entries.get(owner_key)
        if entry is None:
            raise PluginContractError("E_NOT_INSTALLED", f"No managed MCP server registered for {owner_key}")
        return entry

    def set_server_policy(
        self,
        owner_key: OwnerKey,
        *,
        enabled: bool | None = None,
        active_grant: bool | None = None,
        projection_flags: tuple[str, ...] | None = None,
        generation: int | None = None,
    ) -> McpServerStatus:
        """Update enable/grant/revocation state and recompute readiness honestly."""
        entry = self._get_entry(owner_key)
        with entry.policy_lock:
            if enabled is not None:
                entry.enabled = bool(enabled)
            if active_grant is not None:
                entry.active_grant = bool(active_grant)
            if projection_flags is not None:
                entry.projection_flags = tuple(projection_flags)
            if generation is not None:
                entry.generation = int(generation)
            revoked_or_disabled = not entry.enabled or not entry.active_grant or "revoked" in entry.projection_flags

        acquired = entry.lock.acquire(blocking=False)
        try:
            if acquired:
                if revoked_or_disabled and entry.runtime_state == "ready":
                    self._transition_state(entry, "degraded")
                status = self._build_status_unlocked(entry)
            else:
                # ensure_connected/inventory sync is currently holding entry.lock; policy fields
                # are already live under policy_lock and will be checked before any dispatch.
                status = self._build_status_unlocked(entry)
        finally:
            if acquired:
                entry.lock.release()
        self._emit_status(entry)
        return status

    def _create_transport(self, entry: _ManagedEntry) -> StdioMcpTransport | StreamableHttpMcpTransport:
        owner_key = entry.config.owner_key

        def _on_notification(method: str, params: dict[str, Any]) -> None:
            self._handle_notification(owner_key, method, params)

        def _on_disconnect(reason: str) -> None:
            self._handle_unexpected_disconnect(owner_key, reason)

        if entry.config.transport == "stdio":
            return StdioMcpTransport(
                entry.config,
                counters=entry.counters,
                on_notification=_on_notification,
                on_disconnect=_on_disconnect,
            )
        if entry.config.transport == "streamable_http":
            return StreamableHttpMcpTransport(
                entry.config,
                counters=entry.counters,
                on_notification=_on_notification,
                on_disconnect=_on_disconnect,
            )
        raise PluginContractError("E_UNSUPPORTED", f"Unsupported transport {entry.config.transport!r}")

    def _sync_inventory_unlocked(
        self,
        entry: _ManagedEntry,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: McpInvocationContext | None = None,
    ) -> tuple[list[McpToolInfo], list[McpResourceInfo]]:
        cfg = entry.config
        if cfg.transport == "external":
            ext = cfg.external_owner
            raw_tools = ext.list_tools() if hasattr(ext, "list_tools") else []
            raw_resources = ext.list_resources() if hasattr(ext, "list_resources") else []
        else:
            transport = entry.transport
            if transport is None or not transport.is_connected:
                raise PluginContractError("E_TRANSPORT_FAILURE", f"Transport for {cfg.owner_key} is not connected")
            if isinstance(transport, StreamableHttpMcpTransport):
                raw_tools = transport.paginate(
                    "tools/list",
                    "tools",
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    invocation_context=invocation_context,
                )
            else:
                raw_tools = transport.paginate(
                    "tools/list",
                    "tools",
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                )

            raw_resources = []
            caps = transport.server_capabilities
            if "resources" in caps:
                try:
                    if isinstance(transport, StreamableHttpMcpTransport):
                        raw_resources = transport.paginate(
                            "resources/list",
                            "resources",
                            timeout_s=timeout_s,
                            cancel_token=cancel_token,
                            invocation_context=invocation_context,
                        )
                    else:
                        raw_resources = transport.paginate(
                            "resources/list",
                            "resources",
                            timeout_s=timeout_s,
                            cancel_token=cancel_token,
                        )
                except PluginContractError as exc:
                    if exc.code != "E_UNSUPPORTED":
                        raise

        new_tools: dict[tuple[str, str, str], McpToolInfo] = {}
        for item in raw_tools:
            if not isinstance(item, Mapping):
                continue
            raw_name = item.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            schema = item.get("inputSchema") or item.get("input_schema") or {"type": "object"}
            if not isinstance(schema, Mapping):
                schema = {"type": "object"}
            alias_val = item.get("displayAlias") or item.get("display_alias")
            if alias_val is None and cfg.display_alias:
                alias_val = f"{cfg.display_alias}__{raw_name}"
            annotations = item.get("annotations")
            meta = item.get("_meta")
            tool_info = McpToolInfo(
                raw_provider_id=cfg.raw_provider_id,
                raw_server_id=cfg.raw_server_id,
                raw_tool_name=raw_name,
                input_schema=dict(schema),
                description=str(item.get("description") or ""),
                display_alias=str(alias_val) if isinstance(alias_val, str) and alias_val.strip() else None,
                annotations=dict(annotations) if isinstance(annotations, Mapping) else None,
                meta=dict(meta) if isinstance(meta, Mapping) else None,
                mutating=_infer_tool_mutating(item),
            )
            new_tools[tool_info.raw_key()] = tool_info

        new_resources: dict[str, McpResourceInfo] = {}
        for item in raw_resources:
            if not isinstance(item, Mapping):
                continue
            uri = item.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                continue
            meta = item.get("_meta")
            res_info = McpResourceInfo(
                raw_provider_id=cfg.raw_provider_id,
                raw_server_id=cfg.raw_server_id,
                uri=uri,
                name=str(item.get("name") or ""),
                description=str(item.get("description") or ""),
                mime_type=str(item["mimeType"]) if isinstance(item.get("mimeType"), str) else None,
                meta=dict(meta) if isinstance(meta, Mapping) else None,
            )
            new_resources[res_info.uri] = res_info

        entry.tools = new_tools
        entry.resources = new_resources
        return (list(new_tools.values()), list(new_resources.values()))

    def _evaluate_and_set_readiness_unlocked(self, entry: _ManagedEntry, *, healthy_probe: bool) -> None:
        observed_at = utc_now_iso() if healthy_probe else entry.probe_observed_at
        if healthy_probe:
            entry.probe_observed_at = observed_at
        callable_caps = tuple(t.raw_tool_name for t in entry.tools.values())
        evidence = ReadinessEvidence(
            package_state=entry.config.package_state,
            enabled=entry.enabled,
            compatible=True,
            active_grant=entry.active_grant,
            healthy_probe=healthy_probe,
            callable_capabilities=callable_caps,
            probe_observed_at=observed_at,
            projection_flags=entry.projection_flags,
            metadata_only=False,
        )
        is_ready, refusal_code = evaluate_readiness(evidence)
        if is_ready:
            assert_runtime_state_consistent("ready", evidence)
            self._transition_state(entry, "ready")
            entry.last_error = None
        else:
            if refusal_code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED"):
                self._transition_state(entry, "auth_required")
            elif not entry.enabled:
                self._transition_state(entry, "stopped")
            else:
                self._transition_state(entry, "degraded")
            if refusal_code:
                entry.last_error = make_error_envelope(
                    refusal_code,
                    "MCP server did not satisfy strict readiness gate",
                )

    def ensure_connected(
        self,
        owner_key: OwnerKey,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: McpInvocationContext | None = None,
    ) -> McpServerStatus:
        """Connect the single owned transport for `owner_key` if not already live."""
        entry = self._get_entry(owner_key)
        inventory_changed: tuple[list[McpToolInfo], list[McpResourceInfo]] | None = None

        with entry.lock:
            if self._disposed or entry.retired:
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP server {owner_key} is retired or disposed")

            # Single owner reuse: if already connected, never spawn a second transport
            if entry.config.transport == "external":
                if entry.runtime_state == "ready":
                    return self._build_status_unlocked(entry)
                self._transition_state(entry, "starting")
                ext = entry.config.external_owner
                try:
                    entry.counters.record_connect()
                    if hasattr(ext, "ensure_connected"):
                        info = ext.ensure_connected()
                    elif hasattr(ext, "connect"):
                        info = ext.connect()
                    else:
                        info = {}
                    if isinstance(info, Mapping):
                        entry.protocol_version = info.get("protocolVersion") or entry.config.protocol_version
                        if isinstance(info.get("serverInfo"), Mapping):
                            entry.server_info = dict(info["serverInfo"])
                    inventory_changed = self._sync_inventory_unlocked(entry, timeout_s=timeout_s, cancel_token=cancel_token)
                    entry.connected_at = time.monotonic()
                    self._evaluate_and_set_readiness_unlocked(entry, healthy_probe=True)
                except PluginContractError as exc:
                    entry.last_error = exc.to_dict()
                    self._transition_state(
                        entry,
                        "auth_required" if exc.code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED") else "failed",
                    )
                    self._emit_status(entry)
                    raise
                except Exception as exc:
                    wrapped = PluginContractError("E_TRANSPORT_FAILURE", f"External MCP owner failed: {exc}")
                    entry.last_error = wrapped.to_dict()
                    self._transition_state(entry, "failed")
                    self._emit_status(entry)
                    raise wrapped from exc
                status = self._build_status_unlocked(entry)
            else:
                if entry.transport is not None and entry.transport.is_connected:
                    return self._build_status_unlocked(entry)

                self._cancel_reconnect_timer_unlocked(entry)
                self._transition_state(entry, "starting")

                if entry.transport is not None:
                    try:
                        entry.transport.close()
                    except Exception:
                        pass
                    entry.transport = None

                transport = self._create_transport(entry)
                entry.transport = transport
                try:
                    if isinstance(transport, StreamableHttpMcpTransport):
                        transport.connect(
                            timeout_s=timeout_s,
                            cancel_token=cancel_token,
                            invocation_context=invocation_context,
                        )
                        entry.session_id = transport.session_id
                        entry.pid = None
                    else:
                        transport.connect(timeout_s=timeout_s, cancel_token=cancel_token)
                        entry.pid = transport.pid
                        entry.session_id = None

                    entry.protocol_version = transport.protocol_version
                    entry.server_info = transport.server_info
                    inventory_changed = self._sync_inventory_unlocked(
                        entry,
                        timeout_s=timeout_s,
                        cancel_token=cancel_token,
                        invocation_context=invocation_context,
                    )
                    entry.connected_at = time.monotonic()
                    self._evaluate_and_set_readiness_unlocked(entry, healthy_probe=True)
                except PluginContractError as exc:
                    try:
                        transport.close(timeout_s=entry.config.close_timeout_s)
                    except Exception:
                        pass
                    entry.last_error = exc.to_dict()
                    entry.transport = None
                    entry.pid = None
                    entry.session_id = None
                    if exc.code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED"):
                        self._transition_state(entry, "auth_required")
                    else:
                        self._transition_state(entry, "failed")
                    self._emit_status(entry)
                    raise
                except Exception as exc:
                    try:
                        transport.close(timeout_s=entry.config.close_timeout_s)
                    except Exception:
                        pass
                    wrapped = PluginContractError("E_TRANSPORT_FAILURE", f"Failed to connect MCP server: {exc}")
                    entry.last_error = wrapped.to_dict()
                    entry.transport = None
                    entry.pid = None
                    entry.session_id = None
                    self._transition_state(entry, "failed")
                    self._emit_status(entry)
                    raise wrapped from exc
                status = self._build_status_unlocked(entry)

        self._emit_status(entry)
        if inventory_changed is not None and self._on_inventory_change is not None:
            try:
                self._on_inventory_change(owner_key, inventory_changed[0], inventory_changed[1])
            except Exception:
                pass
        return status

    def is_connected(self, owner_key: OwnerKey) -> bool:
        """Return True if the owning transport for `owner_key` is already connected."""
        entry = self._get_entry(owner_key)
        with entry.lock:
            if entry.config.transport == "external":
                return entry.runtime_state == "ready"
            return entry.transport is not None and entry.transport.is_connected

    def refresh_inventory(
        self,
        owner_key: OwnerKey,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: McpInvocationContext | None = None,
    ) -> tuple[list[McpToolInfo], list[McpResourceInfo]]:
        """Re-fetch tools and resources on the live connection (e.g. after `tools/list_changed`)."""
        entry = self._get_entry(owner_key)
        with entry.lock:
            try:
                tools, resources = self._sync_inventory_unlocked(
                    entry,
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    invocation_context=invocation_context,
                )
            except PluginContractError as exc:
                entry.last_error = exc.to_dict()
                if exc.code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED"):
                    target_state = "auth_required"
                elif exc.code in ("E_TRANSPORT_FAILURE", "E_DEADLINE", "E_OS_ISOLATION_UNAVAILABLE"):
                    target_state = "failed"
                else:
                    target_state = "degraded"
                self._transition_state(entry, target_state)
                self._emit_status(entry)
                raise
            except Exception as exc:
                wrapped = PluginContractError("E_TRANSPORT_FAILURE", f"Failed to refresh MCP inventory: {exc}")
                entry.last_error = wrapped.to_dict()
                self._transition_state(entry, "failed")
                self._emit_status(entry)
                raise wrapped from exc
            self._evaluate_and_set_readiness_unlocked(entry, healthy_probe=True)
        self._emit_status(entry)
        if self._on_inventory_change is not None:
            try:
                self._on_inventory_change(owner_key, tools, resources)
            except Exception:
                pass
        return (tools, resources)

    def _handle_notification(self, owner_key: OwnerKey, method: str, _params: dict[str, Any]) -> None:
        if self._disposed:
            return
        if method in ("notifications/tools/list_changed", "notifications/resources/list_changed"):
            try:
                self.refresh_inventory(owner_key)
            except Exception:
                pass

    def _cancel_reconnect_timer_unlocked(self, entry: _ManagedEntry) -> None:
        if entry.reconnect_timer is not None:
            entry.reconnect_timer.cancel()
            entry.reconnect_timer = None

    def _handle_unexpected_disconnect(self, owner_key: OwnerKey, reason: str) -> None:
        if self._disposed:
            return
        with self._lock:
            entry = self._entries.get(owner_key)
        if entry is None:
            return

        with entry.lock:
            if entry.retired or self._disposed or not entry.enabled:
                return
            policy = entry.config.reconnect
            entry.last_error = make_error_envelope(
                "E_TRANSPORT_FAILURE",
                f"MCP connection lost ({reason})",
            )
            if not policy.enabled:
                self._transition_state(entry, "failed")
                self._emit_status(entry)
                return

            if entry.connected_at is not None and (time.monotonic() - entry.connected_at) >= policy.stability_window_s:
                entry.consecutive_failures = 0

            entry.consecutive_failures += 1
            if entry.consecutive_failures > policy.max_attempts:
                entry.tools.clear()
                self._transition_state(entry, "failed")
                self._emit_status(entry)
                return

            delay_s = policy.delay_for_attempt(entry.consecutive_failures)
            self._transition_state(entry, "degraded")
            self._cancel_reconnect_timer_unlocked(entry)
            timer = threading.Timer(delay_s, self._reconnect_worker, args=(owner_key,))
            timer.daemon = True
            entry.reconnect_timer = timer
            timer.start()
        self._emit_status(entry)

    def _reconnect_worker(self, owner_key: OwnerKey) -> None:
        if self._disposed:
            return
        with self._lock:
            entry = self._entries.get(owner_key)
        if entry is None:
            return

        with entry.lock:
            entry.reconnect_timer = None
            if entry.retired or self._disposed or not entry.enabled:
                return
            entry.counters.record_reconnect()

        try:
            self.ensure_connected(owner_key)
        except Exception as exc:
            # Retry again under the same outage budget if still enabled
            self._handle_unexpected_disconnect(owner_key, sanitize_error_message(str(exc)))

    def restart(self, owner_key: OwnerKey) -> McpServerStatus:
        """Close the current generation and mount a fresh generation with a reset backoff budget."""
        entry = self._get_entry(owner_key)
        with entry.lock:
            self._cancel_reconnect_timer_unlocked(entry)
            entry.consecutive_failures = 0
            if entry.transport is not None:
                try:
                    entry.transport.close()
                except Exception:
                    pass
                entry.transport = None
            entry.pid = None
            entry.session_id = None
            self._transition_state(entry, "stopped")
        return self.ensure_connected(owner_key)

    def probe(
        self,
        target: McpServerConfig | OwnerKey,
        *,
        timeout_s: float = 10.0,
        cancel_token: CancelToken | None = None,
    ) -> McpProbeResult:
        """One-shot probe (connect -> list tools/resources -> close) without touching live instances."""
        config = self._get_entry(target).config if isinstance(target, OwnerKey) else target
        started = time.monotonic()
        stage = "connect"
        transport: StdioMcpTransport | StreamableHttpMcpTransport | None = None
        close_res: McpCloseResult | None = None

        if config.transport == "external":
            try:
                ext = config.external_owner
                info = ext.probe() if hasattr(ext, "probe") else {}
                tool_names = tuple(
                    t["name"] for t in (ext.list_tools() if hasattr(ext, "list_tools") else []) if isinstance(t, Mapping) and t.get("name")
                )
                return McpProbeResult(
                    ok=True,
                    owner_key=config.owner_key,
                    stage="list",
                    protocol_version=info.get("protocolVersion") if isinstance(info, Mapping) else config.protocol_version,
                    server_info=dict(info.get("serverInfo")) if isinstance(info, Mapping) and isinstance(info.get("serverInfo"), Mapping) else None,
                    tool_names=tool_names,
                    duration_ms=(time.monotonic() - started) * 1000.0,
                    close_result=McpCloseResult(close_confirmed=True),
                )
            except Exception as exc:
                err = exc.to_dict() if isinstance(exc, PluginContractError) else make_error_envelope("E_HEALTH_FAILED", str(exc))
                return McpProbeResult(
                    ok=False,
                    owner_key=config.owner_key,
                    stage=stage,
                    duration_ms=(time.monotonic() - started) * 1000.0,
                    error=err,
                    close_result=McpCloseResult(close_confirmed=True),
                )

        try:
            probe_counters = TransportCounters()
            if config.transport == "stdio":
                transport = StdioMcpTransport(config, counters=probe_counters)
            else:
                transport = StreamableHttpMcpTransport(config, counters=probe_counters)

            transport.connect(timeout_s=timeout_s, cancel_token=cancel_token)
            stage = "list"
            remaining = max(0.05, timeout_s - (time.monotonic() - started))
            tools = transport.paginate("tools/list", "tools", timeout_s=remaining, cancel_token=cancel_token)
            tool_names = tuple(str(t["name"]) for t in tools if isinstance(t, Mapping) and t.get("name"))
            res_uris: tuple[str, ...] = ()
            if "resources" in transport.server_capabilities:
                remaining = max(0.05, timeout_s - (time.monotonic() - started))
                try:
                    resources = transport.paginate("resources/list", "resources", timeout_s=remaining, cancel_token=cancel_token)
                    res_uris = tuple(str(r["uri"]) for r in resources if isinstance(r, Mapping) and r.get("uri"))
                except PluginContractError:
                    pass
            proto = transport.protocol_version
            sinfo = transport.server_info
            close_res = transport.close(timeout_s=config.close_timeout_s)
            return McpProbeResult(
                ok=True,
                owner_key=config.owner_key,
                stage="list",
                protocol_version=proto,
                server_info=sinfo,
                tool_names=tool_names,
                resource_uris=res_uris,
                duration_ms=(time.monotonic() - started) * 1000.0,
                close_result=close_res,
            )
        except Exception as exc:
            err = exc.to_dict() if isinstance(exc, PluginContractError) else make_error_envelope("E_HEALTH_FAILED", str(exc))
            if transport is not None:
                close_res = transport.close(timeout_s=config.close_timeout_s)
            return McpProbeResult(
                ok=False,
                owner_key=config.owner_key,
                stage=stage,
                duration_ms=(time.monotonic() - started) * 1000.0,
                close_result=close_res,
                error=err,
            )

    def _run_authority_gate(
        self,
        entry: _ManagedEntry,
        *,
        operation: str,
        raw_tool_name: str | None = None,
        resource_uri: str | None = None,
        arguments: Mapping[str, Any] | None = None,
        invocation_context: McpInvocationContext | None = None,
        phase: str = "pre_transport",
    ) -> None:
        cfg = entry.config
        if phase == "pre_transport" and arguments is not None:
            assert_no_model_authority_claims(arguments, "$.arguments")

        # Disabled capability / server policy check BEFORE transport
        with entry.policy_lock:
            is_enabled = entry.enabled
            proj_flags = entry.projection_flags
            has_active_grant = entry.active_grant
        if not is_enabled:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"MCP server {cfg.raw_server_id!r} is disabled",
            )
        if "revoked" in proj_flags:
            raise PluginContractError(
                "E_GRANT_REVOKED",
                f"MCP server {cfg.raw_server_id!r} grant has been revoked",
            )
        if not has_active_grant:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"MCP server {cfg.raw_server_id!r} does not have an active grant",
            )
        if self._is_capability_disabled(cfg.raw_server_id, raw_tool_name):
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Capability ({cfg.raw_server_id!r}, {raw_tool_name!r}) is disabled",
            )

        # Contract-level authority verification (HostIdentity + ABA + generation + raw identity + expiry)
        if invocation_context is not None:
            if invocation_context.binding is not None or invocation_context.grant is not None:
                if (
                    invocation_context.binding is None
                    or invocation_context.grant is None
                    or invocation_context.current_host_identity is None
                    or invocation_context.current_installation_generation is None
                ):
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        "Incomplete authority binding/grant context for MCP invocation",
                    )
                binding = invocation_context.binding
                if (
                    binding.raw_provider_id != cfg.raw_provider_id
                    or binding.raw_server_id != cfg.raw_server_id
                    or (raw_tool_name is not None and binding.raw_tool_name != raw_tool_name)
                ):
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        "Capability binding raw identity does not match target MCP server/tool",
                    )
                authorize_invocation(
                    binding,
                    invocation_context.grant,
                    current_host_identity=invocation_context.current_host_identity,
                    current_installation_generation=invocation_context.current_installation_generation,
                    required_scope=invocation_context.required_scope,
                    now=invocation_context.now,
                )

            if invocation_context.use_native_authority:
                if _native_mcp_authority is None:
                    raise PluginContractError("E_UNSUPPORTED", "native_mcp_authority is unavailable")
                target_op = raw_tool_name if raw_tool_name is not None else operation
                try:
                    _native_mcp_authority.require(
                        cfg.raw_server_id,
                        target_op,
                        expected=invocation_context.native_expected_ref,
                    )
                except Exception as exc:
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        f"Native MCP authority denied ({cfg.raw_server_id!r}, {target_op!r}): {exc}",
                    ) from exc

        if self._authorizer is not None:
            req = AuthCheckRequest(
                owner_key=cfg.owner_key,
                raw_provider_id=cfg.raw_provider_id,
                raw_server_id=cfg.raw_server_id,
                operation=operation,
                raw_tool_name=raw_tool_name,
                resource_uri=resource_uri,
                invocation_context=invocation_context,
                phase=phase,
            )
            try:
                self._authorizer(req)
            except PluginContractError:
                raise
            except PermissionError as exc:
                raise PluginContractError("E_GRANT_DENIED", str(exc)) from exc
            except Exception as exc:
                raise PluginContractError("E_GRANT_DENIED", f"Authorizer rejected call: {exc}") from exc

    def _resolve_entry_by_raw_identity(
        self,
        *,
        scope_key: str,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str | None = None,
    ) -> _ManagedEntry:
        with self._lock:
            matches = [
                e for e in self._entries.values()
                if e.config.scope_key == scope_key
                and e.config.raw_provider_id == raw_provider_id
                and e.config.raw_server_id == raw_server_id
            ]
        if not matches:
            raise PluginContractError(
                "E_NOT_INSTALLED",
                f"No MCP server for raw identity ({raw_provider_id!r}, {raw_server_id!r}) in scope {scope_key!r}",
            )
        if len(matches) == 1:
            return matches[0]
        if raw_tool_name is not None:
            key = (raw_provider_id, raw_server_id, raw_tool_name)
            tool_matches = [e for e in matches if key in e.tools]
            if len(tool_matches) == 1:
                return tool_matches[0]
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"Ambiguous MCP owner for raw identity ({raw_provider_id!r}, {raw_server_id!r}); specify owner_key",
        )

    def call_tool(
        self,
        *,
        owner_key: OwnerKey | None = None,
        scope_key: str | None = None,
        raw_provider_id: str | None = None,
        raw_server_id: str | None = None,
        raw_tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: McpInvocationContext | None = None,
        mutating: bool | None = None,
    ) -> dict[str, Any]:
        """Invoke an MCP tool strictly by raw identity with pre-transport authority gating."""
        if owner_key is not None:
            entry = self._get_entry(owner_key)
            if raw_provider_id is not None and raw_provider_id != entry.config.raw_provider_id:
                raise PluginContractError("E_GRANT_DENIED", "raw_provider_id mismatch for owner_key")
            if raw_server_id is not None and raw_server_id != entry.config.raw_server_id:
                raise PluginContractError("E_GRANT_DENIED", "raw_server_id mismatch for owner_key")
        else:
            if not (scope_key and raw_provider_id and raw_server_id):
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    "Specify either owner_key or (scope_key, raw_provider_id, raw_server_id)",
                )
            entry = self._resolve_entry_by_raw_identity(
                scope_key=scope_key,
                raw_provider_id=raw_provider_id,
                raw_server_id=raw_server_id,
                raw_tool_name=raw_tool_name,
            )

        args = dict(arguments) if arguments is not None else {}

        # Strict pre-transport gate BEFORE touching transport (delta == 0 on denial)
        self._run_authority_gate(
            entry,
            operation="tools/call",
            raw_tool_name=raw_tool_name,
            arguments=args,
            invocation_context=invocation_context,
            phase="pre_transport",
        )

        # Ensure connection is live
        if entry.config.transport != "external" and (entry.transport is None or not entry.transport.is_connected):
            self.ensure_connected(entry.config.owner_key, cancel_token=cancel_token, invocation_context=invocation_context)

        # Recheck retirement & authority gate AFTER ensure_connected() and immediately before transport dispatch
        with entry.lock:
            if entry.retired:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    f"MCP server {entry.config.raw_server_id!r} has been retired",
                )
        self._run_authority_gate(
            entry,
            operation="tools/call",
            raw_tool_name=raw_tool_name,
            arguments=args,
            invocation_context=invocation_context,
            phase="pre_transport",
        )

        raw_key = (entry.config.raw_provider_id, entry.config.raw_server_id, raw_tool_name)
        with entry.lock:
            tool_info = entry.tools.get(raw_key)
        is_mutating = (
            mutating
            if mutating is not None
            else (
                invocation_context.mutating
                if invocation_context is not None and invocation_context.mutating is not None
                else (tool_info.mutating if tool_info is not None else False)
            )
        )

        if entry.config.transport == "external":
            ext = entry.config.external_owner
            entry.counters.record_request_sent(0)
            result = ext.call_tool(raw_tool_name, args, timeout_s=timeout_s, cancel_token=cancel_token)
            entry.counters.record_response_received(0)
        else:
            transport = entry.transport
            if transport is None or not transport.is_connected:
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP transport {entry.config.owner_key} disconnected")
            if isinstance(transport, StreamableHttpMcpTransport):
                result = transport.request(
                    "tools/call",
                    {"name": raw_tool_name, "arguments": args},
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    mutating=is_mutating,
                    invocation_context=invocation_context,
                )
            else:
                result = transport.request(
                    "tools/call",
                    {"name": raw_tool_name, "arguments": args},
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    mutating=is_mutating,
                )

        if invocation_context is not None and invocation_context.recheck_after_call:
            self._run_authority_gate(
                entry,
                operation="tools/call",
                raw_tool_name=raw_tool_name,
                arguments=None,
                invocation_context=invocation_context,
                phase="post_transport",
            )

        return dict(result) if isinstance(result, Mapping) else {"result": result}

    def list_tools(
        self,
        owner_key: OwnerKey | None = None,
        *,
        scope_key: str | None = None,
        refresh: bool = False,
    ) -> list[McpToolInfo]:
        if owner_key is not None:
            entry = self._get_entry(owner_key)
            if refresh:
                tools, _ = self.refresh_inventory(owner_key)
                return tools
            with entry.lock:
                return list(entry.tools.values())

        with self._lock:
            entries = [
                e for e in self._entries.values()
                if scope_key is None or e.config.scope_key == scope_key
            ]
        out: list[McpToolInfo] = []
        for entry in entries:
            if refresh:
                tools, _ = self.refresh_inventory(entry.config.owner_key)
                out.extend(tools)
            else:
                with entry.lock:
                    out.extend(entry.tools.values())
        return out

    def list_resources(
        self,
        owner_key: OwnerKey | None = None,
        *,
        scope_key: str | None = None,
        refresh: bool = False,
    ) -> list[McpResourceInfo]:
        if owner_key is not None:
            entry = self._get_entry(owner_key)
            if refresh:
                _, resources = self.refresh_inventory(owner_key)
                return resources
            with entry.lock:
                return list(entry.resources.values())

        with self._lock:
            entries = [
                e for e in self._entries.values()
                if scope_key is None or e.config.scope_key == scope_key
            ]
        out: list[McpResourceInfo] = []
        for entry in entries:
            if refresh:
                _, resources = self.refresh_inventory(entry.config.owner_key)
                out.extend(resources)
            else:
                with entry.lock:
                    out.extend(entry.resources.values())
        return out

    def read_resource(
        self,
        owner_key: OwnerKey,
        uri: str,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: McpInvocationContext | None = None,
    ) -> list[McpResourceContent]:
        """Read an MCP resource preserving `ui://`, `text/html;profile=mcp-app`, and `_meta`."""
        entry = self._get_entry(owner_key)
        self._run_authority_gate(
            entry,
            operation="resources/read",
            resource_uri=uri,
            invocation_context=invocation_context,
            phase="pre_transport",
        )

        if entry.config.transport != "external" and (entry.transport is None or not entry.transport.is_connected):
            self.ensure_connected(owner_key, cancel_token=cancel_token, invocation_context=invocation_context)

        if entry.config.transport == "external":
            ext = entry.config.external_owner
            entry.counters.record_request_sent(0)
            result = ext.read_resource(uri, timeout_s=timeout_s, cancel_token=cancel_token)
            entry.counters.record_response_received(0)
        else:
            transport = entry.transport
            if transport is None or not transport.is_connected:
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP transport {owner_key} disconnected")
            if isinstance(transport, StreamableHttpMcpTransport):
                result = transport.request(
                    "resources/read",
                    {"uri": uri},
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    mutating=False,
                    invocation_context=invocation_context,
                )
            else:
                result = transport.request(
                    "resources/read",
                    {"uri": uri},
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    mutating=False,
                )

        if not isinstance(result, Mapping) or not isinstance(result.get("contents"), list):
            raise PluginContractError("E_BAD_MANIFEST", "MCP resources/read response must include contents array")

        contents: list[McpResourceContent] = []
        for item in result["contents"]:
            if not isinstance(item, Mapping):
                continue
            meta = item.get("_meta")
            contents.append(
                McpResourceContent(
                    uri=str(item.get("uri") or uri),
                    mime_type=str(item["mimeType"]) if isinstance(item.get("mimeType"), str) else None,
                    text=item.get("text") if isinstance(item.get("text"), str) else None,
                    blob=item.get("blob") if isinstance(item.get("blob"), str) else None,
                    meta=dict(meta) if isinstance(meta, Mapping) else None,
                )
            )
        return contents

    def get_status(self, owner_key: OwnerKey) -> McpServerStatus:
        entry = self._get_entry(owner_key)
        with entry.lock:
            return self._build_status_unlocked(entry)

    def get_stats(self, owner_key: OwnerKey) -> TransportStats:
        entry = self._get_entry(owner_key)
        return entry.counters.snapshot()

    def list_servers(self, *, scope_key: str | None = None) -> list[McpServerStatus]:
        with self._lock:
            entries = [
                e for e in self._entries.values()
                if scope_key is None or e.config.scope_key == scope_key
            ]
        out: list[McpServerStatus] = []
        for entry in entries:
            with entry.lock:
                out.append(self._build_status_unlocked(entry))
        return out

    def dispose_server(self, owner_key: OwnerKey) -> McpCloseResult:
        with self._lock:
            entry = self._entries.pop(owner_key, None)
        if entry is None:
            return McpCloseResult(close_confirmed=True)
        return self._close_entry(entry)

    def _close_entry(self, entry: _ManagedEntry) -> McpCloseResult:
        with entry.lock:
            entry.retired = True
            self._cancel_reconnect_timer_unlocked(entry)
            if entry.runtime_state not in ("stopped", "failed"):
                self._transition_state(entry, "stopping")
            transport = entry.transport
            entry.transport = None

        if entry.config.transport == "external":
            close_res = McpCloseResult(close_confirmed=True)
        elif transport is not None:
            close_res = transport.close(timeout_s=entry.config.close_timeout_s)
        else:
            close_res = McpCloseResult(close_confirmed=True)

        with entry.lock:
            entry.tools.clear()
            entry.resources.clear()
            entry.pid = None
            entry.session_id = None
            self._transition_state(entry, "stopped")
        return close_res

    def dispose(self) -> dict[OwnerKey, McpCloseResult]:
        """Deterministically shut down all owned MCP transports and cancel all timers."""
        with self._lock:
            self._disposed = True
            items = list(self._entries.items())
            self._entries.clear()

        results: dict[OwnerKey, McpCloseResult] = {}
        for key, entry in items:
            results[key] = self._close_entry(entry)
        return results
