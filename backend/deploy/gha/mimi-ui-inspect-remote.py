#!/usr/bin/env python3
"""Bounded read-only S0 inventory. No product imports, business mutations or model calls.

All path candidates come from repository deployment sources. Missing candidates
are evidence gaps, never capability absence. Only public /health is requested.
SQLite mode=ro + query_only is logically read-only metadata access; SQLite may
use locks and WAL/SHM sidecars. Zero filesystem writes are not guaranteed.
"""
import ast
import json
import os
from pathlib import Path
import pwd
import re
import signal
import socket
import sqlite3
import stat
import subprocess
import urllib.error
import urllib.request

LIMIT = 65536
HERMES_CANDIDATES = ('/opt/hermes-agent', '/home/hermes/.hermes/hermes-agent')
HERMES_MODULES = ('gateway/platforms/api_server.py', 'gateway/run.py', 'agent/turn_context.py')
PROFILES = ('default', 'maint', 'ai-daily', 'link-intake')
TOOLS = ('mcp-mimi-desk', 'mcp-ai-daily', 'mcp-share-intake', 'mcp-assisthub-core', 'web', 'delegate_task', 'mimi_orchestration')
PLUGINS = ('mimi_memory', 'mimi_desk_ingress', 'mimi_orchestration', 'mimi_search_strategy')
MARKERS = {
    'message_identity': ('gateway/platforms/api_server.py', '# ui26-chat-identity-v1'),
    'approvals': ('gateway/platforms/api_server.py', '# ui26-session-approval-v1'),
    'memory_prompt': ('agent/turn_context.py', '# assisthub-mimi-memory-prompt-v1'),
    'connections_bridge_startup': ('gateway/run_startup.py', '# ui26-connections-native-bridge-v1'),
    'connections_bridge_shutdown': ('gateway/run_shutdown.py', '# ui26-connections-native-bridge-v1'),
    'routine_hook': ('cron/scheduler_tick.py', 'observe_tick'),
    'api_request_profile_argument': ('gateway/platforms/api_server.py', 'request_profile'),
    'gateway_canonical_session_profile': ('gateway/run.py', 'assisthub-canonical-session-profile-v1'),
    'api_direct_agent_entry': ('gateway/platforms/api_server.py', 'async def _run_agent('),
    'orchestration_turn_binding': ('gateway/run_turn_runner.py', 'with gateway_turn(self._runner, ctx, agent):'),
    'orchestration_startup': ('gateway/run_startup.py', '# mimi-orchestration-gateway-v1'),
    'orchestration_shutdown': ('gateway/run_shutdown.py', '# mimi-orchestration-gateway-v1'),
    'native_search': ('tools/web_tools.py', 'web_search'),
    'native_orchestration': ('tools/delegate_tool.py', '_mimi_managed'),
}
TRI = ('PRESENT', 'NOT_FOUND_IN_CANDIDATE', 'UNKNOWN')
DIAG = ('OK', 'UNKNOWN', 'UNAVAILABLE', 'PERMISSION_DENIED', 'UNSUPPORTED_CONFIG', 'INVALID', 'TIMEOUT')
NUM = ('NUMBER', 0, 2**63 - 1)
BOOL = ('BOOL',)

