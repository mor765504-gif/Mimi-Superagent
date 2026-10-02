#!/usr/bin/env python3
"""sre-agent: the only way 「维修利亚的秘秘」 touches the VPS.

Runs as root and listens on a unix socket that only the hermes group can open.
Reads (L0) answer directly and cover the whole machine: any unit, any file or
directory, and a fixed set of read-only commands (argv, no shell). Anything that
changes the machine (L1) -- restarting any unit, writing any file, running any
shell command as root -- goes through request_action -> a six-digit code sent to
the user's Lark DM together with the exact command or diff (never returned to
the caller) -> confirm_action with that code, once, within ten minutes.
Every response is scrubbed: each secret value from the server becomes <secret>.
Also pushes a Lark message when the state mirror's health changes.
"""
import datetime
import difflib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'state'))
import alerts  # noqa: E402
import collect  # noqa: E402
import nodeprobe  # noqa: E402

SOCKET = '/run/sre-agent/agent.sock'
DATA = Path('/var/lib/sre-agent')
STATE_REPO = Path('/var/lib/sre-state/repo')
PROFILE = Path('/home/hermes/.hermes/profiles/maint')
APPROVAL_SECONDS = 600
MAX_TRIES = 3
UNIT = re.compile(r'^[\w@:.-]+\.(service|timer|socket|path|mount|target|scope|slice)$')
WRITE_ACTIONS = {
    'restart_service': '重启服务 {unit}',
    'republish_subscriptions': '按现有凭据重新生成并发布全部订阅文件',
    'run_healthcheck': '立即跑一次 VPN 健康检查',
    'sync_state_now': '立即同步一次 VPS 状态到 GitHub',
    'run_command': '以 root 执行命令（超时 {timeout}s）：\n{command}',
    'write_file': '写文件 {path}（原文件先备份）\n{diff}',
}
BACKUPS = DATA / 'backups'
READ_BYTES = 400000
# Read-only commands for `inspect`: argv only, never a shell. Each entry is
# (allowed first subcommand or None for any, forbidden argument prefixes).
_NO_FOLLOW = ('-f', '--follow', '-F')
INSPECT = {
    'ls': (None, ()), 'stat': (None, ()), 'file': (None, ()), 'wc': (None, ()), 'head': (None, ()),
    'tail': (None, _NO_FOLLOW), 'cat': (None, ()), 'grep': (None, ()), 'du': (None, ()), 'df': (None, ()),
    'free': (None, ()), 'uptime': (None, ()), 'ps': (None, ()), 'pgrep': (None, ()), 'ss': (None, ()),
    'lsof': (None, ()), 'dig': (None, ()), 'nslookup': (None, ()), 'id': (None, ()), 'whoami': (None, ()),
    'md5sum': (None, ()), 'sha256sum': (None, ()), 'diff': (None, ()), 'readlink': (None, ()),
    'realpath': (None, ()), 'getent': (None, ()), 'last': (None, ()), 'w': (None, ()),
    'date': (None, ('-s', '--set')),
    'find': (None, ('-delete', '-exec', '-execdir', '-ok', '-okdir', '-fprint', '-fls')),
    'journalctl': (None, _NO_FOLLOW + ('--vacuum', '--rotate', '--flush', '--sync', '--relinquish',
                                       '--setup-keys', '--update-catalog')),
    'systemctl': ({'status', 'show', 'cat', 'list-units', 'list-timers', 'list-unit-files', 'list-sockets',
                   'list-dependencies', 'is-active', 'is-enabled', 'is-failed'}, ()),
    'timedatectl': ({'status', 'show', 'show-timesync', 'timesync-status', 'list-timezones'}, ()),
    'resolvectl': ({'status', 'query', 'dns', 'domain', 'statistics'}, ()),
    'hostname': (None, ('',)),  # flags only (-f, -I ...): a bare word would set it
    'ip': (None, ('add', 'del', 'delete', 'set', 'flush', 'change', 'replace', 'append', 'prepend', 'exec',
                  '-batch', '-b', 'save', 'restore')),
    'nft': ({'list', '-a', '-n', '-s'}, ('add', 'delete', 'flush', 'insert', 'replace', 'create', 'reset',
                                         'destroy', '-f', '--file', '-i')),
    'ufw': ({'status', 'show'}, ()),
    'iptables': (None, ('-A', '-D', '-I', '-R', '-F', '-X', '-N', '-P', '-Z', '-E', '--append', '--delete',
                        '--insert', '--replace', '--flush', '--new', '--policy', '--zero', '--rename')),
    'docker': ({'ps', 'inspect', 'logs', 'images', 'version', 'info', 'top', 'port', 'diff', 'stats'},
               ('-f', '--follow')),
    'git': ({'log', 'show', 'diff', 'status', 'rev-parse', 'ls-files', 'describe', 'blame', '-C'},
            ('-c', '--output', '--ext-diff', '--exec')),
    'sing-box': ({'version', 'check', '-c', '-C', '-D'}, ('-w', 'run', 'format', 'generate', 'merge')),
    'caddy': ({'version', 'validate', 'list-modules', 'adapt'}, ()),
    'crontab': ({'-l', '-u'}, ('-e', '-r', '-i')),
}
INSPECT['ip6tables'] = INSPECT['iptables']


