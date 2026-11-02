import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from adapters.lark_status.brief import render_brief
from adapters.lark_status.cli import _card_markdown, run_brief


NOW = datetime.fromisoformat("2026-10-19T08:00:00+08:00")


def synthetic_card():
    title = "【测试】早安 · 10月19日 周一"
    return {
        "schema": "2.0",
        "config": {"summary": {"tag": "plain_text", "content": title}},
        "header": {"title": {"tag": "plain_text", "content": title}},
        "body": {"elements": [
            {"tag": "markdown", "content": "**📅 日程**\n10:00–11:00　讨论课\n"
             "<font color='grey'>截止 10-21 20:00 · 90 分钟</font><br/>"
             "<font color='orange'>昨天没做完 2 项：写报告、准备演示</font>"},
            {"tag": "column_set", "columns": [{"tag": "column", "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content":
                 "**📝 作业**\n<font color='red'>已过截止</font>　**报告**\n"
                 "[打开作业](https://example.invalid/a_(b)?x=1&y=2)"}},
                {"tag": "markdown", "content": "**🖥 系统**\n系统读不到（offline）"},
            ]}]},
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content":
             "数据来自 Core · 生成于 10-19 08:00"}]},
        ]},
    }


class WecomBriefRenderTests(unittest.TestCase):
    def test_real_card_shape_converts_lark_tags_and_separates_sections(self):
        card = synthetic_card()
        original = copy.deepcopy(card)
        text = _card_markdown(card)
        self.assertTrue(text.startswith("## 【测试】早安 · 10月19日 周一\n\n"))
        self.assertIn("### 📅 日程\n\n10:00–11:00　讨论课", text)
        self.assertIn("截止 10-21 20:00 · 90 分钟\n昨天没做完 2 项", text)
        self.assertIn("\n\n### 📝 作业\n\n已过截止　**报告**", text)
        self.assertIn("\n\n### 🖥 系统\n\n系统读不到（offline）", text)
        self.assertTrue(text.endswith("\n\n数据来自 Core · 生成于 10-19 08:00"))
        self.assertNotIn("<font", text)
        self.assertNotIn("</font>", text)
        self.assertNotIn("<br", text)
        self.assertIn("[打开作业](https://example.invalid/a_(b)?x=1&y=2)", text)
        self.assertEqual(text.count(card["header"]["title"]["content"]), 1)
        self.assertEqual(card, original)  # The same card still goes to Lark unchanged.

    def test_legacy_elements_and_body_elements_render_identically(self):
        card = synthetic_card()
        legacy = copy.deepcopy(card)
        legacy["elements"] = legacy.pop("body")["elements"]
        self.assertEqual(_card_markdown(legacy), _card_markdown(card))

    def test_every_real_brief_body_and_footer_is_retained(self):
        response = json.loads((Path(__file__).parents[1] / "fixtures/brief_sample.json").read_text())
        card = render_brief(response, NOW, test=True)
        text = _card_markdown(card)
        for node in card["body"]["elements"]:
            if node["tag"] != "markdown":
                continue
            # An independent, narrow oracle for the tags this fixture emits.
            expected = node["content"]
            for color in ("grey", "orange", "red"):
                expected = expected.replace("<font color='%s'>" % color, "")
            expected = expected.replace("</font>", "")
            lines = expected.split("\n")
            if lines[0].startswith("**") and lines[0].endswith("**"):
                lines[0] = "### " + lines[0][2:-2] + "\n"
            self.assertIn("\n".join(lines), text)
        self.assertLess(len(text), 4000)

    def test_json_and_config_are_not_body_text(self):
        self.assertEqual(_card_markdown({"schema": "2.0", "config": {
            "debug": {"tag": "plain_text", "content": "internal-config"}},
            "body": {"elements": [{"tag": "markdown", "content": "正文"}]}}), "正文")
        self.assertEqual(_card_markdown({"schema": "2.0", "content": '{"not":"body"}'}), "")

    def test_summary_is_only_a_fallback_title(self):
        card = synthetic_card()
        del card["header"]
        text = _card_markdown(card)
        self.assertTrue(text.startswith("## 【测试】早安 · 10月19日 周一\n\n"))
        self.assertEqual(text.count("【测试】早安"), 1)

    def test_angle_brackets_scripts_code_and_long_urls_are_not_stripped(self):
        url = "https://example.invalid/" + "x" * 1200 + "?q=<br>&expr=a<b&end=1"
        script = '<script>if (a < b) { label = "<font color=\'grey\'>"; }</script>'
        code = "```html\n<font color='grey'>sample</font><br>\n```"
        inline = "`<font color='red'>x</font><br/>`"
        content = "**📧 邮件**\n保留 <真实内容> 与 2 < 3 > 1\n" + script + "\n" + code + "\n" + inline
        content += "\n[长链接](%s)\n裸链接 %s" % (url, url)
        text = _card_markdown({"elements": [{"tag": "markdown", "content": content}]})
        for unchanged in ("保留 <真实内容> 与 2 < 3 > 1", script, code, inline,
                          "[长链接](%s)" % url, "裸链接 " + url):
            self.assertIn(unchanged, text)
        self.assertLess(len(text), 4000)

    def test_only_known_presentation_tags_are_converted(self):
        content = '<FONT COLOR="grey">灰</FONT><BR>甲<br />乙\n<font color=\'orange\'>警告</font>'
        content += "\n<widget>真实内容</widget>"
        text = _card_markdown({"elements": [{"tag": "markdown", "content": content}]})
        self.assertEqual(text, "灰\n甲\n乙\n警告\n<widget>真实内容</widget>")

    def test_break_after_markdown_link_is_not_mistaken_for_part_of_url(self):
        link = "[打开](https://example.invalid/a_(b)?q=<br>&x=1)"
        content = link + "<br>下一行"
        text = _card_markdown({"elements": [{"tag": "markdown", "content": content}]})
        self.assertEqual(text, link + "\n下一行")

    def test_unavailable_core_remains_explicit(self):
        text = _card_markdown(render_brief(None, NOW))
        self.assertIn("今天的摘要生成失败：Core 不可达", text)
        self.assertIn("数据读不到，所以这里不列任何事项，不代表今天没事。", text)
        self.assertIn("数据来自 Core · 生成于 10-19 08:00", text)

    def test_existing_4000_character_boundary_is_not_tightened(self):
        text = "正文" * 1998 + "末尾链接"
        card = {"elements": [{"tag": "markdown", "content": text}]}
        self.assertEqual(len(text), 4000)
        self.assertEqual(_card_markdown(card), text)
        card["elements"][0]["content"] += "超限"
        self.assertEqual(_card_markdown(card), text)  # Existing cap, not a new protocol.

    def test_spacing_does_not_push_previously_fitting_body_or_footer_past_cap(self):
        title, footer = "早安", "数据来自 Core · 生成于 10-19 08:00"
        body = "文" * (4000 - len(title) - len(footer) - 2)
        card = {"header": {"title": {"tag": "plain_text", "content": title}},
                "elements": [{"tag": "markdown", "content": body},
                             {"tag": "markdown", "content": footer}]}
        # At the inherited boundary, content takes priority over extra spacing.
        self.assertEqual(_card_markdown(card), "\n".join((title, body, footer)))

    def test_local_brief_outbox_gets_rendered_text_and_preserves_lark_card(self):
        from adapters.lark_status.state import StateStore
        from adapters.notify.factory import get_notifier
        from adapters.tests.test_lark_status import FakeCore

        response = json.loads((Path(__file__).parents[1] / "fixtures/brief_sample.json").read_text())
        original_card = render_brief(response, NOW, test=True)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            notifier = get_notifier(environ={"ASSISTHUB_NOTIFY_BACKEND": "wecom",
                "ASSISTHUB_WECOM_OUTBOX": str(root / "outbox")}, source="lark_status")
            store = StateStore(root / "state.json")
            result = run_brief(FakeCore(response), notifier, store, "owner", NOW, test=True)
            packets = [json.loads(p.read_text()) for p in (root / "outbox/new").glob("*.json")]
            self.assertEqual(result["brief"], "queued")
            self.assertEqual(len(packets), 1)
            self.assertEqual(packets[0]["kind"], "markdown")
            self.assertEqual(packets[0]["body"]["content"], _card_markdown(original_card))
            self.assertEqual(store.load()["brief_tests"]["owner"]["card"], original_card)
            # Reconcile the actual current consumer receipt. As in U12 a4,
            # only this platform ACK is synthetic; no phone delivery claim.
            import asyncio
            from types import SimpleNamespace
            from unittest.mock import patch
            from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
            from assisthub_core.store import Store
            from assisthub_core.notification_delivery import NotificationFence
            core = Store(root/'core.db', root/'blobs')
            with NotificationFence(core.db_path+'.notification-fence').hold():
                pass
            core.close()
            calls = []
            class Adapter:
                is_connected = True
                _ws = SimpleNamespace(closed=False)
                async def _send_proactive_markdown(adapter, chat, content):
                    calls.append((chat, content))
                    return {'errcode': 0, 'headers': {'req_id': 'FIXTURE-ONLY-BRIEF-ACK'}}
            with patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID':'fixture-owner'}, clear=True):
                consumer = OutboxConsumer(root / 'outbox', Adapter, notification_db_path=root/'core.db')
            self.assertEqual(run_brief(FakeCore(response), notifier, store, 'owner', NOW, test=True)['brief'], 'queued')
            self.assertEqual(len(list((root / 'outbox/new').glob('*.json'))), 1)
            with patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID': 'fixture-owner'}):
                asyncio.run(consumer.process_once())
                result = run_brief(FakeCore(response), notifier, store, 'owner', NOW, test=True)
                self.assertEqual(result['brief'], 'ok')
                self.assertEqual(store.load()['brief_tests']['owner']['message_id'], 'FIXTURE-ONLY-BRIEF-ACK')
                self.assertEqual(run_brief(FakeCore(response), notifier, store, 'owner', NOW, test=True)['brief'], 'already_sent')
                asyncio.run(consumer.process_once())
            self.assertEqual(calls, [('fixture-owner', _card_markdown(original_card))])
            self.assertEqual(store.load()['brief_tests']['owner']['card'], original_card)


if __name__ == "__main__":
    unittest.main()
