"""Inventory-bound local removal; preserve business data and unowned fields."""
from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .config import load_config, projections, revision, safe_path, validate_config, write_bytes
from .install import unit_plan
from .payload import CLI_FILES, DISTRIBUTION_FILES, PLUGIN_FILES, payload

EFFECTS = ('stop:mimi-core.service', 'disable:mimi-core.service',
           'remove:mimi-core.service', 'daemon-reload')
WIPE_ROOTS = ('data', 'materials', 'receipts', 'spool')


def distribution_root():
    return Path(__file__).resolve().parents[2]


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _same(left, right):
    return _canonical(left) == _canonical(right)


def _root(root):
    root = safe_path(root)
    if (not root.is_dir() or root.stat().st_uid != os.geteuid()
            or root.stat().st_mode & 0o077):
        raise ValueError('uninstall_root_unsafe')
    return root


def _owned(patch, replace_objects, prefix=()):
    result = []
    for key, value in patch.items():
        path = prefix + (key,)
        if isinstance(value, dict) and value and key not in replace_objects:
            result.extend(_owned(value, replace_objects, path))
        else:
            result.append({'path': list(path), 'value': copy.deepcopy(value)})
    return result


def _value(obj, path):
    current = obj
    for key in path:
        if not isinstance(current, dict) or key not in current:
            raise ValueError('owned_projection_modified')
        current = current[key]
    return current


def _verify_owned(obj, owned):
    if not isinstance(obj, dict):
        raise ValueError('projection_object_required')
    for item in owned:
        if not _same(_value(obj, item['path']), item['value']):
            raise ValueError('owned_projection_modified')


def capture_inventory(root, config):
    """Administrative capture from independent trusted code after successful install.

    This helper does not backfill ownership from installed source or adopt edited
    code. The installer uses the same finite verification after successful writes.
    Save the returned host-owned JSON outside the installed root. No credential
    values or unrelated runtime fields are captured.
    """
    root = _root(root)
    if safe_path(distribution_root()).is_relative_to(root):
        raise ValueError('independent_inventory_source_required')
    config = validate_config(config)
    if (root/'rollback-install.json').exists():
        raise ValueError('partial_install_inventory_unresolved')
    exact = payload(root, config['profile'])
    exact[root/'units/mimi-core.service'] = unit_plan(root)
    return _capture_applied(root, config, exact, projections(root, config))


def _capture_applied(root, config, exact, compiled):
    """Verify the installer's authenticated write set, not live source discovery.

    Caller must establish independent distribution or prior-receipt source trust
    before writes, and hold the install lock. No new authority is inferred here.
    """
    root = _root(root)
    files = {}
    for path, expected in exact.items():
        digest = hashlib.sha256(expected).hexdigest()
        if revision(path) != digest:
            raise ValueError('installed_bytes_not_owned')
        files[str(path.relative_to(root))] = {'kind': 'bytes', 'revision': digest}
    for path, (patch, replacements) in compiled.items():
        before = revision(path)
        if before is None:
            raise ValueError('installed_projection_missing')
        value = load_config(path)
        owned = _owned(patch, replacements)
        _verify_owned(value, owned)
        if revision(path) != before:
            raise ValueError('projection_revision_conflict')
        files[str(path.relative_to(root))] = {'kind': 'projection', 'revision': before, 'owned': owned}
    if any(revision(root/name) != item['revision'] for name, item in files.items()):
        raise ValueError('inventory_revision_conflict')
    return {'version': 1, 'root': str(root), 'profile': config['profile'], 'files': files}


def _verify_install_projections(root, inventory):
    """Require complete compiler ownership in a prior install receipt."""
    desired = inventory['files'].get('config/desired.json', {})
    if desired.get('kind') != 'projection':
        raise ValueError('install_inventory_projection_mismatch')
    config = {}
    for item in desired['owned']:
        if len(item['path']) != 1:
            raise ValueError('install_inventory_projection_mismatch')
        config[item['path'][0]] = item['value']
    config = validate_config(config)
    if config['profile'] != inventory['profile']:
        raise ValueError('install_inventory_profile_conflict')
    compiled = projections(root, config)
    names = {str(p.relative_to(root)) for p in compiled}
    if {n for n, i in inventory['files'].items() if i['kind']=='projection'} != names:
        raise ValueError('install_inventory_projection_mismatch')
    for path, (patch, replacements) in compiled.items():
        owned = inventory['files'][str(path.relative_to(root))]['owned']
        expected = _owned(patch, replacements)
        if not _same(sorted(owned, key=lambda i:i['path']), sorted(expected, key=lambda i:i['path'])):
            raise ValueError('install_inventory_projection_mismatch')


