"""Share link policy, safe fetch and page -> Markdown. Synthetic pages only."""
import io
import unittest
from email.message import Message
from urllib.error import HTTPError

from adapters.share_intake import extractor as x
from adapters.tests import share_intake_fixtures as f

PUBLIC = lambda host, port, type=None: [(2, 1, 6, "", ("104.18.32.47", 443))]  # noqa: E731
PRIVATE = lambda host, port, type=None: [(2, 1, 6, "", ("10.0.0.5", 443))]  # noqa: E731
URL = "https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, location=None):
    headers = Message()
    if location:
        headers["Location"] = location
    return HTTPError(URL, code, "x", headers, io.BytesIO(b""))


def opener(*steps):
    """Each call pops one step: bytes -> 200 body, HTTPError -> raised."""
    calls = []

    def open_(url, proxy):
        calls.append(url)
        step = steps[len(calls) - 1]
        if isinstance(step, Exception):
            raise step
        return FakeResponse(step)
    open_.calls = calls
    return open_


class UrlPolicyTest(unittest.TestCase):
    def test_only_chatgpt_share_links(self):
        self.assertEqual(x.check_share_url(URL + "/"), URL)
        self.assertEqual(x.check_share_url("https://chat.openai.com/share/abcdefgh-1234"),
                         "https://chat.openai.com/share/abcdefgh-1234")
        for bad in ("http://chatgpt.com/share/abcdefgh-1234", "https://chatgpt.com.evil.com/share/abcdefgh-1234",
                    "https://evil.com/share/abcdefgh-1234", "https://chatgpt.com/c/abcdefgh-1234",
                    "https://user@chatgpt.com/share/abcdefgh-1234", "https://chatgpt.com:8443/share/abcdefgh-1234",
                    "https://localhost/share/abcdefgh-1234", "https://127.0.0.1/share/abcdefgh-1234",
                    "file:///etc/passwd", "ftp://chatgpt.com/share/abcdefgh-1234",
                    "https://chatgpt.com/share/../../admin", "https://chatgpt.com/share/abc"):
            with self.assertRaises(x.ShareError, msg=bad) as cm:
                x.check_share_url(bad)
            self.assertEqual(cm.exception.reason, "invalid_url")

    def test_finds_a_share_link_in_a_message_and_ignores_others(self):
        self.assertEqual(x.find_share_url("看看这个 %s 。" % URL), URL)
        self.assertIsNone(x.find_share_url("https://example.com/share/abcdefgh-1234 和 https://chatgpt.com/c/x"))
        self.assertIsNone(x.find_share_url("这是一个链接"))


class FetchTest(unittest.TestCase):
    def test_page_is_returned(self):
        o = opener(b"<html>ok</html>")
        self.assertEqual(x.http_fetch(URL, resolve=PUBLIC, opener=o), (URL, "<html>ok</html>"))

    def test_private_addresses_are_refused_before_any_request(self):
        o = opener(b"never")
        with self.assertRaises(x.ShareError) as cm:
            x.http_fetch(URL, resolve=PRIVATE, opener=o)
        self.assertEqual((cm.exception.reason, o.calls), ("invalid_url", []))
        # through a proxy the name is resolved there; only the allowlisted host is ever requested
        self.assertEqual(x.http_fetch(URL, proxy="http://127.0.0.1:3128", resolve=PRIVATE,
                                      opener=opener(b"ok"))[1], "ok")

    def test_every_redirect_is_checked(self):
        o = opener(http_error(302, "/share/68d1c492-0000-0000-0000-000000000000"), b"moved")
        self.assertEqual(x.http_fetch(URL, resolve=PUBLIC, opener=o)[0],
                         "https://chatgpt.com/share/68d1c492-0000-0000-0000-000000000000")
        for location, reason in (("https://evil.com/share/abcdefgh-1234", "unsupported_page"),
                                 ("http://chatgpt.com/share/abcdefgh-1234", "unsupported_page"),
                                 ("https://169.254.169.254/latest", "unsupported_page"),
                                 ("/auth/login", "private")):
            with self.assertRaises(x.ShareError, msg=location) as cm:
                x.http_fetch(URL, resolve=PUBLIC, opener=opener(http_error(302, location)))
            self.assertEqual(cm.exception.reason, reason)
        loop = opener(*[http_error(302, "/share/68d1c492-1540-8006-aa29-ee2e0a831385")] * 5)
        with self.assertRaises(x.ShareError):
            x.http_fetch(URL, resolve=PUBLIC, opener=loop)
        self.assertEqual(len(loop.calls), x.MAX_REDIRECTS + 1)

    def test_status_categories(self):
        for code, reason in ((404, "deleted"), (410, "deleted"), (403, "private"), (429, "rate_limited"),
                             (503, "network_error")):
            with self.assertRaises(x.ShareError) as cm:
                x.http_fetch(URL, resolve=PUBLIC, opener=opener(http_error(code)))
            self.assertEqual(cm.exception.reason, reason)

    def test_long_conversation_page_is_accepted(self):
        # real share pages for ~230-turn conversations measured 9.0-9.6 MB on 2026-10-04
        body = b"x" * (10 * 1024 * 1024)
        self.assertEqual(len(x.http_fetch(URL, resolve=PUBLIC, opener=opener(body))[1]), len(body))

    def test_oversized_page_is_refused(self):
        with self.assertRaises(x.ShareError) as cm:
            x.http_fetch(URL, resolve=PUBLIC, opener=opener(b"x" * (x.MAX_BYTES + 1)))
        self.assertEqual(cm.exception.reason, "unsupported_page")

    def test_one_retry_only_for_transient_failures(self):
        calls = []

        def flaky(url, proxy):
            calls.append(url)
            raise x.ShareError("rate_limited")
        with self.assertRaises(x.ShareError):
            x.fetch_share(URL, fetch=flaky, sleep=lambda s: None)
        self.assertEqual(len(calls), 2)
        calls.clear()

        def gone(url, proxy):
            calls.append(url)
            raise x.ShareError("deleted")
        with self.assertRaises(x.ShareError):
            x.fetch_share(URL, fetch=gone, sleep=lambda s: None)
        self.assertEqual(len(calls), 1)


