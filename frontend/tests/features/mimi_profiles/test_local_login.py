import unittest
from server.app import App, Request, Response
from server.shared.transport import ApiError

class LocalLogin(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.services['local_login'] = lambda password: password == 'example_local_password'
    def request(self, password, origin='http://127.0.0.1:18262'):
        return Request('POST','/api/local-login',{}, {'Host':'127.0.0.1:18262','Origin':origin}, {'password':password})
    def test_success_sets_httponly_same_site_cookie(self):
        status, result = self.app.handle(self.request('example_local_password'))
        self.assertEqual(status, 200); self.assertIsInstance(result, Response)
        self.assertIn('HttpOnly',result.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict',result.headers['Set-Cookie'])
    def test_wrong_password_and_cross_origin_fail(self):
        for req, code in [(self.request('bad'),401), (self.request('example_local_password','https://wrong.invalid'),403)]:
            with self.assertRaises(ApiError) as raised: self.app.handle(req)
            self.assertEqual(raised.exception.status,code)

if __name__ == '__main__': unittest.main()
