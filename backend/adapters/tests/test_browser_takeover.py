import asyncio
from contextlib import contextmanager, ExitStack
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import (
    BoundBrowserSession,
    BrowserEngine,
    discover_egolite_app,
    discover_executable,
)
from adapters.browser_runtime.host import BrowserHostError, BrowserHostService
from adapters.browser_runtime.takeover import (
    AtomicSessionAuthority,
    HANDOFF_BROWSER_APP,
    HANDOFF_CODE_CANCELLED,
    HANDOFF_CODE_REQUIRED,
    HANDOFF_CODE_RESUMED,
    HANDOFF_REASONS,
    HandoffCoordinator,
    REDACTED_VALUE,
    classify_handoff_gate,
    redact_sensitive_data,
    sanitize_url_origin,
)
from deploy.mimi_cli.native_browser_bridge import TOOL_NAME, mount


def _make_png(w: int, h: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack('>I', len(data))
            + tag
            + data
            + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw_rows = (b'\x00' + b'\x00' * (w * 3)) * h
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
        + chunk(b'IDAT', zlib.compress(raw_rows))
        + chunk(b'IEND', b'')
    )


class _FakeEngine:
    def __init__(self):
        self.calls = []
        self.closed = False

    async def screenshot(self):
        self.calls.append(('screenshot',))
        return _make_png(4, 3)

    async def click(self, x, y):
        self.calls.append(('click', x, y))

    async def key(self, key):
        self.calls.append(('key', key))

    async def navigate(self, url):
        self.calls.append(('navigate', url))

    async def close(self):
        self.closed = True
        self.calls.append(('close',))


class _FakeBrowserFacade:
    """Minimal OwnedBrowser-compatible facade backed by BrowserHostService."""

    def __init__(self, loop, service, authority, reference, engine, scope):
        self.loop = loop
        self.service = service
        self._authority = authority
        self._reference = reference
        self._engine = engine
        self._scope = scope
        self._closed = False
        self._closing = False

    def call(self, operation, payload, identity):
        return self.service.call(operation, payload, identity)

    def navigate(self, principal, profile, session_id, url):
        async def _go():
            current = await self._authority.query()
            return await self.service.agent_call(
                principal=principal,
                profile=profile,
                session_id=session_id,
                reference=current['session'],
                operation='navigate',
                payload={'url': url},
            )

        return asyncio.run_coroutine_threadsafe(_go(), self.loop).result(3)


class _FakeRegistry:
    def __init__(self):
        self._entries = {}

    def get_entry(self, name):
        return self._entries.get(name)

    def register(self, *, name, toolset, schema, handler):
        self._entries[name] = SimpleNamespace(
            name=name, toolset=toolset, schema=schema, handler=handler
        )

    def deregister(self, name):
        self._entries.pop(name, None)

    def dispatch(self, name, args):
        return self._entries[name].handler(args)


