"""WeCom-specific AI-daily rendering and delivery behavior."""
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from adapters.ai_daily import cli
from adapters.lark_status.state import StateStore
from adapters.notify.webhook import WebhookResult

SAMPLE = (Path(__file__).resolve().parents[1] / "fixtures" / "feed_sample.xml").read_bytes()
MORNING = datetime(2026, 9, 23, 2, 20, tzinfo=timezone.utc)


class FakeWebhook:
    def __init__(self, outcome="ok"):
        self.outcome = outcome
        self.calls = []

    def send_markdown(self, content):
        self.calls.append(("markdown", content))
        return WebhookResult(self.outcome, 200, 93000, "rejected", 1, 1)

    def send_news(self, articles):
        self.calls.append(("news", articles))
        return WebhookResult(self.outcome, 200, 93000, "rejected", 1, 1)


class WecomDailyTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.store = StateStore(Path(self.directory) / "state.json")

    def tearDown(self):
        shutil.rmtree(self.directory)

    def test_markdown_backend_sends_existing_issue_content(self):
        webhook = FakeWebhook()
        result = cli.run_daily(lambda: SAMPLE, webhook, self.store, None, MORNING,
                               backend="wecom_webhook", wecom_format="markdown")
        self.assertEqual(result["issue"], "ok")
        self.assertEqual(webhook.calls[0][0], "markdown")
        self.assertIn("2026-09-23", webhook.calls[0][1])
        self.assertIn("https://daily.juya.uk/issues/2026-09-23/", webhook.calls[0][1])

    def test_news_backend_sends_articles(self):
        webhook = FakeWebhook()
        result = cli.run_daily(lambda: SAMPLE, webhook, self.store, None, MORNING,
                               backend="wecom_webhook", wecom_format="news")
        self.assertEqual(result["issue"], "ok")
        self.assertEqual(webhook.calls[0][0], "news")
        self.assertTrue(webhook.calls[0][1])
        self.assertIn("title", webhook.calls[0][1][0])

    def test_news_truncates_chinese_fields_by_utf8_bytes_with_ellipsis(self):
        issue = {"date": "2026-09-23", "link": "https://daily.example/", "sections": [
            {"name": "模型", "items": [{"title": "标" * 100, "summary": "摘" * 300,
                                       "url": "https://example.org/story"}]}
        ]}
        article = cli.render_news(issue)[0]
        self.assertLessEqual(len(article["title"].encode("utf-8")), 128)
        self.assertLessEqual(len(article["description"].encode("utf-8")), 512)
        self.assertTrue(article["title"].endswith("…"))
        self.assertTrue(article["description"].endswith("…"))

    def test_empty_lark_chat_list_does_not_raise_when_recording_delivery(self):
        class FakeLark:
            def send_card(self, *_args):
                raise AssertionError("empty target list must not send")

        for chat_id in ("", ", ,"):
            result = cli.run_daily(lambda: SAMPLE, FakeLark(), self.store, chat_id, MORNING)
            self.assertEqual(result["issue"], "rejected")

    def test_unknown_webhook_outcome_is_not_retried(self):
        webhook = FakeWebhook("unknown")
        first = cli.run_daily(lambda: SAMPLE, webhook, self.store, None, MORNING,
                              backend="wecom_webhook")
        second = cli.run_daily(lambda: SAMPLE, webhook, self.store, None, MORNING,
                               backend="wecom_webhook")
        self.assertEqual((first["issue"], second["issue"]), ("unknown", "unknown"))
        self.assertEqual(len(webhook.calls), 1)

    def test_webhook_cli_requires_webhook_and_state_only(self):
        from unittest.mock import patch
        env = {"ASSISTHUB_AI_DAILY_BACKEND": "wecom_webhook",
               "ASSISTHUB_AI_DAILY_STATE": "/var/tmp/ai-daily-state"}
        with patch("adapters.ai_daily.cli.run_daily") as run_daily, \
             patch("adapters.ai_daily.cli.WecomGroupWebhook") as client:
            code = cli.main(["--send"], env=env, fetch_raw=lambda: SAMPLE)
        self.assertEqual(code, 2)
        run_daily.assert_not_called()
        client.assert_not_called()

    def test_cli_selects_wecom_webhook_without_lark_credentials(self):
        from unittest.mock import patch
        env = {"ASSISTHUB_AI_DAILY_BACKEND": "wecom_webhook",
               "ASSISTHUB_AI_DAILY_STATE": "/var/tmp/ai-daily-state",
               "ASSISTHUB_WECOM_GROUP_WEBHOOK_URL": "https://wecom.invalid/hook?key=secret"}
        with patch("adapters.ai_daily.cli.run_daily", return_value={"issue": "not_published_yet"}) as run_daily, \
             patch("adapters.ai_daily.cli.WecomGroupWebhook") as client:
            code = cli.main(["--send"], env=env, fetch_raw=lambda: SAMPLE)
        self.assertEqual(code, 0)
        client.assert_called_once_with(env["ASSISTHUB_WECOM_GROUP_WEBHOOK_URL"])
        self.assertEqual(run_daily.call_args.kwargs["backend"], "wecom_webhook")


if __name__ == "__main__":
    unittest.main()
