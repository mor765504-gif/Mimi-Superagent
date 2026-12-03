"""Bounded offline recovery; explicit host ports for full consumer readiness.

Uses existing Core snapshot/restore and the actual installer/Core writer locks.
Finite package cleanup is inode/revision bound; never recursively delete a root.
Cooperating host writers are the boundary, not hostile same-UID isolation.
"""
from contextlib import ExitStack, closing, contextmanager, nullcontext
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
import uuid
from urllib.parse import quote_from_bytes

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
FULL_DOMAINS = ('mail', 'spool', 'memory', 'multimodal', 'calendar', 'product', 'delivery')
_SHA = re.compile(r'[0-9a-f]{64}')
_TABLE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,127}')
_SQLITE_SIDECARS = ('-wal', '-shm', '-journal')


def _report(state='failed', **facts):
    return dict(scope='core_only', state=state, full_ready=False,
                runtime_activated=False, activation_status='blocked', **facts)


def _safe_text(exc):
    try:
        text = str(exc)
    except BaseException:
        # Diagnostics must never interrupt rollback, even for a broken __str__.
        text = f'<unprintable {type(exc).__name__}>'
    return text[:4096]


def _reason(exc, *, text=None):
    if text is None:
        text = _safe_text(exc)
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
    uri = path.as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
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
    if total > MAX_PACKAGE_BYTES:
        raise ValueError('core_snapshot_size_limit')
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


def _require_no_sidecars(db):
    for suffix in _SQLITE_SIDECARS:
        try:
            db.with_name(db.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError('core_source_journal_unresolved')


def _source(root):
    db, blobs = _safe(root/'data/core.sqlite3'), _directory(root/'data/blobs')
    _require_no_sidecars(db)
    digest, total, _ = _scan(db)
    if total > MAX_PACKAGE_BYTES:
        raise ValueError('core_snapshot_size_limit')
    hashes = {'data/core.sqlite3': digest}
    data = _database(db)
    for sha in data['blobs']:
        digest, size, _ = _scan(blobs/sha)
        if digest != sha:
            raise ValueError('core_source_blob_missing_or_modified')
        total += size
        if total > MAX_PACKAGE_BYTES:
            raise ValueError('core_snapshot_size_limit')
        hashes['data/blobs/'+sha] = digest
    _require_no_sidecars(db)
    return data, hashes


class _SQLiteBackupPath(os.PathLike):
    """Adapt Core's URI interpolation while preserving its filesystem checks."""

    def __init__(self, path):
        self.path = path

    def __fspath__(self):
        return os.fspath(self.path)

    def __str__(self):
        return quote_from_bytes(os.fsencode(self.path), safe='/')


def _backup_source(path):
    path = _safe(path)
    # Core builds file:<str(path)>?mode=ro. Path(path) is also used to locate
    # the original inode and its Memory controls before opening SQLite.
    adapted = _SQLiteBackupPath(path)
    return path if str(adapted) == os.fspath(path) else adapted


def _destination(path, source):
    path, source = _safe(path), _safe(source)
    if path.is_relative_to(source) or source.is_relative_to(path):
        raise ValueError('isolated_destination_required')
    _directory(path.parent)
    if path.exists():
        raise ValueError('recovery_target_exists')
    # Lexically distinct paths can name the same directory on macOS volumes.
    if any(parent.samefile(source) for parent in path.parents):
        raise ValueError('isolated_destination_required')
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
    for suffix in _SQLITE_SIDECARS:
        _remember(db.with_name(db.name + suffix), owned)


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
    return _backup_core(root, destination, fence=fence)


def _offline_memory_check(contract, db):
    paths = getattr(contract, 'paths', None)
    controls = (paths(db) if callable(paths) else
                (Path(str(db)+'.memory-authority.json'), Path(str(db)+'.memory-control.json')))
    # Check the ORIGINAL host path before making a seed. An alias without
    # controls cannot certify a different process's live Memory authority.
    if any(Path(p).exists() or Path(p).is_symlink() for p in controls):
        raise ValueError('memory_current_authority_unavailable' if contract is not None
                         else 'memory_current_authority_contract_missing')


def _backup_core(root, destination, *, fence, core_locked=False, memory_contract=None):
    stage_owned, seed_owned, published = {}, {}, {}
    report = _report()
    try:
        root = _root(root)
        trusted = _trust(root, fence)
        destination = _destination(destination, root)
        distribution = _safe(distribution_root())
        if destination.is_relative_to(distribution) or distribution.is_relative_to(destination):
            raise ValueError('external_backup_destination_required')
        memory_contract = memory_contract or _memory_contract()
        bound = (memory_contract.source_guard(root/'data/core.sqlite3', root/'data/blobs')
                 if callable(getattr(memory_contract, 'source_guard', None)) else None)
        # A supplied live B04 Store already owns Core's lifetime flock. Its
        # snapshot method holds the actual writer/currentness boundary; a second
        # flock/Store would reject the legitimate owner instead of fencing it.
        with (nullcontext() if core_locked or bound is not None else _lock(root/'data/core.sqlite3.lock', 0o644)):
            _runtime_inactive(root)
            if bound is None:
                _offline_memory_check(memory_contract, root/'data/core.sqlite3')
                source, source_hashes = _source(root)
            else:
                source, source_hashes = None, None
                bound_status = bound.status()
            stage = Path(tempfile.mkdtemp(prefix='.core-backup-', dir=destination.parent))
            _remember(stage, stage_owned)
            # Core's mode=ro connection can create WAL/SHM beside a WAL-mode DB.
            # A private hard-link read view of the SAME fenced, journal-free inode
            # confines those temporary SQLite files; this is not a raw DB backup.
            seed = None
            if bound is None:
                # B04 reserves even absent control siblings outside the package.
                # Keep the read view beside, rather than inside, the output root.
                seed_root = Path(tempfile.mkdtemp(prefix='.core-backup-input-', dir=destination.parent))
                _remember(seed_root, seed_owned)
                seed = seed_root/'core.sqlite3'
                os.link(root/'data/core.sqlite3', seed, follow_symlinks=False)
                _remember(seed, seed_owned)
            try:
                if bound is None:
                    backup.snapshot(_backup_source(seed), root/'data/blobs', stage)
                else:
                    # The guard is bound to the ORIGINAL DB, never the hard-link seed.
                    memory_contract.snapshot(root/'data/core.sqlite3', root/'data/blobs', stage)
            finally:
                _outputs(stage, source['blobs'] if source is not None else [], stage_owned)
                if seed is not None:_sqlite_sidecars(seed, seed_owned)
            if source is None:
                manifest, _, _ = _manifest(stage/'manifest.json')
                source = dict(blobs=manifest['blobs'])
                _outputs(stage, source['blobs'], stage_owned)
            if _cleanup(seed_owned):
                raise ValueError('unpublished_cleanup_required')
            os.chmod(stage/'blobs', 0o700)
            for path in (stage/'core.db', stage/'manifest.json', *(stage/'blobs'/s for s in source['blobs'])):
                os.chmod(_safe(path), 0o600)
            checked = _inspect(stage)
            def unchanged():
                if bound is None:
                    _offline_memory_check(memory_contract, root/'data/core.sqlite3')
                    return _source(root) == (source, source_hashes)
                status = bound.status()
                return all(status.get(k) == bound_status.get(k) for k in ('store_id','store_epoch','state','authority_state'))
            if not unchanged() or _trust(root, fence) != trusted:
                raise ValueError('recovery_source_revision_conflict')
            _mkdir(destination, published)
            # Exclusive hard links, with manifest LAST; never rename over a target.
            _link_package(stage, destination, source['blobs'], checked, published)
            _sync(destination/'blobs'); _sync(destination); _sync(destination.parent)
            final = _inspect(destination)
            if (final['fingerprint'] != checked['fingerprint'] or _trust(root, fence) != trusted
                    or not unchanged()):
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


def restore_core_isolated(snapshot_dir, target_root, *, memory_contract=None):
    return _restore_core_isolated(snapshot_dir, target_root, memory_contract=memory_contract)


def _restore_core_isolated(snapshot_dir, target_root, *, memory_contract=None, prepared=False):
    owned, stage_owned = {}, {}
    report = _report()
    try:
        checked = verify_core_snapshot(snapshot_dir)  # Verify before creating ANY target.
        if checked['state'] != 'verified_core_snapshot':
            return checked
        snapshot = _directory(snapshot_dir)
        target = _directory(target_root) if prepared else _destination(target_root, snapshot)
        refs = sorted(n.split('/', 1)[1] for n in checked['fingerprint'] if n.startswith('blobs/'))
        # Reuse Core restore unmodified, confining its readonly SQLite sidecars to
        # an owned temporary hard-link view rather than mutating the snapshot.
        stage = Path(tempfile.mkdtemp(prefix='.core-restore-', dir=target.parent))
        _remember(stage, stage_owned)
        _link_package(snapshot, stage, refs, checked, stage_owned)
        _inspect(stage)
        if not prepared:
            _mkdir(target, owned)
            _mkdir(target/'data', owned)
        else:
            _directory(target/'data')
        try:
            memory_contract = memory_contract or _memory_contract()
            restored = (backup.restore(stage, target/'data/core.sqlite3', target/'data/blobs')
                        if memory_contract is None else
                        memory_contract.restore(stage, target/'data/core.sqlite3', target/'data/blobs'))
        finally:
            _sqlite_sidecars(stage/'core.db', stage_owned)
        if restored is not True:
            raise ValueError('core_restore_failed')
        # A False/raised Core restore does not attest ownership of a target another
        # writer created. Core already cleans its own failed copies; preserve all
        # remaining unclaimed targets instead of adopting them during cleanup.
        _outputs(target/'data', refs, owned, db='core.sqlite3', manifest=False)
        controls = _memory_outputs(memory_contract, target/'data/core.sqlite3')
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
                         row_counts=data['row_counts'], control_outputs=controls, authority_restored=False,
                         data_outputs=[dict(path=str(p),identity=list(stamp[:2]),revision=revision(p))
                                       for p,stamp in owned.items() if p.is_file()])
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error) as exc:
        report = _report(reason=_reason(exc))
        if memory_contract is not None and 'target' in locals():
            try: report['control_outputs'] = _memory_outputs(memory_contract, target/'data/core.sqlite3')
            except (OSError, ValueError, TypeError): pass
    finally:
        unresolved = _cleanup(stage_owned)
        if report['state'] != 'restored_offline_core':
            unresolved += _cleanup(owned)
        if unresolved:
            report.update(cleanup_required=True, cleanup_paths=unresolved)
            if report['state'] == 'restored_offline_core':
                report.update(state='failed', reason='unpublished_cleanup_required')
    return report


