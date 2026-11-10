"""Collect the VPS's operational state as a tree of text files.

``collect_state`` returns slow-changing configuration and deployment facts
(committed as soon as they change). ``collect_live`` returns health and
metrics (committed on a cadence or when health changes). Neither reads a
secret file's values into the output: secret files contribute only names, and
the guard in ``publish`` refuses a snapshot that contains any secret value.

Runs as root on the VPS with the system Python. Standard library only.
"""
import ast
import glob
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import redact

MCP_ENV_DIR = '/etc/assisthub-mcp'
MCP_ENV_GLOB = MCP_ENV_DIR + '/*.env'
SCHOOL_RUNTIME = '/etc/assisthub-school/runtime.json'
SECRET_DIRS = ['/etc/runcaihub/secrets', '/etc/assisthub-core', MCP_ENV_DIR, '/root/.ssh', '/home/hermes/.ssh']
SECRET_FILES = ['/root/.runcaihub-cred.json', '/home/hermes/.hermes/.env', '/home/hermes/.hermes/auth.json',
                '/home/hermes/.hermes/google_token.json', '/home/hermes/.hermes/google_client_secret.json',
                SCHOOL_RUNTIME]
P34_CODE = '/opt/assisthub-lean/p34-code'
CORE_CODE_ROOT = '/opt/assisthub-lean/current/core'
# The gateway runs from this tree; the patch scripts live in deploy/hermes/patch_hermes_*.py.
HERMES_AGENT_ROOT = '/opt/hermes-agent'
HERMES_PATCH_MARKERS = (
    ('assisthub-delegation-allowlist-v1',
     ('tools/delegate_tool_config.py', 'tools/delegate_tool_toolsets.py', 'tools/delegate_tool.py')),
    ('assisthub-delegation-lazy-scope-v2', ('tools/delegate_tool_toolsets.py',)),
    ('assisthub-native-stop-v3', ('gateway/run_inbound.py',)),
    ('assisthub-canonical-session-profile-v1', ('gateway/run.py',)),
    ('assisthub-core-readonly-acl-v1', ('hermes_constants.py',)),
)
SUBS_DIR = '/srv/runcaihub-subscriptions'
CRED = '/root/.runcaihub-cred.json'
CORE_DB_PATH = '/var/lib/assisthub-core/core.db'
CORE_CONTRACTS_PATH = '/opt/assisthub-lean/current/core/assisthub_core/contracts.py'
QUICK_CHECK_STATE_PATH = Path(os.environ.get('SRE_STATE_HOME', '/var/lib/sre-state')) / 'quick_check.json'
QUICK_CHECK_INTERVAL = 60 * 60


def run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           shell=isinstance(cmd, str))
        return r.stdout if r.returncode == 0 else (r.stdout + ('\n(exit %d) %s' % (r.returncode, r.stderr.strip()[:300])))
    except (OSError, subprocess.SubprocessError) as exc:
        return '(unavailable: %s)\n' % type(exc).__name__


def read(path):
    try:
        return Path(path).read_text(errors='replace')
    except OSError:
        return None


def sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    except OSError:
        return 'missing'


def secret_paths():
    paths = list(SECRET_FILES)
    for d in SECRET_DIRS:
        for root, _, files in os.walk(d):
            paths += [os.path.join(root, f) for f in files]
    paths += glob.glob('/home/hermes/.hermes/profiles/*/.env') + glob.glob('/home/hermes/.hermes/profiles/*/auth.json')
    return sorted(set(paths))


def load_guard():
    guard = redact.SecretGuard()
    for path in secret_paths():
        text = read(path)
        if text is None:
            continue
        data = redact.load_json_text(text)
        if data is not None:
            guard.add_json(data, secret=path.endswith(('cred.json', 'auth.json', 'token.json', 'secret.json')))
        elif '=' in text and '\n' in text.strip() or re.match(r'^[A-Z_][A-Z0-9_]*=', text):
            guard.add_env_text(text)
        else:
            guard.add_raw(text)
    # Subscription tags are URL keys.
    for f in glob.glob(SUBS_DIR + '/*'):
        guard.add_raw(os.path.basename(f).split('.', 1)[0])
    cfg = redact.load_json_text(read('/etc/sing-box/config.json') or '')
    if cfg:
        guard.add_json(cfg)  # only secret-keyed and high-entropy leaves
    return guard


def tag_names():
    cred = redact.load_json_text(read(CRED) or '') or {}
    return {u.get('sub_tag'): u.get('name') for u in cred.get('users', [])}


def _ephemeral():
    try:
        low, high = (int(x) for x in Path('/proc/sys/net/ipv4/ip_local_port_range').read_text().split())
        return low, high
    except (OSError, ValueError):
        return 32768, 60999


