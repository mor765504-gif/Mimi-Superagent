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
        self.assertEqual(row[0], "1")
        ver_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='sqlite_version'"
        ).fetchone()
        self.assertEqual(ver_row[0], sqlite3.sqlite_version)
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(journal.lower(), "wal")
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        self.assertEqual(fk, 1)
        st.close()

    def test_refuses_newer_schema_version(self):
        st = self.new_store()
        st.conn.execute(
            "UPDATE schema_meta SET value='99' WHERE key='schema_version'"
        )
        st.conn.commit()
        st.close()
        with self.assertRaises(s.SchemaError):
            self.new_store()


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
