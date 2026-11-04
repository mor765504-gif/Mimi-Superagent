"""Self-contained bounded HTTP/P5 abrupt journey; only owned temporary groups.

The focused stdlib HTTP deadline and assertions retain the original dualhost
journey semantics. No historical checkout or helper is required at runtime.
Run with a dependency-equipped Python; optional UI26_PYTHON/UI26_NODE/CHROME_BIN
select fixture executables, and UI26_EVIDENCE_DIR selects sanitized output.
"""
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler, HTTPHandler
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[4]
BASE = '/api/features/mimi_tasks'


class Halt(Exception):
    pass


def check_stop():
    paths = [Path.home()/'.control-plane/failover/STOP_REQUESTED',
             ROOT/'control/STOP_REQUESTED', ROOT/'STOP_REQUESTED',
             ROOT.parents[1]/'control/STOP_REQUESTED']
    if os.environ.get('UI26_STOP_FILE'):
        paths.append(Path(os.environ['UI26_STOP_FILE']))
    if any(p.exists() for p in paths):
        raise Halt('stop_requested')


def require(condition, code='acceptance_check_failed'):
    if not condition:
        raise AssertionError(code)


def evidence_directory():
    directory = Path(os.environ.get('UI26_EVIDENCE_DIR', ROOT/'.local')).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HeaderBudget(HTTPHandler):
    """Own only this request socket; absolute deadline interrupts header drip."""
    def __init__(self, deadline):
        super().__init__()
        self.deadline = deadline
        self.timer = None
        self.socket = None

    def http_open(self, request):
        budget = self
        class Connection(http.client.HTTPConnection):
            def connect(self):
                super().connect()
                budget.socket = self.sock
                remaining = budget.deadline-time.monotonic()
                if remaining <= 0:
                    budget.expire()
                    raise TimeoutError('absolute_header_deadline')
                budget.timer = threading.Timer(remaining, budget.expire)
                budget.timer.daemon = True
                budget.timer.start()
        return self.do_open(Connection, request)

    def expire(self):
        try:
            if self.socket is not None:
                self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        if self.timer is not None:
            self.timer.cancel()


class Client:
    http_budget_seconds = 5

    def __init__(self, url, cookie):
        u = urlsplit(url)
        if u.scheme != 'http' or u.hostname not in ('localhost', '127.0.0.1') or not u.port or u.path not in ('', '/') or u.query or u.fragment or u.username:
            raise ValueError('loopback_http_origin_required')
        self.url, self.cookie = url.rstrip('/'), cookie

    def request(self, path, body=None, auth=True, headers=None):
        check_stop()
        if not path.startswith('/') or path.startswith('//'):
            raise ValueError('relative_local_path_required')
        data = None if body is None else json.dumps(body).encode()
        h = {'Content-Type': 'application/json', 'Origin': self.url}
        if auth:
            h['Cookie'] = self.cookie
        h.update(headers or {})
        req = Request(self.url+path, data=data, headers=h)
        started = time.monotonic()
        end = started+self.http_budget_seconds
        budget = HeaderBudget(end)
        opener = build_opener(ProxyHandler({}), NoRedirect(), budget)
        owner = None
        try:
            try:
                response = opener.open(req, timeout=max(.001,end-started))
            except HTTPError as error:
                owner = error
                response = owner.fp
            with response:
                chunks, size = [], 0
                while True:
                    if response.isclosed():
                        break
                    remaining = end-time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('absolute_http_deadline')
                    response.fp.raw._sock.settimeout(remaining)
                    chunk = response.read1(min(65536, 4*1024*1024+1-size))
                    if not chunk:
                        break
                    chunks.append(chunk); size += len(chunk)
                    if size > 4*1024*1024:
                        raise ValueError('response_size_limit')
                require(time.monotonic() < end, 'http_absolute_deadline_exceeded')
                raw = b''.join(chunks)
                value = json.loads(raw) if 'json' in response.headers.get('Content-Type', '') else None
                return response.status, value, (time.monotonic()-started)*1000
        finally:
            budget.close()
            if owner is not None:
                owner.close()

    def ok(self, path, body=None):
        status, value, _ = self.request(path, body)
        require(200 <= status < 300, 'unexpected_http_'+str(status))
        return value