class CoreMemoryContract:
    """B04 bridge: host-supplied functions, no authority adoption or marker copying.

    Construct explicitly for contract tests. Automatic resolution requires B04's
    actual exported host_memory_paths/bound_snapshot_guard functions. Neither
    lookup opens Store nor provisions current authority.
    """
    def __init__(self, paths, bound_guard):
        self.paths, self.bound_guard = paths, bound_guard

    def snapshot(self, db, blobs, destination):
        guard = self.bound_guard(db)
        return backup.snapshot(_backup_source(db), blobs, destination, recovery_guard=guard)

    def source_guard(self, db, blobs):
        guard = self.bound_guard(db)
        if guard is not None:
            status = guard.status()
            if (_safe(guard.store.db_path) != _safe(db) or _safe(guard.store.blob_dir) != _safe(blobs)
                    or status.get('state') != 'READY' or status.get('authority_state') != 'current'):
                raise ValueError('memory_snapshot_binding_mismatch')
        return guard

    def restore(self, snapshot, db, blobs):
        authority, marker = map(_safe, self.paths(db))
        if any(p.exists() for p in (authority, marker)):
            raise ValueError('memory_continuity_exists')
        return backup.restore(snapshot, db, blobs)

    def outputs(self, db):
        authority, marker = map(_safe, self.paths(db))
        if authority.exists():
            raise ValueError('memory_authority_must_not_be_restored')
        _, _, raw = _scan(marker, limit=MAX_MANIFEST_BYTES, content=True)
        value = json.loads(raw, object_pairs_hook=_unique)
        if (not isinstance(value, dict) or value.get('state') != 'QUARANTINED'
                or value.get('store_id') != str(_safe(db))
                or set(value) != {'store_id','store_epoch','recovery_id','state'}
                or not all(isinstance(value.get(k), str) and re.fullmatch('[0-9a-f]{32}',value[k])
                           for k in ('store_epoch', 'recovery_id'))
                or stat.S_IMODE(marker.stat().st_mode) != 0o600):
            raise ValueError('memory_quarantine_output_invalid')
        return [dict(path=str(marker), revision=revision(marker), identity=list(_stamp(marker)[:2]),
                     state='QUARANTINED', retained=True)]


def _memory_contract():
    from assisthub_core import memory_service
    paths = getattr(memory_service, 'host_memory_paths', None)
    guard = getattr(memory_service, 'bound_snapshot_guard', None)
    return CoreMemoryContract(paths, guard) if callable(paths) and callable(guard) else None


def _memory_outputs(contract, db):
    # These controls are NEVER adopted into _cleanup. B04 deliberately retains
    # quarantine after a failed DB publication; a retry must not erase that fence.
    if contract is None:return []
    outputs=contract.outputs(db)
    # A host hook's claim is not a substitute for B04's actual final-path leaf.
    required=CoreMemoryContract(lambda p:(Path(str(p)+'.memory-authority.json'),
        Path(str(p)+'.memory-control.json')),None).outputs(db)
    if outputs != required:raise ValueError('memory_output_ownership_mismatch')
    return outputs


# Finite Core + one explicit Lark StateStore package; no authority snapshot.
def _lark_report(state='failed', **facts):
    return dict(_report(state), scope='core_lark', **facts)


def _state_bytes(path):
    digest, _, raw = _scan(path, limit=MAX_MANIFEST_BYTES, content=True)
    value = json.loads(raw, object_pairs_hook=_unique)
    json.dumps(value, allow_nan=False)  # Reject non-JSON timing/body values before publication.
    if (not isinstance(value,dict) or type(value.get('version')) is not int or value['version']!=1
            or not {'current','last_as_of','notified','pending_notification','deliveries'}<=set(value)
            or not isinstance(value['deliveries'],list)
            or any(not isinstance(value.get(k,{}),dict) for k in ('briefs','brief_tests','brief_last_success'))):
        raise ValueError('lark_snapshot_state_invalid')
    return digest,raw,value


def _write_bytes(path, raw, owned):
    path=_safe(path)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as stream:
        try:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        finally:
            info=os.fstat(stream.fileno())
            owned.setdefault(path,(info.st_dev,info.st_ino,(info.st_mtime_ns,info.st_size)))


