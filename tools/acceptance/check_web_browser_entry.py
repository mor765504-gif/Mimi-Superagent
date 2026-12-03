"""Real authenticated Web host browser acceptance; no browser automation client."""
from __future__ import annotations

import argparse
import base64
import calendar
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import sys
import time
import threading
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = 'v18-web-browser-entry/2'
ENTRY = 'authenticated_web_host_api'
SOURCES = (
    'tools/acceptance/check_web_browser_entry.py',
    'frontend/server/features/browser_runtime/feature.py',
    'adapters/browser_runtime/host.py',
    'adapters/browser_runtime/engine.py',
    'deploy/mimi_cli/native_browser_bridge.py',
    'adapters/browser_runtime/wpe_driver.py',
    'adapters/browser_runtime/lima_webdriver.py',
    'adapters/browser_runtime/wpe_guest_agent.py',
    'adapters/browser_runtime/takeover.py',
    'adapters/browser_runtime/perception.py',
    'adapters/browser_runtime/selkies_stream.py',
    'core/assisthub_core/enterprise_contracts.py',
    'deploy/mimi_cli/mimi_collaboration_features.py',
    'deploy/mimi_cli/mimi_product_runtime.py',
    'deploy/mimi_cli/mimi_environment.py',
    'deploy/mimi_cli/mimi_vm_runtime.py',
    'deploy/mimi_cli/mimi_kernel.py',
    'deploy/mimi_cli/ui26_host.py',
    'deploy/mimi_cli/native_prepare.py',
    'deploy/mimi_cli/native_turn_entry.py',
    'deploy/hermes/ui26_native_turn.py',
    'deploy/hermes/patch_hermes_ui26_native_turn.py',
    'deploy/mimi_cli/config.py',
    'deploy/mimi.example.json',
    'deploy/lima/mimi-v18-guest.yaml',
    'frontend/server/app.py',
    'frontend/server/features/target_role/feature.py',
    'frontend/server/features/target_role/hermes.py',
    'frontend/server/features/target_role/turn_context.py',
    'frontend/web/shared/browser_runtime/port.js',
    'frontend/web/shared/browser_runtime/preview.js',
    'frontend/web/shared/browser_runtime/producer.js',
    'frontend/web/shared/browser_runtime/handoff.js',
    'frontend/web/shared/browser_runtime/pointer-beam.js',
)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


BUILD_METHOD = 'macos-loopback-listener/1'
BUILD_JS = 'frontend/web/shared/browser_runtime/port.js'


def source_identity(sources):
    return digest(json.dumps(sources, sort_keys=True, separators=(',', ':')).encode())


def host_origin(value, *, local=False):
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.path or parsed.query or parsed.fragment or parsed.username is not None
            or parsed.password is not None or any(c.isspace() for c in value)):
        raise ValueError('invalid_host_origin')
    port = parsed.port
    if local and (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1'
                  or port is None or not 1 <= port <= 65535):
        raise ValueError('release_requires_explicit_ipv4_loopback_port')
    return parsed


def _command(argv, cwd):
    # Never include captured stderr, command lines or private paths in receipts.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(LC_ALL='C', TZ='UTC', GIT_OPTIONAL_LOCKS='0', GIT_NO_REPLACE_OBJECTS='1')
    return subprocess.run(argv, cwd=cwd, env=env, check=True, capture_output=True,
                          text=True, timeout=15).stdout.strip()


def _checkout_identity(root, expected_sha):
    if not re.fullmatch(r'[0-9a-f]{40}', expected_sha):
        raise ValueError('invalid_candidate_sha')
    root = root.resolve(strict=True)
    def git(*args):
        return _command(['git', '--no-optional-locks', '-C', str(root), *args], root)
    if Path(git('rev-parse', '--show-toplevel')).resolve() != root:
        raise ValueError('expected_checkout_not_toplevel')
    if git('rev-parse', 'HEAD') != expected_sha:
        raise ValueError('checkout_head_mismatch')
    if git('status', '--porcelain=v1', '--untracked-files=all', '--ignore-submodules=none'):
        raise ValueError('checkout_not_pristine')
    # Compare committed bytes as well: status alone trusts index flags.
    tracked = set(filter(None, git('ls-files', '-z').split('\0')))
    hashes, latest = {}, 0
    for entry in git('ls-tree', '-rz', expected_sha).split('\0'):
        if not entry:
            continue
        meta, name = entry.split('\t', 1)
        mode, kind, oid = meta.split()
        path = root / name
        if kind != 'blob' or name not in tracked or not path.parent.resolve().is_relative_to(root):
            raise ValueError('unsupported_checkout_tree')
        if mode == '120000' and path.is_symlink() and name not in SOURCES:
            # Compare the tracked link text; never read its external target.
            raw = os.fsencode(os.readlink(path))
        elif mode in ('100644', '100755') and not path.is_symlink() and path.is_file():
            raw = path.read_bytes()
        else:
            raise ValueError('unsupported_checkout_entry')
        if hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest() != oid:
            raise ValueError('checkout_content_mismatch')
        hashes[name] = digest(raw)
        latest = max(latest, path.lstat().st_mtime)
    if hashes.keys() != tracked:
        raise ValueError('checkout_index_mismatch')
    if (git('rev-parse', 'HEAD') != expected_sha
            or git('status', '--porcelain=v1', '--untracked-files=all', '--ignore-submodules=none')):
        raise ValueError('checkout_changed_during_probe')
    sources = {p: hashes[p] for p in SOURCES}
    return root, source_identity(hashes), latest, sources


