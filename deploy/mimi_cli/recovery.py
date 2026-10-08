"""Offline Core byte recovery only; no consumer activation or restored authority.

Uses existing Core snapshot/restore and the actual installer/Core writer locks.
Finite package cleanup is inode/revision bound; never recursively delete a root.
Cooperating host writers are the boundary, not hostile same-UID isolation.
"""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time

from assisthub_core import backup, contracts

from .config import _unique, load_config, revision, safe_path, validate_config
from .install import _check_fence
from .uninstall import (_inventory, _lock, _prepare, _root, _runtime_inactive,
                        _verify_install_projections, distribution_root)

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_FILE_BYTES = 2 * 1024**3
MAX_PACKAGE_BYTES = 4 * 1024**3
MAX_BLOBS = 10000
MAX_TABLES = 256
_SHA = re.compile(r'[0-9a-f]{64}')
_TABLE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,127}')


def _report(state='failed', **facts):
    return dict(scope='core_only', state=state, full_ready=False,
                runtime_activated=False, activation_status='blocked', **facts)


def _reason(exc):
    text = str(exc)
    return text if isinstance(exc, ValueError) and text.replace('_', '').isalnum() else type(exc).__name__


def _safe(path):
    path = safe_path(path)
    if path == Path(path.anchor) or any(ord(c) < 32 for c in str(path)):
        raise ValueError('recovery_path_invalid')
    return path


def _directory(path):
    path = _safe(path)
    info = path.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError('recovery_directory_unsafe')
    return path


def _stamp(path):
    info = _safe(path).stat()
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)


def _scan(path, *, limit=MAX_FILE_BYTES, content=False):
    path = _safe(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    chunks, size, digest = [], 0, hashlib.sha256()
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_size > limit):
            raise ValueError('recovery_file_unsafe_or_oversized')
        before = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise ValueError('recovery_file_unsafe_or_oversized')
            digest.update(chunk)
            if content:
                chunks.append(chunk)
        after = os.fstat(stream.fileno())
        if before != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size) or _stamp(path) != before:
            raise ValueError('recovery_source_revision_conflict')
    return digest.hexdigest(), size, b''.join(chunks) if content else None


def _database(path):
    path = _safe(path)
    started = time.monotonic()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True, timeout=1)) as conn:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.set_progress_handler(lambda: time.monotonic()-started > 20, 1000)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        if (len(tables) > MAX_TABLES or not {'schema_meta', 'blobs'} <= set(tables)
                or not all(_TABLE.fullmatch(t) for t in tables)):
            raise ValueError('core_snapshot_tables_invalid')
        if backup.integrity_check(conn) != 'ok':
            raise ValueError('core_snapshot_integrity_failed')
        versions = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchall()
        if len(versions) != 1 or str(contracts.SCHEMA_VERSION) != versions[0][0]:
            raise ValueError('core_schema_incompatible')
        refs = [r[0] for r in conn.execute('SELECT sha256 FROM blobs').fetchmany(MAX_BLOBS+1)]
        if (len(refs) > MAX_BLOBS or not all(isinstance(s, str) and _SHA.fullmatch(s) for s in refs)
                or len(set(refs)) != len(refs)):
            raise ValueError('core_blob_references_invalid')
        return dict(schema_version=contracts.SCHEMA_VERSION, row_counts=backup.row_counts(conn), blobs=sorted(refs))


def _manifest(path):
    digest, size, raw = _scan(path, limit=MAX_MANIFEST_BYTES, content=True)
    value = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(value, dict) or set(value) != {'contract_version', 'schema_version', 'created_at', 'blobs', 'row_counts'}
            or value['contract_version'] != contracts.CONTRACT_VERSION
            or type(value['schema_version']) is not int or value['schema_version'] != contracts.SCHEMA_VERSION):
        raise ValueError('core_manifest_incompatible')
    timestamp = datetime.fromisoformat(value['created_at'])
    if timestamp.utcoffset() is None:
        raise ValueError('core_manifest_timestamp_invalid')
    refs, counts = value['blobs'], value['row_counts']
    if (not isinstance(refs, list) or len(refs) > MAX_BLOBS
            or not all(isinstance(s, str) and _SHA.fullmatch(s) for s in refs)
            or refs != sorted(set(refs)) or not isinstance(counts, dict)
            or len(counts) > MAX_TABLES
            or not all(isinstance(t, str) and _TABLE.fullmatch(t) and type(n) is int and 0 <= n < 2**63
                       for t, n in counts.items())):
        raise ValueError('core_manifest_invalid')
    return value, digest, size


