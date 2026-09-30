"""Offline P56-PREP checks; no execution, socket access or configuration writes.

Usage: python3 -B adapters/secretary_school/preflight.py PROFILE_DIR
       [--env-file PATH] [--protected-root PATH ...]

Inputs are config.yaml and a literal .env (no interpolation or shell grammar).
JSON config needs only the standard library; YAML needs installed PyYAML.
PASS means only the named static check passed. Layout checks do not import
packages, start MCP, authenticate Lark, inspect Core state or prove ACLs.
This baseline always exits 1: the six runtime blockers cannot be waived by
configuration. SCHOOL_PUBLISH_* are checklist declarations, not runtime wiring.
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
TOOLS = {'enroll_learning_book', 'study_book', 'get_learning_progress',
         'query_learned_material', 'manage_learning'}
RUNTIME_BLOCKERS = (
    'runtime.school_ingress_native', 'runtime.authenticated_turn_bridge',
    'runtime.p2_runner', 'runtime.p6_publisher_discovery',
    'runtime.persona_school_mapping', 'runtime.service_identity_and_socket_acl',
)
MCP_ENV = {'PYTHONPATH', 'ASSISTHUB_CORE_SOCKET', 'PYTHONDONTWRITEBYTECODE'}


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


def inspect_profile(profile, *, env_file=None, protected_roots=()):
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
    check('config.persona_engine', lambda: _get(config, 'context', 'engine') == 'mimi_tavern')
    for plugin in ('mimi_tavern', 'school_ingress'):
        check('plugins.' + plugin + '_enabled', lambda plugin=plugin:
              plugin in _get(config, 'plugins', 'enabled', default=[]) and
              plugin not in _get(config, 'plugins', 'disabled', default=[]))
        # Do not import plugin code or run PluginManager (it can write reports).
        check('plugins.' + plugin + '_mount', lambda plugin=plugin:
              _plugin_mount(profile / 'plugins' / plugin))
    check('plugins.allowlist', lambda: set(_get(config, 'plugins', 'enabled', default=[])) ==
          {'mimi_tavern', 'school_ingress'})
    check('skills.mount_policy', lambda: _get(config, 'skills', 'external_dirs') == [] and
          not _get(config, 'skills', 'create_dir') and
          not any((profile / 'skills').rglob('SKILL.md')))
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
          _get(mcp, 'args') == ['-m', 'adapters.secretary_school.mcp_server'] and
          type(_get(mcp, 'timeout')) is int and 0 < _get(mcp, 'timeout') <= 300)
    check('mcp.tool_allowlist', lambda: isinstance(servers, dict) and set(servers) == {'secretary-school'} and
          set(_get(mcp, 'tools', 'include', default=[])) == TOOLS and
          not _get(mcp, 'tools', 'exclude') and
          _get(config, 'platform_toolsets', 'feishu') == ['mcp-secretary-school'] and
          _get(config, 'platform_toolsets', 'cli') == ['mcp-secretary-school'])
    mcp_env = _get(mcp, 'env', default={})
    check('mcp.environment', lambda: isinstance(mcp_env, dict) and set(mcp_env) == MCP_ENV and
          mcp_env.get('PYTHONDONTWRITEBYTECODE') == env.get('PYTHONDONTWRITEBYTECODE') == '1' and
          _absolute(env.get('ASSISTHUB_CORE_SOCKET')) and
          mcp_env.get('ASSISTHUB_CORE_SOCKET') == env.get('ASSISTHUB_CORE_SOCKET') and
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
    for name in RUNTIME_BLOCKERS:
        result.append((name, False))
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes user input, including a sensitive pathname.
        raise ValueError('invalid arguments')


def main(argv=None):
    parser = _Parser(description='Static checks only; baseline runtime wiring remains MISSING.')
    parser.add_argument('profile', metavar='PROFILE_DIR')
    parser.add_argument('--env-file', metavar='PATH')
    parser.add_argument('--protected-root', metavar='PATH', action='append', default=[])
    try:
        args = parser.parse_args(argv)
    except ValueError:
        print('MISSING input.arguments')
        return 1
    try:
        checks = inspect_profile(args.profile, env_file=args.env_file, protected_roots=args.protected_root)
    except Exception:
        print('MISSING preflight.internal_check')
        return 1
    for name, passed in checks:
        print(('PASS ' if passed else 'MISSING ') + name)
    return 0 if all(passed for _, passed in checks) else 1


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    raise SystemExit(main())
