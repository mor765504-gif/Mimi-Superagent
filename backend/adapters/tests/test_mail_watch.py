"""Near-real-time Gmail watcher and university-mail reading, against a fake Gmail,
a fake model and a fake Core."""
import base64
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from assisthub_core import contracts
from adapters.gcal_projection.google import GoogleApi
from adapters.google_sources import uni_mail
from adapters.google_sources.llm import DeepSeek, ModelError
from adapters.google_sources.watch import State, Watcher

NOW = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)
CREDS = {"client_id": "c", "client_secret": "s", "refresh_token": "r"}


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def msg(mid, sender, labels, body="Quiz 3 closes Friday 26 Sept 11:59pm."):
    return {"id": mid, "threadId": "t" + mid, "internalDate": "1790121600000", "labelIds": labels, "snippet": "s",
            "payload": {"mimeType": "multipart/alternative",
                        "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": "Quiz"}],
                        "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>ignored</p>")}},
                                  {"mimeType": "text/plain", "body": {"data": b64(body)}}]}}


class FakeGmail:
    def __init__(self):
        self.messages = {"u1": msg("u1", "Tutor <tutor@example.edu>", ["INBOX", "UNREAD"]),
                         "x1": msg("x1", "Shop <deals@shop.com>", ["INBOX", "UNREAD", "CATEGORY_PROMOTIONS"])}
        self.history = [{"messagesAdded": [{"message": {"id": "u1"}}, {"message": {"id": "x1"}}]}]
        self.expired = False
        self.calls = []

    def __call__(self, method, url, headers, body, timeout_s):
        self.calls.append((method, url))
        if "oauth2" in url:
            return 200, json.dumps({"access_token": "a", "expires_in": 3600}).encode()
        path, query = urlparse(url).path, parse_qs(urlparse(url).query)
        if path.endswith("/profile"):
            return 200, json.dumps({"historyId": "100"}).encode()
        if path.endswith("/history"):
            if self.expired:
                return 404, b"{}"
            return 200, json.dumps({"history": self.history, "historyId": "101"}).encode()
        if path.endswith("/messages"):
            ids = ["u1"] if "from:example.edu" in query.get("q", [""])[0] and "newer_than" in query["q"][0] else []
            return 200, json.dumps({"messages": [{"id": i} for i in ids]}).encode()
        if "/messages/" in path:
            return 200, json.dumps(self.messages[path.rsplit("/", 1)[1]]).encode()
        if path.endswith("/threads"):
            return 200, json.dumps({"threads": []}).encode()
        if "/threads/" in path:
            tid = path.rsplit("/", 1)[1]
            return 200, json.dumps({"id": tid, "messages": [self.messages[tid[1:]]]}).encode()
        raise AssertionError(url)


class FakeModel:
    model = "fake-model"

    def __init__(self, fail=False):
        self.prompts, self.checks, self.fail = [], [], fail

    def json_chat(self, system, user, subsystem):
        if self.fail:
            self.prompts.append(user)
            raise ModelError("deepseek http 503")
        if subsystem.endswith(":check"):
            # second pass: the one item that survives validation is kept as-is
            self.checks.append(user)
            return {"checks": [{"index": 0, "action": "keep", "for_user": "yes",
                                "reason": "matches the mail"}]}, {"attempt_id": "a1-check"}
        self.prompts.append(user)
        return {"items": [{"kind": "deadline", "title": "Quiz 3", "course": "mgw3681",
                           "due_at": "2026-09-26T23:59:00+08:00", "for_user": "yes", "confidence": 0.9,
                           "evidence": "Quiz 3 closes Friday 26 Sept 11:59pm."},
                          {"kind": "deadline", "title": "No time", "due_at": "2026-09-26T23:59:00",
                           "evidence": "x", "confidence": 1}]}, {"attempt_id": "a1"}


class FakeCore:
    def __init__(self):
        self.envelopes, self.usage, self.tools = [], [], []

    def ingest(self, envelope):
        self.envelopes.append(envelope)
        return contracts.validate_receipt({
            "status": "accepted", "receipt_id": "fixture-%d" % len(self.envelopes),
            "idempotency_key": envelope["idempotency_key"],
            "content_hash": envelope["content_hash"],
            "recorded_at": NOW.isoformat(), "detail": None,
        })

    def record_usage(self, usage):
        self.usage.append(usage)

    def tool(self, name, args=None):
        self.tools.append(name)
        if name == "get_attendance":
            return {"data": {"courses": [{"course_code": "MGW3681",
                                          "my_class": {"activity_type": "Tutorial", "tutorial_group": "03"}},
                                         {"course_code": "BTW3201", "my_class": None}]}}
        return {"data": {"created": 1, "applied": True}}


class WatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def watcher(self, gmail, model=None, core=None):
        return Watcher(GoogleApi(CREDS, http=gmail), core or FakeCore(), State(self.tmp / "state.json"), model,
                       now=lambda: NOW)

    def test_first_tick_full_sync_then_incremental_reads_only_university_mail(self):
        gmail, model, core = FakeGmail(), FakeModel(), FakeCore()
        w = self.watcher(gmail, model, core)
        self.assertTrue(w.tick()["full_sync"])
        self.assertEqual(State(self.tmp / "state.json").history_id, "100")
        result = w.tick()
        self.assertEqual((result["added"], result["read"], result["items"]), (2, 1, 1))
        self.assertEqual(len(model.prompts), 1)  # the shop mail is stored, never read by the model
        self.assertIn("MGW3681 Tutorial 03", model.prompts[0])
        self.assertIn("Quiz 3 closes Friday", model.prompts[0])
        self.assertNotIn("ignored", model.prompts[0])  # text/plain preferred over HTML
        extract = [e for e in core.envelopes if e["kind"] == "email_extract"][0]
        self.assertEqual([i["title"] for i in extract["payload"]["items"]], ["Quiz 3"])  # naive time dropped
        self.assertEqual(extract["payload"]["items"][0]["course"], "MGW3681")
        self.assertEqual(len(model.checks), 1)  # items found, so exactly one cross-check
        self.assertEqual(core.usage, [{"attempt_id": "a1"}, {"attempt_id": "a1-check"}])
        self.assertEqual(core.tools[-2:], ["sync_email_items", "plan_schedule"])
        self.assertEqual(State(self.tmp / "state.json").history_id, "101")
        # the same history again: already read, the model is not called twice
        w.tick()
        self.assertEqual(len(model.prompts), 1)
        self.assertTrue(all(m == "GET" for m, u in gmail.calls if "oauth2" not in u))

    def test_expired_history_falls_back_to_a_full_read(self):
        gmail = FakeGmail()
        w = self.watcher(gmail, FakeModel())
        w.tick()
        gmail.expired = True
        self.assertTrue(w.tick()["full_sync"])

    def test_model_failure_is_retried_and_no_key_is_reported(self):
        gmail, model = FakeGmail(), FakeModel(fail=True)
        w = self.watcher(gmail, model)
        w.tick()
        self.assertEqual(w.tick()["read_failed"], 1)
        self.assertNotIn("u1", w.state.read_ids)
        without = self.watcher(FakeGmail(), None)
        without.state.history_id = "100"
        self.assertEqual(without.tick()["reading_skipped"], 1)

    def test_backfill_reads_university_mail_once(self):
        gmail, model = FakeGmail(), FakeModel()
        w = self.watcher(gmail, model)
        self.assertEqual(w.backfill(120)["found"], 1)
        self.assertEqual(w.backfill(120)["read"], 0)
        self.assertEqual(len(model.prompts), 1)


class UniMailTest(unittest.TestCase):
    def test_senders(self):
        for address in ("x@example.edu", "x@student.example.edu", "noreply@edstem.org"):
            self.assertTrue(uni_mail.is_university(address), address)
        for address in ("x@notexample.edu", "x@gmail.com", ""):
            self.assertFalse(uni_mail.is_university(address), address)

    def test_html_only_mail_is_stripped(self):
        m = {"payload": {"mimeType": "text/html", "body": {"data": b64(
            "<style>p{}</style><p>Test on <b>Monday</b>&nbsp;9am</p><script>x()</script>")}}}
        self.assertEqual(uni_mail.message_text(m), "Test on Monday 9am")


class DeepSeekTest(unittest.TestCase):
    def test_json_mode_and_usage(self):
        sent = {}

        def post(url, headers, body, timeout_s):
            sent.update(url=url, body=json.loads(body), auth=headers["Authorization"])
            return 200, json.dumps({"id": "r1", "model": "deepseek-flash",
                                    "choices": [{"message": {"content": "{\"items\": []}"}}],
                                    "usage": {"prompt_tokens": 100, "completion_tokens": 5}}).encode()
        content, usage = DeepSeek(api_key="k", base="https://api.example", post=post).json_chat("s", "u", "mail-reader")
        self.assertEqual(content, {"items": []})
        self.assertEqual(sent["body"]["response_format"], {"type": "json_object"})
        self.assertEqual((usage["subsystem"], usage["input_tokens"], usage["attempt_id"]),
                         ("mail-reader", 100, "deepseek:r1"))

    def test_openrouter_base_is_priced_as_openrouter_with_pinned_routing(self):
        sent = {}

        def post(url, headers, body, timeout_s):
            sent.update(url=url, body=json.loads(body))
            return 200, json.dumps({"id": "gen-1", "model": "deepseek/deepseek-v4-flash",
                                    "choices": [{"message": {"content": "{}"}}],
                                    "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}).encode()
        _, usage = DeepSeek(api_key="k", base="https://openrouter.ai/api/v1", model="deepseek/deepseek-v4-flash",
                            post=post).json_chat("s", "u", "mail-reader")
        self.assertEqual(sent["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(sent["body"]["provider"]["order"], ["gmicloud", "deepinfra", "streamlake"])
        self.assertEqual(usage["provider"], "openrouter")
        self.assertIsNotNone(usage["cost_usd"])

    def test_missing_response_id_gets_a_fresh_local_attempt_id(self):
        def post(url, headers, body, timeout_s):
            return 200, json.dumps({"model": "deepseek-flash", "choices": [{"message": {"content": "{}"}}],
                                    "usage": {"prompt_tokens": 10, "completion_tokens": 1}}).encode()
        ids = [DeepSeek(api_key="k", post=post).json_chat("s", "u", "mail-reader")[1]["attempt_id"] for _ in range(2)]
        self.assertTrue(all(i.startswith("deepseek:local:") for i in ids), ids)
        self.assertNotEqual(ids[0], ids[1])  # never one shared "deepseek:None" that dedupes later calls away

    def test_http_error_body_is_not_echoed(self):
        def post(url, headers, body, timeout_s):
            return 401, b'{"error": "key sk-secret invalid"}'
        with self.assertRaises(ModelError) as caught:
            DeepSeek(api_key="k", post=post).json_chat("s", "u", "x")
        self.assertNotIn("sk-secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
