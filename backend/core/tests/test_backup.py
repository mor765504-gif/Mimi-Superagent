import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from assisthub_core import backup as b
from assisthub_core import contracts as c
from assisthub_core import store as s

NOW = "2026-09-22T08:00:00+00:00"


class BackupRestoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="assisthub-backup-")
        self.addCleanup(shutil.rmtree, self.tmp)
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
        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)

        restored_blob = Path(self.restore_blob_dir) / self.blob_sha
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

    def assert_no_restored_targets(self):
        self.assertFalse(Path(self.restore_db).exists())
        self.assertFalse(Path(self.restore_blob_dir).exists())

    def test_restore_rejects_missing_manifest_blob(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        (Path(self.snap_dir) / "blobs" / self.blob_sha).unlink()

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_restore_rejects_db_blob_omitted_from_manifest_without_targets(self):
        from assisthub_core.memory_service import host_memory_paths

        for retain_other_blob in (False, True):
            with self.subTest(retain_other_blob=retain_other_blob):
                if retain_other_blob:
                    self.st.put_blob(b"second blob", "text/plain")
                manifest = b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
                manifest["blobs"].remove(self.blob_sha)
                (Path(self.snap_dir) / "manifest.json").write_text(json.dumps(manifest))
                root = Path(self.tmp) / ("omitted-%s" % retain_other_blob)
                target_db = root / "core.db"
                target_blobs = root / "blobs"

                self.assertIs(b.restore(self.snap_dir, target_db, target_blobs), False)
                self.assertFalse(target_db.exists())
                self.assertFalse(target_blobs.exists())
                self.assertFalse(host_memory_paths(target_db)[1].exists())

    def test_restore_omitted_db_blob_preserves_existing_target_bytes(self):
        manifest = b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        manifest["blobs"].remove(self.blob_sha)
        (Path(self.snap_dir) / "manifest.json").write_text(json.dumps(manifest))

        for existing in ("database", "blobs", "both"):
            with self.subTest(existing=existing):
                root = Path(self.tmp) / ("existing-%s" % existing)
                root.mkdir()
                target_db = root / "core.db"
                target_blobs = root / "blobs"
                if existing in ("database", "both"):
                    target_db.write_bytes(b"keep existing database bytes")
                if existing in ("blobs", "both"):
                    target_blobs.mkdir()
                    (target_blobs / self.blob_sha).write_bytes(b"keep existing blob bytes")
                original = {p.relative_to(root): p.read_bytes()
                            for p in root.rglob("*") if p.is_file()}

                self.assertIs(b.restore(self.snap_dir, target_db, target_blobs), False)
                self.assertEqual({p.relative_to(root): p.read_bytes()
                                  for p in root.rglob("*") if p.is_file()}, original)
                self.assertEqual(target_db.exists(), existing in ("database", "both"))
                self.assertEqual(target_blobs.exists(), existing in ("blobs", "both"))

    def test_restore_rejects_manifest_blob_not_referenced_by_db(self):
        manifest = b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        extra = self.st.put_blob(b"extra blob", "text/plain")["sha256"]
        shutil.copy2(Path(self.blob_dir) / extra, Path(self.snap_dir) / "blobs" / extra)
        manifest["blobs"].append(extra)
        (Path(self.snap_dir) / "manifest.json").write_text(json.dumps(manifest))

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_restore_rejects_malformed_manifests_before_publication(self):
        from assisthub_core.memory_service import host_memory_paths
        manifest = b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        for malformed in ([], None, {}, dict(manifest, blobs=None),
                          dict(manifest, blobs=[{}]), dict(manifest, row_counts=[])):
            with self.subTest(manifest=malformed):
                (Path(self.snap_dir) / "manifest.json").write_text(json.dumps(malformed))
                self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
                self.assert_no_restored_targets()
                self.assertFalse(host_memory_paths(self.restore_db)[1].exists())
        (Path(self.snap_dir) / "manifest.json").write_text("{invalid json")
        self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        self.assert_no_restored_targets()

    def test_restore_rejects_dangling_source_original_reference(self):
        for refs in ([{"sha256": "0" * 64}], {}, [None], [{"sha256": []}], "bad-json"):
            with self.subTest(refs=refs):
                b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
                with sqlite3.connect(Path(self.snap_dir) / "core.db") as conn:
                    conn.execute("UPDATE source_events SET blob_refs_json=?",
                                 (refs if refs == "bad-json" else json.dumps(refs),))
                self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
                self.assert_no_restored_targets()

    def test_restore_validates_additive_original_dependencies(self):
        # Exercise real additive tables, including references without SQL FKs.
        self.st.conn.execute("INSERT INTO travel_materials VALUES ('t', 'owner', 'file', ?, ?)",
                             (self.blob_sha, NOW))
        self.st.conn.execute("INSERT INTO school_units VALUES ('owner','book','1','unit',0,'{}',?)",
                             (self.blob_sha,))
        self.st.conn.execute("INSERT INTO resource_requests VALUES ('r','owner','profile','key','{}','ready',1,?,?)", (NOW, NOW))
        self.st.conn.execute("INSERT INTO resource_acquisitions VALUES ('a','r','key','c',1,'{}','ready','artifact')")
        self.st.conn.execute("INSERT INTO resource_artifacts VALUES ('artifact','r','a',?,'text/plain',15,NULL,'{}','{}',?)",
                             (self.blob_sha, NOW))
        self.st.conn.commit()
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        self.assertTrue(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        for table, column in (("travel_materials", "blob_sha"), ("school_units", "blob_hash"),
                              ("resource_artifacts", "blob_sha")):
            with self.subTest(table=table):
                b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
                with sqlite3.connect(Path(self.snap_dir) / "core.db") as conn:
                    conn.execute("UPDATE %s SET %s=?" % (table, column), ("0" * 64,))
                target = Path(self.tmp) / table
                self.assertFalse(b.restore(self.snap_dir, target / "db", target / "blobs"))
                self.assertFalse((target / "db").exists())
                self.assertFalse((target / "blobs").exists())

    def test_restore_rejects_corrupt_manifest_blob(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        blob_path = Path(self.snap_dir) / "blobs" / self.blob_sha
        blob_path.write_bytes(b"wrong bytes")

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()
        # A repaired snapshot can be retried at the same target paths.
        blob_path.write_bytes(b"important bytes")
        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        self.assertEqual((Path(self.restore_blob_dir) / self.blob_sha).read_bytes(),
                         b"important bytes")

    def test_restore_requires_regular_manifest_blob(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        blob_path = Path(self.snap_dir) / "blobs" / self.blob_sha
        blob_path.unlink()
        blob_path.mkdir()

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_restore_ignores_unreferenced_files(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        (Path(self.snap_dir) / "blobs" / "unreferenced").write_bytes(b"extra bytes")

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        self.assertEqual({p.name for p in Path(self.restore_blob_dir).iterdir()},
                         {self.blob_sha})

    def test_restore_rejects_row_count_mismatch_without_targets(self):
        manifest = b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        manifest["row_counts"]["source_events"] += 1
        (Path(self.snap_dir) / "manifest.json").write_text(json.dumps(manifest))

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_restore_refuses_existing_database_without_overwriting(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        Path(self.restore_db).parent.mkdir()
        with sqlite3.connect(self.restore_db) as conn:
            conn.execute("CREATE TABLE retained (value TEXT)")
            conn.execute("INSERT INTO retained VALUES ('keep me')")
        original = Path(self.restore_db).read_bytes()

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assertEqual(Path(self.restore_db).read_bytes(), original)
        self.assertFalse(Path(self.restore_blob_dir).exists())
        with sqlite3.connect(self.restore_db) as conn:
            self.assertEqual(conn.execute("SELECT value FROM retained").fetchone()[0],
                             "keep me")

    def test_restore_refuses_existing_blob_directory_without_overwriting(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        blob_dir = Path(self.restore_blob_dir)
        blob_dir.mkdir(parents=True)
        existing_blob = blob_dir / self.blob_sha
        existing_blob.write_bytes(b"keep existing bytes")

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assertEqual(existing_blob.read_bytes(), b"keep existing bytes")
        self.assertEqual({p.name for p in blob_dir.iterdir()}, {self.blob_sha})
        self.assertFalse(Path(self.restore_db).exists())

    def test_repeated_restore_preserves_persisted_state(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        with s.Store(self.restore_db, self.restore_blob_dir) as restored:
            ref = restored.put_blob(b"important bytes", "text/plain")
            env = c.make_envelope("drive", "b1", "file", {"t": "x"}, NOW, blob_refs=[ref])
            self.assertEqual(restored.ingest(env)["status"], "duplicate")
        original = Path(self.restore_db).read_bytes()

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assertEqual(Path(self.restore_db).read_bytes(), original)
        with sqlite3.connect(self.restore_db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0], 1)
        self.assertEqual((Path(self.restore_blob_dir) / self.blob_sha).read_bytes(),
                         b"important bytes")

    def test_restore_copy_failure_cleans_created_targets_and_can_retry(self):
        self.st.put_blob(b"second blob", "text/plain")
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        copy2 = shutil.copy2
        copied = []

        def fail_second_copy(src, dst):
            if copied:
                Path(dst).write_bytes(b"partial copy")
                raise OSError("injected copy failure after writing bytes")
            result = copy2(src, dst)
            copied.append(Path(dst))
            return result

        with mock.patch.object(b.shutil, "copy2", side_effect=fail_second_copy):
            self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()
        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        self.assertEqual(len(list(Path(self.restore_blob_dir).iterdir())), 2)

    def test_restore_rejects_missing_manifest_or_database(self):
        for filename in ("manifest.json", "core.db"):
            with self.subTest(filename=filename):
                b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
                (Path(self.snap_dir) / filename).unlink()
                self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
                self.assert_no_restored_targets()

    def test_restore_rejects_invalid_manifest_blob_name(self):
        manifest = b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        manifest["blobs"] = ["../core.db"]
        (Path(self.snap_dir) / "manifest.json").write_text(json.dumps(manifest))

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_restore_empty_blob_snapshot(self):
        with s.Store(self.tmp + "/empty.db", self.tmp + "/empty-blobs") as empty:
            b.snapshot(empty.db_path, empty.blob_dir, self.snap_dir)

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        self.assertEqual(list(Path(self.restore_blob_dir).iterdir()), [])
        with sqlite3.connect(self.restore_db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 0)

    def test_restore_multiple_blobs_including_large_blob(self):
        data = b"large blob bytes" * 150000
        ref = self.st.put_blob(data, "application/octet-stream")
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        self.assertEqual((Path(self.restore_blob_dir) / ref["sha256"]).read_bytes(), data)
        self.assertEqual((Path(self.restore_blob_dir) / self.blob_sha).read_bytes(),
                         b"important bytes")

    def test_restore_accepts_custom_target_blob_directory_name(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        target = Path(self.tmp) / "restored" / "custom-blob-storage"

        self.assertIs(b.restore(self.snap_dir, self.restore_db, target), True)
        self.assertEqual((target / self.blob_sha).read_bytes(), b"important bytes")

    def test_restore_detects_blob_change_during_copy(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        copy2 = shutil.copy2

        def change_then_copy(src, dst):
            Path(src).write_bytes(b"changed since validation")
            return copy2(src, dst)

        with mock.patch.object(b.shutil, "copy2", side_effect=change_then_copy):
            self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_restore_preserves_database_created_during_publication(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        link = os.link

        def competing_target(src, dst):
            if Path(dst) == Path(self.restore_db):
                Path(dst).write_bytes(b"concurrent owner's database")
            return link(src, dst)

        with mock.patch.object(b.os, "link", side_effect=competing_target):
            self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assertEqual(Path(self.restore_db).read_bytes(), b"concurrent owner's database")
        self.assertFalse(Path(self.restore_blob_dir).exists())

    def test_restore_rejects_corrupt_database_without_targets(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        (Path(self.snap_dir) / "core.db").write_bytes(b"not a SQLite database")

        self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), False)
        self.assert_no_restored_targets()

    def test_staging_cleanup_error_does_not_misreport_published_restore(self):
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        cleanup = tempfile.TemporaryDirectory.cleanup

        def cleanup_then_error(staging):
            cleanup(staging)
            raise OSError("injected staging cleanup error after publication")

        with mock.patch.object(tempfile.TemporaryDirectory, "cleanup", cleanup_then_error):
            self.assertIs(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir), True)
        with s.Store(self.restore_db, self.restore_blob_dir) as restored:
            self.assertEqual(restored.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0], 1)
        self.assertEqual((Path(self.restore_blob_dir) / self.blob_sha).read_bytes(),
                         b"important bytes")

    def test_marker_is_durable_sibling_before_database_publication(self):
        from assisthub_core.memory_service import host_memory_paths
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        marker = host_memory_paths(self.restore_db)[1]
        link = os.link
        seen = []
        def publication(src, dst):
            if Path(dst) == Path(self.restore_db):
                record = json.loads(marker.read_text())
                self.assertEqual(record['state'], 'QUARANTINED')
                self.assertEqual(record['store_id'], str(Path(dst).resolve()))
                self.assertEqual(set(record), {'store_id','store_epoch','state','recovery_id'})
                self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
                self.assertFalse(Path(dst).exists())
                seen.append(record)
            return link(src, dst)
        with mock.patch.object(b.os, 'link', side_effect=publication):
            self.assertTrue(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        self.assertEqual(len(seen), 1)
        self.assertEqual({p.name for p in Path(self.snap_dir).iterdir()}, {'core.db','manifest.json','blobs'})

    def test_database_publication_failure_retains_marker_and_blocks_retry(self):
        from assisthub_core.memory_service import host_memory_paths
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        marker = host_memory_paths(self.restore_db)[1]
        link = os.link
        def publication(src, dst):
            if Path(dst) == Path(self.restore_db):
                raise OSError('DB publication refused after quarantine publication')
            return link(src, dst)
        with mock.patch.object(b.os, 'link', side_effect=publication):
            self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        self.assert_no_restored_targets()
        retained = marker.read_bytes()
        self.assertEqual(json.loads(retained)['state'], 'QUARANTINED')
        self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        self.assertEqual(marker.read_bytes(), retained)

    def test_marker_directory_sync_failure_cannot_publish_database(self):
        from assisthub_core.memory_service import host_memory_paths
        import stat
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        marker = host_memory_paths(self.restore_db)[1]
        sync = os.fsync
        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError('marker directory fsync failed')
            return sync(fd)
        with mock.patch.object(b.os, 'fsync', side_effect=fsync):
            self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        self.assert_no_restored_targets()
        self.assertEqual(json.loads(marker.read_text())['state'], 'QUARANTINED')

    def test_competing_marker_is_not_overwritten_or_cleaned(self):
        from assisthub_core.memory_service import host_memory_paths
        b.snapshot(self.db_path, self.blob_dir, self.snap_dir)
        marker = host_memory_paths(self.restore_db)[1]
        link = os.link
        def publication(src, dst):
            if Path(dst) == marker:
                marker.write_text('concurrent control owner')
            return link(src, dst)
        with mock.patch.object(b.os, 'link', side_effect=publication):
            self.assertFalse(b.restore(self.snap_dir, self.restore_db, self.restore_blob_dir))
        self.assert_no_restored_targets()
        self.assertEqual(marker.read_text(), 'concurrent control owner')


if __name__ == "__main__":
    unittest.main()
