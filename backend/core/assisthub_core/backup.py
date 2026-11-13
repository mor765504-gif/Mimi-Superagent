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
import time
import uuid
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


def snapshot(db_path, blob_dir, dest_dir, *, recovery_guard=None):
    """A live host snapshot shares its exact writer/currentness fence.

    The optional port is host-only, never manifest-supplied. Cross-process live
    controls cannot be certified by this offline API. Package shape is frozen.
    """
    from .memory_service import bound_snapshot_guard, host_memory_paths, _unavailable
    guard = recovery_guard or bound_snapshot_guard(db_path)
    controls = host_memory_paths(db_path)
    if guard is not None:
        controls += (guard.control_path, guard.authority.control_path)
    destination = Path(dest_dir).resolve()
    # An offline seed may live inside staging without any continuity controls.
    # Check leaf location as well as target, including dangling control links.
    if any((p.exists() or p.is_symlink()) and any(
            destination == location or destination in location.parents
            for location in (p.parent.resolve() / p.name, p.resolve()))
           for p in controls):
        raise ValueError('memory_control_inside_snapshot_target')
    if guard is None:
        if any(p.exists() or p.is_symlink() for p in controls):
            _unavailable('memory_current_authority_unavailable')
        return _snapshot(db_path, blob_dir, dest_dir)
    if (Path(guard.store.db_path).resolve() != Path(db_path).resolve() or
            Path(guard.store.blob_dir).resolve() != Path(blob_dir).resolve()):
        raise ValueError('memory_snapshot_binding_mismatch')
    epoch = guard.status()['store_epoch']
    with guard.snapshot_fence(recovery_id=uuid.uuid4().hex, expected_epoch=epoch,
                              mode='drain', deadline=time.monotonic() + 30) as ticket:
        manifest = _snapshot(db_path, blob_dir, dest_dir)
        guard.snapshot_manifest(ticket)
    return manifest


def _snapshot(db_path, blob_dir, dest_dir):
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
        # A standalone package must not create WAL/SHM siblings when inspected.
        dst.execute('PRAGMA journal_mode=DELETE')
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


def _verify_database_blobs(conn, manifest):
    """Match the staged DB inventory and its persisted original references.

    Later additive tables are optional for historical snapshots. Source-event
    references predate those tables and are JSON rather than SQL foreign keys.
    """
    shas = {row[0] for row in conn.execute("SELECT sha256 FROM blobs")}
    if shas != set(manifest["blobs"]):
        return False
    for (raw_refs,) in conn.execute("SELECT blob_refs_json FROM source_events"):
        refs = json.loads(raw_refs)
        if not isinstance(refs, list):
            return False
        if any(not isinstance(ref, dict) or not isinstance(ref.get("sha256"), str)
               or ref["sha256"] not in shas for ref in refs):
            return False
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, column in (("travel_materials", "blob_sha"),
                          ("resource_artifacts", "blob_sha"),
                          ("school_units", "blob_hash")):
        if table in tables:
            dependencies = {row[0] for row in conn.execute("SELECT %s FROM %s" % (column, table))}
            if not dependencies <= shas:
                return False
    return True


def restore(snapshot_dir, target_db_path, target_blob_dir):
    """Restore into new targets using SQLite's backup API.

    Return False for invalid snapshots, existing targets or copy failures.
    Verify DB integrity, row counts, original dependencies and manifest blob
    hashes before publishing any target. Failed attempts remove only their own
    files; existing targets are never overwritten. Unreferenced snapshot files are ignored.
    """
    snapshot_dir = Path(snapshot_dir)
    target_db_path = Path(target_db_path)
    target_blob_dir = Path(target_blob_dir)
    if (target_db_path.exists() or target_db_path.is_symlink()
            or target_blob_dir.exists() or target_blob_dir.is_symlink()):
        return False

    from .memory_service import host_memory_paths, _safe_control_path
    authority_path, marker = host_memory_paths(target_db_path)
    # Any existing continuity leaf belongs to its prior owner, including a
    # marker left by a failed/crashed publication. Never overwrite it on retry.
    if any(p.exists() or p.is_symlink() for p in (authority_path, marker)):
        return False
    if (target_blob_dir.resolve() in marker.resolve().parents or
            target_blob_dir.resolve() == marker.resolve()):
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
            src = sqlite3.connect((snapshot_dir / DB_FILENAME).resolve().as_uri() + "?mode=ro&immutable=1",
                                  uri=True)
            try:
                dst = sqlite3.connect(str(staged_db))
                try:
                    src.backup(dst)
                    dst.commit()
                    if (integrity_check(dst) != "ok"
                            or row_counts(dst) != manifest.get("row_counts")
                            or not _verify_database_blobs(dst, manifest)):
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
            _safe_control_path(marker)
            record = {'store_id':str(target_db_path.resolve()), 'store_epoch':uuid.uuid4().hex,
                      'recovery_id':uuid.uuid4().hex, 'state':'QUARANTINED'}
            staged_marker = Path(tmp) / 'memory-control.json'
            with staged_marker.open('x', encoding='utf-8') as stream:
                os.chmod(staged_marker, 0o600)
                json.dump(record, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            # Exclusive publication; never replace a concurrent owner's leaf.
            os.link(staged_marker, marker)
            staged_marker.unlink()
            directory = os.open(marker.parent, os.O_RDONLY)
            try:
                os.fsync(directory)  # Marker durable BEFORE database publication.
            finally:
                os.close(directory)
            # Once published, retain the marker even if DB link/cleanup fails.
            os.link(staged_db, target_db_path)
            published = True
            directory = os.open(target_db_path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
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
