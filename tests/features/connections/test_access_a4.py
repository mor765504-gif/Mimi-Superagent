"""a4 actual local processes; portable identity denial is not Linux cross-UID proof."""
import asyncio
import json
import os
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import test_native_bridge as prior
from deploy.hermes.ui26_connections_bridge import (
    BridgeClient, BridgeError, NativeBridge, access_policy, start_from_config,
)


class AccessTests(unittest.TestCase):
    setUp = prior.NativeBridgeTests.setUp
    start = prior.NativeBridgeTests.start
    cleanup_process = prior.NativeBridgeTests.cleanup_process

    def configure(self, allowed=None):
        self.ipc = self.root / 'ipc'
        self.ipc.mkdir(mode=0o700)
        self.ipc.chmod(0o2710)
        self.gid = self.ipc.stat().st_gid
        self.assertIn(self.gid, {*os.getgroups(), os.getegid()})
        config = json.loads((self.root / 'bridge.json').read_text())
        config.update(socket=str(self.ipc / 'bridge.sock'), access=dict(
            allowed_peer_uids=allowed if allowed is not None else [os.getuid()],
            socket_group_gid=self.gid))
        (self.root / 'bridge.json').write_text(json.dumps(config))

    def client(self, **changes):
        return BridgeClient(self.ipc / 'bridge.sock', 'host-wecom-private', 'private', 'bot-test',
                            **dict(trusted_server_uids=[os.getuid()], socket_group_gid=self.gid, **changes))

    def test_shared_config_actual_process_lifecycle_and_permissions(self):
        self.configure()
        self.assertIn('pid', self.start())
        self.assertEqual(self.ipc.stat().st_mode & 0o7777, 0o2710)
        self.assertEqual((self.ipc / 'bridge.sock').stat().st_gid, self.gid)
        self.assertEqual((self.ipc / 'bridge.sock').stat().st_mode & 0o7777, 0o660)
        self.assertFalse(self.client().call('observe')['healthy'])
        self.assertTrue(self.client().call('connect')['healthy'])
        self.assertFalse(self.client().call('disconnect')['healthy'])
        self.pipe.send('stop')
        self.assertTrue(self.pipe.poll(8))
        stats = self.pipe.recv()
        self.assertEqual((stats['auth'], stats['closed']), (1, 1))
        self.process.join(5)
        self.assertEqual(self.process.exitcode, 0)

    def test_actual_kernel_uid_denied_despite_existing_group_and_forged_identity(self):
        # Same real local UID intentionally absent from allowlist. No peer mock.
        self.configure([os.getuid() + 1])
        self.assertIn('pid', self.start())
        with self.assertRaisesRegex(BridgeError, 'wecom_bridge_peer_denied'):
            self.client().call('connect')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(str(self.ipc / 'bridge.sock'))
            sock.sendall(json.dumps(dict(uid=os.getuid() + 1, principal='core',
                operation='connect', selector='host-wecom-private')).encode() + b'\n')
            result = json.loads(sock.recv(4096))
            self.assertEqual(result['error']['code'], 'wecom_bridge_peer_denied')
        self.pipe.send('stop')
        self.assertTrue(self.pipe.poll(8))
        self.assertEqual(self.pipe.recv()['auth'], 0, 'denied peer must never reach native auth')
        self.process.join(5)
        self.assertEqual(self.process.exitcode, 0)

    def test_client_validates_kernel_peer_before_request(self):
        self.configure()
        self.assertIn('pid', self.start())
        with patch('deploy.hermes.ui26_connections_bridge.peer_uid', return_value=os.getuid() + 1):
            with self.assertRaisesRegex(BridgeError, 'wecom_bridge_peer_denied'):
                self.client().call('connect')
        self.pipe.send('stop')
        self.assertTrue(self.pipe.poll(8))
        self.assertEqual(self.pipe.recv()['auth'], 0)
        self.process.join(5)
        self.assertEqual(self.process.exitcode, 0)

    def test_shared_paths_reject_broad_access_wrong_group_and_symlink(self):
        self.configure()
        self.assertIn('pid', self.start())
        for mode in (0o2770, 0o2711, 0o755, 0o710):
            self.ipc.chmod(mode)
            with self.assertRaisesRegex(BridgeError, 'wecom_bridge_directory_not_private'):
                self.client().call('observe')
        self.ipc.chmod(0o2710)
        endpoint = self.ipc / 'bridge.sock'
        for mode in (0o666, 0o600, 0o670):
            endpoint.chmod(mode)
            with self.assertRaisesRegex(BridgeError, 'wecom_bridge_endpoint_not_private'):
                self.client().call('observe')
        endpoint.chmod(0o660)
        alias = self.ipc / 'alias.sock'
        alias.symlink_to(endpoint)
        with self.assertRaisesRegex(BridgeError, 'wecom_bridge_endpoint_not_private'):
            BridgeClient(alias, 'host-wecom-private', 'private', 'bot-test',
                         trusted_server_uids=[os.getuid()], socket_group_gid=self.gid).call('observe')
        # Exact GID check independently from OS ownership manipulation.
        other = self.gid + 100000
        with patch('deploy.hermes.ui26_connections_bridge.os.getgroups', return_value=[other]):
            with self.assertRaisesRegex(BridgeError, 'wecom_bridge_directory_not_private'):
                BridgeClient(endpoint, 'host-wecom-private', 'private', 'bot-test',
                             trusted_server_uids=[os.getuid()], socket_group_gid=other).call('observe')

    def test_config_remains_hermes_private_and_uid_policy_is_explicit(self):
        self.configure()
        (self.root / 'bridge.json').chmod(0o640)
        result = self.start()
        self.assertEqual(result.get('code'), 'wecom_bridge_endpoint_not_private', result)
        self.assertFalse((self.ipc / 'bridge.sock').exists())
        for peers, gid in (([], self.gid), ([True], self.gid), ([0], self.gid),
                           (['1000'], self.gid), ([os.getuid()+1], None),
                           ([os.getuid()], True), ([os.getuid()], self.gid+100000)):
            with self.subTest(peers=peers, gid=gid), self.assertRaises(BridgeError):
                access_policy(peers, gid)
        self.assertEqual(access_policy(None, None), (frozenset({os.getuid()}), None))

    def test_cross_uid_config_without_shared_group_cannot_start(self):
        self.configure([os.getuid()+1])
        config_path = self.root / 'bridge.json'
        config = json.loads(config_path.read_text())
        config['access']['socket_group_gid'] = None
        config_path.write_text(json.dumps(config))
        result = self.start()
        self.assertEqual(result.get('code'), 'wecom_bridge_shared_group_required', result)
        self.assertFalse((self.ipc / 'bridge.sock').exists())


if __name__ == '__main__':
    unittest.main()
