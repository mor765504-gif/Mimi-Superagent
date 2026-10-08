"""Fenced update preparation/Core snapshot; switch needs the installer seam.

Never implement a second installer, publish ownership, migrate or restore data.
The current finite installer cannot defer its receipt or reuse a held fence.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from .config import load_config, projections, revision, safe_path, validate_config
from .install import unit_plan
from .payload import payload
from .uninstall import (_allowed, _inventory, _lock, _owned, _prepare, _root,
                        _runtime_inactive, _same, _verify_install_projections,
                        distribution_root)


def _run_installed(root, script, *args, source=None):
    """Fresh declared-code process; no ambient HOME, credentials or cached imports."""
    profile = validate_config(load_config(root/'config/desired.json'))['profile']
    home = safe_path(root/'profiles'/profile)
    source = safe_path(source or root/'app')
    env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
               HOME=str(home), HERMES_HOME=str(home), PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', HERMES_ENABLE_PROJECT_PLUGINS='0',
               PYTHONPATH=os.pathsep.join((str(source/'core'), str(source))))
    result = subprocess.run([sys.executable, '-c', script, *map(str, args)],
                            cwd=home, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise ValueError('declared_runtime_api_failed')
    if len(result.stdout) > 65536:
        raise ValueError('declared_runtime_output_invalid')
    try:
        value = json.loads(result.stdout)
    except ValueError as exc:
        raise ValueError('declared_runtime_output_invalid') from exc
    if not isinstance(value, dict):
        raise ValueError('declared_runtime_output_invalid')
    return value


def _observe_installed(root):
    return _run_installed(root,
        'import json,sys; from deploy.mimi_cli.doctor import observe; '
        'print(json.dumps(observe(sys.argv[1]),sort_keys=True))', root)


def _versions(root, source):
    value = _run_installed(root,
        'import json; from assisthub_core import contracts as c; '
        'print(json.dumps(dict(schema=c.SCHEMA_VERSION,contract=c.CONTRACT_VERSION)))', source=source)
    if type(value.get('schema')) is not int or value['schema'] < 1 or not isinstance(value.get('contract'), str):
        raise ValueError('distribution_contract_invalid')
    return value


def _snapshot(root, destination):
    db = safe_path(root/'data/core.sqlite3')
    blobs = safe_path(root/'data/blobs')
    if not db.is_file() or not blobs.is_dir():
        raise ValueError('core_backup_source_missing')
    # Existing Core snapshot uses a raw SQLite URI. Refuse ambiguous paths instead
    # of redirecting its read to another source; no Core patch in this package.
    if any(c in str(db) for c in ('?', '#', '%')):
        raise ValueError('core_backup_uri_path_unsupported')
    with sqlite3.connect(db.as_uri()+'?mode=ro', uri=True, timeout=1) as conn:
        refs = [row[0] for row in conn.execute('SELECT sha256 FROM blobs')]
    for sha in refs:
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
            raise ValueError('core_backup_blob_reference_invalid')
        blob = safe_path(blobs/sha)
        if not blob.is_file() or revision(blob) != sha:
            raise ValueError('core_backup_blob_missing_or_modified')
    destination.mkdir(mode=0o700)  # Exclusive, validated external destination.
    # Reuse actual accepted SQLite backup and verification helpers, not .db copy.
    result = _run_installed(root, '''
import json,sqlite3,sys
from pathlib import Path
from assisthub_core.backup import snapshot,row_counts,integrity_check,_verify_manifest_blobs
dest=Path(sys.argv[3])
manifest=snapshot(sys.argv[1],sys.argv[2],dest)
with sqlite3.connect((dest/'core.db').as_uri()+'?mode=ro',uri=True) as conn:
    integrity=integrity_check(conn)
    counts=row_counts(conn)==manifest['row_counts']
    schema=int(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
print(json.dumps(dict(integrity=integrity,counts_match=counts,
    blobs_match=_verify_manifest_blobs(dest/'blobs',manifest),
    schema=schema,manifest_schema=manifest['schema_version'],
    contract=manifest['contract_version'],blob_count=len(manifest['blobs']))))
''', db, blobs, destination)
    if result.get('integrity') != 'ok' or result.get('counts_match') is not True or result.get('blobs_match') is not True:
        raise ValueError('core_backup_verification_failed')
    if type(result.get('schema')) is not int or type(result.get('manifest_schema')) is not int:
        raise ValueError('core_backup_schema_invalid')
    return result


def update(root, config_path, backup_dir):
    """Return a non-success result until shared installer/actual health seams exist.

    A Core-only snapshot is not a full D08 domain backup or restore authority.
    The installed code/config/receipt are never changed by this bounded command.
    """
    report = dict(state='failed', phase='prepare', switched=False,
                  ownership_refreshed=False, migration_attempted=False,
                  backup={'state':'not_attempted','kind':'core_snapshot_only'},
                  pending=['installer caller-fence/deferred-ownership switch and rollback',
                           'actual post-update runtime/auth health',
                           'isolated Linux service acceptance',
                           'D08 domain manifests and current-authority recovery'])
    try:
        root = _root(root)
        source = safe_path(distribution_root())
        config_path = safe_path(config_path)
        destination = safe_path(backup_dir)
        if (destination.is_relative_to(root) or root.is_relative_to(destination)
                or destination.is_relative_to(source) or source.is_relative_to(destination)):
            raise ValueError('external_update_backup_required')
        parent = destination.parent
        if (destination.exists() or not parent.is_dir() or parent.stat().st_uid != os.geteuid()
                or parent.stat().st_mode & 0o077):
            raise ValueError('update_backup_destination_unsafe_or_existing')
        with _lock(root/'.install.lock'):
            inventory, receipt, stamp = _inventory(root, root.with_name(root.name+'.ownership.json'))
            _verify_install_projections(root, inventory)
            if (root/'rollback-install.json').exists():
                raise ValueError('partial_install_requires_review')
            if len(_prepare(root, inventory)) != len(inventory['files']):
                raise ValueError('owned_install_path_missing')
            observed = {safe_path(root/name):revision(root/name) for name in inventory['files']}
            config_stamp = revision(config_path)
            config = validate_config(load_config(config_path))
            if config['profile'] != inventory['profile']:
                raise ValueError('update_profile_change_unsupported')
            compiled = projections(root, config)
            packaged = payload(root, config['profile'])
            packaged[root/'units/mimi-core.service'] = unit_plan(root)
            names = {str(p.relative_to(root)) for p in packaged}
            prior_names = {n for n,i in inventory['files'].items() if i['kind']=='bytes'}
            if not prior_names <= names or not all(_allowed(n, 'bytes', config['profile']) for n in names):
                raise ValueError('update_payload_path_change_unsupported')
            installed_source = (source.is_relative_to(root) or source.name == 'app'
                                or (source.parent/'.install.lock').exists())
            if installed_source:
                if source != root/'app' or names != prior_names:
                    raise ValueError('independent_update_distribution_required')
                if any(hashlib.sha256(data).hexdigest() != inventory['files'][str(p.relative_to(root))]['revision']
                       for p,data in packaged.items()):
                    raise ValueError('installed_source_revision_conflict')
            changed = [str(p.relative_to(root)) for p,data in packaged.items()
                       if revision(p) != hashlib.sha256(data).hexdigest()]
            for path, (patch, replacements) in compiled.items():
                name = str(path.relative_to(root))
                wanted = sorted(_owned(patch, replacements), key=lambda item:item['path'])
                recorded = sorted(inventory['files'][name]['owned'], key=lambda item:item['path'])
                if not _same(wanted, recorded):
                    changed.append(name)
            if revision(config_path) != config_stamp:
                raise ValueError('update_config_revision_conflict')
            report['planned_changed_paths'] = sorted(changed)
            report['phase'] = 'backup'
            _runtime_inactive(root)
            with _lock(root/'data/core.sqlite3.lock', 0o644):
                report['backup'] = dict(state='incomplete', kind='core_snapshot_only', path=str(destination))
                snapshot = _snapshot(root, destination)
                report['backup'].update(state='verified', blob_count=snapshot['blob_count'],
                                        schema_version=snapshot['schema'],
                                        recorded_schema_version=snapshot['manifest_schema'])
            report['phase'] = 'compatibility'
            versions = _versions(root, source)
            report['compatibility'] = dict(database_schema=snapshot['schema'],
                                          distribution_schema=versions['schema'],
                                          contract_version=versions['contract'])
            if snapshot['schema'] < versions['schema']:
                report.update(state='recovery_required', reason='forward_migration_requires_owned_recovery_gate')
                return report
            if snapshot['schema'] > versions['schema']:
                raise ValueError('schema_newer_than_distribution')
            if snapshot['contract'] != versions['contract'] or snapshot['manifest_schema'] != snapshot['schema']:
                raise ValueError('backup_distribution_contract_incompatible')
            if revision(config_path) != config_stamp:
                raise ValueError('update_config_revision_conflict')
            if revision(receipt) != stamp or any(revision(p) != rev for p,rev in observed.items()):
                raise ValueError('update_owned_revision_conflict')
            report['phase'] = 'health_observation'
            report['observation'] = _observe_installed(root)
            report['observation_scope'] = 'unchanged_installed_runtime'
            if revision(receipt) != stamp or any(revision(p) != rev for p,rev in observed.items()):
                raise ValueError('update_owned_revision_conflict')
            report.update(state='blocked', phase='switch', reason='installer_update_transaction_hook_required')
            return report
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and str(exc).replace('_', '').isalnum() else type(exc).__name__
        report.update(state='failed', reason=reason)
        return report
