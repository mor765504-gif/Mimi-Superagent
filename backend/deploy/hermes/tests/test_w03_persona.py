"""W03 acceptance & regression tests for mimi_tavern, SEAM-03, interaction policy,
_tool_status accuracy, persona subtraction, and card preservation.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
PERSONA_DIR = REPO / "deploy" / "hermes" / "persona"
PLUGINS_DIR = REPO / "deploy" / "hermes" / "plugins"
if str(PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGINS_DIR))
if str(PERSONA_DIR) not in sys.path:
    sys.path.insert(0, str(PERSONA_DIR))

import build as persona_build  # noqa: E402
from mimi_tavern import (  # noqa: E402
    EXPRESSION_CATEGORY,
    ExpressionCandidate,
    ExpressionLearner,
    ExpressionSelector,
    IncomingEvent,
    InMemoryPersonaMemoryPort,
    InteractionKind,
    MessageBatcher,
    MimiMemoryPortAdapter,
    ReplyTimingPolicy,
    SourceFilterPolicy,
    is_explicit_task_request,
)
from mimi_tavern.compiler import (  # noqa: E402
    RUNTIME_HEADER,
    RUNTIME_TAG,
    StateLine,
    TokenLimits,
    compile_request,
)
from mimi_tavern.lorebook import Candidate  # noqa: E402
from mimi_tavern.runtime import Bundle, PersonaSession, _tool_status, tool_evidence  # noqa: E402

CST = timezone(timedelta(hours=8))
DAY = datetime(2026, 11, 25, 11, 0, tzinfo=CST)


def _load_real_default_bundle(tmp: Path) -> Bundle:
    out = tmp / "build"
    persona_build.build(PERSONA_DIR, ["default"], out)
    return Bundle.load(out / "default" / "bundle.json")


class ToolStatusAndEvidenceTests(unittest.TestCase):
    def test_403_denied_unauthorized_timeout_failed_unknown_never_default_success(self):
        non_success_payloads = [
            "HTTP 403 Forbidden",
            {"status": 403, "message": "Forbidden"},
            {"http_status": 403},
            {"status_code": 403},
            {"code": 403},
            {"is_error": False, "status": 403},
            {"is_error": False, "message": "HTTP 403 Forbidden"},
            "denied",
            {"status": "denied"},
            {"is_error": False, "status": "denied"},
            {"is_error": False, "reason": "permission denied"},
            "unauthorized",
            {"is_error": False, "detail": "unauthorized"},
            "timeout",
            "request timed out",
            {"status": "timeout"},
            {"is_error": False, "result": "timeout"},
            {"code": 504},
            {"error": "timeout"},
            "failed",
            {"status": "failed"},
            {"is_error": False, "status": "failed"},
            {"applied": False, "reason": "unavailable"},
            {"ok": False},
            "UNKNOWN",
            "unknown",
            {"status": "UNKNOWN"},
            {"is_error": False, "status": "UNKNOWN"},
            {"result": "unknown"},
            "",
            None,
        ]
        for payload in non_success_payloads:
            with self.subTest(payload=payload):
                status = _tool_status(payload)
                self.assertNotEqual(status, "success")

        self.assertEqual(_tool_status({"is_error": False, "status": 403}), "auth_error")
        self.assertEqual(_tool_status({"is_error": False, "detail": "unauthorized"}), "auth_error")
        self.assertEqual(_tool_status({"is_error": False, "status": "denied"}), "denied")
        self.assertEqual(_tool_status({"is_error": False, "result": "timeout"}), "timeout")
        self.assertEqual(_tool_status({"is_error": False, "status": "failed"}), "error")
        self.assertEqual(_tool_status({"is_error": False, "status": "UNKNOWN"}), "unknown")
        self.assertEqual(_tool_status(""), "unknown")
        self.assertEqual(_tool_status(None), "unknown")

    def test_clean_success_receipts_and_benign_text_remain_success(self):
        self.assertEqual(_tool_status({"ok": True}), "success")
        self.assertEqual(_tool_status({"success": True, "request_id": "r1"}), "success")
        self.assertEqual(_tool_status("[]"), "success")
        self.assertEqual(_tool_status({"cards_delivered": True}), "success")
        self.assertEqual(_tool_status({"ok": True, "events": [{"title": "Room 403"}]}), "success")
        self.assertEqual(_tool_status({"ok": True, "summary": "0 failed"}), "success")
        self.assertEqual(_tool_status([{"type": "text", "text": '{"ok": true}'}]), "success")
        self.assertEqual(_tool_status([{"type": "text", "text": "HTTP 403 Forbidden"}]), "auth_error")

    def test_tool_evidence_gates_session_facts_and_cards_delivered(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = _load_real_default_bundle(Path(tmp))
            sess = PersonaSession(bundle, None, "s-tool", clock=lambda: DAY)
            msgs = [
                {"role": "system", "content": "SOUL"},
                {"role": "user", "content": "怎么还没安排好？"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "mcp__google_workspace__calendar_list", "arguments": "{}"},
                        },
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "mcp__share_intake__share_intake_create", "arguments": "{}"},
                        },
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "c1",
                    "is_error": False,
                    "content": json.dumps({"is_error": False, "status": 403, "message": "HTTP 403 Forbidden"}),
                },
                {
                    "role": "tool",
                    "tool_call_id": "c2",
                    "content": json.dumps({"status": "UNKNOWN", "cards_delivered": True}),
                },
            ]
            compiled = sess.select(msgs, msgs[1], 128000)
            self.assertIsNotNone(compiled)
            self.assertEqual(compiled.report["facts"]["calendar_read_status"], "auth_error")
            self.assertFalse(compiled.report["facts"]["cards_delivered"])
            self.assertEqual(
                tool_evidence(msgs),
                [
                    {"name": "mcp__google_workspace__calendar_list", "status": "auth_error"},
                    {"name": "mcp__share_intake__share_intake_create", "status": "unknown", "cards_delivered": False},
                ],
            )
            self.assertIn("soul-v2-ex07", compiled.report["slots"].get("examples", []))


class InteractionAndBatchingTests(unittest.TestCase):
    def test_1on1_explicit_requests_are_never_probabilistically_dropped(self):
        policy = ReplyTimingPolicy(
            base_proactive_prob=0.0,
            min_proactive_interval_seconds=9999.0,
            max_consecutive_proactive=0,
            rng=lambda: 0.9999,
        )
        samples = [
            "帮我查一下明天日程",
            "please summarize this doc",
            "/status",
            "123456",
            "https://chatgpt.com/share/abc",
            "在吗？",
            "随便聊聊",
        ]
        for idx, text in enumerate(samples):
            ev = IncomingEvent(
                message_id=f"m{idx}",
                conversation_id="dm-1",
                sender_id="owner",
                text=text,
                timestamp=1000.0 + idx,
                kind=InteractionKind.DIRECT_1ON1,
            )
            decision = policy.decide(
                ev,
                now=1000.5 + idx,
                in_quiet_hours=True,
                last_proactive_reply_at=1000.0,
                consecutive_proactive_replies=100,
            )
            self.assertTrue(decision.should_reply, text)
            self.assertTrue(decision.bypassed_gate, text)
            self.assertFalse(decision.is_proactive_group, text)
            self.assertEqual(decision.probability, 1.0, text)
            self.assertEqual(decision.category, "direct_reply", text)

        self.assertTrue(is_explicit_task_request("123456"))
        self.assertTrue(is_explicit_task_request("/restart"))
        self.assertTrue(is_explicit_task_request("帮我看看日志"))

    def test_reminders_distinct_from_proactive_group_chat(self):
        policy = ReplyTimingPolicy(base_proactive_prob=0.0, rng=lambda: 0.9999)
        reminder = IncomingEvent(
            message_id="rem-1",
            conversation_id="dm-1",
            sender_id="scheduler",
            text="九点半开会",
            timestamp=200.0,
            kind=InteractionKind.REMINDER,
            urgent=False,
        )
        normal = policy.decide(reminder, in_quiet_hours=False)
        self.assertTrue(normal.should_reply)
        self.assertEqual(normal.category, "reminder")
        self.assertFalse(normal.is_proactive_group)

        deferred = policy.decide(reminder, in_quiet_hours=True)
        self.assertFalse(deferred.should_reply)
        self.assertTrue(deferred.deferred)
        self.assertEqual(deferred.category, "deferred_reminder")
        self.assertFalse(deferred.is_proactive_group)

        urgent_rem = IncomingEvent(
            message_id="rem-2",
            conversation_id="dm-1",
            sender_id="scheduler",
            text="服务熔断告警",
            timestamp=201.0,
            kind=InteractionKind.REMINDER,
            urgent=True,
        )
        self.assertTrue(policy.decide(urgent_rem, in_quiet_hours=True).should_reply)

    def test_proactive_group_gating_and_message_batching(self):
        policy = ReplyTimingPolicy(
            base_proactive_prob=0.5,
            min_proactive_interval_seconds=60.0,
            max_consecutive_proactive=2,
            rng=lambda: 0.1,
        )
        ambient = IncomingEvent(
            message_id="g1",
            conversation_id="grp-1",
            sender_id="teammate",
            text="今天天气不错",
            timestamp=100.0,
            kind=InteractionKind.GROUP_PROACTIVE,
            topic_relevance=0.9,
        )
        self.assertTrue(policy.decide(ambient, now=200.0, last_proactive_reply_at=100.0).should_reply)
        self.assertFalse(policy.decide(ambient, now=120.0, last_proactive_reply_at=100.0).should_reply)
        self.assertFalse(policy.decide(ambient, now=200.0, consecutive_proactive_replies=2).should_reply)
        self.assertFalse(policy.decide(ambient, now=200.0, in_quiet_hours=True).should_reply)

        batcher = MessageBatcher(batch_window_seconds=2.5, max_wait_seconds=6.0, max_batch_size=4)
        e1 = IncomingEvent("m1", "dm-1", "owner", "第一句", 10.0, attachments=[{"id": "a1"}])
        e2 = IncomingEvent("m2", "dm-1", "owner", "帮我查一下日程", 11.0, attachments=[{"id": "a2"}])
        self.assertIsNone(batcher.add(e1))
        self.assertIsNone(batcher.add(e2))
        ready = batcher.flush_ready(14.0)
        self.assertEqual(len(ready), 1)
        batch = ready[0]
        self.assertEqual(batch.message_ids, ["m1", "m2"])
        self.assertEqual(batch.merged_text, "第一句\n帮我查一下日程")
        self.assertEqual(batch.attachments, [{"id": "a1"}, {"id": "a2"}])
        self.assertTrue(batch.has_explicit_task)
        self.assertTrue(policy.decide(batch, in_quiet_hours=True).should_reply)

        # Approval codes flush immediately without waiting for debounce window.
        code_ev = IncomingEvent("m3", "dm-1", "owner", "654321", 20.0)
        flushed = batcher.add(code_ev)
        self.assertIsNotNone(flushed)
        self.assertEqual(flushed.flush_reason, "approval_code_immediate")


class SEAM03ExpressionAndCompactionTests(unittest.TestCase):
    def test_expression_isolation_from_business_facts_and_source_filtering(self):
        port = InMemoryPersonaMemoryPort()
        learner = ExpressionLearner(port)

        bad_cues = [
            {"situation": "确认", "style": "好哒", "category": "business_fact", "source_id": "chat:1"},
            {"situation": "确认", "style": "好哒", "category": "user_fact", "source_id": "chat:1"},
            {"situation": "确认", "style": "好哒", "promote_to_business_fact": True, "source_id": "chat:1"},
            {"situation": "确认", "style": "好哒", "source_id": "bot_echo"},
            {"situation": "确认", "style": "好哒", "source_id": "tool_output"},
            {"situation": "确认", "style": "好哒", "source_id": "chat:1", "author_is_bot": True},
            {"situation": "发送", "style": "邮件已发出去啦", "source_id": "chat:1"},
            {"situation": "授权", "style": "sk-1234567890abcdef", "source_id": "chat:1"},
        ]
        for cue in bad_cues:
            res = learner.observe("work:default", cue)
            self.assertFalse(res["recorded"], cue)

        good = learner.observe(
            "work:default",
            {
                "cue_id": "late-gentle",
                "situation_cue": "晚上加班准备继续干活",
                "style_pattern": "先轻声接一句，再把明天安排确认完交给对方选。",
                "tone_tags": ["night", "late_night"],
                "source_scope": "chat:dm",
                "class": EXPRESSION_CATEGORY,
                "timestamp": "2026-11-25T23:10:00+08:00",
                "weight": 2.0,
            },
        )
        self.assertTrue(good["recorded"], good)
        found = port.query_expressions("work:default", ["night"])
        self.assertEqual([c.cue_id for c in found], ["late-gentle"])
        self.assertEqual(found[0].category, EXPRESSION_CATEGORY)

    def test_two_stage_selection_cooldown_and_tombstone_exclusion(self):
        port = InMemoryPersonaMemoryPort()
        learner = ExpressionLearner(port)
        learner.observe("work:default", {
            "cue_id": "c-night-1",
            "situation": "熬夜工作时提醒时间",
            "style": "时间不早了哟，先看看明天安排再决定吧。",
            "context_tags": ["late_night"],
            "source_id": "chat:dm",
            "weight": 2.5,
        })
        learner.observe("work:default", {
            "cue_id": "c-night-2",
            "situation": "熬夜敲代码想赶工",
            "style": "想继续就陪着你呀，把步骤拆开一步步来。",
            "context_tags": ["late_night"],
            "source_id": "chat:dm",
            "weight": 2.0,
        })
        learner.observe("work:default", {
            "cue_id": "c-work",
            "situation": "查日程",
            "style": "我看看本子。",
            "context_tags": ["work_update"],
            "source_id": "chat:dm",
            "weight": 1.0,
        })

        selector = ExpressionSelector(port, cooldown_turns=2)
        res1 = selector.select("work:default", "熬夜工作想赶完这个功能", ["late_night"], turn_number=1, max_selected=1)
        self.assertEqual(len(res1.selected), 1)
        chosen_id = res1.selected[0].cue_id

        # On turn 2, the recently used cue receives a cooldown penalty.
        res2 = selector.select(
            "work:default",
            "熬夜工作想赶完这个功能",
            ["late_night"],
            turn_number=2,
            max_selected=1,
            recent_turns={chosen_id: 1},
        )
        self.assertEqual(len(res2.selected), 1)
        self.assertNotEqual(res2.selected[0].cue_id, chosen_id)

        # Secondary selector cannot inject unapproved IDs and fails open on error.
        failing_selector = ExpressionSelector(port, secondary_selector=lambda _t, _c: 1 / 0)
        res_fail_open = failing_selector.select("work:default", "熬夜", ["late_night"], max_selected=1)
        self.assertEqual(len(res_fail_open.selected), 1)
        self.assertFalse(res_fail_open.secondary_used)

        # Withdrawn cue never returns or resurrects.
        port.withdraw("work:default", "c-night-1")
        after_withdraw = port.query_expressions("work:default", ["late_night"])
        self.assertNotIn("c-night-1", [c.cue_id for c in after_withdraw])
        re_record = learner.observe("work:default", {
            "cue_id": "c-night-1",
            "situation": "熬夜工作时提醒时间",
            "style": "时间不早了哟。",
            "context_tags": ["late_night"],
            "source_id": "chat:dm",
        })
        self.assertFalse(re_record["recorded"])
        self.assertEqual(re_record["reason"], "withdrawn")

    def test_adapter_supports_seam03_facade_and_core_snapshot_compaction(self):
        # 1. Native W04 SEAM-03 facade signature: query_expressions(scope, *, situation=None, limit=8)
        class FakeW04Facade:
            def query_expressions(self, scope, *, situation=None, limit=8):
                return [
                    {
                        "cue_id": "w04-1",
                        "situation_cue": "排查报错",
                        "style_pattern": "先稳住，找出根因再汇报。",
                        "tone_tags": ["maintenance"],
                        "source_scope": "chat:maint",
                        "class": "persona_expression",
                        "withdrawn": False,
                    },
                    {
                        "cue_id": "w04-bad-fact",
                        "situation_cue": "汇报",
                        "style_pattern": "服务器已修好",
                        "class": "business_fact",
                    },
                    {
                        "cue_id": "w04-withdrawn",
                        "situation_cue": "旧习惯",
                        "style_pattern": "删掉的",
                        "class": "persona_expression",
                        "withdrawn": True,
                    },
                ]

            def record_expression_observation(self, scope, entry):
                return {"recorded": True, "cue_id": entry["cue_id"], "category": entry["category"]}

            def get_compaction_anchors(self, session_scope):
                return {
                    "persona_anchor": "稳重细心的秘秘",
                    "active_task_anchor": [
                        {"subject_key": "task:1", "text": "核对周报附件"},
                        {"subject_key": "task:old", "text": "已撤回的旧任务"},
                    ],
                    "verbatim_anchors": [
                        {"subject_key": "verbatim:1", "text": "用户原话：只保留两周缓存", "source_ref": "msg:99"},
                    ],
                    "withdrawn_keys": ["task:old"],
                }

        adapted = MimiMemoryPortAdapter(FakeW04Facade())
        exprs = adapted.query_expressions("work:maint", ["maintenance"], limit=5)
        self.assertEqual([e.cue_id for e in exprs], ["w04-1"])
        anchors = adapted.get_compaction_anchors("work:maint")
        self.assertEqual(anchors["persona_anchor"], "稳重细心的秘秘")
        self.assertEqual([t["subject_key"] for t in anchors["active_task_commitments"]], ["task:1"])
        self.assertEqual([v["subject_key"] for v in anchors["verbatim_anchors"]], ["verbatim:1"])

        # 2. CoreContextPort snapshot fallback + PersonaSession compaction continuity
        class FakeCorePort:
            def __init__(self):
                self.facts = [
                    {
                        "subject_key": "persona_expression:c1",
                        "domain": "persona_expression",
                        "lifecycle": "active",
                        "summary": json.dumps({
                            "cue_id": "c1",
                            "situation": "排查网络",
                            "style": "先看上游再报节点",
                            "context_tags": ["maintenance"],
                            "source_id": "chat:maint",
                            "category": "persona_expression",
                        }),
                    },
                    {
                        "subject_key": "business:secret",
                        "domain": "business_fact",
                        "lifecycle": "active",
                        "summary": json.dumps({
                            "cue_id": "leak",
                            "situation": "any",
                            "style": "should never leak into expressions",
                            "category": "persona_expression",
                        }),
                    },
                    {
                        "subject_key": "task:active",
                        "domain": "task",
                        "lifecycle": "active",
                        "summary": "跟进 Caddy 重启审批",
                        "source_ref": "core:task:1",
                    },
                    {
                        "subject_key": "task:withdrawn",
                        "domain": "task",
                        "lifecycle": "active",
                        "summary": "已撤销任务绝不复活",
                    },
                ]
                self.tombstones = [{"subject_key": "task:withdrawn"}]

            def get_memory_snapshot(self):
                return {"facts": self.facts, "tombstones": self.tombstones}

            def upsert_context(self, **kwargs):
                return {"applied": True, "subject_key": kwargs["subject_key"]}

        core_adapted = MimiMemoryPortAdapter(FakeCorePort())
        self.assertEqual([c.cue_id for c in core_adapted.query_expressions("work:default", ["maintenance"])], ["c1"])
        rec_res = core_adapted.record_expression_observation("work:default", {
            "situation": "收尾",
            "style": "晚安哦",
            "source_id": "chat:dm",
            "category": "persona_expression",
        })
        self.assertTrue(rec_res["recorded"])

        with tempfile.TemporaryDirectory() as tmp:
            bundle = _load_real_default_bundle(Path(tmp))
            sess = PersonaSession(bundle, None, "s-compact", clock=lambda: DAY, memory_port=FakeCorePort())
            compacted_msgs = [
                {"role": "system", "content": "SOUL"},
                {"role": "user", "content": "[CONTEXT COMPACTION] 之前在排查网络。"},
                {"role": "user", "content": "现在节点排查得怎么样了？"},
            ]
            out = sess.select(compacted_msgs, compacted_msgs[-1], 128000)
            self.assertIsNotNone(out)
            dump = json.dumps(out.messages, ensure_ascii=False)
            self.assertIn("跟进 Caddy 重启审批", dump)
            self.assertIn("先看上游再报节点", dump)
            self.assertNotIn("should never leak", dump)
            self.assertNotIn("已撤销任务绝不复活", dump)
            self.assertTrue(out.report["compaction_anchors_used"])
            self.assertEqual(out.report["expression_cues"], ["c1"])
            sess.complete(succeeded=True, turn_id="t1")
            self.assertEqual(sess.state.expression_last_used.get("c1"), 1)


class PersonaSubtractionAndCardPreservationTests(unittest.TestCase):
    def test_compiler_subtracts_duplicates_dangling_headers_and_repeated_headers(self):
        msgs = [
            {"role": "system", "content": "静态人设\n\n保持诚实，不知道就说不知道。"},
            {"role": "user", "content": "在吗"},
        ]
        cands = [
            Candidate("dup-sys", "entry", "after_char", "保持诚实，不知道就说不知道。", 100, 1, "constant", optional=False),
            Candidate("style-00", "entry", "after_char", "## 你怎么说话", 100, 2, "constant", optional=False),
            Candidate("anchor-1", "entry", "core_anchor", "稳重细心。", 90, 3, "constant", optional=False),
            Candidate("anchor-dup", "entry", "core_anchor", "稳重  细心。", 80, 4, "constant", optional=False),
            Candidate("facet-1", "entry", "scene_facet", "现在是白天。", 50, 5, "keyword", optional=True),
        ]
        lines = [StateLine("时间：上午", required=True), StateLine("时间：上午", required=False)]
        compiled = compile_request(msgs, cands, lines, TokenLimits(max_dynamic_tokens=1500))
        self.assertIsNotNone(compiled)
        self.assertEqual(compiled.report["subtracted"], ["dup-sys", "anchor-dup", "style-00"])
        self.assertTrue(compiled.report["header_deduped"])
        self.assertEqual(compiled.report["state_lines"], 1)
        joined = "\n".join(str(m.get("content")) for m in compiled.messages)
        # RUNTIME_HEADER emitted once across multiple runtime blocks.
        self.assertEqual(joined.count(RUNTIME_HEADER), 1)
        self.assertGreaterEqual(joined.count(f"<{RUNTIME_TAG}"), 3)
        self.assertNotIn("## 你怎么说话", joined)

    def test_card_json_preserves_live_persona_lorebook_and_dynamic_state_policy(self):
        card_obj, profiles, _ = persona_build.load_source(PERSONA_DIR)
        self.assertEqual(persona_build.validate(card_obj, profiles), [])
        data = card_obj["data"]
        self.assertEqual(data["name"], "秘秘 (Mimi)")
        self.assertIn("## 你们的关系", data["description"])
        self.assertIn("## 团队与三人协同（核心创业团队）", data["description"])
        self.assertIn("大姐姐一样的气质", data["personality"])
        self.assertIn("没做成就不说做成", data["system_prompt"])
        ah = data["extensions"]["assisthub"]
        self.assertEqual(ah["runtime_state_policy"], {
            "automatic_relationship_growth": False,
            "automatic_energy_decay": False,
            "sidecar_is_business_authority": False,
        })
        self.assertEqual(ah["psychology"]["status"], "unspecified")
        entry_ids = {e["id"] for e in data["character_book"]["entries"]}
        for required_id in ("style-00", "style-09", "ctx-time", "mode-maint-suit", "frugal-mode"):
            self.assertIn(required_id, entry_ids)

    def test_engine_propagates_memory_port_and_compaction_flag(self):
        class _CompressorStub:
            def __init__(self, **_kwargs):
                pass

            def on_session_start(self, session_id, **kwargs):
                self.session_id = session_id

            def on_session_reset(self):
                self.session_id = None

        agent_mod = types.ModuleType("agent")
        agent_mod.__path__ = []
        comp_mod = types.ModuleType("agent.context_compressor")
        comp_mod.ContextCompressor = _CompressorStub
        name = "mimi_tavern._w03_test_engine"
        spec = importlib.util.spec_from_file_location(name, PLUGINS_DIR / "mimi_tavern" / "engine.py")
        mod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"agent": agent_mod, "agent.context_compressor": comp_mod, name: mod}):
            spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            persona_build.build(PERSONA_DIR, ["default"], root / "art")
            home = root / "home"
            (home / "persona").mkdir(parents=True)
            (home / "persona" / "bundle.json").write_bytes((root / "art" / "default" / "bundle.json").read_bytes())

            port = InMemoryPersonaMemoryPort()
            port.record_expression_observation("work:default", {
                "cue_id": "eng-cue",
                "situation": "打招呼",
                "style": "在的呀，刚理完手头的活～",
                "context_tags": ["greeting"],
                "source_id": "chat:dm",
            })
            port.set_compaction_anchors(
                "work:default",
                active_task_commitments=[{"subject_key": "t:1", "text": "继续整理 W03 测试"}],
            )

            with patch.object(mod, "_hermes_home", return_value=None), \
                 patch.object(mod, "compressor_kwargs", return_value={}):
                engine = mod.MimiContextEngine()
                engine.on_session_start("s1", hermes_home=str(home), memory_port=port, boundary_reason="compression")
                req = [{"role": "system", "content": "SOUL"}, {"role": "user", "content": "在吗"}]
                compiled_msgs = engine.select_context(req, incoming_message=req[-1], budget_tokens=128000)
                self.assertIsNotNone(compiled_msgs)
                blob = json.dumps(compiled_msgs, ensure_ascii=False)
                self.assertIn("继续整理 W03 测试", blob)
                self.assertIn("在的呀，刚理完手头的活～", blob)
                self.assertEqual(engine.last_report["expression_cues"], ["eng-cue"])


if __name__ == "__main__":
    unittest.main()
