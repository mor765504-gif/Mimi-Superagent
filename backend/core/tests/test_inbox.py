from core.tests.authority_fixture import trusted_tools
"""Mail and Drive in the brief and get_inbox: what counts as worth showing, and that
Core says 'unknown' rather than 'nothing' when the readers have never run."""
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import store as st
from assisthub_core.tools import registry
from assisthub_core.tools.brief import drive_section, mail_section

NOW = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)


def at(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat()


def email(subject, hours_ago, labels=("INBOX", "UNREAD"), sender="Tutor"):
    return ({"from": {"name": sender, "address": "t@example.edu"}, "subject": subject, "snippet": "hi",
             "labels": list(labels), "thread_id": "t"}, at(hours_ago))


def thread(subject, hours_ago, last_from_me=True):
    return ({"subject": subject, "to": {"name": "Prof", "address": "p@x"}, "last_from_me": last_from_me,
             "last_at": at(hours_ago), "messages": 1}, at(hours_ago))


def drive_file(name, hours_ago, by_me=False, shared_hours_ago=None):
    return ({"name": name, "link": "https://d/" + name, "modified_at": at(hours_ago), "modified_by": "Alex",
             "modified_by_me": by_me, "shared_with_me_at": at(shared_hours_ago) if shared_hours_ago else None},
            at(hours_ago))


class MailSectionTest(unittest.TestCase):
    def test_what_is_listed(self):
        rows = [email("old", 60), email("read", 2, labels=("INBOX",)), email("archived", 2, labels=("UNREAD",)),
                email("promo", 3, labels=("INBOX", "UNREAD", "CATEGORY_PROMOTIONS")),
                email("normal", 1), email("vip", 5, labels=("INBOX", "UNREAD", "IMPORTANT"))]
        threads = [thread("fresh", 10), thread("waiting", 72), thread("answered", 72, last_from_me=False),
                   thread("ancient", 24 * 20)]
        s = mail_section(rows, threads, NOW)
        self.assertEqual([m["subject"] for m in s["unread"]], ["vip", "normal"])  # important first
        self.assertEqual(s["bulk_unread"], 1)
        self.assertEqual([t["subject"] for t in s["no_reply"]], ["waiting"])
        self.assertEqual(s["status"], "ok")

    def test_never_read_is_unknown_not_empty(self):
        self.assertEqual(mail_section([], [], NOW)["status"], "unknown")
        self.assertEqual(mail_section([email("read", 2, labels=("INBOX",))], [], NOW)["status"], "empty")
        self.assertEqual(mail_section(None, [], NOW)["status"], "unavailable")


class DriveSectionTest(unittest.TestCase):
    def test_changes_by_others_and_new_shares(self):
        rows = [drive_file("mine", 1, by_me=True), drive_file("theirs", 2), drive_file("stale", 40),
                drive_file("shared", 40, shared_hours_ago=3)]
        s = drive_section(rows, NOW)
        self.assertEqual([f["name"] for f in s["items"]], ["theirs", "shared"])
        self.assertTrue(s["items"][1]["newly_shared"])
        self.assertEqual(drive_section([], NOW)["status"], "unknown")
        self.assertEqual(drive_section([drive_file("mine", 1, by_me=True)], NOW)["status"], "empty")


class GetInboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def ctx(self):
        db = self.tmp / "core.db"
        return registry.ToolContext(reader=lambda: st.open_reader(db), env={}, now=lambda: NOW, **trusted_tools())

    def test_latest_version_wins_and_brief_carries_both_sections(self):
        empty = registry.call_tool("get_inbox", {}, self.ctx())
        c.validate_tool_response(empty)
        self.assertEqual(empty["status"], "unknown")
        payload, when = email("reply needed", 2)
        self.store.ingest(c.make_envelope("gmail", "m1", "email", payload, NOW.isoformat(), occurred_at=when))
        read = dict(payload, labels=["INBOX"])  # the user read it: a new version of the same message
        self.store.ingest(c.make_envelope("gmail", "m1", "email", read, NOW.isoformat(), occurred_at=when))
        payload, when = drive_file("notes", 1)
        self.store.ingest(c.make_envelope("drive", "f1", "file", payload, NOW.isoformat(), occurred_at=when))
        r = registry.call_tool("get_inbox", {}, self.ctx())
        c.validate_tool_response(r)
        self.assertEqual(r["data"]["mail"]["unread"], [])
        self.assertEqual([f["name"] for f in r["data"]["drive"]["items"]], ["notes"])
        brief = registry.call_tool("get_brief", {}, self.ctx())
        c.validate_tool_response(brief)
        self.assertIn("mail", brief["data"])
        self.assertEqual(brief["data"]["drive"]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