def _norm_ss(text):
    """Listening sockets, without ephemeral UDP (outgoing proxy sessions churn every minute)."""
    low, high = _ephemeral()
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        port = parts[4].rsplit(':', 1)[-1]
        if parts[0] == 'udp' and port.isdigit() and low <= int(port) <= high:
            continue
        proc = re.sub(r',pid=\d+,fd=\d+', '', parts[6]) if len(parts) > 6 else ''
        rows.append('%-4s %-28s %s' % (parts[0], parts[4], proc))
    return '\n'.join(sorted(set(rows))) + '\n'


def collect_state(salt):
    s = {}
    s['host/os.txt'] = (run('. /etc/os-release; echo "$PRETTY_NAME"') + run(['uname', '-r']) + run(['hostname', '-f'])
                        + run('timedatectl show -p Timezone -p NTP --value'))
    s['host/network.txt'] = run(['ip', '-br', 'addr']) + '\n' + run(['ip', 'route']) + '\n' + run(['ip', '-6', 'route'])
    s['host/listening.txt'] = _norm_ss(run(['ss', '-H', '-lntup']))
    s['host/firewall-ufw.txt'] = run(['ufw', 'status', 'verbose'])
    s['host/firewall-nft.txt'] = re.sub(r'counter packets \d+ bytes \d+', 'counter', run(['nft', 'list', 'ruleset']))
    s['host/sysctl-net.txt'] = run('sysctl net.ipv4.tcp_congestion_control net.core.default_qdisc net.ipv4.ip_forward '
                                   'net.ipv6.conf.all.forwarding net.core.rmem_max net.core.wmem_max 2>/dev/null')
    s['host/sshd.txt'] = run("sshd -T 2>/dev/null | grep -E '^(port|permitrootlogin|passwordauthentication|pubkeyauthentication|listenaddress|maxauthtries) '")
    s['host/users.txt'] = run("awk -F: '$7 !~ /(nologin|false)$/ {print $1, $3, $6, $7}' /etc/passwd")
    s['host/authorized-keys.txt'] = run('for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do '
                                        '[ -f "$f" ] && echo "== $f" && ssh-keygen -lf "$f"; done')
    s['host/cron.txt'] = run('for u in $(cut -d: -f1 /etc/passwd); do c=$(crontab -l -u $u 2>/dev/null | grep -v "^#"); '
                             '[ -n "$c" ] && echo "== $u" && echo "$c"; done; ls /etc/cron.d')
    s['host/packages.txt'] = run(['dpkg-query', '-W', '-f', '${Package}=${Version}\n'])
    bins = []
    for name, cmd in (('sing-box', ['sing-box', 'version']), ('caddy', ['caddy', 'version']),
                      ('python3', ['python3', '--version']), ('docker', ['docker', '--version']),
                      ('git', ['git', '--version'])):
        bins.append('%s: %s' % (name, (run(cmd).strip().splitlines() or ['?'])[0]))
    s['host/binaries.txt'] = '\n'.join(bins) + '\n'
    # systemd: enablement and unit files (runtime state lives in live/).
    s['services/unit-files.txt'] = run(['systemctl', 'list-unit-files', '--no-legend', '--type=service,timer,path,socket'])
    for path in sorted(glob.glob('/etc/systemd/system/*')):
        p = Path(path)
        if p.is_symlink() or not p.exists():
            continue
        files = [p] if p.is_file() else sorted(q for q in p.glob('*.conf') if q.is_file())
        for f in files:
            if f.suffix in ('.service', '.timer', '.path', '.socket', '.conf') or '.bak' in f.name:
                rel = f.relative_to('/etc/systemd/system')
                s['services/units/%s' % rel] = redact.redact_lines(read(f) or '', salt)
    s['services/docker-images.txt'] = run("docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}}'")
    # Deployments: every current -> release pointer, installed modules by hash.
    rel = []
    for cur in sorted(glob.glob('/opt/*/current') + glob.glob('/opt/*/*/current')):
        rel.append('%s -> %s' % (cur, os.readlink(cur) if os.path.islink(cur) else '(not a link)'))
    rel.append(link_target(P34_CODE))
    s['deploy/releases.txt'] = '\n'.join(rel) + '\n'
    s['deploy/hermes-patches.txt'] = hermes_patch_markers(HERMES_AGENT_ROOT)
    declared, declared_why = declared_core_tools(read(os.path.join(CORE_CODE_ROOT, 'assisthub_core/tools/__init__.py')))
    offline, offline_why = core_tools_list(CORE_CODE_ROOT)
    # Timed live receipts belong under live/: putting timestamps under state/
    # would create permanent configuration drift and suppress alert quiet timers.
    s['deploy/core-tools.txt'] = ('# Core MCP surfaces of %s; fixture differences are offline only.\n'
                                  '# Timed live_core receipts: live/core-tools.json.\n' % CORE_CODE_ROOT
                                  + tool_surface_report(declared, declared_why, offline, offline_why,
                                                        include_receipts=False))
    s['deploy/runcaihub-modules.txt'] = ''.join('%s %s\n' % (sha(f), os.path.basename(f))
                                              for f in sorted(glob.glob('/usr/local/lib/runcaihub/*.py')))
    s['deploy/hermes.txt'] = (run("sudo -u hermes bash -lc 'hermes --version' 2>/dev/null | head -1")
                              + 'profiles: ' + ' '.join(sorted(os.path.basename(p) for p in glob.glob('/home/hermes/.hermes/profiles/*'))) + '\n')
    for conf in ['/home/hermes/.hermes/config.yaml'] + sorted(glob.glob('/home/hermes/.hermes/profiles/*/config.yaml')):
        name = 'default' if '/profiles/' not in conf else conf.split('/profiles/')[1].split('/')[0]
        s['apps/hermes/%s/config.yaml' % name] = redact.redact_lines(read(conf) or '', salt)
        home = os.path.dirname(conf)
        s['apps/hermes/%s/files.txt' % name] = ''.join(
            '%s %s\n' % (sha(os.path.join(home, f)), f) for f in ('SOUL.md', 'config.yaml') if os.path.exists(os.path.join(home, f)))
        soul = read(os.path.join(home, 'SOUL.md'))
        if soul is not None:  # persona text, so GitHub shows what each window actually runs
            s['apps/hermes/%s/SOUL.md' % name] = soul
        # Installed persona version (mimi_tavern); per-session persona_state is under chats/.
        manifest = read(os.path.join(home, 'persona_manifest.json'))
        if manifest is not None:
            s['apps/hermes/%s/persona_manifest.json' % name] = manifest
        env = read(os.path.join(home, '.env'))
        if env is not None:
            s['apps/hermes/%s/env-names.txt' % name] = redact.env_names(env)
    # Secret files: names only, so additions and removals are visible.
    s['secrets/inventory.txt'] = ''.join('%s\n' % p for p in secret_paths())
    for env in sorted(glob.glob('/etc/runcaihub/secrets/*.env') + glob.glob('/etc/assisthub-core/*.env')):
        s['secrets/env-names/%s.txt' % env.strip('/').replace('/', '_')] = redact.env_names(read(env) or '')
    s.update(env_name_files(MCP_ENV_GLOB))
    s['apps/school/runtime-keys.txt'] = key_structure(read(SCHOOL_RUNTIME))
    # Network services.
    cfg = redact.load_json_text(read('/etc/sing-box/config.json') or '')
    s['vpn/sing-box.json'] = json.dumps(redact.redact_json(cfg, salt), indent=2, sort_keys=True) + '\n' if cfg else '(missing)\n'
    s['vpn/subscriptions.txt'] = subscriptions_meta()
    s['web/Caddyfile'] = redact.redact_lines(read('/etc/caddy/Caddyfile') or '(missing)\n', salt)
    return s


