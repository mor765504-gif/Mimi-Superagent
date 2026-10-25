"""Real I0 mount-v1 handlers -> real U25 adapter -> real Core Store.
Only Hermes history and trusted identity are explicit controlled fixtures.
"""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / '.local/backend/core'))
sys.path.insert(0, str(I0))
from server.app import App, Request
from server.shared.transport import ApiError
from assisthub_core.store import Store
spec = importlib.util.spec_from_file_location('u25_feature', ROOT / 'server/features/chat_feedback/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)

IDENTITY = dict(authenticated=True, principal='alice', profile='default', allowed_sessions=['s-a','s-b'], allowed_seats=[])


class History:
    def request(self, service, path):
        sid = 's-b' if '/s-b/' in path else 's-a'
        return {'session_id': sid, 'data': [dict(id=71 if sid == 's-a' else 81, session_id=sid, role='assistant')]}


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = Path(self.tmp.name)
        self.store = Store(p / 'core.db', p / 'blobs')
        self.store.conn.executescript((ROOT / '.local/backend/core/assisthub_core/ui26_schema_chat_feedback.sql').read_text())
        self.app = App(services={'chat_feedback': feature.bind_core(self.store, History())})
        self.auth = dict(IDENTITY)
        self.app.set_auth_provider(lambda request: self.auth)
        feature.register(self.app)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def call(self, method, suffix, body=None, query=None):
        return self.app.handle(Request(method, '/api/features/chat_feedback/' + suffix, query or {}, {}, body))

    def test_actual_adapter_cycle_batch_and_request_query(self):
        for version, rating in enumerate(('up','down',None)):
            code, response = self.call('POST','rating',dict(session_id='s-a',message_id='71',rating=rating,expected_version=version,request_key='r'+str(version)))
            self.assertEqual(code,200)
            self.assertTrue(response['applied'])
        _, read = self.call('GET','ratings',query={'session_id':['s-a'],'message_id':['71']})
        self.assertIsNone(read['feedback'][0]['rating'])
        self.assertEqual(read['feedback'][0]['version'],3)
        _, query = self.call('GET','request',query={'session_id':['s-a'],'message_id':['71'],'request_key':['r0']})
        self.assertTrue(query['known'])
        self.assertEqual(query['feedback']['version'],3)

    def test_browser_cannot_supply_owner_and_wrong_session_denied(self):
        body=dict(session_id='s-a',message_id='71',rating='up',expected_version=0,request_key='r',owner='other')
        with self.assertRaises(ApiError) as error: self.call('POST','rating',body)
        self.assertEqual(error.exception.status,400)
        del body['owner']
        self.auth = dict(IDENTITY, principal='bob', allowed_sessions=['s-b'])
        with self.assertRaises(ApiError) as error: self.call('POST','rating',body)
        self.assertEqual(error.exception.status,403)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM chat_feedback').fetchone()[0],0)

    def test_anonymous_fixture_still_fails_and_missing_service_truthful(self):
        self.auth=None
        self.app.fixture=True
        with self.assertRaises(ApiError) as error:
            self.call('GET','ratings',query={'session_id':['s-a'],'message_id':['71']})
        self.assertEqual(error.exception.status,401)
        self.auth=IDENTITY
        self.app.services.clear()
        with self.assertRaises(ApiError) as error:
            self.call('GET','ratings',query={'session_id':['s-a'],'message_id':['71']})
        self.assertEqual(error.exception.status,503)

    def test_no_empty_batch_or_owner_claim_can_bypass_authority(self):
        with self.assertRaises(ApiError) as error: self.call('GET','ratings',query={'session_id':['s-a']})
        self.assertEqual(error.exception.status,400)
        with self.assertRaises(ApiError) as error:
            self.call('GET','ratings',query={'session_id':['s-a','s-b'],'message_id':['71']})
        self.assertEqual(error.exception.status,400)


if __name__ == '__main__': unittest.main()
