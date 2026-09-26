#!/usr/bin/env python3
"""sre-agent: the only way 「维修利亚的秘秘」 touches the VPS.

Runs as root and listens on a unix socket that only the hermes group can open.
It never executes free-form commands: every operation is a fixed function over
a whitelisted unit or path. Reads (L0) answer directly. Writes (L1) go through
request_action -> a six-digit code sent to the user's Lark DM (never returned
to the caller) -> confirm_action with that code, once, within ten minutes.
Every response is scrubbed: a line holding any secret value from the server is
withheld. Also pushes a Lark message when the state mirror's health changes.
"""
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
import collect  # noqa: E402
import nodeprobe  # noqa: E402

SOCKET = '/run/sre-agent/agent.sock'
DATA = Path('/var/lib/sre-agent')
STATE_REPO = Path('/var/lib/sre-state/repo')
PROFILE = Path('/home/hermes/.hermes/profiles/maint')
APPROVAL_SECONDS = 600
MAX_TRIES = 3
UNIT = re.compile(r'^(assisthub-[\w@.-]+|hermes-gateway-[\w-]+|runcaihub-[\w-]+|sing-box|caddy|sre-state|docker|tg-wecom)'
                  r'\.(service|timer)$')
WRITE_ACTIONS = {
    'restart_service': '重启服务 {unit}',
    'republish_subscriptions': '按现有凭据重新生成并发布全部订阅文件',
    'run_healthcheck': '立即跑一次 VPN 健康检查',
    'sync_state_now': '立即同步一次 VPS 状态到 GitHub',
}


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
        g = self.guard()
        out = []
        for line in str(text).splitlines():
            out.append('[此行含密钥，已隐去 / withheld]' if g.find(line) else line)
        return '\n'.join(out)

    def unit(self, args):
        unit = str(args.get('unit', ''))
        if not UNIT.match(unit):
            raise ValueError('unit not in the allowed list (assisthub-*, hermes-gateway-*, runcaihub-*, sing-box, caddy, sre-state, docker, tg-wecom)')
        return unit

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

    def op_pending(self, args):
        now = self.clock()
        return [{'pending_id': k, 'action': v['summary'], 'expires_in_s': int(v['expires'] - now)}
                for k, v in self.pending.items() if v['expires'] > now]

    # ---- L1 writes (two-step)
    def op_request_action(self, args):
        action = args.get('action')
        if action not in WRITE_ACTIONS:
            raise ValueError('action must be one of %s' % ', '.join(sorted(WRITE_ACTIONS)))
        params = {'unit': self.unit(args)} if action == 'restart_service' else {}
        summary = WRITE_ACTIONS[action].format(**params)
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
            'netlog'}

    def handle(self, req):
        op, args = req.get('op'), req.get('args') or {}
        if op not in self.READ and op not in ('request_action', 'confirm_action'):
            return {'ok': False, 'error': 'unknown or not directly callable operation: %s' % op}
        try:
            result = getattr(self, 'op_' + op)(args)
        except (ValueError, TypeError, KeyError) as exc:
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
                               {'receive_id': rid, 'msg_type': 'text', 'content': json.dumps({'text': text}, ensure_ascii=False)}, tok)
                ok = ok or r.get('code') == 0
            return ok
        except Exception:  # noqa: BLE001 - a failed notification must never crash the daemon
            return False


def alert_loop(notifier, interval=60):
    """Push a Lark message when the mirror's health summary or drift count changes."""
    seen_path = DATA / 'alert_state.json'
    while True:
        try:
            last = json.loads((Path('/var/lib/sre-state/last.json')).read_text())
            status = (STATE_REPO / 'STATUS.md').read_text()
            m = re.search(r'差异（(\d+) 项不同）', status)
            now = {'problems': last.get('problems', []), 'drift': int(m.group(1)) if m else None}
            try:
                seen = json.loads(seen_path.read_text())
            except (OSError, ValueError):
                seen = None
            if seen is not None and now != seen:
                lines = ['【维修利亚的秘秘 · 状态变化】']
                if now['problems'] != seen.get('problems'):
                    lines += (['问题：'] + ['- ' + p for p in now['problems']]) if now['problems'] else ['✅ 之前的问题已恢复']
                if now['drift'] != seen.get('drift'):
                    lines.append('服务器与 GitHub main 不一致的文件：%s → %s 个' % (seen.get('drift'), now['drift']))
                if notifier.send('\n'.join(lines)):
                    seen_path.write_text(json.dumps(now))
            elif seen is None:
                DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
                seen_path.write_text(json.dumps(now))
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
