"""Data models, identities, counters, and policies for Canonical MCP Manager (V17P-W05).

Preserves strict separation between:
- Owner identity: `(scope_key, connection_key)` -> one active runtime owner
- Raw capability identity: `(raw_provider_id, raw_server_id, raw_tool_name)`
- Informational display alias: `display_alias` (NEVER carries authority or dispatch truth)
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import os
import threading
from typing import Any
from urllib.parse import urlsplit

from adapters.plugin_gateway.contracts import (
    CapabilityGrant,
    HostIdentityRef,
    PluginCapabilityBinding,
    PluginContractError,
    PROJECTION_FLAGS,
    RUNTIME_STATES,
)
from adapters.plugin_gateway.contracts.errors import (
    contains_secret_literal,
    require_bool,
    require_cond,
    require_nonblank_str,
    sanitize_error_message,
)
from adapters.plugin_gateway.contracts.manifest import (
    MCP_APPS_MIME_RE,
    RAW_CAPABILITY_NAME_RE,
    UI_RESOURCE_URI_RE,
)

SUPPORTED_MCP_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_TRANSPORTS = frozenset(("stdio", "streamable_http", "external"))
SUPPORTED_STDIO_FRAMINGS = frozenset(("newline", "content_length", "auto"))

MAX_MCP_FRAME_BYTES = 4 * 1024 * 1024
MAX_MCP_PAGES = 64
MAX_MCP_INVENTORY_ITEMS = 10_000

DEFAULT_ENV_ALLOWLIST = frozenset(("PATH", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT"))
SCRUBBED_ENV_PREFIXES = ("ASSISTHUB_", "MIMI_")
MCP_APPS_MIME_TYPE = "text/html;profile=mcp-app"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_raw_id(value: str, path: str) -> str:
    text_val = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=128)
    require_cond(
        RAW_CAPABILITY_NAME_RE.fullmatch(text_val) is not None,
        "E_BAD_MANIFEST",
        f"Invalid raw MCP identity component {text_val!r}",
        path=path,
    )
    return text_val


def build_scrubbed_env(
    *,
    base_env: Mapping[str, str] | None = None,
    extra_env: Mapping[str, str] | None = None,
    explicit_allowlist: tuple[str, ...] = (),
) -> dict[str, str]:
    """Construct a scrubbed child process environment.

    - Copies ONLY safe system keys (`DEFAULT_ENV_ALLOWLIST`) plus keys explicitly
      listed in `explicit_allowlist`.
    - NEVER leaks `ASSISTHUB_*` or `MIMI_*` (or any other ambient secret env var)
      unless explicitly named in `explicit_allowlist` or explicitly set in `extra_env`.
    """
    source = os.environ if base_env is None else base_env
    explicit_set = {k for k in explicit_allowlist if isinstance(k, str) and k}
    env: dict[str, str] = {}

    for key in DEFAULT_ENV_ALLOWLIST:
        if key in source and isinstance(source[key], str):
            env[key] = source[key]

    for key in explicit_set:
        if key in source and isinstance(source[key], str):
            env[key] = source[key]

    if extra_env:
        for key, value in extra_env.items():
            if not isinstance(key, str) or not key or "\x00" in key:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    "Environment variable name must be a non-empty string without NUL bytes",
                    path="$.env",
                )
            if not isinstance(value, str) or "\x00" in value:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Environment variable value for {key!r} must be a string without NUL bytes",
                    path=f"$.env.{key}",
                )
            env[key] = value

    # Defense in depth: ensure no unrequested ASSISTHUB_ / MIMI_ leaked from base_env
    configured_keys = explicit_set | (set(extra_env.keys()) if extra_env else set())
    for key in list(env.keys()):
        if key.startswith(SCRUBBED_ENV_PREFIXES) and key not in configured_keys:
            del env[key]

    return env


@dataclass(frozen=True)
class OwnerKey:
    """Single runtime owner key `(scope_key, connection_key)`."""

    scope_key: str
    connection_key: str

    def __post_init__(self) -> None:
        require_nonblank_str(self.scope_key, "$.owner_key.scope_key", max_len=256)
        require_nonblank_str(self.connection_key, "$.owner_key.connection_key", max_len=256)

    def as_tuple(self) -> tuple[str, str]:
        return (self.scope_key, self.connection_key)

    def __str__(self) -> str:
        return f"{self.scope_key}::{self.connection_key}"


@dataclass(frozen=True)
class RawCapabilityIdentity:
    """Authoritative raw MCP identity kept completely independent of display_alias."""

    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    display_alias: str | None = None

    def __post_init__(self) -> None:
        validate_raw_id(self.raw_provider_id, "$.raw_provider_id")
        validate_raw_id(self.raw_server_id, "$.raw_server_id")
        validate_raw_id(self.raw_tool_name, "$.raw_tool_name")
        if self.display_alias is not None:
            require_nonblank_str(self.display_alias, "$.display_alias", max_len=128)

    def raw_key(self) -> tuple[str, str, str]:
        return (self.raw_provider_id, self.raw_server_id, self.raw_tool_name)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
        }
        if self.display_alias is not None:
            out["display_alias"] = self.display_alias
        return out


@dataclass(frozen=True)
class ReconnectPolicy:
    """Bounded exponential backoff reconnect policy (aligned with DSH mcp-client)."""

    enabled: bool = True
    initial_delay_s: float = 0.05
    max_delay_s: float = 5.0
    max_attempts: int = 5
    stability_window_s: float = 10.0

    def __post_init__(self) -> None:
        require_bool(self.enabled, "$.reconnect.enabled")
        for name in ("initial_delay_s", "max_delay_s", "stability_window_s"):
            val = getattr(self, name)
            require_cond(
                isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val > 0,
                "E_BAD_MANIFEST",
                f"reconnect.{name} must be a positive finite number",
                path=f"$.reconnect.{name}",
            )
        require_cond(
            self.initial_delay_s <= self.max_delay_s,
            "E_BAD_MANIFEST",
            "reconnect.initial_delay_s must be <= max_delay_s",
            path="$.reconnect.initial_delay_s",
        )
        require_cond(
            type(self.max_attempts) is int and self.max_attempts >= 1,
            "E_BAD_MANIFEST",
            "reconnect.max_attempts must be a positive integer",
            path="$.reconnect.max_attempts",
        )

    def delay_for_attempt(self, attempt: int) -> float:
        idx = max(1, int(attempt))
        return min(float(self.max_delay_s), float(self.initial_delay_s) * (2 ** (idx - 1)))


@dataclass(frozen=True)
class TransportStats:
    """Immutable snapshot of actual real transport counters."""

    requests_sent: int = 0
    notifications_sent: int = 0
    responses_received: int = 0
    bytes_tx: int = 0
    bytes_rx: int = 0
    connect_count: int = 0
    cancel_count: int = 0
    reconnect_count: int = 0
    error_count: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "requests_sent": self.requests_sent,
            "notifications_sent": self.notifications_sent,
            "responses_received": self.responses_received,
            "bytes_tx": self.bytes_tx,
            "bytes_rx": self.bytes_rx,
            "connect_count": self.connect_count,
            "cancel_count": self.cancel_count,
            "reconnect_count": self.reconnect_count,
            "error_count": self.error_count,
        }


class TransportCounters:
    """Thread-safe mutable transport counter accumulator."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests_sent = 0
        self._notifications_sent = 0
        self._responses_received = 0
        self._bytes_tx = 0
        self._bytes_rx = 0
        self._connect_count = 0
        self._cancel_count = 0
        self._reconnect_count = 0
        self._error_count = 0

    def record_request_sent(self, nbytes: int) -> None:
        with self._lock:
            self._requests_sent += 1
            self._bytes_tx += max(0, int(nbytes))

    def record_notification_sent(self, nbytes: int) -> None:
        with self._lock:
            self._notifications_sent += 1
            self._bytes_tx += max(0, int(nbytes))

    def record_bytes_tx(self, nbytes: int) -> None:
        with self._lock:
            self._bytes_tx += max(0, int(nbytes))

    def record_response_received(self, nbytes: int = 0) -> None:
        with self._lock:
            self._responses_received += 1
            self._bytes_rx += max(0, int(nbytes))

    def record_bytes_rx(self, nbytes: int) -> None:
        with self._lock:
            self._bytes_rx += max(0, int(nbytes))

    def record_connect(self) -> None:
        with self._lock:
            self._connect_count += 1

    def record_cancel(self) -> None:
        with self._lock:
            self._cancel_count += 1

    def record_reconnect(self) -> None:
        with self._lock:
            self._reconnect_count += 1

    def record_error(self) -> None:
        with self._lock:
            self._error_count += 1

    def snapshot(self) -> TransportStats:
        with self._lock:
            return TransportStats(
                requests_sent=self._requests_sent,
                notifications_sent=self._notifications_sent,
                responses_received=self._responses_received,
                bytes_tx=self._bytes_tx,
                bytes_rx=self._bytes_rx,
                connect_count=self._connect_count,
                cancel_count=self._cancel_count,
                reconnect_count=self._reconnect_count,
                error_count=self._error_count,
            )


