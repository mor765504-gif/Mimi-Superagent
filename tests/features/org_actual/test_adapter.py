"""Frozen I0 host + actual U16 routes + concrete Core registry writer."""
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent/'I0'
sys.path.insert(0, str(I0))
sys.path.insert(0, str(ROOT/'.local/backend'))
from server.app import App, Request
from server.shared.transport import ApiError
from engineering.parallel_control.ui26_org_actual import OrgActual
spec = importlib.util.spec_from_file_location('org_actual_cases', ROOT/'.local/backend/core/tests/test_ui26_org_actual.py')
cases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases)


class AdapterTests(unittest.TestCase):
    setUp = cases.OrgActualTests.setUp
    tearDown = cases.OrgActualTests.tearDown
    make_service = cases.OrgActualTests.make_service
    # Base case assertions are also executed across a real Core service. These
    # route tests add the trusted host boundary rather than fake business logic.
    def app(self, fixture=False, identity=None, source_kind='registry'):
        app = App(root=ROOT, fixture=fixture, services={'org_actual': {
            'connection': self.db, 'registry_path': self.registry, 'observations_path': self.log,
            'coverage_path': self.coverage, 'source_id': 'formal', 'observation_source_id': 'events',
            'readers': ['reader'], 'writers': ['owner'], 'source_kind': source_kind, 'clock': lambda: cases.NOW}})
        app.set_auth_provider(lambda req: cases.IDENTITY if identity is None else identity)
        app.register_features()
        return app

    def req(self, app, method='GET', body=None):
        path = '/api/features/org_actual/' + ('snapshot' if method == 'GET' else 'decisions')
        return app.handle(Request(method, path, {}, {}, json=body))

    def test_route_accept_refresh_undo_and_new_service_readback(self):
        app = self.app()
        status, initial = self.req(app)
        self.assertEqual(status, 200)
        payload = {'proposal_id': 'caller-worker', 'choice': 'accept', 'expected_version': 0,
                   'expected_registry_version': initial['registry_version'], 'request_key': 'route1'}
        status, accepted = self.req(app, 'POST', payload)
        self.assertEqual(status, 200)
        self.assertEqual(accepted['seats'][2]['called_via'], ['lead'])
        self.assertEqual(self.req(self.app())[1]['proposals'][0]['status'], 'accepted')
        payload.update(choice='undo', expected_version=1, expected_registry_version=accepted['registry_version'], request_key='route2')
        status, undone = self.req(app, 'POST', payload)
        self.assertEqual(undone['seats'][2]['called_via'], [])
        self.assertEqual(undone['receipt']['correction_of'], accepted['receipt']['decision_ref'])

    def test_route_does_not_trust_body_identity(self):
        app = self.app(identity={'authenticated': True, 'principal': 'reader'})
        snapshot = self.req(app)[1]
        body = {'proposal_id': 'caller-worker', 'choice': 'accept', 'expected_version': 0,
                'expected_registry_version': snapshot['registry_version'], 'request_key': 'forged', 'principal': 'owner'}
        with self.assertRaises(ApiError) as cm:
            self.req(app, 'POST', body)
        self.assertEqual(cm.exception.status, 400)
        body.pop('principal')
        with self.assertRaises(ApiError) as cm:
            self.req(app, 'POST', body)
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(json.loads(self.registry.read_text()), cases.REGISTRY)

    def test_anonymous_fixture_and_missing_binding_fail_truthfully(self):
        with self.assertRaises(ApiError) as cm:
            self.req(self.app(identity={}))
        self.assertEqual(cm.exception.status, 401)
        with self.assertRaises(ApiError) as cm:
            self.req(self.app(source_kind='fixture'))
        self.assertEqual(cm.exception.code, 'FIXTURE_FORBIDDEN')
        fixture = self.req(self.app(fixture=True, source_kind='fixture'))[1]
        self.assertEqual(fixture['source']['kind'], 'fixture')
        app = self.app()
        app.services.clear()
        with self.assertRaises(ApiError) as cm:
            self.req(app)
        self.assertEqual(cm.exception.code, 'ORG_ACTUAL_NOT_CONFIGURED')

if __name__ == '__main__':
    unittest.main()