def _listener_identity(root, origin, state_root, config):
    port = host_origin(origin, local=True).port
    raw = _command(['/usr/sbin/lsof', '-nP', '-a', '-iTCP:' + str(port),
                    '-sTCP:LISTEN', '-Fpun'], root)
    pids = [int(v[1:]) for v in raw.splitlines() if v.startswith('p')]
    owners = [v[1:] for v in raw.splitlines() if v.startswith('u')]
    addresses = [v[1:] for v in raw.splitlines() if v.startswith('n')]
    if (len(pids) != 1 or owners != [str(os.geteuid())]
            or addresses != ['127.0.0.1:' + str(port)]):
        raise ValueError('listener_not_unique_owned_loopback')
    pid = pids[0]
    cwd = _command(['/usr/sbin/lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], root)
    if [v[1:] for v in cwd.splitlines() if v.startswith('n')] != [str(root)]:
        raise ValueError('listener_checkout_mismatch')
    started = _command(['/bin/ps', '-p', str(pid), '-o', 'lstart='], root)
    stamp = calendar.timegm(time.strptime(started, '%a %b %d %H:%M:%S %Y'))
    argv = _command(['/bin/ps', '-ww', '-p', str(pid), '-o', 'command='], root)
    prefix = re.match(r'\S*python(?:3(?:\.\d+)?)? -m deploy\.mimi_cli\.mimi_harness start ', argv)
    if not prefix:
        raise ValueError('listener_not_normal_product_command')
    # Match only explicitly trusted values, including paths containing spaces.
    expected = {'state-root': str(state_root), 'config': str(config),
                'frontend-root': str(root / 'frontend'), 'port': str(port)}
    tail, found = argv[prefix.end():], set()
    while tail:
        match = next(((key, found_match) for key, value in expected.items()
                      if (found_match := re.match('--' + key + '(?:=| )' + re.escape(value) + r'(?: |$)', tail))), None)
        if match is None or match[0] in found:
            raise ValueError('listener_arguments_mismatch')
        found.add(match[0])
        tail = tail[match[1].end():]
    if found != set(expected):
        raise ValueError('listener_arguments_incomplete')
    return {'pid': pid, 'started_epoch': stamp, 'port': port}


def verify_local_release(args):
    """Read-only, port-scoped macOS attestation; never inspect other processes."""
    if sys.platform != 'darwin':
        raise ValueError('local_release_requires_macos')
    host_origin(args.host_url, local=True)  # Before any credential use.
    root, tree, latest, sources = _checkout_identity(args.expected_checkout, args.candidate_sha)
    if root != ROOT.resolve():
        raise ValueError('verifier_must_run_from_expected_checkout')
    state = args.expected_state_root.resolve(strict=True)
    config = args.expected_config.resolve(strict=True)
    for path in (state, config):
        if path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
            raise ValueError('trusted_state_config_must_be_private_owned')
    if not state.is_dir() or not config.is_file():
        raise ValueError('trusted_state_config_missing')
    listener = _listener_identity(root, args.host_url, state, config)
    if listener['started_epoch'] <= latest:
        raise ValueError('listener_predates_source')
    # No cookie on build probing; no proxy or redirects to leak it later.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(args.host_url + '/' + BUILD_JS.removeprefix('frontend/'), timeout=args.timeout) as response:
        if response.status != 200 or digest(response.read()) != sources[BUILD_JS]:
            raise ValueError('served_js_mismatch')
    if listener != _listener_identity(root, args.host_url, state, config):
        raise ValueError('listener_changed_during_probe')
    return {'status': 'VERIFIED', 'method': BUILD_METHOD, 'candidate_sha': args.candidate_sha,
            'source_identity': source_identity(sources), 'tree_identity': tree,
            'served_js_sha256': sources[BUILD_JS], 'latest_source_mtime': latest,
            'clean_head': True, 'same_user': True, 'normal_product_argv': True,
            'cwd_matches_checkout': True, **listener}


def fixed_build_verified(doc, expected_sha):
    checks = doc.get('running_build_checks')
    if not isinstance(checks, dict):
        return False
    before, after = checks.get('before'), checks.get('after')
    if not isinstance(before, dict) or before != after:
        return False
    try:
        return (before['status'] == 'VERIFIED' and before['method'] == BUILD_METHOD
                and before['candidate_sha'] == expected_sha
                and before['source_identity'] == source_identity(doc['source_digests'])
                and re.fullmatch('[0-9a-f]{64}', before['tree_identity']) is not None
                and before['served_js_sha256'] == doc['source_digests'][BUILD_JS]
                and all(before[k] is True for k in ('clean_head', 'same_user',
                            'normal_product_argv', 'cwd_matches_checkout'))
                and type(before['pid']) is int and before['pid'] > 0
                and type(before['port']) is int and 0 < before['port'] < 65536
                and host_origin(doc['environment']['web_host'], local=True).port == before['port']
                and type(before['started_epoch']) is int
                and type(before['latest_source_mtime']) in (int, float)
                and before['started_epoch'] > before['latest_source_mtime'] > 0)
    except (KeyError, TypeError, ValueError):
        return False


def png(raw):
    return (len(raw) >= 33 and raw[:16] == b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
            and all(struct.unpack('>II', raw[16:24])))


class ObservationProjection:
    """Persist only gate fields; handles become non-authorizing local aliases."""
    def __init__(self):
        self.handles = {}

    def fields(self, value, keys):
        if not isinstance(value, dict):
            return None
        result = {k: value[k] for k in keys if k in value}
        if 'handle' in result:
            handle = result['handle']
            if not isinstance(handle, str):
                raise ValueError('invalid_handle')
            result['handle'] = self.handles.setdefault(handle, 'handle-' + str(len(self.handles) + 1))
        if 'viewport' in result:
            result['viewport'] = self.fields(result['viewport'], ('width', 'height'))
        return result

    def request(self, payload):
        return self.fields(payload, ('session_id', 'handle', 'generation', 'kind', 'x', 'y', 'key', 'message'))

    def response(self, path, value):
        if path.endswith('/frame') and isinstance(value, dict):
            frame = self.fields(value.get('frame'), ('mime', 'width', 'height')) or {}
            try:
                frame['sha256'] = digest(base64.b64decode(value['frame']['data_base64'], validate=True))
            except (KeyError, ValueError, TypeError):
                frame['sha256'] = None
            return {'state': self.state(value.get('state')), 'frame': frame}
        if path.endswith('/pointer') and isinstance(value, dict):
            projected = self.fields(value, (
                'version', 'handle', 'generation', 'scene_generation',
                'window_generation', 'owner', 'connected', 'mode', 'event_seq',
            )) or {}
            projected['pointer'] = self.fields(value.get('pointer'), ('x', 'y', 'state', 'action_id', 'confirmed'))
            return projected
        if path.endswith('/disconnect'):
            return self.fields(value, ('released',))
        return self.state(value)

    def state(self, value):
        return self.fields(value, ('version', 'session_id', 'availability', 'handle', 'generation',
                                   'status', 'control', 'viewport'))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_private_cookie(path):
    import stat
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > 16384):
            raise ValueError('cookie_file_must_be_private_owned_regular')
        return stream.read(16385).strip()


class HostClient:
    """Same cookie and Origin contract as the normal Web product client."""
    def __init__(self, base_url, cookie, timeout):
        host_origin(base_url)
        self.base = base_url
        self.cookie = cookie
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.events = []
        self.projection = ObservationProjection()

    def call(self, path, payload=None, *, authenticated=True, stream=False):
        headers = {'Origin': self.base, 'Content-Type': 'application/json'}
        if authenticated:
            headers['Cookie'] = self.cookie
        method = 'GET' if payload is None else 'POST'
        req = Request(self.base + path, data=None if payload is None else json.dumps(payload).encode(),
                      headers=headers, method=method)
        event = {'method': method, 'path': path, 'authenticated': authenticated,
                 'request': self.projection.request(payload), 'status': None}
        self.events.append(event)
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                status, raw = response.status, response.read()
        except HTTPError as exc:
            status, raw = exc.code, exc.read()
        event.update(status=status, response_sha256=digest(raw))
        # Stream may contain personal/provider material. Retain only its digest.
        if not stream and path != '/':
            try:
                response = json.loads(raw)
                event['response'] = self.projection.response(path, response)
            except ValueError:
                response = None
                event['response'] = None
        if status >= 400:
            raise RuntimeError(f'host_http_{status}')
        return raw if stream or path == '/' else response


class ControlledTarget:
    """Target-side observations, independent of browser action acknowledgments."""
    def __init__(self, bind, port, advertised, *, enable_agent_button=False):
        self.nonce = secrets.token_hex(16)
        self.enable_agent_button = bool(enable_agent_button)
        self.lock = threading.Lock()
        self.loaded = threading.Event()
        self.agent_clicked = threading.Event()
        self.submitted = threading.Event()
        self.events = []
        target = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path != '/' + target.nonce:
                    self.send_error(404)
                    return
                agent_btn = ''
                agent_js = ''
                if target.enable_agent_button:
                    agent_btn = '<button id="agent-btn" style="left:240px;top:80px;width:200px;height:40px">AgentClick</button>'
                    agent_js = (
                        "document.querySelector('#agent-btn').onclick=async e=>{"
                        "if(!e.isTrusted)return;"
                        "await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},"
                        "body:JSON.stringify({challenge:location.pathname.slice(1),agent_click:true})});"
                        "document.body.style.background='#0a2e1a';"
                        "document.querySelector('#agent-btn').textContent='AgentClicked';};"
                    )
                # No expected input value is embedded in the page. Only real UI
                # click + key input can populate the field and submit its value.
                page = ('''<!doctype html><meta charset="utf-8"><style>
                input{position:absolute;left:20px;top:20px;width:300px;height:40px}
                button{position:absolute;left:20px;top:80px;width:200px;height:40px}
                </style><input id="value" autocomplete="off"><button id="submit">Submit</button>''' + agent_btn + '''
                <script>document.querySelector('#submit').onclick=async e=>{
                if(!e.isTrusted)return;
                await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({challenge:location.pathname.slice(1),value:document.querySelector('#value').value})});
                document.body.dataset.submitted='yes';};''' + agent_js + '''</script>''').encode()
                with target.lock:
                    target.events.append({'method': 'GET', 'path': self.path, 'status': 200})
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                target.loaded.set()

            def do_POST(self):
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size < 4096 or self.path != '/' + target.nonce:
                        raise ValueError('invalid_target_request')
                    body = json.loads(self.rfile.read(size))
                    if body.get('challenge') != target.nonce:
                        raise ValueError('invalid_target_body')
                    if target.enable_agent_button and set(body) == {'challenge', 'agent_click'} and body['agent_click'] is True:
                        with target.lock:
                            target.events.append({'method': 'POST', 'path': self.path, 'status': 200, 'body': body})
                        self.send_response(200)
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                        target.agent_clicked.set()
                        return
                    if set(body) != {'challenge', 'value'} or type(body['value']) is not str:
                        raise ValueError('invalid_target_body')
                except (ValueError, TypeError):
                    self.send_error(400)
                    return
                with target.lock:
                    target.events.append({'method': 'POST', 'path': self.path, 'status': 200, 'body': body})
                self.send_response(200)
                self.send_header('Content-Length', '0')
                self.end_headers()
                target.submitted.set()

        self.server = ThreadingHTTPServer((bind, port), Handler)
        self.url = advertised.rstrip('/') + ':' + str(self.server.server_port) + '/' + self.nonce
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.events))


