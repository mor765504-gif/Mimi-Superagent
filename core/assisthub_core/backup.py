"""Snapshot/restore for the Core SQLite database and its referenced blobs.

Uses the sqlite3 backup API (never copying a live .db file directly), and
a manifest listing every blob sha256 the snapshot must carry.

stdlib only, Python >= 3.9.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import contracts as c

DB_FILENAME = "core.db"
MANIFEST_FILENAME = "manifest.json"
BLOBS_DIRNAME = "blobs"


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def row_counts(conn):
    tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]
    return {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in tables}


def integrity_check(conn):
    return conn.execute("PRAGMA integrity_check").fetchone()[0]


def snapshot(db_path, blob_dir, dest_dir):
    """Back up db_path (via sqlite3 backup API) and every blob it
    references into dest_dir. Returns the manifest dict."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_db_path = dest_dir / DB_FILENAME

    src = sqlite3.connect("file:%s?mode=ro" % str(db_path), uri=True)
    dst = sqlite3.connect(str(dest_db_path))
    try:
        src.backup(dst)
        dst.commit()
        shas = [row[0] for row in dst.execute("SELECT sha256 FROM blobs").fetchall()]
        counts = row_counts(dst)
    finally:
        src.close()
        dst.close()

    dest_blob_dir = dest_dir / BLOBS_DIRNAME
    dest_blob_dir.mkdir(parents=True, exist_ok=True)
    src_blob_dir = Path(blob_dir)
    for sha in shas:
        shutil.copy2(str(src_blob_dir / sha), str(dest_blob_dir / sha))

    manifest = {
        "contract_version": c.CONTRACT_VERSION,
        "schema_version": c.SCHEMA_VERSION,
        "created_at": _now_iso(),
        "blobs": sorted(shas),
        "row_counts": counts,
    }
    (dest_dir / MANIFEST_FILENAME).write_text(
        c.canonical_json(manifest), encoding="utf-8"
    )
    return manifest


def _verify_manifest_blobs(blob_dir, manifest):
    """Check only manifest-named regular files, with bounded hashing reads."""
    shas = manifest.get("blobs")
    if not isinstance(shas, list):
        return False
    for sha in shas:
        if (not isinstance(sha, str) or len(sha) != 64
                or any(ch not in "0123456789abcdef" for ch in sha)):
            return False
        blob_path = Path(blob_dir) / sha
        if blob_path.is_symlink() or not blob_path.is_file():
            return False
        digest = hashlib.sha256()
        with blob_path.open("rb") as blob:
            for chunk in iter(lambda: blob.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != sha:
            return False
    return True


def restore(snapshot_dir, target_db_path, target_blob_dir):
    """Restore into new targets using SQLite's backup API.

    Return False for invalid snapshots, existing targets or copy failures.
    Verify DB integrity, row counts and manifest blob hashes before publishing
    the DB. Failed attempts remove only their own files; existing targets are
    never overwritten. Unreferenced snapshot files are ignored.
    """
    snapshot_dir = Path(snapshot_dir)
    target_db_path = Path(target_db_path)
    target_blob_dir = Path(target_blob_dir)
    if (target_db_path.exists() or target_db_path.is_symlink()
            or target_blob_dir.exists() or target_blob_dir.is_symlink()):
        return False

    created_blob_dir = False
    created_blobs = []
    published = False
    try:
        manifest = json.loads((snapshot_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
        if (not isinstance(manifest, dict)
                or not _verify_manifest_blobs(snapshot_dir / BLOBS_DIRNAME, manifest)):
            return False
        target_db_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".core-restore-", dir=target_db_path.parent) as tmp:
            staged_db = Path(tmp) / DB_FILENAME
            src = sqlite3.connect((snapshot_dir / DB_FILENAME).resolve().as_uri() + "?mode=ro",
                                  uri=True)
            try:
                dst = sqlite3.connect(str(staged_db))
                try:
                    src.backup(dst)
                    dst.commit()
                    if (integrity_check(dst) != "ok"
                            or row_counts(dst) != manifest.get("row_counts")):
                        return False
                finally:
                    dst.close()
            finally:
                src.close()

            target_blob_dir.parent.mkdir(parents=True, exist_ok=True)
            target_blob_dir.mkdir()  # Exclusive ownership; even empty existing targets refuse.
            created_blob_dir = True
            for sha in manifest["blobs"]:
                blob_path = target_blob_dir / sha
                created_blobs.append(blob_path)  # Includes a partially written failed copy.
                shutil.copy2(str(snapshot_dir / BLOBS_DIRNAME / sha), str(blob_path))
            # Detect source changes during copying before any DB is published.
            if not _verify_manifest_blobs(target_blob_dir, manifest):
                return False
            # A hard link publishes the complete DB atomically and refuses a target
            # created concurrently. The staging file is on the same filesystem.
            os.link(staged_db, target_db_path)
            published = True
        return True
    except (OSError, ValueError, sqlite3.DatabaseError):
        # Staging cleanup may fail after the verified DB has been published.
        # Its failure must not label a complete restore as a failed attempt.
        return published
    finally:
        if created_blob_dir and not published:
            for blob_path in created_blobs:
                blob_path.unlink(missing_ok=True)
            target_blob_dir.rmdir()
