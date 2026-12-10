"""Small mount helpers for Mimi's owned, pinned Hermes gateway.

The caller owns startup, configuration and shutdown. No listener or Core is
created here; every DB returned is borrowed from the runner's native cache.
"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import stat
import tempfile

PROFILES = ('default', 'ai-daily')
PLUGINS = ('mimi_memory', 'mimi_tavern', 'mimi_capabilities', 'mimi_search_strategy', 'mimi_media_evidence', 'mimi_orchestration', 'mimi_desktop_gui')


def component_hash(directory):
    root = Path(directory)
    if root.is_symlink():
        raise ValueError('plugin_symlink_not_allowed')
    h = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('plugin_symlink_not_allowed')
        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
            name = path.relative_to(root).as_posix().encode()
            data = path.read_bytes()
            h.update(len(name).to_bytes(4, 'big') + name + len(data).to_bytes(8, 'big') + data)
    return h.hexdigest()


def _owned_paths(root, *, recursive=False):
    """Check the whole mutation boundary before changing any permissions."""
    paths = [Path(root)]
    for path in paths:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise ValueError('plugin_symlink_not_allowed')
        if info.st_uid != os.geteuid():
            raise ValueError('plugin_not_owned')
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ValueError('plugin_special_file_not_allowed')
        if recursive and stat.S_ISDIR(info.st_mode):
            paths.extend(sorted(path.iterdir()))
    return paths


def _writable_plugin_directories(root):
    # copytree preserves signed resource directory modes (often 0555). Only
    # authenticated runtime copies/staging belong here, never the source app.
    # File modes/bytes are left alone, including hard-linked regular files.
    paths = _owned_paths(root, recursive=True)
    for path in paths:
        if path.is_dir():
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(fd)
                if info.st_uid != os.geteuid():
                    raise ValueError('plugin_not_owned')
                mode = stat.S_IMODE(info.st_mode)
                if mode & 0o700 != 0o700:
                    os.fchmod(fd, mode | 0o700)
            finally:
                os.close(fd)


def _remove_plugin_tree(root):
    _writable_plugin_directories(root)
    shutil.rmtree(root)


def install_plugins(home, source, *, names=PLUGINS):
    """Install managed plugins, refusing to overwrite unrecorded user changes.

    Existing unmanaged copies are adopted only if identical. Replaced managed
    copies remain in the private backup directory. Return actual tree hashes;
    these are disk observations, not proof of Python imports.
    """
    home, source = Path(home), Path(source)
    if home.exists() or home.is_symlink():
        _owned_paths(home)
    plugins = home / 'plugins'
    if plugins.exists() or plugins.is_symlink():
        _owned_paths(plugins)
    plugins.mkdir(mode=0o700, parents=True, exist_ok=True)
    _owned_paths(home)
    manifest_path = home / 'mimi-context-plugin-hashes.json'
    if manifest_path.exists() or manifest_path.is_symlink():
        _owned_paths(manifest_path)
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if not isinstance(manifest, dict):
        raise ValueError('plugin_manifest_invalid')
    if any(name not in (*PLUGINS, 'mimi_skills') for name in names):
        raise ValueError('unknown_owned_plugin')
    if any(not (source / name).is_dir() for name in names):
        raise ValueError('plugin_source_missing')
    desired = {name: component_hash(source / name) for name in names}
    # Preflight the entire set before modifying any component.
    for name in names:
        target = plugins / name
        if target.is_symlink():
            raise ValueError('plugin_symlink_not_allowed')
        if target.exists():
            _owned_paths(target, recursive=True)
            actual = component_hash(target)
            if actual != desired[name] and actual != manifest.get(name):
                raise ValueError('plugin_local_changes:' + name)
    backup_root = home / 'mimi-context-plugin-backups'
    if backup_root.exists() or backup_root.is_symlink():
        _owned_paths(backup_root)
    backup_root.mkdir(mode=0o700, exist_ok=True)
    for name in names:
        target = plugins / name
        if target.exists() and component_hash(target) == desired[name]:
            # Heal identical legacy copies too, before a retained predecessor
            # needs to remove them during a same-home rollback.
            _writable_plugin_directories(target)
            continue
        stage = Path(tempfile.mkdtemp(prefix='.' + name + '-', dir=plugins))
        backup = None
        try:
            shutil.copytree(source / name, stage, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            if component_hash(stage) != desired[name]:
                raise ValueError('plugin_copy_mismatch')
            _writable_plugin_directories(stage)
            if target.exists():
                backup = backup_root / (name + '-' + component_hash(target))
                if backup.is_symlink():
                    raise ValueError('plugin_symlink_not_allowed')
                if backup.exists():
                    _owned_paths(backup, recursive=True)
                    if component_hash(backup) != component_hash(target):
                        raise ValueError('plugin_backup_conflict')
                    _remove_plugin_tree(target)
                else:
                    # macOS also needs directory write permission to rename a
                    # legacy 0555 tree across parents (its '..' changes).
                    _writable_plugin_directories(target)
                    os.rename(target, backup)
            try:
                os.rename(stage, target)
            except BaseException:
                if not target.exists() and backup is not None and backup.exists():
                    shutil.copytree(backup, target)
                    _writable_plugin_directories(target)
                raise
        finally:
            if stage.exists(): _remove_plugin_tree(stage)
    observed = {name: component_hash(plugins / name) for name in names}
    fd, temp = tempfile.mkstemp(prefix='.mimi-context-', dir=home)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump({**manifest, **observed}, out, sort_keys=True)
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


def _write_private(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.mimi-context-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data); out.flush(); os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def prepare_profiles(home, distribution, host_socket, grant, owner_user_id='owner', *, skill_views=None):
    """Prepare two owned native homes before importing native plugins.

    `grant` must be the exact actual Core owner-memory grant. Existing persona
    and binding bytes are never silently replaced; config backups are retained.
    The caller owns Core and must install the same grant in its host socket.
    """
    import copy
    import importlib.util
    import sys
    import yaml
    home = Path(home).resolve(strict=True)
    distribution = Path(distribution).resolve(strict=True)
    host_socket = Path(host_socket)
    if not host_socket.is_absolute() or grant != dict(owner_ref='owner', scope='shared', read=True, write=True):
        raise ValueError('actual_owner_memory_grant_required')
    if not owner_user_id or not isinstance(owner_user_id, str):
        raise ValueError('owner_user_id_required')
    public = distribution/'deploy/org_sync/templates'
    builder = distribution/'deploy/hermes/persona/build.py'
    # Build solely from the public exporter's neutral templates, never card.json.
    with tempfile.TemporaryDirectory(prefix='mimi-public-persona-') as tmp:
        tmp = Path(tmp); src = tmp/'src'; src.mkdir()
        for name in ('card.json', 'profiles.json', 'runtime.yaml'):
            shutil.copyfile(public/name, src/name)
        spec = importlib.util.spec_from_file_location('_mimi_public_persona_build', builder)
        module = importlib.util.module_from_spec(spec)
        plugin_path = str(distribution/'deploy/hermes/plugins')
        sys.path.insert(0, plugin_path)
        try:
            spec.loader.exec_module(module)
            module.build(src, ['default'], tmp/'out')
        finally:
            sys.path.remove(plugin_path)
        artifacts = {'SOUL.md': (tmp/'out/default/SOUL.md').read_bytes(),
                     'persona/bundle.json': (tmp/'out/default/bundle.json').read_bytes(),
                     'persona_manifest.json': (tmp/'out/default/persona_manifest.json').read_bytes()}
    homes = {'default': home, 'ai-daily': home/'profiles/ai-daily'}
    skill_views = {} if skill_views is None else dict(skill_views)
    if set(skill_views) - set(homes):
        raise ValueError('managed_skill_profiles_invalid')
    # A missing external directory is cached as absent by native discovery.
    # The host prepares the fixed P6 views before any native module is loaded.
    for view in skill_views.values():
        if not isinstance(view, Path) or not view.is_absolute() or view.is_symlink() or not view.is_dir():
            raise ValueError('managed_skill_view_not_prepared')
    homes['ai-daily'].mkdir(mode=0o700, parents=True, exist_ok=True)
    configs = {}
    for name, profile_home in homes.items():
        config_path = profile_home/'config.yaml'
        config = yaml.safe_load(config_path.read_text()) if config_path.exists() else None
        if config is None:
            if name == 'ai-daily':
                base = yaml.safe_load((home/'config.yaml').read_text()) if (home/'config.yaml').exists() else {}
                # Inherit provider and workspace, not unrelated MCP credentials or persona.
                config = {k: copy.deepcopy(base[k]) for k in ('model', 'terminal') if k in base}
            else: config = {}
        if not isinstance(config, dict): raise ValueError('native_config_object_required')
        configs[name] = config
        files = {
            'mimi_memory.json': dict(owner_ref='owner', owner_user_id=owner_user_id, profile=name,
                home=str(profile_home), read_scopes=['shared'], write_scopes=['shared']),
            'mimi_memory_transport.json': dict(socket_path=str(host_socket), selectors={
                'shared': dict(selector='owner-memory', read=True, write=True)})}
        for filename, data in files.items():
            path = profile_home/filename
            raw = (json.dumps(data, sort_keys=True)+'\n').encode()
            if path.is_symlink(): raise ValueError('context_authority_symlink')
            if path.exists() and json.loads(path.read_text()) != data:
                raise ValueError('context_authority_conflict:' + name + ':' + filename)
            if not path.exists(): _write_private(path, raw)
    # Authority exists before plugin selection is enabled.
    for name, profile_home in homes.items():
        config = configs[name]
        owned_plugins = (*PLUGINS, 'mimi_skills') if name in skill_views else PLUGINS
        hashes = install_plugins(profile_home, distribution/'deploy/hermes/plugins', names=owned_plugins)
        if name == 'default':
            for filename, data in artifacts.items():
                path = profile_home/filename
                if filename == 'SOUL.md' and path.exists() and not path.is_symlink() and path.read_bytes() != data:
                    from hermes_cli.default_soul import DEFAULT_SOUL_MD
                    if path.read_text() == DEFAULT_SOUL_MD:
                        backup = profile_home/'mimi-context-config-backups'/('soul-' + hashlib.sha256(path.read_bytes()).hexdigest())
                        if not backup.exists(): _write_private(backup, path.read_bytes())
                        _write_private(path, data)
                if path.is_symlink() or (path.exists() and path.read_bytes() != data):
                    raise ValueError('persona_local_changes:' + filename)
                if not path.exists(): _write_private(path, data)
            context = config.setdefault('context', {})
            if context.get('engine', 'mimi_tavern') != 'mimi_tavern':
                raise ValueError('custom_context_engine_conflict')
            context['engine'] = 'mimi_tavern'
        memory = config.setdefault('memory', {})
        if memory.get('provider', 'mimi_memory') != 'mimi_memory':
            raise ValueError('custom_memory_provider_conflict')
        memory['provider'] = 'mimi_memory'
        plugins = config.setdefault('plugins', {})
        enabled = plugins.setdefault('enabled', [])
        disabled = plugins.setdefault('disabled', [])
        if not isinstance(enabled, list) or not isinstance(disabled, list): raise ValueError('native_plugins_list_required')
        wanted = [p for p in PLUGINS if name == 'default' or p != 'mimi_tavern']
        managed = config.pop('mimi_skills', {})
        if not isinstance(managed, dict) or set(managed) - {'view'}:
            raise ValueError('managed_skill_config_conflict')
        skills = config.setdefault('skills', {})
        external = skills.get('external_dirs')
        # Pinned Hermes accepts either one directory string or a list. Keep
        # that existing search configuration when adding/removing our view.
        if isinstance(external, str): external = [external]
        external = [str(p).strip() for p in external if str(p).strip()] if isinstance(external, list) else []
        skills['external_dirs'] = external
        previous_view = managed.get('view')
        if previous_view is not None:
            external[:] = [path for path in external if path != previous_view]
        entries = plugins.setdefault('entries', {})
        if not isinstance(entries, dict):
            raise ValueError('native_plugin_entries_required')
        if name in skill_views:
            view = str(skill_views[name])
            if view not in external: external.append(view)
            config['mimi_skills'] = {'view': view}
            entry = entries.setdefault('mimi_skills', {})
            if not isinstance(entry, dict) or entry.get('allow_tool_override') is False:
                raise ValueError('managed_skill_override_conflict')
            entry['allow_tool_override'] = True
            wanted.append('mimi_skills')
        elif previous_view is not None:
            enabled[:] = [p for p in enabled if p != 'mimi_skills']
            entries.pop('mimi_skills', None)
        if set(wanted) & set(disabled): raise ValueError('required_plugin_disabled')
        for plugin in wanted:
            if plugin not in enabled: enabled.append(plugin)
        path = profile_home/'config.yaml'
        rendered = yaml.safe_dump(config, allow_unicode=True, sort_keys=False).encode()
        if path.exists() and path.read_bytes() != rendered:
            backup = profile_home/'mimi-context-config-backups'/hashlib.sha256(path.read_bytes()).hexdigest()
            if not backup.exists(): _write_private(backup, path.read_bytes())
        _write_private(path, rendered)
    return homes


def close_profile_handles(runner):
    """Call only after listener, lineage and scheduler have fully stopped."""
    from gateway.status import flush_runtime_status
    # Native runner wrappers may borrow handles owned by SessionStore. The
    # pinned shutdown sweep closes the store cache before the runner cache.
    store = getattr(runner, 'session_store', None)
    if store is not None:
        store.close_all_db_handles()
    runner.close_all_session_db_handles()
    if not flush_runtime_status(timeout=5):
        raise RuntimeError('native_runtime_status_flush_failed')