def _copy_committed(source, destination, row, owned):
    """Bounded streaming copy; cleanup tracks our fd, not a replacement inode."""
    source, destination = _safe(source), _safe(destination)
    before = _stamp(source)
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as incoming:
        info = os.fstat(incoming.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_size != row['size']:
            raise ValueError('domain_file_revision_mismatch')
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as outgoing:
            digest, size = hashlib.sha256(), 0
            try:
                while chunk := incoming.read(1024 * 1024):
                    size += len(chunk)
                    if size > row['size']: raise ValueError('domain_file_revision_mismatch')
                    digest.update(chunk); outgoing.write(chunk)
                outgoing.flush(); os.fsync(outgoing.fileno())
                if (digest.hexdigest(), size) != (row['sha256'], row['size']) or _stamp(source) != before:
                    raise ValueError('domain_file_revision_mismatch')
            finally:
                info = os.fstat(outgoing.fileno())
                owned[destination] = info.st_dev, info.st_ino, (info.st_mtime_ns, info.st_size)


def _core_package_owned(root, checked, owned):
    for path in (root,root/'blobs',*(root/n for n in checked['fingerprint'])):
        _remember(path,owned)


def _inspect_core_lark(snapshot_dir):
    root=_directory(snapshot_dir)
    if {p.name for p in root.iterdir()}!= {'core','lark-state.json','recovery.json'}:
        raise ValueError('lark_snapshot_unrecognized_files')
    _,_,raw=_scan(root/'recovery.json',limit=MAX_MANIFEST_BYTES,content=True)
    meta=json.loads(raw,object_pairs_hook=_unique)
    if (not isinstance(meta,dict) or set(meta)!= {'version','scope','owner_ref','chat_id','state_sha256','core_fingerprint'}
            or type(meta['version']) is not int or meta['version']!=1 or meta['scope']!='core_lark'
            or not all(isinstance(meta[k],str) and meta[k] and meta[k]==meta[k].strip()
                       for k in ('owner_ref','chat_id','state_sha256'))):
        raise ValueError('lark_snapshot_manifest_invalid')
    core=_inspect(root/'core')
    digest,_,_=_state_bytes(root/'lark-state.json')
    if digest!=meta['state_sha256'] or core['fingerprint']!=meta['core_fingerprint']:
        raise ValueError('lark_snapshot_revision_mismatch')
    fingerprints={'lark-state.json':digest,'recovery.json':_scan(root/'recovery.json')[0],
                  **{'core/'+k:v for k,v in core['fingerprint'].items()}}
    if any(_scan(root/k)[0]!=v for k,v in fingerprints.items()):
        raise ValueError('recovery_source_revision_conflict')
    return _lark_report('verified_core_lark_snapshot',snapshot=str(root),fingerprint=fingerprints,
        owner_ref=meta['owner_ref'],chat_id=meta['chat_id'],state_sha256=digest,
        blob_count=core['blob_count'],schema_version=core['schema_version'],row_counts=core['row_counts'])


def verify_core_lark_snapshot(snapshot_dir):
    try: return _inspect_core_lark(snapshot_dir)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error) as exc:
        return _lark_report(reason=_reason(exc))


def backup_core_lark(root,destination,*,fence,lark_state,lark_chat_id):
    from adapters.lark_status.state import StateStore
    owned,published={},{}
    report=_lark_report()
    try:
        root=_root(root); trusted=_trust(root,fence)
        destination=_destination(destination,root)
        distribution=_safe(distribution_root())
        if destination.is_relative_to(distribution) or distribution.is_relative_to(destination):
            raise ValueError('external_backup_destination_required')
        path=_safe(lark_state);_directory(path.parent)
        if not isinstance(lark_chat_id,str) or not lark_chat_id.strip() or any(ord(c)<32 for c in lark_chat_id):
            raise ValueError('lark_target_required')
        with StateStore(path).locked(blocking=False):
            memory_contract=_memory_contract()
            bound=(memory_contract.source_guard(root/'data/core.sqlite3',root/'data/blobs')
                   if memory_contract is not None else None)
            with (nullcontext() if bound is not None else _lock(root/'data/core.sqlite3.lock',0o644)):
                _runtime_inactive(root)
                state_sha,raw,_=_state_bytes(path)
                stage=Path(tempfile.mkdtemp(prefix='.core-lark-backup-',dir=destination.parent));_remember(stage,owned)
                core=_backup_core(root,stage/'core',fence=fence,core_locked=True,memory_contract=memory_contract)
                if core['state']!='backed_up_core':raise ValueError(core.get('reason','core_backup_failed'))
                _core_package_owned(stage/'core',core,owned)
                _write_bytes(stage/'lark-state.json',raw,owned)
                meta=dict(version=1,scope='core_lark',owner_ref=load_config(root/'config/desired.json')['memory']['owner_ref'],
                          chat_id=lark_chat_id,state_sha256=state_sha,core_fingerprint=core['fingerprint'])
                _write_bytes(stage/'recovery.json',json.dumps(meta,sort_keys=True).encode(),owned)
                checked=_inspect_core_lark(stage)
                if _state_bytes(path)[0]!=state_sha or _trust(root,fence)!=trusted:
                    raise ValueError('recovery_source_revision_conflict')
                _mkdir(destination,published);_mkdir(destination/'core',published);_mkdir(destination/'core/blobs',published)
                # Complete manifest last. Only this finite verified set is published.
                names=[k for k in checked['fingerprint'] if k!='recovery.json']+['recovery.json']
                for name in names:
                    if _scan(stage/name)[0]!=checked['fingerprint'][name]:raise ValueError('recovery_source_revision_conflict')
                    os.link(stage/name,destination/name,follow_symlinks=False);_remember(destination/name,published)
                for directory in (destination/'core/blobs',destination/'core',destination,destination.parent):_sync(directory)
                final=_inspect_core_lark(destination)
                if final['fingerprint']!=checked['fingerprint'] or _state_bytes(path)[0]!=state_sha or _trust(root,fence)!=trusted:
                    raise ValueError('recovery_source_revision_conflict')
                report=dict(final,state='backed_up_core_lark')
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error) as exc:
        report=_lark_report(reason=_reason(exc))
    finally:
        unresolved=_cleanup(owned)
        if report['state']!='backed_up_core_lark':unresolved+=_cleanup(published)
        if unresolved:report.update(state='failed',cleanup_required=True,cleanup_paths=unresolved)
    return report


