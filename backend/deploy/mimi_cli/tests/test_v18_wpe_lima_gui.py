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
    inspect_lima_instance_config,
    probe_guest_capabilities,
    run_deep_guest_acceptance,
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
        self.assertTrue({'macos-host', 'lima', 'colima', 'docker', 'mts1'}.issubset(VALID_PROVIDERS))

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

    def test_deep_guest_acceptance_fails_closed_when_limactl_missing_or_guest_stopped(self):
        repo_root = Path(__file__).resolve().parents[3]
        expected_sha = subprocess.check_output(
            ['git', '-C', str(repo_root), 'rev-parse', 'HEAD'],
            text=True,
        ).strip()

        with tempfile.TemporaryDirectory() as td:
            out_missing = Path(td) / 'missing_lima'
            summary_missing = run_deep_guest_acceptance(
                out_missing,
                repo_root=repo_root,
                limactl_bin='',
            )
            self.assertFalse(summary_missing['ok'])
            self.assertEqual(summary_missing['status'], 'UNAVAILABLE')
            self.assertFalse(summary_missing['guest_running'])
            self.assertEqual(summary_missing['candidate_sha'], expected_sha)

            rc03 = json.loads((out_missing / 'v18_rc03_live_lima_readback.json').read_text(encoding='utf-8'))
            ret02 = json.loads((out_missing / 'v18_ret02_live_guest_wpe_probe.json').read_text(encoding='utf-8'))
            t02 = json.loads((out_missing / 'v18_t02_wpe_lima_selkies_deep.json').read_text(encoding='utf-8'))
            for doc in (rc03, ret02, t02):
                self.assertEqual(doc['candidate_sha'], expected_sha)
                self.assertEqual(doc['repo_head'], expected_sha)
            self.assertEqual(rc03['status'], 'FAIL')
            self.assertFalse(rc03['probe']['readback_matched'])
            self.assertFalse(ret02['live_guest_currently_running'])
            self.assertFalse(ret02['live_wpe_e2e_navigation_and_input'])
            self.assertEqual(t02['status'], 'FAIL')
            self.assertFalse(t02['gpu_accel'])

            # Stopped VM also fails closed
            def stopped_runner(argv, **_kw):
                if len(argv) >= 3 and argv[1] == 'list':
                    return subprocess.CompletedProcess(
                        argv,
                        0,
                        stdout=json.dumps({
                            'name': 'mimi-v18-guest',
                            'status': 'Stopped',
                            'arch': 'aarch64',
                            'vmType': 'vz',
                            'config': {'vmType': 'vz', 'mounts': [], 'ssh': {}},
                        }) + '\n',
                        stderr='',
                    )
                return subprocess.CompletedProcess(argv, 1, stdout='', stderr='vm stopped')

            out_stopped = Path(td) / 'stopped_lima'
            summary_stopped = run_deep_guest_acceptance(
                out_stopped,
                repo_root=repo_root,
                limactl_bin='/usr/local/bin/limactl',
                runner=stopped_runner,
            )
            self.assertFalse(summary_stopped['ok'])
            self.assertEqual(summary_stopped['status'], 'UNAVAILABLE')
            self.assertEqual(summary_stopped['statuses']['rc03'], 'FAIL')
            self.assertEqual(summary_stopped['statuses']['ret02'], 'FAIL')
            self.assertEqual(summary_stopped['statuses']['t02'], 'FAIL')

    def test_deep_guest_acceptance_schema_and_concurrency_with_simulated_running_guest(self):
        import base64
        import hashlib
        import re

        repo_root = Path(__file__).resolve().parents[3]
        expected_sha = subprocess.check_output(
            ['git', '-C', str(repo_root), 'rev-parse', 'HEAD'],
            text=True,
        ).strip()
        guest_files: dict[str, bytes] = {}

        def sim_runner(argv, **_kw):
            if len(argv) >= 3 and argv[1] == 'list':
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    stdout=json.dumps({
                        'name': 'mimi-v18-guest',
                        'status': 'Running',
                        'arch': 'aarch64',
                        'vmType': 'vz',
                        'config': {
                            'vmType': 'vz',
                            'mounts': [{'location': '/Users/dev/vnext18-runtime/guest-workspace', 'mountPoint': '/workspace', 'writable': True}],
                            'ssh': {'loadDotSSHPubKeys': False, 'forwardAgent': False},
                        },
                    }) + '\n',
                    stderr='',
                )
            cmd = argv[-1]
            if "printf '%s'" in cmd and 'base64 -d' in cmd and '---CONTENT---' not in cmd:
                matches = re.findall(r"printf '%s' '([^']+)' \| base64 -d > (?:'([^']+)'|(\S+))", cmd)
                shas = []
                for b64, p1, p2 in matches:
                    path = p1 or p2
                    data = base64.b64decode(b64.encode('ascii'))
                    guest_files[path] = data
                    shas.append(hashlib.sha256(data).hexdigest())
                return subprocess.CompletedProcess(argv, 0, stdout=shas[0] + '\n', stderr='')
            if '---CONTENT---' in cmd:
                m = re.search(r"sha256sum '([^']+)'", cmd)
                path = m.group(1) if m else ''
                data = guest_files.pop(path, b'')
                sha = hashlib.sha256(data).hexdigest()
                return subprocess.CompletedProcess(argv, 0, stdout=f"{sha}\n---CONTENT---\n{data.decode('utf-8')}", stderr='')
            if 'test ! -e' in cmd:
                return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
            if '---MOUNTS---' in cmd:
                out = (
                    "Linux lima-mimi-v18-guest 7.0.0 aarch64 GNU/Linux\n"
                    "---OS---\nPRETTY_NAME=\"Ubuntu 26.04.1 LTS\"\n"
                    "---MOUNTS---\nlima-ws on /workspace type virtiofs (rw,relatime)\n"
                    "---DOTDIRS---\nno .codex\n"
                )
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr='')
            if '---DISK---' in cmd:
                out = (
                    "/\n/workspace\n---DISK---\n/dev/vda1 10000 3000 7000 30% /\n"
                    "---PKGS---\nlibwpewebkit-2.0-1=2.54.3-1\nwpewebkit-webdriver=2.54.3-1\n"
                    "cog=0.18.5-1+b1\nweston=16.0.2-1\nat-spi2-core=2.62.2-1\n"
                )
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr='')
            if 'mimi-shell-ok' in cmd:
                return subprocess.CompletedProcess(argv, 0, stdout='mimi-shell-ok\n', stderr='')
            if 'WPE_OK:' in cmd or 'command -v cog' in cmd:
                return subprocess.CompletedProcess(argv, 0, stdout='WPE_OK:/var/lib/mimi-wpe-rootfs/usr/bin/cog|0.18.5 (WPE WebKit 2.54.3)\n', stderr='')
            if 'DISPLAY_READY' in cmd:
                return subprocess.CompletedProcess(argv, 0, stdout='NO_DISPLAY\n', stderr='')
            if '---OS---' in cmd:
                return subprocess.CompletedProcess(argv, 0, stdout='Linux aarch64\n---OS---\nPRETTY_NAME="Ubuntu 26.04.1 LTS"\n', stderr='')
            if '_GUEST_WPE_DEEP_PROBE_PY' in cmd or 'chinese_and_ascii_input' in cmd:
                payload = {
                    'ok': True,
                    'capabilities': {'browserName': 'cog', 'browserVersion': '2.54.3'},
                    'cookie_persisted_across_reload': True,
                    'chinese_and_ascii_input': '中文测试-abc',
                    'mutated_dom_text': 'mutated:中文测试-abc',
                    'zero_playwright_chromium_egolite': True,
                    'external_reachability': {'url': 'https://example.com/', 'status': 'PASS'},
                }
                return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload, ensure_ascii=False) + '\n', stderr='')
            if 'pid_dead_after_sigkill' in cmd:
                payload = {
                    'ok': True,
                    'killed_pid': 1234,
                    'pid_dead_after_sigkill': True,
                    'pre_kill_dom': 'pre_kill:abc',
                    'post_recovery_dom': 'recovered:abc',
                    'guest_ws_loopback_ok': True,
                }
                return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload) + '\n', stderr='')
            return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / 'sim_ok'
            summary = run_deep_guest_acceptance(
                out_dir,
                repo_root=repo_root,
                limactl_bin='/usr/local/bin/limactl',
                runner=sim_runner,
            )
            self.assertTrue(summary['ok'], summary)
            self.assertEqual(summary['candidate_sha'], expected_sha)
            t02 = json.loads((out_dir / 'v18_t02_wpe_lima_selkies_deep.json').read_text(encoding='utf-8'))
            self.assertEqual(set(t02['concurrency_tiers'].keys()), {'1', '4', '8', '16'})
            for tier in ('1', '4', '8', '16'):
                self.assertEqual(t02['concurrency_tiers'][tier]['succeeded'], int(tier))
                self.assertTrue(t02['concurrency_tiers'][tier]['isolation_verified'])
            self.assertTrue(t02['mode_hot_switch']['ok'])
            self.assertTrue(t02['mode_hot_switch']['grant_preserved_across_switch'])
            self.assertFalse(t02['gpu_accel'])
            self.assertTrue(t02['recovery_drill']['ok'])

    def test_rc03_probe_passes_for_zero_mount_hardened_and_fails_for_sensitive_mount(self):
        import base64
        import hashlib
        import re
        from deploy.mimi_cli.mimi_vm_runtime import _probe_rc03_live_lima_readback

        def make_runner(mounts, virtiofs_line=''):
            guest_files = {}

            def runner(argv, **_kwargs):
                if argv[1:3] == ['list', '--json']:
                    return subprocess.CompletedProcess(
                        argv,
                        0,
                        stdout=json.dumps({
                            'name': 'mimi-v18-guest',
                            'status': 'Running',
                            'arch': 'aarch64',
                            'vmType': 'vz',
                            'config': {
                                'vmType': 'vz',
                                'mounts': mounts,
                                'ssh': {'loadDotSSHPubKeys': False, 'forwardAgent': False},
                            },
                        }) + '\n',
                        stderr='',
                    )
                cmd = argv[-1]
                if "printf '%s'" in cmd and 'base64 -d' in cmd and '---CONTENT---' not in cmd:
                    matches = re.findall(r"printf '%s' '([^']+)' \| base64 -d > (?:'([^']+)'|(\S+))", cmd)
                    shas = []
                    for b64, p1, p2 in matches:
                        path = p1 or p2
                        data = base64.b64decode(b64.encode('ascii'))
                        guest_files[path] = data
                        shas.append(hashlib.sha256(data).hexdigest())
                    return subprocess.CompletedProcess(argv, 0, stdout=shas[0] + '\n', stderr='')
                if '---CONTENT---' in cmd:
                    m = re.search(r"sha256sum '([^']+)'", cmd)
                    path = m.group(1) if m else ''
                    data = guest_files.pop(path, b'')
                    sha = hashlib.sha256(data).hexdigest()
                    return subprocess.CompletedProcess(argv, 0, stdout=f"{sha}\n---CONTENT---\n{data.decode('utf-8')}", stderr='')
                if 'test ! -e' in cmd:
                    return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
                if '---MOUNTS---' in cmd:
                    out = (
                        "Linux lima-mimi-v18-guest 7.0.0 aarch64 GNU/Linux\n"
                        "---OS---\nPRETTY_NAME=\"Ubuntu 26.04.1 LTS\"\n"
                        f"---MOUNTS---\n{virtiofs_line}\n"
                        "---DOTDIRS---\nno .codex\n"
                    )
                    return subprocess.CompletedProcess(argv, 0, stdout=out, stderr='')
                return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

            return runner

        hardened = _probe_rc03_live_lima_readback(
            instance_name='mimi-v18-guest',
            limactl_bin='/usr/local/bin/limactl',
            guest_running=True,
            guest_state={'status': 'Running', 'arch': 'aarch64', 'vmType': 'vz'},
            candidate_sha='deadbeef',
            runner=make_runner([]),
        )
        self.assertEqual(hardened['status'], 'PASS', hardened)
        self.assertTrue(hardened['zero_mount_hardened'])
        self.assertTrue(hardened['no_host_home_ssh_codex_mounted'])
        self.assertTrue(hardened['probe']['readback_matched'])

        sensitive = _probe_rc03_live_lima_readback(
            instance_name='mimi-v18-guest',
            limactl_bin='/usr/local/bin/limactl',
            guest_running=True,
            guest_state={'status': 'Running', 'arch': 'aarch64', 'vmType': 'vz'},
            candidate_sha='deadbeef',
            runner=make_runner(
                [{'location': '/Users/alice', 'mountPoint': '/Users/alice', 'writable': True}],
                virtiofs_line='host-home on /Users/alice type virtiofs (rw,relatime)',
            ),
        )
        self.assertEqual(sensitive['status'], 'FAIL', sensitive)
        self.assertFalse(sensitive['zero_mount_hardened'])
        self.assertFalse(sensitive['no_host_home_ssh_codex_mounted'])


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
            cfg_audit = inspect_lima_instance_config('mimi-v18-guest')
            self.assertTrue(cfg_audit['ok'], cfg_audit)
            self.assertTrue(cfg_audit['no_host_home_mount'])
            self.assertTrue(cfg_audit['no_sensitive_host_mounts'])
            self.assertTrue(health['no_host_home_mount'], f'Host /Users mounted: {health}')
            self.assertTrue(health['no_public_cdp'])
            configured_mounts = cfg_audit.get('mounts') or []
            if configured_mounts:
                self.assertIn('/workspace', health['mounts'])
            else:
                # Zero-mount hardened guest (mounts: []) is strictly more isolated than /workspace mount.
                self.assertFalse(any(str(m).startswith('/Users') for m in health['mounts']))
            if health.get('packages'):
                self.assertTrue(health['wpe_254_ready'], f'Expected 2.54.x WPE: {health}')
                self.assertTrue(health['wayland_ready'])
                self.assertTrue(health['atspi_ready'])
                self.assertFalse(health['gpu_accel'])


if __name__ == '__main__':
    unittest.main()
