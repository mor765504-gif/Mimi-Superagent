"""Offline P56-PREP checks; no execution, socket access or configuration writes.

Usage: python3 -B adapters/secretary_school/preflight.py PROFILE_DIR
       [--env-file PATH] [--protected-root PATH ...]

Inputs are config.yaml and a literal .env (no interpolation or shell grammar).
JSON config needs only the standard library; YAML needs installed PyYAML.
PASS means only the named static check passed. Layout checks do not import
packages, start MCP, authenticate Lark, inspect Core state or prove ACLs.
Runtime checks inspect the explicitly selected source/config/credential/unit
assembly; PASS remains static preparation evidence, not live acceptance.
Run as an operator who can read private files; no credentials are printed.
"""
import argparse
import ast
import grp
import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys

REQUIRED_ENV = (
    'FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_DOMAIN',
    'FEISHU_CONNECTION_MODE', 'FEISHU_ALLOWED_USERS', 'FEISHU_HOME_CHANNEL',
    'FEISHU_GROUP_POLICY', 'FEISHU_REACTIONS', 'FEISHU_ALLOW_BOTS', 'OPENROUTER_API_KEY',
    'SCHOOL_OWNER_ID', 'SCHOOL_CHAT_ID', 'HOME', 'HERMES_HOME',
    'ASSISTHUB_CORE_SOCKET', 'PYTHONDONTWRITEBYTECODE',
    'SCHOOL_PUBLISH_ROOT', 'SCHOOL_PUBLISHER_USER', 'HERMES_SOURCE_ROOT',
)
LEARNING_TOOLS = {'enroll_learning_book', 'study_book', 'get_learning_progress',
                  'query_learned_material', 'manage_learning'}
TOOLS = LEARNING_TOOLS | {'search_moodle', 'read_moodle',
                          'get_moodle_assignment_bundle', 'get_moodle_changes'}
# Research tools (2026-10-02): OpenRouter web search and the read-only scholarly-database MCP.
RESEARCH_TOOLSETS = ['mcp-secretary-school', 'web', 'mcp-scholar-raw', 'mcp-research-export', 'delegation']
# Optional, host-configured additions. Disabled entries preserve the old surface.
CAPABILITY_TOOLSETS = {'multimodal': 'mcp-multimodal', 'moodle-core': 'mcp-moodle-core'}
CAPABILITY_TOOLS = {
    'multimodal': ['inspect_media', 'parse_document', 'transcribe_audio', 'inspect_visual', 'analyze_video'],
    'moodle-core': ['search_moodle', 'read_moodle', 'get_moodle_assignment_bundle', 'get_moodle_changes', 'export_moodle_materials'],
}


def school_toolsets(servers, *, staged_multimodal=False):
    return RESEARCH_TOOLSETS + [toolset for name, toolset in CAPABILITY_TOOLSETS.items()
                               if (name in servers and _get(servers[name], 'enabled') is not False) or
                               (name == 'multimodal' and staged_multimodal)]


def school_mcp_allowlist(config):
    servers = _get(config, 'mcp_servers', default={})
    if not isinstance(servers, dict): return False
    disabled = {'moodle_gateway', 'grounding', 'search-evidence', 'official-sources', 'research-bundle'}
    optional = set(CAPABILITY_TOOLSETS)
    enabled = {k for k in servers if k not in disabled | optional or _get(servers[k], 'enabled') is not False}
    active = enabled & optional
    if enabled != {'secretary-school', 'scholar-raw', 'research-export'} | active: return False
    learning = _get(servers, 'secretary-school', default={})
    include = _get(learning, 'tools', 'include', default=[])
    # Support the learning-only profile and the full Moodle P0 broker profile;
    # partial additions, duplicates and unrelated tools remain forbidden.
    if (not isinstance(include, list) or not all(isinstance(name, str) for name in include) or
            len(include) != len(set(include)) or set(include) not in (LEARNING_TOOLS, TOOLS) or
            _get(learning, 'tools', 'exclude')): return False
    for name in active:
        entry = servers[name]
        if _get(entry,'tools') != {'include':CAPABILITY_TOOLS[name]}: return False
        if name == 'moodle-core':
            if (_get(entry,'args') != ['-B','-m','adapters.moodle_gateway.core_mcp'] or
                    _get(entry,'command') != '/opt/assisthub-school/venv/bin/python' or
                    _get(entry,'timeout') != 180 or
                    _get(entry,'env') != {'PYTHONPATH':'/opt/assisthub-lean/current/core:/opt/assisthub-lean/current',
                        'PYTHONDONTWRITEBYTECODE':'1','ASSISTHUB_CORE_SOCKET':'/run/assisthub-core/core.sock'}): return False
        else:
            if _get(entry,'args') != ['-m','adapters.multimodal.mcp_server']: return False
    expected = school_toolsets(servers)
    staged = school_toolsets(servers, staged_multimodal=True)
    actual = [_get(config,'platform_toolsets',surface) for surface in ('feishu','cli')]
    return actual == [expected, expected] or actual == [staged, staged]