class EgoLiteDiscoveryTests(unittest.TestCase):
    def test_absent_bundle_reports_unready_without_fabricating(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / 'ego lite.app'
            info = discover_egolite_app(missing)
            self.assertEqual(info['browser_app'], 'ego_lite')
            self.assertFalse(info['available'])
            self.assertFalse(info['ready'])
            self.assertIsNone(info['executable'])
            self.assertEqual(info['reason'], 'egolite_bundle_missing')
            with patch.dict(os.environ, {'FRUGAL_BROWSER_EXECUTABLE': '', 'MIMI_EGOLITE_APP': str(missing)}):
                self.assertIsNone(discover_executable())

    def test_bundle_without_executable_is_not_ready(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / 'ego lite.app'
            (bundle / 'Contents' / 'MacOS').mkdir(parents=True)
            info = discover_egolite_app(bundle)
            self.assertFalse(info['available'])
            self.assertFalse(info['ready'])
            self.assertEqual(info['reason'], 'egolite_executable_missing')

    def test_valid_bundle_discovers_executable_and_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / 'ego lite.app'
            macos = bundle / 'Contents' / 'MacOS'
            macos.mkdir(parents=True)
            exe = macos / 'ego lite'
            exe.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            exe.chmod(0o755)
            (bundle / 'Contents' / 'Info.plist').write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
                '<plist version="1.0"><dict>'
                '<key>CFBundleIdentifier</key><string>com.citrolabs.ego.lite</string>'
                '<key>CFBundleExecutable</key><string>ego lite</string>'
                '<key>CFBundleShortVersionString</key><string>0.6.3.17</string>'
                '</dict></plist>',
                encoding='utf-8',
            )
            info = discover_egolite_app(bundle)
            self.assertTrue(info['available'])
            self.assertTrue(info['ready'])
            self.assertEqual(info['bundle_id'], 'com.citrolabs.ego.lite')
            self.assertEqual(info['version'], '0.6.3.17')
            self.assertEqual(info['executable'], str(exe))
            with patch.dict(os.environ, {'FRUGAL_BROWSER_EXECUTABLE': '', 'MIMI_EGOLITE_APP': str(bundle)}):
                self.assertEqual(discover_executable(), str(exe))

    def test_local_applications_egolite_if_installed(self):
        app_path = Path('/Applications/ego lite.app')
        info = discover_egolite_app(app_path)
        if app_path.is_dir():
            self.assertTrue(info['available'])
            self.assertTrue(info['ready'])
            self.assertEqual(info['bundle_id'], 'com.citrolabs.ego.lite')
            self.assertTrue(Path(info['executable']).is_file())
        else:
            self.assertFalse(info['available'])
            self.assertFalse(info['ready'])


class HandoffSecurityAndStateTests(unittest.TestCase):
    def test_sanitize_url_origin_strips_userinfo_path_query_and_fragment(self):
        origin = sanitize_url_origin(
            'HTTPS://alice:supersecret@login.Example.com:8443/oauth/authorize?token=tok_123&otp=999999#frag'
        )
        self.assertEqual(origin, 'https://login.example.com:8443')
        self.assertNotIn('alice', origin)
        self.assertNotIn('supersecret', origin)
        self.assertNotIn('tok_123', origin)
        self.assertNotIn('999999', origin)

    def test_redact_sensitive_data_strips_all_secret_categories(self):
        raw = {
            'handoff_id': 'hoff_123',
            'reason': 'payment',
            'password': 'my-raw-password',
            'otp': '482910',
            'cookies': 'sessionid=secret_cookie_val',
            'authorization': 'Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig',
            'auth_headers': {'Authorization': 'Basic dXNlcjpwYXNz', 'Cookie': 'sid=abc'},
            'payment_inputs': {'card_number': '4111 1111 1111 1111', 'cvv': '914', 'exp_month': '12'},
            'note': 'Authorization: Bearer topsecret_token_999 and otp=123456 card 4111-2222-3333-4444',
        }
        redacted = redact_sensitive_data(raw)
        serialized = json.dumps(redacted)
        for forbidden in (
            'my-raw-password',
            '482910',
            'secret_cookie_val',
            'eyJhbGciOiJIUzI1NiJ9',
            'dXNlcjpwYXNz',
            'sid=abc',
            '4111 1111 1111 1111',
            '914',
            'topsecret_token_999',
            '123456',
            '4111-2222-3333-4444',
        ):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(redacted['handoff_id'], 'hoff_123')
        self.assertEqual(redacted['reason'], 'payment')
        self.assertEqual(redacted['password'], REDACTED_VALUE)
        self.assertEqual(redacted['otp'], REDACTED_VALUE)

    def test_classify_handoff_gate_covers_all_seam05_reasons(self):
        self.assertEqual(classify_handoff_gate(url='https://bank.example/login', has_password_field=True), 'login')
        self.assertEqual(classify_handoff_gate(url='https://bank.example/verify', has_mfa=True), 'mfa')
        self.assertEqual(classify_handoff_gate(url='https://shop.example/checkout', has_payment_field=True), 'payment')
        self.assertEqual(classify_handoff_gate(url='https://site.example/challenge', has_captcha=True), 'captcha')
        self.assertIsNone(classify_handoff_gate(url='https://docs.example/articles/123', title='Documentation'))

    def test_coordinator_state_machine_all_reasons_resume_and_cancel(self):
        ready_flag = [True]
        emitted = []
        coord = HandoffCoordinator(
            readiness_check=lambda _sid, _rec: ready_flag[0],
            event_sink=emitted.append,
        )
        for reason in sorted(HANDOFF_REASONS):
            sid = f'sess-{reason}'
            res = coord.request_handoff(
                session_id=sid,
                reason=reason,
                target_url=f'https://u:pw@portal.example/{reason}?token=sec123',
                provider_id='bilibili',
                details={'password': 'secret-value', 'otp': '654321'},
            )
            self.assertEqual(res['status'], 'waiting_user')
            self.assertEqual(res['code'], HANDOFF_CODE_REQUIRED)
            self.assertEqual(res['auth_state'], 'AUTH_REQUIRED')
            self.assertTrue(res['paused'])
            self.assertTrue(coord.is_session_paused(sid))
            self.assertTrue(coord.is_screenshot_blocked(sid))

            evt = res['event']
            self.assertEqual(evt['contract'], 'mimi-ui/1')
            self.assertEqual(evt['type'], 'browser.handoff')
            self.assertEqual(evt['payload']['browser_app'], HANDOFF_BROWSER_APP)
            self.assertEqual(evt['payload']['reason'], reason)
            self.assertEqual(evt['payload']['target_url_origin'], 'https://portal.example')
            self.assertEqual(evt['payload']['status'], 'waiting_user')
            self.assertNotIn('secret-value', json.dumps(res))
            self.assertNotIn('654321', json.dumps(res))
            self.assertNotIn('sec123', json.dumps(res))

            # Cannot resume without explicit user confirmation.
            with self.assertRaises(PermissionError):
                coord.resume_after_user_auth(res['handoff_id'], user_confirmed=False)
            self.assertTrue(coord.is_session_paused(sid))

            # Cannot resume when live session is not ready.
            ready_flag[0] = False
            with self.assertRaises(RuntimeError):
                coord.resume_after_user_auth(res['handoff_id'], user_confirmed=True)
            self.assertTrue(coord.is_session_paused(sid))

            # Resumes cleanly once user confirmed AND live session is ready.
            ready_flag[0] = True
            resumed = coord.resume_after_user_auth(res['handoff_id'], user_confirmed=True)
            self.assertEqual(resumed['status'], 'resumed')
            self.assertEqual(resumed['code'], HANDOFF_CODE_RESUMED)
            self.assertEqual(resumed['auth_state'], 'AUTHORIZED')
            self.assertFalse(coord.is_session_paused(sid))
            self.assertEqual(coord.auth_status('bilibili')['state'], 'AUTHORIZED')

        # Cancel path: zero retry/submit and cannot resume after cancel.
        req = coord.request_handoff(
            session_id='sess-cancel',
            reason='payment',
            target_url='https://pay.example/checkout?card_number=4111222233334444',
            provider_id='bilibili',
        )
        cancelled = coord.cancel_handoff(req['handoff_id'])
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['code'], HANDOFF_CODE_CANCELLED)
        self.assertEqual(cancelled['auth_state'], 'CANCELLED')
        self.assertFalse(cancelled['retry_allowed'])
        self.assertFalse(cancelled['submit_allowed'])
        self.assertFalse(coord.is_session_paused('sess-cancel'))
        self.assertEqual(coord.auth_status('bilibili')['auth_state'], 'CANCELLED')
        self.assertEqual(coord.auth_status('bilibili')['state'], 'AUTH_REQUIRED')
        with self.assertRaises(RuntimeError):
            coord.resume_after_user_auth(req['handoff_id'], user_confirmed=True)


class HostAndBridgeTakeoverIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        while not self.loop.is_running():
            pass
        self.identity = {'authenticated': True, 'principal': 'p', 'profile': 'q'}
        self.allowed = True
        self.service = BrowserHostService(
            self.loop,
            lambda principal, profile, session_id: self.allowed,
        )
        token = lambda n: 'opaque:' + format(n, '032x')
        self.ref = {
            'customer_domain': token(1),
            'identity': token(2),
            'profile_ref': token(3),
            'runtime_instance': token(4),
            'generation': 1,
            'control_owner': token(2),
        }
        self.engine = _FakeEngine()
        self.authority = AtomicSessionAuthority(
            self.ref,
            self.engine,
            cb.validate_cb_operational_request,
            cb.validate_cb_result,
            cb.CB_VERSION,
        )
        self.bound = BoundBrowserSession(
            self.engine,
            self.authority,
            self.ref,
            cb.validate_cb_operational_request,
            cb.validate_cb_result,
        )
        asyncio.run_coroutine_threadsafe(
            self.service.register(
                principal='p',
                profile='q',
                session_id='s',
                reference=self.ref,
                bound=self.bound,
                authority=self.authority,
                viewport={'width': 4, 'height': 3},
                close_callback=self.engine.close,
            ),
            self.loop,
        ).result(3)

    def tearDown(self):
        try:
            asyncio.run_coroutine_threadsafe(self.service.shutdown(), self.loop).result(3)
        except BrowserHostError:
            pass
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(3)
            self.loop.close()

    def test_host_pauses_agent_and_blocks_screenshots_during_handoff(self):
        handle = self.service.call('open', {'session_id': 's'}, self.identity)['handle']
        # Frame works normally before handoff.
        frame = self.service.call('frame', {'handle': handle, 'generation': 1}, self.identity)
        self.assertEqual(frame['frame']['mime'], 'image/png')

        # Request handoff for login -> context becomes paused, frames and agent_call are blocked.
        handoff = self.service.call(
            'handoff_request',
            {
                'session_id': 's',
                'reason': 'login',
                'target_url': 'https://auth.example/login?password=leaked',
                'provider_id': 'bilibili',
                'details': {'otp': '987654'},
            },
            self.identity,
        )
        self.assertEqual(handoff['status'], 'waiting_user')
        self.assertEqual(self.service.call('context', {'session_id': 's'}, self.identity)['availability'], 'paused')

        with self.assertRaises(BrowserHostError) as frame_err:
            self.service.call('frame', {'handle': handle, 'generation': 1}, self.identity)
        self.assertEqual(frame_err.exception.code, 'HANDOFF_REQUIRED')

        with self.assertRaises(BrowserHostError) as agent_err:
            asyncio.run_coroutine_threadsafe(
                self.service.agent_call(
                    principal='p',
                    profile='q',
                    session_id='s',
                    reference=self.ref,
                    operation='navigate',
                    payload={'url': 'https://auth.example/submit'},
                ),
                self.loop,
            ).result(3)
        self.assertEqual(agent_err.exception.code, 'HANDOFF_REQUIRED')
        self.assertEqual([c for c in self.engine.calls if c[0] == 'navigate'], [])

        # Unconfirmed resume is rejected.
        with self.assertRaises(BrowserHostError) as confirm_err:
            self.service.call(
                'handoff_resume',
                {'session_id': 's', 'handoff_id': handoff['handoff_id'], 'user_confirmed': False},
                self.identity,
            )
        self.assertEqual(confirm_err.exception.code, 'AUTH_REQUIRED')

        # Confirmed resume restores agent navigation & frame capture.
        resumed = self.service.call(
            'handoff_resume',
            {'session_id': 's', 'handoff_id': handoff['handoff_id'], 'user_confirmed': True},
            self.identity,
        )
        self.assertEqual(resumed['status'], 'resumed')
        self.assertEqual(resumed['code'], HANDOFF_CODE_RESUMED)
        self.assertEqual(self.service.call('context', {'session_id': 's'}, self.identity)['availability'], 'available')
        asyncio.run_coroutine_threadsafe(
            self.service.agent_call(
                principal='p',
                profile='q',
                session_id='s',
                reference=self.ref,
                operation='navigate',
                payload={'url': 'https://auth.example/dashboard'},
            ),
            self.loop,
        ).result(3)
        self.assertEqual(self.engine.calls[-1], ('navigate', 'https://auth.example/dashboard'))

    def test_native_browser_bridge_handoff_no_secret_leak_to_logs_stdout_or_sqlite(self):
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
        ui26_nt.validate_ref = lambda _runner, _ref: {'effective_native_sid': 's', 'generation': 1}

        facade = _FakeBrowserFacade(self.loop, self.service, self.authority, self.ref, self.engine, ('p', 'q', 's'))
        app = SimpleNamespace(services={
            'browser_runtime': facade,
            'ui26.identity_for': lambda _sel: dict(self.identity),
            'mimi_profiles': SimpleNamespace(
                call=lambda _auth, _op, sid: {'native_sid': sid, 'state': 'active', 'available': True}
            ),
        })
        service_obj = SimpleNamespace(closed=False)
        runner = SimpleNamespace(_mimi_orchestration=service_obj)
        kernel = SimpleNamespace(runner=runner)
        turn = SimpleNamespace(ui26_turn_ref={'scope': ('p', 'q'), 'operation_id': 'op-1'}, session_id='s')
        agent = SimpleNamespace(session_id='s')

        with tempfile.TemporaryDirectory() as td:
            missing_bundle = Path(td) / 'missing-ego.app'
            sink_events = []
            stdout_buf = io.StringIO()
            with ExitStack() as stack:
                stack.enter_context(patch.dict(sys.modules, {
                    'tools': tools_pkg,
                    'tools.registry': tools_reg,
                    'mimi_orchestration': mimi_pkg,
                    'mimi_orchestration.gateway': mimi_gw,
                    'ui26_native_turn': ui26_nt,
                }))
                bridge = mount(
                    app,
                    kernel,
                    egolite_app_path=missing_bundle,
                    event_sink=sink_events.append,
                )
                stack.callback(bridge.close)

                # Absent EgoLite bundle must never fabricate readiness.
                disc = bridge.discover_egolite()
                self.assertFalse(disc['ready'])
                self.assertEqual(disc['reason'], 'egolite_bundle_missing')

                with gateway_turn(runner, turn, agent):
                    # Normal navigation works before handoff.
                    ok_res = json.loads(fake_registry.dispatch(TOOL_NAME, {'url': 'https://example.com/home'}))
                    self.assertEqual(ok_res['status'], 'ok')

                    # Trigger MFA gate with secrets passed in URL & details -> redacted everywhere.
                    with patch('sys.stdout', stdout_buf):
                        hoff = bridge.inspect_page_gate(
                            's',
                            url='https://user:pw_topsecret@example.com/2fa?otp=778899&token=Bearer_abc123456',
                            has_mfa=True,
                            provider_id='bilibili',
                        )
                    self.assertEqual(hoff['status'], 'waiting_user')
                    self.assertEqual(hoff['reason'], 'mfa')
                    self.assertEqual(hoff['target_url_origin'], 'https://example.com')

                    # Automated tool navigation is paused immediately during handoff.
                    paused_res = json.loads(fake_registry.dispatch(TOOL_NAME, {'url': 'https://example.com/submit'}))
                    self.assertEqual(paused_res['status'], 'handoff_required')
                    self.assertEqual(paused_res['code'], 'HANDOFF_REQUIRED')
                    self.assertEqual(paused_res['auth_state'], 'AUTH_REQUIRED')
                    self.assertEqual([c for c in self.engine.calls if c[1] == 'https://example.com/submit'], [])

                    # Resume fails when require_egolite_app=True and EgoLite bundle is absent.
                    with self.assertRaises(RuntimeError):
                        bridge.resume_after_user_auth(
                            hoff['handoff_id'],
                            user_confirmed=True,
                            require_egolite_app=True,
                        )

                    # Resume succeeds when confirmed & live binding is ready (without requiring macOS bundle path).
                    resumed = bridge.resume_after_user_auth(hoff['handoff_id'], user_confirmed=True)
                    self.assertEqual(resumed['code'], HANDOFF_CODE_RESUMED)
                    self.assertEqual(bridge.get_auth_coordination('bilibili', session_id='s')['state'], 'AUTHORIZED')

                    # Navigating again works post-resume.
                    ok_after = json.loads(fake_registry.dispatch(TOOL_NAME, {'url': 'https://example.com/next'}))
                    self.assertEqual(ok_after['status'], 'ok')

                    # Cancel flow on payment gate: zero retry/submit.
                    pay = bridge.request_handoff(
                        session_id='s',
                        reason='payment',
                        target_url='https://pay.example/checkout?cvv=888',
                        details={'card_number': '4111111111111111', 'authorization': 'Bearer tok_secret_xyz'},
                    )
                    cancelled = bridge.cancel_handoff(pay['handoff_id'])
                    self.assertEqual(cancelled['status'], 'cancelled')
                    self.assertEqual(bridge.get_auth_coordination(session_id='s')['auth_state'], 'CANCELLED')

                    # Verify SQLite persistence of event logs contains zero secrets.
                    db = sqlite3.connect(Path(td) / 'audit.sqlite3')
                    try:
                        db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, body TEXT NOT NULL)')
                        for ev in bridge.events:
                            db.execute('INSERT INTO events (body) VALUES (?)', (json.dumps(ev),))
                        stored = '\n'.join(row[0] for row in db.execute('SELECT body FROM events').fetchall())
                    finally:
                        db.close()

                    combined = '\n'.join([stored, stdout_buf.getvalue(), json.dumps(sink_events)])
                    for secret in ('pw_topsecret', '778899', 'abc123456', '4111111111111111', 'tok_secret_xyz', '888'):
                        self.assertNotIn(secret, combined)

                    # SEAM-04 capability catalog integration check with provider auth records.
                    from deploy.mimi_cli.capabilities import build_capability_catalog
                    catalog = build_capability_catalog(
                        'cn',
                        runtime_verifications={'bilibili': True},
                        auth_statuses=bridge.handoffs.seam04_auth_records(),
                    )
                    bili = next(item for item in catalog if item['id'] == 'bilibili')
                    self.assertEqual(bili['availability'], 'READY')

                    # Resume must fail closed if the underlying browser session closes.
                    closed_handoff = bridge.request_handoff(
                        session_id='s',
                        reason='login',
                        target_url='https://example.com/relogin',
                    )
                    asyncio.run_coroutine_threadsafe(
                        self.bound.close(self.ref['identity'], self.ref),
                        self.loop,
                    ).result(3)
                    with self.assertRaises(RuntimeError):
                        bridge.resume_after_user_auth(closed_handoff['handoff_id'], user_confirmed=True)

                    # Reject secret/extra args cleanly on mimi_browser_navigate.
                    bad = json.loads(fake_registry.dispatch(
                        TOOL_NAME,
                        {'url': 'https://example.com', 'password': 'raw-password-never-accepted'},
                    ))
                    self.assertEqual(bad['status'], 'denied_or_unavailable')

    def test_bidirectional_cb_takeover_and_manual_handoff_visibility(self):
        # Raw C-B takeover updates handoff_status control_owner bidirectionally.
        opened = self.service.call('open', {'session_id': 's'}, self.identity)
        before = self.service.call('handoff_status', {'session_id': 's'}, self.identity)
        self.assertEqual(before['control_owner'], 'agent')
        self.assertFalse(before['human_takeover_active'])

        taken = self.service.call('takeover', {'handle': opened['handle'], 'generation': opened['generation']}, self.identity)
        during = self.service.call('handoff_status', {'session_id': 's'}, self.identity)
        self.assertEqual(during['control_owner'], 'human')
        self.assertTrue(during['human_takeover_active'])

        self.service.call('release', {'handle': taken['handle'], 'generation': taken['generation']}, self.identity)
        after = self.service.call('handoff_status', {'session_id': 's'}, self.identity)
        self.assertEqual(after['control_owner'], 'agent')
        self.assertFalse(after['human_takeover_active'])

        # User-initiated manual takeover pauses agent while keeping frame observable.
        manual = self.service.call(
            'handoff_request',
            {
                'session_id': 's',
                'reason': 'manual',
                'target_url': 'https://workspace.example/app',
                'initiated_by': 'user',
            },
            self.identity,
        )
        self.assertEqual(manual['initiated_by'], 'user')
        self.assertEqual(manual['control_owner'], 'human')
        self.assertFalse(manual['screenshot_blocked'])
        self.assertTrue(self.service.handoffs.is_session_paused('s'))
        self.assertFalse(self.service.handoffs.is_screenshot_blocked('s'))
        resumed = self.service.call(
            'handoff_resume',
            {'session_id': 's', 'handoff_id': manual['handoff_id'], 'user_confirmed': True},
            self.identity,
        )
        self.assertEqual(resumed['control_owner'], 'agent')


if __name__ == '__main__':
    unittest.main()