def schema():
    unit = dict(active=('active', 'inactive', 'failed', 'activating', 'deactivating', 'reloading', 'maintenance', 'UNKNOWN'),
                substate=('running', 'dead', 'exited', 'failed', 'start', 'start-pre', 'start-post', 'stop', 'stop-sigterm', 'auto-restart', 'UNKNOWN'),
                pid=NUM, uid=NUM, release_label_revision=('REVISION',), revision_evidence=('RELEASE_LABEL_ONLY_NOT_GIT_TREE',), diagnostic=DIAG)
    http = dict(status=('HTTP_STATUS',), diagnostic=DIAG)
    return dict(schema=('MIMI_UI_S0_V2',),
        production_api_intake=('UNVERIFIED_NO_WRITE_PROBE',),
        production_search_hook=('UNVERIFIED_NO_MODEL_REQUEST',),
        source_evidence_mode=('CANDIDATE_SOURCE_MARKERS_ONLY',),
        config_evidence_mode=('FILE_ONLY_NO_RUNTIME_CLAIM',),
        global_health=dict(http),
        health_source_version=('PINNED_REFERENCE_INSTALLED_VERSION_UNVERIFIED',),
        units={name: dict(unit) for name in ('core', 'hermes')},
        disk={name: dict(free_bytes=NUM, free_inodes=NUM, diagnostic=DIAG) for name in ('core', 'hermes')},
        core=dict(code_schema=NUM, db_schema=NUM, code_diagnostic=DIAG, db_diagnostic=DIAG,
                  db_mode=('PROCESS_ENV_RO_QUERY_ONLY', 'UNKNOWN'), socket_connect=BOOL, socket_diagnostic=DIAG),
        native_source_locator=('PROCESS_BOUND_CANDIDATE', 'KNOWN_INSTALLATION_CANDIDATE', 'UNKNOWN'),
        markers={name: TRI for name in MARKERS},
        profiles={name: dict(config_diagnostic=DIAG, api_enabled=BOOL,
                   runtime_route_auth=('UNVERIFIED_SOURCE_ONLY',),
                   profile_env_file_present=BOOL, source_env_file_present=BOOL,
                   core_key_file_present=BOOL, core_key_file_readable_core_uid=BOOL,
                   credential_evidence=('PATH_METADATA_ONLY_NO_KEY_READ',),
                   api_server_toolsets={t: BOOL for t in TOOLS}, plugins={p: BOOL for p in PLUGINS},
                   plugin_files={p: BOOL for p in PLUGINS},
                   search_policy_source=TRI) for name in PROFILES})



def validate(value, spec=None):
    """Exact recursive schema: no arbitrary strings/keys or bool-as-int coercion."""
    spec = schema() if spec is None else spec
    if isinstance(spec, dict):
        if type(value) is not dict or value.keys() != spec.keys():
            raise ValueError('SCHEMA_INVALID')
        for key in spec:
            validate(value[key], spec[key])
    elif spec == NUM:
        if value is not None and (type(value) is not int or not 0 <= value <= spec[2]):
            raise ValueError('SCHEMA_INVALID')
    elif spec == ('HTTP_STATUS',):
        if value is not None and (type(value) is not int or not 100 <= value <= 599):
            raise ValueError('SCHEMA_INVALID')
    elif spec == BOOL:
        if value is not None and type(value) is not bool:
            raise ValueError('SCHEMA_INVALID')
    elif spec == ('REVISION',):
        if value != 'UNKNOWN' and (type(value) is not str or not re.fullmatch('[0-9a-f]{7,40}', value)):
            raise ValueError('SCHEMA_INVALID')
    elif type(value) is not str or value not in spec:
        raise ValueError('SCHEMA_INVALID')


def blank(spec=None):
    spec = schema() if spec is None else spec
    if isinstance(spec, dict):
        return {k: blank(v) for k, v in spec.items()}
    if spec in (NUM, BOOL, ('HTTP_STATUS',)):
        return None
    return 'UNKNOWN' if 'UNKNOWN' in spec or spec == ('REVISION',) else spec[0]


def diagnostic(exc):
    if isinstance(exc, PermissionError):
        return 'PERMISSION_DENIED'
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
        return 'TIMEOUT'
    return 'UNAVAILABLE'