RESEARCH_EXPORT_SERVER = '/opt/assisthub-lean/current/adapters/research_export/mcp_server.py'
SCHOLAR_RAW_SERVER = '/opt/assisthub-lean/current/adapters/scholar_raw/mcp_server.py'
RUNTIME_BLOCKERS = (
    'runtime.school_ingress_native', 'runtime.authenticated_turn_bridge',
    'runtime.p2_runner', 'runtime.p6_publisher_discovery',
    'runtime.persona_school_mapping', 'runtime.service_identity_and_socket_acl',
)
MCP_ENV = {'PYTHONPATH', 'ASSISTHUB_CORE_SOCKET', 'PYTHONDONTWRITEBYTECODE'}
BUILTIN_PDF_SKILL = (Path(__file__).resolve().parents[2] /
                     'deploy/hermes/secretary-school/skills/pdf-to-markdown')


def _present(value):
    if not isinstance(value, str) or not value.strip():
        return False
    value = value.strip()
    return (not any(x in value for x in ('$', '`', '\x00', '\n', '\r'))
            and not value.startswith(('__', '<'))
            and value.lower() not in {'todo', 'changeme', 'replace-me', 'placeholder'})


def _absolute(value):
    return _present(value) and Path(value).is_absolute() and '..' not in Path(value).parts


def _chain(path):
    """Reject redirectable ancestors, following LocalPublisher's sticky exception."""
    for node in (path, *path.parents):
        info = node.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            return False
        if info.st_mode & 0o022 and not (node != path and info.st_mode & stat.S_ISVTX):
            return False
    return True


def _read_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024 or not _chain(path.parent):
        raise ValueError('unreadable input')
    return path.read_text(encoding='utf-8')


def _env(text):
    values, valid = {}, True
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        # Literal assignment grammar only. In particular no export/source/exec.
        match = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)=(.*)', line)
        if not match:
            valid = False
            continue
        key, value = match.groups()
        value = value.strip()
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0]:
                valid = False
                continue
            value = value[1:-1]
        else:
            value = value.split(' #', 1)[0].rstrip()
            if any(c.isspace() for c in value):
                valid = False
        if key in values or any(c in value for c in ('$', '`', '\x00', ';')):
            valid = False
            values.pop(key, None)
            continue
        values[key] = value
    return values, valid


def _config(text):
    try:
        result = json.loads(text)
        return result if isinstance(result, dict) else {}, isinstance(result, dict), True
    except ValueError:
        pass
    try:
        import yaml
    except ImportError:
        return {}, False, False
    try:
        result = yaml.safe_load(text)
        return result if isinstance(result, dict) else {}, isinstance(result, dict), True
    except Exception:
        return {}, False, True


def _get(data, *keys, default=None):
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            return default
        data = data[key]
    return data


def _private_file(path, school_uid):
    info = path.lstat()
    return (school_uid is not None and stat.S_ISREG(info.st_mode) and info.st_uid == school_uid
            and stat.S_IMODE(info.st_mode) == 0o600 and _chain(path.parent))


def _groups(account):
    return {account.pw_gid} | {g.gr_gid for g in grp.getgrall() if account.pw_name in g.gr_mem}


