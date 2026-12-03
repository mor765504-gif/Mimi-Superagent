"""RC01 & RC03 runtime closure tests: NativeWorkshop T0 binding and fail-closed GUI/WPE guards."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
PLUGINS_DIR = ROOT / 'deploy' / 'hermes' / 'plugins'
CORE_DIR = ROOT / 'core'
FRONTEND_DIR = ROOT / 'frontend'
for _p in (str(ROOT), str(PLUGINS_DIR), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.browser_runtime.wpe_driver import (
    InMemoryWPEBackend,
    LimaWPEBackend,
    WPEBrowserTransport,
    WPENativeDriver,
)
from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from deploy.hermes.plugins.mimi_orchestration.t0_bridge import UnifiedT0SessionBridge
from deploy.mimi_cli.mimi_workshop import NativeWorkshop, build as build_workshop
from deploy.mimi_cli.native_gui_runtime import (
    EnvironmentIdentity,
    LinuxWaylandAtspiTransport,
    NativeGuiRuntime,
)
from engineering.parallel_control.store import Store as ControlStore
from engineering.parallel_control.t0_unified_controller import (
    T0UnifiedController,
    UNIFIED_CONTROLLER_AUTH_MODE,
    UNIFIED_CONTROLLER_MODEL,
    build_unified_authority,
)
from mimi_orchestration.runtime import Runtime as OrchRuntime
from mimi_orchestration.schema import migrate as migrate_orch
from mimi_orchestration.store import Store as OrchStore
from server.shared.profiles_host import ProfilesHost
from server.shared.workshop_control import WorkshopError


class _NoopExecutor:
    async def ensure_started(self, attempt_id, basis, execution_binding):
        return {'status': 'BOUND', 'native_ref': {'delegation_id': attempt_id}}


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.invalid'], check=True)
    (repo / 'app.py').write_text('def val():\n    return 1\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', 'app.py'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'init'], check=True)


def _workshop_host_deps(root: Path, scope=('owner', 'default')):
    core_store = CoreStore(root / 'core.db', root / 'blobs')
    core_host = SimpleNamespace(store=core_store)
    identity = {'authenticated': True, 'principal': scope[0], 'profile': scope[1]}
    profiles = ProfilesHost(
        core_host,
        selectors={scope: 'x'},
        identity_for=lambda _: identity,
        scopes={
            scope: dict(
                bindings={'mimi': 'default'},
                config_revision='1',
                native_port=object(),
                clients={'default': object()},
                issuer_id='test',
                issuer_key=b'x' * 32,
            )
        },
    )
    conn = sqlite3.connect(':memory:')
    migrate_orch(conn)
    conn.commit()
    store = OrchStore(conn)
    epoch = store.acquire_writer('test')
    native = OrchRuntime(
        store,
        _NoopExecutor(),
        writer_epoch=epoch,
        resolve_binding=lambda _: {'resource_capacities': {'cpu': 1}},
    )
    return core_host, profiles, native, conn, identity


def _vm_browser_env(root: Path, *, session_id: str = 'sess-rc03') -> dict:
    ws = root / 'ws'
    ho = root / 'ho'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return {
        'environment_id': 'env:vm:lima-rc03',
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


def _vm_gui_env(root: Path, *, session_id: str = 'sess-gui-rc03') -> EnvironmentIdentity:
    ws = root / 'gui_ws'
    ho = root / 'gui_ho'
    ws.mkdir(parents=True, exist_ok=True)
    ho.mkdir(parents=True, exist_ok=True)
    return EnvironmentIdentity(
        environment_id='env:vm:lima-gui-rc03',
        node_id='node:local',
        session_id=session_id,
        lease_id=f'lease:{session_id}',
        kind='vm',
        provider='lima',
        os='linux',
        arch='arm64',
        capabilities=('shell', 'files', 'browser', 'gui'),
        lifecycle_state='running',
        workspace_root=str(ws),
        handoff_dir=str(ho),
        driver_cmd='wayland-atspi',
        driver_socket='lima://mimi-v18-guest',
    )


class RC01WorkshopUnifiedBindingTests(unittest.TestCase):
    def test_backward_compat_without_unified_controller_and_single_store_cold_recovery(self) -> None:
        with tempfile.TemporaryDirectory(prefix='rc01-workshop-') as tmp:
            root = Path(tmp).resolve()
            root.chmod(0o700)
            repo = root / 'repo'
            _init_git_repo(repo)
            state_dir = root / 'workshop_state'
            state_dir.mkdir(mode=0o700)
            t0_state = root / 't0_state'
            t0_state.mkdir(mode=0o700)

            scope = ('owner', 'default')
            core_host, profiles, native, conn, ident = _workshop_host_deps(root, scope=scope)

            try:
                # 1. Backward compatibility: omitting unified_controller keeps prior behavior.
                opts_plain, cleanup_plain = build_workshop(
                    core_host=core_host,
                    profile_host=profiles,
                    native=native,
                    scope=scope,
                    workspace=repo,
                    repo_id='rc01-repo',
                    state_dir=state_dir,
                    execution_profiles={'inherit': {'source_profile': 'default'}},
                )
                plain_ws = opts_plain['services']['workshop_control']
                self.assertIsNone(plain_ws.unified_controller)
                with self.assertRaises(WorkshopError) as err:
                    plain_ws.call('t0_unified.status', {'repo_id': 'rc01-repo'}, ident)
                self.assertEqual(err.exception.code, 'T0_UNIFIED_UNCONFIGURED')
                cleanup_plain()

                # 2. Single-owner T0UnifiedController bound through NativeWorkshop.build(...)
                fake_cli = root / 'fake-codex'
                fake_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
                fake_cli.chmod(0o755)

                old_principal = 'c0:legacy:e1'
                unified_principal = 't0:mimi:gpt-unified-e2'
                auth = build_unified_authority(
                    repo_id='rc01-repo',
                    repo_root=repo,
                    previous_principal=old_principal,
                    previous_epoch=1,
                    unified_principal=unified_principal,
                    unified_epoch=2,
                )
                auth.bootstrap(old_principal, 1)
                store = ControlStore(t0_state, auth)

                def fake_runner(_binding):
                    return {
                        'thread_id': 'th-rc01-1',
                        'usage': {'input_tokens': 12, 'output_tokens': 8},
                        'last_message': json.dumps({
                            'summary': 'RC01 single-owner plan',
                            'tasks': [{
                                'task_id': 'RC01-T1',
                                'goal': 'Verify unified Store binding',
                                'write_set': ['app.py'],
                                'acceptance_refs': ['RC01'],
                                'verification_commands': ['python3 -c "import app; assert app.val()==1"'],
                            }],
                        }),
                    }

                ctrl = T0UnifiedController(
                    state_root=t0_state,
                    repo_id='rc01-repo',
                    repo_root=repo,
                    authority=auth,
                    store=store,
                    controller_principal=unified_principal,
                    cli_path=fake_cli,
                    runner_fn=fake_runner,
                )
                handover = ctrl.handover_from_previous_owner(old_principal=old_principal)
                self.assertEqual(handover['new_epoch'], 2)

                opts_bound, cleanup_bound = NativeWorkshop.build(
                    core_host=core_host,
                    profile_host=profiles,
                    native=native,
                    scope=scope,
                    workspace=repo,
                    repo_id='rc01-repo',
                    state_dir=state_dir,
                    execution_profiles={'inherit': {'source_profile': 'default'}},
                    unified_controller=ctrl,
                    shared_store=store,
                )
                ws = opts_bound['services']['workshop_control']
                self.assertIs(ws.unified_controller, ctrl)
                self.assertIs(ws.shared_store, store)

                status = ws.call('t0_unified.status', {'repo_id': 'rc01-repo'}, ident)
                self.assertTrue(status['ok'])
                self.assertEqual(status['role'], 'T0=C0=Mimi')
                self.assertEqual(status['model'], UNIFIED_CONTROLLER_MODEL)
                self.assertEqual(status['auth_mode'], UNIFIED_CONTROLLER_AUTH_MODE)
                self.assertEqual(status['controller_principal'], unified_principal)
                self.assertEqual(status['controller_epoch'], 2)

                submitted = ws.call(
                    't0_unified.submit_goal',
                    {'repo_id': 'rc01-repo', 'request_key': 'rc01-goal-1', 'goal': 'Verify app.py'},
                    ident,
                )
                self.assertEqual(submitted['status'], 'ACCEPTED')
                listed = ws.call('t0_unified.list_tasks', {'repo_id': 'rc01-repo'}, ident)
                self.assertEqual(listed['count'], 1)
                self.assertEqual(listed['tasks'][0]['task_id'], 'RC01-T1')

                # Reject parallel Store or mismatched repo/principal
                other_state = root / 'other_state'
                other_state.mkdir(mode=0o700)
                other_auth = build_unified_authority(
                    repo_id='rc01-repo',
                    repo_root=repo,
                    unified_principal=unified_principal,
                    unified_epoch=2,
                )
                other_auth.bootstrap(unified_principal, 2)
                other_store = ControlStore(other_state, other_auth)
                try:
                    with self.assertRaises(ValueError):
                        NativeWorkshop.build(
                            core_host=core_host,
                            profile_host=profiles,
                            native=native,
                            scope=scope,
                            workspace=repo,
                            repo_id='rc01-repo',
                            state_dir=state_dir,
                            execution_profiles={'inherit': {'source_profile': 'default'}},
                            unified_controller=ctrl,
                            shared_store=other_store,
                        )
                    with self.assertRaises(ValueError):
                        UnifiedT0SessionBridge.from_shared_store(
                            store=store,
                            repo_id='rc01-repo',
                            repo_root=repo,
                            controller_principal='c0:second-owner:e99',
                        )
                finally:
                    other_store.close()

                cleanup_bound()
                store.close()

                # 3. Cold restart: reopen single Store and bind via shared_store only.
                auth2 = build_unified_authority(
                    repo_id='rc01-repo',
                    repo_root=repo,
                    unified_principal=unified_principal,
                    unified_epoch=2,
                )
                auth2.bootstrap(unified_principal, 2)
                store2 = ControlStore(t0_state, auth2)
                try:
                    opts_cold, cleanup_cold = NativeWorkshop.build(
                        core_host=core_host,
                        profile_host=profiles,
                        native=native,
                        scope=scope,
                        workspace=repo,
                        repo_id='rc01-repo',
                        state_dir=state_dir,
                        execution_profiles={'inherit': {'source_profile': 'default'}},
                        shared_store=store2,
                    )
                    ws_cold = opts_cold['services']['workshop_control']
                    self.assertIs(ws_cold.shared_store, store2)
                    self.assertIs(ws_cold.unified_controller.store, store2)
                    rec = ws_cold.call('t0_unified.recover', {'repo_id': 'rc01-repo'}, ident)
                    self.assertEqual(rec['status'], 'RECOVERED')
                    self.assertEqual(rec['controller_principal'], unified_principal)
                    self.assertEqual(rec['controller_epoch'], 2)
                    self.assertEqual(rec['task_count'], 1)
                    cold_tasks = ws_cold.call('t0_unified.list_tasks', {'repo_id': 'rc01-repo'}, ident)
                    self.assertEqual(cold_tasks['count'], 1)
                    self.assertEqual(cold_tasks['tasks'][0]['task_id'], 'RC01-T1')
                    cleanup_cold()
                finally:
                    store2.close()
            finally:
                conn.close()


class RC03FailClosedBackendGuardsTests(unittest.TestCase):
    def test_wayland_atspi_fails_closed_in_production_without_real_exec_fn(self) -> None:
        with tempfile.TemporaryDirectory(prefix='rc03-gui-') as tmp:
            root = Path(tmp)
            env = _vm_gui_env(root)

            # Direct transport guard with production=True and require_real_backend=True
            for kwargs in ({'production': True}, {'require_real_backend': True}):
                t = LinuxWaylandAtspiTransport(env, env.session_id, **kwargs)
                with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                    t.start()
                with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                    t.call_tool('list_windows', {})

            # Env var MIMI_PRODUCTION=1 guard
            with patch.dict(os.environ, {'MIMI_PRODUCTION': '1'}):
                t_env = LinuxWaylandAtspiTransport(env, env.session_id)
                with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                    t_env.start()

            # NativeGuiRuntime(production=True) refuses no-op fallback
            rt = NativeGuiRuntime(production=True)
            try:
                res = rt.execute('observe', {'mode': 'ax'}, environment=env, session_id=env.session_id)
                self.assertFalse(res['ok'])
                self.assertEqual(res['status'], 'failed')
                self.assertEqual(res['code'], 'DRIVER_UNAVAILABLE')
                self.assertIn('backend_unavailable_fail_closed', res['error'])
            finally:
                rt.close()

            # Non-production fixture remains backward-compatible with explicit fixture exec_fn,
            # while absent Lima guest without exec_fn fails cleanly with VM_GUI_UNAVAILABLE.
            dev_t = LinuxWaylandAtspiTransport(
                env,
                env.session_id,
                production=False,
                exec_fn=lambda req: {'ok': True} if req == 'wayland-atspi-ready' else {'ok': True, 'data': {'windows': []}, 'structuredContent': {'windows': []}},
            )
            dev_out = dev_t.call_tool('list_windows', {})
            self.assertFalse(dev_out['isError'])
            self.assertIn('windows', dev_out['data'])
            dev_absent = LinuxWaylandAtspiTransport(env, env.session_id, production=False, limactl_bin='__nonexistent_limactl__')
            with self.assertRaisesRegex(FileNotFoundError, '__nonexistent_limactl__'):
                dev_absent.start()

    def test_wpe_transport_driver_and_lima_backend_fail_closed_in_production(self) -> None:
        with tempfile.TemporaryDirectory(prefix='rc03-wpe-') as tmp:
            root = Path(tmp)
            env = _vm_browser_env(root)

            # WPEBrowserTransport refuses default InMemoryWPEBackend or explicit InMemoryWPEBackend
            with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                WPEBrowserTransport(production=True)
            with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                WPEBrowserTransport(backend=InMemoryWPEBackend(), require_real_backend=True)
            with patch.dict(os.environ, {'MIMI_PRODUCTION': '1'}):
                with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                    WPENativeDriver(environment=env, session_id=env['session_id'])

            # WPENativeDriver refuses InMemoryWPEBackend even via prebuilt transport
            inmem_transport = WPEBrowserTransport(backend=InMemoryWPEBackend())
            with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                WPENativeDriver(environment=env, transport=inmem_transport, production=True)

            # LimaWPEBackend refuses unimplemented stubbed input actions & missing guest probe binary
            def missing_probe_runner(argv, timeout=20.0):
                cmd = argv[-1]
                if '__MIMI_WPE_PROBE_MISSING__' in cmd:
                    return subprocess.CompletedProcess(argv, 127, stdout='__MIMI_WPE_PROBE_MISSING__\n', stderr='')
                return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

            lima_prod = LimaWPEBackend(runner=missing_probe_runner, production=True)
            for coro in (
                lima_prod.click(10, 20),
                lima_prod.key('Enter'),
                lima_prod.type_text('hello'),
                lima_prod.scroll(0, 100),
                lima_prod.navigate('https://example.test'),
            ):
                with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                    asyncio.run(coro)

            # Non-production default remains intact
            dev_driver = WPENativeDriver(environment=env, session_id=env['session_id'])
            self.assertIsInstance(dev_driver._backend, InMemoryWPEBackend)


if __name__ == '__main__':
    unittest.main()
