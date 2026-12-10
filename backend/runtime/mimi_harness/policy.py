"""L2 Pluggable Pragmatic Policy, Zero-Classifier ExecutionModeGate, and GenUI Arm Slots.

Locked defaults (falsifiable via P2 experiments, never hard-coded as unproven truth):
- persona_baseline = "example-v1"
- genui_arm = "B"
- speculative_prefetch = False
- progressive_tool_disclosure = True
- dynamic_reasoning_effort = False  (faithful passthrough until P2 R3 ablation)
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Literal, Mapping, Optional, Sequence

from .contracts import EffectLevel, ExecutionMode, RendererCapabilities, ToolCall, ToolDescriptor


GenUIArm = Literal["A", "B", "C", "D", "E"]


@dataclass(frozen=True)
class PolicyConfig:
    """Configurable L2 policy switches (all model-behavior heuristics remain toggleable)."""

    persona_baseline: str = "example-v1"
    genui_arm: GenUIArm = "B"
    speculative_prefetch: bool = False
    progressive_tool_disclosure: bool = True
    dynamic_reasoning_effort: bool = False
    default_reasoning_effort: Optional[str] = None
    effort_schedule: Mapping[str, str] = ()

    def digest(self) -> str:
        payload = {
            "persona_baseline": self.persona_baseline,
            "genui_arm": self.genui_arm,
            "speculative_prefetch": self.speculative_prefetch,
            "progressive_tool_disclosure": self.progressive_tool_disclosure,
            "dynamic_reasoning_effort": self.dynamic_reasoning_effort,
            "default_reasoning_effort": self.default_reasoning_effort,
            "effort_schedule": dict(self.effort_schedule) if isinstance(self.effort_schedule, Mapping) else {},
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def resolve_reasoning_effort(
    policy: PolicyConfig,
    caller_effort: Optional[str] = None,
    *,
    stage: str = "synthesis",
) -> Optional[str]:
    """Resolve reasoning effort for a provider call.

    When dynamic_reasoning_effort is False (P0 default), faithfully passes through
    caller_effort (falling back only to policy.default_reasoning_effort).
    """
    if not policy.dynamic_reasoning_effort:
        if caller_effort is not None and str(caller_effort).strip():
            return str(caller_effort).strip().lower()
        return policy.default_reasoning_effort
    if isinstance(policy.effort_schedule, Mapping) and stage in policy.effort_schedule:
        return str(policy.effort_schedule[stage]).strip().lower()
    if caller_effort is not None and str(caller_effort).strip():
        return str(caller_effort).strip().lower()
    return policy.default_reasoning_effort


def build_genui_arm_instruction(arm: GenUIArm, renderer: RendererCapabilities) -> str:
    """Build the GenUI capability/pragmatic instruction slot for Arms A-E.

    Emits 0 characters if the target surface does not support mimi-ui.
    """
    if not renderer.supports_mimi_ui:
        return ""
    if arm == "A":
        # Minimal neutral capability notice (baseline ablation control)
        return "- GenUI (Arm A): You may emit fenced ```mimi-ui blocks when structured visual output is helpful."
    if arm == "B":
        # Pragmatic concise guidance (default P0 arm)
        return (
            "- GenUI (Arm B — Pragmatic): Answer in concise Markdown by default. "
            "Emit a ```mimi-ui block only when structured layout, charts, comparisons, or interactive controls "
            "genuinely clarify the user's goal. Match expression complexity to the question."
        )
    if arm == "C":
        # Visual-first structured output
        return (
            "- GenUI (Arm C — Visual-First): Prefer structured ```mimi-ui components "
            "(<Card>, <Metric>, <Chart>, <Table>, <Icon>, <Diagram>) whenever presenting data, comparisons, "
            "processes, or multi-step plans; keep prose minimal."
        )
    if arm == "D":
        # Strict schema-aware expression guidance
        return (
            "- GenUI (Arm D — Expression & Schema): Use valid ```mimi-ui/1 tags from the catalog "
            "with pure expression bindings ({...}) and clean D3-scaled charts; avoid nested card-in-card clutter "
            "and ensure every attribute value is cleanly quoted."
        )
    if arm == "E":
        # Interactive App-layer guidance
        return (
            "- GenUI (Arm E — Interactive App): Combine concise prose with interactive ```mimi-ui "
            "actions (<ActionCard>, <ChoiceChips>, <Map>, <Stop>) wired to explicit user decisions, "
            "without substituting for decisions that belong to the user."
        )
    raise ValueError(f"unsupported_genui_arm:{arm}")


class ExecutionModeGate:
    """Zero-classifier deterministic gate between open Dialogue and convergent Task.

    Pragmatic principle: Tasks converge to a completion condition; Dialogue does not.
    No extra LLM classifier call is made on every turn.
    """

    @staticmethod
    def classify(
        *,
        planned_calls: Sequence[ToolCall] = (),
        tool_descriptors: Mapping[str, ToolDescriptor] = (),
        has_dag: bool = False,
        requires_multi_step: bool = False,
    ) -> ExecutionMode:
        if has_dag or requires_multi_step:
            return ExecutionMode.MANAGED_TASK
        if not planned_calls:
            return ExecutionMode.DIALOGUE
        if len(planned_calls) > 1:
            # Multiple read-only calls can still run via PTC/Direct if purely E0
            effects = [
                tool_descriptors[c.tool_name].effect_level
                for c in planned_calls
                if c.tool_name in tool_descriptors
            ]
            if effects and all(e == EffectLevel.E0_READ_ONLY for e in effects):
                return ExecutionMode.DIRECT_TOOL
            return ExecutionMode.MANAGED_TASK
        call = planned_calls[0]
        desc = tool_descriptors.get(call.tool_name)
        if desc is None:
            return ExecutionMode.MANAGED_TASK
        if desc.effect_level in (EffectLevel.E2_EXTERNAL_IRREVERSIBLE, EffectLevel.E3_HIGH_PRIVILEGE):
            return ExecutionMode.MANAGED_TASK
        return ExecutionMode.DIRECT_TOOL