def restore_core_lark_isolated(snapshot_dir,target_root):
    from .install import install_fence
    from adapters.lark_status.state import (StateStore,RECOVERY_MARKER,RECOVERY_RECEIPT,
        protected_state,write_recovery_json,_aware)
    import uuid
    owned,stage_owned,guard_owned={},{},{}
    report=_lark_report()
    try:
        checked=_inspect_core_lark(snapshot_dir)  # BEFORE any target creation.
        snapshot=_directory(snapshot_dir);target=_destination(target_root,snapshot)
        stage=Path(tempfile.mkdtemp(prefix='.core-lark-restore-',dir=target.parent));_remember(stage,stage_owned)
        # Copy finite verified package into an unpublished view; no existing data overwritten.
        _mkdir(target,owned)
        with install_fence(target) as fence:
            _remember(target/'.install.lock',owned)
            _mkdir(target/'lark',owned);_mkdir(target/'data',owned)
            state_path=target/'lark/state.json';store=StateStore(state_path)
            with store.locked(blocking=False):
                _remember(Path(str(state_path)+'.lock'),owned)
                with _lock(target/'data/core.sqlite3.lock',0o644):
                    _remember(target/'data/core.sqlite3.lock',owned)
                    refs=[k[11:] for k in checked['fingerprint'] if k.startswith('core/blobs/')]
                    digest,_,state=_state_bytes(snapshot/'lark-state.json')
                    now=datetime.now(timezone.utc)
                    date=now.astimezone(timezone(timedelta(hours=8))).date().isoformat()
                    dates=[date]
                    observed=[now]
                    for key,record in state.get('briefs',{}).items():
                        candidate=record.get('date',key.split(':')[0]) if isinstance(record,dict) else ''
                        try: dates.append(datetime.fromisoformat(candidate).date().isoformat())
                        except (ValueError,TypeError): pass
                    records=[state.get('current') or {},*state['deliveries'],
                             *state.get('briefs',{}).values(),*state.get('brief_tests',{}).values()]
                    for record in records:
                        if not isinstance(record,dict): continue
                        for key in ('at','sent_at','first_attempt_at'):
                            try: observed.append(_aware(record.get(key)))
                            except (ValueError,TypeError): pass
                    restore_id=uuid.uuid4().hex
                    receipt=dict(version=1,scope='core_lark',id=restore_id,state_path=str(state_path),
                        owner_ref=checked['owner_ref'],chat_id=checked['chat_id'],restored_at=now.isoformat(),
                        not_before_date=max(dates),source_state_sha256=digest,protected=protected_state(state),
                        authority=None,last_observed_at=max(observed).isoformat())
                    state[RECOVERY_MARKER]=dict(version=1,id=restore_id)
                    # Receipt FIRST: absent/missing marker then fails closed in the
                    # real consumer. No Core or Lark data is visible before it.
                    write_recovery_json(target/RECOVERY_RECEIPT,receipt);_remember(target/RECOVERY_RECEIPT,guard_owned)
                    _write_bytes(state_path,json.dumps(state,ensure_ascii=False).encode(),owned)
                    if store.restore_receipt(store.load()) is None:raise ValueError('recovery_guard_missing_or_corrupt')
                    # B04 must create its control for THIS final DB path before
                    # publication. Never restore elsewhere and hard-link the DB.
                    core=_restore_core_isolated(snapshot/'core',target,prepared=True)
                    if core['state']!='restored_offline_core':raise ValueError(core.get('reason','core_restore_failed'))
                    _outputs(target/'data',refs,owned,db='core.sqlite3',manifest=False)
                    current=_inspect_core_lark(snapshot)
                    if current['fingerprint']!=checked['fingerprint']:raise ValueError('recovery_source_revision_conflict')
                    _check_fence(fence,target)
                    for directory in (target/'data/blobs',target/'data',target/'lark',target,target.parent):_sync(directory)
                    _write_bytes(target/'recovery-complete.json',json.dumps(dict(
                        version=1,scope='core_lark',id=restore_id)).encode(),owned)
                    _sync(target)
                    report=_lark_report('restored_offline_core_lark',target=str(target),lark_state=str(state_path),
                        blob_count=checked['blob_count'],row_counts=checked['row_counts'],
                        control_outputs=core['control_outputs'],authority_restored=False,
                        completion=str(target/'recovery-complete.json'),quarantine_enforcement='lark_state_consumer')
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error) as exc:
        report=_lark_report(reason=_reason(exc))
    finally:
        unresolved=_cleanup(stage_owned)
        if report['state']!='restored_offline_core_lark':
            unresolved+=_cleanup(owned)
            if not unresolved:unresolved+=_cleanup(guard_owned)
            elif guard_owned:report['retained_guard_paths']=[str(p) for p in guard_owned]
        if unresolved:report.update(state='failed',cleanup_required=True,cleanup_paths=unresolved)
    return report


def authorize_lark_brief(target_root,host_config):
    """Explicit post-restore host operation: NEW daily identity only, no sends/RPC."""
    from .install import install_fence
    from adapters.lark_status.state import (StateStore,current_host_config,write_recovery_json,_aware)
    report=_lark_report()
    try:
        target=_directory(target_root);config_path=_safe(host_config)
        if config_path.is_relative_to(target):raise ValueError('fresh_external_host_config_required')
        with install_fence(target) as fence:
            _runtime_inactive(target)
            store=StateStore(target/'lark/state.json')
            with store.locked(blocking=False):
                with _lock(target/'data/core.sqlite3.lock',0o644):
                    found=store.restore_receipt(store.load())
                    if found is None:raise ValueError('restored_lark_receipt_required')
                    path,receipt,stamp=found
                    config,credentials,config_sha,credential_sha=current_host_config(config_path)
                    if (config['owner_ref']!=receipt['owner_ref'] or config['chat_id']!=receipt['chat_id']
                            or config['state_path']!=receipt['state_path']
                            or Path(config['credential_file']).is_relative_to(target)):
                        raise ValueError('recovery_current_authority_binding_mismatch')
                    now=datetime.now(timezone.utc)
                    if now<_aware(receipt['last_observed_at']):raise ValueError('recovery_clock_rollback')
                    receipt['authority']=dict(config_path=str(config_path),config_sha256=config_sha,
                        credential_sha256=credential_sha,authorized_at=now.isoformat())
                    receipt['last_observed_at']=now.isoformat()
                    _check_fence(fence,target);_runtime_inactive(target)
                    # Recheck current host sources before receipt CAS; no secrets in receipt.
                    if current_host_config(config_path)[2:]!=(config_sha,credential_sha):
                        raise ValueError('recovery_current_authority_changed')
                    write_recovery_json(path,receipt,expected=stamp)
                    report=_lark_report('authorized_new_daily_brief',target=str(target),
                        authorized_scope='new_daily_brief_only',old_effects='unresolved')
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error) as exc:
        report=_lark_report(reason=_reason(exc))
        if str(exc) in ('recovery_receipt_invalidated','recovery_receipt_publication_uncertain'):
            report['recovery_required']=True
    return report


# Full-package contract is finite, host injected, and intentionally independent
# of config labels/capability discovery. A port has data_root/control_root and
# status, snapshot_fence, snapshot_manifest, begin_restore, restore_copy,
# reconcile, activate, abort (the MM lifecycle signatures). Optional
# quarantine(receipt) declares that activation is reversible. snapshot_manifest
# returns b14-domain/1 below; restore_copy alone owns domain writes/cleanup.
# Memory additionally has core_contract.snapshot/restore/outputs. A port's
# status must attest the five positive assertions in _domain_blockers. These
# are host attestations, never fields taken from the archived manifest.
_PORT_METHODS = ('status', 'snapshot_fence', 'snapshot_manifest', 'begin_restore',
                 'restore_copy', 'reconcile', 'activate', 'abort')
_PROOFS = ('coverage_complete', 'uncertain_effects_preserved', 'withdrawals_preserved',
           'eligible_new_operation')


def _full_report(state='failed', **facts):
    return dict(scope='full', state=state, full_ready=False, runtime_activated=False,
                activation_status='blocked', **facts)


def _host_ports(ports):
    values = dict(ports) if isinstance(ports, Mapping) else vars(ports) if hasattr(ports, '__dict__') else {}
    blockers = {name: ['host_port_missing'] for name in FULL_DOMAINS if name not in values}
    if set(values) - set(FULL_DOMAINS):
        blockers['package'] = ['host_port_keys_invalid']
    for name, port in values.items():
        if name not in FULL_DOMAINS:
            continue
        missing = [method for method in _PORT_METHODS if not callable(getattr(port, method, None))]
        if missing:
            blockers[name] = ['domain_port_missing:'+name+':'+method for method in missing]
        if not all(hasattr(port, key) for key in ('data_root', 'control_root')):
            blockers.setdefault(name, []).append('host_port_contract_incomplete')
    if 'memory' in values and not all(callable(getattr(getattr(values['memory'], 'core_contract', None), key, None))
                                      for key in ('snapshot', 'restore', 'outputs')):
        blockers.setdefault('memory', []).append('core_memory_contract_missing')
    ingress = getattr(values.get('mail'), 'ingress_fence', None)
    if (ingress is None or ingress is not getattr(values.get('spool'), 'ingress_fence', None)
            or not callable(getattr(ingress, 'hold', None))):
        for name in ('mail','spool'):blockers.setdefault(name, []).append('shared_ingress_fence_required')
    return values, blockers