def check_observations(obs):
    """Recompute assertions from recorded responses and target requests, never PASS flags."""
    if not __debug__:
        raise ValueError('optimized_python_forbidden')
    events = obs['host_events']
    nonce, value = obs['challenge'], obs['expected_value']
    if not re.fullmatch(r'[0-9a-f]{32}', nonce) or not re.fullmatch(r'[0-9a-f]{24}', value):
        raise ValueError('invalid_fresh_challenge')
    sid = obs['session_id']
    context = '/api/features/browser_runtime/context'
    assert any(e['path'] == '/' and e['status'] == 200 for e in events), 'product_shell_not_loaded'
    assert any(e['path'] == context and not e['authenticated'] and e['status'] in (401, 403) for e in events), 'auth_negative_missing'
    assert any(e['path'] == context and e['authenticated'] and e['status'] == 200 and
               e['response'] == {'version': 'browser-ui/1', 'session_id': sid, 'availability': 'available'} for e in events), 'authenticated_context_missing'
    chat_path = '/api/features/target_role/sessions/' + sid + '/chat/stream'
    chat_indices = [i for i, e in enumerate(events) if e['path'] == chat_path and e['status'] == 200 and e['authenticated']]
    chat_index = next(i for i in chat_indices if obs['target_url'] in events[i]['request']['message'])
    if obs.get('exercise_agent_click'):
        agent_info = obs.get('agent_click') or {}
        assert agent_info.get('before_frame_sha256') and agent_info.get('after_frame_sha256'), 'agent_frame_missing'
        assert agent_info['before_frame_sha256'] != agent_info['after_frame_sha256'], 'agent_click_frame_unchanged'
        assert agent_info['after_event_seq'] > agent_info['before_event_seq'], 'agent_pointer_seq_not_advanced'
        assert agent_info['after_scene_generation'] > agent_info['before_scene_generation'], 'agent_scene_generation_not_advanced'
        takeover_idx = next(i for i in range(chat_index + 1, len(events)) if events[i]['path'].endswith('/takeover'))
        open_idx = max(i for i in range(chat_index + 1, takeover_idx) if events[i]['path'].endswith('/open'))
        browser = [e for e in events[open_idx:] if e['path'].startswith('/api/features/browser_runtime/')]
    else:
        browser = [e for e in events[chat_index + 1:] if e['path'].startswith('/api/features/browser_runtime/')]
    def event(op):
        return next(e for e in browser if e['path'].endswith('/' + op) and e['authenticated'] and e['status'] == 200)
    opened, taken = event('open')['response'], event('takeover')
    handle, generation = taken['response']['handle'], taken['response']['generation']
    assert taken['request'] == {'handle': opened['handle'], 'generation': opened['generation']}
    assert handle == opened['handle'] and generation == opened['generation'] + 1
    assert taken['response']['viewport']['width'] > 40 and taken['response']['viewport']['height'] > 100
    assert taken['response']['control'] == 'self' and taken['response']['status'] == 'confirmed'
    inputs = [e for e in browser if e['path'].endswith('/input')]
    expected_inputs = [{'kind': 'click', 'x': 40, 'y': 40}]
    expected_inputs += [{'kind': 'key', 'key': c} for c in value]
    expected_inputs += [{'kind': 'click', 'x': 40, 'y': 100}]
    assert [e['path'].rsplit('/', 1)[-1] for e in browser] == (
        ['open', 'takeover', 'frame'] + ['input'] * len(expected_inputs) +
        ['frame', 'release', 'disconnect']), 'product_operation_order_invalid'
    assert len(inputs) == len(expected_inputs), 'input_sequence_incomplete'
    for e, request in zip(inputs, expected_inputs):
        assert e['authenticated'] and e['status'] == 200
        assert e['request'] == {'handle': handle, 'generation': generation, **request}
        assert e['response']['handle'] == handle and e['response']['generation'] == generation
        assert e['response']['status'] == 'confirmed' and e['response']['control'] == 'self'
    targets = obs['target_events']
    assert targets[0] == {'method': 'GET', 'path': '/' + nonce, 'status': 200}, 'navigation_not_observed'
    if obs.get('exercise_agent_click'):
        assert {'method': 'POST', 'path': '/' + nonce, 'status': 200,
                'body': {'challenge': nonce, 'agent_click': True}} in targets, 'agent_click_not_observed'
        assert targets[-1] == {
            'method': 'POST', 'path': '/' + nonce, 'status': 200,
            'body': {'challenge': nonce, 'value': value}}, 'target_value_not_observed'
    else:
        assert len(targets) == 2 and targets[1] == {
            'method': 'POST', 'path': '/' + nonce, 'status': 200,
            'body': {'challenge': nonce, 'value': value}}, 'target_value_not_observed'
    assert obs['target_url'].endswith('/' + nonce)
    released, disconnected = event('release'), event('disconnect')
    assert released['request'] == {'handle': handle, 'generation': generation}
    assert released['response']['control'] == 'agent' and released['response']['generation'] == generation + 1
    assert disconnected['request'] == {'handle': handle, 'generation': generation + 1}
    assert disconnected['response'] == {'released': False}