def default_runner(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr)[-12000:]
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, 'failed: %s' % type(exc).__name__


class Ops:
    def __init__(self, runner=default_runner, notifier=None, guard=collect.load_guard, clock=time.time,
                 state_repo=STATE_REPO):
        self.run, self.notifier, self.guard, self.clock, self.repo = runner, notifier, guard, clock, state_repo
        self.pending = {}
        self.lock = threading.Lock()

    # ---- helpers
    def scrub(self, text):
        return self.guard().scrub(str(text))

    def unit(self, args):
        unit = str(args.get('unit', ''))
        if not UNIT.match(unit):
            raise ValueError('not a systemd unit name (e.g. caddy.service, sre-state.timer)')
        return unit

    @staticmethod
    def path(args):
        path = str(args.get('path', ''))
        if not path.startswith('/') or '\x00' in path:
            raise ValueError('path must be absolute')
        return path

    def read_repo(self, name, limit=20000):
        try:
            return (self.repo / name).read_text()[:limit]
        except OSError:
            return '(state mirror file %s not available)' % name

    # ---- L0 reads
    def op_overview(self, args):
        live = ''.join('\n\n## %s\n%s' % (p.name, p.read_text()[:3000])
                       for p in sorted((self.repo / 'live').glob('*.txt'))) if (self.repo / 'live').is_dir() else ''
        return self.read_repo('STATUS.md') + live

    def op_service_status(self, args):
        unit = self.unit(args)
        _, out = self.run(['systemctl', 'status', '--no-pager', '-n', '0', unit])
        return out

    def op_logs(self, args):
        unit = self.unit(args)
        minutes = max(1, min(int(args.get('minutes', 30)), 720))
        lines = max(10, min(int(args.get('lines', 80)), 300))
        _, out = self.run(['journalctl', '-u', unit, '--since', '-%dmin' % minutes, '--no-pager', '-o', 'short-iso'])
        out = re.sub(r'\x1b\[[0-9;]*m', '', out)
        grep = args.get('grep')
        rows = [l for l in out.splitlines() if not grep or str(grep).lower() in l.lower()]
        return '\n'.join(rows[-lines:]) or '(no matching lines)'

    def op_vpn_check(self, args):
        tags = {v: k for k, v in collect.tag_names().items()}
        sub = os.path.join(collect.SUBS_DIR, '%s.txt' % tags.get('u1', ''))
        nodes = nodeprobe.probe(sub) if os.path.exists(sub) else [('subscription', 'missing')]
        counts, invalid = collect.singbox_counts(10)
        return {'nodes_loopback': nodes, 'connections_10min': counts, 'reality_rejected_10min_by_source': invalid,
                'note': 'loopback checks the server; the mainland path is only proven by a device or the Mac-side check'}

    def op_drift(self, args):
        return self.read_repo('drift.md')

    def op_changes(self, args):
        hours = max(1, min(int(args.get('hours', 24)), 24 * 14))
        _, out = self.run(['git', '-C', str(self.repo), 'log', '--since=%d hours ago' % hours,
                           '--format=%h %ad %s', '--date=format:%m-%d %H:%M', '--', 'state/'])
        return out or '(no configuration change in that window)'

    def op_subscription_check(self, args):
        _, out = self.run(['python3', '/usr/local/lib/runcaihub/verify-conf.py', '--all-formats'], timeout=120)
        return out

    def op_netlog(self, args):
        hours = max(1, min(int(args.get('hours', 24)), 168))
        _, out = self.run(['/usr/local/bin/runcaihub-netlog', 'report', str(hours)])
        return out or '(no network log samples in that window)'

    def op_read_file(self, args):
        path = self.path(args)
        if os.path.isdir(path):
            raise ValueError('%s is a directory; use list_dir' % path)
        start = max(1, int(args.get('start_line', 1)))
        count = max(1, min(int(args.get('lines', 400)), 3000))
        try:
            with open(path, 'rb') as f:
                data = f.read(READ_BYTES + 1)
        except OSError as exc:
            raise ValueError('cannot read %s: %s' % (path, exc.strerror or type(exc).__name__))
        if b'\x00' in data[:8192]:
            return '(%s is binary, %d+ bytes; use inspect with file/stat/md5sum)' % (path, len(data))
        rows = data[:READ_BYTES].decode('utf-8', 'replace').splitlines()
        body = '\n'.join('%6d  %s' % (i, rows[i - 1]) for i in range(start, min(len(rows), start + count - 1) + 1))
        more = [] if start + count - 1 >= len(rows) else ['(showing %d-%d of %d lines)' % (start, start + count - 1, len(rows))]
        if len(data) > READ_BYTES:
            more.append('(file larger than %d bytes; only the start was read)' % READ_BYTES)
        return '\n'.join([body] + more) or '(empty file)'

    def op_list_dir(self, args):
        _, out = self.run(['ls', '-la', '--time-style=+%Y-%m-%d %H:%M', self.path(args)])
        return out

    def op_inspect(self, args):
        argv = args.get('argv')
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError('argv must be a non-empty list of strings, e.g. ["ss", "-lntup"]')
        rule = INSPECT.get(argv[0])
        if rule is None:
            raise ValueError('%s is not a read-only command here; allowed: %s. Anything else goes through '
                             'request_action run_command.' % (argv[0], ', '.join(sorted(INSPECT))))
        subs, forbidden = rule
        rest = argv[1:]
        if subs is not None and (not rest or rest[0] not in subs):
            raise ValueError('%s: first argument must be one of %s' % (argv[0], ', '.join(sorted(subs))))
        for a in rest:
            if argv[0] == 'hostname' and not a.startswith('-'):
                raise ValueError('hostname: flags only')
            if any(f and (a == f or a.startswith(f + '=') or (f.startswith('--') and a.startswith(f)))
                   for f in forbidden):
                raise ValueError('%s %s would change something; use request_action run_command' % (argv[0], a))
        rc, out = self.run(argv, timeout=60)
        return ('exit %d\n' % rc) + out if rc else out

    def op_pending(self, args):
        now = self.clock()
        return [{'pending_id': k, 'action': v['summary'], 'expires_in_s': int(v['expires'] - now)}
                for k, v in self.pending.items() if v['expires'] > now]

    # ---- L1 writes (two-step)
    def op_request_action(self, args):
        action = args.get('action')
        if action not in WRITE_ACTIONS:
            raise ValueError('action must be one of %s' % ', '.join(sorted(WRITE_ACTIONS)))
        shown = {}
        if action == 'restart_service':
            params = {'unit': self.unit(args)}
        elif action == 'run_command':
            command = str(args.get('command', '')).strip()
            if not command:
                raise ValueError('run_command needs command')
            params = {'command': command, 'timeout': max(5, min(int(args.get('timeout', 120)), 900))}
        elif action == 'write_file':
            path, content = self.path(args), args.get('content')
            if not isinstance(content, str):
                raise ValueError('write_file needs content (the whole new file)')
            try:
                old = Path(path).read_text()
            except OSError:
                old = ''
            diff = ''.join(difflib.unified_diff(old.splitlines(True), content.splitlines(True), path, path, n=1))
            params = {'path': path, 'content': content}
            shown = {'diff': (diff[:3000] + ('\n…(diff truncated)' if len(diff) > 3000 else '')) or '(no change)'}
        else:
            params = {}
        summary = WRITE_ACTIONS[action].format(**dict(params, **shown))
        code = '%06d' % secrets.randbelow(1000000)
        pid = secrets.token_hex(3)
        text = ('【维修利亚的秘秘 · 待批准】%s\n审批码 %s （10 分钟内有效，只能用一次）\n'
                '同意就把这 6 位数字发给我；不同意就不用理会。' % (summary, code))
        if not self.notifier or not self.notifier.send(text):
            raise ValueError('approval channel unavailable: cannot reach the user on Lark, so nothing will run')
        with self.lock:
            self.pending[pid] = {'action': action, 'params': params, 'summary': summary, 'code': code,
                                 'expires': self.clock() + APPROVAL_SECONDS, 'tries': 0}
        return {'pending_id': pid, 'status': 'awaiting_approval',
                'note': '审批码只发到了用户的飞书私聊，你拿不到；等用户把码发回来再调用 confirm_action。'}

    def op_confirm_action(self, args):
        pid, code = str(args.get('pending_id', '')), str(args.get('code', '')).strip()
        with self.lock:
            p = self.pending.get(pid)
            if not p or p['expires'] < self.clock():
                self.pending.pop(pid, None)
                raise ValueError('no such pending action or it expired; request again')
            if not secrets.compare_digest(code, p['code']):
                p['tries'] += 1
                if p['tries'] >= MAX_TRIES:
                    self.pending.pop(pid, None)
                    raise ValueError('wrong code; request cancelled after %d tries' % MAX_TRIES)
                raise ValueError('wrong code')
            self.pending.pop(pid)
        result = self.execute(p['action'], p['params'])
        self.receipt(p, result)
        return result

    def execute(self, action, params):
        if action == 'restart_service':
            rc, out = self.run(['systemctl', 'restart', params['unit']], timeout=90)
            _, state = self.run(['systemctl', 'is-active', params['unit']])
            return {'action': action, 'unit': params['unit'], 'exit': rc, 'active': state.strip(), 'output': out[-2000:]}
        if action == 'republish_subscriptions':
            rc, out = self.run(['python3', '/usr/local/lib/runcaihub/subs.py'], timeout=180)
            return {'action': action, 'exit': rc, 'output': out[-2000:]}
        if action == 'run_healthcheck':
            rc, out = self.run(['systemctl', 'start', 'runcaihub-healthcheck.service'], timeout=180)
            _, res = self.run(['systemctl', 'show', 'runcaihub-healthcheck.service', '-p', 'Result'])
            return {'action': action, 'exit': rc, 'result': res.strip(), 'output': out[-2000:]}
        if action == 'sync_state_now':
            rc, out = self.run(['systemctl', 'start', 'sre-state.service'], timeout=240)
            return {'action': action, 'exit': rc, 'output': out[-2000:]}
        if action == 'run_command':
            rc, out = self.run(['bash', '-lc', params['command']], timeout=params['timeout'])
            return {'action': action, 'exit': rc, 'output': out}
        if action == 'write_file':
            path = Path(params['path'])
            backup, st = None, None
            if path.exists():
                st = path.stat()
                BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
                backup = BACKUPS / ('%s%s' % (time.strftime('%Y%m%d-%H%M%S'), str(path).replace('/', '_')))
                backup.write_bytes(path.read_bytes())
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name('.%s.sre-tmp' % path.name)
            tmp.write_text(params['content'])
            if st:  # keep the original owner and mode
                os.chmod(tmp, st.st_mode & 0o7777)
                os.chown(tmp, st.st_uid, st.st_gid)
            os.replace(tmp, path)
            return {'action': action, 'exit': 0, 'path': str(path), 'backup': str(backup) if backup else None}
        raise ValueError('unknown action')

    def receipt(self, pending, result):
        try:
            DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
            with open(DATA / 'actions.jsonl', 'a') as f:
                f.write(json.dumps({'at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'action': pending['summary'],
                                    'exit': result.get('exit')}, ensure_ascii=False) + '\n')
        except OSError:
            pass

    # ---- dispatch
    READ = {'overview', 'service_status', 'logs', 'vpn_check', 'drift', 'changes', 'subscription_check', 'pending',
            'netlog', 'read_file', 'list_dir', 'inspect'}

    def handle(self, req):
        op, args = req.get('op'), req.get('args') or {}
        if op not in self.READ and op not in ('request_action', 'confirm_action'):
            return {'ok': False, 'error': 'unknown or not directly callable operation: %s' % op}
        try:
            result = getattr(self, 'op_' + op)(args)
        except (ValueError, TypeError, KeyError, OSError) as exc:
            return {'ok': False, 'error': self.scrub(str(exc))}
        if op == 'request_action':
            return {'ok': True, 'result': result}  # carries no code by construction
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=1)
        return {'ok': True, 'result': self.scrub(text)}