def env_name_files(pattern):
    """Variable names (never values) of each env file matching pattern, one state file per env
    file so an unmanaged file is visible; no match or an unreadable file is said explicitly."""
    files = {}
    for env in sorted(glob.glob(pattern)):
        text = read(env)
        files['secrets/env-names/%s.txt' % env.strip('/').replace('/', '_')] = (
            '(unknown: unreadable)\n' if text is None else redact.env_names(text))
    if not files:
        key = os.path.dirname(pattern).strip('/').replace('/', '_')
        files['secrets/env-names/%s.txt' % key] = '(missing: no file matches %s)\n' % pattern
    return files


def key_structure(text):
    """Key paths of a JSON document, one per line; values, including leaf types, are not shown."""
    if text is None:
        return '(missing)\n'
    data = redact.load_json_text(text)
    if data is None:
        return '(unknown: not valid JSON)\n'
    paths = set()

    def walk(node, prefix):
        if isinstance(node, dict):
            for key, value in node.items():
                path = '%s.%s' % (prefix, key) if prefix else str(key)
                paths.add(path)
                walk(value, path)
        elif isinstance(node, list):
            if prefix:
                paths.add(prefix + '[]')
            for item in node:
                walk(item, prefix + '[]')
    walk(data, '')
    return ''.join(p + '\n' for p in sorted(paths))


def link_target(path):
    if os.path.islink(path):
        return '%s -> %s' % (path, os.readlink(path))
    return '%s (%s)' % (path, 'not a link' if os.path.exists(path) else 'missing')


