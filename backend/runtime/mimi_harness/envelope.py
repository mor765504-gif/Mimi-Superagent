"""L1 Dynamic Capability Projection & Dual-Slot Context Envelope Compiler (mgrs-context/1).

Eliminates two systemic prompt defects:
1. Never tells a Markdown/mimi-ui surface to 'assume plain text'.
2. Never injects search/browser/tool strategy text for unmounted tools (0 chars).

Enforces MGRS invariants:
- G11: RequiredSlots are NEVER silently truncated (overflow raises BudgetExceededBlocked).
- OptionalSlots are deterministically truncated with explicit partial-view omitted counts.
- G07: Cache keys bind authority_generation + correction_revision + task_revision +
       manifest/tool/policy digests + TTL.
- G06: Computes SHA-256 rendering_digest & included_refs for trace persistence.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import time
from typing import Iterable, Optional

from .authority import BudgetExceededBlocked
from .context_tracker import ContextTracker
from .contracts import (
    AuthorityContext,
    ContextEnvelope,
    OptionalSlot,
    RendererCapabilities,
    RequiredSlot,
)
from .effects import ToolRegistry
from .policy import PolicyConfig, build_genui_arm_instruction


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ContextEnvelopeCompiler:
    """Compiles deterministic, capability-truthful, budget-checked ContextEnvelopes."""

    def __init__(
        self,
        *,
        max_total_chars: int = 32_000,
        cache_ttl_seconds: float = 300.0,
    ) -> None:
        self.max_total_chars = max_total_chars
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, tuple[float, ContextEnvelope]] = {}

    def build_capability_projection(
        self,
        renderer: RendererCapabilities,
        registry: ToolRegistry,
        policy: PolicyConfig,
    ) -> str:
        """L1 truthful projection from actually mounted renderer & tools only."""
        lines: list[str] = ["[Runtime Capabilities — Verified Host Projection]"]
        surface_caps: list[str] = []
        if renderer.supports_markdown:
            surface_caps.append("Markdown")
        if renderer.supports_mimi_ui:
            surface_caps.append("mimi-ui/1")
        if renderer.supports_svg:
            surface_caps.append("SVG")
        if renderer.supports_katex:
            surface_caps.append("KaTeX")
        if renderer.supports_map:
            surface_caps.append("Map")
        if renderer.supports_interactive_send_prompt:
            surface_caps.append("interactive-sendPrompt")
        if surface_caps:
            lines.append(f"- Output surface ({renderer.surface}): supports {', '.join(surface_caps)}.")
        else:
            lines.append(f"- Output surface ({renderer.surface}): plain text only.")

        genui_block = build_genui_arm_instruction(policy.genui_arm, renderer)
        if genui_block:
            lines.append(genui_block)

        descriptors = registry.descriptors()
        if not descriptors:
            lines.append("- Mounted tools: none. Answer directly from conversation context without pretending to run tools.")
        else:
            if policy.progressive_tool_disclosure:
                lines.append("- Mounted tools (compact catalog; request full schema on demand):")
                for entry in registry.compact_catalog():
                    lines.append(
                        f"  * {entry['name']} [{entry['group']} | {entry['effect']} | {entry['egress']}]: {entry['summary']}"
                    )
            else:
                lines.append("- Mounted tools (full schemas):")
                lines.append(json.dumps(registry.full_schemas(), ensure_ascii=False, sort_keys=True))

            # Strictly project strategy hints ONLY for tool groups actually mounted.
            mounted_groups = registry.groups()
            if "search" in mounted_groups:
                lines.append("- Search runtime mounted: retrieve only when an information gap or verification need exists.")
            if "computer" in mounted_groups:
                lines.append("- Computer runtime mounted: escalate from lightweight fetch to full browser/desktop only when needed.")

        return "\n".join(lines)

    def compile(
        self,
        *,
        authority: AuthorityContext,
        renderer: RendererCapabilities,
        registry: ToolRegistry,
        policy: PolicyConfig,
        required_slots: Iterable[RequiredSlot] = (),
        optional_slots: Iterable[OptionalSlot] = (),
        tracker: Optional[ContextTracker] = None,
        task_revision: int = 0,
        manifest_digest: str = "default",
        now: Optional[float] = None,
    ) -> ContextEnvelope:
        ts = time.time() if now is None else now
        correction_rev = tracker.correction_revision if tracker is not None else 0

        capability_text = self.build_capability_projection(renderer, registry, policy)
        req_list = [RequiredSlot(name="capability_projection", content=capability_text, ref="host:capabilities")]
        req_list.append(
            RequiredSlot(
                name="authority_boundary",
                content=(
                    f"[Authority Boundary] principal={authority.principal} profile={authority.profile} "
                    f"gen={authority.authority_generation} grants={','.join(sorted(authority.grants)) or 'none'}"
                ),
                ref=f"host:authority:{authority.authority_generation}",
            )
        )
        if tracker is not None and tracker.correction_notes:
            req_list.append(
                RequiredSlot(
                    name="user_corrections",
                    content="[User Corrections — Supersedes Prior Assumptions]\n"
                    + "\n".join(f"- {note}" for note in tracker.correction_notes),
                    ref=f"host:corrections:{correction_rev}",
                )
            )
        req_list.extend(required_slots)

        opt_list = sorted(list(optional_slots), key=lambda s: (s.priority, s.name))

        # G07 cache key binds all security, correction, task, capability, and input digests.
        slot_fingerprint = _sha256_text(
            json.dumps(
                {
                    "req": [(s.name, s.ref, s.content) for s in req_list],
                    "opt": [(s.name, s.ref, s.max_chars, s.priority, s.content) for s in opt_list],
                },
                ensure_ascii=False,
            )
        )
        cache_key = _sha256_text(
            json.dumps(
                {
                    "scope": authority.vault_scope_key(),
                    "correction_revision": correction_rev,
                    "task_revision": task_revision,
                    "manifest_digest": manifest_digest,
                    "policy": policy.digest(),
                    "tools": registry.names(),
                    "slots": slot_fingerprint,
                },
                sort_keys=True,
                ensure_ascii=False,
            )
        )

        cached = self._cache.get(cache_key)
        if cached is not None:
            expires_at, env = cached
            if ts < expires_at:
                return replace(env, from_cache=True)
            self._cache.pop(cache_key, None)

        # G11: assemble RequiredSlots first — NEVER silently truncate.
        sections: list[str] = []
        included_refs: list[str] = []
        used_chars = 0
        for slot in req_list:
            block = f"## {slot.name}\n{slot.content}"
            next_size = used_chars + len(block) + (2 if sections else 0)
            if next_size > self.max_total_chars:
                raise BudgetExceededBlocked(
                    f"RequiredSlot '{slot.name}' exceeds context budget "
                    f"({next_size} > {self.max_total_chars} chars); silent truncation forbidden (G11)",
                    details={
                        "slot": slot.name,
                        "required_chars": next_size,
                        "max_total_chars": self.max_total_chars,
                    },
                )
            sections.append(block)
            used_chars = next_size
            if slot.ref:
                included_refs.append(slot.ref)

        # OptionalSlots: deterministic truncation + explicit partial-view omitted count.
        omitted_counts: dict[str, int] = {}
        for slot in opt_list:
            remaining = self.max_total_chars - used_chars - 2
            header = f"## {slot.name}\n"
            if remaining <= len(header) + 32:
                omitted_counts[slot.name] = len(slot.content)
                continue
            slot_cap = min(max(0, slot.max_chars), remaining - len(header))
            content = slot.content
            if len(content) > slot_cap:
                marker_template = "\n[PARTIAL VIEW: omitted {n} chars]"
                # Reserve room for marker
                keep = max(0, slot_cap - 40)
                omitted = len(content) - keep
                marker = marker_template.format(n=omitted)
                truncated = content[:keep] + marker
                block = header + truncated
                omitted_counts[slot.name] = omitted
            else:
                block = header + content
            sections.append(block)
            used_chars += len(block) + 2
            if slot.ref:
                included_refs.append(slot.ref)

        rendered_prompt = "\n\n".join(sections)
        rendering_digest = _sha256_text(rendered_prompt)
        envelope = ContextEnvelope(
            schema="mgrs-context/1",
            rendered_prompt=rendered_prompt,
            rendering_digest=rendering_digest,
            cache_key=cache_key,
            authority_generation=authority.authority_generation,
            correction_revision=correction_rev,
            task_revision=task_revision,
            included_refs=tuple(included_refs),
            omitted_counts=omitted_counts,
            mounted_tools=registry.names(),
            capability_projection=capability_text,
            compiled_at=ts,
            from_cache=False,
        )
        self._cache[cache_key] = (ts + self.cache_ttl_seconds, envelope)
        return envelope

    def clear_cache(self) -> None:
        self._cache.clear()
