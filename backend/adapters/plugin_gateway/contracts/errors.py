"""Sanitized error table, secret redaction, and shared fail-closed validation helpers.

CONTRACT_VERSION = "v17p-plugin-contract/1"
IPC_PROTOCOL_VERSION = "v17p-ipc/1"

Stdlib-only; zero I/O or ambient environment reads.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import math
import re
from types import MappingProxyType

CONTRACT_VERSION = "v17p-plugin-contract/1"
IPC_PROTOCOL_VERSION = "v17p-ipc/1"
MCP_APP_PROTOCOL_VERSION = "v17p-mcp-app/1"
STORE_SCHEMA_VERSION = "v17p-plugin-store/1"

# Exact canonical sanitized error table (15 codes).
# JSON-RPC server error codes are in the reserved [-32099, -32000] range.
ERROR_TABLE = MappingProxyType({
    "E_BAD_MANIFEST": MappingProxyType({
        "code": "E_BAD_MANIFEST",
        "rpc_code": -32001,
        "retryable": False,
        "category": "validation",
        "default_message": "Plugin manifest or contract payload is malformed.",
    }),
    "E_UNSUPPORTED": MappingProxyType({
        "code": "E_UNSUPPORTED",
        "rpc_code": -32002,
        "retryable": False,
        "category": "compatibility",
        "default_message": "Requested runtime, capability, platform, or protocol version is unsupported.",
    }),
    "E_NOT_INSTALLED": MappingProxyType({
        "code": "E_NOT_INSTALLED",
        "rpc_code": -32003,
        "retryable": False,
        "category": "lifecycle",
        "default_message": "Plugin installation was not found.",
    }),
    "E_STALE_GENERATION": MappingProxyType({
        "code": "E_STALE_GENERATION",
        "rpc_code": -32004,
        "retryable": False,
        "category": "concurrency",
        "default_message": "Expected generation does not match current authoritative generation.",
    }),
    "E_GRANT_DENIED": MappingProxyType({
        "code": "E_GRANT_DENIED",
        "rpc_code": -32005,
        "retryable": False,
        "category": "authority",
        "default_message": "Current host authority or explicit approval is required.",
    }),
    "E_GRANT_REVOKED": MappingProxyType({
        "code": "E_GRANT_REVOKED",
        "rpc_code": -32006,
        "retryable": False,
        "category": "authority",
        "default_message": "Capability grant or bridge session has been revoked.",
    }),
    "E_AUTH_REQUIRED": MappingProxyType({
        "code": "E_AUTH_REQUIRED",
        "rpc_code": -32007,
        "retryable": False,
        "category": "auth",
        "default_message": "Authentication is required before proceeding.",
    }),
    "E_AUTH_EXPIRED": MappingProxyType({
        "code": "E_AUTH_EXPIRED",
        "rpc_code": -32008,
        "retryable": False,
        "category": "auth",
        "default_message": "Authentication lease or credential grant has expired.",
    }),
    "E_DEP_BUILD_FAILED": MappingProxyType({
        "code": "E_DEP_BUILD_FAILED",
        "rpc_code": -32009,
        "retryable": False,
        "category": "installer",
        "default_message": "Plugin dependency resolution or build step failed.",
    }),
    "E_HEALTH_FAILED": MappingProxyType({
        "code": "E_HEALTH_FAILED",
        "rpc_code": -32010,
        "retryable": True,
        "category": "runtime",
        "default_message": "Plugin runtime health probe failed.",
    }),
    "E_DEADLINE": MappingProxyType({
        "code": "E_DEADLINE",
        "rpc_code": -32011,
        "retryable": True,
        "category": "timeout",
        "default_message": "Operation exceeded its bounded deadline.",
    }),
    "E_CANCELLED": MappingProxyType({
        "code": "E_CANCELLED",
        "rpc_code": -32012,
        "retryable": False,
        "category": "cancellation",
        "default_message": "Operation was cancelled.",
    }),
    "E_TRANSPORT_FAILURE": MappingProxyType({
        "code": "E_TRANSPORT_FAILURE",
        "rpc_code": -32013,
        "retryable": True,
        "category": "transport",
        "default_message": "Local IPC or plugin transport failed.",
    }),
    "E_UNKNOWN_SIDE_EFFECT": MappingProxyType({
        "code": "E_UNKNOWN_SIDE_EFFECT",
        "rpc_code": -32014,
        "retryable": False,
        "category": "reconciliation",
        "default_message": "Remote or external side effect outcome is unknown and requires reconciliation.",
    }),
    "E_OS_ISOLATION_UNAVAILABLE": MappingProxyType({
        "code": "E_OS_ISOLATION_UNAVAILABLE",
        "rpc_code": -32015,
        "retryable": False,
        "category": "isolation",
        "default_message": "Required OS-level isolation boundary is unavailable on this host.",
    }),
})

ERROR_CODES = frozenset(ERROR_TABLE.keys())

SECRET_FIELD_NAMES = frozenset((
    "password", "passwd", "pwd", "secret", "otp", "totp", "passcode",
    "token", "access_token", "refresh_token", "id_token", "session_token",
    "bearer", "cookie", "cookies", "set_cookie", "authorization",
    "auth_header", "card_number", "cvv", "cvc", "pan", "pin",
    "credential", "credentials", "api_key", "apikey", "private_key",
    "client_secret", "raw_secret", "raw_token", "secret_value",
))

FORBIDDEN_PROTO_KEYS = frozenset(("__proto__", "constructor", "prototype"))

_SECRET_LITERAL_PATTERNS = (
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(
        r"\b(password|passwd|pwd|secret|otp|totp|passcode|access_token|refresh_token|"
        r"id_token|session_token|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&\"',;]+)",
        re.IGNORECASE,
    ),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    re.compile(r"-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"(https?://)([^/\s:@]+):([^/\s@]+)@", re.IGNORECASE),
)

_SHELL_INTERPOLATION_RE = re.compile(
    r"(`|\$\(|\$\{|[\x00-\x1f\x7f]|\|\||&&|[;|<>])"
)


def contains_secret_literal(value: str) -> bool:
    if not isinstance(value, str) or not value:
        return False
    return any(pattern.search(value) is not None for pattern in _SECRET_LITERAL_PATTERNS)


def sanitize_error_message(message: str, *, max_len: int = 256) -> str:
    if not isinstance(message, str):
        return ""
    out = message
    out = _SECRET_LITERAL_PATTERNS[0].sub("Bearer [REDACTED]", out)
    out = _SECRET_LITERAL_PATTERNS[1].sub(r"\1\2[REDACTED]", out)
    out = _SECRET_LITERAL_PATTERNS[2].sub("[REDACTED]", out)
    out = _SECRET_LITERAL_PATTERNS[3].sub("[REDACTED_PRIVATE_KEY]", out)
    out = _SECRET_LITERAL_PATTERNS[4].sub("[REDACTED_JWT]", out)
    out = _SECRET_LITERAL_PATTERNS[5].sub(r"\1[REDACTED]@", out)
    out = re.sub(r"[\x00-\x1f\x7f]+", " ", out).strip()
    if len(out) > max_len:
        out = out[: max_len - 3] + "..."
    return out


def redact_secrets(value, *, key_hint: str = "", drop_keys: frozenset[str] = SECRET_FIELD_NAMES):
    if isinstance(value, str):
        return sanitize_error_message(value, max_len=4096)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, Mapping):
        cleaned = {}
        for k, v in value.items():
            if not isinstance(k, str):
                continue
            lower = k.lower()
            if lower in drop_keys or k in FORBIDDEN_PROTO_KEYS:
                continue
            cleaned[k] = redact_secrets(v, key_hint=lower, drop_keys=drop_keys)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item, key_hint=key_hint, drop_keys=drop_keys) for item in value]
    return sanitize_error_message(str(value))


def contains_shell_interpolation(value: str) -> bool:
    if not isinstance(value, str):
        return False
    return _SHELL_INTERPOLATION_RE.search(value) is not None


def has_path_traversal(value: str) -> bool:
    if not isinstance(value, str):
        return True
    if "\x00" in value or "\\" in value:
        return True
    parts = value.split("/")
    return any(part == ".." for part in parts)


class PluginContractError(ValueError):
    """Fail-closed contract violation bound to a canonical sanitized error code."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        path: str | None = None,
        details: Mapping | None = None,
    ):
        if code not in ERROR_TABLE:
            raise ValueError(f"Unknown plugin contract error code: {code!r}")
        entry = ERROR_TABLE[code]
        safe_msg = sanitize_error_message(message) if message else entry["default_message"]
        self.code = code
        self.rpc_code = entry["rpc_code"]
        self.retryable = entry["retryable"]
        self.category = entry["category"]
        self.message = safe_msg or entry["default_message"]
        self.path = sanitize_error_message(path, max_len=128) if path else None
        self.details = redact_secrets(dict(details)) if isinstance(details, Mapping) else {}
        full = f"{self.code}" + (f" ({self.path})" if self.path else "") + f": {self.message}"
        super().__init__(full)

    def to_dict(self) -> dict:
        out = {
            "code": self.code,
            "rpc_code": self.rpc_code,
            "message": self.message,
            "retryable": self.retryable,
            "category": self.category,
        }
        if self.path:
            out["path"] = self.path
        if self.details:
            out["details"] = self.details
        return out

    def to_rpc_error(self) -> dict:
        data = {
            "error_code": self.code,
            "retryable": self.retryable,
            "category": self.category,
        }
        if self.path:
            data["path"] = self.path
        if self.details:
            data["details"] = self.details
        return {
            "code": self.rpc_code,
            "message": self.message,
            "data": data,
        }


