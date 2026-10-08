"""Create owned directories/config/unit plan; never invoke privileged effects."""
import fcntl
import hashlib
import json
import os
from pathlib import Path

from .config import load_config, projections, revision, safe_path, validate_config, write_bytes, write_projection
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


def install(root, config_path, *, executor=None):
    # Lazy import keeps the accepted install/unit-plan and inventory API cycle finite.
    from .uninstall import (_capture_applied, _inventory, _prepare, _unlink,
                            _verify_install_projections, distribution_root)
    root = safe_path(root)
    if any(c in str(root) for c in '\n\r\x00'):
        raise ValueError('root_invalid')
    if root.exists() and (not root.is_dir() or root.stat().st_uid != os.geteuid()
                          or root.stat().st_mode & 0o077):
        raise ValueError('install_root_permissions_unsafe')
    config = validate_config(load_config(config_path))
    compiled = projections(root, config)
    packaged = payload(root, config['profile'])
    inventory_path = safe_path(root.with_name(root.name+'.ownership.json'))
    inventory_revision = revision(inventory_path)
    inventory_before = inventory_path.read_bytes() if inventory_revision is not None else None
    if inventory_before is not None and hashlib.sha256(inventory_before).hexdigest() != inventory_revision:
        raise ValueError('inventory_revision_conflict')
    prior = None
    if inventory_revision is not None:
        prior, _, stamp = _inventory(root, inventory_path)
        if stamp != inventory_revision:
            raise ValueError('inventory_revision_conflict')
        if prior['profile'] != config['profile']:
            raise ValueError('install_inventory_profile_conflict')
        _verify_install_projections(root, prior)
        expected_names = {str(p.relative_to(root)) for p in packaged} | {'units/mimi-core.service'}
        if {name for name, item in prior['files'].items() if item['kind']=='bytes'} != expected_names:
            raise ValueError('installed_source_inventory_mismatch')
        # Never overwrite changed owned targets, including config owned leaves.
        if len(_prepare(root, prior)) != len(prior['files']):
            raise ValueError('owned_install_path_missing')
    source = safe_path(distribution_root())
    installed_source = (source.is_relative_to(root) or source.name == 'app'
                        or (source.parent/'.install.lock').exists())
    if installed_source:
        if source != root/'app':
            raise ValueError('independent_install_source_required')
        if prior is None:
            raise ValueError('trusted_install_inventory_required')
        # payload() reads this installed distribution. Authenticate every byte
        # against EXTERNAL prior authority before allowing those bytes to write.
        for path, data in packaged.items():
            item = prior['files'][str(path.relative_to(root))]
            if hashlib.sha256(data).hexdigest() != item['revision']:
                raise ValueError('installed_source_revision_conflict')
    # Preflight malformed/exact-owner projections before producing any new config.
    revisions = {}
    for path, (projection, _) in compiled.items():
        revisions[path] = revision(path)
        if path.exists():
            old = load_config(path)
            if not isinstance(old, dict):
                raise ValueError('projection_object_required')
            if path.name in ('core-memory.json', 'mimi_memory_transport.json', 'desired.json') and set(old) - set(projection):
                raise ValueError('exact_projection_unowned_fields')
    unit = root/'units/mimi-core.service'
    revisions[unit] = revision(unit)
    for path in packaged:
        revisions[path] = revision(path)
        if prior is None and revisions[path] is not None and revisions[path] != hashlib.sha256(packaged[path]).hexdigest():
            raise ValueError('unrecognized_installed_bytes')
    if prior is None and revisions[unit] is not None and revisions[unit] != hashlib.sha256(unit_plan(root)).hexdigest():
        raise ValueError('unrecognized_installed_bytes')
    journal = root/'rollback-install.json'
    journal_revision = revision(journal)
    # No runtime/profile discovery and no real HOME/config reads.
    directories = {root/name for name in ('config', 'data', 'data/blobs', 'run', 'units', 'profiles',
                                          'profiles/'+config['profile'])}
    for path in packaged:
        parent = path.parent
        while parent != root:
            directories.add(parent)
            parent = parent.parent
    dirs = sorted((str(p.relative_to(root)) for p in directories), key=lambda p: (len(Path(p).parts), p))
    for name in dirs:
        safe_path(root/name)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = safe_path(root/'.install.lock')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # If another install changed anything since preflight, fail rather than overwrite.
        if any(revision(p) != rev for p, rev in revisions.items()):
            raise ValueError('projection_revision_conflict')
        if revision(inventory_path) != inventory_revision:
            raise ValueError('inventory_revision_conflict')
        if prior is not None:
            if len(_prepare(root, prior)) != len(prior['files']):
                raise ValueError('owned_install_path_missing')
        changed = []
        failed_effect = None
        publication_attempted = False
        try:
            for name in dirs:
                path = root/name
                if not path.exists():
                    path.mkdir(mode=0o700)
                    changed.append({'path': name, 'action': 'created_directory'})
                if not path.is_dir():
                    raise ValueError('install_directory_invalid')
                if path.stat().st_mode & 0o077:
                    raise ValueError('install_directory_permissions_unsafe')
            for path, (projection, owned_objects) in compiled.items():
                if write_projection(path, projection, expected_revision=revisions[path], replace_objects=owned_objects):
                    changed.append({'path': str(path.relative_to(root)), 'before_revision': revisions[path], 'after_revision': revision(path)})
            for path, data in packaged.items():
                if write_bytes(path, data, expected_revision=revisions[path]):
                    changed.append({'path': str(path.relative_to(root)), 'before_revision': revisions[path], 'after_revision': revision(path)})
            if write_bytes(unit, unit_plan(root), expected_revision=revisions[unit]):
                changed.append({'path': str(unit.relative_to(root)), 'before_revision': revisions[unit], 'after_revision': revision(unit)})
            if executor is not None:
                for effect in ('daemon-reload', 'enable:mimi-core.service'):
                    failed_effect = effect
                    executor.execute(effect)
                failed_effect = None
            exact = dict(packaged)
            exact[unit] = unit_plan(root)
            inventory = _capture_applied(root, config, exact, compiled)
            inventory_data = (json.dumps(inventory, sort_keys=True, ensure_ascii=False,
                                         indent=2, allow_nan=False)+'\n').encode()
            # Verify before retiring failure metadata; receipt publication is the
            # last write on the successful path. Failed effects never reach it.
            if revision(inventory_path) != inventory_revision:
                raise ValueError('inventory_revision_conflict')
            if journal.exists():
                if revision(journal) != journal_revision:
                    raise ValueError('rollback_manifest_revision_conflict')
                journal.unlink()
                journal_revision = None
            if any(revision(root/name) != item['revision'] for name, item in inventory['files'].items()):
                raise ValueError('inventory_revision_conflict')
            publication_attempted = True
            write_bytes(inventory_path, inventory_data, expected_revision=inventory_revision)
            return {'state': 'prepared', 'effects': 'simulated' if executor else 'planned',
                    'profile_home': str(root/'profiles'/config['profile']),
                    'ownership_inventory': str(inventory_path),
                    'changed_paths': [c['path'] for c in changed],
                    'pending': ['native session/Core service runtime verification',
                                'isolated Linux install/service acceptance'],
                    'effect_plan': ['daemon-reload', 'enable:mimi-core.service']}
        except (OSError, ValueError, RuntimeError) as exc:
            # write_bytes may raise on directory fsync after atomic replacement.
            # Revoke only our published bytes; never undo a concurrent receipt.
            if publication_attempted:
                published = hashlib.sha256(inventory_data).hexdigest()
                if published != inventory_revision and revision(inventory_path) == published:
                    if inventory_before is None:
                        _unlink(inventory_path, published)
                    else:
                        write_bytes(inventory_path, inventory_before, expected_revision=published)
            # This is an install failure inventory, not a data backup/recovery manifest.
            write_projection(journal, {'state': 'partial', 'changes': changed,
                             'failed_effect': failed_effect, 'failure_type': type(exc).__name__,
                             'rollback': 'Review changed projections; never replace business data.'},
                             expected_revision=journal_revision)
            raise