def _inspect(snapshot_dir):
    root = _directory(snapshot_dir)
    identity = root.stat().st_dev, root.stat().st_ino
    if {p.name for p in root.iterdir()} != {'core.db', 'manifest.json', 'blobs'}:
        raise ValueError('core_snapshot_unrecognized_files')
    manifest, manifest_hash, total = _manifest(root/'manifest.json')
    blobs = _directory(root/'blobs')
    if {p.name for p in blobs.iterdir()} != set(manifest['blobs']):
        raise ValueError('core_snapshot_blob_set_mismatch')
    hashes = {'manifest.json': manifest_hash}
    hashes['core.db'], size, _ = _scan(root/'core.db')
    total += size
    for sha in manifest['blobs']:
        digest, size, _ = _scan(blobs/sha)
        total += size
        if digest != sha:
            raise ValueError('core_snapshot_blob_hash_mismatch')
        if total > MAX_PACKAGE_BYTES:
            raise ValueError('core_snapshot_size_limit')
        hashes['blobs/'+sha] = digest
    data = _database(root/'core.db')
    if data['row_counts'] != manifest['row_counts'] or data['blobs'] != manifest['blobs']:
        raise ValueError('core_snapshot_reference_or_count_mismatch')
    if (identity != (root.stat().st_dev, root.stat().st_ino)
            or {p.name for p in root.iterdir()} != {'core.db', 'manifest.json', 'blobs'}
            or {p.name for p in blobs.iterdir()} != set(manifest['blobs'])
            or any(_scan(root/n, limit=MAX_MANIFEST_BYTES if n=='manifest.json' else MAX_FILE_BYTES)[0] != h
                   for n, h in hashes.items())):
        raise ValueError('recovery_source_revision_conflict')
    return _report('verified_core_snapshot', snapshot=str(root), schema_version=data['schema_version'],
                   contract_version=contracts.CONTRACT_VERSION, blob_count=len(data['blobs']),
                   row_counts=data['row_counts'], bytes=total, fingerprint=hashes)


def verify_core_snapshot(snapshot_dir):
    try:
        return _inspect(snapshot_dir)
    except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
        return _report(reason=_reason(exc))


def _trust(root, fence):
    root = _root(root)
    _check_fence(fence, root)
    _runtime_inactive(root)
    if (root/'rollback-install.json').exists():
        raise ValueError('partial_install_requires_review')
    receipt = root.with_name(root.name+'.ownership.json')
    inventory, _, stamp = _inventory(root, receipt)
    _verify_install_projections(root, inventory)
    paths = _prepare(root, inventory)
    if len(paths) != len(inventory['files']):
        raise ValueError('owned_install_path_missing')
    validate_config(load_config(root/'config/desired.json'))
    return stamp, {str(p): v[0] for p, v in paths.items()}


def _source(root):
    db, blobs = _safe(root/'data/core.sqlite3'), _directory(root/'data/blobs')
    if any(c in str(db) for c in ('?', '#', '%')):
        raise ValueError('core_backup_uri_path_unsupported')
    if any(_safe(Path(str(db)+suffix)).exists() for suffix in ('-wal', '-shm', '-journal')):
        raise ValueError('core_source_journal_unresolved')
    hashes = {'data/core.sqlite3': _scan(db)[0]}
    data = _database(db)
    total = db.stat().st_size
    for sha in data['blobs']:
        digest, size, _ = _scan(blobs/sha)
        if digest != sha:
            raise ValueError('core_source_blob_missing_or_modified')
        total += size
        if total > MAX_PACKAGE_BYTES:
            raise ValueError('core_snapshot_size_limit')
        hashes['data/blobs/'+sha] = digest
    return data, hashes


