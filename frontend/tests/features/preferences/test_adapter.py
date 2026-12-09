"""Real I0 host + U08 adapter + Core, isolated DB and trusted test identity."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path[:0] = [str(I0), str(ROOT / '.local/backend/core')]
from server.app import App, create_server
from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService, CorePreferencesHost
from assisthub_core.core_protocol import CoreUnavailable
from server.shared.transport import ApiError

spec = importlib.util.spec_from_file_location('u08_preferences_feature', ROOT / 'server/features/preferences/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)
proxy_spec = importlib.util.spec_from_file_location('u08_preferences_proxy', ROOT / 'server/features/preferences/core_client.py')
proxy_module = importlib.util.module_from_spec(proxy_spec)
proxy_spec.loader.exec_module(proxy_module)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name)
        self.store = Store(path / 'core.db', path / 'blobs')
        self.store.conn.executescript((ROOT / '.local/backend/core/assisthub_core/ui26_schema_preferences.sql').read_text())
        self.service = PreferencesService(self.store)
        self.identity = {'authenticated': True, 'principal': 'alice', 'profile': {'timezone': 'Asia/Shanghai'},
                         'allowed_sessions': [], 'allowed_seats': []}
        self.app = App(root=ROOT, services={'preferences': self.service})
        self.app.set_auth_provider(lambda request: self.identity)
        feature.register(self.app)
        self.server = create_server(self.app, port=18380)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_port) + '/api/features/preferences'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.store.close()
        self.tmp.cleanup()

    def request(self, body=None, headers=None):
        req = Request(self.url, data=json.dumps(body).encode() if body is not None else None,
                      headers={'Content-Type': 'application/json', **(headers or {})}, method='PATCH' if body is not None else 'GET')
        try:
            response = urlopen(req)
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, json.load(response)

    def test_real_http_save_repeat_conflict_and_host_owner_binding(self):
        status, current = self.request()
        self.assertEqual((status, current['version']), (200, 0))
        body = {'changes': {'proactive_suggestions_enabled': True}, 'request_key': 'one', 'expected_version': 0}
        status, saved = self.request(body, headers={'X-Principal': 'bob'})
        self.assertEqual((status, saved['saved_version']), (200, 1))
        self.assertTrue(self.service.get('alice', self.identity['profile'])['values']['proactive_suggestions_enabled'])
        self.assertFalse(self.service.get('bob', self.identity['profile'])['values']['proactive_suggestions_enabled'])
        self.assertEqual(self.request(body)[1]['reason'], 'replayed')
        status, conflict = self.request({**body, 'request_key': 'stale'})
        self.assertEqual((status, conflict['error']['code']), (409, 'VERSION_CONFLICT'))
        status, invalid = self.request({**body, 'principal': 'bob'})
        self.assertEqual((status, invalid['error']['code']), (400, 'INVALID_INPUT'))

    def test_missing_identity_service_and_profile_do_not_fallback(self):
        self.identity = None
        self.assertEqual(self.request()[0], 401)
        self.identity = {'authenticated': True, 'principal': 'alice'}
        self.assertEqual(self.request()[1]['error']['code'], 'TIMEZONE_REQUIRED')
        self.app.services.clear()
        self.assertEqual(self.request()[1]['error']['code'], 'FEATURE_UNAVAILABLE')

    def test_concrete_core_proxy_with_real_domain_dispatch_and_upstream_refusal(self):
        host = CorePreferencesHost(self.store, {'alice-scope': {'principal': 'alice', 'profile': self.identity['profile']}})
        calls = []
        class TransportBoundary:
            unavailable = False
            def call(self, op, request):
                if self.unavailable:
                    raise CoreUnavailable('test unavailable boundary')
                calls.append((op, request))
                return host.call(request, privileged=True)
        boundary = TransportBoundary()
        proxy = proxy_module.CorePreferences(boundary, {'alice': 'alice-scope'})
        self.app.services['preferences'] = proxy
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(calls[0], ('ui26_preferences', {'selector': 'alice-scope', 'operation': 'get', 'args': {}}))
        boundary.unavailable = True
        status, result = self.request()
        self.assertEqual((status, result['error']['code']), (503, 'PREFERENCES_UPSTREAM_UNAVAILABLE'))


if __name__ == '__main__':
    unittest.main()
