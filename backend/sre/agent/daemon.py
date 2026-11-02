#!/usr/bin/env python3
"""sre-agent: the only way 「维修利亚的秘秘」 touches the VPS.

Runs as root and listens on a unix socket that only the hermes group can open.
Reads (L0) answer directly and cover the whole machine: any unit, any file or
directory except private notification payloads, and a fixed set of read-only
commands (argv, no shell). Anything that
changes the machine (L1) -- restarting any unit, writing any file, running any
shell command as root -- goes through request_action -> a six-digit code sent to
the user's private DM together with the exact command or diff (never returned to
the caller) -> confirm_action with that code, once, within ten minutes.
Every response is scrubbed: each secret value from the server becomes <secret>.
Also enqueues a notification when the state mirror's health changes.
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'state'))
import alerts  # noqa: E402
import collect  # noqa: E402
import nodeprobe  # noqa: E402

SOCKET = '/run/sre-agent/agent.sock'
DATA = Path('/var/lib/sre-agent')
STATE_REPO = Path('/var/lib/sre-state/repo')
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
        # Host configuration, never tool arguments. Treat the whole outbox as
        # private: tmp/new may contain partial or not-yet-archived sensitive JSON.
        # Do not open envelopes to decide whether a particular byte read is safe.
        from adapters.notify.outbox import DEFAULT_SPOOL, WecomOutboxNotifier
        roots = [Path(os.environ.get('ASSISTHUB_WECOM_OUTBOX') or DEFAULT_SPOOL)]
        if isinstance(notifier, WecomOutboxNotifier):
            roots.append(notifier.spool_dir)
        self.private_outboxes = tuple({q for p in roots for q in (p.absolute(), p.resolve())})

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

    def check_content_path(self, path, recursive=False):
        """Reject private payloads before any content/partial read, including aliases.

        Recursive readers must also refuse ancestors and trees containing symlink
        aliases. The walk reads directory metadata only, follows aliases with inode
        cycle detection, and never opens a payload or changes shared spool modes.
        """
        roots = {p.resolve() for p in self.private_outboxes}

        def check(candidate):
            try:
                resolved = candidate.resolve()
            except RuntimeError:
                raise ValueError('cannot resolve content path safely') from None
            if any(resolved == root or root in resolved.parents or
                   (recursive and resolved in root.parents) for root in roots):
                raise ValueError('private notification outbox content is not model-readable')
            return resolved

        target = check(Path(path))
        if not recursive or not target.is_dir():
            return
        stack, seen = [target], set()
        while stack:
            directory = stack.pop()
            info = directory.stat()
            identity = (info.st_dev, info.st_ino)
            if identity in seen:
                continue
            seen.add(identity)
            with os.scandir(directory) as entries:
                for entry in entries:
                    child = Path(entry.path)
                    if entry.is_symlink():
                        child = check(child)
                    if child.is_dir():
                        stack.append(child)

    def check_file_inputs(self, argv, base):
        # file has its own getopt grammar. In -NcmPATH, m consumes PATH;
        # neither the whole cluster nor arg[2:] identifies the input correctly.
        values = {'magic-file': 'm', 'files-from': 'f', 'separator': 'F',
                  'exclude': 'e', 'exclude-quiet': 'e', 'parameter': 'P'}
        switches = {'help', 'version', 'uncompress', 'uncompress-noreport', 'brief',
                    'checking-printout', 'mime', 'mime-type', 'mime-encoding',
                    'extension', 'apple', 'keep-going', 'list', 'dereference',
                    'no-dereference', 'no-buffer', 'no-pad', 'print0',
                    'preserve-date', 'raw', 'special-files', 'no-sandbox',
                    'compile', 'debug', 'error'}

        def input_option(flag, value=None):
            if flag == 'f':
                # Even a public list can select protected targets, and custom
                # public magic can print their bytes. Do not open/expand lists.
                raise ValueError('file --files-from indirect input is unsupported by inspect')
            if flag == 'C':
                raise ValueError('file --compile is unsupported by read-only inspect')
            if flag == 'm':
                for path in value.split(':'):
                    if not path or path == '-':
                        raise ValueError('file magic input must be an explicit path, not stdin or empty')
                    self.check_content_path(base / path, recursive=True)
                    # libmagic can prefer the implicit compiled counterpart.
                    self.check_content_path(base / (path + '.mgc'), recursive=True)

        options = True
        rest = iter(argv[1:])
        for arg in rest:
            if options and arg == '--':
                options = False
            elif options and arg.startswith('--'):
                name, equals, value = arg[2:].partition('=')
                known = switches | values.keys()
                matches = [name] if name in known else [k for k in known if k.startswith(name)]
                if len(matches) != 1:
                    raise ValueError('unsupported or ambiguous file option')
                name = matches[0]
                flag = values.get(name, 'C' if name == 'compile' else '')
                if name in values:
                    if not equals:
                        value = next(rest, None)
                    if value is None:
                        raise ValueError('file option requires a value')
                elif equals:
                    raise ValueError('file option does not accept a value')
                input_option(flag, value)
            elif options and arg.startswith('-') and arg != '-':
                for i, flag in enumerate(arg[1:], 2):
                    if flag in 'fmMFeP':
                        value = arg[i:] or next(rest, None)
                        if value is None:
                            raise ValueError('file option requires a value')
                        input_option('m' if flag == 'M' else flag, value)
                        break
                    if flag not in '0bcdDEhiIklLnNprSsSvzZC':
                        raise ValueError('unsupported file option')
                    input_option(flag)
            else:
                if arg == '-':
                    raise ValueError('file stdin content is unsupported by inspect')
                self.check_content_path(base / arg)

    def check_inspect_paths(self, argv):
        # Content readers accept paths both as operands and as --option=path /
        # -fpath. Resolve relative operands in the command's effective directory.
        base = Path.cwd()
        if argv[0] == 'file':
            self.check_file_inputs(argv, base)
            return
        if argv[0] in {'md5sum', 'sha256sum', 'wc'}:
            # These modes open files named INSIDE an input, bypassing direct
            # operand checks. Checksums expose a guess/match oracle; wc can
            # echo a private list's contents as filenames in diagnostics.
            for arg in argv[1:]:
                if arg == '--':
                    break
                option = arg.partition('=')[0]
                indirect = (argv[0] == 'wc' and option.startswith('--') and
                            '--files0-from'.startswith(option))
                if argv[0] != 'wc':
                    indirect = ((option.startswith('--') and '--check'.startswith(option)) or
                                (arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:]))
                if indirect:
                    raise ValueError('%s indirect input mode is unsupported by inspect' % argv[0])
        if argv[0] == 'git':
            for i, arg in enumerate(argv[1:], 1):
                if arg == '-C' and i + 1 < len(argv):
                    base = (base / argv[i + 1]).resolve()
                elif arg.startswith('-C') and len(arg) > 2:
                    base = (base / arg[2:]).resolve()
            if '--no-index' not in argv:
                self.check_content_path(base, recursive=True)
        if argv[0] == 'grep':
            # Parse patterns separately: searching for '/' in a public file is
            # not a request to traverse root. -f (including clusters) is a read.
            positional, paths, pattern, options = [], [], False, True
            takes_value = {'--regexp', '--file', '--max-count', '--after-context',
                           '--before-context', '--context', '--directories', '--devices',
                           '--exclude', '--exclude-dir', '--exclude-from', '--include', '--label'}
            rest = iter(argv[1:])
            for arg in rest:
                if options and arg == '--':
                    options = False
                elif options and arg.startswith('--'):
                    option, equals, value = arg.partition('=')
                    # getopt permits unambiguous long-option abbreviations.
                    matches = [name for name in takes_value if name.startswith(option)]
                    if len(matches) == 1:
                        option = matches[0]
                        if not equals:
                            value = next(rest, '')
                        if option in {'--file', '--exclude-from'}:
                            paths.append(value)
                        pattern |= option in {'--regexp', '--file'}
                elif options and arg.startswith('-') and arg != '-':
                    for i, flag in enumerate(arg[1:], 2):
                        if flag in 'efmABCdD':
                            value = arg[i:] or next(rest, '')
                            if flag == 'f':
                                paths.append(value)
                            pattern |= flag in 'ef'
                            break
                else:
                    positional.append(arg)
            operands = positional if pattern else positional[1:]
            for path in paths:
                if path:
                    self.check_content_path(base / path)
            for path in operands or ['.']:
                self.check_content_path(base / path, recursive=True)
            return
        recursive = argv[0] in {'diff', 'git'}
        for arg in argv[1:]:
            candidates = [arg]
            if arg.startswith('--') and '=' in arg:
                candidates.append(arg.split('=', 1)[1])
            elif arg.startswith('-') and not arg.startswith('--') and len(arg) > 2:
                candidates.append(arg[2:])
            if argv[0] == 'git' and ':' in arg:
                candidates.append(arg.split(':', 1)[1])
            for candidate in candidates:
                if candidate:
                    self.check_content_path(base / candidate, recursive=recursive)

    def read_repo(self, name, limit=20000):
        self.check_content_path(self.repo / name)
        try:
            return (self.repo / name).read_text()[:limit]
        except OSError:
            return '(state mirror file %s not available)' % name

    # ---- L0 reads
    def op_overview(self, args):
        live = ''.join('\n\n## %s\n%s' % (p.name, self.read_repo(p.relative_to(self.repo), 3000))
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
        self.check_content_path(self.repo)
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
        self.check_content_path(path)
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
        self.check_inspect_paths(argv)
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
            self.check_content_path(path)  # the approval diff reads old content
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
        # Keep command/file secrets out of the durable WeCom spool. The approval
        # code itself must reach the owner; sensitive=True redacts terminal archives.
        from adapters.notify.factory import is_wecom
        approval_summary = self.scrub(summary) if is_wecom(self.notifier) else summary
        text = ('【维修利亚的秘秘 · 待批准】%s\n审批码 %s （10 分钟内有效，只能用一次）\n'
                '同意就把这 6 位数字发给我；不同意就不用理会。' % (approval_summary, code))
        try:
            queued = self.notifier and self.notifier.send_markdown(
                text, to='owner', dedupe_key=None, sensitive=True)
        except Exception:
            queued = False
        if not queued:
            raise ValueError('approval channel unavailable: cannot notify the owner, so nothing will run')
        with self.lock:
            self.pending[pid] = {'action': action, 'params': params, 'summary': summary, 'code': code,
                                 'expires': self.clock() + APPROVAL_SECONDS, 'tries': 0}
        return {'pending_id': pid, 'status': 'awaiting_approval',
                'note': '审批码只发往用户的私聊，你拿不到；等用户把码发回来再调用 confirm_action。'}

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



def last_state_change(repo=STATE_REPO):
    """Time of the newest configuration commit (state/, not chats/ or live/), or None."""
    r = subprocess.run(['git', '-C', str(repo), 'log', '-1', '--format=%cI', '--', 'state/'],
                       capture_output=True, text=True)
    try:
        return datetime.datetime.fromisoformat(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    except ValueError:
        return None


def notify_alert(notifier, card):
    # Preserve the old alert channel's failure isolation: an unavailable
    # transport must not terminate the daemon's background alert thread.
    try:return _notify_alert(notifier, card)
    except Exception:return False


def _notify_alert(notifier, card):
    from adapters.notify.factory import is_wecom
    if not is_wecom(notifier):
        return notifier.send_card(card, to='owner')
    texts = []
    def visit(node):
        if isinstance(node, dict):
            if node.get('tag') in ('markdown','plain_text','lark_md'):
                texts.append(node.get('content',''))
            else:
                for child in node.values(): visit(child)
        elif isinstance(node, list):
            for child in node: visit(child)
    visit(card)
    return notifier.send_markdown('\n'.join(texts)[:4000], to='owner')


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
                notify_alert(notifier, card)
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
    from adapters.notify.factory import get_notifier
    try:
        notifier = get_notifier(source='sre-agent')
    except Exception:
        # L0 stays available; approval requests fail closed without a channel.
        notifier = None
        print('notification channel unavailable; approval writes disabled', file=sys.stderr)
    threading.Thread(target=alert_loop, args=(notifier,), daemon=True).start()
    serve(Ops(notifier=notifier))


if __name__ == '__main__':
    main()
