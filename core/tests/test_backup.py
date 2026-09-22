import sqlite3
import tempfile
import unittest

from assisthub_core import backup as b
from assisthub_core import contracts as c
from assisthub_core import store as s

NOW = "2026-09-22T08:00:00+00:00"


class BackupRestoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="assisthub-backup-")
        self.db_path = self.tmp + "/core.db"
        self.blob_dir = self.tmp + "/blobs"
        self.snap_dir = self.tmp + "/snapshot"
        self.restore_db = self.tmp + "/restored/core.db"
        self.restore_blob_dir = self.tmp + "/restored/blobs"

        self.st = s.Store(self.db_path, self.blob_dir)
        blob_ref = self.st.put_blob(b"important bytes", "text/plain")
        env = c.make_envelope("drive", "b1", "file", {"t": "x"}, NOW, blob_refs=[blob_ref])
        self.st.ingest(env)
        self.blob_sha = blob_ref["sha256"]

    def tearDown(self):
        self.st.close()

    def test_snapshot_restore_roundtrip_with_blob(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir)

        restored_blob = __import__("pathlib").Path(self.restore_blob_dir) / self.blob_sha
        self.assertTrue(restored_blob.exists())
        self.assertEqual(restored_blob.read_bytes(), b"important bytes")

        src_conn = sqlite3.connect(self.db_path)
        dst_conn = sqlite3.connect(self.restore_db)

        integrity = dst_conn.execute("PRAGMA integrity_check").fetchone()[0]
        self.assertEqual(integrity, "ok")

        for table in ("source_events", "receipts", "blobs"):
            src_count = src_conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
            dst_count = dst_conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
            self.assertEqual(src_count, dst_count, table)

        src_conn.close()
        dst_conn.close()


if __name__ == "__main__":
    unittest.main()
