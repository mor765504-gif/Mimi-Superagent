"""Mimi Unified Harness Kernel (P0+).

Pure Python execution kernel decoupled from legacy Hermes runtime.
Enforces L1 deterministic invariants (dynamic capability projection, E0-E3 +
EgressScope tool gates, idempotency ledger, context envelope budgeting,
single-boundary local privacy) while keeping L2 pragmatic/search/effort
policies pluggable and falsifiable.
"""
from __future__ import annotations

from .contracts import (
    AuthorityContext,
    BudgetLimits,
    CapsuleStage,
    ContextEnvelope,
    EffectLevel,
    EgressScope,
    EvidenceLevel,
    ExecutionMode,
    OptionalSlot,
    RendererCapabilities,
    RequiredSlot,
    ResultCapsule,
    RunEvent,
    TaskState,
    ToolCall,
    ToolDescriptor,
    ToolResult,
)
from .policy import ExecutionModeGate, PolicyConfig

__all__ = [
    "AuthorityContext",
    "BudgetLimits",
    "CapsuleStage",
    "ContextEnvelope",
    "EffectLevel",
    "EgressScope",
    "EvidenceLevel",
    "ExecutionMode",
    "ExecutionModeGate",
    "OptionalSlot",
    "PolicyConfig",
    "RendererCapabilities",
    "RequiredSlot",
    "ResultCapsule",
    "RunEvent",
    "TaskState",
    "ToolCall",
    "ToolDescriptor",
    "ToolResult",
]
