"""Create owned directories/config/unit plan; never invoke privileged effects."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import copy
import fcntl
import hashlib
import json
import os
import stat
import time
from pathlib import Path

from .config import _merge, load_config, projections, revision, safe_path, validate_config, write_bytes, write_projection
from .payload import payload


class FakeExecutor:
    """Explicit local test double, not a Linux/systemd implementation."""
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = []

    def execute(self, effect):
        self.calls.append(effect)
        if effect == self.fail:
            raise RuntimeError('fake_executor_failure')


def _quote(value):
    return '"'+str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')+'"'


def unit_plan(root):
    """An inert user service plan; Linux activation remains a separate gate."""
    env = {
        'ASSISTHUB_DB_PATH': root/'data/core.sqlite3',
        'ASSISTHUB_BLOB_DIR': root/'data/blobs',
        'ASSISTHUB_CORE_SOCKET': root/'run/core.sock',
        'ASSISTHUB_CORE_HOST_SOCKET': root/'run/host.sock',
        'ASSISTHUB_CORE_MEMORY_CONFIG': root/'config/core-memory.json',
        'PYTHONPATH': os.pathsep.join((str(root/'app/core'), str(root/'app'))),
        'PYTHONDONTWRITEBYTECODE': '1',
    }
    return ('[Unit]\nDescription=Mimi Core\n'
            '[Service]\nType=simple\nUMask=0077\n'
            'WorkingDirectory='+_quote(root/'app')+'\n'+
            ''.join('Environment='+_quote(k+'='+str(v))+'\n' for k, v in env.items())+
            'ExecStart=/usr/bin/env python3 -m assisthub_core.server\n'
            'Restart=on-failure\n[Install]\nWantedBy=default.target\n').encode()



@dataclass
class InstallFence:
    root: Path
    descriptor: int
    owner_pid: int
    active: bool = True


@dataclass
class InstallStage:
    root: Path
    fence: InstallFence
    purpose: str
    config: dict
    config_path: Path
    config_revision: str
    source_root: Path
    source_kind: str
    prior_inventory: object
    prior_inventory_bytes: object
    prior_inventory_revision: object
    compiled: dict
    packaged: dict
    unit_bytes: bytes
    paths: dict
    directories: list
    journal_revision: object
    removal_revisions: dict = field(default_factory=dict)
    retry_revisions: dict = field(default_factory=dict)
    state: str = 'prepared'
    changes: list = field(default_factory=list)
    pending_inventory: object = None
    failure_phase: object = None
    failed_effect: object = None
    published_revision: object = None
    switched_at: object = None
    health_process: object = None
    expected_health: object = None
    full_snapshot_bindings: dict = field(default_factory=dict)


@contextmanager
def install_fence(root, *, create=False):
    root = safe_path(root)
    if any(c in str(root) for c in '\n\r\x00'):
        raise ValueError('root_invalid')
    if create:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (not root.is_dir() or root.stat().st_uid != os.geteuid()
            or root.stat().st_mode & 0o077):
        raise ValueError('install_root_permissions_unsafe')
    path = safe_path(root/'.install.lock')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    fence = InstallFence(root, fd, os.getpid())
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('install_lock_unsafe')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if create else fcntl.LOCK_NB))
        except BlockingIOError as exc:
            raise ValueError('runtime_or_install_writer_active') from exc
        yield fence
    finally:
        fence.active = False
        os.close(fd)


def _check_fence(fence, root):
    if (not isinstance(fence, InstallFence) or not fence.active
            or fence.owner_pid != os.getpid() or fence.root != root):
        raise ValueError('active_install_fence_required')
    actual = os.fstat(fence.descriptor)
    current = safe_path(root/'.install.lock').stat()
    if (actual.st_dev, actual.st_ino) != (current.st_dev, current.st_ino):
        raise ValueError('install_fence_inode_conflict')


def _check_stage(stage, fence):
    if not isinstance(stage, InstallStage) or stage.fence is not fence:
        raise ValueError('stage_install_fence_mismatch')
    _check_fence(fence, stage.root)


def _receipt(stage):
    return safe_path(stage.root.with_name(stage.root.name+'.ownership.json'))


def authenticate_prior_install(stage, *, fence):
    """Reverify a previously authenticated receipt; never capture installed hashes.

    Must run before snapshot binding production AND consumption, while the same
    installation fence is held. A new install cannot backfill this authority.
    """
    from .uninstall import _inventory, _prepare, _verify_install_projections
    _check_stage(stage, fence)
    if stage.state != 'prepared' or stage.prior_inventory is None:
        raise ValueError('prior_authenticated_receipt_required')
    inventory, path, stamp = _inventory(stage.root, _receipt(stage))
    if (stamp != stage.prior_inventory_revision or inventory != stage.prior_inventory
            or path.read_bytes() != stage.prior_inventory_bytes):
        raise ValueError('inventory_revision_conflict')
    if inventory['profile'] != stage.config['profile']:
        raise ValueError('install_inventory_profile_conflict')
    _verify_install_projections(stage.root, inventory)
    if len(_prepare(stage.root, inventory)) != len(inventory['files']):
        raise ValueError('owned_install_path_missing')
    if revision(path) != stamp:
        raise ValueError('inventory_revision_conflict')
    _check_stage(stage, fence)
    return inventory


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode()


def _install_value(obj, path):
    """Missing keys are absent; a nonobject parent is never ours to replace."""
    current = obj
    for key in path:
        if not isinstance(current, dict):
            raise ValueError('install_projection_parent_conflict')
        if key not in current:
            raise KeyError(key)
        current = current[key]
    return current


def _check_revisions(observed, error='projection_revision_conflict'):
    if any(revision(path) != stamp for path, stamp in observed.items()):
        raise ValueError(error)


def _fully_removed(root, inventory):
    """Recognize a completed removal without deleting its historical receipt.

    Only an independent install may use this state. Every captured byte and
    owned projection leaf must be absent; partial removal is still a conflict.
    Unowned runtime fields and business state are never adopted or removed.
    """
    observed = {}
    for name, item in inventory['files'].items():
        path = safe_path(root/name)
        observed[path] = revision(path)
        if observed[path] is None:
            continue
        if item['kind'] == 'bytes':
            return None
        obj = load_config(path)
        if not isinstance(obj, dict):
            raise ValueError('install_projection_parent_conflict')
        for owned in item['owned']:
            try:
                _install_value(obj, owned['path'])
            except KeyError:
                continue
            return None
    _check_revisions(observed)
    return observed


def _retry_revisions(root, journal, stamp, names):
    """A failure journal may veto a retry, never certify successful ownership."""
    record = load_config(journal)
    if revision(journal) != stamp:
        raise ValueError('rollback_manifest_revision_conflict')
    revisions = record.get('retry_revisions') if isinstance(record, dict) else None
    if (not isinstance(revisions, dict) or set(revisions) != names
            or any(value is not None and (not isinstance(value, str) or len(value) != 64
                   or any(c not in '0123456789abcdef' for c in value))
                   for value in revisions.values())):
        raise ValueError('install_recovery_record_invalid')
    observed = {safe_path(root/name): value for name, value in revisions.items()}
    _check_revisions(observed, 'install_recovery_revision_conflict')
    return observed


def prepare_install(root, config_path, *, fence, purpose='install', allow_payload_additions=False):
    from .uninstall import (_inventory, _prepare, _verify_install_projections,
                            _allowed, _owned, distribution_root)
    root = safe_path(root)
    _check_fence(fence, root)
    if purpose not in ('install', 'update') or type(allow_payload_additions) is not bool:
        raise ValueError('install_purpose_invalid')
    journal = root/'rollback-install.json'
    journal_revision = revision(journal)
    if journal_revision is not None:
        record = load_config(journal)
        if revision(journal) != journal_revision:
            raise ValueError('rollback_manifest_revision_conflict')
        if isinstance(record, dict) and (record.get('state') == 'pending' or record.get('retry_blocked')):
            # An interrupted attempt without a durable failure snapshot (or a
            # failed rollback) requires manual review, even with an old receipt.
            raise ValueError('install_recovery_required')
    config_path = safe_path(config_path)
    config_revision = revision(config_path)
    config = validate_config(load_config(config_path))
    if revision(config_path) != config_revision:
        raise ValueError('update_config_revision_conflict')
    compiled = projections(root, config)
    packaged = payload(root, config['profile'])
    unit = root/'units/mimi-core.service'
    unit_bytes = unit_plan(root)
    packaged[unit] = unit_bytes
    source = safe_path(distribution_root())
    is_installed = (source.is_relative_to(root) or source.name == 'app'
                    or (source.parent/'.install.lock').exists())
    inventory_path = safe_path(root.with_name(root.name+'.ownership.json'))
    stamp = revision(inventory_path)
    before = inventory_path.read_bytes() if stamp is not None else None
    if before is not None and hashlib.sha256(before).hexdigest() != stamp:
        raise ValueError('inventory_revision_conflict')
    prior = None
    removal_revisions = {}
    names = {str(p.relative_to(root)) for p in packaged}
    if stamp is not None:
        prior, _, checked = _inventory(root, inventory_path)
        if checked != stamp:
            raise ValueError('inventory_revision_conflict')
        if prior['profile'] != config['profile']:
            raise ValueError('install_inventory_profile_conflict')
        _verify_install_projections(root, prior)
        if purpose == 'install' and not is_installed:
            removed = _fully_removed(root, prior)
            if removed is not None:
                # Keep both receipt CAS and the removal observation. A later
                # path snapshot must not adopt fields restored by another writer.
                removal_revisions, prior = removed, None
    if prior is not None:
        if len(_prepare(root, prior)) != len(prior['files']):
            raise ValueError('owned_install_path_missing')
        prior_names = {n for n,i in prior['files'].items() if i['kind']=='bytes'}
        additions = names - prior_names
        can_add = purpose=='update' and allow_payload_additions and not is_installed
        if (prior_names - names or (additions and not can_add)
                or not all(_allowed(n, 'bytes', config['profile']) for n in additions)):
            raise ValueError('installed_source_inventory_mismatch')
        if any(revision(root/name) is not None for name in additions):
            raise ValueError('unowned_payload_addition_exists')
    elif purpose == 'update':
        raise ValueError('trusted_install_inventory_required')
    if is_installed:
        if source != root/'app' or prior is None:
            raise ValueError('trusted_install_inventory_required')
        if names != {n for n,i in prior['files'].items() if i['kind']=='bytes'}:
            raise ValueError('installed_source_inventory_mismatch')
        if any(hashlib.sha256(data).hexdigest() != prior['files'][str(p.relative_to(root))]['revision']
               for p,data in packaged.items()):
            raise ValueError('installed_source_revision_conflict')
    if purpose=='update' and journal_revision is not None:
        raise ValueError('partial_install_requires_review')
    retry_revisions = {}
    if prior is None and journal_revision is not None:
        retry_revisions = _retry_revisions(root, journal, journal_revision,
                                          names | {str(p.relative_to(root)) for p in compiled})
    _check_revisions(removal_revisions)
    paths = {}
    for path,data in packaged.items():
        before_revision = revision(path)
        if path in removal_revisions and before_revision != removal_revisions[path]:
            raise ValueError('projection_revision_conflict')
        if path in retry_revisions and before_revision != retry_revisions[path]:
            raise ValueError('install_recovery_revision_conflict')
        if prior is None and before_revision is not None and before_revision != hashlib.sha256(data).hexdigest():
            raise ValueError('unrecognized_installed_bytes')
        before_bytes = path.read_bytes() if before_revision else None
        if before_bytes is not None and hashlib.sha256(before_bytes).hexdigest()!=before_revision:
            raise ValueError('projection_revision_conflict')
        paths[path] = dict(kind='bytes', before_revision=before_revision,
                           before_bytes=before_bytes,
                           planned_revision=hashlib.sha256(data).hexdigest(),
                           after_revision=None, attempted=False, applied=False)
    for path,(patch,replacements) in compiled.items():
        before_revision = revision(path)
        if path in removal_revisions and before_revision != removal_revisions[path]:
            raise ValueError('projection_revision_conflict')
        if path in retry_revisions and before_revision != retry_revisions[path]:
            raise ValueError('install_recovery_revision_conflict')
        obj = load_config(path) if before_revision is not None else {}
        if not isinstance(obj, dict):
            raise ValueError('projection_object_required')
        if path.name in ('core-memory.json','mimi_memory_transport.json','desired.json') and set(obj)-set(patch):
            raise ValueError('exact_projection_unowned_fields')
        after_owned = _owned(patch, replacements)
        before_owned = []
        for owned in after_owned:
            try:
                value = copy.deepcopy(_install_value(obj, owned['path']))
                present = True
            except KeyError:
                value, present = None, False
            before_owned.append(dict(path=owned['path'], value=value, present=present))
        planned = _json_bytes(_merge(obj, patch, replacements))
        paths[path] = dict(kind='projection', before_revision=before_revision,
                           before_owned=before_owned, after_owned=after_owned,
                           planned_revision=hashlib.sha256(planned).hexdigest(),
                           after_revision=None, attempted=False, applied=False)
        if revision(path) != before_revision:
            raise ValueError('projection_revision_conflict')
    directories = {root/n for n in ('config','data','data/blobs','run','units','profiles','profiles/'+config['profile'])}
    for path in packaged:
        parent = path.parent
        while parent != root:
            directories.add(parent)
            parent = parent.parent
    dirs = sorted(directories, key=lambda p:(len(p.parts),str(p)))
    for path in dirs:
        safe_path(path)
    stage = InstallStage(root, fence, purpose, config, config_path, config_revision, source,
                         'installed' if is_installed else 'independent', prior, before, stamp,
                         compiled, packaged, unit_bytes, paths, dirs, journal_revision,
                         removal_revisions=removal_revisions, retry_revisions=retry_revisions)
    _recheck_prepared(stage)
    return stage


def _recheck_prepared(stage):
    if revision(stage.config_path) != stage.config_revision:
        raise ValueError('update_config_revision_conflict')
    if revision(_receipt(stage)) != stage.prior_inventory_revision:
        raise ValueError('inventory_revision_conflict')
    if revision(stage.root/'rollback-install.json') != stage.journal_revision:
        raise ValueError('rollback_manifest_revision_conflict')
    _check_revisions(stage.removal_revisions)
    _check_revisions(stage.retry_revisions, 'install_recovery_revision_conflict')
    if any(revision(p) != rec['before_revision'] for p,rec in stage.paths.items()):
        raise ValueError('projection_revision_conflict')
    actual = payload(stage.root,stage.config['profile'])
    actual[stage.root/'units/mimi-core.service'] = unit_plan(stage.root)
    if actual!=stage.packaged:
        raise ValueError('distribution_source_revision_conflict')


def apply_install(stage, *, fence, executor=None):
    from .uninstall import _capture_applied
    _check_stage(stage, fence)
    if stage.state != 'prepared':
        raise ValueError('install_stage_not_prepared')
    _recheck_prepared(stage)
    # write_bytes fsyncs both the file and its parent before returning. No
    # managed directory/projection/payload may change until this guard is durable.
    journal = stage.root/'rollback-install.json'
    write_bytes(journal, _json_bytes(dict(state='pending', retry_blocked=True)),
                expected_revision=stage.journal_revision)
    stage.journal_revision = revision(journal)
    stage.state, stage.failure_phase = 'applying', 'switch'
    for path in stage.directories:
        if not path.exists():
            path.mkdir(mode=0o700)
            stage.changes.append(dict(path=str(path.relative_to(stage.root)),action='created_directory'))
        if not path.is_dir() or path.stat().st_mode & 0o077:
            raise ValueError('install_directory_permissions_unsafe')
    # This is the existing installer/compiler write loop, reused by both callers.
    for path in (*stage.compiled, *stage.packaged):
        rec = stage.paths[path]
        rec['attempted'] = True
        try:
            if rec['kind']=='projection':
                patch,replacements = stage.compiled[path]
                changed = write_projection(path,patch,expected_revision=rec['before_revision'],replace_objects=replacements)
            else:
                changed = write_bytes(path,stage.packaged[path],expected_revision=rec['before_revision'])
        except (OSError,ValueError,RuntimeError):
            if revision(path)==rec['planned_revision']:
                rec['applied'],rec['after_revision'] = True,rec['planned_revision']
            raise
        rec['applied'],rec['after_revision'] = True,revision(path)
        if changed:
            stage.changes.append(dict(path=str(path.relative_to(stage.root)),
                                      before_revision=rec['before_revision'],after_revision=rec['after_revision']))
    if executor is not None:
        for effect in ('daemon-reload','enable:mimi-core.service'):
            stage.failed_effect = effect
            executor.execute(effect)
        stage.failed_effect = None
    stage.pending_inventory = _capture_applied(stage.root,stage.config,stage.packaged,stage.compiled)
    stage.state,stage.switched_at = 'switched',time.monotonic()
    return dict(state='switched',ownership_state='deferred',changed_paths=[c['path'] for c in stage.changes])


def _journal(stage, **facts):
    journal = stage.root/'rollback-install.json'
    # Bind to what this attempt wrote (or its untouched preimage), never to a
    # fresh read after failure: that could legitimize a concurrent user's edit.
    # Prior-owned rollback/recovery remains a separate, explicitly reviewed path.
    retry_revisions = ({str(path.relative_to(stage.root)):
                        rec['planned_revision'] if rec['applied'] else rec['before_revision']
                        for path, rec in stage.paths.items()}
                       if stage.prior_inventory is None else None)
    write_projection(journal,dict(state='partial',changes=stage.changes,
                     failed_effect=stage.failed_effect,failure_type='InstallFailure',
                     retry_blocked=stage.state == 'recovery_required',
                     retry_revisions=retry_revisions,
                     rollback='Review owned code/config only; never replace business data.',**facts),
                     expected_revision=stage.journal_revision)
    stage.journal_revision = revision(journal)


def _invalidate_inventory(stage, reason):
    from .uninstall import _unlink
    receipt = stage.root.with_name(stage.root.name+'.ownership.json')
    safe = True
    try:
        current = revision(receipt)
    except (OSError,ValueError):
        current,safe = None,False
    authorized = {stage.prior_inventory_revision,stage.published_revision}-{None}
    state = 'invalidated' if safe and (current is None or current in authorized) else 'conflict'
    errors = []
    try:
        _journal(stage,ownership_state=state,rollback_state='recovery_required',
                 failed_phase=stage.failure_phase,reason=reason,recovery_required=True)
    except (OSError,ValueError,RuntimeError):
        errors.append('failure_inventory_write_failed')
        if current in authorized:
            state = 'invalidation_failed'
    # A failed journal publication must never remove the last durable authority.
    # During apply, the pending record also remains as a fail-closed retry guard.
    if not errors and current in authorized:
        try:
            _unlink(receipt,current)
        except (OSError,ValueError,RuntimeError):
            state = 'invalidation_failed'
            errors.append('receipt_invalidation_failed')
    return dict(state='recovery_required',rollback_state='recovery_required',ownership_state=state,errors=errors)


def commit_install(stage, *, fence, health=None, defer_journal_cleanup=False):
    from .uninstall import _capture_applied, _unlink
    _check_stage(stage, fence)
    if stage.state != 'switched':
        raise ValueError('install_stage_not_switched')
    if stage.purpose=='update':
        process = stage.health_process
        if (not isinstance(health,dict) or health.get('accepted') is not True
                or health.get('scope')!='synthetic_core' or process is None
                or process.poll()!=0 or health.get('child_pid')!=process.pid
                or health.get('process_stopped') is not True
                or getattr(process,'mimi_root',None)!=stage.root
                or getattr(process,'mimi_started',0)<=stage.switched_at
                or not stage.expected_health
                or any(health.get(k)!=v for k,v in stage.expected_health.items())
                or health.get('binding_revision')!=revision(stage.root/'config/core-memory.json')):
            raise ValueError('declared_update_health_required')
    stage.failure_phase = 'receipt'
    inventory = _capture_applied(stage.root,stage.config,stage.packaged,stage.compiled)
    if revision(_receipt(stage))!=stage.prior_inventory_revision:
        raise ValueError('inventory_revision_conflict')
    journal = stage.root/'rollback-install.json'
    if revision(journal)!=stage.journal_revision:
        raise ValueError('rollback_manifest_revision_conflict')
    data = _json_bytes(inventory)
    if any(revision(stage.root/n)!=i['revision'] for n,i in inventory['files'].items()):
        raise ValueError('inventory_revision_conflict')
    stage.published_revision = hashlib.sha256(data).hexdigest()
    write_bytes(_receipt(stage),data,expected_revision=stage.prior_inventory_revision)
    stage.pending_inventory,stage.state = inventory,'committed'
    # Retain pending protection through receipt publication, including failures
    # after replacement/fsync. Failure handling cannot fall back to first install.
    if stage.journal_revision is not None and not defer_journal_cleanup:
        _unlink(journal,stage.journal_revision)
        stage.journal_revision = None
    return dict(state='committed',ownership_state='refreshed',ownership_inventory=str(_receipt(stage)))


def _restore_owned(obj, owned):
    for item in owned:
        current = obj
        parents = []
        for key in item['path'][:-1]:
            parents.append((current,key))
            if key not in current:
                current[key] = {}
            if not isinstance(current[key],dict):
                raise ValueError('owned_projection_rollback_conflict')
            current = current[key]
        key = item['path'][-1]
        if item['present']:
            current[key] = copy.deepcopy(item['value'])
        else:
            current.pop(key,None)
            for parent,k in reversed(parents):
                if parent[k]=={}:
                    del parent[k]
    return obj


def _prior_restored(stage):
    from .uninstall import _same, _value
    for path,rec in stage.paths.items():
        if rec['kind']=='bytes':
            if revision(path)!=rec['before_revision']:
                return False
        else:
            obj = load_config(path) if path.exists() else {}
            for owned in rec['before_owned']:
                try:
                    value,present = _value(obj,owned['path']),True
                except ValueError:
                    value,present = None,False
                if present!=owned['present'] or (present and not _same(value,owned['value'])):
                    return False
    return True


def rollback_install(stage, *, fence, reason):
    from .uninstall import _verify_owned, _unlink
    _check_stage(stage,fence)
    if stage.state=='committed':
        raise ValueError('committed_install_rollback_refused')
    failures = []
    for path,rec in reversed(list(stage.paths.items())):
        if not rec['applied']:
            continue
        try:
            if rec['kind']=='bytes':
                if revision(path)!=rec['after_revision']:
                    raise ValueError('owned_bytes_rollback_conflict')
                if rec['before_bytes'] is None:
                    _unlink(path,rec['after_revision'])
                else:
                    write_bytes(path,rec['before_bytes'],expected_revision=rec['after_revision'])
            else:
                current_revision = revision(path)
                obj = load_config(path)
                _verify_owned(obj,rec['after_owned'])
                if revision(path)!=current_revision:
                    raise ValueError('projection_revision_conflict')
                obj = _restore_owned(obj,rec['before_owned'])
                if rec['before_revision'] is None and not obj:
                    _unlink(path,current_revision)
                else:
                    write_bytes(path,_json_bytes(obj),expected_revision=current_revision)
        except (OSError,ValueError,RuntimeError):
            failures.append(str(path.relative_to(stage.root)))
    try:
        restored = not failures and _prior_restored(stage)
    except (OSError,ValueError,RuntimeError):
        restored = False
    if not restored:
        stage.state = 'recovery_required'
        return _invalidate_inventory(stage,reason)
    try:
        receipt = _receipt(stage)
        current = revision(receipt)
    except (OSError,ValueError):
        stage.state = 'recovery_required'
        return _invalidate_inventory(stage,'inventory_path_conflict')
    if current==stage.prior_inventory_revision:
        pass
    elif stage.published_revision is not None and current==stage.published_revision:
        try:
            if stage.prior_inventory_bytes is None:
                _unlink(receipt,current)
            else:
                write_bytes(receipt,stage.prior_inventory_bytes,expected_revision=current)
        except (OSError,ValueError,RuntimeError):
            stage.state = 'recovery_required'
            return _invalidate_inventory(stage,reason)
    else:
        stage.state = 'recovery_required'
        return _invalidate_inventory(stage,'inventory_revision_conflict')
    if stage.prior_inventory is not None and stage.journal_revision is not None:
        try:
            _unlink(stage.root/'rollback-install.json',stage.journal_revision)
            stage.journal_revision = None
        except (OSError,ValueError,RuntimeError):
            stage.state = 'recovery_required'
            return _invalidate_inventory(stage,reason)
    stage.state = 'rolled_back'
    return dict(state='rolled_back',rollback_state='restored_owned',ownership_state='prior_preserved')


def ensure_cua_driver(root, *, archive_path=None, version=None, expected_sha256=None,
                      download_url=None, allow_unsigned_test=False, allow_unverified_sha256=False):
    """Install the pinned Cua Driver into ``<root>/runtime`` under the install fence."""
    from .cua_driver_bundle import install_bundle
    root = safe_path(root)
    with install_fence(root, create=True):
        return install_bundle(
            root/'runtime',
            archive_path=archive_path,
            version=version,
            expected_sha256=expected_sha256,
            download_url=download_url,
            allow_unsigned_test=allow_unsigned_test,
            allow_unverified_sha256=allow_unverified_sha256,
        )


def install(root, config_path, *, executor=None, install_cua_driver=False,
            cua_driver_archive=None, cua_driver_expected_sha256=None,
            cua_driver_allow_unsigned_test=False, cua_driver_allow_unverified_sha256=False):
    # Preserve config preflight before creating a previously absent root.
    validate_config(load_config(config_path))
    root = safe_path(root)
    if not root.exists():
        from .uninstall import distribution_root
        source = safe_path(distribution_root())
        if source.name == 'app' or (source.parent/'.install.lock').exists():
            raise ValueError('trusted_install_inventory_required')
    with install_fence(root,create=True) as fence:
        stage = prepare_install(root,config_path,fence=fence)
        try:
            apply_install(stage,fence=fence,executor=executor)
            commit_install(stage,fence=fence,defer_journal_cleanup=True)
            stage.failure_phase = 'coverage'
            from .capabilities import capability_state_list
            capabilities = capability_state_list(stage.root, stage.config,
                                                 ownership_inventory=_receipt(stage))
            if stage.journal_revision is not None:
                from .uninstall import _unlink
                _unlink(stage.root/'rollback-install.json',stage.journal_revision)
                stage.journal_revision = None
            cua_driver_result = None
            if install_cua_driver or cua_driver_archive is not None:
                from .cua_driver_bundle import install_bundle
                cua_driver_result = install_bundle(
                    stage.root/'runtime',
                    archive_path=cua_driver_archive,
                    expected_sha256=cua_driver_expected_sha256,
                    allow_unsigned_test=cua_driver_allow_unsigned_test,
                    allow_unverified_sha256=cua_driver_allow_unverified_sha256,
                )
            report = dict(state='prepared',effects='simulated' if executor else 'planned',
                          full_ready=False, runtime_activated=False, activation_status='blocked',
                          capabilities=capabilities,
                          profile_home=str(stage.root/'profiles'/stage.config['profile']),
                          ownership_inventory=str(_receipt(stage)),changed_paths=[c['path'] for c in stage.changes],
                          pending=['native session/Core service runtime verification','isolated Linux install/service acceptance'],
                          effect_plan=['daemon-reload','enable:mimi-core.service'])
            if cua_driver_result is not None:
                report['cua_driver'] = cua_driver_result
            return report
        except (OSError,ValueError,RuntimeError):
            if stage.state == 'prepared':
                # Preflight/pending persistence failed before construction.
                raise
            elif stage.state == 'committed':
                # Published bytes cannot be rolled back through an uncommitted
                # stage. Revoke the receipt and retain code and all user data.
                _invalidate_inventory(stage,'install_coverage_unverified')
            elif stage.prior_inventory is not None:
                result = rollback_install(stage,fence=fence,reason='install_failure')
                _journal(stage,ownership_state=result['ownership_state'],rollback_state=result['rollback_state'])
            elif stage.prior_inventory_revision is not None:
                # A completed uninstall retained its old receipt. A failed new
                # install must revoke that stale authority before a trusted retry.
                _invalidate_inventory(stage,'reinstall_incomplete')
            else:
                from .uninstall import _unlink
                if stage.published_revision is not None and revision(_receipt(stage))==stage.published_revision:
                    _unlink(_receipt(stage),stage.published_revision)
                _journal(stage,ownership_state='absent')
            raise
