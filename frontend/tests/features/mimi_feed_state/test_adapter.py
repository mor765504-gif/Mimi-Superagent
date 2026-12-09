import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request as HTTPRequest, urlopen
from support import make_host, App, Request, ApiError, register, create_server

BASE = '/api/features/mimi_feed_state'


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app, self.store, self.source = make_host(self.tmp.name)
        _, listing = self.app.handle(Request('GET', '/api/features/mimi_feed_source/items', {}, {}))
        self.ids = [i['content_id'] for i in listing['items']]

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def call(self, route, body, headers=None):
        return self.app.handle(Request('POST', BASE+route, {}, headers or {}, body))

    def test_real_source_detail_core_and_second_session_readback(self):
        self.assertEqual(len(self.ids), 4)
        code, initial = self.call('/get', {'content_ids': self.ids})
        self.assertEqual((code, initial['unread_count']), (200, 4))
        body = {'content_ids': self.ids[:2], 'expected_versions': dict.fromkeys(self.ids[:2], 0), 'request_key': 'read'}
        self.assertTrue(self.call('/read', body)[1]['applied'])
        other = Request('POST', BASE+'/get', {}, {'X-Principal': 'attacker', 'X-Session': 'other'}, {'content_ids': self.ids})
        self.assertEqual(self.app.handle(other)[1]['unread_count'], 2)
        self.assertEqual(self.call('/read', body)[1]['replayed'], True)

    def test_conflicts_permission_and_failure_statuses(self):
        self.call('/rating', {'content_id': self.ids[0], 'rating': 'up', 'expected_version': 0, 'request_key': 'r'})
        status, error = self.call('/read', {'content_ids': self.ids[:2], 'expected_versions': dict.fromkeys(self.ids[:2], 0), 'request_key': 'a'})
        self.assertEqual(status, 409)
        self.assertEqual(error['error']['code'], 'FEED_STATE_CONFLICT')
        self.assertEqual(self.call('/get', {'content_ids': self.ids})[1]['unread_count'], 4)
        with self.assertRaises(ApiError) as error:
            self.call('/get', {'content_ids': self.ids, 'principal': 'spoof'})
        self.assertEqual(error.exception.status, 400)
        with self.assertRaises(ApiError) as error:
            self.call('/get', {'content_ids': ['feed:ai_daily:missing']})
        self.assertEqual(error.exception.status, 404)
        app = App(); register(app)
        with self.assertRaises(ApiError) as error:
            app.handle(Request('POST', BASE+'/get', {}, {'X-Principal': 'alice'}, {'content_ids': []}))
        self.assertEqual(error.exception.status, 401)
        app.set_auth_provider(lambda r: {'authenticated': True, 'principal': 'trusted'})
        with self.assertRaises(ApiError) as error:
            app.handle(Request('POST', BASE+'/get', {}, {}, {'content_ids': []}))
        self.assertEqual(error.exception.status, 503)

    def test_real_loopback_http_routes(self):
        server = create_server(self.app, 18540)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            def post(path, body):
                req = HTTPRequest('http://127.0.0.1:18540'+BASE+path, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
                with urlopen(req) as response: return json.load(response)
            first = post('/rating', {'content_id': self.ids[0], 'rating': 'down', 'expected_version': 0, 'request_key': 'http'})
            self.assertEqual(first['states'][0]['rating'], 'down')
            actual = post('/get', {'content_ids': self.ids[:1]})
            self.assertEqual(actual['states'], first['states'])
            with self.assertRaises(HTTPError) as error:
                post('/rating', {'content_id': self.ids[0], 'rating': None, 'expected_version': 0, 'request_key': 'stale'})
            self.assertEqual(error.exception.code, 409)
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__': unittest.main()