def read(path, limit=262144):
    with open(path, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('OVERSIZE')
    return data.decode('utf-8')


def under(path, parents):
    path = Path(path).resolve()
    if not any(path == parent or parent in path.parents for parent in (Path(p).resolve() for p in parents)):
        raise ValueError('PATH_REJECTED')
    return path


def unit(name):
    result = blank(schema()['units']['core'])
    internal = {}
    try:
        p = subprocess.run(['systemctl', 'show', name, '--no-pager', '-p',
            'ActiveState,SubState,MainPID,User,WorkingDirectory'], env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=4, check=False)
        if p.returncode or len(p.stdout) > LIMIT:
            raise ValueError('UNIT_UNAVAILABLE')
        values = dict(line.split('=', 1) for line in p.stdout.decode().splitlines() if '=' in line)
        for dest, src in (('active', 'ActiveState'), ('substate', 'SubState')):
            value = values.get(src)
            if value in schema()['units']['core'][dest]:
                result[dest] = value
        pid = int(values.get('MainPID', '0'))
        if 0 < pid < 2**31:
            result['pid'] = pid
            result['uid'] = Path('/proc', str(pid)).stat().st_uid
            internal['pid'] = pid
            try:
                internal['cwd'] = Path('/proc', str(pid), 'cwd').resolve(strict=True)
            except OSError:
                pass
        internal['working_directory'] = values.get('WorkingDirectory', '')
        result['diagnostic'] = 'OK'
    except Exception as exc:
        result['diagnostic'] = diagnostic(exc)
    return result, internal


def source_root(info, parents):
    for candidate in (info.get('cwd'), info.get('working_directory')):
        if candidate:
            try:
                return under(candidate, parents)
            except (ValueError, OSError):
                pass
    raise ValueError('SOURCE_UNKNOWN')


def hermes_source(info, candidates=None):
    """Two fixed installations only; cwd association is a hint, not code identity.

    Resolve/dedupe aliases, validate required module files inside each tree, and
    prefer a candidate containing process cwd/WorkingDirectory. No host scans,
    argv/environment/key reads, imports or assertion that fallback code is live.
    """
    candidates = HERMES_CANDIDATES if candidates is None else candidates
    valid = []
    seen = set()
    for location in candidates:
        try:
            root = Path(location).resolve(strict=True)
            if root in seen:
                continue
            seen.add(root)
            if not all(stat.S_ISREG(under(root / module, [root]).stat().st_mode)
                       for module in HERMES_MODULES):
                continue
            valid.append(root)
        except (OSError, ValueError, RuntimeError):
            continue
    for value in (info.get('cwd'), info.get('working_directory')):
        if not value:
            continue
        try:
            hint = Path(value).resolve(strict=True)
            for root in valid:
                if hint == root or root in hint.parents:
                    return root, 'PROCESS_BOUND_CANDIDATE'
        except (OSError, ValueError, RuntimeError):
            pass
    return (valid[0], 'KNOWN_INSTALLATION_CANDIDATE') if valid else (None, 'UNKNOWN')


def source_marker(root, relative, marker):
    try:
        return 'PRESENT' if marker in read(under(root / relative, [root]), 2**21) else 'NOT_FOUND_IN_CANDIDATE'
    except Exception:
        return 'UNKNOWN'


def code_schema(root):
    tree = ast.parse(read(under(root / 'core/assisthub_core/contracts.py', [root])))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'SCHEMA_VERSION' for t in node.targets):
            if isinstance(node.value, ast.Constant) and type(node.value.value) is int and 0 <= node.value.value < 100000:
                return node.value.value
    raise ValueError('SCHEMA_UNKNOWN')


def db_schema(path):
    # Logical read-only only: SQLite may use locks/SHM sidecars. No immutable=1:
    # retain live WAL visibility. mode=ro refuses database creation; no Store.
    db = sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True, timeout=1)
    try:
        db.execute('PRAGMA query_only=ON')
        db.set_progress_handler(lambda: 1, 10000)
        row = db.execute("SELECT value FROM schema_meta WHERE key='schema_version' LIMIT 1").fetchone()
        if row and re.fullmatch('[0-9]{1,5}', str(row[0])):
            return int(row[0])
        raise ValueError('SCHEMA_UNKNOWN')
    finally:
        db.close()


def process_locations(pid):
    data = read(Path('/proc', str(pid), 'environ'), 131072)
    allowed = ('ASSISTHUB_DB_PATH', 'ASSISTHUB_CORE_SOCKET')
    return dict(item.split('=', 1) for item in data.split('\x00') if item.split('=', 1)[0] in allowed and '=' in item)


