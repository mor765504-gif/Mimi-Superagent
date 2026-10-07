"""Create owned directories/config/unit plan; never invoke privileged effects."""
import fcntl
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
    root = safe_path(root)
    if any(c in str(root) for c in '\n\r\x00'):
        raise ValueError('root_invalid')
    if root.exists() and (not root.is_dir() or root.stat().st_mode & 0o077):
        raise ValueError('install_root_permissions_unsafe')
    config = validate_config(load_config(config_path))
    compiled = projections(root, config)
    packaged = payload(root, config['profile'])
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
        changed = []
        failed_effect = None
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
            if journal.exists():
                if revision(journal) != journal_revision:
                    raise ValueError('rollback_manifest_revision_conflict')
                journal.unlink()
            return {'state': 'prepared', 'effects': 'simulated' if executor else 'planned',
                    'profile_home': str(root/'profiles'/config['profile']),
                    'changed_paths': [c['path'] for c in changed],
                    'pending': ['native session/Core service runtime verification',
                                'isolated Linux install/service acceptance'],
                    'effect_plan': ['daemon-reload', 'enable:mimi-core.service']}
        except (OSError, ValueError, RuntimeError) as exc:
            # This is an install failure inventory, not a data backup/recovery manifest.
            write_projection(journal, {'state': 'partial', 'changes': changed,
                             'failed_effect': failed_effect, 'failure_type': type(exc).__name__,
                             'rollback': 'Review changed projections; never replace business data.'},
                             expected_revision=journal_revision)
            raise
