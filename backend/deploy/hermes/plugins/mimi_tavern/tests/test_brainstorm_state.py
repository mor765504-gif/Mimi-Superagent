"""Scenario & integration tests for V17M-W10 brainstorm workspace and PersonaSession wiring.

Covers:
1. Anonymized early-stage financing exploration (natural user pushback rejecting preset
   taxonomy, skipping labels, branch switch/revisit/comparison, clean promotion to S3
   `v17m-turn-context/1` execution handoff).
2. Open-ended academic research exploration (verbatim user statements, withdrawal/revision,
   labeled tentative AI hypotheses, source ref attachment, pivot/revisit/promote).
3. Long-term memory isolation & zero extra LLM calls with `PersonaSession`, `InMemoryPersonaMemoryPort`,
   and a spy Core memory port + spy planner.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence

REPO = Path(__file__).resolve().parents[5]
PERSONA_DIR = REPO / "deploy" / "hermes" / "persona"
PLUGINS_DIR = REPO / "deploy" / "hermes" / "plugins"
for p in (str(REPO), str(PLUGINS_DIR), str(PERSONA_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build as persona_build  # noqa: E402
from mimi_tavern.brainstorm_state import (  # noqa: E402
    BRANCH_STATUSES,
    LONG_TERM_MEMORY_POLICY,
    BrainstormWorkspace,
)
from mimi_tavern.memory_port import ExpressionCandidate, InMemoryPersonaMemoryPort  # noqa: E402
from mimi_tavern.mode_policy import TURN_CONTEXT_SCHEMA_VERSION  # noqa: E402
from mimi_tavern.runtime import Bundle, PersonaSession  # noqa: E402

CST = timezone(timedelta(hours=8))
DAY = datetime(2026, 11, 27, 10, 0, tzinfo=CST)


def _load_default_bundle(tmp: Path) -> Bundle:
    out = tmp / "build"
    persona_build.build(PERSONA_DIR, ["default"], out)
    return Bundle.load(out / "default" / "bundle.json")


class _SpyMemoryPort:
    """Native SEAM-03 spy port verifying ZERO brainstorm writes ever enter long-term memory."""

    def __init__(self) -> None:
        self.inner = InMemoryPersonaMemoryPort()
        self.record_calls: List[Dict[str, Any]] = []
        self.upsert_calls: List[Dict[str, Any]] = []

    def query_expressions(self, scope: str, context_tags: Sequence[str], *, limit: int = 8) -> List[ExpressionCandidate]:
        return self.inner.query_expressions(scope, context_tags, limit=limit)

    def record_expression_observation(self, scope: str, cue: Dict[str, Any]) -> Dict[str, Any]:
        self.record_calls.append({"scope": scope, "cue": cue})
        return self.inner.record_expression_observation(scope, cue)

    def upsert_context(self, **kwargs: Any) -> Dict[str, Any]:
        self.upsert_calls.append(dict(kwargs))
        return {"applied": True}

    def get_compaction_anchors(self, scope: str) -> Dict[str, Any]:
        return self.inner.get_compaction_anchors(scope)


class FinancingScenarioTests(unittest.TestCase):
    """Anonymized financing scenario: pushback -> reject taxonomy -> jump -> revisit -> promote."""

    def test_financing_pushback_branch_revisit_and_execution_handoff(self):
        ws = BrainstormWorkspace("sess-fin-anon-01")
        self.assertEqual(BRANCH_STATUSES, ("open", "active", "parked", "promoted"))
        self.assertEqual(ws.long_term_memory_policy, LONG_TERM_MEMORY_POLICY)
        self.assertFalse(ws.long_term_memory_auto_write)

        # Turn 1: Founder states concrete situation verbatim.
        b_bridge = ws.open_branch(
            "控制稀释的 6 个月过桥节奏",
            branch_path="main",
            message_id="msg-fin-1",
            summary="先守住现金流与控制权，不急着低价出让大比例股权",
            turn_number=1,
        )
        s1 = ws.record_user_statement(
            "我们账上现金还能撑 9 个月，但我不想为了凑整轮过早稀释控制权。",
            branch_path="main",
            message_id="msg-fin-1",
            turn_number=1,
        )
        self.assertEqual(b_bridge.status, "active")
        self.assertEqual(b_bridge.anchor.triple, ("sess-fin-anon-01", "main", "msg-fin-1"))

        # AI offers two clearly labeled tentative hypotheses.
        h_tax = ws.propose_hypothesis(
            "按标准 Pre-A Equity / Convertible / RBF 三类融资模板先打分",
            branch_id=b_bridge.branch_id,
            message_id="msg-fin-2",
            turn_number=1,
        )
        h_prepay = ws.propose_hypothesis(
            "把现有两家意向客户的年度合同拆成季度预付款，配一小笔可转债做缓冲",
            branch_id=b_bridge.branch_id,
            message_id="msg-fin-2",
            turn_number=1,
        )
        self.assertEqual(h_tax.status, "tentative")
        self.assertTrue(h_tax.ephemeral)

        # Turn 2: Natural user pushback rejecting preset taxonomy.
        s_push = ws.record_user_statement(
            "I don't accept your taxonomy — 别按这套 Pre-A / RBF 模板打分，我只看客户回款和过桥节奏。",
            branch_path="main",
            message_id="msg-fin-3",
            kind="pushback",
            turn_number=2,
        )
        ws.reject_hypothesis(h_tax.hypothesis_id, reason="user rejected preset taxonomy", user_statement_id=s_push.statement_id, turn_number=2)
        ws.reject_label("Pre-A / RBF 模板打分", reason="user rejected taxonomy", turn_number=2)
        self.assertEqual(h_tax.status, "rejected")
        self.assertIn("Pre-A / RBF 模板打分", ws.rejected_labels)

        # Turn 3: Switch direction to explore a pilot-order spinout path (parks b_bridge automatically).
        b_pilot = ws.switch_direction(
            "行业大客户付费试点先签订单",
            branch_path="main/alt-pilot",
            message_id="msg-fin-4",
            summary="用 2 个月交付试点换现金流验证，暂不动股权",
            turn_number=3,
        )
        ws.record_user_statement(
            "如果先签一家行业大客户的付费试点，能把现金流拉长到 14 个月。",
            branch_path="main/alt-pilot",
            message_id="msg-fin-4",
            turn_number=3,
        )
        h_pilot_risk = ws.propose_hypothesis(
            "试点交付周期可能占用核心研发 40% 精力",
            branch_id=b_pilot.branch_id,
            message_id="msg-fin-5",
            turn_number=3,
        )
        self.assertEqual(ws.branches[b_bridge.branch_id].status, "parked")
        self.assertEqual(ws.branches[b_pilot.branch_id].status, "active")

        # Lightweight comparison without forced tree jargon.
        cmp_rows = ws.compare_branches()
        self.assertEqual(len(cmp_rows), 2)
        self.assertEqual(cmp_rows[0]["user_statements"][0], s1.verbatim_text)
        self.assertEqual(cmp_rows[0]["rejected_ai_hypotheses"], [h_tax.summary])
        self.assertEqual(cmp_rows[1]["tentative_ai_hypotheses"], [h_pilot_risk.summary])

        # Turn 4: Revisit earlier bridge branch, accept one AI suggestion, leave no unaccepted guess as fact.
        revisited = ws.revisit_branch(b_bridge.branch_id, note="回到客户预付款 + 小额过桥方案", turn_number=4)
        self.assertEqual(revisited.status, "active")
        self.assertEqual(revisited.visit_count, 2)
        self.assertEqual(ws.branches[b_pilot.branch_id].status, "parked")
        ws.accept_hypothesis(h_prepay.hypothesis_id, turn_number=4)

        # Also add another unaccepted tentative hypothesis to confirm promotion keeps it out of confirmed facts.
        h_extra_tentative = ws.propose_hypothesis(
            "顺便联系三家美元基金试探估值",
            branch_id=b_bridge.branch_id,
            message_id="msg-fin-6",
            turn_number=4,
        )

        # Turn 5: Promote chosen branch cleanly into an S3 execution `turn_context`.
        handoff = ws.promote_branch(
            b_bridge.branch_id,
            target_mode="normal",
            execution_goal="起草客户季度预付款方案与小额过桥条款清单",
            objects=[
                {
                    "kind": "material",
                    "ref_id": "mat:cashflow-q4",
                    "version": "v3",
                    "checksum": "sha256:11223344",
                    "title": "Anonymized Runway Sheet",
                    "host_path": "/private/should-be-stripped.xlsx",
                }
            ],
            turn_number=5,
        )
        self.assertEqual(ws.branches[b_bridge.branch_id].status, "promoted")
        self.assertFalse(handoff["long_term_memory_written"])
        self.assertEqual(ws.export_long_term_memory_candidates(), [])

        tc = handoff["turn_context"]
        self.assertEqual(tc["schema_version"], TURN_CONTEXT_SCHEMA_VERSION)
        self.assertEqual(tc["mode"], "normal")
        self.assertEqual(tc["origin"]["session_id"], "sess-fin-anon-01")
        self.assertEqual(tc["origin"]["branch_path"], "main")
        self.assertEqual(tc["origin"]["message_id"], "msg-fin-1")
        self.assertIsNone(tc["draft_state"])
        self.assertEqual(len(tc["objects"]), 1)
        self.assertNotIn("host_path", tc["objects"][0])

        cs = tc["confirmed_state"]
        self.assertEqual(cs["promoted_branch_id"], b_bridge.branch_id)
        self.assertEqual([u["verbatim_text"] for u in cs["user_statements"]], [s1.verbatim_text, s_push.verbatim_text])
        self.assertEqual([h["hypothesis_id"] for h in cs["accepted_hypotheses"]], [h_prepay.hypothesis_id])
        self.assertEqual(cs["excluded_tentative_hypotheses_count"], 2)  # h_tax (rejected) + h_extra_tentative (tentative)
        self.assertNotIn(h_extra_tentative.summary, json.dumps(cs["accepted_hypotheses"], ensure_ascii=False))
        self.assertIn("Pre-A / RBF 模板打分", cs["rejected_labels"])

        # Prompt rendering clearly separates user exact words, tentative hypotheses, and rejected labels.
        rendered = ws.render_prompt_context()
        self.assertIn("用户原话", rendered)
        self.assertIn("AI 暂定假设·未确认", rendered)
        self.assertIn("用户已跳过/拒绝的分类或标签", rendered)
        self.assertIn("不自动写入长期记忆", rendered)


class AcademicResearchScenarioTests(unittest.TestCase):
    """Open-ended academic research scenario: revision/withdrawal, branch compare, revisit, promote."""

    def test_research_exploration_withdrawal_and_source_anchored_promotion(self):
        ws = BrainstormWorkspace("sess-acad-02")

        b_bias = ws.open_branch(
            "跨模态检索中评测集标签偏差",
            branch_path="research/root",
            message_id="msg-r1",
            objects=[
                {
                    "kind": "source",
                    "ref_id": "src:paper-a",
                    "version": "2026-01",
                    "title": "Evaluation Artifacts in Cross-Modal Retrieval",
                    "source_url": "https://example.invalid/paper-a",
                },
                # Invalid kind must be dropped safely.
                {"kind": "raw_shell_command", "ref_id": "rm -rf /"},
            ],
            turn_number=1,
        )
        s_init = ws.record_user_statement(
            "我一开始怀疑主要是图像分辨率差异导致的评测偏差。",
            branch_path="research/root",
            message_id="msg-r1",
            turn_number=1,
        )
        # Open an unactivated sibling branch (`status == "open"`).
        b_ablation = ws.open_branch(
            "小规模可控消融验证文本改写影响",
            branch_path="research/ablation",
            message_id="msg-r2",
            activate=False,
            turn_number=1,
        )
        self.assertEqual(b_ablation.status, "open")
        self.assertEqual(ws.active_branch_id, b_bias.branch_id)

        # User withdraws early hypothesis and states revised observation verbatim.
        s_rev = ws.record_user_statement(
            "不对，重新看误差样本后，更像是文本查询模板重复而不是分辨率问题。",
            branch_path="research/root",
            message_id="msg-r3",
            kind="correction",
            turn_number=2,
        )
        ws.withdraw_user_statement(s_init.statement_id, superseded_by=s_rev.statement_id, turn_number=2)
        ws.skip_label("Benchmark-First Checklist", turn_number=2)

        # Switch to the open ablation branch, then revisit and promote.
        ws.revisit_branch(b_ablation.branch_id, turn_number=3)
        self.assertEqual(ws.branches[b_ablation.branch_id].status, "active")
        self.assertEqual(ws.branches[b_bias.branch_id].status, "parked")
        ws.record_user_statement(
            "就先拿 200 条真实样本做文本改写前后对比，不跑全量基准。",
            branch_path="research/ablation",
            message_id="msg-r4",
            turn_number=3,
        )
        ws.attach_objects(
            b_ablation.branch_id,
            [{"kind": "source", "ref_id": "src:paper-a", "version": "2026-01", "title": "Paper A"}],
            turn_number=3,
        )

        # Round-trip JSON serialization preserves all anchors, statuses, and withdrawal flags.
        restored = BrainstormWorkspace.from_dict(ws.to_dict())
        self.assertEqual(restored.to_dict(), ws.to_dict())

        # Promote b_bias (testing promotion of a parked branch) excludes withdrawn s_init.
        handoff_bias = restored.promote_branch(b_bias.branch_id, target_mode="normal", turn_number=4)
        promoted_texts = [u["verbatim_text"] for u in handoff_bias["turn_context"]["confirmed_state"]["user_statements"]]
        self.assertNotIn(s_init.verbatim_text, promoted_texts)
        self.assertIn(s_rev.verbatim_text, promoted_texts)
        self.assertEqual(len(handoff_bias["turn_context"]["objects"]), 1)
        self.assertEqual(handoff_bias["turn_context"]["objects"][0]["ref_id"], "src:paper-a")

        # User can even reopen a previously promoted branch if they change their mind.
        reopened = restored.revisit_branch(b_bias.branch_id, note="补充第二组对照组", turn_number=5)
        self.assertEqual(reopened.status, "active")
        self.assertEqual(restored.shifts[-1].kind, "reopen")


class PersonaSessionIntegrationTests(unittest.TestCase):
    """End-to-end PersonaSession tests: mode binding, zero LLM calls, zero long-term memory writes."""

    def test_brainstorm_turns_never_write_long_term_memory_or_invoke_extra_llm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _load_default_bundle(root)
            # Enable planner with a spy call to prove brainstorm/study/mode switches trigger ZERO LLM calls.
            bundle.runtime = dict(bundle.runtime, planner=dict(bundle.runtime.get("planner") or {}, enabled=True))
            bundle.overlay = dict(bundle.overlay, planner_enabled=True)
            planner_calls: List[str] = []

            def spy_planner(_instr: str, payload: str) -> str:
                planner_calls.append(payload)
                return "{}"

            spy_mem = _SpyMemoryPort()
            home = root / "hermes_home"
            sess = PersonaSession(
                bundle,
                home,
                "sess-w10-e2e",
                clock=lambda: DAY,
                planner_call=spy_planner,
                memory_port=spy_mem,
            )

            # Turn 1: Direct task in normal mode -> answer directly, zero forced interrogation.
            req1 = [
                {"role": "system", "content": "SOUL"},
                {"role": "user", "content": "帮我列一下明天上午的三件优先事项"},
            ]
            c1 = sess.select(req1, req1[-1], 128000, response_mode="normal")
            self.assertIsNotNone(c1)
            self.assertEqual(c1.report["response_mode"], "normal")
            self.assertEqual(c1.report["mode_guidance"]["approach"], "direct_answer")
            self.assertEqual(c1.report["extra_llm_calls"], 0)
            self.assertFalse(c1.report["long_term_memory_written"])
            sess.complete(succeeded=True, turn_id="t1")

            # Turn 2: Switch to brainstorm mode via S3 turn_context + record exploration workspace.
            bs = sess.brainstorm_workspace()
            br1 = bs.open_branch(
                "早期现金流方案",
                branch_path="main",
                message_id="m-2",
                turn_number=2,
            )
            bs.record_user_statement(
                "我不接受你这套融资分类，先看客户预付款能不能撑过这半年。",
                branch_path="main",
                message_id="m-2",
                kind="pushback",
                turn_number=2,
            )
            bs.propose_hypothesis(
                "把年付改成首付 50% + 里程碑结算",
                branch_id=br1.branch_id,
                message_id="m-2a",
                turn_number=2,
            )
            bs.reject_label("传统融资阶段分类", turn_number=2)

            tc_brainstorm = {
                "schema_version": TURN_CONTEXT_SCHEMA_VERSION,
                "mode": "brainstorm",
                "origin": {"session_id": "sess-w10-e2e", "branch_path": "main", "message_id": "m-2"},
                "objects": [],
                "confirmed_state": {},
                "draft_state": None,
            }
            req2 = req1 + [
                {"role": "assistant", "content": "好的，这是你的三件优先事项。"},
                {"role": "user", "content": "我不接受你这套融资分类，先看客户预付款能不能撑过这半年。"},
            ]
            c2 = sess.select(req2, req2[-1], 128000, turn_context=tc_brainstorm)
            self.assertIsNotNone(c2)
            self.assertEqual(c2.report["response_mode"], "brainstorm")
            self.assertEqual(c2.report["mode_guidance"]["approach"], "acknowledge_and_pivot")
            self.assertTrue(c2.report["brainstorm_active"])
            self.assertFalse(c2.report["long_term_memory_written"])
            tail_content = c2.messages[-1]["content"]
            self.assertIn("回应倾向指引", tail_content)
            self.assertIn("用户原话", tail_content)
            self.assertIn("AI 暂定假设·未确认", tail_content)
            self.assertIn("传统融资阶段分类", tail_content)
            sess.complete(succeeded=True, turn_id="t2")

            # Turn 3: Interrupted turn must NOT advance completed_user_turns or overwrite saved state.
            c_int = sess.select(req2, {"role": "user", "content": "中断测试", "mode": "study"}, 128000)
            self.assertIsNotNone(c_int)
            self.assertEqual(c_int.report["response_mode"], "study")
            sess.complete(succeeded=False, turn_id="t3-aborted")
            self.assertEqual(sess.state.completed_user_turns, 2)
            self.assertEqual(sess.state.response_mode, "brainstorm")

            # Reload from disk: brainstorm side-state survives reload, memory_port still untouched.
            reloaded = PersonaSession(bundle, home, "sess-w10-e2e", clock=lambda: DAY, memory_port=spy_mem)
            self.assertEqual(reloaded.state.response_mode, "brainstorm")
            self.assertEqual(reloaded.brainstorm_workspace().active_branch_id, br1.branch_id)

            # Promote branch cleanly to execution turn_context -> switches session mode to normal.
            handoff = reloaded.promote_brainstorm_branch(
                br1.branch_id,
                target_mode="normal",
                execution_goal="输出客户预付款方案草稿",
            )
            self.assertEqual(reloaded.state.response_mode, "normal")
            self.assertEqual(handoff["turn_context"]["mode"], "normal")
            self.assertFalse(handoff["long_term_memory_written"])

            # Run the promoted execution turn through PersonaSession.select().
            req3 = req2 + [
                {"role": "assistant", "content": "明白，我们直接看预付款方案。"},
                {"role": "user", "content": "就按这个方向帮我起草预付款方案。"},
            ]
            c3 = reloaded.select(req3, req3[-1], 128000, turn_context=handoff["turn_context"])
            self.assertIsNotNone(c3)
            self.assertEqual(c3.report["response_mode"], "normal")
            self.assertEqual(c3.report["mode_guidance"]["approach"], "direct_answer")
            reloaded.complete(succeeded=True, turn_id="t3")

            # HARD INVARIANTS VERIFIED:
            self.assertEqual(planner_calls, [])
            self.assertEqual(spy_mem.record_calls, [])
            self.assertEqual(spy_mem.upsert_calls, [])


if __name__ == "__main__":
    unittest.main()