def hermes_patch_markers(root, markers=HERMES_PATCH_MARKERS):
    """Whether each AssistHub patch marker is in the deployed Hermes file. Marker text only:
    marker_only never means the patch works; a missing or unreadable file is unknown."""
    rows = ['# marker_only = marker text found; it does not prove the patch behaves (anchors not checked).',
            '# absent = file read, marker not found. unknown = file missing or unreadable.',
            '# root: %s' % root]
    for marker, rels in markers:
        for rel in rels:
            text = read(os.path.join(root, rel))
            status = 'unknown' if text is None else 'marker_only' if marker in text else 'absent'
            rows.append('%s %s %s' % (marker, rel, status))
    return '\n'.join(rows) + '\n'


def declared_core_tools(init_text):
    """ALLOWED_TOOLS literal from the deployed tools/__init__.py, without importing Core."""
    if init_text is None:
        return None, 'tools/__init__.py unreadable'
    try:
        tree = ast.parse(init_text)
    except SyntaxError:
        return None, 'tools/__init__.py does not parse'
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and getattr(node.targets[0], 'id', None) == 'ALLOWED_TOOLS'):
            value = node.value
            if isinstance(value, ast.Call) and getattr(value.func, 'id', None) == 'frozenset' and len(value.args) == 1:
                value = value.args[0]
            try:
                names = ast.literal_eval(value)
            except ValueError:
                return None, 'ALLOWED_TOOLS is not a literal'
            return set(names), None
    return None, 'no ALLOWED_TOOLS in deployed code'


