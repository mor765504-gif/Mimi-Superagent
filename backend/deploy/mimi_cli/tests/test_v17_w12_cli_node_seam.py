"""VNext17 W12 Seam-5 tests: cross-client auth/run subscription parity, CLI GUI/Browser dispatch,
backend_ops/console node view, and minimal remote/local node seam contract.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

from deploy.mimi_cli import backend_ops, chat_cli, console, mimi_node_seam as seam


REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_ROOT = REPO_ROOT / 'frontend'
if str(FRONTEND_ROOT) not in sys.path:
    sys.path.insert(0, str(FRONTEND_ROOT))


class NodeSeamContractTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='mimi-w12-seam-', dir='/private/tmp')
        self.root = Path(self._tmp.name)
        self.root.chmod(0o700)
        self.now = [1000.0]
        self.handoff_host = self.root / 'handoff-host'
        self.handoff_host.mkdir(mode=0o700)
        self.handoff_vm = self.root / 'handoff-vm'
        self.handoff_vm.mkdir(mode=0o700)

    def tearDown(self):
        self._tmp.cleanup()

    def _clock(self):
        return self.now[0]

    def _make_registry(self):
        return seam.NodeSeamRegistry(self.root, clock=self._clock, heartbeat_ttl=30.0, offline_ttl=90.0)

    def _register_local_and_vm(self, reg: seam.NodeSeamRegistry):
        reg.register_node(
            node_id='node:local',
            display_name='Local MacBook',
            os_name='darwin',
            arch='arm64',
            transport='local',
            capabilities=['shell', 'files', 'browser', 'gui', 'vm'],
            resource_capacities={'gui_desktop': 1, 'browser': 4, 'shell': 4},
            environments=[
                {
                    'environment_id': 'env:host:local',
                    'node_id': 'node:local',
                    'kind': 'host',
                    'provider': 'macos-host',
                    'os': 'darwin',
                    'arch': 'arm64',
                    'capabilities': ['shell', 'files', 'browser', 'gui'],
                    'lifecycle_state': 'ready',
                    'workspace_root': str(self.root),
                    'handoff_dir': str(self.handoff_host),
                },
                {
                    'environment_id': 'env:vm:linux-1',
                    'node_id': 'node:local',
                    'kind': 'vm',
                    'provider': 'lima',
                    'os': 'linux',
                    'arch': 'arm64',
                    'capabilities': ['shell', 'files', 'browser', 'gui'],
                    'lifecycle_state': 'ready',
                    'workspace_root': str(self.root),
                    'handoff_dir': str(self.handoff_vm),
                },
                {
                    'environment_id': 'env:vm:linux-2',
                    'node_id': 'node:local',
                    'kind': 'vm',
                    'provider': 'lima',
                    'os': 'linux',
                    'arch': 'arm64',
                    'capabilities': ['shell', 'files', 'browser', 'gui'],
                    'lifecycle_state': 'ready',
                    'workspace_root': str(self.root),
                    'handoff_dir': str(self.handoff_vm),
                },
            ],
        )

    def test_registration_persistence_secret_rejection_and_mts1_boundary(self):
        reg = self._make_registry()
        self._register_local_and_vm(reg)

        # Reload from private on-disk state file.
        reg2 = self._make_registry()
        snap = reg2.snapshot()
        self.assertIn('node:local', snap['nodes'])
        self.assertEqual(snap['nodes']['node:local']['status'], 'online')
        self.assertIsNone(snap['nodes']['node:local']['load_metrics'])

        # Secret fields are strictly forbidden.
        with self.assertRaises(seam.NodeSeamError) as ctx:
            reg2.register_node(
                node_id='node:mini-01',
                display_name='Mini',
                os_name='darwin',
                arch='arm64',
                transport='ssh_tunnel',
                metadata={'api_key': 'sk-secret'},
            )
        self.assertEqual(ctx.exception.code, 'secret_field_forbidden')

        # Historical MTS-1 cannot impersonate a VM or advertise gui/browser.
        with self.assertRaises(seam.NodeSeamError) as ctx2:
            reg2.register_node(
                node_id='node:sandbox-bad',
                display_name='Bad MTS1',
                os_name='linux',
                arch='x86_64',
                environments=[{
                    'environment_id': 'env:vm:mts1-fake',
                    'node_id': 'node:sandbox-bad',
                    'kind': 'vm',
                    'provider': 'mts1',
                    'os': 'linux',
                    'arch': 'x86_64',
                    'capabilities': ['shell', 'gui'],
                    'lifecycle_state': 'ready',
                }],
            )
        self.assertEqual(ctx2.exception.code, 'mts1_sandbox_boundary_violation')

    def test_heartbeat_liveness_transitions_and_offline_lease_reconciliation(self):
        reg = self._make_registry()
        self._register_local_and_vm(reg)
        hb = reg.record_heartbeat('node:local', heartbeat_seq=1, load_metrics={'cpu_pct': None})
        self.assertEqual(hb['status'], 'online')
        self.assertIsNone(hb['load_metrics']['cpu_pct'])

        # Stale/non-monotonic heartbeat is rejected.
        with self.assertRaises(seam.NodeSeamError) as ctx:
            reg.record_heartbeat('node:local', heartbeat_seq=1)
        self.assertEqual(ctx.exception.code, 'stale_heartbeat_seq')

        lease = reg.acquire_lease(
            environment_id='env:host:local',
            session_id='sess-1',
            run_id='run-1',
            owner_client='cli:test',
            request_key='req-hb-1',
            capabilities=('gui',),
            ttl_seconds=120.0,
        )
        self.assertEqual(lease['state'], 'active')

        # Advance past heartbeat_ttl -> stale, cannot acquire new leases.
        self.now[0] += 45.0
        self.assertEqual(reg.node_status('node:local'), 'stale')
        with self.assertRaises(seam.NodeSeamError) as ctx2:
            reg.acquire_lease(
                environment_id='env:vm:linux-1',
                session_id='sess-1',
                run_id='run-2',
                owner_client='cli:test',
                request_key='req-hb-2',
                capabilities=('shell',),
            )
        self.assertEqual(ctx2.exception.code, 'node_not_online')

        # Advance past offline_ttl -> offline; active lease reconciles to expired/unknown.
        self.now[0] += 60.0
        self.assertEqual(reg.node_status('node:local'), 'offline')
        expired = reg.reconcile_expired_leases()
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]['state'], 'expired')
        self.assertEqual(expired[0]['outcome'], 'unknown')
        self.assertEqual(expired[0]['expiry_reason'], 'node_offline')

    def test_lease_idempotency_fence_token_host_serialization_and_vm_concurrency(self):
        reg = self._make_registry()
        self._register_local_and_vm(reg)

        # Idempotent acquire with same request_key returns identical lease.
        l1 = reg.acquire_lease(
            environment_id='env:host:local',
            session_id='sess-a',
            run_id='run-a',
            owner_client='cli:1',
            request_key='idem-key-1',
            capabilities=('gui',),
        )
        l1_retry = reg.acquire_lease(
            environment_id='env:host:local',
            session_id='sess-a',
            run_id='run-a',
            owner_client='cli:1',
            request_key='idem-key-1',
            capabilities=('gui',),
        )
        self.assertEqual(l1['lease_id'], l1_retry['lease_id'])
        self.assertEqual(l1['fence_token'], l1_retry['fence_token'])

        # Second concurrent GUI lease on the same host desktop fails with resource_busy.
        with self.assertRaises(seam.NodeSeamError) as busy_ctx:
            reg.acquire_lease(
                environment_id='env:host:local',
                session_id='sess-b',
                run_id='run-b',
                owner_client='cli:2',
                request_key='idem-key-2',
                capabilities=('gui',),
            )
        self.assertEqual(busy_ctx.exception.code, 'resource_busy')

        # Two isolated VM environments can hold concurrent GUI leases simultaneously.
        vm1 = reg.acquire_lease(
            environment_id='env:vm:linux-1',
            session_id='sess-vm1',
            run_id='run-vm1',
            owner_client='cli:vm1',
            request_key='vm1-key',
            capabilities=('gui',),
        )
        vm2 = reg.acquire_lease(
            environment_id='env:vm:linux-2',
            session_id='sess-vm2',
            run_id='run-vm2',
            owner_client='cli:vm2',
            request_key='vm2-key',
            capabilities=('gui',),
        )
        self.assertEqual(vm1['state'], 'active')
        self.assertEqual(vm2['state'], 'active')

        # Wrong fence token is rejected on renew & release.
        with self.assertRaises(seam.NodeSeamError) as stale_ctx:
            reg.renew_lease(l1['lease_id'], fence_token=l1['fence_token'] + 99)
        self.assertEqual(stale_ctx.exception.code, 'stale_fence_token')

        released = reg.release_lease(l1['lease_id'], fence_token=l1['fence_token'])
        self.assertEqual(released['state'], 'released')

    def test_artifact_exchange_sha256_session_isolation_and_tamper_detection(self):
        reg = self._make_registry()
        self._register_local_and_vm(reg)
        lease = reg.acquire_lease(
            environment_id='env:vm:linux-1',
            session_id='sess-art',
            run_id='run-art',
            owner_client='cli:art',
            request_key='art-lease-1',
            capabilities=('files',),
        )
        src_file = self.handoff_vm / 'report.txt'
        src_file.write_bytes(b'hello-from-vm\n')
        manifest = reg.stage_artifact(
            lease_id=lease['lease_id'],
            fence_token=lease['fence_token'],
            session_id='sess-art',
            filename='report.txt',
            source_path=src_file,
            target_environment_id='env:host:local',
        )
        self.assertEqual(manifest['size_bytes'], 14)
        self.assertTrue(manifest['sha256'].startswith('sha256:'))

        # Cross-session read is forbidden.
        with self.assertRaises(seam.NodeSeamError) as forb:
            reg.fetch_artifact(manifest['artifact_id'], session_id='sess-other')
        self.assertEqual(forb.exception.code, 'artifact_session_forbidden')

        # Authorized fetch into destination directory verifies SHA-256.
        dest = self.root / 'dest'
        dest.mkdir(mode=0o700)
        fetched = reg.fetch_artifact(manifest['artifact_id'], session_id='sess-art', dest_dir=dest)
        self.assertTrue(fetched['verified'])
        self.assertEqual(Path(fetched['written_path']).read_bytes(), b'hello-from-vm\n')

        # Corrupting stored blob fails explicitly with artifact_hash_mismatch.
        Path(manifest['storage_path']).write_bytes(b'tampered-bytes')
        with self.assertRaises(seam.NodeSeamError) as mismatch:
            reg.fetch_artifact(manifest['artifact_id'], session_id='sess-art')
        self.assertEqual(mismatch.exception.code, 'artifact_hash_mismatch')

    def test_dispatch_enforces_no_vm_to_host_fallback_and_honest_remote_unconfigured(self):
        reg = self._make_registry()
        self._register_local_and_vm(reg)
        reg.register_node(
            node_id='node:mini-01',
            display_name='Remote Mac Mini',
            os_name='darwin',
            arch='arm64',
            transport='ssh_tunnel',
            endpoint='ssh://mini.internal:22',
            capabilities=['shell', 'gui', 'browser'],
            environments=[{
                'environment_id': 'env:host:mini-01',
                'node_id': 'node:mini-01',
                'kind': 'host',
                'provider': 'macos-host',
                'os': 'darwin',
                'arch': 'arm64',
                'capabilities': ['shell', 'gui', 'browser'],
                'lifecycle_state': 'ready',
            }],
        )

        # Bind ONLY host executor, NOT VM executor -> VM dispatch MUST fail explicitly (no host fallback).
        host_calls = []
        executors = {
            ('node:local', 'env:host:local'): lambda b: (host_calls.append(b), {'status': 'ok', 'surface': 'host'})[1],
        }
        vm_lease = reg.acquire_lease(
            environment_id='env:vm:linux-1',
            session_id='sess-1',
            run_id='run-vm',
            owner_client='cli:1',
            request_key='vm-dispatch-1',
            capabilities=('gui',),
        )
        with self.assertRaises(seam.NodeSeamError) as vm_err:
            reg.dispatch_task(
                lease_id=vm_lease['lease_id'],
                fence_token=vm_lease['fence_token'],
                task_kind='gui',
                action='screenshot',
                executor_registry=executors,
            )
        self.assertEqual(vm_err.exception.code, 'vm_executor_unavailable_no_host_fallback')
        self.assertEqual(host_calls, [])

        # Remote node without live transport returns remote_transport_unconfigured (never falls back to local).
        rem_lease = reg.acquire_lease(
            environment_id='env:host:mini-01',
            node_id='node:mini-01',
            session_id='sess-1',
            run_id='run-rem',
            owner_client='cli:1',
            request_key='rem-dispatch-1',
            capabilities=('gui',),
        )
        with self.assertRaises(seam.NodeSeamError) as rem_err:
            reg.dispatch_task(
                lease_id=rem_lease['lease_id'],
                fence_token=rem_lease['fence_token'],
                task_kind='gui',
                action='screenshot',
                executor_registry=executors,
            )
        self.assertEqual(rem_err.exception.code, 'remote_transport_unconfigured')
        self.assertEqual(host_calls, [])

    def test_backend_ops_and_console_nodes_command(self):
        reg = seam.NodeSeamRegistry(self.root)
        self._register_local_and_vm(reg)

        out = io.StringIO()
        code = backend_ops.main(['nodes', '--state-root', str(self.root)], out=out)
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload['source'], 'local_node_seam_registry')
        self.assertTrue(payload['initialized'])
        self.assertIn('node:local', payload['nodes'])

        class TTY(io.StringIO):
            def isatty(self):
                return True

        con_in = TTY('nodes\nexit\n')
        con_out = TTY()
        con_code = console.run(str(self.root), input_stream=con_in, output=con_out)
        self.assertEqual(con_code, 0)
        self.assertIn('node:local (online, local)', con_out.getvalue())

    def test_remote_paths_audit_reflects_actual_repo_state(self):
        audit = seam.audit_remote_paths(REPO_ROOT)
        self.assertEqual(audit['contract'], seam.NODE_SEAM_CONTRACT)
        self.assertEqual(audit['p1_remote_physical_node_path'], 'not_configured_in_checkout')
        by_path = {entry['path']: entry for entry in audit['entries']}
        self.assertTrue(by_path['deploy/gha/agy-remote-control-install.sh']['exists'])
        self.assertFalse(by_path['deploy/gha/agy-remote-control-install.sh']['supports_remote_node_execution'])
        self.assertTrue(by_path['adapters/spool-node/spool.mjs']['exists'])
        self.assertFalse(by_path['adapters/spool-node/spool.mjs']['supports_remote_node_execution'])


class CrossClientParityAndCliDispatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='mimi-w12-cli-', dir='/private/tmp')
        self.root = Path(self._tmp.name)
        self.root.chmod(0o700)
        self.auth_dir = self.root / 'authority'
        self.auth_dir.mkdir(mode=0o700)
        self.password = 'w12_test_local_password_123456'
        pw_file = self.auth_dir / 'local-password'
        pw_file.write_text(self.password + '\n', encoding='utf-8')
        pw_file.chmod(0o600)

    def tearDown(self):
        self._tmp.cleanup()

    def test_cli_reuses_mac_web_local_login_auth_and_subscribes_without_resubmitting(self):
        from server.app import App, Response, create_server

        post_chat_calls = []
        stop_calls = []
        app = App(root=FRONTEND_ROOT, fixture=False, services={
            'local_login': lambda pw: pw == self.password,
        })

        def auth_provider(req):
            cookie = req.headers.get('Cookie', '')
            if f'ui26_session={self.password}' in cookie:
                return {
                    'authenticated': True,
                    'principal': 'owner',
                    'profile': 'default',
                    'allowed_sessions': ['sess-shared-1'],
                    'allowed_seats': ['mimi'],
                }
            return {'authenticated': False}

        app.set_auth_provider(auth_provider)

        @app.route('GET', '/api/features/target_role/sessions')
        def _sessions(_req):
            return {'data': [{'id': 'sess-shared-1', 'title': 'Shared Session'}]}

        @app.route('POST', '/api/features/target_role/sessions/<sid>/chat/stream')
        def _post_stream(req):
            post_chat_calls.append(req.json)
            return Response(iter([]), 'text/event-stream; charset=utf-8')

        @app.route('GET', '/api/features/target_role/sessions/<sid>/runs/<rid>/events')
        def _run_events(req):
            after = int((req.query.get('after_seq') or ['-1'])[0])
            frames = [
                (1, 'run.started', {'session_id': 'sess-shared-1', 'run_id': 'run-42', 'seq': 1}),
                (2, 'assistant.delta', {'session_id': 'sess-shared-1', 'run_id': 'run-42', 'seq': 2, 'message_id': 'm1', 'delta': 'Hello '}),
                # Duplicate seq 2 should be deduplicated by CLI client.
                (2, 'assistant.delta', {'session_id': 'sess-shared-1', 'run_id': 'run-42', 'seq': 2, 'message_id': 'm1', 'delta': 'DUP '}),
                (3, 'assistant.delta', {'session_id': 'sess-shared-1', 'run_id': 'run-42', 'seq': 3, 'message_id': 'm1', 'delta': 'world!'}),
                (4, 'run.completed', {'session_id': 'sess-shared-1', 'run_id': 'run-42', 'seq': 4, 'message_id': 'm1'}),
                # Late delta after terminal status must be ignored.
                (5, 'assistant.delta', {'session_id': 'sess-shared-1', 'run_id': 'run-42', 'seq': 5, 'message_id': 'm1', 'delta': ' LATE'}),
            ]

            def gen():
                for seq, name, data in frames:
                    if seq <= after:
                        continue
                    yield f'event: {name}\ndata: {json.dumps(data)}\n\n'.encode('utf-8')

            return Response(gen(), 'text/event-stream; charset=utf-8')

        @app.route('GET', '/api/features/target_role/sessions/<sid>/runs/<rid>')
        def _get_run(_req):
            return {'run_id': 'run-42', 'session_id': 'sess-shared-1', 'status': 'completed', 'output': 'Hello world!'}

        @app.route('GET', '/api/features/target_role/sessions/<sid>/messages')
        def _get_messages(_req):
            return {
                'session_id': 'sess-shared-1',
                'data': [
                    {'id': '1', 'session_id': 'sess-shared-1', 'role': 'user', 'content': 'Hi'},
                    {'id': '2', 'session_id': 'sess-shared-1', 'role': 'assistant', 'content': 'Hello world!'},
                ],
            }

        @app.route('POST', '/api/features/target_role/sessions/<sid>/runs/<rid>/stop')
        def _stop_run(req):
            stop_calls.append(req.json)
            return {
                'run_id': req.params['rid'],
                'session_id': req.params['sid'],
                'scope': req.json['scope'],
                'status': 'cancelled',
                'terminal': True,
            }

        server = create_server(app, port=0)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host_url = f'http://127.0.0.1:{port}'
            events = []
            client = chat_cli.HostSessionClient(host_url=host_url, state_root=self.root)
            ctx = client.authenticate()
            self.assertTrue(ctx['auth']['authenticated'])
            self.assertEqual(ctx['auth']['principal'], 'owner')

            # Subscribe from cursor after_seq=1 -> receives seq 2, deduplicates dup 2, receives 3 & 4, blocks late 5.
            sub = client.subscribe_run('sess-shared-1', 'run-42', after_seq=1, event_emitter=events.append)
            self.assertEqual(sub['mode'], 'sse')
            self.assertEqual(sub['status'], 'completed')
            self.assertEqual(sub['text'], 'Hello world!')
            self.assertEqual(sub['last_seq'], 5)
            self.assertEqual(post_chat_calls, [])  # Zero message re-submission!
            self.assertTrue(any(e['type'] == 'text.delta' for e in events))
            self.assertTrue(any(e['type'] == 'turn.completed' for e in events))

            # Scoped stop parity.
            stopped = client.stop_run('sess-shared-1', 'run-42', scope='current_turn', request_key='stop-1')
            self.assertEqual(stopped['status'], 'cancelled')
            self.assertTrue(stopped['terminal'])
            self.assertEqual(len(stop_calls), 1)

            # End-to-end run_cli --host-url --attach-run parity.
            out = io.StringIO()
            rc = chat_cli.run_cli(
                state_root=self.root,
                host_url=host_url,
                session_id='sess-shared-1',
                attach_run='run-42',
                after_seq=0,
                output_stream=out,
            )
            self.assertEqual(rc, 0)
            cli_res = json.loads(out.getvalue())
            self.assertEqual(cli_res['run_id'], 'run-42')
            self.assertEqual(cli_res['text'], 'Hello world!')
            self.assertEqual(post_chat_calls, [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_cli_subscribe_falls_back_honestly_to_snapshot_without_resubmitting(self):
        from server.app import App, create_server

        app = App(root=FRONTEND_ROOT, fixture=False, services={
            'local_login': lambda pw: pw == self.password,
        })
        app.set_auth_provider(lambda req: {
            'authenticated': f'ui26_session={self.password}' in req.headers.get('Cookie', ''),
            'principal': 'owner',
            'profile': 'default',
            'allowed_sessions': ['sess-snap'],
        })

        @app.route('GET', '/api/features/target_role/sessions/<sid>/runs/<rid>')
        def _get_run(_req):
            return {'run_id': 'run-snap', 'session_id': 'sess-snap', 'status': 'completed', 'output': 'Recovered output'}

        @app.route('GET', '/api/features/target_role/sessions/<sid>/messages')
        def _get_messages(_req):
            return {'session_id': 'sess-snap', 'data': [{'id': '1', 'role': 'assistant', 'content': 'Recovered output'}]}

        server = create_server(app, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = chat_cli.HostSessionClient(host_url=f'http://127.0.0.1:{server.server_port}', state_root=self.root)
            client.authenticate()
            res = client.subscribe_run('sess-snap', 'run-snap')
            self.assertEqual(res['mode'], 'snapshot_fallback')
            self.assertEqual(res['status'], 'completed')
            self.assertEqual(res['text'], 'Recovered output')

            stop_res = client.stop_run('sess-snap', 'run-snap')
            self.assertEqual(stop_res['error'], 'STOP_UNSUPPORTED')
            self.assertFalse(stop_res['terminal'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_cli_native_gui_and_browser_dispatch_with_explicit_environment_id(self):
        reg = seam.NodeSeamRegistry(self.root)
        reg.register_node(
            node_id='node:local',
            display_name='Local Mac',
            os_name='darwin',
            arch='arm64',
            transport='local',
            capabilities=['shell', 'files', 'browser', 'gui', 'vm'],
            environments=[
                {
                    'environment_id': 'env:host:local',
                    'node_id': 'node:local',
                    'kind': 'host',
                    'provider': 'macos-host',
                    'os': 'darwin',
                    'arch': 'arm64',
                    'capabilities': ['shell', 'files', 'browser', 'gui'],
                    'lifecycle_state': 'ready',
                },
                {
                    'environment_id': 'env:vm:ubuntu-1',
                    'node_id': 'node:local',
                    'kind': 'vm',
                    'provider': 'lima',
                    'os': 'linux',
                    'arch': 'arm64',
                    'capabilities': ['shell', 'files', 'browser', 'gui'],
                    'lifecycle_state': 'ready',
                },
            ],
        )

        dispatched = []
        executors = {
            ('node:local', 'env:host:local'): lambda b: (dispatched.append(b), {'status': 'ok', 'via': 'host-cua'})[1],
            ('node:local', 'env:vm:ubuntu-1'): lambda b: (dispatched.append(b), {'status': 'ok', 'via': 'vm-egolite'})[1],
        }
        events = []
        out_gui = io.StringIO()
        rc_gui = chat_cli.run_cli(
            session_id='sess-gui-1',
            environment_id='env:host:local',
            dispatch_task='gui',
            task_action='click',
            task_args={'x': 120, 'y': 240},
            node_registry=reg,
            executor_registry=executors,
            event_emitter=events.append,
            output_stream=out_gui,
        )
        self.assertEqual(rc_gui, 0, out_gui.getvalue())
        gui_receipt = json.loads(out_gui.getvalue())
        self.assertEqual(gui_receipt['environment_id'], 'env:host:local')
        self.assertEqual(gui_receipt['result']['via'], 'host-cua')
        self.assertEqual([e['type'] for e in events], ['tool.status', 'tool.status'])
        self.assertEqual(events[0]['payload']['environment_id'], 'env:host:local')

        # Browser task targeting VM environment binds to env:vm:ubuntu-1.
        out_browser = io.StringIO()
        rc_browser = chat_cli.run_cli(
            session_id='sess-vm-browser',
            environment_id='env:vm:ubuntu-1',
            dispatch_task='browser',
            task_action='navigate',
            task_args={'url': 'https://example.org'},
            node_registry=reg,
            executor_registry=executors,
            output_stream=out_browser,
        )
        self.assertEqual(rc_browser, 0, out_browser.getvalue())
        browser_receipt = json.loads(out_browser.getvalue())
        self.assertEqual(browser_receipt['environment_id'], 'env:vm:ubuntu-1')
        self.assertEqual(browser_receipt['result']['via'], 'vm-egolite')

        # The standalone host has no browser authority until an executor is attached.
        out_unattached = io.StringIO()
        self.assertEqual(chat_cli.run_cli(
            session_id='sess-unattached', environment_id='env:host:local',
            dispatch_task='browser', task_action='observe', output_stream=out_unattached,
        ), 1)
        unattached = json.loads(out_unattached.getvalue())
        self.assertEqual(unattached['reason'], 'local_executor_not_attached')
        self.assertFalse(unattached['probe']['available'])
        self.assertEqual(unattached['probe']['engine'], 'wpe-webkit')

        # Missing environment_id refuses explicitly.
        out_missing = io.StringIO()
        rc_missing = chat_cli.run_cli(
            session_id='sess-bad',
            dispatch_task='gui',
            task_action='screenshot',
            output_stream=out_missing,
        )
        self.assertEqual(rc_missing, 2)
        self.assertIn('explicit_environment_id_required', out_missing.getvalue())

        # Standalone VM dispatch without VM executor refuses silent host fallback.
        out_nofb = io.StringIO()
        rc_nofb = chat_cli.run_cli(
            session_id='sess-vm-nofb',
            environment_id='env:vm:ubuntu-1',
            dispatch_task='gui',
            task_action='screenshot',
            output_stream=out_nofb,
        )
        self.assertEqual(rc_nofb, 2)
        self.assertIn('vm_host_fallback_forbidden', out_nofb.getvalue())


if __name__ == '__main__':
    unittest.main()
