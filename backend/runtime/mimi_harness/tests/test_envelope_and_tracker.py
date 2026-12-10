"""P0 Contract Tests: Dynamic Capability Projection, Dual-Slot Budget (G11), Cache Invalidation (G07), ContextTracker."""
from __future__ import annotations

import unittest

from runtime.mimi_harness.authority import BudgetExceededBlocked
from runtime.mimi_harness.context_tracker import ContextTracker, EvidenceItem
from runtime.mimi_harness.contracts import (
    AuthorityContext,
    EffectLevel,
    EgressScope,
    OptionalSlot,
    RendererCapabilities,
    RequiredSlot,
    ToolDescriptor,
)
from runtime.mimi_harness.effects import ToolRegistry
from runtime.mimi_harness.envelope import ContextEnvelopeCompiler
from runtime.mimi_harness.policy import PolicyConfig, resolve_reasoning_effort


class TestEnvelopeAndContextTracker(unittest.TestCase):
    def setUp(self) -> None:
        self.auth = AuthorityContext(
            principal="owner",
            profile="default",
            account="local",
            session_id="sess-env",
            scope="session:sess-env",
            authority_generation=1,
            grants=frozenset({"read"}),
        )
        self.renderer = RendererCapabilities(
            surface="desktop_web",
            supports_markdown=True,
            supports_mimi_ui=True,
        )

    def test_dynamic_capability_projection_truthfulness(self) -> None:
        compiler = ContextEnvelopeCompiler()
        empty_registry = ToolRegistry()
        policy = PolicyConfig(genui_arm="B")

        env = compiler.compile(
            authority=self.auth,
            renderer=self.renderer,
            registry=empty_registry,
            policy=policy,
        )
        # Never emits legacy false plain-text bug
        self.assertNotIn("assume plain text", env.rendered_prompt.lower())
        self.assertIn("Markdown", env.capability_projection)
        self.assertIn("mimi-ui/1", env.capability_projection)
        # Unmounted search tools -> 0 chars of search strategy text
        self.assertNotIn("Search runtime mounted", env.capability_projection)
        self.assertEqual(env.mounted_tools, ())

        # Once a search tool IS actually mounted, search projection appears truthfully
        search_registry = ToolRegistry([
            ToolDescriptor(
                name="search_query",
                summary="Query local & vertical search",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.EXTERNAL_NETWORK,
                group="search",
            )
        ])
        env2 = compiler.compile(
            authority=self.auth,
            renderer=self.renderer,
            registry=search_registry,
            policy=policy,
        )
        self.assertIn("Search runtime mounted", env2.capability_projection)
        self.assertIn("search_query", env2.mounted_tools)

    def test_dynamic_reasoning_effort_defaults_false_faithful_passthrough(self) -> None:
        policy = PolicyConfig()
        self.assertFalse(policy.dynamic_reasoning_effort)
        self.assertFalse(policy.speculative_prefetch)
        self.assertEqual(policy.persona_baseline, "example-v1")
        # Faithfully passes through caller effort regardless of stage
        self.assertEqual(resolve_reasoning_effort(policy, "high", stage="retrieval"), "high")
        self.assertEqual(resolve_reasoning_effort(policy, "low", stage="synthesis"), "low")
        self.assertIsNone(resolve_reasoning_effort(policy, None, stage="synthesis"))

        # Opt-in R3 experiment schedule overrides per stage
        exp_policy = PolicyConfig(
            dynamic_reasoning_effort=True,
            effort_schedule={"retrieval": "low", "synthesis": "high"},
        )
        self.assertEqual(resolve_reasoning_effort(exp_policy, "medium", stage="retrieval"), "low")
        self.assertEqual(resolve_reasoning_effort(exp_policy, "medium", stage="synthesis"), "high")

    def test_g11_required_slot_overflow_blocked_optional_truncated(self) -> None:
        compiler = ContextEnvelopeCompiler(max_total_chars=900)
        with self.assertRaises(BudgetExceededBlocked):
            compiler.compile(
                authority=self.auth,
                renderer=self.renderer,
                registry=ToolRegistry(),
                policy=PolicyConfig(),
                required_slots=[RequiredSlot(name="huge_contract", content="X" * 1500, ref="req:1")],
            )

        # OptionalSlot is deterministically truncated with omitted_counts recorded
        compiler2 = ContextEnvelopeCompiler(max_total_chars=2400)
        env = compiler2.compile(
            authority=self.auth,
            renderer=self.renderer,
            registry=ToolRegistry(),
            policy=PolicyConfig(),
            optional_slots=[OptionalSlot(name="long_memory", content="M" * 3000, ref="mem:1", max_chars=400)],
        )
        self.assertGreater(env.omitted_counts.get("long_memory", 0), 0)
        self.assertIn("PARTIAL VIEW", env.rendered_prompt)
        self.assertIn("mem:1", env.included_refs)

    def test_g07_cache_hit_and_invalidation_on_revocation_correction_ttl(self) -> None:
        compiler = ContextEnvelopeCompiler(cache_ttl_seconds=60.0)
        tracker = ContextTracker()
        reg = ToolRegistry()
        policy = PolicyConfig()

        e1 = compiler.compile(authority=self.auth, renderer=self.renderer, registry=reg, policy=policy, tracker=tracker, now=100.0)
        self.assertFalse(e1.from_cache)
        e2 = compiler.compile(authority=self.auth, renderer=self.renderer, registry=reg, policy=policy, tracker=tracker, now=120.0)
        self.assertTrue(e2.from_cache)
        self.assertEqual(e1.rendering_digest, e2.rendering_digest)

        # Revocation bumps authority_generation -> immediate miss
        revoked = self.auth.with_revocation(drop_grants=frozenset({"read"}))
        e3 = compiler.compile(authority=revoked, renderer=self.renderer, registry=reg, policy=policy, tracker=tracker, now=121.0)
        self.assertFalse(e3.from_cache)
        self.assertNotEqual(e1.cache_key, e3.cache_key)

        # User correction bumps correction_revision -> immediate miss & correction appears in RequiredSlot
        tracker.invalidate_on_user_correction(topic="pricing", note="Use CNY, not USD")
        e4 = compiler.compile(authority=self.auth, renderer=self.renderer, registry=reg, policy=policy, tracker=tracker, now=122.0)
        self.assertFalse(e4.from_cache)
        self.assertIn("Use CNY, not USD", e4.rendered_prompt)

        # TTL expiry -> miss
        e5 = compiler.compile(authority=self.auth, renderer=self.renderer, registry=reg, policy=policy, tracker=tracker, now=200.0)
        self.assertFalse(e5.from_cache)

    def test_context_tracker_skips_auto_inject_but_allows_explicit_reread(self) -> None:
        tracker = ContextTracker()
        tracker.register(EvidenceItem(ref="ev:1", source="doc", title="Spec", content="0123456789ABCDEF", topic="spec"))

        first = tracker.select_for_auto_inject()
        self.assertEqual([i.ref for i in first], ["ev:1"])
        # Second auto-inject skips already-injected ref
        second = tracker.select_for_auto_inject()
        self.assertEqual(second, [])

        # Explicit re-read is ALWAYS allowed (Experiment Correction #1)
        read1 = tracker.explicit_read("ev:1", start=0, end=10)
        read2 = tracker.explicit_read("ev:1", start=10, end=16)
        self.assertEqual(read1["content"], "0123456789")
        self.assertEqual(read2["content"], "ABCDEF")
        self.assertEqual(tracker.explicit_read_count("ev:1"), 2)


if __name__ == "__main__":
    unittest.main()
