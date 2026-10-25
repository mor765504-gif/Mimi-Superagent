"""Actual U08 grant + installed BiliAPI methods against U07's actual Core gate.

No external request is made. Nav and service lifecycle are existing test ports;
calling any installed BiliAPI operation is a test failure.
"""
import importlib.util
from pathlib import Path
import sys
import unittest
import test_connections as prior
from adapters.ui26_connections import BilibiliSource, ConnectionError

PRODUCER = Path(__file__).resolve().parents[4] / 'U08/.local/backend/deploy/mimi-bili'
sys.path.insert(0, str(PRODUCER))
from bili_api import BiliAPI
from ui26_preferences import U07BiliGrant


class BiliCapabilitiesTests(unittest.TestCase):
    setUp = prior.ConnectionTests.setUp
    stop_loop = prior.ConnectionTests.stop_loop
    action = prior.ConnectionTests.action

    def install(self, operations=('collect', 'follow')):
        def no_network(*args, **kwargs):
            self.fail('installed operation was called while only checking capability')
        self.api = BiliAPI(cookie='isolated-fixture', csrf='isolated-fixture', opener=no_network)
        original = self.sources['bilibili']
        self.sources['bilibili'] = BilibiliSource(original.cookie_reader, 42, lifecycle=original.lifecycle,
            http=self.bili_http, installed_operations={op: getattr(self.api, op) for op in operations})
        self.grant = U07BiliGrant(self.service, lambda: prior.IDENTITY, account_mid=42)
        return self.action('bilibili')

    def test_default_read_only_even_with_current_write_host_grants(self):
        self.grants[prior.SCOPE]['bilibili'].update({'collect', 'follow'})
        self.assertEqual(self.action('bilibili')['status'], 'PASS')
        grant = U07BiliGrant(self.service, lambda: prior.IDENTITY, account_mid=42)
        self.assertTrue(grant('alice', 'browse'))
        for op in ('collect', 'follow'):
            with self.assertRaisesRegex(ConnectionError, 'source_not_executable'):
                grant('alice', op)
        self.assertEqual(self.sources['bilibili'].probe()['permissions'], ['read'])

    def test_installed_operations_do_not_grant_host_permission(self):
        self.assertEqual(self.install()['status'], 'PASS')
        self.assertTrue(self.grant('alice', 'browse'))
        self.assertEqual(self.sources['bilibili'].probe()['permissions'], ['read', 'collect', 'follow'])
        for op in ('collect', 'follow'):
            with self.assertRaisesRegex(ConnectionError, 'source_permission_denied'):
                self.grant('alice', op)

    def test_only_current_account_binding_identity_and_exact_operation_allowed(self):
        self.grants[prior.SCOPE]['bilibili'].update({'collect', 'follow'})
        self.assertEqual(self.install(('collect',))['status'], 'PASS')
        self.assertTrue(self.grant('alice', 'collect'))
        self.assertFalse(self.grant('mallory', 'collect'))
        self.assertFalse(self.grant('alice', 'post'))
        self.assertFalse(U07BiliGrant(self.service, lambda: prior.IDENTITY, account_mid=99)('alice', 'collect'))
        with self.assertRaisesRegex(ConnectionError, 'source_not_executable'):
            self.grant('alice', 'follow')
        self.bili_http.return_value = 200, dict(code=0, data=dict(isLogin=True, mid=99))
        with self.assertRaisesRegex(ConnectionError, 'bilibili_account_mismatch'):
            self.grant('alice', 'collect')
        self.bili_http.return_value = 200, dict(code=0, data=dict(isLogin=True, mid=42))
        with self.store._lock:
            self.store.conn.execute("UPDATE ui26_source_bindings SET target='99' WHERE source='bilibili'")
            self.store.conn.commit()
        with self.assertRaisesRegex(ConnectionError, 'binding_target_changed'):
            self.grant('alice', 'collect')

    def test_revoked_grant_receipt_replay_and_uninstalled_operation_stay_denied(self):
        self.grants[prior.SCOPE]['bilibili'].update({'collect', 'follow'})
        receipt = self.install()
        self.assertEqual(receipt['status'], 'PASS')
        self.assertTrue(self.grant('alice', 'collect'))
        self.assertTrue(self.grant('alice', 'follow'))
        self.grants[prior.SCOPE]['bilibili'].remove('collect')
        replay = self.action('bilibili', key='bilibili-connect', version=0)
        self.assertTrue(replay['replayed'])
        self.assertEqual(replay['status'], 'PASS', 'historic receipt is preserved')
        with self.assertRaisesRegex(ConnectionError, 'source_permission_denied'):
            self.grant('alice', 'collect')
        original = self.sources['bilibili']
        self.sources['bilibili'] = BilibiliSource(original.cookie_reader, 42, lifecycle=original.lifecycle,
                                               http=self.bili_http)
        with self.assertRaisesRegex(ConnectionError, 'source_not_executable'):
            self.grant('alice', 'follow')
        self.assertEqual(self.action('bilibili', 'disconnect')['status'], 'PASS')
        with self.assertRaisesRegex(ConnectionError, 'binding_disabled'):
            self.grant('alice', 'browse')

    def test_invalid_declarations_rejected_and_host_map_copied(self):
        original = self.sources['bilibili']
        for operations in (['collect'], {'collect': True}, {'post': lambda: None}, {'follow': None}):
            with self.subTest(operations=operations), self.assertRaisesRegex(ValueError, 'installed_operations_invalid'):
                BilibiliSource(original.cookie_reader, 42, installed_operations=operations)
        api = BiliAPI()
        declarations = {'collect': api.collect}
        source = BilibiliSource(original.cookie_reader, 42, http=self.bili_http,
                               installed_operations=declarations)
        declarations['follow'] = api.follow
        self.assertEqual(source.probe()['permissions'], ['read', 'collect'])
        self.bili_http.return_value = 200, dict(code=0, data=dict(isLogin=False, mid=42))
        with self.assertRaisesRegex(ConnectionError, 'bilibili_authorization_expired'):
            source.probe()


if __name__ == '__main__':
    unittest.main()
