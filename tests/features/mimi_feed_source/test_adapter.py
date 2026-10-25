"""Real I0 host + concrete isolated AssistHub adapter; no external services."""
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request as HTTPRequest, urlopen
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[3]
I0 = Path(os.environ.get('UI26_I0_ROOT', ROOT.parent / 'I0'))
sys.path[:0] = [str(ROOT), str(I0), str(ROOT / '.local/backend')]
from server.app import App, Request, create_server
from server.shared.transport import ApiError
from server.features.mimi_feed_source.feature import register
from adapters.ai_daily.ui26_feed import configured_service

AUTH = {'authenticated': True, 'principal': 'isolated-test', 'allowed_sessions': ['test-session'], 'allowed_seats': []}


def app():
    result = App(services={'mimi_feed_source': configured_service({
        'UI26_AI_DAILY_FEED_FILE': str(ROOT / '.local/backend/adapters/ai_daily/fixtures/feed_sample.xml')})})
    result.set_auth_provider(lambda request: AUTH)
    register(result)
    return result


class AdapterTests(unittest.TestCase):
    def test_actual_host_list_detail_identity_and_spoof_ignored(self):
        host = app()
        status, body = host.handle(Request('GET', '/api/features/mimi_feed_source/items', {}, {'X-Principal': 'spoof'}))
        self.assertEqual(status, 200)
        self.assertEqual(len(body['items']), 4)
        item = body['items'][0]
        status, detail = host.handle(Request('GET', '/api/features/mimi_feed_source/items/' + quote(item['content_id'], safe=''), {}, {}))
        self.assertEqual(status, 200)
        self.assertEqual(item, detail['item'])
        self.assertEqual(detail['item']['freshness'], 'unknown')

    def test_auth_and_unknown_details_fail_truthfully(self):
        host = App()
        register(host)
        with self.assertRaises(ApiError) as error:
            host.handle(Request('GET', '/api/features/mimi_feed_source/items', {}, {'X-Principal': 'spoof'}))
        self.assertEqual(error.exception.status, 401)
        with self.assertRaises(ApiError) as error:
            app().handle(Request('GET', '/api/features/mimi_feed_source/items/missing', {}, {}))
        self.assertEqual(error.exception.code, 'CONTENT_NOT_FOUND')

    def test_loopback_real_http_serialization_and_original_source(self):
        host = app()
        server = create_server(host, 18360)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = 'http://127.0.0.1:18360/api/features/mimi_feed_source/items'
            with urlopen(base) as response:
                listing = json.load(response)
            item = listing['items'][0]
            with urlopen(base + '/' + quote(item['content_id'], safe='')) as response:
                detail = json.load(response)['item']
            self.assertEqual(detail['content_id'], item['content_id'])
            self.assertEqual(detail['url'], 'https://example.com/x')
            self.assertEqual(detail['provenance']['issue_url'], 'https://daily.juya.uk/issues/2026-09-23/')
            # Feature does not mount a fake send endpoint or any third-party action.
            with self.assertRaises(HTTPError) as error:
                urlopen(HTTPRequest(base, method='POST', data=b'{}', headers={'Content-Type': 'application/json'}))
            self.assertEqual(error.exception.code, 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
