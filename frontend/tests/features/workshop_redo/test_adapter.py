"""Run against the I0 host read-only, with an explicit control-call fixture."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path.insert(0, str(I0))
sys.path.insert(0, str(ROOT))
from server.app import App, Request
from server.shared.transport import ApiError

spec = importlib.util.spec_from_file_location('u18_feature', ROOT / 'server/features/workshop_redo/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)


class ControlFixture:
    def __init__(self):
        self.calls = []
    def call(self, operation, payload, identity):
        self.calls.append((operation, payload, identity))
        return {'status':'pending', 'evidence_level':'fixture'}


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.control = ControlFixture()
        self.app = App(root=I0, services={'workshop_control':self.control,'workshop_redo_repo_id':'repo'})
        self.auth = dict(authenticated=True, principal='trusted-user', profile=None,
                         allowed_sessions=[], allowed_seats=[])
        self.app.set_auth_provider(lambda _request:self.auth)
        feature.register(self.app)

    def request(self, body=None, method='POST', suffix='redo'):
        return self.app.handle(Request(method, feature.PREFIX+'/'+suffix, {}, {}, body))

    def test_original_body_ids_and_host_identity_forwarded(self):
        body = dict(task_id='native-task', attempt_id='native-attempt', request_key='same', expected_version=12)
        status,result = self.request(body)
        self.assertEqual(status,200)
        self.assertEqual(result['status'],'pending')
        operation,payload,identity = self.control.calls[0]
        self.assertEqual(operation,'workshop_redo.redo')
        self.assertEqual(payload,dict(body,repo_id='repo'))
        self.assertEqual(identity['principal'],'trusted-user')

    def test_browser_cannot_supply_principal_or_host_capability(self):
        for field in ('principal','identity','confirm_exit','cancel_grant','argv'):
            with self.assertRaises(ApiError) as raised:
                self.request(dict(task_id='t',request_key='k',**{field:'untrusted'}))
            self.assertEqual(raised.exception.code,'INVALID_REQUEST')
        self.assertEqual(self.control.calls,[])

    def test_unauthenticated_even_fixture_cannot_authorize_control(self):
        self.auth = dict(self.auth,authenticated=False,principal=None)
        with self.assertRaises(ApiError) as raised:
            self.request(dict(task_id='t',request_key='k'))
        self.assertEqual(raised.exception.status,401)
        self.assertEqual(self.control.calls,[])

    def test_unbound_and_failure_do_not_fall_back(self):
        self.app.services.clear()
        with self.assertRaises(ApiError) as raised:
            self.request(None,'GET','tasks')
        self.assertEqual(raised.exception.code,'WORKSHOP_UNAVAILABLE')
        self.assertEqual(self.control.calls,[])

    def test_named_read_and_collect_operations(self):
        self.request(None,'GET','tasks')
        self.request(dict(task_id='t',attempt_id='a',request_key='k',expected_version=1),suffix='collect')
        self.assertEqual([c[0] for c in self.control.calls],['workshop_redo.tasks','workshop_redo.collect'])


if __name__ == '__main__':
    unittest.main()
