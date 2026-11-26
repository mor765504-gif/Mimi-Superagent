"""Authenticated Local IPC contract (JSON-RPC 2.0 bounded envelope, v17p-ipc/1).

Enforces:
- Protocol version `v17p-ipc/1`
- Peer auth handshake (`session_token` HMAC-SHA256 with constant-time verification)
- Max payload bytes: 1 MiB (1,048,576 bytes)
- Bounded `deadline_ms`, `request_id`, cancellation (`ipc/cancel`), heartbeat (`ipc/ping`)
- Explicit method allowlist denying any Core socket / privilege escalation attempt
- Deterministic sanitized error table
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import hmac
import json
import re

from .errors import (
    ERROR_TABLE,
    IPC_PROTOCOL_VERSION,
    PluginContractError,
    check_json_value,
    freeze_value,
    require_cond,
    require_int,
    require_mapping,
    require_nonblank_str,
    thaw_value,
    validate_error_envelope,
)

MAX_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB
MIN_DEADLINE_MS = 100
MAX_DEADLINE_MS = 300_000
MIN_SESSION_TOKEN_LEN = 32
MIN_NONCE_LEN = 16
MAX_NONCE_LEN = 128

REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
PEER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")
NONCE_RE = re.compile(r"^[A-Za-z0-9._-]{16,128}$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

ALLOWED_IPC_METHODS = frozenset((
    "ipc/handshake",
    "ipc/ping",
    "ipc/cancel",
    "plugin/load",
    "plugin/unload",
    "plugin/health",
    "plugin/status",
    "capability/list",
    "capability/invoke",
    "mcp/connect",
    "mcp/disconnect",
    "mcp/resources/list",
    "mcp/resources/read",
    "mcp/prompts/list",
    "mcp/prompts/get",
))

FORBIDDEN_PRIVILEGED_PREFIXES = (
    "core/",
    "core.",
    "assisthub_core",
    "host/socket",
    "authority/",
    "credential/raw",
    "credentials/",
    "admin/",
    "os/",
    "shell/",
    "system/",
    "store/",
    "db/",
    "eval",
    "exec",
)


def validate_ipc_method(method: str, path: str = "$.method") -> str:
    text_val = require_nonblank_str(method, path, code="E_BAD_MANIFEST", max_len=128)
    lower = text_val.lower()
    if any(lower.startswith(prefix) for prefix in FORBIDDEN_PRIVILEGED_PREFIXES) or "core_socket" in lower:
        raise PluginContractError(
            "E_GRANT_DENIED",
            f"Privileged or Core-escalation IPC method {text_val!r} is forbidden",
            path=path,
        )
    if text_val not in ALLOWED_IPC_METHODS:
        raise PluginContractError(
            "E_UNSUPPORTED",
            f"IPC method {text_val!r} is not in the explicit allowlist",
            path=path,
        )
    return text_val


def compute_handshake_mac(
    session_token: str,
    *,
    protocol_version: str = IPC_PROTOCOL_VERSION,
    peer_id: str,
    nonce: str,
    timestamp_ms: int,
) -> str:
    if not isinstance(session_token, str) or len(session_token) < MIN_SESSION_TOKEN_LEN:
        raise PluginContractError(
            "E_AUTH_REQUIRED",
            f"session_token must be at least {MIN_SESSION_TOKEN_LEN} characters",
            path="$.session_token",
        )
    if protocol_version != IPC_PROTOCOL_VERSION:
        raise PluginContractError(
            "E_UNSUPPORTED",
            f"Unsupported IPC protocol_version {protocol_version!r}",
            path="$.protocol_version",
        )
    pid = require_nonblank_str(peer_id, "$.params.peer_id", code="E_AUTH_REQUIRED", max_len=128)
    require_cond(PEER_ID_RE.fullmatch(pid) is not None, "E_BAD_MANIFEST", "Invalid peer_id", path="$.params.peer_id")
    n = require_nonblank_str(nonce, "$.params.nonce", code="E_AUTH_REQUIRED", max_len=MAX_NONCE_LEN)
    require_cond(NONCE_RE.fullmatch(n) is not None, "E_BAD_MANIFEST", "Invalid handshake nonce", path="$.params.nonce")
    ts = require_int(timestamp_ms, "$.params.timestamp_ms", code="E_BAD_MANIFEST", min_value=1)
    canonical = f"{protocol_version}|{pid}|{n}|{ts}".encode("utf-8")
    return hmac.new(session_token.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_handshake_mac(
    session_token: str,
    provided_mac: str,
    *,
    protocol_version: str = IPC_PROTOCOL_VERSION,
    peer_id: str,
    nonce: str,
    timestamp_ms: int,
) -> bool:
    if not isinstance(provided_mac, str) or HEX_SHA256_RE.fullmatch(provided_mac) is None:
        raise PluginContractError("E_AUTH_REQUIRED", "Malformed handshake MAC", path="$.params.mac")
    expected = compute_handshake_mac(
        session_token,
        protocol_version=protocol_version,
        peer_id=peer_id,
        nonce=nonce,
        timestamp_ms=timestamp_ms,
    )
    if not hmac.compare_digest(expected, provided_mac):
        raise PluginContractError("E_AUTH_REQUIRED", "Peer handshake authentication failed", path="$.params.mac")
    return True


@dataclass(frozen=True)
class IpcRequest:
    jsonrpc: str
    protocol_version: str
    id: str
    method: str
    deadline_ms: int
    params: Mapping

    def __post_init__(self):
        object.__setattr__(self, "params", freeze_value(self.params))
        self.validate()

    def validate(self) -> None:
        require_cond(self.jsonrpc == "2.0", "E_BAD_MANIFEST", "jsonrpc must be '2.0'", path="$.jsonrpc")
        if self.protocol_version != IPC_PROTOCOL_VERSION:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"IPC protocol_version must be {IPC_PROTOCOL_VERSION!r}",
                path="$.protocol_version",
            )
        rid = require_nonblank_str(self.id, "$.id", code="E_BAD_MANIFEST", max_len=128)
        require_cond(REQUEST_ID_RE.fullmatch(rid) is not None, "E_BAD_MANIFEST", "Invalid request_id format", path="$.id")
        validate_ipc_method(self.method, "$.method")
        require_int(
            self.deadline_ms,
            "$.deadline_ms",
            code="E_BAD_MANIFEST",
            min_value=MIN_DEADLINE_MS,
            max_value=MAX_DEADLINE_MS,
        )
        require_mapping(self.params, "$.params", code="E_BAD_MANIFEST")
        check_json_value(self.params, "$.params", code="E_BAD_MANIFEST")

        if self.method == "ipc/handshake":
            peer_id = require_nonblank_str(self.params.get("peer_id"), "$.params.peer_id", code="E_AUTH_REQUIRED", max_len=128)
            require_cond(PEER_ID_RE.fullmatch(peer_id) is not None, "E_BAD_MANIFEST", "Invalid peer_id", path="$.params.peer_id")
            nonce = require_nonblank_str(self.params.get("nonce"), "$.params.nonce", code="E_AUTH_REQUIRED", max_len=MAX_NONCE_LEN)
            require_cond(NONCE_RE.fullmatch(nonce) is not None, "E_BAD_MANIFEST", "Invalid nonce", path="$.params.nonce")
            require_int(self.params.get("timestamp_ms"), "$.params.timestamp_ms", code="E_BAD_MANIFEST", min_value=1)
            mac = require_nonblank_str(self.params.get("mac"), "$.params.mac", code="E_AUTH_REQUIRED", max_len=64)
            require_cond(HEX_SHA256_RE.fullmatch(mac) is not None, "E_AUTH_REQUIRED", "Invalid handshake MAC", path="$.params.mac")
        elif self.method == "ipc/cancel":
            target_id = require_nonblank_str(self.params.get("target_request_id"), "$.params.target_request_id", code="E_BAD_MANIFEST", max_len=128)
            require_cond(REQUEST_ID_RE.fullmatch(target_id) is not None, "E_BAD_MANIFEST", "Invalid target_request_id", path="$.params.target_request_id")
        elif self.method == "ipc/ping":
            if "sent_at_ms" in self.params:
                require_int(self.params["sent_at_ms"], "$.params.sent_at_ms", code="E_BAD_MANIFEST", min_value=1)
        elif self.method == "capability/invoke":
            require_nonblank_str(self.params.get("installation_id"), "$.params.installation_id", max_len=128)
            require_int(self.params.get("generation"), "$.params.generation", min_value=1)
            require_nonblank_str(self.params.get("raw_provider_id"), "$.params.raw_provider_id", max_len=128)
            require_nonblank_str(self.params.get("raw_server_id"), "$.params.raw_server_id", max_len=128)
            require_nonblank_str(self.params.get("raw_tool_name"), "$.params.raw_tool_name", max_len=128)
            require_mapping(self.params.get("arguments"), "$.params.arguments")

    @classmethod
    def from_dict(cls, payload) -> "IpcRequest":
        obj = require_mapping(payload, "$", code="E_BAD_MANIFEST")
        allowed = {"jsonrpc", "protocol_version", "id", "method", "deadline_ms", "params"}
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown IPC request fields: {sorted(unknown)}", path="$")
        return cls(
            jsonrpc=obj.get("jsonrpc"),
            protocol_version=obj.get("protocol_version"),
            id=obj.get("id"),
            method=obj.get("method"),
            deadline_ms=obj.get("deadline_ms"),
            params=obj.get("params") if obj.get("params") is not None else {},
        )

    def to_dict(self) -> dict:
        return {
            "jsonrpc": self.jsonrpc,
            "protocol_version": self.protocol_version,
            "id": self.id,
            "method": self.method,
            "deadline_ms": self.deadline_ms,
            "params": thaw_value(self.params),
        }


@dataclass(frozen=True)
class IpcResponse:
    jsonrpc: str
    protocol_version: str
    id: str
    result: object = None
    error: Mapping | None = None

    def __post_init__(self):
        if self.result is not None:
            object.__setattr__(self, "result", freeze_value(self.result))
        if self.error is not None:
            object.__setattr__(self, "error", freeze_value(self.error))
        self.validate()

    def validate(self) -> None:
        require_cond(self.jsonrpc == "2.0", "E_BAD_MANIFEST", "jsonrpc must be '2.0'", path="$.jsonrpc")
        if self.protocol_version != IPC_PROTOCOL_VERSION:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"IPC protocol_version must be {IPC_PROTOCOL_VERSION!r}",
                path="$.protocol_version",
            )
        rid = require_nonblank_str(self.id, "$.id", code="E_BAD_MANIFEST", max_len=128)
        require_cond(REQUEST_ID_RE.fullmatch(rid) is not None, "E_BAD_MANIFEST", "Invalid request_id format", path="$.id")
        has_result = self.result is not None
        has_error = self.error is not None
        require_cond(
            has_result != has_error,
            "E_BAD_MANIFEST",
            "IPC response must contain exactly one of result or error",
            path="$",
        )
        if has_result:
            check_json_value(self.result, "$.result", code="E_BAD_MANIFEST")
        if has_error:
            err = require_mapping(self.error, "$.error", code="E_BAD_MANIFEST")
            data = require_mapping(err.get("data"), "$.error.data", code="E_BAD_MANIFEST")
            error_code = data.get("error_code")
            require_cond(
                isinstance(error_code, str) and error_code in ERROR_TABLE,
                "E_BAD_MANIFEST",
                "IPC error.data.error_code must be a canonical sanitized error code",
                path="$.error.data.error_code",
            )
            validate_error_envelope({
                "code": error_code,
                "rpc_code": err.get("code"),
                "message": err.get("message"),
                "retryable": data.get("retryable", ERROR_TABLE[error_code]["retryable"]),
                "path": data.get("path"),
                "details": data.get("details"),
            })

    @classmethod
    def from_dict(cls, payload) -> "IpcResponse":
        obj = require_mapping(payload, "$", code="E_BAD_MANIFEST")
        allowed = {"jsonrpc", "protocol_version", "id", "result", "error"}
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown IPC response fields: {sorted(unknown)}", path="$")
        return cls(
            jsonrpc=obj.get("jsonrpc"),
            protocol_version=obj.get("protocol_version"),
            id=obj.get("id"),
            result=obj.get("result"),
            error=obj.get("error"),
        )

    def to_dict(self) -> dict:
        out = {
            "jsonrpc": self.jsonrpc,
            "protocol_version": self.protocol_version,
            "id": self.id,
        }
        if self.result is not None:
            out["result"] = thaw_value(self.result)
        if self.error is not None:
            out["error"] = thaw_value(self.error)
        return out


def encode_ipc_frame(message: IpcRequest | IpcResponse | Mapping) -> bytes:
    if isinstance(message, (IpcRequest, IpcResponse)):
        payload = message.to_dict()
    else:
        payload = validate_ipc_message(message).to_dict()
    raw = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise PluginContractError(
            "E_TRANSPORT_FAILURE",
            f"IPC frame exceeds max_payload_bytes ({MAX_PAYLOAD_BYTES})",
            details={"max_payload_bytes": MAX_PAYLOAD_BYTES, "actual_bytes": len(raw)},
        )
    return raw


def decode_ipc_frame(raw: bytes | str) -> IpcRequest | IpcResponse:
    if isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
    elif isinstance(raw, (bytes, bytearray, memoryview)):
        raw_bytes = bytes(raw)
    else:
        raise PluginContractError("E_TRANSPORT_FAILURE", "IPC frame must be bytes or string")
    if len(raw_bytes) > MAX_PAYLOAD_BYTES:
        raise PluginContractError(
            "E_TRANSPORT_FAILURE",
            f"IPC frame exceeds max_payload_bytes ({MAX_PAYLOAD_BYTES})",
            details={"max_payload_bytes": MAX_PAYLOAD_BYTES, "actual_bytes": len(raw_bytes)},
        )
    try:
        text_val = raw_bytes.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise PluginContractError("E_TRANSPORT_FAILURE", "IPC frame is not valid UTF-8") from exc
    if not text_val:
        raise PluginContractError("E_TRANSPORT_FAILURE", "IPC frame is empty")
    try:
        parsed = json.loads(text_val)
    except json.JSONDecodeError as exc:
        raise PluginContractError("E_BAD_MANIFEST", "IPC frame is not valid JSON") from exc
    return validate_ipc_message(parsed)


def validate_ipc_message(payload) -> IpcRequest | IpcResponse:
    obj = require_mapping(payload, "$", code="E_BAD_MANIFEST")
    if "method" in obj:
        return IpcRequest.from_dict(obj)
    return IpcResponse.from_dict(obj)
