"""Real mount-v1 App handlers -> U12 adapter -> actual isolated Core/outbox."""
from pathlib import Path
import importlib.util
import json
import sys
import unittest
ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent/'I0'
sys.path[:0] = [str(ROOT), str(I0), str(ROOT/'.local/backend'), str(ROOT/'.local/backend/core')]
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.notifications.feature import register
from server.features.notifications.core_client import CoreNotifications
from adapters.notify.ui26_notifications import NotificationHost
spec = importlib.util.spec_from_file_location('u12_backend_tests', ROOT/'.local/backend/core/tests/test_ui26_notifications.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)

class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.data = fixtures.NotificationTests()
        self.data.setUp()
        self.addCleanup(self.data.doCleanups)
        self.host = NotificationHost(self.data.service, lambda selector: self.data.auth if selector == 'trusted-selector' else {})
        # Actual CoreClient.call protocol, with in-process owner-only transport.
        class Client:
            def call(inner, op, args):
                self.assertEqual(op, 'ui26_notifications')
                return self.host.call(args)
        self.binding = CoreNotifications(Client(), {('alice','personal'):'trusted-selector'})
        self.app = App(services={'notifications':self.binding})
        self.app.set_auth_provider(lambda request: self.data.auth)
        register(self.app)

    def request(self, method, suffix, body=None):
        return self.app.handle(Request(method, '/api/features/notifications/'+suffix, {}, {'x-principal':'bob'}, body))

    def test_actual_application_entry_read_refresh_after_core_reopen(self):
        status, response = self.request('POST','send', self.data.payload)
        self.assertEqual(status, 200)
        item = response['item']
        self.assertEqual(item['status'], 'queued')
        self.assertFalse(item['delivered'])
        status, read = self.request('POST','items/'+item['notification_id']+'/read', {})
        self.assertIsNotNone(read['item']['read_at'])
        self.data.store.close()
        self.data.store = fixtures.Store(self.data.root/'core.sqlite3',self.data.root/'blobs')
        self.data.make_service()
        self.host.service = self.data.service
        self.assertEqual(self.request('GET','items')[1]['items'][0]['read_at'], read['item']['read_at'])
        self.assertEqual(self.request('POST','send',self.data.payload)[1]['item']['outbox_id'],item['outbox_id'])
        self.assertEqual(len(list((self.data.notifier.spool_dir/'new').glob('*.json'))), 1)

    def test_open_list_and_channels_never_send_and_missing_binding_fails(self):
        self.assertEqual(self.request('GET','items'), (200, {'items':[]}))
        self.assertEqual(len(self.request('GET','channels')[1]['channels']),1)
        self.assertEqual(list((self.data.notifier.spool_dir/'new').glob('*.json')),[])
        self.app.services.clear()
        with self.assertRaises(ApiError) as error:
            self.request('GET','items')
        self.assertEqual(error.exception.status,503)

    def test_trusted_auth_only_body_cannot_spoof_owner_or_target(self):
        for body in (dict(self.data.payload,principal='bob'), dict(self.data.payload,to='chat:attacker')):
            with self.assertRaises(ApiError) as error:
                self.request('POST','send',body)
            self.assertEqual(error.exception.status,400)
        self.data.auth = dict(self.data.auth, authenticated=False)
        with self.assertRaises(ApiError) as error:
            self.request('GET','items')
        self.assertEqual(error.exception.status,401)

    def test_upstream_u07_permission_errors_keep_typed_application_response(self):
        # Use the producer's actual error class, not a ValueError lookalike.
        producer = ROOT.parent/'U07/.local/backend/adapters/ui26_connections.py'
        producer_spec = importlib.util.spec_from_file_location('u12_u07_contract', producer)
        module = importlib.util.module_from_spec(producer_spec)
        sys.modules[producer_spec.name] = module
        producer_spec.loader.exec_module(module)
        from unittest.mock import patch
        with patch.object(self.data.connections, 'read_binding', side_effect=module.ConnectionError('source_permission_denied',403)):
            with self.assertRaises(ApiError) as error:
                self.request('GET','channels')
            self.assertEqual(error.exception.status,403)
            self.assertEqual(error.exception.code,'source_permission_denied')

    def test_read_has_no_delivery_payload_and_other_identity_cannot_modify(self):
        item = self.request('POST','send',self.data.payload)[1]['item']
        with self.assertRaises(ApiError) as error:
            self.request('POST','items/'+item['notification_id']+'/read',{'principal':'bob'})
        self.assertEqual(error.exception.status,400)
        self.data.auth = dict(self.data.auth,principal='bob')
        with self.assertRaises(ApiError) as error:
            self.request('POST','items/'+item['notification_id']+'/read',{})
        self.assertEqual(error.exception.status,403)

if __name__ == '__main__':
    unittest.main()
