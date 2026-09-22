"""Moodle assignments -> tasks: idempotent, follows the source, never resurrects."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import projections, store as st, tasks

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")
        self.version = {}

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def assignment(self, key="moodle:1", title="A1", days=5, status="No submissions have been made yet"):
        version = self.version.get(key, 0) + 1
        self.version[key] = version
        due = (NOW + timedelta(days=days)).isoformat() if days is not None else None
        self.store.conn.execute(
            "INSERT INTO source_events (idempotency_key, version, source, source_event_id, kind, content_hash, "
            "occurred_at, observed_at, ingested_at, payload_json) "
            "VALUES (?, ?, 'moodle', ?, 'assignment', ?, ?, ?, ?, ?)",
            (key, version, key, "%s-%d" % (key, version), due, NOW.isoformat(), NOW.isoformat(),
             json.dumps({"title": title, "submission_status": status, "url": "https://moodle.invalid"})))
        self.store.conn.commit()

    def sync(self, minutes=0):
        return self.store.command("sync_source_tasks", {}, NOW + timedelta(minutes=minutes))

    def rows(self):
        return [dict(zip(("title", "status", "due_at", "origin", "notes"), r)) for r in self.store.conn.execute(
            "SELECT title, status, due_at, origin, notes FROM tasks ORDER BY created_at")]

    def test_creates_once_and_is_idempotent(self):
        self.assignment()
        self.assertEqual(self.sync()["created"], 1)
        self.assertEqual(self.sync(1), {"applied": True, "reason": None, "created": 0, "rescheduled": 0,
                                        "completed": 0, "unchanged": 1})
        row = self.rows()[0]
        self.assertEqual((row["title"], row["status"], row["origin"]), ("A1", "open", "moodle"))

    def test_follows_the_due_date_and_the_submission(self):
        self.assignment()
        self.sync()
        self.assignment(days=9)  # Moodle moved the deadline
        self.assertEqual(self.sync(1)["rescheduled"], 1)
        self.assertEqual(self.rows()[0]["due_at"], (NOW + timedelta(days=9)).astimezone(timezone.utc).isoformat())
        self.assignment(status="Submitted for grading")
        self.assertEqual(self.sync(2)["completed"], 1)
        row = self.rows()[0]
        self.assertEqual(row["status"], "done")
        self.assertIn("Moodle 显示已提交", row["notes"])

    def test_never_resurrects_what_the_user_closed(self):
        self.assignment()
        self.sync()
        task_id = self.store.conn.execute("SELECT task_id FROM tasks").fetchone()[0]
        self.store.command("complete_task", {"task_id": task_id}, NOW)
        self.assignment()  # still unsubmitted in Moodle
        self.assertEqual(self.sync(1)["created"], 0)
        self.assertEqual([r["status"] for r in self.rows()], ["done"])

    def test_far_future_and_manual_tasks_are_left_alone(self):
        self.assignment(key="moodle:2", title="期末", days=200)
        self.store.command("record_task", {"title": "我自己记的"}, NOW)
        summary = self.sync()
        self.assertEqual((summary["created"], summary["unchanged"]), (0, 1))
        self.assertEqual([r["title"] for r in self.rows()], ["我自己记的"])

    def test_planning_uses_projected_tasks(self):
        self.assignment(title="写报告", days=3)
        self.sync()
        self.store.conn.execute("UPDATE tasks SET estimate_minutes = 90 WHERE origin = 'moodle'")
        self.store.conn.commit()
        plan = self.store.command("plan_schedule", {"horizon_days": 3}, NOW)
        self.assertEqual(plan["blocks_made"], 1)
        title = self.store.conn.execute("SELECT title FROM events WHERE kind='WORK_BLOCK'").fetchone()[0]
        self.assertEqual(title, "写报告")


if __name__ == "__main__":
    unittest.main()
