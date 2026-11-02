"""AI日报: feed parsing, the card, once-a-day delivery and the MCP tools."""
import io
import json
import shutil
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

from adapters.ai_daily import card, cli, feed, mcp_server
from adapters.lark_status.lark import LarkRejected, LarkUnknown
from adapters.lark_status.state import StateStore

SAMPLE = (Path(__file__).resolve().parents[1] / "ai_daily" / "fixtures" / "feed_sample.xml").read_bytes()
# 10:20 UTC+8 on the sample's newest date
MORNING = datetime(2026, 9, 23, 2, 20, tzinfo=timezone.utc)


class FakeLark:
    def __init__(self, *errors):
        self.calls, self.errors = [], list(errors)

    def send_card(self, chat_id, card_, uuid):
        self.calls.append((chat_id, card_, uuid))
        if self.errors:
            raise self.errors.pop(0)
        return "om_%d" % len(self.calls)


class FeedTest(unittest.TestCase):
    def test_parses_overview_links_numbers_and_summaries(self):
        issues = feed.parse_feed(SAMPLE)
        self.assertEqual([i["date"] for i in issues], ["2026-09-23", "2026-09-22"])  # non-date item skipped
        sections = issues[0]["sections"]
        self.assertEqual([s["name"] for s in sections], ["要闻", "开发生态"])
        first = sections[0]["items"][0]
        self.assertEqual((first["n"], first["title"], first["url"]),
                         (1, "示例公司发布 Model-X [预览版]", "https://example.com/x"))
        self.assertEqual(first["summary"], "示例公司 发布 Model-X，编程能力提升。")
        self.assertEqual(sections[1]["items"][0]["summary"], "命令行编程 agent，支持 Model-X。")

    def test_unknown_structure_gives_no_sections_and_bad_xml_is_unavailable(self):
        self.assertEqual(feed.parse_issue("2026-09-23", "u", "<p>new layout</p>")["sections"], [])
        with self.assertRaises(feed.FeedUnavailable):
            feed.parse_feed(b"<html>not rss")


def story(n, title, summary="", url=None):
    return {"n": n, "title": title, "url": url or "https://example.com/%d" % n, "summary": summary}


ISSUE = {"date": "2026-09-23", "link": "https://daily.juya.uk/issues/2026-09-23/", "sections": [
    {"name": "要闻", "items": [story(1, "Anthropic 发布 Claude Opus 5.5 [预览]", "价格下调。"),
                              story(2, "示例公司发布 Model-X")]},
    {"name": "开发生态", "items": [story(3, "Tibo：发放手动重置次数", "OpenAI Codex 负责人宣布重置。其余略。"),
                                story(4, "某 OCR 模型开源", "识别更准。效果优于 DeepSeek-OCR。")]},
]}


