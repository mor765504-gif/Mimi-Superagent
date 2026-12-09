from core.tests.authority_fixture import client_for
"""Waiting items: status semantics (received is not done), refusal receipts, grouping,
the v3 -> v4 migration with existing data, and the loop over a real Core socket."""
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import store as st
from assisthub_core import tasks, waiting

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)  # 09:00 UTC+8
SCHEMA_DIR = Path(st.__file__).resolve().parent


class WaitingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def cmd(self, name, minutes=0, **args):
        return self.store.command(name, args, NOW + timedelta(minutes=minutes))

    def groups(self, minutes=0):
        return waiting.open_waiting(self.store.conn, NOW + timedelta(minutes=minutes))

    def test_a_reply_does_not_close_the_item(self):
        item = self.cmd("record_waiting", subject="导师确认选题", counterparty="导师",
                        channel="email", expect_by="2026-09-25")["waiting"]
        self.assertEqual(item["status"], "waiting")
        got = self.cmd("update_waiting", waiting_id=item["waiting_id"], status="received", note="回了但没给时间")
        self.assertEqual((got["applied"], got["waiting"]["status"], got["waiting"]["closed_at"]),
                         (True, "received", None))
        self.assertIn("没给时间", got["waiting"]["notes"])
        still = self.cmd("update_waiting", waiting_id=item["waiting_id"], status="needs_more")
        self.assertEqual(still["waiting"]["status"], "needs_more")
        self.assertIn(item["waiting_id"], [i["waiting_id"] for g in self.groups().values() for i in g])
        done = self.cmd("update_waiting", waiting_id=item["waiting_id"], status="done")
        self.assertIsNotNone(done["waiting"]["closed_at"])
        self.assertEqual(sum(len(g) for g in self.groups().values()), 0)

    def test_refusals_are_receipts(self):
        item = self.cmd("record_waiting", subject="A")["waiting"]
        self.assertEqual(self.cmd("update_waiting", waiting_id="nope", status="done")["reason"], "not_found")
        self.assertEqual(self.cmd("update_waiting", waiting_id=item["waiting_id"], status="done",
                                  expected_version=7)["reason"], "version_conflict")
        self.assertEqual(self.cmd("update_waiting", waiting_id=item["waiting_id"],
                                  status="waiting")["reason"], "already_in_that_status")
        with self.assertRaises(tasks.TaskInputError):
            self.cmd("update_waiting", waiting_id=item["waiting_id"], status="finished")
        with self.assertRaises(tasks.TaskInputError):
            self.cmd("record_waiting", subject="  ")

    def test_idempotent_recording(self):
        first = self.cmd("record_waiting", subject="成绩复核", request_key="w1")
        self.assertTrue(first["applied"])
        self.assertEqual(self.cmd("record_waiting", subject="成绩复核", request_key="w1")["reason"],
                         "already_recorded")
        self.cmd("record_waiting", subject="退款")
        self.assertEqual(self.cmd("record_waiting", 5, subject="退款")["reason"], "duplicate_within_window")
        self.assertTrue(self.cmd("record_waiting", 30, subject="退款")["applied"])

    def test_grouping_overdue_and_quiet(self):
        self.cmd("record_waiting", subject="逾期的", expect_by="2026-09-22")
        self.cmd("record_waiting", subject="还在等", expect_by="2026-10-30")
        old = self.cmd("record_waiting", -60 * 24 * 9, subject="没动静的")["waiting"]
        g = self.groups()
        self.assertEqual([i["subject"] for i in g["overdue"]], ["逾期的"])
        self.assertEqual([i["subject"] for i in g["quiet"]], ["没动静的"])
        self.assertEqual([i["subject"] for i in g["waiting"]], ["还在等"])
        # any movement takes it out of "quiet"
        self.cmd("update_waiting", waiting_id=old["waiting_id"], status="needs_more", note="催过了")
        self.assertEqual(self.groups()["quiet"], [])
        self.assertEqual([i["subject"] for i in self.groups()["needs_more"]], ["没动静的"])