class LarkNotifier:
    """Sends a text DM to the paired user(s) of the maint profile via its own app."""

    def __init__(self, profile=PROFILE):
        self.profile = profile

    def _env(self):
        env = {}
        for line in (self.profile / '.env').read_text().splitlines():
            if '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                env[k.strip()] = v.strip()
        return env

    def _targets(self):
        """(receive_id_type, id) pairs. The private chat id (oc_) works without
        extra scopes; it appears in the profile's session store after the first
        exchange and is cached. Hermes pairs users by tenant user_id, which the
        send API only accepts with a contact scope, so that is not used."""
        cache = DATA / 'chat_id'
        try:
            cached = cache.read_text().strip()
            if cached.startswith('oc_'):
                return [('chat_id', cached)]
        except OSError:
            pass
        ids = set()
        try:
            import sqlite3
            con = sqlite3.connect('file:%s?mode=ro' % (self.profile / 'state.db'), uri=True, timeout=5)
            for (name,) in con.execute("select name from sqlite_master where type='table'"):
                try:
                    for row in con.execute('select * from "%s" limit 500' % name):
                        for v in row:
                            if isinstance(v, str):
                                ids |= set(re.findall(r'oc_[0-9a-f]{20,}', v))
                except sqlite3.Error:
                    continue
            con.close()
        except Exception:  # noqa: BLE001
            pass
        if len(ids) == 1:
            chat = ids.pop()
            try:
                DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
                cache.write_text(chat)
            except OSError:
                pass
            return [('chat_id', chat)]
        return []

    def _post(self, url, body, token=None):
        headers = {'Content-Type': 'application/json; charset=utf-8'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode())

    def send(self, text):
        return self._send('text', {'text': text})

    def send_card(self, card):
        return self._send('interactive', card)

    def _send(self, msg_type, content):
        try:
            env, targets = self._env(), self._targets()
            if not targets or not env.get('FEISHU_APP_ID'):
                return False
            base = 'https://open.larksuite.com/open-apis'
            tok = self._post(base + '/auth/v3/tenant_access_token/internal',
                             {'app_id': env['FEISHU_APP_ID'], 'app_secret': env['FEISHU_APP_SECRET']})['tenant_access_token']
            ok = False
            for kind, rid in targets:
                r = self._post(base + '/im/v1/messages?receive_id_type=' + kind,
                               {'receive_id': rid, 'msg_type': msg_type,
                                'content': json.dumps(content, ensure_ascii=False)}, tok)
                ok = ok or r.get('code') == 0
            return ok
        except Exception:  # noqa: BLE001 - a failed notification must never crash the daemon
            return False


