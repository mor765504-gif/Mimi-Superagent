import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import store as s

NOW = "2026-09-22T08:00:00+00:00"


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="assisthub-store-")
        self.db_path = os.path.join(self.tmp, "core.db")
        self.blob_dir = os.path.join(self.tmp, "blobs")

    def new_store(self):
        return s.Store(self.db_path, self.blob_dir)


class OpenMigrateTest(TempDirCase):
    def test_creates_schema_from_zero(self):
        st = self.new_store()
        conn = st.conn
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        self.assertEqual(row[0], str(c.SCHEMA_VERSION))
        ver_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='sqlite_version'"
        ).fetchone()
        self.assertEqual(ver_row[0], sqlite3.sqlite_version)
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(journal.lower(), s.journal_mode_for().lower())
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        self.assertEqual(fk, 1)
        # v2 delta table exists too, applied atomically with v1.
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='component_health'"
        ).fetchone()
        self.assertIsNotNone(row)
        st.close()

    def test_refuses_newer_schema_version(self):
        st = self.new_store()
        st.conn.execute(
            "UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(c.SCHEMA_VERSION + 1),)
        )
        st.conn.commit()
        st.close()
        with self.assertRaises(s.SchemaError):
            self.new_store()

    def test_upgrades_existing_v1_database_in_place(self):
        # Build a real v1-only DB by hand: schema_v1.sql plus a hand-written
        # schema_meta row at version 1, with a pre-existing row to prove the
        # migration doesn't lose data.
        v1_sql = (Path(s.SCHEMA_DIR) / "schema_v1.sql").read_text()
        conn = sqlite3.connect(self.db_path)
        conn.executescript(v1_sql)
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', '1')"
        )
        conn.execute(
            "INSERT INTO source_events (idempotency_key, version, source, "
            "source_event_id, kind, content_hash, occurred_at, observed_at, "
            "ingested_at, payload_json, blob_refs_json) VALUES "
            "('moodle:pre', 1, 'moodle', 'pre', 'assignment', 'sha256:x', "
            "NULL, ?, ?, '{}', '[]')",
            (NOW, NOW),
        )
        conn.commit()
        conn.close()

        # Sanity: v2 table does not exist yet.
        raw = sqlite3.connect(self.db_path)
        row = raw.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='component_health'"
        ).fetchone()
        self.assertIsNone(row)
        raw.close()

        st = self.new_store()
        row = st.conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        self.assertEqual(row[0], str(c.SCHEMA_VERSION))
        table = st.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='component_health'"
        ).fetchone()
        self.assertIsNotNone(table)
        old_row = st.conn.execute(
            "SELECT source, payload_json FROM source_events WHERE idempotency_key='moodle:pre'"
        ).fetchone()
        self.assertEqual(old_row["source"], "moodle")
        self.assertEqual(old_row["payload_json"], "{}")
        st.close()


class SingleWriterTest(TempDirCase):
    def test_second_writer_refused(self):
        st1 = self.new_store()
        with self.assertRaises(s.WriterLockError):
            self.new_store()
        st1.close()
        # after close, a new writer can open
        st2 = self.new_store()
        st2.close()

    def test_reader_can_open_readonly_while_writer_open(self):
        st1 = self.new_store()
        env = c.make_envelope("moodle", "r1", "assignment", {"t": "x"}, NOW)
        st1.ingest(env)
        conn = s.open_reader(self.db_path)
        row = conn.execute("SELECT COUNT(*) FROM source_events").fetchone()
        self.assertEqual(row[0], 1)
        conn.close()
        st1.close()


class IngestTest(TempDirCase):
    def test_accepted_new_event(self):
        st = self.new_store()
        env = c.make_envelope("moodle", "1", "assignment", {"t": "x"}, NOW)
        receipt = st.ingest(env)
        c.validate_receipt(receipt)
        self.assertEqual(receipt["status"], "accepted")
        count = st.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]
        self.assertEqual(count, 1)
        st.close()

    def test_duplicate_same_key_same_hash(self):
        st = self.new_store()
        env = c.make_envelope("moodle", "2", "assignment", {"t": "x"}, NOW)
        r1 = st.ingest(env)
        r2 = st.ingest(env)
        c.validate_receipt(r2)
        self.assertEqual(r2["status"], "duplicate")
        self.assertEqual(r2["content_hash"], r1["content_hash"])
        count = st.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]
        self.assertEqual(count, 1)
        st.close()

    def test_conflict_same_key_different_hash(self):
        st = self.new_store()
        env1 = c.make_envelope("moodle", "3", "assignment", {"t": "x"}, NOW)
        env2 = c.make_envelope("moodle", "3", "assignment", {"t": "y"}, NOW)
        r1 = st.ingest(env1)
        r2 = st.ingest(env2)
        c.validate_receipt(r2)
        self.assertEqual(r2["status"], "conflict")
        rows = st.conn.execute(
            "SELECT version FROM source_events WHERE idempotency_key=? ORDER BY version",
            (env1["idempotency_key"],),
        ).fetchall()
        self.assertEqual([row[0] for row in rows], [1, 2])
        st.close()

    def test_rejected_invalid_envelope_stores_nothing(self):
        st = self.new_store()
        env = c.make_envelope("moodle", "4", "assignment", {"t": "x"}, NOW)
        env["payload"] = {"t": "tampered"}
        receipt = st.ingest(env)
        c.validate_receipt(receipt)
        self.assertEqual(receipt["status"], "rejected")
        count = st.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]
        self.assertEqual(count, 0)
        st.close()

    def test_ingest_rejects_missing_blob_ref(self):
        st = self.new_store()
        env = c.make_envelope(
            "drive", "5", "file", {"t": "x"}, NOW,
            blob_refs=[{"sha256": "deadbeef", "media_type": "application/pdf", "bytes": 10}],
        )
        receipt = st.ingest(env)
        self.assertEqual(receipt["status"], "rejected")
        count = st.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]
        self.assertEqual(count, 0)
        st.close()

    def test_ingest_accepts_present_blob_ref(self):
        st = self.new_store()
        blob_ref = st.put_blob(b"hello world", "text/plain")
        env = c.make_envelope("drive", "6", "file", {"t": "x"}, NOW, blob_refs=[blob_ref])
        receipt = st.ingest(env)
        self.assertEqual(receipt["status"], "accepted")
        st.close()

    def test_concurrent_ingest_no_busy_or_duplicate_rows(self):
        st = self.new_store()
        errors = []

        def worker(i):
            try:
                env = c.make_envelope("moodle", "concurrent-%d" % i, "assignment", {"t": i}, NOW)
                st.ingest(env)
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        count = st.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]
        self.assertEqual(count, 20)
        st.close()