def core_tools_list(core_root, python='/usr/bin/python3'):
    """Offline_fixture names only (legacy tuple return retained for callers).

    An empty fixture stands in for Core. Optional Moodle tools are gated out;
    their absence says nothing about live Core or a native Hermes session.
    """
    with tempfile.TemporaryDirectory() as tmp:
        fixtures = os.path.join(tmp, 'fixtures.json')
        Path(fixtures).write_text('{}')
        env = {'PATH': '/usr/bin:/bin', 'PYTHONPATH': os.path.abspath(core_root), 'PYTHONDONTWRITEBYTECODE': '1',
               'ASSISTHUB_MCP_FIXTURES': fixtures}
        try:
            r = subprocess.run([python, '-m', 'assisthub_core.tools.mcp_server'], input=json.dumps(
                {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n', capture_output=True, text=True,
                env=env, cwd=tmp, timeout=20)
        except (OSError, subprocess.SubprocessError) as exc:
            return None, 'tools/list failed: %s' % type(exc).__name__
    try:
        tools = json.loads(r.stdout.splitlines()[0])['result']['tools']
        return [t['name'] for t in tools], None
    except (IndexError, KeyError, TypeError, ValueError):
        return None, 'tools/list failed (exit %d)' % r.returncode


# Executed under the requested UID with a clean environment. Only current
# read-only discovery is called; tools/list remains the deployed MCP implementation.
_LIVE_CORE_PROBE = r"""
import json, os, re, socket
from assisthub_core.tools import mcp_server as mcp
from assisthub_core.core_protocol import CoreUnavailable, CoreError

class RecordingClient:
    def __init__(self, client):
        self.client = client
        self.discoveries = []
        self.failure = None
    def tool_discovery(self):
        try:
            names = self.client.tool_discovery()
            if (not isinstance(names, list) or
                    any(not isinstance(n, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]+', n) for n in names)):
                raise ValueError('discovery_unobservable')
            self.discoveries.append(set(names))
            return names
        except Exception as exc:
            self.failure = exc
            raise

try:
    dispatcher = mcp.build_dispatcher()
    if not isinstance(dispatcher, mcp.CoreDispatcher):
        raise ValueError('fixture_dispatcher')
    client = RecordingClient(dispatcher.client)
    dispatcher.client = client
    client.tool_discovery()
    response = mcp.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}, dispatcher)
    # MCP suppresses discovery errors into an empty list. Preserve unknown here.
    if client.failure is not None:
        raise client.failure
    if len(client.discoveries) != 2 or client.discoveries[0] != client.discoveries[1]:
        raise ValueError('discovery_unobservable_or_changed')
    names = [t['name'] for t in response['result']['tools']]
    print(json.dumps({'tools': names,
                      'moodle_tools_granted': bool(set(names) & set(mcp.MOODLE_TOOLS)), 'uid': os.getuid()}))
except Exception as exc:
    cause = exc.__cause__ if isinstance(exc, CoreUnavailable) else exc
    reason = ('permission_denied' if isinstance(cause, PermissionError) else
              'timeout' if isinstance(cause, socket.timeout) else
              'socket_unavailable' if isinstance(exc, CoreUnavailable) else
              'core_error' if isinstance(exc, CoreError) else
              'discovery_unobservable_or_changed')
    print(json.dumps({'reason': reason, 'uid': os.getuid()}))
"""


def probe_receipt(surface, tools=None, reason=None, method=None, **metadata):
    """Public metadata only; unknown lists use None, never an inferred empty list."""
    return dict(surface=surface, status='ok' if tools is not None else 'unknown',
                tools=sorted(set(tools)) if tools is not None else None,
                reason=reason, method=method,
                observed_at=datetime.now(timezone.utc).isoformat(), **metadata)


def live_core_probe(core_root, socket_path=None, python='/usr/bin/python3', *, user=None, timeout=20, binding_ref=None):
    """Read-only current discovery + MCP list, never an implicit root/fixture probe.

    The caller must bind the gateway's actual socket/interpreter and user. user=None
    uses the current UID for same-UID invocations and isolated protocol tests.
    binding_ref is an existing trusted host reference, never created by the probe.
    Without one, discovery remains subject to Core's deny-by-default policy.
    Nonempty discovery proves current grants, not host configuration or native
    dispatch. An empty catalog cannot distinguish no grants from invalid authority.
    """
    method = 'Core socket tool_discovery + deployed MCP tools/list'
    metadata = {'requested_user': user, 'uid': None}
    def unknown(reason):
        return probe_receipt('live_core', reason=reason, method=method, **metadata)
    if not socket_path:
        return unknown('socket_not_configured')
    # Ubuntu's runuser lives in /usr/sbin; use only trusted system directories.
    env = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'PYTHONPATH': os.path.abspath(core_root),
           'PYTHONDONTWRITEBYTECODE': '1', 'ASSISTHUB_CORE_SOCKET': str(socket_path)}
    if binding_ref is not None:
        env['ASSISTHUB_MCP_BINDING_REF'] = binding_ref
    command = [python, '-c', _LIVE_CORE_PROBE]
    if user is not None:
        command = ['runuser', '-u', user, '--'] + command
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, env=env, cwd='/', timeout=timeout)
    except PermissionError:
        return unknown('permission_denied')
    except subprocess.TimeoutExpired:
        return unknown('timeout')
    except (OSError, subprocess.SubprocessError) as exc:
        return unknown('probe_failed: ' + type(exc).__name__)
    if result.returncode != 0:
        return unknown('probe_exit_%d' % result.returncode)
    try:
        data = json.loads(result.stdout)
        if type(data.get('uid')) is not int or data['uid'] < 0:
            raise ValueError('uid')
        metadata['uid'] = data['uid']
        if 'reason' in data:
            # No exception messages or stderr can leak environment/session values.
            reason = data['reason']
            if reason not in ('permission_denied', 'timeout', 'socket_unavailable', 'core_error'):
                reason = 'discovery_unobservable_or_changed'
            return unknown(reason)
        tools = data['tools']
        if (not isinstance(tools, list) or
                any(not isinstance(n, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]+', n) for n in tools) or
                type(data['moodle_tools_granted']) is not bool):
            raise ValueError('surface')
        # Empty discovery also represents missing/revoked authority. It cannot
        # establish an observing identity or a global tool-set difference.
        if not tools:
            return unknown('empty_or_unauthorized_catalog')
        return probe_receipt('live_core', tools, method=method,
                             moodle_tools_granted=data['moodle_tools_granted'], **metadata)
    except (ValueError, KeyError, TypeError, AttributeError):
        return unknown('invalid_probe_response')


def tool_surface_report(declared, declared_why, actual, actual_why, *, live=None, include_receipts=True):
    """Legacy positional 'actual' is always offline_fixture, never live evidence."""
    def names_or_unknown(names, reason):
        return ' '.join(sorted(names)) if names is not None else 'unknown (%s)' % reason
    live = live if live is not None else probe_receipt('live_core', reason='not_probed', method='NOT_RUN')
    native = probe_receipt('native_session', reason='native_registry_not_observed', method='NOT_RUN')
    lines = ['declared (code_declared): ' + names_or_unknown(declared, declared_why),
             'actual (offline_fixture): ' + names_or_unknown(actual, actual_why),
             'live_core: ' + names_or_unknown(live['tools'], live['reason']),
             'native_session: unknown (native_registry_not_observed)']
    # Keep offline comparison useful, but never promote its result to live drift.
    if declared is None or actual is None:
        lines.append('offline_fixture verdict: unknown')
    else:
        left, right = sorted(set(declared) - set(actual)), sorted(set(actual) - set(declared))
        lines.append('offline_fixture verdict: ' + ('DIFFERENT' if left or right else 'same'))
        lines.append('only code_declared in offline_fixture: ' + ' '.join(left))
        lines.append('only offline_fixture: ' + ' '.join(right))
    if declared is None or live['tools'] is None:
        lines.append('verdict: unknown')
    else:
        left, right = sorted(set(declared) - set(live['tools'])), sorted(set(live['tools']) - set(declared))
        lines.append('verdict: ' + ('DIFFERENT' if left or right else 'same') + ' (code_declared vs live_core only)')
        lines.append('only code_declared in live_core: ' + ' '.join(left))
        lines.append('only live_core: ' + ' '.join(right))
        lines.append('# Live tools reflect current grants and the dynamic Moodle gate, not configured capabilities; native visibility is unverified.')
    for receipt in (probe_receipt('code_declared', declared, declared_why, 'AST ALLOWED_TOOLS'),
                    probe_receipt('offline_fixture', actual, actual_why, 'MCP tools/list with empty fixtures'),
                    live, native):
        if include_receipts:
            lines.append('probe: ' + json.dumps(receipt, sort_keys=True))
    return '\n'.join(lines) + '\n'


HERMES_ROOT = '/home/hermes/.hermes'
ROLE_NAMES = {'user': '润', 'assistant': '秘秘', 'tool': '工具结果', 'session_meta': '会话信息'}


def hermes_homes():
    homes = {'default': Path(HERMES_ROOT)}
    for p in sorted(glob.glob(HERMES_ROOT + '/profiles/*/')):
        homes[os.path.basename(p.rstrip('/'))] = Path(p)
    return homes


def _stamp(ts):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)) if isinstance(ts, (int, float)) else str(ts or '-')