def _destination(path, source):
    path, source = _safe(path), _safe(source)
    if path.is_relative_to(source) or source.is_relative_to(path):
        raise ValueError('isolated_destination_required')
    _directory(path.parent)
    if path.exists():
        raise ValueError('recovery_target_exists')
    return path


def _remember(path, owned):
    if path.exists() and not path.is_symlink():
        info = path.stat()
        if stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode):
            owned.setdefault(path, (info.st_dev, info.st_ino, None if path.is_dir() else (info.st_mtime_ns, info.st_size)))


def _mkdir(path, owned):
    path.mkdir(mode=0o700)  # Exclusive; never touch an existing empty target.
    _remember(path, owned)


def _outputs(root, refs, owned, *, db='core.db', manifest=True):
    # Core owns these finite names in our exclusive private, unpublished root.
    files = [root/'blobs', root/db, *(root/'blobs'/s for s in refs)]
    if manifest:
        files.append(root/'manifest.json')
    for path in files:
        _remember(path, owned)


def _sqlite_sidecars(db, owned):
    for suffix in ('-wal', '-shm', '-journal'):
        _remember(Path(str(db)+suffix), owned)


def _cleanup(owned):
    unresolved = []
    for path, stamp in sorted(owned.items(), key=lambda item: len(item[0].parts), reverse=True):
        try:
            if not path.exists() and not path.is_symlink():
                continue
            info = _safe(path).stat()
            current = (info.st_dev, info.st_ino, None if stat.S_ISDIR(info.st_mode) else (info.st_mtime_ns, info.st_size))
            if current != stamp:
                raise ValueError('cleanup_revision_conflict')
            path.rmdir() if stat.S_ISDIR(info.st_mode) else path.unlink()
        except (OSError, ValueError):
            unresolved.append(str(path))
    return unresolved


