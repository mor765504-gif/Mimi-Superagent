from core.tests.authority_fixture import client_for
"""Task state: command semantics, v2 -> v3 migration keeping existing data, rollback on
bad input, and the record -> list -> complete loop through a real Core socket."""
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import store as st
from assisthub_core import tasks

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)  # 09:00 UTC+8
SCHEMA_DIR = Path(st.__file__).resolve().parent


class TasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def cmd(self, name, minutes=0, **args):
        return self.store.command(name, args, NOW + timedelta(minutes=minutes))

    def groups(self, minutes=0):
        return tasks.open_tasks(self.store.conn, NOW + timedelta(minutes=minutes))

    def test_due_parsing(self):
        self.assertEqual(tasks.parse_due("2026-09-25"), ("2026-09-25", "date"))
        self.assertEqual(tasks.parse_due("2026-09-25T17:00:00+08:00"), ("2026-09-25T09:00:00+00:00", "datetime"))
        self.assertEqual(tasks.parse_due(None), (None, None))
        with self.assertRaises(tasks.TaskInputError):
            tasks.parse_due("2026-09-25T17:00:00")  # naive: rejected, not guessed

    def test_record_is_idempotent(self):
        first = self.cmd("record_task", title="交报告", due="2026-09-25", request_key="k1")
        self.assertTrue(first["applied"])
        again = self.cmd("record_task", title="交报告", due="2026-09-25", request_key="k1")
        self.assertEqual((again["applied"], again["reason"]), (False, "already_recorded"))
        # a retried call without a key inside the window is the same task
        self.cmd("record_task", title="买牛奶")
        dup = self.cmd("record_task", 5, title="买牛奶")
        self.assertEqual(dup["reason"], "duplicate_within_window")
        later = self.cmd("record_task", 30, title="买牛奶")
        self.assertTrue(later["applied"])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 3)

    def test_complete_refusals_are_receipts_not_errors(self):
        t = self.cmd("record_task", title="A")["task"]
        self.assertEqual(self.cmd("complete_task", task_id="nope")["reason"], "not_found")
        self.assertEqual(self.cmd("complete_task", task_id=t["task_id"], expected_version=9)["reason"],
                         "version_conflict")
        done = self.cmd("complete_task", task_id=t["task_id"], expected_version=1)
        self.assertEqual((done["applied"], done["task"]["status"], done["task"]["version"]), (True, "done", 2))
        self.assertEqual(self.cmd("complete_task", task_id=t["task_id"])["reason"], "already_done")
        events = self.store.conn.execute("SELECT command, version FROM task_events ORDER BY id").fetchall()
        self.assertEqual([tuple(e) for e in events], [("record_task", 1), ("complete_task", 2)])

    def test_grouping_snooze_and_reschedule(self):
        overdue = self.cmd("record_task", title="overdue", due="2026-09-22T12:00:00+08:00")["task"]
        self.cmd("record_task", title="today", due="2026-09-23")  # date-only: due end of local day
        self.cmd("record_task", title="later", due="2026-09-30")
        self.cmd("record_task", title="someday")
        g = self.groups()
        self.assertEqual([[t["title"] for t in g[k]] for k in ("overdue", "today", "upcoming", "undated")],
                         [["overdue"], ["today"], ["later"], ["someday"]])
        self.assertTrue(self.cmd("snooze", task_id=overdue["task_id"], until="2026-09-24")["applied"])
        self.assertEqual([t["title"] for t in self.groups()["snoozed"]], ["overdue"])
        self.assertEqual(self.groups(minutes=24 * 60)["overdue"][0]["title"], "overdue")  # back after the snooze
        moved = self.cmd("reschedule_task", task_id=overdue["task_id"], due=None)
        self.assertEqual((moved["task"]["due_at"], moved["task"]["due_kind"]), (None, None))

    def test_update_task_sets_what_planning_needs(self):
        t = self.cmd("record_task", title="写论文")["task"]
        updated = self.cmd("update_task", task_id=t["task_id"], estimate_minutes=180, kind="SEMI_FIXED",
                           earliest_start="2026-09-24")
        self.assertTrue(updated["applied"])
        self.assertEqual((updated["task"]["estimate_minutes"], updated["task"]["kind"], updated["task"]["version"]),
                         (180, "SEMI_FIXED", 2))
        self.assertTrue(updated["task"]["earliest_start"].startswith("2026-09-23T16:00"))  # 00:00 +08
        # only the named fields change
        again = self.cmd("update_task", task_id=t["task_id"], notes="先写方法部分")
        self.assertEqual((again["task"]["estimate_minutes"], again["task"]["notes"]), (180, "先写方法部分"))
        for bad in ({"estimate_minutes": 0}, {"kind": "WHENEVER"}, {}):
            with self.assertRaises(tasks.TaskInputError):
                self.cmd("update_task", task_id=t["task_id"], **bad)
        self.cmd("complete_task", task_id=t["task_id"])
        self.assertEqual(self.cmd("update_task", task_id=t["task_id"], estimate_minutes=30)["reason"], "not_open")

    def test_bad_input_rolls_back_whole_command(self):
        with self.assertRaises(tasks.TaskInputError):
            self.cmd("record_task", title="x", due="next friday")
        with self.assertRaises(tasks.TaskInputError):
            self.cmd("record_task", title="   ")
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM task_events").fetchone()[0], 0)


class MigrationTest(unittest.TestCase):
    def test_v2_database_with_data_migrates_to_v3_intact(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            db = tmp / "core.db"
            conn = sqlite3.connect(db)
            conn.executescript((SCHEMA_DIR / "schema_v1.sql").read_text())
            conn.executescript((SCHEMA_DIR / "schema_v2.sql").read_text())
            conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '2')")
            conn.execute("INSERT INTO component_health VALUES ('core', NULL, 'healthy', 'ok', NULL, ?, ?)",
                         (NOW.isoformat(), NOW.isoformat()))
            conn.commit()
            conn.close()
            s = st.Store(db, tmp / "blobs")
            try:
                version = s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
                self.assertEqual(version, str(c.SCHEMA_VERSION))
                self.assertEqual(s.conn.execute("SELECT COUNT(*) FROM component_health").fetchone()[0], 1)
                self.assertTrue(s.command("record_task", {"title": "after migration"}, NOW)["applied"])
            finally:
                s.close()
        finally:
            shutil.rmtree(tmp)


class CoreSocketTaskLoopTest(unittest.TestCase):
    def test_record_list_complete_over_socket(self):
        from assisthub_core import server as srv
        from assisthub_core.core_protocol import CoreClient

        tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        server = srv.CoreServer(tmp / "core.db", tmp / "blobs", tmp / "core.sock")
        server.start()
        try:
            client = client_for(server)
            r = client.tool("record_task", {"title": "周五交报告", "due": "2026-09-25T17:00:00+08:00"})
            self.assertEqual(r["status"], "ok")
            self.assertTrue(r["data"]["applied"])
            task_id = r["data"]["task"]["task_id"]
            listed = client.tool("get_tasks")
            self.assertIn(task_id, [t["task_id"] for k in ("overdue", "today", "upcoming", "undated")
                                    for t in listed["data"][k]])
            bad = client.tool("record_task", {"title": "x", "due": "2026-09-25T17:00:00"})
            self.assertEqual(bad["status"], "unavailable")
            self.assertTrue(bad["error"].startswith("bad_request"))
            done = client.tool("complete_task", {"task_id": task_id})
            self.assertTrue(done["data"]["applied"])
            self.assertEqual(client.tool("get_tasks")["status"], "empty")
        finally:
            server.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
