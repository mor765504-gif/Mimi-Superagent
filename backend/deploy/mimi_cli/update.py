"""Installer-owned updates; product updates require verified full recovery.

Production activation stays blocked; no schema migration or business-data restore.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import stat
import tempfile
import time

from .config import load_config, revision, safe_path, validate_config
from .install import (install_fence, prepare_install, apply_install, commit_install,
                      rollback_install, _invalidate_inventory)
from .uninstall import _lock, _root, _runtime_inactive, distribution_root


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


def _snapshot_core(root, destination):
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
    # Reuse actual accepted SQLite backup and verification helpers, not .db copy.
    result = _run_installed(root, '''
import json,sqlite3,sys
from pathlib import Path
from assisthub_core.backup import snapshot,row_counts,integrity_check,_verify_manifest_blobs
from assisthub_core.memory_service import preflight_host_memory,bind_host_memory
from assisthub_core.server import _RecoveryTargetStore
db,blobs,dest=map(Path,sys.argv[1:])
# Reopen the trusted installed host without migration or journal conversion.
# Continuity must already exist. Never provision/adopt authority for an update.
if preflight_host_memory(db,blobs):
    raise ValueError('memory_continuity_missing')
with _RecoveryTargetStore(db,blobs) as store:
    if preflight_host_memory(db,blobs):
        raise ValueError('memory_continuity_missing')
    guard=bind_host_memory(store,provision=False)
    dest.mkdir(mode=0o700)
    manifest=snapshot(db,blobs,dest,recovery_guard=guard)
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


def _verified_full_core(destination, *, operations):
    """Metadata belongs only to the exact verified S/core package, never live DB."""
    from .capabilities import recovery_operation, full_operation_succeeded
    from .recovery import verify_core_snapshot
    checked = recovery_operation('verify', operations=operations, snapshot_dir=destination)
    if not full_operation_succeeded(checked, 'verify'):
        raise ValueError('full_recovery_closure_unverified')
    core_dir = safe_path(destination/'core')
    core = verify_core_snapshot(core_dir)
    subset = {k[5:]: v for k, v in checked['fingerprint'].items() if k.startswith('core/')}
    if core.get('state') != 'verified_core_snapshot' or core.get('fingerprint') != subset:
        raise ValueError('full_core_snapshot_mismatch')
    manifest = load_config(core_dir/'manifest.json')
    if (revision(core_dir/'manifest.json') != subset.get('manifest.json')
            or set(manifest) != {'schema_version','contract_version','created_at','blobs','row_counts'}
            or manifest['schema_version'] != core['schema_version']
            or manifest['contract_version'] != core['contract_version']
            or len(manifest['blobs']) != core['blob_count']):
        raise ValueError('full_core_manifest_mismatch')
    metadata = dict(schema=manifest['schema_version'], manifest_schema=manifest['schema_version'],
                    contract=manifest['contract_version'], blob_count=len(manifest['blobs']))
    again = verify_core_snapshot(core_dir)
    full_again = recovery_operation('verify', operations=operations, snapshot_dir=destination)
    if (again.get('state') != 'verified_core_snapshot' or again.get('fingerprint') != subset
            or not full_operation_succeeded(full_again, 'verify')
            or full_again['fingerprint'] != checked['fingerprint']):
        raise ValueError('recovery_source_revision_conflict')
    return checked, subset, metadata


from dataclasses import dataclass


@dataclass(frozen=True)
class FullSnapshotBinding:
    """Issued in one fenced install stage; a file cannot attest its own origin."""
    stage: object
    path: object
    revision: str


def bind_full_snapshot(stage, destination, *, fence, operations, composition_evidence):
    from .install import authenticate_prior_install, _json_bytes
    from .capabilities import coverage_evidence
    from .config import write_bytes
    inventory = authenticate_prior_install(stage, fence=fence)
    evidence = coverage_evidence(composition_evidence)
    checked, core_fingerprint, _ = _verified_full_core(destination, operations=operations)
    # The snapshot never claims ownership of installed distribution bytes.
    record = dict(version=1, root=str(stage.root), profile=inventory['profile'],
        prior_receipt_revision=stage.prior_inventory_revision,
        snapshot=str(safe_path(destination)), fingerprint=checked['fingerprint'],
        core_fingerprint=core_fingerprint, coverage_contract=evidence['version'],
        composition_evidence=evidence,
        installed_bytes='trusted_distribution_and_authenticated_receipt_reinstall')
    authenticate_prior_install(stage, fence=fence)
    path = safe_path(destination.with_name(destination.name+'.host-binding.json'))
    if path.is_relative_to(stage.root) or path.is_relative_to(destination):
        raise ValueError('external_host_binding_required')
    raw = _json_bytes(record)
    write_bytes(path, raw, expected_revision=None)
    import hashlib
    binding = FullSnapshotBinding(stage, path, hashlib.sha256(raw).hexdigest())
    stage.full_snapshot_bindings[path] = binding
    return binding


def consume_full_snapshot(stage, binding, destination, *, fence, operations,
                          composition_evidence):
    from .install import authenticate_prior_install
    from .capabilities import coverage_evidence
    if (not isinstance(binding, FullSnapshotBinding) or binding.stage is not stage
            or stage.full_snapshot_bindings.get(binding.path) is not binding):
        raise ValueError('host_binding_origin_mismatch')
    # Independently authenticate BEFORE reading or trusting the binding record.
    inventory = authenticate_prior_install(stage, fence=fence)
    evidence = coverage_evidence(composition_evidence)
    if revision(binding.path) != binding.revision:
        raise ValueError('host_binding_revision_conflict')
    record = load_config(binding.path)
    checked, core_fingerprint, metadata = _verified_full_core(destination, operations=operations)
    expected = dict(version=1, root=str(stage.root), profile=inventory['profile'],
        prior_receipt_revision=stage.prior_inventory_revision,
        snapshot=str(safe_path(destination)), fingerprint=checked['fingerprint'],
        core_fingerprint=core_fingerprint, coverage_contract=evidence['version'],
        composition_evidence=evidence,
        installed_bytes='trusted_distribution_and_authenticated_receipt_reinstall')
    if record != expected:
        raise ValueError('host_binding_snapshot_or_receipt_mismatch')
    authenticate_prior_install(stage, fence=fence)
    if revision(binding.path) != binding.revision:
        raise ValueError('host_binding_revision_conflict')
    return dict(checked, **metadata, composition_evidence=evidence,
                host_binding=str(binding.path), host_binding_revision=binding.revision,
                installed_bytes=record['installed_bytes'])


def _snapshot(root, destination, *, stage, fence, operations=None,
              lifecycle_ports=None, composition_evidence=None, mode='reject', deadline=None):
    from .capabilities import recovery_operation, full_operation_succeeded
    from .install import authenticate_prior_install
    authenticate_prior_install(stage, fence=fence)
    backed = recovery_operation('backup', operations=operations, lifecycle_ports=lifecycle_ports,
        composition_evidence=composition_evidence, root=root, destination=destination,
        fence=fence, mode=mode, deadline=deadline)
    if not full_operation_succeeded(backed, 'backup'):
        return backed
    binding = bind_full_snapshot(stage, destination, fence=fence, operations=operations,
                                 composition_evidence=composition_evidence)
    return consume_full_snapshot(stage, binding, destination, fence=fence, operations=operations,
                                 composition_evidence=composition_evidence)


def _synthetic_declaration(root, config):
    if not root.is_relative_to(safe_path('/tmp')):
        raise ValueError('synthetic_core_temporary_root_required')
    old = validate_config(load_config(root/'config/desired.json'))
    for value in (old, config):
        if (value['profile']!='synthetic' or value['model']['provider']!='synthetic'
                or value['lark']['enabled'] or value['google_accounts']):
            raise ValueError('synthetic_core_configuration_required')
        if safe_path(value['model']['credential_ref']['file']).exists():
            raise ValueError('synthetic_core_credentials_forbidden')


def _start_synthetic_core(root, *, timeout=5.0):
    _runtime_inactive(root)
    # Core main is never used to attempt a forward migration in this mode.
    installed_version = _versions(root,root/'app')['schema']
    with sqlite3.connect((root/'data/core.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=1) as conn:
        live_version = int(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
    if live_version!=installed_version:
        raise ValueError('synthetic_core_schema_changed_before_start')
    home = safe_path(root/'profiles/synthetic')
    env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
               HOME=str(home), HERMES_HOME=str(home), PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', HERMES_ENABLE_PROJECT_PLUGINS='0',
               PYTHONPATH=os.pathsep.join((str(root/'app/core'),str(root/'app'))),
               ASSISTHUB_DB_PATH=str(root/'data/core.sqlite3'),
               ASSISTHUB_BLOB_DIR=str(root/'data/blobs'),
               ASSISTHUB_CORE_SOCKET=str(root/'run/core.sock'),
               ASSISTHUB_CORE_HOST_SOCKET=str(root/'run/host.sock'),
               ASSISTHUB_CORE_MEMORY_CONFIG=str(root/'config/core-memory.json'))
    log = tempfile.TemporaryFile(dir=root/'run')
    try:
        process = subprocess.Popen([sys.executable,'-m','assisthub_core.server'],
                                   cwd=root/'app',env=env,stdin=subprocess.DEVNULL,
                                   stdout=log,stderr=log)
    except BaseException:
        log.close()
        raise
    process.mimi_root,process.mimi_started = root,time.monotonic()
    process.mimi_log,process.mimi_sockets = log,{}
    deadline = time.monotonic()+timeout
    try:
        while time.monotonic()<deadline:
            if process.poll() is not None:
                raise ValueError('synthetic_core_start_failed')
            own_log = os.pread(log.fileno(),8192,0)
            if b'start: listening on '+str(root/'run/core.sock').encode() in own_log:
                sockets = {}
                for name in ('core.sock','host.sock'):
                    path = safe_path(root/'run'/name)
                    if not path.exists():
                        break
                    info = path.stat()
                    if not stat.S_ISSOCK(info.st_mode):
                        raise ValueError('synthetic_core_socket_invalid')
                    sockets[path] = (info.st_dev,info.st_ino,info.st_ctime_ns)
                if len(sockets)==2 and process.poll() is None:
                    process.mimi_sockets = sockets
                    return process
            time.sleep(0.025)
        raise ValueError('synthetic_core_start_timeout')
    except BaseException as exc:
        exc.stop_attempted = True
        try:
            _stop_synthetic_core(process,timeout=timeout)
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            exc.stop_failed = True
        exc.process = process
        raise


def _stop_synthetic_core(process, *, timeout=5.0):
    failed = False
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                failed = True
                process.kill()
                process.wait(timeout=timeout)
        if process.returncode!=0:
            failed = True
    finally:
        if process.poll() is not None:
            for path,stamp in process.mimi_sockets.items():
                if path.exists():
                    info = safe_path(path).stat()
                    if (info.st_dev,info.st_ino,info.st_ctime_ns)==stamp:
                        path.unlink()
            if not process.mimi_log.closed:
                process.mimi_log.close()
    if failed:
        raise ValueError('synthetic_runtime_stop_failed')


def observe_update_health(root, *, process, expected_schema, expected_contract, expected_bindings):
    if (process.poll() is not None or getattr(process,'mimi_root',None)!=root
            or len(getattr(process,'mimi_sockets',{}))!=2):
        raise ValueError('new_owned_core_process_required')
    binding_revision = revision(root/'config/core-memory.json')
    if load_config(root/'config/core-memory.json')!={'memory_bindings':expected_bindings}:
        raise ValueError('synthetic_core_binding_drift')
    facts = _run_installed(root, '''
import json,sys
from pathlib import Path
from assisthub_core.core_protocol import CoreClient
root=Path(sys.argv[1]); bindings=json.loads(sys.argv[2])
pings={n:CoreClient(root/'run'/n,timeout=1).ping() for n in ('core.sock','host.sock')}
identities={}
for selector,grant in bindings.items():
    if grant['read']:
        snapshot=CoreClient(root/'run/host.sock',timeout=1).memory('get_memory_snapshot',selector=selector)
        identities[selector]=dict(owner_ref=snapshot.get('owner_ref'),scope=snapshot.get('scope'))
print(json.dumps(dict(pings=pings,identities=identities)))
''', root,json.dumps(expected_bindings))
    readable = {k:g for k,g in expected_bindings.items() if g['read']}
    if not readable or set(facts.get('pings',{}))!={'core.sock','host.sock'}:
        raise ValueError('synthetic_core_health_incomplete')
    for ping in facts['pings'].values():
        if ping.get('schema_version')!=expected_schema or ping.get('contract_version')!=expected_contract:
            raise ValueError('synthetic_core_ping_incompatible')
    if set(facts.get('identities',{}))!=set(readable):
        raise ValueError('synthetic_core_health_incomplete')
    for selector,grant in readable.items():
        if facts['identities'][selector]!={'owner_ref':grant['owner_ref'],'scope':grant['scope']}:
            raise ValueError('synthetic_core_identity_mismatch')
    doctor = _observe_installed(root)
    required = ('config','database','bindings','socket','public_socket')
    if any(doctor.get('checks',{}).get(k,{}).get('state')!='healthy' for k in required):
        raise ValueError('synthetic_core_observation_failed')
    if any(doctor['checks'].get('memory:'+selector,{}).get('state')!='healthy' for selector in readable):
        raise ValueError('synthetic_core_observation_failed')
    if process.poll() is not None or revision(root/'config/core-memory.json')!=binding_revision:
        raise ValueError('synthetic_core_generation_or_binding_changed')
    for path,stamp in process.mimi_sockets.items():
        info = safe_path(path).stat()
        if (info.st_dev,info.st_ino,info.st_ctime_ns)!=stamp:
            raise ValueError('synthetic_core_socket_generation_changed')
    return dict(accepted=True,scope='synthetic_core',child_pid=process.pid,
                schema_version=expected_schema,contract_version=expected_contract,
                binding_revision=binding_revision,new_installed_process=True,
                private_public_ping=True,readable_selector_count=len(readable),
                child_command=list(process.args),child_cwd=str(root/'app'),
                doctor=doctor,process_stopped=False)


def update(root, config_path, backup_dir, *, synthetic_core=False,
           operations=None, lifecycle_ports=None, composition_evidence=None):
    report = dict(state='failed',phase='prepare',switched=False,ownership_refreshed=False,
                  migration_attempted=False,full_ready=False,runtime_activated=False,
                  probe_process_stopped=False,backup={'state':'not_attempted',
                      'kind':'core_snapshot_only' if synthetic_core else 'full_snapshot'},
                  pending=['native Hermes/provider/OAuth/reader readiness',
                           'isolated Linux service acceptance',
                           'D08 domain manifests and current-authority recovery'])
    try:
        root = _root(root)
        if type(synthetic_core) is not bool:
            raise ValueError('synthetic_core_declaration_invalid')
        destination = safe_path(backup_dir)
        source = safe_path(distribution_root())
        if (destination.is_relative_to(root) or root.is_relative_to(destination)
                or destination.is_relative_to(source) or source.is_relative_to(destination)):
            raise ValueError('external_update_backup_required')
        parent = destination.parent
        if (destination.exists() or not parent.is_dir() or parent.stat().st_uid!=os.geteuid()
                or parent.stat().st_mode & 0o077):
            raise ValueError('update_backup_destination_unsafe_or_existing')
        with install_fence(root) as fence:
            stage = prepare_install(root,config_path,fence=fence,purpose='update',allow_payload_additions=True)
            if synthetic_core:
                _synthetic_declaration(root,stage.config)
            report['planned_changed_paths'] = sorted(str(p.relative_to(root)) for p,r in stage.paths.items()
                                                     if r['planned_revision']!=r['before_revision'])
            process,stop_failed,stop_attempted = None,False,False
            try:
                report['phase'] = 'backup'
                _runtime_inactive(root)
                # Full recovery owns its writer fences. Do not recursively take
                # the Core flock held by the narrow synthetic backup below.
                if not synthetic_core:
                    full_snapshot = _snapshot(root, destination, fence=fence,
                        stage=stage, operations=operations, lifecycle_ports=lifecycle_ports,
                        composition_evidence=composition_evidence)
                    from .install import _recheck_prepared
                    _recheck_prepared(stage)
                    report['backup'] = dict(full_snapshot, kind='full_snapshot', path=str(destination))
                    if full_snapshot.get('state') != 'verified_full_snapshot':
                        report.update(state='blocked', reason=full_snapshot.get('reason',
                                      'full_recovery_closure_unverified'))
                        return report
                if synthetic_core:
                    # Check compatibility before opening the no-migration recovery
                    # writer. The child acquires Core's lifetime flock itself.
                    with _lock(root/'data/core.sqlite3.lock',0o644):
                        versions = _versions(root,stage.source_root)
                        with sqlite3.connect((root/'data/core.sqlite3').as_uri()+'?mode=ro',uri=True) as conn:
                            schema = int(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
                        report['compatibility'] = dict(database_schema=schema,
                            distribution_schema=versions['schema'],contract_version=versions['contract'])
                        if schema != versions['schema']:
                            report['phase'] = 'compatibility'
                            if schema < versions['schema']:
                                report.update(state='recovery_required',reason='forward_migration_requires_owned_recovery_gate')
                                return report
                            raise ValueError('schema_newer_than_distribution')
                    report['backup'] = dict(state='incomplete',kind='core_snapshot_only',path=str(destination))
                    snapshot = _snapshot_core(root,destination)
                else:
                    snapshot = full_snapshot
                with _lock(root/'data/core.sqlite3.lock',0o644):
                    # Recheck after the snapshot writer releases its lifetime lock.
                    _runtime_inactive(root)
                    with sqlite3.connect((root/'data/core.sqlite3').as_uri()+'?mode=ro',uri=True) as conn:
                        current_schema = int(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
                    if current_schema != snapshot['schema']:
                        raise ValueError('core_source_schema_changed')
                    report['backup'].update(state='verified',blob_count=snapshot['blob_count'],
                                            schema_version=snapshot['schema'],recorded_schema_version=snapshot['manifest_schema'])
                    report['phase'] = 'compatibility'
                    versions = _versions(root,stage.source_root)
                    report['compatibility'] = dict(database_schema=snapshot['schema'],
                                                  distribution_schema=versions['schema'],contract_version=versions['contract'])
                    if snapshot['schema']<versions['schema']:
                        report.update(state='recovery_required',reason='forward_migration_requires_owned_recovery_gate')
                        return report
                    if snapshot['schema']>versions['schema']:
                        raise ValueError('schema_newer_than_distribution')
                    if snapshot['contract']!=versions['contract'] or snapshot['manifest_schema']!=snapshot['schema']:
                        raise ValueError('backup_distribution_contract_incompatible')
                    if synthetic_core:
                        stage.expected_health = dict(schema_version=versions['schema'],
                            contract_version=versions['contract'],
                            binding_revision=stage.paths[root/'config/core-memory.json']['planned_revision'])
                        report['phase'] = 'switch'
                        apply_install(stage,fence=fence)
                        report['switched'] = True
                if not synthetic_core:
                    report['phase'] = 'health_observation'
                    report['observation'] = _observe_installed(root)
                    report['observation_scope'] = 'unchanged_installed_runtime'
                    from .install import _recheck_prepared
                    _recheck_prepared(stage)
                    report.update(state='blocked',phase='switch',reason='declared_update_health_unavailable')
                    return report
                report['phase'] = 'runtime_start'
                process = _start_synthetic_core(root)
                stage.health_process = process
                report['phase'] = 'health'
                bindings = stage.compiled[root/'config/core-memory.json'][0]['memory_bindings']
                health = observe_update_health(root,process=process,expected_schema=versions['schema'],
                                               expected_contract=versions['contract'],expected_bindings=bindings)
                report['health'] = health
                report['phase'] = 'runtime_stop'
                try:
                    stop_attempted = True
                    _stop_synthetic_core(process)
                except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                    stop_failed = True
                    raise
                health['process_stopped'],report['probe_process_stopped'] = True,True
                report['child_exit_code'] = process.returncode
                report['phase'] = 'receipt'
                with _lock(root/'data/core.sqlite3.lock',0o644):
                    result = commit_install(stage,fence=fence,health=health)
                report.update(result,state='updated_local_core',health_scope='synthetic_core',
                              ownership_refreshed=True)
                return report
            except (OSError,ValueError,RuntimeError,sqlite3.Error,subprocess.SubprocessError) as exc:
                process = process or getattr(exc,'process',None)
                stop_failed = stop_failed or getattr(exc,'stop_failed',False)
                stop_attempted = stop_attempted or getattr(exc,'stop_attempted',False)
                if process is not None and not stop_attempted:
                    try:
                        _stop_synthetic_core(process)
                        report['probe_process_stopped'] = True
                    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                        stop_failed = True
                if process is not None:
                    report['probe_process_stopped'] = process.poll() is not None
                    report['child_exit_code'] = process.returncode
                if stage.state in ('applying','switched'):
                    stage.failure_phase = report['phase']
                    if stop_failed:
                        result = _invalidate_inventory(stage,'synthetic_runtime_stop_failed')
                    else:
                        try:
                            with _lock(root/'data/core.sqlite3.lock',0o644):
                                result = rollback_install(stage,fence=fence,reason='update_failure')
                        except (OSError,ValueError,RuntimeError):
                            result = _invalidate_inventory(stage,'rollback_writer_fence_unavailable')
                    report.update(result)
                report.setdefault('reason',str(exc) if isinstance(exc,ValueError) and str(exc).replace('_','').isalnum() else type(exc).__name__)
                return report
    except (OSError,ValueError,RuntimeError,sqlite3.Error,subprocess.SubprocessError) as exc:
        report.update(state='failed',reason=str(exc) if isinstance(exc,ValueError) and str(exc).replace('_','').isalnum() else type(exc).__name__)
        return report


def update_cua_driver(root, *, archive_path=None, version=None, expected_sha256=None,
                      download_url=None, allow_unsigned_test=False, allow_unverified_sha256=False):
    """Upgrade Mimi's isolated Cua Driver under the install fence without touching user data."""
    from .cua_driver_bundle import upgrade_bundle
    root = _root(root)
    with install_fence(root):
        return upgrade_bundle(
            root/'runtime',
            archive_path=archive_path,
            version=version,
            expected_sha256=expected_sha256,
            download_url=download_url,
            allow_unsigned_test=allow_unsigned_test,
            allow_unverified_sha256=allow_unverified_sha256,
        )