def socket_check(path):
    if not stat.S_ISSOCK(path.stat().st_mode):
        raise ValueError('NOT_SOCKET')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(1)
        conn.connect(str(path))  # no request bytes, no product protocol import
    return True


def yaml_projection(text):
    """Only selected mappings and flat scalar lists, including indentless YAML.

    Null keys stay None (UNKNOWN), explicit [] is an empty list. Container kinds
    cannot mix. Anchors/tags/multiline/complex list values are unsupported, not
    guessed or executed. Unrelated top-level blocks are ignored.
    """
    tokens = []
    selected = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if line.strip() in ('---', '...'):
            raise ValueError('UNSUPPORTED_CONFIG')
        if not line[:1].isspace() and not line.startswith('- '):
            if not re.match(r'^[A-Za-z0-9_-]+:', line):
                raise ValueError('UNSUPPORTED_CONFIG')
            selected = bool(re.match(r'^(platforms|platform_toolsets|plugins):', line))
        if not selected:
            continue
        if '\t' in line or any(c in line for c in '&*!|>'):
            raise ValueError('UNSUPPORTED_CONFIG')
        indent = len(line) - len(line.lstrip())
        if indent > 64 or len(tokens) >= 4096:
            raise ValueError('UNSUPPORTED_CONFIG')
        tokens.append((indent, line.strip().split(' #', 1)[0]))

    def scalar(value):
        if not value or any(c in value for c in '{}[],:'):
            raise ValueError('UNSUPPORTED_CONFIG')
        if value[:1] in ('"', "'"):
            if value[-1:] != value[:1] or '\\' in value or value[0] in value[1:-1]:
                raise ValueError('UNSUPPORTED_CONFIG')
            return value[1:-1]
        if '"' in value or "'" in value or value.startswith('- '):
            raise ValueError('UNSUPPORTED_CONFIG')
        return None if value in ('null', '~') else value

    def list_scalar(value):
        parsed = scalar(value)
        if (not isinstance(parsed, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*', parsed)
                or (value[:1] not in ('\"', "'") and parsed.lower() in ('true', 'false', 'yes', 'no', 'on', 'off', 'null'))):
            raise ValueError('UNSUPPORTED_CONFIG')
        return parsed

    def atom(value):
        if value.startswith('[') and value.endswith(']'):
            if not value[1:-1].strip():
                return []
            values = [list_scalar(x.strip()) for x in value[1:-1].split(',')]
            if any(x is None for x in values):
                raise ValueError('UNSUPPORTED_CONFIG')
            return values
        if value.startswith('{') and value.endswith('}'):
            result = {}
            if not value[1:-1].strip():
                return result
            for entry in value[1:-1].split(','):
                match = re.fullmatch(r'\s*([A-Za-z0-9_-]+):\s+(.+?)\s*', entry)
                if not match or match[1] in result:
                    raise ValueError('UNSUPPORTED_CONFIG')
                result[match[1]] = scalar(match[2])
            return result
        return scalar(value)

    def sequence(index, level):
        result = []
        while index < len(tokens) and tokens[index][0] == level and tokens[index][1].startswith('- '):
            value = list_scalar(tokens[index][1][2:].strip())
            if value is None:
                raise ValueError('UNSUPPORTED_CONFIG')
            result.append(value)
            index += 1
        if index < len(tokens) and tokens[index][0] > level:
            raise ValueError('UNSUPPORTED_CONFIG')
        return result, index

    def mapping(index, level, depth=0):
        if depth > 12:
            raise ValueError('UNSUPPORTED_CONFIG')
        result = {}
        while index < len(tokens) and tokens[index][0] >= level:
            indent, token = tokens[index]
            match = re.fullmatch(r'([A-Za-z0-9_-]+):(?:\s+(.*))?', token)
            if indent != level or not match or match[1] in result:
                raise ValueError('UNSUPPORTED_CONFIG')
            key, value = match.groups()
            index += 1
            if value is not None:
                result[key] = atom(value)
            elif index < len(tokens) and (tokens[index][0] > level or
                    (tokens[index][0] == level and tokens[index][1].startswith('- '))):
                child_level, child_token = tokens[index]
                if child_token.startswith('- '):
                    result[key], index = sequence(index, child_level)
                else:
                    result[key], index = mapping(index, child_level, depth+1)
            else:
                result[key] = None
        return result, index

    tree, consumed = mapping(0, 0)
    if consumed != len(tokens) or any(value is not None and not isinstance(value, dict) for value in tree.values()):
        raise ValueError('UNSUPPORTED_CONFIG')
    result = {}
    def flatten(node, path=()):
        for key, value in node.items():
            result[path + (key,)] = value
            if isinstance(value, dict):
                flatten(value, path + (key,))
    flatten(tree)
    return result


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http_check(port, opener=None):
    result = dict(status=None, diagnostic='UNKNOWN')
    try:
        # Fixed literal IPv4 loopback; no config host/URL, proxies or redirects.
        request = urllib.request.Request('http://127.0.0.1:%d/health' % port, method='GET')
        opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            response = opener.open(request, timeout=2)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            result['status'] = response.code
            # Zero body bytes read; status only, no platform/version string echoed.
        result['diagnostic'] = 'OK'
    except Exception as exc:
        result['diagnostic'] = diagnostic(exc)
    return result


def uid_readable(path, uid):
    """Actual kernel access check in a dropped-identity fork, including ACLs.

    Only fixed existing key paths. Child opens/closes; never reads or emits bytes.
    Does not change filesystem permissions, ownership or parent identity.
    """
    if uid is None:
        return None
    pid = os.fork()
    if pid == 0:
        try:
            account = pwd.getpwuid(uid)
            if os.geteuid() == 0:
                os.initgroups(account.pw_name, account.pw_gid)
                os.setgid(account.pw_gid)
                os.setuid(uid)
            elif os.geteuid() != uid:
                os._exit(2)
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            os.close(fd)
            os._exit(0)
        except PermissionError:
            os._exit(1)
        except Exception:
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    code = os.waitstatus_to_exitcode(status)
    return {0: True, 1: False}.get(code)


def file_present(path, parents):
    try:
        return stat.S_ISREG(under(path, parents).stat().st_mode)
    except FileNotFoundError:
        return False
    except Exception:
        return None


def inspect():
    report = blank()
    internals = {}
    roots = {}
    parents = {'core': ('/opt/assisthub-lean',), 'hermes': ('/home/hermes/.hermes/hermes-agent',)}
    for name, service in (('core', 'assisthub-core.service'), ('hermes', 'hermes-gateway-7944f2ae.service')):
        report['units'][name], internals[name] = unit(service)
        try:
            if name == 'hermes':
                root, report['native_source_locator'] = hermes_source(internals[name])
                if root is None:
                    raise ValueError('SOURCE_UNKNOWN')
            else:
                root = source_root(internals[name], parents[name])
            roots[name] = root
            label = re.fullmatch(r'([0-9a-f]{7,40})(?:-[A-Za-z0-9_-]{1,80})?', root.name)
            if label:
                report['units'][name]['release_label_revision'] = label[1]
        except Exception:
            pass
        try:
            disk = os.statvfs(parents[name][0])
            report['disk'][name] = dict(free_bytes=disk.f_bavail * disk.f_frsize,
                free_inodes=disk.f_favail, diagnostic='OK')
        except Exception as exc:
            report['disk'][name]['diagnostic'] = diagnostic(exc)
    core = report['core']
    try:
        core['code_schema'] = code_schema(roots['core'])
        core['code_diagnostic'] = 'OK'
    except Exception as exc:
        core['code_diagnostic'] = diagnostic(exc)
    try:
        locations = process_locations(internals['core']['pid'])
    except Exception:
        locations = {}
    try:
        path = under(locations['ASSISTHUB_DB_PATH'], ['/var/lib/assisthub-core'])
        core['db_schema'] = db_schema(path)
        core.update(db_diagnostic='OK', db_mode='PROCESS_ENV_RO_QUERY_ONLY')
    except Exception as exc:
        core['db_diagnostic'] = diagnostic(exc)
    try:
        path = under(locations['ASSISTHUB_CORE_SOCKET'], ['/run/assisthub-core'])
        core['socket_connect'] = socket_check(path)
        core['socket_diagnostic'] = 'OK'
    except Exception as exc:
        core['socket_diagnostic'] = diagnostic(exc)
    if 'hermes' in roots:
        for marker, (path, token) in MARKERS.items():
            report['markers'][marker] = source_marker(roots['hermes'], path, token)
    home = Path('/home/hermes/.hermes')
    default_config = None
    for profile in PROFILES:
        facts = report['profiles'][profile]
        base = home if profile == 'default' else home / 'profiles' / profile
        config = None
        for plugin in PLUGINS:
            try:
                candidate = under(base / 'plugins' / plugin / 'plugin.yaml', [home])
                facts['plugin_files'][plugin] = stat.S_ISREG(candidate.stat().st_mode)
            except FileNotFoundError:
                facts['plugin_files'][plugin] = False
            except Exception:
                pass
        facts['search_policy_source'] = source_marker(base,
            'plugins/mimi_search_strategy/__init__.py', 'pre_llm_call')
        try:
            config = yaml_projection(read(under(base / 'config.yaml', [home]), 131072))
            if profile == 'default':
                default_config = config
            facts['config_diagnostic'] = 'OK'
            enabled = config.get(('platforms', 'api_server', 'enabled'))
            facts['api_enabled'] = {'true': True, 'false': False}.get(enabled)
            api_tools = config.get(('platform_toolsets', 'api_server'))
            if isinstance(api_tools, list):
                facts['api_server_toolsets'] = {tool: tool in api_tools for tool in TOOLS}
            plugins = config.get(('plugins', 'enabled'))
            if isinstance(plugins, list):
                facts['plugins'] = {p: p in plugins for p in PLUGINS}
        except ValueError:
            facts['config_diagnostic'] = 'UNSUPPORTED_CONFIG'
        except Exception as exc:
            facts['config_diagnostic'] = diagnostic(exc)
        # Metadata only; no .env/key contents read for public liveness. Path
        # rejection, symlink escape and permission failures remain UNKNOWN.
        facts['profile_env_file_present'] = file_present(base / '.env', [home])
        if profile == 'default':
            facts['source_env_file_present'] = file_present(home / 'hermes-agent/.env', [home])
        core_key_path = (Path('/etc/assisthub-core/mimi-desk.env') if profile == 'default'
                         else Path('/etc/assisthub-core/mimi-desk') / (profile + '.key'))
        facts['core_key_file_present'] = file_present(core_key_path, ['/etc/assisthub-core'])
        if facts['core_key_file_present'] is True:
            try:
                path = under(core_key_path, ['/etc/assisthub-core'])
                facts['core_key_file_readable_core_uid'] = uid_readable(path, report['units']['core']['uid'])
            except Exception:
                pass
    # One global public endpoint. No profile route, auth or hook inference.
    if default_config is not None:
        port = default_config.get(('platforms', 'api_server', 'port'),
            default_config.get(('platforms', 'api_server', 'extra', 'port')))
        host = default_config.get(('platforms', 'api_server', 'host'),
            default_config.get(('platforms', 'api_server', 'extra', 'host')))
        if host == '127.0.0.1' and type(port) is str and port.isdigit() and 1024 <= int(port) <= 65535:
            report['global_health'] = http_check(int(port))
    validate(report)
    return report


def main():
    # Global bound covers slow local files/systemctl/SQLite/HTTP and fork checks.
    signal.signal(signal.SIGALRM, lambda *_: os._exit(124))
    signal.alarm(70)
    try:
        print(json.dumps(inspect(), sort_keys=True, separators=(',', ':')))
    except Exception:
        # No arbitrary exception text, partial data, traceback or raw stderr.
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