class CardTest(unittest.TestCase):
    def test_families_by_title_then_first_sentence_only(self):
        self.assertEqual(card.families(story(1, "Google 或将发布 Gemini 4 Pro", "比 GPT-6 更快。")), ["Gemini"])
        self.assertEqual(card.families(ISSUE["sections"][1]["items"][0]), ["GPT"])
        self.assertEqual(card.families(ISSUE["sections"][1]["items"][1]), [])  # a comparison is not the subject
        self.assertEqual(card.families(story(5, "SpaceXAI 推出 Grok 4.7")), ["Grok"])
        self.assertEqual(card.families(story(6, "Gopt 工具")), [])

    def test_followed_stories_first_with_summaries_rest_collapsed(self):
        c = card.render_issue(ISSUE)
        self.assertEqual(c["header"]["subtitle"]["content"], "关注 2 条 · 其他 2 条")
        self.assertEqual(c["config"]["summary"]["content"], "Anthropic 发布 Claude Opus 5.5 [预览]")
        body = c["body"]["elements"]
        text = json.dumps(body[:3], ensure_ascii=False)
        self.assertIn("[**Anthropic 发布 Claude Opus 5.5 ［预览］**](https://example.com/1)", text)
        self.assertIn("价格下调。", text)
        self.assertIn("Claude · 要闻", text)
        panel = next(e for e in body if e["tag"] == "collapsible_panel")
        self.assertFalse(panel["expanded"])
        self.assertIn("**其他 2 条**", json.dumps(panel["header"], ensure_ascii=False))
        rest = panel["elements"][0]["content"]
        self.assertIn("- [示例公司发布 Model-X](https://example.com/2)", rest)
        self.assertNotIn("识别更准", rest)  # other stories: titles only
        self.assertIn(ISSUE["link"], json.dumps(body[-1], ensure_ascii=False))

    def test_a_day_without_followed_news_says_so(self):
        issue = feed.parse_feed(SAMPLE)[0]  # invented companies only
        c = card.render_issue(issue)
        self.assertIn("今天没有 Grok、Claude、GPT、DeepSeek、Gemini 的消息", json.dumps(c, ensure_ascii=False))
        self.assertEqual(c["header"]["template"], "grey")

    def test_unparsed_issue_says_so_instead_of_looking_empty(self):
        c = card.render_issue({"date": "2026-09-23", "link": "u", "sections": []})
        self.assertEqual(c["header"]["template"], "orange")
        self.assertNotIn("subtitle", c["header"])
        self.assertIn("没能解析", json.dumps(c, ensure_ascii=False))


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = StateStore(Path(self.dir) / "state.json")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def run_daily(self, lark, now=MORNING, raw=SAMPLE, test=False):
        return cli.run_daily(lambda: raw, lark, self.store, "oc_chat", now, test=test)

    def test_sends_once_per_day(self):
        lark = FakeLark()
        self.assertEqual(self.run_daily(lark)["issue"], "ok")
        self.assertEqual(self.run_daily(lark)["issue"], "already_sent")
        self.assertEqual(len(lark.calls), 1)
        self.assertEqual(self.store.load()["issues"]["2026-09-23"]["message_id"], "om_1")

    def test_delivers_to_multiple_chats(self):
        lark = FakeLark()
        res = cli.run_daily(lambda: SAMPLE, lark, self.store, "oc_chat1, oc_chat2", MORNING)
        self.assertEqual(res["issue"], "ok")
        self.assertEqual(len(lark.calls), 2)
        self.assertEqual(lark.calls[0][0], "oc_chat1")
        self.assertEqual(lark.calls[1][0], "oc_chat2")

    def test_waits_quietly_until_todays_issue_appears(self):
        lark = FakeLark()
        tomorrow = datetime(2026, 9, 24, 2, 0, tzinfo=timezone.utc)
        result = self.run_daily(lark, now=tomorrow)
        self.assertEqual((result["issue"], result["newest"]), ("not_published_yet", "2026-09-23"))
        self.assertEqual(lark.calls, [])

    def test_outside_window_and_unreadable_feed_send_nothing(self):
        lark = FakeLark()
        evening = datetime(2026, 9, 23, 10, 0, tzinfo=timezone.utc)  # 18:00 UTC+8
        self.assertEqual(self.run_daily(lark, now=evening)["issue"], "outside_window")

        def broken():
            raise feed.FeedUnavailable("network: URLError")
        result = cli.run_daily(broken, lark, self.store, "oc_chat", MORNING)
        self.assertEqual(result["issue"], "feed_unavailable")
        self.assertEqual(lark.calls, [])

    def test_unknown_delivery_is_retried_with_the_same_uuid(self):
        lark = FakeLark(LarkUnknown("timeout"))
        self.assertEqual(self.run_daily(lark)["issue"], "unknown")
        self.assertEqual(self.run_daily(lark)["issue"], "ok")
        self.assertEqual(lark.calls[0][2], lark.calls[1][2])

    def test_rejected_delivery_exits_1_and_test_send_does_not_count(self):
        lark = FakeLark(LarkRejected(230002, "bot not in chat"))
        self.assertEqual(self.run_daily(lark)["issue"], "rejected")
        self.assertEqual(self.run_daily(lark, test=True)["issue"], "ok")
        self.assertTrue(lark.calls[1][1]["header"]["title"]["content"].startswith("【测试】"))
        self.assertEqual(self.store.load()["issues"]["2026-09-23"]["outcome"], "rejected")

    def test_send_requires_every_setting(self):
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            code = cli.main(["--send"], env={"FEISHU_APP_ID": "x"}, fetch_raw=lambda: SAMPLE, lark=FakeLark())
        self.assertEqual(code, 2)
        self.assertIn("ASSISTHUB_AI_DAILY_CHAT_ID", err.getvalue())


class McpTest(unittest.TestCase):
    def setUp(self):
        self.source = mcp_server.Source(lambda: SAMPLE)

    def call(self, name, args):
        out = mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                         "params": {"name": name, "arguments": args}}, self.source)
        return out["result"]["isError"], json.loads(out["result"]["content"][0]["text"])

    def test_get_by_date_and_missing_date(self):
        _, resp = self.call("get_ai_daily", {"date": "2026-09-22"})
        self.assertEqual(resp["issue"]["sections"][0]["items"][0]["summary"], "一个旧消息。")
        _, resp = self.call("get_ai_daily", {"date": "2026-01-01"})
        self.assertEqual((resp["status"], resp["available_dates"]), ("not_found", ["2026-09-23", "2026-09-22"]))

    def test_search_matches_every_word_across_title_and_summary(self):
        _, resp = self.call("search_ai_daily", {"query": "model-x 命令行"})
        self.assertEqual([(h["date"], h["n"], h["section"]) for h in resp["hits"]], [("2026-09-23", 3, "开发生态")])
        _, resp = self.call("search_ai_daily", {"query": "不存在的词"})
        self.assertEqual(resp["status"], "empty")

    def test_unreadable_feed_is_an_error_not_an_empty_answer(self):
        def broken():
            raise feed.FeedUnavailable("http 503")
        self.source = mcp_server.Source(broken)
        is_error, resp = self.call("get_ai_daily", {})
        self.assertTrue(is_error)
        self.assertEqual(resp["status"], "unavailable")

    def test_stdio_framing(self):
        lines = "\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]) + "\n"
        out = io.StringIO()
        mcp_server.serve(self.source, io.StringIO(lines), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], ["get_ai_daily", "search_ai_daily"])


if __name__ == "__main__":
    unittest.main()