def _plugin_mount(path):
    # Parse source, never import it. This proves a discovery entry point exists,
    # not that the entry point successfully registers or authenticates a turn.
    manifest = path / 'plugin.yaml'
    if not manifest.is_file():
        return False
    tree = ast.parse((path / '__init__.py').read_text(encoding='utf-8'))
    return any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and
               node.name == 'register' for node in tree.body)


def _skills_mount(profile):
    """Only the root-installed link to this release's one built-in skill.

    Enumerate direct entries with lstat; never rely on rglob skipping symlinks.
    Empty/missing skills retain the previous preparation-only behavior.
    """
    root = profile / 'skills'
    try:
        info = root.lstat()
    except FileNotFoundError:
        return True
    if not stat.S_ISDIR(info.st_mode) or not _chain(root):
        return False
    entries = list(root.iterdir())
    if not entries:
        return True
    if len(entries) != 1 or entries[0].name != 'pdf-to-markdown':
        return False
    mount = entries[0]
    info = mount.lstat()
    if not stat.S_ISLNK(info.st_mode) or info.st_uid != 0:
        return False
    target = Path(os.readlink(mount))
    return target == BUILTIN_PDF_SKILL and _chain(target) and (target / 'SKILL.md').is_file()


def _publisher_root(path, publisher, school_uid):
    if not _chain(path) or path.stat().st_uid != publisher.pw_uid:
        return False
    return all(node.lstat().st_uid != school_uid for node in (path, *path.parents))


def _protected(paths, school, groups, profile, publish_root):
    if not paths:
        return False
    other_root = False
    for raw in paths:
        if not _absolute(str(raw)):
            return False
        path = Path(raw)
        if not _chain(path) or path == profile or profile in path.parents:
            return False
        # A school-owned ancestor can be chmod'ed, or rename a protected tree.
        for node in (path, *path.parents):
            info = node.lstat()
            if info.st_uid == school.pw_uid:
                return False
            if info.st_mode & 0o002 or (info.st_gid in groups and info.st_mode & 0o020):
                if not (node != path and info.st_mode & stat.S_ISVTX):
                    return False
        if path == publish_root:
            # A publisher root may also be listed, but never replaces the list
            # of other profiles/Core data the operator must supply.
            continue
        other_root = True
    return other_root