def _tool_calls(raw):
    calls = redact.load_json_text(raw or '') or []
    out = []
    for c in calls if isinstance(calls, list) else []:
        fn = (c or {}).get('function') or {}
        out.append('调用 `%s`：\n\n```json\n%s\n```\n' % (fn.get('name', '?'), fn.get('arguments', '')))
    return ''.join(out)


def session_markdown(meta, rows):
    sid, source, started, title, model = meta
    lines = ['# %s' % (title or sid), '',
             '- 会话：`%s`  来源：%s  开始：%s  模型：%s' % (sid, source, _stamp(started), model or '-'), '']
    for role, content, tool_calls, tool_name, ts, active, compacted, kind in rows:
        tags = [t for t, on in (('已压缩', compacted), ('不在当前上下文', not active and not compacted), ('界面隐藏', kind == 'hidden')) if on]
        head = '## %s · %s' % (ROLE_NAMES.get(role, role) + (' `%s`' % tool_name if tool_name else ''), _stamp(ts))
        lines.append(head + ('（%s）' % '、'.join(tags) if tags else ''))
        lines.append('')
        if content:
            lines.append(content.rstrip())
            lines.append('')
        if tool_calls:
            lines.append(_tool_calls(tool_calls))
    return '\n'.join(lines).rstrip() + '\n'


def collect_chats(homes, guard):
    """Every Hermes session as one Markdown file, plus memories and persona state.
    Secret values the server holds are replaced, not refused: a transcript that
    quotes one token must not stop the whole mirror."""
    files = {}
    for name, home in homes.items():
        home = Path(home)
        try:
            con = sqlite3.connect('file:%s?mode=ro' % (home / 'state.db'), uri=True, timeout=5)
            sessions = con.execute('select id, source, started_at, title, model from sessions order by started_at').fetchall()
            for meta in sessions:
                rows = con.execute('select role, content, tool_calls, tool_name, timestamp, active, compacted, display_kind '
                                   'from messages where session_id=? order by timestamp, id', (meta[0],)).fetchall()
                files['chats/%s/sessions/%s.md' % (name, meta[0])] = guard.scrub(session_markdown(meta, rows))
            con.close()
        except sqlite3.Error:
            pass
        for sub in ('memories', 'persona_state'):
            for f in sorted((home / sub).glob('*')) if (home / sub).is_dir() else []:
                if f.is_file() and not f.name.endswith('.lock'):
                    text = read(f)
                    if text is not None:
                        files['chats/%s/%s/%s' % (name, sub, f.name)] = guard.scrub(text)
    return files


def subscriptions_meta():
    names = tag_names()
    rows = []
    for f in sorted(glob.glob(SUBS_DIR + '/*')):
        tag, _, ext = os.path.basename(f).partition('.')
        st = os.stat(f)
        rows.append('%s.%s size=%d sha=%s mtime=%s' % (names.get(tag, 'unknown-user'), ext, st.st_size, sha(f),
                                                       time.strftime('%Y-%m-%dT%H:%M', time.localtime(st.st_mtime))))
    return '\n'.join(sorted(rows)) + '\n'


def unit_states():
    out = run(['systemctl', 'list-units', '--all', '--no-legend', '--plain', '--type=service,timer'])
    rows = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4:
            rows[parts[0]] = (parts[2], parts[3])
    return rows


