"""Canonical MCP Manager & Transport Adapters (V17P-W05).

Supports real stdio JSON-RPC 2.0 and Streamable HTTP (2025-03-26 / 2025-06-18)
transports with single runtime owner guarantee, raw identity preservation,
pre-transport authority gating, honest readiness, dynamic inventory refresh,
bounded exponential backoff reconnect, and deterministic disposal.
"""
from __future__ import annotations

from .manager import CanonicalMcpManager
from .models import (
    AuthCheckRequest,
    CancelToken,
    DEFAULT_ENV_ALLOWLIST,
    DEFAULT_PROTOCOL_VERSION,
    MAX_MCP_FRAME_BYTES,
    MCP_APPS_MIME_TYPE,
    McpCloseResult,
    McpInvocationContext,
    McpProbeResult,
    McpResourceContent,
    McpResourceInfo,
    McpServerConfig,
    McpServerStatus,
    McpToolInfo,
    OwnerKey,
    RawCapabilityIdentity,
    ReconnectPolicy,
    SCRUBBED_ENV_PREFIXES,
    SUPPORTED_MCP_PROTOCOL_VERSIONS,
    SUPPORTED_STDIO_FRAMINGS,
    SUPPORTED_TRANSPORTS,
    TransportCounters,
    TransportStats,
    build_scrubbed_env,
    validate_raw_id,
)
from .parallel_audit import (
    BoundedMcpServerTarget,
    BoundedParallelMcpAuditor,
    DEFAULT_AUDIT_CONCURRENCY,
    MAX_AUDIT_CONCURRENCY,
    MCP_AUDIT_STATES,
    ReadbackVerification,
    audit_277_official_mcp_candidates,
)
from .stdio_transport import StdioMcpTransport
from .streamable_http_transport import StreamableHttpMcpTransport

__all__ = [
    "AuthCheckRequest",
    "BoundedMcpServerTarget",
    "BoundedParallelMcpAuditor",
    "CancelToken",
    "CanonicalMcpManager",
    "DEFAULT_AUDIT_CONCURRENCY",
    "DEFAULT_ENV_ALLOWLIST",
    "DEFAULT_PROTOCOL_VERSION",
    "MAX_AUDIT_CONCURRENCY",
    "MAX_MCP_FRAME_BYTES",
    "MCP_APPS_MIME_TYPE",
    "MCP_AUDIT_STATES",
    "McpCloseResult",
    "McpInvocationContext",
    "McpProbeResult",
    "McpResourceContent",
    "McpResourceInfo",
    "McpServerConfig",
    "McpServerStatus",
    "McpToolInfo",
    "OwnerKey",
    "RawCapabilityIdentity",
    "ReadbackVerification",
    "ReconnectPolicy",
    "SCRUBBED_ENV_PREFIXES",
    "SUPPORTED_MCP_PROTOCOL_VERSIONS",
    "SUPPORTED_STDIO_FRAMINGS",
    "SUPPORTED_TRANSPORTS",
    "StdioMcpTransport",
    "StreamableHttpMcpTransport",
    "TransportCounters",
    "TransportStats",
    "audit_277_official_mcp_candidates",
    "build_scrubbed_env",
    "validate_raw_id",
]