class TaskJourney:
    def __init__(self):
        self.id = 'bounded-recovery'
        self.tasks = {}

    def create(self, key):
        payload = dict(title='Dualhost '+key, request_key=key)
        first = self.client.ok(BASE+'/commands/record_task', payload)
        again = self.client.ok(BASE+'/commands/record_task', payload)
        require(first['task']['task_id']==again['task']['task_id'] and again['applied'] is False)
        self.tasks[key] = first['task']['task_id']
        return first['task']

    def mutations(self):
        task = self.create(self.id+'-durable')
        payload = dict(task_id=task['task_id'], expected_version=task['version'], request_key=self.id+'-complete')
        first = self.client.ok(BASE+'/commands/complete_task', payload)
        again = self.client.ok(BASE+'/commands/complete_task', payload)
        require(first['applied'] and not again['applied'] and again['reason']=='already_recorded')
        stale = self.client.ok(BASE+'/commands/reopen_task', dict(payload, request_key=self.id+'-stale'))
        require(not stale['applied'] and stale['reason']=='version_conflict')
        self.complete = payload
        return dict(create_replay='same_task', completion_replay='already_recorded', stale_version='version_conflict')

    def readback(self):
        items = self.client.ok(BASE+'/items')['items']
        ids = [r['original_id'] for r in items]
        for task in self.tasks.values():
            require(ids.count(task)==1)
        again = self.client.ok(BASE+'/commands/complete_task', self.complete)
        require(not again['applied'] and again['reason']=='already_recorded' and again['task']['status']=='done')
        for key, tid in self.tasks.items():
            replay = self.client.ok(BASE+'/commands/record_task',dict(title='Dualhost '+key,request_key=key))
            require(not replay['applied'] and replay['task']['task_id']==tid)
        return dict(unique_owned_tasks=len(self.tasks), completion_receipt='durable', create_request_keys='durable')