def unit_problems(states):
    """Report failed units and required units whose active state is not active."""
    failed = sorted(unit for unit, (active, _) in states.items() if active == 'failed')
    problems = ['unit failed: ' + unit for unit in failed]

    required = {'assisthub-core.service', 'assisthub-drain.service'}
    gateways = {unit for unit in states
                if unit.startswith('hermes-gateway-') and unit.endswith('.service')}
    required.update(gateways or {'hermes-gateway-*.service'})
    for unit in sorted(required):
        state = states.get(unit, ('not found', ''))[0]
        if state != 'active' and state != 'failed':
            problems.append('unit not active: %s (%s)' % (unit, state))
    return problems


def _error_reason(exc):
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:200]


def schema_problem(db_version, version_text, db_error=None):
    """Compare a stored Core version with SCHEMA_VERSION parsed from source text."""
    if db_error is not None:
        return 'core schema unknown (%s)' % _error_reason(db_error)
    if db_version is None:
        return 'core schema unknown (database schema unreadable)'
    if version_text is None:
        return 'core schema unknown (code version unreadable)'
    match = re.search(r'^[ \t]*SCHEMA_VERSION[ \t]*=[ \t]*(\d+)[ \t]*(?:#.*)?$',
                      version_text, re.MULTILINE)
    if match is None:
        return 'core schema unknown (SCHEMA_VERSION not found)'
    try:
        database_version = int(db_version)
    except (TypeError, ValueError):
        return 'core schema unknown (database schema version invalid)'
    declared_version = int(match.group(1))
    if database_version != declared_version:
        return 'core schema %s != code %s' % (database_version, declared_version)
    return None


def core_schema_problem(db_path=CORE_DB_PATH, contracts_path=CORE_CONTRACTS_PATH):
    """Read the database version and deployed declaration without importing Core."""
    version_text = read(contracts_path)
    con = None
    try:
        uri = Path(db_path).resolve().as_uri() + '?mode=ro'
        con = sqlite3.connect(uri, uri=True, timeout=5)
        row = con.execute("select value from schema_meta where key='schema_version'").fetchone()
        return schema_problem(row[0] if row else None, version_text)
    except (OSError, sqlite3.Error) as exc:
        return schema_problem(None, version_text, db_error=exc)
    finally:
        if con is not None:
            con.close()


def run_quick_check(db_path=CORE_DB_PATH):
    """Return PRAGMA quick_check output using a read-only database connection."""
    uri = Path(db_path).resolve().as_uri() + '?mode=ro'
    con = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        rows = con.execute('PRAGMA quick_check').fetchall()
        if not rows:
            raise RuntimeError('PRAGMA quick_check returned no rows')
        return '\n'.join(str(row[0]) for row in rows)
    finally:
        con.close()


def _save_quick_check_state(path, state):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(state, sort_keys=True) + '\n')
        os.replace(str(temporary), str(path))
    except OSError:
        # A state-write failure must not prevent the rest of the health snapshot.
        try:
            temporary.unlink()
        except OSError:
            pass


def quick_check_problems(db_path=CORE_DB_PATH, state_path=QUICK_CHECK_STATE_PATH,
                         now=None, check_fn=None):
    """Cache quick_check results hourly; retry errors each minute and alert on the third."""
    if now is None:
        now = time.time()
    now = float(now)
    if check_fn is None:
        check_fn = run_quick_check
    try:
        state = json.loads(Path(state_path).read_text())
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    try:
        last_run = float(state['last_run'])
    except (KeyError, TypeError, ValueError):
        last_run = None
    try:
        consecutive_errors = max(0, int(state.get('consecutive_errors', 0)))
    except (TypeError, ValueError):
        consecutive_errors = 0

    due = (last_run is None or now - last_run >= QUICK_CHECK_INTERVAL
           or consecutive_errors > 0)
    if due:
        try:
            result = str(check_fn(db_path)).strip()
            if not result:
                raise RuntimeError('PRAGMA quick_check returned no rows')
            state = {'last_run': now, 'result': result, 'consecutive_errors': 0}
            consecutive_errors = 0
        except Exception as exc:
            reason = _error_reason(exc)
            consecutive_errors += 1
            state.update({'last_run': now, 'consecutive_errors': consecutive_errors,
                          'last_error': reason})
        _save_quick_check_state(state_path, state)

    problems = []
    result = state.get('result')
    if isinstance(result, str) and result.strip() != 'ok':
        problems.append('core quick_check: ' + (result.strip().splitlines() or [''])[0])
    if consecutive_errors >= 3:
        reason = str(state.get('last_error') or 'unknown error').splitlines()[0]
        problems.append('core quick_check failed: ' + reason[:200])
    return problems


def core_health():
    try:
        con = sqlite3.connect('file:/var/lib/assisthub-core/core.db?mode=ro', uri=True, timeout=5)
        rows = con.execute('select component_id, health, reason_code, summary, observed_at from component_health order by 1').fetchall()
        con.close()
        return rows
    except sqlite3.Error:
        return None


