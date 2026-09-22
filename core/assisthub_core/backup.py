"""Snapshot/restore for the Core SQLite database and its referenced blobs.

Uses the sqlite3 backup API (never copying a live .db file directly), and
a manifest listing every blob sha256 the snapshot must carry.

stdlib only, Python >= 3.9.
"""
import json
import shutil
import sqlite3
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


def restore(snapshot_dir, target_db_path, target_blob_dir):
    """Restore a snapshot produced by snapshot() into target_db_path /
    target_blob_dir via the sqlite3 backup API. Returns True if the
    restored DB passes integrity_check and row counts match the manifest."""
    snapshot_dir = Path(snapshot_dir)
    target_db_path = Path(target_db_path)
    target_db_path.parent.mkdir(parents=True, exist_ok=True)

    src = sqlite3.connect(str(snapshot_dir / DB_FILENAME))
    dst = sqlite3.connect(str(target_db_path))
    try:
        src.backup(dst)
        dst.commit()
        ok = integrity_check(dst) == "ok"
        counts = row_counts(dst)
    finally:
        src.close()
        dst.close()

    target_blob_dir = Path(target_blob_dir)
    target_blob_dir.mkdir(parents=True, exist_ok=True)
    src_blob_dir = snapshot_dir / BLOBS_DIRNAME
    if src_blob_dir.exists():
        for blob_file in src_blob_dir.iterdir():
            shutil.copy2(str(blob_file), str(target_blob_dir / blob_file.name))

    manifest_path = snapshot_dir / MANIFEST_FILENAME
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        ok = ok and counts == manifest.get("row_counts")

    return ok