def _allowed(name, kind, profile):
    path = Path(name)
    if (not isinstance(name, str) or path.is_absolute() or not path.parts
            or any(p in ('.', '..', 'tests', '__pycache__') or p.startswith('.') for p in path.parts)
            or str(path) != name):
        return False
    projections_allowed = {'config/desired.json', 'config/hermes-projection.json', 'config/core-memory.json',
                           'profiles/'+profile+'/mimi_memory.json',
                           'profiles/'+profile+'/mimi_memory_transport.json',
                           'profiles/'+profile+'/config.yaml'}
    if kind == 'projection':
        return name in projections_allowed
    if kind != 'bytes':
        return False
    if name == 'units/mimi-core.service':
        return True
    parts = path.parts
    if parts[0] == 'app' and str(Path(*parts[1:])) in DISTRIBUTION_FILES:
        return True
    if parts[:-1] == ('app', 'deploy', 'mimi_cli'):
        return parts[-1] in CLI_FILES
    if parts[:-1] == ('profiles', profile, 'plugins', 'school_ingress'):
        return parts[-1] in ('__init__.py', 'plugin.yaml')
    return parts[-1] in PLUGIN_FILES and parts[:-1] in (
        ('app', 'deploy', 'hermes', 'plugins', 'mimi_memory'),
        ('profiles', profile, 'plugins', 'mimi_memory'))


def _inventory(root, path):
    if path is None:
        raise ValueError('install_inventory_required')
    path = safe_path(path)
    if path.is_relative_to(root):
        raise ValueError('external_inventory_required')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError('install_inventory_unsafe')
    stamp = revision(path)
    inventory = load_config(path)
    if revision(path) != stamp:
        raise ValueError('inventory_revision_conflict')
    if (not isinstance(inventory, dict) or set(inventory) != {'version', 'root', 'profile', 'files'}
            or type(inventory['version']) is not int or inventory['version'] != 1
            or inventory['root'] != str(root)
            or not isinstance(inventory['profile'], str)
            or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', inventory['profile'])
            or not isinstance(inventory['files'], dict) or not inventory['files']):
        raise ValueError('install_inventory_invalid')
    for name, item in inventory['files'].items():
        if not isinstance(item, dict) or not _allowed(name, item.get('kind'), inventory['profile']):
            raise ValueError('inventory_path_not_owned')
        keys = {'kind', 'revision', 'owned'} if item['kind'] == 'projection' else {'kind', 'revision'}
        if (set(item) != keys or not isinstance(item['revision'], str)
                or not re.fullmatch('[0-9a-f]{64}', item['revision'])):
            raise ValueError('install_inventory_invalid')
        if item['kind'] == 'projection':
            seen = []
            if not isinstance(item['owned'], list) or not item['owned']:
                raise ValueError('install_inventory_invalid')
            for owned in item['owned']:
                if (not isinstance(owned, dict) or set(owned) != {'path', 'value'}
                        or not isinstance(owned['path'], list) or not owned['path']
                        or not all(isinstance(k, str) and k for k in owned['path'])):
                    raise ValueError('install_inventory_invalid')
                key = tuple(owned['path'])
                if any(key[:len(old)] == old or old[:len(key)] == key for old in seen):
                    raise ValueError('install_inventory_invalid')
                seen.append(key)
                _canonical(owned['value'])
    return inventory, path, stamp


