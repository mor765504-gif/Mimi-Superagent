"""Immutable core data contracts for the Mimi Unified Harness Kernel.

Aligns with MGRS 0.1 invariants (G01-G14, mgrs-context/1, mgrs-result/1)
and pragmatic execution principles without third-party agent framework dependencies.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import time
from typing import Any, Callable, Mapping, Optional


class EffectLevel(str, Enum):
    """Host-declared side-effect level for every mounted tool."""

    E0_READ_ONLY = "E0_READ_ONLY"
    E1_BOUNDED_REVERSIBLE = "E1_BOUNDED_REVERSIBLE"
    E2_EXTERNAL_IRREVERSIBLE = "E2_EXTERNAL_IRREVERSIBLE"
    E3_HIGH_PRIVILEGE = "E3_HIGH_PRIVILEGE"


class EgressScope(str, Enum):
    """Orthogonal network egress boundary for privacy restoration control.

    Even an E0_READ_ONLY tool with EXTERNAL_NETWORK egress MUST NOT
    automatically restore privacy placeholders into outbound requests.
    """

    LOCAL_ONLY = "LOCAL_ONLY"
    EXTERNAL_NETWORK = "EXTERNAL_NETWORK"


class ExecutionMode(str, Enum):
    """Dialogue vs Task execution mode (dialogue has no forced convergence)."""

    DIALOGUE = "DIALOGUE"
    DIRECT_TOOL = "DIRECT_TOOL"
    MANAGED_TASK = "MANAGED_TASK"


class EvidenceLevel(str, Enum):
    """Strict MGRS G13 epistemic evidence hierarchy."""

    DOC_ONLY = "DOC_ONLY"
    FIXTURE = "FIXTURE"
    CONTROLLED_CANDIDATE = "CONTROLLED_CANDIDATE"
    LIVE_MODEL = "LIVE_MODEL"
    DEVICE = "DEVICE"
    PRODUCTION = "PRODUCTION"
    UNKNOWN = "UNKNOWN"


class CapsuleStage(str, Enum):
    """Four-stage result progression (anti-skip enforced in code)."""

    DURABLE = "DURABLE"
    ROUTED = "ROUTED"
    CONSUMED = "CONSUMED"
    ACCEPTED = "ACCEPTED"


_CAPSULE_STAGE_ORDER: dict[CapsuleStage, int] = {
    CapsuleStage.DURABLE: 0,
    CapsuleStage.ROUTED: 1,
    CapsuleStage.CONSUMED: 2,
    CapsuleStage.ACCEPTED: 3,
}


class TaskState(str, Enum):
    """Eight-state separation for versioned task DAG nodes."""

    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class AuthorityContext:
    """Host-owned immutable authority snapshot for a principal/session."""

    principal: str
    profile: str
    account: str
    session_id: str
    scope: str
    authority_generation: int = 1
    grants: frozenset[str] = field(default_factory=frozenset)
    writable_roots: tuple[str, ...] = ()
    external_demask_grants: frozenset[str] = field(default_factory=frozenset)

    def vault_scope_key(self) -> tuple[str, str, str, int]:
        """Physical vault isolation tuple."""
        return (self.principal, self.profile, self.scope, self.authority_generation)

    def with_revocation(
        self,
        *,
        drop_grants: frozenset[str] = frozenset(),
        drop_external_demask: frozenset[str] = frozenset(),
    ) -> "AuthorityContext":
        """Revoke grants and monotonically bump authority_generation."""
        return replace(
            self,
            authority_generation=self.authority_generation + 1,
            grants=self.grants - drop_grants,
            external_demask_grants=self.external_demask_grants - drop_external_demask,
        )


@dataclass(frozen=True)
class ToolDescriptor:
    """Host-declared capability specification for a mounted tool."""

    name: str
    summary: str
    schema: Mapping[str, Any]
    effect_level: EffectLevel
    egress_scope: EgressScope = EgressScope.LOCAL_ONLY
    required_grants: frozenset[str] = field(default_factory=frozenset)
    idempotency_key_fields: tuple[str, ...] = ()
    group: str = "general"
    writable_path_fields: tuple[str, ...] = ()
    allowed_demask_fields: frozenset[str] = field(default_factory=frozenset)
    handler: Optional[Callable[[dict[str, Any], AuthorityContext], Any]] = None


@dataclass(frozen=True)
class ToolCall:
    """Normalized model or programmatic tool invocation."""

    call_id: str
    tool_name: str
    arguments: Mapping[str, Any]
    request_key: Optional[str] = None
    approval_token: Optional[str] = None


@dataclass(frozen=True)
class ToolResult:
    """Host-recorded outcome of a tool invocation."""

    call_id: str
    tool_name: str
    status: str  # "succeeded" | "failed" | "blocked" | "approval_required" | "unknown"
    output: Any = None
    error: Optional[str] = None
    error_code: Optional[str] = None
    request_key: Optional[str] = None
    idempotent_replay: bool = False
    evidence_level: EvidenceLevel = EvidenceLevel.CONTROLLED_CANDIDATE
    duration_ms: float = 0.0
    observed_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class RendererCapabilities:
    """Truthful runtime surface capabilities (eliminates false 'plain text' prompts)."""

    surface: str = "desktop_web"
    supports_markdown: bool = True
    supports_mimi_ui: bool = True
    supports_svg: bool = True
    supports_katex: bool = True
    supports_map: bool = False
    supports_interactive_send_prompt: bool = True


@dataclass(frozen=True)
class RequiredSlot:
    """Non-droppable context slot (G11: overflow raises BudgetExceededBlocked)."""

    name: str
    content: str
    ref: Optional[str] = None


@dataclass(frozen=True)
class OptionalSlot:
    """Deterministically truncatable context slot (partial view with omitted_count)."""

    name: str
    content: str
    ref: Optional[str] = None
    max_chars: int = 2000
    priority: int = 10


@dataclass(frozen=True)
class ContextEnvelope:
    """Compiled prompt envelope conforming to mgrs-context/1."""

    schema: str
    rendered_prompt: str
    rendering_digest: str
    cache_key: str
    authority_generation: int
    correction_revision: int
    task_revision: int
    included_refs: tuple[str, ...]
    omitted_counts: Mapping[str, int]
    mounted_tools: tuple[str, ...]
    capability_projection: str
    compiled_at: float
    from_cache: bool = False


@dataclass(frozen=True)
class ResultCapsule:
    """Host-stamped execution capsule conforming to mgrs-result/1.

    Prevents stage skipping: DURABLE -> ROUTED -> CONSUMED -> ACCEPTED.
    Only an explicit verifier may promote a capsule to ACCEPTED.
    """

    capsule_id: str
    task_id: str
    requirement_revision: int
    authority_generation: int
    summary: str
    payload: Mapping[str, Any]
    evidence_level: EvidenceLevel
    stage: CapsuleStage = CapsuleStage.DURABLE
    schema: str = "mgrs-result/1"
    verifier_id: Optional[str] = None
    rendering_digest: Optional[str] = None
    artifacts: tuple[str, ...] = ()
    created_at: float = field(default_factory=time.time)

    def advance_stage(
        self,
        target: CapsuleStage,
        *,
        verifier_id: Optional[str] = None,
    ) -> "ResultCapsule":
        cur_idx = _CAPSULE_STAGE_ORDER[self.stage]
        tgt_idx = _CAPSULE_STAGE_ORDER[target]
        if tgt_idx != cur_idx + 1:
            raise ValueError(
                f"capsule_stage_skip_forbidden: cannot transition {self.stage.value} -> {target.value}"
            )
        if target == CapsuleStage.ACCEPTED:
            if not verifier_id or not verifier_id.strip():
                raise ValueError("capsule_acceptance_requires_named_verifier")
            return replace(self, stage=target, verifier_id=verifier_id.strip())
        return replace(self, stage=target)


@dataclass(frozen=True)
class BudgetLimits:
    """Deterministic per-turn / per-run resource fuse."""

    max_steps: int = 8
    max_tool_calls: int = 16
    max_input_chars: int = 64_000
    max_output_tokens: int = 8_192
    max_wall_seconds: float = 120.0


@dataclass(frozen=True)
class RunEvent:
    """Structured event emitted by UnifiedAgentLoop and recorded to JSONL."""

    event_type: str
    run_id: str
    session_id: str
    seq: int
    payload: Mapping[str, Any]
    timestamp: float = field(default_factory=time.time)