class MigrationTest(unittest.TestCase):
    def test_v3_database_with_data_migrates_to_v4_intact(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            db = tmp / "core.db"
            conn = sqlite3.connect(db)
            for version in (1, 2, 3):
                conn.executescript((SCHEMA_DIR / ("schema_v%d.sql" % version)).read_text())
            conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '3')")
            conn.execute("INSERT INTO tasks (task_id, title, status, origin, version, created_at, updated_at) "
                         "VALUES ('t1', 'kept', 'open', 'manual', 1, ?, ?)", (NOW.isoformat(), NOW.isoformat()))
            conn.commit()
            conn.close()
            s = st.Store(db, tmp / "blobs")
            try:
                self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'")
                                 .fetchone()[0], str(c.SCHEMA_VERSION))
                self.assertEqual(s.conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)
                self.assertTrue(s.command("record_waiting", {"subject": "after migration"}, NOW)["applied"])
            finally:
                s.close()
        finally:
            shutil.rmtree(tmp)


class CoreSocketWaitingTest(unittest.TestCase):
    """The loop over a real Core socket, under a controlled clock. On the tool path Core reads
    time only through ToolContext.now, which the server builds per call; the test injects its
    clock there instead of comparing a fixed date literal against the wall clock."""

    def setUp(self):
        from assisthub_core import server as srv
        from assisthub_core.core_protocol import CoreClient
        from assisthub_core.tools import registry

        self.clock = [NOW]
        real_context = registry.ToolContext
        patcher = mock.patch.object(registry, "ToolContext", lambda *a, **kw: real_context(
            *a, **{**kw, "now": lambda: self.clock[0]}))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.server = srv.CoreServer(self.tmp / "core.db", self.tmp / "blobs", self.tmp / "core.sock")
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = client_for(self.server)

    def at(self, when):
        self.clock[0] = when

    def test_record_list_update_over_socket(self):
        client = self.client
        self.assertEqual(client.tool("get_waiting")["status"], "empty")
        r = client.tool("record_waiting", {"subject": "等系里回邮件", "counterparty": "系办",
                                           "expect_by": (NOW + timedelta(days=2)).date().isoformat()})
        self.assertTrue(r["data"]["applied"])
        wid = r["data"]["waiting"]["waiting_id"]
        listed = client.tool("get_waiting")
        self.assertEqual([i["subject"] for i in listed["data"]["waiting"]], ["等系里回邮件"])
        bad = client.tool("update_waiting", {"waiting_id": wid, "status": "nope"})
        self.assertEqual(bad["status"], "unavailable")
        self.assertTrue(bad["error"].startswith("bad_request"))
        done = client.tool("update_waiting", {"waiting_id": wid, "status": "done", "note": "收到了"})
        self.assertTrue(done["data"]["applied"])
        self.assertEqual(client.tool("get_waiting")["status"], "empty")

    def test_socket_waiting_uses_controlled_clock(self):
        # A date-only expect_by is due at the end of that day in UTC+8, i.e. 15:59:59Z.
        deadline_end = datetime(2026, 9, 30, 15, 59, 59, tzinfo=timezone.utc)
        self.at(deadline_end - timedelta(days=1))
        r = self.client.tool("record_waiting", {"subject": "等系里回邮件", "counterparty": "系办",
                                                "expect_by": "2026-09-30"})
        self.assertEqual(r["as_of"], (deadline_end - timedelta(days=1)).isoformat())  # server used our clock

        def groups():
            data = self.client.tool("get_waiting")["data"]
            return {name: [i["subject"] for i in items] for name, items in data.items() if items}

        self.at(deadline_end)  # 23:59:59 local on the due day: still waiting, though UTC is earlier
        self.assertEqual(groups(), {"waiting": ["等系里回邮件"]})
        self.at(deadline_end + timedelta(seconds=1))  # 00:00:00 local on 10-01: overdue
        self.assertEqual(groups(), {"overdue": ["等系里回邮件"]})
        self.assertEqual(self.client.tool("get_waiting")["pending_count"], 1)


if __name__ == "__main__":
    unittest.main()
