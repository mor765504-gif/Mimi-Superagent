"""Small mount helpers for Mimi's owned, pinned Hermes gateway.

The caller owns startup, configuration and shutdown. No listener or Core is
created here; every DB returned is borrowed from the runner's native cache.
"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import tempfile

PROFILES = ('default', 'ai-daily')
PLUGINS = ('mimi_memory', 'mimi_tavern', 'mimi_capabilities')


def component_hash(directory):
    root = Path(directory)
    h = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('plugin_symlink_not_allowed')
        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
            name = path.relative_to(root).as_posix().encode()
            data = path.read_bytes()
            h.update(len(name).to_bytes(4, 'big') + name + len(data).to_bytes(8, 'big') + data)
    return h.hexdigest()


def install_plugins(home, source):
    """Install managed plugins, refusing to overwrite unrecorded user changes.

    Existing unmanaged copies are adopted only if identical. Replaced managed
    copies remain in the private backup directory. Return actual tree hashes;
    these are disk observations, not proof of Python imports.
    """
    home, source = Path(home), Path(source)
    plugins = home / 'plugins'
    plugins.mkdir(mode=0o700, parents=True, exist_ok=True)
    manifest_path = home / 'mimi-context-plugin-hashes.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if not isinstance(manifest, dict):
        raise ValueError('plugin_manifest_invalid')
    if any(not (source / name).is_dir() for name in PLUGINS):
        raise ValueError('plugin_source_missing')
    desired = {name: component_hash(source / name) for name in PLUGINS}
    # Preflight the entire set before modifying any component.
    for name in PLUGINS:
        target = plugins / name
        if target.is_symlink():
            raise ValueError('plugin_symlink_not_allowed')
        if target.exists():
            actual = component_hash(target)
            if actual != desired[name] and actual != manifest.get(name):
                raise ValueError('plugin_local_changes:' + name)
    backup_root = home / 'mimi-context-plugin-backups'
    backup_root.mkdir(mode=0o700, exist_ok=True)
    for name in PLUGINS:
        target = plugins / name
        if target.exists() and component_hash(target) == desired[name]:
            continue
        stage = Path(tempfile.mkdtemp(prefix='.' + name + '-', dir=plugins))
        backup = None
        try:
            shutil.copytree(source / name, stage, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            if component_hash(stage) != desired[name]:
                raise ValueError('plugin_copy_mismatch')
            if target.exists():
                backup = backup_root / (name + '-' + component_hash(target))
                if backup.exists():
                    if component_hash(backup) != component_hash(target):
                        raise ValueError('plugin_backup_conflict')
                    shutil.rmtree(target)
                else:
                    os.rename(target, backup)
            try:
                os.rename(stage, target)
            except BaseException:
                if not target.exists() and backup is not None and backup.exists():
                    shutil.copytree(backup, target)
                raise
        finally:
            if stage.exists(): shutil.rmtree(stage)
    observed = {name: component_hash(plugins / name) for name in PLUGINS}
    fd, temp = tempfile.mkstemp(prefix='.mimi-context-', dir=home)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(observed, out, sort_keys=True)
            out.flush(); os.fsync(out.fileno())
        os.replace(temp, manifest_path)
    finally:
        if os.path.exists(temp): os.unlink(temp)
    return observed


def session_dbs(runner):
    """Return actual native DB handles under each fixed profile scope.

    Requires the caller to enable multiplexing and create the native profile
    before starting the runner. The lineage server must stop before runner DBs.
    """
    from gateway.run import _profile_runtime_scope
    from hermes_cli.profiles import profiles_to_serve
    served = dict(profiles_to_serve(multiplex=True))
    if not getattr(runner.config, 'multiplex_profiles', False) or not set(PROFILES) <= served.keys():
        raise ValueError('native_profiles_not_served')
    result = {}
    for name in PROFILES:
        with _profile_runtime_scope(served[name]):
            wrapper = runner._session_db
            if wrapper is None:
                raise RuntimeError('native_profile_session_db_unavailable:' + name)
            result[name] = getattr(wrapper, '_db', wrapper)
    if result['default'] is result['ai-daily']:
        raise RuntimeError('native_profile_session_dbs_not_distinct')
    return result