def make_error_envelope(
    code: str,
    message: str | None = None,
    *,
    path: str | None = None,
    details: Mapping | None = None,
) -> dict:
    return PluginContractError(code, message, path=path, details=details).to_dict()


def validate_error_envelope(payload) -> dict:
    require_mapping(payload, "$", code="E_BAD_MANIFEST")
    code = payload.get("code")
    if not isinstance(code, str) or code not in ERROR_TABLE:
        raise PluginContractError("E_BAD_MANIFEST", "Unknown error code in error envelope", path="$.code")
    entry = ERROR_TABLE[code]
    rpc_code = payload.get("rpc_code", entry["rpc_code"])
    if type(rpc_code) is not int or rpc_code != entry["rpc_code"]:
        raise PluginContractError("E_BAD_MANIFEST", "Mismatched rpc_code for error envelope", path="$.rpc_code")
    msg = payload.get("message")
    require_nonblank_str(msg, "$.message", code="E_BAD_MANIFEST")
    if contains_secret_literal(msg):
        raise PluginContractError("E_BAD_MANIFEST", "Error message must not contain raw secret literals", path="$.message")
    retryable = payload.get("retryable", entry["retryable"])
    if type(retryable) is not bool or retryable != entry["retryable"]:
        raise PluginContractError("E_BAD_MANIFEST", "Mismatched retryable flag for error envelope", path="$.retryable")
    return make_error_envelope(
        code,
        msg,
        path=payload.get("path"),
        details=payload.get("details") if isinstance(payload.get("details"), Mapping) else None,
    )