class ReportHealthTest(TempDirCase):
    def _obs(self, component_id="spool:moodle", health="healthy", observed_at=NOW, **kw):
        o = dict(component_id=component_id, source="moodle", health=health,
                 reason_code=None, summary=None, observed_at=observed_at)
        o.update(kw)
        return o

    def test_insert_then_update_same_component(self):
        st = self.new_store()
        updated = st.report_health([self._obs()])
        self.assertEqual(updated, 1)
        row = st.conn.execute(
            "SELECT health, reported_at FROM component_health WHERE component_id='spool:moodle'"
        ).fetchone()
        self.assertEqual(row["health"], "healthy")
        self.assertIsNotNone(row["reported_at"])

        later = "2026-09-22T09:00:00+00:00"
        updated2 = st.report_health([self._obs(health="degraded", observed_at=later)])
        self.assertEqual(updated2, 1)
        row2 = st.conn.execute(
            "SELECT health, COUNT(*) OVER () AS n FROM component_health WHERE component_id='spool:moodle'"
        ).fetchone()
        self.assertEqual(row2["health"], "degraded")
        self.assertEqual(row2["n"], 1)
        st.close()

    def test_older_observation_ignored(self):
        st = self.new_store()
        later = "2026-09-22T09:00:00+00:00"
        earlier = "2026-09-22T07:00:00+00:00"
        st.report_health([self._obs(health="healthy", observed_at=later)])
        updated = st.report_health([self._obs(health="failed", observed_at=earlier)])
        self.assertEqual(updated, 0)
        row = st.conn.execute(
            "SELECT health FROM component_health WHERE component_id='spool:moodle'"
        ).fetchone()
        self.assertEqual(row["health"], "healthy")
        st.close()

    def test_invalid_batch_writes_nothing(self):
        st = self.new_store()
        good = self._obs(component_id="spool:good")
        bad = self._obs(component_id="spool:bad", health="green")  # not a HEALTH_VALUES member
        with self.assertRaises(c.ContractError):
            st.report_health([good, bad])
        count = st.conn.execute("SELECT COUNT(*) FROM component_health").fetchone()[0]
        self.assertEqual(count, 0)
        st.close()


class BlobTest(TempDirCase):
    def test_put_blob_content_addressed(self):
        st = self.new_store()
        ref = st.put_blob(b"payload-bytes", "application/octet-stream")
        self.assertEqual(set(ref), {"sha256", "media_type", "bytes"})
        path = Path(self.blob_dir) / ref["sha256"]
        self.assertTrue(path.exists())
        self.assertEqual(path.read_bytes(), b"payload-bytes")
        row = st.conn.execute(
            "SELECT bytes FROM blobs WHERE sha256=?", (ref["sha256"],)
        ).fetchone()
        self.assertEqual(row[0], len(b"payload-bytes"))
        st.close()

    def test_put_blob_idempotent(self):
        st = self.new_store()
        ref1 = st.put_blob(b"same", "text/plain")
        ref2 = st.put_blob(b"same", "text/plain")
        self.assertEqual(ref1, ref2)
        count = st.conn.execute("SELECT COUNT(*) FROM blobs").fetchone()[0]
        self.assertEqual(count, 1)
        st.close()


if __name__ == "__main__":
    unittest.main()


class SplitSqlTest(unittest.TestCase):
    def test_trigger_body_and_comments_stay_whole(self):
        from assisthub_core.store import _split_sql_statements
        sql = ("-- header; not a statement\nCREATE TABLE t (a TEXT DEFAULT 'x;y');\n"
               "CREATE TRIGGER tr AFTER INSERT ON t BEGIN\n  UPDATE t SET a = 'z';\nEND;\n")
        parts = _split_sql_statements(sql)
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[1].endswith("END;"))


class WalSafetyTest(unittest.TestCase):
    def test_vulnerable_versions_fall_back_to_delete(self):
        for v in ("3.43.2", "3.45.1", "3.50.6", "3.51.2", "3.44.5"):
            self.assertEqual(s.journal_mode_for(v), "DELETE", v)
        for v in ("3.51.3", "3.52.0", "3.50.7", "3.44.6"):
            self.assertEqual(s.journal_mode_for(v), "WAL", v)
