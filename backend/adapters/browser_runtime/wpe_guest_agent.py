"""Private stdio WPE agent; executable source shipped by lima_webdriver.

Only fixed browser operations cross stdio. WebDriver routes, session IDs, scripts,
profiles, executable paths and diagnostics are never caller-supplied or returned.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import fcntl
import ipaddress
import json
import locale
import math
import os
from pathlib import Path
import queue
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_PACKET = 2_000_000
REDACTED = '[REDACTED]'


def safe_text(value):
    value = str(value or '')[:512]
    value = re.sub(r'(?i)(bearer\s+)[\w.\-]+', r'\1[REDACTED]', value)
    value = re.sub(r'(?i)((?:password|passwd|secret|token|api[_-]?key|otp|pin|cvv|authorization)\s*[=:]\s*)\S+', r'\1[REDACTED]', value)
    value = re.sub(r'\b(?:sk-|ghp_|github_pat_)[A-Za-z0-9_\-]+', REDACTED, value)
    value = re.sub(r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', REDACTED, value)
    value = re.sub(r'\b(?:\d[ -]?){12,19}\b', REDACTED, value)
    return value


def safe_url(value):
    try:
        url = urllib.parse.urlsplit(value)
        if url.scheme == 'about' and url.path == 'blank':
            return 'about:blank'
        if url.scheme not in ('http', 'https'):
            return '[REDACTED URL]'
        host = url.hostname or ''
        if ':' in host:
            host = '[' + host + ']'
        if url.port:
            host += ':' + str(url.port)
        return safe_text(urllib.parse.urlunsplit((url.scheme, host, url.path, '', '')))
    except Exception:
        return '[REDACTED URL]'


def _is_non_loopback_http_url(value):
    if not isinstance(value, str) or not value or any(c in value for c in '\r\n\x00'):
        return False
    try:
        url = urllib.parse.urlsplit(value)
    except Exception:
        return False
    if url.scheme not in ('http', 'https'):
        return False
    host = (url.hostname or '').lower().rstrip('.')
    if not host or host == 'localhost' or host.endswith('.localhost'):
        return False
    try:
        ip = ipaddress.ip_address(host)
        ip = getattr(ip, 'ipv4_mapped', None) or ip
        if ip.is_loopback or ip.is_unspecified or ip.is_link_local:
            return False
    except ValueError:
        if re.fullmatch(r'[0-9.:]+', host):
            return False
    return True


# Values never enter the semantic observation, even for unmarked inputs. The
# cloned label removes form/contenteditable descendants before reading text.
OBSERVE_SCRIPT = r"""
return (() => {
 const out = [];
 const sensitive = /password|passwd|secret|token|api.?key|credential|otp|totp|passcode|\bpin\b|cvv|cvc|card.?number/i;
 const privateValues = Array.from(document.querySelectorAll('input,textarea,select,[contenteditable]'))
   .map(n => n.value || n.textContent || '').filter(Boolean);
 const selector = 'input,textarea,select,button,a,[role],[contenteditable],h1,h2,h3,label,p,output,li,td,th';
 for (const el of document.querySelectorAll(selector)) {
   if (out.length >= 500) break;
   const r = el.getBoundingClientRect();
   if (!r.width || !r.height || r.bottom < 0 || r.right < 0 || r.top >= innerHeight || r.left >= innerWidth || getComputedStyle(el).visibility === 'hidden') continue;
   const form = el.matches('input,textarea,select,[contenteditable]');
   let secret = el.matches('input[type=password]');
   for (let p = el; p && p !== document.body; p = p.parentElement) {
     if (sensitive.test([p.id,p.getAttribute('name'),p.getAttribute('autocomplete'),p.getAttribute('aria-label')].join(' '))) secret = true;
   }
   const copy = el.cloneNode(true);
   copy.querySelectorAll('input,textarea,select,[contenteditable],script,style,[hidden]').forEach(n => n.remove());
   let label = form ? '' : (copy.getAttribute('aria-label') || copy.textContent || '').trim().slice(0,512);
   for (const value of privateValues) label = label.split(value).join('[REDACTED]');
   if (secret) label = '[REDACTED]';
   const declaredRole = el.getAttribute('role');
   const role = /^(button|link|checkbox|radio|textbox|combobox|listbox|option|heading|menuitem|tab|slider|switch)$/.test(declaredRole || '') ? declaredRole :
     ({INPUT:'entry',TEXTAREA:'entry',SELECT:'combo box',BUTTON:'button',A:'link'}[el.tagName] || 'text');
   out.push({role, name:label, value:form ? '[REDACTED]' : null, sensitive:secret || form, redacted:secret || form,
     bounds:[Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height)],
     enabled:!el.disabled, focused:document.activeElement === el});
 }
 return {elements:out, title:'[REDACTED]', url:location.href};
})();
"""


SETTLE_SCRIPT = """
const tok = arguments[0];
if (window.__mimiSettledToken === tok) return true;
if (window.__mimiPendingToken !== tok) {
  window.__mimiPendingToken = tok;
  if (document.readyState === 'complete') {
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => requestAnimationFrame(() => { window.__mimiSettledToken = tok; }));
    } else {
      window.__mimiSettledToken = tok;
    }
  } else {
    window.__mimiPendingToken = null;
  }
}
return window.__mimiSettledToken === tok;
"""


class Unsupported(Exception):
    pass


class InputRejected(Unsupported):
    """Known unsupported input, raised only before any WebDriver I/O."""


def key_actions(name):
    """Compile a bounded key chord to W3C actions; never execute caller text."""
    keys = {'Enter': '\ue007', 'Return': '\ue006', 'Tab': '\ue004', 'Backspace': '\ue003',
            'Escape': '\ue00c', 'Delete': '\ue017', 'ArrowLeft': '\ue012', 'ArrowRight': '\ue014',
            'ArrowUp': '\ue013', 'ArrowDown': '\ue015', 'Home': '\ue011', 'End': '\ue010',
            'PageUp': '\ue00e', 'PageDown': '\ue00f', 'Space': ' ', 'Plus': '+'}
    modifiers = {'Control': '\ue009', 'Ctrl': '\ue009', 'Shift': '\ue008',
                 'Alt': '\ue00a', 'Option': '\ue00a', 'Meta': '\ue03d',
                 'Command': '\ue03d', 'Cmd': '\ue03d'}
    if not isinstance(name, str) or not name or len(name) > 128:
        raise InputRejected()
    # A literal '+' remains a single key; chords can spell it as Control+Plus.
    parts = name.split('+') if len(name) > 1 else [name]
    held = []
    for part in parts[:-1]:
        modifier = modifiers.get(part)
        if modifier is None or modifier in held:
            raise InputRejected()
        held.append(modifier)
    key = keys.get(parts[-1]) or modifiers.get(parts[-1])
    if key is None and len(parts[-1]) == 1 and parts[-1].isprintable():
        key = parts[-1]
    if key is None or key in held:
        raise InputRejected()
    # Letter case must not imply Shift for Control+A (select all).
    if held and len(key) == 1 and key.isascii() and key.isalpha():
        key = key.lower()
    pressed = held + [key]
    return ([{'type': 'keyDown', 'value': value} for value in pressed]
            + [{'type': 'keyUp', 'value': value} for value in reversed(pressed)])


def driver_loopback_ports(proc_dir):
    """Find IPv4 loopback listeners belonging to this WebDriver process."""
    sockets = set()
    for fd in (proc_dir / 'fd').iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue  # A connection may have closed since the directory read.
        if target.startswith('socket:['):
            sockets.add(target)
    ports = []
    with (proc_dir / 'net' / 'tcp').open() as table:
        next(table)
        for line in table:
            fields = line.split()
            address, port = fields[1].split(':')
            if address == '0100007F' and fields[3] == '0A' and f'socket:[{fields[9]}]' in sockets:
                ports.append(int(port, 16))
    return ports


@contextmanager
def browser_launch_lock(directory='/tmp'):
    """Fence WebKit's internal inspector port allocation through session creation."""
    uid = os.geteuid()
    path = Path(directory) / f'mimi-wpe-launch-{uid}.lock'
    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'rb+') as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
            raise RuntimeError('invalid WPE launch lock')
        deadline = time.monotonic() + 15
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('WPE launch lock timeout') from None
                time.sleep(.05)
        yield


