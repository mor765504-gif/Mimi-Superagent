"""Unified Plugin Gateway Package (V17P-W06).

Exports `UnifiedPluginGateway`, durable `PluginStoreAdapter`, W03/W04 `InstallerCliBridge`
and `CordisWorkerBridge`, `PluginInventory`, `PluginEventStream`, `handle_cli_command`,
plus W02 contracts, W05 MCP manager, W07 authority/isolation, and W08 market client.
"""
from __future__ import annotations

from .chat_tools import PluginChatToolBridge, make_chat_tool_key, parse_chat_tool_key
from .cli_surface import handle_cli_command
from .gateway import (
    UnifiedPluginGateway,
    normalize_credential_ref_config,
    resolve_credential_ref_id,
)
from .inventory import CatalogCapabilityEntry, CatalogPluginEntry, PluginInventory
from .ipc_bridge import (
    CordisWorkerBridge,
    InstallerCliBridge,
    IpcTransportCounters,
    UnixSocketIpcClient,
)
from .market_client import (
    HostCompatibilityConfig,
    MarketClient,
    MarketClientError,
    PinnedInstallTarget,
)
from .projection import (
    PluginEventStream,
    error_code_to_activity_status,
    error_code_to_capability_status,
    project_invocation_result,
    validate_arguments_against_schema,
)
from .store_adapter import (
    GATEWAY_META_FILENAME,
    GATEWAY_META_SCHEMA_VERSION,
    PluginStoreAdapter,
    assert_no_secrets_in_payload,
    is_pid_alive,
)

__all__ = [
    "UnifiedPluginGateway",
    "PluginChatToolBridge",
    "make_chat_tool_key",
    "parse_chat_tool_key",
    "normalize_credential_ref_config",
    "resolve_credential_ref_id",
    "handle_cli_command",
    "PluginStoreAdapter",
    "GATEWAY_META_SCHEMA_VERSION",
    "GATEWAY_META_FILENAME",
    "assert_no_secrets_in_payload",
    "is_pid_alive",
    "InstallerCliBridge",
    "CordisWorkerBridge",
    "UnixSocketIpcClient",
    "IpcTransportCounters",
    "PluginInventory",
    "CatalogPluginEntry",
    "CatalogCapabilityEntry",
    "PluginEventStream",
    "project_invocation_result",
    "validate_arguments_against_schema",
    "error_code_to_capability_status",
    "error_code_to_activity_status",
    "MarketClient",
    "MarketClientError",
    "HostCompatibilityConfig",
    "PinnedInstallTarget",
]