@contextmanager
def _lock(path, mode=0o600):
    path = safe_path(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('uninstall_lock_unsafe')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('runtime_or_install_writer_active') from exc
        yield
    finally:
        os.close(fd)


def _runtime_inactive(root):
    for name in ('core.sock', 'host.sock'):
        path = safe_path(root/'run'/name)
        if path.exists():
            raise ValueError('managed_runtime_socket_unresolved')
    if not safe_path(root/'data').is_dir():
        raise ValueError('core_data_directory_missing')


def _prepare(root, inventory):
    actions = {}
    for name, item in inventory['files'].items():
        path = safe_path(root/name)
        observed = revision(path)
        if observed is None:
            continue  # Already absent paths confer no deletion authority over new files.
        if item['kind'] == 'bytes':
            if observed != item['revision']:
                raise ValueError('owned_bytes_revision_conflict')
            actions[path] = (observed, None)
        else:
            obj = load_config(path)
            _verify_owned(obj, item['owned'])
            remaining = copy.deepcopy(obj)
            for owned in item['owned']:
                current = remaining
                parents = []
                for key in owned['path'][:-1]:
                    parents.append((current, key))
                    current = current[key]
                del current[owned['path'][-1]]
                for parent, key in reversed(parents):
                    if parent[key] == {}:
                        del parent[key]
            if revision(path) != observed:
                raise ValueError('projection_revision_conflict')
            output = (json.dumps(remaining, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode() if remaining else None
            actions[path] = (observed, output)
    return actions


def _wipe_inventory(root):
    files = {}
    def visit(path):
        path = safe_path(path)
        if path.is_dir():
            for child in sorted(path.iterdir()):
                visit(child)
        elif path.is_file():
            if not path.name.endswith('.lock'):
                files[path] = revision(path)
        else:
            raise ValueError('wipe_data_nonregular')
    for name in WIPE_ROOTS:
        path = safe_path(root/name)
        if path.exists():
            visit(path)
    return files


def _unlink(path, expected):
    # Keep lock inodes: deleting a held lock would break cooperating-writer fencing.
    lock = path.with_name('.'+path.name+'.lock')
    with _lock(lock):
        if revision(path) != expected:
            raise ValueError('owned_path_revision_conflict')
        path.unlink()
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def _stop_managed_cua_daemons(root):
    """Best-effort ownership-verified stop of Mimi-managed cua-driver daemons."""
    if not (root/'runtime/cua-driver/daemons').is_dir():
        return None
    try:
        from .cua_driver_bundle import stop_managed_daemons
    except ModuleNotFoundError:
        return None
    return stop_managed_daemons(root/'runtime')


def uninstall_cua_driver(root):
    """Cleanly remove Mimi's isolated Cua Driver under the install lock without touching user data."""
    from .cua_driver_bundle import uninstall_bundle
    root = _root(root)
    with _lock(root/'.install.lock'):
        return uninstall_bundle(root/'runtime')


def uninstall(root, inventory_path=None, *, executor=None, wipe_data=False, confirm_wipe_data=False,
              remove_cua_driver=False):
    if type(wipe_data) is not bool or type(confirm_wipe_data) is not bool or wipe_data != confirm_wipe_data:
        raise ValueError('wipe_data_requires_explicit_second_confirmation')
    root = _root(root)
    inventory, source, stamp = _inventory(root, inventory_path)
    with _lock(root/'.install.lock'):
        _runtime_inactive(root)
        cua_stop = _stop_managed_cua_daemons(root)
        # Existing Core uses this exact DB+'.lock' advisory fence. No Store import,
        # DB opening, migration, snapshot, service stop or send is performed here.
        with _lock(root/'data/core.sqlite3.lock', 0o644):
            observed = {safe_path(root/name): revision(root/name) for name in inventory['files']}
            actions = _prepare(root, inventory)
            if any(revision(path) != rev for path, rev in observed.items()):
                raise ValueError('uninstall_revision_conflict')
            wiped = _wipe_inventory(root) if wipe_data else {}
            if executor is not None:
                for effect in EFFECTS:
                    executor.execute(effect)
            _runtime_inactive(root)
            if revision(source) != stamp or any(revision(path) != rev for path, rev in observed.items()):
                raise ValueError('uninstall_revision_conflict')
            if wipe_data and _wipe_inventory(root) != wiped:
                raise ValueError('wipe_data_revision_conflict')
            removed, preserved = [], []
            # Imported installed CLI modules remain available until final removal.
            order = sorted(actions, key=lambda p: (p.is_relative_to(root/'app/deploy/mimi_cli'), str(p)))
            for path in order:
                expected, output = actions[path]
                if output is None:
                    _unlink(path, expected)
                    removed.append(str(path.relative_to(root)))
                else:
                    write_bytes(path, output, expected_revision=expected)
                    preserved.append(str(path.relative_to(root)))
            for path, expected in wiped.items():
                _unlink(path, expected)
            cua_removed = None
            if remove_cua_driver:
                try:
                    from .cua_driver_bundle import uninstall_bundle
                    cua_removed = uninstall_bundle(root/'runtime')
                except ModuleNotFoundError:
                    cua_removed = {'state': 'skipped', 'reason': 'cua_driver_bundle_module_not_packaged'}
            result = {'state': 'uninstalled', 'effects': 'simulated' if executor else 'planned',
                      'runtime_stop': 'simulated' if executor else 'not_executed',
                      'effect_plan': list(EFFECTS), 'removed_paths': removed,
                      'preserved_projections': preserved, 'data_preserved': not wipe_data,
                      'wiped_paths': [str(p.relative_to(root)) for p in wiped],
                      'writer_fence': 'local_core_flock_only',
                      'preserved': ['unowned fields/files', 'directories and lock inodes',
                                    'profile state and external consumers'],
                      'pending': ['isolated Linux stop/remove/readback acceptance']}
            if cua_stop is not None:
                result['cua_driver_daemons_stopped'] = cua_stop
            if cua_removed is not None:
                result['cua_driver_uninstalled'] = cua_removed
            return result
