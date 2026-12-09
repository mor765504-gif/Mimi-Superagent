"""Migration acceptance for the real 秘秘 card (plan W3, E02/E03/E11 on real content).

Offline: builds the committed card and checks it against the c2895b1 baseline files.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PERSONA = HERE.parent
REPO = PERSONA.parents[2]
sys.path.insert(0, str(PERSONA.parent / "plugins"))
sys.path.insert(0, str(PERSONA))

from mimi_tavern.runtime import Bundle, PersonaSession  # noqa: E402

import build as persona_build  # noqa: E402

BASE = "c2895b1304fe092f01bdf8238fac3c9d1e47285d"
CST = timezone(timedelta(hours=8))
PROFILES = ("default", "maint", "link-intake")


def git_show(path: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], check=True,
                          capture_output=True, text=True).stdout


class Migration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        persona_build.build(PERSONA, list(PROFILES), cls.out)
        cls.b = {p: Bundle.load(cls.out / p / "bundle.json") for p in PROFILES}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def session(self, profile, hour=10):
        at = datetime(2026, 9, 25, hour, 0, tzinfo=CST)
        return PersonaSession(self.b[profile], None, "t", clock=lambda: at)

    def compile(self, profile, text, tools=(), hour=10):
        msgs = [{"role": "system", "content": (self.out / profile / "SOUL.md").read_text()},
                {"role": "user", "content": text}]
        if tools:
            msgs.append({"role": "assistant", "content": "", "tool_calls": [
                {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": "{}"}}
                for i, (n, _) in enumerate(tools)]})
            msgs += [{"role": "tool", "tool_call_id": f"c{i}", "content": c} for i, (_, c) in enumerate(tools)]
        return self.session(profile, hour).select(msgs, msgs[1], 1_000_000)

    def ids(self, compiled):
        return sum(compiled.report["slots"].values(), [])

    def test_every_source_line_has_a_destination(self):
        ok, review = persona_build.check_migration(BASE, PERSONA / "provenance.json", PERSONA,
                                                   self.out / "review.md")
        self.assertTrue(ok, review)

    def test_generated_souls_match_repo_and_role_layout(self):
        soul = (REPO / "deploy/hermes/SOUL.md").read_text()
        self.assertEqual((self.out / "default" / "SOUL.md").read_text(), soul)
        self.assertEqual((self.out / "maint" / "SOUL.md").read_text(), soul + (REPO / "sre/persona/ROLE.md").read_text())
        self.assertEqual((self.out / "link-intake" / "SOUL.md").read_text(),
                         soul + (REPO / "deploy/hermes/link-intake/ROLE.md").read_text())

    def test_contracts_and_bottom_lines_stay_static(self):
        maint = (self.out / "maint" / "SOUL.md").read_text()
        link = (self.out / "link-intake" / "SOUL.md").read_text()
        for p in PROFILES:
            s = (self.out / p / "SOUL.md").read_text()
            self.assertIn("没做成就不说做成", s)
            self.assertIn("## 你们的关系", s)
        for needle in ("ops_request_action", "ops_confirm_action", "用户没发码就不执行", "你不做（L2/L3）",
                       "分清三种\"通\"", "sre/change-control"):
            self.assertIn(needle, maint)
        for needle in ("确认前绝不写入", "get_context", "`cards_delivered` 为 true 才说卡片已发出",
                       "你在这里不能直接登记事项"):
            self.assertIn(needle, link)

    def test_ai_daily_untouched(self):
        now = (REPO / "deploy/hermes/ai-daily/SOUL.md").read_text()
        self.assertEqual(now, git_show("deploy/hermes/ai-daily/SOUL.md"))
        profiles = json.loads((PERSONA / "profiles.json").read_text())
        self.assertEqual(sorted(profiles["profiles"]), sorted(PROFILES))

    def test_static_and_dynamic_never_duplicate(self):
        for p in PROFILES:
            soul = (self.out / p / "SOUL.md").read_text()
            card = self.b[p].card
            texts = [e.content for e in card.entries] + [card.data["personality"], card.data["scenario"]]
            for t in texts:
                self.assertNotIn(t.strip(), soul, (p, t[:30]))

    def test_all_examples_indexed(self):
        idx = self.b["default"].card.assisthub["example_index"]
        self.assertEqual([e["id"] for e in idx], [f"soul-v2-ex{i:02d}" for i in range(1, 9)])
        mes = self.b["default"].card.data["mes_example"]
        for rec in idx:
            self.assertTrue(mes[rec["start_char"]:rec["end_char"]].strip())
        maint = [e.id for e in self.b["maint"].card.entries if e.id.startswith("maint-v2-ex")]
        self.assertEqual(len(maint), 4)

    def test_window_modes(self):
        m = self.ids(self.compile("maint", "在吗"))
        d = self.ids(self.compile("default", "在吗"))
        l = self.ids(self.compile("link-intake", "在吗"))
        self.assertIn("mode-maint-suit", m)
        self.assertNotIn("mode-maint-suit", d + l)
        for ids in (m, d, l):
            self.assertIn("card.personality", ids)
            self.assertIn("style-03", ids)

    def test_evidence_gated_examples(self):
        # Claims of a sent code / delivered card / auth failure need this turn's receipt.
        self.assertNotIn("maint-v2-ex03", self.ids(self.compile("maint", "把 Caddy 重启一下")))
        ok = self.compile("maint", "把 Caddy 重启一下",
                          [("mcp__sre_agent__ops_request_action", '{"ok": true, "request_id": "r1"}')])
        self.assertIn("maint-v2-ex03", self.ids(ok))
        failed = self.compile("maint", "把 Caddy 重启一下",
                              [("mcp__sre_agent__ops_request_action", '{"error": "unknown service"}')])
        self.assertNotIn("maint-v2-ex03", self.ids(failed))
        self.assertNotIn("link-v2-ex01", self.ids(self.compile("link-intake", "https://chatgpt.com/share/abc")))
        self.assertNotIn("link-v2-ex01", self.ids(self.compile(
            "link-intake", "https://chatgpt.com/share/abc",
            [("mcp__share_intake__share_intake_create", '{"cards_delivered": false}')])))
        self.assertIn("link-v2-ex01", self.ids(self.compile(
            "link-intake", "https://chatgpt.com/share/abc",
            [("mcp__share_intake__share_intake_create", '{"cards_delivered": true}')])))
        self.assertNotIn("soul-v2-ex07", self.ids(self.compile("default", "怎么还没安排好？")))
        self.assertIn("soul-v2-ex07", self.ids(self.compile(
            "default", "怎么还没安排好？",
            [("mcp__google_workspace__calendar_create", '{"error": "invalid_grant: token expired"}')])))
        # The night example needs a memory fact no interface provides yet: never active.
        night = self.compile("default", "今晚把这个功能搞完再睡", [("mcp__google_workspace__calendar_list", "[]")],
                             hour=23)
        self.assertNotIn("soul-v2-ex04", self.ids(night))
        self.assertIn("ctx-time", self.ids(night))
        self.assertNotIn("ctx-time", self.ids(self.compile("default", "今晚把这个功能搞完再睡", hour=10)))

    def test_tool_call_wrapper_counts_inner_tools(self):
        msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "把 Caddy 重启一下"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "w", "type": "function", "function": {
                    "name": "tool_call", "arguments": json.dumps(
                        {"calls": [{"name": "mcp__sre_agent__ops_request_action", "arguments": {}}]})}}]},
                {"role": "tool", "tool_call_id": "w", "content": '{"ok": true}'}]
        r = self.session("maint").select(msgs, msgs[1], 1_000_000)
        self.assertEqual(r.report["facts"].get("approval_request_status"), "success")

    def test_dynamic_budget_fits_with_room(self):
        r = self.compile("maint", "维秘～ 火箭又连不上了 重启", [("mcp__sre_agent__ops_request_action", '{"ok": true}')],
                         hour=23)
        self.assertEqual(r.report["dropped"], [])
        self.assertLessEqual(r.report["dynamic_tokens"], 2200)


if __name__ == "__main__":
    unittest.main()
