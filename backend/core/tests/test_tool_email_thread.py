import base64
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs

from assisthub_core import contracts as c
from assisthub_core.tools.email_thread import TOKEN_SCOPE, ReadOnlyGmail, get_email_thread, search_query

NOW = datetime(2026, 9, 23, 13, 0, tzinfo=timezone.utc)
CREDS = {"client_id": "id", "client_secret": "s", "refresh_token": "r"}


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


THREAD = {"id": "t1", "messages": [
    {"id": "m1", "threadId": "t1", "internalDate": "1758600000000", "payload": {
        "mimeType": "multipart/mixed",
        "headers": [{"name": "From", "value": "Frances <frances@example.edu>"},
                    {"name": "To", "value": "me@student.example.edu"},
                    {"name": "Subject", "value": "Re: Clarification on Two-Term Exchange"},
                    {"name": "Date", "value": "Tue, 23 Sep 2026 10:15:00 +1000"}],
        "parts": [{"mimeType": "multipart/alternative", "parts": [
                      {"mimeType": "text/plain", "body": {"data": b64("Yes, two terms are possible.")}},
                      {"mimeType": "text/html", "body": {"data": b64("<p>ignored</p>")}}]},
                  {"mimeType": "application/pdf", "filename": "visa.pdf", "body": {"attachmentId": "a"}}]}}]}


class FakeHttp:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body, timeout_s):
        self.calls.append((method, url, body))
        if url.startswith("https://oauth2"):
            return 200, json.dumps({"access_token": "tok", "expires_in": 3600}).encode()
        if "/threads/t1" in url:
            return 200, json.dumps(THREAD).encode()
        if "/threads?" in url:
            return 200, json.dumps({"threads": [{"id": "t1"}]}).encode()
        return 404, b"{}"


class EmailThreadTest(unittest.TestCase):
    def run_tool(self, args):
        http = FakeHttp()
        r = get_email_thread(args, ReadOnlyGmail(CREDS, http=http), NOW)
        c.validate_tool_response(r)
        return r, http

    def test_thread_by_id_returns_body_time_and_attachments(self):
        r, http = self.run_tool({"thread_id": "t1"})
        self.assertEqual(r["status"], "ok")
        m = r["data"]["threads"][0]["messages"][0]
        self.assertEqual(m["message_id"], "m1")
        self.assertEqual(m["body_text"], "Yes, two terms are possible.")
        self.assertEqual(m["sent_at"], "2026-09-23T10:15:00+10:00")
        self.assertEqual(m["attachments"], ["visa.pdf"])

    def test_only_gets_and_token_is_narrowed_to_gmail(self):
        _, http = self.run_tool({"counterpart": "Frances", "keyword": "Two-Term Exchange", "after": "2026-09-01"})
        methods = [(m, u) for m, u, _ in http.calls]
        self.assertTrue(all(m == "GET" for m, u in methods if not u.startswith("https://oauth2")))
        token_body = parse_qs(http.calls[0][2].decode())
        self.assertEqual(token_body["scope"], [TOKEN_SCOPE])

    def test_search_query(self):
        self.assertEqual(search_query({"counterpart": "Frances", "keyword": "Two-Term Exchange", "after": "2026-09-01"}),
                         '(from:Frances OR to:Frances) "Two-Term Exchange" after:2026/09/01')

    def test_needs_some_selector(self):
        r, _ = self.run_tool({})
        self.assertEqual(r["status"], "unavailable")

    def test_bad_date(self):
        r, _ = self.run_tool({"keyword": "x", "after": "yesterday"})
        self.assertEqual(r["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
