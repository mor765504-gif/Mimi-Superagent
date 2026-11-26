"""VNext17 W09 EgoLite browser runtime tests (mock/unit + live /Applications/ego lite.app probes).

Clearly separates deterministic mock/unit tests from live EgoLite browser tests.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager, ExitStack
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import (
    BrowserEngine,
    BoundBrowserSession,
    BrowserEnvironmentBinding,
    EnvironmentTransportError,
    VMBrowserTransport,
    discover_egolite_app,
    sanitize_download_filename,
    validate_environment_binding,
)
from adapters.browser_runtime.host import BrowserHostError, BrowserHostService
from adapters.browser_runtime.profiles import (
    EnvironmentProfileStore,
    ProfileError,
    profile_scope_key,
)
from adapters.browser_runtime.takeover import (
    AtomicSessionAuthority,
    HANDOFF_CODE_REQUIRED,
    HANDOFF_CODE_RESUMED,
    HandoffCoordinator,
)
from deploy.mimi_cli.native_browser_bridge import TOOL_NAME, mount


def _make_env(
    root: Path,
    *,
    environment_id: str = 'env:host:local-1',
    session_id: str = 'sess-1',
    kind: str = 'host',
    provider: str = 'macos-host',
    capabilities: list[str] | None = None,
    lifecycle_state: str = 'ready',
) -> dict:
    ws = root / environment_id.replace(':', '_') / 'workspace'
    hd = root / environment_id.replace(':', '_') / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    hd.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': environment_id,
        'node_id': 'node:local',
        'session_id': session_id,
        'lease_id': f'lease:{session_id}',
        'kind': kind,
        'provider': provider,
        'os': 'darwin' if kind == 'host' else 'linux',
        'arch': 'arm64',
        'capabilities': list(capabilities if capabilities is not None else ['shell', 'files', 'browser', 'gui']),
        'lifecycle_state': lifecycle_state,
        'workspace_root': str(ws),
        'handoff_dir': str(hd),
    }


def _make_ref(seed: int) -> dict:
    tok = lambda n: 'opaque:' + format(n, '032x')
    return {
        'customer_domain': tok(seed + 1),
        'identity': tok(seed + 2),
        'profile_ref': tok(seed + 3),
        'runtime_instance': tok(seed + 4),
        'generation': 1,
        'control_owner': tok(seed + 2),
    }


class _FakeEngineWithEnv:
    def __init__(self, *, environment=None, transport_mode='egolite_persistent'):
        self.calls = []
        self.closed = False
        self.environment = environment
        self.downloads_dir = environment.handoff_dir if environment else None
        self.transport_mode = transport_mode
        self._downloads = []

    async def screenshot(self):
        self.calls.append(('screenshot',))
        import struct, zlib
        def chunk(tag, data):
            return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        return (
            b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', 4, 3, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\x00' + b'\x00' * 12) * 3))
            + chunk(b'IEND', b'')
        )

    async def click(self, x, y):
        self.calls.append(('click', x, y))

    async def key(self, key):
        self.calls.append(('key', key))

    async def navigate(self, url):
        self.calls.append(('navigate', url))

    async def save_download_bytes(self, filename, data, *, source_origin='about:blank', mime_type='application/octet-stream'):
        from adapters.browser_runtime.engine import write_verified_handoff_file
        rec = write_verified_handoff_file(
            self.environment.handoff_dir,
            filename,
            data,
            environment_id=self.environment.environment_id,
            node_id=self.environment.node_id,
            session_id=self.environment.session_id,
            source_origin=source_origin,
            transport_mode=self.transport_mode,
            mime_type=mime_type,
        )
        self._downloads.append(rec)
        return rec

    def list_downloads(self):
        return list(self._downloads)

    async def close(self):
        self.closed = True
        self.calls.append(('close',))


class _FakeRegistry:
    def __init__(self):
        self._entries = {}

    def get_entry(self, name):
        return self._entries.get(name)

    def register(self, *, name, toolset, schema, handler):
        self._entries[name] = SimpleNamespace(name=name, toolset=toolset, schema=schema, handler=handler)

    def deregister(self, name):
        self._entries.pop(name, None)

    def dispatch(self, name, args):
        return self._entries[name].handler(args)


class _FakeFacade:
    def __init__(self, loop, service, authorities):
        self.loop = loop
        self.service = service
        self._authorities = authorities

    def call(self, operation, payload, identity):
        return self.service.call(operation, payload, identity)

    def navigate(self, principal, profile, session_id, url):
        auth = self._authorities[(principal, profile, session_id)]
        async def _go():
            cur = await auth.query()
            return await self.service.agent_call(
                principal=principal,
                profile=profile,
                session_id=session_id,
                reference=cur['session'],
                operation='navigate',
                payload={'url': url},
            )
        return asyncio.run_coroutine_threadsafe(_go(), self.loop).result(5)


class W09UnitAndContractTests(unittest.TestCase):
    """Deterministic unit & seam contract tests (mock engines, no live browser launch)."""

    def test_profile_store_isolation_concurrency_persistence_and_safe_reap(self):
        with tempfile.TemporaryDirectory() as td:
            store = EnvironmentProfileStore(Path(td) / 'profiles')
            self.assertNotEqual(
                profile_scope_key('env:host:a', 'sess-1'),
                profile_scope_key('env:host:b', 'sess-1'),
            )
            self.assertNotEqual(
                profile_scope_key('env:host:a', 'sess-1'),
                profile_scope_key('env:host:a', 'sess-2'),
            )

            # Concurrent distinct (environment_id, session_id) sessions get distinct dirs.
            lease_a = store.acquire('env:host:a', 'sess-1')
            lease_b = store.acquire('env:host:b', 'sess-1')
            try:
                self.assertNotEqual(lease_a.user_data_dir, lease_b.user_data_dir)
                # Duplicate open of the same (environment_id, session_id) is rejected immediately.
                with self.assertRaisesRegex(ProfileError, 'profile busy'):
                    store.acquire('env:host:a', 'sess-1')
                # Write persistent state into A's user_data_dir.
                marker = lease_a.user_data_dir / 'login_cookie.txt'
                marker.write_text('session-a-auth', encoding='utf-8')
                self.assertFalse((lease_b.user_data_dir / 'login_cookie.txt').exists())
            finally:
                lease_a.close(clean=True)
                lease_b.close(clean=True)

            # Re-acquiring (env:host:a, sess-1) after clean close preserves persistent user_data_dir.
            lease_a2 = store.acquire('env:host:a', 'sess-1')
            try:
                self.assertEqual((lease_a2.user_data_dir / 'login_cookie.txt').read_text(encoding='utf-8'), 'session-a-auth')
                # Simulate dirty exit / orphan lock files on another session while lease_a2 stays live.
                dirty_lease = store.acquire('env:host:c', 'sess-dirty')
                (dirty_lease.user_data_dir / 'SingletonLock').write_text('stale', encoding='utf-8')
                (dirty_lease.user_data_dir / 'DevToolsActivePort').write_text('99999\n/devtools/browser/x\n', encoding='utf-8')
                dirty_lease.record_browser_pid(999999)  # non-existent PID
                dirty_lease.close(clean=False)

                reaped = store.reap_stale_profiles()
                self.assertEqual(len(reaped), 1)
                self.assertEqual(reaped[0]['environment_id'], 'env:host:c')
                self.assertIn('SingletonLock', reaped[0]['removed_markers'])
                self.assertFalse((dirty_lease.user_data_dir / 'SingletonLock').exists())
                # Active lease_a2 was NOT touched by reaper.
                self.assertTrue(lease_a2.is_open)
            finally:
                lease_a2.close(clean=True)

    def test_environment_validation_forbids_silent_host_fallback_on_vm_and_sandbox(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Sandbox (MTS-1) lacks 'browser' capability -> must fail explicitly.
            mts1 = _make_env(root, environment_id='env:sandbox:mts1', kind='sandbox', provider='mts1', capabilities=['shell', 'files'])
            with self.assertRaises(EnvironmentTransportError) as cap_err:
                validate_environment_binding(mts1, require_browser=True)
            self.assertEqual(cap_err.exception.code, 'ENVIRONMENT_CAPABILITY_MISSING')

            # VM environment without VM transport or cdp_url -> BrowserEngine.launch MUST fail explicitly (no host fallback!).
            vm_env = _make_env(root, environment_id='env:vm:lima-1', kind='vm', provider='lima')
            with self.assertRaises(EnvironmentTransportError) as vm_err:
                asyncio.run(BrowserEngine.launch(environment=vm_env))
            self.assertEqual(vm_err.exception.code, 'VM_TRANSPORT_UNAVAILABLE')

            # Stopped environment -> ENVIRONMENT_NOT_READY.
            stopped = _make_env(root, environment_id='env:host:stopped', lifecycle_state='stopped')
            with self.assertRaises(EnvironmentTransportError) as state_err:
                validate_environment_binding(stopped, require_ready=True)
            self.assertEqual(state_err.exception.code, 'ENVIRONMENT_NOT_READY')

            # Filename traversal sanitization.
            self.assertEqual(sanitize_download_filename('../../etc/passwd'), 'passwd')
            self.assertEqual(sanitize_download_filename('..\\..\\report 2026.pdf'), 'report_2026.pdf')

    def test_vm_transport_download_transfer_and_sha256_verification(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vm_env = validate_environment_binding(_make_env(root, environment_id='env:vm:colima-1', kind='vm', provider='colima'))
            payload = b'vm-downloaded-report-bytes-v17'

            transport = VMBrowserTransport(
                prepare_fn=lambda **kw: {'cdp_url': 'http://127.0.0.1:9222', 'instance_ref': 'vm-inst-1'},
                fetch_download_fn=lambda **kw: payload,
            )
            receipt = asyncio.run(transport.transfer_download(
                vm_env,
                remote_path='/guest/tmp/report.csv',
                filename='../report.csv',
                source_origin='https://portal.example/export?token=secret',
            ))
            self.assertEqual(receipt['environment_id'], 'env:vm:colima-1')
            self.assertEqual(Path(receipt['handoff_dir']).resolve(), Path(vm_env.handoff_dir).resolve())
            self.assertEqual(receipt['filename'], 'report.csv')
            self.assertEqual(receipt['sha256'], hashlib.sha256(payload).hexdigest())
            self.assertEqual(receipt['source_origin'], 'https://portal.example')
            self.assertEqual(Path(receipt['path']).read_bytes(), payload)

    def test_bidirectional_takeover_environment_binding_downloads_and_http_routes(self):
        from server.app import App, Request
        from server.features.browser_runtime.feature import register
        from server.shared.transport import ApiError

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        while not loop.is_running():
            pass

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env_a = validate_environment_binding(_make_env(root, environment_id='env:host:a', session_id='s-a'))
            env_b = validate_environment_binding(_make_env(root, environment_id='env:host:b', session_id='s-b'))
            vm_env_no_transport = validate_environment_binding(_make_env(root, environment_id='env:vm:bad', session_id='s-vm', kind='vm', provider='lima'))

            service = BrowserHostService(loop, lambda **kw: True)
            engine_a = _FakeEngineWithEnv(environment=env_a, transport_mode='egolite_persistent')
            engine_b = _FakeEngineWithEnv(environment=env_b, transport_mode='egolite_persistent')
            engine_vm_miswired = _FakeEngineWithEnv(environment=vm_env_no_transport, transport_mode='egolite_persistent')

            ref_a, ref_b, ref_vm = _make_ref(10), _make_ref(20), _make_ref(30)
            auth_a = AtomicSessionAuthority(ref_a, engine_a, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
            auth_b = AtomicSessionAuthority(ref_b, engine_b, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
            auth_vm = AtomicSessionAuthority(ref_vm, engine_vm_miswired, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
            bound_a = BoundBrowserSession(engine_a, auth_a, ref_a, cb.validate_cb_operational_request, cb.validate_cb_result)
            bound_b = BoundBrowserSession(engine_b, auth_b, ref_b, cb.validate_cb_operational_request, cb.validate_cb_result)
            bound_vm = BoundBrowserSession(engine_vm_miswired, auth_vm, ref_vm, cb.validate_cb_operational_request, cb.validate_cb_result)

            try:
                for sid, ref, bound, auth, eng, env in (
                    ('s-a', ref_a, bound_a, auth_a, engine_a, env_a),
                    ('s-b', ref_b, bound_b, auth_b, engine_b, env_b),
                    ('s-vm', ref_vm, bound_vm, auth_vm, engine_vm_miswired, vm_env_no_transport),
                ):
                    asyncio.run_coroutine_threadsafe(
                        service.register(
                            principal='p', profile='q', session_id=sid,
                            reference=ref, bound=bound, authority=auth,
                            viewport={'width': 4, 'height': 3},
                            close_callback=eng.close,
                            environment=env,
                        ),
                        loop,
                    ).result(3)

                # Mount HTTP routes on frontend/server/app.py
                app = App(services={'browser_runtime': service})
                app.auth_provider = lambda _r: {
                    'authenticated': True, 'principal': 'p', 'profile': 'q',
                    'allowed_sessions': ['s-a', 's-b', 's-vm'],
                }
                register(app)

                # 1. User initiates bidirectional takeover via HTTP /handoff/request
                st, req = app.handle(Request('POST', '/api/features/browser_runtime/handoff/request', {}, {}, {
                    'session_id': 's-a',
                    'reason': 'manual',
                    'target_url': 'https://example.org/workspace?token=secret123',
                    'environment_id': 'env:host:a',
                }))
                self.assertEqual(st, 200)
                self.assertEqual(req['status'], 'waiting_user')
                self.assertEqual(req['initiated_by'], 'user')
                self.assertEqual(req['control_owner'], 'human')
                self.assertEqual(req['environment_id'], 'env:host:a')
                self.assertEqual(req['target_url_origin'], 'https://example.org')

                # Backend /handoff/status reflects human takeover bidirectionally
                st2, status = app.handle(Request('POST', '/api/features/browser_runtime/handoff/status', {}, {}, {'session_id': 's-a'}))
                self.assertEqual(st2, 200)
                self.assertTrue(status['paused'])
                self.assertEqual(status['control_owner'], 'human')
                self.assertEqual(status['environment_id'], 'env:host:a')

                # Agent actions in s-a are blocked (HANDOFF_REQUIRED), while s-b stays unaffected!
                with self.assertRaises(BrowserHostError) as paused_err:
                    asyncio.run_coroutine_threadsafe(
                        service.agent_call(
                            principal='p', profile='q', session_id='s-a', reference=ref_a,
                            operation='navigate', payload={'url': 'https://example.org/fight'},
                            environment_id='env:host:a',
                        ),
                        loop,
                    ).result(3)
                self.assertEqual(paused_err.exception.code, 'HANDOFF_REQUIRED')

                # s-b is completely isolated and unaffected by s-a's takeover!
                res_b, _ = asyncio.run_coroutine_threadsafe(
                    service.agent_call(
                        principal='p', profile='q', session_id='s-b', reference=ref_b,
                        operation='navigate', payload={'url': 'https://b.example'},
                        environment_id='env:host:b',
                    ),
                    loop,
                ).result(3)
                self.assertEqual(res_b['outcome'], 'success')

                # Manual takeover allows user preview frame (screenshot_blocked=False), unlike sensitive login/mfa gates!
                opened = app.handle(Request('POST', '/api/features/browser_runtime/open', {}, {}, {'session_id': 's-a'}))[1]
                frame_st, frame_body = app.handle(Request('POST', '/api/features/browser_runtime/frame', {}, {}, {
                    'handle': opened['handle'], 'generation': opened['generation'],
                }))
                self.assertEqual(frame_st, 200)
                self.assertEqual(frame_body['frame']['mime'], 'image/png')

                # User returns control via /handoff/resume -> agent can proceed
                res_st, resumed = app.handle(Request('POST', '/api/features/browser_runtime/handoff/resume', {}, {}, {
                    'session_id': 's-a', 'handoff_id': req['handoff_id'], 'user_confirmed': True,
                }))
                self.assertEqual(res_st, 200)
                self.assertEqual(resumed['status'], 'resumed')
                self.assertEqual(resumed['control_owner'], 'agent')

                # Download lands in env:host:a handoff_dir and is visible via /downloads
                _, dl_receipt = asyncio.run_coroutine_threadsafe(
                    service.agent_call(
                        principal='p', profile='q', session_id='s-a', reference=ref_a,
                        operation='download',
                        payload={'filename': 'metrics.json', 'data': b'{"ok":true}', 'source_origin': 'https://example.org/dl'},
                        environment_id='env:host:a',
                    ),
                    loop,
                ).result(3)
                self.assertEqual(dl_receipt['environment_id'], 'env:host:a')
                self.assertEqual(Path(dl_receipt['path']).parent, Path(env_a.handoff_dir).resolve())
                self.assertEqual(Path(dl_receipt['path']).read_bytes(), b'{"ok":true}')

                dl_st, dl_list = app.handle(Request('POST', '/api/features/browser_runtime/downloads', {}, {}, {
                    'session_id': 's-a', 'environment_id': 'env:host:a',
                }))
                self.assertEqual(dl_st, 200)
                self.assertEqual(len(dl_list['downloads']), 1)
                self.assertEqual(dl_list['downloads'][0]['filename'], 'metrics.json')

                # Mismatched environment_id fails explicitly with 409 ENVIRONMENT_MISMATCH
                with self.assertRaises(ApiError) as env_err:
                    app.handle(Request('POST', '/api/features/browser_runtime/downloads', {}, {}, {
                        'session_id': 's-a', 'environment_id': 'env:host:b',
                    }))
                self.assertEqual((env_err.exception.status, env_err.exception.code), (409, 'ENVIRONMENT_MISMATCH'))

                # VM binding miswired onto a local host engine fails closed (VM_TRANSPORT_UNAVAILABLE)
                with self.assertRaises(BrowserHostError) as vm_err:
                    asyncio.run_coroutine_threadsafe(
                        service.agent_call(
                            principal='p', profile='q', session_id='s-vm', reference=ref_vm,
                            operation='navigate', payload={'url': 'https://vm.example'},
                            environment_id='env:vm:bad',
                        ),
                        loop,
                    ).result(3)
                self.assertEqual(vm_err.exception.code, 'VM_TRANSPORT_UNAVAILABLE')

                # Unregistering s-b closes s-b cleanly without harming s-a
                closed_b = asyncio.run_coroutine_threadsafe(
                    service.unregister(principal='p', profile='q', session_id='s-b'),
                    loop,
                ).result(3)
                self.assertTrue(closed_b)
                self.assertTrue(engine_b.closed)
                self.assertFalse(engine_a.closed)

                # NativeBrowserBridge checks: explicit environment_id enforcement + bidirectional takeover + downloads
                fake_registry = _FakeRegistry()
                active_turn = [None]
                @contextmanager
                def gateway_turn(runner, turn, agent):
                    active_turn[0] = (runner._mimi_orchestration, turn, agent)
                    try:
                        yield
                    finally:
                        active_turn[0] = None

                tools_pkg = ModuleType('tools')
                tools_reg = ModuleType('tools.registry')
                tools_reg.registry = fake_registry
                mimi_pkg = ModuleType('mimi_orchestration')
                mimi_gw = ModuleType('mimi_orchestration.gateway')
                mimi_gw._TURN = SimpleNamespace(get=lambda: active_turn[0])
                ui26_nt = ModuleType('ui26_native_turn')
                ui26_nt.validate_ref = lambda _runner, _ref: {'effective_native_sid': 's-a', 'generation': 1}

                facade = _FakeFacade(loop, service, {('p', 'q', 's-a'): auth_a})
                bridge_app = SimpleNamespace(services={
                    'browser_runtime': facade,
                    'ui26.identity_for': lambda _sel: {'authenticated': True, 'principal': 'p', 'profile': 'q'},
                    'mimi_profiles': SimpleNamespace(call=lambda _a, _o, sid: {'native_sid': sid, 'state': 'active', 'available': True}),
                })
                runner = SimpleNamespace(_mimi_orchestration=SimpleNamespace(closed=False))
                kernel = SimpleNamespace(runner=runner)
                turn = SimpleNamespace(ui26_turn_ref={'scope': ('p', 'q'), 'operation_id': 'op-1'}, session_id='s-a')
                agent = SimpleNamespace(session_id='s-a')

                with ExitStack() as stack:
                    stack.enter_context(patch.dict(sys.modules, {
                        'tools': tools_pkg, 'tools.registry': tools_reg,
                        'mimi_orchestration': mimi_pkg, 'mimi_orchestration.gateway': mimi_gw,
                        'ui26_native_turn': ui26_nt,
                    }))
                    bridge = mount(bridge_app, kernel)
                    stack.callback(bridge.close)
                    with gateway_turn(runner, turn, agent):
                        # Matching environment_id succeeds
                        ok = json.loads(fake_registry.dispatch(TOOL_NAME, {'url': 'https://example.org/a', 'environment_id': 'env:host:a'}))
                        self.assertEqual(ok['status'], 'ok')
                        self.assertEqual(ok['environment_id'], 'env:host:a')

                        # Wrong environment_id fails explicitly
                        bad_env = json.loads(fake_registry.dispatch(TOOL_NAME, {'url': 'https://example.org/a', 'environment_id': 'env:vm:wrong'}))
                        self.assertEqual(bad_env['status'], 'environment_error')
                        self.assertEqual(bad_env['code'], 'ENVIRONMENT_MISMATCH')

                        # Bidirectional user takeover pauses tool, then handback resumes it
                        tk = bridge.request_user_takeover('s-a', target_url='https://example.org/a')
                        self.assertEqual(bridge.get_control_state('s-a')['control_owner'], 'human')
                        paused = json.loads(fake_registry.dispatch(TOOL_NAME, {'url': 'https://example.org/blocked'}))
                        self.assertEqual(paused['code'], 'HANDOFF_REQUIRED')
                        bridge.return_control_to_agent(tk['handoff_id'])
                        self.assertEqual(bridge.get_control_state('s-a')['control_owner'], 'agent')

                        # Download through NativeBrowserBridge lands in env:host:a handoff_dir
                        rec = bridge.download_to_environment(
                            's-a', filename='output.txt', data=b'hello-handoff', environment_id='env:host:a',
                        )
                        self.assertEqual(Path(rec['path']).read_bytes(), b'hello-handoff')
                        self.assertEqual(len(bridge.list_environment_downloads('s-a')['downloads']), 2)
            finally:
                try:
                    asyncio.run_coroutine_threadsafe(service.shutdown(), loop).result(3)
                except BrowserHostError:
                    pass
                loop.call_soon_threadsafe(loop.stop)
                thread.join(3)
                loop.close()


_EGOLITE_INFO = discover_egolite_app()


@unittest.skipUnless(_EGOLITE_INFO['ready'], 'live /Applications/ego lite.app required')
class W09LiveEgoLiteProbeTests(unittest.TestCase):
    """LIVE probes against real /Applications/ego lite.app (NOT mocked)."""

    def test_live_egolite_bundle_isolation_persistence_takeover_and_download_handoff(self):
        # Verify real EgoLite metadata
        self.assertEqual(_EGOLITE_INFO['bundle_id'], 'com.citrolabs.ego.lite')
        self.assertTrue(bool(_EGOLITE_INFO['version']))
        self.assertTrue(bool(_EGOLITE_INFO['framework_version']))

        # Spin up a local loopback HTTP fixture server (cookie/storage + real file download)
        download_payload = b'EGOLITE-LIVE-V17-DOWNLOAD-ARTIFACT-2026\n'
        expected_sha256 = hashlib.sha256(download_payload).hexdigest()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.path.startswith('/login'):
                    token = self.path.split('token=')[-1] if 'token=' in self.path else 'default'
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Set-Cookie', f'mimi_auth={token}; Path=/; Max-Age=3600')
                    self.end_headers()
                    self.wfile.write(
                        f'<html><body><h1 id="status">logged-in:{token}</h1>'
                        f'<script>localStorage.setItem("mimi_user", "{token}");</script>'
                        f'<a id="dl" href="/artifact.txt" download="task_report.txt">Download</a>'
                        f'</body></html>'.encode('utf-8')
                    )
                elif self.path == '/whoami':
                    cookie = self.headers.get('Cookie', '')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.end_headers()
                    self.wfile.write(
                        f'<html><body><pre id="cookie">{cookie}</pre>'
                        f'<pre id="ls"></pre>'
                        f'<script>document.getElementById("ls").textContent = localStorage.getItem("mimi_user") || "NONE";</script>'
                        f'</body></html>'.encode('utf-8')
                    )
                elif self.path == '/artifact.txt':
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/plain; charset=utf-8')
                    self.send_header('Content-Disposition', 'attachment; filename="task_report.txt"')
                    self.send_header('Content-Length', str(len(download_payload)))
                    self.end_headers()
                    self.wfile.write(download_payload)
                else:
                    self.send_response(404)
                    self.end_headers()

        httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        base_url = f'http://127.0.0.1:{httpd.server_port}'
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()

        async def scenario():
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                store = EnvironmentProfileStore(root / 'profiles')
                env_a = _make_env(root, environment_id='env:host:live-a', session_id='sess-live-a')
                env_b = _make_env(root, environment_id='env:host:live-b', session_id='sess-live-b')

                # 1. Launch TWO concurrent isolated persistent EgoLite sessions
                lease_a = store.acquire('env:host:live-a', 'sess-live-a')
                lease_b = store.acquire('env:host:live-b', 'sess-live-b')
                eng_a = eng_b = eng_a2 = None
                try:
                    eng_a, eng_b = await asyncio.gather(
                        BrowserEngine.launch(
                            executable=_EGOLITE_INFO['executable'],
                            user_data_dir=lease_a.user_data_dir,
                            environment=env_a,
                            session_id='sess-live-a',
                            headless=True,
                        ),
                        BrowserEngine.launch(
                            executable=_EGOLITE_INFO['executable'],
                            user_data_dir=lease_b.user_data_dir,
                            environment=env_b,
                            session_id='sess-live-b',
                            headless=True,
                        ),
                    )
                    self.assertEqual(eng_a.transport_mode, 'egolite_persistent')
                    self.assertEqual(eng_b.transport_mode, 'egolite_persistent')

                    # Login only in session A; verify session B sees ZERO cookies/localStorage from A!
                    await eng_a.navigate(f'{base_url}/login?token=alice_live_token')
                    await eng_b.navigate(f'{base_url}/whoami')
                    b_cookie = await eng_b._page.locator('#cookie').inner_text()
                    b_ls = await eng_b._page.locator('#ls').inner_text()
                    self.assertNotIn('alice_live_token', b_cookie)
                    self.assertEqual(b_ls, 'NONE')

                    # 2. Live download via EgoLite -> lands in env_a.handoff_dir with verified SHA-256!
                    dl_receipt = await eng_a.download_from_trigger(
                        lambda: eng_a._page.locator('#dl').click(),
                    )
                    self.assertEqual(dl_receipt['environment_id'], 'env:host:live-a')
                    self.assertEqual(dl_receipt['handoff_dir'], str(Path(env_a['handoff_dir']).resolve()))
                    self.assertEqual(dl_receipt['filename'], 'task_report.txt')
                    self.assertEqual(dl_receipt['sha256'], expected_sha256)
                    self.assertEqual(Path(dl_receipt['path']).read_bytes(), download_payload)
                    # Session B's handoff_dir does NOT have A's download
                    self.assertEqual(list(Path(env_b['handoff_dir']).iterdir()), [])

                    # 3. Clean disconnect/close of both sessions
                    await eng_a.close()
                    await eng_b.close()
                    eng_a = eng_b = None
                finally:
                    if eng_a is not None and not eng_a._closed:
                        await eng_a.close()
                    if eng_b is not None and not eng_b._closed:
                        await eng_b.close()
                    lease_a.close(clean=True)
                    lease_b.close(clean=True)

                # 4. Restart session A -> persistent profile preserves cookies & localStorage!
                lease_a2 = store.acquire('env:host:live-a', 'sess-live-a')
                try:
                    eng_a2 = await BrowserEngine.launch(
                        executable=_EGOLITE_INFO['executable'],
                        user_data_dir=lease_a2.user_data_dir,
                        environment=env_a,
                        session_id='sess-live-a',
                        headless=True,
                    )
                    await eng_a2.navigate(f'{base_url}/whoami')
                    persisted_cookie = await eng_a2._page.locator('#cookie').inner_text()
                    persisted_ls = await eng_a2._page.locator('#ls').inner_text()
                    self.assertIn('mimi_auth=alice_live_token', persisted_cookie)
                    self.assertEqual(persisted_ls, 'alice_live_token')

                    # 5. Live bidirectional takeover/handback on real EgoLite via BrowserHostService
                    loop = asyncio.get_running_loop()
                    service = BrowserHostService(loop, lambda **kw: True)
                    ref = _make_ref(90)
                    authority = AtomicSessionAuthority(
                        ref, eng_a2, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION,
                    )
                    bound = BoundBrowserSession(
                        eng_a2, authority, ref, cb.validate_cb_operational_request, cb.validate_cb_result,
                    )
                    await service.register(
                        principal='p', profile='q', session_id='sess-live-a',
                        reference=ref, bound=bound, authority=authority,
                        viewport={'width': 1366, 'height': 900},
                        close_callback=eng_a2.close,
                        environment=env_a,
                    )
                    # Request user takeover directly on owner loop via HandoffCoordinator
                    hoff = service.handoffs.request_user_takeover(
                        session_id='sess-live-a',
                        target_url=f'{base_url}/whoami',
                        environment_id='env:host:live-a',
                        egolite_ready=True,
                    )
                    self.assertEqual(hoff['code'], HANDOFF_CODE_REQUIRED)
                    with self.assertRaises(BrowserHostError) as blocked:
                        await service.agent_call(
                            principal='p', profile='q', session_id='sess-live-a',
                            reference=ref, operation='navigate',
                            payload={'url': f'{base_url}/login?token=should_not_run'},
                            environment_id='env:host:live-a',
                        )
                    self.assertEqual(blocked.exception.code, 'HANDOFF_REQUIRED')

                    # Return control to agent and verify agent can navigate live EgoLite again
                    resumed = service.handoffs.resume_after_user_auth(
                        hoff['handoff_id'], user_confirmed=True,
                    )
                    self.assertEqual(resumed['code'], HANDOFF_CODE_RESUMED)
                    ok_res, _ = await service.agent_call(
                        principal='p', profile='q', session_id='sess-live-a',
                        reference=ref, operation='navigate',
                        payload={'url': f'{base_url}/login?token=resumed_agent_token'},
                        environment_id='env:host:live-a',
                    )
                    self.assertEqual(ok_res['outcome'], 'success')
                    h1_text = await eng_a2._page.locator('#status').inner_text()
                    self.assertEqual(h1_text, 'logged-in:resumed_agent_token')

                    await service.shutdown()
                    eng_a2 = None
                finally:
                    if eng_a2 is not None and not eng_a2._closed:
                        await eng_a2.close()
                    lease_a2.close(clean=True)

        try:
            asyncio.run(scenario())
        finally:
            httpd.shutdown()
            httpd.server_close()
            srv_thread.join(3)


if __name__ == '__main__':
    unittest.main()