def inspect_profile(profile, *, env_file=None, protected_roots=(), lark_env_file=None):
    """Return ordered (fixed check name, bool) pairs; never return input values."""
    result = []

    def check(name, predicate):
        try:
            passed = bool(predicate())
        except Exception:
            passed = False
        result.append((name, passed))
        return passed

    # Keep each failure local. Exceptions and supplied paths are never rendered.
    try:
        profile = Path(profile).absolute()
        env_path = Path(env_file).absolute() if env_file is not None else profile / '.env'
    except Exception:
        return [('input.profile', False)] + [(k, False) for k in RUNTIME_BLOCKERS]
    try:
        uid = profile.lstat().st_uid
        school = pwd.getpwuid(uid)
        groups = _groups(school)
    except Exception:
        uid, school, groups = None, None, set()
    check('permissions.profile', lambda: _chain(profile) and
          stat.S_IMODE(profile.lstat().st_mode) == 0o700 and uid != 0 and school is not None)
    check('permissions.env', lambda: _private_file(env_path, uid))
    check('permissions.config', lambda: _private_file(profile / 'config.yaml', uid))
    check('layout.role', lambda: (profile / 'ROLE.md').is_file() and
          not (profile / 'ROLE.md').is_symlink())
    try:
        env, env_valid = _env(_read_file(env_path))
        env_read = True
    except Exception:
        env, env_valid, env_read = {}, False, False
    check('env.file', lambda: env_read)
    check('env.syntax', lambda: env_valid)
    if lark_env_file is not None:
        def merge_lark():
            path=Path(lark_env_file).absolute()
            info=path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0,os.geteuid()) or
                    stat.S_IMODE(info.st_mode)!=0o600 or not _chain(path.parent)):
                return False
            values,valid=_env(_read_file(path))
            if not valid or set(values)!={'FEISHU_APP_ID','FEISHU_APP_SECRET'}:return False
            env.update(values)
            return all(_present(v) for v in values.values())
        check('env.lark_service_file',merge_lark)
    for key in REQUIRED_ENV:
        check('env.' + key, lambda key=key: _present(env.get(key)))
    try:
        config, parsed, yaml_available = _config(_read_file(profile / 'config.yaml'))
    except Exception:
        config, parsed, yaml_available = {}, False, True
    check('dependency.yaml', lambda: yaml_available)
    check('config.parse', lambda: parsed)
    check('binding.core_declaration', lambda: _present(env.get('SCHOOL_OWNER_ID')) and
          _present(env.get('SCHOOL_CHAT_ID')))
    check('binding.gateway_owner_chat', lambda:
          env.get('SCHOOL_OWNER_ID', '').startswith('ou_') and
          env.get('SCHOOL_CHAT_ID', '').startswith('oc_') and
          env.get('FEISHU_ALLOWED_USERS') == env.get('SCHOOL_OWNER_ID') and
          env.get('FEISHU_HOME_CHANNEL') == env.get('SCHOOL_CHAT_ID'))
    check('gateway.lark_transport', lambda: env.get('FEISHU_DOMAIN') == 'lark' and
          env.get('FEISHU_CONNECTION_MODE') == 'websocket')
    extra = _get(config, 'platforms', 'feishu', 'extra', default={})
    check('gateway.private_chat_only', lambda: env.get('FEISHU_GROUP_POLICY') == 'disabled' and
          env.get('FEISHU_REACTIONS') == 'false' and
          env.get('FEISHU_ALLOW_BOTS') == 'none' and
          _get(extra, 'default_group_policy') == 'disabled' and
          _get(config, 'platforms', 'feishu', 'allow_all_users', default=False) is False and
          not _get(extra, 'group_rules') and
          env.get('FEISHU_ALLOW_ALL_USERS', 'false').lower() in ('false', '0', ''))
    check('gateway.disabled_until_wired', lambda: _get(config, 'platforms', 'feishu', 'enabled') is False)

    def slash_safe():
        for prefix in ('', 'group_'):
            admins = _get(extra, prefix + 'allow_admin_from')
            commands = _get(extra, prefix + 'user_allowed_commands')
            if admins != ['__SCHOOL_DENY_ALL_REAL_ADMINS__']:
                return False
            if not isinstance(commands, list) or set(commands) != {'help', 'whoami', 'new', 'stop'}:
                return False
        return True

    check('gateway.slash_policy', slash_safe)
    check('config.no_background_writers', lambda:
          _get(config, 'onboarding', 'profile_build') == 'off' and
          _get(config, 'auxiliary', 'background_review', 'enabled') is False and
          _get(config, 'curator', 'enabled') is False and
          _get(config, 'memory', 'provider') == '' and
          _get(config, 'memory', 'memory_enabled') is False and
          _get(config, 'memory', 'user_profile_enabled') is False)
    check('config.chat_model', lambda: _get(config, 'model', 'provider') == 'openrouter' and
          _get(config, 'model', 'default') == 'deepseek/deepseek-v4-flash')
    # Deep research only: the cheap window model delegates to Opus with research tools.
    check('config.research_delegate', lambda: _get(config, 'delegation', 'provider') == 'anthropic' and
          _get(config, 'delegation', 'model') == 'claude-opus-5-5' and
          _get(config, 'delegation', 'child_toolsets') == ['web', 'mcp-scholar-raw'] and
          _get(config, 'delegation', 'inherit_mcp_toolsets') is False and
          _get(config, 'delegation', 'max_spawn_depth') == 1)
    check('config.web_backend', lambda: _get(config, 'web', 'search_backend') == 'openrouter_web' and
          _get(config, 'web', 'extract_backend') == 'exa')
    check('config.persona_engine', lambda: _get(config, 'context', 'engine') == 'mimi_tavern')
    for plugin in ('mimi_tavern', 'school_ingress', 'mimi_capabilities'):
        check('plugins.' + plugin + '_enabled', lambda plugin=plugin:
              plugin in _get(config, 'plugins', 'enabled', default=[]) and
              plugin not in _get(config, 'plugins', 'disabled', default=[]))
        # Do not import plugin code or run PluginManager (it can write reports).
        check('plugins.' + plugin + '_mount', lambda plugin=plugin:
              _plugin_mount(profile / 'plugins' / plugin))
    check('plugins.openrouter_web_mount', lambda: _plugin_mount(profile / 'plugins' / 'openrouter_web'))
    check('plugins.allowlist', lambda: set(_get(config, 'plugins', 'enabled', default=[])) ==
          {'mimi_tavern', 'school_ingress', 'openrouter_web', 'mimi_capabilities'})
    check('skills.mount_policy', lambda: _get(config, 'skills', 'external_dirs') == [] and
          not _get(config, 'skills', 'create_dir') and
          _skills_mount(profile))
    check('isolation.home', lambda: _absolute(env.get('HOME')) and
          _absolute(env.get('HERMES_HOME')) and Path(env['HERMES_HOME']) == profile and
          Path(env['HOME']) in profile.parents and _chain(Path(env['HOME'])) and
          Path(env['HOME']).stat().st_uid == uid and
          stat.S_IMODE(Path(env['HOME']).stat().st_mode) == 0o700)
    try:
        publisher = pwd.getpwnam(env.get('SCHOOL_PUBLISHER_USER', ''))
    except Exception:
        publisher = None
    check('isolation.publisher', lambda: school is not None and uid != 0 and
          publisher is not None and publisher.pw_uid != uid and publisher.pw_gid not in groups)
    check('permissions.publish_root', lambda: _absolute(env.get('SCHOOL_PUBLISH_ROOT')) and
          _publisher_root(Path(env['SCHOOL_PUBLISH_ROOT']), publisher, uid))
    check('isolation.protected_roots', lambda: _protected(
        protected_roots, school, groups, profile, Path(env.get('SCHOOL_PUBLISH_ROOT', ''))))
    check('hermes.source_layout', lambda: _absolute(env.get('HERMES_SOURCE_ROOT')) and all(
        (Path(env['HERMES_SOURCE_ROOT']) / name).is_file() for name in (
            'gateway/config.py', 'gateway/slash_access.py', 'hermes_cli/plugins.py', 'tools/mcp_tool.py')))
    servers = _get(config, 'mcp_servers', default={})
    mcp = _get(servers, 'secretary-school', default={})
    command = _get(mcp, 'command')
    check('mcp.launch', lambda: _absolute(command) and Path(command).is_file() and
          os.access(command, os.X_OK) and
          _get(mcp, 'args') in (['-m', 'adapters.secretary_school.mcp_server'], ['-m', 'adapters.secretary_school.mcp_runtime']) and
          type(_get(mcp, 'timeout')) is int and 0 < _get(mcp, 'timeout') <= 300)
    check('mcp.tool_allowlist', lambda: school_mcp_allowlist(config))
    scholar = _get(servers, 'scholar-raw', default={})
    check('mcp.scholar_raw_launch', lambda: _get(scholar, 'command') == '/usr/bin/python3' and
          _get(scholar, 'args') == [SCHOLAR_RAW_SERVER] and not _get(scholar, 'tools', 'include'))
    # About 20 tools in total: keep them all eager so MCP tools such as research_export are visible.
    check('config.tool_search_off', lambda: _get(config, 'tools', 'tool_search', 'enabled') == 'off')
    export = _get(servers, 'research-export', default={})
    check('mcp.research_export_launch', lambda: _get(export, 'command') == '/usr/bin/python3' and
          _get(export, 'args') == [RESEARCH_EXPORT_SERVER] and
          _get(export, 'env', 'RESEARCH_EXPORT_HOME') == str(profile))
    mcp_env = _get(mcp, 'env', default={})
    allowed_mcp_env = (MCP_ENV if _get(mcp, 'args') == ['-m', 'adapters.secretary_school.mcp_server'] else
                       {'PYTHONPATH','PYTHONDONTWRITEBYTECODE','SCHOOL_OWNER_ID','SCHOOL_CHAT_ID','SCHOOL_BROKER_SOCKET','SCHOOL_TURN_KEY_FILE'})
    check('mcp.environment', lambda: isinstance(mcp_env, dict) and set(mcp_env) == allowed_mcp_env and
          mcp_env.get('PYTHONDONTWRITEBYTECODE') == env.get('PYTHONDONTWRITEBYTECODE') == '1' and
          _absolute(env.get('ASSISTHUB_CORE_SOCKET')) and
          ('ASSISTHUB_CORE_SOCKET' not in mcp_env or mcp_env.get('ASSISTHUB_CORE_SOCKET') == env.get('ASSISTHUB_CORE_SOCKET')) and
          _present(mcp_env.get('PYTHONPATH')) and
          not any(k in env for k in ('ASSISTHUB_CORE_HOST_SOCKET', 'SCHOOL_REQUEST_KEY',
                                    'HERMES_SESSION_PROFILE', 'HERMES_SESSION_MESSAGE_ID')))
    try:
        paths = [Path(p) for p in mcp_env.get('PYTHONPATH', '').split(os.pathsep)
                 if _absolute(p)]
        path_valid = bool(paths) and len(paths) == len(mcp_env['PYTHONPATH'].split(os.pathsep))
    except Exception:
        paths, path_valid = [], False
    check('mcp.module_paths', lambda: path_valid and
          any((p / 'adapters/secretary_school/mcp_server.py').is_file() for p in paths) and
          any((p / 'assisthub_core/core_protocol.py').is_file() for p in paths))
    # Metadata/layout only, for the configured interpreter, without starting it.
    dependency_paths = list(paths)
    dependency_scan_ok = True
    try:
        if _absolute(command):
            dependency_paths += list((Path(command).parent.parent / 'lib').glob('python*/site-packages'))
            if Path(command).exists() and os.path.samefile(command, sys.executable):
                dependency_paths += [Path(p) for p in sys.path if p and Path(p).is_absolute()]
    except Exception:
        dependency_scan_ok = False
    check('dependency.pypdf_layout', lambda: dependency_scan_ok and
          any((p / 'pypdf/__init__.py').is_file() for p in dependency_paths))
    result.extend(runtime_checks(profile, env, config).items())
    return result


