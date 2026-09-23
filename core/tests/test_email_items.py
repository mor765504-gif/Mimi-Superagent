"""Items read from university mail -> tasks and commitments: the latest mail wins,
Moodle stays authoritative, nothing is doubled, changes are only shown."""
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import store as st
from assisthub_core.tools.brief import mail_notices

NOW = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)
TZ = timezone(timedelta(hours=8))


def local(days, hour=23, minute=59):
    return (NOW.astimezone(TZ) + timedelta(days=days)).replace(hour=hour, minute=minute, second=0,
                                                              microsecond=0).isoformat()


def item(kind, title, course="MGW3681", confidence=0.9, for_user="yes", **times):
    return dict({"kind": kind, "title": title, "course": course, "due_at": None, "starts_at": None,
                 "ends_at": None, "location": None, "for_user": for_user, "confidence": confidence,
                 "evidence": "stated in the mail"}, **times)


class EmailItemsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def mail(self, message_id, received_hours_ago, *items):
        received = (NOW - timedelta(hours=received_hours_ago)).isoformat()
        payload = {"subject": "Unit news", "from": "Tutor <t@monash.edu>", "received_at": received,
                   "model": "m", "items": list(items)}
        self.store.ingest(c.make_envelope("gmail", message_id, "email_extract", payload, NOW.isoformat(),
                                          occurred_at=received))

    def sync(self):
        return self.store.command("sync_email_items", {}, NOW)

    def tasks(self):
        return self.store.conn.execute("SELECT title, due_at, origin, status FROM tasks ORDER BY title").fetchall()

    def test_deadline_extension_moves_the_task(self):
        self.mail("m1", 48, item("deadline", "Reflection essay", due_at=local(3)))
        first = self.sync()
        self.assertEqual(first["created"], 1)
        [(title, due, origin, _)] = self.tasks()
        self.assertEqual((title, origin), ("MGW3681 Reflection essay", "email"))
        self.mail("m2", 2, item("deadline", "reflection essay", due_at=local(6)))  # extension, newer mail
        second = self.sync()
        self.assertEqual(second["rescheduled"], 1)
        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(self.tasks()[0][1], datetime.fromisoformat(local(6)).astimezone(timezone.utc).isoformat())
        self.assertEqual(self.sync()["unchanged"], 1)  # a re-run changes nothing

    def test_moodle_is_authoritative_and_weak_items_are_skipped(self):
        moodle = {"title": "Assessment 2: Presentation", "course_external_id": "1",
                  "submission_status": "No submissions have been made yet", "url": "u"}
        self.store.ingest(c.make_envelope("moodle", "a2", "assignment", moodle, NOW.isoformat(),
                                          occurred_at=local(2, 20, 0)))
        self.mail("m1", 5, item("deadline", "Assessment 2 Presentation", due_at=local(2, 21, 0)),
              item("deadline", "Group B quiz", for_user="no", due_at=local(4)),
              item("deadline", "Maybe something", confidence=0.3, due_at=local(4)),
              item("deadline", "Last week's quiz", due_at=local(-3)))
        r = self.sync()
        self.assertEqual((r["created"], r["covered"], r["low_confidence"], r["out_of_range"]), (0, 1, 2, 1))
        self.assertEqual(self.tasks(), [])

    def test_events_become_semi_fixed_and_are_not_doubled(self):
        self.store.command("record_event", {"title": "MGW3681 Tutorial", "starts_at": local(1, 10, 0),
                                            "ends_at": local(1, 12, 0), "request_key": "timetable:x"}, NOW)
        self.mail("m1", 3, item("event", "Tutorial", starts_at=local(1, 10, 0), ends_at=local(1, 12, 0)),
              item("event", "Consultation with lecturer", starts_at=local(2, 15, 0)),
              item("change", "Tutorial moved to room 5-3", starts_at=local(8, 10, 0)))
        r = self.sync()
        self.assertEqual((r["events_created"], r["covered"], r["notices"]), (1, 1, 1))
        row = self.store.conn.execute(
            "SELECT title, kind, source, notes FROM events WHERE source = 'email'").fetchone()
        self.assertEqual(row[:3], ("MGW3681 Consultation with lecturer", "SEMI_FIXED", "email"))
        self.assertIn("时长按 60 分钟估", row[3])
        self.assertEqual(self.sync()["events_created"], 0)
        notices = mail_notices([(p, None) for p in [
            {"subject": "s", "items": [item("change", "Tutorial moved", starts_at=local(8, 10, 0)),
                                       item("cancellation", "Old lecture", starts_at=local(-1, 10, 0))]}]], NOW)
        self.assertEqual([n["title"] for n in notices], ["Tutorial moved"])  # past ones drop out


if __name__ == "__main__":
    unittest.main()