class ParseTest(unittest.TestCase):
    def test_mixed_conversation_keeps_text_tables_and_code(self):
        md = x.to_markdown(x.parse_share_html(f.share_html(f.MIXED)))
        self.assertTrue(md.startswith("# 测试对话 Test chat\n"))
        self.assertIn("我的 CUHK 网申已经提交了。Can you help me plan next steps?", md)
        self.assertIn("| 材料 | 截止 |\n|---|---|\n| 成绩单 | 10月2日 |", md)
        self.assertIn("```python\nprint('hello')\n```", md)
        self.assertIn("```python\nx = 1\n```", md)
        self.assertIn("*[图片或附件未包含]*", md)
        self.assertEqual(md.count("### User"), 2)

    def test_reasoning_tool_output_model_context_are_never_exported(self):
        for html in (f.share_html(f.MIXED), f.legacy_html(f.MIXED)):
            md = x.to_markdown(x.parse_share_html(html))
            self.assertEqual([m for m in f.SECRET_MARKERS if m in md], [])

    def test_legacy_page_is_understood(self):
        conv = x.parse_share_html(f.legacy_html(f.MIXED))
        self.assertEqual([t["role"] for t in conv["turns"]], ["user", "assistant", "user", "assistant"])

    def test_long_conversation(self):
        msgs = []
        for i in range(400):
            msgs.append(f.message("u%d" % i, "user", "第 %d 个问题 question %d" % (i, i)))
            msgs.append(f.message("a%d" % i, "assistant", "回答 %d " % i + "内容" * 200))
        conv = x.parse_share_html(f.share_html(f.conversation(msgs)))
        self.assertEqual(len(conv["turns"]), 800)
        self.assertEqual(conv["turns"][-1]["text"][:6], "回答 399")

    def test_deleted_or_unknown_page_is_unsupported(self):
        for html in ("<html><body>This shared link has been disabled.</body></html>",
                     f.share_html(f.conversation([f.message("s", "system", "only system")]))):
            with self.assertRaises(x.ShareError) as cm:
                x.parse_share_html(html)
            self.assertEqual(cm.exception.reason, "unsupported_page")

    def test_a_deleted_share_answers_200_with_an_error_payload(self):
        for text, reason in (("Conversation has been deleted. Start a new chat.", "deleted"),
                             ("Conversation not found", "deleted"), ("You do not have access", "private")):
            with self.assertRaises(x.ShareError) as cm:
                x.parse_share_html(f.share_html(None, {"type": "error", "error": text}))
            self.assertEqual(cm.exception.reason, reason)

    def test_filename_is_safe(self):
        self.assertEqual(x.filename_for("../../etc/passwd"), "etc-passwd.md")
        self.assertEqual(x.filename_for(""), "conversation.md")
        self.assertLessEqual(len(x.filename_for("长" * 200).encode("utf-8")), 83)


if __name__ == "__main__":
    unittest.main()
