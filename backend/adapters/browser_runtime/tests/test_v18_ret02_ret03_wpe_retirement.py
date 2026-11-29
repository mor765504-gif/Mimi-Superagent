"""RET02 & RET03 retirement tests: WPE WebKit sole runtime, legacy fail-closed, dependency isolation."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from adapters.browser_runtime.engine import (
    BrowserEngine,
    ENGINE_FAMILY_WPE,
    EnvironmentTransportError,
    discover_executable,
)
from adapters.browser_runtime.wpe_driver import (
    InMemoryWPEBackend,
    LimaWPEBackend,
    WPENativeDriver,
    _png_bytes,
)
from deploy.mimi_cli.mimi_vm_runtime import (
    CommandResult,
    audit_providers,
    probe_environment_capabilities,
)


REPO_ROOT = Path(__file__).resolve().parents[3]


def _vm_env(root: Path, *, session_id: str = 'sess-ret02') -> dict:
    ws = root / 'workspace'
    ho = root / 'handoff'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': 'env:vm:lima-ret02',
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


def _sh_exec_with_path(bin_dir: Path):
    """Run real POSIX /bin/sh commands against an isolated PATH directory."""
    env = {'PATH': f'{bin_dir}:/bin:/usr/bin'}

    def _exec(cmd: str) -> CommandResult:
        proc = subprocess.run(
            ['/bin/sh', '-c', cmd],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        return CommandResult(proc.returncode, proc.stdout, proc.stderr)

    return _exec


def _make_dummy_bin(directory: Path, name: str, *, content: str = '#!/bin/sh\nexit 0\n', mode: int = 0o755) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text(content, encoding='utf-8')
    target.chmod(mode)
    return target


class WpeRetirementAndFailClosedTests(unittest.TestCase):
    def test_legacy_browser_launch_and_discovery_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vm_env = _vm_env(root)

            # Omitting WPE, passing CDP URL, or requesting any legacy engine family must fail closed.
            rejected_calls = [
                {},
                {'engine_family': 'ego-lite'},
                {'engine_family': 'chromium'},
                {'engine_family': 'firefox'},
                {'cdp_url': 'http://127.0.0.1:9222'},
                {'allow_isolated_test_compat': True, 'environment': vm_env, 'session_id': 'sess-ret02'},
            ]
            for kwargs in rejected_calls:
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(EnvironmentTransportError) as err:
                        asyncio.run(BrowserEngine.launch(**kwargs))
                    self.assertEqual(err.exception.status, 410)
                    self.assertEqual(err.exception.code, 'LEGACY_BROWSER_ENGINE_RETIRED')

            with self.assertRaises(EnvironmentTransportError) as cdp_conn_err:
                asyncio.run(BrowserEngine.connect_over_cdp('http://127.0.0.1:9222'))
            self.assertEqual(cdp_conn_err.exception.code, 'LEGACY_BROWSER_ENGINE_RETIRED')

            # Production mode rejects allow_isolated_test_compat even without environment.
            with patch.dict(os.environ, {'MIMI_PRODUCTION': '1'}):
                with self.assertRaises(EnvironmentTransportError) as prod_err:
                    asyncio.run(BrowserEngine.launch(allow_isolated_test_compat=True))
                self.assertEqual(prod_err.exception.code, 'LEGACY_BROWSER_ENGINE_RETIRED')

            # WPE launch forbids CDP shims explicitly.
            with self.assertRaises(EnvironmentTransportError) as wpe_cdp:
                asyncio.run(
                    BrowserEngine.launch(
                        engine_family=ENGINE_FAMILY_WPE,
                        cdp_url='http://127.0.0.1:9222',
                        environment=vm_env,
                        session_id='sess-ret02',
                    )
                )
            self.assertEqual(wpe_cdp.exception.code, 'CDP_SHIM_FORBIDDEN')

            # discover_executable must never return legacy EgoLite/Chrome overrides in normal mode.
            fake_bundle = root / 'ego lite.app'
            fake_exe = fake_bundle / 'Contents' / 'MacOS' / 'ego lite'
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_exe.chmod(0o755)
            with patch.dict(
                os.environ,
                {
                    'FRUGAL_BROWSER_EXECUTABLE': str(fake_exe),
                    'MIMI_EGOLITE_APP': str(fake_bundle),
                    'MIMI_WPE_EXECUTABLE': '',
                    'PATH': str(root / 'empty_path'),
                },
            ), patch('adapters.browser_runtime.engine.WPE_ROOTFS_COG_PATH', root / 'missing_cog'):
                self.assertIsNone(discover_executable())

    def test_probe_environment_capabilities_negative_counterexamples(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / 'ws'
            ho = root / 'ho'
            ws.mkdir()
            ho.mkdir()

            # 1-3: Chrome-only, Firefox-only, EgoLite-only guests never report browser/WPE ready.
            for idx, (bin_name, expected_token) in enumerate((
                ('google-chrome', 'google-chrome'),
                ('firefox', 'firefox'),
                ('ego-browser', 'ego-browser'),
            )):
                with self.subTest(legacy_binary=bin_name):
                    bin_dir = root / f'legacy_{idx}'
                    _make_dummy_bin(bin_dir, bin_name)
                    caps, details = probe_environment_capabilities(
                        kind='vm',
                        provider='lima',
                        os_name='linux',
                        workspace_root=str(ws),
                        handoff_dir=str(ho),
                        exec_fn=_sh_exec_with_path(bin_dir),
                    )
                    self.assertIn('shell', caps)
                    self.assertIn('files', caps)
                    self.assertNotIn('browser', caps)
                    self.assertFalse(details['browser']['supported'])
                    self.assertFalse(details['browser']['wpe_ready'])
                    self.assertIsNone(details['browser']['engine_family'])
                    self.assertEqual(details['browser']['reason'], 'legacy_browser_only_wpe_missing')
                    self.assertTrue(any(expected_token in item for item in details['browser']['legacy_detected']))

            # 4: Empty guest with no WPE and no legacy browsers.
            empty_bin = root / 'empty_bin'
            empty_bin.mkdir()
            caps_empty, det_empty = probe_environment_capabilities(
                kind='vm',
                provider='lima',
                os_name='linux',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                exec_fn=_sh_exec_with_path(empty_bin),
            )
            self.assertEqual(caps_empty, ('shell', 'files'))
            self.assertFalse(det_empty['browser']['supported'])
            self.assertFalse(det_empty['browser']['wpe_ready'])
            self.assertEqual(det_empty['browser']['reason'], 'wpe_binary_missing_in_guest')

            # 5: 0-byte dummy /var/lib/mimi-wpe-rootfs/usr/bin/cog (simulated via guest exec output).
            def zero_byte_rootfs_exec(cmd: str) -> CommandResult:
                if 'mimi-shell-ok' in cmd:
                    return CommandResult(0, 'mimi-shell-ok\n')
                if 'WPE_OK:' in cmd:
                    return CommandResult(0, 'WPE_INVALID:/var/lib/mimi-wpe-rootfs/usr/bin/cog|empty_or_unexecutable\n')
                if 'DISPLAY_READY' in cmd:
                    return CommandResult(0, 'NO_DISPLAY\n')
                return CommandResult(0, '')

            caps_zero, det_zero = probe_environment_capabilities(
                kind='vm',
                provider='lima',
                os_name='linux',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                exec_fn=zero_byte_rootfs_exec,
            )
            self.assertEqual(caps_zero, ('shell', 'files'))
            self.assertFalse(det_zero['browser']['supported'])
            self.assertFalse(det_zero['browser']['wpe_ready'])
            self.assertIsNone(det_zero['browser']['engine_family'])
            self.assertEqual(det_zero['browser']['reason'], 'wpe_binary_invalid_or_unexecutable')

            # 5b: Real 0-byte cog file on PATH via /bin/sh.
            zero_bin_dir = root / 'zero_bin'
            zero_cog = _make_dummy_bin(zero_bin_dir, 'cog', content='', mode=0o755)
            self.assertEqual(zero_cog.stat().st_size, 0)
            caps_zero_real, det_zero_real = probe_environment_capabilities(
                kind='vm',
                provider='lima',
                os_name='linux',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                exec_fn=_sh_exec_with_path(zero_bin_dir),
            )
            self.assertEqual(caps_zero_real, ('shell', 'files'))
            self.assertFalse(det_zero_real['browser']['supported'])
            self.assertFalse(det_zero_real['browser']['wpe_ready'])
            self.assertEqual(det_zero_real['browser']['reason'], 'wpe_binary_invalid_or_unexecutable')

            # 6: Fake non-executable WPE binary + failing --version backend.
            nonexec_dir = root / 'nonexec_bin'
            _make_dummy_bin(nonexec_dir, 'cog', content='#!/bin/sh\necho 0.18.5\n', mode=0o644)
            caps_nonexec, det_nonexec = probe_environment_capabilities(
                kind='vm',
                provider='lima',
                os_name='linux',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                exec_fn=_sh_exec_with_path(nonexec_dir),
            )
            self.assertEqual(caps_nonexec, ('shell', 'files'))
            self.assertFalse(det_nonexec['browser']['supported'])
            self.assertFalse(det_nonexec['browser']['wpe_ready'])
            self.assertEqual(det_nonexec['browser']['reason'], 'wpe_binary_invalid_or_unexecutable')

            bad_ver_dir = root / 'badver_bin'
            _make_dummy_bin(bad_ver_dir, 'cog', content='#!/bin/sh\nexit 127\n', mode=0o755)
            caps_badver, det_badver = probe_environment_capabilities(
                kind='vm',
                provider='lima',
                os_name='linux',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                exec_fn=_sh_exec_with_path(bad_ver_dir),
            )
            self.assertEqual(caps_badver, ('shell', 'files'))
            self.assertFalse(det_badver['browser']['supported'])
            self.assertFalse(det_badver['browser']['wpe_ready'])
            self.assertEqual(det_badver['browser']['reason'], 'wpe_binary_invalid_or_unexecutable')

            # Production WPE driver fails closed on InMemoryWPEBackend.
            with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                WPENativeDriver(environment=_vm_env(root), backend=InMemoryWPEBackend(), production=True)

            # 7: macOS host never reports EgoLite as official Agent Browser ready (preserves shell & files).
            fake_app = root / 'ego lite.app'
            fake_app.mkdir()
            host_caps, host_det = probe_environment_capabilities(
                kind='host',
                provider='macos-host',
                os_name='darwin',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                host_browser_app=fake_app,
            )
            self.assertIn('shell', host_caps)
            self.assertIn('files', host_caps)
            self.assertNotIn('browser', host_caps)
            self.assertFalse(host_det['browser']['supported'])
            self.assertFalse(host_det['browser']['wpe_ready'])
            self.assertEqual(host_det['browser']['reason'], 'macos_host_uses_wkwebview_shell_wpe_runs_in_guest')
            self.assertTrue(host_det['browser']['wkwebview_shell'])

            audit = audit_providers(repo_root=REPO_ROOT, egolite_app_path=fake_app)
            self.assertNotIn('browser', audit['providers']['macos-host']['observed_capabilities'])
            self.assertFalse(audit['providers']['macos-host']['browser_ready'])

    def test_requirements_convergence_excludes_playwright_and_dev_file_isolates_it(self) -> None:
        prod_req = REPO_ROOT / 'requirements-convergence.txt'
        dev_req = REPO_ROOT / 'requirements-dev-browser-tests.txt'
        self.assertTrue(prod_req.is_file())
        self.assertTrue(dev_req.is_file())

        prod_lines = [
            ln.strip().lower()
            for ln in prod_req.read_text(encoding='utf-8').splitlines()
            if ln.strip() and not ln.strip().startswith('#')
        ]
        self.assertFalse(
            any(ln.startswith('playwright') for ln in prod_lines),
            f'playwright must be retired from requirements-convergence.txt: {prod_lines}',
        )

        dev_text = dev_req.read_text(encoding='utf-8')
        self.assertIn('# DEV/TEST ONLY', dev_text)
        self.assertIn('NOT a production Agent Browser dependency', dev_text)
        self.assertIn('playwright==1.64.1', dev_text)

    def test_real_wpe_probe_and_driver_handshake_succeeds_with_valid_binary_and_backend(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / 'ws'
            ho = root / 'ho'
            ws.mkdir()
            ho.mkdir()
            valid_bin = root / 'valid_wpe_bin'
            _make_dummy_bin(
                valid_bin,
                'cog',
                content='#!/bin/sh\nif [ "$1" = "--version" ]; then echo "0.18.5 (WPE WebKit 2.54.3)"; exit 0; fi\nexit 0\n',
                mode=0o755,
            )

            caps, details = probe_environment_capabilities(
                kind='vm',
                provider='lima',
                os_name='linux',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                exec_fn=_sh_exec_with_path(valid_bin),
            )
            self.assertEqual(caps, ('shell', 'files', 'browser'))
            self.assertTrue(details['browser']['supported'])
            self.assertTrue(details['browser']['wpe_ready'])
            self.assertEqual(details['browser']['engine_family'], 'wpe-webkit')
            self.assertEqual(details['browser']['reason'], 'guest_wpe_webkit_observed')
            self.assertIn('2.54.3', details['browser']['version'])

            # Full WPE driver handshake via LimaWPEBackend
            vm_env = _vm_env(root, session_id='sess-wpe-handshake')
            png_frame = _png_bytes(16, 16)

            def fake_lima_runner(argv, timeout=20.0):
                cmd = argv[-1]
                if 'dpkg-query' in cmd:
                    return subprocess.CompletedProcess(
                        argv,
                        0,
                        stdout='at-spi2-core=2.62.1-1\nlibwpewebkit-2.0-1=2.54.3-1\nweston=16.0.2-1\n',
                        stderr='',
                    )
                if 'mimi-wpe-probe' in cmd:
                    return subprocess.CompletedProcess(
                        argv,
                        0,
                        stdout=json.dumps({
                            'url': 'https://example.test/wpe',
                            'title': 'WPE Handshake',
                            'elements': [{'role': 'heading', 'name': 'WPE Handshake', 'bounds': [0, 0, 100, 20]}],
                        }),
                        stderr='',
                    )
                return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

            backend = LimaWPEBackend(
                runner=fake_lima_runner,
                input_runner=lambda _action, payload: payload,
                production=True,
            )
            driver = asyncio.run(
                BrowserEngine.launch(
                    engine_family=ENGINE_FAMILY_WPE,
                    environment=vm_env,
                    session_id='sess-wpe-handshake',
                    user_data_dir=root / 'profile',
                    wpe_backend=backend,
                )
            )
            try:
                meta = driver.environment_metadata()
                self.assertEqual(meta['engine_family'], 'wpe-webkit')
                self.assertEqual(meta['wpe_version'], '2.54.3-1')
                self.assertFalse(meta['cdp_enabled'])
                self.assertIsNone(driver.cdp_url)

                async def _exercise():
                    await driver.navigate('https://example.test/wpe')
                    snap = await driver.observe_perception(include_frame=True)
                    self.assertEqual(snap.url, 'https://example.test/wpe')
                    self.assertTrue(snap.elements[0].label == 'WPE Handshake')
                    dl = await driver.save_download_bytes('wpe_artifact.bin', png_frame, source_origin='https://example.test/wpe')
                    self.assertEqual(Path(dl['handoff_dir']).resolve(), Path(vm_env['handoff_dir']).resolve())
                    self.assertEqual(Path(dl['path']).read_bytes(), png_frame)

                asyncio.run(_exercise())
            finally:
                asyncio.run(driver.close())


if __name__ == '__main__':
    unittest.main()
