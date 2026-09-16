import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assisthub_ops.notify import Healthchecks, Telegram  # noqa: E402

TOKEN = '123456:SECRET-token'


class FakeOpener:
    def __init__(self, status=200, body=b'{"ok":true}', raises=None):
        self.status, self.body, self.raises, self.requests = status, body, raises, []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.raises:
            raise self.raises
        if self.status >= 400:
            raise urllib.error.HTTPError(request.full_url, self.status, 'err', {}, io.BytesIO(b'{"description":"x"}'))
        resp = io.BytesIO(self.body)
        resp.status = self.status
        resp.__enter__ = lambda *a: resp
        resp.__exit__ = lambda *a: False
        return _Ctx(resp)


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    def __enter__(self):
        return self.resp

    def __exit__(self, *a):
        return False


class TelegramTests(unittest.TestCase):
    def test_send_posts_to_bot_api_without_preview(self):
        opener = FakeOpener()
        tg = Telegram(TOKEN, '42', opener=opener)
        self.assertEqual(tg.send('hello'), (True, None))
        req = opener.requests[0]
        self.assertEqual(req.full_url, f'https://api.telegram.org/bot{TOKEN}/sendMessage')
        body = json.loads(req.data)
        self.assertEqual((body['chat_id'], body['text'], body['disable_web_page_preview']), ('42', 'hello', True))

    def test_errors_never_leak_the_token(self):
        for opener in (FakeOpener(status=401), FakeOpener(raises=urllib.error.URLError(f'boom {TOKEN}'))):
            ok, err = Telegram(TOKEN, '42', opener=opener).send('x')
            self.assertFalse(ok)
            self.assertNotIn('SECRET', err)

    def test_unconfigured_is_a_noop_failure(self):
        self.assertEqual(Telegram('', '', opener=FakeOpener()).send('x'), (False, 'telegram_not_configured'))
        self.assertFalse(Telegram('', '').configured)

    def test_text_is_capped(self):
        opener = FakeOpener()
        Telegram(TOKEN, '42', opener=opener).send('x' * 5000)
        self.assertLessEqual(len(json.loads(opener.requests[0].data)['text']), 3500)


class HealthchecksTests(unittest.TestCase):
    URL = 'https://hc-ping.com/0f1e2d3c-aaaa-bbbb-cccc-111122223333'

    def test_success_and_fail_pings(self):
        opener = FakeOpener()
        hc = Healthchecks(self.URL, opener=opener)
        self.assertTrue(hc.ping()[0])
        self.assertTrue(hc.ping(fail=True, message='neon_unreachable')[0])
        self.assertEqual(opener.requests[0].full_url, self.URL)
        self.assertEqual(opener.requests[1].full_url, self.URL + '/fail')
        self.assertEqual(opener.requests[1].data, b'neon_unreachable')

    def test_only_hc_ping_host_is_allowed(self):
        with self.assertRaises(ValueError):
            Healthchecks('https://evil.example/ping', opener=FakeOpener())
        self.assertEqual(Healthchecks('', opener=FakeOpener()).ping(), (False, 'healthchecks_not_configured'))


if __name__ == '__main__':
    unittest.main()