class CancelToken:
    """Thread-safe cooperative/preemptive cancellation token for in-flight MCP operations."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str = ""
        self._callbacks: list[Callable[[str], None]] = []

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason or "cancelled"

    def cancel(self, reason: str = "cancelled_by_caller") -> None:
        safe_reason = sanitize_error_message(reason, max_len=128) or "cancelled"
        callbacks: list[Callable[[str], None]] = []
        with self._lock:
            if self._event.is_set():
                return
            self._reason = safe_reason
            self._event.set()
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        for cb in callbacks:
            try:
                cb(safe_reason)
            except Exception:
                pass

    def on_cancel(self, callback: Callable[[str], None]) -> Callable[[], None]:
        already_cancelled = False
        reason = ""
        with self._lock:
            if self._event.is_set():
                already_cancelled = True
                reason = self._reason or "cancelled"
            else:
                self._callbacks.append(callback)
        if already_cancelled:
            try:
                callback(reason)
            except Exception:
                pass
            return lambda: None

        def _unsubscribe() -> None:
            with self._lock:
                try:
                    self._callbacks.remove(callback)
                except ValueError:
                    pass

        return _unsubscribe


@dataclass(frozen=True)
class McpToolInfo:
    """Discovered MCP tool preserving raw identity independent of display_alias."""

    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})
    description: str = ""
    display_alias: str | None = None
    annotations: dict[str, Any] | None = None
    meta: dict[str, Any] | None = None
    mutating: bool = False

    def __post_init__(self) -> None:
        validate_raw_id(self.raw_provider_id, "$.tool.raw_provider_id")
        validate_raw_id(self.raw_server_id, "$.tool.raw_server_id")
        validate_raw_id(self.raw_tool_name, "$.tool.raw_tool_name")
        if self.display_alias is not None:
            require_nonblank_str(self.display_alias, "$.tool.display_alias", max_len=128)

    def identity(self) -> RawCapabilityIdentity:
        return RawCapabilityIdentity(
            raw_provider_id=self.raw_provider_id,
            raw_server_id=self.raw_server_id,
            raw_tool_name=self.raw_tool_name,
            display_alias=self.display_alias,
        )

    def raw_key(self) -> tuple[str, str, str]:
        return (self.raw_provider_id, self.raw_server_id, self.raw_tool_name)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
            "input_schema": dict(self.input_schema),
            "description": self.description,
            "mutating": self.mutating,
        }
        if self.display_alias is not None:
            out["display_alias"] = self.display_alias
        if self.annotations is not None:
            out["annotations"] = dict(self.annotations)
        if self.meta is not None:
            out["_meta"] = dict(self.meta)
        return out


@dataclass(frozen=True)
class McpResourceInfo:
    """Discovered MCP resource preserving MCP Apps `ui://`, MIME type, and `_meta`."""

    raw_provider_id: str
    raw_server_id: str
    uri: str
    name: str = ""
    description: str = ""
    mime_type: str | None = None
    meta: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        validate_raw_id(self.raw_provider_id, "$.resource.raw_provider_id")
        validate_raw_id(self.raw_server_id, "$.resource.raw_server_id")
        require_nonblank_str(self.uri, "$.resource.uri", max_len=1024)

    @property
    def is_mcp_app(self) -> bool:
        uri_ok = UI_RESOURCE_URI_RE.fullmatch(self.uri) is not None
        mime_ok = bool(self.mime_type and MCP_APPS_MIME_RE.fullmatch(self.mime_type.strip()))
        return uri_ok and mime_ok

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "uri": self.uri,
            "name": self.name,
            "description": self.description,
            "is_mcp_app": self.is_mcp_app,
        }
        if self.mime_type is not None:
            out["mimeType"] = self.mime_type
        if self.meta is not None:
            out["_meta"] = dict(self.meta)
        return out


@dataclass(frozen=True)
class McpResourceContent:
    """Payload item returned by `resources/read` preserving MIME type and `_meta`."""

    uri: str
    mime_type: str | None = None
    text: str | None = None
    blob: str | None = None
    meta: dict[str, Any] | None = None

    @property
    def is_mcp_app(self) -> bool:
        uri_ok = UI_RESOURCE_URI_RE.fullmatch(self.uri) is not None
        mime_ok = bool(self.mime_type and MCP_APPS_MIME_RE.fullmatch(self.mime_type.strip()))
        return uri_ok and mime_ok

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"uri": self.uri}
        if self.mime_type is not None:
            out["mimeType"] = self.mime_type
        if self.text is not None:
            out["text"] = self.text
        if self.blob is not None:
            out["blob"] = self.blob
        if self.meta is not None:
            out["_meta"] = dict(self.meta)
        return out


@dataclass(frozen=True)
class McpCloseResult:
    """Independent transport closure and cleanup confirmation."""

    close_confirmed: bool
    cleanup_error: str | None = None
    pid: int | None = None
    session_terminated: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"close_confirmed": self.close_confirmed}
        if self.cleanup_error is not None:
            out["cleanup_error"] = self.cleanup_error
        if self.pid is not None:
            out["pid"] = self.pid
        if self.session_terminated is not None:
            out["session_terminated"] = self.session_terminated
        return out


@dataclass(frozen=True)
class McpProbeResult:
    """Stage-classified outcome of a one-shot MCP probe."""

    ok: bool
    owner_key: OwnerKey
    stage: str
    protocol_version: str | None = None
    server_info: dict[str, Any] | None = None
    tool_names: tuple[str, ...] = ()
    resource_uris: tuple[str, ...] = ()
    duration_ms: float = 0.0
    observed_at: str = field(default_factory=utc_now_iso)
    close_result: McpCloseResult | None = None
    error: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.ok,
            "owner_key": list(self.owner_key.as_tuple()),
            "stage": self.stage,
            "tool_names": list(self.tool_names),
            "resource_uris": list(self.resource_uris),
            "duration_ms": self.duration_ms,
            "observed_at": self.observed_at,
        }
        if self.protocol_version is not None:
            out["protocol_version"] = self.protocol_version
        if self.server_info is not None:
            out["server_info"] = dict(self.server_info)
        if self.close_result is not None:
            out["close_result"] = self.close_result.to_dict()
        if self.error is not None:
            out["error"] = dict(self.error)
        return out


@dataclass(frozen=True)
class McpServerStatus:
    """Observed status projection for one managed MCP server."""

    owner_key: OwnerKey
    raw_provider_id: str
    raw_server_id: str
    transport: str
    runtime_state: str
    package_state: str = "installed_disabled"
    enabled: bool = True
    active_grant: bool = True
    projection_flags: tuple[str, ...] = ()
    protocol_version: str | None = None
    server_info: dict[str, Any] | None = None
    session_id: str | None = None
    pid: int | None = None
    tool_count: int = 0
    resource_count: int = 0
    probe_observed_at: str | None = None
    last_error: dict[str, Any] | None = None
    stats: TransportStats = field(default_factory=TransportStats)
    generation: int = 1
    external_owner: bool = False

    def __post_init__(self) -> None:
        require_cond(
            self.runtime_state in RUNTIME_STATES,
            "E_BAD_MANIFEST",
            f"Unknown runtime_state {self.runtime_state!r}",
            path="$.runtime_state",
        )
        for flag in self.projection_flags:
            require_cond(
                flag in PROJECTION_FLAGS,
                "E_BAD_MANIFEST",
                f"Unknown projection flag {flag!r}",
                path="$.projection_flags",
            )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "owner_key": list(self.owner_key.as_tuple()),
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "transport": self.transport,
            "runtime_state": self.runtime_state,
            "package_state": self.package_state,
            "enabled": self.enabled,
            "active_grant": self.active_grant,
            "projection_flags": list(self.projection_flags),
            "tool_count": self.tool_count,
            "resource_count": self.resource_count,
            "stats": self.stats.to_dict(),
            "generation": self.generation,
            "external_owner": self.external_owner,
        }
        if self.protocol_version is not None:
            out["protocol_version"] = self.protocol_version
        if self.server_info is not None:
            out["server_info"] = dict(self.server_info)
        if self.session_id is not None:
            out["session_id"] = self.session_id
        if self.pid is not None:
            out["pid"] = self.pid
        if self.probe_observed_at is not None:
            out["probe_observed_at"] = self.probe_observed_at
        if self.last_error is not None:
            out["last_error"] = dict(self.last_error)
        return out


@dataclass(frozen=True)
class McpInvocationContext:
    """Scoped host authority and execution metadata for one MCP operation."""

    binding: PluginCapabilityBinding | None = None
    grant: CapabilityGrant | None = None
    current_host_identity: HostIdentityRef | None = None
    current_installation_generation: int | None = None
    required_scope: str = "tool.invoke"
    now: str | datetime | None = None
    use_native_authority: bool = False
    native_expected_ref: str | None = None
    recheck_after_call: bool = False
    session_id: str | None = None
    run_id: str | None = None
    mutating: bool | None = None
    metadata: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class AuthCheckRequest:
    """Structured context delivered to a manager's pre-transport authorizer hook."""

    owner_key: OwnerKey
    raw_provider_id: str
    raw_server_id: str
    operation: str  # "tools/call", "tools/list", "resources/list", "resources/read"
    raw_tool_name: str | None = None
    resource_uri: str | None = None
    invocation_context: McpInvocationContext | None = None
    phase: str = "pre_transport"  # "pre_transport" | "post_transport"