class GuestAgent:
    def __init__(self):
        self.temp = None
        self.driver = None
        self.endpoint = None
        self.session = None
        self.viewport = None
        self.window = None
        self.prepared = False
        self.navigation_url = None
        self.launching_driver = False
        self.stop_requested = False
        # Explicitly bypass all proxy env variables, including lowercase variants.
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, route, data=None, *, timeout=25):
        body = None if data is None else json.dumps(data).encode()
        req = urllib.request.Request(self.endpoint + route, data=body, method=method,
                                     headers={'Content-Type': 'application/json'})
        try:
            with self.http.open(req, timeout=timeout) as response:
                raw = response.read(24 * 1024 * 1024 + 1)
                if len(raw) > 24 * 1024 * 1024:
                    raise RuntimeError('response limit')
                value = json.loads(raw)['value']
        except urllib.error.HTTPError as exc:
            # Read only the error *code*, never propagate a message/stacktrace.
            try:
                code = json.loads(exc.read(65536)).get('value', {}).get('error')
            except Exception:
                code = None
            finally:
                exc.close()
            if code in ('unknown command', 'unsupported operation'):
                raise Unsupported() from None
            raise RuntimeError('webdriver operation failed') from None
        if isinstance(value, dict) and value.get('error'):
            raise RuntimeError('webdriver operation failed')
        return value

    def session_request(self, method, route, data=None):
        if not self.session:
            raise RuntimeError('session missing')
        return self.request(method, '/session/' + self.session + route, data)

    def start_driver(self, driver, env, root):
        # The kernel chooses the port as WebDriver binds it. Probe only ports
        # owned by this child, since WebDriver may also start a BiDi listener.
        self.launching_driver = True
        try:
            self.driver = subprocess.Popen([driver, '--host=127.0.0.1', '--port=0'],
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, env=env, cwd=root,
                                           start_new_session=True)
        finally:
            self.launching_driver = False
        if self.stop_requested:
            raise SystemExit(1)
        proc_dir = Path('/proc') / str(self.driver.pid)
        deadline = time.monotonic() + 8
        while self.driver.poll() is None and time.monotonic() < deadline:
            try:
                ports = driver_loopback_ports(proc_dir)
            except FileNotFoundError:
                break  # The process exited while /proc was being read.
            for port in ports:
                self.endpoint = f'http://127.0.0.1:{port}'
                try:
                    status = self.request('GET', '/status', timeout=.25)
                except (OSError, ValueError, KeyError, Unsupported, RuntimeError):
                    continue
                if isinstance(status, dict) and status.get('ready') is True and self.driver.poll() is None:
                    return
            self.endpoint = None
            time.sleep(.05)
        raise RuntimeError('webdriver startup unconfirmed')

    def prepare(self, viewport):
        if self.prepared or self.temp is not None or os.geteuid() == 0:
            raise RuntimeError('unprivileged fresh session required')
        if not isinstance(viewport, dict) or set(viewport) != {'width', 'height'} or any(type(v) is not int or not 1 <= v <= 8192 for v in viewport.values()):
            raise ValueError('viewport')
        packages = subprocess.run(
            ['/usr/bin/dpkg-query', '-W', '-f=${Package}=${Version}\n',
             'libwpewebkit-2.0-1', 'wpewebkit-webdriver'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=5, check=True, text=True,
            env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
        versions = dict(line.split('=', 1) for line in packages.stdout.splitlines() if '=' in line)
        version = versions.get('libwpewebkit-2.0-1', '')
        driver_version = versions.get('wpewebkit-webdriver', '')
        # Keep the tested target series fixed; reject old and unqualified new APIs.
        if not re.fullmatch(r'(?:\d+:)?2\.(?:54|56|58)\.\d+[^\s]*', version) or driver_version != version:
            raise RuntimeError('unsupported package versions')
        files = subprocess.run(['/usr/bin/dpkg-query', '-L', 'libwpewebkit-2.0-1'],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=5, check=True, text=True)
        candidates = [p for p in files.stdout.splitlines()
                      if p.startswith('/usr/') and p.endswith('/MiniBrowser') and os.access(p, os.X_OK)]
        browser = next(iter(candidates), None)
        if not browser:
            # Some distributions split MiniBrowser into a separate package.
            browser = next((p for p in ('/usr/lib/aarch64-linux-gnu/wpe-webkit-2.0/MiniBrowser',
                                       '/usr/lib/x86_64-linux-gnu/wpe-webkit-2.0/MiniBrowser',
                                       '/usr/bin/MiniBrowser') if os.access(p, os.X_OK)), None)
        driver = '/usr/bin/WPEWebDriver'
        if not browser or not os.access(driver, os.X_OK):
            raise RuntimeError('native binaries missing')
        self.temp = tempfile.TemporaryDirectory(prefix='mimi-wpe-', dir='/tmp')
        root = Path(self.temp.name)
        selected_locale = 'C.UTF-8'
        try:
            prior_locale = locale.setlocale(locale.LC_CTYPE)
            try:
                locale.setlocale(locale.LC_CTYPE, 'zh_CN.UTF-8')
                selected_locale = 'zh_CN.UTF-8'
            except locale.Error:
                selected_locale = 'C.UTF-8'
            finally:
                try:
                    locale.setlocale(locale.LC_CTYPE, prior_locale)
                except locale.Error:
                    pass
        except Exception:
            selected_locale = 'C.UTF-8'
        env = {'PATH': '/usr/bin:/bin', 'LANG': selected_locale, 'LC_ALL': selected_locale,
               'HOME': str(root / 'home'),
               'XDG_CONFIG_HOME': str(root / 'config'), 'XDG_DATA_HOME': str(root / 'data'),
               'XDG_CACHE_HOME': str(root / 'cache'), 'XDG_RUNTIME_DIR': str(root / 'run'),
               'TMPDIR': str(root / 'tmp'), 'GSETTINGS_BACKEND': 'memory',
               'WPE_DISPLAY': 'headless', 'LIBGL_ALWAYS_SOFTWARE': '1'}
        for name in ('home', 'config', 'data', 'cache', 'run', 'tmp', 'profile'):
            (root / name).mkdir(mode=0o700)
        self.start_driver(driver, env, root)
        with browser_launch_lock():
            created = self.request('POST', '/session', {'capabilities': {'alwaysMatch': {
                'browserName': 'MiniBrowser', 'acceptInsecureCerts': False,
                'proxy': {'proxyType': 'direct'},
                'wpe:browserOptions': {'binary': browser,
                    'args': ['--headless', '--automation', '--size=' + str(viewport['width']) + 'x' + str(viewport['height']),
                             '--profile-dir=' + str(root / 'profile')]}}}})
        sid = created.get('sessionId')
        if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', sid):
            raise RuntimeError('invalid session')
        self.session = sid
        self.session_request('POST', '/timeouts', {'script': 10000, 'pageLoad': 20000, 'implicit': 0})
        self.window = self.session_request('GET', '/window')
        self.viewport = dict(viewport)
        self.prepared = True
        # Product readiness includes a real screenshot, not just package presence.
        self.screenshot()
        return {'engine_family': 'wpe-webkit', 'wpe_version': version, 'wpe_platform': 'headless',
                'atspi_available': False, 'observation_source': 'webdriver-dom', 'gpu_accel': False,
                'cdp_enabled': False, 'window_id': self.window, 'packages': versions}

    def screenshot(self):
        encoded = self.session_request('GET', '/screenshot')
        if not isinstance(encoded, str) or not base64.b64decode(encoded, validate=True).startswith(b'\x89PNG\r\n\x1a\n'):
            raise RuntimeError('screenshot unavailable')
        return encoded

    def info(self):
        return {'window_id': self.session_request('GET', '/window'),
                'url': safe_url(self.session_request('GET', '/url')), 'title': REDACTED,
                'viewport': dict(self.viewport), 'wpe_platform': 'headless'}

    def xy(self, x, y):
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (x, y)):
            raise ValueError('coordinates')
        if not (0 <= x < self.viewport['width'] and 0 <= y < self.viewport['height']):
            raise ValueError('coordinates')
        return {'type': 'pointerMove', 'origin': 'viewport', 'x': round(x), 'y': round(y), 'duration': 0}

    def pointer(self, actions):
        self.session_request('POST', '/actions', {'actions': [
            {'type': 'pointer', 'id': 'mimi-pointer', 'parameters': {'pointerType': 'mouse'}, 'actions': actions}]})

    def dispatch(self, op, params):
        if not isinstance(params, dict):
            raise ValueError('params')
        if op == 'prepare':
            return self.prepare(**params)
        if not self.prepared:
            raise RuntimeError('not prepared')
        if op == 'navigate':
            if set(params) != {'url'} or not isinstance(params['url'], str) or len(params['url']) > 1_000_000:
                raise ValueError('url')
            url = urllib.parse.urlsplit(params['url'])
            if url.scheme not in ('http', 'https') and params['url'] != 'about:blank':
                raise ValueError('unsupported navigation scheme')
            if url.username or url.password or any(c in params['url'] for c in '\r\n\x00'):
                raise ValueError('url')
            # Never navigate to a guest-local automation endpoint (including a
            # sibling session). Product ingress must use a non-loopback origin.
            host = (url.hostname or '').lower().rstrip('.')
            if host == 'localhost' or host.endswith('.localhost'):
                raise ValueError('local automation origin forbidden')
            try:
                if ipaddress.ip_address(host).is_loopback or ipaddress.ip_address(host).is_unspecified:
                    raise ValueError('local automation origin forbidden')
            except ValueError:
                if host and re.fullmatch(r'[0-9.:]+', host):
                    raise
            if host:
                for entry in socket.getaddrinfo(host, url.port or (443 if url.scheme == 'https' else 80), type=socket.SOCK_STREAM):
                    address = ipaddress.ip_address(entry[4][0])
                    if address.is_loopback or address.is_unspecified:
                        raise ValueError('local automation origin forbidden')
            self.session_request('POST', '/url', {'url': params['url']})
            self.navigation_url = params['url']
            if params['url'] != 'about:blank':
                token = time.monotonic_ns()
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    try:
                        settled = self.session_request('POST', '/execute/sync', {'script': SETTLE_SCRIPT, 'args': [token]})
                    except Exception:
                        break
                    if settled is True or settled is None:
                        break
                    time.sleep(0.08)
            return self.info()
        if op in ('screenshot', 'current_url', 'window_info', 'observe_tree') and params:
            raise ValueError('unexpected params')
        if op == 'screenshot':
            return self.screenshot()
        if op == 'current_url':
            actual = self.session_request('GET', '/url')
            expected = self.navigation_url
            if expected:
                parsed = urllib.parse.urlsplit(expected)
                if parsed.scheme in ('http', 'https') and not parsed.path:
                    expected = parsed._replace(path='/').geturl()
            return {
                'url': safe_url(actual),
                'matches_requested': actual == expected,
                'same_site_redirect': _is_non_loopback_http_url(actual),
            }
        if op == 'window_info':
            return self.info()
        if op == 'observe_tree':
            observed = self.session_request('POST', '/execute/sync', {'script': OBSERVE_SCRIPT, 'args': []})
            # Whitelist fields; no page source, attributes, IDs or arbitrary result keys.
            elements = []
            for node in observed['elements'][:500]:
                elements.append({'role': safe_text(node['role']), 'name': safe_text(node['name']),
                                 'value': REDACTED if node.get('value') is not None else None,
                                 'sensitive': bool(node['sensitive']), 'redacted': bool(node['redacted']),
                                 'bounds': [int(v) for v in node['bounds']],
                                 'enabled': bool(node['enabled']), 'focused': bool(node['focused'])})
            return {'url': safe_url(observed['url']), 'title': REDACTED, 'elements': elements,
                    'atspi_available': False, 'observation_source': 'webdriver-dom'}
        if op in ('click', 'move', 'mouse_down', 'mouse_up'):
            allowed = {'x', 'y', 'button'} if op.startswith('mouse_') else {'x', 'y'}
            if set(params) - allowed or not {'x', 'y'} <= set(params):
                raise ValueError('coordinates')
            move = self.xy(params['x'], params['y'])
            button = {'left': 0, 'middle': 1, 'right': 2}.get(params.get('button', 'left'))
            if button is None:
                raise Unsupported()
            actions = [move]
            if op in ('click', 'mouse_down'):
                actions.append({'type': 'pointerDown', 'button': button})
            if op in ('click', 'mouse_up'):
                actions.append({'type': 'pointerUp', 'button': button})
            self.pointer(actions)
            return {'confirmed': True, 'executed_xy': [move['x'], move['y']]}
        if op == 'drag':
            if set(params) != {'x1', 'y1', 'x2', 'y2'}:
                raise ValueError('coordinates')
            start, end = self.xy(params['x1'], params['y1']), self.xy(params['x2'], params['y2'])
            end['duration'] = 250
            self.pointer([start, {'type': 'pointerDown', 'button': 0}, end, {'type': 'pointerUp', 'button': 0}])
            return {'confirmed': True, 'executed_start': [start['x'], start['y']],
                    'executed_end': [end['x'], end['y']]}
        if op in ('key', 'type_text'):
            if set(params) != {('key' if op == 'key' else 'text')}:
                raise ValueError('key')
            if op == 'key':
                actions = key_actions(params['key'])
                typed_len = 1
            else:
                text = params['text']
                if not isinstance(text, str) or len(text) > 100_000 or '\x00' in text:
                    raise ValueError('text')
                actions = []
                for char in text:
                    actions.extend([{'type': 'keyDown', 'value': char}, {'type': 'keyUp', 'value': char}])
                typed_len = len(text)
            self.session_request('POST', '/actions', {'actions': [{'type': 'key', 'id': 'mimi-key', 'actions': actions}]})
            return {'confirmed': True, 'typed_len': typed_len}
        if op == 'scroll':
            if set(params) != {'dx', 'dy'} or any(type(v) is not int or abs(v) > 1_000_000 for v in params.values()):
                raise ValueError('scroll')
            self.session_request('POST', '/actions', {'actions': [{'type': 'wheel', 'id': 'mimi-wheel',
                'actions': [{'type': 'scroll', 'origin': 'viewport', 'x': 0, 'y': 0,
                             'deltaX': params['dx'], 'deltaY': params['dy'], 'duration': 100}]}]})
            return {'confirmed': True}
        raise Unsupported()

    def close(self):
        # Kill only this child's process group, including browser descendants;
        # no global pkill, profile removal, VM mutation or attach/reuse.
        if self.driver is not None:
            if self.session and self.endpoint and self.driver.poll() is None:
                try:
                    self.request('DELETE', '/session/' + self.session, timeout=1)
                except Exception:
                    pass  # Group teardown still runs if WebDriver is unavailable.
            try:
                os.killpg(self.driver.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.driver.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(self.driver.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.driver.wait(timeout=2)
            self.driver = None
        self.endpoint = None
        self.session = None
        self.navigation_url = None
        self.prepared = False
        if self.temp is not None:
            self.temp.cleanup()
            self.temp = None


def main():
    agent = GuestAgent()
    inbox = queue.Queue(maxsize=4)

    def stop(_signum, _frame):
        if not agent.stop_requested:
            agent.stop_requested = True
            if not agent.launching_driver:
                raise SystemExit(1)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
        signal.signal(sig, stop)

    def reader():
        try:
            while True:
                line = sys.stdin.buffer.readline(MAX_PACKET + 1)
                if not line or len(line) > MAX_PACKET:
                    break
                inbox.put_nowait(line)
        except queue.Full:
            pass  # A peer flooding the single-request channel is disconnected.
        finally:
            # EOF interrupts a blocked HTTP request as well as an idle session.
            os.kill(os.getpid(), signal.SIGTERM)

    try:
        threading.Thread(target=reader, daemon=True).start()
        while True:
            line = inbox.get()
            ident = None
            try:
                signal.alarm(40)
                message = json.loads(line)
                ident = message['id']
                if type(ident) is not int or set(message) != {'id', 'op', 'params'}:
                    raise ValueError('invalid protocol')
                result = agent.dispatch(message['op'], message['params'])
                print(json.dumps({'id': ident, 'ok': True, 'result': result}, ensure_ascii=True), flush=True)
            except InputRejected:
                # This branch is reserved for validation before browser I/O.
                print(json.dumps({'id': ident, 'ok': False, 'error': 'input_rejected'}), flush=True)
            except Unsupported:
                # Never kill the browser on unsupported operations; return error and continue.
                print(json.dumps({'id': ident, 'ok': False, 'error': 'unsupported'}), flush=True)
                continue
            except Exception:
                # Fixed diagnostics only; never emit exception text or tracebacks.
                print(json.dumps({'id': ident, 'ok': False, 'error': 'unavailable'}), flush=True)
                break
            finally:
                signal.alarm(0)
    finally:
        agent.stop_requested = True
        signal.alarm(0)
        agent.close()


if __name__ == '__main__':
    try:
        main()
    except BaseException:
        # A broken stdio transport is not a reason to print private diagnostics.
        sys.exit(1)
