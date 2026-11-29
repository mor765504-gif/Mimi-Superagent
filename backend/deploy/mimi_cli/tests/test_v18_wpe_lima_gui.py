"""Track B tests: WPE WebKit 2.54.x + Lima isolation + Linux Wayland/AT-SPI GUI + Bridge."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.mimi_cli.mimi_environment import (
    EnvironmentIsolationError,
    EnvironmentRegistry,
    SEAM_CONTRACT_VERSION,
    VALID_PROVIDERS,
    audit_environment_isolation,
)
from deploy.mimi_cli.mimi_vm_runtime import (
    CommandResult,
    LimaVMDriver,
    MimiVMRuntime,
    VMProviderDriver,
    probe_guest_capabilities,
)
from deploy.mimi_cli.native_browser_bridge import (
    DEFAULT_ENGINE_FAMILY,
    PRODUCT_BROWSER_APP,
    TOOLSET,
    TOOL_NAME,
    mount as mount_browser_bridge,
)
from deploy.mimi_cli.native_gui_runtime import (
    EnvironmentIdentity,
    LinuxWaylandAtspiTransport,
    NativeGuiRuntime,
)


class _SimulatedWpeLimaDriver(VMProviderDriver):
    provider = 'lima'
    kind = 'vm'

    def __init__(self) -> None:
        self.ready_calls = 0

    def create(self, binding, *, options=None):
        return {'provider_ref': 'mimi-v18-guest'}

    def ready_probe(self, binding):
        self.ready_calls += 1

        def exec_fn(cmd: str) -> CommandResult:
            if 'mimi-shell-ok' in cmd:
                return CommandResult(0, 'mimi-shell-ok\n')
            if 'WPE_OK:' in cmd or 'command -v cog' in cmd:
                return CommandResult(0, 'WPE_OK:/var/lib/mimi-wpe-rootfs/usr/bin/cog|0.18.5 (WPE WebKit 2.54.3)\n')
            if 'DISPLAY_READY' in cmd:
                return CommandResult(0, 'DISPLAY_READY\n')
            return CommandResult(0, '')

        caps, details = probe_guest_capabilities(
            kind='vm',
            provider='lima',
            os_name='linux',
            workspace_root=binding.workspace_root,
            handoff_dir=binding.handoff_dir,
            exec_fn=exec_fn,
        )
        return 'linux', 'arm64', caps, details

    def exec_shell(self, binding, command, *, timeout=60.0, env=None):
        return CommandResult(0, 'ok\n')

    def stop(self, binding):
        return {'stopped': True}

    def destroy(self, binding):
        return {'destroyed': True}


class TrackBEnvironmentAndLimaTests(unittest.TestCase):
    def test_seam_constants_preserved_and_isolation_audits_enforced(self):
        self.assertEqual(SEAM_CONTRACT_VERSION, 'vnext17-seam4/1')
        self.assertEqual(VALID_PROVIDERS, {'macos-host', 'lima', 'colima', 'docker', 'mts1'})

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / 'workspace'
            ho = root / 'handoff'
            ws.mkdir()
            ho.mkdir()
            reg = EnvironmentRegistry(state_path=root / 'reg.json')
            env = reg.create(
                kind='vm',
                provider='lima',
                os_name='linux',
                arch='arm64',
                session_id='sess-iso',
                workspace_root=str(ws),
                handoff_dir=str(ho),
                capabilities=['shell', 'files', 'browser', 'gui'],
            )
            reg.ready(env.environment_id)

            clean = reg.verify_isolation(
                env.environment_id,
                mounts=[f'{ws}:/workspace'],
                listening_ports=['127.0.0.1:8080'],
                host_home='/Users/jeonchoi',
                strict=True,
            )
            self.assertTrue(clean['ok'])
            self.assertTrue(clean['no_host_home_mount'])
            self.assertTrue(clean['no_public_cdp'])

            # Host /Users mount fails strict isolation
            with self.assertRaises(EnvironmentIsolationError):
                reg.verify_isolation(
                    env.environment_id,
                    mounts=['/Users/jeonchoi:/Users/jeonchoi'],
                    listening_ports=[],
                    host_home='/Users/jeonchoi',
                    strict=True,
                )

            # Public CDP port 9222 fails strict isolation
            cdp_audit = audit_environment_isolation(
                env,
                mounts=[f'{ws}:/workspace'],
                listening_ports=['0.0.0.0:9222'],
                host_home='/Users/jeonchoi',
            )
            self.assertFalse(cdp_audit['ok'])
            self.assertFalse(cdp_audit['no_public_cdp'])

    def test_wpe_guest_capability_probe_and_cold_lease_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rt = MimiVMRuntime(base_dir=root / 'vm_rt', drivers={'lima': _SimulatedWpeLimaDriver()})
            env = rt.create_environment(kind='vm', provider='lima', session_id='sess-cold')
            ready = rt.ready_environment(env.environment_id)
            self.assertEqual(ready.capability_details['browser']['engine_family'], 'wpe-webkit')
            self.assertTrue(ready.capability_details['browser']['wpe_ready'])
            self.assertIn('gui', ready.capabilities)

            journal = rt.persist_lease_journal()
            self.assertTrue(journal.is_file())

            # Simulate cold restart into a fresh MimiVMRuntime reading the persisted disk state
            rt2 = MimiVMRuntime(base_dir=root / 'vm_rt', drivers={'lima': _SimulatedWpeLimaDriver()})
            recovery = rt2.cold_recover(probe_ready=True)
            self.assertEqual(len(recovery['recovered']), 1)
            self.assertEqual(recovery['recovered'][0]['environment_id'], env.environment_id)
            self.assertEqual(recovery['failed'], [])

    def test_linux_wayland_atspi_gui_observe_act_redaction_and_no_host_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            env = EnvironmentIdentity(
                environment_id='env:vm:lima-gui-1',
                node_id='node:local',
                session_id='sess-linux-gui',
                lease_id='lease:1',
                kind='vm',
                provider='lima',
                os='linux',
                arch='arm64',
                capabilities=('shell', 'files', 'browser', 'gui'),
                lifecycle_state='running',
                workspace_root=td,
                handoff_dir=td,
                driver_cmd='wayland-atspi',
                driver_socket='lima://mimi-v18-guest',
            )

            calls = []

            def fake_exec(cmd: str) -> dict:
                calls.append(cmd)
                if cmd == 'wayland-atspi-ready':
                    return {'ok': True}
                req = json.loads(cmd)
                tool = req['tool']
                if tool == 'list_windows':
                    return {
                        'structuredContent': {
                            'windows': [{'app_name': 'mimi-browser', 'pid': 42, 'window_id': 7, 'title': 'Login'}]
                        }
                    }
                if tool == 'get_window_state':
                    return {
                        'structuredContent': {
                            'window_title': 'Login',
                            'elements': [
                                {'role': 'push button', 'label': 'Sign In', 'bounds': [10, 20, 80, 30]},
                                {'role': 'password text', 'label': 'Password', 'input_type': 'password', 'value': 'topsecret'},
                            ],
                        }
                    }
                return {'structuredContent': {'ok': True, 'verified': True, 'effect': 'confirmed'}}

            gui = NativeGuiRuntime(
                transport_factory=lambda e, sid: LinuxWaylandAtspiTransport(e, sid, exec_fn=fake_exec),
                screenshot_dir=Path(td) / 'shots',
            )
            try:
                obs = gui.execute('observe', {'mode': 'ax', 'app': 'mimi-browser'}, environment=env, session_id='sess-linux-gui')
                self.assertTrue(obs['ok'])
                pw_els = [el for el in obs['elements'] if el['label'] == 'Password']
                self.assertEqual(len(pw_els), 1)
                self.assertEqual(pw_els[0]['value'], '[REDACTED]')

                clk = gui.execute('click', {'coordinate': [25, 30]}, environment=env, session_id='sess-linux-gui')
                self.assertTrue(clk['ok'])
                self.assertEqual(clk['verdict']['decision'], 'done')
            finally:
                gui.close()

            # Failed VM GUI transport MUST NOT silently fall back to macOS host Cua Driver
            unbound_vm = EnvironmentIdentity(
                environment_id='env:vm:lima-unbound',
                node_id='node:local',
                session_id='sess-unbound',
                lease_id='lease:unbound',
                kind='vm',
                provider='lima',
                os='linux',
                arch='arm64',
                capabilities=('shell', 'files', 'browser', 'gui'),
                lifecycle_state='running',
                workspace_root=td,
                handoff_dir=td,
            )
            host_only_gui = NativeGuiRuntime(driver_cmd='/nonexistent/cua-driver')
            try:
                fail_res = host_only_gui.execute('observe', {'mode': 'ax'}, environment=unbound_vm, session_id='sess-unbound')
                self.assertFalse(fail_res['ok'])
                self.assertEqual(fail_res['code'], 'VM_GUI_TRANSPORT_UNBOUND')
            finally:
                host_only_gui.close()

    def test_native_browser_bridge_mimi_browser_wpe_routing_and_legacy_compat(self):
        tools_pkg = ModuleType('tools')
        tools_reg = ModuleType('tools.registry')
        entries = {}
        tools_reg.registry = SimpleNamespace(
            get_entry=lambda name: entries.get(name),
            register=lambda **kw: entries.__setitem__(kw['name'], SimpleNamespace(**kw)),
            deregister=lambda name: entries.pop(name, None),
        )
        service = SimpleNamespace(authorizer=lambda **_kw: True, _bindings={}, handoffs=None, streams=None)
        app = SimpleNamespace(services={'browser_runtime': SimpleNamespace(service=service)})
        kernel = SimpleNamespace(runner=SimpleNamespace())
        with patch.dict(sys.modules, {'tools': tools_pkg, 'tools.registry': tools_reg}):
            bridge = mount_browser_bridge(app, kernel)
            try:
                self.assertEqual(TOOL_NAME, 'mimi_browser_navigate')
                self.assertEqual(TOOLSET, 'mimi_orchestration')
                routing = bridge.get_runtime_routing()
                self.assertEqual(routing['browser_app'], PRODUCT_BROWSER_APP)
                self.assertEqual(routing['engine_family'], DEFAULT_ENGINE_FAMILY)
                self.assertFalse(routing['cdp_enabled'])
                self.assertTrue(routing['legacy_migration_compatible'])
            finally:
                bridge.close()


@unittest.skipUnless(
    shutil.which('limactl') and os.environ.get('MIMI_SKIP_LIVE_LIMA') != '1',
    'limactl live Lima guest probe',
)
class LiveLimaGuestProbeTests(unittest.TestCase):
    def test_live_mimi_v18_guest_isolation_and_wpe_health(self):
        lst = subprocess.run(['limactl', 'list', '--json'], capture_output=True, text=True, timeout=10)
        if lst.returncode != 0 or 'mimi-v18-guest' not in lst.stdout:
            self.skipTest('mimi-v18-guest not present')
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rt = MimiVMRuntime(base_dir=root / 'vm_rt')
            env = rt.registry.create(
                kind='vm',
                provider='lima',
                os_name='linux',
                arch='arm64',
                session_id='live-lima-probe',
                workspace_root=str(root / 'ws'),
                handoff_dir=str(root / 'ho'),
                provider_ref='mimi-v18-guest',
                capabilities=['shell', 'files', 'browser', 'gui'],
            )
            driver = LimaVMDriver()
            health = driver.guest_health(env)
            self.assertTrue(health['no_host_home_mount'], f'Host /Users mounted: {health}')
            self.assertTrue(health['no_public_cdp'])
            self.assertIn('/workspace', health['mounts'])
            if health.get('packages'):
                self.assertTrue(health['wpe_254_ready'], f'Expected 2.54.x WPE: {health}')
                self.assertTrue(health['wayland_ready'])
                self.assertTrue(health['atspi_ready'])
                self.assertFalse(health['gpu_accel'])


if __name__ == '__main__':
    unittest.main()