def validate_evidence(doc, *, expected_sha, receipt_dir, repo_root=ROOT):
    """Load and hash-check this runner's artifacts before interpreting observations."""
    result = {'status': 'UNVERIFIED', 'product_entry_connected': False, 'reason': 'authenticated_product_run_missing', 'fixed_running_build_verified': False}
    try:
        if not __debug__:
            raise ValueError('optimized_python_forbidden')
        if not isinstance(doc, dict) or doc.get('schema') != SCHEMA:
            return result
        if doc.get('candidate_sha') != expected_sha or not re.fullmatch(r'[0-9a-f]{40}', expected_sha):
            raise ValueError('product_candidate_sha_mismatch')
        if doc.get('entry_point_kind') != ENTRY:
            raise ValueError('authenticated_product_entry_missing')
        for name in SOURCES:
            if doc['source_digests'][name] != digest((repo_root / name).read_bytes()):
                raise ValueError('product_source_digest_mismatch:' + name)
        artifacts = {}
        for name in ('observations.json', 'before.png', 'after.png'):
            meta = doc.get('artifact_digests', {}).get(name)
            if meta is None:
                if doc.get('status') != 'PASS' and name != 'observations.json':
                    continue
                raise ValueError('missing_product_artifact:' + name)
            raw = (receipt_dir / name).read_bytes()
            if digest(raw) != meta['sha256']:
                raise ValueError('product_artifact_digest_mismatch:' + name)
            artifacts[name] = raw
        obs = json.loads(artifacts['observations.json'])
        if obs.get('candidate_sha') != expected_sha:
            raise ValueError('observation_candidate_sha_mismatch')
        if doc.get('status') == 'FAIL' and obs.get('host_events'):
            return {**result, 'status': 'FAIL', 'reason': obs.get('failure', 'authenticated_product_run_failed')}
        if doc.get('product_action_status', doc.get('status')) != 'PASS':
            return result
        check_observations(obs)
        frames = [e for e in obs['host_events'] if e['path'].endswith('/frame')]
        if obs.get('exercise_agent_click'):
            frames = frames[-2:]
        inputs = [e for e in obs['host_events'] if e['path'].endswith('/input')]
        for name, event in zip(('before.png', 'after.png'), frames):
            response = event['response']
            state, frame = response['state'], response['frame']
            if (event['status'] != 200 or not event['authenticated']
                    or event['request'] != {k: inputs[0]['request'][k] for k in ('handle', 'generation')}
                    or state['handle'] != event['request']['handle']
                    or state['generation'] != event['request']['generation']
                    or state['status'] != 'confirmed' or state['control'] != 'self'
                    or frame['mime'] != 'image/png'
                    or not png(artifacts[name])
                    or frame['sha256'] != digest(artifacts[name])
                    or tuple(struct.unpack('>II', artifacts[name][16:24])) != (frame['width'], frame['height'])
                    or state['viewport'] != {'width': frame['width'], 'height': frame['height']}):
                raise ValueError('invalid_product_frame:' + name)
        verified = fixed_build_verified(doc, expected_sha)
        return {'status': 'PASS' if verified else 'UNVERIFIED', 'product_entry_connected': True,
                'fixed_running_build_verified': verified,
                'reason': 'authenticated_product_target_readback_verified' if verified else 'fixed_running_build_unverified'}
    except (AssertionError, KeyError, ValueError, OSError, TypeError, AttributeError, StopIteration, IndexError, struct.error) as exc:
        return {**result, 'reason': str(exc) or 'incomplete_product_observations'}