def _limits(mode, deadline):
    if mode not in ('reject', 'drain'):
        raise ValueError('recovery_mode_invalid')
    deadline = time.monotonic() + 30 if deadline is None else deadline
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError('recovery_deadline_invalid')
    _before_deadline(deadline)
    return deadline


def _before_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ValueError('recovery_deadline_exceeded')


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 1024 and not any(ord(c) < 32 for c in value)


def _domain_manifest(value, domain):
    if (not isinstance(value, dict) or set(value) != {'contract', 'domain', 'store_id', 'store_epoch', 'files', 'uncertain_attempts'}
            or value['contract'] != 'b14-domain/1' or value['domain'] != domain
            or not all(_text(value[k]) for k in ('store_id', 'store_epoch'))
            or not isinstance(value['files'], dict) or len(value['files']) > MAX_BLOBS
            or not isinstance(value['uncertain_attempts'], list) or len(value['uncertain_attempts']) > MAX_BLOBS
            or not all(_text(k) for k in value['uncertain_attempts'])
            or len(set(value['uncertain_attempts'])) != len(value['uncertain_attempts'])):
        raise ValueError('domain_manifest_invalid')
    for name, row in value['files'].items():
        if (not _text(name) or Path(name).name != name or name in ('.', '..') or name.startswith('.')
                or not isinstance(row, dict) or set(row) != {'sha256', 'size'}
                or not isinstance(row['sha256'], str) or not _SHA.fullmatch(row['sha256'])
                or type(row['size']) is not int or not 0 <= row['size'] <= MAX_FILE_BYTES):
            raise ValueError('domain_file_commitment_invalid')
    # Round-trip severs mutable references owned by an injected port.
    return json.loads(json.dumps(value, allow_nan=False))


def _domain_blockers(value, *, domain=None, epoch=None, store_id=None, preactivation=False):
    if not isinstance(value, dict):
        return ['host_status_invalid']
    blockers = []
    if value.get('authority_state') != 'current': blockers.append('current_authority_required')
    states = ('READY', 'READY_TO_ACTIVATE') if preactivation else ('READY',)
    if value.get('state') not in states: blockers.append('domain_not_ready')
    if not _text(value.get('store_epoch')) or epoch is not None and value.get('store_epoch') != epoch:
        blockers.append('store_epoch_changed')
    if not _text(value.get('store_id')) or store_id is not None and value.get('store_id') != store_id:
        blockers.append('store_identity_changed')
    for key in _PROOFS:
        if value.get(key) is not True: blockers.append(key + '_unproved')
    host_blockers = value.get('blockers')
    # B05 status() reports mm_recovery_quarantined for every non-READY state
    # (adapters/multimodal/production.py:850), including READY_TO_ACTIVATE.
    # Only this bound MM preactivation state can waive that sole blocker.
    pending_mm_activation = (preactivation and domain == 'multimodal'
        and value.get('state') == 'READY_TO_ACTIVATE'
        and _text(epoch) and value.get('store_epoch') == epoch
        and _text(store_id) and value.get('store_id') == store_id
        and isinstance(host_blockers, (list, tuple, set, frozenset))
        and bool(host_blockers) and all(code == 'mm_recovery_quarantined' for code in host_blockers))
    if (preactivation and domain == 'multimodal' and value.get('state') == 'READY_TO_ACTIVATE'
            and not pending_mm_activation):
        blockers.append('mm_preactivation_status_unexpected')
    if host_blockers and not pending_mm_activation:
        blockers.append('host_domain_blocked')
    return blockers


def _port_paths(port, package, *, target=None, domain=None):
    data, control = _safe(port.data_root), _directory(port.control_root)
    if control.is_relative_to(data) or data.is_relative_to(control):
        raise ValueError('external_domain_control_required')
    if control.is_relative_to(package) or package.is_relative_to(control):
        raise ValueError('domain_control_inside_package')
    if target is not None:
        if data != target/'domains'/domain or control.is_relative_to(target) or target.is_relative_to(control):
            raise ValueError('domain_restore_binding_mismatch')
    else:
        _directory(data)
        if data.is_relative_to(package) or package.is_relative_to(data):
            raise ValueError('isolated_destination_required')
    return data, control


def _inspect_full(snapshot_dir):
    root = _directory(snapshot_dir)
    identity = _stamp(root)[:2]
    if {p.name for p in root.iterdir()} != {'core', 'domains', 'recovery.json'}:
        raise ValueError('full_snapshot_unrecognized_files')
    _, size, raw = _scan(root/'recovery.json', limit=MAX_MANIFEST_BYTES, content=True)
    meta = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(meta, dict) or set(meta) != {'version', 'scope', 'core_fingerprint', 'domains'}
            or type(meta['version']) is not int or meta['version'] != 1 or meta['scope'] != 'full'
            or not isinstance(meta['domains'], dict) or set(meta['domains']) != set(FULL_DOMAINS)):
        raise ValueError('full_snapshot_manifest_invalid')
    core = _inspect(root/'core')  # Frozen five-field / three-member subpackage.
    if core['fingerprint'] != meta['core_fingerprint']:
        raise ValueError('full_core_revision_mismatch')
    domains = _directory(root/'domains')
    if {p.name for p in domains.iterdir()} != set(FULL_DOMAINS):
        raise ValueError('full_domain_set_invalid')
    fingerprints = {'recovery.json': hashlib.sha256(raw).hexdigest(),
                    **{'core/'+k: v for k, v in core['fingerprint'].items()}}
    total, count = core['bytes'] + size, 0
    directory_ids = {}
    for name in FULL_DOMAINS:
        descriptor = _domain_manifest(meta['domains'][name], name)
        directory = _directory(domains/name)
        directory_ids[name] = _stamp(directory)[:2]
        if {p.name for p in directory.iterdir()} != set(descriptor['files']):
            raise ValueError('domain_file_set_mismatch')
        for logical, row in descriptor['files'].items():
            digest, size, _ = _scan(directory/logical)
            if (digest, size) != (row['sha256'], row['size']):
                raise ValueError('domain_file_revision_mismatch')
            total += size; count += 1
            if total > MAX_PACKAGE_BYTES or count > MAX_BLOBS:
                raise ValueError('full_snapshot_size_limit')
            fingerprints['domains/'+name+'/'+logical] = digest
    if total > MAX_PACKAGE_BYTES:
        raise ValueError('full_snapshot_size_limit')
    for name, digest in fingerprints.items():
        if _scan(root/name)[0] != digest:
            raise ValueError('recovery_source_revision_conflict')
    if (identity != _stamp(root)[:2] or {p.name for p in root.iterdir()} != {'core','domains','recovery.json'}
            or {p.name for p in domains.iterdir()} != set(FULL_DOMAINS)
            or any(directory_ids[n] != _stamp(domains/n)[:2]
                   or {p.name for p in (domains/n).iterdir()} != set(meta['domains'][n]['files']) for n in FULL_DOMAINS)):
        raise ValueError('recovery_source_revision_conflict')
    return _full_report('verified_full_snapshot', snapshot=str(root), fingerprint=fingerprints,
                        domains=meta['domains'], bytes=total, row_counts=core['row_counts'])


def verify_full_snapshot(snapshot_dir):
    """Verify bytes only. No port, account continuity or readiness is inferred."""
    try:
        return _inspect_full(snapshot_dir)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as exc:
        return _full_report(reason=_reason(exc))