class OwnedHost:
    def __init__(self, args, state):
        self.args, self.state, self.proc = args, state, None
        self.port = None
        self.cookie = None
        self.terminated = True

    def start(self):
        check_stop()
        if self.proc is not None:
            raise ValueError('already_owned_process')
        for port in ([self.args.port] if self.args.port else range(18260, 18270)):
            with socket.socket() as probe:
                try:
                    probe.bind(('127.0.0.1', port))
                except OSError:
                    continue
            self.port = port
            break
        else:
            raise Halt('no_free_test_port')
        a = self.args
        command = [a.python, '-B', str(a.frontend_root/'tools/run-ui26.py'), '--python', a.python,
                   '--backend', str(a.backend_root), '--state-root', str(self.state),
                   '--factory', str(a.frontend_root/'tests/integration/ui26/isolated_host.py'), '--test-config', '--port', str(self.port)]
        env = {k: os.environ[k] for k in ('PATH', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR') if k in os.environ}
        env.update(HOME=str(self.state/'home'), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
        self.state.mkdir(mode=0o700, exist_ok=True)
        # Raw host output stays private with owned state, never in deliverable reports.
        self.log = open(self.state.parent/'host-private.log', 'ab', buffering=0)
        self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
                                     start_new_session=True, env=env)
        self.terminated = False
        try:
            os.setpriority(os.PRIO_PROCESS, self.proc.pid, 10)
        except (OSError, AttributeError):
            pass
        deadline = time.monotonic()+35
        probes = 0
        while time.monotonic() < deadline and probes < 50:
            check_stop()
            if self.proc.poll() is not None:
                raise RuntimeError('owned_host_startup_failed')
            token = self.state/'browser-session-token'
            if token.exists():
                self.cookie = 'ui26_test_session='+token.read_text().strip()
                client = Client('http://127.0.0.1:'+str(self.port), self.cookie)
                try:
                    probes += 1
                    context = client.ok('/api/context')
                    if context['auth']['authenticated']:
                        return client
                except (OSError, AssertionError, ValueError):
                    pass
            time.sleep(.1)
        raise TimeoutError('owned_host_startup_timeout')

    def stop(self, abrupt=False):
        if self.proc is None:
            return
        proc = self.proc
        was_running = proc.poll() is None
        self.last_stop = dict(signal='SIGKILL' if abrupt else 'SIGINT',
                              signal_monotonic=time.monotonic(), signal_sent=False)
        # Only a process group created with start_new_session in this object.
        try:
            os.killpg(proc.pid, signal.SIGKILL if abrupt else signal.SIGINT)
            self.last_stop['signal_sent'] = True
        except ProcessLookupError:
            pass
        escalated = False
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            escalated = True
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        # Signal only our new session's group, and retain ownership until disappearance.
        deadline = time.monotonic()+3
        sent = False
        while True:
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                break
            if not sent:
                os.killpg(proc.pid, signal.SIGKILL)
                escalated = True
                sent = True
            if time.monotonic() >= deadline:
                raise RuntimeError('owned_group_disappearance_unconfirmed')
            time.sleep(.05)
        self.terminated = True
        self.last_stop.update(returncode=proc.returncode,
                              group_gone_monotonic=time.monotonic(),group_disappearance_confirmed=True)
        self.proc = None
        self.log.close()
        if not abrupt and (escalated or (was_running and proc.returncode != 0)):
            raise RuntimeError('graceful_cleanup_failed')


def main():
    root = ROOT
    output = evidence_directory()
    args = SimpleNamespace(frontend_root=root/'frontend', backend_root=root/'backend', port=None,
                           python=os.environ.get('UI26_PYTHON', sys.executable))
    result = {'scope':'isolated UI + Store/CoreServiceHost + P5; external protocols synthetic'}
    with tempfile.TemporaryDirectory(prefix='u26-abrupt-', dir='/tmp') as directory:
        state = Path(directory).resolve()/'state'
        host = OwnedHost(args, state)
        run = TaskJourney()
        try:
            run.client = host.start()
            run.host = host
            result['mutations'] = run.mutations()
            old_inode = (state/'control/c.sock').lstat().st_ino
            old_cookie = run.client.cookie
            host.stop(abrupt=True)
            result['kill'] = host.last_stop
            assert host.last_stop['returncode'] == -signal.SIGKILL
            assert (state/'control/c.sock').lstat().st_ino == old_inode
            result['stale_socket_observed_after_group_gone'] = True
            run.client = host.start()
            assert run.client.request(BASE+'/items', headers={'Cookie':old_cookie})[0] == 401
            result['old_cookie_status'] = 401
            result['readback'] = run.readback()
            result['context_authenticated'] = run.client.ok('/api/context')['auth']['authenticated']
            # Real Chrome waits for actual application readiness and loaded task UI.
            browser = subprocess.run([os.environ.get('UI26_NODE', 'node'), str(Path(__file__).with_name('abrupt-browser.mjs')),
                run.client.url, str(state/'browser-session-token'), str(output/'ui-abrupt-portable-browser.png')],
                capture_output=True, text=True, timeout=45, env={k: os.environ[k] for k in
                    ('PATH','LANG','LC_ALL','TZ','TMPDIR','CHROME_BIN') if k in os.environ})
            if browser.returncode:
                raise RuntimeError('browser_failed: '+browser.stderr[-2500:])
            result['browser'] = json.loads(browser.stdout)
            host.stop()
            result['cleanup'] = host.last_stop
            assert not (state/'control/c.sock').exists()
            result['socket_removed_after_graceful_stop'] = True
        finally:
            if host.proc is not None:
                host.stop(abrupt=True)
        result['status'] = 'PASS'
    result['temporary_namespace_removed'] = not Path(directory).exists()
    (output/'ui-abrupt-portable-journey.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result, indent=2))

if __name__ == '__main__': main()