def last_state_change(repo=STATE_REPO):
    """Time of the newest configuration commit (state/, not chats/ or live/), or None."""
    r = subprocess.run(['git', '-C', str(repo), 'log', '-1', '--format=%cI', '--', 'state/'],
                       capture_output=True, text=True)
    try:
        return datetime.datetime.fromisoformat(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    except ValueError:
        return None


def alert_loop(notifier, interval=60):
    """Push Lark cards per alerts.plan: sustained problems, recoveries and the 09:00 digest."""
    seen_path = DATA / 'alert_state.json'
    while True:
        try:
            last = json.loads((Path('/var/lib/sre-state/last.json')).read_text())
            status = (STATE_REPO / 'STATUS.md').read_text()
            m = re.search(r'差异（(\d+) 项不同）', status)
            try:
                health = (STATE_REPO / 'live' / 'core-health.txt').read_text()
            except OSError:
                health = ''
            try:
                seen = json.loads(seen_path.read_text())
            except (OSError, ValueError):
                seen = {}
            now = datetime.datetime.now().astimezone()
            cards, state = alerts.plan(seen, last.get('problems', []), now, last_change=last_state_change(),
                                       drift=int(m.group(1)) if m else 0, health_text=health)
            # A card that fails to send is not retried: the state already counts it as
            # pushed, which is better than repeating it every minute while Lark is down.
            for card in cards:
                notifier.send_card(card)
            DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
            seen_path.write_text(json.dumps(state, ensure_ascii=False))
        except (OSError, ValueError):
            pass
        time.sleep(interval)


def serve(ops, path=SOCKET):
    import grp
    gid = grp.getgrnam('hermes').gr_gid
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.chown(os.path.dirname(path), 0, gid)
    os.chmod(os.path.dirname(path), 0o750)
    if os.path.exists(path):
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    os.chown(path, 0, gid)
    os.chmod(path, 0o660)
    srv.listen(8)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=_client, args=(ops, conn), daemon=True).start()


def _client(ops, conn):
    with conn:
        f = conn.makefile('rwb')
        line = f.readline(65536)
        try:
            req = json.loads(line)
            resp = ops.handle(req if isinstance(req, dict) else {})
        except ValueError:
            resp = {'ok': False, 'error': 'bad request'}
        f.write((json.dumps(resp, ensure_ascii=False) + '\n').encode())
        f.flush()


def main():
    notifier = LarkNotifier()
    threading.Thread(target=alert_loop, args=(notifier,), daemon=True).start()
    serve(Ops(notifier=notifier))


if __name__ == '__main__':
    main()