def backup_full(root, destination, *, ports, fence, mode='reject', deadline=None):
    """Host-only seven-port snapshot. No implicit ports or automatic activation."""
    owned, published = {}, {}
    report = _full_report()
    active_domain = None
    values, blockers = _host_ports(ports)
    if blockers: return _full_report(domain_blockers=blockers, reason='full_ports_required')
    try:
        deadline = _limits(mode, deadline)
        root = _root(root); trusted = _trust(root, fence)
        destination = _destination(destination, root)
        data_roots = {name: _port_paths(values[name], destination)[0] for name in FULL_DOMAINS}
        recovery_id = uuid.uuid4().hex
        with ExitStack() as stack:
            # Stop/join + outer-release, mail roots, spool EX, .drain.lock FIRST.
            # Only then may the memory source lazily open its Core writer.
            stack.enter_context(values['mail'].ingress_fence.hold(deadline=deadline))
            tickets, descriptors = {}, {}
            for name in FULL_DOMAINS:
                active_domain = name
                _before_deadline(deadline)
                status = values[name].status()
                if not isinstance(status, dict) or status.get('authority_state') != 'current' or status.get('state') != 'READY':
                    blockers[name] = ['current_snapshot_authority_required']
                    raise ValueError('full_snapshot_domain_blocked')
                tickets[name] = stack.enter_context(values[name].snapshot_fence(
                    recovery_id=recovery_id, expected_epoch=status['store_epoch'], mode=mode, deadline=deadline))
                descriptors[name] = _domain_manifest(values[name].snapshot_manifest(tickets[name]), name)
                if descriptors[name]['store_id'] != status.get('store_id'):
                    raise ValueError('domain_snapshot_identity_changed')
            active_domain = None
            stage = Path(tempfile.mkdtemp(prefix='.full-backup-', dir=destination.parent)); _remember(stage, owned)
            core = _backup_core(root, stage/'core', fence=fence, memory_contract=values['memory'].core_contract)
            if core['state'] != 'backed_up_core': raise ValueError(core.get('reason', 'core_backup_failed'))
            _core_package_owned(stage/'core', core, owned)
            _mkdir(stage/'domains', owned)
            total, count = core['bytes'], 0
            for name in FULL_DOMAINS:
                active_domain = name
                _mkdir(stage/'domains'/name, owned)
                for logical, row in descriptors[name]['files'].items():
                    _before_deadline(deadline)
                    total += row['size']; count += 1
                    if total > MAX_PACKAGE_BYTES or count > MAX_BLOBS: raise ValueError('full_snapshot_size_limit')
                    source = (values[name].snapshot_source(tickets[name],logical)
                              if callable(getattr(values[name],'snapshot_source',None)) else data_roots[name]/logical)
                    source = _safe(source)
                    if source.is_relative_to(_safe(values[name].control_root)):
                        raise ValueError('domain_control_inside_snapshot')
                    _copy_committed(source, stage/'domains'/name/logical, row, owned)
                if _domain_manifest(values[name].snapshot_manifest(tickets[name]), name) != descriptors[name]:
                    raise ValueError('domain_snapshot_revision_changed')
            active_domain = None
            meta = dict(version=1, scope='full', core_fingerprint=core['fingerprint'], domains=descriptors)
            raw = json.dumps(meta, sort_keys=True, allow_nan=False).encode()
            if len(raw) > MAX_MANIFEST_BYTES: raise ValueError('full_manifest_size_limit')
            _write_bytes(stage/'recovery.json', raw, owned)
            checked = _inspect_full(stage)
            if _trust(root, fence) != trusted: raise ValueError('recovery_source_revision_conflict')
            _mkdir(destination, published)
            for directory in ('core', 'core/blobs', 'domains', *('domains/'+n for n in FULL_DOMAINS)):
                _mkdir(destination/directory, published)
            for name in [k for k in checked['fingerprint'] if k != 'recovery.json'] + ['recovery.json']:
                _before_deadline(deadline)
                if _scan(stage/name)[0] != checked['fingerprint'][name]: raise ValueError('recovery_source_revision_conflict')
                os.link(stage/name, destination/name, follow_symlinks=False); _remember(destination/name, published)
            for path in sorted((p for p in published if p.is_dir()), key=lambda p: len(p.parts), reverse=True): _sync(path)
            _sync(destination.parent)
            final = _inspect_full(destination)
            if final['fingerprint'] != checked['fingerprint']: raise ValueError('recovery_source_revision_conflict')
            report = dict(final, state='backed_up_full', snapshot=str(destination), domain_blockers={})
    except Exception as exc:
        if active_domain is not None:blockers.setdefault(active_domain,[_reason(exc)])
        report = _full_report(reason=_reason(exc), domain_blockers=blockers or {'package': [_reason(exc)]})
    finally:
        unresolved = _cleanup(owned)
        if report['state'] != 'backed_up_full': unresolved += _cleanup(published)
        if unresolved: report.update(state='failed', full_ready=False, cleanup_required=True, cleanup_paths=unresolved)
    return report


