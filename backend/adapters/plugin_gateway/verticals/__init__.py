"""V17P-W11 First-Party MCP-First Domain Verticals & Cross-Host Task Runner.

Contains:
- Blueprint P0 (`blueprint_mcp_server.py`, `blueprint_workflow.py`) — Gate P16
- Learning P0 (`learning_mcp_server.py`, `learning_workflow.py`) — Gate P17
- Cross-Host Ordinary User Task (`cross_host_runner.py`) — Gate P18
- Canonical JSON domain persistence (`storage.py`) under `PluginStoreLayout.domain_dir_for(plugin_id)`
"""
from __future__ import annotations

from .blueprint_workflow import (
    BLUEPRINT_PLUGIN_ID,
    BLUEPRINT_PROVIDER_ID,
    BLUEPRINT_SERVER_ID,
    BLUEPRINT_VERSION,
    BlueprintEngine,
    BlueprintWorkflowSession,
    blueprint_tool_definitions,
    build_blueprint_plugin_descriptor,
    mount_blueprint_mcp_session,
)
from .cross_host_runner import (
    CORDIS_PROVIDER_ID,
    CORDIS_SERVER_ID,
    CORDIS_TOOL_NAME,
    CORDIS_VERIFIER_PLUGIN_ID,
    CORDIS_VERIFIER_VERSION,
    CROSS_HOST_PLUGIN_ID,
    CROSS_HOST_VERSION,
    CordisHostClient,
    CrossHostTaskRunner,
    HostBGrantBundle,
    build_scoped_evidence_pack,
    register_host_b_cordis_grant,
)
from .learning_workflow import (
    LEARNING_PLUGIN_ID,
    LEARNING_PROVIDER_ID,
    LEARNING_SERVER_ID,
    LEARNING_VERSION,
    LearningEngine,
    LearningWorkflowSession,
    LocalFixtureTutorBackend,
    OpenAICompatibleTutorBackend,
    SourceDocument,
    build_learning_plugin_descriptor,
    learning_tool_definitions,
    mount_learning_mcp_session,
)
from .storage import DomainStateStore

__all__ = [
    "BLUEPRINT_PLUGIN_ID",
    "BLUEPRINT_PROVIDER_ID",
    "BLUEPRINT_SERVER_ID",
    "BLUEPRINT_VERSION",
    "BlueprintEngine",
    "BlueprintWorkflowSession",
    "blueprint_tool_definitions",
    "build_blueprint_plugin_descriptor",
    "mount_blueprint_mcp_session",
    "LEARNING_PLUGIN_ID",
    "LEARNING_PROVIDER_ID",
    "LEARNING_SERVER_ID",
    "LEARNING_VERSION",
    "LearningEngine",
    "LearningWorkflowSession",
    "LocalFixtureTutorBackend",
    "OpenAICompatibleTutorBackend",
    "SourceDocument",
    "build_learning_plugin_descriptor",
    "learning_tool_definitions",
    "mount_learning_mcp_session",
    "CROSS_HOST_PLUGIN_ID",
    "CROSS_HOST_VERSION",
    "CORDIS_PROVIDER_ID",
    "CORDIS_SERVER_ID",
    "CORDIS_TOOL_NAME",
    "CORDIS_VERIFIER_PLUGIN_ID",
    "CORDIS_VERIFIER_VERSION",
    "CordisHostClient",
    "CrossHostTaskRunner",
    "HostBGrantBundle",
    "build_scoped_evidence_pack",
    "register_host_b_cordis_grant",
    "DomainStateStore",
]
