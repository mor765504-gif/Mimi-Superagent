"""Plugin Results (`capability/v1`), `mimi-ui/1` Plugin Activity Events, and Confined MCP Apps Bridge.

- Maps plugin outputs onto `adapters/capability_contracts/models.py` (`CapabilityResult`, `capability/v1`).
- Emits `mimi-ui/1` plugin activity/tool events carrying `session_id`, `run_id`, `activity_id`,
  `plugin_id`, `version`, `tool_name`, `generation`.
- Enforces Confined MCP Apps JSON-RPC bridge messages (`ui/initialize`, `ui/action`,
  `ui/tool_result`, `ui/dispose`) scoped to `(server_id, tool_name, session_id, run_id, generation)`,
  forbidding `allow-same-origin` and host secrets.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import re

from adapters.capability_contracts.models import (
    CAPABILITY_STATUSES,
    CapabilityResult,
    ContractError as CapabilityContractError,
    PROTOCOL_VERSION as CAPABILITY_PROTOCOL_VERSION,
)

from .authority import PLUGIN_HOST_BINDING_FIELDS
from .errors import (
    CONTRACT_VERSION,
    MCP_APP_PROTOCOL_VERSION,
    PluginContractError,
    SECRET_FIELD_NAMES,
    check_json_value,
    contains_secret_literal,
    freeze_value,
    has_path_traversal,
    redact_secrets,
    require_bool,
    require_cond,
    require_int,
    require_mapping,
    require_nonblank_str,
    thaw_value,
    validate_error_envelope,
)
from .manifest import (
    RAW_CAPABILITY_NAME_RE,
    UI_RESOURCE_URI_RE,
    validate_plugin_id,
    validate_semver,
)

MIMI_UI_CONTRACT = "mimi-ui/1"
PLUGIN_UI_EVENT_TYPES = frozenset(("tool.status", "auth.required", "genui.block", "genui.state"))
PLUGIN_ACTIVITY_STATUSES = frozenset((
    "running", "ok", "partial", "empty", "failed",
    "cancelled", "needs_authorization", "unavailable", "unknown",
))

HIDDEN_REASONING_KEYS = frozenset((
    "reasoning_content",
    "raw_reasoning",
    "cot",
    "chain_of_thought",
    "chain_of_thought_raw",
    "internal_monologue",
    "internal_reasoning",
    "hidden_reasoning",
    "thought_signature",
    "thinking_raw",
))

MCP_APP_BRIDGE_METHODS = frozenset((
    "ui/initialize",
    "ui/action",
    "ui/tool_result",
    "ui/dispose",
))

FORBIDDEN_MCP_APP_SANDBOX_TOKENS = frozenset((
    "allow-same-origin",
    "allow-top-navigation",
    "allow-top-navigation-by-user-activation",
    "allow-popups",
    "allow-popups-to-escape-sandbox",
    "allow-modals",
    "allow-pointer-lock",
))
ALLOWED_MCP_APP_SANDBOX_TOKENS = frozenset(("allow-scripts",))

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_RAW_HOST_PATH_RE = re.compile(r"^(?:file://|[A-Za-z]:\\|/Users/|/home/|/etc/|/var/|/private/)", re.IGNORECASE)


def _assert_no_secrets_or_host_bindings(value, path: str) -> None:
    if isinstance(value, str):
        if contains_secret_literal(value):
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Host secrets or credentials are strictly forbidden in MCP Apps bridge payloads",
                path=path,
            )
        if _RAW_HOST_PATH_RE.search(value.strip()):
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Raw host filesystem paths are forbidden in MCP Apps bridge payloads",
                path=path,
            )
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            lower = k.lower() if isinstance(k, str) else ""
            if lower in SECRET_FIELD_NAMES or k in PLUGIN_HOST_BINDING_FIELDS:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Host secret or authority binding field {k!r} is forbidden in MCP Apps bridge",
                    path=f"{path}.{k}",
                )
            _assert_no_secrets_or_host_bindings(v, f"{path}.{k}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_no_secrets_or_host_bindings(item, f"{path}[{idx}]")


@dataclass(frozen=True)
class PluginInvocationResult:
    schema_version: str
    capability_protocol: str
    plugin_id: str
    version: str
    installation_id: str
    generation: int
    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    status: str
    transport_ok: bool
    data: object = None
    evidence_refs: tuple = ()
    gaps: tuple = ()
    usage_refs: tuple = ()
    job_ref: str | None = None
    error: Mapping | None = None

    def __post_init__(self):
        object.__setattr__(self, "data", freeze_value(redact_secrets(self.data)))
        if isinstance(self.evidence_refs, list):
            object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))
        if isinstance(self.gaps, list):
            object.__setattr__(self, "gaps", tuple(self.gaps))
        if isinstance(self.usage_refs, list):
            object.__setattr__(self, "usage_refs", tuple(self.usage_refs))
        if self.error is not None:
            object.__setattr__(self, "error", freeze_value(validate_error_envelope(self.error)))
        self.validate()

    def validate(self) -> None:
        require_cond(self.schema_version == CONTRACT_VERSION, "E_BAD_MANIFEST", f"schema_version must equal {CONTRACT_VERSION!r}", path="$.schema_version")
        require_cond(
            self.capability_protocol == CAPABILITY_PROTOCOL_VERSION,
            "E_UNSUPPORTED",
            f"capability_protocol must equal {CAPABILITY_PROTOCOL_VERSION!r}",
            path="$.capability_protocol",
        )
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        validate_semver(self.version, "$.version")
        require_nonblank_str(self.installation_id, "$.installation_id", max_len=128)
        require_int(self.generation, "$.generation", min_value=1)
        for field_name in ("raw_provider_id", "raw_server_id", "raw_tool_name"):
            val = require_nonblank_str(getattr(self, field_name), f"$.{field_name}", max_len=128)
            require_cond(RAW_CAPABILITY_NAME_RE.fullmatch(val) is not None, "E_BAD_MANIFEST", f"Invalid {field_name}", path=f"$.{field_name}")
        require_cond(
            isinstance(self.status, str) and self.status in CAPABILITY_STATUSES,
            "E_BAD_MANIFEST",
            f"status must be a capability/v1 status, got {self.status!r}",
            path="$.status",
        )
        require_bool(self.transport_ok, "$.transport_ok")
        if not self.transport_ok and self.status in ("ok", "empty"):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Cannot report status ok/empty when transport_ok is false",
                path="$.status",
            )
        # Validate exact capability/v1 CapabilityResult invariants
        self.to_capability_result()

    def to_capability_result(self) -> CapabilityResult:
        try:
            return CapabilityResult(
                status=self.status,
                data=thaw_value(self.data),
                evidence_refs=self.evidence_refs,
                gaps=self.gaps,
                usage_refs=self.usage_refs,
                job_ref=self.job_ref,
            )
        except CapabilityContractError as exc:
            raise PluginContractError("E_BAD_MANIFEST", str(exc), path="$") from exc

    @classmethod
    def from_dict(cls, payload) -> "PluginInvocationResult":
        obj = require_mapping(payload, "$")
        check_json_value(obj, "$")
        allowed = {
            "schema_version", "capability_protocol", "plugin_id", "version",
            "installation_id", "generation", "raw_provider_id", "raw_server_id",
            "raw_tool_name", "status", "transport_ok", "data", "evidence_refs",
            "gaps", "usage_refs", "job_ref", "error",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown PluginInvocationResult fields: {sorted(unknown)}", path="$")
        return cls(
            schema_version=obj.get("schema_version", CONTRACT_VERSION),
            capability_protocol=obj.get("capability_protocol", CAPABILITY_PROTOCOL_VERSION),
            plugin_id=obj.get("plugin_id"),
            version=obj.get("version"),
            installation_id=obj.get("installation_id"),
            generation=obj.get("generation"),
            raw_provider_id=obj.get("raw_provider_id"),
            raw_server_id=obj.get("raw_server_id"),
            raw_tool_name=obj.get("raw_tool_name"),
            status=obj.get("status"),
            transport_ok=obj.get("transport_ok"),
            data=obj.get("data"),
            evidence_refs=tuple(obj.get("evidence_refs", ())) if isinstance(obj.get("evidence_refs", ()), (list, tuple)) else obj.get("evidence_refs"),
            gaps=tuple(obj.get("gaps", ())) if isinstance(obj.get("gaps", ()), (list, tuple)) else obj.get("gaps"),
            usage_refs=tuple(obj.get("usage_refs", ())) if isinstance(obj.get("usage_refs", ()), (list, tuple)) else obj.get("usage_refs"),
            job_ref=obj.get("job_ref"),
            error=obj.get("error"),
        )

    def to_dict(self) -> dict:
        out = {
            "schema_version": self.schema_version,
            "capability_protocol": self.capability_protocol,
            "plugin_id": self.plugin_id,
            "version": self.version,
            "installation_id": self.installation_id,
            "generation": self.generation,
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
            "status": self.status,
            "transport_ok": self.transport_ok,
            "data": thaw_value(self.data),
            "evidence_refs": list(self.evidence_refs),
            "gaps": list(self.gaps),
            "usage_refs": list(self.usage_refs),
            "job_ref": self.job_ref,
        }
        if self.error is not None:
            out["error"] = thaw_value(self.error)
        return out


@dataclass(frozen=True)
class PluginUiEvent:
    contract: str
    type: str
    session_id: str
    run_id: str
    activity_id: str
    plugin_id: str
    version: str
    tool_name: str
    generation: int
    status: str
    payload: Mapping = field(default_factory=lambda: freeze_value({}))
    seq: int | None = None

    def __post_init__(self):
        drop = SECRET_FIELD_NAMES | HIDDEN_REASONING_KEYS
        cleaned = redact_secrets(self.payload, drop_keys=drop) if isinstance(self.payload, Mapping) else self.payload
        object.__setattr__(self, "payload", freeze_value(cleaned))
        self.validate()

    def validate(self) -> None:
        require_cond(self.contract == MIMI_UI_CONTRACT, "E_UNSUPPORTED", f"contract must be {MIMI_UI_CONTRACT!r}", path="$.contract")
        require_cond(isinstance(self.type, str) and self.type in PLUGIN_UI_EVENT_TYPES, "E_UNSUPPORTED", f"Unsupported mimi-ui/1 plugin event type {self.type!r}", path="$.type")
        require_nonblank_str(self.session_id, "$.session_id", max_len=128)
        require_nonblank_str(self.run_id, "$.run_id", max_len=128)
        require_nonblank_str(self.activity_id, "$.activity_id", max_len=128)
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        validate_semver(self.version, "$.version")
        tname = require_nonblank_str(self.tool_name, "$.tool_name", max_len=128)
        require_cond(RAW_CAPABILITY_NAME_RE.fullmatch(tname) is not None, "E_BAD_MANIFEST", "Invalid tool_name", path="$.tool_name")
        require_int(self.generation, "$.generation", min_value=1)
        require_cond(
            isinstance(self.status, str) and self.status in PLUGIN_ACTIVITY_STATUSES,
            "E_BAD_MANIFEST",
            f"Unsupported plugin activity status {self.status!r}",
            path="$.status",
        )
        require_mapping(self.payload, "$.payload")
        check_json_value(self.payload, "$.payload")
        if self.seq is not None:
            require_int(self.seq, "$.seq", min_value=0)

    def to_mimi_ui_frame(self) -> dict:
        inner = {
            **thaw_value(self.payload),
            "activity_id": self.activity_id,
            "plugin_id": self.plugin_id,
            "version": self.version,
            "tool": self.tool_name,
            "tool_name": self.tool_name,
            "generation": self.generation,
            "status": self.status,
        }
        frame = {
            "contract": MIMI_UI_CONTRACT,
            "type": self.type,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "activity_id": self.activity_id,
            "plugin_id": self.plugin_id,
            "version": self.version,
            "tool_name": self.tool_name,
            "generation": self.generation,
            "status": self.status,
            "payload": inner,
        }
        if self.seq is not None:
            frame["seq"] = self.seq
        return frame

    @classmethod
    def from_dict(cls, payload) -> "PluginUiEvent":
        obj = require_mapping(payload, "$")
        check_json_value(obj, "$")
        allowed = {
            "contract", "type", "session_id", "run_id", "activity_id",
            "plugin_id", "version", "tool_name", "generation", "status",
            "payload", "seq",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown PluginUiEvent fields: {sorted(unknown)}", path="$")
        return cls(
            contract=obj.get("contract"),
            type=obj.get("type"),
            session_id=obj.get("session_id"),
            run_id=obj.get("run_id"),
            activity_id=obj.get("activity_id"),
            plugin_id=obj.get("plugin_id"),
            version=obj.get("version"),
            tool_name=obj.get("tool_name"),
            generation=obj.get("generation"),
            status=obj.get("status"),
            payload=obj.get("payload", {}),
            seq=obj.get("seq"),
        )


@dataclass(frozen=True)
class McpAppScope:
    server_id: str
    tool_name: str
    session_id: str
    run_id: str
    generation: int

    def __post_init__(self):
        self.validate()

    def validate(self, path: str = "$.scope") -> None:
        sid = require_nonblank_str(self.server_id, f"{path}.server_id", max_len=128)
        require_cond(RAW_CAPABILITY_NAME_RE.fullmatch(sid) is not None, "E_BAD_MANIFEST", "Invalid server_id", path=f"{path}.server_id")
        tname = require_nonblank_str(self.tool_name, f"{path}.tool_name", max_len=128)
        require_cond(RAW_CAPABILITY_NAME_RE.fullmatch(tname) is not None, "E_BAD_MANIFEST", "Invalid tool_name", path=f"{path}.tool_name")
        require_nonblank_str(self.session_id, f"{path}.session_id", max_len=128)
        require_nonblank_str(self.run_id, f"{path}.run_id", max_len=128)
        require_int(self.generation, f"{path}.generation", min_value=1)

    def to_dict(self) -> dict:
        return {
            "server_id": self.server_id,
            "tool_name": self.tool_name,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "generation": self.generation,
        }


@dataclass(frozen=True)
class McpAppBridgeMessage:
    jsonrpc: str
    protocol_version: str
    method: str
    server_id: str
    tool_name: str
    session_id: str
    run_id: str
    generation: int
    params: Mapping = field(default_factory=lambda: freeze_value({}))
    id: str | None = None
    sandbox: str | None = None
    resource_uri: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "params", freeze_value(self.params))
        self.validate()

    def scope(self) -> McpAppScope:
        return McpAppScope(
            server_id=self.server_id,
            tool_name=self.tool_name,
            session_id=self.session_id,
            run_id=self.run_id,
            generation=self.generation,
        )

    def validate(self) -> None:
        require_cond(self.jsonrpc == "2.0", "E_BAD_MANIFEST", "jsonrpc must be '2.0'", path="$.jsonrpc")
        require_cond(
            self.protocol_version == MCP_APP_PROTOCOL_VERSION,
            "E_UNSUPPORTED",
            f"MCP Apps bridge protocol_version must be {MCP_APP_PROTOCOL_VERSION!r}",
            path="$.protocol_version",
        )
        m = require_nonblank_str(self.method, "$.method", max_len=64)
        if m in ("tools/call", "tools/list", "resources/read", "core/command") or m.startswith(("core/", "authority/", "host/")):
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Direct unbrokered RPC method {m!r} is forbidden on MCP Apps bridge",
                path="$.method",
            )
        if m not in MCP_APP_BRIDGE_METHODS:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported MCP Apps bridge method {m!r}",
                path="$.method",
            )
        if self.method != "ui/dispose":
            rid = require_nonblank_str(self.id, "$.id", max_len=128)
            require_cond(_REQUEST_ID_RE.fullmatch(rid) is not None, "E_BAD_MANIFEST", "Invalid bridge message id", path="$.id")
        elif self.id is not None:
            rid = require_nonblank_str(self.id, "$.id", max_len=128)
            require_cond(_REQUEST_ID_RE.fullmatch(rid) is not None, "E_BAD_MANIFEST", "Invalid bridge message id", path="$.id")

        self.scope().validate("$")
        require_mapping(self.params, "$.params")
        check_json_value(self.params, "$.params")
        _assert_no_secrets_or_host_bindings(self.params, "$.params")

        if self.sandbox is not None:
            sb = require_nonblank_str(self.sandbox, "$.sandbox", max_len=128)
            tokens = [tok.strip().lower() for tok in sb.split() if tok.strip()]
            require_cond(bool(tokens), "E_BAD_MANIFEST", "sandbox must not be empty", path="$.sandbox")
            for tok in tokens:
                if tok in FORBIDDEN_MCP_APP_SANDBOX_TOKENS:
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        f"Forbidden iframe sandbox token {tok!r}",
                        path="$.sandbox",
                    )
                if tok not in ALLOWED_MCP_APP_SANDBOX_TOKENS:
                    raise PluginContractError(
                        "E_UNSUPPORTED",
                        f"Unsupported iframe sandbox token {tok!r}",
                        path="$.sandbox",
                    )

        if self.method == "ui/initialize":
            require_cond(self.sandbox == "allow-scripts", "E_GRANT_DENIED", "ui/initialize requires sandbox='allow-scripts'", path="$.sandbox")
            uri = require_nonblank_str(self.resource_uri, "$.resource_uri", max_len=512)
            require_cond(
                not has_path_traversal(uri) and UI_RESOURCE_URI_RE.fullmatch(uri) is not None,
                "E_BAD_MANIFEST",
                "ui/initialize requires a safe ui:// resource_uri",
                path="$.resource_uri",
            )
        elif self.resource_uri is not None:
            uri = require_nonblank_str(self.resource_uri, "$.resource_uri", max_len=512)
            require_cond(
                not has_path_traversal(uri) and UI_RESOURCE_URI_RE.fullmatch(uri) is not None,
                "E_BAD_MANIFEST",
                "resource_uri must be a safe ui:// URI",
                path="$.resource_uri",
            )

        if self.method == "ui/action":
            require_nonblank_str(self.params.get("action_id"), "$.params.action_id", max_len=128)
        elif self.method == "ui/tool_result":
            status = self.params.get("status")
            require_cond(
                isinstance(status, str) and status in CAPABILITY_STATUSES,
                "E_BAD_MANIFEST",
                "ui/tool_result params.status must be a capability/v1 status",
                path="$.params.status",
            )

    @classmethod
    def from_dict(cls, payload) -> "McpAppBridgeMessage":
        obj = require_mapping(payload, "$")
        check_json_value(obj, "$")
        allowed = {
            "jsonrpc", "protocol_version", "id", "method",
            "server_id", "tool_name", "session_id", "run_id", "generation",
            "sandbox", "resource_uri", "params",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown MCP Apps bridge fields: {sorted(unknown)}", path="$")
        return cls(
            jsonrpc=obj.get("jsonrpc"),
            protocol_version=obj.get("protocol_version"),
            id=obj.get("id"),
            method=obj.get("method"),
            server_id=obj.get("server_id"),
            tool_name=obj.get("tool_name"),
            session_id=obj.get("session_id"),
            run_id=obj.get("run_id"),
            generation=obj.get("generation"),
            sandbox=obj.get("sandbox"),
            resource_uri=obj.get("resource_uri"),
            params=obj.get("params", {}),
        )

    def to_dict(self) -> dict:
        out = {
            "jsonrpc": self.jsonrpc,
            "protocol_version": self.protocol_version,
            "method": self.method,
            "server_id": self.server_id,
            "tool_name": self.tool_name,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "generation": self.generation,
            "params": thaw_value(self.params),
        }
        if self.id is not None:
            out["id"] = self.id
        if self.sandbox is not None:
            out["sandbox"] = self.sandbox
        if self.resource_uri is not None:
            out["resource_uri"] = self.resource_uri
        return out


def validate_mcp_app_bridge_message(
    payload,
    *,
    expected_scope: McpAppScope | None = None,
    disposed: bool = False,
) -> McpAppBridgeMessage:
    if disposed:
        raise PluginContractError(
            "E_GRANT_REVOKED",
            "MCP Apps bridge has been disposed and no longer accepts messages",
            path="$",
        )
    msg = payload if isinstance(payload, McpAppBridgeMessage) else McpAppBridgeMessage.from_dict(payload)
    if expected_scope is not None:
        if msg.generation != expected_scope.generation:
            raise PluginContractError(
                "E_STALE_GENERATION",
                "MCP Apps bridge message generation does not match active scope",
                path="$.generation",
            )
        if msg.scope() != expected_scope:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "MCP Apps bridge message scope mismatch (cross-session/server/tool denied)",
                path="$",
            )
    return msg