def _sync(path):
    fd = os.open(_directory(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _link_package(source, destination, refs, checked, owned):
    _mkdir(destination/'blobs', owned)
    for name in [*('blobs/'+s for s in refs), 'core.db', 'manifest.json']:
        if _scan(source/name)[0] != checked['fingerprint'][name]:
            raise ValueError('recovery_source_revision_conflict')
        os.link(source/name, destination/name, follow_symlinks=False)
        _remember(destination/name, owned)


def backup_core(root, destination, *, fence):
    stage_owned, seed_owned, published = {}, {}, {}
    report = _report()
    try:
        root = _root(root)
        trusted = _trust(root, fence)
        destination = _destination(destination, root)
        distribution = _safe(distribution_root())
        if destination.is_relative_to(distribution) or distribution.is_relative_to(destination):
            raise ValueError('external_backup_destination_required')
        with _lock(root/'data/core.sqlite3.lock', 0o644):
            _runtime_inactive(root)
            source, source_hashes = _source(root)
            stage = Path(tempfile.mkdtemp(prefix='.core-backup-', dir=destination.parent))
            _remember(stage, stage_owned)
            # Core's mode=ro connection can create WAL/SHM beside a WAL-mode DB.
            # A private hard-link read view of the SAME fenced, journal-free inode
            # confines those temporary SQLite files; this is not a raw DB backup.
            _mkdir(stage/'input', seed_owned)
            seed = stage/'input/core.sqlite3'
            os.link(root/'data/core.sqlite3', seed, follow_symlinks=False)
            _remember(seed, seed_owned)
            try:
                backup.snapshot(seed, root/'data/blobs', stage)
            finally:
                _outputs(stage, source['blobs'], stage_owned)
                _sqlite_sidecars(seed, seed_owned)
            if _cleanup(seed_owned):
                raise ValueError('unpublished_cleanup_required')
            os.chmod(stage/'blobs', 0o700)
            for path in (stage/'core.db', stage/'manifest.json', *(stage/'blobs'/s for s in source['blobs'])):
                os.chmod(_safe(path), 0o600)
            checked = _inspect(stage)
            if _source(root) != (source, source_hashes) or _trust(root, fence) != trusted:
                raise ValueError('recovery_source_revision_conflict')
            _mkdir(destination, published)
            # Exclusive hard links, with manifest LAST; never rename over a target.
            _link_package(stage, destination, source['blobs'], checked, published)
            _sync(destination/'blobs'); _sync(destination); _sync(destination.parent)
            final = _inspect(destination)
            if (final['fingerprint'] != checked['fingerprint'] or _trust(root, fence) != trusted
                    or _source(root) != (source, source_hashes)):
                raise ValueError('recovery_source_revision_conflict')
            report = dict(final, state='backed_up_core', snapshot=str(destination))
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error) as exc:
        report = _report(reason=_reason(exc))
    finally:
        unresolved = _cleanup(seed_owned) + _cleanup(stage_owned)
        if report['state'] != 'backed_up_core':
            unresolved += _cleanup(published)
        if unresolved:
            report.update(cleanup_required=True, cleanup_paths=unresolved)
            if report['state'] == 'backed_up_core':
                report.update(state='failed', reason='unpublished_cleanup_required')
    return report


def restore_core_isolated(snapshot_dir, target_root):
    owned, stage_owned = {}, {}
    report = _report()
    try:
        checked = verify_core_snapshot(snapshot_dir)  # Verify before creating ANY target.
        if checked['state'] != 'verified_core_snapshot':
            return checked
        snapshot = _directory(snapshot_dir)
        target = _destination(target_root, snapshot)
        refs = sorted(n.split('/', 1)[1] for n in checked['fingerprint'] if n.startswith('blobs/'))
        # Reuse Core restore unmodified, confining its readonly SQLite sidecars to
        # an owned temporary hard-link view rather than mutating the snapshot.
        stage = Path(tempfile.mkdtemp(prefix='.core-restore-', dir=target.parent))
        _remember(stage, stage_owned)
        _link_package(snapshot, stage, refs, checked, stage_owned)
        _inspect(stage)
        _mkdir(target, owned)
        _mkdir(target/'data', owned)
        try:
            restored = backup.restore(stage, target/'data/core.sqlite3', target/'data/blobs')
        finally:
            _sqlite_sidecars(stage/'core.db', stage_owned)
        if restored is not True:
            raise ValueError('core_restore_failed')
        # A False/raised Core restore does not attest ownership of a target another
        # writer created. Core already cleans its own failed copies; preserve all
        # remaining unclaimed targets instead of adopting them during cleanup.
        _outputs(target/'data', refs, owned, db='core.sqlite3', manifest=False)
        os.chmod(target/'data/blobs', 0o700)
        for path in (target/'data/core.sqlite3', *(target/'data/blobs'/s for s in refs)):
            os.chmod(_safe(path), 0o600)
        data, _ = _source(target)
        if data['row_counts'] != checked['row_counts'] or data['blobs'] != refs:
            raise ValueError('core_restored_data_mismatch')
        current = verify_core_snapshot(snapshot)
        if current['state'] != 'verified_core_snapshot' or current['fingerprint'] != checked['fingerprint']:
            raise ValueError('recovery_source_revision_conflict')
        _sync(target/'data/blobs'); _sync(target/'data'); _sync(target); _sync(target.parent)
        report = _report('restored_offline_core', target=str(target), blob_count=len(refs),
                         schema_version=data['schema_version'], contract_version=contracts.CONTRACT_VERSION,
                         row_counts=data['row_counts'])
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error) as exc:
        report = _report(reason=_reason(exc))
    finally:
        unresolved = _cleanup(stage_owned)
        if report['state'] != 'restored_offline_core':
            unresolved += _cleanup(owned)
        if unresolved:
            report.update(cleanup_required=True, cleanup_paths=unresolved)
            if report['state'] == 'restored_offline_core':
                report.update(state='failed', reason='unpublished_cleanup_required')
    return report
