#!/usr/bin/env python3
"""Mirror the VPS state into the assisthub branch ``state/vps``.

Every minute (sre-state.timer): collect configuration state; commit and push
when it changed. Every PROBE_MINUTES, or immediately when the health summary
changes, also refresh ``live/`` (health, metrics, node self-test). Nothing is
written to the repository if the secret guard finds any secret value.

  publish.py            run once (timer)
  publish.py --dry-run DIR   write the tree to DIR, no git
"""
import argparse
import datetime
import glob
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect  # noqa: E402
import nodeprobe  # noqa: E402

HOME = Path(os.environ.get('SRE_STATE_HOME', '/var/lib/sre-state'))
REPO = HOME / 'repo'
BRANCH = 'state/vps'
PROBE_MINUTES = 5
FETCH_MINUTES = 10
KEY = '/root/.ssh/sre_state_ed25519'
MANAGED = ('state', 'live', 'chats', 'STATUS.md', 'drift.md')
STATE_PREFIXES = ('state/', 'chats/', 'drift.md')
TZ = datetime.timezone(datetime.timedelta(hours=8))


def now():
    return datetime.datetime.now(TZ)


def salt():
    path = HOME / 'salt'
    if not path.exists():
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, secrets.token_bytes(32))
        os.close(fd)
    return path.read_bytes()


def git(*args, check=True):
    env = dict(os.environ, GIT_SSH_COMMAND='ssh -i %s -o IdentitiesOnly=yes -o BatchMode=yes' % KEY)
    r = subprocess.run(['git', '-C', str(REPO)] + list(args), capture_output=True, text=True, env=env, timeout=120)
    if check and r.returncode != 0:
        raise RuntimeError('git %s failed: %s' % (args[0], r.stderr.strip()[:300]))
    return r.stdout


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def due(name, minutes, t):
    last = load_json(HOME / 'stamps.json', {}).get(name, 0)
    return t.timestamp() - last >= minutes * 60 - 5


def stamp(name, t):
    stamps = load_json(HOME / 'stamps.json', {})
    stamps[name] = t.timestamp()
    (HOME / 'stamps.json').write_text(json.dumps(stamps))


# Profiles whose SOUL.md is 秘秘's shared SOUL plus a role layer: the role_source of
# deploy/hermes/persona/profiles.json (persona/build.py concatenates them).
ROLE_LAYERS = {'maint': 'sre/persona/ROLE.md', 'link-intake': 'deploy/hermes/link-intake/ROLE.md',
               'frugal': 'deploy/hermes/frugal/ROLE.md'}


def is_state_change(path):
    """Configuration and chats commit as soon as they change; live/ waits for its cadence."""
    return path.startswith(STATE_PREFIXES)


def soul_pairs(profiles):
    pairs = [('/home/hermes/.hermes/SOUL.md', ('deploy/hermes/SOUL.md',))]
    for name in profiles:
        parts = (('deploy/hermes/SOUL.md', ROLE_LAYERS[name]) if name in ROLE_LAYERS
                 else ('deploy/hermes/%s/SOUL.md' % name,))
        pairs.append(('/home/hermes/.hermes/profiles/%s/SOUL.md' % name, parts))
    return pairs


def verdict(live, parts, main_file):
    """main_file(path) -> bytes or None. A composed file is the concatenation of its parts."""
    blobs = [main_file(p) for p in parts]
    if any(b is None for b in blobs):
        return 'not in main'
    return 'same' if b''.join(blobs) == live else 'DIFFERENT'


