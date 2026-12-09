"""Gmail and Drive readers against a fake Google: mapping, read-only calls, and one
failing source not stopping the other."""
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from assisthub_core import contracts as c

from adapters.gcal_projection.google import GoogleApi
from adapters.google_sources import cli, drive, gmail

NOW = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)
CREDS = {"client_id": "c", "client_secret": "s", "refresh_token": "r"}


def header(name, value):
    return {"name": name, "value": value}


MESSAGE = {"id": "m1", "threadId": "t1", "internalDate": "1790121600000", "snippet": "x" * 500,
           "labelIds": ["INBOX", "UNREAD", "Label_42"],
           "payload": {"headers": [header("From", "Tutor Name <Tutor@example.edu>"), header("Subject", "Quiz")]}}
THREAD_WAITING = {"id": "t2", "messages": [
    {"id": "a", "internalDate": "1790000000000", "labelIds": ["SENT"],
     "payload": {"headers": [header("Subject", "Extension?"), header("To", "Prof <p@x.edu>")]}}]}
THREAD_ANSWERED = {"id": "t3", "messages": [
    {"id": "b", "internalDate": "1790000000000", "labelIds": ["SENT"],
     "payload": {"headers": [header("Subject", "Q"), header("To", "p@x.edu")]}},
    {"id": "c", "internalDate": "1790100000000", "labelIds": ["INBOX"], "payload": {"headers": []}}]}
THREAD_NOT_MINE = {"id": "t4", "messages": [{"id": "d", "internalDate": "1", "labelIds": ["INBOX"]}]}
FILE = {"id": "f1", "name": "Group report", "mimeType": "application/vnd.google-apps.document",
        "webViewLink": "https://docs/f1", "modifiedTime": "2026-09-22T20:00:00.000Z",
        "lastModifyingUser": {"displayName": "Alex", "me": False}, "owners": [{"displayName": "Alex"}]}


class FakeGoogle:
    def __init__(self, fail_drive=False):
        self.calls, self.fail_drive = [], fail_drive

    def __call__(self, method, url, headers, body, timeout_s):
        self.calls.append((method, url))
        if "oauth2" in url:
            return 200, json.dumps({"access_token": "a", "expires_in": 3600}).encode()
        path = urlparse(url).path
        if "drive" in url:
            if self.fail_drive:
                return 403, json.dumps({"error": {"message": "Drive API disabled"}}).encode()
            return 200, json.dumps({"files": [FILE]}).encode()
        if path.endswith("/profile"):
            return 200, json.dumps({"emailAddress": "fixture@example.edu", "historyId": "1"}).encode()
        if path.endswith("/messages"):
            return 200, json.dumps({"messages": [{"id": "m1"}]}).encode()
        if path.endswith("/messages/m1"):
            return 200, json.dumps(MESSAGE).encode()
        if path.endswith("/threads"):
            return 200, json.dumps({"threads": [{"id": "t2"}, {"id": "t3"}, {"id": "t4"}]}).encode()
        thread = {"t2": THREAD_WAITING, "t3": THREAD_ANSWERED, "t4": THREAD_NOT_MINE}[path.rsplit("/", 1)[1]]
        return 200, json.dumps(thread).encode()


class FakeCore:
    def __init__(self):
        self.seen = {}

    def ingest(self, envelope):
        c.validate_envelope(envelope)
        key = envelope["idempotency_key"]
        status = "duplicate" if self.seen.get(key) == envelope["content_hash"] else "accepted"
        self.seen[key] = envelope["content_hash"]
        return {"status": status}


class ReadersTest(unittest.TestCase):
    def test_gmail_mapping(self):
        fake = FakeGoogle()
        envelopes = gmail.read(GoogleApi(CREDS, http=fake), NOW.isoformat())
        by_kind = {}
        for e in envelopes:
            by_kind.setdefault(e["kind"], []).append(e)
        mail = by_kind["email"][0]["payload"]
        self.assertEqual(mail["from"], {"name": "Tutor Name", "address": "tutor@example.edu"})
        self.assertEqual(mail["labels"], ["INBOX", "UNREAD"])  # user labels dropped
        self.assertEqual(len(mail["snippet"]), gmail.SNIPPET_CHARS)
        threads = {e["source_event_id"].rsplit(":", 2)[-2] + ":" + e["source_event_id"].rsplit(":", 1)[-1]: e["payload"] for e in by_kind["sent_thread"]}
        self.assertEqual(set(threads), {"thread:t2", "thread:t3"})  # t4 has nothing from the user
        self.assertTrue(threads["thread:t2"]["last_from_me"])
        self.assertFalse(threads["thread:t3"]["last_from_me"])
        self.assertEqual(threads["thread:t2"]["to"]["name"], "Prof")
        # read-only: every Google call except the token refresh is a GET
        self.assertTrue(all(m == "GET" for m, u in fake.calls if "oauth2" not in u))
        detail = [u for m, u in fake.calls if u.endswith("format=metadata&metadataHeaders=From&metadataHeaders=Subject"
                                                         "&metadataHeaders=Date")]
        self.assertEqual(len(detail), 1)

    def test_drive_mapping_and_query(self):
        fake = FakeGoogle()
        [envelope] = drive.read(GoogleApi(CREDS, http=fake), NOW, NOW.isoformat())
        self.assertEqual((envelope["source"], envelope["kind"]), ("drive", "file"))
        self.assertEqual(envelope["payload"]["modified_by"], "Alex")
        self.assertFalse(envelope["payload"]["modified_by_me"])
        query = parse_qs(urlparse([u for m, u in fake.calls if "drive" in u][0]).query)
        self.assertEqual(query["q"], ["modifiedTime > '2026-09-20T00:00:00' and trashed = false"])


class RunTest(unittest.TestCase):
    def test_rerun_is_duplicates_and_one_failure_is_isolated(self):
        core = FakeCore()
        first = cli.run(GoogleApi(CREDS, http=FakeGoogle()), core, NOW)
        self.assertEqual(first["gmail"], {"read": 3, "accepted": 3, "ok": True})
        again = cli.run(GoogleApi(CREDS, http=FakeGoogle()), core, NOW)
        self.assertEqual(again["gmail"], {"read": 3, "duplicate": 3, "ok": True})
        broken = cli.run(GoogleApi(CREDS, http=FakeGoogle(fail_drive=True)), core, NOW)
        self.assertFalse(broken["drive"]["ok"])
        self.assertIn("Drive API disabled", broken["drive"]["error"])
        self.assertTrue(broken["gmail"]["ok"])

    def test_dry_run_sends_nothing(self):
        report = cli.run(GoogleApi(CREDS, http=FakeGoogle()), None, NOW, dry_run=True)
        self.assertEqual(report["drive"], {"read": 1, "ok": True})


if __name__ == "__main__":
    unittest.main()
