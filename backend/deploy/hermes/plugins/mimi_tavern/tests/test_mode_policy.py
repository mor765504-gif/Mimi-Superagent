"""Unit and contract tests for V17M-W10 shared response mode policy (`mode_policy.py`)."""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
PLUGINS_DIR = REPO / "deploy" / "hermes" / "plugins"
for p in (str(REPO), str(PLUGINS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from mimi_tavern.interaction import (  # noqa: E402
    IncomingEvent,
    InteractionKind,
    ReplyTimingPolicy,
    classify_turn_interaction,
)
from mimi_tavern.mode_policy import (  # noqa: E402
    DEFAULT_MODE,
    MODES,
    POLICY_SCHEMA_VERSION,
    TURN_CONTEXT_SCHEMA_VERSION,
    ModeGuidance,
    build_mode_guidance,
    extract_turn_mode,
    normalize_mode,
    validate_gate_question,
)


class SharedModePolicyTests(unittest.TestCase):
    def test_modes_constant_and_normalization(self):
        self.assertEqual(MODES, ("normal", "brainstorm", "study"))
        self.assertEqual(DEFAULT_MODE, "normal")
        self.assertEqual(normalize_mode(None), "normal")
        self.assertEqual(normalize_mode("  BRAINSTORM "), "brainstorm")
        self.assertEqual(normalize_mode("Study"), "study")
        self.assertEqual(normalize_mode("unknown-mode"), "normal")
        with self.assertRaises(ValueError):
            normalize_mode("unknown-mode", strict=True)

    def test_direct_task_answers_directly_without_forced_interrogation(self):
        guidance = build_mode_guidance(
            "normal",
            stuck_count=0,
            explicit_question="帮我总结这份会议纪要的三条待办",
        )
        self.assertIsInstance(guidance, ModeGuidance)
        self.assertIsInstance(guidance, dict)
        self.assertEqual(guidance["schema_version"], POLICY_SCHEMA_VERSION)
        self.assertEqual(guidance["mode"], "normal")
        self.assertEqual(guidance["approach"], "direct_answer")
        self.assertEqual(guidance["constraints"]["max_questions_per_turn"], 0)
        self.assertTrue(guidance["constraints"]["answer_direct_task_directly"])
        self.assertTrue(guidance["constraints"]["forbid_forced_interrogation"])
        self.assertIn("直接作答", guidance.instructions)
        self.assertIn("禁止强行反问", guidance.instructions)

    def test_genuine_ambiguity_enforces_gate_single_focus_non_redundant_question(self):
        guidance = build_mode_guidance(
            "normal",
            stuck_count=0,
            explicit_question="不太确定接下来该选哪个方向，想先聊聊想法",
        )
        self.assertEqual(guidance["approach"], "direct_or_single_clarification")
        self.assertEqual(guidance["constraints"]["max_questions_per_turn"], 1)
        self.assertTrue(guidance["constraints"]["gate_single_focus_non_redundant"])
        self.assertIn("GATE", guidance["instructions"])

        # GATE question validator enforces concise, single-focus, non-redundant discipline.
        ok = validate_gate_question("你更看重未来 6 个月的现金流，还是估值上限？", prior_questions=["你们团队目前有几个人？"])
        self.assertTrue(ok["valid"])

        multi = validate_gate_question("你预算多少？时间线是多久？谁来审批？")
        self.assertFalse(multi["valid"])
        self.assertEqual(multi["reason"], "multi_question_interrogation")

        dup = validate_gate_question(
            "你们团队目前有几个人？",
            prior_questions=["  你们团队目前有几个人? "],
        )
        self.assertFalse(dup["valid"])
        self.assertEqual(dup["reason"], "redundant_question")

        too_long = validate_gate_question("请详细说明" + "背景信息" * 60 + "？")
        self.assertFalse(too_long["valid"])
        self.assertEqual(too_long["reason"], "too_long")

    def test_stuck_and_explanation_escalation_shifts_approach_deterministically(self):
        # Study mode stuck_count ladder: 0 -> 1 (hint) -> 2 (explanation + example) -> 3+ (direct answer + check)
        g0 = build_mode_guidance("study", stuck_count=0, explicit_question="哈希冲突怎么处理？")
        g1 = build_mode_guidance("study", stuck_count=1, explicit_question="还是不太确定")
        g2 = build_mode_guidance("study", stuck_count=2, explicit_question="依然答不上来")
        g3 = build_mode_guidance("study", stuck_count=3, explicit_question="彻底卡住了")

        self.assertEqual(g0["approach"], "source_grounded_study")
        self.assertEqual(g1["approach"], "hint_and_reframe")
        self.assertIn("concrete_hint", g1["escalation"]["next_help_moves"])
        self.assertIn("禁止重复同一问题", g1["instructions"])

        self.assertEqual(g2["approach"], "explanation_and_worked_example")
        self.assertIn("worked_example", g2["escalation"]["next_help_moves"])
        self.assertEqual(g2["escalation"]["max_questions_per_turn"], 0)

        self.assertEqual(g3["approach"], "direct_answer_and_walkthrough")
        self.assertIn("direct_answer", g3["escalation"]["next_help_moves"])
        self.assertIn("independent_application_check", g3["escalation"]["next_help_moves"])
        self.assertEqual(g3["escalation"]["max_questions_per_turn"], 0)

        # Explicit explanation request immediately shifts approach even at stuck_count=0.
        g_exp_zh = build_mode_guidance("study", stuck_count=0, explicit_question="我不懂，能直接举例讲吗？")
        g_exp_en = build_mode_guidance("study", stuck_count=0, explicit_question="I'm confused, explain with a worked example")
        self.assertEqual(g_exp_zh["approach"], "explanation_and_worked_example")
        self.assertEqual(g_exp_en["approach"], "explanation_and_worked_example")
        self.assertEqual(g_exp_zh["escalation"]["max_questions_per_turn"], 0)

    def test_user_pushback_drops_taxonomy_immediately(self):
        for utterance in (
            "I don't accept your taxonomy. Let's look at cash runway first.",
            "我不接受你这套分类，跳过这个框架直接聊我的实际顾虑",
        ):
            g = build_mode_guidance("brainstorm", stuck_count=0, explicit_question=utterance)
            self.assertEqual(g["approach"], "acknowledge_and_pivot", utterance)
            self.assertTrue(g["escalation"]["pushback_detected"], utterance)
            self.assertEqual(g["escalation"]["max_questions_per_turn"], 0, utterance)
            self.assertIn("放下被拒标签", g["instructions"])

    def test_strict_non_authority_zero_llm_zero_mimi_air_and_turn_context_sanitization(self):
        # Attempt to smuggle host path, permissions, or arbitrary instructions via turn_context.
        turn_context = {
            "schema_version": TURN_CONTEXT_SCHEMA_VERSION,
            "mode": "brainstorm",
            "origin": {
                "session_id": "sess-1",
                "branch_path": "main/b1",
                "message_id": "msg-42",
                "block_id": "blk-1",
                "expected_state_revision": 3,
                "content_generation": 2,
                "request_key": "rk-1",
                "host_path": "/etc/passwd",
                "grant_permissions": ["shell.exec", "fs.write"],
            },
            "objects": [
                {
                    "kind": "source",
                    "ref_id": "src:abc123",
                    "version": "v2",
                    "checksum": "sha256:deadbeef",
                    "title": "Runway Notes",
                    "source_url": "https://example.invalid/runway",
                    "local_host_path": "/Users/secret/file.pdf",
                }
            ],
            "confirmed_state": {"selected_direction": "bridge"},
            "draft_state": {"unsaved_note": "still typing"},
            "permissions": ["admin.all"],
        }

        g1 = build_mode_guidance(None, turn_context=turn_context)
        g2 = build_mode_guidance(None, turn_context=turn_context)
        # Strictly deterministic.
        self.assertEqual(g1.to_dict(), g2.to_dict())
        self.assertEqual(g1["mode"], "brainstorm")
        self.assertEqual(g1["permissions_granted"], [])
        self.assertEqual(g1["extra_llm_calls"], 0)
        self.assertFalse(g1["spawns_mimi_air"])
        self.assertFalse(g1["writes_long_term_memory"])
        self.assertNotIn("mimi-air", g1["instructions"].lower())

        summary = g1["turn_context_summary"]
        self.assertNotIn("host_path", summary["origin"])
        self.assertNotIn("grant_permissions", summary["origin"])
        self.assertEqual(summary["object_count"], 1)
        self.assertNotIn("local_host_path", summary["objects"][0])
        self.assertTrue(summary["has_confirmed_state"])
        self.assertTrue(summary["has_unconfirmed_draft"])
        self.assertIn("未确认草稿", g1["instructions"])

        # JSON-serializable for W09 / protocol consumers.
        encoded = json.dumps(g1, ensure_ascii=False)
        self.assertIn(POLICY_SCHEMA_VERSION, encoded)

    def test_extract_turn_mode_priority_and_fallback(self):
        self.assertEqual(extract_turn_mode({"mode": "study"}, {"mode": "brainstorm"}), "study")
        self.assertEqual(extract_turn_mode(None, {"turn_context": {"mode": "brainstorm"}}), "brainstorm")
        self.assertEqual(extract_turn_mode(None, {"mode": "invalid"}, fallback="study"), "study")
        self.assertEqual(extract_turn_mode(None, None, fallback="invalid"), "normal")

    def test_w09_shared_policy_contract_consumption_via_repo_package_path(self):
        # Verify W09 (adapters/plugin_gateway/verticals/learning_workflow.py) can import via full repo path.
        mod = importlib.import_module("deploy.hermes.plugins.mimi_tavern.mode_policy")
        self.assertEqual(mod.MODES, ("normal", "brainstorm", "study"))
        res = mod.build_mode_guidance(
            "study",
            stuck_count=2,
            explicit_question="What does section 2 mean?",
            turn_context={
                "schema_version": "v17m-turn-context/1",
                "mode": "study",
                "origin": {"session_id": "learn-1", "branch_path": "main", "message_id": "m-7"},
                "objects": [{"kind": "material", "ref_id": "mat-1", "version": "1"}],
                "confirmed_state": {"section_id": "sec-2"},
                "draft_state": None,
            },
        )
        self.assertEqual(res["mode"], "study")
        self.assertEqual(res["approach"], "explanation_and_worked_example")
        self.assertEqual(res["permissions_granted"], [])
        self.assertEqual(res["extra_llm_calls"], 0)
        self.assertFalse(res["spawns_mimi_air"])
        self.assertEqual(res.mode, "study")
        self.assertIn("已授权材料", res.instructions)

    def test_interaction_helper_preserves_1on1_never_dropped_invariant(self):
        advisory = classify_turn_interaction("我不接受你的分类，跳过", mode="brainstorm")
        self.assertTrue(advisory["pushback_detected"])
        self.assertEqual(advisory["approach"], "acknowledge_and_pivot")
        self.assertEqual(advisory["extra_llm_calls"], 0)
        self.assertEqual(advisory["permissions_granted"], [])

        ev = IncomingEvent(
            message_id="m-1",
            conversation_id="dm-1",
            sender_id="owner",
            text="我不接受你的分类，跳过",
            timestamp=10.0,
            kind=InteractionKind.DIRECT_1ON1,
            response_mode="brainstorm",
        )
        decision = ReplyTimingPolicy(base_proactive_prob=0.0, rng=lambda: 0.99).decide(ev, in_quiet_hours=True)
        self.assertTrue(decision.should_reply)
        self.assertTrue(decision.bypassed_gate)


if __name__ == "__main__":
    unittest.main()
