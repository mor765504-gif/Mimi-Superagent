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
        payload = {"subject": "Unit news", "from": "Tutor <t@example.edu>", "received_at": received,
                   "model": "m", "items": list(items)}
        self.store.ingest(c.make_envelope("gmail", message_id, "email_extract", payload, NOW.isoformat(),
                                          occurred_at=received))

    def sync(self):
        return self.store.command("sync_email_items", {}, NOW)

    def tasks(self):
        return self.store.conn.execute("SELECT title, due_at, origin, status FROM tasks ORDER BY title").fetchall()

    def test_deadline_extension_is_review_only_with_actual_source_identity(self):
        self.mail("m1", 3, item("deadline", "reflection essay", due_at=local(3)))
        self.assertEqual(self.sync()["created"], 1)
        original = self.store.conn.execute("SELECT task_id,due_at,version FROM tasks").fetchone()
        self.mail("m2", 2, item("deadline", "reflection essay", due_at=local(6)))
        result = self.sync()
        self.assertEqual(result["rescheduled"], 0)
        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(self.store.conn.execute("SELECT task_id,due_at,version FROM tasks").fetchone()[:], original[:])
        [candidate] = result["review"]
        source = self.store.conn.execute("SELECT source,idempotency_key,version,content_hash FROM source_events WHERE source_event_id='m2'").fetchone()
        self.assertEqual(candidate["observation_ref"], dict(zip(("source", "idempotency_key", "version", "content_hash"), source)))
        self.assertEqual(candidate["task_id"], original[0])
        self.assertEqual(candidate["expected_version"], original[2])
        self.assertEqual(candidate["current_due"], original[1])
        self.assertEqual(candidate["proposed_due"], datetime.fromisoformat(local(6)).astimezone(timezone.utc).isoformat())
        self.assertEqual(self.sync()["review"], result["review"])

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

    def test_unsure_returns_confirm_notice_without_projection(self):
        uncertain = item("event", "Online exchange briefing", starts_at=local(2, 15, 0),
                         ends_at=local(2, 16, 0), for_user="unsure")
        self.mail("mail-42", 3, uncertain)
        result = self.sync()
        self.assertEqual(result["events_created"], 0)
        self.assertEqual(result["notices"], 1)
        self.assertEqual(result["confirm"], [{"kind": "confirm", "title": uncertain["title"],
                                               "when": uncertain["starts_at"],
                                               "evidence": uncertain["evidence"],
                                               "subject": "Unit news", "mail_id": "mail-42"}])
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM events WHERE source='email'").fetchone()[0], 0)
        self.assertEqual(self.sync()["confirm"], result["confirm"])

    def test_unsure_deadline_change_and_past_never_project(self):
        self.mail("mail-43", 2,
                  item("deadline", "Uncertain due", for_user="unsure", confidence=0.2, due_at=local(2)),
                  item("change", "Uncertain move", for_user="unsure", starts_at=local(3, 10, 0)),
                  item("event", "Uncertain past", for_user="unsure", starts_at=local(-1, 10, 0)),
                  item("deadline", "Not mine", for_user="no", due_at=local(2)),
                  item("change", "Known move", starts_at=local(4, 10, 0)))
        result = self.sync()
        self.assertEqual((result["created"], result["events_created"], result["notices"]), (0, 0, 3))
        self.assertEqual([n["title"] for n in result["confirm"]], ["Uncertain due", "Uncertain move"])
        self.assertEqual(self.tasks(), [])

    def test_missing_audience_cannot_be_projected(self):
        unknown = item("event", "Missing audience", starts_at=local(2, 10, 0))
        del unknown["for_user"]
        self.mail("missing-audience", 2, unknown)
        result = self.sync()
        self.assertEqual(result["events_created"], 0)
        self.assertEqual(result["confirm"][0]["mail_id"], "missing-audience")


if __name__ == "__main__":
    unittest.main()