def restore_full_isolated(snapshot_dir, target_root, *, ports, deadline=None):
    """Restore bytes under all host guards, then prove positive current eligibility.

    Ports own restore effects; abort(ticket) preserves preactivation quarantine/data.
    Only callable quarantine(receipt) promises postactivation rollback. On any
    failure after admission, target/control outputs are retained for reconciliation,
    never recursively removed or silently retried with a different identity.
    """
    values, blockers = {}, {}
    owned, tickets, ready, controls, restoring = {}, {}, {}, [], {}
    activated = []
    ingress = target = None
    active_domain = None
    domain_outputs = []
    report = _full_report()
    rollback_errors = []

    def rollback_error(operation, exc, domain=None):
        text = _safe_text(exc)
        rollback_errors.append(dict(domain=domain, operation=operation, reason=_reason(exc, text=text),
                                    exception_type=type(exc).__name__, message=text))
        report['cleanup_required'] = True

    def rollback():
        unrevertable = []
        report.update(state='failed', full_ready=False, runtime_activated=False, activation_status='blocked',
                      recovery_required=report.get('recovery_required', False) or bool(tickets),
                      control_outputs=controls, activated_unrevertable=unrevertable, rollback_errors=rollback_errors)
        report.pop('completion', None)
        # Roll back activation attempts in reverse activation order, then
        # abort the original RestoreTickets of domains never activated.
        for name in [*reversed(activated), *(n for n in reversed(tuple(tickets)) if n not in activated)]:
            operation = 'quarantine' if name in activated else 'abort'
            try:
                if name in activated:
                    action = getattr(values[name], 'quarantine', None)
                    if not callable(action):
                        unrevertable.append(name)
                        continue
                    token = ready[name][0]
                else:
                    action, token = values[name].abort, tickets[name]
                action(token)
            except Exception as exc:
                if name in activated:
                    unrevertable.append(name)
                rollback_error(operation, exc, name)
                report.setdefault('domain_blockers', {}).setdefault(name, []).append(operation+'_requires_host_reconciliation')
        if target is None:
            return
        target_exists = False
        try:
            target_exists = target.exists()
        except Exception as exc:
            rollback_error('target_exists', exc)
        try:
            if target_exists or owned:
                report.update(target=str(target), retained_paths=[str(p) for p in owned], cleanup_required=True,
                              retained_domain_roots={n:str(values[n].data_root) for n in FULL_DOMAINS})
        except Exception as exc:
            rollback_error('retain_target', exc)
        # Independent of the target check: remove only our exact completion
        # inode/revision. Keep intent/data/guards, including replaced leaves.
        try:
            complete = target/'recovery-complete.json'
            if complete in owned and (complete.exists() or complete.is_symlink()):
                info = _safe(complete).stat()
                current = (info.st_dev, info.st_ino,
                           None if stat.S_ISDIR(info.st_mode) else (info.st_mtime_ns, info.st_size))
                if current != owned[complete]:
                    raise ValueError('cleanup_revision_conflict')
                complete.unlink()
        except Exception as exc:
            rollback_error('remove_completion', exc)
            report['cleanup_paths'] = [str(target/'recovery-complete.json')]

    try:
        values, blockers = _host_ports(ports)
        if blockers:
            report = _full_report(domain_blockers=blockers, reason='full_ports_required')
            return report
        deadline = _limits('reject', deadline)
        checked = _inspect_full(snapshot_dir)
        snapshot = _directory(snapshot_dir); target = _destination(target_root, snapshot)
        for name in FULL_DOMAINS: _port_paths(values[name], snapshot, target=target, domain=name)
        # Admission must succeed before even the target intent/directories are
        # written. B01 contention/failed drain leaves the target untouched.
        candidate = values['mail'].ingress_fence.hold(deadline=deadline)
        candidate.__enter__()
        ingress = candidate
        _mkdir(target, owned); _mkdir(target/'domains', owned); _mkdir(target/'data', owned)
        recovery_id = uuid.uuid4().hex
        # Durable incomplete intent precedes EVERY domain/data publication.
        _write_bytes(target/'recovery-pending.json', json.dumps(dict(
            version=1, scope='full', id=recovery_id, state='QUARANTINED')).encode(), owned)
        _sync(target); _sync(target.parent)
        for name in FULL_DOMAINS:
            if isinstance(values[name], MultimodalRecoveryPort):
                values[name].prepare_restore(target, owned=owned)
            else:
                _mkdir(target/'domains'/name, owned)
        for name in FULL_DOMAINS:
            active_domain = name
            _before_deadline(deadline)
            tickets[name] = values[name].begin_restore(recovery_id=recovery_id,
                snapshot_manifest=_domain_manifest(checked['domains'][name], name))
            status = values[name].status()
            if (not isinstance(status, dict) or status.get('state') != 'QUARANTINED'
                    or status.get('authority_state') != 'current'
                    or not all(_text(status.get(k)) for k in ('store_id', 'store_epoch'))):
                blockers[name] = ['current_restore_quarantine_required']
            restoring[name] = status
        if blockers: raise ValueError('full_restore_admission_blocked')
        for name in FULL_DOMAINS:
            active_domain = name
            for logical in checked['domains'][name]['files']:
                _before_deadline(deadline)
                values[name].restore_copy(tickets[name], logical, snapshot/'domains'/name/logical)
        active_domain = 'memory'
        core = _restore_core_isolated(snapshot/'core', target, prepared=True, memory_contract=values['memory'].core_contract)
        controls = core.get('control_outputs',[])
        if core['state'] != 'restored_offline_core': raise ValueError(core.get('reason', 'core_restore_failed'))
        controls = core['control_outputs']
        for name in FULL_DOMAINS:
            active_domain = name
            _before_deadline(deadline)
            ready[name] = (values[name].reconcile(tickets[name]),None)
            status = values[name].status()
            issues = _domain_blockers(status, domain=name, epoch=restoring[name]['store_epoch'],
                                      store_id=restoring[name]['store_id'], preactivation=True)
            if issues: blockers[name] = issues
            ready[name] = (ready[name][0], status.get('store_epoch') if isinstance(status, dict) else None)
        if blockers: raise ValueError('full_recovery_domains_blocked')
        # Complete all-domain eligibility/content/source readback BEFORE the
        # first activation; a later domain must never fail its first check after
        # an irreversible domain has already committed.
        for name in FULL_DOMAINS:
            active_domain = name
            _before_deadline(deadline)
            issues = _domain_blockers(values[name].status(), domain=name, epoch=ready[name][1],
                                      store_id=restoring[name]['store_id'], preactivation=True)
            if issues: blockers[name] = issues
            for logical, row in checked['domains'][name]['files'].items():
                path = target/'domains'/name/logical
                digest, size, _ = _scan(path)
                if (digest, size) != (row['sha256'], row['size']):
                    blockers.setdefault(name, []).append('restored_content_changed')
        if blockers: raise ValueError('full_recovery_readback_blocked')
        active_domain = None
        if _inspect_full(snapshot)['fingerprint'] != checked['fingerprint']: raise ValueError('recovery_source_revision_conflict')
        ingress_ready = getattr(values['mail'].ingress_fence, 'check_ready', None)
        if callable(ingress_ready): ingress_ready(deadline=deadline)
        _before_deadline(deadline)
        # Keep MM last even when a newer B05 guard can quarantine activation.
        # Other domains retain their stable reversible-first partition.
        activation_order = sorted(FULL_DOMAINS,
            key=lambda n: (n == 'multimodal', not callable(getattr(values[n], 'quarantine', None))))
        for name in activation_order:
            active_domain = name
            _before_deadline(deadline)
            receipt, epoch = ready[name]
            # An exception may follow the commit (including activate's own
            # status readback). Treat an attempted activation conservatively.
            activated.append(name)
            issues = _domain_blockers(values[name].activate(receipt), domain=name, epoch=epoch,
                                      store_id=restoring[name]['store_id'])
            if issues:
                blockers[name] = issues
                raise ValueError('full_recovery_activation_blocked')
        # Retain postactivation readback too: concurrent drift/false-success
        # ports must still fail closed through the same rollback path.
        for name in FULL_DOMAINS:
            active_domain = name
            issues = _domain_blockers(values[name].status(), domain=name, epoch=ready[name][1],
                                      store_id=restoring[name]['store_id'])
            if issues: blockers[name] = issues
            for logical, row in checked['domains'][name]['files'].items():
                path = target/'domains'/name/logical
                digest, size, _ = _scan(path)
                if (digest, size) != (row['sha256'], row['size']):
                    blockers.setdefault(name, []).append('restored_content_changed')
                domain_outputs.append(dict(domain=name, path=str(path), identity=list(_stamp(path)[:2]),
                                           revision=digest, cleanup_owner='domain_port'))
        if blockers: raise ValueError('full_recovery_readback_blocked')
        active_domain = None
        if _inspect_full(snapshot)['fingerprint'] != checked['fingerprint']: raise ValueError('recovery_source_revision_conflict')
        _before_deadline(deadline)
        _write_bytes(target/'recovery-complete.json', json.dumps(dict(
            version=1, scope='full', id=recovery_id, epochs={n: ready[n][1] for n in FULL_DOMAINS})).encode(), owned)
        _sync(target); _sync(target.parent)
        report = _full_report('restored_full_local', target=str(target), domain_blockers={},
                              control_outputs=controls, authority_restored=False,
                              data_outputs=core['data_outputs'],domain_outputs=domain_outputs,
                              completion=str(target/'recovery-complete.json'), integration_acceptance='pending_real_ports')
        contract_domains = [name for name in FULL_DOMAINS
                            if not any(type(values[name]) is cls for cls in _REAL_RECOVERY_PORTS[name])]
        report.update(full_ready=not contract_domains, contract_only=bool(contract_domains),
                      contract_domains=contract_domains,
                      activation_status='blocked' if contract_domains else 'ready_for_host')
    except Exception as exc:
        reason = _reason(exc)
        if active_domain is not None:blockers.setdefault(active_domain,[reason])
        report = _full_report(reason=reason, domain_blockers=blockers or {'package': [reason]},
                              recovery_required=bool(tickets), control_outputs=controls)
    finally:
        failed_before_exit = report['state'] != 'restored_full_local'
        try:
            if failed_before_exit: rollback()
        finally:
            if ingress is not None:
                try: ingress.__exit__(None,None,None)
                except Exception as exc:
                    report.update(state='failed', full_ready=False, runtime_activated=False, activation_status='blocked',
                                  recovery_required=True, host_process_exit_required=True, cleanup_required=True,
                                  cleanup_reason='ingress_fence_cleanup_uncertain')
                    report.pop('completion', None)
                    report.setdefault('reason', 'ingress_fence_cleanup_uncertain')
                    text = _safe_text(exc)
                    report.update(ingress_exit_error=_reason(exc, text=text),
                                  ingress_cleanup_error=dict(exception_type=type(exc).__name__, message=text))
                    for name in ('mail', 'spool'):
                        report.setdefault('domain_blockers', {}).setdefault(name, []).append('ingress_fence_cleanup_uncertain')
                    if not failed_before_exit: rollback()
    return report