def rollback_cua_driver(root, *, target_version=None, allow_unsigned_test=False):
    """Roll back Mimi's isolated Cua Driver to its preserved prior release under the install fence."""
    from .cua_driver_bundle import rollback_bundle
    root = _root(root)
    with install_fence(root):
        return rollback_bundle(
            root/'runtime',
            target_version=target_version,
            allow_unsigned_test=allow_unsigned_test,
        )


def ota_apply_update(install_root, *, repo_urls, channel='alpha', platform=None,
                     arch=None, instance_id=None, proxy_url=None, manual=False,
                     now=None):
    """Thin TUF-verified OTA update hook delegating to :mod:`deploy.mimi_cli.ota_client`."""
    from .ota_client import OtaClient
    client = OtaClient(
        install_root=install_root,
        repo_urls=repo_urls,
        channel=channel,
        platform=platform,
        arch=arch,
        instance_id=instance_id,
        proxy_url=proxy_url,
    )
    return client.apply_update(manual=manual, now=now)


def ota_recover_interrupted(install_root, *, repo_urls, channel='alpha',
                          platform=None, arch=None):
    """Thin crash-recovery hook delegating to :mod:`deploy.mimi_cli.ota_client`."""
    from .ota_client import OtaClient
    client = OtaClient(
        install_root=install_root,
        repo_urls=repo_urls,
        channel=channel,
        platform=platform,
        arch=arch,
    )
    return client.recover_interrupted_update()