@dataclass(frozen=True)
class McpServerConfig:
    """Validated MCP server configuration for one `OwnerKey`."""

    scope_key: str
    connection_key: str
    raw_provider_id: str
    raw_server_id: str
    transport: str
    command: tuple[str, ...] = ()
    env: Mapping[str, str] | None = None
    explicit_env_allowlist: tuple[str, ...] = ()
    cwd: str | None = None
    framing: str = "newline"
    url: str | None = None
    headers: Mapping[str, str] | None = None
    credential_resolver: Callable[[dict[str, Any]], Mapping[str, str] | None] | None = None
    auth_refresh_handler: Callable[[dict[str, Any]], bool | Mapping[str, str] | None] | None = None
    external_owner: Any = None
    display_alias: str | None = None
    enabled: bool = True
    active_grant: bool = True
    package_state: str = "installed_disabled"
    projection_flags: tuple[str, ...] = ()
    startup_timeout_s: float = 15.0
    request_timeout_s: float = 30.0
    close_timeout_s: float = 3.0
    reconnect: ReconnectPolicy = field(default_factory=ReconnectPolicy)
    client_name: str = "mimi-plugin-gateway"
    client_version: str = "1.0.0"
    protocol_version: str = DEFAULT_PROTOCOL_VERSION
    generation: int = 1
    max_frame_bytes: int = MAX_MCP_FRAME_BYTES

    def __post_init__(self) -> None:
        normalized_transport = "streamable_http" if self.transport == "streamable-http" else self.transport
        object.__setattr__(self, "transport", normalized_transport)
        if isinstance(self.command, list):
            object.__setattr__(self, "command", tuple(self.command))
        if isinstance(self.explicit_env_allowlist, list):
            object.__setattr__(self, "explicit_env_allowlist", tuple(self.explicit_env_allowlist))
        if isinstance(self.projection_flags, list):
            object.__setattr__(self, "projection_flags", tuple(self.projection_flags))

        OwnerKey(self.scope_key, self.connection_key)
        validate_raw_id(self.raw_provider_id, "$.raw_provider_id")
        validate_raw_id(self.raw_server_id, "$.raw_server_id")
        require_cond(
            self.transport in SUPPORTED_TRANSPORTS,
            "E_UNSUPPORTED",
            f"Unsupported MCP transport {self.transport!r}",
            path="$.transport",
        )
        require_cond(
            self.protocol_version in SUPPORTED_MCP_PROTOCOL_VERSIONS,
            "E_UNSUPPORTED",
            f"Unsupported MCP protocol_version {self.protocol_version!r}",
            path="$.protocol_version",
        )
        for name in ("startup_timeout_s", "request_timeout_s", "close_timeout_s"):
            val = getattr(self, name)
            require_cond(
                isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val > 0,
                "E_BAD_MANIFEST",
                f"{name} must be a positive finite number",
                path=f"$.{name}",
            )
        require_bool(self.enabled, "$.enabled")
        require_bool(self.active_grant, "$.active_grant")
        require_cond(
            isinstance(self.reconnect, ReconnectPolicy),
            "E_BAD_MANIFEST",
            "reconnect must be ReconnectPolicy",
            path="$.reconnect",
        )

        if self.transport == "stdio":
            require_cond(
                isinstance(self.command, tuple) and len(self.command) > 0 and all(isinstance(c, str) and c for c in self.command),
                "E_BAD_MANIFEST",
                "stdio transport requires non-empty command argv",
                path="$.command",
            )
            require_cond(
                self.framing in SUPPORTED_STDIO_FRAMINGS,
                "E_UNSUPPORTED",
                f"Unsupported stdio framing {self.framing!r}",
                path="$.framing",
            )
            require_cond(self.url is None, "E_BAD_MANIFEST", "stdio transport must not specify url", path="$.url")
            require_cond(self.headers is None, "E_BAD_MANIFEST", "stdio transport must not specify headers", path="$.headers")
        elif self.transport == "streamable_http":
            url_val = require_nonblank_str(self.url, "$.url", max_len=2048)
            parsed = urlsplit(url_val)
            require_cond(
                parsed.scheme in ("http", "https") and bool(parsed.hostname),
                "E_BAD_MANIFEST",
                "streamable_http transport requires a valid http/https URL with hostname",
                path="$.url",
            )
            require_cond(
                parsed.username is None and parsed.password is None and not contains_secret_literal(url_val),
                "E_BAD_MANIFEST",
                "streamable_http URL must not contain embedded credentials or secrets",
                path="$.url",
            )
            require_cond(len(self.command) == 0, "E_BAD_MANIFEST", "streamable_http transport must not specify command", path="$.command")
        elif self.transport == "external":
            require_cond(
                self.external_owner is not None,
                "E_BAD_MANIFEST",
                "external transport requires an external_owner delegate",
                path="$.external_owner",
            )

    @property
    def owner_key(self) -> OwnerKey:
        return OwnerKey(self.scope_key, self.connection_key)
