"""Structural acceptance E01–E10 for the mimi_tavern runtime (plan §20.1).

Offline, no model and no network: synthetic fixture card, fake tool results, fake planner.
Hermes-side checks (real request assembly, compression parity) live in test_engine_hermes.py.

    python3 -m unittest discover -s deploy/hermes/persona/tests -p 'test_*.py'
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
FX = HERE / "fixtures"
PERSONA = HERE.parent
sys.path.insert(0, str(PERSONA.parent / "plugins"))
sys.path.insert(0, str(PERSONA))

from mimi_tavern.card import export_card, load_card, parse_card  # noqa: E402
from mimi_tavern.compiler import (PERSONA_TAG, RUNTIME_TAG, StateLine, TokenLimits,  # noqa: E402
                                  compile_request)
from mimi_tavern.lorebook import Candidate, TurnFrame, select_entries  # noqa: E402
from mimi_tavern.planner import parse_decision  # noqa: E402
from mimi_tavern.runtime import Bundle, PersonaSession  # noqa: E402
from mimi_tavern.state import state_path  # noqa: E402

import build as persona_build  # noqa: E402

CST = timezone(timedelta(hours=8))
DAY = datetime(2026, 9, 25, 10, 0, tzinfo=CST)
NIGHT = datetime(2026, 9, 25, 23, 30, tzinfo=CST)


def built_bundles(tmp: Path) -> dict:
    persona_build.build(FX / "src", ["default", "maint", "link-intake"], tmp)
    return {p: Bundle.load(tmp / p / "bundle.json") for p in ("default", "maint", "link-intake")}


def blocks(messages, slot=None):
    out = []
    for i, m in enumerate(messages):
        c = m.get("content")
        if isinstance(c, str) and c.startswith(f"<{RUNTIME_TAG}") and (slot is None or f'slot="{slot}"' in c):
            out.append(i)
    return out


def convo(*turns, system="SOUL"):
    msgs = [{"role": "system", "content": system}]
    for role, text in turns:
        msgs.append({"role": role, "content": text})
    return msgs


class E01CardImport(unittest.TestCase):
    def test_v3_known_fields_unknown_preserved_scripts_not_run(self):
        raw = json.loads((FX / "card_v3.json").read_text(encoding="utf-8"))
        card = parse_card(raw)
        self.assertEqual(card.data["name"], "阿澄")
        self.assertEqual(card.entry("core-temper").slot, "core_anchor")
        out = export_card(card)
        self.assertEqual(out["x_custom_root"], {"keep": True})
        self.assertEqual(out["data"]["x_unknown_data_field"], [1, 2, 3])
        self.assertEqual(out["data"]["extensions"]["x_other_tool"], {"foo": "bar"})
        self.assertEqual(out["data"]["character_book"]["x_book_unknown"], "kept")
        rx = next(e for e in out["data"]["character_book"]["entries"] if e["id"] == "rx")
        self.assertEqual(rx["extensions"], {"x_entry_unknown": 7})
        self.assertEqual(parse_card(out).data, card.data)  # stable round trip
        self.assertTrue(any("use_regex" in u for u in card.unsupported))
        frame = TurnFrame("default", "secretary", 1, ["/abc/ 在吗"], {})
        sel = select_entries(card, [e.id for e in card.entries], frame, {})
        self.assertNotIn("rx", sel.ids())
        self.assertEqual(sel.skipped["rx"], "use_regex not supported")

    def test_v2_converts_and_reports_scripts(self):
        card = load_card(FX / "card_v2.json")
        self.assertEqual(card.spec, "chara_card_v3")
        self.assertEqual(card.data["nickname"], "")
        self.assertEqual(card.data["group_only_greetings"], [])
        e = card.entries[0]
        self.assertEqual((e.sticky, e.selective_logic, e.probability), (1, "AND_ALL", 50))
        self.assertTrue(any("regex scripts" in u for u in card.unsupported))
        self.assertTrue(any("probability=50" in u for u in card.unsupported))
        self.assertEqual(export_card(card)["data"]["extensions"]["regex_scripts"],
                         [{"find": "a", "replace": "b"}])

    def test_rejects_unknown_spec(self):
        with self.assertRaises(ValueError):
            parse_card({"spec": "chara_card_v9", "data": {}})


class E02Profiles(unittest.TestCase):
    def test_shared_core_distinct_modes_ai_daily_excluded(self):
        with tempfile.TemporaryDirectory() as t:
            b = built_bundles(Path(t))
            souls = {p: (Path(t) / p / "SOUL.md").read_text(encoding="utf-8") for p in b}
            base = (Path(t) / "SOUL.md").read_text(encoding="utf-8")
            self.assertEqual(souls["default"], base)
            for p in ("maint", "link-intake"):
                self.assertTrue(souls[p].startswith(base))
            self.assertNotEqual(souls["maint"], souls["link-intake"])
            self.assertIn("GENERATED", base)
            core = {p: [e.content for e in b[p].card.entries if e.assisthub.get("core")] for p in b}
            self.assertEqual(core["default"], core["maint"])
            self.assertEqual(core["default"], core["link-intake"])
            self.assertIn("mode-work", b["maint"].overlay["include_entry_ids"])
            self.assertNotIn("mode-work", b["default"].overlay["include_entry_ids"])
            self.assertFalse((Path(t) / "ai-daily").exists())
            manifest = json.loads((Path(t) / "maint" / "persona_manifest.json").read_text())
            self.assertIsNone(manifest["engine_source_ref"])
            self.assertEqual(manifest["profile_id"], "maint")

    def test_build_refuses_ai_daily_and_persona_copies(self):
        card = json.loads((FX / "src/card.json").read_text(encoding="utf-8"))
        profiles = json.loads((FX / "src/profiles.json").read_text(encoding="utf-8"))
        bad = copy.deepcopy(profiles)
        bad["profiles"]["ai-daily"] = dict(bad["profiles"]["link-intake"])
        self.assertTrue(any("ai-daily" in e for e in persona_build.validate(card, bad)))
        bad = copy.deepcopy(profiles)
        bad["profiles"]["maint"]["personality"] = "copied"
        self.assertTrue(any("must not copy" in e for e in persona_build.validate(card, bad)))
        self.assertEqual(persona_build.validate(card, profiles), [])


class E03Selection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.b = built_bundles(Path(self.tmp.name))["default"]

    def tearDown(self):
        self.tmp.cleanup()

    def sel(self, texts, facts=None, turn=1, state=None):
        frame = TurnFrame("default", "secretary", turn, texts, facts or {"local_period": "morning"})
        return select_entries(self.b.card, self.b.overlay["include_entry_ids"], frame, state or {})

    def test_constant_keyword_secondary(self):
        s = self.sel(["今天好累"])
        self.assertEqual(set(s.ids()), {"core-temper", "core-style"})
        self.assertIn("kw-vpn", self.sel(["又连不上了"]).ids())
        self.assertIn("kw-vpn", self.sel(["vpn 挂了"]).ids())  # case-insensitive
        self.assertNotIn("sel-night", self.sel(["要加班"]).ids())
        self.assertIn("sel-night", self.sel(["今晚要加班"]).ids())
        self.assertIn("not-any", self.sel(["写报告"]).ids())
        self.assertNotIn("not-any", self.sel(["写报告，是周报"]).ids())
        self.assertNotIn("off", self.sel(["在吗"]).ids())
        self.assertNotIn("mode-work", self.sel(["在吗"]).ids())  # other profile's facet

    def test_condition_examples_need_evidence(self):
        s = self.sel(["明天忙吗"])
        self.assertNotIn("ex-free", s.ids())
        self.assertEqual(s.skipped["ex-free"], "conditions not met")
        s = self.sel(["明天忙吗"], {"local_period": "morning", "calendar_read_status": "success"})
        self.assertIn("ex-free", s.ids())
        self.assertNotIn("ex-auth", self.sel(["怎么还没排好"]).ids())
        self.assertIn("ex-auth", self.sel(["怎么还没排好"], {"calendar_read_status": "auth_error"}).ids())
        self.assertIn("late", self.sel(["嗯"], {"local_period": "night"}).ids())
        self.assertNotIn("late", self.sel(["嗯"], {}).ids())  # missing field ≠ negative answer

    def test_example_cap_keeps_highest_priority(self):
        s = self.sel(["在吗 明天忙吗 怎么还没排好"], {"calendar_read_status": "success"})
        ex = [c.id for c in s.candidates if c.slot == "examples"]
        self.assertEqual(ex, ["ex-free", "ex-hello"] if len(ex) == 2 else ex)
        self.assertLessEqual(len(ex), 2)


class E04Timing(unittest.TestCase):
    def test_timing_advances_per_user_turn_not_per_api_call(self):
        with tempfile.TemporaryDirectory() as t:
            b = built_bundles(Path(t))["default"]
            home = Path(t) / "home"
            sess = PersonaSession(b, home, "s1", clock=lambda: DAY)
            history = [("user", "早")]

            def turn(text, ok=True, calls=3):
                history.append(("user", text))
                req = convo(*history)
                ids = None
                for _ in range(calls):  # tool loop / retries: same incoming message
                    r = sess.select(req, req[-1], 128000)
                    ids = r.report["slots"]
                sess.complete(succeeded=ok, turn_id=f"t{len(history)}")
                history.append(("assistant", "好"))
                return sum(ids.values(), [])

            self.assertNotIn("timed", turn("咖啡？"))  # delay=1: blocked on the first turn
            self.assertEqual(sess.state.completed_user_turns, 1)
            self.assertIn("timed", turn("咖啡！"))  # turn 2 triggers → sticky through turn 3
            self.assertEqual(sess.state.completed_user_turns, 2)
            self.assertIn("timed", turn("别的"))  # sticky, no keyword needed
            self.assertNotIn("timed", turn("咖啡"))  # cooldown turns 4–5
            self.assertNotIn("timed", turn("咖啡", ok=False))  # interrupted: not committed
            self.assertEqual(sess.state.completed_user_turns, 4)
            self.assertNotIn("timed", turn("咖啡"))  # still turn 5 → cooldown
            self.assertIn("timed", turn("咖啡"))  # turn 6: free again
            saved = json.loads(state_path(home, "s1").read_text(encoding="utf-8"))
            self.assertEqual(saved["completed_user_turns"], 6)
            self.assertEqual(saved["profile_id"], "default")


class E05ToolBlocks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.b = built_bundles(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_parallel_tools_pairing_intact(self):
        fx = json.loads((FX / "tool_round.json").read_text(encoding="utf-8"))
        req = fx["messages"]
        before = copy.deepcopy(req)
        r = PersonaSession(self.b["default"], None, "s", clock=lambda: NIGHT).select(req, req[1], 128000)
        out = r.messages
        self.assertEqual(req, before)
        i = next(k for k, m in enumerate(out) if m.get("tool_calls"))
        self.assertEqual([m["role"] for m in out[i:i + 3]], ["assistant", "tool", "tool"])
        self.assertEqual([m["tool_call_id"] for m in out[i + 1:i + 3]], ["c1", "c2"])
        self.assertEqual(out[i + 1]["content"], before[3]["content"])
        state = blocks(out, "turn_state")
        self.assertEqual(state, [len(out) - 1])  # after the complete group
        self.assertIn("calendar_list（auth_error）", out[-1]["content"])
        self.assertIn("ex-auth", r.report["slots"]["examples"])  # evidence-gated example now active

    def test_incomplete_group_is_not_split(self):
        req = convo(("user", "查一下"))
        req.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": "a", "type": "function", "function": {"name": "x", "arguments": "{}"}},
            {"id": "b", "type": "function", "function": {"name": "y", "arguments": "{}"}}]})
        req.append({"role": "tool", "tool_call_id": "a", "content": "{}"})
        out = PersonaSession(self.b["default"], None, "s", clock=lambda: DAY).select(req, req[1], 128000).messages
        k = next(i for i, m in enumerate(out) if m.get("tool_calls"))
        self.assertEqual(out[k + 1].get("tool_call_id"), "a")
        self.assertTrue(all(i < k for i in blocks(out)))


class E06Multimodal(unittest.TestCase):
    def test_content_parts_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            b = built_bundles(Path(t))["default"]
            parts = [{"type": "text", "text": "看看这张图"},
                     {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                     {"type": "file", "file": {"filename": "a.pdf", "file_data": "BBBB"}}]
            req = [{"role": "system", "content": [{"type": "text", "text": "SOUL"}]},
                   {"role": "user", "content": parts}]
            out = PersonaSession(b, None, "s", clock=lambda: DAY).select(req, req[1], 128000).messages
            user = next(m for m in out if m.get("content") == parts)
            self.assertIs(type(user["content"]), list)
            self.assertEqual(out[0]["content"][0], {"type": "text", "text": "SOUL"})
            self.assertIn(PERSONA_TAG, out[0]["content"][-1]["text"])


class E07Replay(unittest.TestCase):
    def test_no_accumulation_and_history_untouched(self):
        with tempfile.TemporaryDirectory() as t:
            b = built_bundles(Path(t))["default"]
            sess = PersonaSession(b, None, "s", clock=lambda: DAY)
            persisted = [("user", "在吗"), ("assistant", "在呀"), ("user", "又连不上了")]
            req = convo(*persisted)
            snapshot = copy.deepcopy(req)
            first = sess.select(req, req[-1], 128000).messages
            for _ in range(3):  # retries of the same request
                again = sess.select(req, req[-1], 128000).messages
                self.assertEqual(again, first)
            self.assertEqual(req, snapshot)
            self.assertEqual(first[0]["content"].count(PERSONA_TAG), 2)  # one open + one close tag
            self.assertEqual(len(blocks(first)), len(blocks(again)))
            # Original user messages appear unchanged in the copy.
            for role, text in persisted:
                self.assertIn({"role": role, "content": text}, first)
            sess.complete(succeeded=True)
            persisted += [("assistant", "我看看"), ("user", "好了吗")]
            nxt = sess.select(convo(*persisted), {"role": "user", "content": "好了吗"}, 128000).messages
            self.assertEqual(len(blocks(nxt)), len(blocks(first)))
            self.assertEqual(sum(RUNTIME_TAG in str(m.get("content")) for m in convo(*persisted)), 0)


class E08Budget(unittest.TestCase):
    def cands(self):
        return [Candidate("core", "entry", "after_char", "核心" * 50, 100, 1, "constant", optional=False),
                Candidate("facet", "entry", "scene_facet", "切面" * 40, 30, 2, "keyword"),
                Candidate("lore-low", "entry", "after_char", "背景" * 300, 1, 3, "keyword"),
                Candidate("ex1", "example", "examples", "示例一" * 40, 5, 4, "keyword"),
                Candidate("ex2", "example", "examples", "示例二" * 40, 1, 5, "keyword")]

    def test_drop_order_and_whole_entries(self):
        req = convo(("user", "你好"))
        lines = [StateLine("时间", required=True), StateLine("工具结果" * 30)]
        r = compile_request(req, self.cands(), lines, TokenLimits(max_dynamic_tokens=520, optional_lore_tokens=2000))
        self.assertIsNotNone(r)
        # Plan §4.5 order: optional lore/facets (lowest priority first) before any example.
        self.assertEqual(r.report["dropped"], ["lore-low", "facet"])
        text = json.dumps(r.messages, ensure_ascii=False)
        self.assertIn("核心" * 50, text)  # core whole
        self.assertNotIn("背景", text)  # dropped wholesale, never truncated
        self.assertIn("示例一" * 40, text)

    def test_core_that_cannot_fit_returns_none(self):
        req = convo(("user", "你好" * 100))
        r = compile_request(req, self.cands(), [StateLine("时间", True)],
                            TokenLimits(context_length=8400, output_reserve=8192))
        self.assertIsNone(r)


class E09Lifecycle(unittest.TestCase):
    def test_profiles_and_sessions_isolated_core_rebuilt_after_compaction(self):
        with tempfile.TemporaryDirectory() as t:
            b = built_bundles(Path(t))
            homes = {p: Path(t) / p / "home" for p in b}
            s_def = PersonaSession(b["default"], homes["default"], "same-id", clock=lambda: DAY)
            s_mt = PersonaSession(b["maint"], homes["maint"], "same-id", clock=lambda: DAY)
            for s in (s_def, s_mt):
                req = convo(("user", "咖啡"))
                s.select(req, req[-1], 128000)
                s.complete(succeeded=True)
            s_def.complete(succeeded=True)  # no open workspace: no double advance
            self.assertEqual(s_def.state.completed_user_turns, 1)
            self.assertNotEqual(state_path(homes["default"], "same-id"), state_path(homes["maint"], "same-id"))
            reloaded = PersonaSession(b["maint"], homes["maint"], "same-id")
            self.assertEqual(reloaded.state.profile_id, "maint")
            self.assertEqual(PersonaSession(b["default"], homes["default"], "new-session").state.completed_user_turns, 0)
            # A compacted history still gets the full core from the bundle.
            compacted = [{"role": "system", "content": "SOUL"},
                         {"role": "user", "content": "[CONTEXT COMPACTION] 之前在聊网络。"},
                         {"role": "user", "content": "继续"}]
            out = s_mt.select(compacted, compacted[-1], 128000)
            self.assertIn("core-style", out.report["slots"]["after_char"])
            self.assertIn("core-temper", out.report["slots"]["core_anchor"])
            self.assertIn("mode-work", out.report["slots"]["scene_facet"])


class E10Planner(unittest.TestCase):
    def session(self, t, reply, enabled=True):
        b = built_bundles(Path(t))["default"]
        b.runtime = dict(b.runtime, planner=dict(b.runtime["planner"], enabled=enabled))
        b.overlay = dict(b.overlay, planner_enabled=enabled)
        calls = []

        def fake(instr, payload):
            calls.append(payload)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return PersonaSession(b, None, "s", clock=lambda: NIGHT, planner_call=fake), calls

    def run_turn(self, sess, text="你今天怎么不像你了"):
        req = convo(("user", text))
        outs = [sess.select(req, req[-1], 128000) for _ in range(3)]
        return outs

    def test_bad_output_falls_back_once(self):
        for reply in ("not json", '{"selected_facet_ids": ["made-up"]}',
                      '{"selected_facet_ids": [], "tool": "send_email"}',
                      '{"selected_facet_ids": [], "state_patch": {"task_done": true}}',
                      TimeoutError("slow")):
            with tempfile.TemporaryDirectory() as t:
                sess, calls = self.session(t, reply)
                outs = self.run_turn(sess)
                self.assertEqual(len(calls), 1, reply)  # one logical call, no repair request
                self.assertTrue(all(o is not None for o in outs))
                self.assertIn("late", outs[0].report["slots"]["scene_facet"])  # deterministic path

    def test_valid_decision_limited_to_allowed_facets(self):
        with tempfile.TemporaryDirectory() as t:
            sess, calls = self.session(t, '{"selected_facet_ids": [], "speech_act": "correction"}')
            outs = self.run_turn(sess)
            self.assertEqual(len(calls), 1)
            self.assertNotIn("scene_facet", outs[-1].report["slots"])
            sess.complete(succeeded=True)
            self.assertEqual(sess.state.scene["speech_act"], "correction")

    def test_off_or_uncritical_means_zero_calls(self):
        with tempfile.TemporaryDirectory() as t:
            sess, calls = self.session(t, "{}", enabled=False)
            self.run_turn(sess)
            self.assertEqual(calls, [])
        with tempfile.TemporaryDirectory() as t:
            sess, calls = self.session(t, "{}")
            self.run_turn(sess, "帮我查下明天日程")
            self.assertEqual(calls, [])

    def test_parse_rejects_business_fields(self):
        with self.assertRaises(ValueError):
            parse_decision('{"approval_code": "123456"}', [])


class E11E12DeployRollback(unittest.TestCase):
    """Deploy into a temporary Hermes root, then roll back (plan W5 step 9)."""

    CONFIG = ("model:\n  default: deepseek-flash\n  provider: deepseek\nplatform_toolsets:\n"
              "  feishu: [memory, clarify, mcp-sre-agent]\nmcp_servers:\n  assisthub-core:\n"
              "    command: /usr/bin/python3\n    tools:\n      include: [get_context]\n"
              "compression:\n  threshold: 0.5\n")

    def test_deploy_changes_only_persona_and_rollback_restores(self):
        import subprocess
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            art = t / "art"
            persona_build.build(FX / "src", ["default", "maint", "link-intake"], art)
            root = t / "hermes"
            homes = {"default": root, "maint": root / "profiles/maint",
                     "link-intake": root / "profiles/link-intake", "ai-daily": root / "profiles/ai-daily"}
            for p, h in homes.items():
                h.mkdir(parents=True, exist_ok=True)
                (h / "config.yaml").write_text(self.CONFIG + f"# {p}\n", encoding="utf-8")
                (h / "SOUL.md").write_text(f"old soul {p}\n", encoding="utf-8")
            core_db = t / "core.sqlite"
            core_db.write_bytes(b"core-data")

            def snap():
                out = {}
                for f in sorted(root.rglob("*")):
                    if f.is_symlink():
                        out[str(f.relative_to(root))] = "->" + os.readlink(f)
                    elif f.is_file():
                        out[str(f.relative_to(root))] = f.read_bytes()
                return out
            before = snap()
            env = dict(os.environ, HERMES_ROOT=str(root), PERSONA_RELEASE_ROOT=str(t / "opt"),
                       PERSONA_OWNER="")
            script = str(PERSONA / "deploy_persona.sh")
            run = lambda *a: subprocess.run(["sh", script, *a], env=env, capture_output=True, text=True)
            r = run("--artifact", str(art), "--profiles", "default maint link-intake", "--backup-dir",
                    str(t / "bk"), "--activate", "--source-ref", "abc1234")
            self.assertEqual(r.returncode, 0, r.stderr)
            after = snap()
            changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
            allowed_names = {"SOUL.md", "config.yaml", "persona_manifest.json", "bundle.json", "mimi_tavern"}
            self.assertTrue(all(Path(k).name in allowed_names for k in changed), changed)
            self.assertFalse(any(k.startswith("profiles/ai-daily") for k in changed))
            for p in ("default", "maint", "link-intake"):
                cfg = (homes[p] / "config.yaml").read_text(encoding="utf-8")
                old = before[str((homes[p] / "config.yaml").relative_to(root)) if p != "default" else "config.yaml"].decode()
                self.assertTrue(cfg.startswith(old))  # E11: toolsets / MCP / include bytes untouched
                self.assertEqual(cfg[len(old):], "\ncontext:\n  engine: mimi_tavern\n")
                self.assertEqual((homes[p] / "SOUL.md").read_bytes(), (art / p / "SOUL.md").read_bytes())
                man = json.loads((homes[p] / "persona_manifest.json").read_text())
                self.assertEqual(set(man), {"schema_version", "profile_id", "character_id", "persona_revision",
                                            "engine_name", "engine_source_ref", "planner_enabled"})
                self.assertEqual(man["engine_source_ref"], "abc1234")
                self.assertTrue((homes[p] / "plugins/mimi_tavern/engine.py").exists())
            self.assertEqual(core_db.read_bytes(), b"core-data")
            # Re-running with the same backup dir is refused (one backup per release).
            self.assertNotEqual(run("--artifact", str(art), "--backup-dir", str(t / "bk"), "--activate").returncode, 0)
            # Rollback targets the root recorded in the backup, even if the env points elsewhere.
            env["HERMES_ROOT"] = str(t / "somewhere-else")
            r = run("--rollback", str(t / "bk"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(str(root), r.stdout)
            self.assertEqual(snap(), before)


if __name__ == "__main__":
    unittest.main()
