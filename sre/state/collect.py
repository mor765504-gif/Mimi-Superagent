"""Collect the VPS's operational state as a tree of text files.

``collect_state`` returns slow-changing configuration and deployment facts
(committed as soon as they change). ``collect_live`` returns health and
metrics (committed on a cadence or when health changes). Neither reads a
secret file's values into the output: secret files contribute only names, and
the guard in ``publish`` refuses a snapshot that contains any secret value.

Runs as root on the VPS with the system Python. Standard library only.
"""
import glob
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

import redact

SECRET_DIRS = ['/etc/runcaihub/secrets', '/etc/assisthub-core', '/root/.ssh', '/home/hermes/.ssh']
SECRET_FILES = ['/root/.runcaihub-cred.json', '/home/hermes/.hermes/.env', '/home/hermes/.hermes/auth.json',
                '/home/hermes/.hermes/google_token.json', '/home/hermes/.hermes/google_client_secret.json']
SUBS_DIR = '/srv/runcaihub-subscriptions'
CRED = '/root/.runcaihub-cred.json'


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
    s['deploy/releases.txt'] = '\n'.join(rel) + '\n'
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
    # Network services.
    cfg = redact.load_json_text(read('/etc/sing-box/config.json') or '')
    s['vpn/sing-box.json'] = json.dumps(redact.redact_json(cfg, salt), indent=2, sort_keys=True) + '\n' if cfg else '(missing)\n'
    s['vpn/subscriptions.txt'] = subscriptions_meta()
    s['web/Caddyfile'] = redact.redact_lines(read('/etc/caddy/Caddyfile') or '(missing)\n', salt)
    return s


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
    load = read('/proc/loadavg') or ''
    mem = run(['free', '-m']).splitlines()
    disk = run(['df', '-h', '/']).splitlines()
    live['live/host.txt'] = 'load: %s\n%s\n%s\n' % (load.strip(), '\n'.join(mem), '\n'.join(disk))
    pct = re.search(r'(\d+)%', disk[-1]) if disk else None
    if pct and int(pct.group(1)) >= 90:
        problems.append('disk %s%%' % pct.group(1))
    states = unit_states()
    failed = sorted(u for u, (active, sub) in states.items() if active == 'failed')
    live['live/units.txt'] = ''.join('%-55s %s/%s\n' % (u, a, s) for u, (a, s) in sorted(states.items())
                                     if u.startswith(('assisthub', 'hermes', 'runcaihub', 'sing-box', 'caddy', 'sre-', 'docker', 'ssh', 'tg-')))
    problems += ['unit failed: ' + u for u in failed]
    live['live/docker.txt'] = run("docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}'")
    rows = core_health()
    if rows is None:
        live['live/core-health.txt'] = '(core.db unreadable)\n'
        problems.append('core health unreadable')
    else:
        live['live/core-health.txt'] = ''.join('%-24s %-14s %-16s %s\n' % (c, h, r or '', (s or '')[:80]) for c, h, r, s, _ in rows)
        problems += ['core %s %s' % (c, h) for c, h, *_ in rows if h in ('degraded', 'failed')]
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
