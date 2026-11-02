"""Offline tests for the WeCom group webhook sender."""
import json
from io import BytesIO
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from adapters.notify.webhook import RateLimiter, WecomGroupWebhook


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def getcode(self):
        return self.status

    def read(self):
        return self.body


class FakeHTTPService:
    """In-process HTTP endpoint: inspect real urllib Requests without opening sockets."""
    def __init__(self):
        self.replies = []
        self.requests = []

    def urlopen(self, request, timeout):
        self.requests.append((request, timeout, json.loads(request.data)))
        status, payload = self.replies.pop(0) if self.replies else (200, {"errcode": 0})
        raw = json.dumps(payload).encode()
        if status >= 400:
            raise HTTPError(request.full_url, status, "fake failure", {}, BytesIO(raw))
        return FakeResponse(status, raw)


class WebhookTest(unittest.TestCase):
    def setUp(self):
        self.url = "https://wecom.invalid/robot?key=unit-test-secret"
        self.service = FakeHTTPService()
        self.urlopen = patch("adapters.notify.webhook.urlopen", side_effect=self.service.urlopen)
        self.urlopen.start()
        self.addCleanup(self.urlopen.stop)

    def test_markdown_success_and_structured_errcode_rejection(self):
        sender = WecomGroupWebhook(self.url, rate_limiter=RateLimiter())
        ok = sender.send_markdown("早报")
        self.assertEqual((ok.outcome, ok.http_status, ok.errcode), ("ok", 200, 0))
        self.assertEqual(self.service.requests[0][2]["msgtype"], "markdown")
        self.service.replies.append((200, {"errcode": 93000, "errmsg": "rejected"}))
        rejected = sender.send_markdown("下一条")
        self.assertEqual((rejected.outcome, rejected.errcode), ("rejected", 93000))

    def test_http_server_error_is_unknown_even_if_body_is_successful(self):
        self.service.replies.append((500, {"errcode": 0, "errmsg": "upstream failure"}))
        result = WecomGroupWebhook(self.url, rate_limiter=RateLimiter()).send_markdown("早报")
        self.assertEqual((result.outcome, result.http_status, result.errcode), ("unknown", 500, 0))

    def test_malformed_success_response_is_unknown(self):
        self.service.replies.append((200, {"errmsg": "missing code"}))
        result = WecomGroupWebhook(self.url, rate_limiter=RateLimiter()).send_markdown("早报")
        self.assertEqual(result.outcome, "unknown")

    def test_news_is_sent_with_expected_wire_shape(self):
        result = WecomGroupWebhook(self.url, rate_limiter=RateLimiter()).send_news([
            {"title": "标题", "description": "摘要", "url": "https://example.org"}
        ])
        self.assertEqual(result.outcome, "ok")
        self.assertEqual(self.service.requests[0][2]["msgtype"], "news")
        self.assertEqual(self.service.requests[0][2]["news"]["articles"][0]["title"], "标题")

    def test_timeout_is_unknown_and_url_is_absent_from_result_and_exception(self):
        sender = WecomGroupWebhook(self.url, rate_limiter=RateLimiter())
        self.urlopen.stop()
        with patch("adapters.notify.webhook.urlopen", side_effect=URLError("timed out at " + self.url)):
            result = sender.send_markdown("早报")
        self.assertEqual(result.outcome, "unknown")
        self.assertIn("unknown", repr(result.as_dict()))
        self.assertNotIn(self.url, repr(result.as_dict()))
        self.assertNotIn(self.url, repr(result))

    def test_markdown_is_split_at_utf8_boundaries_under_4096_bytes(self):
        sender = WecomGroupWebhook(self.url, rate_limiter=RateLimiter())
        result = sender.send_markdown("早" * 3000)
        self.assertEqual(result.outcome, "ok")
        contents = [r[2]["markdown"]["content"] for r in self.service.requests]
        self.assertGreater(len(contents), 1)
        self.assertTrue(all(len(value.encode("utf-8")) <= 4096 for value in contents))
        self.assertEqual("".join(contents), "早" * 3000)

    def test_markdown_splits_long_links_and_fenced_code_as_complete_structures(self):
        sender = WecomGroupWebhook(self.url, rate_limiter=RateLimiter())
        url = "https://example.org/" + "u" * 2400
        code = "print('" + "x" * 5000 + "')"
        link = "[long link](" + url + ")"
        inline = "`" + "inline-code-" * 8 + "`"
        content = ("Lead paragraph.\n\n" + "p" * 1900 + " " + link + " " + inline + " " + "q" * 1900
                   + "\n\n```python\n" + code + "\n```\n")
        result = sender.send_markdown(content)
        self.assertEqual(result.outcome, "ok")
        contents = [r[2]["markdown"]["content"] for r in self.service.requests]
        self.assertGreater(len(contents), 1)
        self.assertTrue(all(len(value.encode("utf-8")) <= 4096 for value in contents))
        self.assertEqual(sum(value.count(link) for value in contents), 1)
        self.assertEqual(sum(value.count(inline) for value in contents), 1)
        self.assertTrue(all(value.count("```") % 2 == 0 for value in contents))
        code_parts = [value for value in contents if value.startswith("```python\n")]
        self.assertGreater(len(code_parts), 1)
        self.assertTrue(all(value.startswith("```python\n") and value.endswith("\n```")
                            for value in code_parts))

    def test_news_is_split_into_at_most_eight_articles_per_message(self):
        articles = [{"title": str(i), "url": "https://example.org/%d" % i} for i in range(17)]
        result = WecomGroupWebhook(self.url, rate_limiter=RateLimiter()).send_news(articles)
        self.assertEqual(result.outcome, "ok")
        self.assertEqual([len(r[2]["news"]["articles"]) for r in self.service.requests], [8, 8, 1])

    def test_rate_limiter_waits_before_the_21st_request_in_a_minute(self):
        now = [0.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        limiter = RateLimiter(clock=lambda: now[0], sleep=sleep)
        for _ in range(21):
            limiter.wait()
            now[0] += 0.01
        self.assertEqual(len(sleeps), 1)
        self.assertGreaterEqual(sleeps[0], 59.0)


if __name__ == "__main__":
    unittest.main()
