"""Hermes's Google tools against a fake Google: whole-mailbox search, full reads,
attachments by name, drafts that never send, and sending only on confirmation."""
import base64
import io
import json
import unittest
import zipfile
from urllib.parse import parse_qs, urlparse

from adapters.gcal_projection.google import GoogleApi
from adapters.google_workspace import server, tools

CREDS = {"client_id": "c", "client_secret": "s", "refresh_token": "r"}


def b64(data):
    return base64.urlsafe_b64encode(data if isinstance(data, bytes) else data.encode()).decode().rstrip("=")


def docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:document>" % text)
    return buf.getvalue()


OFFER = {"id": "m1", "threadId": "t1", "internalDate": "1790121600000", "snippet": "Your offer", "labelIds": ["INBOX"],
         "payload": {"mimeType": "multipart/mixed", "headers": [
             {"name": "From", "value": "CUHK Admissions <adm@cuhk.edu.hk>"}, {"name": "Subject", "value": "Offer"},
             {"name": "Message-ID", "value": "<abc@cuhk>"}],
             "parts": [{"mimeType": "text/plain", "body": {"data": b64("Accept by 15 October 2026.")}},
                       {"mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "filename": "timeline.docx", "body": {"attachmentId": "ATT", "size": 100}}]}}


class FakeGoogle:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body, timeout_s):
        self.calls.append((method, url, json.loads(body) if body and method == "POST" and "oauth2" not in url else None))
        if "oauth2" in url:
            return 200, json.dumps({"access_token": "a", "expires_in": 3600}).encode()
        path = urlparse(url).path
        if path.endswith("/messages"):
            return 200, json.dumps({"messages": [{"id": "m1"}], "resultSizeEstimate": 1}).encode()
        if path.endswith("/attachments/ATT"):
            return 200, json.dumps({"data": b64(docx("Registration opens 1 Nov"))}).encode()
        if path.endswith("/messages/m1"):
            return 200, json.dumps(OFFER).encode()
        if path.endswith("/drafts"):
            return 200, json.dumps({"id": "d1"}).encode()
        if path.endswith("/drafts/send"):
            return 200, json.dumps({"id": "sent1", "threadId": "t1"}).encode()
        if path.endswith("/files"):
            return 200, json.dumps({"files": [{"id": "f1", "name": "Plan"}]}).encode()
        if path.endswith("/files/f1"):
            return 200, json.dumps({"id": "f1", "name": "Plan", "mimeType": "application/vnd.google-apps.document"}).encode()
        if path.endswith("/files/f1/export"):
            return 200, "Yonsei exchange: apply by 30 Nov".encode()
        if path.endswith("/calendarList"):
            return 200, json.dumps({"items": [{"id": "primary", "summary": "Me"},
                                              {"id": "x@group", "summary": "Secretary"}]}).encode()
        if "/events" in path:
            cal = "Me" if "primary" in path else "Sec"
            return 200, json.dumps({"items": [{"summary": cal, "start": {"dateTime": "2026-09-2%dT10:00:00+08:00"
                                                                         % (5 if cal == "Me" else 4)}}]}).encode()
        raise AssertionError(url)


class ToolsTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGoogle()
        self.api = GoogleApi(CREDS, http=self.fake)

    def test_search_is_the_whole_mailbox_and_read_is_full(self):
        found = tools.gmail_search(self.api, "cuhk")
        self.assertEqual(found["messages"][0]["from"], "CUHK Admissions <adm@cuhk.edu.hk>")
        listed = parse_qs(urlparse(self.fake.calls[1][1]).query)
        self.assertEqual(listed["q"], ["cuhk"])  # no sender or label restriction added
        mail = tools.gmail_read(self.api, "m1")
        self.assertEqual(mail["body"], "Accept by 15 October 2026.")
        self.assertEqual(mail["attachments"][0]["filename"], "timeline.docx")
        self.assertEqual(tools.gmail_attachment(self.api, "m1", "timeline.docx")["text"], "Registration opens 1 Nov")

    def test_drafts_never_send_and_send_needs_confirmation(self):
        draft = tools.gmail_draft(self.api, "adm@cuhk.edu.hk", None, "I accept.", reply_to_message_id="m1")
        self.assertEqual((draft["draft_id"], draft["sent"], draft["subject"]), ("d1", False, "Re: Offer"))
        payload = [c[2] for c in self.fake.calls if c[1].endswith("/drafts")][0]
        raw = base64.urlsafe_b64decode(payload["message"]["raw"] + "==").decode()
        self.assertIn("In-Reply-To: <abc@cuhk>", raw)
        self.assertEqual(payload["message"]["threadId"], "t1")
        self.assertEqual(tools.gmail_send_draft(self.api, "d1")["reason"], "needs_user_confirmation")
        self.assertFalse(any(c[1].endswith("/drafts/send") for c in self.fake.calls))
        self.assertTrue(tools.gmail_send_draft(self.api, "d1", user_confirmed=True)["sent"])
        self.assertFalse(tools.gmail_modify(self.api, ["m1"], add_labels=["TRASH"])["applied"])

    def test_drive_and_every_calendar(self):
        self.assertEqual(tools.drive_read(self.api, "f1")["text"], "Yonsei exchange: apply by 30 Nov")
        events = tools.calendar_events(self.api)
        self.assertEqual([e["calendar"] for e in events["events"]], ["Secretary", "Me"])  # sorted by start


class ServerTest(unittest.TestCase):
    def test_tools_list_and_call(self):
        fake = FakeGoogle()
        api = GoogleApi(CREDS, http=fake)
        listed = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, lambda: api)
        self.assertIn("gmail_search", [t["name"] for t in listed["result"]["tools"]])
        called = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "gmail_read", "arguments": {"message_id": "m1"}}}, lambda: api)
        self.assertIn("15 October", called["result"]["content"][0]["text"])
        bad = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "gmail_read", "arguments": {}}}, lambda: api)
        self.assertTrue(bad["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