def singbox_counts(minutes=10):
    log = re.sub(r'\x1b\[[0-9;]*m', '', run('journalctl -u sing-box --since "-%dmin" --no-pager -o cat' % minutes, timeout=60))
    src, counts, invalid = {}, {}, {}
    for line in log.splitlines():
        m = re.search(r'\[(\d+) [^\]]*\] inbound/\w+\[([\w-]+)\]: inbound (?:packet )?connection from ([0-9a-f.:\[\]]+?):\d+$', line)
        if m:
            src[m.group(1)] = m.group(3)
            continue
        m = re.search(r'\[(\d+) [^\]]*\] inbound/\w+\[([\w-]+)\]: \[([\w-]+)\] inbound', line)
        if m:
            key = '%s %s' % (m.group(2), m.group(3))
            counts[key] = counts.get(key, 0) + 1
        m = re.search(r'process connection from ([0-9a-f.:\[\]]+?):\d+: TLS handshake: REALITY: processed invalid', line)
        if m:
            invalid[m.group(1)] = invalid.get(m.group(1), 0) + 1
    return counts, invalid


def collect_live(probe_results=None):
    """Health and metrics. Returns (files, health_summary) where the summary
    decides whether a change is worth an immediate commit."""
    live, problems = {}, []
    receipt = live_core_probe(CORE_CODE_ROOT, os.environ.get('SRE_CORE_PROBE_SOCKET'),
                              python=os.environ.get('SRE_CORE_PROBE_PYTHON', '/usr/bin/python3'),
                              user=os.environ.get('SRE_CORE_PROBE_USER', 'hermes'),
                              binding_ref=os.environ.get('ASSISTHUB_MCP_BINDING_REF'))
    live['live/core-tools.json'] = json.dumps({
        'live_core': receipt,
        'native_session': probe_receipt('native_session', reason='native_registry_not_observed', method='NOT_RUN'),
    }, sort_keys=True, indent=2) + '\n'
    load = read('/proc/loadavg') or ''
    mem = run(['free', '-m']).splitlines()
    disk = run(['df', '-h', '/']).splitlines()
    live['live/host.txt'] = 'load: %s\n%s\n%s\n' % (load.strip(), '\n'.join(mem), '\n'.join(disk))
    pct = re.search(r'(\d+)%', disk[-1]) if disk else None
    if pct and int(pct.group(1)) >= 90:
        problems.append('disk %s%%' % pct.group(1))
    states = unit_states()
    live['live/units.txt'] = ''.join('%-55s %s/%s\n' % (u, a, s) for u, (a, s) in sorted(states.items())
                                     if u.startswith(('assisthub', 'hermes', 'runcaihub', 'sing-box', 'caddy', 'sre-', 'docker', 'ssh', 'tg-')))
    problems += unit_problems(states)
    live['live/docker.txt'] = run("docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}'")
    rows = core_health()
    if rows is None:
        live['live/core-health.txt'] = '(core.db unreadable)\n'
        problems.append('core health unreadable')
    else:
        live['live/core-health.txt'] = ''.join('%-24s %-14s %-16s %s\n' % (c, h, r or '', (s or '')[:80]) for c, h, r, s, _ in rows)
        problems += ['core %s %s' % (c, h) for c, h, *_ in rows if h in ('degraded', 'failed')]
    schema_issue = core_schema_problem()
    if schema_issue:
        problems.append(schema_issue)
    problems += quick_check_problems()
    hc = run(['systemctl', 'show', 'runcaihub-healthcheck.service', '-p', 'Result', '-p', 'ExecMainExitTimestamp'])
    live['live/vpn-healthcheck.txt'] = hc
    if 'Result=success' not in hc:
        problems.append('runcaihub-healthcheck not success')
    counts, invalid = singbox_counts()
    live['live/vpn-connections.txt'] = ('# last 10 min, authenticated connections by inbound and identity\n'
                                        + ''.join('%-24s %d\n' % kv for kv in sorted(counts.items()))
                                        + '# REALITY handshakes rejected, by source\n'
                                        + ''.join('%-24s %d\n' % kv for kv in sorted(invalid.items())))
    if probe_results is not None:
        live['live/vpn-nodes.txt'] = ('# loopback self-test from the VPS with sing-box as client (server config, not the GFW path)\n'
                                      + ''.join('%-16s %s\n' % (n, r) for n, r in probe_results))
        problems += ['node %s %s' % (n, r) for n, r in probe_results if not r.startswith('ok') and 'V6' not in n]
    live['live/certs.txt'] = cert_expiry()
    return live, sorted(problems)


def cert_expiry():
    out = run("for f in $(find /var/lib/caddy -name '*.crt' 2>/dev/null); do echo \"$(basename $f) $(openssl x509 -enddate -noout -in $f | cut -d= -f2)\"; done")
    return out or '(no certificates found)\n'
