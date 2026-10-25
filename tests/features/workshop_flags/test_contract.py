"""Real mount-v1 App -> U21 adapter -> actual single Store, isolated synthetic sources."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path.insert(0, str(ROOT / '.local/backend'))
sys.path.insert(0, str(ROOT / '.local/backend/core/tests'))
sys.path.insert(0, str(I0))
from server.app import App, Request
from server.shared.transport import ApiError
import test_ui26_workshop_flags as fixture

spec = importlib.util.spec_from_file_location('u21_feature', ROOT / 'server/features/workshop_flags/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)


class BoundControl:
    def __init__(self, writer, ctx):
        self.writer, self.ctx = writer, ctx

    def call(self, operation, payload, identity):
        if identity.get('principal') != self.ctx.principal_ref:
            raise ApiError(403, 'DENIED', 'unbound host principal')
        if payload.get('repo_id') != self.ctx.repo_id:
            raise ApiError(403, 'DENIED', 'unbound repository')
        return self.writer.call(operation, {k:v for k,v in payload.items() if k != 'repo_id'}, self.ctx)


class AdapterTests(fixture.IsolatedFlagsCase):
    # Reuse the isolated source construction, not business logic.
    def setUp(self):
        super().setUp()
        self.app = App(root=I0, services={'workshop_control': BoundControl(self.writer, self.ctx), 'workshop_flags_repo_id':'r'})
        self.app.set_auth_provider(lambda req: {'authenticated': True, 'principal': 'c0'})
        feature.register(self.app)

    def request(self, method, suffix, body=None, query=None):
        return self.app.handle(Request(method, '/api/features/workshop_flags/' + suffix, query or {}, {}, json=body))

    def test_real_action_route_reload_and_correction(self):
        status, source = self.request('GET', 'incidents')
        self.assertEqual(status, 200)
        self.assertEqual(len(source['incidents']), 2)
        payload = dict(request_key='route', incident_id='incident-1', expected_version=0, action='redo')
        status, first = self.request('POST', 'decisions', payload)
        ref = first['decision']['decision_ref']
        self.assertEqual(first['effects'][ref]['status'], 'accepted')
        self.assertEqual(self.request('POST', 'decisions', payload)[1]['decision']['decision_ref'], ref)
        self.assertEqual(self.request('GET', 'decisions', query={'incident_id':['incident-1']})[1]['current']['decision_ref'], ref)
        corrected = self.request('POST', 'corrections', dict(request_key='route-undo', incident_id='incident-1',
            expected_version=1, supersedes=ref, reason='用户撤销'))[1]
        self.assertEqual(corrected['current']['supersedes'], ref)
        self.assertEqual(corrected['effects'][ref]['status'], 'accepted')
        self.assertEqual(len(self.redo.submissions), 1)

    def test_routes_truthfully_reject_auth_and_unbound_host(self):
        self.app.auth_provider = lambda req: None
        with self.assertRaises(ApiError) as raised:
            self.request('GET', 'incidents')
        self.assertEqual(raised.exception.status, 401)
        # Fixture mode never gives this mutation adapter a fabricated identity.
        self.app.fixture = True
        with self.assertRaises(ApiError) as raised:
            self.request('POST', 'decisions', {})
        self.assertEqual(raised.exception.status, 401)
        self.app.auth_provider = lambda req: {'authenticated':True, 'principal':'c0'}
        self.app.services.clear()
        with self.assertRaises(ApiError) as raised:
            self.request('GET', 'incidents')
        self.assertEqual(raised.exception.status, 503)

    def test_conflict_includes_authoritative_projection_and_spoof_rejected(self):
        first = self.decide()
        with self.assertRaises(ApiError) as raised:
            self.request('POST', 'decisions', dict(request_key='conflict', incident_id='incident-1', expected_version=0, action='ok'))
        self.assertEqual(raised.exception.code, 'VERSION_CONFLICT')
        self.assertEqual(raised.exception.details['current'], first['current'])
        with self.assertRaises(ApiError) as raised:
            self.request('POST', 'decisions', dict(request_key='spoof', incident_id='incident-2', expected_version=0, action='ok', principal='other'))
        self.assertEqual(raised.exception.code, 'INVALID_REQUEST')

    def test_unresolved_history_conflict_is_409_and_original_recovery_remains_routed(self):
        self.redo.timeout = True
        first = self.request('POST', 'decisions', dict(request_key='unknown-route', incident_id='incident-1',
            expected_version=0, action='redo'))[1]
        ref = first['decision']['decision_ref']
        self.assertEqual(first['effects'][ref]['status'], 'unknown')
        self.request('POST', 'corrections', dict(request_key='correct-route', incident_id='incident-1',
            expected_version=1, supersedes=ref, reason='更正'))
        with self.assertRaises(ApiError) as raised:
            self.request('POST', 'decisions', dict(request_key='blocked-route', incident_id='incident-1',
                expected_version=2, action='redo'))
        self.assertEqual((raised.exception.status, raised.exception.code), (409, 'REDO_UNRESOLVED'))
        self.assertEqual(raised.exception.details['effects'][ref]['status'], 'unknown')
        recovered = self.request('POST', 'redo', {'decision_ref':ref})[1]
        self.assertEqual((recovered['status'], recovered['decision_ref']), ('accepted', ref))
        self.assertEqual(len(self.redo.submissions), 1)

if __name__ == '__main__':
    unittest.main()