class IngressRecoveryFence:
    """B01 mail fence plus the still host-injected B02 spool contract.

    writers is the complete host inventory (watchers, producers, extractor and
    daemon controllers): stop(), join(timeout)->literal True. outer_released()
    is an explicit host assertion that every caller-owned outer lease exited.
    Node/daemon controllers must translate confirmed exit to True themselves.
    outer_released is a host assertion, NOT a B01 release API: the owning
    callers must exit their own contexts before this assertion can be True.
    B02 recovery is not supplied by B01; its real integration remains unproved.
    """
    def __init__(self, mail_roots, spool_root, *, writers, outer_released,
                 spool_manager):
        from adapters.google_sources.watch import Watcher
        self.writers=tuple(writers)
        roots=list(mail_roots)
        # A Watcher also owns state and optionally distinct mail/admin roots.
        # Include all of them even if the host listed only its main checkpoint.
        for writer in self.writers:
            if isinstance(writer, Watcher):
                roots.extend(cp.root for cp in (writer.state_checkpoints,
                             writer.checkpoints, writer.admin_checkpoints) if cp is not None)
        self.mail_roots=tuple(sorted({_safe(p).resolve() for p in roots}))
        if not self.mail_roots:
            raise ValueError('mail_recovery_roots_required')
        self.spool_root=_safe(spool_root)
        self.outer_released=outer_released
        self.spool_manager=spool_manager

    def check_ready(self, *, deadline):
        _before_deadline(deadline)
        if any(writer.join(0) is not True for writer in self.writers):
            raise ValueError('ingress_writer_not_drained')
        if self.outer_released() is not True:
            raise ValueError('ingress_outer_lease_not_released')

    @contextmanager
    def hold(self, *, deadline):
        from adapters.google_sources.mail_processing import exclusive_roots
        _before_deadline(deadline)
        for writer in self.writers:writer.stop()
        for writer in self.writers:
            _before_deadline(deadline)
            if writer.join(max(0,deadline-time.monotonic())) is not True:
                raise ValueError('ingress_writer_not_drained')
        if self.outer_released() is not True:
            raise ValueError('ingress_outer_lease_not_released')
        if not callable(getattr(self.spool_manager,'recovery',None)):
            raise ValueError('spool_recovery_contract_unavailable')
        with exclusive_roots(self.mail_roots) as tokens:
            if tokens is None:raise ValueError('mail_recovery_busy')
            with self.spool_manager.recovery():
                with _lock(self.spool_root/'.drain.lock',0o600):
                    _before_deadline(deadline)
                    yield


class MailRecoveryPort:
    """B01 host binding, intentionally incomplete for Full recovery.

    B01 supplies cooperative ingress exclusion and permanent Watcher shutdown.
    It does not supply MM lifecycle tickets, store epochs, snapshot inventory,
    reconciliation or authority/activation proofs. None must be synthesized
    from a lock token or a successful join. _host_ports reports each missing
    method before backup/restore writes anything.
    """
    status = snapshot_fence = snapshot_manifest = begin_restore = None
    restore_copy = reconcile = activate = abort = None

    def __init__(self, data_root, *, control_root, ingress_fence):
        if not isinstance(ingress_fence, IngressRecoveryFence):
            raise ValueError('mail_recovery_fence_required')
        self.data_root=_safe(data_root)
        self.control_root=_safe(control_root)
        self.ingress_fence=ingress_fence


class MultimodalRecoveryPort:
    """Real B05 lifecycle adapter. No processing issuer/authority is invented.

    A trusted host may provide eligibility(guard_status)->proof dict once it has
    actually certified MM-PROCESS/1. Without it restore stays explicitly blocked.
    Caller supplies private control root/current host authority. The isolated
    restore prepares the data directory only after exclusive target creation.
    """
    def __init__(self, data_root, *, control_root, eligibility=None):
        self.data_root, self.control_root = _safe(data_root), _safe(control_root)
        self._guard = None
        self.eligibility = eligibility

    @property
    def guard(self):
        if self._guard is None:
            from adapters.multimodal.production import MMJobStore
            self._guard = MMJobStore(_directory(self.data_root),
                control_root=_directory(self.control_root)).recovery_guard()
        return self._guard

    @property
    def quarantine(self):
        # B14 can land before B05's reversible activation API. Do not advertise
        # a rollback promise for baseline guards; preserve receipt identity.
        action = getattr(self.guard, 'quarantine', None)
        return action if callable(action) else None

    def prepare_restore(self, target, *, owned):
        target = _directory(target)
        if self.data_root != target/'domains'/'multimodal':
            raise ValueError('domain_restore_binding_mismatch')
        _directory(target/'domains')
        _mkdir(self.data_root, owned)

    def status(self):
        status = self.guard.status()
        if self.eligibility is None:
            return dict(status, blockers=[*status.get('blockers', []), 'mm_processing_authority_uncertified'])
        proof = self.eligibility(dict(status))
        return dict(status, **{k: proof.get(k) for k in _PROOFS})

    def snapshot_fence(self, **kwargs): return self.guard.snapshot_fence(**kwargs)

    def snapshot_manifest(self, ticket):
        value = self.guard.snapshot_manifest(ticket)
        return dict(contract='b14-domain/1', domain='multimodal', store_id=value['store_id'],
                    store_epoch=value['store_epoch'], files=value['files'],
                    uncertain_attempts=sorted(set(value['dispatch_claimed_attempts']) | set(value['remote_pending_attempts'])))

    def begin_restore(self, *, recovery_id, snapshot_manifest):
        value = _domain_manifest(snapshot_manifest, 'multimodal')
        return self.guard.begin_restore(recovery_id=recovery_id, snapshot_manifest=dict(
            contract='mm-snapshot/1', domain='multimodal', store_id=value['store_id'],
            store_epoch=value['store_epoch'], files=value['files']))

    def restore_copy(self, ticket, logical_name, source_path): return self.guard.restore_copy(ticket, logical_name, source_path)
    def reconcile(self, ticket): return self.guard.reconcile(ticket)
    def activate(self, receipt):
        self.guard.activate(receipt)
        return self.status()
    def abort(self, ticket): return self.guard.abort(ticket)


# Explicit host adapter identities, never port claims or duck typing. The B04
# bridge and B01 binding still need the full lifecycle preflight; registration
# alone supplies no missing methods. B06 has only a GET leaf, no lifecycle port.
_REAL_RECOVERY_PORTS = {
    'memory': (CoreMemoryContract,),
    'multimodal': (MultimodalRecoveryPort,),
    'mail': (MailRecoveryPort,),
    'calendar': (),
    'spool': (),
    'product': (),
    'delivery': (),
}


def reconcile_calendar(state, wanted, client, now, *, identity_provider):
    """Real B06 GET-only leaf, not a lifecycle wrapper or transport receipt.

    identity_provider is independently host supplied. It is never synthesized
    from the archived state's binding. Older unbound implementations refuse.
    """
    from adapters.gcal_projection import projection
    if not all(callable(getattr(projection,k,None)) for k in ('current_identity','require_binding','new_state')):
        raise ValueError('calendar_bound_recovery_port_unavailable')
    return projection.recover_state(state,wanted,client,now,identity_provider=identity_provider)
