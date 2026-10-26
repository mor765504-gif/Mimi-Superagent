"""Actual pinned lifecycle + separate Hermes/Core processes; loopback provider only."""
import asyncio
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / '.local/backend'
sys.path[:0] = [str(BACKEND), str(BACKEND / 'core')]
from adapters.ui26_connections import ConnectionError, RemoteWecomSource
from deploy.hermes.ui26_connections_bridge import (
    BridgeClient, BridgeError, NativeBridge, install, patched_source, peer_uid,
)
from deploy.mimi_cli.ui26_connections import compose
from assisthub_core.store import Store
from native_runtime import child_main, PIN

IDENTITY = dict(authenticated=True, principal='alice', profile='private', allowed_sessions=['s-1'])
SCOPE = ('alice', 'private')
BINDINGS = {'host-wecom-private': dict(profile='private', bot_id='bot-test')}


class NativeBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = json.loads((PIN / 'manifest.json').read_text())
        if manifest['commit'] != 'c07501ec411b5364e5b12b7258c25a6a4c758545':
            raise AssertionError('native pin changed')
        for entry in manifest['files']:
            actual = hashlib.sha256((PIN / entry['file']).read_bytes()).hexdigest()
            if actual != entry['sha256']:
                raise AssertionError('native fixture changed: ' + entry['file'])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u07-native-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        os.chmod(self.root, 0o700)
        (self.root / 'gateway').mkdir()
        for name in ('startup', 'shutdown'):
            shutil.copyfile(PIN / ('gateway__run_' + name + '.py'), self.root / ('gateway/run_' + name + '.py'))
        config = dict(socket=str(self.root / 'bridge.sock'), bindings=BINDINGS)
        (self.root / 'bridge.json').write_text(json.dumps(config))
        (self.root / 'bridge.json').chmod(0o600)
        self.process = None

    def start(self, mode='ok'):
        ctx = multiprocessing.get_context('spawn')
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(target=child_main, args=(str(self.root), mode, child))
        self.process.start()
        child.close()
        self.addCleanup(self.cleanup_process)
        self.assertTrue(self.pipe.poll(15), 'native startup did not return')
        result = self.pipe.recv()
        if 'startup_error' in result:
            return result
        self.assertNotEqual(result['pid'], os.getpid())
        self.assertGreater(result['provider_port'], 0)
        return result

    def cleanup_process(self):
        if self.process and self.process.is_alive():
            self.pipe.send('stop')
            self.process.join(5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(3)
        if self.process:
            self.process.close()
            self.process = None
        if hasattr(self, 'pipe'): self.pipe.close()

    def client(self, **kw):
        return BridgeClient(self.root / 'bridge.sock', kw.get('selector', 'host-wecom-private'),
                            kw.get('profile', 'private'), kw.get('bot_id', 'bot-test'))

    def core(self, source=None):
        store = Store(self.root / 'core.db', self.root / 'blobs')
        self.addCleanup(store.close)
        store.conn.executescript((BACKEND / 'core/assisthub_core/ui26_schema_connections.sql').read_text())
        self.grants = {SCOPE: {'wecom': {'read', 'connect', 'disconnect', 'receive'}}}
        runtime = source or RemoteWecomSource(self.client())
        return store, runtime, compose(store, sources={SCOPE: {'wecom': runtime}}, grants=self.grants)

    def action(self, service, operation='connect', key='connect-1', version=0):
        return service.action(IDENTITY, dict(source='wecom', operation=operation, request_key=key, expected_version=version))

    def test_native_lifecycle_cross_process_core_revoke_replay_stop(self):
        self.assertIn('pid', self.start())
        store, runtime, service = self.core()
        self.assertFalse(runtime.observe()['healthy'])
        result = self.action(service)
        self.assertEqual(result['status'], 'PASS', result)
        self.assertTrue(result['current']['full_ready'])
        self.assertEqual(result['current']['target'], 'private/bot-test')
        selected, status = service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='s-1')
        self.assertIs(selected, runtime)
        self.assertTrue(status['healthy'])
        with self.assertRaisesRegex(ConnectionError, 'session_permission_denied'):
            service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='other')
        self.grants[SCOPE]['wecom'].remove('receive')
        service = compose(store, sources={SCOPE: {'wecom': runtime}}, grants=self.grants)
        replay = self.action(service)
        self.assertTrue(replay['replayed'])
        with self.assertRaisesRegex(ConnectionError, 'source_permission_denied'):
            service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='s-1')
        self.grants[SCOPE]['wecom'].add('receive')
        stopped = self.action(service, 'disconnect', 'stop-1', 1)
        self.assertEqual(stopped['status'], 'PASS', stopped)
        self.assertFalse(stopped['current']['enabled'])
        self.assertFalse(runtime.observe()['healthy'])
        with self.assertRaises(ConnectionError):
            service.read_binding(IDENTITY, 'wecom', permission='receive')
        self.pipe.send('stop')
        self.assertTrue(self.pipe.poll(8))
        stats = self.pipe.recv()
        self.assertEqual(stats['auth'], 1, 'receipt replay must not connect again')
        self.assertEqual(stats['closed'], 1)
        self.assertTrue(stats['bridge_closed'])
        self.process.join(5)
        self.assertEqual(self.process.exitcode, 0)

    def test_native_authentication_failure_and_credential_isolation(self):
        self.assertIn('pid', self.start('reject'))
        _, _, service = self.core()
        result = self.action(service)
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['reason'], 'wecom_native_connect_failed')
        self.assertFalse(result['current']['full_ready'])
        self.assertFalse(result['current']['enabled'])
        self.assertNotIn('local-fixture-only', json.dumps(result))
        self.assertNotIn('secret', json.dumps(result).lower())

    def test_native_missing_credentials_not_success(self):
        self.assertIn('pid', self.start('missing-credentials'))
        with self.assertRaisesRegex(BridgeError, '^wecom_native_connect_failed$'):
            self.client().call('connect')
        self.assertFalse(self.client().call('observe')['healthy'])

    def test_native_failed_stop_preserves_core_binding(self):
        self.assertIn('pid', self.start('stop-fail'))
        _, _, service = self.core()
        self.assertEqual(self.action(service)['status'], 'PASS')
        result = self.action(service, 'disconnect', 'stop-1', 1)
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['reason'], 'wecom_bridge_runtime_failed')
        self.assertTrue(result['current']['enabled'])
        self.assertFalse(result['current']['full_ready'])
        self.assertNotIn('local-fixture-only', json.dumps(result))

    def test_profile_bot_selector_missing_and_malformed_requests(self):
        self.assertIn('pid', self.start())
        for kw in (dict(profile='office'), dict(bot_id='other'), dict(selector='forged')):
            with self.subTest(kw=kw), self.assertRaisesRegex(BridgeError, 'wecom_bridge_scope_denied'):
                self.client(**kw).call('connect')
        with self.assertRaisesRegex(BridgeError, 'wecom_bridge_operation_invalid'):
            self.client().call('send')
        for data in (b'not-json\n', b'[]\n', b'{"selector":123}\n'):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.connect(str(self.root / 'bridge.sock'))
                self.assertEqual(peer_uid(sock), os.getuid())
                sock.sendall(data)
                response = json.loads(sock.recv(4096))
                self.assertEqual(response['error']['code'], 'wecom_bridge_request_invalid')
        self.assertFalse(self.client().call('observe')['healthy'])

    def test_startup_missing_native_profile_or_bot_fails_closed(self):
        result = self.start('missing-profile')
        self.assertEqual(result['code'], 'wecom_profile_adapter_missing', result)
        self.assertFalse((self.root / 'bridge.sock').exists())

    def test_startup_wrong_native_bot_fails_closed(self):
        result = self.start('wrong-bot')
        self.assertEqual(result['code'], 'wecom_bot_binding_mismatch', result)
        self.assertFalse((self.root / 'bridge.sock').exists())

    def test_unavailable_bridge_retains_missing_source_errors(self):
        _, runtime, service = self.core()
        with self.assertRaisesRegex(ConnectionError, '^wecom_bridge_unavailable$'):
            runtime.observe()
        result = self.action(service)
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['reason'], 'wecom_bridge_unavailable')
        self.assertFalse(result['current']['full_ready'])
        zotero = next(s for s in service.list(IDENTITY)['sources'] if s['source'] == 'zotero')
        self.assertEqual(zotero['reason'], 'source_permission_denied')

    def test_local_endpoint_permissions_and_composition_ownership(self):
        self.assertIn('pid', self.start())
        self.assertEqual((self.root / 'bridge.sock').stat().st_mode & 0o777, 0o600)
        (self.root / 'bridge.sock').chmod(0o666)
        with self.assertRaisesRegex(BridgeError, 'wecom_bridge_endpoint_not_private'):
            self.client().call('connect')
        (self.root / 'bridge.sock').chmod(0o600)
        self.root.chmod(0o755)
        with self.assertRaisesRegex(BridgeError, 'wecom_bridge_directory_not_private'):
            self.client().call('connect')
        self.root.chmod(0o700)
        store, runtime, _ = self.core()
        with self.assertRaisesRegex(ValueError, 'wecom_adapter_must_be_scope_owned'):
            compose(store, sources={SCOPE: {'wecom': runtime}, ('bob', 'private'):
                {'wecom': RemoteWecomSource(self.client())}}, grants=self.grants)
        with self.assertRaisesRegex(ValueError, 'wecom_remote_scope_mismatch'):
            compose(store, sources={('alice', 'office'): {'wecom': runtime}}, grants={})

    def test_two_native_profiles_stop_only_exact_bot(self):
        config_path = self.root / 'bridge.json'
        config = json.loads(config_path.read_text())
        config['bindings']['host-office'] = dict(profile='office', bot_id='bot-office')
        config_path.write_text(json.dumps(config))
        self.assertIn('pid', self.start('two-profiles'))
        office = self.client(selector='host-office', profile='office', bot_id='bot-office')
        self.assertTrue(self.client().call('connect')['healthy'])
        self.assertTrue(office.call('connect')['healthy'])
        self.assertFalse(self.client().call('disconnect')['healthy'])
        self.assertTrue(office.call('observe')['healthy'])
        self.assertEqual(office.call('observe')['target'], 'office/bot-office')
        self.assertFalse(office.call('disconnect')['healthy'])
        self.pipe.send('stop')
        self.assertTrue(self.pipe.poll(8))
        stats = self.pipe.recv()
        self.assertEqual(stats['auth'], 2)
        self.assertEqual(stats['closed'], 2)
        self.process.join(5)
        self.assertEqual(self.process.exitcode, 0)

    def test_crashed_native_process_has_no_cached_success(self):
        self.assertIn('pid', self.start())
        _, runtime, service = self.core()
        self.assertEqual(self.action(service)['status'], 'PASS')
        self.process.terminate()
        self.process.join(3)
        with self.assertRaisesRegex(ConnectionError, 'wecom_bridge_unavailable'):
            runtime.observe()
        replay = self.action(service)
        self.assertTrue(replay['replayed'])
        self.assertFalse(replay['current']['full_ready'])
        self.assertEqual(replay['current']['reason'], 'wecom_bridge_unavailable')
        with self.assertRaisesRegex(ConnectionError, 'wecom_bridge_unavailable'):
            service.read_binding(IDENTITY, 'wecom', permission='receive')
        service.sources[SCOPE].pop('wecom')
        missing = next(s for s in service.list(IDENTITY)['sources'] if s['source'] == 'wecom')
        self.assertEqual(missing['reason'], 'source_configuration_missing')

    def test_patch_idempotency_anchor_drift_and_helper_conflict(self):
        original = (self.root / 'gateway/run_startup.py').read_text()
        install(self.root, check=True)
        self.assertEqual((self.root / 'gateway/run_startup.py').read_text(), original)
        install(self.root)
        after = (self.root / 'gateway/run_startup.py').read_text()
        install(self.root)
        self.assertEqual((self.root / 'gateway/run_startup.py').read_text(), after)
        with self.assertRaisesRegex(ValueError, 'native_anchor_changed'):
            patched_source(original.replace('await self._start_finish_wiring(connected_count)', 'await self.changed()'), 'startup')
        (self.root / 'gateway/ui26_connections_bridge.py').write_text('foreign helper')
        with self.assertRaisesRegex(ValueError, 'helper_conflict'):
            install(self.root)

    def test_shared_satellite_and_disconnected_transport_health(self):
        adapter = SimpleNamespace(_bot_id='bot-test', is_connected=True, _ws=SimpleNamespace(closed=True),
                                  _listen_task=SimpleNamespace(done=lambda: False))
        runner = SimpleNamespace(_primary_profile_name='default', adapters={'wecom': adapter},
            _profile_adapters={'private': {}}, _authorization_adapter=lambda *args: adapter)
        bridge = NativeBridge(runner, self.root / 'unused.sock', BINDINGS, 'wecom')
        with self.assertRaisesRegex(BridgeError, 'wecom_profile_adapter_missing'):
            bridge.adapter('private', 'bot-test')
        obs = bridge.observation(adapter, 'private', 'bot-test')
        self.assertFalse(obs['healthy'])
        self.assertFalse(obs['lifecycle_enabled'])

    def test_invalid_native_error_response_is_sanitized(self):
        path = self.root / 'bridge.sock'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            path.chmod(0o600)
            server.listen(1)
            def response():
                with server.accept()[0] as conn:
                    conn.recv(4096)
                    conn.sendall(json.dumps({'error': {'code': ['fixture-secret'], 'status': 503}}).encode() + b'\n')
            thread = threading.Thread(target=response)
            thread.start()
            try:
                with self.assertRaisesRegex(BridgeError, 'wecom_bridge_response_invalid'):
                    self.client().call('observe')
            finally:
                thread.join(3)
            self.assertFalse(thread.is_alive())

    def test_server_kernel_peer_denial(self):
        async def check():
            adapter = SimpleNamespace(_bot_id='bot-test')
            runner = SimpleNamespace(_primary_profile_name='private', adapters={'wecom': adapter},
                                     _authorization_adapter=lambda *args: adapter)
            bridge = await NativeBridge(runner, self.root / 'peer.sock', BINDINGS, 'wecom').start()
            try:
                with patch('deploy.hermes.ui26_connections_bridge.peer_uid', return_value=os.getuid() + 1):
                    reader, writer = await asyncio.open_unix_connection(str(bridge.path))
                    writer.write(b'{}\n')
                    await writer.drain()
                    result = json.loads(await reader.readline())
                    self.assertEqual(result['error'], dict(code='wecom_bridge_peer_denied', status=403))
                    writer.close()
                    await writer.wait_closed()
            finally:
                await bridge.close()
        asyncio.run(check())


if __name__ == '__main__':
    unittest.main()
