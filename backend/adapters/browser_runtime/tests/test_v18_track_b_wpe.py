"""Track B unit & integration tests: WPE WebKit 2.54.x native driver, 8-interface contract,
Selkies Normal/Performance hot-switch & WS loopback, AT-SPI perception redaction.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import threading
import unittest

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.actions import AGENT_INTERFACES, WPEAgentContract
from adapters.browser_runtime.engine import (
    BoundBrowserSession,
    BrowserEngine,
    ENGINE_FAMILY_WPE,
    EnvironmentTransportError,
    WPEBrowserTransport,
    WPENativeDriver,
)
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.perception import normalize_atspi_tree, redact_ax_tree
from adapters.browser_runtime.profiles import EnvironmentProfileStore
from adapters.browser_runtime.selkies_stream import (
    SelkiesStreamManager,
    SelkiesTransportError,
    probe_encoder_capabilities,
    run_ws_loopback_probe,
)
from adapters.browser_runtime.perception import REDACTED_VALUE
from adapters.browser_runtime.takeover import AtomicSessionAuthority, HandoffCoordinator
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, _png_bytes


def _vm_env(root: Path, *, environment_id: str = 'env:vm:lima-wpe-1', session_id: str = 'sess-wpe-1') -> dict:
    ws = root / 'workspace'
    ho = root / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': environment_id,
        'node_id': 'node:local',
        'session_id': session_id,
        'lease_id': f'lease:{session_id}',
        'kind': 'vm',
        'provider': 'lima',
        'os': 'linux',
        'arch': 'arm64',
        'capabilities': ['shell', 'files', 'browser', 'gui'],
        'lifecycle_state': 'running',
        'workspace_root': str(ws),
        'handoff_dir': str(ho),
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


class TrackBWpeDriverAndContractTests(unittest.TestCase):
    def test_wpe_native_launch_forbids_cdp_shim_and_host_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = _vm_env(root)

            # CDP shim on WPE path is strictly rejected
            with self.assertRaises(EnvironmentTransportError) as cdp_err:
                asyncio.run(
                    BrowserEngine.launch(
                        engine_family=ENGINE_FAMILY_WPE,
                        cdp_url='http://127.0.0.1:9222',
                        environment=env,
                        session_id='sess-wpe-1',
                    )
                )
            self.assertEqual(cdp_err.exception.code, 'CDP_SHIM_FORBIDDEN')

            with self.assertRaises(EnvironmentTransportError) as drv_err:
                WPENativeDriver(environment=env, cdp_url='http://127.0.0.1:9222')
            self.assertEqual(drv_err.exception.code, 'CDP_SHIM_FORBIDDEN')

            # Native WPE launch succeeds with cdp_enabled=False and engine_family='wpe-webkit'
            backend = InMemoryWPEBackend(wpe_version='2.54.3', wpe_platform='wayland', gpu_accel=False)
            driver = asyncio.run(
                BrowserEngine.launch_wpe(
                    environment=env,
                    session_id='sess-wpe-1',
                    user_data_dir=root / 'profile',
                    backend=backend,
                )
            )
            try:
                self.assertIsNone(driver.cdp_url)
                meta = driver.environment_metadata()
                self.assertEqual(meta['engine_family'], 'wpe-webkit')
                self.assertEqual(meta['wpe_version'], '2.54.3')
                self.assertFalse(meta['cdp_enabled'])
                self.assertFalse(meta['gpu_accel'])
                self.assertEqual(meta['transport_mode'], 'wpe_native_vm')
            finally:
                asyncio.run(driver.close())

    def test_eight_interfaces_generation_fencing_and_unknown_commit_semantics(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = _vm_env(root)
            elements = [
                {'role': 'heading', 'name': 'Mimi Sign In', 'bounds': [10, 10, 300, 40]},
                {'role': 'text', 'name': 'Username', 'value': 'alice', 'bounds': [10, 60, 220, 32], 'focused': True},
                {'role': 'password text', 'name': 'Password', 'input_type': 'password', 'value': 's3cr3t-pass!', 'bounds': [10, 100, 220, 32]},
                {'role': 'push button', 'name': 'Submit', 'bounds': [10, 145, 120, 36]},
            ]
            backend = InMemoryWPEBackend(elements=elements)
            driver = WPENativeDriver(environment=env, backend=backend, session_id='sess-wpe-1', profile_dir=root / 'prof')
            asyncio.run(driver.start())
            streams = SelkiesStreamManager(is_vz_guest=True)
            streams.open_stream(
                session_id='sess-wpe-1',
                environment_id=env['environment_id'],
                profile_dir=str(root / 'prof'),
            )
            contract = WPEAgentContract(driver, streams=streams)

            async def _flow():
                self.assertEqual(len(AGENT_INTERFACES), 8)
                obs = await contract.observe()
                self.assertTrue(obs['ok'])
                self.assertEqual(obs['snapshot']['scene_generation'], 1)
                self.assertEqual(obs['snapshot']['window_generation'], 1)

                # Password value redacted in perception
                pw_nodes = [e for e in obs['snapshot']['elements'] if e['label'] == 'Password']
                self.assertEqual(len(pw_nodes), 1)
                self.assertTrue(pw_nodes[0]['sensitive'])
                self.assertTrue(pw_nodes[0]['redacted'])
                self.assertEqual(pw_nodes[0]['value'], REDACTED_VALUE)

                # Stale generation rejected before touching backend
                stale = await contract.act('click', {'x': 20, 'y': 155}, expected_scene_generation=999)
                self.assertFalse(stale['ok'])
                self.assertEqual(stale['code'], 'STALE_SCENE_GENERATION')

                # Batch advances generation cleanly
                batch_res = await contract.batch(
                    [
                        {'action': 'navigate', 'params': {'url': 'https://example.test/login'}},
                        {'action': 'click', 'params': {'x': 20, 'y': 155}},
                    ],
                    expected_scene_generation=1,
                )
                self.assertTrue(batch_res['ok'])
                self.assertGreaterEqual(batch_res['scene_generation'], 3)
                self.assertEqual(batch_res['window_generation'], 2)

                # Verify readback
                ver = await contract.verify(expected_url='https://example.test/login', expected_text='Mimi Sign In')
                self.assertTrue(ver['ok'])

                # Workspace + opaque credential
                ws = await contract.workspace()
                self.assertEqual(ws['environment']['engine_family'], 'wpe-webkit')
                cred = await contract.credential('bind', provider_id='corp-sso', credential_ref='super-secret-raw-password')
                self.assertNotIn('super-secret-raw-password', str(cred))

                # Handoff + resume
                hoff = await contract.handoff(reason='login', target_url='https://example.test/login', provider_id='corp-sso')
                self.assertEqual(hoff['status'], 'waiting_user')
                blocked_act = await contract.act('click', {'x': 20, 'y': 155})
                self.assertEqual(blocked_act['code'], 'HANDOFF_REQUIRED')
                resumed = await contract.resume(hoff['handoff_id'], user_confirmed=True)
                self.assertEqual(resumed['status'], 'resumed')

                # Unconfirmed commit -> UNKNOWN state, blocks further mutations until observe(reconcile=True)
                backend.fail_on_action = 'key'
                unk = await contract.act('key', {'key': 'Enter'})
                self.assertFalse(unk['ok'])
                self.assertEqual(unk['status'], 'UNKNOWN')
                self.assertEqual(driver.commit_status, 'UNKNOWN')

                blocked = await contract.act('click', {'x': 10, 'y': 10})
                self.assertEqual(blocked['status'], 'UNKNOWN')
                self.assertEqual(blocked['code'], 'COMMIT_UNKNOWN')

                backend.fail_on_action = None
                rec = await contract.observe(reconcile=True)
                self.assertTrue(rec['ok'])
                self.assertTrue(rec['reconciled'])
                self.assertEqual(driver.commit_status, 'CONFIRMED')
                await driver.close()

            asyncio.run(_flow())

    def test_selkies_normal_performance_hotswitch_reconnect_and_ws_loopback(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = SelkiesStreamManager(is_vz_guest=True)
            caps = probe_encoder_capabilities(is_vz_guest=True)
            self.assertFalse(caps['gpu_accel'])
            self.assertFalse(caps['webcodecs_available'])
            self.assertTrue(caps['software_fallback'])

            # Real WebSocket loopback probe delivers normal frame + mode-switch keyframe
            frame = _png_bytes(32, 32)
            probe = run_ws_loopback_probe(
                mgr,
                session_id='sess-selkies-1',
                environment_id='env:vm:lima-wpe-1',
                profile_dir=td,
                frame_bytes=frame,
            )
            self.assertEqual(probe['frames_delivered'], 2)
            self.assertEqual(probe['messages'][0]['mode'], 'normal')
            self.assertEqual(probe['messages'][0]['scroll_delta']['dy'], 120)
            self.assertEqual(probe['messages'][1]['mode'], 'performance')
            self.assertTrue(probe['messages'][1]['keyframe'])

            # Verify session, profile, input owner & generation preserved across Normal <-> Performance
            before_id = probe['stream_state']['stream_id']
            mgr.sync_generation('sess-selkies-1', scene_generation=7, window_generation=3, input_owner='human')
            back_normal = mgr.switch_mode('sess-selkies-1', 'normal')
            self.assertEqual(back_normal['stream_id'], before_id)
            self.assertEqual(back_normal['profile_dir'], td)
            self.assertEqual(back_normal['input_owner'], 'human')
            self.assertEqual(back_normal['scene_generation'], 7)
            self.assertEqual(back_normal['window_generation'], 3)
            self.assertTrue(back_normal['keyframe_required'])

            # Disconnect / reconnect recovery + stale token rejection
            token = mgr.get_reconnect_token('sess-selkies-1')
            mgr.disconnect('sess-selkies-1')
            with self.assertRaises(SelkiesTransportError) as bad_tok:
                mgr.reconnect('sess-selkies-1', reconnect_token='stale-token')
            self.assertEqual(bad_tok.exception.code, 'STALE_RECONNECT_TOKEN')

            reconn = mgr.reconnect('sess-selkies-1', reconnect_token=token)
            self.assertTrue(reconn['connected'])
            self.assertTrue(reconn['keyframe_required'])
            self.assertEqual(reconn['reconnect_count'], 1)
            self.assertEqual(reconn['stream_id'], before_id)

    def test_atspi_perception_redacts_passwords_and_secrets(self):
        raw_nodes = [
            {
                'role': 'text',
                'name': 'Authorization Header',
                'value': 'Bearer abcdefgh123456',
                'bounds': {'x': 0, 'y': 0, 'w': 100, 'h': 20},
            },
            {
                'role': 'password text',
                'name': 'PIN',
                'value': '994422',
                'bounds': [10, 30, 80, 24],
            },
        ]
        redacted = redact_ax_tree(raw_nodes)
        self.assertIn('REDACTED', redacted[0]['value'])
        self.assertNotIn('abcdefgh123456', redacted[0]['value'])
        self.assertEqual(redacted[1]['value'], REDACTED_VALUE)
        snap = normalize_atspi_tree(
            raw_nodes,
            session_id='sess-ax',
            environment_id='env:vm:lima-wpe-1',
            frame_bytes=_png_bytes(8, 8),
        )
        self.assertEqual(snap.elements[1].value, REDACTED_VALUE)
        self.assertTrue(snap.elements[1].sensitive)

    def test_profile_store_wpe_locks_and_host_service_stream_mode(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = EnvironmentProfileStore(root / 'profiles')
            lease = store.acquire('env:vm:lima-wpe-1', 'sess-wpe-host', engine_family='wpe-webkit')
            (lease.user_data_dir / 'wpe-profile.lock').write_text('stale', encoding='utf-8')
            lease.close(clean=False)
            reaped = store.reap_stale_profiles()
            self.assertEqual(len(reaped), 1)
            self.assertIn('wpe-profile.lock', reaped[0]['removed_markers'])

            env = _vm_env(root, session_id='sess-wpe-host')
            driver = WPENativeDriver(
                environment=env,
                backend=InMemoryWPEBackend(),
                session_id='sess-wpe-host',
                profile_dir=lease.user_data_dir,
            )

            loop = asyncio.new_event_loop()
            t = threading.Thread(target=loop.run_forever, daemon=True)
            t.start()
            try:
                loop_fut = asyncio.run_coroutine_threadsafe(driver.start(), loop)
                loop_fut.result(5)
                ref = _make_ref(10)
                auth = AtomicSessionAuthority(ref, driver, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
                bound = BoundBrowserSession(driver, auth, ref, cb.validate_cb_operational_request, cb.validate_cb_result)
                svc = BrowserHostService(loop, lambda **_kw: True)
                asyncio.run_coroutine_threadsafe(
                    svc.register(
                        principal='p',
                        profile='q',
                        session_id='sess-wpe-host',
                        reference=ref,
                        bound=bound,
                        authority=auth,
                        viewport={'width': 1280, 'height': 800},
                        close_callback=driver.close,
                        environment=env,
                    ),
                    loop,
                ).result(5)
                ident = {'authenticated': True, 'principal': 'p', 'profile': 'q'}
                s1 = svc.call('stream_status', {'session_id': 'sess-wpe-host'}, ident)
                self.assertEqual(s1['mode'], 'normal')
                s2 = svc.call('stream_mode', {'session_id': 'sess-wpe-host', 'mode': 'performance'}, ident)
                self.assertEqual(s2['mode'], 'performance')
                self.assertEqual(s2['stream_id'], s1['stream_id'])
                self.assertTrue(s2['session_preserved'])
                asyncio.run_coroutine_threadsafe(svc.shutdown(), loop).result(5)
            finally:
                loop.call_soon_threadsafe(loop.stop)
                t.join(timeout=5)
                loop.close()


if __name__ == '__main__':
    unittest.main()