def main_file(path):
    r = subprocess.run(['git', '-C', str(REPO), 'show', 'origin/main:' + path], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _backup(path):
    """Server-side copies such as ``x.service.bak-<time>`` stay out of main."""
    return '.bak' in os.path.basename(path)


# Installed file -> path(s) in assisthub main. Only files that come from the repo.
def drift_pairs():
    pairs = [(f, ('infra/scripts/' + os.path.basename(f),)) for f in sorted(glob.glob('/usr/local/lib/runcaihub/*.py'))]
    for unit in sorted(glob.glob('/etc/systemd/system/assisthub-*')):
        if os.path.isfile(unit) and not _backup(unit):
            pairs.append((unit, ('deploy/systemd/' + os.path.basename(unit),)))
    for unit in sorted(glob.glob('/etc/systemd/system/runcaihub-*') + glob.glob('/etc/systemd/system/sing-box.service')):
        if os.path.isfile(unit) and not _backup(unit):
            pairs.append((unit, ('infra/templates/' + os.path.basename(unit),)))
    pairs.append(('/etc/caddy/Caddyfile', ('infra/templates/Caddyfile',)))
    pairs += soul_pairs(sorted(os.path.basename(os.path.dirname(p))
                               for p in glob.glob('/home/hermes/.hermes/profiles/*/SOUL.md')))
    for sre_file in sorted(glob.glob('/usr/local/lib/sre/state/*.py')):
        pairs.append((sre_file, ('sre/state/' + os.path.basename(sre_file),)))
    for agent_file in sorted(glob.glob('/usr/local/lib/sre/agent/*.py')):
        pairs.append((agent_file, ('sre/agent/' + os.path.basename(agent_file),)))
    for skill in sorted(glob.glob('/home/hermes/.hermes/profiles/maint/skills/sre/*/SKILL.md')):
        pairs.append((skill, ('sre/persona/skills/sre/%s/SKILL.md' % os.path.basename(os.path.dirname(skill)),)))
    # Copied by hand from infra/scripts (the other runcaihub-* in /usr/local/bin are generated wrappers).
    for script, source in SCRIPT_SOURCES:
        if os.path.isfile(script):
            pairs.append((script, (source,)))
    for f in sorted(glob.glob('/opt/assisthub/moodle/*')):
        if os.path.isfile(f) and not _backup(f):
            pairs.append((f, ('attendance/moodle/' + os.path.basename(f),)))
    return pairs


SCRIPT_SOURCES = (('/usr/local/bin/runcaihub-netlog', 'infra/scripts/netlog.py'),
                  ('/usr/local/bin/runcaihub-traffic', 'infra/scripts/traffic.py'),
                  ('/usr/local/bin/runcaihub-status', 'infra/scripts/status.sh'))
LEAN_CURRENT = '/opt/assisthub-lean/current'


def on_main(rev):
    """True when commit ``rev`` (a release-name prefix) is contained in origin/main."""
    r = subprocess.run(['git', '-C', str(REPO), 'merge-base', '--is-ancestor', rev, 'origin/main'],
                       capture_output=True)
    return r.returncode == 0


def lean_release_row():
    """Lean releases are named ``<12-hex commit>-<label>``; the code is in main iff that commit is."""
    name = os.path.basename(os.path.realpath(LEAN_CURRENT))
    m = re.match(r'([0-9a-f]{12})-', name)
    if not m:
        return '| `%s` → `%s` | — | unknown (release name has no commit) |' % (LEAN_CURRENT, name), 0
    v = 'same' if on_main(m.group(1)) else 'DIFFERENT (commit not on main)'
    return '| `%s` → `%s` | 提交 `%s` | %s |' % (LEAN_CURRENT, name, m.group(1), v), int(v != 'same')


def drift_report():
    rows, differs = [], 0
    for installed, parts in drift_pairs():
        try:
            live = Path(installed).read_bytes()
        except OSError:
            live = None
        v = 'unknown (unreadable on server)' if live is None else verdict(live, parts, main_file)
        differs += v == 'DIFFERENT'
        rows.append('| `%s` | %s | %s |' % (installed, ' + '.join('`%s`' % p for p in parts), v))
    if os.path.exists(LEAN_CURRENT):
        row, d = lean_release_row()
        rows.insert(0, row)
        differs += d
    head = ('# 部署与 GitHub main 的差异\n\n对比时间见 STATUS.md。DIFFERENT = 服务器上的文件和 main 不一样'
            '（可能是未合并分支部署、或绕过仓库直接改了服务器）；not in main = 仓库里没有对应文件；unknown = 服务器文件读不到，不算一致。\n\n'
            '| 服务器文件 | main 中的路径 | 结果 |\n|---|---|---|\n')
    return head + '\n'.join(rows) + '\n', differs


def status_md(t, problems, live_time, differs, nodes):
    lines = ['# VPS 状态总览', '',
             '- 主机：HostHatch 香港 `103.69.128.18`；本分支由 VPS 上的 `sre-state.timer` 每分钟写入，只有 VPS 写。',
             '- 配置状态更新：%s（有变化就在 1 分钟内提交）' % t.strftime('%Y-%m-%d %H:%M %z'),
             '- 运行指标更新：%s（每 %d 分钟，或健康状况变化时立即）' % (live_time, PROBE_MINUTES), '',
             '## 健康', '']
    lines += ['- ✅ 没有发现问题'] if not problems else ['- ❌ ' + p for p in problems]
    if nodes:
        lines += ['', '## 节点自测（VPS 回环，sing-box 作客户端）', '', '| 节点 | 结果 |', '|---|---|']
        lines += ['| %s | %s |' % (n, r) for n, r in nodes]
    lines += ['', '## 目录', '',
              '- `state/`：配置与部署（主机、防火墙、端口、systemd 单元、各组件版本、Hermes/sing-box/Caddy 配置，密钥已打码）',
              '- `chats/`：每个 Hermes 窗口的全部会话（一会话一个 Markdown）、memories 与 persona_state；服务器上的密钥值替换为 `<secret>`',
              '- `live/`：运行状态（服务状态、Core 健康、VPN 连接数与失败数、证书、负载）',
              '- `drift.md`：服务器文件与 GitHub main 的差异（%d 项不同）' % differs,
              '- 提交历史就是变更记录：`git log -- state/` 看配置何时变了什么。', '']
    return '\n'.join(lines)


def build(t, force_live=False):
    s = salt()
    guard = collect.load_guard()
    files = {'state/' + k: v for k, v in collect.collect_state(s).items()}
    # Hermes config.yaml inlines platform ids from the profile .env under plain keys
    # (FEISHU_APP_ID, *_CHAT_ID, allowed users); key-based masking misses them.
    for name in [n for n in files if n.startswith('state/apps/hermes/') and n.endswith('/config.yaml')]:
        files[name] = guard.scrub(files[name])
    files.update(collect.collect_chats(collect.hermes_homes(), guard))
    last = load_json(HOME / 'last.json', {})
    nodes = last.get('nodes')
    if due('probe', PROBE_MINUTES, t) or force_live:
        tags = {v: k for k, v in collect.tag_names().items()}
        sub = os.path.join(collect.SUBS_DIR, '%s.txt' % tags.get('u1', ''))
        try:
            nodes = nodeprobe.probe(sub) if os.path.exists(sub) else [('subscription', 'missing')]
        except Exception as exc:  # the probe must never block the mirror
            nodes = [('probe', 'error %s' % type(exc).__name__)]
        stamp('probe', t)
    live, problems = collect.collect_live(nodes)
    live_due = due('live', PROBE_MINUTES, t) or force_live or problems != last.get('problems')
    report, differs = drift_report() if (REPO / '.git').exists() else ('(no repository yet)\n', 0)
    live_time = t.strftime('%Y-%m-%d %H:%M %z') if live_due else last.get('live_time', '-')
    files['drift.md'] = report
    files['STATUS.md'] = status_md(t, problems, live_time, differs, nodes)
    if live_due:
        files.update(live)
    hits = {}
    for name, text in files.items():
        found = guard.find(text)
        if found:
            hits[name] = found
    return files, live_due, {'problems': problems, 'nodes': nodes, 'live_time': live_time}, hits, len(guard)


def write_tree(root, files, live_due):
    for top in MANAGED:
        p = Path(root) / top
        if top == 'live' and not live_due:
            continue
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists() and top in files:
            p.unlink()
    for name, text in files.items():
        p = Path(root) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', metavar='DIR')
    ap.add_argument('--force-live', action='store_true')
    args = ap.parse_args()
    t = now()
    if not args.dry_run and (REPO / '.git').exists() and due('fetch', FETCH_MINUTES, t):
        # Before the drift report, which compares against this ref.
        git('fetch', '-q', '--depth', '200', 'origin', '+main:refs/remotes/origin/main', check=False)  # shallow; deep enough for lean_release_row's ancestry check
        stamp('fetch', t)
    files, live_due, last, hits, nsecrets = build(t, args.force_live or bool(args.dry_run))
    if hits:
        # Names only: the guard never prints what it matched.
        (HOME / 'guard-refused.txt').write_text(t.isoformat() + '\n' + ''.join('%s: %s\n' % (k, v) for k, v in hits.items()))
        print('REFUSED: secret guard matched in %d file(s); nothing written. See %s' % (len(hits), HOME / 'guard-refused.txt'))
        return 2
    if args.dry_run:
        write_tree(args.dry_run, files, True)
        print('dry run: %d files, guard loaded %d secret values, problems=%s' % (len(files), nsecrets, last['problems']))
        return 0
    write_tree(REPO, files, live_due)
    git('add', '-A', '--', *MANAGED)
    changed = [l for l in git('diff', '--cached', '--name-only').splitlines()]
    state_changed = [c for c in changed if is_state_change(c)]
    if state_changed or live_due:
        kind = 'state' if state_changed else 'live'
        summary = ', '.join(state_changed[:6]) + (' …' if len(state_changed) > 6 else '') if state_changed else 'metrics'
        git('-c', 'user.name=vps-state', '-c', 'user.email=vps-state@noreply.invalid',
            'commit', '-q', '-m', '%s: %s' % (kind, summary))
        if live_due:
            stamp('live', t)
        (HOME / 'last.json').write_text(json.dumps(last))
    else:
        git('reset', '-q', 'HEAD', '--', *MANAGED, check=False)
        git('checkout', '-q', '--', *MANAGED, check=False)
    # Push whatever is not on the remote yet (also retries earlier failures).
    ahead = git('rev-list', '--count', 'origin/%s..HEAD' % BRANCH, check=False).strip()
    if ahead and ahead != '0':
        git('push', '-q', 'origin', 'HEAD:refs/heads/' + BRANCH)
        git('update-ref', 'refs/remotes/origin/' + BRANCH, 'HEAD')
    return 0


if __name__ == '__main__':
    sys.exit(main())