def require_cond(
    condition: bool,
    code: str,
    message: str,
    *,
    path: str | None = None,
    details: Mapping | None = None,
) -> None:
    if not condition:
        raise PluginContractError(code, message, path=path, details=details)


def require_mapping(value, path: str, *, code: str = "E_BAD_MANIFEST") -> Mapping:
    if not isinstance(value, Mapping):
        raise PluginContractError(code, "Expected a JSON object", path=path)
    for k in value.keys():
        if not isinstance(k, str):
            raise PluginContractError(code, "Object keys must be strings", path=path)
        if k in FORBIDDEN_PROTO_KEYS:
            raise PluginContractError(code, f"Forbidden key {k!r}", path=f"{path}.{k}")
    return value


def require_nonblank_str(
    value,
    path: str,
    *,
    code: str = "E_BAD_MANIFEST",
    max_len: int = 4096,
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PluginContractError(code, "Expected a non-empty string", path=path)
    if len(value) > max_len:
        raise PluginContractError(code, f"String exceeds max length {max_len}", path=path)
    if "\x00" in value:
        raise PluginContractError(code, "String must not contain NUL bytes", path=path)
    return value


def require_bool(value, path: str, *, code: str = "E_BAD_MANIFEST") -> bool:
    if type(value) is not bool:
        raise PluginContractError(code, "Expected a boolean", path=path)
    return value


def require_int(
    value,
    path: str,
    *,
    code: str = "E_BAD_MANIFEST",
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if type(value) is not int:
        raise PluginContractError(code, "Expected an integer", path=path)
    if min_value is not None and value < min_value:
        raise PluginContractError(code, f"Integer must be >= {min_value}", path=path)
    if max_value is not None and value > max_value:
        raise PluginContractError(code, f"Integer must be <= {max_value}", path=path)
    return value


def require_iso_timestamp(value, path: str, *, code: str = "E_BAD_MANIFEST") -> str:
    text_val = require_nonblank_str(value, path, code=code, max_len=64)
    try:
        parsed = datetime.fromisoformat(text_val.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PluginContractError(code, "Expected ISO-8601 timestamp", path=path) from exc
    if parsed.utcoffset() is None:
        raise PluginContractError(code, "ISO-8601 timestamp must include timezone offset", path=path)
    return text_val


def check_json_value(value, path: str = "$", *, code: str = "E_BAD_MANIFEST", max_depth: int = 32) -> None:
    if max_depth < 0:
        raise PluginContractError(code, "JSON nesting exceeds maximum depth", path=path)
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and "\x00" in value:
            raise PluginContractError(code, "String must not contain NUL bytes", path=path)
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PluginContractError(code, "JSON number must be finite", path=path)
        return
    if isinstance(value, Mapping):
        for k, child in value.items():
            if not isinstance(k, str):
                raise PluginContractError(code, "JSON object keys must be strings", path=path)
            if k in FORBIDDEN_PROTO_KEYS:
                raise PluginContractError(code, f"Forbidden key {k!r}", path=f"{path}.{k}")
            check_json_value(child, f"{path}.{k}", code=code, max_depth=max_depth - 1)
        return
    if isinstance(value, (list, tuple)):
        for idx, child in enumerate(value):
            check_json_value(child, f"{path}[{idx}]", code=code, max_depth=max_depth - 1)
        return
    raise PluginContractError(code, "Value is not JSON-compatible", path=path)


def freeze_value(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k: freeze_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_value(item) for item in value)
    return value


def thaw_value(value):
    if isinstance(value, Mapping):
        return {k: thaw_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw_value(item) for item in value]
    return value