def run(args):
    if not __debug__:
        raise ValueError('optimized_python_forbidden')
    # Exclusive private directory also protects the separate raw PNG artifacts.
    args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    obs = {'candidate_sha': args.candidate_sha, 'session_id': args.session_id,
           'host_events': [], 'target_events': []}
    doc = {'schema': SCHEMA, 'candidate_sha': args.candidate_sha, 'entry_point_kind': ENTRY,
           'status': 'UNVERIFIED', 'environment': {'web_host': '',
           'host_build_identity': 'UNKNOWN', 'scope': 'Web host API + controlled target; guest engine provenance is separate'},
           'source_digests': {p: digest((ROOT / p).read_bytes()) for p in SOURCES}, 'artifact_digests': {}}
    client = None
    state = None
    release = getattr(args, 'verify_local_release', False)
    try:
        if args.cookie_file is None or not args.host_url or not args.session_id:
            obs['failure'] = 'authenticated_run_configuration_missing'
        else:
            host_origin(args.host_url, local=release)
            doc['environment']['web_host'] = args.host_url
            if release:
                doc['running_build_checks'] = {'before': verify_local_release(args)}
            cookie = read_private_cookie(args.cookie_file)
            if not cookie or '\n' in cookie or '\r' in cookie:
                raise ValueError('invalid_cookie_file')
            client = HostClient(args.host_url, cookie, args.timeout)
            with ControlledTarget(args.bind, args.port, args.target_origin,
                                  enable_agent_button=getattr(args, 'exercise_agent_click', False)) as target:
                obs.update(challenge=target.nonce, target_url=target.url)
                if getattr(args, 'exercise_agent_click', False):
                    obs['exercise_agent_click'] = True
                try:
                    client.call('/')
                    try:
                        client.call('/api/features/browser_runtime/context', {'session_id': args.session_id}, authenticated=False)
                    except RuntimeError:
                        pass
                    assert client.events[-1]['status'] in (401, 403), 'unauthenticated_context_not_denied'
                    context = client.call('/api/features/browser_runtime/context', {'session_id': args.session_id})
                    assert context.get('availability') == 'available', 'browser_not_available'
                    client.call('/api/features/target_role/sessions/' + args.session_id + '/chat/stream',
                                {'message': 'Use mimi_browser_navigate to open exactly ' + target.url + '. Do not type or click. This is a controlled browser acceptance page.'}, stream=True)
                    assert target.loaded.wait(args.timeout), 'target_navigation_timeout'
                    if getattr(args, 'exercise_agent_click', False):
                        state = client.call('/api/features/browser_runtime/open', {'session_id': args.session_id})
                        def agent_call_host(op):
                            return client.call('/api/features/browser_runtime/' + op,
                                               {'handle': state['handle'], 'generation': state['generation']})
                        ptr_before = agent_call_host('pointer')
                        before_raw = base64.b64decode(agent_call_host('frame')['frame']['data_base64'], validate=True)
                        assert png(before_raw), 'invalid_host_frame'
                        (args.output_dir / 'agent_before.png').write_bytes(before_raw)
                        client.call('/api/features/target_role/sessions/' + args.session_id + '/chat/stream',
                                    {'message': 'Use mimi_browser_navigate to observe the current page and click the AgentClick button once. Do not touch #submit.'}, stream=True)
                        assert target.agent_clicked.wait(args.timeout), 'agent_click_timeout'
                        deadline = time.monotonic() + args.timeout
                        ptr_after = ptr_before
                        while time.monotonic() < deadline:
                            ptr_after = agent_call_host('pointer')
                            if (ptr_after['event_seq'] > ptr_before['event_seq']
                                    and ptr_after['scene_generation'] > ptr_before['scene_generation']):
                                break
                            time.sleep(0.05)
                        assert ptr_after['event_seq'] > ptr_before['event_seq'], 'agent_pointer_seq_not_advanced'
                        assert ptr_after['scene_generation'] > ptr_before['scene_generation'], 'agent_scene_generation_not_advanced'
                        assert ptr_after['owner'] == 'agent' and ptr_after['connected'] is True, 'agent_pointer_owner_invalid'
                        after_raw = base64.b64decode(agent_call_host('frame')['frame']['data_base64'], validate=True)
                        assert png(after_raw), 'invalid_host_frame'
                        assert digest(after_raw) != digest(before_raw), 'agent_click_frame_unchanged'
                        (args.output_dir / 'agent_after.png').write_bytes(after_raw)
                        obs['agent_click'] = {
                            'before_frame_sha256': digest(before_raw),
                            'after_frame_sha256': digest(after_raw),
                            'before_event_seq': ptr_before['event_seq'],
                            'after_event_seq': ptr_after['event_seq'],
                            'before_scene_generation': ptr_before['scene_generation'],
                            'after_scene_generation': ptr_after['scene_generation'],
                            'action_id': ptr_after['pointer'].get('action_id'),
                        }
                        agent_call_host('disconnect')
                        state = None
                    obs['expected_value'] = secrets.token_hex(12)
                    state = client.call('/api/features/browser_runtime/open', {'session_id': args.session_id})
                    def call(op, **extra):
                        return client.call('/api/features/browser_runtime/' + op,
                                           {'handle': state['handle'], 'generation': state['generation'], **extra})
                    state = call('takeover')
                    def frame(name):
                        response = call('frame')
                        raw = base64.b64decode(response['frame']['data_base64'], validate=True)
                        assert png(raw), 'invalid_host_frame'
                        (args.output_dir / name).write_bytes(raw)
                    frame('before.png')
                    call('input', kind='click', x=40, y=40)
                    for char in obs['expected_value']:
                        call('input', kind='key', key=char)
                    call('input', kind='click', x=40, y=100)
                    assert target.submitted.wait(args.timeout), 'target_input_timeout'
                    frame('after.png')
                    state = call('release')
                    call('disconnect')
                    state = None
                    obs.update(host_events=client.events, target_events=target.snapshot())
                    check_observations(obs)
                    doc['product_action_status'] = 'PASS'
                    if release:
                        doc['running_build_checks']['after'] = verify_local_release(args)
                    verified = fixed_build_verified(doc, args.candidate_sha)
                    doc['environment']['host_build_identity'] = 'VERIFIED' if verified else 'UNKNOWN'
                    doc['status'] = 'PASS' if verified else 'UNVERIFIED'
                finally:
                    obs['target_events'] = target.snapshot()
    except Exception as exc:
        # A configured attempt (including connection/auth failure) is FAIL.
        doc['status'] = ('FAIL' if client is not None and doc.get('product_action_status') != 'PASS'
                         else 'UNVERIFIED')
        # Arbitrary transport exceptions can include HTTP headers. Never persist them.
        allowed = {'unauthenticated_context_not_denied', 'browser_not_available',
                   'target_navigation_timeout', 'invalid_host_frame', 'target_input_timeout',
                   'agent_click_timeout', 'agent_pointer_seq_not_advanced',
                   'agent_scene_generation_not_advanced', 'agent_pointer_owner_invalid',
                   'agent_click_frame_unchanged'}
        build_errors = {'local_release_requires_macos', 'checkout_head_mismatch',
                        'checkout_not_pristine', 'checkout_content_mismatch', 'checkout_changed_during_probe',
                        'listener_not_unique_owned_loopback', 'listener_checkout_mismatch',
                        'listener_not_normal_product_command', 'listener_arguments_mismatch',
                        'listener_arguments_incomplete', 'listener_predates_source',
                        'served_js_mismatch', 'listener_changed_during_probe',
                        'trusted_state_config_must_be_private_owned', 'unsupported_checkout_entry',
                        'unsupported_checkout_tree', 'verifier_must_run_from_expected_checkout'}
        allowed.update(build_errors)
        detail = str(exc) if (type(exc) in (AssertionError, RuntimeError, ValueError) and
                              (str(exc) in allowed or re.fullmatch(r'host_http_[0-9]{3}', str(exc)))) else 'execution_error'
        obs['failure'] = type(exc).__name__ + ':' + detail
    finally:
        if client is not None:
            if state is not None:
                try:
                    client.call('/api/features/browser_runtime/disconnect',
                                {'handle': state['handle'], 'generation': state['generation']})
                except Exception:
                    obs['cleanup'] = 'disconnect_unconfirmed; host lease expires automatically'
            obs['host_events'] = client.events
        (args.output_dir / 'observations.json').write_text(json.dumps(obs, indent=2) + '\n')
        for name in ('observations.json', 'before.png', 'after.png', 'agent_before.png', 'agent_after.png'):
            path = args.output_dir / name
            if path.exists():
                doc['artifact_digests'][name] = {'sha256': digest(path.read_bytes()), 'exists': True}
        (args.output_dir / 'v18_ret02_web_browser_entry.json').write_text(json.dumps(doc, indent=2) + '\n')
    return doc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, epilog='''
Run against an ALREADY running normal Web product host, using an existing authenticated
Cookie header in a private file and a dedicated existing session (the chat is persisted):
  PYTHONPATH=.:core:frontend /Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python \\
    tools/acceptance/check_web_browser_entry.py --candidate-sha FULL_40_HEX_SHA \\
    --host-url http://127.0.0.1:PORT --cookie-file /private/tmp/host-cookie \\
    --session-id DEDICATED_SESSION --target-origin http://host.lima.internal \\
    --output-dir /private/tmp/NEW_UNIQUE_RUN
The target listens on --bind/--port; target-origin is scheme + hostname/IP, NO port.
The guest must reach this controlled target. No CDP, Chromium, direct guest navigation,
mock provider, login bypass, or caller-supplied PASS flags are used. Existing cookie
is read only at execution and never recorded. Configure a real provider in the host.
Loopback binding is also reachable from macOS Lima via http://host.lima.internal.
JSON retains gate fields, local handle aliases and image digests, never page readback
or screenshot bytes. Separate raw PNGs remain sensitive: keep the private directory protected.
Exit 0 = fixed running build + independent target readback PASS; 1 = actual attempt FAIL;
2 = authenticated run missing/UNVERIFIED. This does not prove native Web UI interaction
or WPE engine identity: retain the separate candidate-bound guest WPE evidence.
Output is exclusive: existing directories are refused. Copy the JSON AND its three
hashed artifacts into a dedicated receipt subdirectory ret02-web-browser/ for the
closure reader; it must not overwrite old guest receipts. Candidate SHA is preserved;
source digests alone never prove the running build. Historical attached mode records
product_action_status=PASS but remains UNVERIFIED for fixed release acceptance.
For a local release add --verify-local-release --expected-checkout ABS_REPO
--expected-state-root PRIVATE_STATE --expected-config PRIVATE_CONFIG. The existing
server must use python -m deploy.mimi_cli.mimi_harness start with those exact paths,
--frontend-root ABS_REPO/frontend and the explicit loopback --port. Start it after
committing/cleaning the checkout. This read-only macOS path verifies its unique
same-user listener before and after actions; it neither launches nor kills the host.
Only aggregate source/build identity is retained; argv/config/cookie are never emitted.
''')
    parser.add_argument('--candidate-sha', required=True)
    parser.add_argument('--host-url', default='')
    parser.add_argument('--verify-local-release', action='store_true')
    parser.add_argument('--expected-checkout', type=Path)
    parser.add_argument('--expected-state-root', type=Path)
    parser.add_argument('--expected-config', type=Path)
    parser.add_argument('--cookie-file', type=Path)
    parser.add_argument('--session-id', default='')
    parser.add_argument('--target-origin', default='http://127.0.0.1')
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--timeout', type=float, default=60)
    parser.add_argument('--exercise-agent-click', action='store_true')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if not __debug__:
        parser.error('optimized Python (-O) is forbidden for acceptance assertions')
    if not re.fullmatch(r'[0-9a-f]{40}', args.candidate_sha):
        parser.error('--candidate-sha must be a full 40-character lowercase Git SHA')
    origin = urlsplit(args.target_origin)
    host = urlsplit(args.host_url)
    if origin.scheme != 'http' or not origin.hostname or origin.port or origin.path or origin.query or origin.fragment or origin.username:
        parser.error('--target-origin must be http://HOST with no port/path/credentials')
    if args.host_url and (host.scheme not in ('http', 'https') or not host.netloc or host.path or host.query or host.fragment or host.username):
        parser.error('--host-url must be an HTTP(S) origin')
    if args.timeout <= 0 or not 0 <= args.port <= 65535:
        parser.error('invalid timeout or port')
    if args.verify_local_release:
        if not all((args.expected_checkout, args.expected_state_root, args.expected_config, args.host_url)):
            parser.error('local release verification requires expected checkout, state root, config and host URL')
        try:
            host_origin(args.host_url, local=True)
        except ValueError as exc:
            parser.error(str(exc))
    doc = run(args)
    print(json.dumps({'status': doc['status'], 'receipt': str(args.output_dir / 'v18_ret02_web_browser_entry.json')}))
    return {'PASS': 0, 'FAIL': 1, 'UNVERIFIED': 2}[doc['status']]


if __name__ == '__main__':
    raise SystemExit(main())
