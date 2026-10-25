"""Use the actual I0 App/mount/identity gate with U26's real feature module."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path.insert(0, str(ROOT / '.local/backend'))
sys.path.insert(0, str(I0))
from server.app import App, Request
from server.shared.transport import ApiError

spec = importlib.util.spec_from_file_location('u26_feature_under_test', ROOT / 'server/features/gu_injection/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)


class MountTests(unittest.TestCase):
    def test_real_host_register_identity_route_and_send_hook(self):
        app = App(root=ROOT)
        app.register_features()
        self.assertIn('gu_injection', app.features)
        path = '/api/features/gu_injection/sessions/s/capabilities'
        with self.assertRaises(ApiError) as caught:
            app.handle(Request('GET', path, {}, {}))
        self.assertEqual(caught.exception.status, 401)
        auth = {'authenticated': True, 'principal': 'owner', 'profile': {'genui': {
            'supports_ui': True, 'channel': 'panel', 'locale': 'zh-CN'}}, 'allowed_sessions': ['s'], 'allowed_seats': []}
        app.set_auth_provider(lambda request: auth)
        status, response = app.handle(Request('GET', path, {}, {}))
        self.assertEqual(status, 200)
        self.assertEqual(response['capabilities']['catalog_version'], 'mimi-ui/1')
        prepared = app.services['gu_injection'].prepare_session_chat(auth, 's', {'message': 'hello'})
        self.assertIn('```mimi-ui', prepared['instructions'])
        with self.assertRaises(ApiError) as caught:
            app.handle(Request('GET', '/api/features/gu_injection/sessions/foreign/capabilities', {}, {}))
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(ApiError) as caught:
            app.handle(Request('POST', path, {}, {}, json={'supports_app': True}))
        self.assertEqual(caught.exception.status, 405)


if __name__ == '__main__':
    unittest.main()
