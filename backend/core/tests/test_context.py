from core.tests.authority_fixture import trusted_tools
"""Context registry: one row per subject, request_key replay, close keeps history, the v6 ->
v7 migration with existing data, and the tools through the registry."""
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core import context
from assisthub_core import contracts as c
from assisthub_core import store as st
from assisthub_core.tasks import TaskInputError
from assisthub_core.tools import registry

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)
SCHEMA_DIR = Path(st.__file__).resolve().parent


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = st.Store(self.tmp / "core.db", self.tmp / "blobs")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def cmd(self, name, minutes=0, **args):
        return self.store.command(name, args, NOW + timedelta(minutes=minutes))

    def history(self, context_id):
        return [r[0] for r in self.store.conn.execute(
            "SELECT command FROM context_events WHERE context_id = ? ORDER BY id", (context_id,))]

    def test_one_row_per_subject_updated_in_place(self):
        first = self.cmd("upsert_context", subject_key="CUHK_Exchange", summary="网申准备中", importance="high")
        self.assertTrue(first["applied"])
        self.assertEqual(first["context"]["subject_key"], "cuhk_exchange")  # keys are normalised
        second = self.cmd("upsert_context", 1, subject_key="cuhk_exchange", summary="网申已提交", importance="high")
        self.assertEqual((second["applied"], second["context"]["version"], second["context"]["summary"]),
                         (True, 2, "网申已提交"))
        self.assertEqual(second["context"]["context_id"], first["context"]["context_id"])
        self.assertEqual(self.history(first["context"]["context_id"]), ["create", "update"])
        same = self.cmd("upsert_context", 2, subject_key="cuhk_exchange", summary="网申已提交", importance="high")
        self.assertEqual((same["applied"], same["reason"]), (False, "unchanged"))

    def test_metadata_only_corrections_persist_and_advance_history(self):
        for field in ("domain", "source", "source_ref"):
            with self.subTest(field=field):
                first = self.cmd("upsert_context", subject_key=field, summary="same", **{field: "old"})
                corrected = self.cmd("upsert_context", 1, subject_key=field, summary="same",
                                     expected_version=1, **{field: "new"})
                self.assertTrue(corrected["applied"])
                self.assertEqual(corrected["context"][field], "new")
                self.assertEqual(corrected["context"]["version"], 2)
                self.assertEqual(corrected["context"]["created_at"], first["context"]["created_at"])
                self.assertNotEqual(corrected["context"]["updated_at"], first["context"]["updated_at"])
                self.assertEqual(self.history(first["context"]["context_id"]), ["create", "update"])

    def test_metadata_effective_defaults_and_domain_coalesce(self):
        for index, defaults in enumerate(({}, {"domain": None, "source": None, "source_ref": None},
                                          {"domain": "", "source": "", "source_ref": ""})):
            with self.subTest(defaults=defaults):
                args = dict(subject_key=str(index), summary="same")
                self.cmd("upsert_context", **args, domain="keep", source="custom", source_ref="old")
                corrected = self.cmd("upsert_context", **args, **defaults)
                self.assertTrue(corrected["applied"])
                item = corrected["context"]
                self.assertEqual((item["domain"], item["source"], item["source_ref"], item["version"]),
                                 ("keep", "hermes", None, 2))
                again = self.cmd("upsert_context", **args, **defaults)
                self.assertEqual(again["reason"], "unchanged")
                self.assertEqual(again["context"], item)

    def test_a_repeated_request_key_is_not_applied_twice(self):
        args = {"subject_key": "phone", "summary": "iPhone 16 Pro 已售出", "request_key": "share-intake:si_1:p1"}
        first = self.cmd("upsert_context", **args)
        self.assertTrue(first["applied"])
        events = self.store.conn.execute("SELECT * FROM context_events").fetchall()
        # Exact replay is acknowledged; a conflicting summary is refused. Neither writes.
        for summary, reason in ((args["summary"], "already_recorded"),
                                ("something else", "idempotency_conflict")):
            with self.subTest(summary=summary):
                again = self.cmd("upsert_context", 1, **dict(args, summary=summary))
                self.assertEqual((again["applied"], again["reason"]), (False, reason))
                self.assertEqual(again["context"], first["context"])
                self.assertEqual(context.get_context(self.store.conn), [first["context"]])
                self.assertEqual(self.store.conn.execute("SELECT * FROM context_events").fetchall(), events)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM context_events").fetchone()[0], 1)

    def test_close_keeps_the_row_as_historical(self):
        item = self.cmd("upsert_context", subject_key="location", summary="目前在国内", lifecycle="temporary")["context"]
        closed = self.cmd("close_context", 1, subject_key="location")
        self.assertEqual((closed["applied"], closed["context"]["lifecycle"]), (True, "historical"))
        self.assertEqual(self.cmd("close_context", 2, subject_key="location")["reason"], "already_closed")
        self.assertEqual(self.cmd("close_context", 2, subject_key="nothing")["reason"], "not_found")
        self.assertEqual(context.get_context(self.store.conn), [])
        self.assertEqual([r["context_id"] for r in context.get_context(self.store.conn, include_historical=True)],
                         [item["context_id"]])

    def test_bad_input_is_refused(self):
        with self.assertRaises(TaskInputError):
            self.cmd("upsert_context", subject_key="x", summary="")
        with self.assertRaises(TaskInputError):
            self.cmd("upsert_context", subject_key="x", summary="ok", lifecycle="forever")
        with self.assertRaises(TaskInputError):
            self.cmd("upsert_context", subject_key="x", summary="长" * 501)

    def test_tools_through_the_registry(self):
        from assisthub_core.memory_service import bind_host_memory, MemoryService
        service = MemoryService(self.store, {}, lambda: NOW,
                                recovery_guard=bind_host_memory(self.store, provision=True))
        ctx = registry.ToolContext(reader=lambda: st.open_reader(self.tmp / "core.db"), env={},
                                   now=lambda: NOW, command=self.store.command,
                                   memory=service.bound_port(owner_ref='legacy', scope='shared'), **trusted_tools())
        self.assertEqual(registry.call_tool("get_context", {}, ctx)["status"], "empty")
        resp = registry.call_tool("upsert_context", {"subject_key": "plan", "summary": "转向博士申请",
                                                     "lifecycle": "stable", "importance": "high"}, ctx)
        self.assertTrue(resp["data"]["applied"])
        low = registry.call_tool("upsert_context", {"subject_key": "misc", "summary": "低优先级",
                                                    "importance": "low"}, ctx)
        self.assertTrue(low["data"]["applied"])
        got = registry.call_tool("get_context", {}, ctx)
        self.assertEqual([i["subject_key"] for i in got["data"]["items"]], ["plan", "misc"])  # high first
        self.assertIn(registry.call_tool("upsert_context", {"subject_key": "x", "summary": ""}, ctx)["error"],
                      ("bad_request: invalid_memory_summary",))

    def test_v6_database_with_data_migrates_to_v7_intact(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            db = tmp / "core.db"
            conn = sqlite3.connect(db)
            for version in range(1, 7):
                conn.executescript((SCHEMA_DIR / ("schema_v%d.sql" % version)).read_text())
            conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '6')")
            conn.execute("INSERT INTO tasks (task_id, title, status, origin, version, created_at, updated_at) "
                         "VALUES ('t1', 'kept', 'open', 'manual', 1, ?, ?)", (NOW.isoformat(), NOW.isoformat()))
            conn.commit()
            conn.close()
            s = st.Store(db, tmp / "blobs")
            try:
                self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'")
                                 .fetchone()[0], str(c.SCHEMA_VERSION))
                self.assertEqual(s.conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)
                self.assertTrue(s.command("upsert_context", {"subject_key": "k", "summary": "s"}, NOW)["applied"])
            finally:
                s.close()
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