def _owned_by(path, uid):
    return Path(path).stat().st_uid == uid


def runtime_checks(profile, env, config):
    """Pure static, per-dependency fail-closed checks. No imports/execution/network.

    Runtime config is the exact Core wrapper input, not a ready flag. Operator
    needs permission to read both copies of the credential to compare them.
    ACL effectiveness and peer uid remain deployment tests, never inferred here.
    """
    result={name:False for name in RUNTIME_BLOCKERS}
    try:
        raw=env['SCHOOL_RUNTIME_CONFIG']; runtime_path=Path(raw)
        if not _absolute(raw) or runtime_path.is_symlink() or runtime_path.stat().st_mode & 0o077:
            return result
        runtime=json.loads(_read_file(runtime_path))
        publisher=pwd.getpwnam(env['SCHOOL_PUBLISHER_USER'])
        school_account=pwd.getpwnam(runtime['school_user'])
        core_owned=_owned_by(runtime_path,publisher.pw_uid)
        root=Path(runtime['source_root'])
        if not _absolute(str(root)):return result
        root=root.resolve()
        if not _chain(root):return result
        mcp=_get(config,'mcp_servers','secretary-school',default={})
        mcp_env=mcp.get('env',{})
        common=(core_owned and runtime['owner']==env.get('SCHOOL_OWNER_ID') and runtime['chat']==env.get('SCHOOL_CHAT_ID') and
                mcp_env.get('SCHOOL_OWNER_ID')==runtime['owner'] and mcp_env.get('SCHOOL_CHAT_ID')==runtime['chat'] and
                mcp.get('args')==['-m','adapters.secretary_school.mcp_runtime'] and
                root in [Path(p).resolve() for p in mcp_env.get('PYTHONPATH','').split(os.pathsep)] and
                (root/'core') in [Path(p).resolve() for p in mcp_env.get('PYTHONPATH','').split(os.pathsep)] and
                mcp_env.get('PYTHONDONTWRITEBYTECODE')=='1' and
                'ASSISTHUB_CORE_SOCKET' not in mcp_env and 'ASSISTHUB_CORE_HOST_SOCKET' not in mcp_env)
        def source(relative, names):
            tree=ast.parse(_read_file(root/relative))
            return set(names)<={n.name for n in tree.body if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))}
        def private(path):
            p=Path(path)
            return _absolute(str(p)) and not p.is_symlink() and p.is_file() and not p.stat().st_mode & 0o077 and _chain(p.parent)
        def assign(name, predicate):
            try: result[name]=bool(predicate())
            except Exception: result[name]=False
        plugin=Path(profile)/'plugins/school_ingress'
        assign('runtime.school_ingress_native',lambda:common and 'school_ingress' in _get(config,'plugins','enabled',default=[]) and
               _plugin_mount(plugin) and (plugin/'__init__.py').resolve()==(root/'deploy/hermes/plugins/school_ingress/__init__.py').resolve() and
               source('deploy/hermes/plugins/school_ingress/__init__.py',('register','session_identity','pre_gateway_dispatch','pre_tool_call')))
        assign('runtime.authenticated_turn_bridge',lambda:common and
               runtime['broker_socket']==env.get('SCHOOL_BROKER_SOCKET')==mcp_env.get('SCHOOL_BROKER_SOCKET') and
               _absolute(runtime['broker_socket']) and runtime['broker_socket'] not in (runtime['core']['socket'],runtime['core']['host_socket']) and
               private(env['SCHOOL_TURN_KEY_FILE']) and private(runtime['core_turn_key_file']) and
               _owned_by(env['SCHOOL_TURN_KEY_FILE'],school_account.pw_uid) and
               _owned_by(runtime['core_turn_key_file'],publisher.pw_uid) and
               stat.S_IMODE(Path(env['SCHOOL_TURN_KEY_FILE']).stat().st_mode)==0o600 and
               stat.S_IMODE(Path(runtime['core_turn_key_file']).stat().st_mode)==0o600 and
               env['SCHOOL_TURN_KEY_FILE']==mcp_env.get('SCHOOL_TURN_KEY_FILE') and
               len(Path(env['SCHOOL_TURN_KEY_FILE']).read_bytes())==32 and
               Path(env['SCHOOL_TURN_KEY_FILE']).read_bytes()==Path(runtime['core_turn_key_file']).read_bytes() and
               source('adapters/secretary_school/turn_auth.py',('TurnVerifier','TurnSigner')) and
               source('adapters/secretary_school/runtime.py',('SchoolBroker','AuthenticatedBridge')) and
               source('adapters/secretary_school/broker.py',('BrokerServer','BrokerClient')) and
               source('adapters/secretary_school/mcp_runtime.py',('main',)))
        def p2():
            if not common or not private(runtime['provider_env_file']) or not _owned_by(runtime['provider_env_file'],publisher.pw_uid):return False
            provider,valid=_env(_read_file(Path(runtime['provider_env_file'])))
            spool=Path(runtime['usage_spool'])
            return (valid and _present(provider.get('LUNA_MODEL')) and _present(provider.get('OPENROUTER_API_KEY')) and
                    provider.get('LUNA_PROVIDER','openrouter')=='openrouter' and _owned_by(spool,publisher.pw_uid) and _chain(spool) and not spool.stat().st_mode & 0o077 and
                    source('adapters/intelligence/ports.py',('make_port',)) and
                    source('adapters/secretary_school/core_runtime.py',('build_runtime','main')))
        assign('runtime.p2_runner',p2)
        def p6():
            release=runtime['release'];cmd=release['scenario_command']
            if not common or not isinstance(cmd,list) or len(cmd)!=1 or not _absolute(cmd[0]):return False
            probe=Path(cmd[0])
            if not probe.is_file() or probe.is_symlink() or probe.stat().st_mode & 0o022 or not os.access(probe,os.X_OK):return False
            if not release['targets'] or not _chain(Path(release['root'])):return False
            if not Path(release['hermes_python']).is_file() or not os.access(release['hermes_python'],os.X_OK):return False
            if not (Path(release['hermes_source'])/'tools/skills_tool.py').is_file():return False
            for profile_id, home in release['targets'].items():
                target,parsed,_=_config(_read_file(Path(home)/'config.yaml'))
                if not parsed or _get(target,'skills','external_dirs')!=[str(Path(release['root'])/profile_id/'view')]:return False
            return (source('core/assisthub_core/skills_release/runtime.py',('release_factory','LearningRecords','BoundConfirmations','TrustedScenarioCommand')) and
                    source('adapters/secretary_school/discovery.py',('HermesDiscovery',)))
        assign('runtime.p6_publisher_discovery',p6)
        def persona():
            profiles=json.loads(_read_file(root/'deploy/hermes/persona/profiles.json'))
            overlay=profiles['profiles']['school']
            return (common and Path(env['HERMES_HOME'])==Path(profile) and Path(profile).name=='school' and
                    Path(profile).parent.name=='profiles' and Path(profile).parent.parent.name=='.hermes' and
                    overlay['character_id']=='mimi' and overlay['mode_id']=='school' and
                    overlay['role_source']=='deploy/hermes/secretary-school/ROLE.md' and
                    'school' in _read_file(root/'deploy/hermes/persona/build.py'))
        assign('runtime.persona_school_mapping',persona)
        def units():
            gateway=_read_file(Path(runtime['school_unit']));core=_read_file(Path(runtime['core_unit']))
            acl=_read_file(root/'deploy/systemd/assisthub-school-acl.sh')
            def same_source(text):
                values=re.findall(r'^Environment=PYTHONPATH=(.*)$',text,re.M)
                return len(values)==1 and set(Path(p).resolve() for p in values[0].split(os.pathsep))=={root,root/'core'}
            return (same_source(gateway) and same_source(core) and common and publisher.pw_name=='assisthub-core' and
                    school_account.pw_uid not in (0,publisher.pw_uid) and _owned_by(profile,school_account.pw_uid) and runtime['school_user']=='assisthub-school' and
                    'User=assisthub-school' in gateway and 'NoNewPrivileges=true' in gateway and 'UMask=0077' in gateway and
                    'HERMES_HOME='+str(profile) in gateway and '--profile school gateway run' in gateway and
                    'SCHOOL_BROKER_SOCKET='+runtime['broker_socket'] in gateway and
                    'EnvironmentFile=/etc/assisthub-core/school-lark.env' in gateway and
                    'InaccessiblePaths=' in gateway and '-/etc/assisthub-core' in gateway and '-/run/assisthub-core' in gateway and
                    'SupplementaryGroups=assisthub-core' not in gateway and
                    'User=assisthub-core' in core and 'adapters.secretary_school.core_runtime --config '+str(runtime_path) in core and
                    'ExecStartPost=' in core and 'assisthub-school-acl.sh' in core and
                    'u:$3:rw-' in acl and 'school-broker.sock' in acl)
        assign('runtime.service_identity_and_socket_acl',units)
    except Exception:
        pass
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes user input, including a sensitive pathname.
        raise ValueError('invalid arguments')


def main(argv=None):
    parser = _Parser(description='Static checks of explicit school runtime assembly; no live acceptance.')
    parser.add_argument('profile', metavar='PROFILE_DIR')
    parser.add_argument('--env-file', metavar='PATH')
    parser.add_argument('--lark-env-file',metavar='PATH',help='Operator-only static check of systemd Lark EnvironmentFile.')
    parser.add_argument('--protected-root', metavar='PATH', action='append', default=[])
    try:
        args = parser.parse_args(argv)
    except ValueError:
        print('MISSING input.arguments')
        return 1
    try:
        checks = inspect_profile(args.profile, env_file=args.env_file, protected_roots=args.protected_root,lark_env_file=args.lark_env_file)
    except Exception:
        print('MISSING preflight.internal_check')
        return 1
    for name, passed in checks:
        print(('PASS ' if passed else 'MISSING ') + name)
    return 0 if all(passed for _, passed in checks) else 1


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    raise SystemExit(main())
